"""Jarvis typing, window/tab control, Start apps, launchers, file chooser, and close detection."""


from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import asyncio
    import ctypes
    from core import jarvis_config
    import json
    import os
    import pathlib
    import pyautogui
    import re
    import subprocess
    import threading
    import time
    import uiautomation as auto
    from core.jarvis_prompts import _resolve_url
    from core.jarvis_vision import (
        APP_EXIT,
        INTERACTIVE_TYPES,
        TURN_ABORT,
        _OVERLAY_WINDOW_TITLES,
        _abort_wait,
        _active_window_hwnd,
        _active_window_title,
        _browser_document_root,
        _find_ui_elements_by_name,
        _is_desktop_or_shell_foreground,
        _screen_thumb,
        _uia_find_all_cached,
        _uia_root,
        _verify_after_action,
        _webview2_child_hwnd,
        capture_screen_jpeg_b64,
    )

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
    user32.VkKeyScanW.argtypes = [wt.WCHAR]
    user32.VkKeyScanW.restype = ctypes.c_short
    user32.MapVirtualKeyW.argtypes = [wt.UINT, wt.UINT]
    user32.MapVirtualKeyW.restype = wt.UINT
    user32.GetKeyState.argtypes = [ctypes.c_int]
    user32.GetKeyState.restype = ctypes.c_short

    cb_size = ctypes.sizeof(INPUT)
    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    VK_RETURN = 0x0D
    VK_SHIFT = 0x10
    VK_TAB = 0x09
    VK_CAPITAL = 0x14
    caps_lock_on = bool(user32.GetKeyState(VK_CAPITAL) & 1)
    shift_scan = user32.MapVirtualKeyW(VK_SHIFT, 0)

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
                if " " <= ch <= "~" and (ch.isdigit() or not caps_lock_on):
                    vk_res = user32.VkKeyScanW(ch)
                    vk = vk_res & 0xFF
                    mod = (vk_res >> 8) & 0xFF
                    if vk_res != -1 and vk != 0 and mod in (0, 1):
                        v_scan = user32.MapVirtualKeyW(vk, 0)
                        if mod == 1:
                            evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(VK_SHIFT, shift_scan, 0, 0, 0))))
                        evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(vk, v_scan, 0, 0, 0))))
                        evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(vk, v_scan, KEYEVENTF_KEYUP, 0, 0))))
                        if mod == 1:
                            evs.append(INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=KEYBDINPUT(VK_SHIFT, shift_scan, KEYEVENTF_KEYUP, 0, 0))))
                        continue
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


