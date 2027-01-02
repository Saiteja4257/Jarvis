"""Jarvis video/fullscreen/audio controls, WV2 focus, Spotify playback helpers, and XY click."""


from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import ctypes
    import numpy as np
    import pyautogui
    import re
    import time
    import uiautomation as auto
    from core.jarvis_apps import _fold_ascii, _format_ui_items, _type_unicode_text, _window_browser_key, _window_class_and_exe
    from core.jarvis_vision import (
        _DOC_ROOT_TLS,
        _SEARCH_INPUT_HINTS,
        _abort_wait,
        _active_window_hwnd,
        _active_window_title,
        _annotate_canvas_seat_grid_b64,
        _browser_document_root,
        _detect_blocking_overlay_buttons,
        _detect_canvas_seat_map_ready,
        _extract_canvas_seat_rows,
        _find_any_ui_elements,
        _find_ui_elements_by_name,
        _is_browser_address_bar_name,
        _is_search_box_target_name,
        _screen_thumb,
        _thumb_changed,
        _uia_find_all_cached,
        _uia_root,
        _verify_after_action,
        capture_screen_jpeg_b64,
    )
    _LAST_CLICKED_UI_TARGET: str
    _LAST_MEDIA_TOGGLE_INTENT: str
    _LAST_MEDIA_TOGGLE_TS: float
    _LAST_PAUSE_ACTION_TS: float
    _LAST_PLAY_ACTION_TS: float
    _LAST_SEARCH_CLICK_TS: float
    _LAST_SEARCH_TYPED: str
    _LAST_SEARCH_TYPED_TS: float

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
    play_exact = ("play", "play video", "play reel", "resume", "resume video", "resume playback", "play movie", "unpause", "play keyboard shortcut k")
    prefer_bottom = _is_spotify_window(_active_window_title()) if scope == "active" else False

    def _pick_pp(items: list[dict], exacts: tuple[str, ...], sw_v: int, sh_v: int) -> dict | None:
        if not items:
            return None
        return min(
            items,
            key=lambda c: (
                0 if (8 <= c["cx"] <= sw_v - 8 and 24 <= c["cy"] <= sh_v - 8) else 1,
                0 if (prefer_bottom and c["cy"] >= int(sh_v * 0.78)) else 1,
                0 if c["name"].strip().lower() in exacts else 1,
                c["cy"],
                c["cx"],
            ),
        )

    def _scan(include_hover: bool = False) -> tuple[dict | None, dict | None]:
        pause_cands: list[dict] = []
        play_cands: list[dict] = []
        sw_p, sh_p = pyautogui.size()
        try:
            with auto.UIAutomationInitializerInThread():
                root = _uia_root(scope)
                if root and root.Exists(0, 0):
                    doc = _browser_document_root(root) if scope == "active" else None
                    sr = doc if doc is not None else root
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
                                return _pick_pp(fp_pause, pause_exact, sw_p, sh_p), _pick_pp(fp_play, play_exact, sw_p, sh_p)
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
                    p_best = _pick_pp(pause_cands, pause_exact, sw_p, sh_p)
                    r_best = _pick_pp(play_cands, play_exact, sw_p, sh_p)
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
        pause_filtered = [c for c in pause_hits if c["type"] in ("Button", "MenuItem", "ToggleButton") and c["name"].strip().lower() != "play/pause"]
        pause_hit = _pick_pp(pause_filtered, pause_exact, sw_p, sh_p)
        play_hits = [
            c for c in _find_any_ui_elements(
                ("play", "play video", "play reel", "resume", "resume video", "resume playback", "unpause"),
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
        play_hit = _pick_pp(play_hits, play_exact, sw_p, sh_p)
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
                or "default list view" in low
                or low.startswith(("recents", "sort ", "filter "))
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


_FILTER_ROW_LANDMARKS = (
    "sort",
    "filter",
    "price",
    "format",
    "time",
    "category",
    "rating",
    "language",
    "cuisine",
    "offers",
    "availability",
    "nearby",
    "2d",
    "3d",
)
_FILTER_TRIGGER_EXCLUDES = ("close", "clear", "cancel", "reset", "dismiss", "remove", "×", "✕", "✖")


def _find_inpage_filter_search_target(scope: str = "active") -> tuple[str, int, int, str] | None:
    """Locate an in-page filter Edit box or filter-bar magnifying-glass icon below the global site header."""
    sw, sh = pyautogui.size()
    if sw <= 0 or sh <= 0:
        return None
    try:
        with auto.UIAutomationInitializerInThread():
            root = _uia_root(scope)
            if not root or not root.Exists(0, 0):
                return None
            doc = _browser_document_root(root)
            if doc is None:
                return None
            raw_el = getattr(doc, "Element", None)
            if raw_el is None:
                return None
            import uiautomation.uiautomation as _u

            uia = _u._AutomationClient.instance().IUIAutomation
            cr = uia.CreateCacheRequest()
            cr.AddProperty(_u.PropertyId.NameProperty)
            cr.AddProperty(_u.PropertyId.ControlTypeProperty)
            cr.AddProperty(_u.PropertyId.BoundingRectangleProperty)
            cr.AddProperty(_u.PropertyId.IsOffscreenProperty)
            wanted = (
                _u.ControlType.EditControl,
                _u.ControlType.ComboBoxControl,
                _u.ControlType.ButtonControl,
                _u.ControlType.HyperlinkControl,
                _u.ControlType.ImageControl,
                _u.ControlType.GroupControl,
                _u.ControlType.CustomControl,
                _u.ControlType.TextControl,
            )
            cond = uia.CreateOrConditionFromArray([
                uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, ct) for ct in wanted
            ])
            arr = raw_el.FindAllBuildCache(4, cond, cr)
            if not arr or int(arr.Length or 0) <= 0:
                return None
            min_y = int(sh * 0.19)
            max_y = int(sh * 0.72)
            filter_ys: list[int] = []
            max_filter_x = 0
            open_edits: list[tuple[int, int, str]] = []
            explicit_triggers: list[tuple[int, int, int, str]] = []
            glyph_triggers: list[tuple[int, int, int, int, str]] = []
            for i in range(min(int(arr.Length or 0), 500)):
                try:
                    el = arr.GetElement(i)
                    if el.CachedIsOffscreen:
                        continue
                    rc = el.CachedBoundingRectangle
                    if not rc:
                        continue
                    w = int(rc.right - rc.left)
                    h = int(rc.bottom - rc.top)
                    if w < 14 or h < 14:
                        continue
                    cx = int((rc.left + rc.right) // 2)
                    cy = int((rc.top + rc.bottom) // 2)
                    if not (min_y <= cy <= max_y):
                        continue
                    ct = int(el.CachedControlType)
                    nm = " ".join((el.CachedName or "").split())
                    low = nm.lower()
                    if _is_browser_address_bar_name(low):
                        continue
                    if ct in (_u.ControlType.EditControl, _u.ControlType.ComboBoxControl):
                        if any(k in low for k in ("search", "filter", "cinema", "theatre", "theater", "venue", "restaurant", "store", "dish", "item")) or (not low and w >= 120):
                            open_edits.append((cx, cy, nm or "Search"))
                        continue
                    if any(k in low for k in _FILTER_ROW_LANDMARKS):
                        filter_ys.append(cy)
                        if cx > max_filter_x:
                            max_filter_x = cx
                    if ct == _u.ControlType.TextControl:
                        continue
                    if any(ex == low or (len(ex) >= 3 and ex in low) for ex in _FILTER_TRIGGER_EXCLUDES):
                        continue
                    if w > 96 or h > 72:
                        continue
                    is_btn_or_link = ct in (_u.ControlType.ButtonControl, _u.ControlType.HyperlinkControl)
                    if "search" in low or "filter" in low:
                        explicit_triggers.append((0 if is_btn_or_link else 1, -cx, cy, nm))
                    elif (not low or len(low) <= 3 or "icon" in low) and cx >= int(sw * 0.45):
                        glyph_triggers.append((0 if is_btn_or_link else 1, cx, cy, w, nm))
                except Exception:
                    continue
            if open_edits:
                open_edits.sort(key=lambda item: (item[1], -item[0]))
                ex, ey, enm = open_edits[0]
                return ("edit", ex, ey, enm)
            if explicit_triggers:
                explicit_triggers.sort(key=lambda item: (item[0], item[1], item[2]))
                _, neg_cx, cy, nm = explicit_triggers[0]
                return ("trigger", -neg_cx, cy, nm)
            if filter_ys and glyph_triggers:
                aligned = [
                    (rk, cx, cy, nm)
                    for rk, cx, cy, _w, nm in glyph_triggers
                    if any(abs(cy - fy) <= 34 for fy in filter_ys) and cx >= max(int(sw * 0.45), max_filter_x - 20)
                ]
                if aligned:
                    aligned.sort(key=lambda item: (item[0], -item[1], item[2]))
                    _, cx, cy, nm = aligned[0]
                    return ("trigger", cx, cy, nm or "Search")
    except Exception:
        pass
    return None


def _focus_inpage_filter_search(scope: str = "active", *, record_focus: bool = False) -> tuple[int, int, str] | None:
    """Click an in-page filter icon/box below the global site header and focus its Edit input."""
    global _LAST_CLICKED_UI_TARGET, _LAST_SEARCH_CLICK_TS, _LAST_SEARCH_TYPED, _LAST_SEARCH_TYPED_TS
    if scope != "active":
        return None
    tgt = _find_inpage_filter_search_target(scope=scope)
    if tgt is None:
        return None
    kind, tx, ty, tname = tgt
    sw, sh = pyautogui.size()
    if kind != "edit":
        pyautogui.moveTo(tx, ty, duration=0.02)
        pyautogui.click(tx, ty, button="left")
        if _abort_wait(0.16):
            return None
    edit_pt: tuple[int, int, str] | None = (tx, ty, tname) if kind == "edit" else None
    if edit_pt is None:
        try:
            with auto.UIAutomationInitializerInThread():
                root = _uia_root(scope)
                doc = _browser_document_root(root) if (root and root.Exists(0, 0)) else None
                if doc is not None:
                    edits = _uia_find_all_cached(doc, ("EditControl", "ComboBoxControl"), include_unnamed=True, budget=0.14) or []
                    cands: list[tuple[tuple[int, int], tuple[int, int, str]]] = []
                    for en, _et, ex, ey in edits:
                        low = (en or "").lower()
                        if _is_browser_address_bar_name(low):
                            continue
                        if int(sh * 0.14) <= ey <= int(sh * 0.74):
                            dist = abs(ey - ty) * 2 + abs(ex - tx)
                            rk = (0 if any(k in low for k in ("search", "cinema", "theatre", "theater", "venue", "filter")) else 1, dist)
                            cands.append((rk, (ex, ey, en or "Search")))
                    if cands:
                        cands.sort(key=lambda item: item[0])
                        edit_pt = cands[0][1]
        except Exception:
            edit_pt = None
    if edit_pt is None:
        return None
    ex, ey, ename = edit_pt
    pyautogui.moveTo(ex, ey, duration=0.02)
    pyautogui.click(ex, ey, button="left")
    _ensure_input_control_focused(ename, ex, ey, scope=scope, retry_click=False, settle_timeout=0.12)
    _clear_focused_input_if_needed(ename)
    if record_focus:
        _record_wv2_focus("search")
        _LAST_CLICKED_UI_TARGET = "search"
        _LAST_SEARCH_CLICK_TS = time.monotonic()
        _LAST_SEARCH_TYPED = ""
        _LAST_SEARCH_TYPED_TS = 0.0
    return ex, ey, ename


def _try_inpage_filter_search(query_str: str, scope: str = "active") -> bool:
    """Click an in-page filter search box/icon below the global header and type query_str to filter the list."""
    q = " ".join(str(query_str or "").strip().split())
    if not q or scope != "active":
        return False
    edit_pt = _focus_inpage_filter_search(scope=scope, record_focus=False)
    if edit_pt is None:
        return False
    _type_unicode_text(q, animate=False, interval=0.0)
    if _abort_wait(0.28):
        return False
    return True


_FOCUSED_INPUT_TYPES = ("EditControl", "ComboBoxControl", "RichEditBoxControl")
_WV2_LAST_FOCUS: tuple[int, str, float] | None = None


def _is_wv2_focus_bridge(ctrl) -> bool:
    """Return True for WinUI3's WebView2 XAML focus bridge PaneControl."""
    return bool(
        ctrl
        and getattr(ctrl, "ControlTypeName", "") == "PaneControl"
        and (getattr(ctrl, "ClassName", "") or "") == "Microsoft.UI.Content.DesktopChildSiteBridge"
    )


def _is_doc_focus_bridge(ctrl) -> bool:
    """Return True when Chromium/Electron/PWA leaves UIA focus on DocumentControl/GroupControl."""
    if not ctrl:
        return False

    ct = getattr(ctrl, "ControlTypeName", "")
    if ct not in ("DocumentControl", "GroupControl"):
        return False

    return getattr(ctrl, "HasKeyboardFocus", None) is not False


def _doc_combo_or_edit_encloses(cx: int, cy: int, low_target: str = "", scope: str = "active") -> bool:
    """Return True when a visible non-address Edit/ComboBox inside the active doc encloses (cx, cy)."""
    try:
        root = _uia_root(scope)
        if not root or not root.Exists(0, 0):
            return False

        doc = _browser_document_root(root)
        if doc is None:
            return False

        raw_el = getattr(doc, "Element", None)
        if raw_el is None:
            return False

        import uiautomation.uiautomation as _u

        uia = _u._AutomationClient.instance().IUIAutomation
        cond = uia.CreateOrCondition(
            uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.EditControl),
            uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.ComboBoxControl),
        )
        cr = uia.CreateCacheRequest()
        cr.AddProperty(_u.PropertyId.NameProperty)
        cr.AddProperty(_u.PropertyId.BoundingRectangleProperty)
        cr.AddProperty(_u.PropertyId.IsOffscreenProperty)
        arr = raw_el.FindAllBuildCache(4, cond, cr)
        for i in range(arr.Length if arr else 0):
            el = arr.GetElement(i)
            if el.CachedIsOffscreen:
                continue
            rc = el.CachedBoundingRectangle
            if not rc or (rc.right - rc.left) <= 4 or (rc.bottom - rc.top) <= 4:
                continue
            nm = " ".join((el.CachedName or "").strip().lower().split())
            if _is_browser_address_bar_name(nm):
                continue
            if rc.left - 10 <= cx <= rc.right + 10 and rc.top - 10 <= cy <= rc.bottom + 10:
                return True
            if low_target and nm and (low_target in nm or nm in low_target):
                return True
    except Exception:
        pass
    return False



def _wv2_input_role(name: str = "") -> str:
    low = " ".join(str(name or "").strip().lower().split())
    if not low:
        return "edit"
    if low == "search" or any(h in low for h in _SEARCH_INPUT_HINTS) or _is_search_box_target_name(low):
        return "search"
    if any(w in low for w in _COMPOSE_INPUT_EXCLUDE_WORDS) or low in ("message", "reply"):
        return "compose"
    return "edit"


def _record_wv2_focus(role_or_name: str, hwnd: int | None = None) -> None:
    global _WV2_LAST_FOCUS
    h = int(hwnd if hwnd is not None else (_active_window_hwnd() or 0))
    if h:
        _WV2_LAST_FOCUS = (h, _wv2_input_role(role_or_name), time.monotonic())


def _clear_wv2_focus() -> None:
    global _WV2_LAST_FOCUS
    _WV2_LAST_FOCUS = None


def _wv2_doc_edit_needs_clear(low_target: str = "", cx: int | None = None, cy: int | None = None) -> tuple[bool, bool | None]:
    """Check whether WebView2 DocumentControl holds a matching EditControl and whether its value needs clearing."""
    try:
        root = _uia_root("active")
        if not root or not root.Exists(0, 0):
            return False, None
        doc = _browser_document_root(root)
        if doc is None:
            return False, None
        raw_el = getattr(doc, "Element", None)
        if raw_el is None:
            return False, None
        import uiautomation.uiautomation as _u

        uia = _u._AutomationClient.instance().IUIAutomation
        cond = uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.EditControl)
        cr = uia.CreateCacheRequest()
        cr.AddProperty(_u.PropertyId.NameProperty)
        cr.AddProperty(_u.PropertyId.BoundingRectangleProperty)
        cr.AddProperty(_u.PropertyId.IsOffscreenProperty)
        arr = raw_el.FindAllBuildCache(4, cond, cr)
        best_el = None
        best_rk = (99, 10**9)
        req_role = _wv2_input_role(low_target)
        for i in range(arr.Length if arr else 0):
            el = arr.GetElement(i)
            if el.CachedIsOffscreen:
                continue
            rc = el.CachedBoundingRectangle
            if not rc or (rc.right - rc.left) <= 4 or (rc.bottom - rc.top) <= 4:
                continue
            cname = " ".join((el.CachedName or "").strip().lower().split())
            if cx is not None and cy is not None:
                encloses = 0 if (rc.left - 8 <= cx <= rc.right + 8 and rc.top - 8 <= cy <= rc.bottom + 8) else 1
                dist = abs((rc.left + rc.right) // 2 - cx) + abs((rc.top + rc.bottom) // 2 - cy)
                rk = (encloses, dist)
            elif low_target and req_role == "search":
                is_s = cname == "" or any(h in cname for h in _SEARCH_INPUT_HINTS) or _is_search_box_target_name(cname)
                rk = (0 if is_s else 2, int(rc.top))
            elif low_target and req_role == "compose":
                is_c = any(w in cname for w in _COMPOSE_INPUT_EXCLUDE_WORDS)
                rk = (0 if is_c else 2, -int(rc.bottom))
            else:
                rk = (0 if (not low_target or low_target in cname) else 1, int(rc.top))
            if rk < best_rk:
                best_rk = rk
                best_el = el
        if best_el is None or best_rk[0] >= 2:
            return False, None
        ctrl = auto.Control.CreateControlFromElement(best_el)
        try:
            vp = ctrl.GetValuePattern()
            if vp is not None and isinstance(vp.Value, str):
                return True, bool(vp.Value.strip())
        except Exception:
            pass
        return True, None
    except Exception:
        return False, None


def _focused_input_info(low_target: str = "") -> tuple[bool, bool | None, str]:
    """Return (is_focused_input, needs_clear, foc_type) verifying real UIA keyboard focus."""
    try:
        foc = auto.GetFocusedControl()
        foc_type = getattr(foc, "ControlTypeName", "") if foc else ""
        if _is_wv2_focus_bridge(foc):
            fg_h = int(_active_window_hwnd() or 0)
            wv2 = _WV2_LAST_FOCUS
            if wv2 and fg_h and wv2[0] == fg_h and (time.monotonic() - wv2[2]) < 120.0:
                req_role = _wv2_input_role(low_target) if low_target else wv2[1]
                if not low_target or wv2[1] == req_role or (wv2[1] == "edit"):
                    found_ed, needs_clr = _wv2_doc_edit_needs_clear(low_target)
                    if found_ed:
                        return True, needs_clr, "EditControl"
            return False, None, foc_type
        if _is_doc_focus_bridge(foc):
            fg_h = int(_active_window_hwnd() or 0)
            wv2 = _WV2_LAST_FOCUS
            if wv2 and fg_h and wv2[0] == fg_h and (time.monotonic() - wv2[2]) < 20.0:
                req_role = _wv2_input_role(low_target) if low_target else wv2[1]
                if not low_target or wv2[1] == req_role or (wv2[1] == "edit" and req_role in ("search", "edit")) or (wv2[1] == "search" and req_role == "search"):
                    if req_role == "search":
                        if _find_search_edit(scope="active"):
                            return True, None, "ComboBoxControl"
                    else:
                        return True, None, "ComboBoxControl"
            return False, None, foc_type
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
        # Ignore unnamed outer container Edit controls when strictly targeting a Password box without recent focus, while accepting genuine OTP/form Edit boxes clicked via tag or search/compose boxes.
        if foc_type == "EditControl" and not foc_name and low_target and not (is_search_tgt or is_compose_tgt):
            allow_anon_edit = bool(
                low_target in ("edit", "(edit)", "(edit icon)")
                or low_target.startswith("(edit")
                or "otp" in low_target
                or getattr(foc, "IsPassword", False) is True
                or (
                    _WV2_LAST_FOCUS
                    and int(_active_window_hwnd() or 0) == _WV2_LAST_FOCUS[0]
                    and (time.monotonic() - _WV2_LAST_FOCUS[2]) < 20.0
                )
            )
            if not allow_anon_edit:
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
    """Rank Spotify (name, cx, cy) Play buttons by normalized exact/core match, track-vs-playlist cleanliness, and position."""
    q_low = " ".join(str(query or "").lower().split())
    wants_playlist = any(w in q_low for w in ("playlist", "jukebox", "mashup", "all songs", "nonstop"))
    ranked: list[tuple[tuple[int, int, int, int, int, int, str], str]] = []
    for nm, cx, cy in raw_hits:
        nm_clean = str(nm or "").strip()
        low_nm = nm_clean.lower()
        tier, tok_miss, full_len = _spotify_match_tier(query, nm_clean)
        is_compilation = (
            0
            if wants_playlist
            else (
                1
                if ("|" in nm_clean or any(k in low_nm for k in ("all songs", "playlist", "jukebox", "mashup", "nonstop", "lofi", "slowed")))
                else 0
            )
        )
        key = (tier, tok_miss, is_compilation, int(cy) // 48, int(cx) // 140, full_len, low_nm)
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
            core_q = re.split(r"\s*[\(\[]|\s+-\s+|\s+·\s+", title_q, maxsplit=1)[0].strip()
            target_norm = _spotify_norm_title(core_q or title_q)
            np_norm = _spotify_norm_title(now_playing_text)
            if len(target_norm) >= 3 and target_norm not in np_norm:
                q_words = [
                    _spotify_norm_title(w)
                    for w in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", core_q or title_q)
                    if len(w) >= 3 and w not in ("song", "track", "single", "from", "feat", "with", "the", "and")
                ]
                q_words = [w for w in q_words if len(w) >= 3]
                if not q_words or not any(w in np_norm for w in q_words[:2]):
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


_GENERIC_PLAY_REFERENTS = frozenset({
    "it", "this", "that", "one", "first", "second", "third", "last",
    "resume", "next", "previous", "back", "music", "song", "track", "audio",
    "current", "existing", "same", "paused", "playing",
})


def _extract_requested_song_query(user_text: str) -> str:
    """Extract requested song/track title from a 'play <track>' command, or '' if generic resume/pause/nav."""
    low = " ".join(str(user_text or "").strip().lower().split())
    if not low:
        return ""
    m = re.search(
        r"\bplay\s+(?!it\b|this\b|that\b|the\s+(?:song|track|video|stream|first\s+result|music)\b|song\b|music\b|again\b)(.+?)(?:\s+(?:and\s+then|then|instead|please|now)\b|[.!?]|$)",
        low,
    )
    if not m:
        return ""
    cand = re.sub(r"\s+(?:again|now|please)\b$", "", m.group(1).strip(" ,.!?\"'")).strip()
    cand = re.sub(r"\s+(?:song|track|music|audio)\b$", "", cand).strip()
    cand = re.sub(r"^(?:the|a)\s+", "", cand).strip()
    toks = re.findall(r"[a-z0-9\u0c00-\u0c7f]+", cand)
    if not cand or cand in _GENERIC_PLAY_REFERENTS or (toks and all(tk in _GENERIC_PLAY_REFERENTS for tk in toks)):
        return ""
    return cand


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
    fresh_after_search = bool(_LAST_SEARCH_TYPED_TS and (now_sp - _LAST_SEARCH_TYPED_TS) < 3.0)
    cached = None if fresh_after_search else _SPOTIFY_PLAY_CACHE.get(t_key)
    if cached is not None:
        c_ts, c_win, c_item = cached
        same_win = str(c_win or "").strip().lower() == win_norm
        both_spotify = _is_spotify_window(c_win) and _is_spotify_window(win_title, scope=scope)
        if (now_sp - c_ts) <= _SPOTIFY_PLAY_CACHE_TTL and (same_win or both_spotify):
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
                if prev is None or (1 if is_bare_card else 0, cy_i, cx_i) < (1 if prev[2] else 0, prev[1], prev[0]):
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
        is_ok, needs_clear, _ = _focused_input_info(low_target=low_target)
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
            def _poll_until_focused(wait_sec: float, trust_doc_bridge: bool = False) -> bool:
                deadline = time.monotonic() + max(0.0, wait_sec)
                while True:
                    ok, _, _ = _focused_input_info(low_target)
                    if ok:
                        return True
                    # WinUI3 WebView2 / Chromium DOM input widgets hold active keyboard focus inside the document bridge.
                    foc_cur = auto.GetFocusedControl()
                    if _is_wv2_focus_bridge(foc_cur):
                        fg_h = int(_active_window_hwnd() or 0)
                        found_ed, _ = _wv2_doc_edit_needs_clear(low_target, cx=cx, cy=cy)
                        if found_ed and fg_h:
                            _record_wv2_focus(low_target or "edit", hwnd=fg_h)
                            return True
                    if trust_doc_bridge and _is_doc_focus_bridge(foc_cur):
                        fg_h = int(_active_window_hwnd() or 0)
                        if fg_h and _doc_combo_or_edit_encloses(cx, cy, low_target=low_target, scope=scope):
                            _record_wv2_focus(low_target or "edit", hwnd=fg_h)
                            return True
                    if time.monotonic() >= deadline:
                        return False

                    time.sleep(0.03)

            # Chromium/Electron focus updates asynchronously (up to ~0.35s on Spotify).
            if _poll_until_focused(settle_timeout, trust_doc_bridge=False):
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
                    cands.append(((encloses, name_rank, area, dist), el))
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
                if _poll_until_focused(0.35, trust_doc_bridge=False):
                    return True
                if _try_set_edit_focus():
                    return True
            return _poll_until_focused(0.0, trust_doc_bridge=True)
    except Exception:
        return False

    return False



def _perform_xy_click(
    px: int,
    py: int,
    button: str = "left",
    double: bool = False,
    extra: dict | None = None,
    *,
    delay: float = 0.11,
    som: bool = False,
    include_snapshot: bool = False,
    wait_canvas: bool = False,
    post_change_settle: float = 0.0,
) -> tuple[dict, str | None]:
    """Click a validated screen pixel coordinate and return a verification screenshot."""
    global _LAST_SEARCH_CLICK_TS, _LAST_CLICKED_UI_TARGET, _LAST_SEARCH_TYPED, _LAST_SEARCH_TYPED_TS
    sw, sh = pyautogui.size()
    cx = max(4, min(sw - 5, int(px)))
    cy = max(4, min(sh - 5, int(py)))
    btn = button if button in ("left", "right", "middle") else "left"
    before_title = _active_window_title()
    before_thumb = _screen_thumb()
    if not (extra or {}).get("clicked_tag"):
        _clear_wv2_focus()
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
    res_payload, res_img = _verify_after_action(
        payload,
        delay=delay,
        before_thumb=before_thumb,
        som=som,
        before_title=before_title,
        include_snapshot=include_snapshot,
        wait_canvas=wait_canvas,
        post_change_settle=post_change_settle,
    )
    if btn == "left" and not double and not res_payload.get("modal_blocking") and not (extra or {}).get("clicked_tag") and res_payload.get("screen_changed") is False:
        _blk_xy = _detect_blocking_overlay_buttons()
        if _blk_xy:
            res_payload["modal_blocking"] = True
            res_payload["blocking_buttons"] = [b["name"] for b in _blk_xy[:4]]
    if btn == "left" and not double and not res_payload.get("modal_blocking") and _detect_canvas_seat_map_ready():
        pay_hits = [b for b in _find_ui_elements_by_name("pay", scope="active") if "pay" in str(b.get("name") or "").lower()]
        if pay_hits:
            res_payload["seat_selected"] = True
            res_payload["pay_button"] = pay_hits[0]["name"]
            res_payload["next_step"] = (
                f"Seat selected and '{pay_hits[0]['name']}' button is now visible on the seat map "
                "(Payment/Checkout page is NOT open yet — do NOT say Payment page is open!). "
                f"If the user said to pay/proceed to payment, click '{pay_hits[0]['name']}' now before reporting Payment; "
                f"otherwise stop here and report '{pay_hits[0]['name']}' cleanly."
            )
        else:
            c_rows_fail = _extract_canvas_seat_rows()
            res_payload["ok"] = False
            res_payload["seat_selected"] = False
            res_payload["seat_map_canvas_ready"] = True
            if c_rows_fail:
                res_payload["canvas_seat_rows"] = c_rows_fail
            fail_msg = (
                "Clicked at an unavailable / sold / blank spot on the seat map — NO seat was selected, "
                "NO Pay button appeared, and NO payment page is open. "
                "Choose ONLY a green Available `avail` (or `pair_x` for 2+ seats) coordinate from `canvas_seat_rows` or the red `y=` row guides before retrying click_screen — "
                "NEVER guess sold seats and NEVER claim a seat is selected or Payment page is open!"
            )
            res_payload["error"] = fail_msg
            res_payload["warning"] = fail_msg
            if res_img:
                res_img = _annotate_canvas_seat_grid_b64(res_img, row_ys_override=[r["y"] for r in c_rows_fail] if c_rows_fail else None)
    elif btn == "left" and not double and res_payload.get("modal_blocking") and not (extra or {}).get("clicked_tag") and res_payload.get("screen_changed") is False:
        blk_list = res_payload.get("blocking_buttons") or []
        res_payload["ok"] = False
        res_payload["error"] = (
            f"Foreground modal ({', '.join(repr(x) for x in blk_list[:3])}) is blocking that screen spot. "
            "Click the modal button (e.g. 'Accept' or 'Select Seats') via click_ui_element / click_tag instead."
        )
    if (
        btn == "left"
        and not double
        and res_payload.get("screen_changed") is False
        and not res_payload.get("seat_selected")
        and not res_payload.get("selection_ready")
        and not res_payload.get("warning")
    ):
        no_chg_msg = (
            "Screen did NOT visually change after click_screen — no seat, item, or payment screen opened. "
            "Do NOT claim the click selected/paid/succeeded; inspect the attached screenshot first."
        )
        if not (extra or {}).get("clicked_tag") and not (extra or {}).get("via"):
            res_payload["ok"] = False
            res_payload["error"] = no_chg_msg
        res_payload["warning"] = no_chg_msg
    if btn == "left" and not double and not (extra or {}).get("via"):
        try:
            opened_edits = _find_search_edit(scope="active")
            if opened_edits:
                res_payload["opened_search_box"] = _format_ui_items(opened_edits, limit=2)
                with auto.UIAutomationInitializerInThread():
                    is_foc, _, _ = _focused_input_info("search")
                    if (
                        not is_foc
                        and _is_wv2_focus_bridge(auto.GetFocusedControl())
                        and abs(cx - opened_edits[0]["cx"]) <= 220
                        and abs(cy - opened_edits[0]["cy"]) <= 28
                    ):
                        _record_wv2_focus("search")
                        is_foc = True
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

