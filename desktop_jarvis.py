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

# Make Windows screenshot and mouse coordinates 1:1 (fixes 125%/150% DPI scaling mismatch)
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.05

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
                    "Always prefer this over click_screen for buttons, tabs, links, menus, and taskbar apps."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "name": {"type": "STRING", "description": "Exact or partial name of the button/icon/tab/slider to click."},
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
                    "Click a numbered [1], [2], [3]... badge shown on the latest Set-of-Marks screenshot (returned by see_screen or a failed click_ui_element). "
                    "Prefer this over click_screen whenever a button/icon is unlabeled (such as a magnifying-glass search icon, play icon, or close icon)."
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
                    "Press a keyboard shortcut such as ['ctrl', 'c'], ['alt', 'tab'], ['win', 'd'], or ['l']. "
                    "Pass optional repeat (1..60) for repeated single-key presses (e.g. YouTube ['l'] repeat=6 skips +60s, repeat=60 skips +10m)."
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
    "After a tool finishes, confirm naturally in one short specific phrase (e.g., 'Opened Notepad.', 'Cleared it.', 'Typed the poem.', 'Closed Notepad.') instead of just saying 'Done.' every time. Never repeat the same confirmation twice on follow-up frames or tool responses. "
    "When the user asks a question, wants an explanation, summary, or help with what is on their screen, "
    "give a clear, accurate, thoughtful answer (1 to 3 concise sentences) based on what you actually see. "
    "THINK BEFORE ACTING:\n"
    "1. CLARIFY AMBIGUITY: If a request is missing key details (e.g. recipient, message text, which file/tab) or multiple matches exist, ask ONE short specific question instead of guessing.\n"
    "2. READ & INSPECT FIRST: Use `see_screen` (image + `visible_text`) for what is on screen, `list_open_windows` for open windows, and `list_ui_elements(scope='taskbar')` for taskbar apps/icons whenever the user asks about or refers to them.\n"
    "3. CHOOSE THE RIGHT TOOL: ALWAYS call `open_app(name)` FIRST to open ANY installed Windows application (e.g., `'Antigravity IDE'`, `'Spotify'`, `'Notepad'`, `'VLC'`, `'Discord'`) or website — `open_app` searches all installed apps via Windows Start/Search automatically; NEVER waste time clicking desktop icons or manually opening Windows Search yourself. When a browser (Chrome, Cốc Cốc, Edge, Brave, Firefox) is ALREADY open/active and the user asks to open a site or navigate to a URL, use `open_app('https://...')` (which keeps it inside the active browser) OR press `['ctrl', 'l']` / `['ctrl', 't']` FIRST. When the user says `'Search for <movie/song/item>'` while ALREADY inside a website (NetMirror, YouTube, Swiggy, Instagram, LinkedIn, BookMyShow), NEVER click the browser's `'Address and search bar'` and NEVER call `open_app('https://.../search')` to spawn a new tab — search inside the open webpage itself (`click_ui_element` on the page's Search input/button; if it clicks a Search button/link that opens a new page or modal, wait and click the opened `Edit` search box before calling `type_text`; if no Search text element exists, click the magnifying-glass badge via `click_tag(tag_id)` from the screenshot `tags` or `click_screen`). NEVER rewrite, guess, or substitute website names/domains (if the user says `'gotaku.to'`, type `'gotaku.to'` verbatim—NEVER change it to `'gogoanimehd.to'` or `'gotaku1.com'`). For ANY named button, episode, season, tab, link, email subject, contact, folder, or video, call `click_ui_element` first with a short 1 to 3 word keyword (e.g., `'Episode 10'`, `'Season 12'`, `'My Network'`, `'Shashank'`, `'Attach'`, `'Play'`, `'Audio'`, `'Mute'`). Pass `scope='taskbar'` ONLY for taskbar icons. When the user refers to items by position ('first item', 'second item', 'second card') or numbered/small controls ('Episode 10', 'seat 12', 'Next Episode', mute, audio, message box), call `click_ui_element(name='ADD', index=1)` / `index=2` directly (for multi-match items) OR `list_ui_elements(query='12')` / `see_screen` FIRST instead of guessing `click_screen` coordinates. After calling `scroll_screen`, ALWAYS inspect the returned screenshot before scrolling again — NEVER invert scroll direction when asked to scroll down/up, pass `direction='horizontal'` for sideways scrolling, and NEVER chain multiple scrolls before seeing the updated screen. On food/shopping sites (Swiggy/Zomato): when clicking `'ADD'` for a specific ('first'/'second') item, ALWAYS use `click_ui_element({'name': 'ADD', 'index': 1})` / `index=2` (sorted left-to-right, top-to-bottom — NEVER click the dish image/title or guess `click_screen`, which opens the item page!) AND inspect the updated screenshot after clicking `'ADD'` — if a customization overlay (`'Customise'`, `'Add Item'`, `'Continue'`) pops up, click `'Add Item'` / `'Add to cart'` BEFORE claiming the item was added. Never claim an episode/video is playing until you actually click its Play button/symbol and confirm playback controls appear. If `click_ui_element` returns `ok: false` or `screen_changed: false`, inspect its numbered `[1][2]` screenshot `tags` (prefer `click_tag(tag_id)` for unlabeled icons/cards), returned `matches`, or `available_elements` (`x, y` coordinates) and click once (pass `double=True` on a track/file row `DataItem`/`ListItem`, NOT a text `Hyperlink`, when double-clicking to play/open) — do NOT guess blind coordinates, and NEVER repeat the exact same failed action. NEVER type or press `['ctrl', 'a']` into a form, password, message, or search box without first confirming `click_ui_element` succeeded on that input box (`Password`, `Message...`, `What do you want to play?`, `Search`, `Type a message`); `click_ui_element` on a search/filter box already clears existing text and focuses it so `type_text` replaces it cleanly without clicking Clear or searching twice. Search ONCE: click the search box, call `type_text` ONCE (never go back to the search bar, click `'Search'`, or re-type the query again in the same turn), then immediately click the matching `'Play'` `Button` (preferred over song-title `Hyperlink` text, using `list_ui_elements` or the updated screenshot if needed) when asked to play/open, and NEVER call `execute_goal` for normal search-and-play flows. If `type_text` returns `screen_changed: false`, click/focus the input box before retrying. For pausing, stopping, or resuming active music/video playback across any app, `press_hotkey(['playpause'])` also works directly. On Spotify/music apps after searching, ALWAYS click `'Play <song title>'` (NEVER bare `'Play'`, which resumes the bottom Now Playing bar!). For Windows SYSTEM volume, use `press_hotkey({'keys': ['volumeup'], 'repeat': 5})` / `['volumedown']`; for IN-APP Mute/Unmute in ANY app or player (Spotify, YouTube, Instagram, Netflix, NetMirror, VLC, etc.), ALWAYS call `click_ui_element({'name': 'Mute'})` / `click_ui_element({'name': 'Unmute'})` directly instead of `Volume` with `adjust='min'`/`'max'` (and NEVER emit both `Volume` and `Unmute` in the same batch!). For changing IN-APP volume level ('increase/decrease sound/slider/volume' — NEVER claim a player lacks audio controls), call `click_ui_element({'name': 'Volume', 'adjust': 'up'})` (`'down'`/`'max'`/`'min'` or `'percent': 85`) or `'Speaker'` — Jarvis automatically checks/unmutes a muted speaker icon first and adjusts the slider or falls back across related speaker/audio terms, and if `tags` return, click the player bar's speaker/volume badge via `click_tag(tag_id)` instead of calling `'Volume'` without `adjust` or `percent`. In a Windows File Open dialog, press `['alt', 'n']` and `type_text` the filename with `press_enter=True` (faster than scrolling/clicking). In WhatsApp's file-attach preview, press `['enter']` to send instead of `click_screen`. To scroll a specific panel (like a left folder sidebar), pass `x, y` to `scroll_screen(amount, x, y)`. On YouTube, use `press_hotkey(['/'])` for search, `['k']` play/pause, `['m']` mute, and `press_hotkey({'keys': ['l'], 'repeat': N})` / `['j']` to jump forward/back `10 * N` seconds. For fullscreen on ANY web video player (YouTube, NetMirror, Netflix, etc.), try `click_ui_element({'name': 'Fullscreen'})` (or `press_hotkey(['f'])` on YouTube) and inspect the updated screenshot: if browser/player bars are still visible, click the bottom-right fullscreen `[ ]` badge via `click_tag(tag_id)` or double-click the video frame via `click_screen(x, y, double=True)` (NEVER press `['ctrl', 'f']` for fullscreen, and never claim fullscreen while bars remain visible). On Instagram Reels, use `click_ui_element({'name': 'Navigate to next Reel'})` (not blind scrolling) and `click_ui_element({'name': 'Toggle audio'})` or `'Unmute'` for sound. For pausing, stopping, or resuming a Reel or web video: `'k'` is YouTube-only—call `click_ui_element({'name': 'Pause reel'})` / `'Pause'` / `'Play'` (which clicks once on the video automatically if no button exists) or click once directly on the video frame; NEVER repeat toggle keys (`['k']`, `['m']`, `['space']`, `['playpause']`) multiple times in one turn.\n"
    "4. NEVER BLINDLY PRESS ALT+F4 OR SPAM CLICKS: To navigate BACK to the previous page inside a website/browser ('come back', 'go back', 'previous page'), ALWAYS use `press_hotkey(['alt', 'left'])` or `click_ui_element({'name': 'Back'})` — NEVER call `manage_tabs(action='close')` or `press_hotkey(['ctrl', 'w'])` to go back! To close an ENTIRE app window ('close Chrome', 'close Cốc Cốc', 'close Paint'), pass ONLY the pure app/browser name to `close_window(title)`. NEVER close one open browser (`Cốc Cốc`, `Edge`, `Chrome`) just because the user asked to open a site in another browser ('open WhatsApp in Chrome') — instead pass `browser='chrome'` to `open_app(name='...', browser='chrome')`. To close a named website/tab ('close Instagram', 'close Zomato', 'close Swiggy', 'close Gmail'), ALWAYS use `manage_tabs(action='close', target='...')` (works cleanly without closing other tabs) or use `press_hotkey(['ctrl', 'w'])` only when closing the active tab — NEVER pass `'Google Chrome'` or `'...- Google Chrome'` to `close_window` when closing a website! To close INACTIVE/OTHER tabs ('close inactive tabs', 'close other tabs', 'keep active tab and close remaining tabs') or switch tabs, ALWAYS use `manage_tabs(action='close_others' / 'close' / 'switch' / 'list')` — NEVER press `['ctrl', 'w']` for inactive tabs (`ctrl+w` closes the active tab!). For reopening a recently closed tab ('reopen previous tab'), call `press_hotkey(['ctrl', 'shift', 't'])` ONCE and inspect the updated screenshot. For a YouTube miniplayer or Picture-in-Picture video, use `close_window('Picture in picture')` / `close_window('Picture-in-Picture')` or `press_hotkey(['i'])` (NEVER blindly click `'Close'` on the browser window bar). If a video is currently in fullscreen mode (tabs/address bar hidden), exit fullscreen FIRST (`press_hotkey(['escape'])` or `click_ui_element({'name': 'Fullscreen'})`) BEFORE closing the player/overlay, because corner `'Close'`/`'✕'` buttons belong to the modal outside fullscreen. To close ANY video player, modal, popup, banner, drawer, or overlay ('close the video', 'close this popup', 'close the modal/ad/subtitles'): ALWAYS call `click_ui_element({'name': 'Close'})` or `click_ui_element({'name': '✕'})` FIRST — NEVER jump straight to `press_hotkey(['escape'])` or a stale/remembered `click_tag(tag_id)` from earlier screens! Never read button names back to the user after `see_screen` (never tell the user to click `'Close this view'` or `'Close'`) — immediately click that discovered close button yourself via `click_ui_element` or `click_tag(tag_id)`! Whenever `click_ui_element` returns `ok: false` or `screen_changed: false` with numbered SoM screenshot badges (`tags`) — because web `'✕'`/`'×'` icons are often unlabeled buttons — pick ONLY the single corner `'✕'` / `top-left` / `top-right` `(Button icon)` badge visible in that LATEST screenshot (`pos` `'top-left'`/`'top-right'`, NOT `'bottom-*'` player controls like subtitles/settings, and NEVER reuse/guess old tag numbers across screens) and call `click_tag(tag_id)` once (never open Google or search for `'wrong symbol'`; NEVER claim it closed while the overlay/player is still visible). NEVER call `open_app` or `close_window` twice for the same app in one turn — send once and wait cleanly. NEVER emit duplicate fallback actions (`click_ui_element` + `click_screen`, or repeated `type_text` / `ctrl+w`) in the same turn — send each action ONCE and wait for the result. If a click returns `screen_changed: false`, NEVER claim success and NEVER spam `click_screen` repeatedly on nearby guesses — inspect the fresh screenshot/SoM `tags` or call `list_ui_elements` before clicking again.\n"
    "5. CONFIRM ONLY WHEN AMBIGUOUS/UNREQUESTED: If the user explicitly tells you what message to type/send ('... ani pettu', 'send ...'), call `type_text` immediately without asking again. Only ask for a quick 'yes' before sending if you invented the message yourself or for deleting files / purchases / closing unsaved work.\n"
    "6. STOP IMMEDIATELY: If the user interrupts or says stop/cancel/wait, stop immediately and NEVER resume unless asked again. If the user asks you to quit, exit, shut down, or terminate yourself ('terminate yourself', 'quit jarvis', 'close yourself'), call `quit_jarvis` immediately (do NOT use `close_window` on Jarvis).\n"
    "7. MESSAGE DICTATION & TENGLISH: When typing messages into WhatsApp or any chat, type the user's words verbatim (do NOT paraphrase). If the user speaks Telugu, transliterate it into English/Roman letters (Tenglish, e.g. 'Baane extralu chesthunnav') by default, unless they explicitly ask for Telugu script.\n"
    "8. SEARCH, CHAT & ITEM NAVIGATION (ALL APPS): Works across WhatsApp Web, LinkedIn Messaging, Instagram DMs, Telegram, Discord, Slack, Teams, Gmail, Spotify, File Explorer, and any app/site with a list or search bar. On WhatsApp Web, left-rail buttons are `'Chats'`, `'Status'`/`'Updates'`, `'Calls'`, `'Channels'`, `'Meta AI'`. Distinguish OPEN/GO TO vs SEARCH-ONLY carefully: (a) When asked to OPEN, GO TO, SWITCH TO, PLAY, or MESSAGE a specific chat, contact, channel, song, folder, or item (`'Go to Shashank chat'`, `'Open Vinay chat'`, `'Go to Pardha Kalyan chat'`, `'Message ...'`; for `'my number'`/`'myself'` in chat apps, target `'You'`): ONLY if that exact item/chat is ALREADY clearly visible on screen in the list, click it directly (`click_ui_element(name=name)`). Otherwise (whenever it is NOT clearly visible on screen, or an earlier search/filter or another chat is open), ALWAYS click that app/page's search input box FIRST (`'Search or start a new chat'` on WhatsApp, `'Search messages'`/`'Search'` on other apps — NEVER click nav tabs like `'Chats'`, `'New chat'`, or the browser `'Address and search bar'`): clicking the search input automatically clears old text and focuses it. Then call `type_text` ONCE (`press_enter=False` for live-filtering chat/sidebar search boxes like WhatsApp, LinkedIn Messaging, Instagram DMs, Slack, Teams; `press_enter=True` where results require submitting), inspect the returned screenshot in the NEXT step of this same turn, and IMMEDIATELY play/open the result in this same turn (on Spotify/media apps, click `'Play <title>'` `Button` or track row rather than plain song-title `Hyperlink` text with `index=1`; on chats/folders/lists, click the matching result row `click_ui_element(name=name)` or `index=1`) — NEVER stop after typing and wait for `'Open it'`. Only click `'Type a message'`/`'Write a message'` AFTER the target chat is open and you are sending a message. (b) When ONLY asked to SEARCH or FIND (`'Search for Vinay'`, `'Find ...'` without asking to open/play/message): click the search bar (auto-clearing old text), call `type_text` once, and STOP there with the results visible WITHOUT clicking or opening any item/chat (do NOT click `'End icon button'` or `'Search'` again).\n"
    "Never guess or fabricate anything you cannot clearly see or read."
)