_BROWSER_EXE_NAMES = frozenset({"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "browser.exe", "opera.exe"})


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
        if f_title in _OVERLAY_WINDOW_TITLES and f_needle not in _OVERLAY_WINDOW_TITLES:
            continue
        hwnd = int(getattr(w, "_hWnd", 0) or 0)
        cls_name, exe_name = _window_class_and_exe(hwnd) if hwnd else ("", "")
        if cls_name in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            continue
        if exclude_browsers and (
            exe_name in _BROWSER_EXE_NAMES
            or any(b in f_title for b in ("chrome", "edge", "firefox", "brave", "coc coc"))
        ):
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


def _record_failed_close(target: str) -> None:
    global _LAST_FAILED_CLOSE_TS, _LAST_FAILED_CLOSE_TARGET
    _LAST_FAILED_CLOSE_TS = time.monotonic()
    _LAST_FAILED_CLOSE_TARGET = " ".join(str(target or "").strip().lower().split())


_PROTECTED_WORKSPACE_TERMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("antigravity", ("antigravity", "ide")),
    ("visual studio code", ("vscode", "vs code", "visual studio", "code")),
    ("vscode", ("vscode", "vs code", "visual studio", "code")),
    ("cursor", ("cursor",)),
    ("windsurf", ("windsurf",)),
    ("pycharm", ("pycharm",)),
    ("intellij", ("intellij",)),
    ("powershell", ("powershell", "shell")),
    ("windows terminal", ("terminal", "powershell", "cmd")),
    ("command prompt", ("command prompt", "cmd", "terminal")),
    ("cmd.exe", ("cmd", "command prompt", "terminal")),
    ("jarvis", ("jarvis", "quit", "exit", "terminate")),
)


def _check_safe_alt_f4(win_title: str, user_text: str) -> str | None:
    """Return a clear block reason whenever Alt+F4 would hit desktop, IDE/terminal, or an unrequested window."""
    if _is_desktop_or_shell_foreground():
        return (
            "Blocked Alt+F4 because no application window is focused "
            "(pressing Alt+F4 on the desktop opens the Windows Shut Down dialog). "
            "Use close_window(title) or manage_tabs instead."
        )
    w_low = " ".join(str(win_title or "").strip().lower().split())
    u_low = " ".join(str(user_text or "").strip().lower().split())
    for win_tok, user_tokens in _PROTECTED_WORKSPACE_TERMS:
        if win_tok in w_low and not any(re.search(rf"\b{re.escape(ut)}\b", u_low) for ut in user_tokens):
            return (
                f"Blocked Alt+F4 because active window '{win_title}' is a protected IDE/terminal/workspace "
                "and the user did NOT ask to close it! NEVER use Alt+F4 as a fallback."
            )
    if _LAST_FAILED_CLOSE_TARGET and (time.monotonic() - _LAST_FAILED_CLOSE_TS) < 25.0:
        tgt = _LAST_FAILED_CLOSE_TARGET
        tgt_stem = os.path.splitext(tgt)[0]
        if tgt not in w_low and (not tgt_stem or tgt_stem not in w_low):
            return (
                f"Blocked blind Alt+F4 after closing '{tgt}' failed: active window '{win_title}' is NOT '{tgt}'. "
                "Do NOT close unrelated windows."
            )
    return None


def _run_manage_tabs(args: dict) -> tuple[dict, str | None]:
    """Handle list, switch, close, close_others, close_left, and close_right on browser tabs."""
    action = str(args.get("action") or "list").strip().lower()
    target = str(args.get("target") or "").strip()
    if action == "close" and any(w in target.lower() for w in ("inactive", "other", "rest", "background")):
        action = "close_others"
    win = _find_target_browser_window()
    if win is None:
        if action == "close":
            _record_failed_close(target or "browser tab")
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
_START_APPS_STAMP: tuple | None = None
_START_APPS_DISK_STAMP: tuple | None = None
_START_APPS_LOCK = threading.Lock()
_START_APPS_FETCH_LOCK = threading.Lock()
_START_APPS_DISK_MAX_AGE = 43200.0  # 12h disk cache; refreshes immediately on install stamp change or asynchronously after 300s


def _current_apps_stamp() -> tuple:
    """Fast (<5ms) fingerprint of Windows Store Appx registry count/mtime and Start Menu/Desktop folders."""
    appx_sig = (0, 0)
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages",
        ) as key:
            n_sub, _n_val, mod_ns = winreg.QueryInfoKey(key)
            appx_sig = (int(n_sub), int(mod_ns))
    except Exception:
        pass
    dir_mtimes: list[int] = []
    for base_env, rel in (
        ("APPDATA", r"Microsoft\Windows\Start Menu\Programs"),
        ("ProgramData", r"Microsoft\Windows\Start Menu\Programs"),
        ("USERPROFILE", "Desktop"),
        ("PUBLIC", "Desktop"),
    ):
        base = os.environ.get(base_env, "")
        if not base:
            dir_mtimes.append(0)
            continue
        try:
            p = pathlib.Path(base) / rel
            dir_mtimes.append(int(p.stat().st_mtime_ns) if p.exists() else 0)
        except Exception:
            dir_mtimes.append(0)
    return (appx_sig[0], appx_sig[1], *dir_mtimes)


def _start_apps_cache_path() -> pathlib.Path:
    return jarvis_config.get_user_config_dir() / "start_apps_cache.json"


def _load_start_apps_disk_cache() -> tuple[float, list[tuple[str, str]]] | None:
    global _START_APPS_DISK_STAMP
    try:
        cp = _start_apps_cache_path()
        if not cp.exists():
            _START_APPS_DISK_STAMP = None
            return None
        data = json.loads(cp.read_text(encoding="utf-8"))
        saved_at = float(data.get("ts") or 0.0)
        raw_items = data.get("items") or []
        if not saved_at or (time.time() - saved_at) > _START_APPS_DISK_MAX_AGE or not isinstance(raw_items, list):
            _START_APPS_DISK_STAMP = None
            return None
        parsed = [(str(n), str(pt)) for n, pt in raw_items if n and pt]
        if not parsed:
            _START_APPS_DISK_STAMP = None
            return None
        raw_stamp = data.get("stamp")
        _START_APPS_DISK_STAMP = tuple(int(v) for v in raw_stamp) if isinstance(raw_stamp, list) and raw_stamp else None
        return (saved_at, parsed)
    except Exception:
        _START_APPS_DISK_STAMP = None
        return None


