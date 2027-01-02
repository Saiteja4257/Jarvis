"""Jarvis screen capture, SoM tagging, OCR worker, UIA lookup, canvas grid, and goal planner."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from PIL import Image
    from PIL import ImageGrab
    import base64
    import ctypes
    import io
    import json
    import numpy as np
    import os
    import pathlib
    import pyautogui
    import re
    import subprocess
    import threading
    import time
    import uiautomation as auto
    from core.jarvis_apps import _fold_ascii, _format_ui_items, _window_browser_key
    from core.jarvis_media import _VIDEO_SITE_HINTS, _inspect_player_play_pause, _is_spotify_window, _spotify_norm_title
    from core.jarvis_prompts import _fast_model, _planner_model, load_gemini_keys
    from core.jarvis_tools import run_tool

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


def _work_area_rect() -> tuple[int, int, int, int]:
    """Return Windows primary monitor work area (left, top, right, bottom) excluding the taskbar (<0.05ms)."""
    sw, sh = pyautogui.size()
    try:
        from ctypes import wintypes as _wt_wa

        rc = _wt_wa.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rc), 0):  # SPI_GETWORKAREA = 48
            if rc.right > rc.left and rc.bottom > rc.top:
                return int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)
    except Exception:
        pass
    return 0, 0, sw, sh


def _root_clip_rect(start_root, scope: str = "active") -> tuple[int, int, int, int]:
    """Return visible screen clip bounds for UIA elements inside start_root, keeping clicks off the taskbar when non-fullscreen."""
    sw, sh = pyautogui.size()
    cl, ct, cr, cb = 0, 0, sw, sh
    try:
        rc = start_root.BoundingRectangle
        if rc and (rc.right - rc.left) > 20 and (rc.bottom - rc.top) > 20:
            cl = max(0, int(rc.left))
            ct = max(0, int(rc.top))
            cr = min(sw, int(rc.right))
            cb = min(sh, int(rc.bottom))
    except Exception:
        pass
    if scope != "taskbar":
        wl, wt, wr, wb = _work_area_rect()
        if cb <= wb + 16:
            cl = max(cl, wl)
            ct = max(ct, wt)
            cr = min(cr, wr)
            cb = min(cb, max(ct + 4, wb - 2))
    return cl, ct, cr, cb


def _visible_box_center(rc, clip: tuple[int, int, int, int]) -> tuple[int, int] | None:
    """Return center (cx, cy) clipped to visible container bounds, preventing bottom-row clicks from hitting the taskbar."""
    cl, ct, cr, cb = clip
    vl = max(cl, int(rc.left))
    vt = max(ct, int(rc.top))
    vr = min(cr, int(rc.right))
    vb = min(cb, int(rc.bottom))
    if (vr - vl) <= 2 or (vb - vt) <= 2:
        return None
    return (vl + vr) // 2, (vt + vb) // 2


def _uia_find_all_cached(
    start_root,
    type_names: tuple[str, ...],
    allow_offscreen_in_view: bool = False,
    budget: float = 0.45,
    max_scan: int = 2400,
    include_unnamed: bool = False,
    return_offscreen_flag: bool = False,
    return_rects: bool = False,
    scope: str = "active",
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
        is_tb_root = scope == "taskbar" or (getattr(start_root, "ClassName", "") or "") == "Shell_TrayWnd"
        clip_rc = _root_clip_rect(start_root, scope="taskbar" if is_tb_root else "active")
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
            vis_pt = _visible_box_center(rc, clip_rc)
            if vis_pt is not None:
                cx, cy = vis_pt
            elif allow_offscreen_in_view and offscreen:
                cx = (rc.left + rc.right) // 2
                cy = (rc.top + rc.bottom) // 2
            else:
                continue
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


def _is_open_choice_utterance(text: str) -> bool:
    """Return True when the user explicitly indicated open choice (e.g. anytime, anywhere, your wish)."""
    low = " ".join(str(text or "").strip().lower().split())
    if not low:
        return False
    return bool(
        re.search(
            r"\b(?:any\s*time|anytime|any\s*where|anywhere|anything|any\s*one|whichever|whatever|your\s+wish|your\s+choice|you\s+decide|you\s+pick|up\s+to\s+you|take\s+(?:other|any)\s+decision|on\s+your\s+own|edo\s*okati|edi\s*okati|nee\s*ishtam|nee\s*istam|mee\s*ishtam|me\s*istam)\b",
            low,
        )
    )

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
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime]
try {
    $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
    $null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType=WindowsRuntime]
} catch {}
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
$asTaskAct = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction'
})[0]
function Await($op, $resType) {
    $t = $asTaskGeneric.MakeGenericMethod($resType).Invoke($null, @($op))
    $t.Wait(-1) | Out-Null
    return $t.Result
}
function AwaitAct($op) {
    $t = $asTaskAct.Invoke($null, @($op))
    $t.Wait(-1) | Out-Null
}
function CollectOcrLines($ocrRes) {
    $out = @()
    foreach ($ln in $ocrRes.Lines) {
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
        $out += @{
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
    return @($out)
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
        $lines = @()
        if ($path.ToLower().EndsWith('.pdf')) {
            $sf = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
            $pdf = Await ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($sf)) ([Windows.Data.Pdf.PdfDocument])
            $maxPages = [Math]::Min([int]$pdf.PageCount, 4)
            for ($pi = 0; $pi -lt $maxPages; $pi++) {
                $pg = $pdf.GetPage([uint32]$pi)
                $mem = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
                try {
                    $opts = New-Object Windows.Data.Pdf.PdfPageRenderOptions
                    $opts.DestinationWidth = [uint32]([Math]::Min(2200, [Math]::Max(1600, [int]($pg.Size.Width * 2.5))))
                    AwaitAct ($pg.RenderToStreamAsync($mem, $opts))
                    $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($mem)) ([Windows.Graphics.Imaging.BitmapDecoder])
                    $bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
                    $ocr = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
                    $lines += (CollectOcrLines $ocr)
                } finally {
                    try { $mem.Dispose() } catch {}
                    try { $pg.Dispose() } catch {}
                }
            }
        } else {
            $fs = [System.IO.File]::OpenRead($path)
            $ras = [Windows.Storage.Streams.IRandomAccessStream]([System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs))
            $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
            $ocr = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
            $lines += (CollectOcrLines $ocr)
        }
        if ($fs) { $fs.Dispose() }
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


_OVERLAY_WINDOW_TITLES = frozenset({"jarvis", "jarviscaption", "jarvis-beta menu", "jarvis-beta chat", "jarvis-beta pill", "jarvis-beta input"})


def _active_window_bbox() -> tuple[int, int, int, int] | None:
    """Return clamped (left, top, right, bottom) of the active non-overlay window."""
    try:
        sw, sh = pyautogui.size()
        win = pyautogui.getActiveWindow()
        if not win:
            return None
        title = _fold_ascii((win.title or "").strip())
        if title in _OVERLAY_WINDOW_TITLES or getattr(win, "isMinimized", False):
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


def _ocr_extract_lines(
    region_bbox: tuple[int, int, int, int] | None = None,
    img=None,
    timeout: float = 1.8,
    file_path: str | None = None,
) -> list[dict]:
    """Run local Windows.Media.Ocr over the active window, PIL image, or direct disk image/PDF path."""
    import tempfile

    use_file = bool(file_path and os.path.isfile(file_path))
    bbox = None if (img is not None or use_file) else (region_bbox or _active_window_bbox())
    now = time.monotonic()
    if img is None and not use_file and (now - _OCR_CACHE["ts"]) < 0.45 and _OCR_CACHE["bbox"] == bbox and _OCR_CACHE["lines"]:
        return list(_OCR_CACHE["lines"])

    with _OCR_LOCK:
        now2 = time.monotonic()
        if img is None and not use_file and (now2 - _OCR_CACHE["ts"]) < 0.45 and _OCR_CACHE["bbox"] == bbox and _OCR_CACHE["lines"]:
            return list(_OCR_CACHE["lines"])
        if not _OCR_READY and not _ensure_ocr_worker(ready_timeout=3.5 if use_file else 0.9):
            return []
        ox, oy = (bbox[0], bbox[1]) if (img is None and not use_file and bbox is not None) else (0, 0)
        tmp_path: pathlib.Path | None = None
        target_path = file_path if use_file else None
        try:
            if not target_path:
                shot = ImageGrab.grab(bbox=bbox) if (img is None and bbox is not None) else (ImageGrab.grab() if img is None else img)
                tmp_path = pathlib.Path(tempfile.gettempdir()) / f"jarvis_ocr_{os.getpid()}.png"
                shot.save(tmp_path, format="PNG", compress_level=1)
                target_path = str(tmp_path)
            assert _OCR_PROC is not None and _OCR_PROC.stdin is not None and _OCR_READ_Q is not None
            _OCR_PROC.stdin.write(str(target_path) + "\n")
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
            if tmp_path is not None:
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
        if img is None and not use_file:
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


def _webview2_child_hwnd(hwnd: int) -> tuple[int, bool]:
    """Fast (<0.25ms) Win32 scan returning (webview2_child_hwnd, has_modal_dialog) for WinUI/UWP WebView2 hosts."""
    if not hwnd:
        return 0, False
    try:
        from ctypes import wintypes as _wt_wv

        u32 = ctypes.windll.user32
        hits: list[tuple[int, int]] = []
        has_modal = False
        _CLS_PRIO = {"Chrome_WidgetWin_1": 0, "Chrome_WidgetWin_0": 1, "Chrome_RenderWidgetHostHWND": 3}
        EnumProc = ctypes.WINFUNCTYPE(_wt_wv.BOOL, _wt_wv.HWND, _wt_wv.LPARAM)

        def _cb(ch, _lp):
            nonlocal has_modal
            try:
                if not u32.IsWindowVisible(ch):
                    return True
                buf = ctypes.create_unicode_buffer(128)
                u32.GetClassNameW(ch, buf, 128)
                cls = buf.value
                if cls == "#32770":
                    has_modal = True
                    return False

                if cls in _CLS_PRIO or cls.startswith("Chrome_WidgetWin_"):
                    hits.append((_CLS_PRIO.get(cls, 2), int(ch)))
            except Exception:
                pass
            return True

        u32.EnumChildWindows(hwnd, EnumProc(_cb), 0)
        if has_modal:
            return 0, True
        if hits:
            hits.sort(key=lambda item: item[0])
            return hits[0][1], False
    except Exception:
        pass
    return 0, False


def _browser_document_root(root):
    """Return the active visible web DocumentControl inside a browser, PWA, or WebView2 desktop window."""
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

    wv2_hwnd = 0
    if not is_browser:
        if not hwnd:
            return None
        wv2_hwnd, has_modal = _webview2_child_hwnd(hwnd)
        if has_modal or not wv2_hwnd:
            return _cache_doc(None)

    root_area = 0
    if wv2_hwnd:
        try:
            rrc = root.BoundingRectangle
            if rrc and rrc.width() > 0 and rrc.height() > 0:
                root_area = int(rrc.width() * rrc.height())
        except Exception:
            pass

    # For WinUI/UWP WebView2 hosts (e.g. native WhatsApp), query the inner Chrome_WidgetWin child rather than WinUI root (5-11s slower).
    scan_ctrl = root
    if wv2_hwnd:
        try:
            ch_ctrl = auto.ControlFromHandle(wv2_hwnd)
            if ch_ctrl and ch_ctrl.Exists(0, 0):
                scan_ctrl = ch_ctrl
        except Exception:
            pass

    raw_el = getattr(scan_ctrl, "Element", None)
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
                    area = w * h
                    if root_area > 0 and area < int(root_area * 0.45):
                        continue
                    doc_name = (el.CachedName or "").strip().lower()
                    if doc_name and doc_name in title and area >= best_area:
                        return _cache_doc(auto.Control.CreateControlFromElement(el))
                    if area > best_area:
                        best_area = area
                        fallback_el = el
            if fallback_el is not None:
                return _cache_doc(auto.Control.CreateControlFromElement(fallback_el))
        except Exception:
            pass

    q = deque([(scan_ctrl, 0)])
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
                    area = int(rect.width() * rect.height())
                    if root_area > 0 and area < int(root_area * 0.45):
                        continue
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
    elif needle.isdigit() and len(needle) <= 3:
        is_part = bool(_rs_ui.search(rf"(?<![0-9:]){_rs_ui.escape(needle)}(?![0-9:])", low))
    else:
        is_part = bool(needle) and needle in low
    content_toks = [t for t in tokens if t not in _FUZZY_STOP_WORDS]
    tok_pool = content_toks if len(content_toks) >= 2 else (tokens if len(tokens) >= 2 and len(content_toks) >= 1 and len(tokens) == len(content_toks) else [])
    def _tok_present(tok: str) -> bool:
        if len(tok) <= 3:
            return bool(_rs_ui.search(rf"\b{_rs_ui.escape(tok)}\b", low))
        return tok in low
    token_hits = sum(1 for tok in tok_pool if _tok_present(tok)) if tok_pool else 0
    min_hits = len(tok_pool) if (tok_pool and not allow_fuzzy) else (min(3, max(2, len(tok_pool) // 2)) if tok_pool else 99)
    sim = 0.0
    _n_digit_toks = _rs_ui.findall(r"\d+", needle)
    _digits_ok = (not _n_digit_toks) or (len(needle) <= 4) or any(dg in low for dg in _n_digit_toks)
    if allow_fuzzy and _digits_ok and not (is_exact or is_part or token_hits >= min_hits) and len(needle) >= 4:
        head = low.splitlines()[0].strip()[:90]
        head_words = _rs_ui.findall(r"[a-z0-9]+", head)[:10]
        if tok_pool and head_words:
            f_tok_hits = sum(
                1 for tok in tok_pool
                if _tok_present(tok)
                or (len(tok) >= 4 and any(SequenceMatcher(None, tok, w).ratio() >= 0.78 for w in head_words if len(w) >= 3))
            )
            if f_tok_hits >= min_hits:
                sim = max(sim, min(0.95, 0.78 + 0.04 * f_tok_hits))
        if sim < 0.78 and len(set(needle) & set(head)) >= min(3, len(needle)):
            if tok_pool:
                sim = max(sim, SequenceMatcher(None, needle, head).ratio())
            else:
                words = head_words or head.split()[:10]
                sim = max(
                    [sim, SequenceMatcher(None, needle, head).ratio()]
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
        # Fallback for hover-only / CSS-faded Buttons inside viewport marked IsOffscreen in CEF/Electron/WebView2
        sr_cls = (getattr(start_root, "ClassName", "") or "").lower()
        sr_name = getattr(start_root, "Name", "") or ""
        sr_ct = getattr(start_root, "ControlTypeName", "") or ""
        if (
            sr_ct == "DocumentControl"
            or sr_cls in ("chrome_widgetwin_1", "mozillawindowclass", "chrome_renderwidgethosthwnd")
            or _window_browser_key(sr_name)
        ):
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
        is_single_digit_q = bool(not anchor_tok and len(q_str) == 1 and q_str.isdigit())
        if (
            allow_cached
            and not skip_docs
            and raw_sr is not None
            and not t_tuple
            and "/" not in q_str
            and (
                (anchor_tok and re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,32}", anchor_tok))
                or is_single_digit_q
            )
        ):
            try:
                import uiautomation.uiautomation as _u

                uia_f = _u._AutomationClient.instance().IUIAutomation
                if is_single_digit_q or hasattr(uia_f, "CreatePropertyConditionEx"):
                    if is_single_digit_q:
                        name_cond_f = uia_f.CreatePropertyCondition(_u.PropertyId.NameProperty, q_str)
                    else:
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
                        clip_f = _root_clip_rect(r, scope=scope)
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
                                vis_f = None if is_off_f else _visible_box_center(rc_f, clip_f)
                                if is_off_f or (vis_f is None and allow_scroll_into_view and scope == "active"):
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
                                if vis_f is None:
                                    continue
                                cx_f, cy_f = vis_f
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
                    # If an offscreen heading/anchor is a TextControl (e.g. venue/section title), scroll it into view even when INTERACTIVE_TYPES had 0 hits.
                    if allow_scroll_into_view and scope == "active":
                        txt_cond_f = uia_f.CreateAndCondition(
                            name_cond_f,
                            uia_f.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, _u.ControlType.TextControl),
                        )
                        arr_tf = raw_sr.FindAllBuildCache(4, txt_cond_f, cr_f)
                        if arr_tf and int(arr_tf.Length or 0) > 0:
                            off_txt_cands: list[tuple[tuple[int, int], object, str, object]] = []
                            for idx_tf in range(min(int(arr_tf.Length or 0), 250)):
                                try:
                                    el_tf = arr_tf.GetElement(idx_tf)
                                    cname_tf = (el_tf.CachedName or "").strip()
                                    if not cname_tf:
                                        continue
                                    low_tf = cname_tf.lower()
                                    if low_tf == q_str:
                                        t_rk = 0
                                    elif q_str and q_str in low_tf:
                                        t_rk = 1
                                    elif q_toks and all(t_of in low_tf for t_of in q_toks):
                                        t_rk = 2
                                    else:
                                        continue
                                    rc_tf = el_tf.CachedBoundingRectangle
                                    if not rc_tf:
                                        continue
                                    off_txt_cands.append(((t_rk, len(cname_tf)), el_tf, cname_tf, rc_tf))
                                except Exception:
                                    continue
                            off_txt_cands.sort(key=lambda item: item[0])
                            for _rk_tf, el_tf, cname_tf, rc_tf in off_txt_cands[:2]:
                                scrolled_pos = _scroll_uia_element_into_view(el_tf, fallback_rc=rc_tf)
                                if scrolled_pos is not None:
                                    _lx, _ty, cx_s, cy_s = scrolled_pos
                                    return [{
                                        "name": cname_tf,
                                        "type": "Text",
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


def _collect_spatial_ui_nodes(scope: str = "active", max_scan: int = 1200, budget: float = 0.32) -> list[dict]:
    """Collect interactive + visible text UIA nodes in one cached pass for spatial card/date/seat lookup."""
    nodes: list[dict] = []
    seen: set[tuple[str, int, int]] = set()
    try:
        with auto.UIAutomationInitializerInThread():
            root = _uia_root(scope)
            if not root or not root.Exists(0, 0):
                return []
            doc = _browser_document_root(root) if scope == "active" else None
            start_root = doc if doc is not None else root
            pool = _uia_find_all_cached(
                start_root,
                tuple(INTERACTIVE_TYPES) + ("TextControl",),
                budget=budget,
                max_scan=max_scan,
            ) or []
            for cname, ctype, cx, cy in pool:
                clean = " ".join(str(cname or "").split())
                if not clean:
                    continue
                k = (clean.lower(), cx // 6, cy // 6)
                if k in seen:
                    continue
                seen.add(k)
                nodes.append({
                    "name": clean,
                    "type": ctype.replace("Control", ""),
                    "cx": cx,
                    "cy": cy,
                    "_is_inter": ctype in INTERACTIVE_TYPES,
                })
    except Exception:
        return []
    return nodes


def _find_text_or_ocr_anchors(anchor_q: str, scope: str = "active", allow_ocr: bool = True) -> list[dict]:
    """Resolve `near=` anchors across TextControl nodes and OCR when interactive UIA has no direct hit."""
    q = " ".join(str(anchor_q or "").strip().lower().split())
    if not q:
        return []
    nodes = _collect_spatial_ui_nodes(scope=scope)
    q_toks = [t for t in re.findall(r"[a-z0-9]+", q) if t]
    exact: list[dict] = []
    partial: list[dict] = []
    for n in nodes:
        nl = n["name"].lower()
        if nl == q or (q_toks and all(re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", nl) for t in q_toks)):
            exact.append({"name": n["name"], "type": n["type"], "cx": n["cx"], "cy": n["cy"]})
        elif q in nl:
            partial.append({"name": n["name"], "type": n["type"], "cx": n["cx"], "cy": n["cy"]})
    if exact:
        return _sort_ui_reading_order(exact)
    if allow_ocr and scope == "active":
        ocr_hits = _find_ocr_matches(anchor_q)
        if ocr_hits:
            return ocr_hits
    if partial:
        return _sort_ui_reading_order(partial)
    return []


def _find_colocated_ui_pair(query: str, scope: str = "active") -> list[dict]:
    """Resolve multi-token or concatenated header+option labels (e.g. 'THU 31', 'TELUGU2D') into their shared target."""
    q = " ".join(str(query or "").strip().lower().split())
    toks = re.findall(r"[a-z0-9]+", q)
    if len(toks) == 1:
        split_toks = [t for t in re.findall(r"[0-9]+[a-z]+|[a-z]+|[0-9]+", q) if len(t) >= 2]
        if 2 <= len(split_toks) <= 4:
            toks = split_toks
    if len(toks) < 2 or len(toks) > 4:
        return []
    nodes = _collect_spatial_ui_nodes(scope=scope)
    per_tok: list[list[dict]] = []
    used_ocr = False

    def _match_nodes(pool_nodes: list[dict]) -> list[list[dict]]:
        buckets_t: list[list[dict]] = []
        for t in toks:
            t_pat = re.compile(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])")
            m = [n for n in pool_nodes if n["name"].lower() == t or t_pat.search(n["name"].lower())]
            buckets_t.append(m)
        return buckets_t

    per_tok = _match_nodes(nodes)
    if any(not b for b in per_tok) and scope == "active":
        ocr_nodes: list[dict] = []
        for ln in _ocr_extract_lines():
            for wd in ln.get("words") or ():
                wt = str(wd.get("t") or "").strip()
                if wt:
                    ocr_nodes.append({
                        "name": wt,
                        "type": "OCR",
                        "cx": int(wd["cx"]),
                        "cy": int(wd["cy"]),
                        "_is_inter": False,
                    })
        if ocr_nodes:
            per_tok = _match_nodes(nodes + ocr_nodes)
            used_ocr = True

    if any(not b for b in per_tok):
        return []

    best_cluster: tuple[float, list[dict]] | None = None
    first_list = per_tok[0][:25]
    for root_n in first_list:
        cluster = [root_n]
        ok = True
        for b in per_tok[1:]:
            cands = [
                n for n in b
                if (abs(n["cx"] - root_n["cx"]) <= 120 and abs(n["cy"] - root_n["cy"]) <= 95)
                or (abs(n["cy"] - root_n["cy"]) <= 85 and -40 <= (n["cx"] - root_n["cx"]) <= 340)
            ]
            if not cands:
                ok = False
                break
            cands.sort(key=lambda n: (0 if n.get("_is_inter") else 1, abs(n["cy"] - root_n["cy"]) * 3 + abs(n["cx"] - root_n["cx"])))
            cluster.append(cands[0])
        if ok:
            xs = [c["cx"] for c in cluster]
            ys = [c["cy"] for c in cluster]
            span = (max(xs) - min(xs)) + (max(ys) - min(ys))
            if best_cluster is None or span < best_cluster[0]:
                best_cluster = (span, cluster)

    if best_cluster is None:
        return []
    chosen = best_cluster[1]
    inter = [c for c in chosen if c.get("_is_inter")]
    num_tok = [c for c in chosen if c["name"].strip().isdigit() or re.fullmatch(r"\d+[a-z]+|[a-z]+\d+", c["name"].strip().lower())]
    pick_pt = inter[-1] if inter else (num_tok[-1] if num_tok else None)
    if pick_pt is not None:
        cx_out, cy_out = pick_pt["cx"], pick_pt["cy"]
    else:
        cx_out = sum(c["cx"] for c in chosen) // len(chosen)
        cy_out = sum(c["cy"] for c in chosen) // len(chosen)
    return [{
        "name": " ".join(c["name"] for c in chosen),
        "type": "OCR" if used_ocr else (pick_pt["type"] if pick_pt else "Text"),
        "cx": int(cx_out),
        "cy": int(cy_out),
    }]


def _is_seat_code_query(query: str) -> tuple[str, str] | None:
    """Parse alphanumeric seat codes like 'H13', 'H-13', or 'AA 5' -> ('h', '13')."""
    q = " ".join(str(query or "").strip().split())
    m = re.match(r"^([A-Za-z]{1,2})[-\s]?(\d{1,3})$", q)
    if not m:
        return None
    row_tok, num_tok = m.group(1).lower(), str(int(m.group(2)))
    return row_tok, num_tok


def _find_row_seat_match(query: str, scope: str = "active") -> list[dict]:
    """Locate DOM/UIA or OCR row+seat pairs (e.g. row 'H' on the left + seat '13' on that row)."""
    parsed = _is_seat_code_query(query)
    if not parsed or scope != "active":
        return []
    row_tok, num_tok = parsed
    nodes = _collect_spatial_ui_nodes(scope=scope)
    sw_s, _ = pyautogui.size()

    def _scan_seat_nodes(pool_nodes: list[dict], via_lbl: str) -> list[dict]:
        row_pat = re.compile(rf"^{re.escape(row_tok)}$")
        num_pat = re.compile(rf"^0*{re.escape(num_tok)}$")
        rows = [n for n in pool_nodes if row_pat.match(n["name"].strip().lower()) and n["cx"] <= int(sw_s * 0.45)]
        nums = [n for n in pool_nodes if num_pat.match(n["name"].strip().lower())]
        out: list[dict] = []
        seen_s: set[tuple[int, int]] = set()
        for r_node in rows:
            same_row = [n for n in nums if abs(n["cy"] - r_node["cy"]) <= 28 and n["cx"] > r_node["cx"] + 15]
            for s_node in same_row:
                k = (s_node["cx"] // 6, s_node["cy"] // 6)
                if k not in seen_s:
                    seen_s.add(k)
                    out.append({
                        "name": f"{row_tok.upper()}{num_tok}",
                        "type": s_node["type"],
                        "cx": int(s_node["cx"]),
                        "cy": int(s_node["cy"]),
                        "via": via_lbl,
                    })
        return _sort_ui_reading_order(out)

    hits = _scan_seat_nodes(nodes, "uia_row_seat")
    if hits:
        return hits
    ocr_words: list[dict] = []
    for ln in _ocr_extract_lines():
        for wd in ln.get("words") or ():
            wt = str(wd.get("t") or "").strip()
            if wt:
                ocr_words.append({"name": wt, "type": "OCR", "cx": int(wd["cx"]), "cy": int(wd["cy"])})
    if ocr_words:
        return _scan_seat_nodes(nodes + ocr_words, "ocr_row_seat")
    return []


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
        title = _fold_ascii(_active_window_title().strip())
        if not title or title in ("program manager", "task switching") or title in _OVERLAY_WINDOW_TITLES:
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


def _wait_if_web_loading(max_wait: float = 1.6, *, settle_stable: bool = False) -> None:
    """Wait briefly past transient web SPA loading banners, unrendered canvas transitions, or active DOM animations."""
    loading_cues = (
        "please wait, while we load",
        "while we load the seats",
        "loading seats",
        "loading showtimes",
        "just a moment...",
        "fetching seats",
        "getting seats",
    )
    sw_l, sh_l = pyautogui.size()
    deadline = time.monotonic() + max(0.0, float(max_wait))
    prev_fp: tuple[str, tuple[str, ...]] | None = None
    stable_hits = 0
    while time.monotonic() < deadline:
        found_loading = False
        sparse_dom = False
        cur_fp: tuple[str, tuple[str, ...]] | None = None
        try:
            with auto.UIAutomationInitializerInThread():
                root = _uia_root("active")
                doc = _browser_document_root(root) if (root and root.Exists(0, 0)) else None
                if doc is None:
                    return
                txt_nodes = _uia_find_all_cached(doc, ("TextControl",), budget=0.06, max_scan=45) or []
                for nm, _, _, cy in txt_nodes:
                    low = (nm or "").strip().lower()
                    if low and any(cue in low for cue in loading_cues):
                        found_loading = True
                        break
                inter_nodes = _uia_find_all_cached(doc, tuple(INTERACTIVE_TYPES), budget=0.05, max_scan=45) or []
                if not found_loading:
                    body_inter = [x for x in inter_nodes if int(x[3]) >= int(sh_l * 0.28)]
                    sparse_dom = len(body_inter) <= 3
                    if not sparse_dom and "showtimes" in _active_window_title().lower():
                        has_showtime_btn = any(
                            re.search(r"\b\d{1,2}:\d{2}\s*(?:am|pm)\b", str(x[0] or "").lower())
                            for x in inter_nodes
                        )
                        if not has_showtime_btn and len(body_inter) <= 12:
                            found_loading = True
                if settle_stable and not found_loading and not sparse_dom:
                    doc_nm = str(getattr(doc, "Name", "") or "").strip()
                    sig_lbls = tuple((str(x[0] or "").strip()[:32], int(x[3]) // 24) for x in inter_nodes[:28])
                    cur_fp = (doc_nm, sig_lbls)
        except Exception:
            return
        if not found_loading and sparse_dom:
            try:
                center_box = (int(sw_l * 0.22), int(sh_l * 0.36), int(sw_l * 0.78), int(sh_l * 0.80))
                center_img = ImageGrab.grab(bbox=center_box).convert("L")
                if float(np.std(np.asarray(center_img, dtype=np.float32))) < 13.5:
                    found_loading = True
            except Exception:
                pass
        if not found_loading:
            if not settle_stable or cur_fp is None:
                return
            if prev_fp is not None and cur_fp == prev_fp:
                stable_hits += 1
                if stable_hits >= 1:
                    return
            else:
                prev_fp = cur_fp
                stable_hits = 0
            if _abort_wait(0.14):
                return
            continue
        prev_fp = None
        stable_hits = 0
        if _abort_wait(0.15):
            return


def _extract_canvas_seat_rows() -> list[dict]:
    """Capture clean un-gridded screen (~90ms) to extract exact seat-row Y coords, seat column X coords, and avail/sold state."""
    try:
        raw_img = ImageGrab.grab().convert("RGB")
        w, h = raw_img.size
        arr = np.asarray(raw_img)
        y0, y1 = int(h * 0.26), int(h * 0.90)
        sub = arr[y0:y1, int(w * 0.12):int(w * 0.56)]
        g_px = (sub[:, :, 1].astype(int) - np.maximum(sub[:, :, 0], sub[:, :, 2]).astype(int)) >= 28
        s_px = (
            (np.abs(sub[:, :, 0].astype(int) - sub[:, :, 1].astype(int)) <= 8)
            & (np.abs(sub[:, :, 1].astype(int) - sub[:, :, 2].astype(int)) <= 8)
            & (sub[:, :, 0] >= 205)
            & (sub[:, :, 0] <= 240)
        )
        seat_px = g_px | s_px
        row_counts = seat_px.sum(axis=1)
        row_mask = (row_counts >= 24) & (row_counts <= int(sub.shape[1] * 0.88))
        left_band = arr[y0:y1, int(w * 0.012):int(w * 0.065)].min(axis=2)
        row_bands: list[tuple[int, int, int, bool]] = []
        i = 0
        while i < len(row_mask):
            if row_mask[i]:
                st = i
                while i < len(row_mask) and (row_mask[i] or (i + 1 < len(row_mask) and row_mask[i + 1])):
                    i += 1
                if 10 <= (i - st) <= 52:
                    has_left_lbl = int((left_band[max(0, st - 2):min(len(left_band), i + 2)] < 205).sum()) >= 4
                    row_bands.append((int(round((y0 + (st + i) // 2) * 1000 / h)), y0 + st, y0 + i, has_left_lbl))
            i += 1
        if not row_bands:
            return []

        x_left = int(w * 0.11)
        x_right = int(w * 0.92)
        per_row_raw: list[tuple[int, list[tuple[int, bool]]]] = []
        all_cx_samples: list[int] = []
        for ry_n, py0, py1, has_left_lbl in row_bands:
            band = arr[py0:py1, x_left:x_right]
            ink = band.min(axis=2) < 238
            col_ink = ink.sum(axis=0) >= 3
            boxes: list[tuple[int, bool]] = []
            j = 0
            while j < len(col_ink):
                if col_ink[j]:
                    st = j
                    while j < len(col_ink) and col_ink[j]:
                        j += 1
                    bw = j - st
                    if 10 <= bw <= 52:
                        bp = band[:, st:j]
                        gc = int(((bp[:, :, 1].astype(int) - np.maximum(bp[:, :, 0], bp[:, :, 2]).astype(int)) >= 25).sum())
                        sc = int(
                            (
                                (np.abs(bp[:, :, 0].astype(int) - bp[:, :, 1].astype(int)) <= 8)
                                & (bp[:, :, 0] >= 205)
                                & (bp[:, :, 0] <= 240)
                            ).sum()
                        )
                        if gc >= 6 or sc >= 30:
                            cx_n = int(round((x_left + (st + j) / 2) * 1000 / w))
                            boxes.append((cx_n, gc >= 6))
                j += 1
            if (has_left_lbl and len(boxes) >= 1) or len(boxes) >= 5:
                per_row_raw.append((ry_n, boxes))
                for _cx_b, _ in boxes:
                    all_cx_samples.append(_cx_b)

        if not all_cx_samples:
            return []
        all_cx_samples.sort()
        col_centers: list[int] = []
        cluster: list[int] = [all_cx_samples[0]]
        for cx_v in all_cx_samples[1:]:
            if cx_v - (sum(cluster) / len(cluster)) <= 10:
                cluster.append(cx_v)
            else:
                col_centers.append(int(round(sum(cluster) / len(cluster))))
                cluster = [cx_v]
        col_centers.append(int(round(sum(cluster) / len(cluster))))

        strides = [
            col_centers[idx + 1] - col_centers[idx]
            for idx in range(len(col_centers) - 1)
            if 8 <= (col_centers[idx + 1] - col_centers[idx]) <= 65
        ]
        typ_stride = sorted(strides)[len(strides) // 2] if strides else 30
        max_adj_dx = max(42, int(round(typ_stride * 1.65)))

        out_rows: list[dict] = []
        for ry_n, boxes in per_row_raw:
            if not boxes:
                continue
            avail_map: dict[str, int] = {}
            avail_cols: list[tuple[int, int]] = []
            sold_list: list[int] = []
            for cx_n, is_av in boxes:
                col_idx = min(range(len(col_centers)), key=lambda ci: abs(col_centers[ci] - cx_n)) + 1
                if is_av:
                    avail_map[str(col_idx)] = cx_n
                    avail_cols.append((col_idx, cx_n))
                else:
                    sold_list.append(col_idx)
            avail_cols.sort(key=lambda item: item[0])
            pair_xs: list[int] = []
            for idx_a in range(len(avail_cols) - 1):
                c1, x1 = avail_cols[idx_a]
                c2, x2 = avail_cols[idx_a + 1]
                if c2 == c1 + 1 and 0 < (x2 - x1) <= max_adj_dx:
                    pair_xs.append(x1)
            row_entry: dict[str, Any] = {"y": ry_n, "avail": avail_map, "sold": sold_list}
            if pair_xs:
                row_entry["pair_x"] = pair_xs[:5]
            out_rows.append(row_entry)
        return out_rows
    except Exception:
        return []


def _annotate_canvas_seat_grid_b64(b64_img: str, row_ys_override: list[int] | None = None) -> str:
    """Overlay crisp row-Y pointer badges and 50-unit X column guides onto a <canvas> seat map screenshot."""
    if not b64_img:
        return b64_img
    try:
        from PIL import ImageDraw
        import io as _io_s

        raw = base64.b64decode(b64_img)
        img = Image.open(_io_s.BytesIO(raw)).convert("RGB")
        w, h = img.size
        y0, y1 = int(h * 0.26), int(h * 0.90)
        if row_ys_override:
            row_ys = list(row_ys_override)
        else:
            arr = np.asarray(img)
            sub = arr[y0:y1, int(w * 0.12):int(w * 0.56)]
            g_px = (sub[:, :, 1].astype(int) - np.maximum(sub[:, :, 0], sub[:, :, 2]).astype(int)) >= 28
            s_px = (
                (np.abs(sub[:, :, 0].astype(int) - sub[:, :, 1].astype(int)) <= 8)
                & (np.abs(sub[:, :, 1].astype(int) - sub[:, :, 2].astype(int)) <= 8)
                & (sub[:, :, 0] >= 205)
                & (sub[:, :, 0] <= 240)
            )
            seat_px = g_px | s_px
            row_counts = seat_px.sum(axis=1)
            row_mask = (row_counts >= 22) & (row_counts <= int(sub.shape[1] * 0.88))
            left_band = arr[y0:y1, int(w * 0.015):int(w * 0.06)].min(axis=2)
            row_ys = []
            row_ys_fallback = []
            i = 0
            while i < len(row_mask):
                if row_mask[i]:
                    st = i
                    while i < len(row_mask) and (row_mask[i] or (i + 1 < len(row_mask) and row_mask[i + 1])):
                        i += 1
                    if 7 <= (i - st) <= 36:
                        cy_px = y0 + (st + i) // 2
                        ry_val = int(round(cy_px * 1000 / h))
                        if int((left_band[max(0, st - 2):min(len(left_band), i + 2)] < 205).sum()) >= 3:
                            row_ys.append(ry_val)
                        elif int(row_counts[st:i].max()) >= 55:
                            row_ys_fallback.append(ry_val)
                i += 1
            if not row_ys and len(row_ys_fallback) >= 2:
                row_ys = row_ys_fallback
        draw = ImageDraw.Draw(img)
        font = _get_som_font()
        for xn in range(150, 901, 50):
            px_x = int(round(xn * w / 1000))
            if xn % 100 != 0:
                for y_d in range(y0, y1, 10):
                    draw.line([(px_x, y_d), (px_x, min(y1, y_d + 4))], fill=(0, 150, 210), width=1)
            draw.rectangle([px_x - 13, y0 - 14, px_x + 13, y0], fill=(15, 23, 42))
            draw.text((px_x - 11, y0 - 14), str(xn), fill=(255, 230, 80), font=font)
        bx1, bx2 = int(w * 0.062), int(w * 0.115)
        for ry_n in row_ys:
            py_y = int(round(ry_n * h / 1000))
            draw.line([(bx2, py_y), (int(w * 0.21), py_y)], fill=(255, 90, 50), width=1)
            draw.rectangle([bx1, py_y - 7, bx2, py_y + 7], fill=(180, 30, 30))
            draw.text((bx1 + 3, py_y - 8), f"y={ry_n}", fill=(255, 255, 255), font=font)
        out_buf = _io_s.BytesIO()
        img.save(out_buf, format="JPEG", quality=72)
        return base64.b64encode(out_buf.getvalue()).decode("ascii")
    except Exception:
        return b64_img


_MODAL_AFFIRM_WORDS = frozenset({
    "accept", "agree", "i agree", "allow", "proceed", "continue", "confirm", "yes", "ok",
})
_MODAL_DISMISS_WORDS = frozenset({
    "cancel", "decline", "reject", "disagree", "close", "no", "go back",
})
_MODAL_QTY_WORDS = frozenset({
    "select seats", "select seat", "proceed to seats", "add item to cart", "add item",
})


def _detect_blocking_overlay_buttons(doc=None) -> list[dict]:
    """Detect visible foreground consent/terms/quantity modal buttons covering a webpage."""
    try:
        sh_s = pyautogui.size()[1]
        with auto.UIAutomationInitializerInThread():
            tgt_doc = doc
            if tgt_doc is None:
                root = _uia_root("active")
                tgt_doc = _browser_document_root(root) if (root and root.Exists(0, 0)) else None
            if tgt_doc is None:
                return []
            btns = _uia_find_all_cached(tgt_doc, ("ButtonControl",), budget=0.05, max_scan=45) or []
            aff_hits: list[dict] = []
            dis_hits: list[dict] = []
            qty_hits: list[dict] = []
            seen: set[tuple[str, int, int]] = set()
            for nm, _ct, cx, cy in btns:
                if int(cy) < int(sh_s * 0.25):
                    continue
                clean = " ".join(str(nm or "").split())
                low = clean.lower()
                if not low:
                    continue
                k = (low, int(cx) // 6, int(cy) // 6)
                if k in seen:
                    continue
                seen.add(k)
                item = {"name": clean, "cx": int(cx), "cy": int(cy)}
                if low in _MODAL_QTY_WORDS:
                    qty_hits.append(item)
                elif low in _MODAL_AFFIRM_WORDS:
                    aff_hits.append(item)
                elif low in _MODAL_DISMISS_WORDS:
                    dis_hits.append(item)
            if qty_hits:
                return qty_hits[:2] + dis_hits[:1]
            if aff_hits and dis_hits:
                return aff_hits[:2] + dis_hits[:2]
            return []
    except Exception:
        return []


def _detect_canvas_seat_map_ready() -> bool:
    """Return True when the active browser page shows an unobstructed visual <canvas> seat layout."""
    try:
        sh_s = pyautogui.size()[1]
        with auto.UIAutomationInitializerInThread():
            root = _uia_root("active")
            doc = _browser_document_root(root) if (root and root.Exists(0, 0)) else None
            if doc is None:
                return False

            txts = _uia_find_all_cached(doc, ("TextControl",), budget=0.06, max_scan=60) or []
            lows = " | ".join((nm or "").strip().lower() for nm, _, _, _ in txts)
            has_legend = ("available" in lows and ("sold" in lows or "selected" in lows)) or ("zoomed in/out" in lows)
            if not has_legend:
                return False

            if _detect_blocking_overlay_buttons(doc=doc):
                return False

            inter = _uia_find_all_cached(doc, tuple(INTERACTIVE_TYPES), budget=0.05, max_scan=30) or []
            body_btns = [x for x in inter if int(x[3]) >= int(sh_s * 0.28) and "bestseller" not in (x[0] or "").lower() and "pay" not in (x[0] or "").lower()]
            return len(body_btns) <= 6
    except Exception:
        return False



def _verify_after_action(
    result: dict,
    delay: float = 0.11,
    before_thumb: np.ndarray | None = None,
    force_wait: bool = False,
    som: bool = False,
    before_title: str | None = None,
    media_intent: str | None = None,
    include_snapshot: bool = False,
    wait_canvas: bool = False,
    post_change_settle: float = 0.0,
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
            if changed and post_change_settle > 0.005 and rem_wait > 0.005:
                if _abort_wait(min(post_change_settle, rem_wait)):
                    return {"ok": False, "aborted_by_user": True, "error": "Stopped by user."}, None
            elif not changed and rem_wait > 0.005:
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

    if (delay >= 0.20 or include_snapshot) and not force_wait and media_intent is None:
        if delay >= 0.20 and not _is_spotify_window(after_title or ""):
            _wait_if_web_loading(
                max_wait=2.1 if wait_canvas else (1.9 if post_change_settle > 0.0 else 1.6),
                settle_stable=bool(wait_canvas or post_change_settle > 0.0),
            )
            if post_change_settle > 0.0 and not _detect_blocking_overlay_buttons():
                _abort_wait(min(0.22, float(post_change_settle)))
        if wait_canvas and not _detect_canvas_seat_map_ready() and not _detect_blocking_overlay_buttons():
            dl_cv = time.monotonic() + 2.0
            while time.monotonic() < dl_cv:
                if _detect_canvas_seat_map_ready() or _detect_blocking_overlay_buttons():
                    break
                if _abort_wait(0.14):
                    break
        after_title = _active_window_title()
        if before_title is not None and after_title and after_title != before_title:
            title_changed = True
            changed = True
        canvas_rows_data: list[dict] = []
        win_cv_low = (after_title or "").lower()
        is_seat_site = bool(wait_canvas or any(k in win_cv_low for k in ("bookmyshow", "seat", "ticket", "paytm", "district", "inox", "pvr")))
        blk_overlay = _detect_blocking_overlay_buttons() if (is_seat_site or post_change_settle > 0.0) else []
        if is_seat_site and not blk_overlay and _detect_canvas_seat_map_ready():
            canvas_rows_data = _extract_canvas_seat_rows()
            result["seat_map_canvas_ready"] = True
            if canvas_rows_data:
                result["canvas_seat_rows"] = canvas_rows_data
            result["next_step"] = (
                "Seat map <canvas> is LOADED with red row `y=...` pointers along the left AND exact `(x, y)` per seat in `canvas_seat_rows`! "
                "NO seat is selected yet until a 'Pay' button appears (do NOT click top-bar showtimes, scroll away, or claim a seat is selected early!). "
                "For 2+ tickets, prefer a `pair_x` coordinate (adjacent green seats) in `canvas_seat_rows`; otherwise pick a green `avail` coordinate at the target row's red `y=...`, "
                "call click_screen(x, y) ONCE, and verify 'Pay' appears."
            )
        elif blk_overlay:
            blk_names = [b["name"] for b in blk_overlay[:4]]
            blk_lows = {b["name"].lower() for b in blk_overlay}
            result["modal_blocking"] = True
            result["blocking_buttons"] = blk_names
            if any(q in blk_lows for q in _MODAL_QTY_WORDS):
                result["next_step"] = (
                    f"Seat/quantity modal ({', '.join(repr(n) for n in blk_names[:2])}) is covering the screen. "
                    "Select the requested count if needed and click 'Select Seats' BEFORE trying to pick seats on the map!"
                )
            else:
                result["next_step"] = (
                    f"A blocking confirmation modal ({', '.join(repr(n) for n in blk_names[:2])}) is open on screen. "
                    "Payment/QR screen is NOT open yet — NEVER claim Payment/QR is open! Click the confirmation button (e.g. 'Accept') now."
                )

    seq_before = getattr(_LAST_CAPTURE_THUMB, "seq", 0)
    try:
        img = capture_screen_jpeg_b64(grid=True, som=som)
    except Exception:
        img = None
    if img and result.get("seat_map_canvas_ready"):
        img = _annotate_canvas_seat_grid_b64(img, row_ys_override=[r["y"] for r in canvas_rows_data] if canvas_rows_data else None)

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
            if include_snapshot:
                snap_ex = _get_som_snapshot_extras()
                if snap_ex and snap_ex[0]:
                    result["visible_elements"] = _format_ui_items(snap_ex[0], limit=40)
                elif som_tags:
                    result["visible_elements"] = [
                        {
                            "name": t["name"],
                            "type": t["type"],
                            "x": t["xy"][0],
                            "y": t["xy"][1],
                        }
                        for t in som_tags[:40]
                    ]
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

    candidates = list(dict.fromkeys([_planner_model(), _fast_model()]))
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
_TURN_TLS = threading.local()
_TURN_CANCEL_LOCK = threading.Lock()
_ACTIVE_TURN_TOKEN = 0
_TURN_CANCEL_EVENTS: dict[int, threading.Event] = {}


def _begin_active_turn_token() -> int:
    """Advance active turn token and wake any sleeping worker threads from superseded turns."""
    global _ACTIVE_TURN_TOKEN
    with _TURN_CANCEL_LOCK:
        _ACTIVE_TURN_TOKEN += 1
        cur = _ACTIVE_TURN_TOKEN
        ev_new = threading.Event()
        _TURN_CANCEL_EVENTS[cur] = ev_new
        stale_keys = []
        for k, ev in _TURN_CANCEL_EVENTS.items():
            if k < cur:
                ev.set()
                if k < cur - 16:
                    stale_keys.append(k)
        for k in stale_keys:
            _TURN_CANCEL_EVENTS.pop(k, None)
        return cur


def _bind_tool_turn_token(token: int | None):
    _TURN_TLS.token = token


def _run_tool_with_turn_token(token: int | None, fn, *args, cancel_event=None, **kwargs):
    prev = getattr(_TURN_TLS, "token", None)
    prev_ev = getattr(_TURN_TLS, "cancel_event", None)
    _TURN_TLS.token = token
    _TURN_TLS.cancel_event = cancel_event
    try:
        return fn(*args, **kwargs)
    finally:
        _TURN_TLS.token = prev
        _TURN_TLS.cancel_event = prev_ev


def _tool_cancelled() -> bool:
    ev = getattr(_TURN_TLS, "cancel_event", None)
    return bool(APP_EXIT.is_set() or TURN_ABORT.is_set() or (ev is not None and ev.is_set()))


def _abort_wait(seconds: float) -> bool:
    """Sleep up to `seconds`, waking immediately if TURN_ABORT, APP_EXIT, or turn supersession occurs."""
    if TURN_ABORT.is_set() or APP_EXIT.is_set():
        return True
    tok = getattr(_TURN_TLS, "token", None)
    ev = None
    if tok is not None:
        with _TURN_CANCEL_LOCK:
            if tok != _ACTIVE_TURN_TOKEN:
                return True
            ev = _TURN_CANCEL_EVENTS.get(tok)
    timeout = max(0.0, float(seconds))
    if ev is None:
        return TURN_ABORT.wait(timeout=timeout) or APP_EXIT.is_set()
    if timeout <= 0.0:
        return ev.is_set() or TURN_ABORT.is_set() or APP_EXIT.is_set()
    deadline = time.monotonic() + timeout
    while True:
        if ev.is_set() or TURN_ABORT.is_set() or APP_EXIT.is_set():
            return True
        rem = deadline - time.monotonic()
        if rem <= 0.0:
            return False

        if ev.wait(timeout=min(rem, 0.04)):
            return True
        if TURN_ABORT.is_set() or APP_EXIT.is_set():
            return True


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
        "vaddu", "oddu", "vaddhu", "oddhu", "chalu", "chaalu",
        "closed", "closed it", "already closed",
    }
    if s in exact_aborts:
        return True
    if _re_stop.search(r"\b(?:stop\s+doing|stop\s+everything|stop\s+all(?:\s+of\s+(?:it|that|this))?|cancel\s+everything|cancel\s+all|never\s*mind|don'?t\s+do\s+(?:it|that|this)|do\s+not\s+do\s+(?:it|that|this))\b", s):
        return True
    has_new_cmd_verb = bool(_re_stop.search(r"\b(?:open|search|click|type|write|send|play|scroll|calculate|compute|switch|go\s+to)\b", s))
    if not has_new_cmd_verb and _re_stop.search(
        r"\b(?:i(?:'ve|'d)?\s+(?:just\s+|already\s+)?closed|"
        r"already\s+closed|"
        r"closed\s+(?:it|that|this|the\s+(?:app|window|tab|browser|site|page))|"
        r"nen(?:u)?\s+(?:[\w.-]+\s+){0,2}close\s+ches(?:a|ina|anu|esanu|esa)|"
        r"close\s+ches(?:a|ina|anu|esanu|esa)|"
        r"aapes(?:a|anu)|"
        r"(?:vadd?hu|odd?hu)(?:\s+(?:le|bro|ra|anna))?$)\b",
        s,
    ):
        return True
    if _re_stop.search(r"\b(?:video|reel|reels|short|shorts|song|songs|music|audio|track|movie|episode|youtube|spotify|playback|playing|player|timer|monitor|monitoring|watching|watcher)\b", s):
        return False

    if has_new_cmd_verb:
        return False

    return bool(_re_stop.match(r"^(?:no|hey|ok|okay|wait|please)[,\s]+(?:stop|cancel|abort)(?:\s+(?:it|that|this|now|right\s+now|please))?$", s))


def _should_route_idle_stop_to_media(text: str, is_idle: bool, active_audio_fn=None) -> bool:
    """Return True when ambiguous 'stop it/that/this' should stop active media instead of aborting an idle assistant."""
    if not is_idle:
        return False
    import re as _re_ims

    s = " ".join(str(text or "").strip().lower().split())
    s = _re_ims.sub(r"^(?:hey\s+jarvis|ok(?:ay)?\s+jarvis|jarvis)[,.\s]+", "", s).strip(".,!? ")
    if s not in ("stop it", "stop that", "stop this"):
        return False
    try:
        cur_w = _active_window_title()
        cur_low = cur_w.lower()
        if _is_spotify_window(cur_w) or any(v in cur_low for v in _VIDEO_SITE_HINTS):
            return True
        if _inspect_player_play_pause(scope="active", allow_hover=False)[0] is not None:
            return True
        if callable(active_audio_fn) and active_audio_fn():
            return True
    except Exception:
        pass
    return False


def cancel_active_goal(reason: str = "User interrupted"):
    if GOAL_ACTIVE.is_set() and not GOAL_CANCEL.is_set():
        GOAL_CANCEL.set()
        print(f"\n[GOAL CANCELLED] {reason} — will NOT restart.", flush=True)


def execute_goal_loop(goal: str, max_steps: int = 10) -> tuple[dict, str | None]:
    import time
    global _PLANNER_COOLDOWN_UNTIL
    if APP_EXIT.is_set() or TURN_ABORT.is_set():
        return {"ok": False, "cancelled": True, "goal": goal, "steps_taken": 0, "summary": "Exiting."}, None
    if _detect_canvas_seat_map_ready():
        return {
            "ok": False,
            "seat_map_canvas_ready": True,
            "use_direct_vision": True,
            "goal": goal,
            "steps_taken": 0,
            "error": (
                "Do NOT call execute_goal on a visual <canvas> seat map — execute directly from your live screenshot! "
                "Read the 0..1000 coordinate grid (row letter on left -> seat box horizontally; green=available, grey=sold), "
                "call click_screen(x, y) on the requested seat (or nearest green seat on that row if occupied and user requested fallback), then click 'Pay'."
            ),
        }, capture_screen_jpeg_b64(grid=True, som=True)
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
            _tok_g = getattr(_TURN_TLS, "token", None)
            if GOAL_CANCEL.is_set() or APP_EXIT.is_set() or TURN_ABORT.is_set() or (_tok_g is not None and _tok_g != _ACTIVE_TURN_TOKEN):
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

            _tok_g2 = getattr(_TURN_TLS, "token", None)
            if GOAL_CANCEL.is_set() or APP_EXIT.is_set() or TURN_ABORT.is_set() or (_tok_g2 is not None and _tok_g2 != _ACTIVE_TURN_TOKEN):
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