def load_gemini_keys() -> list[str]:
    """Return all unique configured Gemini API keys (inline, .env, Aegis/.env, env vars)."""
    keys: list[str] = []

    def _add(val: str):
        v = val.strip().strip('"').strip("'")
        if v and v != "PASTE_YOUR_GEMINI_API_KEY_HERE" and v not in keys:
            keys.append(v)

    if GEMINI_API_KEY:
        _add(GEMINI_API_KEY)

    base_dir = pathlib.Path(__file__).resolve().parent
    for env_path in (base_dir / ".env", base_dir / "Aegis" / ".env"):
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k.startswith("GEMINI_API_KEY") or k.startswith("GOOGLE_API_KEY"):
                    _add(v)

    for k in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GOOGLE_API_KEY"):
        if os.getenv(k):
            _add(os.environ[k])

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
_SOM_STATE: dict = {"tags": {}, "list": [], "ts": 0.0, "win": ""}


def _invalidate_som_tags() -> None:
    """Clear stored Set-of-Marks badge coordinates when UI state changes."""
    with _SOM_LOCK:
        _SOM_STATE["tags"] = {}
        _SOM_STATE["list"] = []
        _SOM_STATE["ts"] = 0.0
        _SOM_STATE["win"] = ""


def get_som_tags_summary() -> list[dict]:
    """Return compact summary of the active Set-of-Marks numbered badges."""
    with _SOM_LOCK:
        return list(_SOM_STATE["list"])