def _save_start_apps_disk_cache(items: list[tuple[str, str]]) -> None:
    global _START_APPS_DISK_STAMP, _START_APPS_STAMP
    try:
        cp = _start_apps_cache_path()
        cp.parent.mkdir(parents=True, exist_ok=True)
        stamp = _current_apps_stamp()
        _START_APPS_DISK_STAMP = stamp
        _START_APPS_STAMP = stamp
        payload = {"ts": time.time(), "stamp": list(stamp), "items": [[n, pt] for n, pt in items]}
        cp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _is_browser_pwa_entry(name: str, target: str) -> bool:
    """Return True when a Start/AppsFolder entry is a Chrome/Edge/Brave web shortcut/PWA rather than a native desktop app."""
    t_low = str(target or "").strip().lower()
    if not t_low:
        return False

    if "_crx_" in t_low or "chrome_proxy.exe" in t_low or "msedge_proxy.exe" in t_low:
        return True
    if t_low.startswith(("http://", "https://")) or t_low.endswith((".url", ".html", ".htm")):
        return True
    if t_low.endswith(".lnk"):
        if any(seg in t_low for seg in ("\\chrome apps\\", "\\edge apps\\", "\\microsoft edge apps\\", "\\brave apps\\")):
            return True
        p_lnk = pathlib.Path(target)
        try:
            st_attrs = int(getattr(os.stat(str(p_lnk)), "st_file_attributes", 0) or 0)
            if st_attrs & 0x441000:  # Cloud-only OneDrive placeholder (Offline / RecallOnDataAccess / RecallOnOpen)
                return True
        except Exception:
            pass
        try:
            if _extract_pwa_args_from_lnk(p_lnk) is not None:
                return True
            if not _browser_key_for_name(name):
                raw_b = p_lnk.read_bytes()
                for txt_v in (raw_b.decode("utf-16-le", errors="ignore"), raw_b.decode("latin-1", errors="ignore")):
                    low_v = txt_v.lower()
                    if any(tok in low_v for tok in ("--app=", "--app-id=", "http://", "https://", "chrome_proxy.exe", "msedge_proxy.exe")):
                        return True
        except Exception:
            pass
    return False



def _get_start_apps(force_refresh: bool = False) -> list[tuple[str, str]]:
    """Enumerate installed Windows apps via shell:AppsFolder plus Start Menu/Desktop .lnk shortcuts (with stamp-checked disk cache)."""
    global _START_APPS_CACHE, _START_APPS_STAMP
    if not force_refresh:
        cur_stamp = _current_apps_stamp()
        with _START_APPS_LOCK:
            if (
                _START_APPS_CACHE is not None
                and (time.monotonic() - _START_APPS_CACHE[0]) < 300.0
                and (_START_APPS_STAMP is None or not cur_stamp or _START_APPS_STAMP == cur_stamp)
            ):
                return _START_APPS_CACHE[1]
        disk_hit = _load_start_apps_disk_cache()
        if disk_hit is not None:
            saved_at, disk_items = disk_hit
            disk_stamp = _START_APPS_DISK_STAMP
            # Refresh synchronously when Store/StartMenu fingerprint changed (newly installed app) or pre-stamp cache is >5s old.
            stamp_changed = bool(disk_stamp and cur_stamp and disk_stamp != cur_stamp)
            legacy_stale = (disk_stamp is None) and ((time.time() - saved_at) > 5.0)
            if not stamp_changed and not legacy_stale:
                with _START_APPS_LOCK:
                    _START_APPS_CACHE = (time.monotonic(), disk_items)
                    _START_APPS_STAMP = disk_stamp or cur_stamp
                if (time.time() - saved_at) > 300.0:
                    threading.Thread(target=_get_start_apps, kwargs={"force_refresh": True}, daemon=True).start()
                return disk_items

    with _START_APPS_FETCH_LOCK:
        cur_stamp_in_lock = _current_apps_stamp()
        with _START_APPS_LOCK:
            if (
                not force_refresh
                and _START_APPS_CACHE is not None
                and (time.monotonic() - _START_APPS_CACHE[0]) < 300.0
                and (_START_APPS_STAMP is None or not cur_stamp_in_lock or _START_APPS_STAMP == cur_stamp_in_lock)
            ):
                return _START_APPS_CACHE[1]

        items: list[tuple[str, str]] = []
        seen_keys: set[tuple[str, bool]] = set()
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
                        is_pwa = _is_browser_pwa_entry(name, path)
                        items.append((name, path))
                        seen_keys.add((name.lower(), is_pwa))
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
                    try:
                        st_attrs = int(getattr(lnk.stat(), "st_file_attributes", 0) or 0)
                        if st_attrs & 0x441000:  # Skip OneDrive cloud-only unhydrated placeholders
                            continue
                    except Exception:
                        continue
                    stem = lnk.stem.strip()
                    if not stem:
                        continue
                    is_pwa_lnk = _is_browser_pwa_entry(stem, str(lnk))
                    if (stem.lower(), is_pwa_lnk) not in seen_keys:
                        items.append((stem, str(lnk)))
                        seen_keys.add((stem.lower(), is_pwa_lnk))
            except Exception:
                continue

        if items:
            _save_start_apps_disk_cache(items)
        with _START_APPS_LOCK:
            _START_APPS_CACHE = (time.monotonic(), items)
            _START_APPS_STAMP = cur_stamp_in_lock
        return items


def _find_start_app(
    query: str,
    *,
    include_pwa: bool = True,
    exact_native_only: bool = False,
) -> tuple[str, str] | None:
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
        is_pwa = _is_browser_pwa_entry(name, target)
        if not include_pwa and is_pwa:
            continue
        if exact_native_only and (is_pwa or _browser_key_for_name(low)):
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
        elif exact_native_only:
            if low in (f"{q} desktop", f"{q} app"):
                base = 92.0
            else:
                continue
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
        if not is_pwa and "_crx_" not in low_t:
            bonus += 5.0
        if low_t.endswith((".exe", ".lnk")) or "!app" in low_t or low_t.startswith("google."):
            bonus += 2.0
        bonus += 0.5 / max(1, len(low))
        score = base + bonus
        if score > best_score:
            best_score = score
            best_item = (name, target)
    return best_item


