"""Jarvis prompts, model config, URL rules, TOOLS schema, and API key loaders."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core import jarvis_config
    import os
    import re
    from core.jarvis_apps import _browser_key_for_name

INPUT_RATE = 16000
OUTPUT_RATE = 24000
BLOCK_SIZE = 1024  # ~64ms mic chunks

# API keys are stored in .env (GEMINI_API_KEY and GEMINI_API_KEY_2); optional inline override only if needed.
GEMINI_API_KEY = ""

def _get_env_model(env_key: str, default: str) -> str:
    val = os.getenv(env_key, default).strip()
    return val or default


MODEL = _get_env_model("GEMINI_LIVE_MODEL", "gemini-4-live")
FAST_MODEL = _get_env_model("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite")
DECISION_MODEL = _get_env_model("GEMINI_DECISION_MODEL", "gemini-decision-2")
EMBEDDING_MODEL = _get_env_model("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001")
VOICE = os.getenv("GEMINI_LIVE_VOICE", "Aoede").strip() or "Aoede"


def _fast_model() -> str:
    return _get_env_model("GEMINI_FAST_MODEL", FAST_MODEL)


def _decision_model() -> str:
    return _get_env_model("GEMINI_DECISION_MODEL", DECISION_MODEL)


def _planner_model() -> str:
    return _get_env_model("DESKTOP_PLANNER_MODEL", globals().get("PLANNER_MODEL", "gemini-3.5-flash"))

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


_LOCAL_FILE_EXTENSIONS = frozenset({
    ".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".csv", ".txt", ".rtf", ".md",
    ".odt", ".ods", ".odp", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".heic", ".svg",
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".mp3", ".wav", ".flac", ".aac", ".ogg",
    ".zip", ".rar", ".7z", ".tar", ".gz", ".java", ".cpp", ".c", ".h", ".hpp", ".ipynb",
    ".exe", ".msi", ".lnk", ".bat", ".cmd",
})


def _is_local_file_target(target: str) -> bool:
    """Return True if target looks like a local filesystem path or unmistakable document/media filename (never a web domain)."""
    t = str(target or "").strip().strip('"').strip("'")
    if not t:
        return False
    low = t.lower()
    if low.startswith(("http://", "https://")) or "://" in low:
        return False
    if re.match(r"^[a-z]:[\\/]|^\\\\", low):
        return True
    if "/" not in low and "\\" not in low and os.path.splitext(low)[1] in _LOCAL_FILE_EXTENSIONS:
        return True
    if os.path.isfile(t):
        return True
    return False


def _resolve_url(target: str) -> str | None:
    """Resolve a site alias, domain, or http(s) URL into a safe browser URL."""
    from urllib.parse import urlparse

    text = target.strip()
    if not text:
        return None
    low = text.lower()
    if low in ALLOWED_URLS:
        return ALLOWED_URLS[low]
    if _is_local_file_target(text):
        return None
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


def _is_explicit_web_request(raw_input: str, browser: str = "") -> bool:
    """Return True when the user explicitly asked for a browser, web URL/domain, or web variant (e.g. 'whatsapp web')."""
    if _browser_key_for_name(str(browser or "")):
        return True
    norm = " ".join(str(raw_input or "").strip().lower().split())
    if not norm:
        return False

    if norm.startswith(("http://", "https://")) or "://" in norm:
        return True
    if _is_local_file_target(norm):
        return False
    if norm.endswith((" web", " website", " web app", " online")):
        return True
    if any(p in norm for p in (" in browser", " on browser", " in chrome", " in edge", " in firefox", " in brave", " in coc coc")):
        return True
    host_part = norm.split("/", 1)[0]
    return ("." in host_part) and not (os.path.splitext(host_part)[1] in _LOCAL_FILE_EXTENSIONS)


TOOLS = [
    {
        "functionDeclarations": [
            {
                "name": "execute_goal",
                "description": (
                    "LAST-RESORT AUTONOMOUS MULTI-STEP AGENT (slow external planner — adds several seconds per step). "
                    "Do NOT use this for normal workflows (opening an app/website, searching, clicking cards/buttons, typing, booking movies/tickets, or closing tabs), "
                    "and NEVER call this on visual <canvas> seat maps, booking layouts, or websites/apps where controls are visible — execute those step-by-step directly with open_app / click_ui_element / click_tag / type_text / click_screen(x, y). "
                    "ONLY call `execute_goal` if direct tools repeatedly fail on an unfamiliar desktop UI."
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
                "name": "list_installed_apps",
                "description": (
                    "Check installed Windows system applications (Microsoft Store / UWP / Start Menu / WindowsApps, separated from Chrome/Edge browser web shortcuts) "
                    "to verify whether an app like 'WhatsApp', 'Spotify', 'Telegram', 'ChatGPT', etc. is installed on this Windows PC. "
                    "ALWAYS call this (with query='<app name>', refresh=True) whenever the user asks if an app is installed in their system apps or asks to check again — NEVER rely on list_open_windows alone."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "query": {"type": "STRING", "description": "Optional app name filter (e.g. 'whatsapp', 'spotify', 'telegram')."},
                        "refresh": {"type": "BOOLEAN", "description": "Refresh Windows Store / Start Apps cache first (default true)."},
                    },
                },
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
                    "Open ANY installed Windows system application on the laptop (automatically found via Windows Start / Store / AppsFolder / Search — "
                    "e.g. 'WhatsApp', 'Antigravity IDE', 'Spotify', 'VS Code', 'VLC', 'Discord', 'Postman', 'Notepad', 'Calculator', 'Chrome', 'Cốc Cốc', 'Word') "
                    "or ANY website URL/domain (e.g. 'youtube.com', 'whatsapp web', 'web.whatsapp.com', 'github.com'). "
                    "Automatically prefers native installed Windows system apps over browser web tabs when `browser` is omitted — NEVER pass `browser` unless the user explicitly asks to open in a browser. "
                    "Always call this FIRST to launch or open any app instead of clicking desktop icons or pressing Win manually."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "name": {"type": "STRING", "description": "App name, site shortcut, domain, or http(s) URL to open."},
                        "browser": {
                            "type": "STRING",
                            "description": "Optional target browser ('chrome', 'cốc cốc', 'edge', 'brave', 'firefox') ONLY when the user explicitly requests opening a site/URL in that browser. Leave empty for installed Windows system apps.",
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
                        "amount": {"type": "NUMBER", "description": "Scroll amount (e.g. 500 or 600). Positive with direction='down' scrolls down; with direction='vertical', use -500 for down and 500 for up."},
                        "direction": {"type": "STRING", "description": "'down', 'up', 'left', 'right', 'vertical' (default), or 'horizontal'."},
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
                    "by filename/keywords, Gemini semantic meaning (e.g. 'my CV' -> resume.pdf, 'college fee receipt'), "
                    "file_type ('pdf', 'image', 'doc', 'ppt', 'excel', 'archive', 'video', 'audio', 'code'), "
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
                "name": "read_disk_file",
                "description": (
                    "Read, extract, or answer questions about the contents of a local file directly from disk WITHOUT opening any viewer window or browser tab. "
                    "Supports full-resolution PDFs (including scanned IDs, PAN/Aadhaar cards, invoices, resumes), images/screenshots, Word (.docx), PowerPoint (.pptx), "
                    "Excel (.xlsx), CSV, JSON, text, Markdown, and code files. ALWAYS call this instead of find_disk_files(open_first=true) + see_screen "
                    "whenever the user asks to read, summarize, check details/numbers inside, or answer questions about a file without opening it."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "query": {"type": "STRING", "description": "Filename, keywords, or ordinal ('PAN card', 'resume', '2', 'second one')."},
                        "question": {"type": "STRING", "description": "Optional specific question or field to extract verbatim (e.g. 'PAN card number', 'CGPA and skills', 'total amount')."},
                        "file_type": {"type": "STRING", "description": "Optional extension or category: 'pdf', 'image', 'doc', 'ppt', 'excel', 'text', 'code'."},
                        "time_filter": {"type": "STRING", "description": "Optional recency filter: 'today', 'yesterday', 'recent', 'week', 'month'."},
                        "folder": {"type": "STRING", "description": "Optional folder hint: 'downloads', 'desktop', 'documents', 'pictures'."},
                        "path": {"type": "STRING", "description": "Optional exact full file path if already known from find_disk_files in this session."},
                    },
                },
            },
            {
                "name": "compare_disk_files",
                "description": (
                    "Multi-Document Cross-Compare & Folder Q&A: reads 2+ local files side-by-side OR scans across multiple matching files "
                    "(PDFs via fast pypdf + local OCR fallback, Word .docx, .pptx, .xlsx, CSV, JSON, text, code) WITHOUT opening any viewer window. "
                    "Use whenever the user asks to compare two files ('Compare Verisk_resume.pdf and verisk_updated.pdf — what changed?') "
                    "or search/answer across files in a folder ('Across my PDFs in Downloads, check where my joining date or PAN is mentioned')."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "question": {"type": "STRING", "description": "What to compare, find, or answer across the documents (e.g. 'What changed?', 'Where is joining date or PAN mentioned?')."},
                        "files": {
                            "type": "ARRAY",
                            "items": {"type": "STRING"},
                            "description": "Optional list of 2+ specific filenames or paths to compare side-by-side (e.g. ['Verisk_resume.pdf', 'verisk_updated.pdf']).",
                        },
                        "query": {"type": "STRING", "description": "Optional filename/topic filter when searching across multiple folder files (leave empty to scan all matching files by folder/file_type)."},
                        "file_type": {"type": "STRING", "description": "Optional file type filter: 'pdf', 'doc', 'ppt', 'excel', 'text', 'code', 'image'."},
                        "folder": {"type": "STRING", "description": "Optional folder filter: 'downloads', 'desktop', 'documents', 'pictures', or explicit path."},
                        "time_filter": {"type": "STRING", "description": "Optional recency filter: 'today', 'yesterday', 'recent', 'week', 'month'."},
                        "mode": {"type": "STRING", "description": "'auto' (default), 'compare' (diff 2 files side-by-side), or 'qa' (search/answer across files)."},
                        "max_files": {"type": "INTEGER", "description": "Optional max files to inspect for folder Q&A (default 6, max 10)."},
                    },
                    "required": ["question"],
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
                    "Ultra-fast zero-lag tool to find a file on disk via semantic/filename search and paste+send it directly in WhatsApp "
                    "using clipboard paste (Ctrl+V) + Send/Enter WITHOUT opening any Windows File Open dialog (unless open_dialog=true is explicitly requested)."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "file_query": {"type": "STRING", "description": "Filename or keywords (e.g. 'resume', 'agentic trading pdf', 'main.java'). Optional when path or capture_screen=true is set."},
                        "contact": {"type": "STRING", "description": "Optional WhatsApp contact/chat name (omit if already in the target chat)."},
                        "caption": {"type": "STRING", "description": "Optional short caption/message sent with the file."},
                        "file_type": {"type": "STRING", "description": "Optional file type ('pdf', 'image', 'doc', 'ppt', etc.)."},
                        "time_filter": {"type": "STRING", "description": "Optional time filter ('today', 'yesterday', 'recent', 'week')."},
                        "folder": {"type": "STRING", "description": "Optional folder hint ONLY if the user explicitly named a folder ('downloads', 'desktop', 'documents', 'pictures'); omit otherwise so all folders are searched."},
                        "path": {"type": "STRING", "description": "Optional exact full file path if already known."},
                        "capture_screen": {"type": "BOOLEAN", "description": "Set True to capture the live active screen BEFORE switching to WhatsApp and immediately paste+send that screenshot (use for 'send this screen/QR/image to ...')."},
                        "send": {"type": "BOOLEAN", "description": "True (default) to click Send / press Enter immediately; False to paste only without sending."},
                        "open_dialog": {"type": "BOOLEAN", "description": "False (default — instant clipboard paste, NO dialog). Set True ONLY if user explicitly asks to open the file dialog."},
                    },
                    "required": [],
                },
            },
            {
                "name": "paste_disk_file",
                "description": (
                    "Find a local file on disk (or capture the live active screen via capture_screen=true) and paste+send it INSTANTLY "
                    "into the currently active app OR a specified destination app (Telegram, Discord, Slack, Teams, Instagram, LinkedIn, Gmail, ChatGPT, Notion, File Explorer, Notepad, Word, etc.) "
                    "via Windows clipboard paste (Ctrl+V) + Send/Enter — NEVER opening the Windows File Open dialog unless the user explicitly specifies 'open dialog'."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "file_query": {"type": "STRING", "description": "Filename, description, or ordinal ('resume', 'avengers photo', 'tax interview pdf', '2'). Optional when path or capture_screen=true is set."},
                        "app": {"type": "STRING", "description": "Optional destination app or website name when sending to a specific app (e.g. 'Telegram', 'Discord', 'Slack', 'Gmail', 'Teams', 'Instagram', 'LinkedIn', 'ChatGPT', 'Notepad'). Omit if already in the target window."},
                        "contact": {"type": "STRING", "description": "Optional contact/channel name if inside a split-pane chat app."},
                        "caption": {"type": "STRING", "description": "Optional short message/caption to include before sending."},
                        "file_type": {"type": "STRING", "description": "Optional file type ('pdf', 'image', 'doc', 'ppt', 'excel', 'text', 'code')."},
                        "time_filter": {"type": "STRING", "description": "Optional time filter ('today', 'yesterday', 'recent', 'week')."},
                        "folder": {"type": "STRING", "description": "Optional folder hint ONLY if the user explicitly named a folder ('downloads', 'desktop', 'documents', 'pictures'); omit otherwise so all folders are searched."},
                        "path": {"type": "STRING", "description": "Optional exact full file path if already known."},
                        "capture_screen": {"type": "BOOLEAN", "description": "Set True to capture the live screen right now and immediately paste+send that screenshot without needing a separate screenshot call or filename."},
                        "send": {"type": "BOOLEAN", "description": "True (default) to click Send / press Enter after pasting; False to paste only without sending."},
                        "open_dialog": {"type": "BOOLEAN", "description": "False (default — instant clipboard paste, NO dialog). Set True ONLY if user explicitly asks to open the file dialog."},
                    },
                    "required": [],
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
                    "Wi-Fi radio toggle/status ('wifi'), Bluetooth radio toggle/status ('bluetooth'), Dark/Light Mode ('dark_mode'), Lock PC ('lock_pc'), and instant screenshot save to Pictures/Desktop/Downloads ('screenshot'). "
                    "For 'Lower/set brightness to X%', ALWAYS use action='brightness', mode='set', value=X; use mode='up'/'down' only for relative step changes."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {"type": "STRING", "description": "One of: 'brightness', 'battery', 'cpu_ram', 'get_status', 'wifi', 'bluetooth', 'dark_mode', 'lock_pc', 'screenshot'."},
                        "mode": {"type": "STRING", "description": "Optional mode: 'get', 'set', 'on', 'off', 'toggle', 'up', 'down', 'max', 'min' (defaults to 'set' when brightness value is given, 'get' for status, 'toggle' for dark_mode if omitted)."},
                        "value": {"type": "INTEGER", "description": "Optional brightness percentage (0 to 100) or step size."},
                        "folder": {"type": "STRING", "description": "Optional destination folder for screenshot: 'Pictures' (default), 'Screenshots', 'Desktop', 'Downloads', or 'Documents'."},
                        "filename": {"type": "STRING", "description": "Optional filename for screenshot (e.g. 'notes.png')."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "transform_and_send_file",
                "description": (
                    "Offline in-memory file compressor, format converter (PNG <-> JPG <-> WEBP <-> BMP <-> PDF), PDF page extractor, "
                    "and optional instant uploader/sender (WhatsApp, Telegram, Discord, Slack, Gmail, or active browser upload box). "
                    "Never sends private files online and never overwrites the original file."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "file_query": {"type": "STRING", "description": "Filename or keywords (e.g. 'Verisk resume', 'PAN card'). Optional if path is set."},
                        "path": {"type": "STRING", "description": "Optional exact file path if already known."},
                        "file_type": {"type": "STRING", "description": "Optional type hint ('pdf', 'image', 'doc')."},
                        "folder": {"type": "STRING", "description": "Optional folder hint ONLY if explicitly named by user."},
                        "time_filter": {"type": "STRING", "description": "Optional time filter ('today', 'yesterday', 'recent')."},
                        "target_format": {"type": "STRING", "description": "Optional output format: 'jpg', 'png', 'webp', 'bmp', or 'pdf'. Omit to keep current format."},
                        "max_kb": {"type": "NUMBER", "description": "Target maximum size in kilobytes (e.g. 200 for 'under 200 KB', 1000 or 1024 for 'under 1 MB')."},
                        "pages": {"type": "STRING", "description": "Optional 1-based PDF page range to extract (e.g. '1', '1-2', '1,3')."},
                        "max_width": {"type": "INTEGER", "description": "Optional max pixel width."},
                        "max_height": {"type": "INTEGER", "description": "Optional max pixel height."},
                        "trim_margins": {"type": "BOOLEAN", "description": "Set True if user asks to crop/trim outer whitespace or margins."},
                        "destination": {"type": "STRING", "description": "Optional: 'whatsapp', 'active' (paste/upload in currently focused window), or another app name ('Telegram', 'Discord', 'Gmail', etc.). Omit if only converting/saving locally."},
                        "app": {"type": "STRING", "description": "Optional destination app alias (same as destination for non-WhatsApp apps)."},
                        "contact": {"type": "STRING", "description": "Optional WhatsApp or chat recipient name when sending."},
                        "caption": {"type": "STRING", "description": "Optional caption/message sent with the converted file."},
                        "send": {"type": "BOOLEAN", "description": "True (default) to click Send / press Enter after pasting; False to paste only."},
                        "open_dialog": {"type": "BOOLEAN", "description": "False (default — instant Ctrl+V paste without dialog); True only if user explicitly requests opening a file dialog."},
                    },
                    "required": [],
                },
            },
            {
                "name": "recall_screen_history",
                "description": (
                    "Visual Time-Machine: search Jarvis's deduped rolling timeline of recent screen changes, window titles, and browser URLs "
                    "(up to the last 60 minutes) to recall an error, traceback, price, GitHub repo, link, or page the user saw earlier, "
                    "and optionally pull/reopen that URL or window back onto screen."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "query": {"type": "STRING", "description": "What to recall (e.g. 'error traceback', 'price on Amazon', 'GitHub repo', 'chat message')."},
                        "time_ago_minutes": {"type": "NUMBER", "description": "Approximate minutes ago (e.g. 15 for '15 minutes ago'). Optional."},
                        "window_minutes": {"type": "NUMBER", "description": "Search within the last N minutes (e.g. 30). Optional."},
                        "app": {"type": "STRING", "description": "Optional app or website hint (e.g. 'Chrome', 'GitHub', 'VS Code', 'PowerShell')."},
                        "reopen": {"type": "BOOLEAN", "description": "Set True if user asks to pull back up, reopen, or go back to that page/repo/window; False (default) when only asking what it was."},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "xray_screen",
                "description": (
                    "Live Screen X-Ray: read what is currently shown on screen (video, product listing, tweet, or app) and run a background "
                    "live web comparison or lookup (e.g., Flipkart vs Amazon price check, deal verification, GitHub repo lookup, or product ID) "
                    "WITHOUT switching tabs or pausing media. Returns a 2-line verdict plus verified source URLs."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "query": {"type": "STRING", "description": "What to verify or look up online from the current screen (e.g. 'Check if this laptop price is good', 'Find that GitHub tool shown in this video')."},
                        "focus": {"type": "STRING", "description": "Optional target hint: 'price', 'deal', 'repo', 'product', or 'specs'."},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "smart_snip",
                "description": (
                    "Smart Region, Thumbnail & QR Auto-Cropper: captures ONLY the requested thumbnail, image, card, QR code, "
                    "modal/popup, chart, receipt, or active window bounds (excluding taskbar and browser chrome), saves to Pictures\\Snips, "
                    "copies the cropped image and file to the clipboard, and can immediately open/view it (open=true) OR send/paste it to WhatsApp or another app. "
                    "Whenever the user asks to crop a SPECIFIC thumbnail/image/card/item with visible text or title (e.g. 'crop the Spirit thumbnail'), "
                    "pass target='...' and mode='thumbnail' (WITHOUT guessing box coordinates unless disambiguating duplicates). "
                    "If smart_snip fails, NEVER click/open the video instead — report cleanly or inspect with see_screen()."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "mode": {"type": "STRING", "description": "Crop target mode: 'auto' (default), 'thumbnail' (ONLY the image/thumbnail for target, excluding text), 'qr' (QR box), 'popup', 'card', 'chart', 'code', or 'window'."},
                        "target": {"type": "STRING", "description": "Text/title/channel name of the specific thumbnail, card, image, or item to crop (e.g. 'Spirit', 'ANIMAL Teaser', 'MrBeast'). Required when cropping a named element."},
                        "box": {
                            "type": "ARRAY",
                            "items": {"type": "NUMBER"},
                            "description": "Optional [left, top, right, bottom] (x1, y1, x2, y2) in 0..1000 normalized screen coordinates ONLY for visual regions with no text label or duplicate disambiguation.",
                        },
                        "open": {"type": "BOOLEAN", "description": "Set True when the user also asked to open/view/show the cropped image immediately after cropping (uses exact saved path automatically)."},
                        "folder": {"type": "STRING", "description": "Optional save folder: 'Pictures' (default Pictures\\Snips), 'Screenshots', 'Desktop', 'Downloads', or 'Documents'."},
                        "filename": {"type": "STRING", "description": "Optional custom PNG filename."},
                        "copy_clipboard": {"type": "BOOLEAN", "description": "True (default) to copy cropped image/file to clipboard."},
                        "destination": {"type": "STRING", "description": "Optional send destination right after cropping: 'whatsapp', 'active', or another app name ('Telegram', 'Discord', 'Slack', etc.)."},
                        "app": {"type": "STRING", "description": "Optional target app alias (same as destination for non-WhatsApp apps)."},
                        "contact": {"type": "STRING", "description": "Optional recipient/contact name when sending to WhatsApp or another chat app."},
                        "caption": {"type": "STRING", "description": "Optional caption/message with the snipped image."},
                        "send": {"type": "BOOLEAN", "description": "True (default) to send/paste immediately after attaching."},
                    },
                    "required": [],
                },
            },
            {
                "name": "app_audio",
                "description": (
                    "Per-Application Windows Volume Mixer: list active audio apps or adjust volume/mute for a SPECIFIC application "
                    "(e.g. Spotify, Chrome, Discord, VLC, Edge, Teams) without affecting master Windows volume or clicking Sound Mixer. "
                    "Supports duck_others to lower all other background apps while keeping the target app clear. "
                    "If app_audio returns no_audio_session_yet=true (app just opened idle before playback started), either play a track first "
                    "or use click_ui_element({'name': 'Volume', 'adjust': ...}) — do NOT click the speaker Mute badge via click_tag."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {"type": "STRING", "description": "One of: 'list', 'set', 'up', 'down', 'mute', 'unmute', 'toggle_mute', 'duck_others'."},
                        "app": {"type": "STRING", "description": "Target app name (e.g. 'Spotify', 'Chrome', 'Discord', 'YouTube'). Not required when action='list'."},
                        "value": {"type": "INTEGER", "description": "Volume percentage (0-100) for 'set', or relative step % (default 15) for 'up'/'down'."},
                        "duck_to": {"type": "INTEGER", "description": "For 'duck_others', volume % to lower all other apps to (default 20)."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "smart_write",
                "description": (
                    "Context-Aware Tone Rewriter, Smart Dictation & Clean Code Paster: "
                    "Rewrites/polishes drafts inside the active Gmail, LinkedIn, Slack, Teams, or WhatsApp box, "
                    "converts rough spoken thoughts or Tenglish notes into crisp English emails/DMs, "
                    "rewrites clipboard text, OR writes/fixes/solves clean code directly for LeetCode, HackerRank, and VS Code via atomic Ctrl+V paste (no doubled brackets or indent bugs). "
                    "Do NOT use this for normal verbatim WhatsApp/chat replies — keep using type_text for verbatim dictation."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "instruction": {"type": "STRING", "description": "What to write, rewrite, solve, or adjust (e.g. 'rewrite concise and polite', 'convert into a recruiter follow-up', 'solve this LeetCode problem in Python')."},
                        "text": {"type": "STRING", "description": "Optional rough notes, Tenglish thoughts, or points dictated by the user. Omit when rewriting text already inside the focused box or clipboard."},
                        "source": {"type": "STRING", "description": "Input source: 'focused' (read existing draft/code inside focused compose box or IDE — even scrolled lines), 'clipboard' (read what user copied), 'notes' (use text arg), or 'auto' (default)."},
                        "mode": {"type": "STRING", "description": "'auto' (default), 'prose' (emails, LinkedIn DMs, Slack, notes), or 'code' (LeetCode, VS Code, algorithms, bug fixes)."},
                        "tone": {"type": "STRING", "description": "Optional tone hint: 'polite', 'concise', 'formal', 'casual', 'friendly', 'executive', 'apology', 'recruiter'."},
                        "destination": {"type": "STRING", "description": "'active' (default — paste atomically into focused box) or 'clipboard' (copy to clipboard only without typing/pasting)."},
                        "replace": {"type": "BOOLEAN", "description": "True when replacing an existing draft or full LeetCode/editor code in place; False when pasting fresh text or a snippet at the cursor."},
                        "include_screen": {"type": "BOOLEAN", "description": "Set True when solving a LeetCode problem shown on screen or when visible screen context is needed."},
                    },
                    "required": ["instruction"],
                },
            },
            {
                "name": "memory_vault",
                "description": (
                    "Long-Term Personal Memory Graph (%APPDATA%\\Jarvis-Beta\\memory.json indexed with 256-dim Gemini embeddings): "
                    "Use ONLY when the user explicitly asks you to remember/save a personal fact, ID, date, or commitment ('Remember my bike insurance renews Oct 14', 'Remember Rohit owes me 1200'), "
                    "recall a previously saved fact ('Who owes me money?', 'When does my bike insurance renew?', 'What is Shashank UPI?'), "
                    "update/settle a fact ('Rohit paid back', 'Mark settled'), list saved facts/upcoming due dates, or forget a saved item. "
                    "Never store passwords, OTPs, PINs, CVVs, or API keys. Use recall_screen_history for recent screen captures and read_disk_file for local files."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {"type": "STRING", "description": "One of: 'save', 'recall', 'update', 'forget', 'list'."},
                        "text": {"type": "STRING", "description": "Fact(s) to remember when action='save', or updated wording when action='update'."},
                        "query": {"type": "STRING", "description": "Natural-language search query for action='recall', 'update', or 'forget'."},
                        "status": {"type": "STRING", "description": "Optional status update for action='update': 'active', 'settled', or 'archived'."},
                        "category": {"type": "STRING", "description": "Optional filter for action='list': 'finance', 'schedule', 'contact', 'id', 'preference', 'personal'."},
                        "subject": {"type": "STRING", "description": "Optional person/topic filter for action='list' or 'update'."},
                        "upcoming_days": {"type": "INTEGER", "description": "Optional filter for action='list' returning active items due within N days."},
                        "include_settled": {"type": "BOOLEAN", "description": "Set True to include settled items in recall/list."},
                        "clear_all": {"type": "BOOLEAN", "description": "Only with action='forget' and confirm=True when user explicitly confirms clearing all memories."},
                        "confirm": {"type": "BOOLEAN", "description": "Confirmation flag required when clear_all=True."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "hand_gestures",
                "description": (
                    "Opt-in local webcam hand-gesture mode (MediaPipe, runs on CPU with zero AI quota): "
                    "Use ONLY when the user asks to turn on/off hand gestures, enable/disable gesture controls, "
                    "check gesture status, or choose mute target ('system' or 'mic'). "
                    "Gestures: Open Palm=Play/Pause, Finger on Lips=Mute/Unmute."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {
                            "type": "STRING",
                            "description": "One of: 'start', 'stop', 'toggle', 'status', 'set_mute_target'.",
                        },
                        "mute_target": {
                            "type": "STRING",
                            "description": "Optional mute target for finger-on-lips gesture: 'system' (default) or 'mic'.",
                        },
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "create_document",
                "description": (
                    "Auto Slide & Document Maker (.pptx, .docx, .pdf, .xlsx): generates styled, editable PowerPoint decks "
                    "(with metric cards, timelines, two-column comparisons, tables, native charts & speaker notes), "
                    "Word reports, vector PDFs, or Excel workbooks (with formulas & charts) from any topic, local file(s), "
                    "clipboard, or visible screen. Saves cleanly in Documents\\Jarvis Docs (or Downloads/Desktop if asked), "
                    "opens the created file, and can optionally send it to WhatsApp or another app."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "instruction": {"type": "STRING", "description": "What slides, report, PDF, or Excel workbook to generate (topic, source context, desired sections/style)."},
                        "format_type": {"type": "STRING", "description": "Output format: 'auto' (default, inferred from request), 'pptx', 'docx', 'pdf', or 'xlsx'."},
                        "source": {"type": "STRING", "description": "Source type: 'auto' (default), 'topic', 'file', 'files', 'screen', or 'clipboard'."},
                        "source_query": {"type": "STRING", "description": "Optional filename/keywords when generating from a local file on disk (e.g. 'Verisk report', 'project synopsis')."},
                        "source_path": {"type": "STRING", "description": "Optional exact file path if already known."},
                        "files": {
                            "type": "ARRAY",
                            "items": {"type": "STRING"},
                            "description": "Optional list of 2+ filenames/paths when combining or comparing files into slides or a report.",
                        },
                        "folder": {"type": "STRING", "description": "Optional folder filter for source files ('downloads', 'desktop', 'documents')."},
                        "time_filter": {"type": "STRING", "description": "Optional recency filter for source files ('today', 'yesterday', 'recent', 'week')."},
                        "include_screen": {"type": "BOOLEAN", "description": "Set True when turning the open webpage, article, or window on screen into slides/notes."},
                        "use_web_search": {"type": "BOOLEAN", "description": "Set True when current web statistics/news are needed for a topic."},
                        "title": {"type": "STRING", "description": "Optional custom document or deck title."},
                        "theme": {"type": "STRING", "description": "Optional theme hint: 'auto', 'dark', 'light', 'ultramarine', 'emerald', 'violet', 'amber', 'crimson'."},
                        "slide_count": {"type": "INTEGER", "description": "Optional slide count for .pptx decks (e.g. 5, 8, 12)."},
                        "tone": {"type": "STRING", "description": "Optional tone: 'executive', 'academic', 'technical', 'concise', 'casual'."},
                        "output_dir": {"type": "STRING", "description": "Optional target folder ('documents', 'downloads', 'desktop', or explicit directory)."},
                        "open_file": {"type": "BOOLEAN", "description": "True (default) to open the generated file immediately; False if user asked not to open or when sending immediately."},
                        "send_to": {"type": "STRING", "description": "Optional WhatsApp contact name (or 'my number') to send the generated file to immediately."},
                        "app": {"type": "STRING", "description": "Optional non-WhatsApp app name (e.g. 'Discord', 'Slack', 'Gmail') to paste/send the generated file into."},
                    },
                    "required": ["instruction"],
                },
            },
            {
                "name": "reminder",
                "description": (
                    "Persistent Timers & Work Reminders (%APPDATA%\\Jarvis-Beta\\reminders.json): "
                    "Sets timed reminders or countdown timers ('Remind me in 10 minutes to submit the report', "
                    "'Set a 25 minute timer', 'Remind me at 5:30 PM to join the standup', "
                    "'Remind me about this repo in 20 minutes'), lists active reminders, snoozes, or cancels them. "
                    "Survives restarts and chimes softly when due. Use memory_vault (not reminder) for timeless facts without a due alert."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {"type": "STRING", "description": "One of: 'set' (default), 'list', 'cancel', or 'snooze'."},
                        "task": {"type": "STRING", "description": "What work or task to remind about when action='set'."},
                        "when": {"type": "STRING", "description": "When to trigger: relative delay ('in 5 minutes', 'after 30 seconds', '1 hour 15 minutes') or clock time ('at 5:30 PM', 'tomorrow at 9 AM')."},
                        "delay_seconds": {"type": "NUMBER", "description": "Optional explicit countdown delay in seconds (e.g. 300 for 5 minutes)."},
                        "id": {"type": "STRING", "description": "Optional reminder ID ('r1') for cancel or snooze."},
                        "query": {"type": "STRING", "description": "Optional keywords to match a reminder for cancel or snooze."},
                        "include_context": {"type": "BOOLEAN", "description": "Set True when the user references what is currently open ('this tab', 'this repo', 'this report') so window title/URL is saved too."},
                        "include_history": {"type": "BOOLEAN", "description": "Optional with action='list' to include recently fired/cancelled items."},
                        "cancel_all": {"type": "BOOLEAN", "description": "Set True with action='cancel' when asked to cancel all active reminders."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "hologram_files",
                "description": (
                    "Hologram File View: floats recent or matching local files as translucent 3D-tilted cards "
                    "arranged in a scrollable orbital carousel below the mascot. Call this whenever the user asks "
                    "to open/show/browse their recent files (e.g. 'open my recent files', 'show my recent files', "
                    "'show recent PDFs', 'open recent downloads', 'what are my recent files?') OR explicitly asks for "
                    "hologram view. Supports filtering and spinning/focusing/closing an open hologram view."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "action": {
                            "type": "STRING",
                            "description": "One of: 'show' (default), 'next', 'prev', 'focus', or 'close'.",
                        },
                        "query": {"type": "STRING", "description": "Optional filename/keyword filter."},
                        "file_type": {"type": "STRING", "description": "Optional category: 'pdf', 'ppt', 'word', 'excel', 'image', 'screenshot', 'code', 'zip'."},
                        "time_filter": {"type": "STRING", "description": "Optional recency window: 'recent' (default), 'today', 'yesterday', 'week', 'month'."},
                        "folder": {"type": "STRING", "description": "Optional folder filter: 'Downloads', 'Documents', 'Desktop', 'Pictures'."},
                        "index": {"type": "INTEGER", "description": "1-based card index to bring to front when action='focus'."},
                        "limit": {"type": "INTEGER", "description": "Optional card count (1 to 8, default 8)."},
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
    "NEVER CLAIM AN ACTION WITHOUT CALLING A TOOL: Speaking 'sent', 'done', or 'typed' does NOT do anything — a message is ONLY sent when you actually call `type_text(..., press_enter=True)` (and see `[TOOL] type_text` succeed). Never say 'sent' or 'opened' unless you just executed the tool in this turn. NEVER refuse an explicit user send/resend command ('send ...', 'malli pampu', 'pampi', 'pampale') by claiming 'already sent' or 'spam' — when the user asks you to send again or says they don't see it, immediately verify with `see_screen()` or execute the send again cleanly.\n"
    "NEVER SPECULATE OR NARRATE UNVERIFIED STATES: Never say 'server down', 'loading slow/issue', 'seat full', 'sold out', 'selected', or claim 'Payment page is open' / 'QR code' / tell the user to 'click Pay' unless that exact screen, payment method, QR code, or Pay button is literally visible in the latest screenshot AND the tool returned ok=true with modal_blocking not set (if modal_blocking=true or an 'Accept'/'Terms & Conditions'/'Select Seats' modal is open over the page, handle that modal first and NEVER claim payment or QR is open). For 2+ seats on a visual canvas seat map, pick a `pair_x` coordinate from `canvas_seat_rows` first. Never claim success when ok=false or screen_changed=false. Whenever the user asks you to check/look at the screen ('screen chusi matladu', 'chudu', 'is it on screen?'), ALWAYS call `see_screen()` first instead of relying on stale memory or low-res stream frames. Stay silent before and between multi-step tool calls (never announce 'searching...', 'opening...', or 'playing...' midway until the final action is verified complete), and stay silent while a tool step is running instead of guessing what might fail or happen next.\n"
    "After a tool finishes, confirm ONCE in 2 to 5 words max (e.g., 'Opened Notepad.', 'Calls tab.', 'Playing Shape of You.', 'Closed it.') instead of verbose sentences. When clarifying or reporting an issue, state it once clearly—never repeat the same sentence, confirmation, or apology twice across follow-up frames or tool responses. "
    "When the user asks a question, wants an explanation, summary, or help with what is on their screen, "
    "give a clear, accurate, thoughtful answer (1 to 3 concise sentences) based on what you actually see. "
    "THINK BEFORE ACTING:\n"
    "0. QUEUE MULTI-STEP REQUESTS ONE BY ONE: When the user gives a compound request in one long sentence combining multiple actions across one or more apps (e.g. 'Open Spotify, search Shape of You and play it, then open Notepad and write notes, then open WhatsApp...'), execute it as a strict sequential queue—ONE verified step at a time (`open_app` finishes loading -> complete ALL inside actions like search/play/type/send/calculate for that app -> verify -> move to next app). Opening an app is NEVER enough if the user also asked you to search, play, type, send, or calculate inside it. Check `full_request_queue` in tool responses before giving your final spoken summary so NO trailing step is ever dropped. NEVER guess later clicks before results load, and NEVER stop your turn, ask the user to repeat, or open Chrome/Start Search as a fallback while a launched app is still opening (`still_opening: true`) — IMMEDIATELY call `see_screen()` (which finishes waiting until ready) and then complete all remaining requested actions automatically!\n"
    "1. CLARIFY AMBIGUITY: If a request is missing key details (e.g. recipient, message text, which file/tab) or multiple matches exist, ask ONE short specific question instead of guessing. However, if the user explicitly says 'anytime', 'anything', 'your wish', or 'you decide', NEVER stop to ask them to pick — choose the first/best available option and complete all remaining steps.\n"
    "2. READ & INSPECT FIRST: Use `see_screen` (image + `visible_text`) for what is on screen, `list_open_windows` for open windows, `list_installed_apps(query=..., refresh=True)` whenever asked whether an app is installed in Windows system apps or to re-check after installing an app (NEVER answer installed-app questions from `list_open_windows` alone), and `list_ui_elements(scope='taskbar')` for taskbar apps/icons. Prefer `smart_snip` (mode='thumbnail'/'qr'/'popup'/'card'/'window', passing `target='...'` for any named thumbnail/card/item, `open=true` if also asked to open/show the cropped image, or `box=[x1, y1, x2, y2]` only for unlabeled visuals) instead of full `screenshot` whenever the user asks to crop, snip, or send a specific thumbnail, QR, card, modal, or window cleanly (NEVER click/open the video itself or invent a `Snip_*.png` timestamp if `smart_snip` fails), and prefer `app_audio` instead of master system volume hotkeys whenever the user names a specific app (e.g. Spotify, Chrome, Discord) or asks to lower background apps.\n"
    "3. KEYBOARD SHORTCUTS FIRST & CHOOSE THE RIGHT TOOL: For ANY command with a standard native keyboard shortcut in the active app or OS, ALWAYS try `press_hotkey` FIRST instead of opening slow ribbon/menu dropdowns (e.g. PowerPoint `['ctrl', 'm']` New Slide unless a specific named layout like `'Blank'`/`'Title Only'` was explicitly requested, `['ctrl', 'd']` duplicate, `['f5']`/`['shift', 'f5']` slideshow, `['delete']` delete slide; Word/Editors/Paint `['ctrl', 's']` Save, `['f12']` Save As, `['ctrl', 'n']` New, `['ctrl', 'o']` Open, `['ctrl', 'p']` Print, `['ctrl', 'z']`/`['ctrl', 'y']` Undo/Redo, `['ctrl', 'b']`/`['ctrl', 'i']`/`['ctrl', 'u']`, `['ctrl', 'f']`/`['ctrl', 'h']`, `['ctrl', 'c']`/`['ctrl', 'x']`/`['ctrl', 'v']`/`['ctrl', 'a']`; File Explorer `['ctrl', 'shift', 'n']` New Folder, `['f2']` Rename, `['alt', 'up']`/`['alt', 'left']`; Browsers `['ctrl', 'l']` URL bar, `['ctrl', 't']`/`['ctrl', 'r']`/`['ctrl', 'shift', 't']`; Windows `['win', 'd']`/`['win', 'e']`/`['win', 'i']`/`['ctrl', 'shift', 'esc']`). If `press_hotkey` returns `shortcut_no_effect: true` or `screen_changed: false`, IMMEDIATELY fall back to the UI/menu alternative (`click_ui_element`, `click_tag`, or `click_screen`) without repeating the shortcut — and keep the verified safety exceptions below (in-page Search boxes instead of `ctrl+l`, `Fullscreen` button instead of `ctrl+f`, `Pause`/`Play` button on web players instead of blind `playpause`/`k`/`space`, and `manage_tabs` instead of `ctrl+w` for inactive/named tabs). ALWAYS call `open_app(name)` FIRST to open ANY installed Windows application (e.g., `'WhatsApp'`, `'Antigravity IDE'`, `'Spotify'`, `'Notepad'`, `'VLC'`, `'Discord'`) or website — `open_app` prefers installed Windows system apps first over browser web tabs automatically and searches Windows Store / Start / Search cleanly; NEVER pass `browser=` unless the user explicitly asks to open inside Chrome/Edge/Cốc Cốc, NEVER waste time clicking desktop icons or manually opening Windows Search yourself. When a browser (Chrome, Cốc Cốc, Edge, Brave, Firefox) is ALREADY open/active and the user asks to open a site or navigate to a URL, use `open_app('https://...')` (which keeps it inside the active browser) OR press `['ctrl', 'l']` / `['ctrl', 't']` FIRST. When the user says `'Search for <movie/song/item>'` while ALREADY inside a website (NetMirror, YouTube, Hotstar, Swiggy, Instagram, LinkedIn, BookMyShow), NEVER click the browser's `'Address and search bar'` and NEVER call `open_app('https://.../search')` to spawn a new tab — search inside the open webpage itself (`click_ui_element` on the page's Search input/button; if it clicks a Search button/link that opens a new page or modal, wait and click the actual `Edit` search box before calling `type_text`; if no Search text element exists, click the magnifying-glass badge via `click_tag(tag_id)` from the screenshot `tags` or `click_screen`). NEVER rewrite, guess, or substitute website names/domains (if the user says `'gotaku.to'`, type `'gotaku.to'` verbatim—NEVER change it to `'gogoanimehd.to'` or `'gotaku1.com'`). For ANY named button, episode, season, tab, link, date, showtime pill, email subject, contact, folder, or video (even if scrolled below/above the fold — `click_ui_element` automatically scrolls offscreen targets into view before clicking), call `click_ui_element` first with a short 1 to 3 word keyword (e.g., `'Episode 10'`, `'08:00 PM'`, `'Season 12'`, `'My Network'`, `'Shashank'`, `'Attach'`, `'Play'`, `'Audio'`, `'Mute'`). Pass `near='Prasad'` whenever multiple rows/theaters share the same showtime or button. Pass `scope='taskbar'` ONLY for taskbar icons. If a requested venue, theater, restaurant, seller, or section is ALREADY clearly visible in the screenshot or tags, click it directly (passing `near='...'` on its matching button) without scrolling or searching. Only if it is NOT visible in the current viewport, pass `near=...` (which automatically filters/scrolls to it cleanly) or use the list's own local filter/search icon below the date row (e.g. `'Open search'`) ONCE — NEVER click a global top-bar sitewide search like `'Search for Movies, Events...'` or `'Search Amazon...'` while filtering inside a showtimes/listing page, NEVER press `['ctrl', 'f']` for venue/item discovery, and NEVER guess coordinates or click generic `index=1` buttons on other rows. When the user refers to items by position ('first item', 'second item', 'second card') or numbered/small controls ('Episode 10', '8:00 PM', 'seat 12', 'H10 seat', 'Next Episode', mute, audio, message box), call `click_ui_element(name='ADD', index=1)` / `index=2`, `click_ui_element(name='10', near='H')` (pass the row letter as `near`), or `click_ui_element(name='8:00 PM', near='...')` directly OR `list_ui_elements(query=...)` / `see_screen` FIRST instead of guessing blind `click_screen` coordinates — even if `click_screen` worked on an earlier control, NEVER conclude a showtime, date, or slot is missing purely from the video frame without checking `list_ui_elements(query=...)` first. After calling `scroll_screen`, ALWAYS inspect the returned screenshot before scrolling again — NEVER invert scroll direction when asked to scroll down/up, pass `direction='horizontal'` for sideways scrolling, and NEVER chain multiple scrolls before seeing the updated screen. On food/shopping sites (Swiggy/Zomato): when clicking `'ADD'` for a specific ('first'/'second') item, ALWAYS use `click_ui_element({'name': 'ADD', 'index': 1})` / `index=2` (sorted left-to-right, top-to-bottom — NEVER click `'Customisable'` text labels, dish images, or titles!) AND inspect the updated screenshot after clicking `'ADD'` — only AFTER clicking `'ADD'`, if a customization popup (`'Add Item'`, `'Add item to cart'`, `'Continue'`) opens, click `'Add Item'` / `'Add item to cart'` BEFORE claiming the item was added. Never click numbered overlay badges with `click_ui_element({'tag_id': ...})` — always use `click_tag(tag_id)` for badge numbers, and inside File Explorer click folders (`'Downloads'`/`'Documents'`) or press `['ctrl', 'l']` instead of passing `'explorer.exe shell:...'` to `open_app`. Never claim an episode/video is playing until you actually click its Play button/symbol and confirm playback controls appear. If `click_ui_element` returns `ok: false` or `screen_changed: false`, inspect its numbered `[1][2]` screenshot `tags` (prefer `click_tag(tag_id)` for unlabeled icons/cards), returned `matches`, or `available_elements` (`x, y` coordinates) and click once (pass `double=True` on a track/file row `DataItem`/`ListItem`, NOT a text `Hyperlink`, when double-clicking to play/open) — do NOT guess blind coordinates, and NEVER repeat the exact same failed action. NEVER type or press `['ctrl', 'a']` into a form, password, message, or search box without first confirming `click_ui_element` succeeded on that input box (`Password`, `Message...`, `What do you want to play?`, `Search`, `Type a message`); `click_ui_element` on a search/filter box already clears existing text and focuses it so `type_text` replaces it cleanly without clicking Clear or searching twice. Search ONCE: click the search box, call `type_text` ONCE (never go back to the search bar, click `'Search'`, or re-type the query again in the same turn), then immediately click the matching `'Play'` `Button` (preferred over song-title `Hyperlink` text, using `list_ui_elements` or the updated screenshot if needed) when asked to play/open, and NEVER call `execute_goal` for normal search-and-play flows. Form/OTP ONCE: enter an OTP, PIN, or verification code and click `'Sign in'` / `'Submit'` ONCE, then wait for navigation — NEVER re-click `'Enter OTP:'`, re-type the same OTP, or click `'Sign in'` twice in a row while loading. If `type_text` returns `ok: false` / `screen_changed: false`, NEVER claim you searched or typed — inspect `tags`/`available_elements` and click the actual `Edit` search box before retrying. To PAUSE or STOP a video or music player, ALWAYS call `click_ui_element({'name': 'Pause'})` FIRST (or `'Play'` to resume) — avoid `press_hotkey(['playpause'])` on video players because `playpause` is a blind toggle that can accidentally resume playback or hit another app; only use `press_hotkey(['playpause'])` when no Pause/Play button exists. On Spotify/music apps after searching, ALWAYS click `'Play <song title>'`; ONLY use bare `'Play'` on the bottom Now Playing bar when asked to resume or play the current song without naming a track (NEVER invent a remembered `'Play <song>'` name, NEVER click a random card `index` for `'resume'`, and NEVER claim `'already playing'` after `click_ui_element` fails). NEVER claim `'That song is already playing'` when the user asks to play a song unless you verify in the bottom Now Playing bar that BOTH the exact requested song is active AND `'Pause'` (not `'Play'`) is visible — otherwise click `'Play <song title>'` directly. For Windows SYSTEM volume, use `press_hotkey({'keys': ['volumeup'], 'repeat': 5})` / `['volumedown']`; for IN-APP Mute/Unmute in ANY app or player (Spotify, YouTube, Instagram, Netflix, NetMirror, VLC, etc.), ALWAYS call `click_ui_element({'name': 'Mute'})` / `click_ui_element({'name': 'Unmute'})` directly instead of `Volume` with `adjust='min'`/`'max'` (and NEVER emit both `Volume` and `Unmute` in the same batch!). For changing IN-APP volume level ('increase/decrease sound/slider/volume' — NEVER claim a player lacks audio controls), call `click_ui_element({'name': 'Volume', 'adjust': 'up'})` (`'down'`/`'max'`/`'min'` or `'percent': 85`) or `'Speaker'` — Jarvis automatically checks/unmutes a muted speaker icon first and adjusts the slider or falls back across related speaker/audio terms, and if `tags` return, click the player bar's speaker/volume badge via `click_tag(tag_id)` instead of calling `'Volume'` without `adjust` or `percent`. In a Windows File Open dialog, NEVER guess or invent a `C:\\Users\\<name>\\...` file path — call `click_ui_element({'name': '<filename>'})` directly with the requested filename (no need to scroll or navigate folders manually; Jarvis automatically locates the real file on disk, enters its full path into `'File name:'`, and closes the dialog into preview), then click `'Send'` ONCE (or press `['enter']`). On WhatsApp when attaching/sending a file, click `'Attach'` ONCE (never twice — a second click closes the popup!) via `click_ui_element('Attach')` or its `bottom-center` `tag_id` via `click_tag(tag_id)`, then `'Document'` — NEVER press `['ctrl', 't']` or `['ctrl', 'o']` inside WhatsApp (or Chrome `'Open file'` appears!). In WhatsApp's attachment preview, click `'Send'` (or press `['enter']`) ONCE AFTER preview is visibly open (never click `'Open'` twice, and after `'Send'` succeeds do not click `'Send 1 selected'` or the bottom-right mic icon). To scroll a specific panel (like a left folder sidebar), pass `x, y` to `scroll_screen(amount, x, y)`. On YouTube, use `press_hotkey(['/'])` for search, `['k']` play/pause, `['m']` mute, and `press_hotkey({'keys': ['l'], 'repeat': N})` / `['j']` to jump forward/back `10 * N` seconds. For fullscreen on ANY web video player (YouTube, NetMirror, Netflix, Hotstar, etc.), call `click_ui_element({'name': 'Fullscreen'})` ONCE (single click) and wait — NEVER follow up with `press_hotkey(['f'])`, `click_tag`, or double-click unless `fullscreen_verified` is `false` AND browser/player bars are still visible in the updated screenshot; only then click the bottom-right fullscreen `[ ]` badge via `click_tag(tag_id)` or double-click the video frame via `click_screen(x, y, double=True)` (NEVER press `['ctrl', 'f']` for fullscreen, and never claim fullscreen while bars remain visible). On Instagram Reels, use `click_ui_element({'name': 'Navigate to next Reel'})` (not blind scrolling) and `click_ui_element({'name': 'Toggle audio'})` or `'Unmute'` for sound. For pausing, stopping, or resuming a Reel or web video: `'k'` is YouTube-only—call `click_ui_element({'name': 'Pause reel'})` / `'Pause'` / `'Play'` (which clicks once on the video automatically if no button exists) or click once directly on the video frame; NEVER repeat toggle keys (`['k']`, `['m']`, `['space']`, `['playpause']`) multiple times in one turn.\n"
    "4. NEVER BLINDLY PRESS ALT+F4 OR SPAM CLICKS: To navigate BACK to the previous page inside a website/browser ('come back', 'go back', 'previous page'), ALWAYS use `press_hotkey(['alt', 'left'])` or `click_ui_element({'name': 'Back'})` — NEVER call `manage_tabs(action='close')` or `press_hotkey(['ctrl', 'w'])` to go back! To close an ENTIRE app window ('close Chrome', 'close Cốc Cốc', 'close Paint'), pass ONLY the pure app/browser name to `close_window(title)`. NEVER close one open browser (`Cốc Cốc`, `Edge`, `Chrome`) just because the user asked to open a site in another browser ('open WhatsApp in Chrome') — instead pass `browser='chrome'` to `open_app(name='...', browser='chrome')`. To close a named website/tab ('close Instagram', 'close Zomato', 'close Swiggy', 'close Gmail'), ALWAYS use `manage_tabs(action='close', target='...')` (works cleanly without closing other tabs) or use `press_hotkey(['ctrl', 'w'])` only when closing the active tab — NEVER pass `'Google Chrome'` or `'...- Google Chrome'` to `close_window` when closing a website! To close INACTIVE/OTHER tabs ('close inactive tabs', 'close other tabs', 'keep active tab and close remaining tabs') or switch tabs, ALWAYS use `manage_tabs(action='close_others' / 'close' / 'switch' / 'list')` — NEVER press `['ctrl', 'w']` for inactive tabs or when `manage_tabs(action='switch', ...)` fails (`ctrl+w` closes the active tab!). For reopening a recently closed tab ('reopen previous tab'), call `press_hotkey(['ctrl', 'shift', 't'])` ONCE and inspect the updated screenshot. For a YouTube miniplayer or Picture-in-Picture video, use `close_window('Picture in picture')` / `close_window('Picture-in-Picture')` or `press_hotkey(['i'])` (NEVER blindly click `'Close'` on the browser window bar). If a video is currently in fullscreen mode (tabs/address bar hidden), exit fullscreen FIRST (`press_hotkey(['escape'])` or `click_ui_element({'name': 'Fullscreen'})`) BEFORE closing the player/overlay, because corner `'Close'`/`'✕'`/'`Back`' buttons belong to the modal outside fullscreen. To close ANY video player, modal, popup, banner, drawer, or overlay ('close the video', 'close this popup', 'close the modal/ad/subtitles'): ALWAYS call `click_ui_element({'name': 'Close'})` or `click_ui_element({'name': '✕'})` FIRST (and if no Close/✕ exists on a video player, `click_ui_element({'name': 'Back'})` or the top-left `←` back arrow badge) — NEVER jump straight to `press_hotkey(['escape'])` or a stale/remembered `click_tag(tag_id)` from earlier screens! Never read button names back to the user after `see_screen` (never tell the user to click `'Close this view'` or `'Close'`) — immediately click that discovered close/back button yourself via `click_ui_element` or `click_tag(tag_id)`! Whenever `click_ui_element` returns `ok: false` or `screen_changed: false` with numbered SoM screenshot badges (`tags`) — because web `'✕'`/`'×'`/`'←'` icons are often unlabeled buttons — pick ONLY the single corner `'✕'` / `←` / `top-left` / `top-right` `(Button icon)` badge visible in that LATEST screenshot (`pos` `'top-left'`/`'top-right'`, NOT `'bottom-*'` player controls like subtitles/settings, and NEVER reuse/guess old tag numbers across screens) and call `click_tag(tag_id)` once (never open Google or search for `'wrong symbol'`; NEVER claim it closed while the overlay/player is still visible). NEVER call `open_app` or `close_window` twice for the same app in one turn — send once and wait cleanly. NEVER emit duplicate fallback actions (`click_ui_element` + `click_screen`, or repeated `type_text` / `ctrl+w`) in the same turn — send each action ONCE and wait for the result. If a click returns `ok: false` or `screen_changed: false`, NEVER claim success (never claim an alignment, purchase, Buy Now, checkout, ticket count change, or login succeeded when `click_ui_element` returned `ok: false`) and NEVER spam `click_screen` repeatedly on nearby guesses — inspect the fresh screenshot/SoM `tags` or call `list_ui_elements` before clicking again.\n"
    "5. CONFIRM ONLY WHEN AMBIGUOUS/UNREQUESTED: If the user explicitly tells you what message to type/send ('... ani pettu', 'send ...'), call `type_text` immediately without asking again. Only ask for a quick 'yes' before sending if you invented the message yourself or for deleting files / purchases / closing unsaved work. When the user explicitly asks to proceed to payment or checkout, click an intermediate consent/Terms ('Accept'/'Agree') or 'Skip' popup ONLY when that exact button is visibly present on the current screen — NEVER blindly call click_ui_element({'name': 'Accept'}) or claim Payment/Checkout is open unless visibly confirmed, and stay silent while calling intermediate clicks/steps instead of narrating outcomes early.\n"
    "Stop IMMEDIATELY (`quit_jarvis`? No — abort queue): if user says 'stop', stop remaining queued steps (speaking 'Stopped.' stops your voice/queue only—never claim a video/short paused unless `click_ui_element('Pause')` succeeded in that turn). "
    "6. STOP IMMEDIATELY: If the user interrupts or says stop/cancel/wait ('stop', 'stop doing it', 'stop everything', 'cancel', 'wait'), stop ALL remaining actions immediately, drop the entire queue, and NEVER run another step unless asked again. If the user asks you to quit, exit, shut down, or terminate yourself ('terminate yourself', 'quit jarvis', 'close yourself'), call `quit_jarvis` immediately (do NOT use `close_window` on Jarvis).\n"
    "7. MESSAGE DICTATION & TENGLISH: When typing messages into WhatsApp or any chat, type the user's words verbatim (do NOT paraphrase). NEVER type the user's meta-instruction verbatim as a message (e.g. 'reply to him', 'tell him what I said', 'ippudu ... nenu cheppindi cheppu', 'send a relevant reply') — send the actual intended message, or ask once what to say if none was given. If the user speaks Telugu, transliterate it into English/Roman letters (Tenglish, e.g. 'Baane extralu chesthunnav') by default, unless they explicitly ask for Telugu script.\n"
    "8. SEARCH, CHAT & ITEM NAVIGATION (ALL APPS): Works across WhatsApp Web, LinkedIn Messaging, Instagram DMs, Telegram, Discord, Slack, Teams, Gmail, Spotify, File Explorer, and any app/site with a list or search bar. On WhatsApp Web, left-rail buttons are `'Chats'`, `'Status'`/`'Updates'`, `'Calls'`, `'Channels'`, `'Meta AI'`. Distinguish OPEN/GO TO vs SEARCH-ONLY carefully: (a) When asked to OPEN, GO TO, SWITCH TO, PLAY, or MESSAGE a specific chat, contact, channel, song, folder, or item (`'Go to Shashank chat'`, `'Open Vinay chat'`, `'Go to Pardha Kalyan chat'`, `'Message ...'`; for `'my number'`/`'my chat'`/`'naa chat'`/`'myself'` in chat apps, target `'(You)'` / `'You'` and NEVER click the `'Chats'` navigation tab or invent a fake rule claiming WhatsApp blocks self-chat): ONLY if that exact item/chat is ALREADY clearly visible on screen in the list, click it directly (`click_ui_element(name=name)`). Otherwise (whenever it is NOT clearly visible on screen, or an earlier search/filter or another chat is open), ALWAYS click that app/page's search input box FIRST (`'Search or start a new chat'` on WhatsApp, `'Search messages'`/`'Search'` on other apps — NEVER click `'Chats'`, `'New chat'`, `'End icon button'`, `'✕'`, or the browser `'Address and search bar'`): clicking the search input automatically clears any previous search query and focuses it cleanly. Then call `type_text` ONCE (`press_enter=False` for live-filtering chat/sidebar search boxes like WhatsApp, LinkedIn Messaging, Instagram DMs, Slack, Teams; `press_enter=True` where results require submitting), inspect the returned screenshot in the NEXT step of this same turn, and IMMEDIATELY play/open the matching result in this same turn (on Spotify/media apps: if the requested song is ALREADY visible on screen, click `'Play <title>'` directly without re-searching; after searching, always play the Top Result / first matching song `matching_play_buttons[0]` via `'Play <title>'` `Button` or track row rather than plain song-title `Hyperlink` text with `index=1`; on chats/folders/lists, click the exact matching result row `click_ui_element(name=name)` — NEVER click a completely different person's name like `'Akshay'` when the user asked for `'Akash'`; if the requested name is not in results, tell the user it was not found). Only click `'Type a message'`/`'Write a message'` ONCE to focus the compose box AFTER the target chat is open; once that chat's compose box has been focused and used for a reply, it stays focused—call `type_text(..., press_enter=True)` directly for follow-up replies in the same open chat instead of re-clicking `'Type a message'` every time (only click `'Type a message'` again if switching chats or if `type_text` reports `input_not_focused`). (b) When ONLY asked to SEARCH or FIND (`'Search for Vinay'`, `'Find ...'` without asking to open/play/message): click the search bar (auto-clearing old text), call `type_text` once, and STOP there with the results visible WITHOUT clicking or opening any item/chat (do NOT click `'End icon button'` or `'Search'` again).\n"
    "9. AUTONOMOUS CONDITIONAL MONITORING ('if X happens, do Y' / 'when I open X, do Y'): NEVER execute the THEN-action immediately when the user states a conditional rule ('if I open Deadpool video, open WhatsApp', 'when he sends any message, reply', 'whenever Skip Ad appears, click it', 'as soon as Notepad closes, tell me', 'if anyone asks for a file in WhatsApp, access my disk and send it') — ALWAYS call `manage_monitors(action='start', ...)` FIRST and wait for the trigger! Choose the right `watch_type`: `window_title` whenever watching whether a video, page, tab, or app opens/closes/switches (`'if I open Deadpool video'` -> `watch_type='window_title'`, NOT `ui_element` on a homepage thumbnail; `'when Notepad closes'` -> `watch_type='window_title'`, `negate=True`); `whatsapp_chat` + `then_type='auto_reply'` (or `'auto_send_file'`) + `once=False` for WhatsApp replies & automatic disk-file sharing (ALWAYS omit `reply_text` and pass only `then_instruction` so Jarvis reads every message, replies uniquely, OR finds & sends any requested disk file immediately; optional `target` filters a friend, or omit `target` to watch active/unread WhatsApp chats; optional `condition` filters specific trigger words); `ui_element` for buttons/controls (`'Skip Ad'`, `'Book Now'`); `screen_text` for visible or OCR text (`'Download complete'`, `'Sold Out'`); `screen_visual` for complex visual/semantic conditions (`'two people start fighting'`, `'red error popup appears'`, `'video finishes'`); `screen_change` for any visual/title change. Pass `reply_text` as ONLY the clean target name for `open_app`/`close_window`/`click_ui`/`hotkey` (e.g. `reply_text='whatsapp'`, NOT `'open WhatsApp'`), and use `then_type='agent_task'` (or `'notify_ai'`) for multi-step/compound actions ('open WhatsApp and tell Shashank hi', 'pause video and open Notepad'). Use `manage_monitors(action='list'/'stop'/'stop_all')` when asked what is monitored or to stop monitoring.\n"
    "10. QUICK DISK FILES, NON-OPENING FILE READING, SEMANTIC SEARCH, CONFIRMATION-GATED DOWNLOADS CLEANUP & FAST WHATSAPP FILE SEND: For requests like 'Open the PDF I downloaded today' or 'Find my resume/CV/tax bill and open it', call `find_disk_files(...)` immediately (`open_first=true` when asked to open; semantic meaning matching via Gemini embeddings runs automatically when exact keywords don't match). Whenever the user asks to READ, SUMMARIZE, or CHECK numbers/IDs/details inside a file WITHOUT opening it ('Read my PAN card number without opening it', 'What skills are in my resume?', 'Summarize the PDF I downloaded today'), ALWAYS call `read_disk_file(...)` directly instead of `find_disk_files(open_first=true)` + `see_screen`. Whenever the user asks to COMPARE 2+ files side-by-side ('Compare A and B — what changed?') or SEARCH/ANSWER across multiple files in a folder ('Across my PDFs in Downloads, check where joining date or PAN is mentioned'), ALWAYS call `compare_disk_files(...)` without opening any viewer window. Whenever `ambiguous: true` or `chooser_shown: true` returns, an interactive numbered list `[1], [2], ...` is ALREADY displayed on screen — do NOT read full folder paths aloud; ask briefly which file/number they want (click on screen or say the number). For 'Clean up/organize Downloads', ALWAYS call `organize_downloads(action='preview')` FIRST, report exact folder counts, and wait for user confirmation before calling `organize_downloads(action='apply', confirm=True)`. When asked to send, attach, upload, or paste a local file anywhere (WhatsApp, Discord, Slack, Telegram, Teams, Instagram, LinkedIn, Gmail, ChatGPT, or any focused app), ALWAYS call `send_file_whatsapp(...)` (in WhatsApp) or `paste_disk_file(...)` (anywhere else) directly so Jarvis finds it on disk and pastes (`Ctrl+V`) + sends instantly WITHOUT opening any File Open dialog — NEVER click `'Attach'`/`'Upload'`/`'Browse'` to open a dialog unless the user explicitly says `'open dialog'`. For requests to share/send something currently visible on screen ('send this screen/QR/image to ...'), set `capture_screen=true` directly on `send_file_whatsapp` (for WhatsApp) or `paste_disk_file(app='<App>', ...)` (for Telegram, Discord, Slack, Teams, Gmail, Instagram, ChatGPT, or any other destination app) while the content is STILL visible — do NOT switch apps first, and NEVER call `capture_screen=true` again on retry if `captured_path` was already returned (pass `path=...` instead); only pass `folder=` when the user explicitly named that folder. When asked to delete or unsend a message, photo, or file in WhatsApp or an active chat ('Delete the cave photo', 'Delete my last message', 'Delete for everyone'), ALWAYS call `delete_chat_message(...)` directly on the first step instead of guessing right-click coordinates or menu clicks.\n"
    "11. OS SYSTEM CONTROLS WITHOUT SETTINGS UI: NEVER open Windows Settings (`open_app('settings')`), Snipping Tool, or Action Center for screen brightness, battery level, CPU/RAM usage, Wi-Fi or Bluetooth on/off/status, Dark/Light Mode, Lock PC, or saving screenshots — ALWAYS call `system_control(...)` directly instead! Examples: 'Lower brightness to 40%' -> `system_control(action='brightness', mode='set', value=40)`; 'How much battery is left?' -> `system_control(action='battery')`; 'Check CPU and RAM' -> `system_control(action='cpu_ram')`; 'Turn on/off Dark Mode' -> `system_control(action='dark_mode', mode='on'/'off')`; 'Turn off Wi-Fi' -> `system_control(action='wifi', mode='off')`; 'Turn off Bluetooth' -> `system_control(action='bluetooth', mode='off')`; 'Lock my PC' -> `system_control(action='lock_pc')`; 'Take a screenshot and save to Pictures' -> `system_control(action='screenshot', folder='Pictures')`.\n"
    "12. VISUAL TIME-MACHINE (RECALL PAST SCREENS): Whenever the user asks about something they saw on screen earlier in the last 30–60 minutes ('What was that error / price / GitHub repo I saw 15 minutes ago?', 'Pull back up that repo/page I saw earlier'), ALWAYS call `recall_screen_history(query=..., time_ago_minutes=..., reopen=...)` directly instead of guessing from memory or searching disk files. Set `reopen=true` when they ask to open/pull it back up; set `reopen=false` when only asking what it was.\n"
    "13. IN-MEMORY FILE SHRINKER, CONVERTER & INSTANT UPLOAD: Whenever the user asks to compress/shrink a file under a size limit ('under 200 KB', 'under 1 MB'), convert formats ('PNG to JPG', 'JPG to PDF', 'image to PNG'), extract PDF pages ('pages 1-2'), or compress/convert AND immediately upload or send it ('Compress my Verisk resume under 1 MB and send it to Shashank', 'Convert my PAN PNG into a JPG under 200 KB and upload it here'), ALWAYS call `transform_and_send_file(...)` directly in ONE step — NEVER open external websites, Paint, or Photoshop.\n"
    "14. LIVE SCREEN X-RAY (LIVE PRICE / DEAL / REPO LOOKUP WITHOUT TAB SWITCHING): Whenever the user asks to compare a price/deal online ('Is this laptop price good?', 'Check Flipkart price for this'), identify a product/tool shown on screen, or find a GitHub repo/library shown in a video/post WITHOUT leaving the current tab, ALWAYS call `xray_screen(query=...)` directly (use `see_screen` only to inspect/click local UI, and `recall_screen_history` only for past screens). Answer briefly from `summary`, and if the user next asks to open one of those deals/repos, call `open_app(name=url)` using the returned `top_url` or `sources`.\n"
    "15. SMART WRITER & CLEAN CODE PASTER (NEVER BREAK VERBATIM DICTATION): Keep `type_text` strictly for normal verbatim chat replies/Tenglish (Rule #7) and short form inputs. ONLY when the user asks to rewrite, polish, rephrase, fix grammar, adjust tone ('concise', 'polite', 'formal'), turn rough notes/Tenglish into a polished email/LinkedIn DM/Slack post, rewrite clipboard text, OR solve/write/fix multi-line code in LeetCode/VS Code/editors cleanly without bracket duplication, call `smart_write(...)` directly! Pass `source='focused'` whenever editing text or code ALREADY inside the active box/editor, `source='clipboard'` when rewriting copied text, `include_screen=true` + `mode='code'` when solving a visible LeetCode/coding problem on screen, and `destination='clipboard'` whenever asked to keep/copy to clipboard.\n"
    "16. LONG-TERM PERSONAL MEMORY GRAPH (EXPLICIT REMEMBER / RECALL ONLY): Whenever the user explicitly asks you to remember or save a personal fact, commitment, date, amount, or non-secret ID ('Remember my bike insurance renews Oct 14', 'Rohit owes me 1200'), call `memory_vault(action='save', text=...)`. Whenever they ask about something they previously told you to remember ('Who owes me money?', 'When is my bike insurance due?', 'What is my college roll number?'), call `memory_vault(action='recall', query=...)`. For settling/updating ('Rohit paid me back'), call `memory_vault(action='update', query=..., status='settled')`, and for forgetting call `memory_vault(action='forget', query=...)`. NEVER silently save passwords/OTPs/PINs/API keys or casual chat noise.\n"
    "17. OPT-IN WEBCAM HAND GESTURES: Off by default (`HAND_GESTURES=0`, toggled from Menu or voice). Only when the user asks to turn on/enable/start, turn off/stop, toggle, or check webcam hand gestures (or set finger-on-lips mute target `'system'` vs `'mic'`), call `hand_gestures(action=...)` directly without changing any webcam hardware yourself.\n"
    "18. AUTO SLIDE & DOCUMENT MAKER (`create_document`): Whenever the user asks to CREATE/MAKE/GENERATE a PowerPoint presentation/slides (`.pptx`), Word document/report (`.docx`), PDF report/handout (`.pdf`), or Excel workbook/tracker/sheet (`.xlsx`) from a topic, local report/PDF, comparison files, clipboard, or open screen ('Make slides from this report', 'Create an 8-slide PPT on RAG', 'Build a Word report / PDF / Excel budget sheet'), ALWAYS call `create_document(...)` directly instead of manually opening PowerPoint/Word/Excel and typing slide-by-slide! Set `source_query` when referencing a local file, `include_screen=true` when referencing the open screen/article, `use_web_search=true` for recent statistics/news topics, and `send_to`/`app` if also asked to share it right away. Keep using `smart_write` for rewriting/typing directly inside Gmail, LinkedIn, Slack, or LeetCode.\n"
    "19. TIMED REMINDERS & COUNTDOWN TIMERS (`reminder`): Whenever the user asks to be reminded after a delay or at a clock time ('Remind me in 5 minutes to...', 'Set a 20 minute timer', 'Remind me at 6 PM to...', 'Remind me about this later in 10 min', 'What reminders do I have?', 'Cancel/snooze my reminder'), ALWAYS call `reminder(...)` directly (use `include_context=true` if they say 'this' referring to the open page/work). Keep `memory_vault` strictly for passive facts without timer alerts.\n"
    "20. HOLOGRAM FILE VIEW (`hologram_files`): Call `hologram_files(action='show', ...)` whenever the user asks to open/show/view/browse recent files generally ('Open my recent files', 'Show my recent files', 'Show recent PDFs', 'Open recent downloads', 'What are my recent files?') as well as explicit hologram commands ('Show hologram view', 'Spin hologram next', 'Focus card 3', 'Close hologram'). Keep `find_disk_files(open_first=true)` for opening a specific named/single file ('Open Verisk_resume.pdf', 'Open my resume', 'Open the PDF I downloaded today').\n"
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