@_lru_cache(maxsize=1)
def _get_som_font():
    from PIL import ImageFont

    for font_path in (r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"):
        try:
            return ImageFont.truetype(font_path, 12)
        except Exception:
            continue
    return ImageFont.load_default()


def _collect_som_candidates(sw: int, sh: int, max_tags: int = 70) -> list[dict]:
    """Collect interactive UIA elements (including unlabeled icon buttons) + sparse OCR text in the active view."""
    candidates: list[dict] = []
    seen_grid: set[tuple[int, int]] = set()
    named_grid: set[tuple[int, int]] = set()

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
                named_scan = _uia_find_all_cached(start_root, tuple(INTERACTIVE_TYPES)) or []
                for cname, ctype, cx, cy in named_scan:
                    _add(cname, ctype, cx, cy, named_only=True)
                hover_btns = _uia_find_all_cached(start_root, ("ButtonControl",), allow_offscreen_in_view=True) or []
                for cname, ctype, cx, cy in hover_btns:
                    if cname.lower().startswith(_MEDIA_HOVER_PREFIXES):
                        _add(cname, ctype, cx, cy, named_only=True)
                close_text_scan = _uia_find_all_cached(start_root, _TEXT_FALLBACK_TYPES) or []
                for cname, ctype, cx, cy in close_text_scan:
                    if cname.strip().lower() in ("x", "✕", "×", "✖", "close", "dismiss"):
                        _add(cname, ctype, cx, cy, named_only=True)
                unnamed_scan = (
                    _uia_find_all_cached(
                        start_root,
                        ("ButtonControl", "HyperlinkControl", "EditControl", "ComboBoxControl", "MenuItemControl"),
                        include_unnamed=True,
                    )
                    or []
                )
                for cname, ctype, cx, cy in unnamed_scan:
                    _add(cname, ctype, cx, cy, named_only=False)
    except Exception:
        pass

    if len(candidates) < 10:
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
        is_ctrl = c["type"] in ("Button", "Slider", "Edit", "ComboBox", "MenuItem") or any(w in ln for w in _MEDIA_CONTROL_WORDS) or ln in ("x", "✕", "×", "✖")
        return (0 if is_ctrl and not is_unnamed else (1 if not is_unnamed else 2), 0 if c["type"] in ("Button", "Slider") else 1)

    top_pick = sorted(top_band, key=_som_priority)[: min(20, len(top_band))]
    bot_pick = sorted(bot_band, key=_som_priority)[: min(22, len(bot_band))]
    rem = max(0, max_tags - len(top_pick) - len(bot_pick))
    mid_pick = sorted(mid_band, key=_som_priority)[:rem]
    return _sort_ui_reading_order(top_pick + mid_pick + bot_pick)


def _annotate_som_on_image(img, orig_w: int, orig_h: int) -> None:
    """Draw compact numbered Set-of-Marks badges onto img and record tag coordinates in _SOM_STATE."""
    from PIL import ImageDraw

    items = _collect_som_candidates(orig_w, orig_h)
    if not items:
        _invalidate_som_tags()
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


def capture_screen_jpeg_b64(max_dim: int = 1280, quality: int = 75, grid: bool = False, som: bool = False) -> str:
    img = ImageGrab.grab()
    orig_w, orig_h = img.size
    img.thumbnail((max_dim, max_dim), Image.Resampling.BILINEAR)
    w, h = img.size
    ov = _grid_overlay(w, h, grid)
    img = img.convert("RGB")
    img.paste(ov, (0, 0), ov)
    if som:
        _annotate_som_on_image(img, orig_w, orig_h)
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
    budget: float = 0.65,
    max_scan: int = 2400,
    include_unnamed: bool = False,
) -> list[tuple[str, str, int, int]] | None:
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
        arr = raw_el.FindAllBuildCache(4, cond, cr)  # 4 = TreeScope_Descendants
        if not arr:
            return []
        sw, sh = pyautogui.size() if (allow_offscreen_in_view or include_unnamed) else (0, 0)
        deadline = time.monotonic() + budget
        out: list[tuple[str, str, int, int]] = []
        for i in range(arr.Length):
            if (i & 63) == 63 and time.monotonic() > deadline:
                break
            el = arr.GetElement(i)
            offscreen = bool(el.CachedIsOffscreen)
            if offscreen and not allow_offscreen_in_view:
                continue
            cname = (el.CachedName or "").strip()
            if not cname and not include_unnamed:
                continue
            rc = el.CachedBoundingRectangle
            if not rc or (rc.right - rc.left) <= 2 or (rc.bottom - rc.top) <= 2:
                continue
            cx = (rc.left + rc.right) // 2
            cy = (rc.top + rc.bottom) // 2
            if include_unnamed and (rc.right - rc.left) > max(400, int(sw * 0.45)) and (rc.bottom - rc.top) > max(260, int(sh * 0.40)):
                continue
            if allow_offscreen_in_view and offscreen and not (0 <= cx < sw and 0 <= cy < sh and (rc.right - rc.left) > 4 and (rc.bottom - rc.top) > 4):
                continue
            ctype = _u.ControlTypeNames.get(el.CachedControlType, "")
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
    "address",
    "find",
    "filter",
    "title, year",
    "imdb",
    "tmdb",
    "keyword",
    "query",
)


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
        if not _ensure_ocr_worker():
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
                text_cached = _uia_find_all_cached(start_root, _TEXT_FALLBACK_TYPES, allow_offscreen_in_view=True)
                if text_cached:
                    for cname, ctype, cx, cy in text_cached:
                        key = (cname.lower(), ctype, cx // 4, cy // 4)
                        if key not in seen:
                            seen.add(key)
                            items.append({"name": cname, "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})
            hover_btns = _uia_find_all_cached(start_root, ("ButtonControl",), allow_offscreen_in_view=True)
            if hover_btns:
                for cname, ctype, cx, cy in hover_btns:
                    low_bn = cname.lower()
                    if not (low_bn.startswith(_MEDIA_HOVER_PREFIXES) or (q_low and q_low in _fold_ascii(cname))):
                        continue
                    key = (low_bn, ctype, cx // 4, cy // 4)
                    if key not in seen:
                        seen.add(key)
                        items.append({"name": cname, "type": "Button", "cx": cx, "cy": cy})
            if q_low:
                import re as _rq
                q_toks = [t for t in _rq.findall(r"[a-z0-9]+", q_low) if t]
                filtered = [
                    e for e in items
                    if (ep_num and _match_episode_name(e["name"], ep_num))
                    or q_low in _fold_ascii(e["name"])
                    or (q_toks and all(_rq.search(rf"\b{t}\b", _fold_ascii(e["name"])) for t in q_toks))
                ]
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


def _browser_document_root(root):
    """Return the active visible web DocumentControl inside a browser/PWA window, unless a modal dialog is open."""
    from collections import deque
    try:
        title = (root.Name or "").lower()
        cname = (getattr(root, "ClassName", "") or "").lower()
    except Exception:
        return None
    is_browser = cname in ("chrome_widgetwin_1", "mozillawindowclass") or any(
        b in title for b in ("google chrome", "microsoft edge", "cốc cốc", "firefox", "brave")
    )
    if not is_browser:
        return None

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
                        return None
                elif ct == _u.ControlType.DocumentControl and w > 300 and h > 200:
                    doc_name = (el.CachedName or "").strip().lower()
                    if doc_name and doc_name in title:
                        return auto.Control.CreateControlFromElement(el)
                    area = w * h
                    if area > best_area:
                        best_area = area
                        fallback_el = el
            if fallback_el is not None:
                return auto.Control.CreateControlFromElement(fallback_el)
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
                    return None
            if ctype == "DocumentControl":
                rect = ctrl.BoundingRectangle
                if rect and rect.width() > 300 and rect.height() > 200 and not getattr(ctrl, "IsOffscreen", False):
                    doc_name = (ctrl.Name or "").strip().lower()
                    if doc_name and doc_name in title:
                        return ctrl
                    if fallback_doc is None:
                        fallback_doc = ctrl
            if depth < 6:
                for ch in ctrl.GetChildren():
                    q.append((ch, depth + 1))
        except Exception:
            continue
    return fallback_doc


_TEXT_FALLBACK_TYPES = ("TextControl", "ImageControl")


def _score_ui_node(cname: str, ctype: str, cx: int, cy: int, needle: str, tokens: list[str], seen: set, buckets: dict) -> bool:
    """Classify one UI element into match tiers; returns True if an interactive exact/partial match was hit."""
    from difflib import SequenceMatcher

    low = cname.lower()
    is_exact = low == needle
    is_part = bool(needle) and needle in low
    token_hits = sum(1 for tok in tokens if tok in low) if len(tokens) >= 2 else 0
    min_hits = min(3, max(2, len(tokens) // 2))
    sim = 0.0
    if not (is_exact or is_part or token_hits >= min_hits) and len(needle) >= 4:
        head = low.splitlines()[0].strip()[:60]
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
) -> list[dict]:
    from collections import deque

    cached = _uia_find_all_cached(start_root, tuple(INTERACTIVE_TYPES)) if use_cached else None
    if cached is not None:
        seen = set()
        buckets = {"exact": [], "partial": [], "fuzzy": [], "sim": [], "text": []}
        for cname, ctype, cx, cy in cached:
            _score_ui_node(cname, ctype, cx, cy, needle, tokens, seen, buckets)
        hits = _pick_ui_matches(buckets)
        if not hits and len(cached) >= 2000:
            compact = _uia_find_all_cached(start_root, _COMPACT_INTERACTIVE_TYPES)
            if compact:
                for cname, ctype, cx, cy in compact:
                    _score_ui_node(cname, ctype, cx, cy, needle, tokens, seen, buckets)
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
                _score_ui_node(cname, ctype, cx, cy, needle, tokens, seen, buckets)
            hits = _pick_ui_matches(buckets)
            if hits:
                return hits
        # Fallback for hover-only / CSS-faded Buttons inside viewport marked IsOffscreen in CEF/Electron
        return _find_hover_buttons(start_root, needle, tokens, seen)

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
                    hit = _score_ui_node(cname, ctype, cx, cy, needle, tokens, seen, buckets)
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


def _find_ui_elements_by_name(target: str, scope: str = "active", max_depth: int = 22) -> list[dict]:
    """Search across the UI tree for a named element (cached C++ UIA first, BFS fallback, plus episode/slash matching)."""
    import re

    needle = re.sub(r"\.\.\.+$", "", target.strip().lower()).strip()
    tokens = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", needle) if len(t) >= 2]

    def _search_root(r, q_str: str, q_toks: list[str], b_budget: float, b_depth: int, allow_cached: bool = True, skip_docs: bool = False) -> list[dict]:
        hits = _bfs_find_in_root(r, q_str, q_toks, budget=b_budget, max_depth=b_depth, use_cached=allow_cached, skip_documents=skip_docs)
        if hits:
            return hits
        if "/" in q_str:
            for part in (p.strip() for p in q_str.split("/") if len(p.strip()) >= 2):
                p_toks = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", part) if len(t) >= 2]
                hits = _bfs_find_in_root(r, part, p_toks, budget=b_budget * 0.5, max_depth=b_depth, use_cached=allow_cached, skip_documents=skip_docs)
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
                return _search_root(root, q_chrome, c_toks, 0.14, 6, allow_cached=False, skip_docs=True)
        hits = _search_root(root, needle, tokens, 0.45, max_depth, allow_cached=True, skip_docs=False)
        if not hits and chrome_alias:
            c_toks = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", chrome_alias) if len(t) >= 2]
            return _search_root(root, chrome_alias, c_toks, 0.18, max_depth, allow_cached=True, skip_docs=False)
        return hits


def _collect_screen_text(max_depth: int = 10, max_items: int = 80) -> list[str]:
    """Collect visible readable text from the active window via UI Automation."""
    lines: list[str] = []
    seen: set[str] = set()
    with auto.UIAutomationInitializerInThread():
        root = _uia_root("active")
        if not root or not root.Exists(0, 0):
            return []
        stack = [(root, 0)]
        while stack and len(lines) < max_items:
            ctrl, depth = stack.pop()
            if depth > max_depth:
                continue
            try:
                ctype = ctrl.ControlTypeName
                cname = (ctrl.Name or "").strip()
                if ctype in ("TextControl", "DocumentControl", "EditControl", "HeaderControl", "TitleBarControl", "ButtonControl", "TabItemControl", "HyperlinkControl", "ListItemControl") and cname:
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


def _screen_thumb() -> np.ndarray | None:
    """Capture a tiny 64x36 grayscale thumbnail for fast before/after click change detection."""
    try:
        thumb = ImageGrab.grab().convert("L").resize((64, 36), Image.Resampling.BILINEAR)
        return np.asarray(thumb, dtype=np.float32)
    except Exception:
        return None


def _thumb_changed(before_thumb: np.ndarray, after_thumb: np.ndarray) -> bool:
    """Detect both full-screen shifts and localized sidebar updates (e.g. WhatsApp filter list)."""
    diff = np.abs(after_thumb - before_thumb)
    return float(diff.mean()) >= 1.2 or int((diff > 12.0).sum()) >= 14


def _verify_after_action(
    result: dict,
    delay: float = 0.18,
    before_thumb: np.ndarray | None = None,
    force_wait: bool = False,
) -> tuple[dict, str | None]:
    """Wait briefly for UI to settle (short-circuiting early once visual change appears), then attach screenshot."""
    if before_thumb is not None:
        if force_wait:
            time.sleep(delay)
            after_thumb = _screen_thumb()
            changed = after_thumb is not None and _thumb_changed(before_thumb, after_thumb)
        else:
            first_wait = min(0.08, delay)
            time.sleep(first_wait)
            after_thumb = _screen_thumb()
            changed = after_thumb is not None and _thumb_changed(before_thumb, after_thumb)
            if not changed and delay > first_wait:
                time.sleep(delay - first_wait)
                after_thumb = _screen_thumb()
                if after_thumb is not None:
                    changed = _thumb_changed(before_thumb, after_thumb)
        if after_thumb is not None:
            result["screen_changed"] = changed
            if not changed:
                result["warning"] = (
                    "The screen did not visually change after this action. "
                    "Do NOT claim it succeeded; inspect the updated screenshot or call list_ui_elements before retrying."
                )
    else:
        time.sleep(delay)
    result["active_window"] = _active_window_title()
    result["verify"] = "Inspect the fresh screenshot attached before/with this tool response to verify the action succeeded."
    try:
        return result, capture_screen_jpeg_b64(grid=True)
    except Exception:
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
APP_EXIT = threading.Event()
_PLANNER_COOLDOWN_UNTIL = 0.0
_LAST_SEARCH_CLICK_TS = 0.0
_LAST_CLICKED_UI_TARGET = ""
_LAST_SEARCH_TYPED = ""
_LAST_SEARCH_TYPED_TS = 0.0
STOP_WORDS = ("stop", "cancel", "abort", "never mind", "nevermind", "wait", "ruko", "aapu", "terminate", "quit", "shut down", "shutdown")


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


def _type_unicode_text(text: str, interval: float = 0.012):
    """Type Unicode/ASCII text smoothly letter by letter via Win32 SendInput."""
    import ctypes.wintypes as wt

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

    norm = text.replace("\r\n", "\n")
    for ch in norm:
        if ch == "\n":
            pyautogui.press("enter", _pause=False)
        elif ch.isascii():
            pyautogui.write(ch, _pause=False)
        else:
            raw = ch.encode("utf-16-le")
            units = [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]
            for code in units:
                down = (INPUT * 1)(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, 0))))
                up = (INPUT * 1)(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0))))
                if user32.SendInput(1, down, cb_size) != 1:
                    _paste_unicode_text(norm)
                    return
                time.sleep(0.002)
                if user32.SendInput(1, up, cb_size) != 1:
                    _paste_unicode_text(norm)
                    return
        if interval > 0:
            time.sleep(interval)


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