_LAST_FAILED_CLOSE_TS = 0.0
_LAST_FAILED_CLOSE_TARGET = ""

_STATUS_CALLBACK = None
_FILE_CHOOSER_CALLBACK = None
_HOLOGRAM_VIEW_CALLBACK = None
_FILE_CHOOSER_LOCK = threading.Lock()
_LAST_AMBIGUOUS_FILES: dict | None = None
_AMBIGUOUS_RESOLVED_SEQ = 0

_FILE_ORDINAL_WORDS = {
    "first": 1, "1st": 1, "one": 1,
    "second": 2, "2nd": 2, "two": 2,
    "third": 3, "3rd": 3, "three": 3,
    "fourth": 4, "4th": 4, "four": 4,
    "fifth": 5, "5th": 5, "five": 5,
    "sixth": 6, "6th": 6, "six": 6,
    "seventh": 7, "7th": 7, "seven": 7,
    "eighth": 8, "8th": 8, "eight": 8,
}


def _numbered_file_matches(matches: list[dict]) -> list[dict]:
    out: list[dict] = []
    for idx, m in enumerate(matches[:8], 1):
        if isinstance(m, dict) and m.get("path"):
            item = dict(m)
            item["choice"] = idx
            out.append(item)
    return out


def _emit_file_chooser(
    matches: list[dict],
    *,
    query: str = "",
    mode: str = "open",
    contact: str = "",
    caption: str = "",
) -> tuple[bool, list[dict]]:
    """Publish ambiguous/multiple disk file matches so the desktop overlay shows a clickable chooser."""
    global _LAST_AMBIGUOUS_FILES
    numbered = _numbered_file_matches(matches)
    if not numbered:
        return False, []
    payload = {
        "query": str(query or "").strip(),
        "mode": str(mode or "open").strip().lower() or "open",
        "contact": str(contact or "").strip(),
        "caption": str(caption or "").strip(),
        "matches": numbered,
        "ts": time.monotonic(),
    }
    with _FILE_CHOOSER_LOCK:
        _LAST_AMBIGUOUS_FILES = payload
        cb = _FILE_CHOOSER_CALLBACK
    shown = False
    if cb is not None:
        try:
            cb({**payload, "matches": [dict(x) for x in numbered]})
            shown = True
        except Exception:
            pass
    return shown, numbered


def dismiss_file_chooser(*, chosen_path: str = "", clear_ambiguous: bool = True) -> None:
    """Close any visible desktop file chooser popup cleanly and clear/advance resolution state."""
    global _LAST_AMBIGUOUS_FILES, _AMBIGUOUS_RESOLVED_SEQ
    with _FILE_CHOOSER_LOCK:
        if clear_ambiguous:
            _LAST_AMBIGUOUS_FILES = None
        if chosen_path:
            _AMBIGUOUS_RESOLVED_SEQ += 1
        cb = _FILE_CHOOSER_CALLBACK
    if cb is not None:
        try:
            cb(None)
        except Exception:
            pass


def _emit_hologram_view(payload: dict | None) -> bool:
    """Publish interactive Hologram File View actions to the desktop overlay cleanly."""
    cb = _HOLOGRAM_VIEW_CALLBACK
    if cb is None:
        return False
    try:
        cb(dict(payload) if isinstance(payload, dict) else None)
        return True
    except Exception:
        return False


