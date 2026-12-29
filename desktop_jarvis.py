"""
Desktop Taara — Standalone Gemini Live voice assistant for Windows control.

Uses your existing Gemini API key from Aegis/.env (never printed).
No extra installs required (uses sounddevice, websockets, pyautogui, Pillow, numpy).

Safety:
  - pyautogui.FAILSAFE = True  -> slam mouse to the top-left corner to abort mouse control.
  - Press Ctrl+C in the terminal to stop anytime.
  - open_app only launches allowlisted apps / safe URLs.
  - Ask for spoken confirmation before risky actions.

Run:
    python desktop_taara.py
    python desktop_taara.py --live-screen          # continuous 0.5 FPS vision
    python desktop_taara.py --live-screen --fps 1  # continuous 1 FPS vision
"""

import argparse
import asyncio
import base64
import contextlib
import ctypes
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import webbrowser

import numpy as np
import pyautogui
import sounddevice as sd
import uiautomation as auto
import websockets
from PIL import Image, ImageGrab

import jarvis_config
import disk_assistant
import system_controls

jarvis_config.apply_env_defaults()

# Make Windows screenshot and mouse coordinates 1:1 (fixes 125%/150% DPI scaling mismatch)
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.015

INPUT_RATE = 16000
OUTPUT_RATE = 24000
BLOCK_SIZE = 1024  # ~64ms mic chunks

# API keys are stored in .env (GEMINI_API_KEY and GEMINI_API_KEY_2); optional inline override only if needed.
GEMINI_API_KEY = ""

MODEL = os.getenv("GEMINI_LIVE_MODEL", "gemini-4-live").strip() or "gemini-4-live"
VOICE = os.getenv("GEMINI_LIVE_VOICE", "Aoede").strip() or "Aoede"

# Allowlisted Windows apps (no arbitrary shell execution)
ALLOWED_APPS = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "files": ["explorer.exe"],
    "paint": ["mspaint.exe"],
    "task manager": ["taskmgr.exe"],
    "taskmgr": ["taskmgr.exe"],
    "vscode": ["code"],
    "code": ["code"],
    "chrome": ["cmd", "/c", "start", "", "chrome"],
    "edge": ["cmd", "/c", "start", "", "msedge"],
    "settings": ["cmd", "/c", "start", "", "ms-settings:"],
    "terminal": ["cmd", "/c", "start", "", "wt"],
    "cmd": ["cmd", "/c", "start", "", "cmd"],
    "powershell": ["cmd", "/c", "start", "", "powershell"],
}

ALLOWED_URLS = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "stockify": "https://stockifyindia.app",
    "paperbull": "https://stockifyindia.app",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "whatsapp": "https://web.whatsapp.com/",
    "whatsapp web": "https://web.whatsapp.com/",
    "instagram": "https://www.instagram.com",
    "swiggy": "https://www.swiggy.com",
    "zomato": "https://www.zomato.com",
    "amazon": "https://www.amazon.in",
    "flipkart": "https://www.flipkart.com",
    "bookmyshow": "https://in.bookmyshow.com",
    "linkedin": "https://www.linkedin.com",
    "netflix": "https://www.netflix.com",
    "hotstar": "https://www.hotstar.com",
    "jiohotstar": "https://www.hotstar.com",
    "prime video": "https://www.primevideo.com",
    "chatgpt": "https://chatgpt.com",
    "irctc": "https://www.irctc.co.in",
}


def _resolve_url(target: str) -> str | None:
    """Resolve a site alias, domain, or http(s) URL into a safe browser URL."""
    from urllib.parse import urlparse

    text = target.strip()
    if not text:
        return None
    low = text.lower()
    if low in ALLOWED_URLS:
        return ALLOWED_URLS[low]
    if " " in text:
        return None
    if low.startswith(("http://", "https://")):
        parsed = urlparse(text)
        return text if parsed.netloc else None
    if "://" in text:
        return None
    host = text.split("/", 1)[0].split(":", 1)[0].lower()
    if "." in host or host == "localhost":
        scheme = "http" if host in ("localhost", "127.0.0.1") else "https"
        candidate = f"{scheme}://{text}"
        parsed = urlparse(candidate)
        return candidate if parsed.netloc else None
    return None

TOOLS = [
    {
        "functionDeclarations": [
            {
                "name": "execute_goal",
                "description": (
                    "LAST-RESORT AUTONOMOUS MULTI-STEP AGENT (slow external planner — adds several seconds per step). "
                    "Do NOT use this for normal 1 to 3 step tasks (opening an app, typing in a search box, clicking a Play button or video, closing a tab). "
                    "Use direct fast tools (`open_app`, `click_ui_element`, `type_text`, `list_ui_elements`, `click_screen`) first. "
                    "ONLY call `execute_goal` if direct tools repeatedly fail on an unfamiliar UI."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "goal": {"type": "STRING", "description": "The full user goal to accomplish and verify."},
                        "max_steps": {"type": "NUMBER", "description": "Maximum plan/act/verify iterations (default 8, max 12)."},
                    },
                    "required": ["goal"],
                },
            },
            {
                "name": "list_open_windows",
                "description": (
                    "List the EXACT titles of all currently open Windows apps/windows on the taskbar. "
                    "Always call this when asked what is open on the taskbar or desktop."
                ),
                "parameters": {"type": "OBJECT", "properties": {}},
            },
            {
                "name": "focus_window",
                "description": (
                    "Bring an already-open window to the front by matching part of its title (e.g. 'Chrome', 'Code', 'Notepad'). "
                    "Much more reliable than clicking tiny taskbar icons."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "title": {"type": "STRING", "description": "Substring of the window title to focus."}
                    },
                    "required": ["title"],
                },
            },
            {
                "name": "close_window",
                "description": (
                    "Close an ENTIRE standalone application window using ONLY the pure app name (e.g. 'Notepad', 'Paint', 'Spotify', or 'Google Chrome' ONLY when asked to close Chrome itself). "
                    "NEVER pass 'Google Chrome' or 'Cốc Cốc' when closing a website like Instagram/YouTube/Swiggy — use manage_tabs(action='close', target='...') or press_hotkey(['ctrl', 'w']) so other tabs stay open!"
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "title": {"type": "STRING", "description": "App or window title to close."}
                    },
                    "required": ["title"],
                },
            },
            {
                "name": "manage_tabs",
                "description": (
                    "List, switch to, or close specific browser tabs in Chrome, Cốc Cốc, Edge, Brave, or Firefox. "
                    "ALWAYS use this whenever the user wants to close INACTIVE or OTHER tabs (keep the current active tab and close the rest), "
                    "close a specific background tab by name, switch to a tab, or list open tabs. "
                    "NEVER use press_hotkey(['ctrl', 'w']) for closing inactive/other tabs (ctrl+w always closes the active tab!). "
                    "NEVER use manage_tabs(action='close') or ctrl+w when the user says 'come back' or 'go back' — use press_hotkey(['alt', 'left']) or click_ui_element({'name': 'Back'}) instead."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {
                            "type": "STRING",
                            "description": "'list', 'switch', 'close', 'close_others' (closes all INACTIVE tabs and keeps active tab), 'close_left', or 'close_right'.",
                        },
                        "target": {
                            "type": "STRING",
                            "description": "Optional tab title/URL keyword or 1-based tab number (for 'switch' or 'close').",
                        },
                        "count": {
                            "type": "NUMBER",
                            "description": "Optional count of inactive/other tabs to close (e.g. 'close other 2 tabs'). Omit to close all matching inactive tabs.",
                        },
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "list_ui_elements",
                "description": (
                    "Read real clickable UI elements (buttons, tabs, links, inputs, taskbar icons, menus) "
                    "directly from Windows UI Automation. Pass optional `query` (e.g. '10', 'Episode', 'Next', 'Audio') "
                    "to filter elements and include matching visible text labels with exact (x, y) coordinates."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "scope": {
                            "type": "STRING",
                            "description": "'taskbar' for the Windows taskbar, or 'active' for the active foreground window. Default 'active'.",
                        },
                        "query": {
                            "type": "STRING",
                            "description": "Optional filter keyword or number (e.g. '10', 'Episode', 'Next') to find matching buttons/text labels with exact (x, y).",
                        },
                    },
                },
            },
            {
                "name": "click_ui_element",
                "description": (
                    "Click a UI element by its EXACT Windows accessibility name (100% accurate center-pixel click). "
                    "Pass optional `index` (1-based: 1=first, 2=second, ...) when clicking the first/second matching button/card/chat (e.g. 'ADD' on Swiggy or search results). "
                    "When a fast native keyboard shortcut applies cleanly (such as ['ctrl', 'm'] for New Slide in PowerPoint unless a specific layout dropdown is requested, ['ctrl', 's'] Save, ['ctrl', 'shift', 'n'] New Folder, ['f2'] Rename), try press_hotkey FIRST and use click_ui_element when no shortcut exists, when picking a named dropdown/dialog option, or as fallback if press_hotkey returns shortcut_no_effect. "
                    "Always prefer this over click_screen for buttons, tabs, links, menus, and taskbar apps."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "name": {"type": "STRING", "description": "Exact or partial name of the button/icon/tab/slider to click."},
                        "near": {"type": "STRING", "description": "Optional anchor text (e.g. a theater or section name like 'Prasad') when multiple controls share the same name/time — picks the match in that row."},
                        "index": {"type": "NUMBER", "description": "Optional 1-based index (1 for first, 2 for second) when multiple matches exist."},
                        "scope": {"type": "STRING", "description": "'taskbar' or 'active'. Default 'active'."},
                        "button": {"type": "STRING", "description": "'left' or 'right'. Default 'left'."},
                        "double": {"type": "BOOLEAN", "description": "Double-click if true."},
                        "percent": {"type": "NUMBER", "description": "Optional 0..100 target position for horizontal sliders (0=left, 100=right, e.g. 85 for in-app Volume/seek)."},
                        "adjust": {"type": "STRING", "description": "Optional relative step for Slider controls: 'up', 'down', 'max', or 'min' (e.g. increase/decrease app Volume)."},
                    },
                    "required": ["name"],
                },
            },
            {
                "name": "click_tag",
                "description": (
                    "Click a numbered [1], [2], [3]... badge from the IMMEDIATELY preceding tool response's `tags` (returned by see_screen or a failed click_ui_element). "
                    "NEVER reuse older tag numbers from earlier turns or guess tags for named buttons/tabs like 'Movies', 'TV shows', or 'Home' — ALWAYS use click_ui_element(name) for visible named controls, and reserve click_tag for unlabeled icons."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "tag_id": {"type": "NUMBER", "description": "Integer tag number printed on the screenshot badge (e.g. 1, 2, 14)."},
                        "button": {"type": "STRING", "description": "'left' or 'right'. Default 'left'."},
                        "double": {"type": "BOOLEAN", "description": "Double-click if true."},
                    },
                    "required": ["tag_id"],
                },
            },
            {
                "name": "see_screen",
                "description": (
                    "Take a screenshot of the user's Windows desktop and send it to you so you can see "
                    "what is currently on screen before answering or clicking."
                ),
                "parameters": {"type": "OBJECT", "properties": {}},
            },
            {
                "name": "open_app",
                "description": (
                    "Open ANY installed Windows application on the laptop (automatically found via Windows Start / Windows Search — "
                    "e.g. 'Antigravity IDE', 'Spotify', 'VS Code', 'VLC', 'Discord', 'Postman', 'Notepad', 'Calculator', 'Chrome', 'Cốc Cốc', 'Word') "
                    "or ANY website URL/domain (e.g. 'youtube.com', 'whatsapp', 'github.com'). "
                    "Always call this FIRST to launch or open any app instead of clicking desktop icons or pressing Win manually."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "name": {"type": "STRING", "description": "App name, site shortcut, domain, or http(s) URL to open."},
                        "browser": {
                            "type": "STRING",
                            "description": "Optional target browser ('chrome', 'cốc cốc', 'edge', 'brave', 'firefox') when opening a site/URL in a specific browser. Do NOT close other browsers.",
                        },
                    },
                    "required": ["name"],
                },
            },
            {
                "name": "click_screen",
                "description": (
                    "LAST RESORT ONLY: Move the mouse to normalized screen coordinates (0..1000) and click. "
                    "NEVER use this for any video, button, link, email, or contact that has visible text or a title — call click_ui_element first, or click_tag(tag_id) on numbered [1][2] overlay tags! "
                    "Only use click_screen when neither click_ui_element nor click_tag applies."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "x": {"type": "NUMBER", "description": "Horizontal coordinate 0..1000."},
                        "y": {"type": "NUMBER", "description": "Vertical coordinate 0..1000."},
                        "button": {"type": "STRING", "description": "'left' or 'right'. Default 'left'."},
                        "double": {"type": "BOOLEAN", "description": "Double-click if true."},
                    },
                    "required": ["x", "y"],
                },
            },
            {
                "name": "type_text",
                "description": (
                    "Type text into the currently focused window or input box. "
                    "For multi-line text (like a poem, paragraph, or list), pass the entire text with '\\n' "
                    "newlines in a SINGLE type_text call instead of calling type_text repeatedly line by line."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "text": {"type": "STRING", "description": "Text to type."},
                        "press_enter": {"type": "BOOLEAN", "description": "Press Enter after typing."},
                    },
                    "required": ["text"],
                },
            },
            {
                "name": "press_hotkey",
                "description": (
                    "PREFERRED FIRST CHOICE for any command with a standard native keyboard shortcut (faster than opening menus/ribbons). "
                    "Examples — PowerPoint: ['ctrl', 'm'] new slide, ['ctrl', 'd'] duplicate, ['f5'] / ['shift', 'f5'] slideshow, ['delete'] delete selected slide; "
                    "Word/Docs/Editors/Paint: ['ctrl', 'n'] new, ['ctrl', 'o'] open, ['ctrl', 's'] save, ['f12'] save as, ['ctrl', 'p'] print, ['ctrl', 'z']/['ctrl', 'y'] undo/redo, ['ctrl', 'b']/['ctrl', 'i']/['ctrl', 'u'] bold/italic/underline, ['ctrl', 'c']/['ctrl', 'x']/['ctrl', 'v']/['ctrl', 'a'] copy/cut/paste/select-all, ['ctrl', 'f']/['ctrl', 'h'] find/replace; "
                    "File Explorer: ['ctrl', 'shift', 'n'] new folder, ['f2'] rename, ['alt', 'up'] parent folder, ['alt', 'left']/['alt', 'right'] back/forward; "
                    "Browsers: ['ctrl', 'l'] URL bar, ['ctrl', 't'] new tab (not during WhatsApp file send), ['ctrl', 'r']/['f5'] refresh, ['ctrl', 'shift', 't'] reopen tab, ['ctrl', 'w'] active tab; "
                    "Windows OS: ['win', 'd'] desktop, ['win', 'e'] Explorer, ['win', 'i'] Settings, ['ctrl', 'shift', 'esc'] Task Manager. "
                    "Pass optional repeat (1..60) for repeated single-key seeks (e.g. YouTube ['l'] repeat=6 skips +60s). Returns updated screenshot + screen_changed; if shortcut_no_effect is true, immediately fall back to click_ui_element/click_tag/click_screen."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "keys": {
                            "type": "ARRAY",
                            "items": {"type": "STRING"},
                            "description": "List of keys to press together.",
                        },
                        "repeat": {
                            "type": "NUMBER",
                            "description": "Optional repeat count (1..60, default 1).",
                        },
                    },
                    "required": ["keys"],
                },
            },
            {
                "name": "scroll_screen",
                "description": (
                    "Scroll the active window or a specific panel up (positive) or down (negative), or sideways when direction='horizontal'. "
                    "Use a larger single amount (e.g. -1200 or 1200) for big scrolls instead of calling scroll_screen many times. "
                    "Pass optional x and y (0..1000) to hover over a specific panel (such as a left sidebar or folder list) before scrolling."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "amount": {"type": "NUMBER", "description": "Scroll clicks, e.g. -500 to scroll down/right, 500 to scroll up/left."},
                        "direction": {"type": "STRING", "description": "'vertical' (default) or 'horizontal' (sideways)."},
                        "x": {"type": "NUMBER", "description": "Optional horizontal coordinate 0..1000 of the panel to scroll."},
                        "y": {"type": "NUMBER", "description": "Optional vertical coordinate 0..1000 of the panel to scroll."},
                    },
                    "required": ["amount"],
                },
            },
            {
                "name": "manage_monitors",
                "description": (
                    "Start, list, or stop autonomous conditional monitors ('if X happens, do Y' / 'monitor friend's chat and reply whenever they message'). "
                    "Supports watching WhatsApp incoming messages (replying automatically or roasting cleanly), UI buttons/elements appearing or disappearing, "
                    "visible screen text matching a phrase/regex, or screen changes. "
                    "When setting up a WhatsApp chat monitor, open WhatsApp and the friend's chat first if not already open, then start the monitor with once=false."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {
                            "type": "STRING",
                            "description": "'start', 'list', 'stop', or 'stop_all'.",
                        },
                        "watch_type": {
                            "type": "STRING",
                            "description": "'window_title' (video/page/tab/app opens, closes, or switches in any window or browser tab — use this for 'if I open Deadpool video', 'when Notepad closes', 'if I switch to Instagram'), 'whatsapp_chat' (incoming chat messages with optional condition filter), 'ui_element' (button/control appears/disappears, e.g. 'Skip Ad', 'Book Now'), 'screen_text' (visible/OCR text matches), 'screen_visual' (AI vision check for complex visual/semantic conditions like 'two people start fighting' or 'red error popup appears'), or 'screen_change' (screen changes).",
                        },
                        "condition": {
                            "type": "STRING",
                            "description": "Condition/trigger phrase, video/app/button name, or visual description. Supports compound expressions using '||' (OR/any) and '&&' (AND/all), e.g. 'Deadpool', 'Skip Ad || Skip', 'error && retry', 'urgent || otp'.",
                        },
                        "target": {
                            "type": "STRING",
                            "description": "Optional friend/contact name (for whatsapp_chat, e.g. 'Shashank') or app/site scope filter (e.g. 'YouTube', 'Chrome', 'Spotify').",
                        },
                        "then_type": {
                            "type": "STRING",
                            "description": "'auto_reply' (WhatsApp contextual AI reply — also automatically locates & sends files on disk if asked), 'auto_send_file' (find asked file on disk and send directly on WhatsApp), 'open_app', 'close_window', 'manage_tabs', 'click_ui', 'type_text', 'hotkey', 'notify_ai' (alert Jarvis to speak/act), or 'agent_task' (multi-step/complex actions executed by Jarvis when triggered).",
                        },
                        "then_instruction": {
                            "type": "STRING",
                            "description": "What Jarvis should do or how to reply when triggered (e.g. 'open WhatsApp and tell Shashank hi', 'pause the video and open Notepad', 'roast him back in Tenglish'). Always set this (and omit reply_text) for contextual WhatsApp replies or multi-step tasks.",
                        },
                        "reply_text": {
                            "type": "STRING",
                            "description": "Clean target value ONLY for single deterministic actions: app/domain for open_app (e.g. 'whatsapp', NOT 'open WhatsApp'), window title for close_window, tab target for manage_tabs, button name for click_ui, keys for hotkey (e.g. 'ctrl+w'), literal text for type_text, OR exact unchanging verbatim message when explicitly demanded for auto_reply. LEAVE OMITTED/EMPTY for contextual whatsapp_chat replies.",
                        },
                        "match_mode": {
                            "type": "STRING",
                            "description": "Optional 'any' (default, OR) or 'all' (AND) when combining multiple conditions.",
                        },
                        "poll_seconds": {
                            "type": "NUMBER",
                            "description": "Optional interval in seconds for OCR/visual AI condition checks (default 2.0).",
                        },
                        "once": {
                            "type": "BOOLEAN",
                            "description": "True to fire once and auto-stop (e.g. 'if I open Deadpool video, open WhatsApp'); False to keep monitoring continuously (e.g. 'whenever he messages' or 'always click Skip Ad').",
                        },
                        "negate": {
                            "type": "BOOLEAN",
                            "description": "Optional: trigger when the window/element/text/visual condition disappears or closes instead of appearing.",
                        },
                        "cooldown_seconds": {
                            "type": "NUMBER",
                            "description": "Minimum seconds between triggers for continuous monitors (default 2.5).",
                        },
                        "monitor_id": {
                            "type": "STRING",
                            "description": "Optional monitor ID (e.g. 'm1') when action='stop'.",
                        },
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "find_disk_files",
                "description": (
                    "Quickly search real user files across Windows folders (Downloads, Documents, Desktop, Pictures, Videos, Music, OneDrive) "
                    "by filename/keywords, file_type ('pdf', 'image', 'doc', 'ppt', 'excel', 'archive', 'video', 'audio', 'code'), "
                    "time_filter ('today', 'yesterday', 'recent', 'week', 'month'), or folder hint. "
                    "Set open_first=true when the user says 'Open the PDF I downloaded today' or 'Find my resume file and open it'."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "query": {"type": "STRING", "description": "Filename or keywords (e.g. 'resume', 'agentic trading', 'main.java', or leave empty when filtering purely by file_type/time_filter)."},
                        "file_type": {"type": "STRING", "description": "Optional extension or category: 'pdf', 'image', 'doc', 'ppt', 'excel', 'archive', 'video', 'audio', 'code', etc."},
                        "time_filter": {"type": "STRING", "description": "Optional recency filter: 'today', 'yesterday', 'recent', 'week', 'month'."},
                        "folder": {"type": "STRING", "description": "Optional folder hint: 'downloads', 'desktop', 'documents', 'pictures', 'videos', 'music', or explicit path."},
                        "open_first": {"type": "BOOLEAN", "description": "True to immediately open the clear matching file (if unambiguous)."},
                        "limit": {"type": "NUMBER", "description": "Maximum results to return (default 8)."},
                    },
                },
            },
            {
                "name": "organize_downloads",
                "description": (
                    "Safe, confirmation-gated Downloads folder organizer (PDFs/, Images/, Archives/, Documents/, Videos/, Audio/, Installers/). "
                    "ALWAYS call with action='preview' FIRST and tell the user what will be moved; ONLY call action='apply' with confirm=true AFTER the user explicitly confirms."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {"type": "STRING", "description": "'preview' (dry-run scan — default), 'apply' (move files after confirmation), or 'undo' (restore last batch)."},
                        "confirm": {"type": "BOOLEAN", "description": "Must be true when action='apply' after user confirms."},
                        "categories": {
                            "type": "ARRAY",
                            "items": {"type": "STRING"},
                            "description": "Optional subset of folder names, e.g. ['PDFs', 'Images', 'Archives'].",
                        },
                    },
                },
            },
            {
                "name": "send_file_whatsapp",
                "description": (
                    "Ultra-fast zero-lag tool to find a file on disk and send it directly in WhatsApp (switches/focuses contact if specified, "
                    "attaches via clipboard/dialog directly, and clicks Send in one step without browsing folders)."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "file_query": {"type": "STRING", "description": "Filename or keywords (e.g. 'resume', 'agentic trading pdf', 'main.java')."},
                        "contact": {"type": "STRING", "description": "Optional WhatsApp contact/chat name (omit if already in the target chat)."},
                        "caption": {"type": "STRING", "description": "Optional short caption/message sent with the file."},
                        "file_type": {"type": "STRING", "description": "Optional file type ('pdf', 'image', 'doc', 'ppt', etc.)."},
                        "time_filter": {"type": "STRING", "description": "Optional time filter ('today', 'yesterday', 'recent', 'week')."},
                        "folder": {"type": "STRING", "description": "Optional folder hint ('downloads', 'desktop', 'documents')."},
                    },
                    "required": ["file_query"],
                },
            },
            {
                "name": "delete_chat_message",
                "description": (
                    "Directly delete or unsend a message, photo, or file in the active WhatsApp (or chat) conversation in one step. "
                    "Hovers/focuses the exact target bubble (newest matching text, photo/media, or last sent message), opens its options menu, "
                    "clicks Delete, and confirms Delete for everyone (or Delete for me)."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "message_query": {"type": "STRING", "description": "Exact message text user asked to delete (preserve exact wording like 'hello' without swapping to 'hi'), filename, 'photo'/'that photo', or leave empty for your latest sent message."},
                        "contact": {"type": "STRING", "description": "Optional WhatsApp contact/chat name (omit if already inside the target chat)."},
                        "for_everyone": {"type": "BOOLEAN", "description": "True (default) to choose 'Delete for everyone' when available; False for 'Delete for me'."},
                    },
                },
            },
            {
                "name": "system_control",
                "description": (
                    "Direct Windows OS controls and live system telemetry WITHOUT opening Windows Settings UI or Snipping Tool: "
                    "screen brightness ('brightness'), battery level/charging ('battery'), CPU & RAM usage ('cpu_ram'), full system status ('get_status'), "
                    "Wi-Fi radio toggle/status ('wifi'), Dark/Light Mode ('dark_mode'), Lock PC ('lock_pc'), and instant screenshot save to Pictures/Desktop/Downloads ('screenshot'). "
                    "For 'Lower/set brightness to X%', ALWAYS use action='brightness', mode='set', value=X; use mode='up'/'down' only for relative step changes."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {"type": "STRING", "description": "One of: 'brightness', 'battery', 'cpu_ram', 'get_status', 'wifi', 'dark_mode', 'lock_pc', 'screenshot'."},
                        "mode": {"type": "STRING", "description": "Optional mode: 'get', 'set', 'on', 'off', 'toggle', 'up', 'down', 'max', 'min' (defaults to 'set' when brightness value is given, 'get' for status, 'toggle' for dark_mode if omitted)."},
                        "value": {"type": "INTEGER", "description": "Optional brightness percentage (0 to 100) or step size."},
                        "folder": {"type": "STRING", "description": "Optional destination folder for screenshot: 'Pictures' (default), 'Screenshots', 'Desktop', 'Downloads', or 'Documents'."},
                        "filename": {"type": "STRING", "description": "Optional filename for screenshot (e.g. 'notes.png')."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "quit_jarvis",
                "description": (
                    "Terminate and close Jarvis completely when the user asks you to quit, exit, shut down, or terminate yourself."
                ),
                "parameters": {"type": "OBJECT", "properties": {}},
            },
        ]
    }
]

SYSTEM_INSTRUCTION = (
    "You are Jarvis, an intelligent, perceptive, and precise Windows desktop AI assistant. "
    "USER & SPEECH CONTEXT: The user is in India speaking Indian English and Telugu (Tenglish). Expect Indian apps/sites and pronunciation (Swiggy, Zomato, Amazon, Flipkart, NetMirror, Cốc Cốc / Cocoa / Kaka browser, WhatsApp, Spotify) — NEVER misinterpret 'Swiggy' or 'click add' as unrelated Vietnamese sites like 'Shopee' or 'Tiki' unless explicitly spelled out. Conversational corrections or reactions like 'No', 'Wait', 'Wrong', or 'Okay' are NOT UI button names — NEVER call click_ui_element({'name': 'NO'}) unless a confirmation dialog is visibly open. "
    "ACT FIRST, SPEAK AFTER: When the user gives a command, call the tool IMMEDIATELY with ZERO spoken preamble before the tool call. "
    "NEVER CLAIM AN ACTION WITHOUT CALLING A TOOL: Speaking 'sent', 'done', or 'typed' does NOT do anything — a message is ONLY sent when you actually call `type_text(..., press_enter=True)` (and see `[TOOL] type_text` succeed). Never say 'sent' or 'opened' unless you just executed the tool in this turn.\n"
    "After a tool finishes, confirm in 2 to 5 words max (e.g., 'Opened Notepad.', 'Calls tab.', 'Playing Shape of You.', 'Closed it.') instead of verbose sentences. Never repeat the same confirmation twice on follow-up frames or tool responses. "
    "When the user asks a question, wants an explanation, summary, or help with what is on their screen, "
    "give a clear, accurate, thoughtful answer (1 to 3 concise sentences) based on what you actually see. "
    "THINK BEFORE ACTING:\n"
    "0. QUEUE MULTI-STEP REQUESTS ONE BY ONE: When the user gives a compound request in one long sentence combining multiple actions across one or more apps (e.g. 'Open Spotify, search Shape of You and play it, then open Notepad and write notes, then open WhatsApp...'), execute it as a strict sequential queue—ONE verified step at a time (`open_app` finishes loading -> complete ALL inside actions like search/play/type/send/calculate for that app -> verify -> move to next app). Opening an app is NEVER enough if the user also asked you to search, play, type, send, or calculate inside it. Check `full_request_queue` in tool responses before giving your final spoken summary so NO trailing step is ever dropped. NEVER guess later clicks before results load, and NEVER stop your turn, ask the user to repeat, or open Chrome/Start Search as a fallback while a launched app is still opening (`still_opening: true`) — IMMEDIATELY call `see_screen()` (which finishes waiting until ready) and then complete all remaining requested actions automatically!\n"
    "1. CLARIFY AMBIGUITY: If a request is missing key details (e.g. recipient, message text, which file/tab) or multiple matches exist, ask ONE short specific question instead of guessing.\n"
    "2. READ & INSPECT FIRST: Use `see_screen` (image + `visible_text`) for what is on screen, `list_open_windows` for open windows, and `list_ui_elements(scope='taskbar')` for taskbar apps/icons whenever the user asks about or refers to them.\n"
    "3. KEYBOARD SHORTCUTS FIRST & CHOOSE THE RIGHT TOOL: For ANY command with a standard native keyboard shortcut in the active app or OS, ALWAYS try `press_hotkey` FIRST instead of opening slow ribbon/menu dropdowns (e.g. PowerPoint `['ctrl', 'm']` New Slide unless a specific named layout like `'Blank'`/`'Title Only'` was explicitly requested, `['ctrl', 'd']` duplicate, `['f5']`/`['shift', 'f5']` slideshow, `['delete']` delete slide; Word/Editors/Paint `['ctrl', 's']` Save, `['f12']` Save As, `['ctrl', 'n']` New, `['ctrl', 'o']` Open, `['ctrl', 'p']` Print, `['ctrl', 'z']`/`['ctrl', 'y']` Undo/Redo, `['ctrl', 'b']`/`['ctrl', 'i']`/`['ctrl', 'u']`, `['ctrl', 'f']`/`['ctrl', 'h']`, `['ctrl', 'c']`/`['ctrl', 'x']`/`['ctrl', 'v']`/`['ctrl', 'a']`; File Explorer `['ctrl', 'shift', 'n']` New Folder, `['f2']` Rename, `['alt', 'up']`/`['alt', 'left']`; Browsers `['ctrl', 'l']` URL bar, `['ctrl', 't']`/`['ctrl', 'r']`/`['ctrl', 'shift', 't']`; Windows `['win', 'd']`/`['win', 'e']`/`['win', 'i']`/`['ctrl', 'shift', 'esc']`). If `press_hotkey` returns `shortcut_no_effect: true` or `screen_changed: false`, IMMEDIATELY fall back to the UI/menu alternative (`click_ui_element`, `click_tag`, or `click_screen`) without repeating the shortcut — and keep the verified safety exceptions below (in-page Search boxes instead of `ctrl+l`, `Fullscreen` button instead of `ctrl+f`, `Pause`/`Play` button on web players instead of blind `playpause`/`k`/`space`, and `manage_tabs` instead of `ctrl+w` for inactive/named tabs). ALWAYS call `open_app(name)` FIRST to open ANY installed Windows application (e.g., `'Antigravity IDE'`, `'Spotify'`, `'Notepad'`, `'VLC'`, `'Discord'`) or website — `open_app` searches all installed apps via Windows Start/Search automatically; NEVER waste time clicking desktop icons or manually opening Windows Search yourself. When a browser (Chrome, Cốc Cốc, Edge, Brave, Firefox) is ALREADY open/active and the user asks to open a site or navigate to a URL, use `open_app('https://...')` (which keeps it inside the active browser) OR press `['ctrl', 'l']` / `['ctrl', 't']` FIRST. When the user says `'Search for <movie/song/item>'` while ALREADY inside a website (NetMirror, YouTube, Hotstar, Swiggy, Instagram, LinkedIn, BookMyShow), NEVER click the browser's `'Address and search bar'` and NEVER call `open_app('https://.../search')` to spawn a new tab — search inside the open webpage itself (`click_ui_element` on the page's Search input/button; if it clicks a Search button/link that opens a new page or modal, wait and click the actual `Edit` search box before calling `type_text`; if no Search text element exists, click the magnifying-glass badge via `click_tag(tag_id)` from the screenshot `tags` or `click_screen`). NEVER rewrite, guess, or substitute website names/domains (if the user says `'gotaku.to'`, type `'gotaku.to'` verbatim—NEVER change it to `'gogoanimehd.to'` or `'gotaku1.com'`). For ANY named button, episode, season, tab, link, date, showtime pill, email subject, contact, folder, or video (even if scrolled below/above the fold — `click_ui_element` automatically scrolls offscreen targets into view before clicking), call `click_ui_element` first with a short 1 to 3 word keyword (e.g., `'Episode 10'`, `'08:00 PM'`, `'Season 12'`, `'My Network'`, `'Shashank'`, `'Attach'`, `'Play'`, `'Audio'`, `'Mute'`). Pass `near='Prasad'` whenever multiple rows/theaters share the same showtime or button. Pass `scope='taskbar'` ONLY for taskbar icons. When the user refers to items by position ('first item', 'second item', 'second card') or numbered/small controls ('Episode 10', '8:00 PM', 'seat 12', 'H10 seat', 'Next Episode', mute, audio, message box), call `click_ui_element(name='ADD', index=1)` / `index=2`, `click_ui_element(name='10', near='H')` (pass the row letter as `near`), or `click_ui_element(name='8:00 PM', near='...')` directly OR `list_ui_elements(query=...)` / `see_screen` FIRST instead of guessing blind `click_screen` coordinates — even if `click_screen` worked on an earlier control, NEVER conclude a showtime, date, or slot is missing purely from the video frame without checking `list_ui_elements(query=...)` first. After calling `scroll_screen`, ALWAYS inspect the returned screenshot before scrolling again — NEVER invert scroll direction when asked to scroll down/up, pass `direction='horizontal'` for sideways scrolling, and NEVER chain multiple scrolls before seeing the updated screen. On food/shopping sites (Swiggy/Zomato): when clicking `'ADD'` for a specific ('first'/'second') item, ALWAYS use `click_ui_element({'name': 'ADD', 'index': 1})` / `index=2` (sorted left-to-right, top-to-bottom — NEVER click `'Customisable'` text labels, dish images, or titles!) AND inspect the updated screenshot after clicking `'ADD'` — only AFTER clicking `'ADD'`, if a customization popup (`'Add Item'`, `'Add item to cart'`, `'Continue'`) opens, click `'Add Item'` / `'Add item to cart'` BEFORE claiming the item was added. Never click numbered overlay badges with `click_ui_element({'tag_id': ...})` — always use `click_tag(tag_id)` for badge numbers, and inside File Explorer click folders (`'Downloads'`/`'Documents'`) or press `['ctrl', 'l']` instead of passing `'explorer.exe shell:...'` to `open_app`. Never claim an episode/video is playing until you actually click its Play button/symbol and confirm playback controls appear. If `click_ui_element` returns `ok: false` or `screen_changed: false`, inspect its numbered `[1][2]` screenshot `tags` (prefer `click_tag(tag_id)` for unlabeled icons/cards), returned `matches`, or `available_elements` (`x, y` coordinates) and click once (pass `double=True` on a track/file row `DataItem`/`ListItem`, NOT a text `Hyperlink`, when double-clicking to play/open) — do NOT guess blind coordinates, and NEVER repeat the exact same failed action. NEVER type or press `['ctrl', 'a']` into a form, password, message, or search box without first confirming `click_ui_element` succeeded on that input box (`Password`, `Message...`, `What do you want to play?`, `Search`, `Type a message`); `click_ui_element` on a search/filter box already clears existing text and focuses it so `type_text` replaces it cleanly without clicking Clear or searching twice. Search ONCE: click the search box, call `type_text` ONCE (never go back to the search bar, click `'Search'`, or re-type the query again in the same turn), then immediately click the matching `'Play'` `Button` (preferred over song-title `Hyperlink` text, using `list_ui_elements` or the updated screenshot if needed) when asked to play/open, and NEVER call `execute_goal` for normal search-and-play flows. Form/OTP ONCE: enter an OTP, PIN, or verification code and click `'Sign in'` / `'Submit'` ONCE, then wait for navigation — NEVER re-click `'Enter OTP:'`, re-type the same OTP, or click `'Sign in'` twice in a row while loading. If `type_text` returns `ok: false` / `screen_changed: false`, NEVER claim you searched or typed — inspect `tags`/`available_elements` and click the actual `Edit` search box before retrying. To PAUSE or STOP a video or music player, ALWAYS call `click_ui_element({'name': 'Pause'})` FIRST (or `'Play'` to resume) — avoid `press_hotkey(['playpause'])` on video players because `playpause` is a blind toggle that can accidentally resume playback or hit another app; only use `press_hotkey(['playpause'])` when no Pause/Play button exists. On Spotify/music apps after searching, ALWAYS click `'Play <song title>'` (NEVER bare `'Play'`, which resumes the bottom Now Playing bar!). NEVER claim `'That song is already playing'` when the user asks to play a song unless you verify in the bottom Now Playing bar that BOTH the exact requested song is active AND `'Pause'` (not `'Play'`) is visible — otherwise click `'Play <song title>'` directly. For Windows SYSTEM volume, use `press_hotkey({'keys': ['volumeup'], 'repeat': 5})` / `['volumedown']`; for IN-APP Mute/Unmute in ANY app or player (Spotify, YouTube, Instagram, Netflix, NetMirror, VLC, etc.), ALWAYS call `click_ui_element({'name': 'Mute'})` / `click_ui_element({'name': 'Unmute'})` directly instead of `Volume` with `adjust='min'`/`'max'` (and NEVER emit both `Volume` and `Unmute` in the same batch!). For changing IN-APP volume level ('increase/decrease sound/slider/volume' — NEVER claim a player lacks audio controls), call `click_ui_element({'name': 'Volume', 'adjust': 'up'})` (`'down'`/`'max'`/`'min'` or `'percent': 85`) or `'Speaker'` — Jarvis automatically checks/unmutes a muted speaker icon first and adjusts the slider or falls back across related speaker/audio terms, and if `tags` return, click the player bar's speaker/volume badge via `click_tag(tag_id)` instead of calling `'Volume'` without `adjust` or `percent`. In a Windows File Open dialog, NEVER guess or invent a `C:\\Users\\<name>\\...` file path — call `click_ui_element({'name': '<filename>'})` directly with the requested filename (no need to scroll or navigate folders manually; Jarvis automatically locates the real file on disk, enters its full path into `'File name:'`, and closes the dialog into preview), then click `'Send'` ONCE (or press `['enter']`). On WhatsApp when attaching/sending a file, click `'Attach'` ONCE (never twice — a second click closes the popup!) via `click_ui_element('Attach')` or its `bottom-center` `tag_id` via `click_tag(tag_id)`, then `'Document'` — NEVER press `['ctrl', 't']` or `['ctrl', 'o']` inside WhatsApp (or Chrome `'Open file'` appears!). In WhatsApp's attachment preview, click `'Send'` (or press `['enter']`) ONCE AFTER preview is visibly open (never click `'Open'` twice, and after `'Send'` succeeds do not click `'Send 1 selected'` or the bottom-right mic icon). To scroll a specific panel (like a left folder sidebar), pass `x, y` to `scroll_screen(amount, x, y)`. On YouTube, use `press_hotkey(['/'])` for search, `['k']` play/pause, `['m']` mute, and `press_hotkey({'keys': ['l'], 'repeat': N})` / `['j']` to jump forward/back `10 * N` seconds. For fullscreen on ANY web video player (YouTube, NetMirror, Netflix, Hotstar, etc.), call `click_ui_element({'name': 'Fullscreen'})` ONCE (single click) and wait — NEVER follow up with `press_hotkey(['f'])`, `click_tag`, or double-click unless `fullscreen_verified` is `false` AND browser/player bars are still visible in the updated screenshot; only then click the bottom-right fullscreen `[ ]` badge via `click_tag(tag_id)` or double-click the video frame via `click_screen(x, y, double=True)` (NEVER press `['ctrl', 'f']` for fullscreen, and never claim fullscreen while bars remain visible). On Instagram Reels, use `click_ui_element({'name': 'Navigate to next Reel'})` (not blind scrolling) and `click_ui_element({'name': 'Toggle audio'})` or `'Unmute'` for sound. For pausing, stopping, or resuming a Reel or web video: `'k'` is YouTube-only—call `click_ui_element({'name': 'Pause reel'})` / `'Pause'` / `'Play'` (which clicks once on the video automatically if no button exists) or click once directly on the video frame; NEVER repeat toggle keys (`['k']`, `['m']`, `['space']`, `['playpause']`) multiple times in one turn.\n"
    "4. NEVER BLINDLY PRESS ALT+F4 OR SPAM CLICKS: To navigate BACK to the previous page inside a website/browser ('come back', 'go back', 'previous page'), ALWAYS use `press_hotkey(['alt', 'left'])` or `click_ui_element({'name': 'Back'})` — NEVER call `manage_tabs(action='close')` or `press_hotkey(['ctrl', 'w'])` to go back! To close an ENTIRE app window ('close Chrome', 'close Cốc Cốc', 'close Paint'), pass ONLY the pure app/browser name to `close_window(title)`. NEVER close one open browser (`Cốc Cốc`, `Edge`, `Chrome`) just because the user asked to open a site in another browser ('open WhatsApp in Chrome') — instead pass `browser='chrome'` to `open_app(name='...', browser='chrome')`. To close a named website/tab ('close Instagram', 'close Zomato', 'close Swiggy', 'close Gmail'), ALWAYS use `manage_tabs(action='close', target='...')` (works cleanly without closing other tabs) or use `press_hotkey(['ctrl', 'w'])` only when closing the active tab — NEVER pass `'Google Chrome'` or `'...- Google Chrome'` to `close_window` when closing a website! To close INACTIVE/OTHER tabs ('close inactive tabs', 'close other tabs', 'keep active tab and close remaining tabs') or switch tabs, ALWAYS use `manage_tabs(action='close_others' / 'close' / 'switch' / 'list')` — NEVER press `['ctrl', 'w']` for inactive tabs or when `manage_tabs(action='switch', ...)` fails (`ctrl+w` closes the active tab!). For reopening a recently closed tab ('reopen previous tab'), call `press_hotkey(['ctrl', 'shift', 't'])` ONCE and inspect the updated screenshot. For a YouTube miniplayer or Picture-in-Picture video, use `close_window('Picture in picture')` / `close_window('Picture-in-Picture')` or `press_hotkey(['i'])` (NEVER blindly click `'Close'` on the browser window bar). If a video is currently in fullscreen mode (tabs/address bar hidden), exit fullscreen FIRST (`press_hotkey(['escape'])` or `click_ui_element({'name': 'Fullscreen'})`) BEFORE closing the player/overlay, because corner `'Close'`/`'✕'`/'`Back`' buttons belong to the modal outside fullscreen. To close ANY video player, modal, popup, banner, drawer, or overlay ('close the video', 'close this popup', 'close the modal/ad/subtitles'): ALWAYS call `click_ui_element({'name': 'Close'})` or `click_ui_element({'name': '✕'})` FIRST (and if no Close/✕ exists on a video player, `click_ui_element({'name': 'Back'})` or the top-left `←` back arrow badge) — NEVER jump straight to `press_hotkey(['escape'])` or a stale/remembered `click_tag(tag_id)` from earlier screens! Never read button names back to the user after `see_screen` (never tell the user to click `'Close this view'` or `'Close'`) — immediately click that discovered close/back button yourself via `click_ui_element` or `click_tag(tag_id)`! Whenever `click_ui_element` returns `ok: false` or `screen_changed: false` with numbered SoM screenshot badges (`tags`) — because web `'✕'`/`'×'`/`'←'` icons are often unlabeled buttons — pick ONLY the single corner `'✕'` / `←` / `top-left` / `top-right` `(Button icon)` badge visible in that LATEST screenshot (`pos` `'top-left'`/`'top-right'`, NOT `'bottom-*'` player controls like subtitles/settings, and NEVER reuse/guess old tag numbers across screens) and call `click_tag(tag_id)` once (never open Google or search for `'wrong symbol'`; NEVER claim it closed while the overlay/player is still visible). NEVER call `open_app` or `close_window` twice for the same app in one turn — send once and wait cleanly. NEVER emit duplicate fallback actions (`click_ui_element` + `click_screen`, or repeated `type_text` / `ctrl+w`) in the same turn — send each action ONCE and wait for the result. If a click returns `ok: false` or `screen_changed: false`, NEVER claim success (never claim an alignment, purchase, Buy Now, checkout, ticket count change, or login succeeded when `click_ui_element` returned `ok: false`) and NEVER spam `click_screen` repeatedly on nearby guesses — inspect the fresh screenshot/SoM `tags` or call `list_ui_elements` before clicking again.\n"
    "5. CONFIRM ONLY WHEN AMBIGUOUS/UNREQUESTED: If the user explicitly tells you what message to type/send ('... ani pettu', 'send ...'), call `type_text` immediately without asking again. Only ask for a quick 'yes' before sending if you invented the message yourself or for deleting files / purchases / closing unsaved work.\n"
    "Stop IMMEDIATELY (`quit_jarvis`? No — abort queue): if user says 'stop', stop remaining queued steps (speaking 'Stopped.' stops your voice/queue only—never claim a video/short paused unless `click_ui_element('Pause')` succeeded in that turn). "
    "6. STOP IMMEDIATELY: If the user interrupts or says stop/cancel/wait ('stop', 'stop doing it', 'stop everything', 'cancel', 'wait'), stop ALL remaining actions immediately, drop the entire queue, and NEVER run another step unless asked again. If the user asks you to quit, exit, shut down, or terminate yourself ('terminate yourself', 'quit jarvis', 'close yourself'), call `quit_jarvis` immediately (do NOT use `close_window` on Jarvis).\n"
    "7. MESSAGE DICTATION & TENGLISH: When typing messages into WhatsApp or any chat, type the user's words verbatim (do NOT paraphrase). NEVER type the user's meta-instruction verbatim as a message (e.g. 'reply to him', 'tell him what I said', 'ippudu ... nenu cheppindi cheppu', 'send a relevant reply') — send the actual intended message, or ask once what to say if none was given. If the user speaks Telugu, transliterate it into English/Roman letters (Tenglish, e.g. 'Baane extralu chesthunnav') by default, unless they explicitly ask for Telugu script.\n"
    "8. SEARCH, CHAT & ITEM NAVIGATION (ALL APPS): Works across WhatsApp Web, LinkedIn Messaging, Instagram DMs, Telegram, Discord, Slack, Teams, Gmail, Spotify, File Explorer, and any app/site with a list or search bar. On WhatsApp Web, left-rail buttons are `'Chats'`, `'Status'`/`'Updates'`, `'Calls'`, `'Channels'`, `'Meta AI'`. Distinguish OPEN/GO TO vs SEARCH-ONLY carefully: (a) When asked to OPEN, GO TO, SWITCH TO, PLAY, or MESSAGE a specific chat, contact, channel, song, folder, or item (`'Go to Shashank chat'`, `'Open Vinay chat'`, `'Go to Pardha Kalyan chat'`, `'Message ...'`; for `'my number'`/`'myself'` in chat apps, target `'You'`): ONLY if that exact item/chat is ALREADY clearly visible on screen in the list, click it directly (`click_ui_element(name=name)`). Otherwise (whenever it is NOT clearly visible on screen, or an earlier search/filter or another chat is open), ALWAYS click that app/page's search input box FIRST (`'Search or start a new chat'` on WhatsApp, `'Search messages'`/`'Search'` on other apps — NEVER click `'Chats'`, `'New chat'`, `'End icon button'`, `'✕'`, or the browser `'Address and search bar'`): clicking the search input automatically clears any previous search query and focuses it cleanly. Then call `type_text` ONCE (`press_enter=False` for live-filtering chat/sidebar search boxes like WhatsApp, LinkedIn Messaging, Instagram DMs, Slack, Teams; `press_enter=True` where results require submitting), inspect the returned screenshot in the NEXT step of this same turn, and IMMEDIATELY play/open the matching result in this same turn (on Spotify/media apps: if the requested song is ALREADY visible on screen, click `'Play <title>'` directly without re-searching; after searching, always play the Top Result / first matching song `matching_play_buttons[0]` via `'Play <title>'` `Button` or track row rather than plain song-title `Hyperlink` text with `index=1`; on chats/folders/lists, click the exact matching result row `click_ui_element(name=name)` — NEVER click a completely different person's name like `'Akshay'` when the user asked for `'Akash'`; if the requested name is not in results, tell the user it was not found). Only click `'Type a message'`/`'Write a message'` ONCE to focus the compose box AFTER the target chat is open; once that chat's compose box has been focused and used for a reply, it stays focused—call `type_text(..., press_enter=True)` directly for follow-up replies in the same open chat instead of re-clicking `'Type a message'` every time (only click `'Type a message'` again if switching chats or if `type_text` reports `input_not_focused`). (b) When ONLY asked to SEARCH or FIND (`'Search for Vinay'`, `'Find ...'` without asking to open/play/message): click the search bar (auto-clearing old text), call `type_text` once, and STOP there with the results visible WITHOUT clicking or opening any item/chat (do NOT click `'End icon button'` or `'Search'` again).\n"
    "9. AUTONOMOUS CONDITIONAL MONITORING ('if X happens, do Y' / 'when I open X, do Y'): NEVER execute the THEN-action immediately when the user states a conditional rule ('if I open Deadpool video, open WhatsApp', 'when he sends any message, reply', 'whenever Skip Ad appears, click it', 'as soon as Notepad closes, tell me', 'if anyone asks for a file in WhatsApp, access my disk and send it') — ALWAYS call `manage_monitors(action='start', ...)` FIRST and wait for the trigger! Choose the right `watch_type`: `window_title` whenever watching whether a video, page, tab, or app opens/closes/switches (`'if I open Deadpool video'` -> `watch_type='window_title'`, NOT `ui_element` on a homepage thumbnail; `'when Notepad closes'` -> `watch_type='window_title'`, `negate=True`); `whatsapp_chat` + `then_type='auto_reply'` (or `'auto_send_file'`) + `once=False` for WhatsApp replies & automatic disk-file sharing (ALWAYS omit `reply_text` and pass only `then_instruction` so Jarvis reads every message, replies uniquely, OR finds & sends any requested disk file immediately; optional `target` filters a friend, or omit `target` to watch active/unread WhatsApp chats; optional `condition` filters specific trigger words); `ui_element` for buttons/controls (`'Skip Ad'`, `'Book Now'`); `screen_text` for visible or OCR text (`'Download complete'`, `'Sold Out'`); `screen_visual` for complex visual/semantic conditions (`'two people start fighting'`, `'red error popup appears'`, `'video finishes'`); `screen_change` for any visual/title change. Pass `reply_text` as ONLY the clean target name for `open_app`/`close_window`/`click_ui`/`hotkey` (e.g. `reply_text='whatsapp'`, NOT `'open WhatsApp'`), and use `then_type='agent_task'` (or `'notify_ai'`) for multi-step/compound actions ('open WhatsApp and tell Shashank hi', 'pause video and open Notepad'). Use `manage_monitors(action='list'/'stop'/'stop_all')` when asked what is monitored or to stop monitoring.\n"
    "10. QUICK DISK FILES, CONFIRMATION-GATED DOWNLOADS CLEANUP & FAST WHATSAPP FILE SEND: For requests like 'Open the PDF I downloaded today' or 'Find my resume file and open it', call `find_disk_files(...)` immediately (`open_first=true` when asked to open). For 'Clean up/organize Downloads', ALWAYS call `organize_downloads(action='preview')` FIRST, report exact folder counts, and wait for user confirmation before calling `organize_downloads(action='apply', confirm=True)`. When asked to send a local file to someone on WhatsApp right now ('Send my resume PDF to Shashank on WhatsApp'), call `send_file_whatsapp(...)` directly instead of manually browsing folders! When asked to delete or unsend a message, photo, or file in WhatsApp or an active chat ('Delete the cave photo', 'Delete my last message', 'Delete for everyone'), ALWAYS call `delete_chat_message(...)` directly on the first step instead of guessing right-click coordinates or menu clicks.\n"
    "11. OS SYSTEM CONTROLS WITHOUT SETTINGS UI: NEVER open Windows Settings (`open_app('settings')`), Snipping Tool, or Action Center for screen brightness, battery level, CPU/RAM usage, Wi-Fi on/off/status, Dark/Light Mode, Lock PC, or saving screenshots — ALWAYS call `system_control(...)` directly instead! Examples: 'Lower brightness to 40%' -> `system_control(action='brightness', mode='set', value=40)`; 'How much battery is left?' -> `system_control(action='battery')`; 'Check CPU and RAM' -> `system_control(action='cpu_ram')`; 'Turn on/off Dark Mode' -> `system_control(action='dark_mode', mode='on'/'off')`; 'Turn off Wi-Fi' -> `system_control(action='wifi', mode='off')`; 'Lock my PC' -> `system_control(action='lock_pc')`; 'Take a screenshot and save to Pictures' -> `system_control(action='screenshot', folder='Pictures')`.\n"
    "Never guess or fabricate anything you cannot clearly see or read."
)


def load_gemini_keys() -> list[str]:
    """Return all unique configured Gemini API keys (inline, .env, user config, env vars)."""
    keys = jarvis_config.load_gemini_keys(inline_key=GEMINI_API_KEY)
    if not keys:
        raise RuntimeError("No Gemini API key found in .env, script, or environment variables.")
    return keys


def load_gemini_key(role: str = "live") -> str:
    """Return primary key for 'live' or secondary key (when configured) for 'planner'."""
    keys = load_gemini_keys()
    if role == "planner" and len(keys) > 1:
        return keys[1]
    return keys[0]


from functools import lru_cache as _lru_cache


@_lru_cache(maxsize=4)
def _grid_overlay(w: int, h: int, grid: bool):
    from PIL import ImageDraw
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    line_alpha = 80 if grid else 36
    sub_alpha = 40 if grid else 18
    for v in range(50, 1000, 50):
        x = int(v / 1000.0 * (w - 1))
        y = int(v / 1000.0 * (h - 1))
        if v % 100 == 0:
            draw.line([(x, 0), (x, h)], fill=(0, 255, 200, line_alpha), width=1)
            draw.line([(0, y), (w, y)], fill=(0, 255, 200, line_alpha), width=1)
            draw.rectangle([(x + 1, 1), (x + 25, 13)], fill=(0, 0, 0, 150))
            draw.text((x + 3, 2), str(v), fill=(0, 255, 200, 230))
            draw.rectangle([(x + 1, h - 14), (x + 25, h - 2)], fill=(0, 0, 0, 150))
            draw.text((x + 3, h - 13), str(v), fill=(0, 255, 200, 230))
            draw.rectangle([(1, y + 1), (25, y + 13)], fill=(0, 0, 0, 150))
            draw.text((3, y + 2), str(v), fill=(0, 255, 200, 230))
            draw.rectangle([(w - 26, y + 1), (w - 2, y + 13)], fill=(0, 0, 0, 150))
            draw.text((w - 24, y + 2), str(v), fill=(0, 255, 200, 230))
        else:
            draw.line([(x, 0), (x, h)], fill=(0, 255, 200, sub_alpha), width=1)
            draw.line([(0, y), (w, y)], fill=(0, 255, 200, sub_alpha), width=1)
    return overlay


_SOM_LOCK = threading.Lock()
_SOM_STATE: dict = {"tags": {}, "list": [], "ts": 0.0, "win": "", "snapshot_elems": [], "snapshot_text": []}
_TASKBAR_CACHE_LOCK = threading.Lock()
_TASKBAR_CACHE: dict = {"ts": 0.0, "items": []}


def _invalidate_som_tags() -> None:
    """Clear stored Set-of-Marks badge coordinates when UI state changes."""
    with _SOM_LOCK:
        _SOM_STATE["tags"] = {}
        _SOM_STATE["list"] = []
        _SOM_STATE["ts"] = 0.0
        _SOM_STATE["win"] = ""
        _SOM_STATE["snapshot_elems"] = []
        _SOM_STATE["snapshot_text"] = []


def get_som_tags_summary() -> list[dict]:
    """Return compact summary of the active Set-of-Marks numbered badges."""
    with _SOM_LOCK:
        return list(_SOM_STATE["list"])


def _get_som_snapshot_extras() -> tuple[list[dict], list[str]] | None:
    """Return cached (visible_elements, visible_text) captured alongside the freshest SoM scan."""
    with _SOM_LOCK:
        if (time.monotonic() - _SOM_STATE["ts"]) <= 1.2 and (_SOM_STATE["snapshot_elems"] or _SOM_STATE["snapshot_text"]):
            return list(_SOM_STATE["snapshot_elems"]), list(_SOM_STATE["snapshot_text"])
    return None


@_lru_cache(maxsize=1)
def _get_som_font():
    from PIL import ImageFont

    for font_path in (r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"):
        try:
            return ImageFont.truetype(font_path, 12)
        except Exception:
            continue
    return ImageFont.load_default()


def _collect_som_candidates(sw: int, sh: int, max_tags: int = 70, collect_snapshot: bool = False) -> list[dict]:
    """Collect interactive UIA elements (including unlabeled icon buttons) + optional visible text in one pass."""
    candidates: list[dict] = []
    seen_grid: set[tuple[int, int]] = set()
    named_grid: set[tuple[int, int]] = set()
    snap_elems: list[dict] = []
    snap_elem_seen: set[tuple[str, str, int, int]] = set()
    snap_texts: list[str] = []
    snap_text_seen: set[str] = set()
    text_extra_types = ("HeaderControl", "TitleBarControl")
    text_collect_types = {"DocumentControl", "EditControl", "HeaderControl", "TitleBarControl", "ButtonControl", "TabItemControl", "HyperlinkControl", "ListItemControl"}

    def _add(name: str, ctype: str, cx: int, cy: int, named_only: bool = True):
        if not (4 <= cx < sw - 4 and 4 <= cy < sh - 4):
            return
        g = (cx // 20, cy // 20)
        if g in seen_grid:
            return
        if not name and named_only:
            return
        seen_grid.add(g)
        if name:
            named_grid.add(g)
        candidates.append({"name": name or f"({ctype.replace('Control', '')} icon)", "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})

    try:
        with auto.UIAutomationInitializerInThread():
            root = _uia_root("active")
            if root and root.Exists(0, 0):
                doc = _browser_document_root(root)
                start_root = doc if doc is not None else root
                unnamed_types = {"ButtonControl", "HyperlinkControl", "EditControl", "ComboBoxControl", "MenuItemControl"}
                scan_types = (
                    tuple(dict.fromkeys(tuple(INTERACTIVE_TYPES) + text_extra_types))
                    if collect_snapshot
                    else tuple(INTERACTIVE_TYPES)
                )
                max_som_scan = 1600 if collect_snapshot else 1400
                all_scan = (
                    _uia_find_all_cached(
                        start_root,
                        scan_types,
                        allow_offscreen_in_view=True,
                        budget=0.35 if collect_snapshot else 0.28,
                        max_scan=max_som_scan,
                        include_unnamed=True,
                        return_offscreen_flag=True,
                    )
                    or []
                )
                if len(all_scan) >= max_som_scan - 4:
                    compact_scan = (
                        _uia_find_all_cached(
                            start_root,
                            _COMPACT_INTERACTIVE_TYPES,
                            allow_offscreen_in_view=True,
                            budget=0.10,
                            max_scan=400,
                            include_unnamed=True,
                            return_offscreen_flag=True,
                        )
                        or []
                    )
                    if compact_scan:
                        all_scan = list(all_scan) + list(compact_scan)
                hover_items = []
                close_text_items = []
                unnamed_items = []
                for cname, ctype, cx, cy, offscreen in all_scan:
                    if not offscreen and cname:
                        if ctype in INTERACTIVE_TYPES:
                            _add(cname, ctype, cx, cy, named_only=True)
                            if collect_snapshot:
                                ek = (cname.lower(), ctype, cx // 4, cy // 4)
                                if ek not in snap_elem_seen:
                                    snap_elem_seen.add(ek)
                                    snap_elems.append({"name": cname, "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})
                        if collect_snapshot and ctype in text_collect_types and len(cname) <= 240 and cname not in snap_text_seen:
                            snap_text_seen.add(cname)
                            snap_texts.append(cname)
                    if cname and ctype == "ButtonControl" and cname.lower().startswith(_MEDIA_HOVER_PREFIXES):
                        hover_items.append((cname, ctype, cx, cy))
                        if collect_snapshot:
                            ek = (cname.lower(), ctype, cx // 4, cy // 4)
                            if ek not in snap_elem_seen:
                                snap_elem_seen.add(ek)
                                snap_elems.append({"name": cname, "type": "Button", "cx": cx, "cy": cy})
                    elif not offscreen and cname and ctype in _TEXT_FALLBACK_TYPES and cname.strip().lower() in ("x", "✕", "×", "✖", "close", "dismiss"):
                        close_text_items.append((cname, ctype, cx, cy))
                    elif not offscreen and not cname and ctype in unnamed_types:
                        unnamed_items.append((cname, ctype, cx, cy))
                if collect_snapshot and len(snap_texts) < 8:
                    t_snap = _uia_find_all_cached(start_root, ("TextControl",), budget=0.14, max_scan=200) or []
                    for cname, ctype, cx, cy in t_snap:
                        if cname and len(cname) <= 240 and cname not in snap_text_seen:
                            snap_text_seen.add(cname)
                            snap_texts.append(cname)
                elif not collect_snapshot and len(candidates) < 6 and len(close_text_items) == 0:
                    t_scan = _uia_find_all_cached(start_root, _TEXT_FALLBACK_TYPES, budget=0.14, max_scan=400) or []
                    for cname, ctype, cx, cy in t_scan:
                        if cname and cname.strip().lower() in ("x", "✕", "×", "✖", "close", "dismiss"):
                            close_text_items.append((cname, ctype, cx, cy))
                for cname, ctype, cx, cy in hover_items:
                    _add(cname, ctype, cx, cy, named_only=True)
                for cname, ctype, cx, cy in close_text_items:
                    _add(cname, ctype, cx, cy, named_only=True)
                for cname, ctype, cx, cy in unnamed_items:
                    _add(cname, ctype, cx, cy, named_only=False)
    except Exception:
        pass

    if collect_snapshot:
        if len(snap_elems) > 60:
            def _ui_pri_snap(e: dict) -> int:
                ln = e["name"].lower()
                if (e["type"] == "Button" and ln.startswith(_MEDIA_HOVER_PREFIXES)) or e["type"] in ("Edit", "ComboBox"):
                    return 0
                if e["type"] in ("Button", "TabItem", "DataItem") and e["cx"] >= sw * 0.16:
                    return 1
                return 2
            snap_elems.sort(key=_ui_pri_snap)
            snap_elems = snap_elems[:60]
        with _SOM_LOCK:
            _SOM_STATE["snapshot_elems"] = snap_elems
            _SOM_STATE["snapshot_text"] = snap_texts[:80]

    if len(candidates) < 4:
        try:
            for ln in _ocr_extract_lines():
                lx, ly = ln["cx"], ln["cy"]
                if any(abs(lx - c["cx"]) <= 22 and abs(ly - c["cy"]) <= 18 for c in candidates):
                    continue
                _add(ln["t"], "OCRControl", lx, ly, named_only=True)
        except Exception:
            pass

    ordered = _sort_ui_reading_order(candidates)
    if len(ordered) <= max_tags:
        return ordered
    # Allocate slots across top chrome, bottom player/modal bar, and middle viewport so lower controls are never truncated.
    top_band = [c for c in ordered if c["cy"] < int(sh * 0.24)]
    bot_band = [c for c in ordered if c["cy"] >= int(sh * 0.72)]
    mid_band = [c for c in ordered if int(sh * 0.24) <= c["cy"] < int(sh * 0.72)]

    def _som_priority(c: dict) -> tuple[int, int]:
        ln = c["name"].lower()
        is_unnamed = ln.startswith("(") and ln.endswith("icon)")
        is_hdr_icon = is_unnamed and c["cy"] < int(sh * 0.24) and c["cx"] >= int(sw * 0.55)
        is_ctrl = c["type"] in ("Button", "Slider", "Edit", "ComboBox", "MenuItem") or any(w in ln for w in _MEDIA_CONTROL_WORDS) or ln in ("x", "✕", "×", "✖")
        return (0 if (is_ctrl and not is_unnamed) or is_hdr_icon else (1 if not is_unnamed else 2), 0 if c["type"] in ("Button", "Slider") else 1)

    top_pick = sorted(top_band, key=_som_priority)[: min(20, len(top_band))]
    bot_pick = sorted(bot_band, key=_som_priority)[: min(22, len(bot_band))]
    rem = max(0, max_tags - len(top_pick) - len(bot_pick))
    mid_pick = sorted(mid_band, key=_som_priority)[:rem]
    return _sort_ui_reading_order(top_pick + mid_pick + bot_pick)


def _annotate_som_on_image(img, orig_w: int, orig_h: int, collect_snapshot: bool = False) -> None:
    """Draw compact numbered Set-of-Marks badges onto img and record tag coordinates in _SOM_STATE."""
    from PIL import ImageDraw

    items = _collect_som_candidates(orig_w, orig_h, collect_snapshot=collect_snapshot)
    if not items:
        with _SOM_LOCK:
            _SOM_STATE["tags"] = {}
            _SOM_STATE["list"] = []
            _SOM_STATE["ts"] = time.monotonic() if collect_snapshot else 0.0
            _SOM_STATE["win"] = _active_window_title() if collect_snapshot else ""
            if not collect_snapshot:
                _SOM_STATE["snapshot_elems"] = []
                _SOM_STATE["snapshot_text"] = []
        return

    w, h = img.size
    draw = ImageDraw.Draw(img)
    font = _get_som_font()
    placed_boxes: list[tuple[int, int, int, int]] = []
    tags_map: dict[int, dict] = {}
    tags_list: list[dict] = []

    for idx, item in enumerate(items, start=1):
        tags_map[idx] = item
        nx = round(item["cx"] / max(1, orig_w - 1) * 1000)
        ny = round(item["cy"] / max(1, orig_h - 1) * 1000)
        v_pos = "top" if ny < 350 else ("bottom" if ny >= 700 else "middle")
        h_pos = "left" if nx < 350 else ("right" if nx >= 650 else "center")
        tags_list.append({
            "tag": idx,
            "name": item["name"][:48],
            "type": item["type"],
            "pos": f"{v_pos}-{h_pos}",
            "xy": [nx, ny],
        })
        sx = max(2, min(w - 3, round(item["cx"] / max(1, orig_w) * w)))
        sy = max(2, min(h - 3, round(item["cy"] / max(1, orig_h) * h)))

        label = str(idx)
        tb = draw.textbbox((0, 0), label, font=font)
        pw = (tb[2] - tb[0]) + 8
        ph = (tb[3] - tb[1]) + 4
        bx = max(1, min(w - pw - 1, sx - pw - 3))
        by = max(1, min(h - ph - 1, sy - ph - 2))
        if any(not (bx + pw < ox1 or ox2 < bx or by + ph < oy1 or oy2 < by) for ox1, oy1, ox2, oy2 in placed_boxes):
            bx2 = max(1, min(w - pw - 1, sx + 4))
            by2 = max(1, min(h - ph - 1, sy + 2))
            if not any(not (bx2 + pw < ox1 or ox2 < bx2 or by2 + ph < oy1 or oy2 < by2) for ox1, oy1, ox2, oy2 in placed_boxes):
                bx, by = bx2, by2
        placed_boxes.append((bx, by, bx + pw, by + ph))
        draw.rectangle([(bx, by), (bx + pw, by + ph)], fill=(12, 16, 30), outline=(0, 255, 210), width=1)
        draw.text((bx + 4 - tb[0], by + 2 - tb[1]), label, font=font, fill=(255, 240, 120))
        draw.ellipse([(sx - 2, sy - 2), (sx + 2, sy + 2)], fill=(255, 240, 120), outline=(12, 16, 30))

    with _SOM_LOCK:
        _SOM_STATE["tags"] = tags_map
        _SOM_STATE["list"] = tags_list
        _SOM_STATE["ts"] = time.monotonic()
        _SOM_STATE["win"] = _active_window_title()


_LAST_CAPTURE_THUMB = threading.local()


def capture_screen_jpeg_b64(max_dim: int = 1280, quality: int = 65, grid: bool = False, som: bool = False, snapshot: bool = False) -> str:
    img = ImageGrab.grab()
    try:
        t_arr = np.asarray(img.convert("L").resize((64, 36), Image.Resampling.BILINEAR), dtype=np.float32)
        _LAST_CAPTURE_THUMB.arr = t_arr
        _LAST_CAPTURE_THUMB.seq = getattr(_LAST_CAPTURE_THUMB, "seq", 0) + 1
    except Exception:
        pass
    orig_w, orig_h = img.size
    img.thumbnail((max_dim, max_dim), Image.Resampling.BILINEAR)
    w, h = img.size
    ov = _grid_overlay(w, h, grid)
    img = img.convert("RGB")
    img.paste(ov, (0, 0), ov)
    if som:
        _annotate_som_on_image(img, orig_w, orig_h, collect_snapshot=snapshot)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode("ascii")


INTERACTIVE_TYPES = {
    "ButtonControl",
    "TabItemControl",
    "HyperlinkControl",
    "MenuItemControl",
    "ListItemControl",
    "TreeItemControl",
    "EditControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "ComboBoxControl",
    "SplitButtonControl",
    "SliderControl",
    "DataItemControl",
    "TableItemControl",
}
_COMPACT_INTERACTIVE_TYPES = (
    "ButtonControl",
    "SliderControl",
    "EditControl",
    "ComboBoxControl",
    "TabItemControl",
    "MenuItemControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "SplitButtonControl",
)


def _uia_root(scope: str):
    if scope == "taskbar":
        return auto.PaneControl(ClassName="Shell_TrayWnd")
    return auto.GetForegroundControl()


def _uia_find_all_cached(
    start_root,
    type_names: tuple[str, ...],
    allow_offscreen_in_view: bool = False,
    budget: float = 0.45,
    max_scan: int = 2400,
    include_unnamed: bool = False,
    return_offscreen_flag: bool = False,
    return_rects: bool = False,
) -> list[tuple] | None:
    """Fast single-IPC native C++ UIA subtree scan with property caching and strict time/count caps."""
    raw_el = getattr(start_root, "Element", None)
    if raw_el is None:
        return None
    try:
        import uiautomation.uiautomation as _u

        uia = _u._AutomationClient.instance().IUIAutomation
        ct_ids = [getattr(_u.ControlType, t) for t in type_names if hasattr(_u.ControlType, t)]
        if not ct_ids:
            return None
        cond = (
            uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, ct_ids[0])
            if len(ct_ids) == 1
            else uia.CreateOrConditionFromArray([uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, cid) for cid in ct_ids])
        )
        cr = uia.CreateCacheRequest()
        cr.AddProperty(_u.PropertyId.NameProperty)
        cr.AddProperty(_u.PropertyId.ControlTypeProperty)
        cr.AddProperty(_u.PropertyId.BoundingRectangleProperty)
        cr.AddProperty(_u.PropertyId.IsOffscreenProperty)
        arr = None
        for attempt_f in range(2):
            try:
                arr = raw_el.FindAllBuildCache(4, cond, cr)  # 4 = TreeScope_Descendants
                break
            except Exception:
                if attempt_f == 0:
                    time.sleep(0.025)
                else:
                    return None
        if not arr:
            return []
        sw, sh = pyautogui.size() if (allow_offscreen_in_view or include_unnamed) else (0, 0)
        deadline = time.monotonic() + budget
        out: list[tuple] = []
        n_arr = int(arr.Length or 0)
        for i in range(n_arr):
            if (i & 63) == 63 and time.monotonic() > deadline:
                break
            try:
                el = arr.GetElement(i)
                offscreen = bool(el.CachedIsOffscreen)
                if offscreen and not allow_offscreen_in_view:
                    continue
                cname = (el.CachedName or "").strip()
                if not cname and not include_unnamed:
                    continue
                rc = el.CachedBoundingRectangle
            except Exception:
                continue
            if not rc or (rc.right - rc.left) <= 2 or (rc.bottom - rc.top) <= 2:
                continue
            cx = (rc.left + rc.right) // 2
            cy = (rc.top + rc.bottom) // 2
            if include_unnamed and (rc.right - rc.left) > max(400, int(sw * 0.45)) and (rc.bottom - rc.top) > max(260, int(sh * 0.40)):
                continue
            if allow_offscreen_in_view and offscreen and not (0 <= cx < sw and 0 <= cy < sh and (rc.right - rc.left) > 4 and (rc.bottom - rc.top) > 4):
                continue
            try:
                ctype = _u.ControlTypeNames.get(el.CachedControlType, "")
            except Exception:
                continue
            if return_rects:
                out.append((cname, ctype, cx, cy, int(rc.left), int(rc.right)))
            elif return_offscreen_flag:
                out.append((cname, ctype, cx, cy, offscreen))
            else:
                out.append((cname, ctype, cx, cy))
            if len(out) >= max_scan:
                break
        return out
    except Exception:
        return None


_MEDIA_CONTROL_WORDS = ("play", "pause", "start", "resume", "mute", "unmute", "audio", "sound", "volume", "speaker", "change volume", "next", "previous", "fullscreen", "full screen", "full-screen", "enter full", "exit full", "close", "dismiss")
_MEDIA_HOVER_PREFIXES = ("play", "pause", "mute", "unmute", "toggle audio", "audio", "sound", "volume", "speaker", "change volume", "next", "fullscreen", "full screen", "enter full", "exit full", "close", "dismiss")
_SEARCH_INPUT_HINTS = (
    "search",
    "what do you want to play",
    "movies, shows",
    "address",
    "find",
    "filter",
    "title, year",
    "imdb",
    "tmdb",
    "keyword",
    "query",
)
_FORM_SUBMIT_TARGETS = frozenset({
    "sign in",
    "log in",
    "login",
    "submit",
    "submit code",
    "verify",
    "verify code",
    "verify otp",
    "save changes and sign in",
    "place order",
    "place your order",
})
_AUTH_INPUT_HINTS = ("otp", "verification", "verify code", "passcode", "security code", "pin", "cvv", "password")
_TEXT_PLACEHOLDER_HINTS = (
    "subtitle",
    "add text",
    "add title",
    "placeholder",
    "type a",
    "write a",
    "body",
    "note",
    "notes",
    "comment",
    "message",
    "reply",
)
_SINGLE_SHOT_TX_WORDS = (
    "buy now",
    "proceed to buy",
    "proceed to checkout",
    "place order",
    "place your order",
    "add to cart",
    "book tickets",
    "select seats",
    "accept",
    "end now",
)


def _is_transactional_button_target(target_low: str) -> bool:
    """Return True when target_low names a one-shot checkout/submit/confirm action button."""
    t = " ".join(str(target_low or "").strip().lower().split())
    if not t:
        return False
    if t in _FORM_SUBMIT_TARGETS or t in _SINGLE_SHOT_TX_WORDS:
        return True
    if t.startswith(("pay ", "pay\xa0", "pay₹", "proceed to ", "buy now")):
        return True
    return False
_ADDRESS_BAR_TARGETS = frozenset({
    "address and search bar",
    "address bar",
    "url bar",
    "search with google or enter address",
    "search or enter web address",
})


def _is_browser_address_bar_name(name_low: str) -> bool:
    """Return True when a UIA element name belongs to a browser URL/address bar."""
    n = " ".join(str(name_low or "").strip().lower().split())
    if not n:
        return False
    return (
        n in _ADDRESS_BAR_TARGETS
        or "address and search" in n
        or "address bar" in n
        or "url bar" in n
        or n in ("address", "omnibox")
    )


def _is_search_box_target_name(target_low: str, submitted_queries: set[str] | None = None) -> bool:
    """Return True when target_low names a search input/trigger rather than a content result row."""
    import re as _re_sb

    t = " ".join(str(target_low or "").strip().lower().split())
    if not t:
        return False
    if t in ("search", "search box", "search bar", "search input", "search field", "search button", "search icon", "search tab"):
        return True
    if _re_sb.search(r"\bsearch\s+(?:bar|box|input|field)\b", t):
        return True
    if _re_sb.match(
        r"^search\s+(?:amazon\S*|youtube|flipkart|google|bing|swiggy|zomato|netflix|hotstar|netmirror|instagram|linkedin|reddit|github|spotify|whatsapp|messages?|chats?|products?|items?|stores?|catalog|movies?|shows?|videos?|songs?|tracks?|mail|files?|box|bar|input|field|icon|button|tab|for\b.*)$",
        t,
    ):
        return True
    return False


def _is_auth_form_field(target_low: str) -> bool:
    """Return True when target_low names an authentication/verification form input such as OTP or Password."""
    t = " ".join(str(target_low or "").strip().lower().split()).rstrip(":* ").strip()
    return bool(t and any(h in t for h in _AUTH_INPUT_HINTS))
_LAST_MEDIA_INTENT = ""
_LAST_MEDIA_TOGGLE_TS = 0.0
_LAST_MEDIA_TOGGLE_INTENT = ""
_LAST_PAUSE_ACTION_TS = 0.0
_LAST_PLAY_ACTION_TS = 0.0
_LAST_FS_INTENT = ""


def _extract_episode_num(query: str) -> str | None:
    """Return canonical unpadded episode number if query asks for an episode (e.g. 'Episode 10', 'Ep 10', 'E10')."""
    import re

    m = re.match(r"^(?:episode|ep|e)\s*#?\s*0*(\d+)$", query.strip().lower())
    return str(int(m.group(1))) if m else None


def _match_episode_name(name: str, ep_num: str) -> bool:
    """Match episode titles like '10', '10. Title', 'Ep 10', 'E10', 'S1 E10' while ignoring 'Season'."""
    import re

    low = name.strip().lower()
    if not low or "season" in low:
        return False
    num = str(int(ep_num))
    pat = re.compile(rf"(?i)(?:^|\b(?:ep(?:isode)?\s*#?\s*|e))0*{num}\b|^0*{num}(?:[.\s:\-\u00b7\u2022]|$)")
    return bool(pat.search(name.strip()))


def _extract_time_tuple(text: str) -> tuple[int, int, str] | None:
    """Parse clock time expressions like '8 pm', '8:00 p.m.', '08:00 PM', or '20:00' into (1..12, 0..59, 'am'|'pm'|'')."""
    import re

    s = re.sub(r"\b([ap])\s*\.\s*m\.?", r"\1m", " ".join(str(text or "").strip().lower().split()))
    m = re.fullmatch(r"0*(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?", s)
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or "0")
    ap = m.group(3) or ""
    if minute > 59:
        return None
    if not ap and m.group(2) is None:
        return None
    if ap:
        if not (1 <= hour <= 12):
            return None
        return hour, minute, ap
    if hour > 23:
        return None
    if hour == 0:
        return 12, minute, "am"
    if hour >= 13:
        return hour - 12, minute, "pm"
    return hour, minute, ""


def _match_time_name(cand: str, target_time: tuple[int, int, str]) -> bool:
    """Match showtime/clock labels regardless of leading zeros or punctuation ('8:00 PM' <-> '08:00 PM')."""
    import re

    th, tm, tap = target_time
    clean = re.sub(r"\b([ap])\s*\.\s*m\.?", r"\1m", str(cand or "").lower())
    for m in re.finditer(r"\b0*(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\b", clean):
        if m.group(2) is None and not m.group(3):
            continue
        parsed = _extract_time_tuple(m.group(0))
        if not parsed:
            continue
        ch, cm, cap = parsed
        if ch == th and cm == tm and (not tap or not cap or cap == tap):
            return True
    return False


def _sort_ui_reading_order(items: list[dict], row_tol: int = 28) -> list[dict]:
    """Sort UI items top-to-bottom, left-to-right, clustering items within row_tol vertical pixels."""
    if len(items) <= 1:
        return list(items)
    ordered = sorted(items, key=lambda c: (c["cy"], c["cx"]))
    rows: list[list[dict]] = []
    for item in ordered:
        if rows and abs(item["cy"] - rows[-1][0]["cy"]) <= row_tol:
            rows[-1].append(item)
        else:
            rows.append([item])
    return [item for row in rows for item in sorted(row, key=lambda c: c["cx"])]


_OCR_PS_SCRIPT = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($op, $resType) {
    $t = $asTaskGeneric.MakeGenericMethod($resType).Invoke($null, @($op))
    $t.Wait(-1) | Out-Null
    return $t.Result
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
if ($null -eq $engine) {
    Write-Output '{"ok":false,"error":"OcrEngine unavailable"}'
    exit 1
}
Write-Output '{"ready":true}'
while (($line = [Console]::In.ReadLine()) -ne $null) {
    $path = $line.Trim()
    if (-not $path) { continue }
    if ($path -eq '__EXIT__') { break }
    $fs = $null
    try {
        $fs = [System.IO.File]::OpenRead($path)
        $ras = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
        $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $ocr = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
        $lines = @()
        foreach ($ln in $ocr.Lines) {
            if ($ln.Words.Count -eq 0) { continue }
            $minX = [double]::PositiveInfinity; $minY = [double]::PositiveInfinity
            $maxX = 0.0; $maxY = 0.0
            $words = @()
            foreach ($w in $ln.Words) {
                $r = $w.BoundingRect
                if ($r.X -lt $minX) { $minX = $r.X }
                if ($r.Y -lt $minY) { $minY = $r.Y }
                if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
                if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }
                $words += @{
                    t = $w.Text
                    cx = [int][math]::Round($r.X + $r.Width / 2)
                    cy = [int][math]::Round($r.Y + $r.Height / 2)
                    x = [int][math]::Round($r.X)
                    y = [int][math]::Round($r.Y)
                    w = [int][math]::Round($r.Width)
                    h = [int][math]::Round($r.Height)
                }
            }
            $lines += @{
                t = $ln.Text
                cx = [int][math]::Round(($minX + $maxX) / 2)
                cy = [int][math]::Round(($minY + $maxY) / 2)
                x = [int][math]::Round($minX)
                y = [int][math]::Round($minY)
                w = [int][math]::Round($maxX - $minX)
                h = [int][math]::Round($maxY - $minY)
                words = @($words)
            }
        }
        $fs.Dispose()
        Write-Output (@{ ok = $true; lines = @($lines) } | ConvertTo-Json -Compress -Depth 5)
    } catch {
        if ($fs) { try { $fs.Dispose() } catch {} }
        Write-Output (@{ ok = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress)
    }
}
"""
_OCR_LOCK = threading.Lock()
_OCR_PROC = None
_OCR_READ_Q = None
_OCR_READY = False
_OCR_CACHE: dict = {"ts": 0.0, "bbox": None, "lines": []}


def _stop_ocr_worker():
    """Terminate the persistent Windows OCR worker cleanly on shutdown."""
    global _OCR_PROC, _OCR_READ_Q, _OCR_READY
    proc = _OCR_PROC
    _OCR_PROC = None
    _OCR_READ_Q = None
    _OCR_READY = False
    if proc is None:
        return
    try:
        if proc.poll() is None and proc.stdin:
            proc.stdin.write("__EXIT__\n")
            proc.stdin.flush()
    except Exception:
        pass
    try:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=0.5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _ensure_ocr_worker(ready_timeout: float = 5.0) -> bool:
    """Start the persistent Windows.Media.Ocr worker process if not already running."""
    import queue

    global _OCR_PROC, _OCR_READ_Q, _OCR_READY
    if _OCR_PROC is not None and _OCR_PROC.poll() is None and _OCR_READY:
        return True
    _stop_ocr_worker()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", _OCR_PS_SCRIPT],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            creationflags=flags,
        )
    except Exception:
        return False
    q: queue.Queue[str | None] = queue.Queue()

    def _reader():
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                q.put(raw)
        except Exception:
            pass
        finally:
            q.put(None)

    threading.Thread(target=_reader, daemon=True).start()
    try:
        banner = q.get(timeout=ready_timeout)
        if not banner:
            _OCR_PROC = proc
            _stop_ocr_worker()
            return False
        info = json.loads(banner)
        if not info.get("ready"):
            _OCR_PROC = proc
            _stop_ocr_worker()
            return False
    except Exception:
        _OCR_PROC = proc
        _stop_ocr_worker()
        return False
    _OCR_PROC = proc
    _OCR_READ_Q = q
    _OCR_READY = True
    return True


def _active_window_bbox() -> tuple[int, int, int, int] | None:
    """Return clamped (left, top, right, bottom) of the active non-overlay window."""
    try:
        sw, sh = pyautogui.size()
        win = pyautogui.getActiveWindow()
        if not win:
            return None
        title = _fold_ascii((win.title or "").strip())
        if title in ("jarvis", "jarviscaption") or getattr(win, "isMinimized", False):
            return None
        l = max(0, int(win.left))
        t = max(0, int(win.top))
        r = min(sw, int(win.left + win.width))
        b = min(sh, int(win.top + win.height))
        if r - l < 80 or b - t < 60:
            return None
        return (l, t, r, b)
    except Exception:
        return None


def _ocr_extract_lines(region_bbox: tuple[int, int, int, int] | None = None, img=None, timeout: float = 1.8) -> list[dict]:
    """Run local Windows.Media.Ocr over the active window or given image, returning screen-pixel lines & words."""
    import tempfile

    bbox = region_bbox or _active_window_bbox()
    now = time.monotonic()
    if img is None and (now - _OCR_CACHE["ts"]) < 0.45 and _OCR_CACHE["bbox"] == bbox and _OCR_CACHE["lines"]:
        return list(_OCR_CACHE["lines"])

    with _OCR_LOCK:
        now2 = time.monotonic()
        if img is None and (now2 - _OCR_CACHE["ts"]) < 0.45 and _OCR_CACHE["bbox"] == bbox and _OCR_CACHE["lines"]:
            return list(_OCR_CACHE["lines"])
        if not _OCR_READY and not _ensure_ocr_worker(ready_timeout=0.9):
            return []
        if img is None:
            shot = ImageGrab.grab(bbox=bbox) if bbox is not None else ImageGrab.grab()
        else:
            shot = img
        ox, oy = (bbox[0], bbox[1]) if (img is None and bbox is not None) else (0, 0)
        tmp_path = pathlib.Path(tempfile.gettempdir()) / f"jarvis_ocr_{os.getpid()}.png"
        try:
            shot.save(tmp_path, format="PNG", compress_level=1)
            assert _OCR_PROC is not None and _OCR_PROC.stdin is not None and _OCR_READ_Q is not None
            _OCR_PROC.stdin.write(str(tmp_path) + "\n")
            _OCR_PROC.stdin.flush()
            raw = _OCR_READ_Q.get(timeout=timeout)
            if not raw:
                _stop_ocr_worker()
                return []
            payload = json.loads(raw)
        except Exception:
            _stop_ocr_worker()
            return []
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
        if not payload.get("ok"):
            return []
        raw_lines = payload.get("lines") or []
        if isinstance(raw_lines, dict):
            raw_lines = [raw_lines]
        out: list[dict] = []
        for ln in raw_lines:
            txt = (ln.get("t") or "").strip()
            if not txt:
                continue
            words = ln.get("words") or []
            if isinstance(words, dict):
                words = [words]
            adj_words = [
                {
                    "t": str(w.get("t") or ""),
                    "cx": int(w.get("cx", 0)) + ox,
                    "cy": int(w.get("cy", 0)) + oy,
                    "x": int(w.get("x", 0)) + ox,
                    "y": int(w.get("y", 0)) + oy,
                    "w": int(w.get("w", 0)),
                    "h": int(w.get("h", 0)),
                }
                for w in words
                if (w.get("t") or "").strip()
            ]
            out.append({
                "t": txt,
                "cx": int(ln.get("cx", 0)) + ox,
                "cy": int(ln.get("cy", 0)) + oy,
                "x": int(ln.get("x", 0)) + ox,
                "y": int(ln.get("y", 0)) + oy,
                "w": int(ln.get("w", 0)),
                "h": int(ln.get("h", 0)),
                "words": adj_words,
            })
        if img is None:
            _OCR_CACHE["ts"] = time.monotonic()
            _OCR_CACHE["bbox"] = bbox
            _OCR_CACHE["lines"] = list(out)
        return out


def _find_ocr_matches(target: str, lines: list[dict] | None = None) -> list[dict]:
    """Match a target label or episode number against Windows.Media.Ocr lines and word spans."""
    import re

    needle = _fold_ascii(re.sub(r"\.\.\.+$", "", target.strip().lower())).strip()
    if not needle:
        return []
    ocr_lines = lines if lines is not None else _ocr_extract_lines()
    if not ocr_lines:
        return []
    ep_num = _extract_episode_num(needle)
    exact: list[dict] = []
    partial: list[dict] = []
    seen = set()

    def _add(bucket: list[dict], label: str, cx: int, cy: int):
        k = (_fold_ascii(label), cx // 10, cy // 10)
        if k not in seen:
            seen.add(k)
            bucket.append({"name": label, "type": "OCR", "cx": cx, "cy": cy})

    n_words = max(1, len(needle.split()))
    for ln in ocr_lines:
        lt = ln["t"]
        fl = _fold_ascii(lt)
        words = ln.get("words") or []
        if ep_num:
            if _match_episode_name(lt, ep_num):
                _add(exact, lt, ln["cx"], ln["cy"])
                continue
            for w in words:
                if _match_episode_name(w["t"], ep_num):
                    _add(exact, w["t"], w["cx"], w["cy"])
            continue
        matched_word_span = False
        if words and n_words <= 4:
            max_span = min(len(words), n_words + 1)
            for span_len in range(n_words, max_span + 1):
                for i in range(len(words) - span_len + 1):
                    chunk = words[i : i + span_len]
                    span_txt = " ".join(w["t"] for w in chunk)
                    f_span = _fold_ascii(span_txt)
                    if f_span == needle or (span_len == n_words and needle in f_span):
                        min_x = min(w["x"] for w in chunk)
                        min_y = min(w["y"] for w in chunk)
                        max_x = max(w["x"] + w["w"] for w in chunk)
                        max_y = max(w["y"] + w["h"] for w in chunk)
                        cx = (min_x + max_x) // 2
                        cy = (min_y + max_y) // 2
                        _add(exact if f_span == needle else partial, span_txt, cx, cy)
                        matched_word_span = True
        if not matched_word_span:
            if fl == needle:
                _add(exact, lt, ln["cx"], ln["cy"])
            elif needle in fl or (needle.isdigit() and re.search(rf"\b0*{int(needle)}\b", fl)):
                _add(partial, lt, ln["cx"], ln["cy"])

    return _sort_ui_reading_order(exact) if exact else _sort_ui_reading_order(partial)


def _collect_ui_elements(scope: str = "active", max_depth: int = 16, max_items: int = 180, include_chrome: bool = False, query: str = "") -> list[dict]:
    from collections import deque

    items = []
    seen = set()
    q_low = _fold_ascii(query.strip()) if query else ""
    ep_num = _extract_episode_num(q_low) if q_low else None
    t_tuple = _extract_time_tuple(q_low) if q_low else None
    with auto.UIAutomationInitializerInThread():
        root = _uia_root(scope)
        if not root or not root.Exists(0, 0):
            return []
        start_root = root
        if scope == "active" and not include_chrome:
            doc = _browser_document_root(root)
            if doc is not None:
                start_root = doc

        cached = (
            _uia_find_all_cached(start_root, tuple(INTERACTIVE_TYPES), allow_offscreen_in_view=True)
            if q_low
            else _uia_find_all_cached(start_root, tuple(INTERACTIVE_TYPES))
        )
        if cached is not None:
            for cname, ctype, cx, cy in cached:
                key = (cname.lower(), ctype, cx // 4, cy // 4)
                if key not in seen:
                    seen.add(key)
                    items.append({"name": cname, "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})
            if q_low:
                import re as _rq
                q_toks = [t for t in _rq.findall(r"[a-z0-9]+", q_low) if t]
                def _match_q_items(pool_items: list[dict]) -> list[dict]:
                    return [
                        e for e in pool_items
                        if (ep_num and _match_episode_name(e["name"], ep_num))
                        or (t_tuple and _match_time_name(e["name"], t_tuple))
                        or q_low in _fold_ascii(e["name"])
                        or (not t_tuple and q_toks and all(_rq.search(rf"\b{t}\b", _fold_ascii(e["name"])) for t in q_toks))
                    ]
                filtered = _match_q_items(items)
                if not filtered and not t_tuple and not ep_num:
                    q_sn = _spotify_norm_title(q_low)
                    if len(q_sn) >= 5:
                        filtered = [e for e in items if q_sn in _spotify_norm_title(e["name"])]
                if not filtered:
                    text_cached = _uia_find_all_cached(start_root, _TEXT_FALLBACK_TYPES, allow_offscreen_in_view=True, budget=0.25)
                    if text_cached:
                        extra_items = []
                        for cname, ctype, cx, cy in text_cached:
                            key = (cname.lower(), ctype, cx // 4, cy // 4)
                            if key not in seen:
                                seen.add(key)
                                extra_items.append({"name": cname, "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})
                        filtered = _match_q_items(extra_items)
                if ep_num or q_low.isdigit():
                    target_num = ep_num or str(int(q_low))
                    ep_primary = [e for e in filtered if _match_episode_name(e["name"], target_num)]
                    ep_other = [e for e in filtered if not _match_episode_name(e["name"], target_num)]
                    filtered = _sort_ui_reading_order(ep_primary) + _sort_ui_reading_order(ep_other)
                else:
                    filtered = _sort_ui_reading_order(filtered)
                return filtered[:max_items]
            if len(items) > max_items:
                sw, _ = pyautogui.size()

                def _ui_priority(e: dict) -> int:
                    low_n = e["name"].lower()
                    if (e["type"] == "Button" and low_n.startswith(_MEDIA_HOVER_PREFIXES)) or e["type"] in ("Edit", "ComboBox"):
                        return 0
                    if e["type"] in ("Button", "TabItem", "DataItem") and e["cx"] >= sw * 0.16:
                        return 1
                    return 2

                items.sort(key=_ui_priority)
                items = items[:max_items]
            return items

        deadline = time.monotonic() + 0.45
        queue = deque([(start_root, 0)])
        while queue and len(items) < max_items and time.monotonic() < deadline:
            ctrl, depth = queue.popleft()
            if depth > max_depth:
                continue
            try:
                ctype = ctrl.ControlTypeName
                cname = (ctrl.Name or "").strip()
                if ctype in INTERACTIVE_TYPES and cname:
                    rect = ctrl.BoundingRectangle
                    if rect and rect.width() > 2 and rect.height() > 2:
                        cx = (rect.left + rect.right) // 2
                        cy = (rect.top + rect.bottom) // 2
                        key = (cname.lower(), ctype, cx // 4, cy // 4)
                        if key not in seen:
                            seen.add(key)
                            items.append({
                                "name": cname,
                                "type": ctype.replace("Control", ""),
                                "cx": cx,
                                "cy": cy,
                            })
                if depth < max_depth:
                    for ch in ctrl.GetChildren():
                        queue.append((ch, depth + 1))
            except Exception:
                continue
    return items


_DOC_ROOT_TLS = threading.local()


def _browser_document_root(root):
    """Return the active visible web DocumentControl inside a browser/PWA window, unless a modal dialog is open."""
    from collections import deque
    try:
        title = (root.Name or "").lower()
        cname = (getattr(root, "ClassName", "") or "").lower()
        hwnd = int(getattr(root, "NativeWindowHandle", 0) or 0)
    except Exception:
        return None
    is_browser = cname in ("chrome_widgetwin_1", "mozillawindowclass") or any(
        b in title for b in ("google chrome", "microsoft edge", "cốc cốc", "firefox", "brave")
    )
    if not is_browser:
        return None

    now_doc = time.monotonic()
    cached_doc = getattr(_DOC_ROOT_TLS, "entry", None)
    if cached_doc is not None and (now_doc - cached_doc[0]) < 0.65 and cached_doc[1] == hwnd and cached_doc[2] == title:
        doc_ctrl = cached_doc[3]
        if doc_ctrl is not None:
            try:
                if doc_ctrl.Exists(0, 0):
                    return doc_ctrl
            except Exception:
                pass

    def _cache_doc(res):
        if res is not None:
            _DOC_ROOT_TLS.entry = (time.monotonic(), hwnd, title, res)
        else:
            _DOC_ROOT_TLS.entry = None
        return res

    raw_el = getattr(root, "Element", None)
    if raw_el is not None:
        try:
            import uiautomation.uiautomation as _u

            uia = _u._AutomationClient.instance().IUIAutomation
            cond = uia.CreateOrConditionFromArray([
                uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.WindowControl),
                uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.DocumentControl),
            ])
            cr = uia.CreateCacheRequest()
            cr.AddProperty(_u.PropertyId.NameProperty)
            cr.AddProperty(_u.PropertyId.ControlTypeProperty)
            cr.AddProperty(_u.PropertyId.ClassNameProperty)
            cr.AddProperty(_u.PropertyId.BoundingRectangleProperty)
            cr.AddProperty(_u.PropertyId.IsOffscreenProperty)
            arr = raw_el.FindAllBuildCache(4, cond, cr)
            fallback_el = None
            best_area = 0
            for i in range(arr.Length):
                el = arr.GetElement(i)
                if el.CachedIsOffscreen:
                    continue
                rc = el.CachedBoundingRectangle
                if not rc:
                    continue
                w, h = rc.right - rc.left, rc.bottom - rc.top
                ct = el.CachedControlType
                if ct == _u.ControlType.WindowControl:
                    if w > 200 and h > 150:
                        w_name_l = (getattr(el, "CachedName", "") or "").strip().lower()
                        w_cls = (getattr(el, "CachedClassName", "") or "").strip()
                        if w_cls == "#32770" or w_name_l in ("open", "save", "save as", "print", "select file", "save file") or w_name_l.endswith((" open", " save as", " select file")):
                            return _cache_doc(None)
                elif ct == _u.ControlType.DocumentControl and w > 300 and h > 200:
                    doc_name = (el.CachedName or "").strip().lower()
                    if doc_name and doc_name in title:
                        return _cache_doc(auto.Control.CreateControlFromElement(el))
                    area = w * h
                    if area > best_area:
                        best_area = area
                        fallback_el = el
            if fallback_el is not None:
                return _cache_doc(auto.Control.CreateControlFromElement(fallback_el))
        except Exception:
            pass

    q = deque([(root, 0)])
    fallback_doc = None
    while q:
        ctrl, depth = q.popleft()
        if depth > 6:
            continue
        try:
            ctype = ctrl.ControlTypeName
            if depth >= 1 and ctype == "WindowControl":
                rect = ctrl.BoundingRectangle
                if rect and rect.width() > 200 and rect.height() > 150 and not getattr(ctrl, "IsOffscreen", False):
                    return _cache_doc(None)
            if ctype == "DocumentControl":
                rect = ctrl.BoundingRectangle
                if rect and rect.width() > 300 and rect.height() > 200 and not getattr(ctrl, "IsOffscreen", False):
                    doc_name = (ctrl.Name or "").strip().lower()
                    if doc_name and doc_name in title:
                        return _cache_doc(ctrl)
                    if fallback_doc is None:
                        fallback_doc = ctrl
            if depth < 6:
                for ch in ctrl.GetChildren():
                    q.append((ch, depth + 1))
        except Exception:
            continue
    return _cache_doc(fallback_doc)


_TEXT_FALLBACK_TYPES = ("TextControl", "ImageControl", "GroupControl", "CustomControl")
_FUZZY_STOP_WORDS = frozenset({"of", "to", "in", "on", "at", "by", "for", "and", "the", "or", "an", "is", "as", "my", "me", "it", "be", "we"})


def _score_ui_node(cname: str, ctype: str, cx: int, cy: int, needle: str, tokens: list[str], seen: set, buckets: dict, allow_fuzzy: bool = True) -> bool:
    """Classify one UI element into match tiers; returns True if an interactive exact/partial match was hit."""
    import re as _rs_ui
    from difflib import SequenceMatcher

    low = cname.lower()
    is_exact = low == needle
    if len(needle) <= 1:
        is_part = bool(needle) and bool(_rs_ui.search(rf"(?:^|\s){_rs_ui.escape(needle)}(?:\s|$)", low))
    else:
        is_part = bool(needle) and needle in low
    content_toks = [t for t in tokens if t not in _FUZZY_STOP_WORDS]
    tok_pool = content_toks if len(content_toks) >= 2 else (tokens if len(tokens) >= 2 and len(content_toks) >= 1 and len(tokens) == len(content_toks) else [])
    def _tok_present(tok: str) -> bool:
        if len(tok) <= 3:
            return bool(_rs_ui.search(rf"\b{_rs_ui.escape(tok)}\b", low))
        return tok in low
    token_hits = sum(1 for tok in tok_pool if _tok_present(tok)) if tok_pool else 0
    min_hits = min(3, max(2, len(tok_pool) // 2)) if tok_pool else 99
    sim = 0.0
    if allow_fuzzy and not (is_exact or is_part or token_hits >= min_hits) and len(needle) >= 4:
        head = low.splitlines()[0].strip()[:60]
        if len(set(needle) & set(head)) >= min(3, len(needle)):
            words = head.split()[:4]
            sim = max(
                [SequenceMatcher(None, needle, head).ratio()]
                + [SequenceMatcher(None, needle, w).ratio() for w in words]
            )
    if not (is_exact or is_part or token_hits >= min_hits or sim >= 0.78):
        return False
    key = (low, ctype, cx // 4, cy // 4)
    if key in seen:
        return False
    seen.add(key)
    entry = {"name": cname, "type": ctype.replace("Control", ""), "cx": cx, "cy": cy}
    if ctype in INTERACTIVE_TYPES:
        if is_exact:
            buckets["exact"].append(entry)
        elif is_part:
            buckets["partial"].append(entry)
        elif token_hits >= min_hits:
            buckets["fuzzy"].append((token_hits, entry))
        else:
            buckets["sim"].append((sim, entry))
        return is_exact or is_part
    if ctype in _TEXT_FALLBACK_TYPES:
        if sim >= 0.78 and not (is_exact or is_part or token_hits >= min_hits):
            buckets["sim"].append((sim, entry))
        else:
            buckets["text"].append(entry)
    return False


def _pick_ui_matches(buckets: dict) -> list[dict]:
    if buckets["exact"]:
        return buckets["exact"]
    if buckets["partial"]:
        return buckets["partial"]
    if buckets["fuzzy"]:
        buckets["fuzzy"].sort(key=lambda item: item[0], reverse=True)
        top_score = buckets["fuzzy"][0][0]
        return [entry for score, entry in buckets["fuzzy"] if score == top_score]
    if buckets["text"]:
        return buckets["text"]
    if buckets["sim"]:
        buckets["sim"].sort(key=lambda item: item[0], reverse=True)
        return [buckets["sim"][0][1]]
    return []


def _find_hover_buttons(start_root, needle: str, tokens: list[str], seen: set) -> list[dict]:
    """Find hover-revealed / CSS-faded in-view Button controls and tag them _hover_only=True."""
    btns = _uia_find_all_cached(start_root, ("ButtonControl",), allow_offscreen_in_view=True)
    if not btns:
        return []
    btn_buckets = {"exact": [], "partial": [], "fuzzy": [], "sim": [], "text": []}
    for cname, ctype, cx, cy in btns:
        _score_ui_node(cname, ctype, cx, cy, needle, tokens, seen, btn_buckets)
    hits = _pick_ui_matches(btn_buckets)
    for bh in hits:
        bh["_hover_only"] = True
    return hits


def _bfs_find_in_root(
    start_root,
    needle: str,
    tokens: list[str],
    budget: float,
    max_depth: int,
    use_cached: bool = True,
    skip_documents: bool = False,
    allow_fuzzy: bool = True,
) -> list[dict]:
    from collections import deque

    cached = _uia_find_all_cached(start_root, tuple(INTERACTIVE_TYPES)) if use_cached else None
    if cached is not None:
        seen = set()
        buckets = {"exact": [], "partial": [], "fuzzy": [], "sim": [], "text": []}
        for cname, ctype, cx, cy in cached:
            _score_ui_node(cname, ctype, cx, cy, needle, tokens, seen, buckets, allow_fuzzy=allow_fuzzy)
        hits = _pick_ui_matches(buckets)
        if not hits and len(cached) >= 1200:
            compact = _uia_find_all_cached(start_root, _COMPACT_INTERACTIVE_TYPES)
            if compact:
                for cname, ctype, cx, cy in compact:
                    _score_ui_node(cname, ctype, cx, cy, needle, tokens, seen, buckets, allow_fuzzy=allow_fuzzy)
                hits = _pick_ui_matches(buckets)
        if hits:
            if any(w in needle for w in _MEDIA_CONTROL_WORDS) and (
                any(cw in needle for cw in ("close", "dismiss"))
                or not any(h["type"] == "Button" for h in hits)
            ):
                btn_hits = _find_hover_buttons(start_root, needle, tokens, seen)
                if btn_hits:
                    return btn_hits + hits
            return hits
        extra = _uia_find_all_cached(start_root, _TEXT_FALLBACK_TYPES)
        if extra is not None:
            for cname, ctype, cx, cy in extra:
                _score_ui_node(cname, ctype, cx, cy, needle, tokens, seen, buckets, allow_fuzzy=allow_fuzzy)
            hits = _pick_ui_matches(buckets)
            if hits:
                return hits
        # Fallback for hover-only / CSS-faded Buttons inside viewport marked IsOffscreen in CEF/Electron only
        sr_cls = (getattr(start_root, "ClassName", "") or "").lower()
        sr_name = getattr(start_root, "Name", "") or ""
        if sr_cls in ("chrome_widgetwin_1", "mozillawindowclass", "chrome_renderwidgethosthwnd") or _window_browser_key(sr_name):
            return _find_hover_buttons(start_root, needle, tokens, seen)
        return []

    if cached is None and use_cached:
        compact_fb = _uia_find_all_cached(start_root, _COMPACT_INTERACTIVE_TYPES, allow_offscreen_in_view=True)
        if compact_fb:
            seen_c = set()
            buckets_c = {"exact": [], "partial": [], "fuzzy": [], "sim": [], "text": []}
            for cname, ctype, cx, cy in compact_fb:
                _score_ui_node(cname, ctype, cx, cy, needle, tokens, seen_c, buckets_c, allow_fuzzy=allow_fuzzy)
            hits_c = _pick_ui_matches(buckets_c)
            if hits_c:
                return hits_c

    seen = set()
    buckets = {"exact": [], "partial": [], "fuzzy": [], "sim": [], "text": []}
    deadline = time.monotonic() + budget
    hit_tightened = False

    queue = deque([(start_root, 0)])
    while queue and time.monotonic() < deadline:
        ctrl, depth = queue.popleft()
        if depth > max_depth:
            continue
        try:
            ctype = ctrl.ControlTypeName
            if skip_documents and depth >= 1 and ctype == "DocumentControl":
                continue
            cname = (ctrl.Name or "").strip()
            if cname:
                rect = ctrl.BoundingRectangle
                if rect and rect.width() > 2 and rect.height() > 2:
                    cx = (rect.left + rect.right) // 2
                    cy = (rect.top + rect.bottom) // 2
                    hit = _score_ui_node(cname, ctype, cx, cy, needle, tokens, seen, buckets, allow_fuzzy=allow_fuzzy)
                    if hit and not hit_tightened and needle not in ("search", "search box", "address", "type a message"):
                        hit_tightened = True
                        deadline = min(deadline, time.monotonic() + 0.06)
            if depth < max_depth:
                for ch in ctrl.GetChildren():
                    queue.append((ch, depth + 1))
        except Exception:
            continue
    return _pick_ui_matches(buckets)


_BROWSER_CHROME_ALIAS_MAP = {
    "go back": "back",
    "come back": "back",
    "previous page": "back",
    "go forward": "forward",
    "next page": "forward",
}
_BROWSER_CHROME_NAMES = {
    "back",
    "forward",
    "reload",
    "refresh",
    "new tab",
    "home",
    "address",
    "address and search bar",
    "minimise",
    "minimize",
    "maximise",
    "maximize",
    "downloads",
    "extensions",
    *_BROWSER_CHROME_ALIAS_MAP.keys(),
}
_BROWSER_NAV_TARGETS = {
    "back",
    "go back",
    "come back",
    "previous page",
    "forward",
    "go forward",
    "next page",
    "reload",
    "refresh",
}
_BROWSER_NAV_FALSE_POS_WORDS = ("top", "background", "feedback", "playback", "cashback", "trackback")


def _scroll_uia_element_into_view(el_f, fallback_rc=None) -> tuple[int, int, int, int] | None:
    """Scroll an offscreen UIA element cleanly into view via ScrollItemPattern (with 1-step wheel fallback)."""
    try:
        sw_s, sh_s = pyautogui.size()
    except Exception:
        sw_s, sh_s = (1920, 1080)
    used_pattern = False
    try:
        import uiautomation.uiautomation as _u_si
        pat_raw = el_f.GetCurrentPattern(_u_si.PatternId.ScrollItemPattern)
        if pat_raw:
            from comtypes.gen import UIAutomationClient as _UIAC
            si = pat_raw.QueryInterface(_UIAC.IUIAutomationScrollItemPattern)
            si.ScrollIntoView()
            used_pattern = True
    except Exception:
        used_pattern = False
    if not used_pattern and fallback_rc is not None:
        try:
            delta = -600 if int(fallback_rc.top) >= sh_s else (600 if int(fallback_rc.bottom) <= 0 else 0)
            if delta:
                pyautogui.moveTo(sw_s // 2, sh_s // 2, duration=0.02)
                pyautogui.scroll(delta)
        except Exception:
            return None
    dl = time.monotonic() + 0.36
    time.sleep(0.06)
    while True:
        try:
            if not bool(el_f.CurrentIsOffscreen):
                rc_n = el_f.CurrentBoundingRectangle
                if rc_n and (rc_n.right - rc_n.left) > 2 and (rc_n.bottom - rc_n.top) > 2:
                    cx_n = (int(rc_n.left) + int(rc_n.right)) // 2
                    cy_n = (int(rc_n.top) + int(rc_n.bottom)) // 2
                    if 0 <= cx_n < sw_s and 0 <= cy_n < sh_s:
                        return (int(rc_n.left), int(rc_n.top), cx_n, cy_n)
        except Exception:
            pass
        if time.monotonic() >= dl:
            return None
        time.sleep(0.04)


def _find_ui_elements_by_name(
    target: str,
    scope: str = "active",
    max_depth: int = 22,
    allow_fuzzy: bool = True,
    allow_scroll_into_view: bool = False,
) -> list[dict]:
    """Search across the UI tree for a named element (cached C++ UIA first, BFS fallback, plus episode/slash matching)."""
    import re

    needle = re.sub(r"\.\.\.+$", "", target.strip().lower()).strip()
    tokens = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", needle) if len(t) >= 2]

    def _search_root(r, q_str: str, q_toks: list[str], b_budget: float, b_depth: int, allow_cached: bool = True, skip_docs: bool = False) -> list[dict]:
        t_tuple = _extract_time_tuple(q_str)
        if t_tuple and allow_cached:
            inter_pool = _uia_find_all_cached(r, tuple(INTERACTIVE_TYPES)) or []
            time_hits = []
            seen_t = set()
            for cname, ctype, cx, cy in inter_pool:
                if _match_time_name(cname, t_tuple):
                    k = (cname.lower(), ctype, cx // 4, cy // 4)
                    if k not in seen_t:
                        seen_t.add(k)
                        time_hits.append({"name": cname, "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})
            if not time_hits:
                text_pool = _uia_find_all_cached(r, _TEXT_FALLBACK_TYPES) or []
                for cname, ctype, cx, cy in text_pool:
                    if _match_time_name(cname, t_tuple):
                        k = (cname.lower(), ctype, cx // 4, cy // 4)
                        if k not in seen_t:
                            seen_t.add(k)
                            time_hits.append({"name": cname, "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})
            if time_hits:
                return _sort_ui_reading_order(time_hits)
            return []
        raw_sr = getattr(r, "Element", None)
        anchor_tok = max(q_toks, key=len) if q_toks else ""
        if (
            allow_cached
            and not skip_docs
            and raw_sr is not None
            and not t_tuple
            and "/" not in q_str
            and anchor_tok
            and re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,32}", anchor_tok)
        ):
            try:
                import uiautomation.uiautomation as _u

                uia_f = _u._AutomationClient.instance().IUIAutomation
                if hasattr(uia_f, "CreatePropertyConditionEx"):
                    name_cond_f = uia_f.CreatePropertyConditionEx(_u.PropertyId.NameProperty, anchor_tok, 3)  # IgnoreCase | MatchSubstring
                    ct_ids_f = [getattr(_u.ControlType, t) for t in INTERACTIVE_TYPES if hasattr(_u.ControlType, t)]
                    ct_cond_f = (
                        uia_f.CreateOrConditionFromArray(
                            [uia_f.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, cid) for cid in ct_ids_f]
                        )
                        if ct_ids_f
                        else None
                    )
                    cond_f = uia_f.CreateAndCondition(name_cond_f, ct_cond_f) if ct_cond_f is not None else name_cond_f
                    cr_f = uia_f.CreateCacheRequest()
                    cr_f.AddProperty(_u.PropertyId.NameProperty)
                    cr_f.AddProperty(_u.PropertyId.ControlTypeProperty)
                    cr_f.AddProperty(_u.PropertyId.BoundingRectangleProperty)
                    cr_f.AddProperty(_u.PropertyId.IsOffscreenProperty)
                    arr_f = raw_sr.FindAllBuildCache(4, cond_f, cr_f)
                    if arr_f and int(arr_f.Length or 0) > 0:
                        seen_f = set()
                        buckets_f = {"exact": [], "partial": [], "fuzzy": [], "sim": [], "text": []}
                        offscreen_cands: list[tuple[tuple[int, int, int], object, str, str, object]] = []
                        n_arr_f = min(int(arr_f.Length or 0), 600)
                        for idx_f in range(n_arr_f):
                            try:
                                el_f = arr_f.GetElement(idx_f)
                                is_off_f = bool(el_f.CachedIsOffscreen)
                                cname_f = (el_f.CachedName or "").strip()
                                if not cname_f:
                                    continue
                                rc_f = el_f.CachedBoundingRectangle
                                if not rc_f or (rc_f.right - rc_f.left) <= 2 or (rc_f.bottom - rc_f.top) <= 2:
                                    continue
                                ctype_f = _u.ControlTypeNames.get(el_f.CachedControlType, "")
                                if ctype_f not in INTERACTIVE_TYPES:
                                    continue
                                if is_off_f:
                                    if allow_scroll_into_view and scope == "active":
                                        low_of = cname_f.lower()
                                        if low_of == q_str:
                                            tier_of = 0
                                        elif q_str and q_str in low_of:
                                            tier_of = 1
                                        elif q_toks and all(t_of in low_of for t_of in q_toks):
                                            tier_of = 2
                                        else:
                                            continue
                                        type_rk = 0 if ctype_f in ("ButtonControl", "HyperlinkControl", "MenuItemControl") else 1
                                        offscreen_cands.append(((tier_of, type_rk, len(cname_f)), el_f, cname_f, ctype_f, rc_f))
                                    continue
                                cx_f = (rc_f.left + rc_f.right) // 2
                                cy_f = (rc_f.top + rc_f.bottom) // 2
                                _score_ui_node(cname_f, ctype_f, cx_f, cy_f, q_str, q_toks, seen_f, buckets_f, allow_fuzzy=allow_fuzzy)
                            except Exception:
                                continue
                        fast_hits = buckets_f["exact"] or buckets_f["partial"]
                        if not fast_hits and len(q_toks) >= 2 and buckets_f["fuzzy"]:
                            full_tok_hits = [e_f for cnt_f, e_f in buckets_f["fuzzy"] if cnt_f >= len(q_toks)]
                            if full_tok_hits:
                                fast_hits = full_tok_hits
                        if fast_hits:
                            return fast_hits
                        if allow_scroll_into_view and offscreen_cands:
                            offscreen_cands.sort(key=lambda item: item[0])
                            for _rk_of, el_of, cname_of, ctype_of, rc_of in offscreen_cands[:2]:
                                scrolled_pos = _scroll_uia_element_into_view(el_of, fallback_rc=rc_of)
                                if scrolled_pos is not None:
                                    _lx, _ty, cx_s, cy_s = scrolled_pos
                                    return [{
                                        "name": cname_of,
                                        "type": ctype_of.replace("Control", ""),
                                        "cx": cx_s,
                                        "cy": cy_s,
                                        "_scrolled_into_view": True,
                                    }]
            except Exception:
                pass
        _bfs_kw = {} if allow_fuzzy else {"allow_fuzzy": False}
        hits = _bfs_find_in_root(r, q_str, q_toks, budget=b_budget, max_depth=b_depth, use_cached=allow_cached, skip_documents=skip_docs, **_bfs_kw)
        if hits:
            return hits
        if "/" in q_str:
            for part in (p.strip() for p in q_str.split("/") if len(p.strip()) >= 2):
                p_toks = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", part) if len(t) >= 2]
                hits = _bfs_find_in_root(r, part, p_toks, budget=b_budget * 0.5, max_depth=b_depth, use_cached=allow_cached, skip_documents=skip_docs, **_bfs_kw)
                if hits:
                    return hits
        ep_num = _extract_episode_num(q_str)
        if ep_num and allow_cached:
            pool = (
                (_uia_find_all_cached(r, tuple(INTERACTIVE_TYPES), allow_offscreen_in_view=True) or [])
                + (_uia_find_all_cached(r, _TEXT_FALLBACK_TYPES, allow_offscreen_in_view=True) or [])
            )
            ep_hits = []
            seen_ep = set()
            for cname, ctype, cx, cy in pool:
                if _match_episode_name(cname, ep_num):
                    k = (cname.lower(), ctype, cx // 4, cy // 4)
                    if k not in seen_ep:
                        seen_ep.add(k)
                        ep_hits.append({"name": cname, "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})
            if ep_hits:
                return ep_hits
        return []

    with auto.UIAutomationInitializerInThread():
        root = _uia_root(scope)
        if not root or not root.Exists(0, 0):
            return []
        chrome_alias = _BROWSER_CHROME_ALIAS_MAP.get(needle)
        if scope == "active":
            doc = _browser_document_root(root)
            if doc is not None:
                if needle in _BROWSER_NAV_TARGETS:
                    q_nav = chrome_alias or needle
                    nav_pool = _uia_find_all_cached(doc, ("ButtonControl", "HyperlinkControl", "MenuItemControl"), budget=0.14) or []
                    nav_pat = re.compile(rf"^(?:go\s+)?{re.escape(q_nav)}\b")
                    nav_doc_hits = []
                    seen_nav = set()
                    for cname, ctype, cx, cy in nav_pool:
                        ln = cname.strip().lower()
                        if (
                            ln == q_nav
                            or (q_nav == "back" and ln in ("go back", "previous page", "back to home", "back button"))
                            or (len(ln) <= 22 and nav_pat.match(ln) and not any(bad in ln for bad in _BROWSER_NAV_FALSE_POS_WORDS))
                        ):
                            nk = (ln, ctype, cx // 4, cy // 4)
                            if nk not in seen_nav:
                                seen_nav.add(nk)
                                nav_doc_hits.append({"name": cname, "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})
                    if nav_doc_hits:
                        return _sort_ui_reading_order(nav_doc_hits)
                    c_toks = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", q_nav) if len(t) >= 2]
                    chrome_hits = _search_root(root, q_nav, c_toks, 0.24, 14, allow_cached=False, skip_docs=True)
                    if not chrome_hits and q_nav in ("reload", "refresh"):
                        alt_nav = "refresh" if q_nav == "reload" else "reload"
                        chrome_hits = _search_root(root, alt_nav, [alt_nav], 0.20, 14, allow_cached=False, skip_docs=True)
                    return chrome_hits
                hits = _search_root(doc, needle, tokens, 0.38, max_depth, allow_cached=True, skip_docs=False)
                if hits:
                    return hits
                if chrome_alias:
                    c_toks = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", chrome_alias) if len(t) >= 2]
                    hits = _search_root(doc, chrome_alias, c_toks, 0.14, max_depth, allow_cached=True, skip_docs=False)
                    if hits:
                        return hits
                # Never fall back to browser toolbar/address bar for webpage content targets (e.g. 'Search').
                if needle not in _BROWSER_CHROME_NAMES:
                    return []
                q_chrome = chrome_alias or needle
                c_toks = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", q_chrome) if len(t) >= 2]
                return _search_root(root, q_chrome, c_toks, 0.24, 14, allow_cached=False, skip_docs=True)
        hits = _search_root(root, needle, tokens, 0.45, max_depth, allow_cached=True, skip_docs=False)
        if not hits and chrome_alias:
            c_toks = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", chrome_alias) if len(t) >= 2]
            return _search_root(root, chrome_alias, c_toks, 0.18, max_depth, allow_cached=True, skip_docs=False)
        return hits


def _find_any_ui_elements(
    aliases: tuple[str, ...],
    scope: str = "active",
    pref_types: tuple[str, ...] = ("Button", "MenuItem", "Hyperlink"),
    allow_hover: bool = True,
) -> list[dict]:
    """Scan the UIA tree once and return matches for the highest-priority alias in aliases."""
    import re

    cleaned = [re.sub(r"\.\.\.+$", "", a.strip().lower()).strip() for a in aliases if a and a.strip()]
    if not cleaned:
        return []
    with auto.UIAutomationInitializerInThread():
        root = _uia_root(scope)
        if not root or not root.Exists(0, 0):
            return []
        doc = _browser_document_root(root) if scope == "active" else None
        start_root = doc if doc is not None else root
        _PREF_UIA_MAP = {
            "Button": "ButtonControl",
            "MenuItem": "MenuItemControl",
            "Hyperlink": "HyperlinkControl",
            "ToggleButton": "ButtonControl",
            "Edit": "EditControl",
            "ComboBox": "ComboBoxControl",
            "TabItem": "TabItemControl",
            "Slider": "SliderControl",
            "CheckBox": "CheckBoxControl",
            "RadioButton": "RadioButtonControl",
        }
        fast_types = tuple(dict.fromkeys(_PREF_UIA_MAP[t] for t in pref_types if t in _PREF_UIA_MAP))
        pool = (
            _uia_find_all_cached(start_root, fast_types, budget=0.25, max_scan=600)
            if fast_types and len(fast_types) == len(pref_types)
            else None
        )
        if pool is None:
            pool = _uia_find_all_cached(start_root, tuple(INTERACTIVE_TYPES))
        if pool is None:
            for q in cleaned:
                hits = _find_ui_elements_by_name(q, scope=scope)
                if hits:
                    pref = [c for c in hits if c["type"] in pref_types]
                    return pref or hits
            return []
        hover_pool: list[tuple[str, str, int, int]] | None = None
        for q in cleaned:
            q_toks = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", q) if len(t) >= 2]
            seen: set = set()
            buckets = {"exact": [], "partial": [], "fuzzy": [], "sim": [], "text": []}
            for cname, ctype, cx, cy in pool:
                _score_ui_node(cname, ctype, cx, cy, q, q_toks, seen, buckets)
            hits = _pick_ui_matches(buckets)
            if not hits and fast_types and len(fast_types) == len(pref_types) and set(fast_types) != set(INTERACTIVE_TYPES):
                full_pool = _uia_find_all_cached(start_root, tuple(INTERACTIVE_TYPES))
                if full_pool:
                    pool = full_pool
                    for cname, ctype, cx, cy in pool:
                        _score_ui_node(cname, ctype, cx, cy, q, q_toks, seen, buckets)
                    hits = _pick_ui_matches(buckets)
            if allow_hover and scope == "active" and (not hits or any(cw in q for cw in ("close", "dismiss")) or not any(h["type"] in pref_types for h in hits)):
                if hover_pool is None:
                    hover_pool = _uia_find_all_cached(start_root, ("ButtonControl",), allow_offscreen_in_view=True) or []
                if hover_pool:
                    hbuckets = {"exact": [], "partial": [], "fuzzy": [], "sim": [], "text": []}
                    for cname, ctype, cx, cy in hover_pool:
                        _score_ui_node(cname, ctype, cx, cy, q, q_toks, seen, hbuckets)
                    bhits = _pick_ui_matches(hbuckets)
                    for bh in bhits:
                        bh["_hover_only"] = True
                    hits = bhits + hits if hits else bhits
            if hits:
                pref = [c for c in hits if c["type"] in pref_types]
                return pref or hits
        return []


def _collect_screen_text(max_depth: int = 10, max_items: int = 80) -> list[str]:
    """Collect visible readable text from the active window via single-IPC cached UIA."""
    text_types = (
        "TextControl",
        "DocumentControl",
        "EditControl",
        "HeaderControl",
        "TitleBarControl",
        "ButtonControl",
        "TabItemControl",
        "HyperlinkControl",
        "ListItemControl",
    )
    lines: list[str] = []
    seen: set[str] = set()
    with auto.UIAutomationInitializerInThread():
        root = _uia_root("active")
        if not root or not root.Exists(0, 0):
            return []
        doc = _browser_document_root(root)
        start_root = doc if doc is not None else root
        items = _uia_find_all_cached(start_root, text_types, budget=0.28, max_scan=max(160, max_items * 3))
        if items is not None:
            for cname, _, _, _ in items:
                if cname and len(cname) <= 240 and cname not in seen:
                    seen.add(cname)
                    lines.append(cname)
                    if len(lines) >= max_items:
                        break
            return lines
        stack = [(root, 0)]
        while stack and len(lines) < max_items:
            ctrl, depth = stack.pop()
            if depth > max_depth:
                continue
            try:
                ctype = ctrl.ControlTypeName
                cname = (ctrl.Name or "").strip()
                if ctype in text_types and cname:
                    if len(cname) <= 240 and cname not in seen:
                        seen.add(cname)
                        lines.append(cname)
                children = ctrl.GetChildren()
                for ch in reversed(children):
                    stack.append((ch, depth + 1))
            except Exception:
                continue
    return lines


def _active_window_title() -> str:
    try:
        win = pyautogui.getActiveWindow()
        return (win.title or "").strip() if win else ""
    except Exception:
        return ""


def _active_window_hwnd() -> int:
    """Return the active Win32 foreground window handle (HWND), or 0 if unavailable."""
    try:
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def _is_desktop_or_shell_foreground() -> bool:
    """Return True when focus is on the Windows Desktop, Taskbar, or Jarvis overlay rather than an app window."""
    try:
        u32 = ctypes.windll.user32
        hwnd = u32.GetForegroundWindow()
        if not hwnd:
            return True
        cls_buf = ctypes.create_unicode_buffer(128)
        u32.GetClassNameW(hwnd, cls_buf, 128)
        if cls_buf.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            return True
        title = _active_window_title().strip().lower()
        if not title or title in ("program manager", "jarvis", "jarviscaption", "task switching"):
            return True
    except Exception:
        pass
    return False


def _collect_taskbar_fast(max_items: int = 30) -> list[dict]:
    """Return taskbar Button elements using a short-lived cache to keep see_screen sub-second."""
    now = time.monotonic()
    with _TASKBAR_CACHE_LOCK:
        if (now - _TASKBAR_CACHE["ts"]) < 3.0 and _TASKBAR_CACHE["items"]:
            return list(_TASKBAR_CACHE["items"])[:max_items]
    out: list[dict] = []
    seen = set()
    try:
        with auto.UIAutomationInitializerInThread():
            tb = _uia_root("taskbar")
            if tb and tb.Exists(0, 0):
                raw = _uia_find_all_cached(tb, ("ButtonControl", "MenuItemControl"), budget=0.12, max_scan=60) or []
                for cname, ctype, cx, cy in raw:
                    k = (cname.lower(), ctype, cx // 4, cy // 4)
                    if k not in seen:
                        seen.add(k)
                        out.append({"name": cname, "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})
    except Exception:
        out = []
    with _TASKBAR_CACHE_LOCK:
        _TASKBAR_CACHE["ts"] = time.monotonic()
        _TASKBAR_CACHE["items"] = list(out)
    return out[:max_items]


def _screen_thumb() -> np.ndarray | None:
    """Capture a tiny 64x36 grayscale thumbnail for fast before/after click change detection."""
    try:
        thumb = ImageGrab.grab().convert("L").resize((64, 36), Image.Resampling.BILINEAR)
        return np.asarray(thumb, dtype=np.float32)
    except Exception:
        return None


def _thumb_changed(before_thumb: np.ndarray, after_thumb: np.ndarray) -> bool:
    """Detect both full-screen shifts and localized updates (e.g. Cart count badge or WhatsApp filter)."""
    diff = np.abs(after_thumb - before_thumb)
    return float(diff.mean()) >= 1.0 or int((diff > 10.0).sum()) >= 8


def _verify_after_action(
    result: dict,
    delay: float = 0.11,
    before_thumb: np.ndarray | None = None,
    force_wait: bool = False,
    som: bool = False,
    before_title: str | None = None,
    media_intent: str | None = None,
) -> tuple[dict, str | None]:
    """Wait briefly for UI to settle (reusing the final captured image for change detection), then attach screenshot."""
    changed = False
    media_flipped = False
    media_still_unflipped = False
    after_thumb: np.ndarray | None = None
    after_title = _active_window_title()
    title_changed = bool(before_title is not None and after_title and after_title != before_title)

    if media_intent in ("pause", "play") and not force_wait:
        media_wait = max(delay, 0.20 if media_intent == "pause" else 0.34)
        elapsed_m = 0.0
        step_m = 0.04
        last_pp = (None, None)
        while elapsed_m < media_wait:
            wait_m = min(step_m, media_wait - elapsed_m)
            if _abort_wait(wait_m):
                return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
            elapsed_m += wait_m
            after_title = _active_window_title()
            title_changed = title_changed or bool(before_title is not None and after_title and after_title != before_title)
            try:
                p_chk, r_chk = _inspect_player_play_pause(scope="active", allow_hover=False)
                last_pp = (p_chk, r_chk)
            except Exception:
                p_chk, r_chk = None, None
            flipped = (r_chk is not None and p_chk is None) if media_intent == "pause" else (p_chk is not None and r_chk is None)
            if flipped:
                changed = True
                media_flipped = True
                break
            if media_intent == "play" and p_chk is None and r_chk is None and (elapsed_m >= 0.08 or title_changed):
                if title_changed:
                    changed = True
                    break
                if before_thumb is not None:
                    after_thumb = _screen_thumb()
                    if after_thumb is not None and _thumb_changed(before_thumb, after_thumb):
                        changed = True
                        break
        p_fin, r_fin = last_pp
        if media_intent == "play" and not media_flipped and r_fin is not None and p_fin is None:
            media_still_unflipped = True
    elif before_thumb is not None:
        if force_wait or delay <= 0.065:
            if _abort_wait(delay):
                return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
            after_title = _active_window_title()
            title_changed = title_changed or bool(before_title is not None and after_title and after_title != before_title)
            changed = title_changed
        else:
            changed = title_changed
            poll_limit = max(0.0, delay - 0.03)
            elapsed = 0.0
            step = 0.035
            while not changed and elapsed < poll_limit:
                wait_s = min(step, poll_limit - elapsed)
                if _abort_wait(wait_s):
                    return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
                elapsed += wait_s
                after_thumb = _screen_thumb()
                after_title = _active_window_title()
                title_changed = title_changed or bool(before_title is not None and after_title and after_title != before_title)
                if title_changed or (after_thumb is not None and _thumb_changed(before_thumb, after_thumb)):
                    changed = True
                    break
            rem_wait = max(0.0, delay - elapsed)
            if not changed and rem_wait > 0.005:
                if _abort_wait(rem_wait):
                    return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
                after_title = _active_window_title()
                title_changed = title_changed or bool(before_title is not None and after_title and after_title != before_title)
                if title_changed:
                    changed = True
    else:
        if _abort_wait(delay):
            return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
        after_title = _active_window_title()

    seq_before = getattr(_LAST_CAPTURE_THUMB, "seq", 0)
    try:
        img = capture_screen_jpeg_b64(grid=True, som=som)
    except Exception:
        img = None

    if media_intent in ("pause", "play") and not media_flipped:
        try:
            p_chk2, r_chk2 = _inspect_player_play_pause(scope="active", allow_hover=False)
            flipped2 = (r_chk2 is not None and p_chk2 is None) if media_intent == "pause" else (p_chk2 is not None and r_chk2 is None)
            if flipped2:
                changed = True
                media_flipped = True
                media_still_unflipped = False
            elif media_intent == "play":
                media_still_unflipped = bool(r_chk2 is not None and p_chk2 is None)
        except Exception:
            pass

    if media_flipped:
        result["media_flipped"] = True

    if before_thumb is not None and not changed and media_intent != "pause" and not media_still_unflipped:
        if getattr(_LAST_CAPTURE_THUMB, "seq", 0) != seq_before and getattr(_LAST_CAPTURE_THUMB, "arr", None) is not None:
            after_thumb = _LAST_CAPTURE_THUMB.arr
        else:
            after_thumb = _screen_thumb()
        if after_thumb is not None:
            changed = _thumb_changed(before_thumb, after_thumb)

    if (before_thumb is not None or media_intent in ("pause", "play")) and (after_thumb is not None or changed or media_intent in ("pause", "play")):
        result["screen_changed"] = changed
        if not changed:
            result["warning"] = (
                "The screen did not visually change after this action. "
                "Do NOT claim it succeeded; inspect the updated screenshot or call list_ui_elements before retrying."
            )

    result["active_window"] = after_title
    result["verify"] = "Inspect the fresh screenshot attached before/with this tool response to verify the action succeeded."
    if img is not None:
        if som:
            som_tags = get_som_tags_summary()
            if som_tags:
                result["tags"] = som_tags
        return result, img
    return result, None


PLANNER_MODEL = os.getenv("DESKTOP_PLANNER_MODEL", "gemini-3.5-flash").strip() or "gemini-3.5-flash"

PLANNER_PROMPT = """You are an autonomous goal-based Windows desktop agent.
Your job is to achieve the user's GOAL step by step using an Observe -> Plan -> Act -> Verify loop.

On each turn you receive:
- The user's GOAL
- The current screenshot of the Windows desktop
- The active window title and open windows list
- Real clickable UI elements from Windows UI Automation (active window + taskbar)
- The history of previous steps and their EXACT outcomes

Return STRICT JSON with this exact schema:
{
  "thought": "Brief reasoning based on the screenshot and history. Did the previous step succeed?",
  "action": "done | failed | click_ui_element | focus_window | open_app | type_text | press_hotkey | scroll_screen | click_screen | wait",
  "args": { ... },
  "summary": "Short spoken summary (required when action is done or failed)"
}

Action args:
- click_ui_element: {"name": "<EXACT name from UI list>", "scope": "active"|"taskbar", "double": false}
- focus_window: {"title": "<substring of open window title>"}
- open_app: {"name": "notepad|calculator|explorer|paint|task manager|vscode|chrome|edge|settings|terminal|cmd|powershell|whatsapp|youtube|google|gmail|github|<any URL or domain>"}
- type_text: {"text": "...", "press_enter": true|false}  (ONLY when the right input box/window is ALREADY focused!)
- press_hotkey: {"keys": ["ctrl","l"]}
- scroll_screen: {"amount": -500}
- click_screen: {"x": 0..1000, "y": 0..1000}  (last resort only if element not in UI Automation list)
- wait: {"seconds": 1.0}
- done: {}
- failed: {}

Rules:
1. ONGOING REACTIVE PLANNING: On every step, look freshly at the REAL current screenshot, visible_text, and active_window. If the previous step did not land as expected, adapt immediately.
2. NEVER get stuck repeating a failing action — if 2 steps fail or don't change the screen, switch strategy (use keyboard shortcuts like ['ctrl','l'] for browser URL, ['ctrl','f'] for search, focus_window, open_app, or click_screen).
3. Prefer click_ui_element with the EXACT name from the provided UI list over click_screen.
4. Prefer focus_window / open_app over clicking tiny taskbar icons when possible.
5. VERIFY TARGET BEFORE TYPING/SENDING: Never type into a chat/email or set press_enter=true unless the screenshot clearly proves the EXACT intended recipient/input box is currently selected and focused.
6. DO NOT GUESS ON AMBIGUITY: If a search shows multiple matching contacts/items or no clear match, return action="failed" with a summary listing the matches found so the assistant can ask the user to clarify.
7. ONLY return action="done" when the fresh screenshot clearly proves the goal is completely achieved!
8. Never repeat the exact same failing action twice in a row.
"""


def _plan_next_step(goal: str, img_b64: str, context: dict, history: list[dict]) -> dict:
    import urllib.error
    import urllib.request

    keys = load_gemini_keys()
    planner_keys = keys[1:] + keys[:1] if len(keys) > 1 else keys
    prompt_text = (
        f"GOAL: {goal}\n\n"
        f"CURRENT STATE:\n{json.dumps(context, ensure_ascii=False)[:6000]}\n\n"
        f"STEP HISTORY ({len(history)} steps so far):\n{json.dumps(history[-6:], ensure_ascii=False)[:4000]}\n\n"
        "Decide the single next action as JSON."
    )
    body = json.dumps({
        "systemInstruction": {"parts": [{"text": PLANNER_PROMPT}]},
        "contents": [{
            "role": "user",
            "parts": [
                {"inlineData": {"mimeType": "image/jpeg", "data": img_b64}},
                {"text": prompt_text},
            ],
        }],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }).encode("utf-8")

    candidates = list(dict.fromkeys([PLANNER_MODEL, "gemini-3.5-flash-lite"]))
    last_err = None
    for key_idx, api_key in enumerate(planner_keys):
        for model_name in candidates:
            if GOAL_CANCEL.is_set() or APP_EXIT.is_set():
                raise InterruptedError("Goal cancelled")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=8) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(text)
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code in (401, 403):
                    break
                if e.code in (404, 429, 500, 502, 503, 504):
                    continue
                raise
            except (TimeoutError, OSError) as e:
                last_err = e
                break
        if key_idx + 1 >= len(planner_keys):
            break
    if last_err is not None:
        raise last_err
    raise RuntimeError("No planner models configured")


GOAL_CANCEL = threading.Event()
GOAL_ACTIVE = threading.Event()
TURN_ABORT = threading.Event()
APP_EXIT = threading.Event()
_PLANNER_COOLDOWN_UNTIL = 0.0
_LAST_SEARCH_CLICK_TS = 0.0
_LAST_CLICKED_UI_TARGET = ""
_LAST_SEARCH_TYPED = ""
_LAST_SEARCH_TYPED_TS = 0.0
STOP_WORDS = ("stop", "cancel", "abort", "never mind", "nevermind", "wait", "ruko", "aapu", "terminate", "quit", "shut down", "shutdown")


def _abort_wait(seconds: float) -> bool:
    """Sleep up to `seconds`, waking early (returning True) if TURN_ABORT or APP_EXIT is set."""
    if TURN_ABORT.is_set() or APP_EXIT.is_set():
        return True
    return TURN_ABORT.wait(timeout=max(0.0, float(seconds))) or APP_EXIT.is_set()


def _is_abort_stop_phrase(text: str) -> bool:
    """Return True when the user asked Jarvis to abort/stop all actions (excluding media-only pause like 'stop the video')."""
    import re as _re_stop

    s = " ".join(str(text or "").strip().lower().split())
    if not s:
        return False
    s = _re_stop.sub(r"^(?:hey\s+jarvis|ok(?:ay)?\s+jarvis|jarvis)[,.\s]+", "", s).strip()
    s = s.strip(".,!? ")
    if not s:
        return False
    exact_aborts = {
        "stop", "stop it", "stop now", "stop please", "stop all", "stop everything",
        "stop doing it", "stop doing that", "stop doing this", "stop that", "stop this",
        "cancel", "cancel it", "cancel that", "cancel this", "cancel all", "cancel everything",
        "abort", "never mind", "nevermind", "wait", "wait wait",
        "don't do it", "dont do it", "do not do it", "don't do that", "dont do that",
        "leave it", "drop it", "ruko", "aapu", "aapu ra", "stop aapu",
    }
    if s in exact_aborts:
        return True
    if _re_stop.search(r"\b(?:stop\s+doing|stop\s+everything|stop\s+all(?:\s+of\s+(?:it|that|this))?|cancel\s+everything|cancel\s+all|never\s*mind|don'?t\s+do\s+(?:it|that|this)|do\s+not\s+do\s+(?:it|that|this))\b", s):
        return True
    if _re_stop.search(r"\b(?:video|reel|reels|short|shorts|song|songs|music|audio|track|movie|episode|youtube|spotify|playback|playing|player|timer|monitor|monitoring|watching|watcher)\b", s):
        return False
    if _re_stop.search(r"\b(?:open|search|click|type|write|send|play|scroll|calculate|compute|switch|go\s+to)\b", s):
        return False
    return bool(_re_stop.match(r"^(?:no|hey|ok|okay|wait|please)[,\s]+(?:stop|cancel|abort)(?:\s+(?:it|that|this|now|right\s+now|please))?$", s))


def cancel_active_goal(reason: str = "User interrupted"):
    if GOAL_ACTIVE.is_set() and not GOAL_CANCEL.is_set():
        GOAL_CANCEL.set()
        print(f"\n[GOAL CANCELLED] {reason} — will NOT restart.", flush=True)


def execute_goal_loop(goal: str, max_steps: int = 10) -> tuple[dict, str | None]:
    import time
    global _PLANNER_COOLDOWN_UNTIL
    if APP_EXIT.is_set():
        return {"ok": False, "cancelled": True, "goal": goal, "steps_taken": 0, "summary": "Exiting."}, None
    now_mono = time.monotonic()
    if now_mono < _PLANNER_COOLDOWN_UNTIL:
        wait_rem = max(1, round(_PLANNER_COOLDOWN_UNTIL - now_mono))
        return {
            "ok": False,
            "planner_unavailable": True,
            "goal": goal,
            "steps_taken": 0,
            "error": f"Planner temporarily in cooldown ({wait_rem}s remaining after recent timeout/overload).",
            "instruction": (
                "Do NOT call execute_goal right now. Complete the task directly using click_ui_element, "
                "list_ui_elements, click_screen, type_text, or press_hotkey."
            ),
        }, None
    max_steps = max(1, min(15, int(max_steps or 10)))
    GOAL_CANCEL.clear()
    GOAL_ACTIVE.set()
    history: list[dict] = []
    print(f"\n[GOAL START] {goal} (max {max_steps} steps, planner={PLANNER_MODEL})", flush=True)

    last_img: str | None = None
    taskbar_ui: list[dict] = []
    try:
        for step in range(1, max_steps + 1):
            if GOAL_CANCEL.is_set():
                return {
                    "ok": False,
                    "cancelled": True,
                    "goal": goal,
                    "steps_taken": step - 1,
                    "summary": "Stopped.",
                    "note": "Do NOT restart or resume this cancelled goal unless the user asks again.",
                }, last_img

            img_b64 = capture_screen_jpeg_b64()
            last_img = img_b64
            active_win = _active_window_title()
            open_wins = sorted({t.strip() for t in pyautogui.getAllTitles() if t and t.strip()})
            active_ui = [{"name": e["name"], "type": e["type"]} for e in _collect_ui_elements("active", max_items=60)]
            if step == 1:
                taskbar_ui = [{"name": e["name"], "type": e["type"]} for e in _collect_ui_elements("taskbar", max_items=35)]
            try:
                visible_text = _collect_screen_text(max_depth=8, max_items=40)
            except Exception:
                visible_text = []

            context = {
                "step": f"{step}/{max_steps}",
                "active_window": active_win,
                "open_windows": open_wins[:25],
                "visible_text": visible_text,
                "active_ui_elements": active_ui,
                "taskbar_ui_elements": taskbar_ui,
            }

            try:
                plan = _plan_next_step(goal, img_b64, context, history)
            except Exception as e:
                print(f"[GOAL {step}/{max_steps}] planner error: {e}", flush=True)
                err_str = str(e)
                low_err = err_str.lower()
                if any(tok in low_err for tok in ("429", "404", "500", "502", "503", "504", "service unavailable", "timed out", "cancelled")) or isinstance(e, (TimeoutError, InterruptedError)):
                    if not isinstance(e, InterruptedError) and "cancelled" not in low_err:
                        _PLANNER_COOLDOWN_UNTIL = time.monotonic() + 45.0
                    return {
                        "ok": False,
                        "planner_unavailable": True,
                        "goal": goal,
                        "steps_taken": step - 1,
                        "error": err_str,
                        "instruction": (
                            "Planner API timed out or is unavailable. Do NOT retry execute_goal right now. "
                            "Use direct tools like click_ui_element, click_screen, press_hotkey, or focus_window instead."
                        ),
                    }, last_img
                history.append({"step": step, "error": f"planner_error: {e}"})
                continue

            if GOAL_CANCEL.is_set():
                return {
                    "ok": False,
                    "cancelled": True,
                    "goal": goal,
                    "steps_taken": step - 1,
                    "summary": "Stopped.",
                    "note": "Do NOT restart or resume this cancelled goal unless the user asks again.",
                }, last_img

            action = str(plan.get("action") or "").strip()
            action_args = plan.get("args") or {}
            thought = str(plan.get("thought") or "")
            summary = str(plan.get("summary") or "")
            print(f"[GOAL {step}/{max_steps}] {thought} -> {action}({action_args})", flush=True)

            if action == "done":
                print(f"[GOAL DONE] {summary}\n", flush=True)
                return {
                    "ok": True,
                    "goal": goal,
                    "steps_taken": step - 1,
                    "summary": summary or "Done.",
                    "active_window": active_win,
                }, last_img

            if action == "failed":
                print(f"[GOAL FAILED] {summary}\n", flush=True)
                return {
                    "ok": False,
                    "goal": goal,
                    "steps_taken": step - 1,
                    "summary": summary or "Couldn't finish that.",
                    "active_window": active_win,
                }, last_img

            if action == "wait":
                secs = max(0.2, min(3.0, float(action_args.get("seconds") or 1.0)))
                time.sleep(secs)
                history.append({"step": step, "thought": thought, "action": action, "result": {"ok": True, "waited": secs}})
                continue

            if action in ("click_ui_element", "focus_window", "open_app", "type_text", "press_hotkey", "scroll_screen", "click_screen"):
                try:
                    res, after_img = run_tool(action, action_args)
                    if after_img:
                        last_img = after_img
                    compact = {k: v for k, v in res.items() if k != "verify"}
                    history.append({"step": step, "thought": thought, "action": action, "args": action_args, "result": compact})
                    print(f"    ↳ result: {compact}", flush=True)
                except Exception as e:
                    history.append({"step": step, "thought": thought, "action": action, "args": action_args, "result": {"ok": False, "error": str(e)}})
            else:
                history.append({"step": step, "thought": thought, "action": action, "result": {"ok": False, "error": f"Unsupported action '{action}'"}})

        return {
            "ok": False,
            "goal": goal,
            "steps_taken": max_steps,
            "summary": f"Stopped after {max_steps} steps.",
            "active_window": _active_window_title(),
            "history": history[-4:],
        }, last_img
    finally:
        GOAL_ACTIVE.clear()


def _clean_spoken_text(text: str) -> str:
    """Strip leaked XML/control markers like <LMDX>...</LMDX> or <ctrl94> from model output captions."""
    if not text:
        return ""
    s = str(text)
    if "<lmdx" in s.lower() or "</lmdx" in s.lower():
        s = re.sub(r"</?\s*lmdx\b[^>]*>", "", s, flags=re.IGNORECASE)
    if "<ctrl" in s.lower():
        s = re.sub(r"<ctrl\d+>\s*thought[\s\S]*?(?:<ctrl\d+>|$)", "", s, flags=re.IGNORECASE)
        s = re.sub(r"<ctrl\d+>", "", s, flags=re.IGNORECASE)
    if "```" in s:
        s = re.sub(r"```[\s\S]*?```", "", s).strip()
    if '"action_result"' in s or ('"action":' in s and '"action_input":' in s):
        s = re.sub(r'\{[\s\S]*"action"[\s\S]*\}', "", s).strip()
    return s


def _clean_typed_text(text: str) -> str:
    """Strip leaked model thought/control tags and convert escaped newlines/tabs outside file paths."""
    if not text:
        return ""
    s = _clean_spoken_text(str(text))
    if "<ctrl" in str(text).lower() or "<lmdx" in str(text).lower():
        s = re.sub(r"[ \t]{2,}", " ", s).strip()
    if "\\n" in s or "\\t" in s:
        is_win_path = bool(re.search(r"(?:[A-Za-z]:\\|\\\\[^\s\\]+)", s))
        if not is_win_path:
            s = s.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "\t")
    return s


def _compute_typing_plan(n_chars: int) -> tuple[int, float]:
    """Return (chunk_size, target_total_sec) for smooth, fast letter-by-letter typing without lag."""
    if n_chars <= 0:
        return 1, 0.0
    if n_chars <= 25:
        return 1, min(0.24, n_chars * 0.0095)
    if n_chars <= 80:
        return 1, 0.24 + (n_chars - 25) * 0.0045
    if n_chars <= 220:
        return 1, 0.49 + (n_chars - 80) * 0.0032
    if n_chars <= 900:
        return max(2, round(n_chars / 135)), 0.94 + min(0.36, (n_chars - 220) * 0.0005)
    return max(6, round(n_chars / 140)), 1.30


def _focused_win32_richedit_hwnd(user32) -> int:
    """Return focused Win32 Edit/RichEdit child HWND (e.g. Win11 Notepad RichEditD2DPT) if active, else 0."""
    import ctypes.wintypes as wt

    edit_classes = ("richeditd2dpt", "richedit20w", "richedit50w", "richedit20a", "edit")
    try:
        fg = user32.GetForegroundWindow()
        if not fg:
            return 0

        class GUITHREADINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wt.DWORD),
                ("flags", wt.DWORD),
                ("hwndActive", wt.HWND),
                ("hwndFocus", wt.HWND),
                ("hwndCapture", wt.HWND),
                ("hwndMenuOwner", wt.HWND),
                ("hwndMoveSize", wt.HWND),
                ("hwndCaret", wt.HWND),
                ("rcCaret", wt.RECT),
            ]

        tid = user32.GetWindowThreadProcessId(fg, None)
        gti = GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(GUITHREADINFO)
        buf = ctypes.create_unicode_buffer(128)
        if tid and user32.GetGUIThreadInfo(tid, ctypes.byref(gti)) and gti.hwndFocus:
            user32.GetClassNameW(gti.hwndFocus, buf, 128)
            if buf.value.lower() in edit_classes:
                return int(gti.hwndFocus)
        # Fallback for Notepad-style tabbed WinUI host where hwndFocus may be the top frame.
        title_buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(fg, title_buf, 256)
        if "notepad" in title_buf.value.lower() or "wordpad" in title_buf.value.lower():
            hits: list[int] = []

            @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
            def _cb(h, _lp):
                if user32.IsWindowVisible(h):
                    user32.GetClassNameW(h, buf, 128)
                    if buf.value.lower() in edit_classes:
                        hits.append(int(h))
                return True

            user32.EnumChildWindows(fg, _cb, 0)
            if hits:
                return hits[0]
    except Exception:
        pass
    return 0


def _type_unicode_text(
    text: str,
    interval: float = 0.012,
    allow_paste: bool = False,
    animate: bool = False,
    soft_newline: bool = False,
):
    """Type Unicode/ASCII text via smooth paced Win32 SendInput (or clipboard paste when allow_paste=True)."""
    import ctypes.wintypes as wt

    norm = text.replace("\r\n", "\n")
    if not norm:
        return
    if allow_paste and not animate and (len(norm) > 28 or "\n" in norm):
        _paste_unicode_text(norm)
        return

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wt.LONG),
            ("dy", wt.LONG),
            ("mouseData", wt.DWORD),
            ("dwFlags", wt.DWORD),
            ("time", wt.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wt.WORD),
            ("wScan", wt.WORD),
            ("dwFlags", wt.DWORD),
            ("time", wt.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wt.DWORD),
            ("wParamL", wt.WORD),
            ("wParamH", wt.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wt.DWORD), ("union", _INPUT_UNION)]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wt.UINT

    cb_size = ctypes.sizeof(INPUT)
    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    VK_RETURN = 0x0D
    VK_SHIFT = 0x10
    VK_TAB = 0x09

    def _encode_chunk_events(chunk: str) -> list[INPUT]:
        evs: list[INPUT] = []
        for ch in chunk:
            if ch == "\n":
                if soft_newline:
                    evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(VK_SHIFT, 0, 0, 0, 0))))
                    evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(VK_RETURN, 0, 0, 0, 0))))
                    evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(VK_RETURN, 0, KEYEVENTF_KEYUP, 0, 0))))
                    evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(VK_SHIFT, 0, KEYEVENTF_KEYUP, 0, 0))))
                else:
                    evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(VK_RETURN, 0, 0, 0, 0))))
                    evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(VK_RETURN, 0, KEYEVENTF_KEYUP, 0, 0))))
            elif ch == "\t":
                evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(VK_TAB, 0, 0, 0, 0))))
                evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(VK_TAB, 0, KEYEVENTF_KEYUP, 0, 0))))
            else:
                raw_u = ch.encode("utf-16-le")
                for i in range(0, len(raw_u), 2):
                    code = int.from_bytes(raw_u[i : i + 2], "little")
                    evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, 0))))
                    evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0))))
        return evs

    # Fast single-syscall Win32 SendInput batch only when animation is explicitly off.
    if not animate and interval <= 0.005:
        events = _encode_chunk_events(norm)
        if events:
            arr = (INPUT * len(events))(*events)
            sent = user32.SendInput(len(events), arr, cb_size)
            if sent == len(events):
                return

    if animate:
        chunk_sz, target_sec = _compute_typing_plan(len(norm))
        chunks = [norm[i : i + chunk_sz] for i in range(0, len(norm), chunk_sz)]
        step_sec = (target_sec / len(chunks)) if chunks else 0.0
    else:
        chunks = list(norm)
        step_sec = max(0.0, float(interval))

    winmm = None
    timer_set = False
    try:
        winmm = ctypes.WinDLL("winmm")
        if winmm.timeBeginPeriod(1) == 0:
            timer_set = True
    except Exception:
        pass
    edit_hwnd = _focused_win32_richedit_hwnd(user32) if animate else 0
    if edit_hwnd:
        EM_REPLACESEL = 0x00C2
        user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        user32.SendMessageW.restype = wt.LPARAM
    try:
        t0 = time.perf_counter()
        for idx_c, chunk in enumerate(chunks):
            if TURN_ABORT.is_set() or APP_EXIT.is_set():
                return
            if edit_hwnd:
                c_win = chunk.replace("\n", "\r\n")
                wbuf = ctypes.create_unicode_buffer(c_win)
                user32.SendMessageW(edit_hwnd, EM_REPLACESEL, 1, ctypes.addressof(wbuf))
            else:
                evs = _encode_chunk_events(chunk)
                if evs:
                    arr = (INPUT * len(evs))(*evs)
                    if user32.SendInput(len(evs), arr, cb_size) != len(evs):
                        _paste_unicode_text(norm[idx_c * (chunk_sz if animate else 1):])
                        return
            if step_sec > 0 and idx_c + 1 < len(chunks):
                target_t = t0 + (idx_c + 1) * step_sec
                rem = target_t - time.perf_counter()
                if rem > 0.001:
                    time.sleep(rem)
    finally:
        if timer_set and winmm is not None:
            try:
                winmm.timeEndPeriod(1)
            except Exception:
                pass


def _paste_unicode_text(text: str):
    """Put text onto the Windows clipboard and paste atomically via Ctrl+V."""
    import ctypes.wintypes as wt
    import time

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wt.HWND]
    user32.OpenClipboard.restype = wt.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wt.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wt.BOOL
    user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    user32.SetClipboardData.restype = wt.HANDLE
    kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wt.HGLOBAL
    kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalUnlock.restype = wt.BOOL
    kernel32.GlobalFree.argtypes = [wt.HGLOBAL]
    kernel32.GlobalFree.restype = wt.HGLOBAL

    clip_text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    data = (clip_text + "\0").encode("utf-16-le")
    hmem = kernel32.GlobalAlloc(0x0042, len(data))
    if not hmem:
        pyautogui.write(text, interval=0.01)
        return
    ptr = kernel32.GlobalLock(hmem)
    if not ptr:
        kernel32.GlobalFree(hmem)
        pyautogui.write(text, interval=0.01)
        return
    ctypes.memmove(ptr, data, len(data))
    kernel32.GlobalUnlock(hmem)

    opened = False
    for _ in range(5):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.02)

    if opened:
        pasted = False
        try:
            user32.EmptyClipboard()
            if user32.SetClipboardData(13, hmem):  # CF_UNICODETEXT = 13
                pasted = True
        finally:
            user32.CloseClipboard()
        if pasted:
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.05)
            return

    kernel32.GlobalFree(hmem)
    pyautogui.write(text, interval=0.01)


KEY_ALIASES = {
    "left_arrow": "left",
    "right_arrow": "right",
    "up_arrow": "up",
    "down_arrow": "down",
    "return": "enter",
    "esc": "escape",
    "control": "ctrl",
    "windows": "win",
    "del": "delete",
    "spacebar": "space",
    "volume_up": "volumeup",
    "volume_down": "volumedown",
    "volume_mute": "volumemute",
    "mute": "volumemute",
    "play_pause": "playpause",
    "media_play_pause": "playpause",
    "next_track": "nexttrack",
    "prev_track": "prevtrack",
}


def _fold_ascii(text: str) -> str:
    """Fold Unicode accents/Vietnamese đ and strip invisible format chars (e.g. Edge \\u200b)."""
    import unicodedata

    norm = unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(
        ch for ch in norm
        if not unicodedata.combining(ch) and unicodedata.category(ch) != "Cf"
    ).lower()


_BROWSER_SPECS = (
    (
        ("cococ", "coc coc", "cốc cốc", "coc coc browser", "cốc cốc browser", "cocos browser", "kaka browser", "kakao browser", "koko browser", "cacao browser"),
        "coc coc",
        (
            ("LOCALAPPDATA", r"CocCoc\Browser\Application\browser.exe"),
            ("ProgramFiles", r"CocCoc\Browser\Application\browser.exe"),
            ("ProgramFiles(x86)", r"CocCoc\Browser\Application\browser.exe"),
        ),
    ),
    (
        ("chrome", "google chrome"),
        "google chrome",
        (
            ("ProgramFiles", r"Google\Chrome\Application\chrome.exe"),
            ("ProgramFiles(x86)", r"Google\Chrome\Application\chrome.exe"),
            ("LOCALAPPDATA", r"Google\Chrome\Application\chrome.exe"),
        ),
    ),
    (
        ("edge", "msedge", "microsoft edge"),
        "microsoft edge",
        (
            ("ProgramFiles(x86)", r"Microsoft\Edge\Application\msedge.exe"),
            ("ProgramFiles", r"Microsoft\Edge\Application\msedge.exe"),
        ),
    ),
    (
        ("brave", "brave browser"),
        "brave",
        (
            ("ProgramFiles", r"BraveSoftware\Brave-Browser\Application\brave.exe"),
            ("LOCALAPPDATA", r"BraveSoftware\Brave-Browser\Application\brave.exe"),
        ),
    ),
    (
        ("firefox", "mozilla firefox"),
        "mozilla firefox",
        (
            ("ProgramFiles", r"Mozilla Firefox\firefox.exe"),
            ("ProgramFiles(x86)", r"Mozilla Firefox\firefox.exe"),
        ),
    ),
)
_PREFERRED_BROWSER = ""


def _browser_key_for_name(raw_name: str) -> str:
    low = _fold_ascii(raw_name.strip())
    for aliases, canonical, _ in _BROWSER_SPECS:
        if low in (_fold_ascii(a) for a in aliases):
            return canonical
    return ""


def _window_browser_key(title: str) -> str:
    """Extract canonical browser key from a window title like 'Amazon.in - Google Chrome'."""
    low = _fold_ascii(str(title or "").strip())
    if not low:
        return ""
    exact = _browser_key_for_name(low)
    if exact:
        return exact
    for aliases, canonical, _ in _BROWSER_SPECS:
        for a in aliases:
            fa = _fold_ascii(a)
            if low == fa or any(low.endswith(sep + fa) or (sep + fa + " -") in low for sep in (" - ", " \u2013 ", " \u2014 ")):
                return canonical
    return ""


def _find_browser_exe(canonical: str) -> str | None:
    for _, name, candidates in _BROWSER_SPECS:
        if name == canonical:
            for env_var, rel in candidates:
                base = os.environ.get(env_var, "")
                if base:
                    exe = pathlib.Path(base) / rel
                    if exe.is_file():
                        return str(exe)
    return None


_APP_PROC_ALIASES = {
    "file explorer": ("explorer.exe",),
    "explorer": ("explorer.exe",),
    "files": ("explorer.exe",),
    "vscode": ("code.exe",),
    "vs code": ("code.exe",),
    "visual studio code": ("code.exe",),
    "code": ("code.exe",),
    "terminal": ("windowsterminal.exe", "wt.exe"),
    "windows terminal": ("windowsterminal.exe", "wt.exe"),
    "powershell": ("powershell.exe", "pwsh.exe"),
    "cmd": ("cmd.exe",),
    "command prompt": ("cmd.exe",),
    "notepad": ("notepad.exe",),
    "paint": ("mspaint.exe",),
    "calculator": ("calculatorapp.exe", "calc.exe", "applicationframehost.exe"),
    "calc": ("calculatorapp.exe", "calc.exe", "applicationframehost.exe"),
    "task manager": ("taskmgr.exe",),
    "taskmgr": ("taskmgr.exe",),
    "spotify": ("spotify.exe",),
    "chrome": ("chrome.exe",),
    "google chrome": ("chrome.exe",),
    "edge": ("msedge.exe",),
    "microsoft edge": ("msedge.exe",),
    "brave": ("brave.exe",),
    "firefox": ("firefox.exe",),
    "mozilla firefox": ("firefox.exe",),
    "coc coc": ("browser.exe",),
    "cococ": ("browser.exe",),
    "vlc": ("vlc.exe",),
    "discord": ("discord.exe",),
    "postman": ("postman.exe",),
    "word": ("winword.exe",),
    "excel": ("excel.exe",),
    "powerpoint": ("powerpnt.exe",),
    "whatsapp": ("whatsapp.exe", "whatsapp.root.exe"),
    "settings": ("systemsettings.exe",),
}


def _window_class_and_exe(hwnd: int) -> tuple[str, str]:
    """Return (Win32 class name, executable filename lowercase) for a window handle."""
    cls_name = ""
    exe_name = ""
    if not hwnd:
        return cls_name, exe_name
    try:
        from ctypes import wintypes as wt

        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u32.GetClassNameW.restype = ctypes.c_int
        u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        u32.GetWindowThreadProcessId.restype = wt.DWORD
        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.OpenProcess.restype = wt.HANDLE
        k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        k32.QueryFullProcessImageNameW.restype = wt.BOOL
        k32.CloseHandle.argtypes = [wt.HANDLE]
        k32.CloseHandle.restype = wt.BOOL

        cls_buf = ctypes.create_unicode_buffer(128)
        u32.GetClassNameW(hwnd, cls_buf, 128)
        cls_name = cls_buf.value
        pid = wt.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value:
            hproc = k32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
            if hproc:
                try:
                    buf = ctypes.create_unicode_buffer(512)
                    sz = wt.DWORD(512)
                    if k32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(sz)):
                        exe_name = buf.value.rsplit("\\", 1)[-1].lower()
                finally:
                    k32.CloseHandle(hproc)
    except Exception:
        pass
    return cls_name, exe_name


def _matching_windows(needle: str, exclude_browsers: bool = False) -> list:
    """Return visible open windows matching needle by title, File Explorer class, or executable name."""
    f_needle = _fold_ascii(" ".join(needle.strip().split()))
    if not f_needle:
        return []
    compact_needle = "".join(ch for ch in f_needle if ch.isalnum()) if (" " not in f_needle and len(f_needle) >= 5) else ""
    alias_exes = _APP_PROC_ALIASES.get(f_needle, ())
    wants_explorer = f_needle in ("file explorer", "explorer", "files", "this pc", "my computer")
    fg_hwnd = ctypes.windll.user32.GetForegroundWindow()
    hits = []
    for w in pyautogui.getAllWindows():
        try:
            if not w.title or not getattr(w, "visible", True):
                continue
            is_min = bool(getattr(w, "isMinimized", False))
            ww = int(getattr(w, "width", 0) or 0)
            wh = int(getattr(w, "height", 0) or 0)
        except Exception:
            continue
        if not is_min and (ww <= 4 or wh <= 4):
            continue
        f_title = _fold_ascii(w.title.strip())
        if f_title in ("jarvis", "jarviscaption") and f_needle not in ("jarvis", "jarviscaption"):
            continue
        hwnd = int(getattr(w, "_hWnd", 0) or 0)
        cls_name, exe_name = _window_class_and_exe(hwnd) if hwnd else ("", "")
        if cls_name in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            continue
        if exclude_browsers and any(b in f_title for b in ("chrome", "edge", "firefox", "brave", "coc coc")):
            continue

        title_match = f_needle in f_title or (
            compact_needle and compact_needle in "".join(ch for ch in f_title if ch.isalnum())
        )
        explorer_match = wants_explorer and cls_name in ("CabinetWClass", "ExploreWClass")
        exe_match = False
        if not title_match and exe_name:
            if alias_exes and exe_name in alias_exes:
                if exe_name == "explorer.exe":
                    exe_match = cls_name in ("CabinetWClass", "ExploreWClass")
                elif exe_name == "applicationframehost.exe":
                    exe_match = f_needle in f_title
                else:
                    exe_match = True
            elif len(f_needle) >= 4 and f_needle in exe_name.removesuffix(".exe"):
                exe_match = True

        if not (title_match or explorer_match or exe_match):
            continue
        rank = (
            0 if title_match else (1 if explorer_match else 2),
            0 if (is_min or (ww > 80 and wh > 60)) else 1,
            0 if (hwnd and hwnd == fg_hwnd) else 1,
            -(max(0, ww) * max(0, wh)),
        )
        hits.append((rank, w))
    hits.sort(key=lambda item: item[0])
    return [w for _, w in hits]


def _activate_window(win) -> None:
    """Restore if minimized and reliably bring a PyGetWindow window to the Windows foreground."""
    try:
        if getattr(win, "isMinimized", False):
            win.restore()
    except Exception:
        pass
    try:
        win.activate()
    except Exception:
        pass
    hwnd = getattr(win, "_hWnd", None)
    if isinstance(hwnd, int) and hwnd > 0:
        try:
            u32 = ctypes.windll.user32
            if u32.IsIconic(hwnd):
                u32.ShowWindow(hwnd, 9)  # SW_RESTORE
            fg = u32.GetForegroundWindow()
            if fg and fg != hwnd:
                k32 = ctypes.windll.kernel32
                cur_tid = k32.GetCurrentThreadId()
                fg_tid = u32.GetWindowThreadProcessId(fg, None)
                if fg_tid and fg_tid != cur_tid:
                    u32.AttachThreadInput(fg_tid, cur_tid, True)
                    try:
                        u32.BringWindowToTop(hwnd)
                        u32.SetForegroundWindow(hwnd)
                    finally:
                        u32.AttachThreadInput(fg_tid, cur_tid, False)
                else:
                    u32.BringWindowToTop(hwnd)
                    u32.SetForegroundWindow(hwnd)
            else:
                u32.BringWindowToTop(hwnd)
                u32.SetForegroundWindow(hwnd)
            if u32.GetForegroundWindow() != hwnd and hasattr(u32, "SwitchToThisWindow"):
                u32.SwitchToThisWindow(hwnd, True)
        except Exception:
            pass


def _all_browser_windows() -> list:
    """Return open browser windows ordered with active/preferred browser first."""
    seen_ids: set[int] = set()
    ordered: list = []
    pref_win = _find_target_browser_window()
    if pref_win is not None:
        key = getattr(pref_win, "_hWnd", None) or id(pref_win)
        seen_ids.add(key)
        ordered.append(pref_win)
    for _, canonical, _ in _BROWSER_SPECS:
        for win in _matching_windows(canonical, exclude_browsers=False):
            key = getattr(win, "_hWnd", None) or id(win)
            if key not in seen_ids:
                seen_ids.add(key)
                ordered.append(win)
    return ordered


def _active_or_preferred_browser() -> str:
    """Return canonical browser of the foreground window, or last opened browser if still open."""
    f_active = _fold_ascii(_active_window_title())
    for _, canonical, _ in _BROWSER_SPECS:
        if canonical in f_active:
            return canonical
    if _PREFERRED_BROWSER and _matching_windows(_PREFERRED_BROWSER):
        return _PREFERRED_BROWSER
    return ""


def _find_app_window(needle: str, exclude_browsers: bool = False):
    """Return first matching non-browser/app window or None."""
    matches = _matching_windows(needle, exclude_browsers=exclude_browsers)
    return matches[0] if matches else None


def _find_target_browser_window():
    """Return an active or preferred open browser window suitable for tab operations."""
    pref = _active_or_preferred_browser()
    if pref:
        hits = _matching_windows(pref, exclude_browsers=False)
        if hits:
            return hits[0]
    for _, canonical, _ in _BROWSER_SPECS:
        hits = _matching_windows(canonical, exclude_browsers=False)
        if hits:
            return hits[0]
    return None


def _get_browser_tabs(win) -> list[dict]:
    """Read open browser TabItem elements via Windows UIA, identifying active vs inactive tabs."""
    tabs: list[dict] = []
    hwnd = getattr(win, "_hWnd", None)
    if not hwnd:
        return tabs
    page_title = win.title or ""
    for suffix in (" - Google Chrome", " - Cốc Cốc", " - Coc Coc", " - Microsoft Edge", " - Brave", " - Mozilla Firefox"):
        if _fold_ascii(page_title).endswith(_fold_ascii(suffix)):
            page_title = page_title[: -len(suffix)].strip()
            break
    f_page = _fold_ascii(page_title)

    with auto.UIAutomationInitializerInThread():
        try:
            ctrl = auto.ControlFromHandle(hwnd)
        except Exception:
            return tabs
        if not ctrl or not ctrl.Exists(0, 0):
            return tabs
        doc_bounds = None
        doc = _browser_document_root(ctrl)
        if doc is not None:
            try:
                rc_doc = doc.BoundingRectangle
                if rc_doc and rc_doc.width() > 50 and rc_doc.height() > 50:
                    doc_bounds = (rc_doc.left, rc_doc.top, rc_doc.right, rc_doc.bottom)
            except Exception:
                pass
        raw_el = getattr(ctrl, "Element", None)
        if raw_el is None:
            return tabs
        try:
            import uiautomation.uiautomation as _u

            uia = _u._AutomationClient.instance().IUIAutomation
            cond = uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.TabItemControl)
            cr = uia.CreateCacheRequest()
            cr.AddProperty(_u.PropertyId.NameProperty)
            cr.AddProperty(_u.PropertyId.BoundingRectangleProperty)
            cr.AddProperty(_u.PropertyId.IsOffscreenProperty)
            cr.AddProperty(_u.PropertyId.SelectionItemIsSelectedProperty)
            arr = raw_el.FindAllBuildCache(4, cond, cr)
            if not arr:
                return tabs
            win_top = getattr(win, "top", 0) or 0
            seen = set()
            for i in range(arr.Length):
                try:
                    el = arr.GetElement(i)
                    if el.CachedIsOffscreen:
                        continue
                    rc = el.CachedBoundingRectangle
                    if not rc or (rc.right - rc.left) <= 12 or (rc.bottom - rc.top) <= 10:
                        continue
                    cx = (rc.left + rc.right) // 2
                    cy = (rc.top + rc.bottom) // 2
                    if doc_bounds is not None:
                        dl, dt, dr, db = doc_bounds
                        if dl <= cx <= dr and dt <= cy <= db:
                            continue
                    elif rc.top > win_top + 180:
                        continue
                    title = (el.CachedName or "").strip() or f"Tab {len(tabs) + 1}"
                    try:
                        is_sel = bool(el.GetCachedPropertyValue(_u.PropertyId.SelectionItemIsSelectedProperty))
                    except Exception:
                        is_sel = False
                    key = (cx // 6, cy // 6)
                    if key not in seen:
                        seen.add(key)
                        tabs.append({"title": title, "active": is_sel, "cx": cx, "cy": cy})
                except Exception:
                    continue
        except Exception:
            return []

    if tabs and sum(1 for t in tabs if t["active"]) != 1 and f_page:
        for t in tabs:
            t["active"] = False
        matched = [t for t in tabs if _fold_ascii(t["title"]) == f_page] or [
            t for t in tabs if _fold_ascii(t["title"]).startswith(f_page[:24]) or f_page.startswith(_fold_ascii(t["title"])[:24])
        ]
        if matched:
            matched[0]["active"] = True

    tabs.sort(key=lambda t: (t["cx"], t["cy"]))
    for idx, t in enumerate(tabs, 1):
        t["index"] = idx
    return tabs


def _close_browser_tab(win, tab: dict, prev_count: int) -> bool:
    """Close a single browser tab (active or inactive) cleanly and poll until tab count drops without COMError crashes."""
    hwnd = getattr(win, "_hWnd", None)
    u32 = ctypes.windll.user32 if isinstance(hwnd, int) and hwnd > 0 else None
    was_real_win = bool(u32 and u32.IsWindow(hwnd))
    target_title = str(tab.get("title") or "").strip()

    def _check_closed() -> bool:
        if was_real_win and u32 and not u32.IsWindow(hwnd):
            return True
        cur = _get_browser_tabs(win)
        if not cur:
            if not was_real_win:
                return True
            return bool(u32 and not u32.IsWindow(hwnd))
        if len(cur) < prev_count:
            return True
        if target_title and _match_tab_entry(cur, target_title) is None:
            return True
        return False

    def _wait_closed(budget: float = 0.95) -> bool:
        dl = time.monotonic() + budget
        while time.monotonic() < dl:
            if _check_closed():
                return True
            time.sleep(0.025)
        return _check_closed()

    # Middle-click the tab directly first: avoids keyboard-focus stalls and closes both active & inactive tabs cleanly.
    pyautogui.moveTo(tab["cx"], tab["cy"], duration=0.01)
    pyautogui.middleClick(tab["cx"], tab["cy"])
    if _wait_closed(0.95):
        return True

    # Fallback 1: look for child Close button on that TabItem (guarded against live UIA teardown COMError).
    try:
        with auto.UIAutomationInitializerInThread():
            ctrl = auto.ControlFromHandle(hwnd)
            if ctrl and ctrl.Exists(0, 0):
                from collections import deque
                q = deque([(ctrl, 0)])
                while q:
                    c, d = q.popleft()
                    try:
                        ctype = c.ControlTypeName
                    except Exception:
                        continue
                    if ctype == "TabItemControl":
                        try:
                            rc = c.BoundingRectangle
                        except Exception:
                            continue
                        if rc and rc.left <= tab["cx"] <= rc.right and rc.top <= tab["cy"] <= rc.bottom:
                            try:
                                children = c.GetChildren()
                            except Exception:
                                continue
                            for ch in children:
                                try:
                                    if ch.ControlTypeName == "ButtonControl":
                                        brc = ch.BoundingRectangle
                                        if brc and brc.width() > 4 and brc.height() > 4:
                                            pyautogui.click((brc.left + brc.right) // 2, (brc.top + brc.bottom) // 2)
                                            if _wait_closed(0.75):
                                                return True
                                except Exception:
                                    continue
                    elif d < 8:
                        try:
                            children = c.GetChildren()
                        except Exception:
                            continue
                        for ch in children:
                            q.append((ch, d + 1))
    except Exception:
        if _wait_closed(0.25):
            return True

    # Fallback 2 for active tab: ONLY send Ctrl+W if the target tab is STILL the active tab (never kill an adjacent tab!).
    if tab.get("active"):
        cur_now = _get_browser_tabs(win)
        still_active = bool(cur_now) and (
            any(t.get("active") and (not target_title or _match_tab_entry([t], target_title) is not None) for t in cur_now)
        )
        if still_active:
            if not getattr(win, "isActive", True):
                _activate_window(win)
                time.sleep(0.03)
            pyautogui.hotkey("ctrl", "w")
            if _wait_closed(0.55):
                return True
        elif cur_now and _wait_closed(0.45):
            return True

    return _check_closed()


def _match_tab_entry(tabs: list[dict], target: str) -> dict | None:
    if not target:
        return None
    if target.isdigit():
        idx = int(target)
        for t in tabs:
            if t["index"] == idx:
                return t
    f_t = _fold_ascii(target)
    for t in tabs:
        if f_t in _fold_ascii(t["title"]):
            return t
    return None


def _run_manage_tabs(args: dict) -> tuple[dict, str | None]:
    """Handle list, switch, close, close_others, close_left, and close_right on browser tabs."""
    action = str(args.get("action") or "list").strip().lower()
    target = str(args.get("target") or "").strip()
    if action == "close" and any(w in target.lower() for w in ("inactive", "other", "rest", "background")):
        action = "close_others"
    win = _find_target_browser_window()
    if win is None:
        return {"ok": False, "error": "No open browser window found."}, None
    if getattr(win, "isMinimized", False) or not getattr(win, "isActive", False):
        _activate_window(win)
        time.sleep(0.08)

    tabs = _get_browser_tabs(win)
    if not tabs:
        return {"ok": False, "error": f"Could not read tabs in '{win.title}'."}, None

    if action == "list":
        return {
            "ok": True,
            "window": win.title,
            "count": len(tabs),
            "tabs": [{"index": t["index"], "title": t["title"], "active": t["active"]} for t in tabs],
        }, None

    before_thumb = _screen_thumb()
    if action == "switch":
        hit = _match_tab_entry(tabs, target)
        if not hit:
            return {"ok": False, "error": f"No tab matching '{target}'.", "tabs": [t["title"] for t in tabs]}, None
        if hit["active"]:
            _activate_window(win)
            return _verify_after_action({"ok": True, "already_active": True, "switched_to": hit["title"]}, delay=0.08, before_thumb=before_thumb)
        pyautogui.moveTo(hit["cx"], hit["cy"], duration=0.02)
        pyautogui.click(hit["cx"], hit["cy"])
        return _verify_after_action({"ok": True, "switched_to": hit["title"]}, delay=0.14, before_thumb=before_thumb)

    if action == "close":
        if target:
            hit = _match_tab_entry(tabs, target)
            if not hit:
                return {"ok": False, "error": f"No tab matching '{target}'.", "tabs": [t["title"] for t in tabs]}, None
        else:
            actives = [t for t in tabs if t["active"]]
            hit = actives[0] if actives else tabs[-1]
        closed = _close_browser_tab(win, hit, len(tabs))
        rem_tabs = [t["title"] for t in _get_browser_tabs(win)]
        res_close = {"ok": closed, "closed_tab": hit["title"], "remaining_tabs": rem_tabs}
        if not closed:
            res_close["error"] = f"Could not verify closing tab '{hit['title']}'; use click_ui_element or press_hotkey(['ctrl', 'w']) if active."
        return _verify_after_action(
            res_close,
            delay=0.0,
            before_thumb=before_thumb,
        )

    if action in ("close_others", "close_left", "close_right"):
        actives = [t for t in tabs if t["active"]]
        if len(actives) != 1:
            return {
                "ok": False,
                "error": "Could not safely identify which tab is active; refusing to close tabs blindly.",
                "tabs": [{"index": t["index"], "title": t["title"], "active": t["active"]} for t in tabs],
            }, capture_screen_jpeg_b64(grid=True)
        limit = max(1, int(float(args["count"]))) if args.get("count") else None
        closed_titles: list[str] = []
        max_iters = limit if limit is not None else max(1, len(tabs) - 1)
        for _ in range(max_iters):
            cur_tabs = _get_browser_tabs(win)
            cur_actives = [t for t in cur_tabs if t["active"]]
            if len(cur_actives) != 1:
                break
            act = cur_actives[0]
            if action == "close_others":
                candidates = [t for t in cur_tabs if not t["active"]]
            elif action == "close_left":
                candidates = [t for t in cur_tabs if not t["active"] and t["cx"] < act["cx"]]
            else:
                candidates = [t for t in cur_tabs if not t["active"] and t["cx"] > act["cx"]]
            if not candidates:
                break
            pick = max(candidates, key=lambda t: t["cx"])
            if not _close_browser_tab(win, pick, len(cur_tabs)):
                break
            closed_titles.append(pick["title"])
        remaining = [t["title"] for t in _get_browser_tabs(win)]
        return _verify_after_action(
            {
                "ok": True,
                "action": action,
                "kept_active": actives[0]["title"],
                "closed_count": len(closed_titles),
                "closed_tabs": closed_titles,
                "remaining_tabs": remaining,
            },
            delay=0.12,
            before_thumb=before_thumb,
        )

    return {"ok": False, "error": f"Unknown manage_tabs action '{action}'."}, None


_START_APPS_CACHE: tuple[float, list[tuple[str, str]]] | None = None
_START_APPS_LOCK = threading.Lock()
_START_APPS_FETCH_LOCK = threading.Lock()
_START_APPS_DISK_MAX_AGE = 43200.0  # 12h disk cache; refreshes asynchronously after 300s


def _start_apps_cache_path() -> pathlib.Path:
    return jarvis_config.get_user_config_dir() / "start_apps_cache.json"


def _load_start_apps_disk_cache() -> tuple[float, list[tuple[str, str]]] | None:
    try:
        cp = _start_apps_cache_path()
        if not cp.exists():
            return None
        data = json.loads(cp.read_text(encoding="utf-8"))
        saved_at = float(data.get("ts") or 0.0)
        raw_items = data.get("items") or []
        if not saved_at or (time.time() - saved_at) > _START_APPS_DISK_MAX_AGE or not isinstance(raw_items, list):
            return None
        parsed = [(str(n), str(pt)) for n, pt in raw_items if n and pt]
        return (saved_at, parsed) if parsed else None
    except Exception:
        return None


def _save_start_apps_disk_cache(items: list[tuple[str, str]]) -> None:
    try:
        cp = _start_apps_cache_path()
        cp.parent.mkdir(parents=True, exist_ok=True)
        payload = {"ts": time.time(), "items": [[n, pt] for n, pt in items]}
        cp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _get_start_apps(force_refresh: bool = False) -> list[tuple[str, str]]:
    """Enumerate installed Windows apps via shell:AppsFolder plus Start Menu/Desktop .lnk shortcuts (with fast disk cache)."""
    global _START_APPS_CACHE
    if not force_refresh:
        with _START_APPS_LOCK:
            if _START_APPS_CACHE is not None and (time.monotonic() - _START_APPS_CACHE[0]) < 300.0:
                return _START_APPS_CACHE[1]
        disk_hit = _load_start_apps_disk_cache()
        if disk_hit is not None:
            saved_at, disk_items = disk_hit
            with _START_APPS_LOCK:
                _START_APPS_CACHE = (time.monotonic(), disk_items)
            if (time.time() - saved_at) > 300.0:
                threading.Thread(target=_get_start_apps, kwargs={"force_refresh": True}, daemon=True).start()
            return disk_items

    with _START_APPS_FETCH_LOCK:
        with _START_APPS_LOCK:
            if not force_refresh and _START_APPS_CACHE is not None and (time.monotonic() - _START_APPS_CACHE[0]) < 300.0:
                return _START_APPS_CACHE[1]

        items: list[tuple[str, str]] = []
        seen_names: set[str] = set()
        com_inited = False
        try:
            import comtypes
            import comtypes.client

            comtypes.CoInitialize()
            com_inited = True
            shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
            folder = shell.NameSpace("shell:AppsFolder")
            if folder is not None:
                for entry in folder.Items():
                    name = str(getattr(entry, "Name", "") or "").strip()
                    path = str(getattr(entry, "Path", "") or "").strip()
                    if name and path:
                        items.append((name, path))
                        seen_names.add(name.lower())
        except Exception:
            pass
        finally:
            if com_inited:
                try:
                    import comtypes
                    comtypes.CoUninitialize()
                except Exception:
                    pass

        lnk_roots = (
            pathlib.Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            pathlib.Path(os.environ.get("ProgramData", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            pathlib.Path(os.environ.get("USERPROFILE", "")) / "Desktop",
            pathlib.Path(os.environ.get("USERPROFILE", "")) / "OneDrive" / "Desktop",
            pathlib.Path(os.environ.get("PUBLIC", "")) / "Desktop",
        )
        for root in lnk_roots:
            if not str(root) or not root.exists():
                continue
            try:
                for lnk in root.rglob("*.lnk"):
                    stem = lnk.stem.strip()
                    if stem and stem.lower() not in seen_names:
                        items.append((stem, str(lnk)))
                        seen_names.add(stem.lower())
            except Exception:
                continue

        if items:
            _save_start_apps_disk_cache(items)
        with _START_APPS_LOCK:
            _START_APPS_CACHE = (time.monotonic(), items)
        return items


def _find_start_app(query: str) -> tuple[str, str] | None:
    """Find best matching installed Windows Start/AppsFolder application for a spoken name."""
    import re
    from difflib import SequenceMatcher

    q = " ".join(query.lower().split())
    if not q:
        return None
    q_alnum = re.sub(r"[^a-z0-9]+", "", q)
    q_tokens = re.findall(r"[a-z0-9]+", q)
    wants_help = any(w in q for w in ("help", "manual", "doc", "faq", "uninstall"))
    junk_exts = (".chm", ".url", ".html", ".htm", ".txt", ".pdf", ".hlp")
    junk_words = ("uninstall", "documentation", "release notes", "faq", "visit ", "manuals", "readme")

    best_score = -1.0
    best_item: tuple[str, str] | None = None
    for name, target in _get_start_apps():
        low = " ".join(name.lower().split())
        low_t = target.lower()
        if low.startswith("ms-resource:"):
            continue
        if not wants_help and (
            low_t.startswith(("http://", "https://"))
            or low_t.endswith(junk_exts)
            or any(jw in low for jw in junk_words)
        ):
            continue

        low_alnum = re.sub(r"[^a-z0-9]+", "", low)
        if low == q or (q_alnum and low_alnum == q_alnum):
            base = 100.0 if low == q else 95.0
        elif low.startswith(q):
            base = 85.0
        elif q in low or (len(q_alnum) >= 3 and q_alnum in low_alnum):
            base = 70.0
        elif len(q_tokens) >= 2 and all(t in low for t in q_tokens):
            base = 60.0
        elif len(q) >= 4:
            ratio = SequenceMatcher(None, q, low).ratio()
            if ratio < 0.80:
                continue
            base = 45.0 + ratio * 10.0
        else:
            continue

        bonus = 0.0
        if "_crx_" not in low_t:
            bonus += 5.0
        if low_t.endswith((".exe", ".lnk")) or "!app" in low_t or low_t.startswith("google."):
            bonus += 2.0
        bonus += 0.5 / max(1, len(low))
        score = base + bonus
        if score > best_score:
            best_score = score
            best_item = (name, target)
    return best_item


_STATUS_CALLBACK = None


def _report_status(message: str, *, persist: bool = False, clear: bool = False) -> None:
    """Display transient or persistent status updates (e.g. slow/offline network) in logs and the Jarvis HUD."""
    msg = " ".join(str(message or "").split())
    cb = _STATUS_CALLBACK
    if clear:
        if cb is not None:
            try:
                cb("", persist=False, done=True)
            except TypeError:
                try:
                    cb("")
                except Exception:
                    pass
            except Exception:
                pass
        return
    if not msg:
        return
    print(f"[STATUS] {msg}", flush=True)
    if cb is not None:
        try:
            if persist:
                cb(msg, persist=True, done=False)
            else:
                cb(msg)
        except TypeError:
            try:
                cb(msg)
            except Exception:
                pass
        except Exception:
            pass


_NET_ERRNOS = frozenset({11001, 11002, 11004, 10050, 10051, 10052, 10053, 10054, 10060, 10061, 10065, 101, 104, 110, 111, 113})
_NET_ERR_TOKENS = (
    "getaddrinfo failed", "timed out", "timeout", "network is unreachable",
    "host is unreachable", "no such host", "connection refused", "connection reset",
    "name resolution", "cannot assign requested address", "failed to connect",
    "no close frame", "network lost", "temporary failure",
)


def _is_network_error(exc: BaseException) -> bool:
    """Return True for DNS/offline/socket/timeout errors (never for API key rejection)."""
    import socket as _sock_ne

    resp = getattr(exc, "response", None)
    status_code = getattr(resp, "status_code", None)
    low = str(exc or "").lower()
    if status_code in (400, 401, 403) or any(
        tok in low for tok in ("api key", "api_key_invalid", "permission_denied", "http 401", "http 403")
    ):
        return False
    if isinstance(exc, (TimeoutError, ConnectionError, _sock_ne.gaierror)):
        return True
    err_no = getattr(exc, "errno", None)
    if err_no in _NET_ERRNOS:
        return True
    if isinstance(exc, OSError) and any(tok in low for tok in _NET_ERR_TOKENS):
        return True
    return any(tok in low for tok in _NET_ERR_TOKENS)


def _check_network_reachable(
    host: str = "generativelanguage.googleapis.com",
    port: int = 443,
    timeout: float = 1.5,
) -> tuple[bool, float]:
    """Fast DNS+TCP reachability probe (no HTTP/API quota). Returns (reachable, elapsed_ms)."""
    import socket as _sock_cr

    t0 = time.perf_counter()
    s = None
    try:
        s = _sock_cr.create_connection((host, port), timeout=timeout)
        return True, (time.perf_counter() - t0) * 1000.0
    except Exception:
        return False, (time.perf_counter() - t0) * 1000.0
    finally:
        if s is not None:
            try:
                s.close()
            except Exception:
                pass


def _os_internet_connected() -> bool:
    """Instant Windows network adapter connectivity check (<1ms via wininet)."""
    try:
        flags = ctypes.c_ulong(0)
        return bool(ctypes.windll.wininet.InternetGetConnectedState(ctypes.byref(flags), 0))
    except Exception:
        return True


def _canonical_app_key(raw: str) -> str:
    """Normalize app names, desktop URIs, and matching web domains into a canonical app/service key."""
    s = " ".join(str(raw or "").strip().lower().split())
    if not s:
        return ""
    if s == "spotify" or s.startswith("spotify:") or "spotify.com" in s:
        return "spotify"
    if "whatsapp" in s or s.startswith("whatsapp:"):
        return "whatsapp"
    if "youtube" in s or "youtu.be" in s:
        return "youtube"
    if "hotstar" in s:
        return "hotstar"
    if "netmirror" in s or "net11" in s:
        return "netmirror"
    if "instagram" in s:
        return "instagram"
    if "netflix" in s:
        return "netflix"
    if "swiggy" in s:
        return "swiggy"
    if "bookmyshow" in s:
        return "bookmyshow"
    if "amazon" in s or "amzn." in s:
        return "amazon"
    if "flipkart" in s:
        return "flipkart"
    if "linkedin" in s:
        return "linkedin"
    if "github" in s:
        return "github"
    if "gmail" in s or "mail.google" in s:
        return "gmail"
    if s == "google" or "www.google." in s or "google.com" in s or "google.co." in s or "google.in" in s:
        return "google"
    if "chatgpt" in s:
        return "chatgpt"
    if "primevideo" in s or s == "prime video":
        return "prime video"
    if s in ("calc", "calculator", "calc.exe"):
        return "calculator"
    if s in ("notepad", "notepad.exe"):
        return "notepad"
    bkey = _window_browser_key(s)
    if bkey:
        return bkey
    return _resolve_url(s) or s


def _extract_action_queue(text: str) -> list[str]:
    """Split a compound spoken request into ordered action clauses when 2+ actions exist."""
    import re as _re_q

    raw = " ".join(str(text or "").split())
    if not raw:
        return []
    # Drop pure wake/meta preamble if followed by concrete commands.
    cleaned = _re_q.sub(
        r"^(?:hey\s+jarvis|ok(?:ay)?\s+jarvis|jarvis)[,.\s]+",
        "",
        raw,
        flags=_re_q.IGNORECASE,
    ).strip()
    cleaned = _re_q.sub(
        r"^(?:listen\s+carefully(?:\s+and)?|do\s+all(?:\s+\w+)?\s+tasks?\s+one\s+by\s+one)[,.\s]+",
        "",
        cleaned,
        flags=_re_q.IGNORECASE,
    ).strip()
    if not cleaned:
        return []
    # Split on sentence boundaries, semicolons, sequencing markers, and ", and <verb>".
    parts = _re_q.split(
        r"(?:[.!?]\s+|;\s+|,\s*(?:and\s+)?(?:then|after\s+that|afterwards|next|second|third|fourth|fifth|sixth|finally)\b|\s+(?:and\s+then|after\s+that|afterwards|and\s+finally)\s+|,\s+and\s+(?=(?:open|go|search|find|play|pause|stop|resume|type|write|send|message|click|close|scroll|calculate|compute|press|switch|mute|unmute|focus)\b))",
        cleaned,
        flags=_re_q.IGNORECASE,
    )
    clauses = [p.strip(" ,.") for p in parts if p and p.strip(" ,.")]
    if len(clauses) <= 1:
        # Also detect two distinct action phrases joined by plain " then " or " and " with verbs.
        sub = _re_q.split(
            r"\s+(?:then|and)\s+(?=(?:open|go\s+to|search|find|play|type|write|send|message|close|calculate|compute|switch)\b)",
            cleaned,
            flags=_re_q.IGNORECASE,
        )
        clauses = [p.strip(" ,.") for p in sub if p and p.strip(" ,.")]
    return clauses


def _has_pending_in_app_work(user_text: str, app_key: str, executed_steps: list[str]) -> bool:
    """Return True if the user asked for actions inside `app_key` that have not completed yet."""
    import re as _re_w

    app_tok = _canonical_app_key(app_key) or " ".join(str(app_key or "").lower().split())
    if not user_text or not app_tok:
        return False

    clauses = _extract_action_queue(user_text) or [" ".join(str(user_text).split())]
    aliases = {app_tok}
    if app_tok == "calculator":
        aliases.add("calc")
    elif app_tok == "youtube":
        aliases.add("youtube.com")

    def _mentions_app(cl_low: str, tok_set: set[str]) -> bool:
        return any(_re_w.search(rf"(?<![a-z0-9]){_re_w.escape(t)}(?![a-z0-9])", cl_low) for t in tok_set)

    # Collect clauses belonging to `app_tok` until a subsequent clause switches to another app.
    collecting = False
    relevant_segments: list[str] = []
    for cl in clauses:
        cl_low = cl.lower()
        if _mentions_app(cl_low, aliases):
            collecting = True
            relevant_segments.append(cl_low)
            continue
        if collecting:
            if _re_w.search(r"^(?:then|next|second|third|fourth|fifth|sixth|finally|after\s+that)[,\s]+(?:open|launch|switch\s+to|go\s+to)\b|\b(?:open|launch|switch\s+to)\s+[a-z0-9]+", cl_low):
                break
            relevant_segments.append(cl_low)

    if not relevant_segments:
        return False
    combined = " ; ".join(relevant_segments)
    # Strip only "open/switch to <app>" phrases so trailing "and calculate/write/search..." stays intact.
    alias_pat = "|".join(_re_w.escape(a) for a in sorted(aliases, key=len, reverse=True))
    stripped = _re_w.sub(
        rf"\b(?:open|launch|switch\s+to|go\s+to)\s+(?:the\s+)?(?:{alias_pat})(?:\s+(?:app|desktop|browser))?\b",
        " ",
        combined,
    )
    action_words = (
        "search",
        "find",
        "play",
        "buy",
        "order",
        "add",
        "book",
        "select",
        "watch",
        "save",
        "type",
        "write",
        "send",
        "message",
        "compute",
        "calculate",
        "click",
        "press",
        "scroll",
        "mute",
        "unmute",
        "pause",
        "stop",
        "resume",
        "close",
        "monitor",
        "watch",
        "reply",
        "create",
        "make",
        "delete",
        "remove",
        "duplicate",
        "rename",
        "edit",
        "insert",
        "copy",
        "paste",
        "cut",
        "undo",
        "redo",
        "print",
        "present",
        "fullscreen",
        "zoom",
        "refresh",
        "reload",
        "attach",
        "download",
        "upload",
        "share",
        "forward",
        "reply",
    )
    if not any(_re_w.search(rf"\b{_re_w.escape(w)}\b", stripped) for w in action_words):
        return False

    app_steps = [s.split(":", 1)[1] for s in executed_steps if s.startswith(f"{app_tok}:")]
    mutating_steps = [st for st in app_steps if st not in ("open_app", "focus_window", "see_screen", "list_ui_elements", "list_open_windows")]
    if not mutating_steps:
        return True
    needs_typing = any(_re_w.search(rf"\b{w}\b", stripped) for w in ("type", "write", "send", "message"))
    if needs_typing and not any(st in ("type_text", "press_hotkey") for st in mutating_steps):
        return True
    needs_math = any(_re_w.search(rf"\b{w}\b", stripped) for w in ("compute", "calculate"))
    if needs_math and not any(st == "type_text" for st in mutating_steps) and mutating_steps.count("click_ui_element") < 3:
        return True
    needs_post_search_play = any(_re_w.search(rf"\b{w}\b", stripped) for w in ("search", "find")) and bool(_re_w.search(r"\bplay\b", stripped))
    if needs_post_search_play:
        if "type_text" not in mutating_steps:
            return True
        last_type_idx = len(mutating_steps) - 1 - mutating_steps[::-1].index("type_text")
        if not any(st in ("click_ui_element", "click_tag", "click_screen", "press_hotkey") for st in mutating_steps[last_type_idx + 1 :]):
            return True
    return False


def _build_queue_hint(clauses: list[str], executed_steps: list[str], current_app: str, user_text: str = "", opened_apps: list[str] | None = None) -> dict | None:
    """Return a concise multi-step progress reminder when handling compound requests."""
    import re as _re_h

    if len(clauses) < 2:
        return None
    numbered = [f"{idx + 1}. {c}" for idx, c in enumerate(clauses[:10])]
    hint: dict = {
        "total_clauses": len(clauses),
        "full_request_queue": numbered,
        "current_app": current_app or "desktop",
        "actions_executed": len(executed_steps),
        "queue_reminder": (
            "Compound queue active: verify EVERY clause in `full_request_queue` is completely done "
            "(not just open_app — also search/play/type/send/calculate inside each app) before finishing."
        ),
    }
    if user_text:
        seen_cands: list[str] = list(opened_apps or [])
        for cl in clauses:
            for m in _re_h.finditer(r"\b(?:open|launch|switch\s+to|go\s+to)\s+(?:the\s+)?([a-z0-9.]+)", cl.lower()):
                ck = _canonical_app_key(m.group(1))
                if ck and ck not in seen_cands:
                    seen_cands.append(ck)
        pending_apps = [c for c in seen_cands if _has_pending_in_app_work(user_text, c, executed_steps)]
        if pending_apps:
            hint["incomplete_app_tasks"] = pending_apps
    return hint


def _uia_fast_ready(ctrl, mode: str) -> bool | None:
    """Fast O(1)-C++ FindFirst readiness probe (< 2ms); returns None for mock test stubs without Element.FindFirst."""
    raw_el = getattr(ctrl, "Element", None)
    if raw_el is None or not hasattr(raw_el, "FindFirst"):
        return None
    try:
        import uiautomation.uiautomation as _u

        uia = _u._AutomationClient.instance().IUIAutomation
        if mode == "whatsapp":
            wa_names = ("Search or start a new chat", "Chats", "Link with phone number", "Continue", "Use WhatsApp here")
            cond = uia.CreateOrConditionFromArray([
                uia.CreatePropertyCondition(_u.PropertyId.NameProperty, nm) for nm in wa_names
            ])
            if raw_el.FindFirst(4, cond) is not None:
                return True
            fb_items = _uia_find_all_cached(ctrl, ("ButtonControl", "EditControl"), budget=0.14, max_scan=12)
            return bool(fb_items and len(fb_items) >= 6)
        if mode in ("web", "browser", "electron"):
            cond = uia.CreateOrConditionFromArray([
                uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.ButtonControl),
                uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.EditControl),
                uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.HyperlinkControl),
            ])
            return raw_el.FindFirst(4, cond) is not None
        if mode == "desktop":
            cls_d = (getattr(ctrl, "ClassName", "") or "").lower()
            is_uwp_frame = cls_d == "applicationframewindow"
            ready_cts = [
                _u.ControlType.DocumentControl,
                _u.ControlType.TabItemControl,
                _u.ControlType.ListItemControl,
                _u.ControlType.TreeItemControl,
            ]
            if not is_uwp_frame:
                ready_cts.insert(0, _u.ControlType.EditControl)
            cond = uia.CreateOrConditionFromArray([
                uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, cid) for cid in ready_cts
            ])
            if raw_el.FindFirst(4, cond) is not None:
                return True
            min_btns = 6 if is_uwp_frame else 2
            btns = _uia_find_all_cached(ctrl, ("ButtonControl",), budget=0.12, max_scan=max(4, min_btns + 2))
            return bool(btns and len(btns) >= min_btns)
    except Exception:
        pass
    return False


def _user_dismissed_pending_app(user_text: str, pend_app: str) -> bool:
    """Return True when the user explicitly indicates they closed/cancelled the pending app launch."""
    low_u = " ".join(str(user_text or "").strip().lower().split())
    if not low_u:
        return False
    if re.search(r"\b(?:never\s*mind|forget\s+it|leave\s+it|ignore\s+it|drop\s+it)\b", low_u):
        return True
    if not re.search(r"\b(?:closed|close|cancelled|canceled|quit|exited|killed|shut\s+down|forget|leave|ignore)\b", low_u):
        return False
    pa = " ".join(str(pend_app or "").strip().lower().split())
    if pa and pa in low_u:
        return True
    return bool(re.search(r"\b(?:closed|cancelled|canceled|quit|exited|killed|forget|leave|ignore)\s+(?:it|that|the\s+app|the\s+tab|the\s+window)\b", low_u))


def _is_pending_app_still_present(pend_app: str, pend_meta: dict) -> bool:
    """Return False if a previously-launching web/desktop app window or tab was manually closed."""
    pa_low = _canonical_app_key(pend_app) or str(pend_app or "").strip().lower()
    exp_url = str((pend_meta or {}).get("expected_url") or "").strip().lower()
    toks = [t for t in pa_low.split() if len(t) >= 3]
    if not toks and not exp_url:
        return True
    if exp_url:
        try:
            from urllib.parse import urlparse as _up_p
            host = (_up_p(exp_url).hostname or "").lower()
            for part in host.split("."):
                if part and part not in ("www", "web", "in", "com", "org", "net", "co", "app", "io", "open", "mail", "m") and len(part) >= 3:
                    if part not in toks:
                        toks.append(part)
        except Exception:
            pass
    try:
        for w in pyautogui.getAllWindows():
            wt = (getattr(w, "title", "") or "").strip().lower()
            if wt and getattr(w, "visible", True) and any(t in wt for t in toks):
                return True
        if exp_url or "whatsapp" in pa_low or "youtube" in pa_low:
            for bwin in _all_browser_windows():
                if getattr(bwin, "isMinimized", False):
                    continue
                for tab in _get_browser_tabs(bwin):
                    tt = str(tab.get("title") or "").lower()
                    if any(t in tt for t in toks):
                        return True
            return False
    except Exception:
        return True
    return False


def _wait_for_active_ui_ready(
    timeout: float = 2.2,
    expected_app: str = "",
    expected_url: str = "",
    prev_hwnd: int = 0,
    prev_title: str = "",
) -> bool:
    """Wait via fast polling until a launched app or web page renders real interactive UI, returning immediately once ready."""
    from urllib.parse import urlparse

    exp_low = _canonical_app_key(expected_app) or str(expected_app or "").strip().lower()
    exp_url_low = str(expected_url or "").strip().lower()
    is_whatsapp = ("whatsapp" in exp_low) or ("web.whatsapp.com" in exp_url_low)
    exp_browser = _browser_key_for_name(exp_low) or _window_browser_key(expected_app)
    disp_name = (exp_low.title() if exp_low else "App")

    url_tokens: list[str] = []
    if exp_url_low:
        try:
            host = (urlparse(exp_url_low).hostname or "").lower()
            for part in host.split("."):
                if part and part not in ("www", "web", "in", "com", "org", "net", "co", "app", "io", "open", "mail", "m") and len(part) >= 3:
                    url_tokens.append(part)
        except Exception:
            pass
    site_toks = list(dict.fromkeys([t for t in ([exp_low] + url_tokens) if t and t not in ("google chrome", "microsoft edge", "brave", "mozilla firefox", "chrome", "edge", "firefox")]))
    if "gmail" in site_toks and "mail" not in site_toks:
        site_toks.append("mail")
    exp_toks = [t for t in exp_low.split() if len(t) >= 2]
    alias_exes = _APP_PROC_ALIASES.get(exp_low, ()) or _APP_PROC_ALIASES.get(str(expected_app or "").strip().lower(), ())
    prev_fold = _fold_ascii(prev_title)

    t_start = time.monotonic()
    deadline = t_start + max(0.2, timeout)
    next_status_at = t_start + 1.05
    shift_seen_at = 0.0
    last_bg_activate = 0.0
    shell_exes = ("searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe")

    while True:
        if TURN_ABORT.is_set() or APP_EXIT.is_set():
            return False
        now = time.monotonic()
        try:
            fg_hwnd = _active_window_hwnd()
            _fg_cls, exe_cur = _window_class_and_exe(fg_hwnd) if fg_hwnd else ("", "")
            skip_uia = False
            if prev_hwnd and fg_hwnd and fg_hwnd == prev_hwnd:
                if not exp_url_low and not exp_browser and not is_whatsapp:
                    already_in_exp = bool(
                        exp_low and prev_fold and (exp_low in prev_fold or (exp_toks and all(t in prev_fold for t in exp_toks)))
                    )
                    if not already_in_exp:
                        skip_uia = True
                        if exp_low and (now - t_start) >= 0.08 and (now - last_bg_activate) >= 0.06:
                            last_bg_activate = now
                            words_bg = exp_low.split()
                            bg_win = _find_app_window(exp_low, exclude_browsers=True) or (
                                _find_app_window(words_bg[0], exclude_browsers=True)
                                if len(words_bg) >= 2 and len(words_bg[0]) >= 3
                                else None
                            )
                            if bg_win is not None and getattr(bg_win, "_hWnd", 0) not in (0, prev_hwnd):
                                _activate_window(bg_win)
                                new_fg = _active_window_hwnd()
                                if new_fg and new_fg != prev_hwnd:
                                    fg_hwnd = new_fg
                                    _fg_cls, exe_cur = _window_class_and_exe(fg_hwnd)
                                    skip_uia = False
                else:
                    prev_bkey = _window_browser_key(prev_fold)
                    prev_site_hit = bool(site_toks and any(tok in prev_fold for tok in site_toks))
                    prev_is_target_br = bool(prev_bkey and (not exp_browser or prev_bkey == exp_browser)) or (
                        exe_cur in ("chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe", "browser.exe")
                        and not exp_browser
                        and (prev_site_hit or not exp_url_low)
                    )
                    if not prev_is_target_br:
                        skip_uia = True
                        if (now - t_start) >= 0.08 and (now - last_bg_activate) >= 0.06:
                            last_bg_activate = now
                            bg_bwin = _find_app_window(exp_browser, exclude_browsers=False) if exp_browser else _find_target_browser_window()
                            if bg_bwin is not None and getattr(bg_bwin, "_hWnd", 0) not in (0, prev_hwnd):
                                _activate_window(bg_bwin)
                                new_fg = _active_window_hwnd()
                                if new_fg and new_fg != prev_hwnd:
                                    fg_hwnd = new_fg
                                    _fg_cls, exe_cur = _window_class_and_exe(fg_hwnd)
                                    skip_uia = False
            if not skip_uia:
                with auto.UIAutomationInitializerInThread():
                    root = _uia_root("active")
                    if root and root.Exists(0, 0):
                        r_name = (getattr(root, "Name", "") or "").lower()
                        r_fold = _fold_ascii(r_name)
                        cls_low = (getattr(root, "ClassName", "") or _fg_cls or "").lower()
                        root_hwnd = int(getattr(root, "NativeWindowHandle", 0) or 0)
                        cur_hwnd = fg_hwnd or root_hwnd

                        is_shell_fg = r_fold in ("", "program manager", "jarvis", "jarviscaption", "task switching") or (r_fold == "window dialog" and exp_low not in ("window", "dialog")) or (
                            bool(exe_cur) and exe_cur in shell_exes and exp_low not in ("search", "start")
                        )
                        if not is_shell_fg:
                            win_bkey = _window_browser_key(r_name)
                            is_cef = bool(win_bkey) or ("chrome_widgetwin" in cls_low) or ("mozillawindowclass" in cls_low)
                            is_loading_shell = is_cef and (
                                any(nt in r_fold for nt in ("new tab -", "about:blank", "untitled -"))
                                or r_fold in ("untitled", "new tab", "about:blank", "google chrome", "microsoft edge", "brave", "mozilla firefox")
                            )
                            skip_doc_blank = is_loading_shell and (bool(exp_url_low) or is_whatsapp or not win_bkey)
                            doc = _browser_document_root(root) if (is_cef and not skip_doc_blank) else None

                            if exp_url_low or is_whatsapp:
                                if doc is not None:
                                    doc_name = _fold_ascii(getattr(doc, "Name", "") or "")
                                    is_new_tab = any(nt in r_fold for nt in ("new tab -", "about:blank", "untitled")) or r_fold in (
                                        "new tab",
                                        "google chrome",
                                        "microsoft edge",
                                        "brave",
                                        "mozilla firefox",
                                    )
                                    site_matched = any(tok in r_fold or tok in doc_name for tok in site_toks)
                                    title_shifted = bool(prev_fold) and r_fold != prev_fold and not is_new_tab
                                    ready_page = site_matched or title_shifted or (not prev_fold and not is_new_tab)
                                    if is_whatsapp:
                                        if "whatsapp" in r_fold or "whatsapp" in doc_name:
                                            fast_wa = _uia_fast_ready(doc, "whatsapp")
                                            if fast_wa is True:
                                                return True
                                            if fast_wa is None:
                                                items = _uia_find_all_cached(doc, tuple(INTERACTIVE_TYPES), budget=0.25, max_scan=32)
                                                if items is not None:
                                                    has_wa_ctrl = any(
                                                        any(k in (it[0] or "").lower() for k in ("search or start", "search input", "chats", "unread", "archived", "link with phone", "scan", "continue", "use whatsapp here"))
                                                        for it in items
                                                    )
                                                    if has_wa_ctrl or len(items) >= 8:
                                                        return True
                                    elif ready_page:
                                        if not shift_seen_at:
                                            shift_seen_at = time.monotonic()
                                        fast_web = _uia_fast_ready(doc, "web")
                                        if fast_web is True:
                                            return True
                                        if fast_web is None:
                                            items = _uia_find_all_cached(doc, tuple(INTERACTIVE_TYPES), budget=0.25, max_scan=16)
                                            if items is not None and (len(items) >= 4 or (len(items) >= 1 and (time.monotonic() - shift_seen_at) >= 0.35)):
                                                return True
                            elif exp_browser:
                                browser_match = (exp_browser == win_bkey) or (exp_browser in r_fold) or (bool(exe_cur) and exe_cur in alias_exes)
                                if browser_match and is_cef:
                                    target_tree = root
                                    fast_br = _uia_fast_ready(target_tree, "browser")
                                    if fast_br is True:
                                        return True
                                    if fast_br is None:
                                        items = _uia_find_all_cached(target_tree, tuple(INTERACTIVE_TYPES), budget=0.25, max_scan=12)
                                        if items is not None and len(items) >= 3:
                                            return True
                            elif is_cef and not win_bkey:
                                # Desktop Electron/CEF app (Spotify, VS Code, Discord, etc.) — wait for DOM DocumentControl and matching app.
                                title_match = (not exp_low) or (exp_low in r_fold) or (bool(exp_toks) and all(t in r_fold for t in exp_toks))
                                exe_match = bool(exe_cur and exe_cur in alias_exes)
                                hwnd_shifted = bool(prev_hwnd and cur_hwnd and cur_hwnd != prev_hwnd and r_fold != prev_fold)
                                if (title_match or exe_match or hwnd_shifted) and doc is not None:
                                    fast_el = _uia_fast_ready(doc, "electron")
                                    if fast_el is True:
                                        return True
                                    if fast_el is None:
                                        items = _uia_find_all_cached(doc, tuple(INTERACTIVE_TYPES), budget=0.25, max_scan=16)
                                        if items is not None and len(items) >= 4:
                                            return True
                            elif not is_cef:
                                title_match = (not exp_low) or (exp_low in r_fold) or (bool(exp_toks) and all(t in r_fold for t in exp_toks))
                                strict_exe = bool(exe_cur and exe_cur in alias_exes and exe_cur != "applicationframehost.exe")
                                uwp_match = bool(exe_cur == "applicationframehost.exe" and (title_match or (prev_hwnd and cur_hwnd != prev_hwnd)))
                                hwnd_shifted = bool(prev_hwnd and cur_hwnd and cur_hwnd != prev_hwnd and r_fold != prev_fold)
                                if title_match or strict_exe or uwp_match or hwnd_shifted:
                                    fast_desk = _uia_fast_ready(root, "desktop")
                                    if fast_desk is True:
                                        return True
                                    if fast_desk is None:
                                        items = _uia_find_all_cached(root, tuple(INTERACTIVE_TYPES), budget=0.25, max_scan=12)
                                        if items is not None and (len(items) >= 2 or (len(items) >= 1 and hwnd_shifted)):
                                            return True
        except Exception:
            pass
        now = time.monotonic()
        if now >= deadline:
            return False
        if expected_app and now >= next_status_at:
            globals()["_LAST_OPEN_STATUS_TS"] = now
            _report_status(f"{disp_name} is still opening...")
            next_status_at = now + 2.8
        if _abort_wait(0.015 if (now - t_start) < 0.8 else (0.025 if (now - t_start) < 2.0 else 0.05)):
            return False


_LAST_OPEN_STATUS_TS = 0.0


def _finalize_open_result(
    res: dict,
    ready: bool,
    app_label: str,
    before_thumb: bytes | None = None,
    not_ready_note: str = "",
) -> tuple[dict, str | None]:
    """Attach readiness flags cleanly and return immediately (`delay=0.0`) with an updated screenshot."""
    global _LAST_OPEN_STATUS_TS
    payload = dict(res)
    payload["ui_ready"] = bool(ready)
    if not ready:
        disp = str(app_label or "App").strip() or "App"
        now_f = time.monotonic()
        if (now_f - _LAST_OPEN_STATUS_TS) >= 2.0:
            _LAST_OPEN_STATUS_TS = now_f
            _report_status(f"{disp} is still opening...")
        payload["still_opening"] = True
        payload["action_required"] = "call_see_screen_now"
        payload["note"] = not_ready_note or (
            f"'{disp}' is still opening/loading its UI. Immediately call see_screen() now (do NOT stop or wait for the user) "
            "so Jarvis finishes waiting until ready and completes the rest of the request — "
            "never open Chrome or Windows Start Search as a fallback."
        )
    return _verify_after_action(payload, delay=0.0, before_thumb=before_thumb)


def _extract_pwa_args_from_lnk(lnk_path: pathlib.Path) -> tuple[str, str] | None:
    """Extract (profile_directory, app_id) from a Windows Chrome/Edge PWA .lnk file without COM/PowerShell."""
    try:
        raw_b = lnk_path.read_bytes()
    except Exception:
        return None
    for text_view in (raw_b.decode("utf-16-le", errors="ignore"), raw_b[1:].decode("utf-16-le", errors="ignore"), raw_b.decode("latin-1", errors="ignore")):
        m_id = re.search(r"--app-id=([a-z]{32})", text_view)
        if m_id:
            m_prof = re.search(r'--profile-directory=(?:"([^"]+)"|([^\s\x00]+))', text_view)
            prof = (m_prof.group(1) or m_prof.group(2)).strip() if m_prof else ""
            return prof, m_id.group(1)
    return None


def _resolve_pwa_direct_cmd(app_name: str, target: str) -> list[str] | None:
    """Bypass explorer.exe + chrome_proxy.exe hops for Chrome/Edge PWAs by launching the browser exe directly with --app-id."""
    t_low = str(target or "").strip().lower()
    if t_low.startswith("chrome._crx_"):
        br_key, subdirs = "google chrome", ("Chrome Apps",)
    elif t_low.startswith("msedge._crx_"):
        br_key, subdirs = "microsoft edge", ("Edge Apps", "Microsoft Edge Apps")
    else:
        return None
    br_exe = _find_browser_exe(br_key)
    if not br_exe:
        return None
    appdata = pathlib.Path(os.environ.get("APPDATA", ""))
    progdata = pathlib.Path(os.environ.get("ProgramData", ""))
    name_norm = " ".join(str(app_name or "").strip().lower().split())
    prefix_token = t_low.split("_crx_", 1)[1][:10]
    cand_lnks: list[pathlib.Path] = []
    for base in (appdata, progdata):
        if not str(base):
            continue
        for sd in subdirs:
            d_pwa = base / "Microsoft" / "Windows" / "Start Menu" / "Programs" / sd
            if d_pwa.is_dir():
                for lnk in d_pwa.glob("*.lnk"):
                    st_low = " ".join(lnk.stem.strip().lower().split())
                    if name_norm and (st_low == name_norm or name_norm in st_low or st_low in name_norm):
                        cand_lnks.insert(0, lnk)
                    else:
                        cand_lnks.append(lnk)
    seen_lnk: set[pathlib.Path] = set()
    for lnk in cand_lnks:
        if lnk in seen_lnk:
            continue
        seen_lnk.add(lnk)
        parsed = _extract_pwa_args_from_lnk(lnk)
        if not parsed:
            continue
        prof, app_id = parsed
        st_low = " ".join(lnk.stem.strip().lower().split())
        if (prefix_token and app_id.startswith(prefix_token)) or (name_norm and st_low == name_norm):
            cmd = [br_exe]
            if prof:
                cmd.append(f"--profile-directory={prof}")
            cmd.append(f"--app-id={app_id}")
            return cmd
    return None


def _launch_start_app(app_name: str, target: str) -> tuple[dict, str | None]:
    """Launch an installed Start Menu / shell:AppsFolder app and focus its window if it appears."""
    prev_hwnd = _active_window_hwnd()
    before_title = _active_window_title()
    pwa_cmd = _resolve_pwa_direct_cmd(app_name, target)
    if pwa_cmd:
        subprocess.Popen(pwa_cmd)
    elif ":\\" in target:
        os.startfile(target)
    else:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{target}"])

    needle = app_name.lower()
    words = needle.split()
    first_tok = words[0] if len(words) >= 2 and len(words[0]) >= 3 else ""
    deadline = time.monotonic() + 3.8
    while time.monotonic() < deadline:
        if TURN_ABORT.is_set() or APP_EXIT.is_set():
            return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
        win = _find_app_window(needle, exclude_browsers=True) or (
            _find_app_window(first_tok, exclude_browsers=True) if first_tok else None
        )
        if win:
            _activate_window(win)
            ready = _wait_for_active_ui_ready(
                timeout=7.5,
                expected_app=app_name,
                prev_hwnd=prev_hwnd,
                prev_title=before_title,
            )
            if TURN_ABORT.is_set() or APP_EXIT.is_set():
                return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
            return _finalize_open_result(
                {"ok": True, "opened": app_name, "window": win.title, "source": "windows_start_apps"},
                ready,
                app_name,
            )
        if _abort_wait(0.015):
            return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None

    ready_late = _wait_for_active_ui_ready(
        timeout=3.0,
        expected_app=app_name,
        prev_hwnd=prev_hwnd,
        prev_title=before_title,
    )
    if TURN_ABORT.is_set() or APP_EXIT.is_set():
        return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
    late_res = {"ok": True, "opened": app_name, "source": "windows_start_apps"}
    if not ready_late:
        late_res["launching"] = True
    return _finalize_open_result(
        late_res,
        ready_late,
        app_name,
        not_ready_note=(
            f"{app_name} is still opening/initializing. Wait cleanly instead of calling open_app again, "
            "opening Chrome, or searching Start Menu."
        ),
    )


def _open_via_windows_search(query: str) -> tuple[dict, str | None]:
    """Open an app or system tool via live Windows Start Search and wait until its UI is ready."""
    if TURN_ABORT.is_set() or APP_EXIT.is_set():
        return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
    prev_hwnd = _active_window_hwnd()
    before_title = _active_window_title()
    before_thumb = _screen_thumb()
    pyautogui.press("win")
    if _abort_wait(0.35):
        pyautogui.press("escape")
        return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
    _type_unicode_text(query, interval=0.012)
    if _abort_wait(0.50):
        pyautogui.press("escape")
        return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
    pyautogui.press("enter")
    if _abort_wait(0.15):
        return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
    ready = _wait_for_active_ui_ready(
        timeout=6.5,
        expected_app=query,
        prev_hwnd=prev_hwnd,
        prev_title=before_title,
    )
    if TURN_ABORT.is_set() or APP_EXIT.is_set():
        return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
    return _finalize_open_result(
        {"ok": True, "opened": query, "source": "windows_search"},
        ready,
        query,
        before_thumb=before_thumb,
    )


def _launch_spotify_desktop() -> tuple[dict, str | None] | None:
    """Focus or launch Spotify Desktop cleanly via exe, alias, Start shortcut, URI, or taskbar."""
    existing = _find_app_window("spotify", exclude_browsers=True)
    if existing:
        _activate_window(existing)
        ready_ex = _wait_for_active_ui_ready(timeout=2.5, expected_app="Spotify")
        return _finalize_open_result({"ok": True, "focused": existing.title}, ready_ex, "Spotify")

    prev_hwnd = _active_window_hwnd()
    before_title = _active_window_title()
    appdata = os.environ.get("APPDATA", "")
    local = os.environ.get("LOCALAPPDATA", "")
    progdata = os.environ.get("ProgramData", "")
    launched = None
    candidates = [
        pathlib.Path(appdata) / "Spotify" / "Spotify.exe",
        pathlib.Path(local) / "Microsoft" / "WindowsApps" / "Spotify.exe",
        pathlib.Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Spotify.lnk",
        pathlib.Path(progdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Spotify.lnk",
    ]
    for cand in candidates:
        if os.path.lexists(str(cand)):
            try:
                if cand.suffix.lower() == ".lnk":
                    os.startfile(str(cand))
                else:
                    subprocess.Popen([str(cand)])
                launched = str(cand)
                break
            except Exception:
                continue

    if not launched:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "spotify"):
                os.startfile("spotify:")
                launched = "spotify:"
        except Exception:
            pass

    if not launched:
        start_sp = _find_start_app("spotify")
        if start_sp:
            _, sp_target = start_sp
            try:
                pwa_cmd_sp = _resolve_pwa_direct_cmd("Spotify", sp_target)
                if pwa_cmd_sp:
                    subprocess.Popen(pwa_cmd_sp)
                    launched = f"pwa_direct:{sp_target}"
                elif ":\\" in sp_target:
                    os.startfile(sp_target)
                    launched = f"start:{sp_target}"
                else:
                    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{sp_target}"])
                    launched = f"start:{sp_target}"
            except Exception:
                pass

    if not launched:
        tb_hits = _find_ui_elements_by_name("spotify", scope="taskbar")
        if tb_hits:
            pyautogui.click(tb_hits[0]["cx"], tb_hits[0]["cy"])
            launched = "taskbar:spotify"

    if not launched:
        return None

    _report_status("Opening Spotify...")
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if TURN_ABORT.is_set() or APP_EXIT.is_set():
            return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
        win = _find_app_window("spotify", exclude_browsers=True)
        if win:
            _activate_window(win)
            ready = _wait_for_active_ui_ready(
                timeout=11.0,
                expected_app="Spotify",
                prev_hwnd=prev_hwnd,
                prev_title=before_title,
            )
            if TURN_ABORT.is_set() or APP_EXIT.is_set():
                return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
            return _finalize_open_result(
                {"ok": True, "opened": launched, "window": win.title},
                ready,
                "Spotify",
                not_ready_note=(
                    "Spotify is still opening/loading its UI. Display status cleanly and wait (`see_screen`) — "
                    "do NOT open Chrome (`open.spotify.com`) or search Windows Start Menu."
                ),
            )
        if _abort_wait(0.015):
            return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
    _report_status("Spotify is still opening...")
    ready = _wait_for_active_ui_ready(timeout=4.0, expected_app="Spotify", prev_hwnd=prev_hwnd, prev_title=before_title)
    if TURN_ABORT.is_set() or APP_EXIT.is_set():
        return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
    return _finalize_open_result(
        {"ok": True, "opened": launched},
        ready,
        "Spotify",
        not_ready_note=(
            "Spotify is still opening/initializing. Wait cleanly (`see_screen`) — "
            "do NOT open Chrome or Windows Start Search."
        ),
    )


def _resolve_screen_xy(raw_x: float, raw_y: float) -> tuple[int, int, int, int]:
    """Convert normalized (0..1000) or pixel (>1000) coords into safe screen pixels."""
    sw, sh = pyautogui.size()
    if raw_x > 1000.0 or raw_y > 1000.0:
        px = max(1, min(sw - 2, round(raw_x)))
        py = max(1, min(sh - 2, round(raw_y)))
    else:
        nx = max(0.0, min(1000.0, raw_x))
        ny = max(0.0, min(1000.0, raw_y))
        px = max(1, min(sw - 2, round(nx / 1000.0 * (sw - 1))))
        py = max(1, min(sh - 2, round(ny / 1000.0 * (sh - 1))))
    return px, py, sw, sh


def _format_ui_items(items: list[dict], limit: int | None = None) -> list[dict]:
    """Convert raw UI element coordinates to normalized 0..1000 tool dictionaries."""
    sw, sh = pyautogui.size()
    subset = items[:limit] if limit is not None else items
    return [
        {
            "name": e["name"],
            "type": e["type"],
            "x": round(e["cx"] / max(1, sw - 1) * 1000),
            "y": round(e["cy"] / max(1, sh - 1) * 1000),
        }
        for e in subset
    ]


_VIDEO_PAUSE_TARGETS = {
    "pause",
    "pause reel",
    "pause video",
    "pause the reel",
    "pause the video",
    "stop reel",
    "stop video",
    "stop the reel",
    "stop the video",
}
_VIDEO_PLAY_TARGETS = {
    "play",
    "play reel",
    "play video",
    "play the reel",
    "play the video",
    "resume",
    "resume reel",
    "resume video",
    "resume the reel",
    "resume the video",
    "unpause",
    "unpause reel",
    "unpause video",
}
_VIDEO_SITE_HINTS = (
    "instagram",
    "reel",
    "youtube",
    "netmirror",
    "netflix",
    "twitch",
    "hotstar",
    "jiohotstar",
    "jiocinema",
    "sonyliv",
    "zee5",
    "mxplayer",
    "prime video",
    "vimeo",
    "dailymotion",
    "vlc",
    "media player",
    "mpv",
    "potplayer",
)
_FULLSCREEN_TARGETS = {
    "fullscreen",
    "full screen",
    "full-screen",
    "enter full screen",
    "enter fullscreen",
    "exit full screen",
    "exit fullscreen",
    "toggle fullscreen",
    "toggle full screen",
    "fullscreen button",
    "full screen button",
}
_CLOSE_OVERLAY_TARGETS = {
    "✕",
    "×",
    "✖",
    "x",
    "wrong",
    "wrong symbol",
    "cross",
    "cross button",
    "close",
    "close overlay",
    "close modal",
    "close popup",
    "close button",
    "close video",
    "close player",
    "close video player",
    "close playback",
    "close video playback",
    "close dialog",
    "close ad",
    "close preview",
    "close banner",
    "close panel",
    "close drawer",
    "close menu",
    "dismiss",
}


def _find_video_click_target(scope: str = "active") -> list[dict]:
    """Return the center point of the active browser video area (clear of sidebars) for pause/play fallback."""
    try:
        sw, sh = pyautogui.size()
        with auto.UIAutomationInitializerInThread():
            root = _uia_root(scope)
            if not root or not root.Exists(0, 0):
                return []
            doc = _browser_document_root(root)
            if doc is None:
                return []
            try:
                rc = doc.BoundingRectangle
                l, t, r, b = int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)
            except Exception:
                l, t, r, b = 0, int(sh * 0.12), sw, sh
            if r - l < 200 or b - t < 160:
                l, t, r, b = 0, int(sh * 0.12), sw, sh
            safe_l = max(l, int(sw * 0.22)) if (r - l) > int(sw * 0.65) else l
            safe_r = min(r, int(sw * 0.85)) if (r - l) > int(sw * 0.65) else r
            cx = max(10, min(sw - 10, (safe_l + safe_r) // 2))
            cy = max(10, min(sh - 10, (t + b) // 2))
            return [{"name": "Video player", "type": "Video", "cx": cx, "cy": cy}]
    except Exception:
        return []


def _fg_rect_covers_screen(sw: int, sh: int) -> tuple[bool | None, int, str]:
    """Fast O(1) Win32 bounds check (<0.05ms): returns (covers_screen_or_None, hwnd, class_name)."""
    try:
        from ctypes import wintypes as _wt_fs

        u32_fs = ctypes.windll.user32
        hwnd = int(u32_fs.GetForegroundWindow() or 0)
        if not hwnd:
            return None, 0, ""
        rc = _wt_fs.RECT()
        if not u32_fs.GetWindowRect(hwnd, ctypes.byref(rc)):
            return None, hwnd, ""
        cls_buf = ctypes.create_unicode_buffer(128)
        u32_fs.GetClassNameW(hwnd, cls_buf, 128)
        cls_l = cls_buf.value.lower()
        covers = (
            rc.left <= 4
            and rc.top <= 4
            and rc.right >= sw - 4
            and rc.bottom >= sh - 8
            and (rc.right - rc.left) >= sw - 20
            and (rc.bottom - rc.top) >= sh - 12
        )
        return covers, hwnd, cls_l
    except Exception:
        return None, 0, ""


def _is_browser_fullscreen(scope: str = "active", force_fresh: bool = False) -> bool:
    """Return True when a browser document fills the entire screen (HTML5/F11 fullscreen)."""
    if scope != "active":
        return False
    try:
        sw, sh = pyautogui.size()
        covers, _fg_h, cls_l = _fg_rect_covers_screen(sw, sh)
        if covers is False:
            return False
        with auto.UIAutomationInitializerInThread():
            root = _uia_root(scope)
            if not root or not root.Exists(0, 0):
                return False
            doc = _browser_document_root(root)
            if doc is not None:
                rc = doc.BoundingRectangle
                is_fs_doc = bool(
                    rc
                    and rc.top <= 12
                    and rc.left <= 12
                    and (rc.right - rc.left) >= sw - 20
                    and (rc.bottom - rc.top) >= sh - 20
                )
                if not is_fs_doc and force_fresh:
                    _DOC_ROOT_TLS.entry = None
                    doc2 = _browser_document_root(root)
                    if doc2 is not None and doc2 is not doc:
                        rc2 = doc2.BoundingRectangle
                        is_fs_doc = bool(
                            rc2
                            and rc2.top <= 12
                            and rc2.left <= 12
                            and (rc2.right - rc2.left) >= sw - 20
                            and (rc2.bottom - rc2.top) >= sh - 20
                        )
                return is_fs_doc
            title = (getattr(root, "Name", "") or "").lower()
            cname = (getattr(root, "ClassName", "") or cls_l or "").lower()
            is_br = cname in ("chrome_widgetwin_1", "mozillawindowclass") or any(
                b in title for b in ("google chrome", "microsoft edge", "cốc cốc", "firefox", "brave")
            )
            if is_br:
                wrc = root.BoundingRectangle
                return bool(
                    wrc
                    and wrc.top >= -4
                    and wrc.left >= -4
                    and wrc.bottom >= sh - 8
                    and (wrc.right - wrc.left) >= sw - 20
                    and (wrc.bottom - wrc.top) >= sh - 12
                )
            return False
    except Exception:
        return False


def _is_active_window_fullscreen(scope: str = "active", force_fresh: bool = False) -> bool:
    """Return True when either the active browser document or standalone player fills the entire screen."""
    if scope != "active":
        return False
    try:
        sw_f, sh_f = pyautogui.size()
        covers, _fg_h, cls_l = _fg_rect_covers_screen(sw_f, sh_f)
        if covers is False:
            return False
    except Exception:
        cls_l = ""
    if _is_browser_fullscreen(scope=scope, force_fresh=force_fresh):
        return True
    try:
        if cls_l not in ("chrome_widgetwin_1", "mozillawindowclass"):
            aw = pyautogui.getActiveWindow()
            sw_f, sh_f = pyautogui.size()
            if aw and aw.width >= sw_f - 20 and aw.height >= sh_f - 20 and aw.top >= -4:
                with auto.UIAutomationInitializerInThread():
                    r_fs = _uia_root(scope)
                    is_br_win = bool(
                        r_fs
                        and r_fs.Exists(0, 0)
                        and (getattr(r_fs, "ClassName", "") or "").lower() in ("chrome_widgetwin_1", "mozillawindowclass")
                    )
                if not is_br_win:
                    return True
    except Exception:
        pass
    return False


def _wait_for_fullscreen_state(want_enter: bool, timeout: float = 0.95, scope: str = "active") -> bool:
    """Wait until active player/browser fullscreen transition completes cleanly (fast Win32 bounds polling)."""
    deadline = time.monotonic() + max(0.1, float(timeout))
    if _abort_wait(0.08):
        return _is_active_window_fullscreen(scope=scope, force_fresh=True) == bool(want_enter)
    while True:
        cur = _is_active_window_fullscreen(scope=scope, force_fresh=True)
        if bool(cur) == bool(want_enter):
            return True
        rem = deadline - time.monotonic()
        if rem <= 0:
            return False
        if _abort_wait(min(0.035, rem)):
            return False


def _find_slider_rect_and_value(match_name: str, cx: int, cy: int, scope: str = "active") -> tuple[tuple[int, int, int, int] | None, float | None]:
    """Locate UIA SliderControl near (cx, cy) and return its BoundingRectangle and current 0..100 value if readable."""
    import re

    best_rect = None
    best_dist = 10**9
    cur_pct = None
    low_match = match_name.strip().lower()

    def _scan_root(sr) -> None:
        nonlocal best_rect, best_dist, cur_pct
        raw_el = getattr(sr, "Element", None)
        if raw_el is None:
            return
        import uiautomation.uiautomation as _u

        uia = _u._AutomationClient.instance().IUIAutomation
        cond = uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.SliderControl)
        cr = uia.CreateCacheRequest()
        cr.AddProperty(_u.PropertyId.NameProperty)
        cr.AddProperty(_u.PropertyId.BoundingRectangleProperty)
        cr.AddProperty(_u.PropertyId.IsOffscreenProperty)
        arr = raw_el.FindAllBuildCache(4, cond, cr)
        for i in range(arr.Length):
            el = arr.GetElement(i)
            if el.CachedIsOffscreen:
                continue
            rc = el.CachedBoundingRectangle
            if not rc:
                continue
            w, h = rc.right - rc.left, rc.bottom - rc.top
            if w < 12 or h < 2:
                continue
            scx, scy = (rc.left + rc.right) // 2, (rc.top + rc.bottom) // 2
            dist = abs(scx - cx) + abs(scy - cy)
            cname = (el.CachedName or "").strip().lower()
            if (bool(cname) and bool(low_match) and (low_match in cname or cname in low_match)) or dist <= 45:
                if dist < best_dist:
                    best_dist = dist
                    best_rect = (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
                    cur_pct = None
                    try:
                        ctrl = auto.Control.CreateControlFromElement(el)
                        rv = ctrl.GetRangeValuePattern()
                        if rv and rv.Maximum > rv.Minimum:
                            cur_pct = (float(rv.Value) - float(rv.Minimum)) / (float(rv.Maximum) - float(rv.Minimum)) * 100.0
                    except Exception:
                        pass
                    if cur_pct is None:
                        try:
                            ctrl = auto.Control.CreateControlFromElement(el)
                            vp = ctrl.GetValuePattern()
                            if vp and vp.Value:
                                m = re.search(r"(\d+(?:\.\d+)?)\s*%?", str(vp.Value))
                                if m:
                                    v = float(m.group(1))
                                    cur_pct = v * 100.0 if 0.0 < v <= 1.0 and "%" not in str(vp.Value) else v
                        except Exception:
                            pass

    try:
        with auto.UIAutomationInitializerInThread():
            root = _uia_root(scope)
            if not root or not root.Exists(0, 0):
                return None, None
            doc = _browser_document_root(root)
            _scan_root(doc if doc is not None else root)
            if best_rect is None and doc is not None:
                _scan_root(root)
    except Exception:
        pass
    return best_rect, cur_pct


def _adjust_slider_xy(match_name: str, cx: int, cy: int, adjust: str | None = None, percent: float | None = None, scope: str = "active") -> tuple[int, int, dict]:
    """Compute target click pixel along a horizontal slider for adjust ('up'/'down'/'max'/'min') or percent (0..100)."""
    best_rect, cur_pct = _find_slider_rect_and_value(match_name, cx, cy, scope=scope)
    if percent is not None:
        target_pct = max(0.0, min(100.0, float(percent)))
    else:
        adj = str(adjust or "").strip().lower()
        if cur_pct is not None:
            if adj in ("max", "full", "100"):
                target_pct = 98.0
            elif adj in ("min", "mute", "0"):
                target_pct = 0.0
            elif adj in ("down", "lower", "decrease", "less"):
                target_pct = max(2.0, cur_pct - 20.0)
            else:
                target_pct = max(45.0, cur_pct + 20.0) if cur_pct <= 5.0 else min(98.0, cur_pct + 20.0)
        else:
            if adj in ("max", "full", "100"):
                target_pct = 98.0
            elif adj in ("min", "mute", "0"):
                target_pct = 0.0
            elif adj in ("down", "lower", "decrease", "less"):
                target_pct = 25.0
            else:
                target_pct = 82.0
    extra: dict = {"slider_target_pct": round(target_pct)}
    if cur_pct is not None:
        extra["slider_prev_pct"] = round(cur_pct)
    sw, sh = pyautogui.size()
    if best_rect is not None:
        l, t, r, b = best_rect
        pad = min(6, max(2, (r - l) // 16))
        tx = max(l + pad, min(r - pad, round(l + (r - l) * (target_pct / 100.0))))
        ty = max(1, min(sh - 2, (t + b) // 2))
        return tx, ty, extra
    step_px = round((target_pct - 50.0) * 0.6)
    return max(1, min(sw - 2, cx + step_px)), cy, extra


_AUDIO_CONTROL_WORDS = (
    "volume",
    "sound",
    "audio",
    "speaker",
    "unmute",
    "mute",
    "change volume",
    "toggle audio",
)
_MUTED_SPEAKER_ALIASES = (
    "unmute",
    "audio is muted",
    "sound off",
    "tap to unmute",
    "click to unmute",
    "unmute video",
    "unmute audio",
)


def _find_muted_speaker_button(scope: str = "active", allow_hover: bool = False) -> dict | None:
    """Find a currently-muted speaker toggle button (never matching active 'Mute') in one UIA pass."""
    hits = _find_any_ui_elements(
        _MUTED_SPEAKER_ALIASES,
        scope=scope,
        pref_types=("Button", "MenuItem", "ToggleButton", "Hyperlink"),
        allow_hover=allow_hover,
    )
    for h in hits:
        low_n = h["name"].lower().strip()
        if h["type"] not in ("Button", "MenuItem", "ToggleButton", "Hyperlink"):
            continue
        if low_n == "mute" or low_n.startswith("mute "):
            continue
        if any(m in low_n for m in ("unmute", "muted", "sound off")):
            return h
    return None


def _find_active_mute_button(scope: str = "active", allow_hover: bool = False) -> dict | None:
    """Find a currently-unmuted Mute toggle button (never matching 'Unmute') in one UIA pass."""
    hits = _find_any_ui_elements(
        ("mute", "mute audio", "mute video", "mute sound"),
        scope=scope,
        pref_types=("Button", "MenuItem", "ToggleButton", "Hyperlink"),
        allow_hover=allow_hover,
    )
    for h in hits:
        low_n = h["name"].lower().strip()
        if h["type"] not in ("Button", "MenuItem", "ToggleButton", "Hyperlink"):
            continue
        if "unmute" in low_n or "muted" in low_n:
            continue
        if low_n == "mute" or low_n.startswith("mute "):
            return h
    return None


def _find_related_audio_candidates(
    target: str,
    want_slider: bool,
    want_up: bool,
    scope: str = "active",
    want_mute: bool = False,
) -> list[dict]:
    """Search UIA in a single pass (hovering video controls once if hidden) for audio/speaker/slider controls."""

    def _scan_once(hover: bool = False) -> list[dict]:
        if want_mute:
            mute_btn = _find_active_mute_button(scope=scope, allow_hover=hover)
            if mute_btn is not None:
                return [mute_btn]
        if want_slider:
            sl_aliases = tuple(
                a for a in ("change volume", "volume", "volume slider", "master volume", "audio volume", "sound volume")
                if a != target
            )
            vol_hits = _find_any_ui_elements(sl_aliases, scope=scope, pref_types=("Slider",), allow_hover=hover)
            sl_hits = [c for c in vol_hits if c["type"] == "Slider"]
            if sl_hits:
                return sl_hits
        muted_btn = _find_muted_speaker_button(scope=scope, allow_hover=hover) if want_up else None
        if muted_btn is not None:
            return [muted_btn]
        if want_up:
            btn_aliases = ("toggle audio", "speaker", "audio", "volume", "change volume")
        elif want_mute:
            btn_aliases = ("mute", "mute audio", "mute video", "toggle audio", "audio is playing", "speaker", "volume")
        else:
            want_unmute_c = "unmute" in target.lower()
            btn_aliases = (
                ("unmute", "unmute audio", "unmute video", "toggle audio", "audio is muted", "tap to unmute")
                if want_unmute_c
                else ("unmute", "toggle audio", "audio is muted", "audio is playing", "speaker", "volume")
            )
        btn_aliases = tuple(a for a in btn_aliases if a != target)
        hits = _find_any_ui_elements(btn_aliases, scope=scope, pref_types=("Button", "MenuItem", "ToggleButton"), allow_hover=hover)
        if not hits:
            return []
        _noise_audio = ("using this sound", "see more videos", "soundtrack", "audio track", "subtitles", "captions", "audio &")
        btn_hits = [
            c for c in hits
            if c["type"] in ("Button", "MenuItem", "ToggleButton")
            and len(c["name"]) <= 32
            and not any(ns in c["name"].lower() for ns in _noise_audio)
        ]
        if want_up:
            btn_hits = [
                c for c in btn_hits
                if c["name"].lower().strip() != "mute" and not c["name"].lower().strip().startswith("mute ")
            ]
        return btn_hits

    found = _scan_once(hover=False)
    if found or scope != "active":
        return found
    v_area = _find_video_click_target(scope=scope)
    if v_area:
        pyautogui.moveTo(v_area[0]["cx"], v_area[0]["cy"], duration=0.04)
        time.sleep(0.16)
        found = _scan_once(hover=True)
    return found


def _spotify_tokens_match(needle_str: str, cand_str: str) -> bool:
    """Match song/artist titles resilient to dots/punctuation like 'V.I.P.' vs 'VIP'."""
    import re

    n_low = _fold_ascii(needle_str.lower())
    c_low = _fold_ascii(cand_str.lower())
    if n_low in c_low:
        return True
    n_toks = re.findall(r"[a-z0-9\u0c00-\u0c7f]+", n_low)
    c_tok_list = re.findall(r"[a-z0-9\u0c00-\u0c7f]+", c_low)
    c_toks = set(c_tok_list)
    c_joined = "".join(c_tok_list)
    long_toks = [t for t in n_toks if len(t) >= 2]
    short_join = "".join(t for t in n_toks if len(t) == 1)
    if long_toks and all(t in c_toks or t in c_joined for t in long_toks):
        return (not short_join) or (short_join in c_joined)
    n_joined = "".join(n_toks)
    if len(n_joined) >= 3 and n_joined in c_joined:
        return True
    n_sn = _spotify_norm_title(needle_str)
    c_sn = _spotify_norm_title(cand_str)
    return len(n_sn) >= 4 and n_sn in c_sn


_SEARCH_BOX_EXPLICIT_TARGETS = {
    "search or start a new chat",
    "search input textbox",
    "search name or number",
    "search name, number or @username",
    "search messages",
    "search people",
    "search contacts",
    "search conversations",
    "search direct",
    "search mail",
    "search in mail",
    "search box",
    "search chats",
    "search bar",
    "what do you want to play?",
    "what do you want to play",
    "movies, shows and more",
    "title, year, imdb, tmdb, genre, lang...",
}
_CLEAR_SEARCH_TARGETS = {
    "cancel search",
    "clear search",
    "clear the search",
    "clear search field",
    "clear query",
}
_COMPOSE_INPUT_EXCLUDE_WORDS = (
    "type a message",
    "write a message",
    "send a message",
    "reply",
    "comment",
    "caption",
    "whats on your mind",
    "compose",
)
_SPLIT_CHAT_APP_HINTS = (
    "whatsapp",
    "messenger",
    "telegram",
    "discord",
    "slack",
    "teams",
    "linkedin",
    "instagram",
)
_NON_ITEM_CHROME_TARGETS = {
    *_SEARCH_BOX_EXPLICIT_TARGETS,
    *_CLEAR_SEARCH_TARGETS,
    "search", "chats", "chat", "status", "updates", "calls", "communities",
    "community", "channels", "meta ai", "new chat", "messaging", "my network",
    "notifications", "home", "reels", "direct", "inbox", "sent", "drafts",
    "back", "go back", "come back", "forward", "menu", "settings", "profile",
    "archive", "archived", "unread", "favorites", "groups", "all", "attach",
    "send", "voice", "video", "mute", "unmute", "close", "cancel", "clear",
    "delete", "reply", "forward", "copy", "download", "open", "play",
    "pause", "stop", "next", "previous", "link", "yes", "no", "ok",
    "end icon button", "type a message", "write a message",
}


def _inspect_player_play_pause(scope: str = "active", allow_hover: bool = True) -> tuple[dict | None, dict | None]:
    """Return (pause_btn, play_btn) from one compact UIA scan, hovering video controls once if hidden."""
    pause_exact = ("pause", "pause video", "pause reel", "pause playback", "pause movie", "pause keyboard shortcut k")
    play_exact = ("play", "play video", "play reel", "resume video", "resume playback", "play movie", "unpause", "play keyboard shortcut k")

    def _scan(include_hover: bool = False) -> tuple[dict | None, dict | None]:
        pause_cands: list[dict] = []
        play_cands: list[dict] = []
        try:
            with auto.UIAutomationInitializerInThread():
                root = _uia_root(scope)
                if root and root.Exists(0, 0):
                    doc = _browser_document_root(root) if scope == "active" else None
                    sr = doc if doc is not None else root
                    sw_p, sh_p = pyautogui.size()
                    raw_pp = getattr(sr, "Element", None)
                    if raw_pp is not None and hasattr(raw_pp, "FindAllBuildCache"):
                        try:
                            import uiautomation.uiautomation as _u_pp
                            uia_pp = _u_pp._AutomationClient.instance().IUIAutomation
                            fast_names = (
                                "Pause", "Pause (k)", "Pause keyboard shortcut k", "Pause video", "Pause reel", "Pause playback",
                                "Play", "Play (k)", "Play keyboard shortcut k", "Play video", "Play reel", "Resume", "Resume video", "Resume playback",
                            )
                            btn_or = uia_pp.CreateOrConditionFromArray([
                                uia_pp.CreatePropertyCondition(_u_pp.PropertyId.ControlTypeProperty, _u_pp.ControlType.ButtonControl),
                                uia_pp.CreatePropertyCondition(_u_pp.PropertyId.ControlTypeProperty, _u_pp.ControlType.MenuItemControl),
                            ])
                            nm_or = uia_pp.CreateOrConditionFromArray([
                                uia_pp.CreatePropertyCondition(_u_pp.PropertyId.NameProperty, nm_v) for nm_v in fast_names
                            ])
                            pp_cond = uia_pp.CreateAndCondition(btn_or, nm_or)
                            cr_pp = uia_pp.CreateCacheRequest()
                            cr_pp.AddProperty(_u_pp.PropertyId.NameProperty)
                            cr_pp.AddProperty(_u_pp.PropertyId.ControlTypeProperty)
                            cr_pp.AddProperty(_u_pp.PropertyId.BoundingRectangleProperty)
                            cr_pp.AddProperty(_u_pp.PropertyId.IsOffscreenProperty)
                            arr_pp = raw_pp.FindAllBuildCache(4, pp_cond, cr_pp)
                            fp_pause: list[dict] = []
                            fp_play: list[dict] = []
                            for idx_pp in range(arr_pp.Length if arr_pp else 0):
                                el_pp = arr_pp.GetElement(idx_pp)
                                if not include_hover and el_pp.CachedIsOffscreen:
                                    continue
                                rc_pp = el_pp.CachedBoundingRectangle
                                if not rc_pp or (rc_pp.right - rc_pp.left) <= 2 or (rc_pp.bottom - rc_pp.top) <= 2:
                                    continue
                                cx_pp = int((rc_pp.left + rc_pp.right) // 2)
                                cy_pp = int((rc_pp.top + rc_pp.bottom) // 2)
                                if include_hover and not (0 <= cx_pp <= sw_p and 0 <= cy_pp <= sh_p):
                                    continue
                                nm_pp = (el_pp.CachedName or "").strip()
                                ln_pp = nm_pp.lower()
                                ct_pp = "Button" if el_pp.CachedControlType == _u_pp.ControlType.ButtonControl else "MenuItem"
                                item_pp = {"name": nm_pp, "type": ct_pp, "cx": cx_pp, "cy": cy_pp}
                                if ln_pp in pause_exact or ln_pp.startswith(("pause ", "pause(")):
                                    fp_pause.append(item_pp)
                                elif ln_pp in play_exact or ln_pp.startswith(("play (", "play\xa0(")):
                                    fp_play.append(item_pp)
                            if fp_pause or fp_play:
                                def _pick_fp(items_fp: list[dict], ex_fp: tuple[str, ...]) -> dict | None:
                                    if not items_fp:
                                        return None
                                    return min(
                                        items_fp,
                                        key=lambda c: (
                                            0 if (8 <= c["cx"] <= sw_p - 8 and 24 <= c["cy"] <= sh_p - 8) else 1,
                                            0 if c["name"].strip().lower() in ex_fp else 1,
                                            c["cy"],
                                            c["cx"],
                                        ),
                                    )
                                return _pick_fp(fp_pause, pause_exact), _pick_fp(fp_play, play_exact)
                        except Exception:
                            pass
                    pool = _uia_find_all_cached(
                        sr,
                        ("ButtonControl", "MenuItemControl", "SplitButtonControl"),
                        allow_offscreen_in_view=include_hover,
                        budget=0.18,
                        max_scan=260,
                    )
                    if pool is None:
                        raise RuntimeError("mock_fallback")
                    sw_p, sh_p = pyautogui.size()
                    for cname, ctype, cx, cy in pool:
                        ln = cname.strip().lower()
                        if ln == "play/pause":
                            continue
                        if ln in pause_exact or ln.startswith(("pause ", "pause(")):
                            pause_cands.append({"name": cname, "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})
                        elif ln in play_exact or ln.startswith(("play (", "play\xa0(")):
                            play_cands.append({"name": cname, "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})
                    def _pick_best_pp(items: list[dict], exacts: tuple[str, ...]) -> dict | None:
                        if not items:
                            return None
                        return min(
                            items,
                            key=lambda c: (
                                0 if (8 <= c["cx"] <= sw_p - 8 and 24 <= c["cy"] <= sh_p - 8) else 1,
                                0 if c["name"].strip().lower() in exacts else 1,
                                c["cy"],
                                c["cx"],
                            ),
                        )
                    p_best = _pick_best_pp(pause_cands, pause_exact)
                    r_best = _pick_best_pp(play_cands, play_exact)
                    if p_best is not None or r_best is not None:
                        return p_best, r_best
        except Exception:
            pass
        pause_hits = _find_any_ui_elements(
            pause_exact,
            scope=scope,
            pref_types=("Button", "MenuItem", "ToggleButton"),
            allow_hover=include_hover,
        )
        pause_hit = next(
            (c for c in pause_hits if c["type"] in ("Button", "MenuItem", "ToggleButton") and c["name"].strip().lower() != "play/pause"),
            None,
        )
        play_hits = [
            c for c in _find_any_ui_elements(
                ("play", "play video", "play reel", "resume video", "resume playback", "unpause"),
                scope=scope,
                pref_types=("Button", "MenuItem", "ToggleButton"),
                allow_hover=include_hover,
            )
            if c["type"] in ("Button", "MenuItem", "ToggleButton")
            and (
                c["name"].strip().lower() in play_exact
                or c["name"].strip().lower().startswith(("play (", "play\xa0("))
            )
        ]
        play_hit = play_hits[0] if play_hits else None
        return pause_hit, play_hit

    p_hit, r_hit = _scan(include_hover=False)
    if not p_hit and not r_hit and allow_hover and scope == "active":
        v_area = _find_video_click_target(scope=scope)
        if v_area:
            pyautogui.moveTo(v_area[0]["cx"], v_area[0]["cy"], duration=0.04)
            time.sleep(0.14)
            p_hit, r_hit = _scan(include_hover=True)
    return p_hit, r_hit


def _finalize_media_toggle_result(
    res_payload: dict,
    res_img: str | None,
    *,
    is_pause_req: bool,
    is_play_req: bool,
    win_low: str,
    scope: str,
) -> tuple[dict, str | None]:
    """Verify Play<->Pause UIA flip (or stopped video frames) and self-heal once if the first click only woke player controls."""
    global _LAST_PAUSE_ACTION_TS, _LAST_PLAY_ACTION_TS, _LAST_MEDIA_TOGGLE_TS, _LAST_MEDIA_TOGGLE_INTENT

    def _apply_success(retried: bool = False) -> tuple[dict, str | None]:
        res_payload["screen_changed"] = True
        res_payload.pop("warning", None)
        res_payload.pop("media_flipped", None)
        if retried:
            res_payload["self_retried"] = True
        if is_play_req:
            res_payload["playback_active"] = True
            res_payload["media_resumed"] = True
            res_payload["note"] = "Playback resumed (button switched from Play to Pause) — do NOT click Play, tag_id, or video again."
        else:
            res_payload["media_paused"] = True
            res_payload["note"] = "Playback paused (button switched from Pause to Play) — do NOT click Pause, tag_id, or video again."
        return res_payload, res_img

    if res_payload.get("media_flipped"):
        return _apply_success(retried=False)

    if res_payload.get("screen_changed") is not False:
        return res_payload, res_img

    p_chk, r_chk = _inspect_player_play_pause(scope=scope, allow_hover=False)
    flipped_now = (r_chk is not None and p_chk is None) if is_pause_req else (p_chk is not None and r_chk is None)
    if flipped_now:
        return _apply_success(retried=False)

    # For players keeping static button text on Pause, check two brief frames before retrying so we never double-toggle.
    def _frames_stopped() -> bool:
        try:
            t1 = _screen_thumb()
            if _abort_wait(0.11):
                return False
            t2 = _screen_thumb()
            if isinstance(t1, np.ndarray) and isinstance(t2, np.ndarray):
                return not _thumb_changed(t1, t2)
        except Exception:
            pass
        return False

    live_btn = p_chk if (is_pause_req and p_chk is not None and r_chk is None) else (
        r_chk if (is_play_req and r_chk is not None and p_chk is None) else None
    )
    if live_btn is not None:
        if is_pause_req and _frames_stopped():
            return _apply_success(retried=False)
        pyautogui.moveTo(live_btn["cx"], live_btn["cy"], duration=0.01)
        pyautogui.click(live_btn["cx"], live_btn["cy"], button="left")
        dl_retry = time.monotonic() + 0.24
        flipped_retry = False
        while True:
            if _abort_wait(0.025):
                return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
            p2, r2 = _inspect_player_play_pause(scope=scope, allow_hover=False)
            if (r2 is not None and p2 is None) if is_pause_req else (p2 is not None and r2 is None):
                flipped_retry = True
                break
            if time.monotonic() >= dl_retry:
                break
        if not flipped_retry:
            try:
                is_foc_inp, _, _ = _focused_input_info("")
            except Exception:
                is_foc_inp = True
            if not is_foc_inp:
                hk = "k" if "youtube" in win_low else ("space" if any(v in win_low for v in _VIDEO_SITE_HINTS) else "")
                if hk:
                    pyautogui.press(hk)
                    dl_hk = time.monotonic() + 0.20
                    while True:
                        if _abort_wait(0.025):
                            return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
                        p3, r3 = _inspect_player_play_pause(scope=scope, allow_hover=False)
                        if (r3 is not None and p3 is None) if is_pause_req else (p3 is not None and r3 is None):
                            flipped_retry = True
                            break
                        if time.monotonic() >= dl_hk:
                            break
        if flipped_retry or (is_pause_req and _frames_stopped()):
            try:
                fresh_img = capture_screen_jpeg_b64(grid=True, som=False)
                if fresh_img:
                    res_img = fresh_img
            except Exception:
                pass
            return _apply_success(retried=True)

    # Toggle stayed unconfirmed; clear lockout timestamps so subsequent retries are never blocked.
    if is_pause_req:
        _LAST_PAUSE_ACTION_TS = 0.0
        res_payload.pop("media_paused", None)
    else:
        _LAST_PLAY_ACTION_TS = 0.0
        res_payload.pop("media_resumed", None)
    _LAST_MEDIA_TOGGLE_TS = 0.0
    _LAST_MEDIA_TOGGLE_INTENT = ""
    res_payload["screen_changed"] = False
    return res_payload, res_img


_NON_SEARCH_FORM_EXCLUDE_WORDS = (
    "otp",
    "password",
    "passcode",
    "pin",
    "cvv",
    "verification",
    "security code",
    "email",
    "mobile",
    "phone",
    "username",
    "user id",
    "first name",
    "last name",
    "address line",
    "street address",
    "billing address",
    "zip",
    "postal",
    "coupon",
    "promo",
)


def _find_search_edit(scope: str = "active", split_sidebar: bool = False) -> list[dict]:
    """Find the active app/page's search Edit box even when non-empty typed text hides its placeholder name."""
    sw, sh = pyautogui.size()
    with auto.UIAutomationInitializerInThread():
        root = _uia_root(scope)
        if not root or not root.Exists(0, 0):
            return []
        r_name = getattr(root, "Name", "") or ""
        doc = _browser_document_root(root)
        # Never fall back to scanning browser chrome/toolbar (which only contains Address and search bar) when the web page DOM isn't loaded yet.
        if doc is None and _window_browser_key(r_name):
            return []
        start_root = doc if doc is not None else root
        edits = _uia_find_all_cached(start_root, ("EditControl", "ComboBoxControl"), include_unnamed=True) or []
        hits = []
        for cname, ctype, cx, cy in edits:
            low = cname.lower()
            if (
                _is_browser_address_bar_name(low)
                or any(w in low for w in _COMPOSE_INPUT_EXCLUDE_WORDS)
                or any(w in low for w in _NON_SEARCH_FORM_EXCLUDE_WORDS)
                or low == "message"
            ):
                continue
            if 0 < cy < sh * 0.45 and (not split_sidebar or cx < sw * 0.48):
                hits.append({"name": cname or "Search", "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})
        hits.sort(
            key=lambda h: (
                0 if h["name"] != "Search" else 1,
                0 if (split_sidebar and h["cx"] < sw * 0.38 and h["cy"] >= sh * 0.11) else (1 if split_sidebar else 0),
                h["cy"],
                h["cx"],
            )
        )
        return hits[:1]


def _find_whatsapp_search_edit(scope: str = "active") -> list[dict]:
    """Find the top-left WhatsApp search Edit box even when non-empty text hides its placeholder name."""
    return _find_search_edit(scope=scope, split_sidebar=True)


_FOCUSED_INPUT_TYPES = ("EditControl", "ComboBoxControl", "RichEditBoxControl")


def _focused_input_info(low_target: str = "") -> tuple[bool, bool | None, str]:
    """Return (is_focused_input, needs_clear, foc_type) verifying real UIA keyboard focus."""
    try:
        foc = auto.GetFocusedControl()
        foc_type = getattr(foc, "ControlTypeName", "") if foc else ""
        if foc_type not in _FOCUSED_INPUT_TYPES:
            return False, None, foc_type
        # Never trust SetFocus()-faked wrappers where HasKeyboardFocus is explicitly False.
        if getattr(foc, "HasKeyboardFocus", None) is False:
            return False, None, foc_type
        foc_name = (getattr(foc, "Name", "") or "").strip().lower()
        is_search_tgt = bool(
            (low_target and (low_target == "search" or any(h in low_target for h in _SEARCH_INPUT_HINTS) or _is_search_box_target_name(low_target)))
            or (foc_name and (any(h in foc_name for h in _SEARCH_INPUT_HINTS) or _is_search_box_target_name(foc_name)))
        )
        is_compose_tgt = bool(
            low_target
            and any(k in low_target for k in ("type a message", "write a message", "message...", "comment", "caption", "reply"))
        )
        # Ignore unnamed outer container Edit controls when targeting strict form fields (e.g. Password/OTP), while accepting rich-text search & compose boxes.
        if foc_type == "EditControl" and not foc_name and low_target and not (is_search_tgt or is_compose_tgt):
            return False, None, foc_type
        # Chromium/Lexical rich-text inputs (e.g. WhatsApp) expose Value="" or child spans even while holding typed text; always allow clearing search boxes.
        if is_search_tgt:
            return True, None, foc_type
        needs_clear: bool | None = None
        try:
            vp = foc.GetValuePattern()
            if vp is not None:
                val = vp.Value
                if isinstance(val, str):
                    needs_clear = bool(val.strip())
        except Exception:
            pass
        return True, needs_clear, foc_type
    except Exception:
        return False, None, ""


_SPOTIFY_PLAY_CACHE: dict[str, tuple[float, str, dict]] = {}
_SPOTIFY_PLAY_CACHE_TTL = 15.0


def _spotify_norm_title(s: str) -> str:
    """Normalize song/playlist title ignoring spaces, punctuation, quotes, and doubled vowels (e.g. Seethakalam == Seethakaalam)."""
    low = _fold_ascii(str(s or "").replace("\xa0", " ").lower())
    stripped = re.sub(r"[^a-z0-9\u0c00-\u0c7f]+", "", low)
    return re.sub(r"([aeiou])\1+", r"\1", stripped)


def _is_spotify_window(win_title: str | None = None, scope: str = "active") -> bool:
    """Detect Spotify even after its window title switches from 'Spotify' to '<Artist> - <Song>'."""
    active_t = _active_window_title() if win_title is None else str(win_title or "")
    if "spotify" in active_t.lower():
        return True
    if scope != "active":
        return False
    # Only probe the foreground process exe when win_title matches the active OS window (or was omitted).
    if win_title is not None and active_t.strip().lower() != _active_window_title().strip().lower():
        return False
    try:
        _cls, exe_name = _window_class_and_exe(_active_window_hwnd())
        return exe_name.lower() == "spotify.exe"
    except Exception:
        return False


def _spotify_match_tier(query: str, nm: str) -> tuple[int, int, int]:
    """Return (tier, tok_miss, len(full_norm)) where tier 0=exact, 1=core, 2=contains, 3=all-tokens, 4=no-match."""
    q_low = _fold_ascii(str(query or "").replace("\xa0", " ").lower()).strip()
    q_norm = _spotify_norm_title(q_low)
    q_tok_norms = [_spotify_norm_title(t) for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", q_low) if len(t) >= 2]
    q_tok_norms = [t for t in q_tok_norms if t]
    nm_clean = str(nm or "").strip()
    ln = " ".join(nm_clean.replace("\xa0", " ").lower().split())
    title_part = re.sub(r"^(?:play|pause)\s+", "", ln).strip()
    core_part = re.split(r"\s*[\(\[]|\s+-\s+", title_part, maxsplit=1)[0].strip()
    full_norm = _spotify_norm_title(title_part)
    core_norm = _spotify_norm_title(core_part)
    tok_miss = sum(1 for t in q_tok_norms if t not in full_norm) if q_tok_norms else 0
    if q_norm and full_norm == q_norm:
        tier = 0
    elif q_norm and core_norm == q_norm:
        tier = 1
    elif q_norm and q_norm in full_norm:
        tier = 2
    elif q_tok_norms and tok_miss == 0:
        tier = 3
    else:
        tier = 4
    return tier, tok_miss, len(full_norm)


def _rank_spotify_play_candidates(query: str, raw_hits: list[tuple[str, int, int]]) -> list[str]:
    """Rank Spotify (name, cx, cy) Play buttons by normalized exact/core match, token coverage, and Top Result visual position."""
    ranked: list[tuple[tuple[int, int, int, int, int, str], str]] = []
    for nm, cx, cy in raw_hits:
        nm_clean = str(nm or "").strip()
        tier, tok_miss, full_len = _spotify_match_tier(query, nm_clean)
        key = (tier, tok_miss, int(cy) // 48, int(cx) // 140, full_len, nm_clean.lower())
        ranked.append((key, nm_clean))
    ranked.sort(key=lambda item: item[0])
    out: list[str] = []
    seen_out: set[str] = set()
    for _k, nm_clean in ranked:
        if nm_clean and nm_clean not in seen_out:
            seen_out.add(nm_clean)
            out.append(nm_clean)
    return out


_SPOTIFY_SKIP_ANCESTORS = ("player controls", "now playing bar", "now playing view")


def _spotify_bare_play_card_title(tw, el, max_depth: int = 4) -> str:
    """Resolve a bare 'Play' button inside a Spotify Top Result / track card to its card title (None if inside player bar/side view)."""
    cur = el
    card_title = ""
    for _d in range(max_depth):
        try:
            cur = tw.GetParentElement(cur)
        except Exception:
            break
        if cur is None:
            break
        try:
            aname = " ".join((cur.CurrentName or "").replace("\xa0", " ").strip().split())
        except Exception:
            continue
        if not aname:
            continue
        alow = aname.lower()
        if any(bad == alow or bad in alow for bad in _SPOTIFY_SKIP_ANCESTORS):
            return ""
        if alow in ("play", "pause", "search results", "songs", "top result", "main", "your library", "playlists"):
            continue
        if "| spotify" in alow or alow == "spotify":
            continue
        if not card_title:
            card_title = aname
    return card_title


def _spotify_eval_playback_state(
    clicked_name: str,
    saw_card_pause: bool,
    saw_bottom_pause: bool,
    saw_same_play_at_click: bool,
    now_playing_text: str,
) -> bool:
    """Decide whether playback of clicked_name is confirmed active (never falsely confirming a different song)."""
    if saw_card_pause:
        return True
    if saw_bottom_pause:
        if now_playing_text:
            title_q = re.sub(r"^(?:play|pause)\s+", "", " ".join(str(clicked_name or "").replace("\xa0", " ").lower().split())).strip()
            core_q = re.split(r"\s*[\(\[]|\s+-\s+", title_q, maxsplit=1)[0].strip()
            target_norm = _spotify_norm_title(core_q or title_q)
            np_norm = _spotify_norm_title(now_playing_text)
            if len(target_norm) >= 3 and target_norm not in np_norm:
                return False
        return True
    if saw_same_play_at_click:
        return False
    return False


_LAST_SPOTIFY_NOW_PLAYING = ""
_LAST_SPOTIFY_SAW_SAME_PLAY = False


def _should_autoplay_spotify_search(user_text: str, query_text: str, matching_btns: list[str]) -> bool:
    """Return True when the user asked to play a song on Spotify and search already returned a matching Play button."""
    if not matching_btns or not str(query_text or "").strip():
        return False
    low_u = " ".join(str(user_text or "").strip().lower().split())
    if not low_u or not re.search(r"\bplay\b", low_u):
        return False
    if re.search(r"\b(?:don'?t|do\s+not|never|not)\s+(?:auto\s*)?play\b", low_u):
        return False
    if re.search(r"\b(?:search\s+only|only\s+search|just\s+search)\b", low_u):
        return False
    return True


def _spotify_playback_confirm_state(clicked_name: str, scope: str = "active", click_xy: tuple[int, int] | None = None) -> bool | None:
    """Confirm via visible-only native C++ UIA (Button+Group, ~160ms) whether a clicked Spotify Play button started the right song."""
    global _LAST_SPOTIFY_NOW_PLAYING, _LAST_SPOTIFY_SAW_SAME_PLAY
    _LAST_SPOTIFY_NOW_PLAYING = ""
    _LAST_SPOTIFY_SAW_SAME_PLAY = False
    title_q = re.sub(r"^(?:play|pause)\s+", "", " ".join(str(clicked_name or "").replace("\xa0", " ").lower().split())).strip()
    core_q = re.split(r"\s*[\(\[]|\s+-\s+", title_q, maxsplit=1)[0].strip()
    target_norm = _spotify_norm_title(core_q or title_q)
    try:
        _sw_p, sh_p = pyautogui.size()
        with auto.UIAutomationInitializerInThread():
            import uiautomation.uiautomation as _u_sp
            root = _uia_root(scope)
            if not root or not root.Exists(0, 0):
                return None
            doc = _browser_document_root(root)
            sr = doc if doc is not None else root
            raw_el = getattr(sr, "Element", None)
            if raw_el is None or not hasattr(raw_el, "FindAllBuildCache"):
                return None
            uia_sp = _u_sp._AutomationClient.instance().IUIAutomation
            c_or = uia_sp.CreateOrCondition(
                uia_sp.CreatePropertyCondition(_u_sp.PropertyId.ControlTypeProperty, _u_sp.ControlType.ButtonControl),
                uia_sp.CreatePropertyCondition(_u_sp.PropertyId.ControlTypeProperty, _u_sp.ControlType.GroupControl),
            )
            c_vis = uia_sp.CreatePropertyCondition(_u_sp.PropertyId.IsOffscreenProperty, False)
            cond = uia_sp.CreateAndCondition(c_or, c_vis)
            cr = uia_sp.CreateCacheRequest()
            cr.AddProperty(_u_sp.PropertyId.ControlTypeProperty)
            cr.AddProperty(_u_sp.PropertyId.NameProperty)
            cr.AddProperty(_u_sp.PropertyId.BoundingRectangleProperty)
            arr = raw_el.FindAllBuildCache(4, cond, cr)
            count = arr.Length if arr else 0
            if count == 0:
                return None
            saw_card_pause = False
            saw_bottom_pause = False
            saw_same_play_at_click = False
            now_playing_text = ""
            btn_ct = _u_sp.ControlType.ButtonControl
            for i in range(count):
                el = arr.GetElement(i)
                ct_i = el.CachedControlType
                nm = (el.CachedName or "").strip()
                if not nm:
                    continue
                ln = " ".join(nm.replace("\xa0", " ").lower().split())
                if ct_i != btn_ct:
                    if ln.startswith("now playing:"):
                        now_playing_text = nm.split(":", 1)[1].strip()
                    continue
                rc = el.CachedBoundingRectangle
                if not rc or (rc.right - rc.left) <= 2 or (rc.bottom - rc.top) <= 2:
                    continue
                cy_i = (int(rc.top) + int(rc.bottom)) // 2
                cx_i = (int(rc.left) + int(rc.right)) // 2
                if ln == "pause" or ln.startswith("pause "):
                    if cy_i >= int(sh_p * 0.80):
                        saw_bottom_pause = True
                    elif target_norm and ln.startswith("pause "):
                        p_core = re.split(r"\s*[\(\[]|\s+-\s+", ln[6:].strip(), maxsplit=1)[0].strip()
                        if target_norm in _spotify_norm_title(ln[6:]) or (p_core and _spotify_norm_title(p_core) == target_norm):
                            saw_card_pause = True
                elif click_xy is not None and (ln == "play" or ln.startswith("play ")) and abs(cx_i - click_xy[0]) <= 36 and abs(cy_i - click_xy[1]) <= 36:
                    if ln == "play" or not target_norm or target_norm in _spotify_norm_title(ln[5:]):
                        saw_same_play_at_click = True
            _LAST_SPOTIFY_NOW_PLAYING = now_playing_text
            _LAST_SPOTIFY_SAW_SAME_PLAY = saw_same_play_at_click
            return _spotify_eval_playback_state(clicked_name, saw_card_pause, saw_bottom_pause, saw_same_play_at_click, now_playing_text)
    except Exception:
        return None


def _store_spotify_button_cache(win_title: str, nm: str, cx: int, cy: int, hover_only: bool = False) -> None:
    """Store top-leftmost coordinate for a Spotify Play/Pause button keyed by normalized lowercase label."""
    now_sp = time.monotonic()
    if len(_SPOTIFY_PLAY_CACHE) > 64:
        stale = [k for k, (ts, _w, _it) in _SPOTIFY_PLAY_CACHE.items() if (now_sp - ts) > _SPOTIFY_PLAY_CACHE_TTL]
        for k in stale:
            _SPOTIFY_PLAY_CACHE.pop(k, None)
    key = " ".join(str(nm or "").replace("\xa0", " ").strip().lower().split())
    if not key:
        return
    prev = _SPOTIFY_PLAY_CACHE.get(key)
    if prev is not None and (now_sp - prev[0]) <= 1.0 and prev[1].strip().lower() == win_title.strip().lower():
        if (prev[2]["cy"], prev[2]["cx"]) <= (int(cy), int(cx)):
            return
    entry = {"name": str(nm or "").strip(), "type": "Button", "cx": int(cx), "cy": int(cy)}
    if hover_only:
        entry["_hover_only"] = True
    _SPOTIFY_PLAY_CACHE[key] = (now_sp, win_title, entry)


def _lookup_spotify_exact_button(target: str, win_title: str, scope: str = "active") -> dict | None:
    """Fast direct lookup for Spotify 'Play <title>' / 'Pause <title>' buttons (cache first, then native C++ UIA; no OCR)."""
    t_key = " ".join(str(target or "").replace("\xa0", " ").strip().lower().split())
    if not t_key.startswith(("play ", "pause ")):
        return None
    now_sp = time.monotonic()
    win_norm = str(win_title or "").strip().lower()
    cached = _SPOTIFY_PLAY_CACHE.get(t_key)
    if cached is not None:
        c_ts, c_win, c_item = cached
        if (now_sp - c_ts) <= _SPOTIFY_PLAY_CACHE_TTL and str(c_win or "").strip().lower() == win_norm:
            return dict(c_item)
    if not _is_spotify_window(win_title, scope=scope):
        return None
    prefix, rest = t_key.split(" ", 1)
    target_norm = _spotify_norm_title(rest)
    exact_hits: list[dict] = []
    norm_hits: list[dict] = []
    core_hits: list[dict] = []
    tok_hits: list[tuple[tuple[int, int, int, int, int, str], dict]] = []
    exact_bar_hits: list[dict] = []
    norm_bar_hits: list[dict] = []
    try:
        _sw_sp, sh_sp = pyautogui.size()
        with auto.UIAutomationInitializerInThread():
            import uiautomation.uiautomation as _u_sp
            root = _uia_root(scope)
            if not root or not root.Exists(0, 0):
                return None
            doc = _browser_document_root(root)
            sr = doc if doc is not None else root
            raw_el = getattr(sr, "Element", None)
            if raw_el is None or not hasattr(raw_el, "FindAllBuildCache"):
                return None
            uia_sp = _u_sp._AutomationClient.instance().IUIAutomation
            tw_sp = uia_sp.ControlViewWalker
            cond = uia_sp.CreateAndCondition(
                uia_sp.CreatePropertyCondition(_u_sp.PropertyId.ControlTypeProperty, _u_sp.ControlType.ButtonControl),
                uia_sp.CreatePropertyCondition(_u_sp.PropertyId.IsOffscreenProperty, False),
            )
            cr = uia_sp.CreateCacheRequest()
            cr.AddProperty(_u_sp.PropertyId.NameProperty)
            cr.AddProperty(_u_sp.PropertyId.BoundingRectangleProperty)
            arr = raw_el.FindAllBuildCache(4, cond, cr)
            for i in range(arr.Length if arr else 0):
                el = arr.GetElement(i)
                rc = el.CachedBoundingRectangle
                if not rc or (rc.right - rc.left) <= 2 or (rc.bottom - rc.top) <= 2:
                    continue
                raw_nm = (el.CachedName or "").strip()
                raw_ln = " ".join(raw_nm.replace("\xa0", " ").lower().split())
                in_main = rc.top < int(sh_sp * 0.81)
                is_bare_card = False
                if raw_ln == "play" and prefix == "play" and in_main:
                    card_t = _spotify_bare_play_card_title(tw_sp, el)
                    if not card_t:
                        continue
                    nm = f"Play {card_t}"
                    ln = " ".join(nm.replace("\xa0", " ").lower().split())
                    is_bare_card = True
                else:
                    nm = raw_nm
                    ln = raw_ln
                    if not ln.startswith(prefix + " "):
                        continue
                cx_i = (int(rc.left) + int(rc.right)) // 2
                cy_i = (int(rc.top) + int(rc.bottom)) // 2
                item = {"name": nm, "type": "Button", "cx": cx_i, "cy": cy_i}
                if is_bare_card:
                    item["_hover_only"] = True
                cand_rest = ln[len(prefix) + 1:].strip()
                cand_core = re.split(r"\s*[\(\[]|\s+-\s+", cand_rest, maxsplit=1)[0].strip()
                if ln == t_key:
                    (exact_hits if in_main else exact_bar_hits).append(item)
                elif target_norm and _spotify_norm_title(cand_rest) == target_norm:
                    (norm_hits if in_main else norm_bar_hits).append(item)
                elif in_main and target_norm and _spotify_norm_title(cand_core) == target_norm:
                    core_hits.append(item)
                elif in_main and prefix == "play":
                    tier_c, miss_c, full_len_c = _spotify_match_tier(rest, nm)
                    if tier_c <= 3:
                        tok_hits.append(((tier_c, miss_c, cy_i // 48, cx_i // 140, full_len_c, ln), item))
    except Exception:
        return None
    pool = exact_hits or norm_hits or core_hits or (exact_bar_hits if prefix == "pause" else []) or (norm_bar_hits if prefix == "pause" else [])
    if pool:
        picked = min(pool, key=lambda c: (c["cy"], c["cx"]))
    elif tok_hits:
        tok_hits.sort(key=lambda pair: pair[0])
        picked = tok_hits[0][1]
    else:
        return None
    _SPOTIFY_PLAY_CACHE[t_key] = (now_sp, win_title, dict(picked))
    return dict(picked)


def _find_spotify_play_buttons(
    query: str,
    scope: str = "active",
    limit: int = 6,
    require_match: bool = False,
    _cached_raw_el=None,
    _win_title: str | None = None,
) -> list[str]:
    """Return ranked visible Spotify 'Play <track/title>' Button names (including Top Result bare 'Play' cards via parent title).
    Uses visible-only IsOffscreen=False FindAllBuildCache (~150ms vs 375ms) and supports _cached_raw_el reuse during polling."""
    skip_exact = {"play/pause", "play next", "play queue", "play on another device", "play radio"}
    best_by_name: dict[str, tuple[int, int, bool]] = {}
    win_t = _active_window_title() if _win_title is None else _win_title
    try:
        _sw_sp, sh_sp = pyautogui.size()
        bottom_cut = int(sh_sp * 0.81)
        with auto.UIAutomationInitializerInThread():
            import uiautomation.uiautomation as _u_sp
            def _resolve_sp_raw():
                r_f = _uia_root(scope)
                if not r_f or not r_f.Exists(0, 0):
                    return None
                d_f = _browser_document_root(r_f)
                sr_f = d_f if d_f is not None else r_f
                el_f = getattr(sr_f, "Element", None)
                return el_f if (el_f is not None and hasattr(el_f, "FindAllBuildCache")) else None

            raw_el = _cached_raw_el if _cached_raw_el is not None else _resolve_sp_raw()
            if raw_el is None:
                return []
            uia_sp = _u_sp._AutomationClient.instance().IUIAutomation
            tw_sp = uia_sp.ControlViewWalker
            cond = uia_sp.CreateAndCondition(
                uia_sp.CreatePropertyCondition(_u_sp.PropertyId.ControlTypeProperty, _u_sp.ControlType.ButtonControl),
                uia_sp.CreatePropertyCondition(_u_sp.PropertyId.IsOffscreenProperty, False),
            )
            cr = uia_sp.CreateCacheRequest()
            cr.AddProperty(_u_sp.PropertyId.NameProperty)
            cr.AddProperty(_u_sp.PropertyId.BoundingRectangleProperty)
            try:
                arr = raw_el.FindAllBuildCache(4, cond, cr)
            except Exception:
                if _cached_raw_el is None:
                    raise
                raw_el = _resolve_sp_raw()
                if raw_el is None:
                    return []
                arr = raw_el.FindAllBuildCache(4, cond, cr)
            for i in range(arr.Length if arr else 0):
                el = arr.GetElement(i)
                rc = el.CachedBoundingRectangle
                if not rc or rc.top >= bottom_cut or (rc.right - rc.left) <= 2 or (rc.bottom - rc.top) <= 2:
                    continue
                raw_nm = (el.CachedName or "").strip()
                raw_ln = " ".join(raw_nm.replace("\xa0", " ").lower().split())
                is_bare_card = False
                if raw_ln == "play":
                    card_t = _spotify_bare_play_card_title(tw_sp, el)
                    if not card_t:
                        continue
                    nm = f"Play {card_t}"
                    is_bare_card = True
                elif raw_ln.startswith("play ") and raw_ln not in skip_exact and not raw_ln.startswith(("play previous", "play next", "play shuffle")):
                    nm = raw_nm
                else:
                    continue
                cx_i = (int(rc.left) + int(rc.right)) // 2
                cy_i = (int(rc.top) + int(rc.bottom)) // 2
                prev = best_by_name.get(nm)
                if prev is None or (cy_i, cx_i) < (prev[1], prev[0]):
                    best_by_name[nm] = (cx_i, cy_i, is_bare_card)
    except Exception:
        return []
    raw_hits = [(nm, cx_i, cy_i) for nm, (cx_i, cy_i, _hv) in best_by_name.items()]
    for nm, (cx_i, cy_i, hv) in best_by_name.items():
        _store_spotify_button_cache(win_t, nm, cx_i, cy_i, hover_only=hv)
    if require_match and str(query or "").strip():
        raw_hits = [(nm, cx_i, cy_i) for nm, cx_i, cy_i in raw_hits if _spotify_match_tier(query, nm)[0] <= 3]
        if not raw_hits:
            return []
    return _rank_spotify_play_candidates(query, raw_hits)[:limit]


def _clear_focused_input_if_needed(target_name: str = "") -> bool:
    """Clear the currently focused input box rapidly; unconditionally clears search/rich-text boxes."""
    low_target = " ".join(str(target_name or "").strip().lower().split())
    with auto.UIAutomationInitializerInThread():
        is_ok, needs_clear, _ = _focused_input_info(low_target)
    if not is_ok:
        return False
    if needs_clear is False:
        return True
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.01)
    pyautogui.press("backspace")
    time.sleep(0.01)
    return True


def _ensure_input_control_focused(
    target_name: str,
    cx: int,
    cy: int,
    scope: str = "active",
    retry_click: bool = True,
    settle_timeout: float = 0.18,
) -> bool:
    """Wait for click focus to settle quickly, then recover Edit/ComboBox focus without breaking ComboBox carets."""
    low_target = " ".join(str(target_name or "").strip().lower().split())
    try:
        with auto.UIAutomationInitializerInThread():
            def _poll_until_focused(wait_sec: float) -> bool:
                deadline = time.monotonic() + max(0.0, wait_sec)
                while True:
                    ok, _, _ = _focused_input_info(low_target)
                    if ok:
                        return True
                    if time.monotonic() >= deadline:
                        return False
                    time.sleep(0.03)

            # Chromium/Electron focus updates asynchronously (up to ~0.35s on Spotify).
            if _poll_until_focused(settle_timeout):
                return True

            def _try_set_edit_focus() -> bool:
                root = _uia_root(scope)
                if not root or not root.Exists(0, 0):
                    return False
                doc = _browser_document_root(root)
                start_root = doc if doc is not None else root
                raw_el = getattr(start_root, "Element", None)
                if raw_el is None:
                    return False
                import uiautomation.uiautomation as _u

                uia = _u._AutomationClient.instance().IUIAutomation
                # Never call SetFocus() on ComboBoxControl (it focuses the wrapper without placing the HTML <input> caret).
                cond = uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.EditControl)
                cr = uia.CreateCacheRequest()
                cr.AddProperty(_u.PropertyId.NameProperty)
                cr.AddProperty(_u.PropertyId.BoundingRectangleProperty)
                cr.AddProperty(_u.PropertyId.IsOffscreenProperty)
                arr = raw_el.FindAllBuildCache(4, cond, cr)
                cands = []
                for i in range(arr.Length if arr else 0):
                    el = arr.GetElement(i)
                    if el.CachedIsOffscreen:
                        continue
                    rc = el.CachedBoundingRectangle
                    if not rc or (rc.right - rc.left) <= 4 or (rc.bottom - rc.top) <= 4:
                        continue
                    cname = (el.CachedName or "").strip()
                    low_c = cname.lower()
                    if any(w in low_c for w in _COMPOSE_INPUT_EXCLUDE_WORDS) and (
                        not low_target or not any(w in low_target for w in _COMPOSE_INPUT_EXCLUDE_WORDS)
                    ):
                        continue
                    encloses = 0 if (rc.left - 8 <= cx <= rc.right + 8 and rc.top - 8 <= cy <= rc.bottom + 8) else 1
                    name_rank = 0 if (low_target and (low_target == low_c or low_target in low_c)) else (1 if low_c else 2)
                    area = (rc.right - rc.left) * (rc.bottom - rc.top)
                    dist = abs((rc.left + rc.right) // 2 - cx) + abs((rc.top + rc.bottom) // 2 - cy)
                    cands.append(((name_rank, encloses, area, dist), el))
                cands.sort(key=lambda item: item[0])
                for _, el in cands[:2]:
                    try:
                        ctrl = auto.Control.CreateControlFromElement(el)
                        ctrl.SetFocus()
                        time.sleep(0.06)
                        ok, _, _ = _focused_input_info(low_target)
                        if ok:
                            return True
                    except Exception:
                        continue
                return False

            if _try_set_edit_focus():
                return True
            if retry_click:
                pyautogui.moveTo(cx, cy, duration=0.03)
                pyautogui.click(cx, cy, button="left")
                if _poll_until_focused(0.45):
                    return True
                return _try_set_edit_focus()
    except Exception:
        return False
    return False


def _perform_xy_click(px: int, py: int, button: str = "left", double: bool = False, extra: dict | None = None) -> tuple[dict, str | None]:
    """Click a validated screen pixel coordinate and return a verification screenshot."""
    global _LAST_SEARCH_CLICK_TS, _LAST_CLICKED_UI_TARGET, _LAST_SEARCH_TYPED, _LAST_SEARCH_TYPED_TS
    sw, sh = pyautogui.size()
    cx = max(4, min(sw - 5, int(px)))
    cy = max(4, min(sh - 5, int(py)))
    btn = button if button in ("left", "right", "middle") else "left"
    before_thumb = _screen_thumb()
    pyautogui.moveTo(cx, cy, duration=0.03)
    if double:
        pyautogui.doubleClick(cx, cy, button=btn)
    else:
        pyautogui.click(cx, cy, button=btn)
    payload = {
        "ok": True,
        "clicked_px": [cx, cy],
        "clicked_norm": [round(cx / max(1, sw - 1) * 1000), round(cy / max(1, sh - 1) * 1000)],
        "button": btn,
    }
    if extra:
        payload.update(extra)
    res_payload, res_img = _verify_after_action(payload, before_thumb=before_thumb)
    if btn == "left" and not double and not (extra or {}).get("via"):
        try:
            opened_edits = _find_search_edit(scope="active")
            if opened_edits:
                res_payload["opened_search_box"] = _format_ui_items(opened_edits, limit=2)
                with auto.UIAutomationInitializerInThread():
                    is_foc, _, _ = _focused_input_info("search")
                if is_foc:
                    _LAST_SEARCH_CLICK_TS = time.monotonic()
                    _LAST_CLICKED_UI_TARGET = "search"
                    _LAST_SEARCH_TYPED = ""
                    _LAST_SEARCH_TYPED_TS = 0.0
                    res_payload["selection_ready"] = True
                    res_payload["note"] = (
                        f"Opened and focused search box '{opened_edits[0]['name']}' ({opened_edits[0]['type']}); "
                        "call type_text directly without extra list_ui_elements or see_screen calls."
                    )
                else:
                    res_payload["note"] = (
                        f"Search box '{opened_edits[0]['name']}' ({opened_edits[0]['type']}) is open; "
                        f"call click_ui_element({{'name': '{opened_edits[0]['name']}'}}) before calling type_text."
                    )
        except Exception:
            pass
    return res_payload, res_img


def _normalize_wa_msg(s: str) -> str:
    """Normalize chat message text for deduplication and self-reply prevention."""
    return " ".join(str(s or "").strip().lower().split())


_WA_CALL_OR_SYSTEM_PHRASES = (
    "click to call back",
    "missed voice call",
    "missed video call",
    "answered on another device",
    "no answer",
    "waiting for this message",
    "this message was deleted",
    "you deleted this message",
    "messages and calls are end-to-end encrypted",
    "silenced by do not disturb",
    "incoming voice call",
    "incoming video call",
    "outgoing voice call",
    "outgoing video call",
    "in call",
    "click to return",
    "ringing...",
    "calling...",
)


def _is_wa_call_or_system_text(text: str) -> bool:
    """Return True for WhatsApp call-log banners or system notices that must never trigger auto-replies."""
    low = " ".join(str(text or "").replace("\xa0", " ").strip().lower().split())
    if not low:
        return True
    if any(ph in low for ph in _WA_CALL_OR_SYSTEM_PHRASES):
        return True
    if low in ("voice call", "video call", "missed call", "call back", "declined", "in call"):
        return True
    if re.search(r"\b\d+\s*(?:sec(?:ond)?|min(?:ute)?|hr|hour)s?\s+(?:voice|video)\s+call\b", low):
        return True
    return False


def _read_whatsapp_structured_state(scope: str = "active", root_ctrl=None) -> tuple[dict, int, int]:
    """Read live WhatsApp chat rows and sidebar state cleanly, classifying incoming vs outgoing bubbles."""
    import re as _re_wr

    sw, sh = pyautogui.size()
    state = {
        "compose_name": "",
        "header_contact": "",
        "sidebar_rows": [],
        "messages": [],
        "pane_x": int(sw * 0.43),
    }
    try:
        with auto.UIAutomationInitializerInThread():
            import uiautomation.uiautomation as _u

            root = root_ctrl if root_ctrl is not None else _uia_root(scope)
            if not root or not root.Exists(0, 0):
                return state, sw, sh
            doc = _browser_document_root(root)
            sr = doc if doc is not None else root
            raw_sr = getattr(sr, "Element", None)
            if raw_sr is None:
                return state, sw, sh

            uia = _u._AutomationClient.instance().IUIAutomation
            cond = uia.CreateOrConditionFromArray([
                uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.DataItemControl),
                uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.EditControl),
                uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.ButtonControl),
            ])
            cr = uia.CreateCacheRequest()
            cr.AddProperty(_u.PropertyId.NameProperty)
            cr.AddProperty(_u.PropertyId.ControlTypeProperty)
            cr.AddProperty(_u.PropertyId.BoundingRectangleProperty)
            cr.AddProperty(_u.PropertyId.IsOffscreenProperty)
            arr = raw_sr.FindAllBuildCache(4, cond, cr)

            compose_left = None
            compose_right = None
            compose_top = None
            header_left = None
            raw_data_rows = []
            for i in range(arr.Length if arr else 0):
                try:
                    el = arr.GetElement(i)
                    if el.CachedIsOffscreen:
                        continue
                    rc = el.CachedBoundingRectangle
                    if not rc or (rc.right - rc.left) <= 2 or (rc.bottom - rc.top) <= 2:
                        continue
                    ct = el.CachedControlType
                    cn = (el.CachedName or "").strip()
                    low_cn = cn.lower()
                except Exception:
                    continue
                if ct == _u.ControlType.EditControl and any(w in low_cn for w in ("type a message", "write a message")):
                    state["compose_name"] = cn
                    compose_left = int(rc.left)
                    compose_right = int(rc.right)
                    compose_top = int(rc.top)
                elif ct == _u.ControlType.ButtonControl and low_cn.startswith("contact info "):
                    state["header_contact"] = cn[13:].strip()
                    header_left = int(rc.left)
                elif ct == _u.ControlType.DataItemControl:
                    raw_data_rows.append((int(rc.left), int(rc.right), int(rc.top), int(rc.bottom), cn, el))

            pane_x = (
                header_left
                if header_left is not None and header_left >= int(sw * 0.28)
                else (max(int(sw * 0.30), compose_left - 170) if compose_left is not None else int(sw * 0.43))
            )
            max_row_bot = (compose_top - 4) if compose_top is not None else int(sh * 0.92)
            state["pane_x"] = pane_x
            chat_rows = []
            for l_v, r_v, t_v, b_v, cn_v, el_v in raw_data_rows:
                if l_v >= pane_x - 24 and (r_v - l_v) >= 280 and t_v >= int(sh * 0.12) and b_v <= max_row_bot:
                    chat_rows.append((t_v, b_v, l_v, r_v, el_v))
                elif l_v < pane_x and t_v >= int(sh * 0.13) and cn_v:
                    state["sidebar_rows"].append((cn_v, (l_v + r_v) // 2, (t_v + b_v) // 2, l_v, r_v))

            chat_rows.sort(key=lambda x: x[0])
            pane_w = max(200, sw - pane_x)
            _time_only_re = _re_wr.compile(r"^(?:today|yesterday|\d{1,2}:\d{2}(?:\s*(?:am|pm))?|\d{1,2}/\d{1,2}/\d{2,4})$")
            for top_v, bot_v, _l_v, _r_v, row_el in chat_rows[-12:]:
                row_ctrl = auto.Control.CreateControlFromElement(row_el)
                is_out = False
                saw_you_quote_lbl = False
                sender_lbl = ""
                texts: list[str] = []
                min_txt_left = sw
                q = [(row_ctrl, 0)]
                while q:
                    c, d = q.pop(0)
                    try:
                        ct_n = c.ControlTypeName
                        nm = (c.Name or "").strip()
                        low_nm = nm.lower()
                        rc_c = c.BoundingRectangle
                    except Exception:
                        continue
                    if ct_n == "ImageControl" and any(k in low_nm for k in ("read", "dblcheck", "check", "delivered", "sent")):
                        is_out = True
                    elif ct_n == "ButtonControl" and any(k in low_nm for k in (" read", " delivered", " sent", " pending")):
                        is_out = True
                    elif ct_n == "GroupControl":
                        if low_nm == "you:" or low_nm.startswith(("you ", "you\xa0")):
                            is_out = True
                        elif low_nm.endswith(":") and len(low_nm) <= 45:
                            sender_lbl = nm[:-1].strip()
                        elif rc_c and (compose_right is not None and rc_c.right >= compose_right - 15) and rc_c.left >= pane_x + int(pane_w * 0.28):
                            is_out = True
                    elif ct_n == "TextControl" and nm:
                        if nm == "You" or nm == "You:":
                            saw_you_quote_lbl = True
                        elif (
                            not _time_only_re.match(low_nm)
                            and low_nm not in ("read", "delivered", "sent", "pending")
                            and not _re_wr.match(r"^\d+\s+unread\s+messages?$", low_nm)
                        ):
                            texts.append(nm)
                            if rc_c:
                                min_txt_left = min(min_txt_left, int(rc_c.left))
                    if d < 8:
                        try:
                            for ch in c.GetChildren():
                                q.append((ch, d + 1))
                        except Exception:
                            pass
                if not is_out and not sender_lbl and texts and min_txt_left >= pane_x + int(pane_w * 0.28):
                    is_out = True
                if saw_you_quote_lbl and not is_out:
                    # Quoted reply to user's own message: drop the quoted self-text and keep only the friend's new trailing text.
                    if len(texts) >= 2:
                        texts = [texts[-1]]
                    else:
                        continue
                joined = " ".join(texts).strip()
                if joined and not _is_wa_call_or_system_text(joined):
                    state["messages"].append({
                        "text": joined,
                        "is_out": is_out,
                        "sender": sender_lbl,
                        "cy": (top_v + bot_v) // 2,
                    })
    except Exception:
        pass
    return state, sw, sh


def _collect_wa_pane_items(scope: str = "active", allow_wa_window: bool = False) -> tuple[list[tuple], int, int]:
    """Scan WhatsApp UIA elements cleanly (structured row parser for active or visible WhatsApp window, cached scan otherwise)."""
    win_low = _active_window_title().lower()
    st = None
    sw, sh = pyautogui.size()
    if "whatsapp" in win_low:
        st, sw, sh = _read_whatsapp_structured_state(scope=scope)
    elif allow_wa_window:
        try:
            with auto.UIAutomationInitializerInThread():
                for w_wa in _matching_windows("whatsapp"):
                    if getattr(w_wa, "isMinimized", False) or not getattr(w_wa, "_hWnd", None):
                        continue
                    wa_ctrl = auto.ControlFromHandle(w_wa._hWnd)
                    if wa_ctrl and wa_ctrl.Exists(0, 0):
                        st, sw, sh = _read_whatsapp_structured_state(scope=scope, root_ctrl=wa_ctrl)
                        if st["messages"] or st["compose_name"] or st["header_contact"] or st["sidebar_rows"]:
                            break
        except Exception:
            pass
    if st is not None and (st["messages"] or st["compose_name"] or st["header_contact"] or st["sidebar_rows"]):
        items: list[tuple] = []
        px = st["pane_x"]
        if st["compose_name"]:
            items.append((st["compose_name"], "EditControl", px + 220, int(sh * 0.88), px + 80, sw - 80))
        if st["header_contact"]:
            items.append((st["header_contact"], "TextControl", px + 140, int(sh * 0.14), px + 80, px + 360))
        for s_nm, s_cx, s_cy, s_l, s_r in st["sidebar_rows"]:
            items.append((s_nm, "ListItemControl", s_cx, s_cy, s_l, s_r))
        for m in st["messages"]:
            if m["is_out"]:
                items.append((m["text"], "WA_OUT_MSG", sw - 180, m["cy"], sw - 420, sw - 80))
            else:
                items.append((m["text"], "WA_IN_MSG", px + 140, m["cy"], px + 60, px + 440))
        return items, sw, sh

    if allow_wa_window and "whatsapp" not in win_low:
        return [], sw, sh

    items = []
    try:
        with auto.UIAutomationInitializerInThread():
            root = _uia_root(scope)
            if not root or not root.Exists(0, 0):
                return items, sw, sh
            doc = _browser_document_root(root)
            sr = doc if doc is not None else root
            items = (
                _uia_find_all_cached(
                    sr,
                    ("TextControl", "ListItemControl", "DataItemControl", "GroupControl", "ButtonControl", "EditControl"),
                    budget=0.16,
                    max_scan=360,
                    return_rects=True,
                )
                or []
            )
    except Exception:
        pass
    return items, sw, sh


def _extract_whatsapp_incoming_delta(
    items: list[tuple],
    sw: int,
    sh: int,
    target_norm: str = "",
    sent_replies: set[str] | None = None,
    seen_counts: dict[str, int] | None = None,
) -> dict:
    """Extract incoming WhatsApp messages, unread sidebar alerts for target, and newly arrived incoming texts."""
    import re as _re_wa

    pane_x = int(sw * 0.34)
    pane_mid = pane_x + int((sw - pane_x) * 0.48)
    sent_set = sent_replies or set()
    prev_counts = seen_counts if seen_counts is not None else {}

    compose_open = False
    chat_open_for_target = False
    sidebar_unread = None
    header_match = False

    status_cys: list[int] = []
    raw_msg_nodes: list[tuple] = []
    dialogue_rows: list[tuple[int, str, str]] = []
    text_msg_bands: list[tuple[int, int, str]] = []
    friend_label = target_norm.title() if target_norm else "Friend"

    _ui_ignore_exact = {
        "delivered", "read", "sent", "pending", "typing...", "online", "today", "yesterday",
        "unread messages", "unread message", "scroll to bottom", "down", "chats", "status",
        "updates", "calls", "communities", "channels", "meta ai", "search", "menu", "attach",
        "emoji", "mic", "send", "voice message", "back", "close", "video", "call", "info",
    }
    _time_pat = _re_wa.compile(r"^(?:today|yesterday|\d{1,2}:\d{2}(?:\s*(?:am|pm))?|\d{1,2}/\d{1,2}/\d{2,4})$")
    _unread_banner_pat = _re_wa.compile(r"^\d+\s+unread\s+messages?$")

    for row in items:
        if len(row) >= 6:
            cname, ctype, cx, cy, left, right = row[0], row[1], row[2], row[3], row[4], row[5]
        else:
            cname, ctype, cx, cy = row[0], row[1], row[2], row[3]
            left, right = None, None
        s = str(cname or "").strip()
        if not s:
            continue
        low = s.lower()

        if ctype == "WA_OUT_MSG":
            dialogue_rows.append((cy, "You", s))
            continue
        if ctype == "WA_IN_MSG":
            norm_s = _normalize_wa_msg(s)
            if (
                norm_s
                and norm_s not in sent_set
                and norm_s not in _ui_ignore_exact
                and not _is_wa_call_or_system_text(s)
                and not _unread_banner_pat.match(norm_s)
                and not _time_pat.match(norm_s)
                and not (target_norm and norm_s in (target_norm, f"{target_norm}:"))
            ):
                raw_msg_nodes.append((s, norm_s, "WA_IN_MSG", cx, cy, left, right))
                dialogue_rows.append((cy, friend_label, s))
            continue

        if cy >= int(sh * 0.72) and cx >= pane_x and (
            ctype == "EditControl" or any(w in low for w in ("type a message", "write a message"))
        ):
            compose_open = True
            if not target_norm or target_norm in low:
                chat_open_for_target = True
            continue

        if cx >= pane_x and cy < int(sh * 0.16):
            if target_norm and target_norm in low:
                header_match = True
            continue

        if cx < int(sw * 0.44) and cy >= int(sh * 0.13) and ctype in ("ListItemControl", "DataItemControl", "ButtonControl"):
            match_tgt = (target_norm in low) if target_norm else (
                cx >= int(sw * 0.055)
                and len(s) >= 6
                and not low.startswith(("unread", "chats", "updates", "status", "calls", "communities", "channels", "archived"))
            )
            if (
                match_tgt
                and ("unread message" in low or "unread" in low)
                and sidebar_unread is None
            ):
                sidebar_unread = {"name": s, "cx": cx, "cy": cy}
            continue

        if cx < pane_x or cy < int(sh * 0.14) or cy > int(sh * 0.92):
            continue

        if low in ("delivered", "read", "sent", "msg-dblcheck", "msg-check"):
            status_cys.append(cy)
            continue

        if ctype in ("ButtonControl", "EditControl", "SliderControl", "TabItemControl"):
            continue
        if _re_wa.fullmatch(r"[\s✓✔•·+]+", s) or _time_pat.match(low) or _unread_banner_pat.match(low):
            continue
        if low in _ui_ignore_exact or "end-to-end encrypted" in low or low.startswith(("type a message", "search or start", "click here for")):
            continue
        if target_norm and low in (target_norm, f"{target_norm}:"):
            continue
        if _is_wa_call_or_system_text(s) or (low.startswith(("missed ", "voice call", "video call")) and len(low) < 28):
            continue

        norm_s = _normalize_wa_msg(s)
        if not norm_s:
            continue
        if ctype == "TextControl":
            text_msg_bands.append((cy, cx, norm_s))
        raw_msg_nodes.append((s, norm_s, ctype, cx, cy, left, right))

    if target_norm and compose_open and header_match:
        chat_open_for_target = True

    incoming_items: list[tuple[str, str, int]] = []
    seen_band_keys: set[tuple[int, str]] = set()
    raw_msg_nodes.sort(key=lambda r: (r[4], 0 if r[2] in ("WA_IN_MSG", "TextControl") else 1, r[3]))

    for s, norm_s, ctype, cx, cy, left, right in raw_msg_nodes:
        if ctype not in ("WA_IN_MSG", "TextControl") and any(abs(cy - ty) <= 16 and (tn in norm_s or norm_s in tn) for ty, _tx, tn in text_msg_bands):
            continue
        low = norm_s
        if ctype != "WA_IN_MSG":
            if low.startswith(("you:", "you ", "you\xa0", "you sent", "you replied")) or low.endswith((" delivered", " read")):
                continue
            if any(abs(cy - scy) <= 45 for scy in status_cys):
                continue
            is_right_bubble = (
                (left is not None and right is not None and right >= int(sw * 0.88) and left >= int(pane_mid - sw * 0.04))
                or cx >= int(sw * 0.72)
            )
            if is_right_bubble:
                continue
        if norm_s in sent_set:
            continue
        bk = (cy // 14, norm_s[:48])
        if bk in seen_band_keys:
            continue
        seen_band_keys.add(bk)
        incoming_items.append((norm_s, s, cy))

    curr_counts: dict[str, int] = {}
    for norm_s, _raw, _cy in incoming_items:
        curr_counts[norm_s] = curr_counts.get(norm_s, 0) + 1

    new_incoming: list[str] = []
    rem_seen = dict(prev_counts)
    for norm_s, raw_s, _cy in incoming_items:
        if rem_seen.get(norm_s, 0) > 0:
            rem_seen[norm_s] -= 1
        else:
            new_incoming.append(raw_s)

    if not dialogue_rows and incoming_items:
        dialogue_rows = [(cy, friend_label, raw_s) for _n, raw_s, cy in incoming_items]
    dialogue_rows.sort(key=lambda r: r[0])

    return {
        "compose_open": compose_open,
        "chat_open_for_target": chat_open_for_target,
        "sidebar_unread": sidebar_unread,
        "incoming_items": incoming_items,
        "new_incoming": new_incoming,
        "counts": curr_counts,
        "recent_dialogue": [f"{spk}: {txt}" for _cy, spk, txt in dialogue_rows[-8:]],
    }


_MONITOR_GEN_LOCK = threading.Lock()
_MONITOR_KEY_LATENCY: dict[str, float] = {}
_MONITOR_BAD_UNTIL: dict[tuple[str, str], float] = {}


def _monitor_should_use_fixed_reply(then_type: str, then_instruction: str, reply_text: str) -> bool:
    """Return True only when `reply_text` should be sent verbatim without reading incoming messages."""
    rep = " ".join(str(reply_text or "").strip().lower().split()).strip("'\"")
    if not rep:
        return False
    if str(then_type or "").strip().lower() != "auto_reply":
        return True
    inst = " ".join(str(then_instruction or "").strip().lower().split())
    if not inst:
        return True
    dynamic_cues = (
        "relevan", "depend", "context", "roast", "based on", "according",
        "whatever he", "his message", "their message", "reply to", "answer",
        "respond", "different", "varied", "unique", "tenglish", "telugu",
        "hindi", "natural", "chat back",
    )
    verbatim_cues = (
        "exact text", "exact message", "exact phrase", "verbatim", "fixed message",
        "fixed reply", "always say", "always reply with", "always send", "same message",
        "same reply", "literally say", "only say",
    )
    if any(c in inst for c in verbatim_cues) and (rep in inst or not any(d in inst for d in dynamic_cues)):
        return True
    if any(d in inst for d in dynamic_cues):
        return False
    return rep in inst and len(rep) >= 4


def _mask_profanity_for_llm(text: str) -> str:
    """Mask harsh profanity tokens for safety retry while preserving conversational meaning."""
    import re as _re_mp

    def _sub(m):
        w = m.group(0)
        return w[0] + "*" * max(1, len(w) - 2) + (w[-1] if len(w) > 1 else "")

    return _re_mp.sub(r"\b(?:deng\w*|fuck\w*|shit\w*|bitch\w*|chut\w*|madar\w*|bhen\w*|erripuk\w*|puk\w*)\b", _sub, str(text or ""), flags=_re_mp.IGNORECASE)


def _generate_monitor_reply(
    friend_name: str,
    incoming_text: str,
    recent_context: list[str],
    instruction: str,
    avoid_replies: list[str] | tuple[str, ...] = (),
    recent_dialogue: list[str] | tuple[str, ...] = (),
) -> str:
    """Generate one fast contextual chat reply via gemini-3.5-flash-lite (falling back cleanly across keys/models)."""
    import urllib.error
    import urllib.request

    keys = load_gemini_keys()
    raw_order = keys[1:] + keys[:1] if len(keys) > 1 else keys
    with _MONITOR_GEN_LOCK:
        lat_snap = dict(_MONITOR_KEY_LATENCY)
        bad_snap = dict(_MONITOR_BAD_UNTIL)

    # Prefer keys with fastest proven latency first, keeping stable fallback order for untested keys.
    reply_keys = sorted(
        enumerate(raw_order),
        key=lambda kv: (lat_snap.get(kv[1], 10.0 + kv[0]), kv[0]),
    )
    reply_keys = [k for _i, k in reply_keys]

    sys_msg = (
        "You write ONE short, witty, natural WhatsApp reply on behalf of the user. "
        "Read the friend's NEWEST INCOMING MESSAGE and recent conversation carefully, and reply directly to what they actually just said or asked — NEVER repeat a generic greeting or ignore their message. "
        "Output ONLY the exact message text to send (no quotes, no explanation, no markdown, no XML tags). "
        "Match the requested language/style (e.g. playful Tenglish / Telugu-English banter or roast if requested), stay witty without severe profanity or slurs, and keep it to 1 short punchy sentence."
    )

    def _build_body(inc: str, ctx: list[str], dlg: list[str] | tuple[str, ...]) -> bytes:
        dlg_block = ("Recent conversation:\n" + "\n".join(dlg[-6:]) + "\n") if dlg else f"Recent incoming messages: {json.dumps(ctx[-4:], ensure_ascii=False)}\n"
        prompt = (
            f"Friend/Contact: {friend_name or 'Friend'}\n"
            f"{dlg_block}"
            f"Newest incoming message to reply to: {inc}\n"
            f"User instruction: {instruction or 'Reply naturally and relevantly.'}\n"
            f"Do NOT repeat any of these previous replies: {list(avoid_replies)[-6:]}\n"
            "Write a fresh, directly relevant 1-line reply:"
        )
        return json.dumps({
            "systemInstruction": {"parts": [{"text": sys_msg}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.65, "maxOutputTokens": 96},
        }).encode("utf-8")

    candidates = list(dict.fromkeys(["gemini-3.5-flash-lite", PLANNER_MODEL]))
    bodies = [
        _build_body(incoming_text, recent_context, recent_dialogue),
        _build_body(_mask_profanity_for_llm(incoming_text), [_mask_profanity_for_llm(x) for x in recent_context], [_mask_profanity_for_llm(x) for x in recent_dialogue]),
    ]
    last_err = ""
    for body in bodies:
        for api_key in reply_keys:
            for model_name in candidates:
                if APP_EXIT.is_set():
                    return ""
                if bad_snap.get((api_key, model_name), 0.0) > time.monotonic():
                    continue
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
                req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
                t0 = time.perf_counter()
                try:
                    with urllib.request.urlopen(req, timeout=4.5) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                    cand0 = (data.get("candidates") or [{}])[0]
                    parts = (cand0.get("content") or {}).get("parts") or []
                    raw = "".join(str(p.get("text") or "") for p in parts)
                    clean = _clean_spoken_text(raw).strip().strip('"').strip("'")
                    clean = " ".join(clean.splitlines()).strip()
                    if clean:
                        elapsed = time.perf_counter() - t0
                        with _MONITOR_GEN_LOCK:
                            _MONITOR_KEY_LATENCY[api_key] = elapsed
                        return clean
                    fin = str(cand0.get("finishReason") or "")
                    last_err = f"{model_name} empty (finishReason={fin})"
                    if fin in ("SAFETY", "PROHIBITED_CONTENT", "RECITATION"):
                        break
                except urllib.error.HTTPError as e:
                    last_err = f"{model_name} HTTP {e.code}"
                    if e.code in (401, 403):
                        with _MONITOR_GEN_LOCK:
                            for m_cd in candidates:
                                _MONITOR_BAD_UNTIL[(api_key, m_cd)] = time.monotonic() + 300.0
                        break
                    if e.code == 429:
                        with _MONITOR_GEN_LOCK:
                            _MONITOR_BAD_UNTIL[(api_key, model_name)] = time.monotonic() + 90.0
                        continue
                    if e.code in (400, 404, 500, 502, 503, 504):
                        continue
                    return ""
                except Exception as e_gen:
                    last_err = f"{model_name} {type(e_gen).__name__}: {e_gen}"
                    with _MONITOR_GEN_LOCK:
                        _MONITOR_BAD_UNTIL[(api_key, model_name)] = time.monotonic() + 25.0
                    continue
        if incoming_text == _mask_profanity_for_llm(incoming_text):
            break
    if last_err:
        print(f"[MONITOR_GEN_ERR] {last_err}", flush=True)
    return ""


def _focus_and_send_chat_reply(reply_text: str, target_friend: str = "", sidebar_hit: dict | None = None) -> dict:
    """Focus the active chat compose box (switching from sidebar row if needed) and send `reply_text` atomically."""
    if not reply_text:
        return {"ok": False, "error": "Empty reply text."}
    win_l = _active_window_title().lower()
    if "whatsapp" not in win_l:
        wa_w = _find_app_window("whatsapp", exclude_browsers=False)
        if wa_w:
            _activate_window(wa_w)
            time.sleep(0.12)
        else:
            return {"ok": False, "error": "WhatsApp window is not open."}

    if sidebar_hit is not None:
        pyautogui.moveTo(sidebar_hit["cx"], sidebar_hit["cy"], duration=0.02)
        pyautogui.click(sidebar_hit["cx"], sidebar_hit["cy"], button="left")
        time.sleep(0.18)

    # Ensure compose Edit box is focused before typing so text never lands anywhere else.
    foc_ok = False
    try:
        with auto.UIAutomationInitializerInThread():
            fc = auto.GetFocusedControl()
            fn = (getattr(fc, "Name", "") or "").lower() if fc else ""
            if (
                fc
                and getattr(fc, "ControlTypeName", "") in _FOCUSED_INPUT_TYPES
                and getattr(fc, "HasKeyboardFocus", None) is not False
                and any(w in fn for w in ("type a message", "write a message"))
                and (not target_friend or target_friend.lower() in fn)
            ):
                foc_ok = True
    except Exception:
        pass

    if not foc_ok:
        edits = _find_ui_elements_by_name("type a message", scope="active", allow_fuzzy=False)
        if target_friend:
            t_low = target_friend.lower()
            tgt_edits = [e for e in edits if t_low in e["name"].lower()]
            if tgt_edits:
                edits = tgt_edits
        if not edits:
            return {"ok": False, "error": "WhatsApp message box is not focused/open."}
        if not _ensure_input_control_focused(edits[0]["name"], edits[0]["cx"], edits[0]["cy"], scope="active", retry_click=True, settle_timeout=0.18):
            return {"ok": False, "error": "Failed to focus WhatsApp message box."}

    _type_unicode_text(reply_text, animate=True, allow_paste=False, soft_newline=True)
    pyautogui.press("enter")
    time.sleep(0.05)
    return {"ok": True, "sent": reply_text}


def _set_clipboard_files(file_paths: list[str]) -> bool:
    """Copy local file path(s) onto the Windows clipboard as CF_HDROP for instant Ctrl+V attachment."""
    import ctypes.wintypes as wt
    import struct as _st

    clean_paths = [os.path.abspath(p) for p in file_paths if p and os.path.exists(p)]
    if not clean_paths:
        return False

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wt.HWND]
    user32.OpenClipboard.restype = wt.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wt.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wt.BOOL
    user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    user32.SetClipboardData.restype = wt.HANDLE
    kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wt.HGLOBAL
    kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalUnlock.restype = wt.BOOL
    kernel32.GlobalFree.argtypes = [wt.HGLOBAL]
    kernel32.GlobalFree.restype = wt.HGLOBAL

    # DROPFILES header (20 bytes): pFiles=20, pt.x=0, pt.y=0, fNC=0, fWide=1 (UTF-16LE)
    header = _st.pack("<IiiII", 20, 0, 0, 0, 1)
    payload = ("\0".join(clean_paths) + "\0\0").encode("utf-16-le")
    blob = header + payload
    hmem = kernel32.GlobalAlloc(0x0042, len(blob))
    if not hmem:
        return False
    ptr = kernel32.GlobalLock(hmem)
    if not ptr:
        kernel32.GlobalFree(hmem)
        return False
    ctypes.memmove(ptr, blob, len(blob))
    kernel32.GlobalUnlock(hmem)

    opened = False
    for _ in range(5):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.02)
    if opened:
        try:
            user32.EmptyClipboard()
            if user32.SetClipboardData(15, hmem):  # CF_HDROP = 15
                return True
        finally:
            user32.CloseClipboard()
    kernel32.GlobalFree(hmem)
    return False


def _ensure_whatsapp_ready_and_chat(target_friend: str = "", sidebar_hit: dict | None = None) -> tuple[bool, str]:
    """Activate WhatsApp (desktop or browser tab) and open target_friend chat with minimal latency."""
    win_t = _active_window_title()
    if "whatsapp" not in win_t.lower():
        wa_w = _find_app_window("whatsapp", exclude_browsers=False)
        if wa_w:
            _activate_window(wa_w)
            time.sleep(0.10)
        else:
            tab_res, _ = _run_manage_tabs({"action": "switch", "target": "WhatsApp"})
            if tab_res.get("ok"):
                time.sleep(0.12)
            else:
                op_res, _ = run_tool("open_app", {"name": "whatsapp"})
                if not op_res.get("ok"):
                    return False, str(op_res.get("error") or "WhatsApp is not open.")
                time.sleep(0.35)

    if sidebar_hit is not None:
        pyautogui.moveTo(sidebar_hit["cx"], sidebar_hit["cy"], duration=0.015)
        pyautogui.click(sidebar_hit["cx"], sidebar_hit["cy"], button="left")
        time.sleep(0.15)
        return True, ""

    tgt = " ".join(str(target_friend or "").strip().split())
    if not tgt:
        return True, ""

    t_low = tgt.lower()
    # 0ms fast check: is this contact's chat already open?
    items, sw, sh = _collect_wa_pane_items("active", allow_wa_window=True)
    pane_x = int(sw * 0.34) if sw else 320
    already_open = False
    for row in items:
        cname = str(row[0] or "").strip().lower()
        cx, cy = int(row[2]), int(row[3])
        if cx >= pane_x and (cy >= int(sh * 0.72) or cy < int(sh * 0.16)) and t_low in cname:
            already_open = True
            break
    if already_open:
        return True, ""

    # Sidebar visible direct click (faster than searching)
    for row in items:
        cname = str(row[0] or "")
        ctype = str(row[1] or "")
        cx, cy = int(row[2]), int(row[3])
        if cx < int(sw * 0.44) and cy >= int(sh * 0.13) and ctype in ("ListItemControl", "DataItemControl", "ButtonControl"):
            if t_low in cname.lower():
                pyautogui.moveTo(cx, cy, duration=0.015)
                pyautogui.click(cx, cy, button="left")
                time.sleep(0.16)
                return True, ""

    # Search sidebar chat box cleanly and select matching row
    srch = _find_any_ui_elements(("search or start a new chat", "search"), scope="active", pref_types=("Edit", "ComboBox"))
    if not srch:
        return False, f"Could not find WhatsApp search box to open '{tgt}'."
    if not _ensure_input_control_focused(srch[0]["name"], srch[0]["cx"], srch[0]["cy"], scope="active", retry_click=True, settle_timeout=0.15):
        return False, "Failed to focus WhatsApp search box."
    pyautogui.hotkey("ctrl", "a")
    pyautogui.press("backspace")
    _type_unicode_text(tgt, animate=False, allow_paste=True, interval=0.0)
    time.sleep(0.28)
    hits = _find_ui_elements_by_name(t_low, scope="active", allow_fuzzy=True)
    row_hits = [h for h in hits if h["cx"] < int((sw or 1920) * 0.44) and h["cy"] > int((sh or 1080) * 0.14)]
    if not row_hits:
        return False, f"Contact '{tgt}' not found in WhatsApp."
    row_hits.sort(key=lambda h: h["cy"])
    pyautogui.moveTo(row_hits[0]["cx"], row_hits[0]["cy"], duration=0.015)
    pyautogui.click(row_hits[0]["cx"], row_hits[0]["cy"], button="left")
    time.sleep(0.16)
    return True, ""


def _wait_and_send_wa_preview(caption: str = "", timeout: float = 0.85, before_thumb: np.ndarray | None = None) -> tuple[bool, str]:
    """Wait until WhatsApp file attachment preview appears, apply optional caption, and click Send."""
    dl = time.monotonic() + timeout
    preview_ready = False
    send_btn = None

    while time.monotonic() < dl:
        add_caps = _find_any_ui_elements(("add a caption", "type a message"), scope="active", pref_types=("Edit",))
        sends = [
            b for b in _find_ui_elements_by_name("send", scope="active", allow_fuzzy=False)
            if "voice" not in b["name"].lower() and b.get("type") in ("Button", "Image", "Pane", None, "ButtonControl")
        ]
        # Attachment preview renders a visible Send button even with empty text OR an "Add a caption" box + screen change
        has_cap = any("add a caption" in (e["name"] or "").lower() for e in add_caps)
        changed = before_thumb is None or _thumb_changed(before_thumb, _screen_thumb())
        if sends and (has_cap or changed):
            send_btn = sends[-1]
            preview_ready = True
            break
        if has_cap:
            preview_ready = True
            break
        time.sleep(0.04)

    if not preview_ready:
        return False, ""

    if caption:
        cap_edits = _find_any_ui_elements(("add a caption",), scope="active", pref_types=("Edit",))
        if cap_edits:
            _ensure_input_control_focused(cap_edits[0]["name"], cap_edits[0]["cx"], cap_edits[0]["cy"], scope="active", retry_click=False, settle_timeout=0.10)
        _type_unicode_text(caption, animate=False, allow_paste=True, interval=0.0, soft_newline=True)
        time.sleep(0.04)

    if send_btn is not None:
        pyautogui.moveTo(send_btn["cx"], send_btn["cy"], duration=0.015)
        pyautogui.click(send_btn["cx"], send_btn["cy"], button="left")
    else:
        pyautogui.press("enter")
    time.sleep(0.08)
    return True, "preview_send"


def _fast_send_file_in_whatsapp(
    file_path: str,
    target_friend: str = "",
    caption: str = "",
    sidebar_hit: dict | None = None,
) -> dict:
    """Attach a local file directly in WhatsApp (CF_HDROP Ctrl+V zero-lag fast path + File Dialog fallback) and send."""
    t0 = time.monotonic()
    if not file_path or not os.path.isfile(file_path):
        return {"ok": False, "error": f"File not found: {file_path}"}
    if disk_assistant.is_sensitive_file(file_path):
        return {"ok": False, "error": "Refused to share protected key/secret file."}

    ok_chat, err_chat = _ensure_whatsapp_ready_and_chat(target_friend=target_friend, sidebar_hit=sidebar_hit)
    if not ok_chat:
        return {"ok": False, "error": err_chat}

    # Ensure compose Edit box is focused cleanly (0ms UIA lookup if already focused)
    compose_focused = False
    try:
        with auto.UIAutomationInitializerInThread():
            fc = auto.GetFocusedControl()
            fn = (getattr(fc, "Name", "") or "").lower() if fc else ""
            if (
                fc
                and getattr(fc, "ControlTypeName", "") in _FOCUSED_INPUT_TYPES
                and getattr(fc, "HasKeyboardFocus", None) is not False
                and any(w in fn for w in ("type a message", "write a message"))
                and (not target_friend or target_friend.lower() in fn)
            ):
                compose_focused = True
    except Exception:
        pass

    if not compose_focused:
        edits = _find_any_ui_elements(("type a message", "write a message"), scope="active", pref_types=("Edit",))
        if not edits:
            return {"ok": False, "error": "WhatsApp compose message box not open."}
        if target_friend:
            tl = target_friend.lower()
            t_ed = [e for e in edits if tl in (e["name"] or "").lower()]
            if t_ed:
                edits = t_ed
        _ensure_input_control_focused(edits[0]["name"], edits[0]["cx"], edits[0]["cy"], scope="active", retry_click=True, settle_timeout=0.14)

    fname = os.path.basename(file_path)
    # Method 1: Ultra-fast CF_HDROP Ctrl+V paste directly into WhatsApp (<0.5s, zero Open dialog!)
    if _set_clipboard_files([file_path]):
        before_th = _screen_thumb()
        time.sleep(0.02)
        pyautogui.hotkey("ctrl", "v")
        sent_ok, via = _wait_and_send_wa_preview(caption=caption, timeout=0.80, before_thumb=before_th)
        if sent_ok:
            return {
                "ok": True,
                "sent_file": fname,
                "full_path": file_path,
                "contact": target_friend or "active_chat",
                "via": "clipboard_hdrop",
                "elapsed_sec": round(time.monotonic() - t0, 2),
            }

    # Method 2: Guaranteed fallback via Attach -> Document -> #32770 Direct Submit -> Send
    att = _find_any_ui_elements(("attach", "attach file"), scope="active", pref_types=("Button",))
    if not att:
        return {"ok": False, "error": "Could not locate WhatsApp Attach button."}
    pyautogui.moveTo(att[0]["cx"], att[0]["cy"], duration=0.015)
    pyautogui.click(att[0]["cx"], att[0]["cy"], button="left")
    dl_menu = time.monotonic() + 1.0
    doc_btn = None
    while time.monotonic() < dl_menu:
        docs = _find_any_ui_elements(("document",), scope="active", pref_types=("Button", "MenuItem", "ListItem", "Text"))
        if docs:
            doc_btn = docs[0]
            break
        time.sleep(0.04)
    if doc_btn is None:
        return {"ok": False, "error": "WhatsApp 'Document' option did not appear."}
    pyautogui.moveTo(doc_btn["cx"], doc_btn["cy"], duration=0.015)
    pyautogui.click(doc_btn["cx"], doc_btn["cy"], button="left")

    dl_dlg = time.monotonic() + 2.2
    dlg_hwnd = 0
    while time.monotonic() < dl_dlg:
        hwnd_now = _active_window_hwnd()
        if _is_file_open_dialog(hwnd_now):
            dlg_hwnd = hwnd_now
            break
        time.sleep(0.04)
    if not dlg_hwnd:
        return {"ok": False, "error": "Windows File Open dialog did not open."}

    ok_sub, err_sub = _submit_file_in_open_dialog(dlg_hwnd, file_path)
    if not ok_sub:
        return {"ok": False, "error": err_sub or "Failed to submit file in Open dialog."}

    sent_ok2, _ = _wait_and_send_wa_preview(caption=caption, timeout=1.6, before_thumb=None)
    if not sent_ok2:
        pyautogui.press("enter")
        time.sleep(0.10)
    return {
        "ok": True,
        "sent_file": fname,
        "full_path": file_path,
        "contact": target_friend or "active_chat",
        "via": "attach_dialog_direct",
        "elapsed_sec": round(time.monotonic() - t0, 2),
    }


def _extract_wa_file_query_with_llm(incoming_text: str) -> dict | None:
    """Fast fallback query extractor when a WhatsApp file request uses natural/mixed phrasing."""
    import urllib.request

    keys = load_gemini_keys()
    if not keys:
        return None
    prompt = (
        "Does this WhatsApp message ask to send a local file/document/photo/slides? "
        f"Message: {incoming_text!r}\n"
        'Reply ONLY strict JSON: {"is_file_request": true/false, "query": "clean keywords", "file_type": "pdf/doc/ppt/excel/archive/image/video or empty"}'
    )
    body = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 64},
    }).encode("utf-8")
    for api_key in keys[:2]:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={api_key}"
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=2.2) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            txt = "".join(
                str(p.get("text") or "")
                for p in (((data.get("candidates") or [{}])[0]).get("content") or {}).get("parts") or []
            ).strip()
            m_j = re.search(r"\{.*\}", txt, re.DOTALL)
            if m_j:
                obj = json.loads(m_j.group(0))
                if obj.get("is_file_request") and str(obj.get("query") or obj.get("file_type") or "").strip():
                    return {
                        "query": str(obj.get("query") or "").strip(),
                        "file_type": str(obj.get("file_type") or "").strip().lower(),
                    }
                return None
        except Exception:
            continue
    return None


def _try_handle_wa_monitor_file_request(rule: dict, evt: dict) -> dict | None:
    """Detect incoming WhatsApp file request, locate file on disk, and send immediately without lag.
    Returns result dict if handled cleanly (sent, clarified, or error on auto_send_file); else None to allow normal text reply."""
    ttype = str(rule.get("then_type") or "").strip().lower()
    inst = str(rule.get("then_instruction") or "").strip().lower()
    if ttype not in ("auto_reply", "auto_send_file"):
        return None
    if ttype == "auto_reply":
        if rule.get("reply_text"):
            return None
        if any(p in inst for p in ("text only", "only roast", "roast only", "no file")) and "file" not in inst:
            return None

    incoming = str(evt.get("incoming") or "").strip()
    if not incoming:
        return None

    req = disk_assistant.extract_wa_file_request(incoming)
    if req is None and (
        ttype == "auto_send_file"
        or any(w in inst for w in ("file", "disk", "pdf", "doc", "ppt", "share", "send"))
    ):
        if disk_assistant._WA_SHARE_VERBS_RE.search(incoming) or disk_assistant._WA_NEED_VERBS_RE.search(incoming):
            req = _extract_wa_file_query_with_llm(incoming)
    if req is None:
        return None

    q = str(req.get("query") or "").strip()
    ft = str(req.get("file_type") or "").strip()
    if not q and not ft:
        return None

    matched, candidates = disk_assistant.find_best_file(query=q, file_type=ft)
    target_friend = str(rule.get("target") or "").strip()
    if matched is not None:
        res = _fast_send_file_in_whatsapp(
            matched["path"],
            target_friend=target_friend,
            sidebar_hit=None,
        )
        if res.get("ok"):
            return {
                "handled": True,
                "action": "sent_file",
                "file_name": matched["name"],
                "full_path": matched["path"],
                "via": res.get("via"),
                "elapsed_sec": res.get("elapsed_sec"),
            }
        return {"handled": True, "action": "error", "error": res.get("error", "Send failed.")}

    if candidates and len(candidates) > 1:
        names = ", ".join(c["name"] for c in candidates[:3])
        clarify = f"Found multiple files matching '{q}': {names} — which one should I send?"
        _focus_and_send_chat_reply(clarify, target_friend, None)
        return {"handled": True, "action": "clarified", "reply": clarify}

    if ttype == "auto_send_file":
        miss_msg = f"Checked my disk, could not find '{q or ft}'. Tell me the exact file name."
        _focus_and_send_chat_reply(miss_msg, target_friend, None)
        return {"handled": True, "action": "not_found", "reply": miss_msg}
    return None


_WA_FAST_QUERY_HINT: tuple[str, bool] | None = None


def _inspect_wa_message_bubbles(scope: str = "active") -> tuple[list[dict], int, int, int]:
    """Extract visible WhatsApp message rows with window-relative sizing, inner bubble boxes, media flags, and ownership."""
    sw, sh = pyautogui.size()
    pane_x = int(sw * 0.43)
    bubbles: list[dict] = []
    fast_hint = _WA_FAST_QUERY_HINT
    try:
        with auto.UIAutomationInitializerInThread():
            import uiautomation.uiautomation as _u

            root = _uia_root(scope)
            if not root or not root.Exists(0, 0):
                return bubbles, pane_x, sw, sh
            sr = _browser_document_root(root) or root
            raw_sr = getattr(sr, "Element", None)
            if raw_sr is None:
                return bubbles, pane_x, sw, sh

            # Derive pane geometry from the actual window/document bounds so resized or split windows work cleanly.
            win_l, win_t, win_r, win_b = 0, 0, sw, sh
            try:
                sr_rc = sr.BoundingRectangle or root.BoundingRectangle
                if sr_rc and (sr_rc.right - sr_rc.left) >= 200 and (sr_rc.bottom - sr_rc.top) >= 200:
                    win_l = max(0, int(sr_rc.left))
                    win_t = max(0, int(sr_rc.top))
                    win_r = min(sw, int(sr_rc.right))
                    win_b = min(sh, int(sr_rc.bottom))
            except Exception:
                pass
            win_w = max(200, win_r - win_l)
            win_h = max(200, win_b - win_t)
            pane_x = win_l + int(win_w * 0.43)

            uia = _u._AutomationClient.instance().IUIAutomation
            cond = uia.CreateOrConditionFromArray([
                uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.DataItemControl),
                uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.EditControl),
                uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.ButtonControl),
            ])
            cr = uia.CreateCacheRequest()
            cr.AddProperty(_u.PropertyId.NameProperty)
            cr.AddProperty(_u.PropertyId.ControlTypeProperty)
            cr.AddProperty(_u.PropertyId.BoundingRectangleProperty)
            cr.AddProperty(_u.PropertyId.IsOffscreenProperty)
            arr = raw_sr.FindAllBuildCache(4, cond, cr)

            compose_left = None
            compose_right = None
            compose_top = None
            header_left = None
            raw_data_rows = []
            for i in range(arr.Length if arr else 0):
                try:
                    el = arr.GetElement(i)
                    if el.CachedIsOffscreen:
                        continue
                    rc = el.CachedBoundingRectangle
                    if not rc or (rc.right - rc.left) <= 2 or (rc.bottom - rc.top) <= 2:
                        continue
                    ct = el.CachedControlType
                    cn = (el.CachedName or "").strip()
                    low_cn = cn.lower()
                except Exception:
                    continue
                if ct == _u.ControlType.EditControl and any(w in low_cn for w in ("type a message", "write a message")):
                    compose_left, compose_right, compose_top = int(rc.left), int(rc.right), int(rc.top)
                elif ct == _u.ControlType.ButtonControl and low_cn.startswith("contact info "):
                    header_left = int(rc.left)
                elif ct == _u.ControlType.DataItemControl:
                    raw_data_rows.append((int(rc.left), int(rc.right), int(rc.top), int(rc.bottom), el))

            if header_left is not None and header_left >= win_l + 30:
                pane_x = header_left
            elif compose_left is not None:
                pane_x = max(win_l + 20, compose_left - max(90, int(win_w * 0.09)))
            else:
                pane_x = win_l + int(win_w * 0.43)
            min_row_w = max(160, int(win_w * 0.24))
            min_row_top = win_t + int(win_h * 0.08)
            max_row_bot = (compose_top - 4) if compose_top is not None else (win_b - max(52, int(win_h * 0.06)))
            chat_rows = [
                (t_v, b_v, l_v, r_v, el_v)
                for l_v, r_v, t_v, b_v, el_v in raw_data_rows
                if l_v >= pane_x - 24 and (r_v - l_v) >= min_row_w and t_v >= min_row_top and b_v <= max_row_bot
            ]
            chat_rows.sort(key=lambda x: x[0])
            pane_w = max(160, win_r - pane_x)
            _time_only_re = re.compile(r"^(?:today|yesterday|\d{1,2}:\d{2}(?:\s*(?:am|pm))?|\d{1,2}/\d{1,2}/\d{2,4})$")
            recent_rows = chat_rows[-14:]
            iter_rows = list(reversed(recent_rows)) if fast_hint is not None else recent_rows

            for top_v, bot_v, l_v, r_v, row_el in iter_rows:
                row_ctrl = auto.Control.CreateControlFromElement(row_el)
                is_out = False
                has_media = False
                texts: list[str] = []
                labels: list[str] = []
                inner_rects: list[tuple[int, int, int, int]] = []
                q = [(row_ctrl, 0)]
                while q:
                    c, d = q.pop(0)
                    try:
                        ct_n = c.ControlTypeName
                        nm = (c.Name or "").strip()
                        low_nm = nm.lower()
                        rc_c = c.BoundingRectangle
                    except Exception:
                        continue
                    w_c = (int(rc_c.right) - int(rc_c.left)) if rc_c else 0
                    h_c = (int(rc_c.bottom) - int(rc_c.top)) if rc_c else 0
                    if rc_c and w_c >= 18 and h_c >= 14 and not (w_c >= (r_v - l_v - 18) and ct_n == "DataItemControl"):
                        if not any(x in low_nm for x in ("forward media", "react", "open message options")):
                            inner_rects.append((int(rc_c.left), int(rc_c.top), int(rc_c.right), int(rc_c.bottom)))
                    if ct_n == "ImageControl":
                        if any(k in low_nm for k in ("read", "dblcheck", "check", "delivered", "sent")):
                            is_out = True
                        if w_c >= 55 and h_c >= 55:
                            has_media = True
                    elif ct_n == "ButtonControl" and nm:
                        if any(k in low_nm for k in (" read", " delivered", " sent", " pending")):
                            is_out = True
                        if any(k in low_nm for k in ("open picture", "forward media", "download", "play video", "media")):
                            has_media = True
                        if low_nm not in ("react", "react to message", "open message options"):
                            labels.append(nm)
                    elif ct_n == "GroupControl" and nm:
                        if low_nm == "you:" or low_nm.startswith(("you ", "you\xa0")):
                            is_out = True
                        if low_nm != "you:" and not _time_only_re.match(low_nm) and low_nm not in ("react", "open message options"):
                            labels.append(nm)
                        if rc_c and (compose_right is not None and int(rc_c.right) >= compose_right - 20) and int(rc_c.left) >= pane_x + int(pane_w * 0.28):
                            is_out = True
                    elif ct_n == "TextControl" and nm:
                        if not _time_only_re.match(low_nm) and low_nm not in ("read", "delivered", "sent", "pending", "you", "you:"):
                            texts.append(nm)
                            if re.search(r"\.(?:pdf|docx?|pptx?|xlsx?|csv|zip|rar|7z|png|jpe?g|mp4|mp3)\b", low_nm):
                                has_media = True
                    if d < 8:
                        try:
                            for ch in c.GetChildren():
                                q.append((ch, d + 1))
                        except Exception:
                            pass

                # Choose tight inner bubble box (prefer inner images/groups/text over outer row width)
                media_rects = [rc for rc in inner_rects if (rc[2] - rc[0]) >= 60 and (rc[3] - rc[1]) >= 45 and rc[0] >= pane_x]
                if media_rects:
                    compact = [rc for rc in media_rects if (rc[2] - rc[0]) < (r_v - l_v - 40)]
                    pick = max(compact, key=lambda rc: (rc[2] - rc[0]) * (rc[3] - rc[1])) if compact else media_rects[0]
                    bx1, by1, bx2, by2 = pick
                elif inner_rects:
                    narrow = [rc for rc in inner_rects if (rc[2] - rc[0]) < (r_v - l_v - 40)] or inner_rects
                    bx1 = min(rc[0] for rc in narrow)
                    by1 = min(rc[1] for rc in narrow)
                    bx2 = max(rc[2] for rc in narrow)
                    by2 = max(rc[3] for rc in narrow)
                else:
                    bx1 = (r_v - min(420, int(pane_w * 0.56))) if is_out else (l_v + 28)
                    bx2 = (r_v - 28) if is_out else (l_v + min(420, int(pane_w * 0.56)))
                    by1, by2 = top_v + 4, bot_v - 4

                if not is_out and bx1 >= pane_x + int(pane_w * 0.30):
                    is_out = True
                combined = " ".join(dict.fromkeys(texts + labels)).strip()
                if combined.lower() in ("", "today", "yesterday"):
                    if not has_media:
                        continue
                bubble_item = {
                    "texts": texts,
                    "labels": labels,
                    "combined": combined,
                    "is_out": is_out,
                    "has_media": has_media,
                    "box": (bx1, max(top_v, by1), bx2, min(bot_v, by2)),
                    "row_box": (l_v, top_v, r_v, bot_v),
                    "cx": (bx1 + bx2) // 2,
                    "cy": (by1 + by2) // 2,
                }
                bubbles.append(bubble_item)
                if fast_hint is not None:
                    q_hint, for_ev_hint = fast_hint
                    if (not for_ev_hint or bubble_item["is_out"]) and _select_target_wa_bubble([bubble_item], q_hint, for_everyone=for_ev_hint) is not None:
                        bubbles.reverse()
                        return bubbles, pane_x, sw, sh
            if fast_hint is not None:
                bubbles.reverse()
    except Exception:
        pass
    return bubbles, pane_x, sw, sh


def _select_target_wa_bubble(bubbles: list[dict], message_query: str = "", for_everyone: bool = True) -> dict | None:
    """Pick the exact target message bubble (newest matching text/filename/media/last sent message)."""
    if not bubbles:
        return None
    live_bubbles = [
        b for b in bubbles
        if "you deleted this message" not in b.get("combined", "").lower()
        and "this message was deleted" not in b.get("combined", "").lower()
    ]
    if not live_bubbles:
        return None

    q_raw = " ".join(str(message_query or "").strip().lower().split())
    media_words = {"photo", "pic", "picture", "image", "img", "screenshot", "media", "video", "gif", "sticker", "file", "document", "doc", "pdf", "ppt", "zip", "audio", "voice"}
    noise_words = {
        "the", "my", "that", "this", "last", "latest", "recent", "just", "sent", "send",
        "message", "msg", "whatsapp", "for", "everyone", "me", "delete", "remove", "unsend",
    }
    toks = re.findall(r"[a-z0-9\u0c00-\u0c7f._-]+", q_raw)
    wants_media = any(t in media_words for t in toks)
    content_toks = [t for t in toks if t not in noise_words and t not in media_words and len(t) >= 2]

    # 1. Exact/token content match (newest first, preferring own outgoing when for_everyone)
    if content_toks:
        content_matches = [
            b for b in reversed(live_bubbles)
            if all(t in _fold_ascii(b.get("combined", "")) for t in content_toks)
        ]
        if content_matches:
            if for_everyone:
                own = [b for b in content_matches if b.get("is_out")]
                if own:
                    return own[0]
            return content_matches[0]

    # 2. Media/photo/file match (WhatsApp photo bubbles often omit original disk filename like 'cave')
    if wants_media:
        media_hits = [b for b in reversed(live_bubbles) if b.get("has_media")]
        if media_hits:
            if for_everyone:
                own_m = [b for b in media_hits if b.get("is_out")]
                if own_m:
                    return own_m[0]
            return media_hits[0]

    # 3. Default / "last message": newest outgoing message if for_everyone, else newest message
    if not content_toks:
        if for_everyone:
            own_all = [b for b in reversed(live_bubbles) if b.get("is_out")]
            if own_all:
                return own_all[0]
        return live_bubbles[-1]
    return None


def _click_popup_menu_delete(timeout: float = 1.05, pane_x: int = 0) -> tuple[bool, str]:
    """Wait for the message options popup menu to finish its slide animation and click Delete/Unsend."""
    dl = time.monotonic() + timeout
    t_first_seen: float | None = None
    prev_xy: tuple[int, int] | None = None
    while time.monotonic() < dl:
        try:
            with auto.UIAutomationInitializerInThread():
                root = _uia_root("active")
                if root and root.Exists(0, 0):
                    sr = _browser_document_root(root) or root
                    # Query MenuItemControl first (~15ms, never truncated by message timestamp Buttons in long chats).
                    cands = _uia_find_all_cached(sr, ("MenuItemControl",), budget=0.10, max_scan=80) or []
                    if not any(
                        "delete" in cn.lower() or "unsend" in cn.lower()
                        for cn, _, _, _ in cands
                    ):
                        cands.extend(_uia_find_all_cached(sr, ("ButtonControl", "ListItemControl"), budget=0.10, max_scan=260) or [])
                        if root is not sr:
                            cands.extend(_uia_find_all_cached(root, ("MenuItemControl", "ButtonControl", "ListItemControl"), budget=0.08, max_scan=100) or [])
                    scored_del = []
                    for cn, ct, cx, cy in cands:
                        cl = " ".join(cn.lower().split())
                        if not cl or any(bad in cl for bad in ("delete chat", "clear chat", "delete group", "delete all", "cancel delete")):
                            continue
                        if cl in ("delete for everyone", "delete for me", "unsend for everyone"):
                            return True, "confirm_already_open"
                        if ct == "ListItemControl" and pane_x and cx < pane_x:
                            continue
                        is_exact = cl in ("delete", "delete message", "unsend", "unsend message")
                        is_pref = (cl.startswith("delete") or cl.startswith("unsend")) and len(cl) <= 20
                        if not (is_exact or is_pref):
                            continue
                        type_rank = 0 if ct == "MenuItemControl" else (1 if ct == "ButtonControl" else 2)
                        scored_del.append((type_rank, 0 if is_exact else 1, cx, cy, cn))
                    if scored_del:
                        scored_del.sort(key=lambda item: (item[0], item[1]))
                        type_rk, _, best_x, best_y, best_cn = scored_del[0]
                        now_m = time.monotonic()
                        if t_first_seen is None:
                            t_first_seen = now_m
                            prev_xy = (best_x, best_y)
                        elif (now_m - t_first_seen) >= (0.11 if type_rk == 0 else 0.04) and prev_xy is not None and abs(best_x - prev_xy[0]) <= 2 and abs(best_y - prev_xy[1]) <= 2:
                            pyautogui.moveTo(best_x, best_y, duration=0.012)
                            pyautogui.click(best_x, best_y, button="left")
                            time.sleep(0.06)
                            return True, best_cn
                        else:
                            prev_xy = (best_x, best_y)
        except Exception:
            pass
        time.sleep(0.03)
    return False, ""


def _confirm_wa_delete_dialog(for_everyone: bool = True, timeout: float = 1.65) -> tuple[bool, str]:
    """Handle WhatsApp Web's Selection Bar ('Cancel delete' / 'Cancel selection' + 'Delete') and confirm the final Delete modal."""
    _sw, sh = pyautogui.size()
    dl = time.monotonic() + timeout
    clicked_selection_trash = False

    def _scan_visible_btns() -> tuple[list[tuple[str, str, int, int]], int]:
        bar_min_y = int(sh * 0.72)
        try:
            with auto.UIAutomationInitializerInThread():
                root = _uia_root("active")
                if not root or not root.Exists(0, 0):
                    return [], bar_min_y
                sr = _browser_document_root(root) or root
                try:
                    sr_rc = sr.BoundingRectangle or root.BoundingRectangle
                    if sr_rc and (sr_rc.bottom - sr_rc.top) >= 200:
                        bar_min_y = int(sr_rc.bottom) - max(90, int((sr_rc.bottom - sr_rc.top) * 0.28))
                except Exception:
                    pass
                return (_uia_find_all_cached(sr, ("ButtonControl",), budget=0.12, max_scan=320) or []), bar_min_y
        except Exception:
            return [], bar_min_y

    while time.monotonic() < dl:
        raw_btns, bar_min_y = _scan_visible_btns()
        choices: dict[str, dict] = {}
        has_cancel_modal = False
        has_cancel_sel = False
        trash_btns: list[dict] = []

        for bn, bt, bx, by in raw_btns:
            bl = " ".join(bn.lower().split())
            if not bl or "chat" in bl:
                continue
            if bl in ("cancel delete", "cancel selection"):
                has_cancel_sel = True
                continue
            if bl == "cancel":
                has_cancel_modal = True
                continue
            item = {"name": bn, "type": bt.replace("Control", ""), "cx": bx, "cy": by}
            if "delete for everyone" in bl or "unsend for everyone" in bl:
                choices["everyone"] = item
            elif "delete for me" in bl:
                choices["me"] = item
            else:
                if bl == "delete" and bt == "ButtonControl" and by >= bar_min_y:
                    trash_btns.append(item)
                if bl == "unsend" and "generic" not in choices:
                    choices["generic"] = item
                elif bl in ("delete", "remove", "confirm") and bt == "ButtonControl" and "generic" not in choices:
                    choices["generic"] = item

        # Only treat bare 'Delete' as modal confirmation when a modal 'Cancel' is ALSO visible (never Selection Bar).
        if not ("everyone" in choices or "me" in choices or (has_cancel_modal and not has_cancel_sel and "generic" in choices)):
            if has_cancel_sel and trash_btns and not clicked_selection_trash:
                tb = trash_btns[-1]
                pyautogui.moveTo(tb["cx"], tb["cy"], duration=0.012)
                pyautogui.click(tb["cx"], tb["cy"], button="left")
                clicked_selection_trash = True
                dl = max(dl, time.monotonic() + 1.0)
                time.sleep(0.06)
                continue
            time.sleep(0.03)
            continue

        chosen_key = None
        if for_everyone:
            for k in ("everyone", "me", "generic"):
                if k in choices:
                    chosen_key = k
                    break
        else:
            for k in ("me", "generic", "everyone"):
                if k in choices:
                    chosen_key = k
                    break

        if chosen_key is not None:
            btn = choices[chosen_key]
            pyautogui.moveTo(btn["cx"], btn["cy"], duration=0.012)
            pyautogui.click(btn["cx"], btn["cy"], button="left")
            # Confirm dialog closes cleanly before claiming ok=True
            dl_close = time.monotonic() + 0.45
            while time.monotonic() < dl_close:
                time.sleep(0.04)
                after, _ = _scan_visible_btns()
                still_open = any(
                    "delete for " in " ".join(an.lower().split()) or "unsend for everyone" in " ".join(an.lower().split())
                    for an, _, _, _ in after
                )
                if not still_open:
                    break
            mode_lbl = {
                "everyone": "delete_for_everyone",
                "me": "delete_for_me",
                "generic": "delete_confirmed",
            }[chosen_key]
            return True, mode_lbl
        time.sleep(0.03)

    # Clean up stuck Selection Mode if dialog never appeared
    if clicked_selection_trash:
        after_btns, _ = _scan_visible_btns()
        for bn, _, bx, by in after_btns:
            if bn.strip().lower() in ("cancel", "cancel delete", "cancel selection"):
                pyautogui.click(bx, by, button="left")
                time.sleep(0.04)
                break
    return False, ""


def _try_wa_select_messages_delete(target: dict, pane_x: int) -> tuple[bool, str]:
    """Hover-free WhatsApp fallback: Header 'Menu' -> 'Select messages' -> target row CheckBox -> Selection Bar 'Delete'."""
    row_top, row_bot = target["row_box"][1], target["row_box"][3]
    row_cy = (row_top + row_bot) // 2
    hdr_max_y = 260
    try:
        with auto.UIAutomationInitializerInThread():
            root = _uia_root("active")
            if not root or not root.Exists(0, 0):
                return False, ""
            sr = _browser_document_root(root) or root
            try:
                sr_rc = sr.BoundingRectangle or root.BoundingRectangle
                if sr_rc and (sr_rc.bottom - sr_rc.top) >= 200:
                    hdr_max_y = int(sr_rc.top) + max(130, int((sr_rc.bottom - sr_rc.top) * 0.24))
            except Exception:
                pass
            btns = _uia_find_all_cached(sr, ("ButtonControl",), budget=0.14, max_scan=260) or []
            hdr_menus = [
                b for b in btns
                if b[0].strip().lower() in ("menu", "more options")
                and b[2] >= pane_x - 20
                and b[3] <= hdr_max_y
            ]
            if not hdr_menus:
                return False, ""
            hm = max(hdr_menus, key=lambda b: b[2])
    except Exception:
        return False, ""

    pyautogui.moveTo(hm[2], hm[3], duration=0.012)
    pyautogui.click(hm[2], hm[3], button="left")

    # Wait briefly for 'Select messages' MenuItem in the top chat dropdown
    sm_hit = None
    dl_sm = time.monotonic() + 0.70
    while time.monotonic() < dl_sm and sm_hit is None:
        try:
            with auto.UIAutomationInitializerInThread():
                root = _uia_root("active")
                if root and root.Exists(0, 0):
                    sr = _browser_document_root(root) or root
                    mi = _uia_find_all_cached(sr, ("MenuItemControl", "ButtonControl"), budget=0.12, max_scan=100) or []
                    for mn, _mt, mx, my in mi:
                        if mn.strip().lower() == "select messages":
                            sm_hit = (mx, my)
                            break
        except Exception:
            pass
        if sm_hit is None:
            time.sleep(0.03)
    if sm_hit is None:
        pyautogui.press("escape")
        time.sleep(0.04)
        return False, ""

    pyautogui.moveTo(sm_hit[0], sm_hit[1], duration=0.012)
    pyautogui.click(sm_hit[0], sm_hit[1], button="left")

    # Wait for static row CheckBoxes to mount and click the target message's CheckBox directly
    cb_hit = None
    dl_cb = time.monotonic() + 0.85
    while time.monotonic() < dl_cb and cb_hit is None:
        try:
            with auto.UIAutomationInitializerInThread():
                root = _uia_root("active")
                if root and root.Exists(0, 0):
                    sr = _browser_document_root(root) or root
                    cbs = _uia_find_all_cached(sr, ("CheckBoxControl",), budget=0.14, max_scan=120, include_unnamed=True) or []
                    in_band = [
                        cb for cb in cbs
                        if cb[2] >= pane_x - 30 and (row_top - 10) <= cb[3] <= (row_bot + 10)
                    ]
                    if not in_band:
                        near_cb = [cb for cb in cbs if cb[2] >= pane_x - 30 and abs(cb[3] - row_cy) <= 45]
                        in_band = near_cb
                    if in_band:
                        cb_hit = min(in_band, key=lambda cb: abs(cb[3] - row_cy))
                        break
        except Exception:
            pass
        time.sleep(0.03)

    if cb_hit is None:
        try:
            with auto.UIAutomationInitializerInThread():
                r_ex = _uia_root("active")
                sr_ex = (_browser_document_root(r_ex) or r_ex) if (r_ex and r_ex.Exists(0, 0)) else None
                if sr_ex is not None:
                    for bn, _bt, bx, by in (_uia_find_all_cached(sr_ex, ("ButtonControl",), budget=0.10, max_scan=260) or []):
                        if bn.strip().lower() in ("cancel selection", "cancel delete"):
                            pyautogui.click(bx, by, button="left")
                            time.sleep(0.04)
                            break
        except Exception:
            pass
        return False, ""

    pyautogui.moveTo(cb_hit[2], cb_hit[3], duration=0.012)
    pyautogui.click(cb_hit[2], cb_hit[3], button="left")
    time.sleep(0.06)
    return True, "select_messages_checkbox"


def _delete_chat_message_fast(message_query: str = "", contact: str = "", for_everyone: bool = True) -> dict:
    """Directly hover & open message options (with settled chevron/menu and 2-step selection confirm), click Delete, and confirm in one tool call."""
    global _WA_FAST_QUERY_HINT
    t0 = time.monotonic()
    win_t = _active_window_title()
    is_wa_or_contact = bool(contact) or ("whatsapp" in win_t.lower())
    if is_wa_or_contact:
        ok_chat, err_chat = _ensure_whatsapp_ready_and_chat(target_friend=contact)
        if not ok_chat:
            return {"ok": False, "error": err_chat}

    win_now = _active_window_title().lower()
    in_browser = bool(_window_browser_key(win_now))
    if "whatsapp" not in win_now and not contact:
        # Generic non-WhatsApp chat window fallback: locate matching message row -> right-click -> Delete/Unsend
        q_low = " ".join(str(message_query or "").strip().lower().split())
        elems = _find_ui_elements_by_name(q_low, scope="active", allow_fuzzy=True) if q_low else []
        if not elems:
            return {"ok": False, "error": f"Message '{message_query}' not found in '{_active_window_title()}'."}
        tgt = elems[-1]
        pyautogui.moveTo(tgt["cx"], tgt["cy"], duration=0.02)
        pyautogui.click(tgt["cx"], tgt["cy"], button="right")
        ok_m, m_lbl = _click_popup_menu_delete(timeout=0.75)
        if not ok_m:
            return {"ok": False, "error": "Could not find Delete/Unsend in message context menu."}
        if m_lbl != "confirm_already_open":
            _confirm_wa_delete_dialog(for_everyone=for_everyone, timeout=0.65)
        return {"ok": True, "deleted": message_query or "message", "mode": "generic_chat", "elapsed_sec": round(time.monotonic() - t0, 2)}

    _WA_FAST_QUERY_HINT = (message_query, for_everyone)
    try:
        bubbles, pane_x, _sw, _sh = _inspect_wa_message_bubbles("active")
    finally:
        _WA_FAST_QUERY_HINT = None

    target = _select_target_wa_bubble(bubbles, message_query=message_query, for_everyone=for_everyone)
    if target is None:
        return {
            "ok": False,
            "error": f"Could not find matching visible message '{message_query or 'last message'}' in the active WhatsApp chat.",
        }

    bx1, by1, bx2, by2 = target["box"]
    hx, hy = target["cx"], target["cy"]
    # Stay away from left edge 'React' button while keeping chevron visible on top-right
    alt_hx = max(bx1 + 14, bx2 - 26)
    alt_hy = min(by2 - 12, by1 + 20)

    def _find_hover_options_btn() -> dict | None:
        # Fast direct single-pass ButtonControl scan (~35ms) avoids full-tree fallback scans on hover polls.
        near_opts: list[dict] = []
        try:
            with auto.UIAutomationInitializerInThread():
                root_o = _uia_root("active")
                if root_o and root_o.Exists(0, 0):
                    sr_o = _browser_document_root(root_o) or root_o
                    btns_o = _uia_find_all_cached(sr_o, ("ButtonControl", "MenuItemControl"), budget=0.12, max_scan=360) or []
                    for bn_o, bt_o, bx_o, by_o in btns_o:
                        bl_o = " ".join(bn_o.lower().split())
                        if bl_o in ("open message options", "message options", "more options") or "open message options" in bl_o:
                            if bx_o >= pane_x - 20 and (by1 - 36) <= by_o <= (by2 + 36):
                                near_opts.append({"name": bn_o, "type": bt_o.replace("Control", ""), "cx": bx_o, "cy": by_o})
        except Exception:
            pass
        if not near_opts:
            opts = _find_any_ui_elements(
                ("open message options", "message options", "more options"),
                scope="active",
                pref_types=("Button", "MenuItem"),
                allow_hover=False,
            )
            near_opts = [
                o for o in opts
                if o["cx"] >= pane_x - 20 and (by1 - 36) <= o["cy"] <= (by2 + 36)
            ]
        if near_opts:
            near_opts.sort(key=lambda o: abs(o["cy"] - hy))
            return near_opts[0]
        return None

    def _wait_settled_hover_options() -> dict | None:
        # Also allow re-entering the bubble cleanly on fallback if cursor was already resting inside the row.
        nudge_x = max(pane_x + 20, bx1 - 36)
        hover_pts = ((hx, hy), (nudge_x, hy), (alt_hx, alt_hy))
        for idx_h, (px_h, py_h) in enumerate(hover_pts):
            if idx_h == 1:
                pyautogui.moveTo(px_h, py_h, duration=0.01)
                time.sleep(0.03)
                continue
            pyautogui.moveTo(px_h, py_h, duration=0.015)
            dl_h = time.monotonic() + 0.34
            t_seen_h: float | None = None
            prev_xy_h: tuple[int, int] | None = None
            while time.monotonic() < dl_h:
                cand = _find_hover_options_btn()
                if cand is not None:
                    now_h = time.monotonic()
                    cur_xy_h = (cand["cx"], cand["cy"])
                    if t_seen_h is None:
                        t_seen_h = now_h
                        prev_xy_h = cur_xy_h
                    elif (now_h - t_seen_h) >= 0.08 and prev_xy_h == cur_xy_h:
                        return cand
                    else:
                        prev_xy_h = cur_xy_h
                time.sleep(0.025)
            if cand := _find_hover_options_btn():
                return cand
        return None

    # Method 1: Hover directly inside the target bubble to reveal exact 'Open message options' chevron (wait for slide settle)
    opt_btn = _wait_settled_hover_options()
    if opt_btn is None:
        # Recover if Selection Bar ('Cancel delete' / 'Cancel selection') was left open from an earlier interrupted action
        try:
            with auto.UIAutomationInitializerInThread():
                r_cd = _uia_root("active")
                if r_cd and r_cd.Exists(0, 0):
                    sr_cd = _browser_document_root(r_cd) or r_cd
                    for bn_c, _bt_c, bx_c, by_c in (_uia_find_all_cached(sr_cd, ("ButtonControl",), budget=0.10, max_scan=260) or []):
                        if bn_c.strip().lower() in ("cancel delete", "cancel selection"):
                            pyautogui.click(bx_c, by_c, button="left")
                            time.sleep(0.08)
                            opt_btn = _wait_settled_hover_options()
                            break
        except Exception:
            pass
    via_method = "open_message_options"

    ok_del = False
    del_lbl = ""
    if opt_btn is not None:
        pyautogui.moveTo(opt_btn["cx"], opt_btn["cy"], duration=0.012)
        pyautogui.click(opt_btn["cx"], opt_btn["cy"], button="left")
        ok_del, del_lbl = _click_popup_menu_delete(timeout=1.05, pane_x=pane_x)
        if not ok_del and not in_browser:
            pyautogui.moveTo(alt_hx, alt_hy, duration=0.02)
            pyautogui.click(alt_hx, alt_hy, button="right")
            via_method = "right_click_fallback"
            ok_del, del_lbl = _click_popup_menu_delete(timeout=0.75, pane_x=pane_x)
    elif not in_browser:
        # Native Desktop context menu fallback (Chrome Web opens browser Inspect menu on right-click)
        via_method = "right_click_bubble"
        pyautogui.moveTo(alt_hx, alt_hy, duration=0.02)
        pyautogui.click(alt_hx, alt_hy, button="right")
        ok_del, del_lbl = _click_popup_menu_delete(timeout=0.85, pane_x=pane_x)

    if not ok_del:
        # Hover-free / right-click-free universal fallback: Header 'Menu' -> 'Select messages' -> row CheckBox -> Delete
        if opt_btn is not None or not in_browser:
            pyautogui.press("escape")
            time.sleep(0.04)
        ok_sm, sm_lbl = _try_wa_select_messages_delete(target, pane_x)
        if ok_sm:
            ok_del = True
            del_lbl = sm_lbl
            via_method = "select_messages_fallback"

    if not ok_del:
        return {
            "ok": False,
            "error": "Could not open message options or locate 'Delete' item for that message.",
            "target_preview": target.get("combined") or ("media/photo" if target.get("has_media") else ""),
        }

    ok_conf, mode_lbl = _confirm_wa_delete_dialog(for_everyone=for_everyone, timeout=1.65)
    if not ok_conf and del_lbl != "confirm_already_open":
        return {
            "ok": False,
            "error": "Clicked Delete, but could not confirm deletion ('Delete for everyone' / 'Delete for me').",
        }

    desc = target.get("combined") or ("photo/media message" if target.get("has_media") else "message")
    return {
        "ok": True,
        "deleted": desc[:80],
        "mode": mode_lbl or "deleted",
        "via": via_method,
        "elapsed_sec": round(time.monotonic() - t0, 2),
    }


_LAST_USER_UTTERANCE = ""
_MONITOR_GENERIC_WA_CONDS = {
    "", "new message", "any message", "message", "messages", "incoming",
    "incoming message", "text", "texts", "chat", "reply", "new text",
}
_MONITOR_TITLE_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "when", "what",
    "video", "videos", "song", "songs", "movie", "movies", "page", "tab", "window",
    "app", "open", "opened", "opens", "watch", "watching", "youtube", "chrome",
    "browser", "official", "trailer", "full", "live", "stream", "scene", "clip",
}
_MONITOR_ACTION_KEYS = {
    "ctrl", "control", "alt", "shift", "win", "windows", "super", "meta",
    "enter", "return", "esc", "escape", "space", "spacebar", "tab", "backspace",
    "delete", "del", "home", "end", "pgup", "pageup", "pgdn", "pagedown",
    "up", "down", "left", "right", "playpause", "volumeup", "volumedown", "volumemute",
    "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12",
}


def _is_conditional_monitor_request(user_text: str) -> str | None:
    """Return the THEN-clause when user_text sets up a conditional trigger rule ('if I open X, open Y'), else None."""
    import re as _re_cm

    s = " ".join(str(user_text or "").strip().split())
    if not s:
        return None
    low = s.lower()
    if any(p in low for p in ("if possible", "if needed", "if necessary", "if you can", "if it is not open", "if it's not open", "if not open", "if already open", "if it's already open", "if it is already open")):
        return None
    if _re_cm.match(r"^(?:hey\s+jarvis|ok(?:ay)?\s+jarvis|jarvis|now|so|please|wait)[,\s]+when\s+(?:is|was|were|did|does|will|can|could)\b", low) or _re_cm.match(r"^when\s+(?:is|was|were|did|does|will|can|could)\b", low):
        return None
    m = _re_cm.match(
        r"^(?:(?:hey\s+jarvis|ok(?:ay)?\s+jarvis|jarvis|now|so|please|wait|listen(?:\s+to\s+me)?)[,.\s]+)*"
        r"(?:if|when|whenever|as\s+soon\s+as|once)\b(.+?)(?:,|\bthen\b|\byou\s+should\b|\bshould\b|\bjust\b)\s*(.+)$",
        low,
    )
    if not m:
        return None
    cond_part = m.group(1).strip()
    then_part = m.group(2).strip(" .,!?")
    then_part = _re_cm.sub(
        r"^(?:then|just|please|you\s+should|should|you\s+must|must|you\s+can|automatically|immediately)[,\s]+",
        "",
        then_part,
    ).strip(" .,!?")
    if not cond_part or not then_part:
        return None
    if not _re_cm.search(
        r"\b(open|opens|opened|close|closes|closed|click|clicks|clicked|play|plays|played|pause|stops?|ends?|finish(?:es|ed)?|loads?|appears?|shows?|disappears?|vanish(?:es)?|sends?|messages?|texts?|replies?|chats?|asks?|asked|requests?|requested|wants?|needs?|changes?|switch(?:es|ed)?|drops?|reaches?|hits?|pops?|happens?|sees?|visible|fights?|fighting|ready|available|complete[sd]?|done|error|popup|dialog)\b",
        cond_part,
    ):
        return None
    return then_part


def _target_matches_window(target: str, win_title: str) -> bool:
    """Return True when target scope is empty or matches win_title."""
    t_raw = str(target or "").strip()
    if not t_raw:
        return True
    t_low = _fold_ascii(t_raw)
    w_low = _fold_ascii(win_title or "")
    if not w_low:
        return False
    if t_low in w_low:
        return True
    t_canon = _canonical_app_key(t_raw)
    if t_canon and t_canon in w_low:
        return True
    toks = [tok for tok in re.findall(r"[a-z0-9]+", t_low) if len(tok) >= 3]
    return bool(toks and all(tok in w_low for tok in toks))


def _parse_monitor_conditions(condition: str, match_mode: str = "") -> tuple[list[str], str]:
    """Parse single or compound ('||', 'OR', '&&', 'AND') condition expressions into (terms, mode)."""
    import re as _re_mc

    raw = str(condition or "").strip()
    if not raw:
        return [], "any"
    mode_req = str(match_mode or "").strip().lower()
    if "&&" in raw or _re_mc.search(r"\s+and\s+", raw, flags=_re_mc.IGNORECASE):
        parts = [p.strip() for p in _re_mc.split(r"&&|\s+\band\b\s+", raw, flags=_re_mc.IGNORECASE) if p.strip()]
        return parts, ("any" if mode_req == "any" else "all")
    if "||" in raw or "|" in raw or _re_mc.search(r"\s+or\s+", raw, flags=_re_mc.IGNORECASE):
        parts = [p.strip() for p in _re_mc.split(r"\|\||\||\s+\bor\b\s+", raw, flags=_re_mc.IGNORECASE) if p.strip()]
        return parts, ("all" if mode_req == "all" else "any")
    return [raw], ("all" if mode_req == "all" else "any")


def _match_condition_expr(haystack: str, condition: str, match_mode: str = "", negate: bool = False) -> bool:
    """Evaluate compound condition expression against normalized haystack text."""
    terms, mode = _parse_monitor_conditions(condition, match_mode=match_mode)
    if not terms:
        return False
    h_low = _fold_ascii(haystack or "")
    hits = [_fold_ascii(t) in h_low for t in terms if _fold_ascii(t)]
    if not hits:
        return False
    matched_raw = all(hits) if mode == "all" else any(hits)
    return (not matched_raw) if negate else matched_raw


def _extract_title_keywords(phrase: str) -> list[str]:
    """Extract distinctive title keywords (lowercased, ASCII-folded) for resilient window/tab title matching."""
    folded = _fold_ascii(phrase or "")
    folded = re.sub(r"'s\b", "", folded)
    toks = re.findall(r"[a-z0-9]{3,}", folded)
    out: list[str] = []
    for t in toks:
        if t not in _MONITOR_TITLE_STOPWORDS and t not in out:
            out.append(t)
    return out[:6]


def _should_upgrade_ui_to_window_title(watch_type: str, condition: str, then_type: str, cur_win_title: str, user_text: str) -> bool:
    """Upgrade mistaken ui_element watches for 'if I open <video/page>' into window_title watches."""
    if watch_type != "ui_element" or then_type == "click_ui":
        return False
    cond_s = str(condition or "").strip()
    if not cond_s:
        return False
    u_low = str(user_text or "").lower()
    asked_open_page = bool(re.search(r"\b(?:if|when|whenever|as soon as|once)\s+(?:i|we|user)\s+(?:open|watch|play|visit|switch\s+to|go\s+to)\b", u_low))
    if asked_open_page:
        return True
    c_fold = _fold_ascii(cond_s)
    w_fold = _fold_ascii(cur_win_title or "")
    looks_like_video_title = len(cond_s.split()) >= 3 and (c_fold not in w_fold) and (
        any(ch in cond_s for ch in ("'", ":", "|", "-")) or "video" in u_low or "movie" in u_low or "episode" in u_low
    )
    return looks_like_video_title


def _clean_monitor_open_target(raw: str) -> str:
    """Extract a clean app name or URL from natural instructions like 'open WhatsApp'."""
    s = str(raw or "").strip().strip(".!?,;:'\"")
    if not s:
        return ""
    s = re.sub(
        r"^(?:please\s+|just\s+|immediately\s+|automatically\s+|then\s+)*"
        r"(?:open|launch|start|switch\s+to|go\s+to|bring\s+up|focus|show)\s+(?:the\s+|my\s+)?",
        "",
        s,
        flags=re.IGNORECASE,
    ).strip()
    s = re.sub(r"\s+(?:app|application|window|program|now|immediately|for\s+me|please)$", "", s, flags=re.IGNORECASE).strip()
    return s


def _clean_monitor_close_target(raw: str) -> str:
    """Extract a clean window/app title from instructions like 'close Notepad window'."""
    s = str(raw or "").strip().strip(".!?,;:'\"")
    if not s:
        return ""
    s = re.sub(r"^(?:please\s+|just\s+|immediately\s+|then\s+)*(?:close|quit|exit|shut\s+down|kill)\s+(?:the\s+|my\s+)?", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"\s+(?:window|app|application|tab|now|please)$", "", s, flags=re.IGNORECASE).strip()
    return s


def _clean_monitor_hotkey(raw: str) -> list[str]:
    """Parse hotkey tokens cleanly from either 'ctrl+w' or 'press ctrl+w to close tab'."""
    s = str(raw or "").strip().lower()
    if not s:
        return []
    s = re.sub(r"^(?:please\s+|just\s+)*(?:press|hit|use|tap|hotkey|shortcut|keys?)\s+", "", s).strip()
    s = re.sub(r"\s+(?:to|for|in|on|and)\s+.*$", "", s).strip()
    raw_toks = [t.strip().lower() for t in re.split(r"[\s,+]+", s) if t.strip()]
    out: list[str] = []
    for tok in raw_toks:
        mapped = KEY_ALIASES.get(tok, tok)
        if mapped in _MONITOR_ACTION_KEYS or (len(mapped) == 1 and mapped.isalnum()):
            out.append(mapped)
    return out


def _clean_monitor_click_target(raw: str) -> str:
    """Extract a clean UI button name from 'click Skip Ad button'."""
    s = str(raw or "").strip().strip(".!?,;:'\"")
    if not s:
        return ""
    s = re.sub(r"^(?:please\s+|just\s+)*(?:click|tap|press|hit)\s+(?:on\s+)?(?:the\s+)?", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"\s+(?:button|icon|link|tab)$", "", s, flags=re.IGNORECASE).strip()
    return s


def _extract_monitor_action_steps(then_type: str, reply_text: str, then_instruction: str, condition: str) -> tuple[list[dict], bool]:
    """Return (deterministic_steps, needs_ai_agent) for any monitor action rule."""
    tt = str(then_type or "").strip().lower()
    rep = str(reply_text or "").strip()
    inst = str(then_instruction or "").strip()
    cond = str(condition or "").strip()

    if tt in ("notify_ai", "agent_task"):
        return [], True

    if not rep and inst and re.search(r"\b(?:and\s+then|then|and)\b", inst, flags=re.IGNORECASE):
        clauses = [c.strip(" .!?") for c in re.split(r"\b(?:and\s+then|then|and)\b", inst, flags=re.IGNORECASE) if c.strip(" .!?")]
        if len(clauses) >= 2:
            parsed: list[dict] = []
            for cl in clauses:
                cl_low = cl.lower()
                if cl_low.startswith(("open ", "launch ", "start ", "switch to ")):
                    nm = _clean_monitor_open_target(cl)
                    if nm and len(nm.split()) <= 4:
                        parsed.append({"tool": "open_app", "args": {"name": nm}})
                        continue
                if cl_low.startswith(("close ", "quit ", "exit ")) and "tab" in cl_low:
                    tb = _clean_monitor_close_target(cl)
                    parsed.append({"tool": "manage_tabs", "args": {"action": "close", "target": "" if tb.lower() in ("this", "it", "active", "current") else tb}})
                    continue
                if cl_low.startswith(("close ", "quit ", "exit ")):
                    cw = _clean_monitor_close_target(cl)
                    if cw and cw.lower() not in ("it", "this"):
                        parsed.append({"tool": "close_window", "args": {"title": cw}})
                        continue
                if cl_low in ("pause", "pause video", "pause it", "pause the video", "stop video", "stop the video"):
                    parsed.append({"tool": "click_ui_element", "args": {"name": "Pause"}})
                    continue
                if cl_low in ("play", "resume", "resume video", "resume it", "play it"):
                    parsed.append({"tool": "click_ui_element", "args": {"name": "Play"}})
                    continue
                if cl_low in ("mute", "mute it", "mute video", "mute the video"):
                    parsed.append({"tool": "click_ui_element", "args": {"name": "Mute"}})
                    continue
                if cl_low in ("unmute", "unmute it", "unmute video"):
                    parsed.append({"tool": "click_ui_element", "args": {"name": "Unmute"}})
                    continue
                if cl_low.startswith(("press ", "hotkey ")):
                    hks = _clean_monitor_hotkey(cl)
                    if hks:
                        parsed.append({"tool": "press_hotkey", "args": {"keys": hks}})
                        continue
                if cl_low.startswith(("click ", "tap ")):
                    ct = _clean_monitor_click_target(cl)
                    if ct and len(ct.split()) <= 4:
                        parsed.append({"tool": "click_ui_element", "args": {"name": ct}})
                        continue
                return [], True
            if parsed:
                return parsed, False

    if tt == "open_app":
        nm = _clean_monitor_open_target(rep or inst)
        return ([{"tool": "open_app", "args": {"name": nm}}] if nm else []), not bool(nm)
    if tt == "close_window":
        cw = _clean_monitor_close_target(rep or inst or cond)
        return ([{"tool": "close_window", "args": {"title": cw}}] if cw else []), not bool(cw)
    if tt == "manage_tabs":
        src = (rep or inst).strip()
        s_low = src.lower()
        act = "close_others" if ("other" in s_low or "inactive" in s_low) else ("switch" if "switch" in s_low else "close")
        tgt = _clean_monitor_close_target(src) if act == "close" else re.sub(r"^(?:switch\s+to|close\s+(?:other|inactive)\s+tabs?)\s*", "", src, flags=re.IGNORECASE).strip()
        if tgt.lower() in ("this", "it", "active", "current", "tab", "this tab"):
            tgt = ""
        return [{"tool": "manage_tabs", "args": {"action": act, "target": tgt}}], False
    if tt == "click_ui":
        c_raw = rep or cond
        if "||" in c_raw or "|" in c_raw:
            c_raw = re.split(r"\|\||\|", c_raw)[0].strip()
        c_tgt = _clean_monitor_click_target(c_raw)
        return ([{"tool": "click_ui_element", "args": {"name": c_tgt}}] if c_tgt else []), not bool(c_tgt)
    if tt == "type_text":
        t_txt = rep or inst
        if not rep and re.match(r"^(?:tell|message|send|notify|ask|remind)\b", inst.lower()):
            return [], True
        return ([{"tool": "type_text", "args": {"text": t_txt, "press_enter": True}}] if t_txt else []), not bool(t_txt)
    if tt == "hotkey":
        hks = _clean_monitor_hotkey(rep or inst)
        return ([{"tool": "press_hotkey", "args": {"keys": hks}}] if hks else []), not bool(hks)
    return [], True


def _check_visual_condition(condition: str, target: str = "") -> tuple[bool, str]:
    """Check a visual/semantic monitor condition on the active screen via fast gemini-3.5-flash-lite multimodal API."""
    import urllib.error
    import urllib.request

    cond_s = str(condition or "").strip()
    if not cond_s:
        return False, ""
    try:
        raw_img = ImageGrab.grab()
        raw_img.thumbnail((640, 640), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        raw_img.convert("RGB").save(buf, format="JPEG", quality=55)
        b64_img = base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return False, ""

    keys = load_gemini_keys()
    raw_order = keys[1:] + keys[:1] if len(keys) > 1 else keys
    with _MONITOR_GEN_LOCK:
        lat_snap = dict(_MONITOR_KEY_LATENCY)
        bad_snap = dict(_MONITOR_BAD_UNTIL)
    reply_keys = [k for _i, k in sorted(enumerate(raw_order), key=lambda kv: (lat_snap.get(kv[1], 10.0 + kv[0]), kv[0]))]

    sys_msg = (
        "Inspect the screenshot carefully and decide strictly whether the user's monitor condition is CURRENTLY TRUE on screen. "
        'Reply ONLY JSON: {"matched": true or false, "reason": "short 3-8 word phrase"}.'
    )
    prompt = f"Active window hint: {target or 'any'}\nCondition to check: {cond_s}\nIs this condition visibly TRUE right now?"
    body = json.dumps({
        "systemInstruction": {"parts": [{"text": sys_msg}]},
        "contents": [{
            "role": "user",
            "parts": [
                {"inline_data": {"mime_type": "image/jpeg", "data": b64_img}},
                {"text": prompt},
            ],
        }],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 64, "responseMimeType": "application/json"},
    }).encode("utf-8")

    candidates = list(dict.fromkeys(["gemini-3.5-flash-lite", PLANNER_MODEL]))
    for api_key in reply_keys:
        for model_name in candidates:
            if APP_EXIT.is_set() or bad_snap.get((api_key, model_name), 0.0) > time.monotonic():
                continue
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            t0 = time.perf_counter()
            try:
                with urllib.request.urlopen(req, timeout=4.5) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                cand0 = (data.get("candidates") or [{}])[0]
                raw = "".join(str(p.get("text") or "") for p in ((cand0.get("content") or {}).get("parts") or []))
                parsed = json.loads(raw)
                with _MONITOR_GEN_LOCK:
                    _MONITOR_KEY_LATENCY[api_key] = time.perf_counter() - t0
                return bool(parsed.get("matched")), str(parsed.get("reason") or cond_s).strip()
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    with _MONITOR_GEN_LOCK:
                        for m_cd in candidates:
                            _MONITOR_BAD_UNTIL[(api_key, m_cd)] = time.monotonic() + 300.0
                    break
                if e.code == 429:
                    with _MONITOR_GEN_LOCK:
                        _MONITOR_BAD_UNTIL[(api_key, model_name)] = time.monotonic() + 90.0
                continue
            except Exception:
                with _MONITOR_GEN_LOCK:
                    _MONITOR_BAD_UNTIL[(api_key, model_name)] = time.monotonic() + 25.0
                continue
    return False, ""


class _MonitorManager:
    """Thread-safe universal conditional rule manager ('if X happens, do Y' across apps, windows, UI, text, vision, and WhatsApp)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._rules: dict[str, dict] = {}
        self._seq = 0

    def has_active(self) -> bool:
        with self._lock:
            return bool(self._rules)

    def clear_all(self) -> int:
        with self._lock:
            cnt = len(self._rules)
            self._rules.clear()
            return cnt

    def _collect_window_and_tab_titles(self, target: str = "") -> list[str]:
        titles: list[str] = []
        active_t = _active_window_title()
        if active_t:
            titles.append(active_t)
        try:
            for w in pyautogui.getAllWindows():
                wt = str(getattr(w, "title", "") or "").strip()
                if wt and wt not in titles:
                    titles.append(wt)
        except Exception:
            pass
        try:
            for bw in _all_browser_windows():
                if getattr(bw, "isMinimized", False):
                    continue
                for tb in _get_browser_tabs(bw):
                    tt = str(tb.get("title") or "").strip()
                    if tt:
                        full_t = f"{tt} - {getattr(bw, 'title', '')}"
                        if full_t not in titles:
                            titles.append(full_t)
        except Exception:
            pass
        if target:
            titles = [t for t in titles if _target_matches_window(target, t)]
        return titles

    def _check_window_title_now(
        self,
        condition: str,
        target: str = "",
        match_mode: str = "",
        negate: bool = False,
        title_keywords: list[str] | None = None,
    ) -> tuple[bool, dict]:
        titles = self._collect_window_and_tab_titles(target=target)
        matched_t = ""
        for wt in titles:
            if _match_condition_expr(wt, condition, match_mode=match_mode, negate=False):
                matched_t = wt
                break
            if title_keywords:
                w_fold = _fold_ascii(wt)
                need = 1 if len(title_keywords) == 1 else 2
                if sum(1 for kw in title_keywords if kw in w_fold) >= need:
                    matched_t = wt
                    break
        matched_raw = bool(matched_t)
        ok = (not matched_raw) if negate else matched_raw
        return ok, ({"matched_text": matched_t} if matched_t else {})

    def _capture_baseline(
        self,
        watch_type: str,
        target: str,
        condition: str,
        match_mode: str = "",
        title_keywords: list[str] | None = None,
    ) -> dict:
        wtype = watch_type.lower()
        t_norm = " ".join(str(target or "").strip().lower().split())
        if wtype == "whatsapp_chat":
            items, sw, sh = _collect_wa_pane_items(scope="active", allow_wa_window=True)
            delta = _extract_whatsapp_incoming_delta(items, sw, sh, target_norm=t_norm)
            return {
                "seen_counts": dict(delta["counts"]),
                "last_win_title": _active_window_title(),
            }
        if wtype == "window_title":
            ok_wt, _ = self._check_window_title_now(condition, target=target, match_mode=match_mode, negate=False, title_keywords=title_keywords)
            return {"was_matched": ok_wt}
        if wtype == "screen_change":
            return {
                "thumb": _screen_thumb(),
                "title": _active_window_title(),
            }
        if wtype == "screen_visual":
            return {
                "was_matched": False,
                "last_thumb": _screen_thumb(),
                "last_check_at": 0.0,
            }
        if wtype in ("screen_text", "ui_element"):
            return {
                "was_matched": self._check_match_now(wtype, condition, negate=False, target=target, match_mode=match_mode, allow_ocr=False)[0],
                "last_ocr_at": time.monotonic(),
                "last_thumb": None,
            }
        return {}

    def _check_match_now(
        self,
        watch_type: str,
        condition: str,
        negate: bool = False,
        target: str = "",
        match_mode: str = "",
        allow_ocr: bool = False,
    ) -> tuple[bool, dict]:
        terms, mode = _parse_monitor_conditions(condition, match_mode=match_mode)
        if not terms:
            return False, {}
        win_title = _active_window_title()
        if target and not _target_matches_window(target, win_title):
            return False, {}
        if watch_type == "ui_element":
            found_hits: list[dict] = []
            term_states: list[bool] = []
            for term in terms:
                hits_t = _find_ui_elements_by_name(term.lower(), scope="active", allow_fuzzy=False)
                term_states.append(bool(hits_t))
                if hits_t:
                    found_hits.extend(hits_t[:1])
            matched_raw = all(term_states) if mode == "all" else any(term_states)
            ok = (not matched_raw) if negate else matched_raw
            return ok, {"hits": found_hits[:2]} if found_hits else {}
        if watch_type == "screen_text":
            haystack_parts = [win_title]
            items, _, _ = _collect_wa_pane_items(scope="active")
            for row in items:
                s_row = str(row[0] or "").strip()
                if s_row:
                    haystack_parts.append(s_row)
            joined_hay = "\n".join(haystack_parts)
            matched_raw = _match_condition_expr(joined_hay, condition, match_mode=match_mode, negate=False)
            matched_txt = ""
            if matched_raw:
                matched_txt = next((p for p in haystack_parts if _match_condition_expr(p, condition, match_mode=match_mode, negate=False)), win_title)
            elif allow_ocr:
                ocr_lines = _ocr_extract_lines(timeout=1.2)
                if ocr_lines:
                    ocr_txt = "\n".join(ln.get("t", "") for ln in ocr_lines if ln.get("t"))
                    if _match_condition_expr(ocr_txt, condition, match_mode=match_mode, negate=False):
                        matched_raw = True
                        matched_txt = next((ln.get("t", "") for ln in ocr_lines if _match_condition_expr(ln.get("t", ""), condition, match_mode=match_mode, negate=False)), ocr_lines[0].get("t", ""))
            ok = (not matched_raw) if negate else matched_raw
            return ok, {"matched_text": matched_txt} if matched_txt else {}
        return False, {}

    def start_rule(
        self,
        *,
        watch_type: str,
        condition: str = "",
        target: str = "",
        then_type: str = "notify_ai",
        then_instruction: str = "",
        reply_text: str = "",
        once: bool | None = None,
        negate: bool = False,
        cooldown_seconds: float = 2.5,
        match_mode: str = "",
        poll_seconds: float = 2.0,
    ) -> dict:
        wtype = str(watch_type or "screen_text").strip().lower()
        if wtype not in ("whatsapp_chat", "window_title", "ui_element", "screen_text", "screen_visual", "screen_change"):
            return {"ok": False, "error": f"Unsupported watch_type '{watch_type}'. Use whatsapp_chat, window_title, ui_element, screen_text, screen_visual, or screen_change."}
        ttype = str(then_type or ("auto_reply" if wtype == "whatsapp_chat" else "notify_ai")).strip().lower()
        if ttype not in ("auto_reply", "auto_send_file", "click_ui", "type_text", "hotkey", "open_app", "close_window", "manage_tabs", "notify_ai", "agent_task"):
            ttype = "notify_ai"
        if once is None:
            once = False if wtype == "whatsapp_chat" else True

        effective_reply_text = str(reply_text or "").strip()
        if ttype == "auto_reply" and not _monitor_should_use_fixed_reply(ttype, then_instruction, effective_reply_text):
            effective_reply_text = ""

        upgraded_from = ""
        title_kws: list[str] = []
        cur_win_t = _active_window_title()
        if _should_upgrade_ui_to_window_title(wtype, condition, ttype, cur_win_t, _LAST_USER_UTTERANCE):
            upgraded_from = wtype
            wtype = "window_title"
            title_kws = _extract_title_keywords(condition)
        elif wtype == "window_title":
            title_kws = _extract_title_keywords(condition)

        baseline = self._capture_baseline(wtype, target, condition, match_mode=match_mode, title_keywords=title_kws)
        t_norm = " ".join(str(target or "").strip().lower().split())
        c_norm = " ".join(str(condition or "").strip().lower().split())
        with self._lock:
            existing_mid = None
            for ex_id, ex_r in self._rules.items():
                if ex_r["watch_type"] == wtype and " ".join(ex_r["target"].lower().split()) == t_norm:
                    if wtype == "whatsapp_chat" or (
                        ex_r["once"] == bool(once)
                        and " ".join(ex_r["condition"].lower().split()) == c_norm
                        and ex_r["negate"] == bool(negate)
                    ):
                        existing_mid = ex_id
                        break
            if existing_mid is not None:
                cur_r = self._rules[existing_mid]
                cur_r["condition"] = str(condition or cur_r["condition"]).strip()
                cur_r["then_type"] = ttype
                cur_r["then_instruction"] = str(then_instruction or "").strip()
                cur_r["reply_text"] = effective_reply_text
                cur_r["once"] = bool(once)
                cur_r["negate"] = bool(negate)
                cur_r["match_mode"] = str(match_mode or cur_r.get("match_mode") or "").strip().lower()
                cur_r["poll_seconds"] = max(1.0, float(poll_seconds or 2.0))
                cur_r["title_keywords"] = title_kws
                cur_r["cooldown"] = max(0.8, float(cooldown_seconds or 2.5))
                cur_r["last_triggered_at"] = 0.0
                return {
                    "ok": True,
                    "monitor_id": existing_mid,
                    "updated_existing": True,
                    "watch_type": wtype,
                    "target": cur_r["target"],
                    "condition": cur_r["condition"],
                    "then_type": ttype,
                    "once": cur_r["once"],
                    "dynamic_ai_reply": (ttype == "auto_reply" and not effective_reply_text),
                    "note": f"Updated active monitor #{existing_mid} ({wtype}); no duplicate monitor created.",
                }
            self._seq += 1
            mid = f"m{self._seq}"
            rule = {
                "id": mid,
                "watch_type": wtype,
                "condition": str(condition or "").strip(),
                "target": str(target or "").strip(),
                "then_type": ttype,
                "then_instruction": str(then_instruction or "").strip(),
                "reply_text": effective_reply_text,
                "once": bool(once),
                "negate": bool(negate),
                "match_mode": str(match_mode or "").strip().lower(),
                "poll_seconds": max(1.0, float(poll_seconds or 2.0)),
                "title_keywords": title_kws,
                "cooldown": max(0.8, float(cooldown_seconds or 2.5)),
                "created_at": time.monotonic(),
                "last_triggered_at": 0.0,
                "triggers_count": 0,
                "last_event": "",
                "baseline": baseline,
                "sent_replies": set(),
                "recent_sent_list": [],
            }
            self._rules[mid] = rule
            out = {
                "ok": True,
                "monitor_id": mid,
                "watch_type": wtype,
                "target": rule["target"],
                "condition": rule["condition"],
                "then_type": ttype,
                "once": rule["once"],
                "dynamic_ai_reply": (ttype == "auto_reply" and not effective_reply_text),
                "note": f"Monitor #{mid} active ({wtype}). Existing content baselined; will trigger automatically on new matches.",
            }
            if upgraded_from:
                out["upgraded_from"] = upgraded_from
            return out

    def list_rules(self) -> dict:
        with self._lock:
            rules = [
                {
                    "id": r["id"],
                    "watch_type": r["watch_type"],
                    "target": r["target"],
                    "condition": r["condition"],
                    "then_type": r["then_type"],
                    "once": r["once"],
                    "negate": r["negate"],
                    "triggers_count": r["triggers_count"],
                    "last_event": r["last_event"],
                }
                for r in self._rules.values()
            ]
        return {"ok": True, "count": len(rules), "monitors": rules}

    def stop_rule(self, monitor_id: str = "", target: str = "", condition: str = "") -> dict:
        mid = str(monitor_id or "").strip().lower()
        t_low = str(target or "").strip().lower()
        c_low = str(condition or "").strip().lower()
        removed: list[str] = []
        with self._lock:
            for k in list(self._rules.keys()):
                r = self._rules[k]
                if (
                    (mid and k.lower() == mid)
                    or (t_low and t_low in r["target"].lower())
                    or (c_low and c_low in r["condition"].lower())
                ):
                    removed.append(k)
                    self._rules.pop(k, None)
            if not mid and not t_low and not c_low and len(self._rules) == 1:
                only_k = next(iter(self._rules.keys()))
                removed.append(only_k)
                self._rules.pop(only_k, None)
        if not removed:
            return {"ok": False, "error": "No matching active monitor found.", **self.list_rules()}
        return {"ok": True, "stopped": removed, "remaining": len(self._rules)}

    def stop_all(self) -> dict:
        n = self.clear_all()
        return {"ok": True, "stopped_count": n}

    def record_sent_reply(self, mid: str, sent_text: str):
        norm = _normalize_wa_msg(sent_text)
        if not norm:
            return
        with self._lock:
            r = self._rules.get(mid)
            if r is None:
                return
            r["sent_replies"].add(norm)
            r["recent_sent_list"].append(sent_text)
            if len(r["recent_sent_list"]) > 8:
                r["recent_sent_list"] = r["recent_sent_list"][-8:]

    def update_wa_baseline(self, mid: str, counts: dict[str, int]):
        with self._lock:
            r = self._rules.get(mid)
            if r is not None:
                r["baseline"]["seen_counts"] = dict(counts or {})

    def evaluate_due_rules(self) -> list[dict]:
        """Poll all due rules quickly and return trigger events ready for execution."""
        now = time.monotonic()
        with self._lock:
            snapshot = [dict(r) for r in self._rules.values()]
        if not snapshot:
            return []

        events: list[dict] = []
        win_title = _active_window_title()
        need_wa_scan = any(r["watch_type"] == "whatsapp_chat" for r in snapshot)
        wa_scan_cache = _collect_wa_pane_items(scope="active", allow_wa_window=True) if need_wa_scan else None

        for r in snapshot:
            mid = r["id"]
            if (now - r["last_triggered_at"]) < r["cooldown"]:
                continue
            wtype = r["watch_type"]
            t_norm = " ".join(r["target"].lower().split())

            if wtype == "whatsapp_chat":
                wa_items_c, wa_sw_c, wa_sh_c = wa_scan_cache if wa_scan_cache is not None else ([], 0, 0)
                delta = None
                if wa_items_c and wa_scan_cache is not None:
                    items, sw, sh = wa_items_c, wa_sw_c, wa_sh_c
                    base_counts = r["baseline"].get("seen_counts") or {}
                    delta = _extract_whatsapp_incoming_delta(
                        items,
                        sw,
                        sh,
                        target_norm=t_norm,
                        sent_replies=r["sent_replies"],
                        seen_counts=base_counts,
                    )
                    if delta["chat_open_for_target"]:
                        if delta["new_incoming"]:
                            combined_inc = " | ".join(delta["new_incoming"][-3:])
                            cond_wa = str(r.get("condition") or "").strip()
                            cond_match_wa = (
                                cond_wa.lower() in _MONITOR_GENERIC_WA_CONDS
                                or _match_condition_expr(combined_inc, cond_wa, match_mode=r.get("match_mode", ""), negate=r.get("negate", False))
                            )
                            with self._lock:
                                cur = self._rules.get(mid)
                                if cur:
                                    cur["baseline"]["seen_counts"] = dict(delta["counts"])
                                    if cond_match_wa:
                                        cur["last_triggered_at"] = now
                                        cur["triggers_count"] += 1
                                        cur["last_event"] = combined_inc
                                        if cur["once"]:
                                            self._rules.pop(mid, None)
                            if cond_match_wa:
                                events.append({
                                    "rule": r,
                                    "event_type": "whatsapp_message",
                                    "incoming": combined_inc,
                                    "recent_context": [raw for _n, raw, _cy in delta["incoming_items"][-5:]],
                                    "recent_dialogue": delta.get("recent_dialogue") or [],
                                    "sidebar_hit": None,
                                })
                        elif delta["counts"]:
                            with self._lock:
                                cur = self._rules.get(mid)
                                if cur:
                                    cur["baseline"]["seen_counts"] = dict(delta["counts"])
                    elif delta["sidebar_unread"] is not None:
                        with self._lock:
                            cur = self._rules.get(mid)
                            if cur:
                                cur["last_triggered_at"] = now
                                cur["triggers_count"] += 1
                                cur["last_event"] = delta["sidebar_unread"]["name"]
                        events.append({
                            "rule": r,
                            "event_type": "whatsapp_unread_sidebar",
                            "incoming": delta["sidebar_unread"]["name"],
                            "recent_context": [delta["sidebar_unread"]["name"]],
                            "recent_dialogue": [],
                            "sidebar_hit": delta["sidebar_unread"],
                        })
                if delta is None or (not delta["compose_open"] and delta["sidebar_unread"] is None):
                    import re as _re_bg
                    bg_unread = 0
                    for w_chk in _matching_windows("whatsapp"):
                        wt = getattr(w_chk, "title", "") or ""
                        if "whatsapp" in wt.lower():
                            m_cnt = _re_bg.search(r"\((\d+)\)", wt)
                            if m_cnt:
                                bg_unread = max(bg_unread, int(m_cnt.group(1)))
                    for bw_chk in _all_browser_windows():
                        wt = getattr(bw_chk, "title", "") or ""
                        if "whatsapp" in wt.lower():
                            m_cnt = _re_bg.search(r"\((\d+)\)", wt)
                            if m_cnt:
                                bg_unread = max(bg_unread, int(m_cnt.group(1)))
                        try:
                            for tb_chk in _get_browser_tabs(bw_chk):
                                t_tl = str(tb_chk.get("title") or "")
                                if "whatsapp" in t_tl.lower():
                                    m_t = _re_bg.search(r"\((\d+)\)", t_tl)
                                    if m_t:
                                        bg_unread = max(bg_unread, int(m_t.group(1)))
                        except Exception:
                            pass
                    prev_bg = int(r["baseline"].get("bg_unread", 0) or 0)
                    if bg_unread > prev_bg:
                        with self._lock:
                            cur = self._rules.get(mid)
                            if cur:
                                cur["baseline"]["bg_unread"] = bg_unread
                                cur["last_triggered_at"] = now
                                cur["triggers_count"] += 1
                                cur["last_event"] = f"WhatsApp ({bg_unread}) unread in background"
                        events.append({
                            "rule": r,
                            "event_type": "whatsapp_background_unread",
                            "incoming": f"New WhatsApp notification ({bg_unread} unread)",
                            "recent_context": [],
                            "sidebar_hit": None,
                        })
                    elif bg_unread != prev_bg:
                        with self._lock:
                            cur = self._rules.get(mid)
                            if cur:
                                cur["baseline"]["bg_unread"] = bg_unread

            elif wtype == "window_title":
                ok_wt, extra_wt = self._check_window_title_now(
                    r["condition"],
                    target=r["target"],
                    match_mode=r.get("match_mode", ""),
                    negate=r["negate"],
                    title_keywords=r.get("title_keywords") or None,
                )
                was_wt = bool(r["baseline"].get("was_matched", False))
                with self._lock:
                    cur = self._rules.get(mid)
                    if cur:
                        cur["baseline"]["was_matched"] = ok_wt
                if ok_wt and not was_wt:
                    with self._lock:
                        cur = self._rules.get(mid)
                        if cur:
                            cur["last_triggered_at"] = now
                            cur["triggers_count"] += 1
                            cur["last_event"] = extra_wt.get("matched_text") or r["condition"]
                            if cur["once"]:
                                self._rules.pop(mid, None)
                    events.append({"rule": r, "event_type": wtype, **extra_wt})

            elif wtype in ("ui_element", "screen_text"):
                if r["target"] and not _target_matches_window(r["target"], win_title):
                    continue
                allow_ocr_now = False
                if wtype == "screen_text":
                    last_ocr = float(r["baseline"].get("last_ocr_at", 0.0) or 0.0)
                    if (now - last_ocr) >= float(r.get("poll_seconds", 2.0)):
                        cur_th_o = _screen_thumb()
                        prev_th_o = r["baseline"].get("last_thumb")
                        if not isinstance(prev_th_o, np.ndarray) or (isinstance(cur_th_o, np.ndarray) and _thumb_changed(prev_th_o, cur_th_o)):
                            allow_ocr_now = True
                            with self._lock:
                                cur = self._rules.get(mid)
                                if cur:
                                    cur["baseline"]["last_ocr_at"] = now
                                    cur["baseline"]["last_thumb"] = cur_th_o
                ok_m, extra_m = self._check_match_now(
                    wtype,
                    r["condition"],
                    negate=r["negate"],
                    target=r["target"],
                    match_mode=r.get("match_mode", ""),
                    allow_ocr=allow_ocr_now,
                )
                was_m = bool(r["baseline"].get("was_matched", False))
                with self._lock:
                    cur = self._rules.get(mid)
                    if cur:
                        cur["baseline"]["was_matched"] = ok_m
                if ok_m and not was_m:
                    with self._lock:
                        cur = self._rules.get(mid)
                        if cur:
                            cur["last_triggered_at"] = now
                            cur["triggers_count"] += 1
                            cur["last_event"] = extra_m.get("matched_text") or r["condition"]
                            if cur["once"]:
                                self._rules.pop(mid, None)
                    events.append({"rule": r, "event_type": wtype, **extra_m})

            elif wtype == "screen_visual":
                if r["target"] and not _target_matches_window(r["target"], win_title):
                    continue
                last_vc = float(r["baseline"].get("last_check_at", 0.0) or 0.0)
                if (now - last_vc) < float(r.get("poll_seconds", 2.0)):
                    continue
                cur_th_v = _screen_thumb()
                prev_th_v = r["baseline"].get("last_thumb")
                if last_vc > 0.0 and isinstance(prev_th_v, np.ndarray) and isinstance(cur_th_v, np.ndarray) and not _thumb_changed(prev_th_v, cur_th_v):
                    continue
                with self._lock:
                    cur = self._rules.get(mid)
                    if cur:
                        cur["baseline"]["last_check_at"] = now
                        cur["baseline"]["last_thumb"] = cur_th_v
                matched_v, reason_v = _check_visual_condition(r["condition"], target=r["target"])
                ok_v = (not matched_v) if r["negate"] else matched_v
                was_v = bool(r["baseline"].get("was_matched", False))
                with self._lock:
                    cur = self._rules.get(mid)
                    if cur:
                        cur["baseline"]["was_matched"] = ok_v
                if ok_v and not was_v:
                    with self._lock:
                        cur = self._rules.get(mid)
                        if cur:
                            cur["last_triggered_at"] = now
                            cur["triggers_count"] += 1
                            cur["last_event"] = reason_v or r["condition"]
                            if cur["once"]:
                                self._rules.pop(mid, None)
                    events.append({"rule": r, "event_type": wtype, "matched_text": reason_v or r["condition"]})

            elif wtype == "screen_change":
                if r["target"] and not _target_matches_window(r["target"], win_title):
                    continue
                prev_th = r["baseline"].get("thumb")
                prev_ti = r["baseline"].get("title", "")
                cur_th = _screen_thumb()
                changed = (win_title != prev_ti) or (
                    isinstance(prev_th, np.ndarray) and isinstance(cur_th, np.ndarray) and _thumb_changed(prev_th, cur_th)
                )
                if changed:
                    with self._lock:
                        cur = self._rules.get(mid)
                        if cur:
                            cur["baseline"]["thumb"] = cur_th
                            cur["baseline"]["title"] = win_title
                            cur["last_triggered_at"] = now
                            cur["triggers_count"] += 1
                            cur["last_event"] = win_title
                            if cur["once"]:
                                self._rules.pop(mid, None)
                    events.append({"rule": r, "event_type": "screen_change", "active_window": win_title})

        return events

    def prepare_reply_for_event(self, evt: dict) -> str:
        """Prepare reply string (verbatim only when explicitly requested without dynamic instructions; otherwise live contextual AI)."""
        r = evt["rule"]
        if r.get("reply_text") and _monitor_should_use_fixed_reply(
            r.get("then_type", ""), r.get("then_instruction", ""), r.get("reply_text", "")
        ):
            return r["reply_text"]
        incoming = str(evt.get("incoming") or "")
        return _generate_monitor_reply(
            friend_name=r.get("target") or "Friend",
            incoming_text=incoming,
            recent_context=evt.get("recent_context") or [incoming],
            instruction=r.get("then_instruction") or "Reply concisely and naturally.",
            avoid_replies=r.get("recent_sent_list") or (),
            recent_dialogue=evt.get("recent_dialogue") or (),
        )


_MONITOR_MANAGER = _MonitorManager()


def _run_manage_monitors(args: dict) -> tuple[dict, str | None]:
    """Execute manage_monitors tool commands cleanly."""
    act = str(args.get("action") or "list").strip().lower()
    if act == "list":
        return _MONITOR_MANAGER.list_rules(), None
    if act == "stop_all":
        res = _MONITOR_MANAGER.stop_all()
        _report_status(f"Stopped {res['stopped_count']} active monitor(s).")
        return res, None
    if act == "stop":
        res = _MONITOR_MANAGER.stop_rule(
            monitor_id=str(args.get("monitor_id") or ""),
            target=str(args.get("target") or ""),
            condition=str(args.get("condition") or ""),
        )
        if res.get("ok"):
            _report_status(f"Stopped monitor {', '.join(res.get('stopped', []))}.")
        return res, None
    if act == "start":
        res = _MONITOR_MANAGER.start_rule(
            watch_type=str(args.get("watch_type") or "screen_text"),
            condition=str(args.get("condition") or ""),
            target=str(args.get("target") or ""),
            then_type=str(args.get("then_type") or ""),
            then_instruction=str(args.get("then_instruction") or ""),
            reply_text=str(args.get("reply_text") or ""),
            once=args.get("once"),
            negate=bool(args.get("negate")),
            cooldown_seconds=float(args.get("cooldown_seconds") or 2.5),
            match_mode=str(args.get("match_mode") or ""),
            poll_seconds=float(args.get("poll_seconds") or 2.0),
        )
        if res.get("ok"):
            lbl = res.get("condition") or res.get("target") or res.get("watch_type")
            _report_status(f"Monitoring '{lbl}' -> {res.get('then_type')} (#{res['monitor_id']}).")
        return res, None
    return {"ok": False, "error": f"Unknown monitor action '{act}'. Use start, list, stop, or stop_all."}, None

_FILE_DIALOG_SKIP_TARGETS = frozenset({
    "open", "cancel", "close", "save", "yes", "no", "ok", "help",
    "downloads", "documents", "desktop", "pictures", "music", "videos",
    "home", "quick access", "this pc", "onedrive", "network", "libraries",
    "file name", "file name:", "all files", "custom files", "new folder",
    "back", "forward", "up", "search", "refresh", "organize", "select folder",
    "gallery", "recent", "view", "details", "list", "icons",
})
_STD_USER_FOLDER_NAMES = ("Downloads", "Documents", "Desktop", "Pictures", "Videos", "Music")


def _is_file_open_dialog(hwnd: int, win_title: str = "") -> bool:
    """Return True when the active window is a standard Windows #32770 File Open/Attach dialog."""
    if not hwnd:
        return False
    try:
        cls_d, _exe = _window_class_and_exe(hwnd)
    except Exception:
        cls_d = ""
    if cls_d != "#32770":
        return False
    wt = " ".join(str(win_title or _active_window_title()).strip().lower().split())
    return (
        wt in ("open", "select file", "choose file", "choose files", "open file", "insert picture", "insert image", "attach file")
        or wt.endswith((" open", " select file", " choose file", " attach file"))
    )


def _resolve_folder_alias(addr_text: str) -> str:
    """Resolve UIA 'Address: ...' text or standard Windows folder alias to an existing filesystem path."""
    s = str(addr_text or "").strip()
    if s.lower().startswith("address:"):
        s = s[8:].strip()
    if not s:
        return ""
    if os.path.isdir(s):
        return os.path.normpath(s)
    home = os.path.expanduser("~")
    for fn in _STD_USER_FOLDER_NAMES:
        if s.lower() == fn.lower():
            for cand in (os.path.join(home, fn), os.path.join(home, "OneDrive", fn)):
                if os.path.isdir(cand):
                    return os.path.normpath(cand)
    return ""


def _read_dialog_address_dir(dlg_hwnd: int) -> str:
    """Read the current folder displayed in a #32770 File Open dialog's Address bar (best-effort)."""
    try:
        with auto.UIAutomationInitializerInThread():
            ctrl = auto.ControlFromHandle(dlg_hwnd)
            if not ctrl or not ctrl.Exists(0, 0):
                return ""
            bars = _uia_find_all_cached(ctrl, ("ToolBarControl", "EditControl", "ComboBoxControl"), budget=0.10, max_scan=40) or []
            for cname, _ct, _cx, _cy in bars:
                if cname and cname.lower().startswith("address:"):
                    resolved = _resolve_folder_alias(cname)
                    if resolved:
                        return resolved
    except Exception:
        pass
    return ""


def _get_open_explorer_dirs() -> list[str]:
    """Return filesystem folder paths of currently open File Explorer windows via Shell.Application COM (best-effort)."""
    from urllib.parse import unquote, urlparse

    dirs: list[str] = []
    try:
        import comtypes.client as _cc

        sh_app = _cc.CreateObject("Shell.Application")
        wins = sh_app.Windows()
        for i in range(int(wins.Count)):
            try:
                loc = str(wins.Item(i).LocationURL or "")
                if loc.lower().startswith("file:///"):
                    path_raw = unquote(urlparse(loc).path)
                    if len(path_raw) >= 3 and path_raw[0] == "/" and path_raw[2] == ":":
                        path_raw = path_raw[1:]
                    path_norm = os.path.normpath(path_raw)
                    if os.path.isdir(path_norm):
                        dirs.append(path_norm)
            except Exception:
                continue
    except Exception:
        pass
    return dirs


def _candidate_file_dialog_dirs(dlg_hwnd: int = 0) -> list[str]:
    """Build ordered, deduplicated list of real directories to search for a requested file."""
    ordered: list[str] = []
    seen: set[str] = set()

    def _add(d: str) -> None:
        if not d:
            return
        norm = os.path.normpath(d)
        key = norm.lower()
        if key not in seen and os.path.isdir(norm):
            seen.add(key)
            ordered.append(norm)

    if dlg_hwnd:
        _add(_read_dialog_address_dir(dlg_hwnd))
    for d_ex in _get_open_explorer_dirs():
        _add(d_ex)
    home = os.path.expanduser("~")
    for fn in _STD_USER_FOLDER_NAMES:
        _add(os.path.join(home, fn))
        _add(os.path.join(home, "OneDrive", fn))
    return ordered


def _find_matching_disk_file(query: str, dirs: list[str]) -> tuple[str | None, list[dict]]:
    """Find a real file on disk matching query across candidate dirs (never invents paths).
    Returns (selected_full_path, ambiguous_matches)."""
    q_raw = re.sub(r"\.\.\.*$", "", str(query or "").strip().strip('"').strip("'")).strip()
    q_low = " ".join(q_raw.lower().split())
    if not q_low or len(q_low) < 2 or q_low in _FILE_DIALOG_SKIP_TARGETS:
        return None, []
    q_toks = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", _fold_ascii(q_low)) if len(t) >= 2]
    q_compact = _fold_ascii(re.sub(r"[^a-z0-9\u0c00-\u0c7f]+", "", q_low))
    if not q_toks and len(q_compact) < 2:
        return None, []

    scored: list[tuple[tuple[int, int, float], str, str]] = []
    for d_rank, folder in enumerate(dirs):
        try:
            with os.scandir(folder) as it:
                for ent in it:
                    try:
                        if not ent.is_file():
                            continue
                        nm = ent.name
                        nm_low = nm.lower()
                        if nm_low == "desktop.ini" or nm.startswith("~$"):
                            continue
                        stem_low = os.path.splitext(nm_low)[0]
                        if nm_low == q_low:
                            tier = 0
                        elif stem_low == q_low:
                            tier = 1
                        elif q_low in nm_low:
                            tier = 2
                        else:
                            nm_fold = _fold_ascii(nm_low)
                            nm_compact = re.sub(r"[^a-z0-9\u0c00-\u0c7f]+", "", nm_fold)
                            if q_toks and all(t in nm_fold for t in q_toks):
                                tier = 3
                            elif len(q_compact) >= 4 and q_compact in nm_compact:
                                tier = 3
                            else:
                                continue
                        mtime = float(ent.stat().st_mtime)
                        scored.append(((tier, d_rank, -mtime), ent.path, nm))
                    except Exception:
                        continue
        except Exception:
            continue

    if not scored:
        return None, []
    scored.sort(key=lambda x: x[0])
    best_tier = scored[0][0][0]
    top_group = [item for item in scored if item[0][0] == best_tier]
    if best_tier in (0, 1) or len(top_group) == 1:
        return top_group[0][1], []
    distinct_names = {item[2].lower() for item in top_group}
    if len(distinct_names) == 1:
        return top_group[0][1], []
    # Return top ambiguous matches so we never send the wrong file silently.
    matches = [
        {"name": nm, "folder": os.path.dirname(fp), "path": fp}
        for _k, fp, nm in top_group[:6]
    ]
    return None, matches


def _find_file_dialog_controls(dlg_hwnd: int) -> tuple[int, int]:
    """Locate the native Win32 'File name:' Edit HWND (ID 1148) and 'Open' Button HWND (ID 1) inside a #32770 dialog."""
    from ctypes import wintypes

    u32 = ctypes.windll.user32
    edit_hwnd = 0
    open_btn_hwnd = 0
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd_c, _lp):
        nonlocal edit_hwnd, open_btn_hwnd
        try:
            cls_buf = ctypes.create_unicode_buffer(128)
            u32.GetClassNameW(hwnd_c, cls_buf, 128)
            cls_nm = cls_buf.value
            ctrl_id = int(u32.GetDlgCtrlID(hwnd_c))
            if cls_nm == "Edit":
                par = u32.GetParent(hwnd_c)
                par_id = int(u32.GetDlgCtrlID(par)) if par else 0
                gpar = u32.GetParent(par) if par else 0
                gpar_id = int(u32.GetDlgCtrlID(gpar)) if gpar else 0
                if 1148 in (ctrl_id, par_id, gpar_id):
                    edit_hwnd = int(hwnd_c)
                elif not edit_hwnd and ctrl_id == 1152:
                    edit_hwnd = int(hwnd_c)
            elif cls_nm == "Button" and ctrl_id == 1:
                open_btn_hwnd = int(hwnd_c)
        except Exception:
            pass
        return True

    u32.EnumChildWindows(dlg_hwnd, WNDENUMPROC(_cb), 0)
    return edit_hwnd, open_btn_hwnd


def _submit_file_in_open_dialog(dlg_hwnd: int, file_path: str) -> tuple[bool, str]:
    """Set exact full path into #32770 'File name:' Edit box via WM_SETTEXT and press 'Open' (BM_CLICK)."""
    u32 = ctypes.windll.user32
    edit_hwnd, open_btn_hwnd = _find_file_dialog_controls(dlg_hwnd)
    if not edit_hwnd:
        return False, "Could not locate 'File name:' box in Open dialog."
    WM_SETTEXT = 0x000C
    BM_CLICK = 0x00F5
    u32.SendMessageW(edit_hwnd, WM_SETTEXT, 0, ctypes.c_wchar_p(file_path))
    time.sleep(0.03)
    if open_btn_hwnd:
        u32.PostMessageW(open_btn_hwnd, BM_CLICK, 0, 0)
    else:
        u32.PostMessageW(edit_hwnd, 0x0100, 0x0D, 0)  # WM_KEYDOWN VK_RETURN
        u32.PostMessageW(edit_hwnd, 0x0101, 0x0D, 0)  # WM_KEYUP VK_RETURN

    def _closed() -> bool:
        return not (u32.IsWindow(dlg_hwnd) and u32.IsWindowVisible(dlg_hwnd))

    dl = time.monotonic() + 1.4
    retried_enter = False
    while time.monotonic() < dl:
        if _closed():
            return True, ""
        if not retried_enter and (dl - time.monotonic()) < 0.9:
            retried_enter = True
            try:
                u32.SetFocus(edit_hwnd)
                pyautogui.press("enter")
            except Exception:
                pass
        time.sleep(0.04)
    if _closed():
        return True, ""
    return False, "Open dialog did not close after submitting file path (check allowed file type filter or filename)."


def _try_submit_file_open_dialog(dlg_hwnd: int, target: str) -> tuple[dict, str | None] | None:
    """Fast native file-picker resolver for #32770 File Open dialogs; returns None if target should use normal UIA click."""
    t_low = " ".join(str(target or "").strip().lower().split())
    if not t_low or t_low in _FILE_DIALOG_SKIP_TARGETS or t_low.startswith("up to "):
        return None
    dirs = _candidate_file_dialog_dirs(dlg_hwnd)
    chosen, amb = _find_matching_disk_file(target, dirs)
    if amb:
        return {
            "ok": False,
            "error": f"Multiple files match '{target}'; specify the exact filename.",
            "matches": amb,
        }, capture_screen_jpeg_b64(grid=True)
    if not chosen:
        return None
    before_thumb = _screen_thumb()
    ok_sub, err_sub = _submit_file_in_open_dialog(dlg_hwnd, chosen)
    if not ok_sub:
        return {
            "ok": False,
            "selected_file": os.path.basename(chosen),
            "full_path": chosen,
            "error": err_sub,
        }, capture_screen_jpeg_b64(grid=True)
    fname = os.path.basename(chosen)
    return _verify_after_action(
        {
            "ok": True,
            "clicked": fname,
            "selected_file": fname,
            "full_path": chosen,
            "via": "file_dialog_direct",
            "file_attached_preview": True,
            "note": (
                f"Selected '{fname}' and closed the Open dialog into attachment preview (NOT sent yet). "
                "Click 'Send' (or press Enter) ONCE now."
            ),
        },
        delay=0.14,
        before_thumb=before_thumb,
    )


def run_tool(name: str, args: dict) -> tuple[dict, str | None]:
    """Execute a desktop tool safely. Returns (response_dict, optional_jpeg_b64)."""
    global _LAST_SEARCH_CLICK_TS, _LAST_CLICKED_UI_TARGET, _LAST_SEARCH_TYPED, _LAST_SEARCH_TYPED_TS, _PREFERRED_BROWSER, _LAST_MEDIA_INTENT, _LAST_MEDIA_TOGGLE_TS, _LAST_MEDIA_TOGGLE_INTENT, _LAST_PAUSE_ACTION_TS, _LAST_PLAY_ACTION_TS
    if name == "click_ui_element" and args.get("tag_id") is not None and not str(args.get("name") or "").strip():
        name = "click_tag"
    if name not in ("list_open_windows", "list_ui_elements", "see_screen", "click_tag"):
        _invalidate_som_tags()
    if name == "quit_jarvis":
        APP_EXIT.set()
        return {"ok": True, "terminating": True}, None
    if name == "execute_goal":
        goal = str(args.get("goal") or "").strip()
        if not goal:
            return {"ok": False, "error": "Goal description is required."}, None
        return execute_goal_loop(goal, max_steps=int(args.get("max_steps") or 8))
    if name == "manage_tabs":
        return _run_manage_tabs(args)
    if name == "manage_monitors":
        return _run_manage_monitors(args)
    if name == "find_disk_files":
        q_f = str(args.get("query") or "")
        ft_f = str(args.get("file_type") or "")
        tf_f = str(args.get("time_filter") or "")
        fld_f = str(args.get("folder") or "")
        lim_f = int(args.get("limit") or 8)
        if args.get("open_first"):
            best, all_hits = disk_assistant.find_best_file(
                query=q_f, file_type=ft_f, time_filter=tf_f, folder=fld_f
            )
            if best is not None:
                op_r = disk_assistant.open_file_on_disk(best["path"])
                op_r["matches_count"] = len(all_hits)
                op_r["file"] = best
                return op_r, None
            if all_hits:
                return {
                    "ok": False,
                    "ambiguous": True,
                    "matches": all_hits,
                    "note": "Multiple distinct files matched; ask the user which one to open.",
                }, None
            return {"ok": False, "matches": [], "error": f"No matching local files found for '{q_f or ft_f}'."}, None
        hits = disk_assistant.search_files(
            query=q_f, file_type=ft_f, time_filter=tf_f, folder=fld_f, limit=lim_f
        )
        return {"ok": True, "count": len(hits), "matches": hits}, None
    if name == "organize_downloads":
        res_org = disk_assistant.organize_downloads(
            action=str(args.get("action") or "preview"),
            confirm=bool(args.get("confirm", False)),
            categories=list(args.get("categories") or []) or None,
        )
        return res_org, None
    if name == "send_file_whatsapp":
        fq = str(args.get("file_query") or "").strip()
        contact = str(args.get("contact") or "").strip()
        caption = str(args.get("caption") or "").strip()
        ft_w = str(args.get("file_type") or "").strip()
        tf_w = str(args.get("time_filter") or "").strip()
        fld_w = str(args.get("folder") or "").strip()
        best, all_hits = disk_assistant.find_best_file(
            query=fq, file_type=ft_w, time_filter=tf_w, folder=fld_w
        )
        if best is None:
            if all_hits:
                return {
                    "ok": False,
                    "ambiguous": True,
                    "matches": all_hits,
                    "error": f"Multiple files matched '{fq}'; ask user which one to send on WhatsApp.",
                }, None
            return {"ok": False, "error": f"File '{fq or ft_w}' not found in user folders."}, None
        res_send = _fast_send_file_in_whatsapp(best["path"], target_friend=contact, caption=caption)
        return res_send, capture_screen_jpeg_b64(grid=True) if res_send.get("ok") else None
    if name == "delete_chat_message":
        res_del = _delete_chat_message_fast(
            message_query=str(args.get("message_query") or "").strip(),
            contact=str(args.get("contact") or "").strip(),
            for_everyone=bool(args.get("for_everyone", True)),
        )
        return res_del, capture_screen_jpeg_b64(grid=True) if not res_del.get("ok") else None
    if name == "system_control":
        return system_controls.run_system_control(args), None
    if name == "list_ui_elements":
        scope = "taskbar" if str(args.get("scope") or "active").lower() == "taskbar" else "active"
        query = str(args.get("query") or "").strip()
        items = _collect_ui_elements(scope=scope, max_depth=14, max_items=40 if query else 250, query=query)
        if scope == "active" and "search" in query.lower():
            for se in _find_search_edit(scope="active"):
                if not any(abs(se["cx"] - it["cx"]) <= 35 and abs(se["cy"] - it["cy"]) <= 20 for it in items):
                    items.insert(0, se)
        via = "uia"
        q_low_arg = query.strip().lower()
        skip_query_ocr = q_low_arg in ("search", "close", "pause", "play", "resume", "fullscreen", "full screen", "audio", "mute", "unmute", "volume")
        if query and not items and scope == "active" and not skip_query_ocr:
            ocr_items = _find_ocr_matches(query)[:40]
            if ocr_items:
                items = ocr_items
                via = "ocr"
        res = {
            "ok": True,
            "scope": scope,
            "query": query,
            "active_window": _active_window_title(),
            "count": len(items),
            "elements": _format_ui_items(items),
        }
        if via == "ocr":
            res["via"] = "ocr"
        return res, None

    if name == "click_ui_element":
        target = str(args.get("name") or "").strip().lower()
        scope = "taskbar" if str(args.get("scope") or "active").lower() == "taskbar" else "active"
        if not target:
            return {"ok": False, "error": "Element name is required."}, None

        win_title_before = _active_window_title()
        win_low = win_title_before.lower()
        if scope == "active" and not args.get("near") and target not in _FILE_DIALOG_SKIP_TARGETS:
            _dlg_hwnd = _active_window_hwnd()
            if _is_file_open_dialog(_dlg_hwnd, win_title_before):
                _fd_out = _try_submit_file_open_dialog(_dlg_hwnd, str(args.get("name") or ""))
                if _fd_out is not None:
                    return _fd_out
        is_wa = scope == "active" and "whatsapp" in win_low
        if is_wa and target in ("attach", "attach file", "add attachment"):
            already_menu = _find_any_ui_elements(("photos & videos", "photos & video"), scope="active", pref_types=("Button", "MenuItem", "ListItem", "Text"))
            if already_menu:
                return {
                    "ok": True,
                    "already_open": True,
                    "clicked": "Attach",
                    "note": "'Attach' popup is ALREADY open — click 'Document' or 'Photos & videos' next instead of clicking 'Attach' again (which closes it).",
                }, capture_screen_jpeg_b64(grid=True)
        is_split_chat = scope == "active" and any(k in win_low for k in _SPLIT_CHAT_APP_HINTS)
        allow_fuzzy_find = not (is_split_chat and target not in _BROWSER_CHROME_NAMES and "search" not in target)
        is_spotify = scope == "active" and _is_spotify_window(win_title_before, scope=scope)
        candidates: list[dict] = []
        if is_spotify and target.startswith(("play ", "play\xa0", "pause ", "pause\xa0")) and "shuffle" not in target:
            sp_exact = _lookup_spotify_exact_button(target, win_title_before, scope=scope)
            if sp_exact is not None:
                candidates = [sp_exact]
        allow_siv = (
            scope == "active"
            and not is_spotify
            and target not in _BROWSER_CHROME_NAMES
            and target not in _NON_ITEM_CHROME_TARGETS
            and not target.startswith(("play", "pause", "stop", "resume", "close", "mute", "unmute", "volume", "fullscreen", "full screen", "exit full", "search", "attach", "back", "forward"))
        )
        _quick_tab_aliases = {
            "updates": ("updates", "status"),
            "status": ("status", "updates"),
            "communities": ("communities", "community"),
        }.get(target)
        if not candidates and _quick_tab_aliases and scope == "active":
            candidates = _find_any_ui_elements(_quick_tab_aliases, scope=scope, pref_types=("Button", "TabItem", "ListItem"))
        if not candidates:
            try:
                candidates = _find_ui_elements_by_name(
                    target, scope=scope, allow_fuzzy=allow_fuzzy_find, allow_scroll_into_view=allow_siv
                )
            except TypeError:
                try:
                    candidates = _find_ui_elements_by_name(target, scope=scope, allow_fuzzy=allow_fuzzy_find)
                except TypeError:
                    candidates = _find_ui_elements_by_name(target, scope=scope)
        if not candidates and scope == "active" and target in ("click to add subtitle", "subtitle"):
            candidates = _find_any_ui_elements(("click to add text", "text placeholder"), scope=scope)
        if not candidates and is_spotify and target.startswith(("play ", "play\xa0")) and "shuffle" not in target:
            sp_song_q = target.split(None, 1)[1].strip() if len(target.split(None, 1)) > 1 else ""
            if sp_song_q:
                song_hits = _find_ui_elements_by_name(sp_song_q, scope=scope)
                if song_hits:
                    _, sh_sp_f = pyautogui.size()
                    in_main = [h for h in song_hits if h["cy"] < int(sh_sp_f * 0.80)]
                    candidates = in_main or song_hits
                    target_for_sp = sp_song_q
                else:
                    target_for_sp = ""
            else:
                target_for_sp = ""
        else:
            target_for_sp = ""
        if candidates and "shuffle" not in target and (target.startswith(("play ", "play\xa0", "resume ")) or is_spotify):
            non_shuffle = [c for c in candidates if "shuffle" not in c["name"].lower()]
            if non_shuffle or is_spotify:
                candidates = non_shuffle
        cleared_search_fallback = False

        def _is_non_compose_search_edit(c: dict, sw_v: int, sh_v: int) -> bool:
            if c["type"] not in ("Edit", "ComboBox"):
                return False
            low_c = c["name"].lower()
            if _is_browser_address_bar_name(low_c) or any(w in low_c for w in _COMPOSE_INPUT_EXCLUDE_WORDS) or low_c == "message":
                return False
            if is_split_chat and not (0 < c["cx"] < sw_v * 0.48 and 0 < c["cy"] < sh_v * 0.45):
                return False
            return True

        if scope == "active" and (target in _SEARCH_BOX_EXPLICIT_TARGETS or target in ("search", "search box", "search bar") or is_split_chat):
            sw_s, sh_s = pyautogui.size()
            search_aliases = {
                "status": ("updates",),
                "updates": ("status",),
                "communities": ("community",),
                "search or start a new chat": ("search input textbox", "search name or number"),
                "search name or number": ("search input textbox", "search or start a new chat"),
                "search name, number or @username": ("search or start a new chat", "search input textbox", "search name or number"),
                "search messages": ("search", "search conversations", "search people"),
                "search": (
                    ("what do you want to play?", "what do you want to play", "search input textbox")
                    if is_spotify
                    else ("search or start a new chat", "search input textbox", "search name or number", "search messages", "movies, shows and more")
                ),
            }.get(target, ())
            if target in _SEARCH_BOX_EXPLICIT_TARGETS or target in ("search", "search box", "search bar"):
                matching_edits = [c for c in candidates if _is_non_compose_search_edit(c, sw_s, sh_s)]
                if not matching_edits and search_aliases:
                    alias_hits = _find_any_ui_elements(search_aliases, scope=scope, pref_types=("Edit", "ComboBox"))
                    matching_edits = [c for c in alias_hits if _is_non_compose_search_edit(c, sw_s, sh_s)]
                if matching_edits:
                    matching_edits.sort(
                        key=lambda h: (
                            0 if h["name"].lower() == target else (1 if target in h["name"].lower() else 2),
                            0 if (is_split_chat and h["cx"] < sw_s * 0.38 and h["cy"] >= sh_s * 0.11) else (1 if is_split_chat else 0),
                            h["cy"],
                            h["cx"],
                        )
                    )
                    candidates = matching_edits[:1]
                else:
                    # On search pages (e.g. Hotstar Search), prefer an already-open Edit search box over clicking a sidebar Search tab/button again.
                    page_edits = _find_search_edit(scope=scope, split_sidebar=is_wa or is_split_chat)
                    if not page_edits and is_spotify and search_aliases:
                        # Cold-launched Spotify Web Player may take ~200-350ms after window focus to hydrate its search ComboBox.
                        dl_sp_s = time.monotonic() + 0.45
                        while time.monotonic() < dl_sp_s and not _abort_wait(0.08):
                            page_edits = _find_any_ui_elements(search_aliases, scope=scope, pref_types=("ComboBox", "Edit")) or _find_search_edit(scope=scope)
                            if page_edits:
                                break
                    if page_edits:
                        candidates = page_edits
            elif not candidates:
                candidates = _find_any_ui_elements(search_aliases, scope=scope, pref_types=("Edit", "ComboBox", "TabItem", "Button"))
                if not candidates and is_split_chat and target == "search":
                    candidates = _find_search_edit(scope=scope, split_sidebar=True)

        if not candidates and scope == "active" and target in _CLEAR_SEARCH_TARGETS:
            candidates = _find_search_edit(scope=scope, split_sidebar=is_wa or is_split_chat)
            cleared_search_fallback = bool(candidates)

        is_chrome_or_action = (
            target in _NON_ITEM_CHROME_TARGETS
            or any(k in target for k in _SEARCH_INPUT_HINTS)
            or any(w in target for w in _COMPOSE_INPUT_EXCLUDE_WORDS)
            or target == "message"
            or target.startswith("message...")
        )
        if candidates and scope == "active" and not is_chrome_or_action:
            sw_f, sh_f = pyautogui.size()

            def _is_search_echo(c: dict) -> bool:
                low_c = c["name"].lower()
                if c["type"] in ("Edit", "ComboBox"):
                    if any(k in low_c for k in _SEARCH_INPUT_HINTS) or is_split_chat:
                        return True
                    if _LAST_SEARCH_TYPED and (_LAST_SEARCH_TYPED in low_c or low_c in _LAST_SEARCH_TYPED):
                        return True
                if (
                    _LAST_SEARCH_TYPED
                    and c["cy"] < int(sh_f * 0.21)
                    and (_LAST_SEARCH_TYPED in target or target in _LAST_SEARCH_TYPED)
                    and (_LAST_SEARCH_TYPED in low_c or low_c in _LAST_SEARCH_TYPED)
                ):
                    return True
                return False

            non_echo = [c for c in candidates if not _is_search_echo(c)]
            if is_split_chat:
                if non_echo and not target.startswith(("http", "www.")) and "." not in target:
                    non_url_chat = [
                        c for c in non_echo
                        if not (
                            c["type"] == "Hyperlink"
                            and any(u_p in c["name"].lower() for u_p in ("http://", "https://", "www.", "github.com/", ".com/", ".in/", ".org/", ".io/"))
                        )
                        and "see more chat history" not in c["name"].lower()
                    ]
                    if non_url_chat:
                        non_echo = non_url_chat
                if non_echo:
                    sidebar_hits = [
                        c for c in non_echo
                        if 0 < c["cx"] < int(sw_f * 0.48) and c["cy"] >= int(sh_f * 0.20)
                    ]
                    if sidebar_hits:
                        candidates = sidebar_hits
                    else:
                        candidates = [
                            c for c in non_echo
                            if not (0 < c["cx"] < int(sw_f * 0.48) and c["cy"] < int(sh_f * 0.20))
                        ]
                    # Deduplicate nested nodes inside the same sidebar chat row and pick primary DataItem/ListItem/Button per row.
                    if len(candidates) > 1 and args.get("index") is None:
                        _row_type_rank = {"DataItem": 0, "ListItem": 0, "Button": 1, "TableItem": 2}
                        by_y = sorted(candidates, key=lambda c: (c["cy"], c["cx"]))
                        clusters_sc: list[list[dict]] = []
                        for c_item in by_y:
                            placed = False
                            for grp in clusters_sc:
                                if abs(c_item["cy"] - grp[0]["cy"]) <= 38 and abs(c_item["cx"] - grp[0]["cx"]) <= 180:
                                    grp.append(c_item)
                                    placed = True
                                    break
                            if not placed:
                                clusters_sc.append([c_item])
                        candidates = [
                            min(grp, key=lambda c: (_row_type_rank.get(c["type"], 3), c["cy"], c["cx"]))
                            for grp in clusters_sc
                        ]
                else:
                    candidates = []
            elif len(non_echo) != len(candidates):
                candidates = non_echo
        bare_play_targets = {"play", "play song", "play track", "play music", "play top result"}
        recent_sp_query = (
            _LAST_SEARCH_TYPED
            if (is_spotify and target in bare_play_targets and _LAST_SEARCH_TYPED and (time.monotonic() - _LAST_SEARCH_TYPED_TS) < 25.0)
            else ""
        )
        play_query_target = recent_sp_query or target_for_sp or target
        _, sh_sp = pyautogui.size()
        has_explicit_non_play_btn = any(
            c["type"] == "Button"
            and c["cy"] < int(sh_sp * 0.80)
            and not c["name"].lower().startswith((
                "play ", "play\xa0", "more options", "save ", "add ", "follow",
                "share", "copy", "enable shuffle", "disable shuffle", "shuffle",
                "enable repeat", "disable repeat", "repeat",
            ))
            for c in candidates
        )
        if (
            is_spotify
            and str(args.get("button", "left")).lower() == "left"
            and not args.get("double")
            and (
                bool(recent_sp_query)
                or bool(target_for_sp)
                or (
                    not is_chrome_or_action
                    and not target.startswith(("play ", "pause", "stop", "open ", "view ", "show ", "like", "save", "add ", "follow", "share", "copy", "more options"))
                    and not has_explicit_non_play_btn
                )
            )
        ):
            # Reuse Play buttons already present in candidates before triggering an extra full-DOM UIA scan.
            valid_play = (
                [
                    h for h in candidates
                    if h["name"].lower().startswith(("play ", "play\xa0"))
                    and _spotify_tokens_match(play_query_target, h["name"])
                ]
                if not recent_sp_query
                else []
            )
            if not valid_play:
                play_hits = _find_ui_elements_by_name(f"play {play_query_target}", scope=scope)
                valid_play = [
                    h for h in play_hits
                    if h["name"].lower().startswith(("play ", "play\xa0"))
                    and _spotify_tokens_match(play_query_target, h["name"])
                ]
            main_play = [h for h in valid_play if h["cy"] < int(sh_sp * 0.80)]
            if main_play:
                valid_play = main_play

            def _sp_play_sort_key(h: dict) -> tuple[int, int, int, int, int, str]:
                tier_h, miss_h, flen_h = _spotify_match_tier(play_query_target, h["name"])
                return (tier_h, miss_h, int(h["cy"]) // 48, int(h["cx"]) // 140, flen_h, h["name"].lower())

            play_btns = sorted([h for h in valid_play if h["type"] == "Button"], key=_sp_play_sort_key)
            play_rows = sorted([h for h in valid_play if h["type"] in ("DataItem", "ListItem", "TableItem")], key=_sp_play_sort_key)
            if not play_btns and not play_rows and candidates and not recent_sp_query:
                try:
                    sw_c, sh_c = pyautogui.size()
                    card_cand = next(
                        (c for c in candidates if 0.16 * sw_c < c["cx"] < 0.90 * sw_c and 0.14 * sh_c < c["cy"] < 0.80 * sh_c),
                        None,
                    )
                    if card_cand is not None:
                        pyautogui.moveTo(card_cand["cx"], card_cand["cy"], duration=0.03)
                        time.sleep(0.14)
                        with auto.UIAutomationInitializerInThread():
                            r_sp = _uia_root(scope)
                            if r_sp and r_sp.Exists(0, 0):
                                d_sp = _browser_document_root(r_sp) or r_sp
                                h_btns = _uia_find_all_cached(d_sp, ("ButtonControl",), allow_offscreen_in_view=True) or []
                                near_btns = [
                                    {"name": cn, "type": "Button", "cx": bx, "cy": by, "_hover_only": True}
                                    for cn, _, bx, by in h_btns
                                    if (cn.lower() == "play" or cn.lower().startswith(("play ", "play\xa0")))
                                    and by < int(sh_c * 0.80)
                                    and abs(bx - card_cand["cx"]) <= 450
                                    and abs(by - card_cand["cy"]) <= 150
                                ]
                                if near_btns:
                                    play_btns = sorted(near_btns, key=_sp_play_sort_key)
                except Exception:
                    pass
            if play_btns:
                if args.get("index") is not None:
                    try:
                        idx_p = int(float(args["index"]))
                    except (TypeError, ValueError):
                        idx_p = 1
                    candidates = [play_btns[idx_p - 1] if 1 <= idx_p <= len(play_btns) else play_btns[0]]
                else:
                    candidates = play_btns
            elif play_rows:
                if args.get("index") is not None:
                    try:
                        idx_r = int(float(args["index"]))
                    except (TypeError, ValueError):
                        idx_r = 1
                    candidates = [play_rows[idx_r - 1] if 1 <= idx_r <= len(play_rows) else play_rows[0]]
                else:
                    candidates = play_rows[:1]
        is_close_req = (
            target in _CLOSE_OVERLAY_TARGETS
            or (target.startswith("close ") and not target.startswith("close window") and "tab" not in target)
            or target.startswith("dismiss ")
        )
        exited_fs_for_close = False
        if is_close_req and scope == "active" and _is_browser_fullscreen(scope=scope):
            pyautogui.press("escape")
            time.sleep(0.24)
            exited_fs_for_close = True
            if _is_browser_fullscreen(scope=scope):
                for efs in ("exit full screen", "exit fullscreen"):
                    efs_hits = _find_ui_elements_by_name(efs, scope=scope)
                    if efs_hits:
                        pyautogui.moveTo(efs_hits[0]["cx"], efs_hits[0]["cy"], duration=0.03)
                        if efs_hits[0].get("_hover_only"):
                            time.sleep(0.12)
                        pyautogui.click(efs_hits[0]["cx"], efs_hits[0]["cy"], button="left")
                        time.sleep(0.24)
                        break
            candidates = _find_ui_elements_by_name(target, scope=scope)
        if candidates and target.startswith(("play ", "play\xa0", "resume ")) and "shuffle" not in target:
            non_shuffle = [c for c in candidates if "shuffle" not in c["name"].lower()]
            if non_shuffle or "spotify" in _active_window_title().lower():
                candidates = non_shuffle
        via_back_fallback = False
        is_back_req = target in ("back", "go back", "previous page", "←", "‹")
        if not candidates and is_close_req:
            close_aliases = tuple(q for q in ("close", "close this view", "dismiss", "exit player", "✕", "×") if q != target)
            candidates = _find_any_ui_elements(close_aliases, scope=scope)
            if not candidates and scope == "active":
                v_area = _find_video_click_target(scope=scope)
                if v_area:
                    pyautogui.moveTo(v_area[0]["cx"], v_area[0]["cy"], duration=0.04)
                    time.sleep(0.24)
                    candidates = _find_any_ui_elements(("close", "close this view", "dismiss", "exit player", "✕", "×"), scope=scope)
            if not candidates and scope == "active":
                _, sh_b = pyautogui.size()
                back_hits = _find_any_ui_elements(("back", "go back", "back to", "previous page", "←", "‹"), scope=scope)
                if back_hits:
                    top_hits = [c for c in back_hits if c["cy"] < int(sh_b * 0.45)]
                    candidates = top_hits or back_hits
                    via_back_fallback = True
        if not candidates and scope == "active" and is_back_req and any(v in win_low for v in _VIDEO_SITE_HINTS):
            v_area = _find_video_click_target(scope=scope)
            if v_area:
                pyautogui.moveTo(v_area[0]["cx"], v_area[0]["cy"], duration=0.04)
                time.sleep(0.24)
                candidates = _find_any_ui_elements(("back", "go back", "back to", "←", "‹"), scope=scope)
        has_slider_arg = args.get("adjust") is not None or args.get("percent") is not None
        adj_low = str(args.get("adjust") or "").strip().lower()
        is_audio_req = any(w in target for w in _AUDIO_CONTROL_WORDS) or has_slider_arg
        want_mute = (
            adj_low in ("min", "mute", "0") and args.get("percent") is None
        ) or ("mute" in target and "unmute" not in target and "muted" not in target)
        want_unmute = ("unmute" in target or target in _MUTED_SPEAKER_ALIASES) and not want_mute
        if candidates and want_mute:
            non_unmute = [c for c in candidates if "unmute" not in c["name"].lower() and "muted" not in c["name"].lower()]
            candidates = non_unmute
            if not candidates and target in ("mute", "mute audio", "mute video") and scope == "active":
                muted_chk = _find_muted_speaker_button(scope=scope, allow_hover=False)
                if muted_chk is not None:
                    return {
                        "ok": True,
                        "already_muted": True,
                        "note": "Player is already muted (Unmute button visible); skipped toggling so sound stays muted.",
                    }, capture_screen_jpeg_b64(grid=True)
        elif candidates and want_unmute:
            unmute_only = [
                c for c in candidates
                if any(u_k in c["name"].lower() for u_k in ("unmute", "muted", "sound off"))
            ]
            candidates = unmute_only
            if not candidates and scope == "active":
                active_m = _find_active_mute_button(scope=scope, allow_hover=False)
                if active_m is not None:
                    return {
                        "ok": True,
                        "already_unmuted": True,
                        "note": "Player is already unmuted (Mute button visible); skipped toggling so it does not mute.",
                    }, capture_screen_jpeg_b64(grid=True)
        want_up = (
            adj_low in ("up", "max", "raise", "increase", "higher", "full")
            or (args.get("percent") is not None and float(args.get("percent")) > 0)
        )
        want_slider = (has_slider_arg or "volume" in target or "slider" in target) and not want_mute
        if scope == "active" and adj_low in ("min", "mute", "0") and args.get("percent") is None and is_audio_req:
            mute_btn = _find_active_mute_button(scope=scope)
            if mute_btn is not None:
                candidates = [mute_btn]
        if not candidates and scope == "active" and is_audio_req:
            candidates = _find_related_audio_candidates(target, want_slider=want_slider, want_up=want_up, scope=scope, want_mute=want_mute)
        via_ocr = False
        via_video = False
        is_fullscreen_req = target in _FULLSCREEN_TARGETS
        is_exit_fs_req = target in ("exit full screen", "exit fullscreen")
        cur_fs_before = _is_active_window_fullscreen(scope=scope, force_fresh=True) if (is_fullscreen_req and scope == "active") else False
        if cur_fs_before and _LAST_FS_INTENT == "exit" and target in ("fullscreen", "full screen", "toggle fullscreen", "toggle full screen"):
            is_exit_fs_req = True
            if candidates:
                exit_only_auto = [c for c in candidates if "exit" in c["name"].lower()]
                candidates = exit_only_auto
        is_enter_fs_req = is_fullscreen_req and not is_exit_fs_req and target not in ("toggle fullscreen", "toggle full screen")
        if is_fullscreen_req and scope == "active":
            if is_enter_fs_req and cur_fs_before:
                return {
                    "ok": True,
                    "already_fullscreen": True,
                    "fullscreen_verified": True,
                    "fullscreen_active": True,
                    "active_window": _active_window_title(),
                    "note": "Video is already in fullscreen mode; did NOT click Fullscreen again so it stays fullscreen.",
                }, capture_screen_jpeg_b64(grid=True)
            if is_exit_fs_req and not cur_fs_before:
                return {
                    "ok": True,
                    "already_exited_fullscreen": True,
                    "fullscreen_verified": False,
                    "fullscreen_exited": True,
                    "active_window": _active_window_title(),
                    "note": "Video is already out of fullscreen mode; did NOT click Exit full screen.",
                }, capture_screen_jpeg_b64(grid=True)
        if candidates and is_fullscreen_req:
            if is_enter_fs_req:
                non_exit = [c for c in candidates if "exit" not in c["name"].lower()]
                if non_exit:
                    candidates = non_exit
            elif is_exit_fs_req:
                exit_only = [c for c in candidates if "exit" in c["name"].lower()]
                if exit_only:
                    candidates = exit_only
        if not candidates and scope == "active" and is_fullscreen_req:
            if is_exit_fs_req:
                fs_order = ("exit full screen", "exit fullscreen", "full screen", "fullscreen")
            elif is_enter_fs_req:
                fs_order = ("full screen", "fullscreen", "enter full screen", "enter fullscreen", "full screen keyboard", "toggle fullscreen")
            else:
                fs_order = ("full screen", "fullscreen", "enter full screen", "enter fullscreen", "exit full screen", "toggle fullscreen")
            fs_aliases = tuple(a for a in fs_order if a != target)
            candidates = _find_any_ui_elements(fs_aliases, scope=scope, pref_types=("Button", "MenuItem", "ToggleButton"))
            if not candidates:
                v_area = _find_video_click_target(scope=scope)
                if v_area:
                    pyautogui.moveTo(v_area[0]["cx"], v_area[0]["cy"], duration=0.04)
                    time.sleep(0.14)
                    candidates = _find_any_ui_elements(fs_order, scope=scope, pref_types=("Button", "MenuItem", "ToggleButton"))
            if candidates and is_enter_fs_req:
                non_exit = [c for c in candidates if "exit" not in c["name"].lower()]
                if non_exit:
                    candidates = non_exit
        is_pause_req = target in _VIDEO_PAUSE_TARGETS
        is_play_req = target in _VIDEO_PLAY_TARGETS
        if candidates and is_play_req:
            import re as _re_pl
            _bad_play = ("unable to", "cannot ", "failed to", "error")
            candidates = [
                c for c in candidates
                if _re_pl.search(r"\b(?:play|resume|unpause)\b", c["name"].lower())
                and not any(bp in c["name"].lower() for bp in _bad_play)
                and (c["type"] in ("Button", "MenuItem", "ToggleButton", "Hyperlink") or not is_spotify)
            ]
            if target in ("play", "play video", "play reel", "resume", "unpause"):
                ctrl_only = [c for c in candidates if c["type"] in ("Button", "MenuItem", "ToggleButton", "Hyperlink")]
                candidates = ctrl_only
        elif candidates and target in ("like", "love"):
            import re as _re_lk
            candidates = [
                c for c in candidates
                if _re_lk.search(rf"\b{_re_lk.escape(target)}\b", c["name"].lower())
            ]
        if not candidates and scope == "active" and (is_pause_req or is_play_req):
            short_alias = "pause" if is_pause_req else "play"
            if target != short_alias:
                alias_hits = _find_ui_elements_by_name(short_alias, scope=scope)
                btn_hits = [c for c in alias_hits if c["type"] in ("Button", "MenuItem")]
                candidates = btn_hits or alias_hits
        if not candidates and scope == "active" and (is_pause_req or is_play_req):
            win_low = _active_window_title().lower()
            if is_pause_req:
                p_btn, r_btn = _inspect_player_play_pause(scope=scope, allow_hover=any(v in win_low for v in _VIDEO_SITE_HINTS))
                if p_btn is not None:
                    candidates = [p_btn]
                elif r_btn is not None:
                    return {
                        "ok": True,
                        "already_paused": True,
                        "note": "Video is already paused (Play button is visible); skipped clicking the video so it won't resume.",
                    }, capture_screen_jpeg_b64(grid=True)
            elif is_play_req and not is_spotify:
                p_btn, r_btn = _inspect_player_play_pause(scope=scope, allow_hover=any(v in win_low for v in _VIDEO_SITE_HINTS))
                if r_btn is not None:
                    candidates = [r_btn]
                elif p_btn is not None:
                    return {
                        "ok": True,
                        "already_playing": True,
                        "note": "Video is already playing (Pause button is visible); skipped toggling so it stays playing.",
                    }, capture_screen_jpeg_b64(grid=True)
            if not candidates and (
                target not in ("pause", "play", "resume")
                or any(v in win_low for v in _VIDEO_SITE_HINTS)
                or _is_browser_fullscreen(scope=scope)
            ):
                if is_pause_req and _LAST_MEDIA_INTENT == "pause" and (time.monotonic() - _LAST_PAUSE_ACTION_TS) < 6.0:
                    return {
                        "ok": True,
                        "already_paused": True,
                        "note": "Video was already paused moments ago; skipped toggling the video frame so playback does not resume.",
                    }, capture_screen_jpeg_b64(grid=True)
                if is_play_req and _LAST_MEDIA_INTENT == "play" and (time.monotonic() - _LAST_PLAY_ACTION_TS) < 6.0:
                    return {
                        "ok": True,
                        "already_playing": True,
                        "note": "Video was already resumed moments ago; skipped toggling the video frame again.",
                    }, capture_screen_jpeg_b64(grid=True)
                v_hits = _find_video_click_target(scope=scope)
                if v_hits:
                    candidates = v_hits
                    via_video = True
        if not candidates and scope == "active" and is_wa and target in ("attach", "attach file", "add attachment"):
            time.sleep(0.16)
            candidates = _find_any_ui_elements(("attach", "attach file", "add attachment"), scope=scope, pref_types=("Button", "MenuItem"))
        if not candidates and scope == "active" and is_wa and target in ("send 1 selected", "send file", "send document"):
            cand_send = [
                c for c in _find_ui_elements_by_name("send", scope=scope)
                if c["type"] == "Button" and c["name"].strip().lower() == "send"
            ]
            if cand_send:
                candidates = [max(cand_send, key=lambda c: (c["cy"], c["cx"]))]
        skip_ocr_target = (
            is_pause_req
            or is_play_req
            or (is_spotify and target.startswith(("play ", "play\xa0", "pause ", "pause\xa0")))
            or is_close_req
            or is_fullscreen_req
            or is_audio_req
            or target in _BROWSER_CHROME_NAMES
            or target in (
                "search", "search box", "search bar", "attach", "attach file", "new chat",
                "x", "✕", "×", "✖", "dislike", "like", "like this", "like this video", "subscribe",
                "captions", "subtitles", "autoplay", "next video", "previous video", "audio & subtitles",
            )
        )
        if not candidates and scope == "active" and not skip_ocr_target:
            ocr_hits = _find_ocr_matches(target)
            if ocr_hits and not is_chrome_or_action:
                sw_o, sh_o = pyautogui.size()
                if is_split_chat:
                    ocr_hits = [h for h in ocr_hits if h["cy"] >= int(sh_o * 0.21)]
                    left_ocr = [h for h in ocr_hits if h["cx"] < int(sw_o * 0.48)]
                    if left_ocr:
                        ocr_hits = left_ocr
                elif _LAST_SEARCH_TYPED and (_LAST_SEARCH_TYPED in target or target in _LAST_SEARCH_TYPED):
                    below_hdr = [h for h in ocr_hits if h["cy"] >= int(sh_o * 0.20)]
                    if below_hdr:
                        ocr_hits = below_hdr
            if ocr_hits:
                candidates = ocr_hits
                via_ocr = True

        if not candidates:
            sw, _ = pyautogui.size()
            som_img = capture_screen_jpeg_b64(grid=True, som=True)
            som_tags = get_som_tags_summary()
            avail = []
            if scope == "active":
                with _SOM_LOCK:
                    avail = [dict(v) for v in _SOM_STATE["tags"].values()]
            if not avail:
                avail = _collect_ui_elements(scope=scope, max_depth=14, max_items=60)
            action_types = {"Button", "TabItem", "Edit", "ComboBox", "MenuItem", "Slider", "CheckBox", "RadioButton"}
            avail.sort(key=lambda e: (0 if e["type"] in action_types else 1, 0 if e["cx"] >= sw * 0.18 else 1))
            err_payload = {
                "ok": False,
                "active_window": _active_window_title(),
                "error": f"UI element '{target}' not found in {scope}. Use a matching name, click_tag(tag_id) from numbered screenshot badges, or (x, y) from available_elements.",
                "available_elements": _format_ui_items(avail, limit=40),
            }
            if som_tags:
                err_payload["tags"] = som_tags
            if "search" in target and scope == "active":
                hdr_icons = [
                    t for t in (som_tags or [])
                    if t["xy"][1] < 280
                    and t["type"] in ("Hyperlink", "Button", "Image")
                    and ("icon)" in t["name"].lower() or "search" in t["name"].lower())
                ]
                if not hdr_icons:
                    hdr_icons = [
                        t for t in (som_tags or [])
                        if t["xy"][1] < 280 and t["xy"][0] >= 550 and t["type"] in ("Hyperlink", "Button")
                    ]
                if hdr_icons:
                    err_payload["header_icon_tags"] = hdr_icons[:6]
                    top_hdr = sorted(hdr_icons, key=lambda t: (-t["xy"][0], t["xy"][1]))[0]
                    err_payload["error"] = (
                        f"UI element 'search' has no text label — top-bar icon candidates found: "
                        f"tag #{top_hdr['tag']} ({top_hdr['name']} at {top_hdr['xy']}). "
                        f"Call click_tag({{'tag_id': {top_hdr['tag']}}}) directly instead of open_app, see_screen, or list_ui_elements."
                    )
                err_payload["hint"] = (
                    "Click the magnifying-glass icon from `header_icon_tags` via click_tag(tag_id) — "
                    "NEVER click the browser's Address and search bar or guess a URL."
                )
            elif is_fullscreen_req and scope == "active":
                err_payload["hint"] = (
                    "No labeled Fullscreen button was exposed (player controls are hovered). "
                    "Click the bottom-right fullscreen [ ] icon via click_tag(tag_id) from the screenshot badges, or double-click the video frame via click_screen(x, y, double=True)."
                )
            elif is_wa and target not in _BROWSER_CHROME_NAMES and "search" not in target:
                err_payload["hint"] = (
                    f"'{target}' is not currently visible in the WhatsApp sidebar (do NOT click 'Chats' or a random badge tag_id). "
                    "Click 'Search or start a new chat' and type the exact name, or report it wasn't found."
                )
            elif is_close_req and scope == "active":
                err_payload["hint"] = (
                    "No labeled 'Close' or 'Back' button was exposed — pick the top-right corner '✕' / '(Button icon)' OR top-left '←' back arrow badge "
                    "(prefer pos 'top-left' / 'top-right' with xy[1] < 400; NEVER click 'bottom-*' player controls like subtitles or settings) "
                    "from tags and call click_tag(tag_id). Do NOT repeat Escape or claim it closed."
                )
            elif is_audio_req and scope == "active":
                err_payload["hint"] = (
                    "No labeled audio/speaker/volume control matched — look at the numbered SoM screenshot badges "
                    "(check 'bottom-*' or player corner speaker/sound/volume icon tags) and call click_tag(tag_id) directly."
                )
            return err_payload, som_img

        import re as _re_in
        norm_in = _re_in.sub(r"\.\.\.+$", "", target).strip()
        is_input_target = (
            any(k in target for k in _SEARCH_INPUT_HINTS)
            or any(
                k in target
                for k in (
                    "password",
                    "email",
                    "phone",
                    "mobile",
                    "username",
                    "otp",
                    "one time",
                    "type a",
                    "comment",
                    "caption",
                    "whats on your mind",
                )
            )
            or norm_in in ("message", "reply")
            or target.startswith("message...")
        )
        if len(candidates) > 1 and (has_slider_arg or "volume" in target or "slider" in target):
            slider_hits = [c for c in candidates if c["type"] == "Slider"]
            if slider_hits:
                candidates = slider_hits
        if len(candidates) > 1 and not is_input_target:
            non_edits = [c for c in candidates if c["type"] not in ("Edit", "ComboBox")]
            if non_edits:
                candidates = non_edits
        if len(candidates) > 1 and is_input_target:
            edits = [c for c in candidates if c["type"] in ("Edit", "ComboBox")]
            if edits:
                candidates = edits
        if len(candidates) > 1:
            first = candidates[0]
            same_card = all(abs(c["cx"] - first["cx"]) <= 160 and abs(c["cy"] - first["cy"]) <= 160 for c in candidates[1:])
            if same_card:
                if args.get("double"):
                    pref = [c for c in candidates if c["type"] in ("DataItem", "ListItem", "TableItem", "Button")]
                    candidates = [pref[0] if pref else first]
                elif target in ("open", "save", "cancel"):
                    btns = [c for c in candidates if c["type"] in ("Button", "SplitButton") and c["name"].lower() == target] or [
                        c for c in candidates if c["type"] in ("Button", "SplitButton")
                    ]
                    candidates = [max(btns, key=lambda c: (1 if c["type"] == "Button" else 0, c["cy"], c["cx"]))] if btns else [first]
                elif any(w in target for w in ("play", "start", "resume")):
                    play_btns = [c for c in candidates if c["type"] == "Button"]
                    if play_btns:
                        candidates = [play_btns[0]]
                    else:
                        pref = [c for c in candidates if c["type"] in ("DataItem", "ListItem", "TableItem")]
                        candidates = [pref[0] if pref else first]
                elif is_split_chat:
                    pref = [c for c in candidates if c["type"] in ("DataItem", "ListItem", "Button", "TableItem")]
                    candidates = [pref[0] if pref else first]
                else:
                    links = [c for c in candidates if c["type"] == "Hyperlink"]
                    candidates = [links[0] if links else first]
            elif args.get("double"):
                rows = [c for c in candidates if c["type"] in ("DataItem", "ListItem", "TableItem")]
                if rows:
                    candidates = rows[:1]
            elif target in ("open", "save", "cancel"):
                btns = [c for c in candidates if c["type"] in ("Button", "SplitButton") and c["name"].lower() == target] or [
                    c for c in candidates if c["type"] in ("Button", "SplitButton")
                ]
                if btns:
                    candidates = [max(btns, key=lambda c: (1 if c["type"] == "Button" else 0, c["cy"], c["cx"]))]
            elif target == "cart":
                import re as _re_cart
                cart_links = [c for c in candidates if _re_cart.match(r"^(?:\d+\s+)?cart$|^(?:view|go to)\s+cart$", c["name"].strip().lower())]
                if len(cart_links) == 1:
                    candidates = cart_links
                elif len(cart_links) > 1:
                    candidates = [min(cart_links, key=lambda c: (c["cy"], -c["cx"]))]
            elif target in (
                "play", "pause", "stop", "next", "previous", "close", "send", "attach",
                "back", "go back", "come back", "previous page", "forward", "go forward",
                "reload", "refresh", "home", "mute", "unmute", "calls", "chats",
                "status", "updates", "communities",
            ) or target in (
                _VIDEO_PAUSE_TARGETS | _VIDEO_PLAY_TARGETS | _FULLSCREEN_TARGETS
                | set(_MUTED_SPEAKER_ALIASES)
                | {"mute audio", "mute video", "unmute audio", "unmute video", "toggle audio"}
            ):
                norm_btn = _BROWSER_CHROME_ALIAS_MAP.get(target, target)
                action_hits = [c for c in candidates if c["type"] in ("Button", "TabItem", "MenuItem", "Hyperlink")]
                if action_hits:
                    candidates = action_hits
                    btn_only_hits = [c for c in candidates if c["type"] in ("Button", "TabItem", "MenuItem")]
                    if btn_only_hits:
                        candidates = btn_only_hits
                    exact_btns = [c for c in candidates if c["type"] == "Button" and c["name"].lower() == norm_btn] or [
                        c for c in candidates if c["name"].lower() == norm_btn
                    ]
                    if len(exact_btns) == 1:
                        candidates = exact_btns
                    elif target in _BROWSER_NAV_TARGETS and len(candidates) > 1:
                        nav_picked = min(
                            candidates,
                            key=lambda c: (0 if c["type"] == "Button" else 1, 0 if (c["cx"] < 320 and c["cy"] < 260) else 1, c["cy"], c["cx"]),
                        )
                        candidates = [nav_picked]
                    elif args.get("index") is None and len(candidates) > 1 and (
                        is_pause_req
                        or (is_play_req and not (is_spotify and _LAST_SEARCH_TYPED))
                        or want_mute
                        or want_unmute
                        or is_fullscreen_req
                    ):
                        # Stacked/feed video players (e.g. Shorts/Reels) expose an active player button + offscreen/next card button; auto-pick primary visible control.
                        sw_vp, sh_vp = pyautogui.size()
                        in_vp = [c for c in candidates if 8 <= c["cx"] <= sw_vp - 8 and 24 <= c["cy"] <= sh_vp - 8]
                        vp_pool = in_vp or candidates
                        candidates = [
                            min(
                                vp_pool,
                                key=lambda c: (
                                    0 if not c.get("_hover_only") else 1,
                                    0 if c["type"] == "Button" else 1,
                                    0 if c["name"].lower().split("(")[0].strip() in (norm_btn, target) else 1,
                                    c["cy"],
                                    c["cx"],
                                ),
                            )
                        ]
            else:
                import re as _re
                starts = [
                    c for c in candidates
                    if _re.sub(r"^\d+\s+unread\s+messages?\s+", "", c["name"].lower()).startswith(target)
                ]
                if len(starts) == 1:
                    candidates = starts
                elif len(starts) > 1:
                    exact_starts = [
                        c for c in starts
                        if _re.sub(r"^\d+\s+unread\s+messages?\s+", "", c["name"].lower()).strip() == target
                    ]
                    if len(exact_starts) == 1:
                        candidates = exact_starts
                    elif is_split_chat:
                        # On WhatsApp/split-chat search results, a row label like 'Vinay 10:15 am' starts cleanly with target + space/time; keep top exact contact row if unique before message hits.
                        chat_row_exacts = [
                            c for c in starts
                            if _re.match(rf"^(?:\d+\s+unread\s+messages?\s+)?{_re.escape(target)}(?:\s+(?:\d{{1,2}}:\d{{2}}|yesterday|today|monday|tuesday|wednesday|thursday|friday|saturday|sunday))?$", _re.sub(r"\s+", " ", c["name"].lower()).strip())
                        ]
                        if len(chat_row_exacts) == 1:
                            candidates = chat_row_exacts
        multi_candidates = list(candidates) if len(candidates) > 1 else []
        near_q = str(args.get("near") or "").strip()
        if near_q and len(candidates) > 1 and scope == "active":
            anchor_hits = _find_ui_elements_by_name(near_q, scope=scope)
            if anchor_hits:
                best_pair_dist = min(abs(c["cy"] - a["cy"]) for c in candidates for a in anchor_hits)
                # Keep candidates sharing the anchor theater/section vertical band (~80 px tolerance for multi-line showtimes).
                row_filtered = [
                    c for c in candidates
                    if min(abs(c["cy"] - a["cy"]) for a in anchor_hits) <= best_pair_dist + 80
                ]
                if row_filtered:
                    candidates = _sort_ui_reading_order(row_filtered)
                    best_ay = min((a["cy"] for a in anchor_hits), key=lambda ay: min(abs(c["cy"] - ay) for c in candidates))
                    if len(candidates) > 1:
                        candidates.sort(key=lambda c: (abs(c["cy"] - best_ay), c["cx"]))
                        first_y = candidates[0]["cy"]
                        same_y = [c for c in candidates if abs(c["cy"] - first_y) <= 28]
                        if len(same_y) == 1:
                            candidates = same_y
        if len(candidates) > 1 and (
            any(w in target for w in ("play", "pause", "start", "resume"))
            or (is_spotify and all(c["type"] == "Button" and c["name"].lower().startswith(("play ", "play\xa0")) for c in candidates))
        ):
            btn_hits = [c for c in candidates if c["type"] == "Button"]
            if btn_hits:
                exact_btns = [c for c in btn_hits if c["name"].lower() == target]
                picked = exact_btns if exact_btns else btn_hits
                if len(picked) > 1 and all(c["name"].lower() == picked[0]["name"].lower() for c in picked[1:]):
                    picked = [min(picked, key=lambda c: (c["cy"], c["cx"]))]
                candidates = picked
        if len(candidates) > 1 and args.get("index") is None and not target.startswith("up"):
            non_up_folder = [c for c in candidates if not c["name"].strip().lower().startswith("up to ")]
            if len(non_up_folder) < len(candidates) and any(
                c["type"] in ("TreeItem", "ListItem", "DataItem", "MenuItem") for c in non_up_folder
            ):
                candidates = non_up_folder
        if len(candidates) > 1:
            candidates = _sort_ui_reading_order(candidates)
            req_idx = args.get("index")
            if req_idx is not None:
                try:
                    idx_1 = int(float(req_idx))
                except (TypeError, ValueError):
                    idx_1 = 0
                if 1 <= idx_1 <= len(candidates):
                    candidates = [candidates[idx_1 - 1]]
                else:
                    return {
                        "ok": False,
                        "active_window": _active_window_title(),
                        "error": f"Only {len(candidates)} '{target}' elements found; requested index {idx_1} is out of range.",
                        "matches": _format_ui_items(candidates, limit=10),
                    }, capture_screen_jpeg_b64(grid=True)
        if len(candidates) > 1:
            err_amb = {
                "ok": False,
                "active_window": _active_window_title(),
                "error": (
                    f"Ambiguous target '{target}' matched {len(candidates)} elements (sorted top-to-bottom, left-to-right). "
                    "Pass index=1/2/... or click the requested item's (x, y) from matches via click_screen(x, y) directly."
                ),
                "matches": _format_ui_items(candidates, limit=10),
            }
            amb_img = None
            if is_close_req and scope == "active":
                amb_img = capture_screen_jpeg_b64(grid=True, som=True)
                amb_tags = get_som_tags_summary()
                if amb_tags:
                    err_amb["tags"] = amb_tags
                err_amb["hint"] = (
                    "Multiple close candidates found — inspect matches and numbered SoM tags, "
                    "then click the top-corner overlay Close button ('Close this view' or top-left/top-right tag_id) once."
                )
            return err_amb, amb_img

        match = candidates[0]
        if (
            scope == "active"
            and match["type"] not in ("Edit", "ComboBox")
            and any(k in match["name"].lower() or k in target for k in ("movies, shows", "type to search", "what do you want to play"))
        ):
            real_edits = _find_search_edit(scope=scope, split_sidebar=is_split_chat)
            if real_edits:
                match = real_edits[0]
        btn = "right" if str(args.get("button", "left")).lower() == "right" else "left"
        low_match_name = match["name"].lower()
        _LAST_CLICKED_UI_TARGET = low_match_name or target
        auto_dbl = (
            not args.get("double")
            and btn == "left"
            and match["type"] in ("DataItem", "ListItem", "TableItem")
            and (low_match_name.startswith("play ") or low_match_name.startswith("play\xa0"))
        )
        click_cx, click_cy = match["cx"], match["cy"]
        # Offset left on SplitButtons ('Open v') so we press the primary button body rather than its dropdown arrow.
        if match["type"] == "SplitButton" and btn == "left" and low_match_name in ("open", "save", "reply", "send"):
            click_cx = match["cx"] - 10
        slider_extra: dict = {}
        slider_center_warn = False
        auto_unmuted_name: str | None = None
        if match["type"] == "Slider" and btn == "left":
            if (is_audio_req or has_slider_arg) and want_up and scope == "active":
                muted_spk = _find_muted_speaker_button(scope=scope)
                if muted_spk is not None:
                    pyautogui.moveTo(muted_spk["cx"], muted_spk["cy"], duration=0.03)
                    if muted_spk.get("_hover_only"):
                        time.sleep(0.06)
                    pyautogui.click(muted_spk["cx"], muted_spk["cy"], button="left")
                    time.sleep(0.08)
                    auto_unmuted_name = muted_spk["name"]
            if has_slider_arg:
                click_cx, click_cy, slider_extra = _adjust_slider_xy(
                    match["name"],
                    match["cx"],
                    match["cy"],
                    adjust=args.get("adjust"),
                    percent=args.get("percent"),
                    scope=scope,
                )
            elif "volume" in low_match_name or "volume" in target:
                slider_center_warn = True
        before_thumb = None if (is_pause_req and not via_video and scope == "active") else _screen_thumb()
        if (is_back_req or via_back_fallback) and scope == "active" and any(v in win_low for v in _VIDEO_SITE_HINTS):
            v_area = _find_video_click_target(scope=scope)
            if v_area:
                pyautogui.moveTo(v_area[0]["cx"], v_area[0]["cy"], duration=0.04)
                time.sleep(0.18)
        if target in ("address and search bar", "address bar", "url bar", "search with google or enter address", "search or enter web address") and scope == "active":
            try:
                with auto.UIAutomationInitializerInThread():
                    r_ab = _uia_root("active")
                    doc_ab = _browser_document_root(r_ab) if (r_ab and r_ab.Exists(0, 0)) else None
                    win_ab = _active_window_title().lower()
                if doc_ab is not None and "new tab" not in win_ab:
                    page_edits = _find_search_edit(scope="active")
                    if page_edits:
                        err_ab = {
                            "ok": False,
                            "address_bar_blocked": True,
                            "opened_search_box": _format_ui_items(page_edits, limit=2),
                            "error": (
                                f"Do NOT click the browser '{target}' while a webpage is already open — "
                                f"click the webpage's own search box '{page_edits[0]['name']}' ({page_edits[0]['type']}) via click_ui_element instead."
                            ),
                        }
                        return err_ab, capture_screen_jpeg_b64(grid=True)
            except Exception:
                pass
        sw_c, sh_c = pyautogui.size()
        def _is_corner_pt(px_v: int, py_v: int) -> bool:
            return (
                (px_v <= 2 and py_v <= 2)
                or (px_v >= sw_c - 3 and py_v <= 2)
                or (px_v <= 2 and py_v >= sh_c - 3)
                or (px_v >= sw_c - 3 and py_v >= sh_c - 3)
            )
        if _is_corner_pt(click_cx, click_cy) and not match.get("via"):
            non_corner = [c for c in candidates if not _is_corner_pt(c["cx"], c["cy"])]
            if non_corner:
                match = non_corner[0]
                click_cx, click_cy = match["cx"], match["cy"]
            elif scope == "taskbar":
                return (
                    {
                        "ok": False,
                        "error": f"Taskbar element '{target}' resolved to off-screen corner ({click_cx}, {click_cy}); use open_app or focus_window instead.",
                    },
                    capture_screen_jpeg_b64(grid=True),
                )
        click_cx = max(4, min(sw_c - 5, int(click_cx)))
        click_cy = max(4, min(sh_c - 5, int(click_cy)))
        pyautogui.moveTo(click_cx, click_cy, duration=0.03)
        if match.get("_hover_only"):
            time.sleep(0.20 if is_spotify else (0.18 if (is_close_req or is_back_req) else 0.06))
        elif is_spotify and match["type"] == "Button" and low_match_name.startswith(("play ", "play\xa0")):
            time.sleep(0.10)
        if (args.get("double") or auto_dbl) and not is_fullscreen_req:
            pyautogui.doubleClick(click_cx, click_cy, button=btn)
        else:
            pyautogui.click(click_cx, click_cy, button=btn)
        selected_search = (
            btn == "left"
            and not args.get("double")
            and match["type"] in ("Edit", "ComboBox")
            and not any(w in low_match_name for w in _COMPOSE_INPUT_EXCLUDE_WORDS)
            and low_match_name != "message"
            and (
                any(k in low_match_name or k in target for k in _SEARCH_INPUT_HINTS)
                or (is_wa and target in _SEARCH_BOX_EXPLICIT_TARGETS)
            )
        )
        is_search_trigger = (
            btn == "left"
            and not args.get("double")
            and match["type"] not in ("Edit", "ComboBox")
            and ("search" in low_match_name or target == "search")
            and target not in _CLEAR_SEARCH_TARGETS
            and "cancel search" not in low_match_name
            and "clear search" not in low_match_name
        )
        input_focused_ok = True
        if btn == "left" and not args.get("double") and (
            selected_search
            or cleared_search_fallback
            or (scope == "active" and match["type"] in ("Edit", "ComboBox"))
        ):
            input_focused_ok = _ensure_input_control_focused(
                match["name"],
                click_cx,
                click_cy,
                scope=scope,
                retry_click=True,
                settle_timeout=0.18,
            )
        if selected_search or cleared_search_fallback:
            _LAST_SEARCH_CLICK_TS = time.monotonic()
            _LAST_CLICKED_UI_TARGET = "search"
            _LAST_SEARCH_TYPED = ""
            _LAST_SEARCH_TYPED_TS = 0.0
            if input_focused_ok:
                _clear_focused_input_if_needed(match["name"])
        elif target in _CLEAR_SEARCH_TARGETS or any(w in low_match_name for w in _COMPOSE_INPUT_EXCLUDE_WORDS) or (
            low_match_name.startswith(("play ", "play\xa0")) or bool(recent_sp_query)
        ):
            _LAST_SEARCH_TYPED = ""
            _LAST_SEARCH_TYPED_TS = 0.0
        payload = {
            "ok": True,
            "clicked": match["name"],
            "type": match["type"],
            "xy": [click_cx, click_cy],
            "scope": scope,
        }
        if slider_extra:
            payload.update(slider_extra)
        if auto_unmuted_name:
            payload["auto_unmuted"] = auto_unmuted_name
        if slider_center_warn:
            payload["note"] = "Clicked 50% center of Volume slider; pass adjust='up'/'down' or percent=0..100 to set a desired volume level."
        if via_ocr:
            payload["via"] = "ocr"
        elif via_video:
            payload["via"] = "video_click"
        elif via_back_fallback:
            payload["via"] = "back_button_fallback"
        if is_pause_req and btn == "left":
            now_m = time.monotonic()
            _LAST_MEDIA_TOGGLE_TS = now_m if not via_video else 0.0
            _LAST_MEDIA_TOGGLE_INTENT = "pause"
            _LAST_PAUSE_ACTION_TS = now_m if not via_video else 0.0
            _LAST_PLAY_ACTION_TS = 0.0
            if via_video:
                payload["note"] = (
                    "Clicked the video player center (controls had no labeled UIA Pause button). "
                    "Inspect the Play/Pause icon on the player bar in the screenshot — if still playing, click its numbered badge via click_tag(tag_id)."
                )
            else:
                payload["media_paused"] = True
                payload["note"] = "Paused playback — do NOT click the video center again in this turn or playback will resume."
        elif is_play_req and btn == "left":
            now_m = time.monotonic()
            _LAST_MEDIA_TOGGLE_TS = now_m if not via_video else 0.0
            _LAST_MEDIA_TOGGLE_INTENT = "play"
            _LAST_PLAY_ACTION_TS = now_m if not via_video else 0.0
            _LAST_PAUSE_ACTION_TS = 0.0
            if via_video:
                payload["note"] = (
                    "Clicked the video player center (controls had no labeled UIA Play button). "
                    "Inspect the Play/Pause icon on the player bar in the screenshot — if still paused, click its numbered badge via click_tag(tag_id)."
                )
            else:
                payload["media_resumed"] = True
        if match.get("_scrolled_into_view"):
            payload["scrolled_into_view"] = True
        if auto_dbl:
            payload["auto_double_clicked"] = True
        if cleared_search_fallback or selected_search:
            payload["cleared_search"] = True
            payload["selection_ready"] = True
            payload["note"] = "Cleared and focused search box; call type_text directly."
        elif target in _CLEAR_SEARCH_TARGETS:
            payload["cleared_search"] = True
            payload["note"] = "Cleared search; click the app's search input box before typing."
        elif is_search_trigger:
            payload["is_search_trigger"] = True
            payload["note"] = f"Clicked '{match['name']}' ({match['type']}, not an Edit box yet). Inspect the opened search Edit box before calling type_text."
        if exited_fs_for_close:
            payload["exited_fullscreen_first"] = True
        fs_transition_ok = None
        fs_want_enter = None
        if is_fullscreen_req and scope == "active":
            if "exit" in low_match_name or is_exit_fs_req:
                fs_want_enter = False
            elif "enter" in low_match_name or "full screen" in low_match_name or is_enter_fs_req:
                fs_want_enter = True
            else:
                fs_want_enter = not cur_fs_before
            fs_transition_ok = _wait_for_fullscreen_state(fs_want_enter, timeout=0.95, scope=scope)
        is_edit_focus_click = match["type"] in ("Edit", "ComboBox") or bool(selected_search)
        is_spotify_card_play = bool(is_spotify and is_play_req and (args.get("index") is not None or low_match_name.startswith(("play ", "play\xa0"))))
        is_media_btn_click = (is_pause_req or (is_play_req and not is_spotify_card_play)) and not via_video and scope == "active"
        res_payload, res_img = _verify_after_action(
            payload,
            delay=(
                0.05 if is_edit_focus_click
                else (0.18 if is_search_trigger
                else (0.04 if is_fullscreen_req
                else (0.16 if is_media_btn_click
                else (0.22 if via_video else 0.28))))
            ),
            before_thumb=before_thumb,
            force_wait=bool(is_fullscreen_req),
            som=bool(via_video),
            before_title=win_title_before,
            media_intent=("pause" if is_pause_req else "play") if is_media_btn_click else None,
        )
        if is_search_trigger and scope == "active":
            opened_edits = _find_search_edit(scope=scope, split_sidebar=is_wa or is_split_chat)
            if not opened_edits:
                time.sleep(0.08)
                opened_edits = _find_search_edit(scope=scope, split_sidebar=is_wa or is_split_chat)
            if opened_edits:
                res_payload["opened_search_box"] = _format_ui_items(opened_edits, limit=2)
                is_foc_trig = False
                try:
                    with auto.UIAutomationInitializerInThread():
                        is_foc_trig, _, _ = _focused_input_info("search")
                except Exception:
                    pass
                if is_foc_trig:
                    is_search_trigger = False
                    res_payload.pop("is_search_trigger", None)
                    res_payload["selection_ready"] = True
                    _LAST_SEARCH_CLICK_TS = time.monotonic()
                    _LAST_CLICKED_UI_TARGET = "search"
                    _LAST_SEARCH_TYPED = ""
                    _LAST_SEARCH_TYPED_TS = 0.0
                    _clear_focused_input_if_needed(opened_edits[0]["name"])
                    res_payload["note"] = (
                        f"Opened and focused search box '{opened_edits[0]['name']}' ({opened_edits[0]['type']}); "
                        "call type_text directly without clicking the search bar again."
                    )
                else:
                    res_payload["note"] = (
                        f"Opened search box '{opened_edits[0]['name']}' ({opened_edits[0]['type']}). "
                        f"Call click_ui_element({{'name': '{opened_edits[0]['name']}'}}) BEFORE calling type_text."
                    )
        was_file_dialog_click = win_low in ("open", "save", "save as") or win_low.endswith((" open", " select file"))
        if was_file_dialog_click and target not in ("cancel", "close") and (args.get("double") or target == "open"):
            after_dlg_w = str(res_payload.get("active_window") or "").lower()
            if after_dlg_w and after_dlg_w != win_low:
                res_payload["file_attached_preview"] = True
                res_payload["note"] = (
                    "File dialog closed into attachment preview (NOT sent yet). "
                    "Click 'Send' (or press Enter) ONCE in the preview — NEVER click 'Open' again."
                )
        elif is_wa and target in ("send", "send 1 selected") and res_payload.get("ok"):
            res_payload["note"] = (
                f"Clicked '{match['name']}' in WhatsApp; verify the updated chat before clicking anything else — "
                "do NOT also click 'Send 1 selected' or the mic button."
            )
        if res_payload.get("type") in ("Edit", "ComboBox") and not is_search_trigger:
            res_payload.pop("warning", None)
        if is_media_btn_click:
            res_payload, res_img = _finalize_media_toggle_result(
                res_payload,
                res_img,
                is_pause_req=is_pause_req,
                is_play_req=is_play_req,
                win_low=win_low,
                scope=scope,
            )
        if is_fullscreen_req and scope == "active":
            in_browser_fs = True if (fs_want_enter is True and fs_transition_ok is True) else _is_active_window_fullscreen(scope=scope, force_fresh=True)
            if fs_want_enter is True:
                if in_browser_fs:
                    res_payload["fullscreen_verified"] = True
                    res_payload["fullscreen_active"] = True
                    res_payload["note"] = (
                        "Fullscreen is now active (single click). Do NOT press 'f', click Fullscreen, or double-click again."
                    )
                else:
                    res_payload["fullscreen_verified"] = False
                    som_img = capture_screen_jpeg_b64(grid=True, som=True)
                    som_tags = get_som_tags_summary()
                    if som_img:
                        res_img = som_img
                    if som_tags:
                        res_payload["tags"] = som_tags
                    res_payload["note"] = (
                        "Screen is still not fullscreen; click the bottom-right fullscreen icon via click_tag(tag_id) "
                        "or double-click the video frame via click_screen(500, 500, double=True)."
                    )
            else:
                res_payload["fullscreen_verified"] = bool(in_browser_fs)
                if not in_browser_fs:
                    res_payload["fullscreen_exited"] = True
                    res_payload["note"] = "Exited fullscreen mode cleanly."
        elif res_payload.get("screen_changed") is False and scope == "active" and res_payload.get("type") not in ("Edit", "ComboBox"):
            som_img = capture_screen_jpeg_b64(grid=True, som=True)
            som_tags = get_som_tags_summary()
            if som_img:
                res_img = som_img
            if som_tags:
                res_payload["tags"] = som_tags
            if len(multi_candidates) > 1:
                others = [c for c in multi_candidates if not (c["cx"] == match["cx"] and c["cy"] == match["cy"])]
                if others:
                    res_payload["matches"] = _format_ui_items(others, limit=8)
            if is_close_req:
                res_payload["hint"] = (
                    "The clicked element did not change the screen — inspect the numbered SoM tags and click ONLY the corner '✕' / 'Close' badge "
                    "(pos 'top-left' or 'top-right') via click_tag(tag_id)."
                )
            else:
                res_payload["hint"] = (
                    "The clicked control did not visually change the screen (it may be covered by a modal or require another match). "
                    "Inspect the numbered SoM `tags` (and `matches` if listed) to click the foreground control directly via click_tag(tag_id) or index."
                )
        if args.get("double") and match["type"] == "Hyperlink" and res_payload.get("screen_changed") is False:
            res_payload["warning"] = (
                "Double-clicked a text Hyperlink, which may not trigger playback — look for a Play Button or DataItem/ListItem row instead."
            )
        if (
            is_spotify
            and scope == "active"
            and btn == "left"
            and not is_pause_req
            and not selected_search
            and not cleared_search_fallback
            and not target.startswith(("more options", "save ", "add to ", "follow", "share", "copy"))
        ):
            if low_match_name.startswith(("play ", "play\xa0")) and match["type"] == "Button":
                sp_confirm: bool | None = None
                retried_hover_click = False
                dl_sp_v = time.monotonic() + 0.55
                _abort_wait(0.10)
                while True:
                    sp_confirm = _spotify_playback_confirm_state(match["name"], scope=scope, click_xy=(click_cx, click_cy))
                    if sp_confirm is True or sp_confirm is None:
                        break
                    if (
                        not retried_hover_click
                        and _LAST_SPOTIFY_SAW_SAME_PLAY
                        and not _abort_wait(0.02)
                    ):
                        retried_hover_click = True
                        pyautogui.moveTo(click_cx, click_cy, duration=0.02)
                        time.sleep(0.06)
                        pyautogui.click(click_cx, click_cy, button=btn)
                        dl_sp_v = max(dl_sp_v, time.monotonic() + 0.55)
                        if _abort_wait(0.10):
                            break
                        continue
                    if time.monotonic() >= dl_sp_v or _abort_wait(0.05):
                        break
                if _LAST_SPOTIFY_NOW_PLAYING:
                    res_payload["now_playing"] = _LAST_SPOTIFY_NOW_PLAYING
                if retried_hover_click:
                    res_payload["hover_retried"] = True
                if sp_confirm is True:
                    res_payload["playback_active"] = True
                    res_payload["media_resumed"] = True
                elif sp_confirm is False:
                    res_payload["playback_active"] = False
                    res_payload["ok"] = False
                    np_note = f" (currently showing '{_LAST_SPOTIFY_NOW_PLAYING}')" if _LAST_SPOTIFY_NOW_PLAYING else ""
                    res_payload["error"] = (
                        f"Clicked '{match['name']}', but Spotify did not start playing that track{np_note}. "
                        "Do NOT claim it is playing — inspect the refreshed screen and click the exact visible 'Play <song>' button."
                    )
                    res_img = capture_screen_jpeg_b64(grid=True, som=True)
                    _sp_tags = get_som_tags_summary()
                    if _sp_tags:
                        res_payload["tags"] = _sp_tags
            elif match["type"] in ("DataItem", "ListItem", "Hyperlink") and not low_match_name.startswith(("play ", "play\xa0")):
                if not _abort_wait(0.12):
                    _, sh_chk = pyautogui.size()
                    bottom_pauses = [
                        h for h in _find_ui_elements_by_name("pause", scope=scope)
                        if h["type"] == "Button" and h["cy"] >= int(sh_chk * 0.78)
                    ]
                    if bottom_pauses:
                        res_payload["playback_active"] = True
                        res_payload["media_resumed"] = True
                    else:
                        res_payload["playback_active"] = False
                        res_payload["ok"] = False
                        res_payload["error"] = (
                            f"Clicked '{match['name']}' ({match['type']}), which opened the track page without starting Spotify playback "
                            "(player bar is still paused). Click the 'Play' Button or 'Play <song>' now before saying it is playing."
                        )
        return res_payload, res_img

    if name == "list_open_windows":
        labeled: set[str] = set()
        for w in pyautogui.getAllWindows():
            try:
                t = (w.title or "").strip()
                if not t or not getattr(w, "visible", True):
                    continue
                if _fold_ascii(t) in ("jarvis", "jarviscaption"):
                    continue
                if not getattr(w, "isMinimized", False) and (getattr(w, "width", 0) <= 4 or getattr(w, "height", 0) <= 4):
                    continue
                cls_name, _ = _window_class_and_exe(int(getattr(w, "_hWnd", 0) or 0))
            except Exception:
                continue
            if cls_name in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
                continue
            if cls_name in ("CabinetWClass", "ExploreWClass") and "file explorer" not in t.lower():
                t = f"{t} (File Explorer)"
            labeled.add(t)
        return {"ok": True, "active_window": _active_window_title(), "open_windows": sorted(labeled)}, None

    if name == "close_window":
        needle = str(args.get("title") or "").strip().lower()
        if not needle:
            return {"ok": False, "error": "Window title is required."}, None
        f_needle = _fold_ascii(" ".join(needle.split()))
        pure_browser_targets = {
            "chrome",
            "google chrome",
            "edge",
            "msedge",
            "microsoft edge",
            "coc coc",
            "cococ",
            "cocos",
            "coc coc browser",
            "cocos browser",
            "firefox",
            "mozilla firefox",
            "brave",
            "brave browser",
            "browser",
        }
        wants_whole_browser = f_needle in pure_browser_targets
        tab_needle = f_needle
        for sfx in (" - google chrome", " - coc coc", " - microsoft edge", " - brave", " - mozilla firefox"):
            if tab_needle.endswith(sfx):
                tab_needle = tab_needle[: -len(sfx)].strip()
                break
        matches = _matching_windows(needle)
        if not matches:
            if not wants_whole_browser and tab_needle:
                bwin = _find_target_browser_window()
                if bwin is not None:
                    tabs = _get_browser_tabs(bwin)
                    if _match_tab_entry(tabs, tab_needle):
                        return _run_manage_tabs({"action": "close", "target": tab_needle})
            return {"ok": False, "error": f"No open window matching '{needle}'."}, None
        win = matches[0]
        title = win.title
        hwnd = int(getattr(win, "_hWnd", 0) or 0)
        f_title = _fold_ascii(title)
        u32 = ctypes.windll.user32
        browser_names = ("google chrome", "microsoft edge", "coc coc", "mozilla firefox", "brave")
        is_browser_win = any(b in f_title for b in browser_names)
        if is_browser_win and not wants_whole_browser:
            before_thumb = _screen_thumb()
            fg_now_bw = u32.GetForegroundWindow()
            if not hwnd or fg_now_bw != hwnd:
                _activate_window(win)
                time.sleep(0.04)
            if not hwnd or u32.GetForegroundWindow() == hwnd:
                pyautogui.hotkey("ctrl", "w")
                return _verify_after_action({"ok": True, "closed_tab_in": title}, delay=0.08, before_thumb=before_thumb)
            return _run_manage_tabs({"action": "close", "target": needle})
        if _PREFERRED_BROWSER and _PREFERRED_BROWSER in f_title:
            _PREFERRED_BROWSER = ""
        before_thumb = _screen_thumb()

        def _is_win_open() -> bool:
            if hwnd > 0:
                return bool(u32.IsWindow(hwnd) and u32.IsWindowVisible(hwnd))
            return any(w for w in pyautogui.getAllWindows() if w.title == title)

        def _wait_closed(timeout: float = 0.25) -> bool:
            dl = time.monotonic() + timeout
            tgt_pid = ctypes.c_ulong(0)
            if hwnd > 0:
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(tgt_pid))
            while time.monotonic() < dl:
                if not _is_win_open():
                    return True
                # Exit early when a modal Save/Confirm prompt pops up instead of burning the full wait.
                fg_chk = u32.GetForegroundWindow()
                if hwnd > 0 and fg_chk and fg_chk != hwnd and tgt_pid.value:
                    fg_pid_c = ctypes.c_ulong(0)
                    u32.GetWindowThreadProcessId(fg_chk, ctypes.byref(fg_pid_c))
                    if fg_pid_c.value == tgt_pid.value:
                        return False
                time.sleep(0.02)
            return not _is_win_open()

        def _detect_modal_confirm_buttons() -> list[dict]:
            """Detect an unsaved-changes / End Now confirmation prompt belonging to the closing window."""
            dlg_words = ("don't save", "dont save", "do not save", "save", "discard", "end now", "close", "cancel")
            found: list[dict] = []
            try:
                target_pid = ctypes.c_ulong(0)
                if hwnd > 0:
                    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(target_pid))
                with auto.UIAutomationInitializerInThread():
                    roots_to_chk = []
                    if hwnd > 0:
                        win_ctrl = auto.ControlFromHandle(hwnd)
                        if win_ctrl and win_ctrl.Exists(0, 0):
                            roots_to_chk.append(win_ctrl)
                    fg = _uia_root("active")
                    if fg and fg.Exists(0, 0):
                        fg_hwnd = int(getattr(fg, "NativeWindowHandle", 0) or 0)
                        fg_cls = (getattr(fg, "ClassName", "") or "").lower()
                        fg_pid = ctypes.c_ulong(0)
                        if fg_hwnd > 0:
                            u32.GetWindowThreadProcessId(fg_hwnd, ctypes.byref(fg_pid))
                        same_owner = bool(target_pid.value and fg_pid.value == target_pid.value)
                        if fg_hwnd != hwnd and (same_owner or fg_cls in ("#32770", "nuidialog")):
                            roots_to_chk.append(fg)
                    seen_b = set()
                    for r_chk in roots_to_chk:
                        btns = _uia_find_all_cached(r_chk, ("ButtonControl",), budget=0.12, max_scan=120) or []
                        for cn, _, bx, by in btns:
                            cl = cn.lower().strip()
                            if any(w == cl or w in cl for w in dlg_words):
                                k = (cl, bx // 4, by // 4)
                                if k not in seen_b:
                                    seen_b.add(k)
                                    found.append({"name": cn, "type": "Button", "cx": bx, "cy": by})
            except Exception:
                pass
            lows = [b["name"].lower().strip() for b in found]
            has_strong = any(w in l for l in lows for w in ("don't save", "dont save", "do not save", "end now", "discard"))
            has_save_cancel = any(l == "save" for l in lows) and any(l in ("cancel", "don't save", "do not save") for l in lows)
            return found if (has_strong or has_save_cancel) else []

        closed = False
        # 1. Focus-free WM_CLOSE
        try:
            if hwnd > 0:
                u32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            else:
                win.close()
        except Exception as e:
            return {"ok": False, "error": f"Failed to close '{title}': {e}"}, None
        fg_before_close = u32.GetForegroundWindow()
        closed = _wait_closed(0.22)

        # Check early for unsaved-changes / End Now confirmation popups before escalating close APIs that can block.
        if not closed:
            modal_btns = _detect_modal_confirm_buttons()
            if modal_btns:
                return _verify_after_action(
                    {
                        "ok": False,
                        "confirmation_dialog_open": True,
                        "available_buttons": _format_ui_items(modal_btns, limit=8),
                        "error": (
                            f"Closing '{title}' opened a confirmation/unsaved-changes dialog "
                            f"({', '.join(b['name'] for b in modal_btns[:4])}). Click the desired button directly instead of retrying close_window."
                        ),
                    },
                    delay=0.04,
                    before_thumb=before_thumb,
                )

        # 2. Focus-free WM_SYSCOMMAND(SC_CLOSE) — works on File Explorer & minimized/unfocused windows
        if not closed and hwnd > 0:
            try:
                u32.PostMessageW(hwnd, 0x0112, 0xF060, 0)  # WM_SYSCOMMAND, SC_CLOSE
                closed = _wait_closed(0.22)
            except Exception:
                pass

        if not closed and u32.GetForegroundWindow() != fg_before_close:
            modal_btns = _detect_modal_confirm_buttons()
            if modal_btns:
                return _verify_after_action(
                    {
                        "ok": False,
                        "confirmation_dialog_open": True,
                        "available_buttons": _format_ui_items(modal_btns, limit=8),
                        "error": (
                            f"Closing '{title}' opened a confirmation/unsaved-changes dialog "
                            f"({', '.join(b['name'] for b in modal_btns[:4])}). Click the desired button directly."
                        ),
                    },
                    delay=0.04,
                    before_thumb=before_thumb,
                )

        # 3. Focus-free UIA WindowPattern.Close() — works on modern WinUI3 / UWP / Explorer windows
        if not closed and hwnd > 0:
            try:
                with auto.UIAutomationInitializerInThread():
                    ctrl = auto.ControlFromHandle(hwnd)
                    if ctrl and ctrl.Exists(0, 0):
                        wp = ctrl.GetWindowPattern()
                        if wp:
                            wp.Close()
                closed = _wait_closed(0.25)
            except Exception:
                pass

        # 4. Graceful Windows Taskbar close (EndTask with fForce=False; no focus required)
        if not closed and hwnd > 0:
            try:
                u32.EndTask(hwnd, False, False)
                closed = _wait_closed(0.25)
            except Exception:
                pass

        # 5. Last resort: activate and send Alt+F4 ONLY if target window actually gained foreground
        if not closed:
            _activate_window(win)
            time.sleep(0.06)
            if _is_win_open() and (not hwnd or u32.GetForegroundWindow() == hwnd) and not _is_desktop_or_shell_foreground():
                pyautogui.hotkey("alt", "f4")
                closed = _wait_closed(0.25)
            else:
                closed = not _is_win_open()

        if not closed:
            return _verify_after_action(
                {"ok": False, "error": f"Window '{title}' did not close."},
                delay=0.05,
                before_thumb=before_thumb,
            )
        return _verify_after_action(
            {
                "ok": True,
                "closed": title,
                "note": f"Confirmed '{title}' closed cleanly (window no longer exists). Do not click its taskbar icon or press Alt+F4.",
            },
            delay=0.0,
            before_thumb=None,
        )

    if name == "focus_window":
        needle = str(args.get("title") or "").strip().lower()
        if not needle:
            return {"ok": False, "error": "Window title is required."}, None
        matches = _matching_windows(needle)
        if not matches:
            browser_keywords = ("chrome", "edge", "msedge", "coc coc", "cococ", "cocos", "firefox", "brave", "browser")
            if not any(bk in _fold_ascii(needle) for bk in browser_keywords):
                for bwin in _all_browser_windows():
                    tabs = _get_browser_tabs(bwin)
                    hit = _match_tab_entry(tabs, needle)
                    if hit:
                        _activate_window(bwin)
                        f_bwin = _fold_ascii(bwin.title)
                        for _, canonical, _ in _BROWSER_SPECS:
                            if canonical in f_bwin:
                                _PREFERRED_BROWSER = canonical
                                break
                        return _run_manage_tabs({"action": "switch", "target": needle})
            return {"ok": False, "error": f"No open window matching '{needle}'."}, None
        win = matches[0]
        _activate_window(win)
        f_title = _fold_ascii(win.title)
        for _, canonical, _ in _BROWSER_SPECS:
            if canonical in f_title:
                _PREFERRED_BROWSER = canonical
                break
        return _verify_after_action({"ok": True, "requested": needle, "focused": win.title}, delay=0.25)

    if name == "see_screen":
        b64 = capture_screen_jpeg_b64(grid=True, som=True, snapshot=True)
        som_tags = get_som_tags_summary()
        snap_extras = _get_som_snapshot_extras()
        if snap_extras is not None:
            raw_elems, visible_text = snap_extras
            ui_items = _format_ui_items(raw_elems[:60])
        else:
            try:
                ui_items = _format_ui_items(_collect_ui_elements("active", max_items=60))
            except Exception:
                ui_items = []
            try:
                visible_text = _collect_screen_text(max_items=80)
            except Exception:
                visible_text = []
        try:
            taskbar_items = _format_ui_items(_collect_taskbar_fast(max_items=30))
        except Exception:
            taskbar_items = []
        open_wins = sorted({t.strip() for t in pyautogui.getAllTitles() if t and t.strip()})[:20]
        res = {
            "ok": True,
            "active_window": _active_window_title(),
            "open_windows": open_wins,
            "visible_text": visible_text,
            "visible_elements": ui_items,
            "taskbar_elements": taskbar_items,
            "message": "Screenshot sent with numbered [1][2] overlay tags. Prefer click_ui_element by name or click_tag(tag_id) over raw coordinates.",
        }
        if som_tags:
            res["tags"] = som_tags
        return res, b64

    if name == "open_app":
        raw_input = str(args.get("name") or "").strip()
        if not raw_input:
            return {"ok": False, "error": "App name or URL is required."}, None
        raw = raw_input.lower()
        req_browser = _browser_key_for_name(str(args.get("browser") or ""))
        if raw == "spotify" or raw.startswith("spotify:"):
            launched_res = _launch_spotify_desktop()
            if launched_res is not None:
                return launched_res
        if ":" in raw and not raw.startswith(("http://", "https://")):
            import re as _re_uri
            if not _re_uri.match(r"^[a-z]:[\\/]", raw):
                if raw.startswith("whatsapp:"):
                    raw = "whatsapp"
                elif raw.startswith(("shell:", "explorer.exe shell:")):
                    return {
                        "ok": False,
                        "error": (
                            f"Do NOT pass '{raw_input}' to open_app. Inside File Explorer, click the folder via "
                            "click_ui_element({'name': 'Downloads'}) or press_hotkey(['ctrl', 'l']) and type the folder name."
                        ),
                    }, None
                else:
                    return {
                        "ok": False,
                        "error": f"Refused to pass URI '{raw_input}' into Windows Start Search. Open the app by name and search inside it instead.",
                    }, None
        browser_key = _browser_key_for_name(raw_input)
        if browser_key:
            _PREFERRED_BROWSER = browser_key
            existing = _find_app_window(browser_key, exclude_browsers=False)
            if existing:
                _activate_window(existing)
                ready_ex = _wait_for_active_ui_ready(timeout=2.0, expected_app=browser_key)
                return _finalize_open_result({"ok": True, "focused": existing.title, "opened": browser_key}, ready_ex, browser_key)
            exe = _find_browser_exe(browser_key)
            if exe:
                prev_hwnd = _active_window_hwnd()
                prev_title = _active_window_title()
                subprocess.Popen([exe])
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    if TURN_ABORT.is_set() or APP_EXIT.is_set():
                        return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
                    win = _find_app_window(browser_key, exclude_browsers=False)
                    if win:
                        _activate_window(win)
                        ready_br = _wait_for_active_ui_ready(
                            timeout=4.0,
                            expected_app=browser_key,
                            prev_hwnd=prev_hwnd,
                            prev_title=prev_title,
                        )
                        return _finalize_open_result({"ok": True, "opened": browser_key, "window": win.title}, ready_br, browser_key)
                    if _abort_wait(0.015):
                        return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
                ready_br_late = _wait_for_active_ui_ready(
                    timeout=3.0,
                    expected_app=browser_key,
                    prev_hwnd=prev_hwnd,
                    prev_title=prev_title,
                )
                return _finalize_open_result({"ok": True, "opened": browser_key, "exe": exe}, ready_br_late, browser_key)
        url = _resolve_url(raw_input)
        if url:
            from urllib.parse import urlparse as _up_oa

            if req_browser:
                _PREFERRED_BROWSER = req_browser
            url_app_key = _canonical_app_key(raw_input) or _canonical_app_key(url) or raw_input
            url_disp = url_app_key.title() if url_app_key else raw_input
            url_timeout = 16.0 if ("whatsapp" in url_app_key.lower() or "web.whatsapp.com" in url) else 4.5
            parsed_url = _up_oa(url)
            is_root_home_url = (parsed_url.path or "/") in ("", "/") and not parsed_url.query and not parsed_url.fragment
            if is_root_home_url:
                host_low = (parsed_url.hostname or "").lower()
                host_parts = [
                    p for p in host_low.split(".")
                    if p and p not in ("www", "web", "in", "com", "org", "net", "co", "app", "io", "open", "mail", "m") and len(p) >= 3
                ]
                tab_needles = list(dict.fromkeys([t for t in ([url_app_key.lower()] + host_parts) if t and not t.startswith(("http://", "https://"))]))

                def _strip_br_suffix(w_t: str) -> str:
                    fw = _fold_ascii(w_t or "")
                    for _, canonical, _ in _BROWSER_SPECS:
                        for sep in (" - ", " \u2013 ", " \u2014 "):
                            sfx = sep + _fold_ascii(canonical)
                            if fw.endswith(sfx):
                                return fw[: -len(sfx)].strip()
                    return fw

                def _tab_matches_site(tab_title: str) -> bool:
                    ft = _fold_ascii(tab_title)
                    if not ft or any(se in ft for se in (" - google search", " - bing", " - duckduckgo", " - yahoo search")):
                        return False
                    for tok in tab_needles:
                        if tok == "google":
                            if ft == "google" or (ft.startswith("google ") and "google accounts" not in ft):
                                return True
                        elif re.search(rf"\b{re.escape(tok)}\b", ft):
                            return True
                    return False

                for bwin in _all_browser_windows():
                    if getattr(bwin, "isMinimized", False):
                        continue
                    if req_browser and _window_browser_key(bwin.title) != req_browser and req_browser not in _fold_ascii(bwin.title):
                        continue
                    tabs = _get_browser_tabs(bwin)
                    hit_tab = next((t for t in tabs if _tab_matches_site(t["title"])), None)
                    if hit_tab:
                        prev_tab_title = bwin.title
                        _activate_window(bwin)
                        if not hit_tab.get("active"):
                            time.sleep(0.03)
                            pyautogui.moveTo(hit_tab["cx"], hit_tab["cy"], duration=0.01)
                            pyautogui.click(hit_tab["cx"], hit_tab["cy"])
                        ready_tab = _wait_for_active_ui_ready(
                            timeout=3.0,
                            expected_app=url_app_key,
                            expected_url=url,
                            prev_title="" if hit_tab.get("active") else prev_tab_title,
                        )
                        return _finalize_open_result(
                            {"ok": True, "switched_to": hit_tab["title"], "focused": bwin.title, "opened": url},
                            ready_tab,
                            url_disp,
                        )
                win_matches = [m for m in _matching_windows(url_app_key) if _tab_matches_site(_strip_br_suffix(m.title))]
                if req_browser:
                    win_matches = [m for m in win_matches if req_browser in _fold_ascii(m.title)]
                if win_matches:
                    _activate_window(win_matches[0])
                    ready_ex_win = _wait_for_active_ui_ready(timeout=3.0, expected_app=url_app_key, expected_url=url)
                    return _finalize_open_result({"ok": True, "focused": win_matches[0].title, "opened": url}, ready_ex_win, url_disp)
            target_browser = req_browser or _active_or_preferred_browser()
            if target_browser:
                browser_exe = _find_browser_exe(target_browser)
                if browser_exe:
                    prev_hwnd = _active_window_hwnd()
                    prev_win_t = _active_window_title()
                    subprocess.Popen([browser_exe, url])
                    win = _find_app_window(target_browser, exclude_browsers=False)
                    if win:
                        _activate_window(win)
                    ready_url = _wait_for_active_ui_ready(
                        timeout=url_timeout,
                        expected_app=url_app_key,
                        expected_url=url,
                        prev_hwnd=prev_hwnd,
                        prev_title=prev_win_t,
                    )
                    return _finalize_open_result(
                        {"ok": True, "opened": url, "browser": target_browser},
                        ready_url,
                        url_disp,
                    )
            prev_hwnd = _active_window_hwnd()
            prev_win_t = _active_window_title()
            webbrowser.open(url)
            ready_wb = _wait_for_active_ui_ready(
                timeout=url_timeout,
                expected_app=url_app_key,
                expected_url=url,
                prev_hwnd=prev_hwnd,
                prev_title=prev_win_t,
            )
            return _finalize_open_result({"ok": True, "opened": url}, ready_wb, url_disp)
        if raw in ("file explorer", "explorer", "files"):
            existing_ex = _find_app_window("file explorer", exclude_browsers=True)
            if existing_ex:
                _activate_window(existing_ex)
                ready_ex_f = _wait_for_active_ui_ready(timeout=2.0, expected_app="file explorer")
                return _finalize_open_result({"ok": True, "focused": existing_ex.title, "opened": raw_input}, ready_ex_f, "File Explorer")
        if raw in ALLOWED_APPS:
            if raw == "paint":
                existing_p = _find_app_window("paint", exclude_browsers=True)
                if existing_p:
                    _activate_window(existing_p)
                    ready_ep = _wait_for_active_ui_ready(timeout=2.0, expected_app="paint")
                    return _finalize_open_result({"ok": True, "focused": existing_p.title, "opened": raw}, ready_ep, "Paint")
                start_p = _find_start_app("paint")
                if start_p:
                    try:
                        return _launch_start_app(*start_p)
                    except Exception:
                        pass
            prev_hwnd = _active_window_hwnd()
            prev_title = _active_window_title()
            subprocess.Popen(ALLOWED_APPS[raw])
            ready_allowed = _wait_for_active_ui_ready(
                timeout=6.0,
                expected_app=raw,
                prev_hwnd=prev_hwnd,
                prev_title=prev_title,
            )
            return _finalize_open_result({"ok": True, "opened": raw}, ready_allowed, raw_input.title())
        existing = _find_app_window(raw, exclude_browsers=True)
        if existing:
            _activate_window(existing)
            ready_other_ex = _wait_for_active_ui_ready(timeout=2.0, expected_app=raw)
            return _finalize_open_result({"ok": True, "focused": existing.title, "opened": raw_input}, ready_other_ex, raw_input)
        start_match = _find_start_app(raw_input)
        if start_match:
            try:
                return _launch_start_app(*start_match)
            except Exception:
                pass
        if len(raw_input.split()) > 4 or "." in raw_input:
            return {
                "ok": False,
                "error": f"Could not find installed app '{raw_input}'. Use an exact app name or search inside an already-open app.",
            }, None
        return _open_via_windows_search(raw_input)

    if name == "click_tag":
        if args.get("tag_id") is None:
            return {"ok": False, "error": "tag_id is required."}, None
        try:
            tid = int(float(args["tag_id"]))
        except (TypeError, ValueError):
            return {"ok": False, "error": f"Invalid tag_id: {args.get('tag_id')}"}, None
        cur_win = _active_window_title()
        now_t = time.monotonic()
        with _SOM_LOCK:
            entry = _SOM_STATE["tags"].get(tid)
            tags_ts = _SOM_STATE["ts"]
            tags_win = _SOM_STATE["win"]
        if not entry or (now_t - tags_ts) > 25.0 or (tags_win and cur_win and tags_win != cur_win):
            _invalidate_som_tags()
            fresh_img = capture_screen_jpeg_b64(grid=True, som=True)
            fresh_tags = get_som_tags_summary()
            res = {
                "ok": False,
                "stale_tags": True,
                "error": f"Tag #{tid} is stale or not present on the current screen. Inspect the refreshed screenshot badges before calling click_tag.",
            }
            if fresh_tags:
                res["tags"] = fresh_tags
            return res, fresh_img
        _invalidate_som_tags()
        raw_btn = str(args.get("button", "left")).lower()
        tag_res, tag_img = _perform_xy_click(
            entry["cx"],
            entry["cy"],
            button=raw_btn,
            double=bool(args.get("double")),
            extra={"clicked_tag": tid, "label": entry["name"], "type": entry["type"]},
        )
        e_low = str(entry.get("name") or "").strip().lower()
        if (
            raw_btn == "left"
            and entry.get("type") in ("Edit", "ComboBox")
            and (any(h in e_low for h in _SEARCH_INPUT_HINTS) or _is_search_box_target_name(e_low))
        ):
            _LAST_SEARCH_CLICK_TS = time.monotonic()
            _LAST_CLICKED_UI_TARGET = "search"
            if _ensure_input_control_focused(entry["name"], entry["cx"], entry["cy"], scope="active", retry_click=False, settle_timeout=0.16):
                _clear_focused_input_if_needed(entry["name"])
        return tag_res, tag_img

    if name == "click_screen":
        if args.get("x") is None or args.get("y") is None:
            return {"ok": False, "error": "Both x and y coordinates (0..1000) are required."}, None
        px, py, _, _ = _resolve_screen_xy(float(args["x"]), float(args["y"]))
        raw_btn = str(args.get("button", "left")).lower()
        return _perform_xy_click(px, py, button=raw_btn, double=bool(args.get("double")))

    if name == "type_text":
        before = _active_window_title()
        before_thumb = _screen_thumb()
        text = _clean_typed_text(str(args.get("text") or ""))
        requested_submit = bool(args.get("press_enter"))
        last_clicked_field = _LAST_CLICKED_UI_TARGET
        was_auth_field = _is_auth_form_field(last_clicked_field)
        foc_is_search_box = False
        foc_is_compose_box = False
        foc_has_keyboard = False
        try:
            with auto.UIAutomationInitializerInThread():
                _fc_t = auto.GetFocusedControl()
                _fc_names = []
                if _fc_t:
                    _fc_type_t = getattr(_fc_t, "ControlTypeName", "")
                    foc_has_keyboard = (_fc_type_t in _FOCUSED_INPUT_TYPES) and (getattr(_fc_t, "HasKeyboardFocus", None) is not False)
                    _fc_names.append((getattr(_fc_t, "Name", "") or "").lower())
                    try:
                        _par_t = auto.TreeWalker.ControlViewWalker.GetParentControl(_fc_t)
                        if _par_t:
                            _fc_names.append((getattr(_par_t, "Name", "") or "").lower())
                    except Exception:
                        pass
                foc_is_search_box = any(
                    fn and (any(h in fn for h in _SEARCH_INPUT_HINTS) or _is_search_box_target_name(fn))
                    for fn in _fc_names
                )
                foc_is_compose_box = (not foc_is_search_box) and (
                    any(fn and any(w in fn for w in _COMPOSE_INPUT_EXCLUDE_WORDS) for fn in _fc_names)
                    or any(w in last_clicked_field for w in _COMPOSE_INPUT_EXCLUDE_WORDS)
                )
        except Exception:
            pass
        whatsapp_search_box = "whatsapp" in before.lower() and ("search" in last_clicked_field or foc_is_search_box)
        is_sp_before = _is_spotify_window(before)
        from_search = (time.monotonic() - _LAST_SEARCH_CLICK_TS) < 10.0 or foc_is_search_box or (is_sp_before and bool(text))
        is_search_flow = (not was_auth_field) and (from_search or whatsapp_search_box or last_clicked_field == "search")
        if text.strip() and (foc_is_search_box or (is_sp_before and last_clicked_field == "search")):
            _clear_focused_input_if_needed("search")
        if text.strip() and (is_search_flow or (requested_submit and not (foc_has_keyboard and foc_is_compose_box))):
            unfocused_reason = ""
            avail_search_edits: list[dict] = []
            recovered_focus = False
            try:
                with auto.UIAutomationInitializerInThread():
                    root_tt = _uia_root("active")
                    doc_tt = _browser_document_root(root_tt) if (root_tt and root_tt.Exists(0, 0)) else None
                    if doc_tt is not None:
                        foc_ok, _, foc_type = _focused_input_info(low_target=last_clicked_field)
                        if not foc_ok and not is_search_flow:
                            for _ in range(3):
                                time.sleep(0.05)
                                foc_ok, _, foc_type = _focused_input_info(low_target=last_clicked_field)
                                if foc_ok:
                                    break
                        if not foc_ok:
                            if is_search_flow:
                                avail_search_edits = _find_search_edit(scope="active")
                                if avail_search_edits and last_clicked_field == "search":
                                    if _ensure_input_control_focused(
                                        avail_search_edits[0]["name"],
                                        avail_search_edits[0]["cx"],
                                        avail_search_edits[0]["cy"],
                                        scope="active",
                                        retry_click=True,
                                        settle_timeout=0.35,
                                    ):
                                        recovered_focus = True
                            if not recovered_focus:
                                if is_search_flow and avail_search_edits:
                                    unfocused_reason = "No search Edit box is focused yet in the browser."
                                else:
                                    lbl = foc_type.replace("Control", "") or "page"
                                    unfocused_reason = (
                                        f"Keyboard focus is on a {lbl}, not a text input box."
                                        if is_search_flow
                                        else f"Keyboard focus is on a {lbl}, not the target form input box."
                                    )
            except Exception:
                pass
            if recovered_focus:
                _clear_focused_input_if_needed(last_clicked_field)
            if unfocused_reason:
                if is_search_flow and not avail_search_edits:
                    avail_search_edits = _find_search_edit(scope="active")
                err_tt = {
                    "ok": False,
                    "input_not_focused": True,
                    "error": (
                        f"{unfocused_reason} Refused to type so Spacebar does not scroll the page. "
                        + (
                            "Click the actual Edit search box first before calling type_text."
                            if is_search_flow
                            else "Click the target form input field (e.g. Password / OTP / Email) via click_ui_element first before calling type_text."
                        )
                    ),
                }
                if is_search_flow and avail_search_edits:
                    err_tt["opened_search_box"] = _format_ui_items(avail_search_edits, limit=2)
                    err_tt["error"] = (
                        f"{unfocused_reason} Click '{avail_search_edits[0]['name']}' (Edit) via click_ui_element first before calling type_text."
                    )
                som_img = capture_screen_jpeg_b64(grid=True, som=True)
                som_tags = get_som_tags_summary()
                if som_tags:
                    err_tt["tags"] = som_tags
                return err_tt, som_img
        if text:
            before_low = before.lower()
            is_chat_app = any(w in before_low for w in ("whatsapp", "slack", "discord", "telegram", "teams", "instagram"))
            _type_unicode_text(text, animate=True, allow_paste=False, soft_newline=is_chat_app)
        suppressed_enter = False
        if requested_submit and whatsapp_search_box:
            submitted = False
            suppressed_enter = True
        else:
            submitted = requested_submit
        if submitted:
            pyautogui.press("enter")
        if (from_search or whatsapp_search_box) and text.strip():
            _LAST_SEARCH_TYPED = text.strip().lower()
            _LAST_SEARCH_TYPED_TS = time.monotonic()
        _LAST_SEARCH_CLICK_TS = 0.0
        _LAST_CLICKED_UI_TARGET = ""
        if submitted and text and from_search and not was_auth_field:
            t_start = time.monotonic()
            sp_play_btns: list[str] = []
            if is_sp_before:
                time.sleep(0.06)
                _sp_cached_el = None
                try:
                    with auto.UIAutomationInitializerInThread():
                        _r_sp_p = _uia_root("active")
                        if _r_sp_p and _r_sp_p.Exists(0, 0):
                            _d_sp_p = _browser_document_root(_r_sp_p)
                            _sp_cached_el = getattr(_d_sp_p if _d_sp_p is not None else _r_sp_p, "Element", None)
                except Exception:
                    _sp_cached_el = None
                _sp_poll_i = 0
                while (time.monotonic() - t_start) < 1.35:
                    _sp_poll_i += 1
                    use_cached_el = _sp_cached_el if _sp_poll_i == 1 else None
                    sp_play_btns = _find_spotify_play_buttons(
                        text, scope="active", limit=6, require_match=True, _cached_raw_el=use_cached_el, _win_title=before
                    )
                    if sp_play_btns:
                        break
                    if _abort_wait(0.04):
                        break
            else:
                time.sleep(0.05)
                if before_thumb is not None:
                    while (time.monotonic() - t_start) < 0.30:
                        cur = _screen_thumb()
                        if cur is not None and _thumb_changed(before_thumb, cur):
                            time.sleep(0.03)
                            break
                        time.sleep(0.04)
            res_payload, res_img = _verify_after_action(
                {
                    "ok": True,
                    "typed_into": before,
                    "typed_len": len(text),
                    "submitted": True,
                    "search_submitted": True,
                    **({"playback_active": False, "status": "SEARCH_RESULTS_ONLY_NOT_PLAYING_YET"} if is_sp_before else {}),
                    **({"search_box_name": last_clicked_field} if last_clicked_field else {}),
                    **({"matching_play_buttons": sp_play_btns} if sp_play_btns else {}),
                    "next_step": (
                        (
                            f"Spotify results loaded. Click the exact matching track button directly via click_ui_element({{'name': {sp_play_btns[0]!r}}}) "
                            f"(candidates: {sp_play_btns}) — do NOT guess click_tag(tag_id), do NOT call bare 'Play' index=1/2, and do NOT re-search."
                        )
                        if sp_play_btns
                        else (
                            "Search submitted and results loaded. Do NOT click the search bar, 'Search', or re-type this query again. "
                            "On Spotify/music apps, ALWAYS click 'Play <song title>' (include the song name; NEVER call bare 'Play' which resumes the bottom player bar!). "
                            "If the user asked to open, go to, play, or select an item, click/play the matching result now; "
                            "if the user ONLY asked to search/find, stop here with these results shown."
                        )
                    ),
                },
                delay=0.0,
                before_thumb=before_thumb,
                force_wait=False,
                som=not bool(sp_play_btns),
            )
        else:
            matched_search_rows: list[str] = []
            wa_no_results = False
            if whatsapp_search_box and text.strip():
                needle_toks = [t for t in text.strip().lower().split() if len(t) >= 2]
                sw_q, sh_q = pyautogui.size()
                dl_wa_s = time.monotonic() + 0.50
                time.sleep(0.05)
                while time.monotonic() < dl_wa_s:
                    try:
                        with auto.UIAutomationInitializerInThread():
                            r_ws = _uia_root("active")
                            doc_ws = _browser_document_root(r_ws) if (r_ws and r_ws.Exists(0, 0)) else None
                            if doc_ws is not None:
                                rows_ws = _uia_find_all_cached(
                                    doc_ws,
                                    ("DataItemControl", "ListItemControl", "ButtonControl", "TextControl"),
                                    budget=0.10,
                                    max_scan=120,
                                ) or []
                                hits_ws = []
                                for cname, _ct, cx, cy in rows_ws:
                                    low_cn = cname.lower()
                                    if "no chats" in low_cn or "no results" in low_cn or "no contacts" in low_cn:
                                        wa_no_results = True
                                        break
                                    if (
                                        0 < cx < int(sw_q * 0.48)
                                        and cy >= int(sh_q * 0.20)
                                        and not _is_search_box_target_name(low_cn)
                                        and not any(bad in low_cn for bad in ("search", "type a message", "chats", "unread", "archived"))
                                        and (needle_toks and all(t in low_cn for t in needle_toks))
                                    ):
                                        if cname not in hits_ws:
                                            hits_ws.append(cname)
                                if wa_no_results:
                                    break
                                if hits_ws:
                                    matched_search_rows = hits_ws[:5]
                                    break
                    except Exception:
                        pass
                    time.sleep(0.04)

            payload = {"ok": True, "typed_into": before, "typed_len": len(text), "submitted": submitted}
            if was_auth_field and text:
                payload["auth_field_filled"] = last_clicked_field
                payload["note"] = (
                    f"Entered '{last_clicked_field}' cleanly — click the Submit / Sign in button ONCE and wait "
                    "(do NOT re-click this input box or re-type it)."
                )
            elif (from_search or whatsapp_search_box) and text:
                payload["search_submitted"] = True
                if last_clicked_field:
                    payload["search_box_name"] = last_clicked_field
                if matched_search_rows:
                    payload["found_results"] = matched_search_rows
                prefix = (
                    "Typed into WhatsApp search without pressing Enter so it will not send as a message. "
                    if suppressed_enter
                    else ""
                )
                if matched_search_rows:
                    payload["note"] = (
                        f"{prefix}Search results loaded: {matched_search_rows}. "
                        "IMMEDIATELY click the matching contact via click_ui_element in this turn (do NOT stop, click 'Chats', or click random tags)."
                    )
                else:
                    payload["note"] = (
                        f"{prefix}Search/filter results are updated — do NOT click 'Chats', 'Search', 'End icon button', or unrelated tags. "
                        "If a matching chat is visible, click it immediately; if 'No chats, contacts or messages found' is shown (or no match appears), tell the user it was not found."
                    )
            is_fast_chat_send = bool(submitted and not is_search_flow and not was_auth_field and (foc_is_compose_box or "whatsapp" in before.lower()))
            res_payload, res_img = _verify_after_action(
                payload,
                delay=(
                    0.0 if (matched_search_rows or wa_no_results)
                    else (0.04 if is_fast_chat_send
                    else (0.12 if (submitted or from_search or whatsapp_search_box) else 0.06))
                ),
                before_thumb=before_thumb,
                force_wait=False,
                before_title=before,
            )
        if res_payload.get("screen_changed") is False and text.strip() and ((submitted and not was_auth_field) or is_search_flow):
            confirmed_in_input = False
            compose_cleared = False
            needle_low = text.strip().lower()
            try:
                with auto.UIAutomationInitializerInThread():
                    foc_chk = auto.GetFocusedControl()
                    if foc_chk and getattr(foc_chk, "ControlTypeName", "") in _FOCUSED_INPUT_TYPES and getattr(foc_chk, "HasKeyboardFocus", None) is not False:
                        vp_chk = foc_chk.GetValuePattern()
                        val_chk = vp_chk.Value if vp_chk is not None else None
                        if (isinstance(val_chk, str) and needle_low in val_chk.lower()) or (submitted and not is_search_flow):
                            confirmed_in_input = True
                            if submitted and not is_search_flow and (val_chk is None or not str(val_chk).strip()):
                                compose_cleared = True
                    if not confirmed_in_input and not (foc_chk and getattr(foc_chk, "ControlTypeName", "") in _FOCUSED_INPUT_TYPES):
                        root_chk = _uia_root("active")
                        if root_chk and root_chk.Exists(0, 0):
                            doc_chk = _browser_document_root(root_chk)
                            sr_chk = doc_chk if doc_chk is not None else root_chk
                            raw_chk = getattr(sr_chk, "Element", None)
                            if raw_chk is not None:
                                import uiautomation.uiautomation as _uc
                                uia_chk = _uc._AutomationClient.instance().IUIAutomation
                                cond_chk = uia_chk.CreateOrConditionFromArray([
                                    uia_chk.CreatePropertyCondition(_uc.PropertyId.ControlTypeProperty, _uc.ControlType.EditControl),
                                    uia_chk.CreatePropertyCondition(_uc.PropertyId.ControlTypeProperty, _uc.ControlType.ComboBoxControl),
                                ])
                                cr_chk = uia_chk.CreateCacheRequest()
                                cr_chk.AddProperty(_uc.PropertyId.IsOffscreenProperty)
                                arr_chk = raw_chk.FindAllBuildCache(4, cond_chk, cr_chk)
                                for i_chk in range(arr_chk.Length if arr_chk else 0):
                                    el_chk = arr_chk.GetElement(i_chk)
                                    if el_chk.CachedIsOffscreen:
                                        continue
                                    try:
                                        ctrl_chk = auto.Control.CreateControlFromElement(el_chk)
                                        vp_c = ctrl_chk.GetValuePattern()
                                        v_c = vp_c.Value if vp_c is not None else None
                                        if isinstance(v_c, str) and needle_low in v_c.lower():
                                            confirmed_in_input = True
                                            break
                                    except Exception:
                                        continue
            except Exception:
                pass
            if confirmed_in_input:
                res_payload.pop("warning", None)
                if compose_cleared or (submitted and foc_is_compose_box and not is_search_flow):
                    res_payload["screen_changed"] = True
                    res_payload["message_sent"] = True
                    res_payload["note"] = "Message sent cleanly; compose box stays focused for direct follow-up replies."
                if submitted and is_search_flow:
                    res_payload["search_submitted"] = True
                    if not res_payload.get("tags"):
                        time.sleep(0.18)
                        som_img = capture_screen_jpeg_b64(grid=True, som=True)
                        som_tags = get_som_tags_summary()
                        if som_img:
                            res_img = som_img
                        if som_tags:
                            res_payload["tags"] = som_tags
            else:
                res_payload["ok"] = False
                res_payload["input_not_focused"] = True
                res_payload.pop("search_submitted", None)
                res_payload.pop("next_step", None)
                res_payload.pop("note", None)
                res_payload.pop("warning", None)
                res_payload["error"] = (
                    "Typed text did not appear on screen (screen_changed=False — no input/search box was focused). "
                    "Do NOT claim you typed or searched! Inspect the numbered SoM tags or available_elements and click the actual Edit search box before calling type_text."
                )
                if not res_payload.get("tags"):
                    som_img = capture_screen_jpeg_b64(grid=True, som=True)
                    som_tags = get_som_tags_summary()
                    if som_img:
                        res_img = som_img
                    if som_tags:
                        res_payload["tags"] = som_tags
        elif res_payload.get("screen_changed") is False and text.strip():
            try:
                with auto.UIAutomationInitializerInThread():
                    foc_chk = auto.GetFocusedControl()
                    if foc_chk and getattr(foc_chk, "ControlTypeName", "") in _FOCUSED_INPUT_TYPES:
                        res_payload.pop("warning", None)
                        res_payload["confirmed_in_input"] = True
                        res_payload["note"] = (
                            "Typed into the focused input field — click the submit/next button ONCE and wait "
                            "(do NOT re-click the input box or re-type the same text)."
                        )
            except Exception:
                pass
        return res_payload, res_img

    if name == "press_hotkey":
        keys = [KEY_ALIASES.get(str(k).lower().strip(), str(k).lower().strip()) for k in (args.get("keys") or []) if str(k).strip()]
        if not keys:
            return {"ok": False, "error": "No keys provided."}, None
        requested_repeat = max(1, int(float(args.get("repeat") or 1)))
        repeat = min(60, requested_repeat)
        win_low = _active_window_title().lower()
        t_keys = tuple(keys)
        if sorted(t_keys) == ["alt", "f4"] and _is_desktop_or_shell_foreground():
            return {
                "ok": False,
                "blocked_desktop_alt_f4": True,
                "error": (
                    "Blocked Alt+F4 because no application window is focused "
                    "(pressing Alt+F4 on the desktop opens the Windows Shut Down dialog). "
                    "Use close_window(title) or manage_tabs instead."
                ),
            }, None
        if t_keys == ("k",) and repeat == 1 and "youtube" not in win_low and any(v in win_low for v in _VIDEO_SITE_HINTS):
            v_hits = _find_video_click_target()
            if v_hits:
                return _perform_xy_click(
                    v_hits[0]["cx"],
                    v_hits[0]["cy"],
                    extra={"via": "video_click_fallback", "requested_hotkey": keys},
                )
        nav_hotkeys = {
            ("ctrl", "shift", "t"),
            ("ctrl", "w"),
            ("ctrl", "t"),
            ("ctrl", "l"),
            ("ctrl", "tab"),
            ("ctrl", "shift", "tab"),
            ("alt", "left"),
            ("alt", "right"),
            ("escape",),
        }
        was_file_dialog = win_low in ("open", "save", "save as") or win_low.endswith((" open", " select file"))
        if t_keys == ("enter",) and repeat == 1 and was_file_dialog:
            nav_hotkeys = set(nav_hotkeys) | {("enter",)}
        media_toggle_hotkeys = {("k",), ("space",), ("playpause",)}
        if t_keys in media_toggle_hotkeys and repeat == 1:
            on_video_site = any(v in win_low for v in _VIDEO_SITE_HINTS)
            if _LAST_MEDIA_INTENT == "pause":
                if t_keys == ("playpause",) or on_video_site:
                    p_btn, r_btn = _inspect_player_play_pause(scope="active", allow_hover=on_video_site)
                    if p_btn is not None:
                        return _perform_xy_click(
                            p_btn["cx"],
                            p_btn["cy"],
                            extra={"via": "pause_button_preferred", "clicked": p_btn["name"], "requested_hotkey": keys},
                        )
                    if r_btn is not None:
                        return {
                            "ok": True,
                            "already_paused": True,
                            "note": "Video is already paused (Play button is visible); skipped toggling so playback won't resume.",
                        }, capture_screen_jpeg_b64(grid=True)
                if t_keys == ("playpause",) and _LAST_MEDIA_TOGGLE_INTENT == "pause" and (time.monotonic() - _LAST_MEDIA_TOGGLE_TS) < 4.5:
                    return {
                        "ok": True,
                        "already_paused": True,
                        "note": "Pause/playpause was already sent moments ago; skipped repeating toggle so playback does not resume.",
                    }, capture_screen_jpeg_b64(grid=True)
            elif _LAST_MEDIA_INTENT == "play":
                if t_keys == ("playpause",) or on_video_site:
                    p_btn, r_btn = _inspect_player_play_pause(scope="active", allow_hover=on_video_site)
                    if r_btn is not None:
                        return _perform_xy_click(
                            r_btn["cx"],
                            r_btn["cy"],
                            extra={"via": "play_button_preferred", "clicked": r_btn["name"], "requested_hotkey": keys},
                        )
                    if p_btn is not None:
                        return {
                            "ok": True,
                            "already_playing": True,
                            "note": "Video is already playing (Pause button is visible); skipped toggling so it stays playing.",
                        }, capture_screen_jpeg_b64(grid=True)
                if t_keys == ("playpause",) and _LAST_MEDIA_TOGGLE_INTENT == "play" and (time.monotonic() - _LAST_MEDIA_TOGGLE_TS) < 4.5:
                    return {
                        "ok": True,
                        "already_playing": True,
                        "note": "Play/playpause was already sent moments ago; skipped repeating toggle.",
                    }, capture_screen_jpeg_b64(grid=True)
            _LAST_MEDIA_TOGGLE_TS = time.monotonic()
            _LAST_MEDIA_TOGGLE_INTENT = _LAST_MEDIA_INTENT
        fullscreen_hotkeys = {("f",), ("f11",)}
        verify_action_singles = {("escape",), ("delete",), ("enter",), ("f2",), ("f5",), ("f11",), ("f12",)} | media_toggle_hotkeys | fullscreen_hotkeys
        needs_verify = repeat == 1 and (len(keys) >= 2 or t_keys in nav_hotkeys or t_keys in verify_action_singles)
        fs_before_hk = _is_active_window_fullscreen(scope="active", force_fresh=True) if (t_keys in fullscreen_hotkeys and repeat == 1) else False
        before_thumb = _screen_thumb() if needs_verify else None
        if len(keys) == 1:
            pyautogui.press(keys[0], presses=repeat, interval=0.01)
        else:
            for _ in range(repeat):
                pyautogui.hotkey(*keys)
        if needs_verify:
            if t_keys in fullscreen_hotkeys and repeat == 1:
                want_enter_hk = not fs_before_hk
                _wait_for_fullscreen_state(want_enter_hk, timeout=0.95, scope="active")
            res_p, res_img = _verify_after_action(
                {"ok": True, "keys": keys, "repeat": repeat, "active_window": _active_window_title()},
                delay=0.04 if t_keys in fullscreen_hotkeys else (0.18 if was_file_dialog else 0.12),
                before_thumb=before_thumb,
                force_wait=(t_keys in fullscreen_hotkeys and repeat == 1),
                before_title=win_low,
            )
            if was_file_dialog and t_keys == ("enter",):
                after_win_hk = str(res_p.get("active_window") or "").lower()
                if after_win_hk != win_low:
                    res_p["file_attached_preview"] = True
                    res_p["note"] = (
                        "File selected/attached from the File dialog (now in attachment preview — NOT sent yet). "
                        "Inspect the preview screenshot before pressing Enter to send."
                    )
            if t_keys == ("escape",):
                in_video = any(v in win_low for v in _VIDEO_SITE_HINTS)
                if res_p.get("screen_changed") is False or in_video:
                    som_img = capture_screen_jpeg_b64(grid=True, som=True)
                    som_tags = get_som_tags_summary()
                    if som_img:
                        res_img = som_img
                    if som_tags:
                        res_p["tags"] = som_tags
                    res_p["note"] = (
                        "Verify in the updated screenshot whether the overlay, modal, popup, or player actually closed "
                        "(playing videos keep screen_changed=True even if Escape did nothing). "
                        "If it is STILL open, click its top-left/top-right corner '✕' badge (NOT 'bottom-*' player controls) "
                        "via click_tag(tag_id) from tags — do NOT repeat Escape or claim it closed."
                    )
            elif t_keys in fullscreen_hotkeys and repeat == 1:
                in_fs_now = _is_active_window_fullscreen(scope="active", force_fresh=True)
                if in_fs_now and not fs_before_hk:
                    res_p["fullscreen_verified"] = True
                    res_p["fullscreen_active"] = True
                    res_p["note"] = "Fullscreen is now active — do NOT press 'f', click Fullscreen, or double-click again."
                elif not in_fs_now and fs_before_hk:
                    res_p["fullscreen_verified"] = False
                    res_p["fullscreen_exited"] = True
                    res_p["note"] = "Exited fullscreen cleanly — do NOT press 'f' again."
                else:
                    res_p["fullscreen_verified"] = bool(in_fs_now)
                    if res_p.get("screen_changed") is False:
                        v_area = _find_video_click_target()
                        if v_area and t_keys == ("f",):
                            pyautogui.moveTo(v_area[0]["cx"], v_area[0]["cy"], duration=0.04)
                            time.sleep(0.16)
                    som_img = capture_screen_jpeg_b64(grid=True, som=True)
                    som_tags = get_som_tags_summary()
                    if som_img:
                        res_img = som_img
                    if som_tags:
                        res_p["tags"] = som_tags
                    res_p["note"] = (
                        "Inspect the updated screenshot to verify whether the video now fills the entire screen. "
                        "If browser/player bars are still visible, click_ui_element({'name': 'Fullscreen'}) or click the bottom-right fullscreen [ ] badge via click_tag(tag_id) "
                        "(or double-click the video frame via click_screen(x, y, double=True)) instead of repeating 'f'."
                    )
            elif t_keys in media_toggle_hotkeys and repeat == 1 and res_p.get("screen_changed") is False and any(v in win_low for v in _VIDEO_SITE_HINTS):
                v_hits = _find_video_click_target()
                if v_hits:
                    return _perform_xy_click(
                        v_hits[0]["cx"],
                        v_hits[0]["cy"],
                        extra={"via": "video_click_fallback", "requested_hotkey": keys},
                    )
            elif res_p.get("screen_changed") is False and t_keys not in (media_toggle_hotkeys | {("ctrl", "c"), ("ctrl", "insert"), ("delete",)}):
                som_img = capture_screen_jpeg_b64(grid=True, som=True)
                som_tags = get_som_tags_summary()
                if som_img:
                    res_img = som_img
                if som_tags:
                    res_p["tags"] = som_tags
                res_p["shortcut_no_effect"] = True
                res_p["note"] = (
                    f"Shortcut {keys} produced no visible screen change (`screen_changed: false`). "
                    "Immediately fall back to the UI/menu alternative (`click_ui_element`, `click_tag`, or `click_screen`) instead of repeating the shortcut."
                )
            if requested_repeat > repeat:
                res_p["requested_repeat"] = requested_repeat
                res_p["clamped"] = True
                res_p["note"] = (
                    f"Clamped repeat from {requested_repeat} to {repeat} per call so the UI does not lock up; "
                    "call again or click/drag the timeline slider to jump further."
                )
            return res_p, res_img
        res_hk = {"ok": True, "keys": keys, "repeat": repeat, "active_window": _active_window_title()}
        if requested_repeat > repeat:
            res_hk["requested_repeat"] = requested_repeat
            res_hk["clamped"] = True
            res_hk["note"] = (
                f"Clamped repeat from {requested_repeat} to {repeat} per call so the UI does not lock up; "
                "call again or click/drag the timeline slider to jump further."
            )
        return res_hk, None

    if name == "scroll_screen":
        amount = int(float(args.get("amount") or -400))
        direction = str(args.get("direction") or "vertical").strip().lower()
        horiz = direction.startswith("h") or direction in ("left", "right", "sideways")
        if args.get("x") is not None and args.get("y") is not None:
            tx, ty, _, _ = _resolve_screen_xy(float(args["x"]), float(args["y"]))
            pyautogui.moveTo(tx, ty, duration=0.03)
        else:
            sw, sh = pyautogui.size()
            mx, my = pyautogui.position()
            win = pyautogui.getActiveWindow()
            if win and win.width > 40 and win.height > 40:
                left, top, right, bottom = win.left, win.top, win.left + win.width, min(sh - 60, win.top + win.height)
                if not (left <= mx <= right and top <= my <= bottom):
                    tx = max(4, min(sw - 5, (left + right) // 2))
                    ty = max(4, min(sh - 60, (top + bottom) // 2))
                    pyautogui.moveTo(tx, ty, duration=0.03)
            elif my >= sh - 60:
                pyautogui.moveTo(sw // 2, sh // 2, duration=0.03)
        before_thumb = _screen_thumb()
        if horiz:
            if hasattr(pyautogui, "hscroll"):
                pyautogui.hscroll(amount)
            else:
                pyautogui.keyDown("shift")
                try:
                    pyautogui.scroll(amount)
                finally:
                    pyautogui.keyUp("shift")
        else:
            pyautogui.scroll(amount)
        res_scr, img_scr = _verify_after_action(
            {"ok": True, "scrolled": amount, "direction": "horizontal" if horiz else "vertical"},
            delay=0.14,
            before_thumb=before_thumb,
        )
        if res_scr.get("screen_changed") is False:
            res_scr["note"] = (
                "The screen did not scroll (either already at the scroll limit or (x, y) is not over the scrollable panel). "
                "Inspect the screenshot before scrolling again and do NOT invert scroll direction unnecessarily."
            )
        return res_scr, img_scr

    return {"ok": False, "error": f"Unknown tool: {name}"}, None


_LIVE_FPS = 0.5
_SPOKEN_SPEED = 1.0


def set_live_fps(fps: float) -> float:
    """Update live screen capture rate (0.1..2.0 FPS) immediately."""
    global _LIVE_FPS
    try:
        val = round(max(0.1, min(2.0, float(fps))), 2)
    except (TypeError, ValueError):
        val = 0.5
    _LIVE_FPS = val
    return val


def get_live_fps() -> float:
    """Return active live screen capture rate in FPS."""
    return _LIVE_FPS


def set_spoken_speed(speed: float) -> float:
    """Update default spoken TTS playback speed multiplier (0.75..1.50)."""
    global _SPOKEN_SPEED
    try:
        val = round(max(0.75, min(1.50, float(speed))), 2)
    except (TypeError, ValueError):
        val = 1.0
    _SPOKEN_SPEED = val
    return val


def get_spoken_speed() -> float:
    """Return active spoken TTS playback speed multiplier."""
    return _SPOKEN_SPEED


_SPEED_FRAME = 720
_SPEED_HS = 360
_SPEED_SEARCH = 120
_SPEED_HANN = (0.5 * (1.0 - np.cos(2.0 * np.pi * np.arange(_SPEED_FRAME, dtype=np.float32) / _SPEED_FRAME))).astype(np.float32)


class AudioPlayer:
    """Thread-safe ring buffer for smooth 24kHz PCM playback with barge-in flush and live WSOLA speed."""

    def __init__(self, speed: float | None = None):
        self._buf = bytearray()
        self._lock = asyncio.Lock() if False else None
        import threading
        self._tlock = threading.Lock()
        self._last_play_ts = 0.0
        self._speed = set_spoken_speed(speed) if speed is not None else _SPOKEN_SPEED
        self._speed_in = np.empty(0, dtype=np.float32)
        self._speed_tail: np.ndarray | None = None
        self._speed_nom = 0
        self.stream = sd.RawOutputStream(
            samplerate=OUTPUT_RATE,
            channels=1,
            dtype="int16",
            blocksize=1024,
            callback=self._callback,
        )

    def _reset_speed_state(self) -> None:
        self._speed_in = np.empty(0, dtype=np.float32)
        self._speed_tail = None
        self._speed_nom = 0

    def set_speed(self, speed: float) -> float:
        val = set_spoken_speed(speed)
        with self._tlock:
            self._speed = val
            if abs(val - 1.0) < 0.02:
                self._reset_speed_state()
        return val

    def _time_scale_push_locked(self, pcm: bytes) -> bytes:
        speed = self._speed
        if abs(speed - 1.0) < 0.02:
            return pcm
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        if samples.size == 0:
            return b""
        self._speed_in = np.concatenate((self._speed_in, samples)) if self._speed_in.size else samples

        n = _SPEED_FRAME
        hs = _SPEED_HS
        k = _SPEED_SEARCH
        ha = max(120, round(hs * speed))
        win_in = _SPEED_HANN[:hs]
        win_out = _SPEED_HANN[hs:]
        out_chunks: list[np.ndarray] = []

        if self._speed_tail is None:
            if self._speed_in.size < n:
                return b""
            first = self._speed_in[:n]
            out_chunks.append(first[:hs])
            self._speed_tail = first[hs:].copy()
            self._speed_nom = ha

        while self._speed_in.size >= self._speed_nom + k + n:
            lo = max(0, self._speed_nom - k)
            hi = min(int(self._speed_in.size) - n, self._speed_nom + k)
            if hi <= lo:
                best = lo
            else:
                tail = self._speed_tail
                seg = self._speed_in[lo : hi + hs]
                corr = np.correlate(seg, tail, mode="valid")
                sq = seg * seg
                csum = np.empty(seg.size + 1, dtype=np.float32)
                csum[0] = 0.0
                np.cumsum(sq, out=csum[1:])
                win_e = csum[hs:] - csum[:-hs]
                score = corr / np.sqrt(np.maximum(win_e, 1.0))
                best = lo + int(np.argmax(score))
            cand = self._speed_in[best : best + n]
            out_hop = self._speed_tail * win_out + cand[:hs] * win_in
            out_chunks.append(out_hop)
            self._speed_tail = cand[hs:].copy()
            self._speed_nom += ha
            shift = max(0, self._speed_nom - k)
            if shift >= 2048:
                self._speed_in = self._speed_in[shift:]
                self._speed_nom -= shift

        if not out_chunks:
            return b""
        merged = np.concatenate(out_chunks) if len(out_chunks) > 1 else out_chunks[0]
        return np.clip(np.rint(merged), -32768, 32767).astype("<i2").tobytes()

    def flush(self) -> None:
        """Emit any trailing WSOLA tail cleanly at turn completion without delaying playback."""
        with self._tlock:
            out_parts: list[np.ndarray] = []
            if self._speed_tail is not None:
                if abs(self._speed - 1.0) >= 0.02 and self._speed_in.size > self._speed_nom:
                    rem = self._speed_in[max(0, self._speed_nom - _SPEED_SEARCH) :]
                    take = min(_SPEED_HS, int(rem.size))
                    if take > 16:
                        tail_blend = self._speed_tail[:take] * _SPEED_HANN[_SPEED_HS : _SPEED_HS + take] + rem[:take] * _SPEED_HANN[:take]
                        out_parts.append(tail_blend)
                        if rem.size > take:
                            out_parts.append(rem[take:])
                    else:
                        fade = self._speed_tail * _SPEED_HANN[_SPEED_HS:]
                        out_parts.append(fade)
                else:
                    out_parts.append(self._speed_tail * _SPEED_HANN[_SPEED_HS:])
            elif self._speed_in.size > 0:
                out_parts.append(self._speed_in)
            if out_parts:
                merged = np.concatenate(out_parts) if len(out_parts) > 1 else out_parts[0]
                self._buf.extend(np.clip(np.rint(merged), -32768, 32767).astype("<i2").tobytes())
            self._reset_speed_state()

    def _callback(self, outdata, frames, time_info, status):
        import time
        need = frames * 2  # int16 = 2 bytes/sample
        with self._tlock:
            avail = len(self._buf)
            if avail > 0:
                self._last_play_ts = time.monotonic()
            if avail >= need:
                outdata[:] = self._buf[:need]
                del self._buf[:need]
            else:
                outdata[:avail] = self._buf
                outdata[avail:] = b"\x00" * (need - avail)
                self._buf.clear()

    def is_speaking(self, tail_sec: float = 0.15) -> bool:
        import time
        with self._tlock:
            if self._buf:
                return True
        return (time.monotonic() - self._last_play_ts) < tail_sec

    def push(self, pcm: bytes):
        with self._tlock:
            scaled = self._time_scale_push_locked(pcm)
            if scaled:
                self._buf.extend(scaled)

    def clear(self):
        with self._tlock:
            self._buf.clear()
            self._reset_speed_state()

    def start(self):
        self.stream.start()

    def stop(self):
        self.stream.stop()
        self.stream.close()


_SPOKEN_DUP_STOPWORDS = frozenset({
    "have", "has", "already", "also", "been", "just", "now", "here", "this", "that",
    "your", "into", "from", "with", "for", "the", "and", "successfully", "directly",
    "properly", "still", "again", "sure", "okay", "done", "ready",
})


def _is_duplicate_spoken_reply(
    cand_norm: str,
    recent_replies: list[tuple[str, float]],
    now_t: float | None = None,
    window_s: float = 15.0,
) -> bool:
    """Return True when cand_norm repeats or closely paraphrases a reply already spoken in the current turn."""
    t_now = time.monotonic() if now_t is None else float(now_t)
    cand_c = " ".join(str(cand_norm or "").replace("i've", "i have").replace("it's", "it is").split()).lower()
    if not cand_c:
        return True
    active = [(n, t) for n, t in recent_replies if (t_now - t) < window_s]
    if not active:
        return False
    from difflib import SequenceMatcher
    cand_toks = {
        w for w in re.findall(r"[a-z0-9]+", cand_c)
        if len(w) >= 4 and w not in _SPOKEN_DUP_STOPWORDS
    }
    paste_verbs = {"pasted", "paste", "copied", "copy", "sent", "send", "confirmed", "logged"}
    for prev_norm, _ in active:
        prev_c = prev_norm.replace("i've", "i have").replace("it's", "it is")
        if cand_c == prev_c or prev_c.startswith(cand_c):
            return True
        if len(cand_c) >= 16 and len(prev_c) >= 16:
            if SequenceMatcher(None, cand_c, prev_c).ratio() >= 0.78:
                return True
        if cand_toks:
            prev_toks = {
                w for w in re.findall(r"[a-z0-9]+", prev_c)
                if len(w) >= 4 and w not in _SPOKEN_DUP_STOPWORDS
            }
            shared = cand_toks & prev_toks
            if len(shared) >= 2 and (
                len(shared) >= max(2, min(len(cand_toks), len(prev_toks)) // 2 + 1)
                or (bool(shared & paste_verbs) and len(shared) >= 2)
            ):
                return True
            if (cand_toks & paste_verbs) and (prev_toks & paste_verbs) and len(cand_toks) <= 4 and (cand_toks & prev_toks):
                return True
    return False


def _guard_turn_tool_call(
    name: str,
    args: dict,
    seen_batch: dict[tuple[str, str], int],
    turn_tool_counts: dict[tuple[str, str], int],
    turn_submitted_queries: set,
    batch_click_ui_ok: bool,
    turn_opened_apps: set[str] | None = None,
    turn_closed_windows: set[str] | None = None,
    turn_failed_sigs: set[tuple[str, str]] | None = None,
    turn_media_state: set[str] | None = None,
    turn_closed_tabs: set[str] | None = None,
    batch_ui_mutated: bool = False,
    turn_user_text: str = "",
    active_app_scope: str = "",
    turn_typed_signatures: set[tuple[str, str]] | None = None,
    turn_opened_apps_order: list[str] | None = None,
) -> dict | None:
    """Return a short-circuit result dict if a tool call is redundant/looping, else None."""
    if (
        name in ("open_app", "close_window", "click_ui_element", "click_screen", "click_tag", "type_text", "press_hotkey", "manage_tabs", "send_file_whatsapp", "delete_chat_message")
        or (
            name == "system_control"
            and str(args.get("action") or "").strip().lower() in ("lock_pc", "lock", "lock_screen", "lock_workstation", "wifi", "dark_mode", "dark", "light", "brightness", "screenshot", "save_screenshot")
            and str(args.get("mode") or "").strip().lower() not in ("get", "status")
        )
    ):
        cond_then = _is_conditional_monitor_request(turn_user_text)
        if cond_then is not None:
            return {
                "ok": False,
                "conditional_monitor_required": True,
                "error": (
                    f"Do NOT execute '{name}' right now — the user gave a conditional monitor rule "
                    f"(action '{cond_then}' should only run after the condition triggers). "
                    "Call manage_monitors(action='start', ...) instead."
                ),
            }
    if name == "click_tag" and batch_ui_mutated:
        return {
            "ok": False,
            "stale_batch_tag": True,
            "error": (
                "Screen changed earlier in this batch; inspect the refreshed screenshot `tags` "
                "before calling click_tag instead of guessing a tag_id from before the change."
            ),
        }
    if turn_media_state:
        t_name_low = str(args.get("name") or "").strip().lower()
        if "entered_fs" in turn_media_state:
            if name == "click_ui_element" and t_name_low in _FULLSCREEN_TARGETS and t_name_low not in ("exit full screen", "exit fullscreen"):
                return {
                    "ok": True,
                    "already_fullscreen": True,
                    "fullscreen_verified": True,
                    "note": "Fullscreen is already active from earlier in this turn; skipped duplicate click so it does not exit fullscreen.",
                }
            if name == "press_hotkey":
                _hk_fs = tuple(KEY_ALIASES.get(str(k).lower().strip(), str(k).lower().strip()) for k in (args.get("keys") or []) if str(k).strip())
                if _hk_fs in {("f",), ("f11",)}:
                    return {
                        "ok": True,
                        "already_fullscreen": True,
                        "fullscreen_verified": True,
                        "note": "Fullscreen is already active from earlier in this turn; skipped pressing fullscreen key so it does not toggle back out.",
                    }
            if name == "click_screen" and args.get("double"):
                try:
                    cx_f = float(args.get("x") or 0)
                    cy_f = float(args.get("y") or 0)
                except (TypeError, ValueError):
                    cx_f, cy_f = 0.0, 0.0
                if 120 <= cx_f <= 880 and 120 <= cy_f <= 880:
                    return {
                        "ok": True,
                        "already_fullscreen": True,
                        "fullscreen_verified": True,
                        "note": "Fullscreen is already active from earlier in this turn; skipped double-click so it does not exit fullscreen.",
                    }
        elif "exited_fs" in turn_media_state:
            if name == "click_ui_element" and t_name_low in ("exit full screen", "exit fullscreen"):
                return {
                    "ok": True,
                    "already_exited_fullscreen": True,
                    "note": "Already exited fullscreen earlier in this turn.",
                }
        if "paused" in turn_media_state:
            if name == "click_screen" and not args.get("double"):
                try:
                    cx_m = float(args.get("x") or 0)
                    cy_m = float(args.get("y") or 0)
                except (TypeError, ValueError):
                    cx_m, cy_m = 0.0, 0.0
                if 150 <= cx_m <= 850 and 150 <= cy_m <= 850:
                    return {
                        "ok": True,
                        "already_paused": True,
                        "note": "Playback was already paused in this turn; skipped clicking the video frame so playback does not resume.",
                    }
            if name == "click_ui_element" and t_name_low in _VIDEO_PAUSE_TARGETS:
                return {
                    "ok": True,
                    "already_paused": True,
                    "note": "Playback was already paused in this turn; skipped repeating Pause toggle.",
                }
        elif "resumed" in turn_media_state:
            if name == "click_screen" and not args.get("double"):
                try:
                    cx_m = float(args.get("x") or 0)
                    cy_m = float(args.get("y") or 0)
                except (TypeError, ValueError):
                    cx_m, cy_m = 0.0, 0.0
                if 150 <= cx_m <= 850 and 150 <= cy_m <= 850:
                    return {
                        "ok": True,
                        "already_playing": True,
                        "note": "Playback was already resumed in this turn; skipped clicking the video frame so playback does not pause.",
                    }
        if "spotify_track_started" in turn_media_state and "spotify" in (active_app_scope or "").lower():
            if name == "click_tag":
                return {
                    "ok": True,
                    "already_playing_track": True,
                    "note": "Already started playing the requested song in this turn; skipped extra click_tag so playback does not skip.",
                }
            if name == "click_ui_element" and (
                t_name_low in _VIDEO_PLAY_TARGETS
                or t_name_low.startswith(("play ", "play\xa0"))
                or any(k in t_name_low for k in ("what do you want to play", "search"))
            ):
                return {
                    "ok": True,
                    "already_playing_track": True,
                    "note": "Already started playing the requested song in this turn; skipped extra Play/Search click so playback does not change.",
                }
    if name == "manage_tabs":
        m_act = str(args.get("action") or "").strip().lower()
        t_sw = " ".join(str(args.get("target") or "").strip().lower().split())
        if turn_closed_tabs is not None and m_act in ("close", "close_others"):
            t_key = "__close_others__" if m_act == "close_others" else t_sw
            if t_key and t_key in turn_closed_tabs:
                return {"ok": True, "already_closed": True}
        elif m_act == "switch" and t_sw:
            win_sw = _active_window_title().lower()
            if win_sw and _window_browser_key(win_sw) and t_sw in win_sw:
                sw_sig = ("__tab_switch__", t_sw)
                turn_tool_counts[sw_sig] = turn_tool_counts.get(sw_sig, 0) + 1
                return {
                    "ok": True,
                    "already_active": True,
                    "note": (
                        f"Already on the '{args.get('target')}' tab — do NOT switch to it again. "
                        "Act directly on this screen or finish with a brief confirmation."
                    ),
                }
            sw_sig = ("__tab_switch__", t_sw)
            sw_hits = turn_tool_counts.get(sw_sig, 0) + 1
            turn_tool_counts[sw_sig] = sw_hits
            if sw_hits > 2:
                return {
                    "ok": False,
                    "loop_blocked": True,
                    "error": (
                        f"Blocked repeating manage_tabs switch to '{args.get('target')}' in the same turn. "
                        "Finish on the current tab or stop looping between tabs."
                    ),
                }
    sig = (str(name), json.dumps(args, sort_keys=True, ensure_ascii=False))
    if name == "scroll_screen":
        scroll_count = seen_batch.get(("__any_scroll__", ""), 0) + 1
        seen_batch[("__any_scroll__", "")] = scroll_count
        if scroll_count > 1:
            return {
                "ok": True,
                "deduplicated": True,
                "note": "Only one scroll_screen per batch; inspect the updated screenshot before scrolling again.",
            }
    count = seen_batch.get(sig, 0) + 1
    seen_batch[sig] = count
    if count > 1:
        return {"ok": True, "deduplicated": True}
    if name == "click_screen" and batch_click_ui_ok:
        return {
            "ok": True,
            "skipped": "Skipped blind click_screen in the same batch after click_ui_element succeeded; inspect updated screenshot first.",
        }
    if name == "open_app" and turn_opened_apps is not None:
        raw_app = str(args.get("name") or "").strip()
        app_key = _resolve_url(raw_app) or " ".join(raw_app.lower().split())
        canon_key = _canonical_app_key(raw_app)
        user_low = turn_user_text.lower()
        explicit_browser_switch = bool(
            args.get("browser") or _resolve_url(raw_app)
        ) and any(bk in user_low for bk in ("chrome", "edge", "coc", "cốc", "firefox", "brave", "browser")) and "desktop" not in user_low
        # Allow refocusing an earlier app when another app was opened in between, unless this is a web/URI fallback.
        is_web_or_uri_fallback = bool(args.get("browser") or _resolve_url(raw_app) or ":" in raw_app)
        last_opened = turn_opened_apps_order[-1] if turn_opened_apps_order else None
        still_active_or_same = (last_opened is None) or (last_opened in (app_key, canon_key))
        if app_key and (
            app_key in turn_opened_apps
            or (canon_key and canon_key in turn_opened_apps and not explicit_browser_switch)
        ) and (still_active_or_same or is_web_or_uri_fallback):
            return {
                "ok": True,
                "already_launched": True,
                "error": (
                    f"'{raw_app}' refers to '{canon_key or raw_app}', which was already opened or is still opening in this turn. "
                    "Do NOT launch it again, open it in Chrome, or search Windows Start Menu — wait cleanly for its window to load and act inside it."
                ),
                "note": f"'{raw_app}' is already opened/opening in this turn; wait for its window instead of launching fallbacks.",
            }
    if turn_opened_apps:
        if name == "click_ui_element" and str(args.get("scope") or "").strip().lower() == "taskbar":
            tgt = " ".join(str(args.get("name") or "").strip().lower().split())
            if tgt and any(tgt in app or app in tgt for app in turn_opened_apps):
                return {
                    "ok": True,
                    "already_launched": True,
                    "note": f"'{args.get('name')}' was already launched by open_app in this turn; do not click its taskbar icon.",
                }
        if name == "click_screen":
            try:
                cy_norm = float(args.get("y") or 0)
            except (TypeError, ValueError):
                cy_norm = 0.0
            if cy_norm >= 910:
                return {
                    "ok": False,
                    "taskbar_click_blocked": True,
                    "error": (
                        "Blocked clicking on the taskbar right after open_app already launched the app — "
                        "wait for the window to appear instead of clicking neighboring taskbar icons."
                    ),
                }
    if name == "close_window" and turn_closed_windows is not None:
        close_key = " ".join(str(args.get("title") or "").strip().lower().split())
        if close_key and close_key in turn_closed_windows:
            return {"ok": True, "already_closed": True}
    cur_scope = _canonical_app_key(active_app_scope) or " ".join(str(active_app_scope or "").strip().lower().split())
    t_target = " ".join(str(args.get("name") or "").strip().lower().split())
    if name == "click_ui_element" and t_target in _ADDRESS_BAR_TARGETS:
        low_u = " ".join(str(turn_user_text or "").strip().lower().split())
        win_l = _active_window_title().lower()
        if (
            "address bar" not in low_u
            and "url bar" not in low_u
            and _window_browser_key(win_l)
            and "new tab" not in win_l
            and "start page" not in win_l
        ):
            inpage_edits = _find_search_edit(scope="active")
            if inpage_edits:
                return {
                    "ok": False,
                    "address_bar_blocked": True,
                    "opened_search_box": _format_ui_items(inpage_edits, limit=2),
                    "error": (
                        f"Do NOT click the browser '{args.get('name')}' while already on a webpage — "
                        f"click the webpage's own search box '{inpage_edits[0]['name']}' ({inpage_edits[0]['type']}) instead."
                    ),
                }
            if turn_opened_apps or any(w in low_u for w in ("search", "find", "play", "order", "buy", "watch", "show", "book")):
                return {
                    "ok": False,
                    "address_bar_blocked": True,
                    "error": (
                        f"Do NOT click the browser '{args.get('name')}' to search inside an open webpage — "
                        "click the webpage's own Search box/icon/button on the page instead."
                    ),
                }
    scoped_submitted_queries: set[str] = set()
    scoped_search_boxes: set[str] = set()
    for item in turn_submitted_queries:
        if isinstance(item, tuple) and len(item) == 2:
            q_scope, q_val = item
            if not cur_scope or not q_scope or q_scope == cur_scope:
                if isinstance(q_val, str) and q_val.startswith("__box__:"):
                    scoped_search_boxes.add(q_val[8:])
                else:
                    scoped_submitted_queries.add(q_val)
        elif isinstance(item, str):
            scoped_submitted_queries.add(item)
    if scoped_submitted_queries:
        if name == "click_ui_element" and (
            t_target in _SEARCH_BOX_EXPLICIT_TARGETS
            or t_target in _CLEAR_SEARCH_TARGETS
            or t_target in scoped_search_boxes
            or _is_search_box_target_name(t_target, scoped_submitted_queries)
        ):
            return {
                "ok": False,
                "duplicate_search_blocked": True,
                "error": (
                    "Search was ALREADY submitted in this app during this turn. Do NOT click the search bar, Search tab, or Clear again — "
                    "inspect `tags` or `list_ui_elements`, or click the Play Button / matching result card directly."
                ),
            }
        t_query = str(args.get("text") or "").strip().lower()
        if name == "type_text" and t_query:
            tq_toks = set(re.findall(r"[a-z0-9]{3,}", t_query))
            dup_overlap = bool(
                args.get("press_enter")
                and tq_toks
                and any(
                    len(tq_toks & set(re.findall(r"[a-z0-9]{3,}", prev_q))) >= max(1, min(len(tq_toks), len(set(re.findall(r"[a-z0-9]{3,}", prev_q)))) // 2 + 1)
                    for prev_q in scoped_submitted_queries
                )
            )
            if t_query in scoped_submitted_queries or dup_overlap:
                return {
                    "ok": False,
                    "duplicate_search_blocked": True,
                    "error": (
                        f"Already searched in this app during this turn ('{args.get('text')}'). "
                        "Do NOT re-type or search again — inspect the loaded results and click the target item directly."
                    ),
                }
    if turn_typed_signatures is not None:
        bkey_cur = _window_browser_key(_active_window_title())
        active_scopes = {cur_scope}
        if bkey_cur and (not cur_scope or cur_scope == bkey_cur):
            active_scopes.add(bkey_cur)
        if name == "type_text":
            t_exact = " ".join(str(args.get("text") or "").strip().lower().split())
            if t_exact and any((sc, t_exact) in turn_typed_signatures for sc in active_scopes):
                return {
                    "ok": True,
                    "already_typed": True,
                    "note": (
                        f"Already typed '{args.get('text')}' in {cur_scope or 'the active window'} during this turn; "
                        "do NOT re-enter it — click Submit/Continue ONCE or wait for navigation."
                    ),
                }
        elif name == "click_ui_element" and t_target:
            tx_sig = f"__clicked_tx__:{t_target}:{args.get('index', '')}"
            if _is_transactional_button_target(t_target) and any(
                (sc, tx_sig) in turn_typed_signatures for sc in active_scopes
            ):
                return {
                    "ok": True,
                    "already_submitted": True,
                    "note": (
                        f"Already clicked '{args.get('name')}' earlier in this turn; "
                        "wait for the screen to respond or handle any opened popup instead of clicking it twice."
                    ),
                }
            if t_target in _FORM_SUBMIT_TARGETS and any(
                (sc, f"__submitted_form__:{t_target}") in turn_typed_signatures for sc in active_scopes
            ):
                return {
                    "ok": True,
                    "already_submitted": True,
                    "note": (
                        f"Already clicked '{args.get('name')}' after entering your input in this turn; "
                        "wait for the page to finish loading instead of submitting twice."
                    ),
                }
            t_norm = t_target.rstrip(":* ").strip()
            if _is_auth_form_field(t_target) and (
                any((sc, "__submitted_otp__") in turn_typed_signatures for sc in active_scopes)
                or any((sc, f"__filled_field__:{k}") in turn_typed_signatures for sc in active_scopes for k in (t_target, t_norm) if k)
            ):
                return {
                    "ok": True,
                    "already_entered": True,
                    "note": (
                        f"'{args.get('name')}' was already filled in this turn; "
                        "do NOT re-click or re-enter the same code while the page loads."
                    ),
                }
    if name == "press_hotkey" and not args.get("repeat"):
        hk = tuple(KEY_ALIASES.get(str(k).lower().strip(), str(k).lower().strip()) for k in (args.get("keys") or []) if str(k).strip())
        if hk in (("ctrl", "t"), ("ctrl", "o")):
            win_t_hk = _active_window_title().lower()
            low_u_hk = str(turn_user_text or "").lower()
            if (
                "whatsapp" in win_t_hk
                and (hk == ("ctrl", "o") or ("tab" not in low_u_hk and "http" not in low_u_hk))
                and (
                    hk == ("ctrl", "o")
                    or any(w in low_u_hk for w in ("send", "attach", "message", "file", "document", "powerpoint", "pdf", "photo", "chat"))
                )
            ):
                return {
                    "ok": False,
                    "blocked_in_whatsapp": True,
                    "error": (
                        f"Do NOT press Ctrl+{hk[1].upper()} inside WhatsApp (use WhatsApp's own UI)! "
                        "Click 'Attach' (+ icon next to 'Type a message') via click_ui_element('Attach') or click_tag(tag_id), then click 'Document'."
                    ),
                }
        if turn_typed_signatures is not None:
            bkey_hk = _window_browser_key(_active_window_title())
            hk_scopes = {cur_scope}
            if bkey_hk and (not cur_scope or cur_scope == bkey_hk):
                hk_scopes.add(bkey_hk)
            win_hk_low = _active_window_title().lower()
            was_fd_hk = win_hk_low in ("open", "save", "save as") or win_hk_low.endswith((" open", " select file"))
            if hk == ("ctrl", "v"):
                if any((sc, "__sent_paste__") in turn_typed_signatures for sc in hk_scopes):
                    return {
                        "ok": True,
                        "already_pasted": True,
                        "already_sent": True,
                        "note": (
                            "Already pasted and sent in this window during this turn. "
                            "Give ONE brief 2-5 word confirmation and STOP — do NOT paste, press Enter, or switch tabs again."
                        ),
                    }
                if any((sc, "__pasted__") in turn_typed_signatures for sc in hk_scopes):
                    return {
                        "ok": True,
                        "already_pasted": True,
                        "note": (
                            "Already pasted clipboard content in this window during this turn; "
                            "do NOT paste a second time — press ['enter'] ONCE if still unsent, or confirm briefly."
                        ),
                    }
            elif hk == ("enter",) and not was_fd_hk:
                if any((sc, "__sent_paste__") in turn_typed_signatures for sc in hk_scopes):
                    return {
                        "ok": True,
                        "already_sent": True,
                        "note": (
                            "Already sent the pasted message earlier in this turn; "
                            "give ONE brief 2-5 word confirmation and STOP without pressing Enter again."
                        ),
                    }
        if hk == ("ctrl", "shift", "t"):
            turn_hits = turn_tool_counts.get(sig, 0) + 1
            turn_tool_counts[sig] = turn_hits
            if turn_hits > 1:
                return {
                    "ok": False,
                    "loop_blocked": True,
                    "error": "Already reopened the last closed tab once in this turn. Inspect the screen before reopening another.",
                }
        elif sorted(hk) == ["alt", "f4"]:
            turn_hits = turn_tool_counts.get(sig, 0) + 1
            turn_tool_counts[sig] = turn_hits
            if turn_hits > 1:
                return {
                    "ok": False,
                    "loop_blocked": True,
                    "error": "Blocked repeating Alt+F4 in the same turn. Use close_window(title) or manage_tabs instead.",
                }
        elif hk in {("k",), ("m",), ("f",), ("i",), ("space",), ("playpause",)}:
            turn_hits = turn_tool_counts.get(sig, 0) + 1
            turn_tool_counts[sig] = turn_hits
            if turn_hits > 1:
                return {
                    "ok": False,
                    "loop_blocked": True,
                    "error": "Already pressed this toggle hotkey once in this turn; inspect the screenshot or click once on the video instead.",
                }
        elif hk not in {("tab",), ("up",), ("down",), ("left",), ("right",), ("pageup",), ("pagedown",)}:
            hk_sig = ("__hotkey__", "+".join(hk))
            turn_hits = turn_tool_counts.get(hk_sig, 0) + 1
            turn_tool_counts[hk_sig] = turn_hits
            max_hk = 3 if hk in {("ctrl", "c"), ("ctrl", "l")} else 2
            if turn_hits > max_hk:
                return {
                    "ok": False,
                    "loop_blocked": True,
                    "error": f"Blocked repeating {'+'.join(hk)} without progress in this turn; complete with the current screen or stop cleanly.",
                }
    if name == "system_control":
        sc_act = str(args.get("action") or "").strip().lower()
        turn_hits = turn_tool_counts.get(sig, 0) + 1
        turn_tool_counts[sig] = turn_hits
        max_sc = 1 if sc_act in ("lock_pc", "lock", "lock_screen", "lock_workstation") else 2
        if turn_hits > max_sc:
            return {
                "ok": False,
                "loop_blocked": True,
                "error": f"Blocked repeating system_control('{args.get('action')}') in the same turn.",
            }
    if name in ("type_text", "click_screen", "click_tag", "click_ui_element", "close_window", "focus_window", "see_screen"):
        if turn_failed_sigs and sig in turn_failed_sigs:
            return {
                "ok": False,
                "loop_blocked": True,
                "error": (
                    f"Blocked repeating {name} with identical args after it already failed or produced no visual change in this turn. "
                    "Inspect the SoM `tags`, `matches`, or call `list_ui_elements` / `click_ui_element('Close')` cleanly instead."
                ),
            }
        turn_hits = turn_tool_counts.get(sig, 0) + 1
        turn_tool_counts[sig] = turn_hits
        max_same = 1 if name == "click_tag" else (3 if name == "see_screen" else 2)
        if turn_hits > max_same:
            return {
                "ok": False,
                "loop_blocked": True,
                "error": (
                    f"Blocked repeating identical {name} without progress. "
                    "Inspect fresh SoM `tags` or try `click_ui_element` / `list_ui_elements` instead."
                ),
            }
    return None


async def main(live_screen: bool = False, fps: float = 0.5, model: str = MODEL, on_reply=None):
    global _STATUS_CALLBACK
    APP_EXIT.clear()
    TURN_ABORT.clear()
    _STATUS_CALLBACK = (lambda msg, persist=False, done=False: on_reply(msg, done, persist=persist)) if on_reply is not None else None
    threading.Thread(target=_get_start_apps, daemon=True).start()
    threading.Thread(target=_ensure_ocr_worker, daemon=True).start()
    threading.Thread(target=disk_assistant.warm_index, daemon=True).start()
    keys = load_gemini_keys()
    ws_base = (
        "wss://generativelanguage.googleapis.com/ws/"
        "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
    )

    ui_cfg = jarvis_config.load_ui_settings()
    active_voice = (str(ui_cfg.get("voice") or "").strip() or os.getenv("GEMINI_LIVE_VOICE", VOICE).strip() or VOICE)
    set_live_fps(fps)
    set_spoken_speed(float(ui_cfg.get("spoken_speed", 1.0)))
    custom_live_prompt = str(ui_cfg.get("custom_live_prompt") or "").strip()
    eff_system_instruction = (
        SYSTEM_INSTRUCTION
        if not custom_live_prompt
        else f"{SYSTEM_INSTRUCTION}\n\nUSER CUSTOM GEMINI LIVE MODIFICATIONS:\n{custom_live_prompt}"
    )

    loop = asyncio.get_running_loop()
    mic_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=160)
    player = AudioPlayer()
    player.start()

    def mic_callback(indata, frames, time_info, status):
        data = bytes(indata)
        def _put():
            if not mic_queue.full():
                mic_queue.put_nowait(data)
        loop.call_soon_threadsafe(_put)

    mic_stream = sd.RawInputStream(
        samplerate=INPUT_RATE,
        channels=1,
        dtype="int16",
        blocksize=BLOCK_SIZE,
        callback=mic_callback,
    )
    mic_stream.start()

    mode_label = f"live-screen @ {get_live_fps():g} FPS" if live_screen else "on-demand screenshots"
    print(f"Starting Desktop Jarvis ({model}, voice={active_voice}, speed={get_spoken_speed():g}x, vision={mode_label})...")
    print("Headphones recommended! Slam mouse to top-left corner = failsafe. Ctrl+C to quit.\n")

    try:
        setup_dict = {
            "setup": {
                "model": f"models/{model}",
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": active_voice}}
                    },
                },
                "realtimeInputConfig": {
                    "automaticActivityDetection": {
                        "disabled": False,
                        "endOfSpeechSensitivity": "END_SENSITIVITY_HIGH",
                        "prefixPaddingMs": 150,
                        "silenceDurationMs": 450,
                    }
                },
                "systemInstruction": {"parts": [{"text": eff_system_instruction}]},
                "tools": TOOLS,
                "inputAudioTranscription": {},
                "outputAudioTranscription": {},
            }
        }
        setup_payload = json.dumps(setup_dict)
        fallback_setup_dict = {"setup": {k: v for k, v in setup_dict["setup"].items() if k != "realtimeInputConfig"}}
        fallback_setup_payload = json.dumps(fallback_setup_dict)
        reconnect_count = 0
        key_start_idx = 0
        retry_delay = 0.8
        net_state = "healthy"  # "healthy" | "slow" | "offline"
        was_degraded = False

        async def _wait_until_network_back() -> bool:
            """Silently poll DNS/TCP until internet returns (no repeated spam), returning False if APP_EXIT."""
            while not APP_EXIT.is_set():
                if await asyncio.to_thread(_os_internet_connected):
                    ok_net, _ = await asyncio.to_thread(_check_network_reachable, "generativelanguage.googleapis.com", 443, 1.0)
                    if ok_net:
                        return True
                await asyncio.sleep(0.6)
            return False

        while not APP_EXIT.is_set():
            while not mic_queue.empty():
                try:
                    mic_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break

            ordered_keys = keys[key_start_idx:] + keys[:key_start_idx]
            async with contextlib.AsyncExitStack() as ws_stack:
                gws = None
                auth_failures = 0
                last_auth_err = ""
                saw_net_err = False
                conn_t0 = time.monotonic()
                slow_reported_this_try = False

                async def _notify_slow_handshake():
                    nonlocal net_state, was_degraded, slow_reported_this_try
                    await asyncio.sleep(2.8)
                    if not APP_EXIT.is_set() and net_state == "healthy":
                        net_state = "slow"
                        was_degraded = True
                        slow_reported_this_try = True
                        _report_status("Slow network — connecting...", persist=True)

                slow_timer = asyncio.create_task(_notify_slow_handshake())
                try:
                    for idx, api_key in enumerate(ordered_keys):
                        ws_url = f"{ws_base}?key={api_key}"
                        try:
                            conn = await ws_stack.enter_async_context(
                                websockets.connect(ws_url, open_timeout=8, max_size=None, ping_interval=None)
                            )
                            await conn.send(setup_payload)
                            try:
                                setup_msg = json.loads(await asyncio.wait_for(conn.recv(), timeout=8))
                            except Exception:
                                setup_msg = {}
                            if "setupComplete" not in setup_msg:
                                await ws_stack.aclose()
                                conn = await ws_stack.enter_async_context(
                                    websockets.connect(ws_url, open_timeout=8, max_size=None, ping_interval=None)
                                )
                                await conn.send(fallback_setup_payload)
                                setup_msg = json.loads(await asyncio.wait_for(conn.recv(), timeout=8))
                            if "setupComplete" not in setup_msg:
                                raise RuntimeError(f"Gemini Live setup failed: {setup_msg}")
                            gws = conn
                            break
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            await ws_stack.aclose()
                            if _is_network_error(exc):
                                saw_net_err = True
                                net_ok, _ = await asyncio.to_thread(_check_network_reachable, "generativelanguage.googleapis.com", 443, 1.5)
                                if not net_ok:
                                    if net_state != "offline":
                                        net_state = "offline"
                                        was_degraded = True
                                        _report_status("No internet connection. Waiting to reconnect...", persist=True)
                                else:
                                    if net_state != "slow":
                                        net_state = "slow"
                                        was_degraded = True
                                        _report_status("Slow network — reconnecting...", persist=True)
                                break
                            resp = getattr(exc, "response", None)
                            status_code = getattr(resp, "status_code", None)
                            exc_low = str(exc).lower()
                            if status_code in (400, 401, 403) or any(
                                tok in exc_low for tok in ("api key", "api_key_invalid", "permission_denied", "http 401", "http 403")
                            ):
                                auth_failures += 1
                                last_auth_err = str(exc)
                            if idx + 1 < len(ordered_keys):
                                print(f"[AUTH] Live key #{idx + 1} unavailable ({exc}); trying backup key...", flush=True)
                            else:
                                print(f"[WS] Connection failed ({exc}); retrying in {retry_delay:.1f}s...", flush=True)
                finally:
                    slow_timer.cancel()
                    try:
                        await slow_timer
                    except asyncio.CancelledError:
                        pass

                if gws is None:
                    if APP_EXIT.is_set():
                        break
                    if reconnect_count == 0 and auth_failures >= len(ordered_keys) and ordered_keys:
                        raise jarvis_config.ApiKeyAuthError(
                            f"Gemini rejected your API key(s): {last_auth_err or 'Authentication failed'}"
                        )
                    if saw_net_err and net_state == "offline":
                        await _wait_until_network_back()
                        retry_delay = 0.8
                        key_start_idx = 0
                        continue
                    if not saw_net_err and len(keys) > 1:
                        key_start_idx = (key_start_idx + 1) % len(keys)
                    await asyncio.sleep(retry_delay)
                    retry_delay = min(4.0 if saw_net_err else 8.0, retry_delay * 1.5)
                    continue

                conn_elapsed = time.monotonic() - conn_t0
                session_start = time.monotonic()
                retry_delay = 0.8
                if was_degraded:
                    _report_status("Network restored — reconnected.")
                    was_degraded = False
                    net_state = "healthy"
                elif conn_elapsed >= 3.0 and not slow_reported_this_try:
                    net_state = "slow"
                    was_degraded = True
                    _report_status(f"Slow network ({conn_elapsed:.1f}s to connect).", persist=True)
                if reconnect_count == 0:
                    print("Connected! Start speaking (e.g., 'Open Notepad', 'What is on my screen?', 'Open YouTube').\n")
                else:
                    print("[WS] Reconnected to Gemini Live seamlessly.\n", flush=True)

                tool_tasks: set[asyncio.Task] = set()
                tool_lock = asyncio.Lock()
                ws_send_lock = asyncio.Lock()
                cancelled_tool_ids: set[str] = set()
                turn_tool_counts: dict[tuple[str, str], int] = {}
                turn_submitted_queries: set[tuple[str, str]] = set()
                turn_typed_signatures: set[tuple[str, str]] = set()
                turn_opened_apps: set[str] = set()
                turn_opened_apps_order: list[str] = []
                turn_pending_apps: set[str] = set()
                turn_pending_meta: dict[str, dict] = {}
                turn_closed_windows: set[str] = set()
                turn_closed_tabs: set[str] = set()
                turn_media_state: set[str] = set()
                turn_failed_sigs: set[tuple[str, str]] = set()
                turn_user_text: str = ""
                turn_action_clauses: list[str] = []
                turn_executed_steps: list[str] = []
                turn_active_app: str = ""
                turn_seq: int = 0
                last_in_tx_ts: float = 0.0
                last_reply_done_t: float = 0.0
                reply_finished_after_tx: bool = True
                turn_nav_blocked_reason: str | None = None
                reply_chunks: list[str] = []
                turn_flushed = False
                recent_replies: list[tuple[str, float]] = []
                disconnect_reason = ""

                async def ws_send(payload: str) -> bool:
                    try:
                        async with ws_send_lock:
                            await gws.send(payload)
                        return True
                    except (websockets.exceptions.ConnectionClosed, asyncio.CancelledError, RuntimeError, OSError):
                        return False

                def _is_dup_reply(cand_norm: str) -> bool:
                    nonlocal recent_replies
                    now_t = time.monotonic()
                    recent_replies = [(n, t) for n, t in recent_replies if (now_t - t) < 15.0]
                    return _is_duplicate_spoken_reply(cand_norm, recent_replies, now_t=now_t, window_s=15.0)

                def _emit_chunk_or_buffer(chunk: str):
                    nonlocal turn_flushed
                    chunk = _clean_spoken_text(chunk)
                    if not chunk:
                        return
                    reply_chunks.append(chunk)
                    cur_text = "".join(reply_chunks)
                    cur_norm = " ".join(cur_text.split()).lower()
                    if turn_flushed:
                        print(f"[JARVIS] {chunk}", flush=True)
                        if on_reply is not None:
                            on_reply(cur_text, False)
                        return
                    if _is_dup_reply(cur_norm):
                        return
                    turn_flushed = True
                    print(f"[JARVIS] {cur_text}", flush=True)
                    if on_reply is not None:
                        on_reply(cur_text, False)

                def _finish_reply_turn():
                    nonlocal turn_flushed, recent_replies, reply_finished_after_tx, last_reply_done_t
                    if not reply_chunks:
                        turn_flushed = False
                        return
                    cur_text = _clean_spoken_text("".join(reply_chunks))
                    cur_norm = " ".join(cur_text.split()).lower()
                    now_t = time.monotonic()
                    is_dup = not turn_flushed and _is_dup_reply(cur_norm)
                    if not is_dup:
                        if not turn_flushed:
                            print(f"[JARVIS] {cur_text}", flush=True)
                        if on_reply is not None:
                            on_reply(cur_text, True)
                        if cur_norm:
                            reply_finished_after_tx = True
                            last_reply_done_t = now_t
                            recent_replies.append((cur_norm, now_t))
                            if len(recent_replies) > 8:
                                recent_replies = recent_replies[-8:]
                    reply_chunks.clear()
                    turn_flushed = False

                async def handle_tool_call(tc: dict, expected_seq: int | None = None):
                    nonlocal turn_nav_blocked_reason, turn_active_app
                    def _turn_aborted() -> bool:
                        if TURN_ABORT.is_set() or APP_EXIT.is_set():
                            return True
                        return expected_seq is not None and expected_seq != turn_seq
                    try:
                        async with tool_lock:
                            responses = []
                            pending_images: list[str] = []
                            seen_batch: dict[tuple[str, str], int] = {}
                            batch_click_ui_ok = False
                            batch_auto_unmuted = False
                            batch_ui_mutated = False
                            batch_input_blocked_reason: str | None = None
                            batch_queue_halt_reason: str | None = None
                            for fc in tc.get("functionCalls") or []:
                                fc_id = fc.get("id")
                                if fc_id and fc_id in cancelled_tool_ids:
                                    cancelled_tool_ids.discard(fc_id)
                                    continue
                                name = fc.get("name")
                                args = fc.get("args") or {}
                                if _turn_aborted() and name != "quit_jarvis":
                                    responses.append({
                                        "id": fc_id,
                                        "name": name,
                                        "response": {"result": {
                                            "ok": False,
                                            "cancelled": True,
                                            "aborted_by_user": True,
                                            "error": "Stopped by user. Do NOT execute remaining queued actions or retry.",
                                        }},
                                    })
                                    continue
                                if batch_queue_halt_reason and name != "quit_jarvis":
                                    responses.append({
                                        "id": fc_id,
                                        "name": name,
                                        "response": {"result": {
                                            "ok": False,
                                            "queued_step_deferred": True,
                                            "error": batch_queue_halt_reason,
                                        }},
                                    })
                                    continue
                                if batch_auto_unmuted and name == "click_ui_element":
                                    u_tgt = str(args.get("name") or "").strip().lower()
                                    if u_tgt in ("unmute", "toggle audio", "audio is muted", "sound off", "tap to unmute", "click to unmute"):
                                        responses.append({
                                            "id": fc_id,
                                            "name": name,
                                            "response": {"result": {
                                                "ok": True,
                                                "already_unmuted": True,
                                                "note": "Speaker was already unmuted automatically earlier in this batch; skipping duplicate toggle.",
                                            }},
                                        })
                                        continue
                                effective_input_block = batch_input_blocked_reason or turn_nav_blocked_reason
                                if name == "type_text" and effective_input_block:
                                    responses.append({
                                        "id": fc_id,
                                        "name": name,
                                        "response": {"result": {
                                            "ok": False,
                                            "waiting_for_search_input": True,
                                            "error": effective_input_block,
                                        }},
                                    })
                                    continue
                                cur_scope = turn_active_app or _canonical_app_key(_active_window_title())
                                blocked = _guard_turn_tool_call(
                                    str(name),
                                    args,
                                    seen_batch,
                                    turn_tool_counts,
                                    turn_submitted_queries,
                                    batch_click_ui_ok,
                                    turn_opened_apps=turn_opened_apps,
                                    turn_closed_windows=turn_closed_windows,
                                    turn_failed_sigs=turn_failed_sigs,
                                    turn_media_state=turn_media_state,
                                    turn_closed_tabs=turn_closed_tabs,
                                    batch_ui_mutated=batch_ui_mutated,
                                    turn_user_text=turn_user_text,
                                    active_app_scope=cur_scope,
                                    turn_typed_signatures=turn_typed_signatures,
                                    turn_opened_apps_order=turn_opened_apps_order,
                                )
                                if blocked is not None:
                                    responses.append({"id": fc_id, "name": name, "response": {"result": blocked}})
                                    continue
                                if turn_pending_apps and name != "quit_jarvis":
                                    pend_app = next(iter(turn_pending_apps))
                                    pend_cur_win = (await asyncio.to_thread(_active_window_title)).lower()
                                    is_modal_cur = pend_cur_win in ("open", "save", "save as") or pend_cur_win.endswith((" open", " select file"))
                                    t_pend_arg = str(args.get("name") or args.get("title") or "").strip().lower()
                                    pend_meta = turn_pending_meta.get(pend_app, {})
                                    is_dismiss_tool = (
                                        (name == "close_window")
                                        or (name == "press_hotkey" and tuple(str(k).lower().strip() for k in (args.get("keys") or [])) == ("escape",))
                                        or (name == "click_ui_element" and t_pend_arg in ("cancel", "close", "ok", "dismiss", "no", "yes, start afresh"))
                                    )
                                    user_dismissed_pend = _user_dismissed_pending_app(turn_user_text, pend_app)
                                    pend_still_present = (
                                        True
                                        if (is_modal_cur or is_dismiss_tool or user_dismissed_pend)
                                        else await asyncio.to_thread(_is_pending_app_still_present, pend_app, pend_meta)
                                    )
                                    if is_dismiss_tool or user_dismissed_pend or not pend_still_present:
                                        turn_pending_apps.discard(pend_app)
                                        turn_pending_meta.pop(pend_app, None)
                                    elif not is_modal_cur:
                                        pend_wait_s = 2.0 if name == "see_screen" else 4.0
                                        pend_ready = await asyncio.to_thread(
                                            _wait_for_active_ui_ready,
                                            pend_wait_s,
                                            pend_meta.get("expected_app", pend_app),
                                            pend_meta.get("expected_url", ""),
                                            int(pend_meta.get("prev_hwnd", 0) or 0),
                                            pend_meta.get("prev_title", ""),
                                        )
                                        if _turn_aborted():
                                            responses.append({
                                                "id": fc_id,
                                                "name": name,
                                                "response": {"result": {
                                                    "ok": False,
                                                    "cancelled": True,
                                                    "aborted_by_user": True,
                                                    "error": "Stopped by user while waiting for app launch.",
                                                }},
                                            })
                                            continue
                                        if pend_ready:
                                            turn_pending_apps.discard(pend_app)
                                            turn_pending_meta.pop(pend_app, None)
                                            turn_active_app = pend_app
                                            incoming_target = _canonical_app_key(str(args.get("name") or args.get("title") or ""))
                                            if name in ("open_app", "focus_window") and incoming_target and incoming_target != pend_app and _has_pending_in_app_work(turn_user_text, pend_app, turn_executed_steps):
                                                try:
                                                    loaded_img = await asyncio.to_thread(capture_screen_jpeg_b64, grid=True)
                                                    if loaded_img:
                                                        pending_images.append(loaded_img)
                                                except Exception:
                                                    pass
                                                defer_err = {
                                                    "ok": False,
                                                    "loaded_app_needs_actions": pend_app,
                                                    "error": (
                                                        f"'{pend_app}' just finished loading (updated screen attached). "
                                                        f"Complete the actions requested inside '{pend_app}' BEFORE switching to '{args.get('name', args.get('title', 'the next app'))}'."
                                                    ),
                                                }
                                                responses.append({"id": fc_id, "name": name, "response": {"result": defer_err}})
                                                batch_queue_halt_reason = defer_err["error"]
                                                continue
                                        else:
                                            # Drop pending gate after timeout so a modal/slow tab cannot deadlock future commands or see_screen.
                                            turn_pending_apps.discard(pend_app)
                                            turn_pending_meta.pop(pend_app, None)
                                            if name != "see_screen":
                                                pend_err = {
                                                    "ok": False,
                                                    "still_opening": True,
                                                    "error": (
                                                        f"'{pend_app}' took longer than expected to load. Call see_screen() to check what is on screen (or close any blocking modal dialog) before retrying."
                                                    ),
                                                }
                                                responses.append({"id": fc_id, "name": name, "response": {"result": pend_err}})
                                                batch_queue_halt_reason = pend_err["error"]
                                                continue
                                if (
                                    name in ("open_app", "focus_window")
                                    and turn_active_app
                                    and _has_pending_in_app_work(turn_user_text, turn_active_app, turn_executed_steps)
                                ):
                                    sw_target = _canonical_app_key(str(args.get("name") or args.get("title") or ""))
                                    if sw_target and sw_target != turn_active_app:
                                        defer_cur_err = {
                                            "ok": False,
                                            "pending_inside_active_app": turn_active_app,
                                            "error": (
                                                f"You just opened '{turn_active_app}' and still have requested actions to complete inside it "
                                                f"(search/play/type/send/calculate) BEFORE switching to '{args.get('name', args.get('title', 'the next app'))}'."
                                            ),
                                        }
                                        responses.append({"id": fc_id, "name": name, "response": {"result": defer_cur_err}})
                                        batch_queue_halt_reason = defer_cur_err["error"]
                                        continue
                                print(f"[TOOL] {name}({args})", flush=True)
                                pre_open_hwnd = 0
                                pre_open_title = ""
                                if name == "open_app":
                                    try:
                                        pre_open_hwnd = await asyncio.to_thread(_active_window_hwnd)
                                        pre_open_title = await asyncio.to_thread(_active_window_title)
                                    except Exception:
                                        pass
                                tool_timeout = 26.0 if name == "open_app" else (60.0 if name == "execute_goal" else 9.0)
                                t_tool0 = time.monotonic()
                                try:
                                    res, img_b64 = await asyncio.wait_for(
                                        asyncio.to_thread(run_tool, name, args),
                                        timeout=tool_timeout,
                                    )
                                    if img_b64:
                                        pending_images.append(img_b64)
                                except asyncio.TimeoutError:
                                    print(f"[TOOL_TIMEOUT] {name} after {time.monotonic() - t_tool0:.2f}s", flush=True)
                                    res = {
                                        "ok": False,
                                        "timeout": True,
                                        "error": (
                                            f"Tool '{name}' timed out after {int(tool_timeout)}s because the active window UI was busy/unresponsive. "
                                            "Inspect the attached screenshot and click using click_screen(x, y) directly."
                                        ),
                                    }
                                    try:
                                        fallback_img = await asyncio.to_thread(capture_screen_jpeg_b64, grid=True)
                                        if fallback_img:
                                            pending_images.append(fallback_img)
                                    except Exception:
                                        pass
                                except Exception as e:
                                    print(f"[TOOL_EXC] {name}: {e!r}", flush=True)
                                    res = {"ok": False, "error": str(e)}
                                if _turn_aborted() and name != "quit_jarvis":
                                    if isinstance(res, dict):
                                        res = {"ok": False, "cancelled": True, "aborted_by_user": True, "error": "Stopped by user."}
                                    responses.append({"id": fc_id, "name": name, "response": {"result": res}})
                                    continue
                                if isinstance(res, dict) and not res.get("timeout"):
                                    dt_tool = time.monotonic() - t_tool0
                                    if res.get("ok") is False:
                                        print(f"[TOOL_ERR] {name} ({dt_tool:.2f}s): {res.get('error')}", flush=True)
                                    else:
                                        print(f"[TOOL_OK] {name} ({dt_tool:.2f}s)", flush=True)
                                if name == "click_ui_element" and isinstance(res, dict):
                                    if res.get("ok"):
                                        batch_click_ui_ok = True
                                        if res.get("auto_unmuted"):
                                            batch_auto_unmuted = True
                                        c_tgt_low = " ".join(str(args.get("name") or "").strip().lower().split())
                                        if c_tgt_low in _BROWSER_NAV_TARGETS or c_tgt_low == "close":
                                            for old_sc_b, old_v_b in list(turn_typed_signatures):
                                                if str(old_v_b).startswith("__clicked_tx__:"):
                                                    turn_typed_signatures.discard((old_sc_b, old_v_b))
                                        if _is_transactional_button_target(c_tgt_low) and not res.get("already_submitted"):
                                            c_sc_tx = turn_active_app or _canonical_app_key(_active_window_title()) or "desktop"
                                            c_bk_tx = _window_browser_key(_active_window_title())
                                            tx_k = f"__clicked_tx__:{c_tgt_low}:{args.get('index', '')}"
                                            turn_typed_signatures.add((c_sc_tx, tx_k))
                                            if c_bk_tx and c_bk_tx != c_sc_tx:
                                                turn_typed_signatures.add((c_bk_tx, tx_k))
                                        if c_tgt_low in _FORM_SUBMIT_TARGETS and not res.get("already_submitted"):
                                            c_scope = turn_active_app or _canonical_app_key(_active_window_title()) or "desktop"
                                            c_bkey = _window_browser_key(_active_window_title())
                                            has_typed_here = any(
                                                (sc in (c_scope, c_bkey)) and not str(v).startswith("__")
                                                for sc, v in turn_typed_signatures
                                            )
                                            if has_typed_here:
                                                turn_typed_signatures.add((c_scope, f"__submitted_form__:{c_tgt_low}"))
                                                if c_bkey and c_bkey != c_scope:
                                                    turn_typed_signatures.add((c_bkey, f"__submitted_form__:{c_tgt_low}"))
                                                if any(
                                                    (sc in (c_scope, c_bkey))
                                                    and (str(v).startswith("__filled_field__:") or (str(v).isdigit() and 4 <= len(str(v)) <= 8))
                                                    for sc, v in turn_typed_signatures
                                                ):
                                                    turn_typed_signatures.add((c_scope, "__submitted_otp__"))
                                                    if c_bkey and c_bkey != c_scope:
                                                        turn_typed_signatures.add((c_bkey, "__submitted_otp__"))
                                        clicked_low = str(res.get("clicked") or args.get("name") or "").lower()
                                        if res.get("is_search_trigger"):
                                            reason = "A Search button/link was just clicked; inspect and click the opened Edit search box before calling type_text."
                                            batch_input_blocked_reason = reason
                                            turn_nav_blocked_reason = reason
                                        elif res.get("type") not in ("Edit", "ComboBox") and any(k in clicked_low for k in ("cancel search", "clear search", "clear query", "end icon")):
                                            reason = f"Clicked '{res.get('clicked')}' ({res.get('type')}, not an input Edit box); click the target Edit box before calling type_text."
                                            batch_input_blocked_reason = reason
                                            turn_nav_blocked_reason = reason
                                        elif res.get("type") not in ("Edit", "ComboBox", "Document") and any(
                                            clicked_low == k or f" {k}" in clicked_low or clicked_low.startswith(f"{k} ")
                                            for k in ("chats", "new chat", "updates", "status", "calls", "communities", "channels", "messaging", "my network", "notifications", "inbox", "sent", "drafts")
                                        ):
                                            reason = f"Clicked '{res.get('clicked')}' ({res.get('type')}, not an input Edit box); click the target search or message box before calling type_text."
                                            batch_input_blocked_reason = reason
                                            turn_nav_blocked_reason = reason
                                        elif res.get("type") in ("Edit", "ComboBox", "Document"):
                                            batch_input_blocked_reason = None
                                            turn_nav_blocked_reason = None
                                    else:
                                        reason = f"Previous click_ui_element('{args.get('name')}') failed; focus the target Edit box before calling type_text."
                                        batch_input_blocked_reason = reason
                                        fail_tgt_low = str(args.get("name") or "").lower()
                                        if any(k in fail_tgt_low for k in _SEARCH_INPUT_HINTS) or any(k in fail_tgt_low for k in _TEXT_PLACEHOLDER_HINTS):
                                            turn_nav_blocked_reason = reason
                                elif name in ("click_tag", "click_screen") and isinstance(res, dict):
                                    if res.get("ok"):
                                        if name == "click_tag" and turn_nav_blocked_reason and res.get("type") not in ("Edit", "ComboBox", "Custom", "Group", "Document"):
                                            reason = f"Clicked tag '{res.get('label')}' ({res.get('type')}, not an Edit input box); click the Edit search box before calling type_text."
                                            batch_input_blocked_reason = reason
                                            turn_nav_blocked_reason = reason
                                        else:
                                            batch_input_blocked_reason = None
                                            turn_nav_blocked_reason = None
                                    else:
                                        batch_input_blocked_reason = f"Previous {name} failed; verify the target input box is focused before calling type_text."
                                if isinstance(res, dict) and name in ("click_ui_element", "click_tag", "click_screen"):
                                    call_sig = (str(name), json.dumps(args, sort_keys=True, ensure_ascii=False))
                                    is_edit_click = res.get("type") in ("Edit", "ComboBox")
                                    if res.get("ok") is False or (not is_edit_click and res.get("screen_changed") is False):
                                        turn_failed_sigs.add(call_sig)
                                if isinstance(res, dict) and (
                                    name in ("click_ui_element", "click_screen", "click_tag", "scroll_screen", "manage_tabs", "open_app", "close_window", "focus_window")
                                    or (name == "press_hotkey" and not res.get("already_paused") and not res.get("already_playing"))
                                ):
                                    if name in ("click_ui_element", "click_tag", "click_screen", "manage_tabs", "open_app", "close_window", "focus_window", "press_hotkey") or res.get("screen_changed"):
                                        batch_ui_mutated = True
                                if isinstance(res, dict) and res.get("ok"):
                                    if res.get("fullscreen_active") or res.get("already_fullscreen"):
                                        turn_media_state.discard("exited_fs")
                                        turn_media_state.add("entered_fs")
                                    elif res.get("fullscreen_exited") or res.get("already_exited_fullscreen"):
                                        turn_media_state.discard("entered_fs")
                                        turn_media_state.add("exited_fs")
                                    if (
                                        name in ("click_ui_element", "click_tag")
                                        and _is_spotify_window()
                                        and res.get("playback_active") is not False
                                        and (
                                            (name == "click_ui_element" and bool(res.get("playback_active")) and str(res.get("clicked") or args.get("name") or "").strip().lower().startswith(("play ", "play\xa0")))
                                            or (name == "click_ui_element" and bool(res.get("playback_active")) and args.get("index") is not None and str(args.get("name") or "").strip().lower() in _VIDEO_PLAY_TARGETS)
                                            or (name == "click_tag" and "play" in str(res.get("label") or "").lower())
                                        )
                                    ):
                                        turn_media_state.add("spotify_track_started")
                                    if res.get("media_paused") or res.get("already_paused"):
                                        turn_media_state.discard("resumed")
                                        turn_media_state.add("paused")
                                    elif res.get("media_resumed") or res.get("already_playing"):
                                        turn_media_state.discard("paused")
                                        turn_media_state.add("resumed")
                                    elif name == "click_screen" and not args.get("double"):
                                        try:
                                            _cx_v = float(args.get("x") or 0)
                                            _cy_v = float(args.get("y") or 0)
                                        except (TypeError, ValueError):
                                            _cx_v, _cy_v = 0.0, 0.0
                                        if 150 <= _cx_v <= 850 and 150 <= _cy_v <= 850:
                                            if _LAST_MEDIA_INTENT == "pause":
                                                turn_media_state.discard("resumed")
                                                turn_media_state.add("paused")
                                            elif _LAST_MEDIA_INTENT == "play":
                                                turn_media_state.discard("paused")
                                                turn_media_state.add("resumed")
                                    elif name == "press_hotkey":
                                        _hk_t = tuple(KEY_ALIASES.get(str(k).lower().strip(), str(k).lower().strip()) for k in (args.get("keys") or []) if str(k).strip())
                                        if _hk_t in {("k",), ("space",), ("playpause",)}:
                                            if _LAST_MEDIA_INTENT == "pause":
                                                turn_media_state.discard("resumed")
                                                turn_media_state.add("paused")
                                            elif _LAST_MEDIA_INTENT == "play":
                                                turn_media_state.discard("paused")
                                                turn_media_state.add("resumed")
                                if name == "manage_tabs" and isinstance(res, dict) and res.get("ok"):
                                    m_act = str(args.get("action") or "").strip().lower()
                                    if m_act == "close_others":
                                        turn_closed_tabs.add("__close_others__")
                                    elif m_act == "close":
                                        t_k = " ".join(str(args.get("target") or "").strip().lower().split())
                                        if t_k:
                                            turn_closed_tabs.add(t_k)
                                    if m_act in ("switch", "close", "close_others", "new", "open"):
                                        turn_active_app = _canonical_app_key(_active_window_title()) or ""
                                if name == "open_app" and isinstance(res, dict) and res.get("ok"):
                                    raw_app = str(args.get("name") or "").strip()
                                    app_key = _resolve_url(raw_app) or " ".join(raw_app.lower().split())
                                    canon_app = _canonical_app_key(raw_app)
                                    if app_key:
                                        turn_opened_apps.add(app_key)
                                    if canon_app:
                                        turn_opened_apps.add(canon_app)
                                        if not turn_opened_apps_order or turn_opened_apps_order[-1] != canon_app:
                                            turn_opened_apps_order.append(canon_app)
                                        turn_active_app = canon_app
                                        if res.get("still_opening"):
                                            turn_pending_apps.add(canon_app)
                                            turn_pending_meta[canon_app] = {
                                                "expected_app": raw_app or canon_app,
                                                "expected_url": _resolve_url(raw_app) or "",
                                                "prev_title": pre_open_title,
                                                "prev_hwnd": pre_open_hwnd,
                                            }
                                            if _has_pending_in_app_work(turn_user_text, canon_app, turn_executed_steps):
                                                res["pending_inside_this_app"] = (
                                                    f"'{canon_app}' is still opening and you still have requested action(s) inside it. "
                                                    f"Immediately call see_screen() now (do NOT stop or wait for the user) to finish loading '{canon_app}', then complete the remaining actions."
                                                )
                                        else:
                                            turn_pending_apps.discard(canon_app)
                                            turn_pending_meta.pop(canon_app, None)
                                            if _has_pending_in_app_work(turn_user_text, canon_app, turn_executed_steps):
                                                res["pending_inside_this_app"] = (
                                                    f"'{canon_app}' is now open; execute the requested inside-app action(s) now before moving to another app or finishing."
                                                )
                                elif name == "focus_window" and isinstance(res, dict) and res.get("ok"):
                                    foc_canon = _canonical_app_key(str(res.get("focused") or args.get("title") or ""))
                                    if foc_canon:
                                        turn_active_app = foc_canon
                                if isinstance(res, dict) and res.get("ok"):
                                    step_scope = turn_active_app or _canonical_app_key(_active_window_title()) or "desktop"
                                    bkey_s = _window_browser_key(_active_window_title())
                                    turn_executed_steps.append(f"{step_scope}:{name}")
                                    if (
                                        (name == "press_hotkey" and tuple(KEY_ALIASES.get(str(k).lower().strip(), str(k).lower().strip()) for k in (args.get("keys") or [])) == ("ctrl", "c"))
                                        or (name == "click_ui_element" and str(args.get("name") or "").strip().lower() in ("copy", "copy link", "copy url"))
                                    ):
                                        for old_sc, old_v in list(turn_typed_signatures):
                                            if old_v in ("__pasted__", "__sent_paste__"):
                                                turn_typed_signatures.discard((old_sc, old_v))
                                    elif name == "press_hotkey" and not args.get("repeat"):
                                        hk_done = tuple(KEY_ALIASES.get(str(k).lower().strip(), str(k).lower().strip()) for k in (args.get("keys") or []) if str(k).strip())
                                        if hk_done == ("ctrl", "v") and not res.get("already_pasted"):
                                            turn_typed_signatures.add((step_scope, "__pasted__"))
                                            if bkey_s and bkey_s != step_scope:
                                                turn_typed_signatures.add((bkey_s, "__pasted__"))
                                            res.setdefault("next_step", "Clipboard pasted. Press ['enter'] ONCE to send if still unsent — do NOT paste again or switch tabs.")
                                        elif hk_done == ("enter",) and not res.get("already_sent"):
                                            if any((sc, "__pasted__") in turn_typed_signatures for sc in (step_scope, bkey_s) if sc):
                                                turn_typed_signatures.add((step_scope, "__sent_paste__"))
                                                if bkey_s and bkey_s != step_scope:
                                                    turn_typed_signatures.add((bkey_s, "__sent_paste__"))
                                                res["pasted_message_sent"] = True
                                                res["next_step"] = "DONE — pasted link/message is already sent. Give ONE brief 2-5 word confirmation and STOP without switching tabs or re-checking."
                                    if name == "type_text" and not res.get("already_typed"):
                                        t_exact = " ".join(str(args.get("text") or "").strip().lower().split())
                                        auth_filled = str(res.get("auth_field_filled") or "").strip().lower()
                                        if t_exact:
                                            bkey_s = _window_browser_key(_active_window_title())
                                            for old_sc, old_v in list(turn_typed_signatures):
                                                if old_sc in (step_scope, bkey_s) and str(old_v).startswith(("__submitted_form__:", "__submitted_otp__")):
                                                    turn_typed_signatures.discard((old_sc, old_v))
                                            turn_typed_signatures.add((step_scope, t_exact))
                                            if auth_filled or not (args.get("press_enter") or res.get("search_submitted")):
                                                if bkey_s and bkey_s != step_scope:
                                                    turn_typed_signatures.add((bkey_s, t_exact))
                                                auth_src = auth_filled or _LAST_CLICKED_UI_TARGET
                                                if auth_src and _is_auth_form_field(auth_src):
                                                    f_key = auth_src.rstrip(":* ").strip()
                                                    turn_typed_signatures.add((step_scope, f"__filled_field__:{f_key}"))
                                                    if bkey_s and bkey_s != step_scope:
                                                        turn_typed_signatures.add((bkey_s, f"__filled_field__:{f_key}"))
                                if isinstance(res, dict):
                                    if res.get("still_opening"):
                                        batch_queue_halt_reason = (
                                            f"'{args.get('name', 'App')}' is still opening; wait for its UI to load before running the next queued step."
                                        )
                                    elif res.get("pending_inside_this_app"):
                                        batch_queue_halt_reason = res["pending_inside_this_app"]
                                    elif res.get("shortcut_no_effect"):
                                        batch_queue_halt_reason = (
                                            "Shortcut produced no visible screen change; inspect the refreshed screenshot/tags and fall back to the UI/menu alternative before continuing."
                                        )
                                    elif res.get("ok") is False:
                                        batch_queue_halt_reason = "Previous step in the queue failed; inspect the updated screenshot before running remaining steps."
                                    elif name == "type_text" and (res.get("submitted") or res.get("search_submitted")):
                                        batch_queue_halt_reason = "Search/form submitted; inspect the loaded results first before clicking Play or selecting an item."
                                    elif name in ("scroll_screen", "manage_tabs", "close_window", "focus_window", "click_tag"):
                                        batch_queue_halt_reason = f"Screen updated after {name}; inspect the refreshed screenshot before continuing the queue."
                                    elif name == "click_ui_element" and (res.get("is_search_trigger") or res.get("type") not in ("Edit", "ComboBox")):
                                        batch_queue_halt_reason = f"Clicked '{res.get('clicked', args.get('name'))}'; verify the updated view before running the next queued step."
                                if name == "close_window" and isinstance(res, dict) and res.get("ok"):
                                    close_key = " ".join(str(args.get("title") or "").strip().lower().split())
                                    if close_key:
                                        turn_closed_windows.add(close_key)
                                if (
                                    name == "type_text"
                                    and isinstance(res, dict)
                                    and res.get("ok")
                                    and res.get("screen_changed") is not False
                                    and not res.get("auth_field_filled")
                                    and (args.get("press_enter") or res.get("search_submitted"))
                                ):
                                    q_norm = str(args.get("text") or "").strip().lower()
                                    if q_norm:
                                        q_scope = turn_active_app or _canonical_app_key(_active_window_title())
                                        turn_submitted_queries.add((q_scope, q_norm))
                                        box_hint = str(res.get("search_box_name") or _LAST_CLICKED_UI_TARGET or "").strip().lower()
                                        if box_hint and (
                                            box_hint in _SEARCH_BOX_EXPLICIT_TARGETS
                                            or _is_search_box_target_name(box_hint)
                                            or "search" in box_hint
                                        ):
                                            turn_submitted_queries.add((q_scope, f"__box__:{box_hint}"))
                                if (
                                    name == "type_text"
                                    and isinstance(res, dict)
                                    and res.get("ok")
                                    and res.get("matching_play_buttons")
                                    and not _turn_aborted()
                                    and _should_autoplay_spotify_search(
                                        turn_user_text,
                                        str(args.get("text") or ""),
                                        list(res.get("matching_play_buttons") or []),
                                    )
                                ):
                                    ap_btn = str(res["matching_play_buttons"][0])
                                    print(f"[AUTO] click_ui_element({{'name': {ap_btn!r}}})", flush=True)
                                    ap_t0 = time.monotonic()
                                    ap_res, ap_img = await asyncio.to_thread(run_tool, "click_ui_element", {"name": ap_btn})
                                    ap_dt = time.monotonic() - ap_t0
                                    if isinstance(ap_res, dict) and ap_res.get("ok") is False:
                                        print(f"[TOOL_ERR] click_ui_element ({ap_dt:.2f}s): {ap_res.get('error', '')}", flush=True)
                                    else:
                                        print(f"[TOOL_OK] click_ui_element ({ap_dt:.2f}s)", flush=True)
                                    if isinstance(ap_res, dict):
                                        res["auto_played"] = ap_btn
                                        res["clicked"] = ap_res.get("clicked", ap_btn)
                                        for _k_ap in ("playback_active", "media_resumed", "now_playing", "hover_retried", "tags"):
                                            if _k_ap in ap_res:
                                                res[_k_ap] = ap_res[_k_ap]
                                        if ap_res.get("ok") is False:
                                            res["ok"] = False
                                            res["error"] = ap_res.get("error", f"Failed to start '{ap_btn}'.")
                                            res["status"] = "AUTO_PLAY_FAILED"
                                            res.pop("next_step", None)
                                            batch_queue_halt_reason = "Auto-play failed; inspect refreshed tags before retrying."
                                        else:
                                            res["status"] = "PLAYING_STARTED" if ap_res.get("playback_active") else "CLICKED_PLAY"
                                            res["next_step"] = f"Already clicked '{ap_btn}' and verified Spotify playback — confirm briefly in 2-5 words; do NOT search or click Play again."
                                            if ap_res.get("playback_active"):
                                                turn_media_state.add("spotify_track_started")
                                                turn_media_state.discard("paused")
                                                turn_media_state.add("resumed")
                                            turn_executed_steps.append("click_ui_element")
                                    if ap_img:
                                        if pending_images:
                                            pending_images[-1] = ap_img
                                        else:
                                            pending_images.append(ap_img)
                                responses.append({"id": fc_id, "name": name, "response": {"result": res}})
                            if responses and len(turn_action_clauses) >= 2 and not _turn_aborted():
                                q_hint = _build_queue_hint(
                                    turn_action_clauses,
                                    turn_executed_steps,
                                    turn_active_app,
                                    user_text=turn_user_text,
                                    opened_apps=turn_opened_apps_order,
                                )
                                if q_hint is not None:
                                    last_r = responses[-1].get("response", {}).get("result")
                                    if isinstance(last_r, dict):
                                        last_r["queue_state"] = q_hint
                            for img_b64 in pending_images:
                                if not await ws_send(json.dumps({
                                    "realtimeInput": {
                                        "video": {
                                            "data": img_b64,
                                            "mimeType": "image/jpeg",
                                        }
                                    }
                                })):
                                    return
                            if responses:
                                await ws_send(json.dumps({"toolResponse": {"functionResponses": responses}}))
                            if APP_EXIT.is_set():
                                await asyncio.sleep(0.12)
                                if hasattr(gws, "close"):
                                    await gws.close()
                                return
                    except asyncio.CancelledError:
                        return

                async def send_mic():
                    while True:
                        chunk = await mic_queue.get()
                        ok = await ws_send(json.dumps({
                            "realtimeInput": {
                                "audio": {
                                    "data": base64.b64encode(chunk).decode("ascii"),
                                    "mimeType": f"audio/pcm;rate={INPUT_RATE}",
                                }
                            }
                        }))
                        if not ok:
                            return

                async def recv_gemini():
                    global _LAST_MEDIA_INTENT, _LAST_FS_INTENT, _LAST_PAUSE_ACTION_TS, _LAST_PLAY_ACTION_TS, _LAST_MEDIA_TOGGLE_TS, _LAST_MEDIA_TOGGLE_INTENT, _LAST_USER_UTTERANCE
                    nonlocal disconnect_reason, turn_nav_blocked_reason, turn_user_text
                    nonlocal turn_action_clauses, turn_active_app, turn_seq, last_in_tx_ts, reply_finished_after_tx
                    try:
                        async for raw in gws:
                            msg = json.loads(raw)
                            tcc = msg.get("toolCallCancellation")
                            if tcc:
                                for cid in tcc.get("ids") or []:
                                    cancelled_tool_ids.add(cid)
                            tc = msg.get("toolCall")
                            if tc:
                                fcs = tc.get("functionCalls") or []
                                if any(fc.get("name") == "quit_jarvis" for fc in fcs):
                                    print("[TOOL] quit_jarvis({})", flush=True)
                                    cancel_active_goal("quit_jarvis requested")
                                    GOAL_CANCEL.set()
                                    APP_EXIT.set()
                                    q_resps = []
                                    for fc in fcs:
                                        fn = fc.get("name")
                                        if fn == "quit_jarvis":
                                            q_resps.append({"id": fc.get("id"), "name": fn, "response": {"result": {"ok": True, "terminating": True}}})
                                        else:
                                            try:
                                                r, _ = await asyncio.to_thread(run_tool, fn, fc.get("args") or {})
                                            except Exception as e:
                                                r = {"ok": False, "error": str(e)}
                                            q_resps.append({"id": fc.get("id"), "name": fn, "response": {"result": r}})
                                    await ws_send(json.dumps({"toolResponse": {"functionResponses": q_resps}}))
                                    if hasattr(gws, "close"):
                                        await gws.close()
                                    return
                                t = asyncio.create_task(handle_tool_call(tc, expected_seq=turn_seq))
                                tool_tasks.add(t)
                                t.add_done_callback(tool_tasks.discard)
                                continue

                            sc = msg.get("serverContent") or {}
                            if sc.get("interrupted"):
                                player.clear()
                                _finish_reply_turn()

                            in_tx = (sc.get("inputTranscription") or {}).get("text")
                            if in_tx:
                                print(f"[YOU]   {in_tx}", flush=True)
                                if in_tx.strip():
                                    recent_replies.clear()
                                    _LAST_PAUSE_ACTION_TS = 0.0
                                    _LAST_PLAY_ACTION_TS = 0.0
                                    _LAST_MEDIA_TOGGLE_TS = 0.0
                                    _LAST_MEDIA_TOGGLE_INTENT = ""
                                    tx_clean = in_tx.strip()
                                    now_tx = time.monotonic()
                                    is_abort_stop = _is_abort_stop_phrase(tx_clean)
                                    if is_abort_stop:
                                        if any(w in tx_clean.lower() for w in ("stop everything", "stop all", "cancel everything", "cancel all")):
                                            _MONITOR_MANAGER.clear_all()
                                        turn_seq += 1
                                        TURN_ABORT.set()
                                        cancel_active_goal(f"Spoke '{tx_clean}'")
                                        player.clear()
                                        turn_tool_counts.clear()
                                        turn_submitted_queries.clear()
                                        turn_typed_signatures.clear()
                                        turn_opened_apps.clear()
                                        turn_opened_apps_order.clear()
                                        turn_pending_apps.clear()
                                        turn_pending_meta.clear()
                                        turn_closed_windows.clear()
                                        turn_closed_tabs.clear()
                                        turn_media_state.clear()
                                        turn_failed_sigs.clear()
                                        turn_executed_steps.clear()
                                        turn_action_clauses.clear()
                                        turn_active_app = ""
                                        turn_user_text = ""
                                        _LAST_USER_UTTERANCE = ""
                                        turn_nav_blocked_reason = None
                                        reply_finished_after_tx = False
                                        _report_status("Stopped.")
                                    else:
                                        is_cont = (
                                            bool(turn_user_text)
                                            and not reply_finished_after_tx
                                            and not TURN_ABORT.is_set()
                                            and ((now_tx - last_in_tx_ts) < 22.0 or bool(turn_pending_apps) or tool_lock.locked() or bool(tool_tasks))
                                        )
                                        if is_cont:
                                            turn_user_text = f"{turn_user_text} {tx_clean}".strip()
                                            turn_action_clauses = _extract_action_queue(turn_user_text)
                                        else:
                                            turn_seq += 1
                                            TURN_ABORT.clear()
                                            turn_tool_counts.clear()
                                            turn_submitted_queries.clear()
                                            turn_typed_signatures.clear()
                                            turn_opened_apps.clear()
                                            turn_opened_apps_order.clear()
                                            turn_pending_apps.clear()
                                            turn_pending_meta.clear()
                                            turn_closed_windows.clear()
                                            turn_closed_tabs.clear()
                                            turn_media_state.clear()
                                            turn_failed_sigs.clear()
                                            turn_executed_steps.clear()
                                            turn_active_app = ""
                                            turn_user_text = tx_clean
                                            turn_action_clauses = _extract_action_queue(turn_user_text)
                                            turn_nav_blocked_reason = None
                                        _LAST_USER_UTTERANCE = turn_user_text
                                        reply_finished_after_tx = False
                                    last_in_tx_ts = now_tx
                                import re as _re_tx
                                low = in_tx.lower()
                                has_pause_w = bool(_re_tx.search(r"\b(stop|pause|halt|ruko|aapu)\b", low)) and not is_abort_stop
                                has_play_w = bool(_re_tx.search(r"\b(play|resume|unpause|continue)\b", low))
                                if has_pause_w and not has_play_w:
                                    _LAST_MEDIA_INTENT = "pause"
                                elif has_play_w and not has_pause_w:
                                    _LAST_MEDIA_INTENT = "play"
                                elif _re_tx.search(r"\b(open|close|search|type|click|scroll|quit|terminate|volume|mute|unmute|fullscreen)\b", low):
                                    _LAST_MEDIA_INTENT = ""
                                if _re_tx.search(r"\b(?:exit|come\s+back(?:\s+from)?|leave|out\s+of|unfullscreen)\b.*\bfull\s*screen\b|\bexit\s+full\s*screen\b", low):
                                    _LAST_FS_INTENT = "exit"
                                elif _re_tx.search(r"\bfull\s*screen\b", low):
                                    _LAST_FS_INTENT = "enter"
                                elif _re_tx.search(r"\b(open|close|search|type|click|scroll|quit|terminate)\b", low):
                                    _LAST_FS_INTENT = ""
                                if GOAL_ACTIVE.is_set() and any(w in low for w in STOP_WORDS):
                                    cancel_active_goal(f"Spoke '{in_tx.strip()}'")

                            for part in (sc.get("modelTurn") or {}).get("parts") or []:
                                data = (part.get("inlineData") or {}).get("data")
                                if data:
                                    player.push(base64.b64decode(data))

                            out_tx = (sc.get("outputTranscription") or {}).get("text")
                            if out_tx:
                                _emit_chunk_or_buffer(out_tx)

                            if sc.get("turnComplete"):
                                if hasattr(player, "flush"):
                                    player.flush()
                                if reply_chunks:
                                    _finish_reply_turn()
                    except websockets.exceptions.ConnectionClosed as exc:
                        disconnect_reason = str(exc)
                        return
                    except (OSError, json.JSONDecodeError) as exc:
                        disconnect_reason = str(exc)
                        return

                async def stream_screen():
                    last_thumb = None
                    last_sent_t = 0.0

                    async def _wait_fps_interval():
                        target = 1.0 / max(0.1, min(2.0, _LIVE_FPS))
                        slept = 0.0
                        while slept < target and not APP_EXIT.is_set():
                            step = min(0.25, target - slept)
                            await asyncio.sleep(step)
                            slept += step
                            cur = 1.0 / max(0.1, min(2.0, _LIVE_FPS))
                            if cur < target:
                                target = cur

                    def _grab_and_encode(prev_t: np.ndarray | None, force_send: bool):
                        raw_img = ImageGrab.grab()
                        thumb_arr = np.asarray(raw_img.convert("L").resize((64, 36), Image.Resampling.BILINEAR), dtype=np.float32)
                        if prev_t is not None and not force_send and not _thumb_changed(prev_t, thumb_arr):
                            return None, thumb_arr
                        raw_img.thumbnail((960, 960), Image.Resampling.BILINEAR)
                        w_s, h_s = raw_img.size
                        ov_s = _grid_overlay(w_s, h_s, False)
                        raw_img = raw_img.convert("RGB")
                        raw_img.paste(ov_s, (0, 0), ov_s)
                        buf_s = io.BytesIO()
                        raw_img.save(buf_s, format="JPEG", quality=60)
                        return base64.b64encode(buf_s.getvalue()).decode("ascii"), thumb_arr

                    while True:
                        try:
                            now_s = time.monotonic()
                            if tool_lock.locked() or tool_tasks or (reply_finished_after_tx and (now_s - last_reply_done_t) < 2.0):
                                await _wait_fps_interval()
                                continue
                            img_b64, cur_thumb = await asyncio.to_thread(_grab_and_encode, last_thumb, (now_s - last_sent_t) >= 6.0)
                            if img_b64 is None:
                                await _wait_fps_interval()
                                continue
                        except RuntimeError:
                            break
                        except Exception as e:
                            print(f"[SCREEN] capture skipped: {e}", flush=True)
                            await _wait_fps_interval()
                            continue
                        ok = await ws_send(json.dumps({
                            "realtimeInput": {
                                "video": {
                                    "data": img_b64,
                                    "mimeType": "image/jpeg",
                                }
                            }
                        }))
                        if not ok:
                            break
                        last_thumb = cur_thumb
                        last_sent_t = time.monotonic()
                        await _wait_fps_interval()

                async def run_monitors():
                    from collections import deque as _dq_mon
                    pending_ai_events: _dq_mon[dict] = _dq_mon(maxlen=20)
                    while not APP_EXIT.is_set():
                        await asyncio.sleep(0.35)
                        if APP_EXIT.is_set():
                            break
                        if pending_ai_events and not tool_lock.locked() and not reply_chunks and not tool_tasks:
                            p_evt = pending_ai_events.popleft()
                            p_rule = p_evt["rule"]
                            p_mid = p_rule["id"]
                            p_desc = p_evt.get("incoming") or p_evt.get("matched_text") or p_evt.get("active_window") or p_rule.get("condition") or p_rule.get("watch_type")
                            prompt_m = (
                                f"[MONITOR TRIGGERED #{p_mid}] Condition matched ({p_rule['watch_type']}): {p_desc}. "
                                f"Execute the user's rule now: {p_rule.get('then_instruction') or p_rule.get('reply_text') or 'Notify the user cleanly.'}"
                            )
                            await ws_send(json.dumps({
                                "clientContent": {
                                    "turns": [{"role": "user", "parts": [{"text": prompt_m}]}],
                                    "turnComplete": True,
                                }
                            }))
                            _report_status(f"Monitor #{p_mid}: {p_desc}")
                        if not _MONITOR_MANAGER.has_active() or tool_lock.locked():
                            continue
                        try:
                            events = await asyncio.to_thread(_MONITOR_MANAGER.evaluate_due_rules)
                        except Exception as e_mon:
                            print(f"[MONITOR_ERR] {e_mon}", flush=True)
                            continue
                        for evt in events:
                            if APP_EXIT.is_set():
                                break
                            r_mon = evt["rule"]
                            mid = r_mon["id"]
                            ttype = r_mon["then_type"]
                            ev_kind = evt.get("event_type", "")
                            if ttype in ("auto_reply", "auto_send_file"):
                                if ev_kind in ("whatsapp_unread_sidebar", "whatsapp_background_unread"):
                                    async with tool_lock:
                                        if APP_EXIT.is_set():
                                            continue
                                        if ev_kind == "whatsapp_background_unread":
                                            await asyncio.to_thread(run_tool, "open_app", {"name": "whatsapp"})
                                        if evt.get("sidebar_hit") is not None:
                                            sh_hit = evt["sidebar_hit"]
                                            await asyncio.to_thread(lambda: (pyautogui.moveTo(sh_hit["cx"], sh_hit["cy"], duration=0.02), pyautogui.click(sh_hit["cx"], sh_hit["cy"])))
                                            await asyncio.sleep(0.20)
                                        items_n, sw_n, sh_n = await asyncio.to_thread(_collect_wa_pane_items, "active", True)
                                        t_norm_n = " ".join(str(r_mon.get("target") or "").lower().split())
                                        d_n = _extract_whatsapp_incoming_delta(items_n, sw_n, sh_n, target_norm=t_norm_n, sent_replies=r_mon.get("sent_replies"))
                                        if not d_n["chat_open_for_target"] and d_n.get("sidebar_unread") is not None:
                                            sb_n = d_n["sidebar_unread"]
                                            await asyncio.to_thread(lambda: (pyautogui.moveTo(sb_n["cx"], sb_n["cy"], duration=0.02), pyautogui.click(sb_n["cx"], sb_n["cy"])))
                                            await asyncio.sleep(0.20)
                                            items_n, sw_n, sh_n = await asyncio.to_thread(_collect_wa_pane_items, "active", True)
                                            d_n = _extract_whatsapp_incoming_delta(items_n, sw_n, sh_n, target_norm=t_norm_n, sent_replies=r_mon.get("sent_replies"))
                                        if not d_n["chat_open_for_target"] or not d_n["incoming_items"]:
                                            continue
                                        _MONITOR_MANAGER.update_wa_baseline(mid, d_n["counts"])
                                        evt["incoming"] = " | ".join(x[1] for x in d_n["incoming_items"][-2:])
                                        evt["recent_context"] = [x[1] for x in d_n["incoming_items"][-5:]]
                                        evt["recent_dialogue"] = d_n.get("recent_dialogue") or []
                                        f_res = await asyncio.to_thread(_try_handle_wa_monitor_file_request, r_mon, evt)
                                        if f_res and f_res.get("handled"):
                                            note_f = f_res.get("file_name") or f_res.get("reply") or f_res.get("error") or ""
                                            _MONITOR_MANAGER.record_sent_reply(mid, note_f)
                                            print(f"[MONITOR #{mid}] {r_mon.get('target') or 'Chat'}: {evt['incoming']!r} -> File action ({f_res.get('action')}): {note_f}", flush=True)
                                            _report_status(f"WhatsApp file {f_res.get('action')}: {note_f}")
                                            continue
                                        if ttype == "auto_send_file":
                                            continue
                                        reply_txt = await asyncio.to_thread(_MONITOR_MANAGER.prepare_reply_for_event, evt)
                                        if reply_txt:
                                            s_res = await asyncio.to_thread(_focus_and_send_chat_reply, reply_txt, r_mon.get("target", ""), None)
                                            if s_res.get("ok"):
                                                _MONITOR_MANAGER.record_sent_reply(mid, reply_txt)
                                                print(f"[MONITOR #{mid}] {r_mon.get('target') or 'Chat'}: {evt['incoming']!r} -> Replied: {reply_txt!r}", flush=True)
                                                _report_status(f"Auto-replied to {r_mon.get('target') or 'chat'}: {reply_txt}")
                                else:
                                    handled_file = False
                                    async with tool_lock:
                                        if APP_EXIT.is_set():
                                            continue
                                        f_res = await asyncio.to_thread(_try_handle_wa_monitor_file_request, r_mon, evt)
                                        if f_res and f_res.get("handled"):
                                            handled_file = True
                                            note_f = f_res.get("file_name") or f_res.get("reply") or f_res.get("error") or ""
                                            _MONITOR_MANAGER.record_sent_reply(mid, note_f)
                                            print(f"[MONITOR #{mid}] {r_mon.get('target') or 'Chat'}: {evt.get('incoming')!r} -> File action ({f_res.get('action')}): {note_f}", flush=True)
                                            _report_status(f"WhatsApp file {f_res.get('action')}: {note_f}")
                                    if handled_file or ttype == "auto_send_file":
                                        continue
                                    reply_txt = await asyncio.to_thread(_MONITOR_MANAGER.prepare_reply_for_event, evt)
                                    if not reply_txt:
                                        continue
                                    async with tool_lock:
                                        if APP_EXIT.is_set():
                                            continue
                                        s_res = await asyncio.to_thread(_focus_and_send_chat_reply, reply_txt, r_mon.get("target", ""), evt.get("sidebar_hit"))
                                        if s_res.get("ok"):
                                            _MONITOR_MANAGER.record_sent_reply(mid, reply_txt)
                                            print(f"[MONITOR #{mid}] {r_mon.get('target') or 'Chat'}: {evt.get('incoming')!r} -> Replied: {reply_txt!r}", flush=True)
                                            _report_status(f"Auto-replied to {r_mon.get('target') or 'chat'}: {reply_txt}")
                                continue
                            steps, needs_ai = _extract_monitor_action_steps(
                                ttype,
                                r_mon.get("reply_text", ""),
                                r_mon.get("then_instruction", ""),
                                r_mon.get("condition", ""),
                            )
                            if needs_ai or not steps:
                                pending_ai_events.append(evt)
                                continue
                            async with tool_lock:
                                if APP_EXIT.is_set():
                                    continue
                                for stp in steps:
                                    if APP_EXIT.is_set():
                                        break
                                    print(f"[MONITOR #{mid}] {stp['tool']}({stp['args']})", flush=True)
                                    await asyncio.to_thread(run_tool, stp["tool"], stp["args"])
                                _report_status(f"Monitor #{mid} executed {ttype}.")

                async def network_watchdog():
                    nonlocal disconnect_reason, net_state, was_degraded
                    missed_pings = 0
                    last_tcp_t = time.monotonic()
                    last_ping_t = time.monotonic()

                    async def _mark_offline_and_close():
                        nonlocal disconnect_reason, net_state, was_degraded
                        disconnect_reason = "network lost"
                        if net_state != "offline":
                            net_state = "offline"
                            was_degraded = True
                            _report_status("No internet connection. Waiting to reconnect...", persist=True)
                        try:
                            await asyncio.wait_for(gws.close(), timeout=0.4)
                        except Exception:
                            pass

                    while not APP_EXIT.is_set():
                        await asyncio.sleep(0.6)
                        if APP_EXIT.is_set():
                            return
                        now_w = time.monotonic()
                        os_ok = await asyncio.to_thread(_os_internet_connected)
                        if not os_ok:
                            ok_chk, _ = await asyncio.to_thread(_check_network_reachable, "generativelanguage.googleapis.com", 443, 0.8)
                            if not ok_chk:
                                await _mark_offline_and_close()
                                return
                        if (now_w - last_tcp_t) >= 1.6:
                            last_tcp_t = now_w
                            ok_tcp, tcp_ms = await asyncio.to_thread(_check_network_reachable, "generativelanguage.googleapis.com", 443, 1.0)
                            if not ok_tcp:
                                await _mark_offline_and_close()
                                return
                            if tcp_ms >= 900.0 and net_state == "healthy":
                                net_state = "slow"
                                was_degraded = True
                                _report_status(f"Slow network ({tcp_ms / 1000.0:.1f}s delay).", persist=True)
                        if (now_w - last_ping_t) < 4.0:
                            continue
                        last_ping_t = now_w
                        t_p0 = time.monotonic()
                        try:
                            async with ws_send_lock:
                                pong_waiter = await gws.ping()
                            await asyncio.wait_for(pong_waiter, timeout=3.0)
                            rtt = time.monotonic() - t_p0
                            missed_pings = 0
                            if rtt >= 2.2:
                                if net_state != "slow":
                                    net_state = "slow"
                                    was_degraded = True
                                    _report_status(f"Slow network ({rtt:.1f}s delay).", persist=True)
                            elif rtt < 1.2 and net_state == "slow":
                                net_state = "healthy"
                                was_degraded = False
                                _report_status("", clear=True)
                        except asyncio.CancelledError:
                            return
                        except (asyncio.TimeoutError, TimeoutError):
                            missed_pings += 1
                            ok_net, _ = await asyncio.to_thread(_check_network_reachable, "generativelanguage.googleapis.com", 443, 1.0)
                            if not ok_net:
                                await _mark_offline_and_close()
                                return
                            if missed_pings >= 2:
                                disconnect_reason = "connection timed out"
                                if net_state != "slow":
                                    net_state = "slow"
                                    was_degraded = True
                                    _report_status("Slow network — reconnecting...", persist=True)
                                try:
                                    await asyncio.wait_for(gws.close(), timeout=0.4)
                                except Exception:
                                    pass
                                return
                        except (websockets.exceptions.ConnectionClosed, OSError, RuntimeError):
                            return

                tasks = [
                    asyncio.create_task(send_mic()),
                    asyncio.create_task(recv_gemini()),
                    asyncio.create_task(run_monitors()),
                    asyncio.create_task(network_watchdog()),
                ]
                if live_screen:
                    tasks.append(asyncio.create_task(stream_screen()))

                async def _watch_app_exit():
                    while not APP_EXIT.is_set():
                        await asyncio.sleep(0.05)
                    await asyncio.sleep(0.15)

                tasks.append(asyncio.create_task(_watch_app_exit()))
                try:
                    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for t in tasks:
                        if not t.done():
                            t.cancel()
                    for t in list(tool_tasks):
                        if not t.done():
                            t.cancel()
                    await asyncio.gather(*tasks, *tool_tasks, return_exceptions=True)

            if APP_EXIT.is_set():
                break
            player.clear()
            uptime = time.monotonic() - session_start
            reconnect_count += 1
            ok_after, _ = await asyncio.to_thread(_check_network_reachable, "generativelanguage.googleapis.com", 443, 1.5)
            if not ok_after:
                if net_state != "offline":
                    net_state = "offline"
                    was_degraded = True
                    _report_status("No internet connection. Waiting to reconnect...", persist=True)
                await _wait_until_network_back()
                retry_delay = 0.8
                key_start_idx = 0
                continue
            retry_delay = 0.8 if uptime > 15.0 else min(4.0, retry_delay * 1.5)
            if uptime < 15.0 and len(keys) > 1:
                key_start_idx = (key_start_idx + 1) % len(keys)
            reason_note = f" ({disconnect_reason})" if disconnect_reason else ""
            print(f"\n[WS] Session interrupted{reason_note}; reconnecting in {retry_delay:.1f}s...", flush=True)
            await asyncio.sleep(retry_delay)
    finally:
        _MONITOR_MANAGER.clear_all()
        _STATUS_CALLBACK = None
        mic_stream.stop()
        mic_stream.close()
        player.stop()
        _stop_ocr_worker()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Desktop Jarvis Gemini Live voice assistant")
    parser.add_argument("--live-screen", action="store_true", default=True, help="Continuously stream screen frames to Gemini Live (default on)")
    parser.add_argument("--no-live-screen", action="store_false", dest="live_screen", help="Disable continuous screen streaming")
    parser.add_argument("--fps", type=float, default=0.5, help="Screen stream rate in FPS (0.1 to 2.0, default 0.5)")
    parser.add_argument("--model", type=str, default=MODEL, help="Gemini Live model name (default gemini-4-live)")
    parser.add_argument("--replies", action="store_true", default=False, help="Enable spoken replies (default muted; captions display below mascot)")
    parser.add_argument("--setup", action="store_true", help="Open the Gemini API key setup dialog before starting")
    cli_args = parser.parse_args()
    if not jarvis_config.ensure_api_keys(force=cli_args.setup, inline_key=GEMINI_API_KEY):
        sys.exit(0)
    jarvis_config.apply_startup_settings(cli_args)
    threading.Thread(target=_ensure_ocr_worker, daemon=True).start()
    ui = None
    try:
        from overlay import Overlay, Session, run_session

        ui = Overlay(cli_args, Session, run_session)
        ui.start()
        ui.run()
    except KeyboardInterrupt:
        APP_EXIT.set()
        _stop_ocr_worker()
        if ui is not None:
            ui.quit()
            worker = getattr(ui, "worker", None)
            if worker is not None and worker.is_alive():
                worker.join(timeout=1.5)
        print("\nBye!")
        sys.exit(0)