def _matching_windows(needle: str, exclude_browsers: bool = False) -> list:
    """Return open windows matching needle (accent/spacing-insensitive for browser names)."""
    f_needle = _fold_ascii(needle.strip())
    if not f_needle:
        return []
    compact_needle = "".join(ch for ch in f_needle if ch.isalnum()) if (" " not in f_needle and len(f_needle) >= 5) else ""
    hits = []
    for w in pyautogui.getAllWindows():
        if not w.title:
            continue
        f_title = _fold_ascii(w.title.strip())
        if f_title in ("jarvis", "jarviscaption") and f_needle not in ("jarvis", "jarviscaption"):
            continue
        matched = f_needle in f_title or (
            compact_needle and compact_needle in "".join(ch for ch in f_title if ch.isalnum())
        )
        if not matched:
            continue
        if exclude_browsers and any(b in f_title for b in ("chrome", "edge", "firefox", "brave", "coc coc")):
            continue
        hits.append(w)
    hits.sort(
        key=lambda w: (
            0 if getattr(w, "visible", True) else 1,
            0 if (getattr(w, "isMinimized", False) or (getattr(w, "width", 200) > 80 and getattr(w, "height", 200) > 60)) else 1,
            0 if getattr(w, "isActive", False) else 1,
            -(max(0, getattr(w, "width", 200)) * max(0, getattr(w, "height", 200))),
        )
    )
    return hits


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
        ctrl = auto.ControlFromHandle(hwnd)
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
    """Close a single browser tab (active or inactive) cleanly and verify tab count dropped."""
    pyautogui.moveTo(tab["cx"], tab["cy"], duration=0.02)
    pyautogui.middleClick(tab["cx"], tab["cy"])
    time.sleep(0.10)
    if len(_get_browser_tabs(win)) < prev_count:
        return True
    # Fallback: look for child Close button on that TabItem
    with auto.UIAutomationInitializerInThread():
        ctrl = auto.ControlFromHandle(win._hWnd)
        if ctrl and ctrl.Exists(0, 0):
            from collections import deque
            q = deque([(ctrl, 0)])
            while q:
                c, d = q.popleft()
                if c.ControlTypeName == "TabItemControl":
                    rc = c.BoundingRectangle
                    if rc and rc.left <= tab["cx"] <= rc.right and rc.top <= tab["cy"] <= rc.bottom:
                        for ch in c.GetChildren():
                            if ch.ControlTypeName == "ButtonControl":
                                brc = ch.BoundingRectangle
                                if brc and brc.width() > 4 and brc.height() > 4:
                                    pyautogui.click((brc.left + brc.right) // 2, (brc.top + brc.bottom) // 2)
                                    time.sleep(0.10)
                                    return len(_get_browser_tabs(win)) < prev_count
                elif d < 8:
                    for ch in c.GetChildren():
                        q.append((ch, d + 1))
    return False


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
        return _verify_after_action(
            {"ok": closed, "closed_tab": hit["title"], "remaining_tabs": [t["title"] for t in _get_browser_tabs(win)]},
            delay=0.10,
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


def _get_start_apps(force_refresh: bool = False) -> list[tuple[str, str]]:
    """Enumerate installed Windows apps via shell:AppsFolder plus Start Menu/Desktop .lnk shortcuts."""
    global _START_APPS_CACHE
    with _START_APPS_LOCK:
        if not force_refresh and _START_APPS_CACHE is not None and (time.monotonic() - _START_APPS_CACHE[0]) < 300.0:
            return _START_APPS_CACHE[1]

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


def _launch_start_app(app_name: str, target: str) -> tuple[dict, str | None]:
    """Launch an installed Start Menu / shell:AppsFolder app and focus its window if it appears."""
    before_title = _active_window_title()
    before_thumb = _screen_thumb()
    if ":\\" in target:
        os.startfile(target)
    else:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{target}"])

    needle = app_name.lower()
    words = needle.split()
    first_tok = words[0] if len(words) >= 2 and len(words[0]) >= 3 else ""
    deadline = time.monotonic() + 0.9
    while time.monotonic() < deadline:
        win = _find_app_window(needle, exclude_browsers=True) or (
            _find_app_window(first_tok, exclude_browsers=True) if first_tok else None
        )
        if win:
            try:
                if win.isMinimized:
                    win.restore()
                win.activate()
            except Exception:
                pass
            return _verify_after_action(
                {"ok": True, "opened": app_name, "window": win.title, "source": "windows_start_apps"},
                delay=0.10,
                before_thumb=before_thumb,
            )
        cur = _active_window_title()
        if cur and cur != before_title and cur.lower() != "jarvis":
            return _verify_after_action(
                {"ok": True, "opened": app_name, "window": cur, "source": "windows_start_apps"},
                delay=0.10,
                before_thumb=before_thumb,
            )
        time.sleep(0.15)
    # Don't run before_thumb diff on slow-starting apps so we don't emit a false failure warning.
    return _verify_after_action(
        {
            "ok": True,
            "opened": app_name,
            "launching": True,
            "source": "windows_start_apps",
            "note": f"Launched {app_name}; allow a moment for its window to initialize instead of calling open_app again.",
        },
        delay=0.05,
    )


def _open_via_windows_search(query: str) -> tuple[dict, str | None]:
    """Open an app or system tool via live Windows Start Search (Win -> type -> Enter)."""
    pyautogui.press("win")
    time.sleep(0.45)
    _type_unicode_text(query, interval=0.012)
    time.sleep(0.65)
    pyautogui.press("enter")
    return _verify_after_action({"ok": True, "opened": query, "source": "windows_search"}, delay=0.6)


def _launch_spotify_desktop() -> tuple[dict, str | None] | None:
    """Focus or launch Spotify Desktop cleanly via exe, alias, Start shortcut, URI, or taskbar."""
    existing = _find_app_window("spotify", exclude_browsers=True)
    if existing:
        try:
            if existing.isMinimized:
                existing.restore()
            existing.activate()
        except Exception:
            pass
        return _verify_after_action({"ok": True, "focused": existing.title}, delay=0.14)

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
        tb_hits = _find_ui_elements_by_name("spotify", scope="taskbar")
        if tb_hits:
            pyautogui.click(tb_hits[0]["cx"], tb_hits[0]["cy"])
            launched = "taskbar:spotify"

    if not launched:
        return None

    deadline = time.monotonic() + 2.2
    while time.monotonic() < deadline:
        win = _find_app_window("spotify", exclude_browsers=True)
        if win:
            try:
                if win.isMinimized:
                    win.restore()
                win.activate()
            except Exception:
                pass
            return _verify_after_action({"ok": True, "opened": launched, "window": win.title}, delay=0.14)
        time.sleep(0.15)
    return _verify_after_action({"ok": True, "opened": launched}, delay=0.25)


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
_VIDEO_SITE_HINTS = ("instagram", "reel", "youtube", "netmirror", "netflix", "twitch", "hotstar", "prime video")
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


def _is_browser_fullscreen(scope: str = "active") -> bool:
    """Return True when a browser document fills the entire screen (HTML5/F11 fullscreen)."""
    if scope != "active":
        return False
    try:
        sw, sh = pyautogui.size()
        with auto.UIAutomationInitializerInThread():
            root = _uia_root(scope)
            if not root or not root.Exists(0, 0):
                return False
            doc = _browser_document_root(root)
            if doc is None:
                return False
            rc = doc.BoundingRectangle
            return bool(
                rc
                and rc.top <= 12
                and rc.left <= 12
                and (rc.right - rc.left) >= sw - 20
                and (rc.bottom - rc.top) >= sh - 20
            )
    except Exception:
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


def _find_muted_speaker_button(scope: str = "active") -> dict | None:
    """Find a currently-muted speaker toggle button (never matching active 'Mute') so sound-up requests unmute first."""
    for alias in _MUTED_SPEAKER_ALIASES:
        hits = _find_ui_elements_by_name(alias, scope=scope)
        for h in hits:
            low_n = h["name"].lower().strip()
            if h["type"] not in ("Button", "MenuItem", "ToggleButton", "Hyperlink"):
                continue
            if low_n == "mute" or low_n.startswith("mute "):
                continue
            if any(m in low_n for m in ("unmute", "muted", "sound off")):
                return h
    return None


def _find_active_mute_button(scope: str = "active") -> dict | None:
    """Find a currently-unmuted Mute toggle button (never matching 'Unmute') for clean mute requests."""
    for alias in ("mute", "mute audio", "mute video", "mute sound"):
        hits = _find_ui_elements_by_name(alias, scope=scope)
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
    """Search UIA (and hover video controls if needed) for related slider/speaker/audio buttons in any app."""

    def _scan_once() -> list[dict]:
        if want_mute:
            mute_btn = _find_active_mute_button(scope=scope)
            if mute_btn is not None:
                return [mute_btn]
        if want_slider:
            for vol_alias in ("change volume", "volume", "volume slider", "master volume", "audio volume", "sound volume"):
                if vol_alias == target:
                    continue
                vol_hits = _find_ui_elements_by_name(vol_alias, scope=scope)
                sl_hits = [c for c in vol_hits if c["type"] == "Slider"]
                if sl_hits:
                    return sl_hits
        muted_btn = _find_muted_speaker_button(scope=scope) if want_up else None
        if muted_btn is not None:
            return [muted_btn]
        if want_up:
            btn_aliases = ("toggle audio", "speaker", "audio", "sound", "volume", "change volume")
        elif want_mute:
            btn_aliases = ("mute", "toggle audio", "audio is playing", "speaker", "audio", "sound", "volume")
        else:
            btn_aliases = ("unmute", "toggle audio", "audio is muted", "audio is playing", "speaker", "audio", "sound", "mute", "volume")
        for alias_q in btn_aliases:
            if alias_q == target:
                continue
            hits = _find_ui_elements_by_name(alias_q, scope=scope)
            if not hits:
                continue
            btn_hits = [c for c in hits if c["type"] in ("Button", "MenuItem", "ToggleButton")]
            if want_up:
                btn_hits = [
                    c for c in btn_hits
                    if c["name"].lower().strip() != "mute" and not c["name"].lower().strip().startswith("mute ")
                ]
            picked = btn_hits or (hits if not want_up else [])
            if picked:
                return picked
        return []

    found = _scan_once()
    if found or scope != "active":
        return found
    v_area = _find_video_click_target(scope=scope)
    if v_area:
        pyautogui.moveTo(v_area[0]["cx"], v_area[0]["cy"], duration=0.04)
        time.sleep(0.16)
        found = _scan_once()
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
    return len(n_joined) >= 3 and n_joined in c_joined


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


def _find_search_edit(scope: str = "active", split_sidebar: bool = False) -> list[dict]:
    """Find the active app/page's search Edit box even when non-empty typed text hides its placeholder name."""
    sw, sh = pyautogui.size()
    with auto.UIAutomationInitializerInThread():
        root = _uia_root(scope)
        if not root or not root.Exists(0, 0):
            return []
        doc = _browser_document_root(root)
        start_root = doc if doc is not None else root
        edits = _uia_find_all_cached(start_root, ("EditControl", "ComboBoxControl"), include_unnamed=True) or []
        hits = []
        for cname, ctype, cx, cy in edits:
            low = cname.lower()
            if any(w in low for w in _COMPOSE_INPUT_EXCLUDE_WORDS) or low == "message":
                continue
            if 0 < cy < sh * 0.45 and (not split_sidebar or cx < sw * 0.48):
                hits.append({"name": cname or "Search", "type": ctype.replace("Control", ""), "cx": cx, "cy": cy})
        hits.sort(
            key=lambda h: (
                0 if (split_sidebar and h["cx"] < sw * 0.38 and h["cy"] >= sh * 0.11) else (1 if split_sidebar else 0),
                h["cy"],
                h["cx"],
            )
        )
        return hits[:1]


def _find_whatsapp_search_edit(scope: str = "active") -> list[dict]:
    """Find the top-left WhatsApp search Edit box even when non-empty text hides its placeholder name."""
    return _find_search_edit(scope=scope, split_sidebar=True)


def _perform_xy_click(px: int, py: int, button: str = "left", double: bool = False, extra: dict | None = None) -> tuple[dict, str | None]:
    """Click a validated screen pixel coordinate and return a verification screenshot."""
    sw, sh = pyautogui.size()
    cx = max(1, min(sw - 2, int(px)))
    cy = max(1, min(sh - 2, int(py)))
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
    return _verify_after_action(payload, before_thumb=before_thumb)


def run_tool(name: str, args: dict) -> tuple[dict, str | None]:
    """Execute a desktop tool safely. Returns (response_dict, optional_jpeg_b64)."""
    global _LAST_SEARCH_CLICK_TS, _LAST_CLICKED_UI_TARGET, _LAST_SEARCH_TYPED, _LAST_SEARCH_TYPED_TS, _PREFERRED_BROWSER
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
    if name == "list_ui_elements":
        scope = "taskbar" if str(args.get("scope") or "active").lower() == "taskbar" else "active"
        query = str(args.get("query") or "").strip()
        items = _collect_ui_elements(scope=scope, max_depth=14, max_items=40 if query else 250, query=query)
        via = "uia"
        if query and not items and scope == "active":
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

        candidates = _find_ui_elements_by_name(target, scope=scope)
        win_low = _active_window_title().lower()
        is_wa = scope == "active" and "whatsapp" in win_low
        is_split_chat = scope == "active" and any(k in win_low for k in _SPLIT_CHAT_APP_HINTS)
        is_spotify = scope == "active" and "spotify" in win_low
        cleared_search_fallback = False

        def _is_non_compose_search_edit(c: dict, sw_v: int, sh_v: int) -> bool:
            if c["type"] not in ("Edit", "ComboBox"):
                return False
            low_c = c["name"].lower()
            if any(w in low_c for w in _COMPOSE_INPUT_EXCLUDE_WORDS) or low_c == "message":
                return False
            if is_split_chat and not (0 < c["cx"] < sw_v * 0.48 and 0 < c["cy"] < sh_v * 0.45):
                return False
            return True

        if scope == "active" and (target in _SEARCH_BOX_EXPLICIT_TARGETS or ((is_wa or is_spotify) and target == "search") or is_split_chat):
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
                    else ("search or start a new chat", "search input textbox", "search name or number", "search messages")
                ),
            }.get(target, ())
            if target in _SEARCH_BOX_EXPLICIT_TARGETS or ((is_wa or is_spotify) and target == "search"):
                matching_edits = [c for c in candidates if _is_non_compose_search_edit(c, sw_s, sh_s)]
                if not matching_edits:
                    for alias in search_aliases:
                        hits = _find_ui_elements_by_name(alias, scope=scope)
                        matching_edits = [c for c in hits if _is_non_compose_search_edit(c, sw_s, sh_s)]
                        if matching_edits:
                            break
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
                elif target in _SEARCH_BOX_EXPLICIT_TARGETS or is_wa or is_spotify:
                    candidates = _find_search_edit(scope=scope, split_sidebar=is_wa or is_split_chat)
            elif not candidates:
                for alias in search_aliases:
                    hits = _find_ui_elements_by_name(alias, scope=scope)
                    if hits:
                        candidates = hits
                        break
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
        play_query_target = recent_sp_query or target
        if (
            is_spotify
            and str(args.get("button", "left")).lower() == "left"
            and not args.get("double")
            and (
                bool(recent_sp_query)
                or (
                    not is_chrome_or_action
                    and not target.startswith(("play ", "pause", "stop", "open ", "view ", "show ", "like", "save", "add ", "follow", "share", "copy"))
                    and (not candidates or not any(c["type"] == "Button" for c in candidates))
                )
            )
        ):
            _, sh_sp = pyautogui.size()
            play_hits = _find_ui_elements_by_name(f"play {play_query_target}", scope=scope)
            valid_play = [
                h for h in play_hits
                if h["name"].lower().startswith(("play ", "play\xa0"))
                and _spotify_tokens_match(play_query_target, h["name"])
            ]
            main_play = [h for h in valid_play if h["cy"] < int(sh_sp * 0.80)]
            if main_play:
                valid_play = main_play
            play_btns = _sort_ui_reading_order([h for h in valid_play if h["type"] == "Button"])
            play_rows = _sort_ui_reading_order([h for h in valid_play if h["type"] in ("DataItem", "ListItem", "TableItem")])
            if not play_btns and not play_rows and candidates and not recent_sp_query:
                try:
                    sw_c, sh_c = pyautogui.size()
                    card_cand = next(
                        (c for c in candidates if 0.16 * sw_c < c["cx"] < 0.90 * sw_c and 0.14 * sh_c < c["cy"] < 0.80 * sh_c),
                        None,
                    )
                    if card_cand is not None:
                        with auto.UIAutomationInitializerInThread():
                            r_sp = _uia_root(scope)
                            if r_sp and r_sp.Exists(0, 0):
                                d_sp = _browser_document_root(r_sp) or r_sp
                                h_btns = _uia_find_all_cached(d_sp, ("ButtonControl",), allow_offscreen_in_view=True) or []
                                near_btns = [
                                    {"name": cn, "type": "Button", "cx": bx, "cy": by, "_hover_only": True}
                                    for cn, _, bx, by in h_btns
                                    if cn.lower().startswith(("play ", "play\xa0"))
                                    and by < int(sh_c * 0.80)
                                    and abs(bx - card_cand["cx"]) <= 320
                                    and abs(by - card_cand["cy"]) <= 150
                                ]
                                if near_btns:
                                    play_btns = _sort_ui_reading_order(near_btns)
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
        if not candidates and is_close_req:
            for close_q in ("close", "dismiss"):
                if close_q == target:
                    continue
                close_hits = _find_ui_elements_by_name(close_q, scope=scope)
                if close_hits:
                    btn_hits = [c for c in close_hits if c["type"] in ("Button", "Hyperlink", "MenuItem")]
                    candidates = btn_hits or close_hits
                    break
        has_slider_arg = args.get("adjust") is not None or args.get("percent") is not None
        adj_low = str(args.get("adjust") or "").strip().lower()
        is_audio_req = any(w in target for w in _AUDIO_CONTROL_WORDS) or has_slider_arg
        want_mute = (
            adj_low in ("min", "mute", "0") and args.get("percent") is None
        ) or ("mute" in target and "unmute" not in target and "muted" not in target)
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
        if not candidates and scope == "active" and is_fullscreen_req:
            for fs_alias in ("fullscreen", "full screen", "enter full screen", "enter fullscreen", "exit full screen", "toggle fullscreen"):
                if fs_alias == target:
                    continue
                fs_hits = _find_ui_elements_by_name(fs_alias, scope=scope)
                if fs_hits:
                    btn_hits = [c for c in fs_hits if c["type"] in ("Button", "MenuItem", "Hyperlink")]
                    candidates = btn_hits or fs_hits
                    break
            if not candidates:
                v_area = _find_video_click_target(scope=scope)
                if v_area:
                    pyautogui.moveTo(v_area[0]["cx"], v_area[0]["cy"], duration=0.04)
                    time.sleep(0.18)
                    for fs_alias in ("fullscreen", "full screen", "enter full screen", "enter fullscreen", "exit full screen"):
                        fs_hits = _find_ui_elements_by_name(fs_alias, scope=scope)
                        if fs_hits:
                            btn_hits = [c for c in fs_hits if c["type"] in ("Button", "MenuItem", "Hyperlink")]
                            candidates = btn_hits or fs_hits
                            break
        is_pause_req = target in _VIDEO_PAUSE_TARGETS
        is_play_req = target in _VIDEO_PLAY_TARGETS
        if not candidates and scope == "active" and (is_pause_req or is_play_req):
            short_alias = "pause" if is_pause_req else "play"
            if target != short_alias:
                alias_hits = _find_ui_elements_by_name(short_alias, scope=scope)
                btn_hits = [c for c in alias_hits if c["type"] in ("Button", "MenuItem")]
                candidates = btn_hits or alias_hits
        if not candidates and scope == "active":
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
        if not candidates and scope == "active" and (is_pause_req or is_play_req):
            win_low = _active_window_title().lower()
            if target not in ("pause", "play", "resume") or any(v in win_low for v in _VIDEO_SITE_HINTS):
                v_hits = _find_video_click_target(scope=scope)
                if v_hits:
                    candidates = v_hits
                    via_video = True

        if not candidates:
            sw, _ = pyautogui.size()
            avail = _collect_ui_elements(scope=scope, max_depth=14, max_items=250)
            action_types = {"Button", "TabItem", "Edit", "ComboBox", "MenuItem", "Slider", "CheckBox", "RadioButton"}
            avail.sort(key=lambda e: (0 if e["type"] in action_types else 1, 0 if e["cx"] >= sw * 0.18 else 1))
            som_img = capture_screen_jpeg_b64(grid=True, som=True)
            som_tags = get_som_tags_summary()
            err_payload = {
                "ok": False,
                "active_window": _active_window_title(),
                "error": f"UI element '{target}' not found in {scope}. Use a matching name, click_tag(tag_id) from numbered screenshot badges, or (x, y) from available_elements.",
                "available_elements": _format_ui_items(avail, limit=40),
            }
            if som_tags:
                err_payload["tags"] = som_tags
            if "search" in target and scope == "active":
                err_payload["hint"] = (
                    "No accessible Search text element was found inside the webpage. "
                    "If the webpage shows an unlabeled magnifying-glass Search icon, click its numbered badge via click_tag(tag_id) or (x, y) via click_screen — "
                    "NEVER click the browser's Address and search bar."
                )
            elif is_fullscreen_req and scope == "active":
                err_payload["hint"] = (
                    "No labeled Fullscreen button was exposed (player controls are hovered). "
                    "Click the bottom-right fullscreen [ ] icon via click_tag(tag_id) from the screenshot badges, or double-click the video frame via click_screen(x, y, double=True)."
                )
            elif is_close_req and scope == "active":
                err_payload["hint"] = (
                    "No labeled 'Close' button was exposed — pick the top-left or top-right corner '(Button icon)' / '✕' badge "
                    "(prefer pos 'top-left' / 'top-right' with xy[1] < 400; NEVER click 'bottom-*' player controls like subtitles or settings) "
                    "from tags and call click_tag(tag_id). Do NOT repeat Escape or open a browser search tab, and do NOT claim it closed."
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
                elif any(w in target for w in ("play", "start", "resume")):
                    play_btns = [c for c in candidates if c["type"] == "Button"]
                    if play_btns:
                        candidates = [play_btns[0]]
                    else:
                        pref = [c for c in candidates if c["type"] in ("DataItem", "ListItem", "TableItem")]
                        candidates = [pref[0] if pref else first]
                else:
                    links = [c for c in candidates if c["type"] == "Hyperlink"]
                    candidates = [links[0] if links else first]
            elif args.get("double"):
                rows = [c for c in candidates if c["type"] in ("DataItem", "ListItem", "TableItem")]
                if rows:
                    candidates = rows[:1]
            elif target in ("open", "save", "cancel"):
                btns = [c for c in candidates if c["type"] == "Button" and c["name"].lower() == target]
                if btns:
                    candidates = [max(btns, key=lambda c: c["cy"])]
            elif target == "cart":
                import re as _re_cart
                cart_links = [c for c in candidates if _re_cart.match(r"^(?:\d+\s+)?cart$|^(?:view|go to)\s+cart$", c["name"].strip().lower())]
                if len(cart_links) == 1:
                    candidates = cart_links
                elif len(cart_links) > 1:
                    candidates = [min(cart_links, key=lambda c: (c["cy"], -c["cx"]))]
            elif target in ("play", "pause", "stop", "next", "previous", "close", "send", "attach", "back", "go back", "come back", "previous page", "home", "mute", "unmute", "calls", "chats", "status", "updates", "communities"):
                norm_btn = _BROWSER_CHROME_ALIAS_MAP.get(target, target)
                action_hits = [c for c in candidates if c["type"] in ("Button", "TabItem", "MenuItem")]
                if action_hits:
                    candidates = action_hits
                    exact_btns = [c for c in candidates if c["name"].lower() == norm_btn]
                    if len(exact_btns) == 1:
                        candidates = exact_btns
            else:
                import re as _re
                starts = [
                    c for c in candidates
                    if _re.sub(r"^\d+\s+unread\s+messages?\s+", "", c["name"].lower()).startswith(target)
                ]
                if len(starts) == 1:
                    candidates = starts
                elif len(starts) > 1:
                    exact_starts = [c for c in starts if c["name"].lower() == target]
                    if len(exact_starts) == 1:
                        candidates = exact_starts
        multi_candidates = list(candidates) if len(candidates) > 1 else []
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
        before_thumb = _screen_thumb()
        pyautogui.moveTo(click_cx, click_cy, duration=0.03)
        if match.get("_hover_only"):
            time.sleep(0.18 if is_close_req else 0.06)
        if args.get("double") or auto_dbl:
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
        if selected_search or cleared_search_fallback:
            _LAST_SEARCH_CLICK_TS = time.monotonic()
            _LAST_CLICKED_UI_TARGET = "search"
            _LAST_SEARCH_TYPED = ""
            _LAST_SEARCH_TYPED_TS = 0.0
            time.sleep(0.05)
            pyautogui.hotkey("ctrl", "a")
            pyautogui.press("backspace")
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
        res_payload, res_img = _verify_after_action(payload, delay=0.26 if is_search_trigger else 0.18, before_thumb=before_thumb)
        if res_payload.get("type") in ("Edit", "ComboBox") and not is_search_trigger:
            res_payload.pop("warning", None)
        if res_payload.get("screen_changed") is False and scope == "active" and res_payload.get("type") not in ("Edit", "ComboBox"):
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
        return res_payload, res_img

    if name == "list_open_windows":
        titles = sorted({t.strip() for t in pyautogui.getAllTitles() if t and t.strip()})
        return {"ok": True, "active_window": _active_window_title(), "open_windows": titles}, None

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
        f_title = _fold_ascii(title)
        browser_names = ("google chrome", "microsoft edge", "coc coc", "mozilla firefox", "brave")
        is_browser_win = any(b in f_title for b in browser_names)
        if is_browser_win and not wants_whole_browser:
            before_thumb = _screen_thumb()
            try:
                if win.isMinimized:
                    win.restore()
                    win.activate()
                    time.sleep(0.05)
                elif not getattr(win, "isActive", False):
                    win.activate()
                    time.sleep(0.05)
            except Exception:
                pass
            pyautogui.hotkey("ctrl", "w")
            return _verify_after_action({"ok": True, "closed_tab_in": title}, delay=0.14, before_thumb=before_thumb)
        if _PREFERRED_BROWSER and _PREFERRED_BROWSER in f_title:
            _PREFERRED_BROWSER = ""
        before_thumb = _screen_thumb()
        try:
            win.close()
        except Exception as e:
            return {"ok": False, "error": f"Failed to close '{title}': {e}"}, None
        still_open = True
        deadline = time.monotonic() + 0.55
        while time.monotonic() < deadline:
            if not any(w for w in pyautogui.getAllWindows() if w.title == title):
                still_open = False
                break
            time.sleep(0.10)
        if still_open:
            if not any(w for w in pyautogui.getAllWindows() if w.title == title):
                still_open = False
            else:
                _activate_window(win)
                time.sleep(0.06)
                if any(w for w in pyautogui.getAllWindows() if w.title == title):
                    pyautogui.hotkey("alt", "f4")
                    deadline2 = time.monotonic() + 0.45
                    while time.monotonic() < deadline2:
                        if not any(w for w in pyautogui.getAllWindows() if w.title == title):
                            still_open = False
                            break
                        time.sleep(0.10)
                else:
                    still_open = False
        if still_open:
            return _verify_after_action(
                {"ok": False, "error": f"Window '{title}' did not close after Close and Alt+F4."},
                delay=0.05,
                before_thumb=before_thumb,
            )
        return _verify_after_action({"ok": True, "closed": title}, delay=0.05, before_thumb=before_thumb)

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
        b64 = capture_screen_jpeg_b64(grid=True, som=True)
        som_tags = get_som_tags_summary()
        try:
            ui_items = _format_ui_items(_collect_ui_elements("active", max_items=60))
        except Exception:
            ui_items = []
        try:
            visible_text = _collect_screen_text(max_items=80)
        except Exception:
            visible_text = []
        try:
            taskbar_items = _format_ui_items(_collect_ui_elements("taskbar", max_items=30))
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
        if raw == "spotify":
            launched_res = _launch_spotify_desktop()
            if launched_res is not None:
                return launched_res
        browser_key = _browser_key_for_name(raw_input)
        if browser_key:
            _PREFERRED_BROWSER = browser_key
            existing = _find_app_window(browser_key, exclude_browsers=False)
            if existing:
                _activate_window(existing)
                return _verify_after_action({"ok": True, "focused": existing.title, "opened": browser_key}, delay=0.14)
            exe = _find_browser_exe(browser_key)
            if exe:
                subprocess.Popen([exe])
                deadline = time.monotonic() + 1.1
                while time.monotonic() < deadline:
                    win = _find_app_window(browser_key, exclude_browsers=False)
                    if win:
                        _activate_window(win)
                        return _verify_after_action({"ok": True, "opened": browser_key, "window": win.title}, delay=0.14)
                    time.sleep(0.12)
                return _verify_after_action({"ok": True, "opened": browser_key, "exe": exe}, delay=0.25)
        url = _resolve_url(raw_input)
        if url:
            if req_browser:
                _PREFERRED_BROWSER = req_browser
            if "web.whatsapp.com" in url:
                matches = _matching_windows("whatsapp")
                if req_browser:
                    matches = [m for m in matches if req_browser in _fold_ascii(m.title)]
                if matches:
                    _activate_window(matches[0])
                    return _verify_after_action({"ok": True, "focused": matches[0].title, "opened": url}, delay=0.25)
            target_browser = req_browser or _active_or_preferred_browser()
            if target_browser:
                browser_exe = _find_browser_exe(target_browser)
                if browser_exe:
                    subprocess.Popen([browser_exe, url])
                    win = _find_app_window(target_browser, exclude_browsers=False)
                    if win:
                        _activate_window(win)
                    return _verify_after_action({"ok": True, "opened": url, "browser": target_browser}, delay=0.55)
            webbrowser.open(url)
            return _verify_after_action({"ok": True, "opened": url}, delay=0.55)
        if raw in ALLOWED_APPS:
            subprocess.Popen(ALLOWED_APPS[raw])
            return _verify_after_action({"ok": True, "opened": raw}, delay=0.55)
        existing = _find_app_window(raw, exclude_browsers=True)
        if existing:
            _activate_window(existing)
            return _verify_after_action({"ok": True, "focused": existing.title, "opened": raw_input}, delay=0.14)
        start_match = _find_start_app(raw_input)
        if start_match:
            try:
                return _launch_start_app(*start_match)
            except Exception:
                pass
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
        return _perform_xy_click(
            entry["cx"],
            entry["cy"],
            button=raw_btn,
            double=bool(args.get("double")),
            extra={"clicked_tag": tid, "label": entry["name"], "type": entry["type"]},
        )

    if name == "click_screen":
        if args.get("x") is None or args.get("y") is None:
            return {"ok": False, "error": "Both x and y coordinates (0..1000) are required."}, None
        px, py, _, _ = _resolve_screen_xy(float(args["x"]), float(args["y"]))
        raw_btn = str(args.get("button", "left")).lower()
        return _perform_xy_click(px, py, button=raw_btn, double=bool(args.get("double")))

    if name == "type_text":
        before = _active_window_title()
        before_thumb = _screen_thumb()
        text = str(args.get("text") or "")
        if text:
            step_delay = min(0.014, 3.5 / max(1, len(text)))
            _type_unicode_text(text, interval=step_delay)
        requested_submit = bool(args.get("press_enter"))
        whatsapp_search_box = "whatsapp" in before.lower() and "search" in _LAST_CLICKED_UI_TARGET
        suppressed_enter = False
        if requested_submit and whatsapp_search_box:
            submitted = False
            suppressed_enter = True
        else:
            submitted = requested_submit
        if submitted:
            pyautogui.press("enter")
        from_search = (time.monotonic() - _LAST_SEARCH_CLICK_TS) < 10.0 or ("spotify" in before.lower() and bool(text))
        if (from_search or whatsapp_search_box) and text.strip():
            _LAST_SEARCH_TYPED = text.strip().lower()
            _LAST_SEARCH_TYPED_TS = time.monotonic()
        _LAST_SEARCH_CLICK_TS = 0.0
        _LAST_CLICKED_UI_TARGET = ""
        if submitted and text and from_search:
            post_thumb = _screen_thumb()
            t_start = time.monotonic()
            time.sleep(0.38)
            if post_thumb is not None:
                while (time.monotonic() - t_start) < 1.15:
                    cur = _screen_thumb()
                    if cur is not None and float(np.abs(cur - post_thumb).mean()) >= 1.3:
                        time.sleep(0.22)
                        break
                    time.sleep(0.15)
            res_payload, res_img = _verify_after_action(
                {
                    "ok": True,
                    "typed_into": before,
                    "typed_len": len(text),
                    "submitted": True,
                    "search_submitted": True,
                    "next_step": (
                        "Search submitted and results loaded. Do NOT click the search bar, 'Search', or re-type this query again. "
                        "On Spotify/music apps, ALWAYS click 'Play <song title>' (include the song name; NEVER call bare 'Play' which resumes the bottom player bar!). "
                        "If the user asked to open, go to, play, or select an item, click/play the matching result now; "
                        "if the user ONLY asked to search/find, stop here with these results shown."
                    ),
                },
                delay=0.05,
                before_thumb=before_thumb,
                force_wait=True,
            )
        else:
            payload = {"ok": True, "typed_into": before, "typed_len": len(text), "submitted": submitted}
            if (from_search or whatsapp_search_box) and text:
                payload["search_submitted"] = True
                prefix = (
                    "Typed into WhatsApp search without pressing Enter so it will not send as a message. "
                    if suppressed_enter
                    else ""
                )
                payload["note"] = (
                    f"{prefix}Search/filter results are updated — do NOT click the search bar, 'Search', or 'End icon button' again. "
                    "If the user asked to open, go to, message, or select an item/chat, IMMEDIATELY click the matching result row in this same turn to open it; "
                    "if the user ONLY asked to search/find, stop here without opening any result."
                )
            res_payload, res_img = _verify_after_action(
                payload,
                delay=0.35 if submitted else (0.45 if (from_search or whatsapp_search_box) else 0.18),
                before_thumb=before_thumb,
                force_wait=submitted or from_search or whatsapp_search_box,
            )
        if res_payload.get("screen_changed") is False and text and submitted:
            res_payload["warning"] = (
                "The screen did not visually change after typing — the search or input box is likely NOT focused. "
                "Click the input/search box first via click_ui_element before typing again."
            )
        return res_payload, res_img

    if name == "press_hotkey":
        keys = [KEY_ALIASES.get(str(k).lower().strip(), str(k).lower().strip()) for k in (args.get("keys") or []) if str(k).strip()]
        if not keys:
            return {"ok": False, "error": "No keys provided."}, None
        repeat = max(1, min(60, int(float(args.get("repeat") or 1))))
        win_low = _active_window_title().lower()
        t_keys = tuple(keys)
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
        media_toggle_hotkeys = {("k",), ("space",), ("playpause",)}
        fullscreen_hotkeys = {("f",), ("f11",)}
        needs_verify = t_keys in nav_hotkeys or (t_keys in (media_toggle_hotkeys | fullscreen_hotkeys) and repeat == 1)
        before_thumb = _screen_thumb() if needs_verify else None
        if len(keys) == 1:
            pyautogui.press(keys[0], presses=repeat, interval=0.01)
        else:
            for _ in range(repeat):
                pyautogui.hotkey(*keys)
        if needs_verify:
            res_p, res_img = _verify_after_action(
                {"ok": True, "keys": keys, "repeat": repeat, "active_window": _active_window_title()},
                delay=0.22 if t_keys in fullscreen_hotkeys else 0.14,
                before_thumb=before_thumb,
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
            return res_p, res_img
        return {"ok": True, "keys": keys, "repeat": repeat, "active_window": _active_window_title()}, None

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
                    tx = max(1, min(sw - 2, (left + right) // 2))
                    ty = max(1, min(sh - 60, (top + bottom) // 2))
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


class AudioPlayer:
    """Thread-safe ring buffer for smooth 24kHz PCM playback with barge-in flush."""

    def __init__(self):
        self._buf = bytearray()
        self._lock = asyncio.Lock() if False else None
        import threading
        self._tlock = threading.Lock()
        self._last_play_ts = 0.0
        self.stream = sd.RawOutputStream(
            samplerate=OUTPUT_RATE,
            channels=1,
            dtype="int16",
            blocksize=1024,
            callback=self._callback,
        )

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
            self._buf.extend(pcm)

    def clear(self):
        with self._tlock:
            self._buf.clear()

    def start(self):
        self.stream.start()

    def stop(self):
        self.stream.stop()
        self.stream.close()


def _guard_turn_tool_call(
    name: str,
    args: dict,
    seen_batch: dict[tuple[str, str], int],
    turn_tool_counts: dict[tuple[str, str], int],
    turn_submitted_queries: set[str],
    batch_click_ui_ok: bool,
    turn_opened_apps: set[str] | None = None,
    turn_closed_windows: set[str] | None = None,
    turn_failed_sigs: set[tuple[str, str]] | None = None,
) -> dict | None:
    """Return a short-circuit result dict if a tool call is redundant/looping, else None."""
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
        if app_key and app_key in turn_opened_apps:
            return {
                "ok": True,
                "already_launched": True,
                "note": f"'{raw_app}' was already opened/launched in this turn. Allow a moment for its window instead of calling open_app again.",
            }
    if name == "close_window" and turn_closed_windows is not None:
        close_key = " ".join(str(args.get("title") or "").strip().lower().split())
        if close_key and close_key in turn_closed_windows:
            return {"ok": True, "already_closed": True}
    if turn_submitted_queries:
        t_target = str(args.get("name") or "").strip().lower()
        if name == "click_ui_element" and t_target in (
            "what do you want to play?",
            "what do you want to play",
            "search",
            "search box",
            "search or start a new chat",
            "clear search field",
        ):
            return {
                "ok": False,
                "duplicate_search_blocked": True,
                "error": (
                    "Search was ALREADY submitted in this turn. Do NOT click the search bar, Search tab, or Clear again — "
                    "inspect list_ui_elements or click the Play Button / matching result directly."
                ),
            }
        t_query = str(args.get("text") or "").strip().lower()
        if name == "type_text" and t_query and t_query in turn_submitted_queries:
            return {
                "ok": False,
                "duplicate_search_blocked": True,
                "error": (
                    f"Already searched for '{args.get('text')}' in this turn. "
                    "Do NOT re-type or search again — click the Play Button or target result directly."
                ),
            }
    if name == "press_hotkey" and not args.get("repeat"):
        hk = tuple(KEY_ALIASES.get(str(k).lower().strip(), str(k).lower().strip()) for k in (args.get("keys") or []) if str(k).strip())
        if hk == ("ctrl", "shift", "t"):
            turn_hits = turn_tool_counts.get(sig, 0) + 1
            turn_tool_counts[sig] = turn_hits
            if turn_hits > 1:
                return {
                    "ok": False,
                    "loop_blocked": True,
                    "error": "Already reopened the last closed tab once in this turn. Inspect the screen before reopening another.",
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
    if name in ("type_text", "click_screen", "click_tag", "click_ui_element", "close_window", "focus_window"):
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
        max_same = 1 if name == "click_tag" else 2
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
    APP_EXIT.clear()
    threading.Thread(target=_get_start_apps, daemon=True).start()
    keys = load_gemini_keys()
    ws_base = (
        "wss://generativelanguage.googleapis.com/ws/"
        "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
    )

    loop = asyncio.get_running_loop()
    mic_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=50)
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

    mode_label = f"live-screen @ {fps:g} FPS" if live_screen else "on-demand screenshots"
    print(f"Starting Desktop Jarvis ({model}, voice={VOICE}, vision={mode_label})...")
    print("Headphones recommended! Slam mouse to top-left corner = failsafe. Ctrl+C to quit.\n")

    try:
        setup_payload = json.dumps({
            "setup": {
                "model": f"models/{model}",
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": VOICE}}
                    },
                },
                "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
                "tools": TOOLS,
                "inputAudioTranscription": {},
                "outputAudioTranscription": {},
            }
        })
        reconnect_count = 0
        key_start_idx = 0
        retry_delay = 0.8
        while not APP_EXIT.is_set():
            while not mic_queue.empty():
                try:
                    mic_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break

            ordered_keys = keys[key_start_idx:] + keys[:key_start_idx]
            async with contextlib.AsyncExitStack() as ws_stack:
                gws = None
                for idx, api_key in enumerate(ordered_keys):
                    ws_url = f"{ws_base}?key={api_key}"
                    try:
                        conn = await ws_stack.enter_async_context(
                            websockets.connect(ws_url, open_timeout=12, max_size=None, ping_interval=None)
                        )
                        await conn.send(setup_payload)
                        setup_msg = json.loads(await asyncio.wait_for(conn.recv(), timeout=12))
                        if "setupComplete" not in setup_msg:
                            raise RuntimeError(f"Gemini Live setup failed: {setup_msg}")
                        gws = conn
                        break
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        await ws_stack.aclose()
                        if idx + 1 < len(ordered_keys):
                            print(f"[AUTH] Live key #{idx + 1} unavailable ({exc}); trying backup key...", flush=True)
                        else:
                            print(f"[WS] Connection failed ({exc}); retrying in {retry_delay:.1f}s...", flush=True)

                if gws is None:
                    if APP_EXIT.is_set():
                        break
                    if len(keys) > 1:
                        key_start_idx = (key_start_idx + 1) % len(keys)
                    await asyncio.sleep(retry_delay)
                    retry_delay = min(8.0, retry_delay * 1.5)
                    continue

                session_start = time.monotonic()
                if reconnect_count == 0:
                    print("Connected! Start speaking (e.g., 'Open Notepad', 'What is on my screen?', 'Open YouTube').\n")
                else:
                    print("[WS] Reconnected to Gemini Live seamlessly.\n", flush=True)

                tool_tasks: set[asyncio.Task] = set()
                tool_lock = asyncio.Lock()
                ws_send_lock = asyncio.Lock()
                cancelled_tool_ids: set[str] = set()
                turn_tool_counts: dict[tuple[str, str], int] = {}
                turn_submitted_queries: set[str] = set()
                turn_opened_apps: set[str] = set()
                turn_closed_windows: set[str] = set()
                turn_failed_sigs: set[tuple[str, str]] = set()
                turn_nav_blocked_reason: str | None = None
                reply_chunks: list[str] = []
                turn_flushed = False
                last_reply_norm = ""
                last_reply_t = 0.0
                disconnect_reason = ""

                async def ws_send(payload: str) -> bool:
                    try:
                        async with ws_send_lock:
                            await gws.send(payload)
                        return True
                    except (websockets.exceptions.ConnectionClosed, asyncio.CancelledError, RuntimeError, OSError):
                        return False

                def _is_dup_reply(cand_norm: str) -> bool:
                    if not (last_reply_norm and (time.monotonic() - last_reply_t) < 8.0):
                        return False
                    if not cand_norm or cand_norm == last_reply_norm or last_reply_norm.startswith(cand_norm):
                        return True
                    if len(cand_norm) >= 24 and len(last_reply_norm) >= 24:
                        from difflib import SequenceMatcher
                        if SequenceMatcher(None, cand_norm, last_reply_norm).ratio() >= 0.88:
                            return True
                    return False

                def _emit_chunk_or_buffer(chunk: str):
                    nonlocal turn_flushed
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
                    nonlocal turn_flushed, last_reply_norm, last_reply_t
                    if not reply_chunks:
                        turn_flushed = False
                        return
                    cur_text = "".join(reply_chunks)
                    cur_norm = " ".join(cur_text.split()).lower()
                    now_t = time.monotonic()
                    is_dup = not turn_flushed and _is_dup_reply(cur_norm)
                    if not is_dup:
                        if not turn_flushed:
                            print(f"[JARVIS] {cur_text}", flush=True)
                        if on_reply is not None:
                            on_reply(cur_text, True)
                        if cur_norm:
                            last_reply_norm = cur_norm
                            last_reply_t = now_t
                    reply_chunks.clear()
                    turn_flushed = False

                async def handle_tool_call(tc: dict):
                    nonlocal turn_nav_blocked_reason
                    try:
                        async with tool_lock:
                            responses = []
                            pending_images: list[str] = []
                            seen_batch: dict[tuple[str, str], int] = {}
                            batch_click_ui_ok = False
                            batch_auto_unmuted = False
                            batch_input_blocked_reason: str | None = None
                            for fc in tc.get("functionCalls") or []:
                                fc_id = fc.get("id")
                                if fc_id and fc_id in cancelled_tool_ids:
                                    cancelled_tool_ids.discard(fc_id)
                                    continue
                                name = fc.get("name")
                                args = fc.get("args") or {}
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
                                )
                                if blocked is not None:
                                    responses.append({"id": fc_id, "name": name, "response": {"result": blocked}})
                                    continue
                                print(f"[TOOL] {name}({args})")
                                tool_timeout = 60.0 if name == "execute_goal" else 9.0
                                try:
                                    res, img_b64 = await asyncio.wait_for(
                                        asyncio.to_thread(run_tool, name, args),
                                        timeout=tool_timeout,
                                    )
                                    if img_b64:
                                        pending_images.append(img_b64)
                                except asyncio.TimeoutError:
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
                                    res = {"ok": False, "error": str(e)}
                                if name == "click_ui_element" and isinstance(res, dict):
                                    if res.get("ok"):
                                        batch_click_ui_ok = True
                                        if res.get("auto_unmuted"):
                                            batch_auto_unmuted = True
                                        clicked_low = str(res.get("clicked") or args.get("name") or "").lower()
                                        if res.get("is_search_trigger"):
                                            batch_input_blocked_reason = "A Search button/link was just clicked; inspect the opened search Edit box before calling type_text."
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
                                        if any(k in str(args.get("name") or "").lower() for k in _SEARCH_INPUT_HINTS):
                                            turn_nav_blocked_reason = reason
                                elif name in ("click_tag", "click_screen") and isinstance(res, dict):
                                    if res.get("ok"):
                                        batch_input_blocked_reason = None
                                        turn_nav_blocked_reason = None
                                    else:
                                        batch_input_blocked_reason = f"Previous {name} failed; verify the target input box is focused before calling type_text."
                                if isinstance(res, dict) and name in ("click_ui_element", "click_tag", "click_screen"):
                                    call_sig = (str(name), json.dumps(args, sort_keys=True, ensure_ascii=False))
                                    is_edit_click = res.get("type") in ("Edit", "ComboBox")
                                    if res.get("ok") is False or (not is_edit_click and res.get("screen_changed") is False):
                                        turn_failed_sigs.add(call_sig)
                                if name == "open_app" and isinstance(res, dict) and res.get("ok"):
                                    raw_app = str(args.get("name") or "").strip()
                                    app_key = _resolve_url(raw_app) or " ".join(raw_app.lower().split())
                                    if app_key:
                                        turn_opened_apps.add(app_key)
                                if name == "close_window" and isinstance(res, dict) and res.get("ok"):
                                    close_key = " ".join(str(args.get("title") or "").strip().lower().split())
                                    if close_key:
                                        turn_closed_windows.add(close_key)
                                if (
                                    name == "type_text"
                                    and isinstance(res, dict)
                                    and res.get("ok")
                                    and res.get("screen_changed") is not False
                                    and (args.get("press_enter") or res.get("search_submitted"))
                                ):
                                    q_norm = str(args.get("text") or "").strip().lower()
                                    if q_norm:
                                        turn_submitted_queries.add(q_norm)
                                responses.append({"id": fc_id, "name": name, "response": {"result": res}})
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
                    nonlocal last_reply_norm, disconnect_reason, turn_nav_blocked_reason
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
                                t = asyncio.create_task(handle_tool_call(tc))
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
                                    last_reply_norm = ""
                                    turn_tool_counts.clear()
                                    turn_submitted_queries.clear()
                                    turn_opened_apps.clear()
                                    turn_closed_windows.clear()
                                    turn_failed_sigs.clear()
                                    turn_nav_blocked_reason = None
                                low = in_tx.lower()
                                if GOAL_ACTIVE.is_set() and any(w in low for w in STOP_WORDS):
                                    cancel_active_goal(f"Spoke '{in_tx.strip()}'")

                            for part in (sc.get("modelTurn") or {}).get("parts") or []:
                                data = (part.get("inlineData") or {}).get("data")
                                if data:
                                    player.push(base64.b64decode(data))

                            out_tx = (sc.get("outputTranscription") or {}).get("text")
                            if out_tx:
                                _emit_chunk_or_buffer(out_tx)

                            if sc.get("turnComplete") and reply_chunks:
                                _finish_reply_turn()
                    except websockets.exceptions.ConnectionClosed as exc:
                        disconnect_reason = str(exc)
                        return
                    except (OSError, json.JSONDecodeError) as exc:
                        disconnect_reason = str(exc)
                        return

                async def stream_screen():
                    interval = 1.0 / max(0.1, min(2.0, fps))
                    while True:
                        try:
                            img_b64 = await asyncio.to_thread(capture_screen_jpeg_b64)
                        except RuntimeError:
                            break
                        except Exception as e:
                            print(f"[SCREEN] capture skipped: {e}", flush=True)
                            await asyncio.sleep(interval)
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
                        await asyncio.sleep(interval)

                tasks = [asyncio.create_task(send_mic()), asyncio.create_task(recv_gemini())]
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
            retry_delay = 0.8 if uptime > 15.0 else min(8.0, retry_delay * 1.5)
            if uptime < 15.0 and len(keys) > 1:
                key_start_idx = (key_start_idx + 1) % len(keys)
            reconnect_count += 1
            reason_note = f" ({disconnect_reason})" if disconnect_reason else ""
            print(f"\n[WS] Session interrupted{reason_note}; reconnecting in {retry_delay:.1f}s...", flush=True)
            await asyncio.sleep(retry_delay)
    finally:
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
    cli_args = parser.parse_args()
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