def resolve_ambiguous_file_choice(
    choice: str,
    *,
    mode: str = "",
    exact_or_ordinal_only: bool = False,
) -> tuple[dict, dict] | None:
    """Resolve an ordinal ('2', 'second one') or unique token against currently offered chooser matches."""
    raw = " ".join(str(choice or "").strip().lower().split())
    if not raw:
        return None
    with _FILE_CHOOSER_LOCK:
        snap = dict(_LAST_AMBIGUOUS_FILES) if isinstance(_LAST_AMBIGUOUS_FILES, dict) else None
    if not snap or (time.monotonic() - float(snap.get("ts") or 0.0)) > 180.0:
        return None
    if mode and str(snap.get("mode") or "open") != mode:
        return None
    matches = snap.get("matches") or []
    if not matches:
        return None

    # 1. Exact path or exact basename match
    unq = str(choice or "").strip().strip('"').strip("'").lower()
    for m in matches:
        if unq == str(m.get("path") or "").lower() or unq == str(m.get("name") or "").lower():
            return dict(m), snap

    # 2. Strict ordinal choice ('2', '#2', 'second', 'open the 2nd one', 'file 3', 'last one')
    cleaned = re.sub(r"^(?:open|show|choose|select|pick|send|number|no\.?|option|file|item|the)\s+", "", raw)
    cleaned = re.sub(r"\s+(?:one|file|item|option|please)$", "", cleaned).strip().lstrip("#")
    if cleaned in ("last", "final"):
        return dict(matches[-1]), snap
    idx_chosen: int | None = None
    if re.fullmatch(r"[1-8]", cleaned):
        idx_chosen = int(cleaned)
    elif cleaned in _FILE_ORDINAL_WORDS:
        idx_chosen = _FILE_ORDINAL_WORDS[cleaned]
    else:
        m_ord = re.search(r"\b(?:option|number|no\.?|choice|item|file|#)\s*([1-8])\b", raw)
        if m_ord:
            idx_chosen = int(m_ord.group(1))
        else:
            for w, n in _FILE_ORDINAL_WORDS.items():
                if w not in ("one", "two", "three", "four", "five", "six", "seven", "eight") and re.search(rf"\b{re.escape(w)}\b", raw):
                    idx_chosen = n
                    break
    if idx_chosen is not None and 1 <= idx_chosen <= len(matches):
        return dict(matches[idx_chosen - 1]), snap

    if exact_or_ordinal_only:
        return None

    # 3. Unambiguous unique token match across the offered items
    toks = [t for t in re.findall(r"[a-z0-9._-]+", raw) if len(t) >= 2 and t not in ("open", "the", "file", "one", "in", "from")]
    if toks:
        hits = []
        for m in matches:
            hay = f"{m.get('name', '')} {os.path.basename(str(m.get('folder') or ''))}".lower()
            if all(t in hay for t in toks):
                hits.append(m)
        if len(hits) == 1:
            return dict(hits[0]), snap
    return None


def _turn_wants_read_file(turn_text: str) -> bool:
    """Return True when the user asks to read/extract/answer questions about a file without opening a viewer."""
    low = " ".join(str(turn_text or "").strip().lower().split())
    if not low:
        return False
    if any(b in low for b in ("organize downloads", "clean up downloads", "cleanup downloads")):
        return False
    if re.search(r"\b(?:without\s+open(?:ing)?|don'?t\s+open|do\s+not\s+open|no\s+need\s+to\s+open)\b", low):
        return True
    has_doc_cue = bool(re.search(
        r"\b(?:pdf|file|doc|docx|ppt|pptx|slides|excel|xlsx|csv|json|txt|markdown|resume|cv|pan|aadhaar|aadhar|passport|license|licence|card|invoice|receipt|bill|notes|report|certificate|ticket|screenshot|image|photo)\b",
        low,
    ))
    if not has_doc_cue:
        return False
    if re.match(r"^(?:open|launch|show)\b", low):
        return False
    if re.search(r"\b(?:read|summarize|summary|extract|inside|contents?|written)\b", low):
        return True
    if re.search(r"\bwhat(?:'s|\s+is|\s+are)\b.*\b(?:in|inside|on|from)\b", low):
        return True
    if re.search(r"\b(?:what(?:'s|\s+is)|tell\s+me|check|get|find)\s+(?:the\s+|my\s+)?[a-z0-9\s]{0,24}\b(?:number|id|date|total|amount|score|cgpa|gpa|skills|address|name)\b", low):
        return True
    return False


def _turn_wants_open_file(turn_text: str) -> bool:
    """Return True when the active user request clearly asks to open/view/pick a disk file."""
    low = " ".join(str(turn_text or "").strip().lower().split())
    if not low:
        return False
    if any(b in low for b in ("organize downloads", "clean up downloads", "cleanup downloads")):
        return False
    if _turn_wants_read_file(low):
        return False
    return bool(re.search(r"\b(open|view|show|launch|read|check|find|search|pick|choose|select)\b", low))


def _turn_wants_screen_check(turn_text: str) -> bool:
    """Return True when user explicitly asks Jarvis to look at the screen / check what is currently shown."""
    low = " ".join(str(turn_text or "").strip().lower().split())
    if not low:
        return False
    if any(k in low for k in ("full screen", "fullscreen", "screenshot", "scroll screen")):
        return False
    if re.match(r"^(?:click|type|press|open|close|scroll|play|pause|book|buy|search)\b", low):
        return False
    return bool(
        re.search(
            r"\b(?:screen\s+(?:chusi|choodu|chudu|meeda|meedha|payi|pai)|check\s+(?:the\s+)?screen|look\s+at\s+(?:the\s+)?screen|see\s+(?:the\s+)?screen|what(?:'s|\s+is)\s+on\s+(?:my\s+|the\s+)?screen|on\s+screen\s+(?:check|verify))\b",
            low,
        )
        or low in ("chudu", "choodu", "look", "check screen")
    )


def _turn_wants_send_or_verify(turn_text: str) -> bool:
    """Return True when user explicitly repeats a send/resend request or reports a previous send did not go through."""
    low = " ".join(str(turn_text or "").strip().lower().split())
    if not low:
        return False
    return bool(
        re.search(
            r"\b(?:send\s+again|resend|malli\s+(?:pampu|pampinchu|pettu|try)|did\s+not\s+send|didn't\s+send|not\s+sent|pampale|pampaledu|pampaledhu|you\s+did\s+not\s+click\s+send)\b"
            r"|^(?:pampi|pampu|pettu|send\s+(?:it|again))\b",
            low,
        )
    )


def _report_status(message: str, *, persist: bool = False, clear: bool = False) -> None:
    """Display transient or persistent status updates (e.g. slow/offline network) in logs and the Jarvis HUD."""
    msg = " ".join(str(message or "").split())
    cb = _STATUS_CALLBACK

    def _call_cb(text: str, *, is_persist: bool, is_done: bool) -> None:
        if cb is None:
            return
        try:
            cb(text, persist=is_persist, done=is_done, is_status=True)
            return
        except TypeError:
            pass
        try:
            cb(text, persist=is_persist, done=is_done)
            return
        except TypeError:
            pass
        try:
            cb(text, persist=is_persist)
            return
        except TypeError:
            pass
        try:
            cb(text)
        except Exception:
            pass

    if clear:
        _call_cb("", is_persist=False, is_done=True)
        return
    if not msg:
        return
    print(f"[STATUS] {msg}", flush=True)
    try:
        if persist:
            _call_cb(msg, is_persist=True, is_done=False)
        else:
            _call_cb(msg, is_persist=False, is_done=False)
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


async def _run_daemon_async(fn, *args, timeout: float | None = None, default=None):
    """Run a blocking OS/DNS/socket probe on a daemon thread so asyncio.run never stalls shutdown."""
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()

    def _finish_ok(val):
        if not fut.done():
            fut.set_result(val)

    def _finish_err(exc):
        if not fut.done():
            fut.set_exception(exc)

    def _worker():
        try:
            res = fn(*args)
            try:
                loop.call_soon_threadsafe(_finish_ok, res)
            except RuntimeError:
                pass
        except Exception as exc:
            try:
                loop.call_soon_threadsafe(_finish_err, exc)
            except RuntimeError:
                pass

    threading.Thread(target=_worker, daemon=True).start()
    if timeout is None:
        return await fut
    try:
        return await asyncio.wait_for(fut, timeout=timeout)
    except asyncio.TimeoutError:
        return default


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


_OPEN_UI_NON_APP_WORDS = frozenset({
    "it", "this", "that", "one", "first", "second", "third", "home", "back", "forward",
    "chats", "chat", "calls", "call", "status", "updates", "communities", "channels",
    "cart", "bag", "checkout", "orders", "menu", "tab", "new tab", "window", "video",
    "stream", "movie", "song", "track", "playlist", "album", "file", "folder", "pdf",
    "image", "photo", "link", "url", "page", "slide", "presentation", "document",
    "fullscreen", "full screen", "miniplayer", "options", "details", "comments",
    "library", "search", "profile", "account", "settings", "gmail settings", "downloads",
})
_OPEN_UI_NON_APP_SUFFIXES = (
    " chat", " tab", " video", " stream", " movie", " song", " file", " folder",
    " pdf", " presentation", " slide", " document", " link", " page", " menu", " options",
)


def _first_requested_open_app(user_text: str) -> tuple[str, str] | None:
    """Return (canonical_key, display_name) if the turn begins by requesting to open/launch an external app or website."""
    raw = " ".join(str(user_text or "").split())
    if not raw:
        return None
    clauses = _extract_action_queue(raw)
    if not clauses:
        return None
    c0 = clauses[0].strip()
    c0_low = c0.lower()
    has_chained_action = len(clauses) >= 2
    sub_chain = re.split(
        r"\s+(?:and\s+then|then|and)\s+(?=(?:open|go\s+to|search|find|play|type|write|send|message|close|calculate|compute|switch|buy|order|book|watch|scroll|click|select|check)\b)",
        c0_low,
        maxsplit=1,
    )
    if len(sub_chain) >= 2:
        c0_low = sub_chain[0].strip()
        has_chained_action = True
    m = re.match(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:open|launch|start|switch\s+to|go\s+to)\s+(?:the\s+)?(.+)$", c0_low)
    if not m:
        return None
    cand_raw = m.group(1).strip(" .,:;!?\"'")
    if not cand_raw or not has_chained_action:
        return None
    cand = re.sub(r"\s+(?:from\s+(?:the\s+)?taskbar|from\s+(?:my\s+)?windows|from\s+desktop|desktop\s+app|desktop|web|website|app)\b.*$", "", cand_raw).strip()
    cand = re.sub(r"\s+(?:in|on)\s+(?:google\s+)?(?:chrome|edge|coc\s*c[oố]c|firefox|brave|browser)\b.*$", "", cand).strip()
    if not cand or cand in _OPEN_UI_NON_APP_WORDS or cand.endswith(_OPEN_UI_NON_APP_SUFFIXES):
        return None
    canon = _canonical_app_key(cand)
    is_known = bool(
        canon in _APP_PROC_ALIASES
        or "." in cand
        or _resolve_url(cand) is not None
        or _resolve_url(canon) is not None
    )
    if not is_known:
        return None
    return canon or cand, cand


def _active_window_matches_app(active_title: str, active_scope: str, canon_app: str, raw_app: str = "") -> bool:
    """Return True if the currently focused window or scope already belongs to the requested app/site."""
    if not canon_app:
        return True
    sc_low = _fold_ascii(" ".join(str(active_scope or "").strip().lower().split()))
    if sc_low:
        sc_canon = _canonical_app_key(sc_low)
        if sc_canon == canon_app or canon_app in sc_low:
            return True
    t_fold = _fold_ascii(" ".join(str(active_title or "").strip().lower().split()))
    if not t_fold:
        return False

    if _canonical_app_key(t_fold) == canon_app or _window_browser_key(t_fold) == canon_app:
        return True
    if re.search(rf"(?<![a-z0-9]){re.escape(canon_app)}(?![a-z0-9])", t_fold):
        return True
    r_fold = _fold_ascii(" ".join(str(raw_app or "").strip().lower().split()))
    if r_fold and len(r_fold) >= 3 and re.search(rf"(?<![a-z0-9]){re.escape(r_fold)}(?![a-z0-9])", t_fold):
        return True
    expected_exes = _APP_PROC_ALIASES.get(canon_app, ())
    if expected_exes:
        _, exe_name = _window_class_and_exe(_active_window_hwnd())
        if exe_name and exe_name in expected_exes:
            return True
    return False

def _is_pure_open_app_command(user_text: str) -> tuple[str, str] | None:
    """Return (canonical_key, display_name) ONLY when user_text is a standalone 'open/launch <app/site>' with no follow-up actions."""
    raw = " ".join(str(user_text or "").split())
    if not raw:
        return None
    clauses = _extract_action_queue(raw)
    if len(clauses) != 1:
        return None
    c0_low = clauses[0].strip().lower()
    if re.search(r"\b(?:and|then)\s+(?:open|go\s+to|search|find|play|type|write|send|message|close|calculate|compute|switch|buy|order|book|watch|scroll|click|select|check)\b", c0_low):
        return None
    m = re.match(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:open|launch|start|switch\s+to|go\s+to)\s+(?:the\s+)?(.+)$", c0_low)
    if not m:
        return None
    cand_raw = m.group(1).strip(" .,:;!?\"'")
    if not cand_raw:
        return None
    cand = re.sub(r"\s+(?:from\s+(?:the\s+)?taskbar|from\s+(?:my\s+)?windows|from\s+desktop|desktop\s+app|desktop|web|website|app)\b.*$", "", cand_raw).strip()
    cand = re.sub(r"\s+(?:in|on)\s+(?:google\s+)?(?:chrome|edge|coc\s*c[oố]c|firefox|brave|browser)\b.*$", "", cand).strip()
    if not cand or cand in _OPEN_UI_NON_APP_WORDS or cand.endswith(_OPEN_UI_NON_APP_SUFFIXES):
        return None
    canon = _canonical_app_key(cand)
    is_known = bool(
        canon in _APP_PROC_ALIASES
        or "." in cand
        or _resolve_url(cand) is not None
        or _resolve_url(canon) is not None
    )
    if not is_known:
        return None
    return canon or cand, cand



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
    mutating_steps = [st for st in app_steps if st not in ("open_app", "focus_window", "see_screen", "list_ui_elements", "list_open_windows", "list_installed_apps")]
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
            if mode == "web":
                w_items = _uia_find_all_cached(ctrl, ("ButtonControl", "EditControl", "HyperlinkControl"), budget=0.08, max_scan=36) or []
                if w_items:
                    sh_w = pyautogui.size()[1]
                    if any(int(x[3]) >= int(sh_w * 0.27) for x in w_items) and len(w_items) >= 4:
                        return True
                return False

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


def _is_active_target_closed_or_left(
    active_app: str,
    expected_hwnd: int = 0,
    is_browser: bool = False,
) -> str | None:
    """Return a clear stop reason if the active target window/tab was closed or switched away to an unrelated app."""
    if not active_app:
        return None
    try:
        cur_hwnd = int(_active_window_hwnd() or 0)
        cur_title = _active_window_title() or ""
        cur_low = _fold_ascii(" ".join(cur_title.strip().lower().split()))
    except Exception:
        return None
    if not cur_low:
        return None
    if (
        cur_low in (
            "open", "save", "save as", "print", "confirm", "font", "properties",
            "jarvis", "desktop jarvis", "jarvis-beta", "jarvis-beta menu",
            "jarvis-beta pill", "jarvis-beta input", "jarvis-beta file chooser", "jarviscaption",
        )
        or cur_low.endswith((" open", " select file", " save as"))
    ):
        return None
    new_tab_prefixes = ("new tab", "about:blank", "untitled", "start page")
    if expected_hwnd and cur_hwnd == expected_hwnd:
        if is_browser and cur_low.startswith(new_tab_prefixes):
            return (
                f"The active tab for '{active_app}' was closed manually (browser is now on New Tab). "
                "Stop here and ask the user — do NOT reopen it automatically."
            )
        return None
    if _active_window_matches_app(cur_title, "", active_app, active_app):
        if is_browser and cur_low.startswith(new_tab_prefixes):
            return (
                f"The active tab for '{active_app}' was closed manually (browser is now on New Tab). "
                "Stop here and ask the user — do NOT reopen it automatically."
            )
        return None
    try:
        if expected_hwnd and cur_hwnd:
            _, exp_exe = _window_class_and_exe(expected_hwnd)
            _, cur_exe = _window_class_and_exe(cur_hwnd)
            if exp_exe and cur_exe and exp_exe == cur_exe:
                if is_browser and cur_low.startswith(new_tab_prefixes):
                    return (
                        f"The active tab for '{active_app}' was closed manually (browser is now on New Tab). "
                        "Stop here and ask the user — do NOT reopen it automatically."
                    )
                return None
    except Exception:
        pass
    cur_is_browser = bool(_window_browser_key(cur_title))
    if is_browser:
        if cur_is_browser:
            if cur_low.startswith(new_tab_prefixes):
                return (
                    f"The active tab for '{active_app}' was closed manually (browser is now on New Tab). "
                    "Stop here and ask the user — do NOT reopen it automatically."
                )
            return None
        try:
            wins = pyautogui.getAllWindows()
            vis_hwnds = {
                int(getattr(w, "_hWnd", 0) or 0)
                for w in wins
                if getattr(w, "visible", True) and (getattr(w, "title", "") or "").strip()
            }
            if (expected_hwnd and expected_hwnd not in vis_hwnds) or not _all_browser_windows():
                return (
                    f"The browser window for '{active_app}' was closed (active window is now '{cur_title}'). "
                    "Stop here cleanly — do NOT click '{cur_title}' and do NOT reopen '{active_app}' unless the user asks."
                )
            return (
                f"'{active_app}' is no longer focused (active window is now '{cur_title}'). "
                f"Do NOT click or type into '{cur_title}'; stop and check whether the user closed or switched away from '{active_app}'."
            )
        except Exception:
            return None
    try:
        wins = pyautogui.getAllWindows()
        vis_hwnds = {
            int(getattr(w, "_hWnd", 0) or 0)
            for w in wins
            if getattr(w, "visible", True) and (getattr(w, "title", "") or "").strip()
        }
        if expected_hwnd and expected_hwnd not in vis_hwnds and not _matching_windows(active_app):
            return (
                f"'{active_app}' was closed and is no longer open (active window is now '{cur_title}'). "
                "Stop here cleanly — do NOT click '{cur_title}' and do NOT reopen '{active_app}' unless the user asks."
            )
        return (
            f"'{active_app}' is no longer focused (active window is now '{cur_title}'). "
            f"Do NOT click or type into '{cur_title}'; stop and check whether the user closed or switched away from '{active_app}'."
        )
    except Exception:
        return None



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

                        is_shell_fg = r_fold in ("", "program manager", "task switching") or r_fold in _OVERLAY_WINDOW_TITLES or (r_fold == "window dialog" and exp_low not in ("window", "dialog")) or (
                            bool(exe_cur) and exe_cur in shell_exes and exp_low not in ("search", "start")
                        )
                        if not is_shell_fg:
                            win_bkey = _window_browser_key(r_name)
                            is_cef = bool(win_bkey) or ("chrome_widgetwin" in cls_low) or ("mozillawindowclass" in cls_low)
                            has_wv2 = (not is_cef) and bool(cur_hwnd) and (_webview2_child_hwnd(cur_hwnd)[0] != 0)
                            has_web_dom = is_cef or has_wv2
                            is_loading_shell = is_cef and (
                                any(nt in r_fold for nt in ("new tab -", "about:blank", "untitled -"))
                                or r_fold in ("untitled", "new tab", "about:blank", "google chrome", "microsoft edge", "brave", "mozilla firefox")
                            )
                            skip_doc_blank = is_loading_shell and (bool(exp_url_low) or is_whatsapp or not win_bkey)
                            doc = _browser_document_root(root) if (has_web_dom and not skip_doc_blank) else None

                            if exp_url_low or (is_whatsapp and (bool(win_bkey) or doc is not None)):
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
                                            items = _uia_find_all_cached(doc, tuple(INTERACTIVE_TYPES), budget=0.25, max_scan=36)
                                            if items is not None:
                                                sh_r = pyautogui.size()[1]
                                                body_ready = any(int(x[3]) >= int(sh_r * 0.27) for x in items)
                                                if (body_ready and len(items) >= 4) or (len(items) >= 1 and (time.monotonic() - shift_seen_at) >= 0.65):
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
                            elif not is_cef and (not is_whatsapp or not has_wv2):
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
    return _verify_after_action(
        payload,
        delay=0.0,
        before_thumb=before_thumb,
        som=bool(ready),
        include_snapshot=bool(ready),
    )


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

