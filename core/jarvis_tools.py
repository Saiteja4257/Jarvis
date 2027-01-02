"""Jarvis run_tool() dispatcher across desktop, browser, media, monitor, and disk tools."""


from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from PIL import Image, ImageGrab
    from features import audio_mixer
    import ctypes
    from features import disk_assistant
    from features import doc_maker
    from features import file_transform
    from features import folder_qa
    from features import hand_gestures
    from features import memory_graph
    import os
    import pyautogui
    import re
    from features import reminders
    from features import screen_recall
    from features import screen_xray
    from features import smart_snip
    from features import smart_writer
    import subprocess
    from features import system_controls
    import time
    import uiautomation as auto
    import webbrowser
    from core.jarvis_apps import (
        KEY_ALIASES,
        _APP_PROC_ALIASES,
        _BROWSER_SPECS,
        _LAST_AMBIGUOUS_FILES,
        _activate_window,
        _active_or_preferred_browser,
        _all_browser_windows,
        _browser_key_for_name,
        _canonical_app_key,
        _check_safe_alt_f4,
        _clean_typed_text,
        _emit_file_chooser,
        _emit_hologram_view,
        _finalize_open_result,
        _find_app_window,
        _find_browser_exe,
        _find_start_app,
        _find_target_browser_window,
        _fold_ascii,
        _format_ui_items,
        _get_browser_tabs,
        _get_start_apps,
        _is_browser_pwa_entry,
        _launch_spotify_desktop,
        _launch_start_app,
        _match_tab_entry,
        _matching_windows,
        _open_via_windows_search,
        _record_failed_close,
        _report_status,
        _resolve_screen_xy,
        _run_manage_tabs,
        _turn_wants_open_file,
        _type_unicode_text,
        _wait_for_active_ui_ready,
        _window_browser_key,
        _window_class_and_exe,
        dismiss_file_chooser,
        resolve_ambiguous_file_choice,
    )
    from core.jarvis_media import (
        _AUDIO_CONTROL_WORDS,
        _CLEAR_SEARCH_TARGETS,
        _CLOSE_OVERLAY_TARGETS,
        _COMPOSE_INPUT_EXCLUDE_WORDS,
        _FOCUSED_INPUT_TYPES,
        _FULLSCREEN_TARGETS,
        _LAST_SPOTIFY_NOW_PLAYING,
        _LAST_SPOTIFY_SAW_SAME_PLAY,
        _MUTED_SPEAKER_ALIASES,
        _NON_ITEM_CHROME_TARGETS,
        _SEARCH_BOX_EXPLICIT_TARGETS,
        _SPLIT_CHAT_APP_HINTS,
        _SPOTIFY_PLAY_CACHE,
        _VIDEO_PAUSE_TARGETS,
        _VIDEO_PLAY_TARGETS,
        _VIDEO_SITE_HINTS,
        _WV2_LAST_FOCUS,
        _adjust_slider_xy,
        _clear_focused_input_if_needed,
        _clear_wv2_focus,
        _ensure_input_control_focused,
        _extract_requested_song_query,
        _finalize_media_toggle_result,
        _find_active_mute_button,
        _find_muted_speaker_button,
        _find_related_audio_candidates,
        _find_search_edit,
        _find_spotify_play_buttons,
        _find_video_click_target,
        _focused_input_info,
        _focus_inpage_filter_search,
        _inspect_player_play_pause,
        _is_active_window_fullscreen,
        _is_browser_fullscreen,
        _is_doc_focus_bridge,
        _is_spotify_window,
        _is_wv2_focus_bridge,
        _lookup_spotify_exact_button,
        _perform_xy_click,
        _record_wv2_focus,
        _spotify_match_tier,
        _spotify_playback_confirm_state,
        _spotify_tokens_match,
        _try_inpage_filter_search,
        _wait_for_fullscreen_state,
        _wv2_doc_edit_needs_clear,
    )
    from core.jarvis_monitors import (
        _FILE_DIALOG_SKIP_TARGETS,
        _LAST_USER_UTTERANCE,
        _delete_chat_message_fast,
        _fast_send_file_in_whatsapp,
        _fast_send_or_paste_file,
        _is_file_open_dialog,
        _read_whatsapp_structured_state,
        _run_manage_monitors,
        _try_submit_file_open_dialog,
    )
    from core.jarvis_prompts import (
        ALLOWED_APPS,
        _fast_model,
        _is_explicit_web_request,
        _is_local_file_target,
        _planner_model,
        _resolve_url,
        load_gemini_keys,
    )
    from core.jarvis_vision import (
        APP_EXIT,
        TURN_ABORT,
        _BROWSER_CHROME_ALIAS_MAP,
        _BROWSER_CHROME_NAMES,
        _BROWSER_NAV_TARGETS,
        _LAST_FS_INTENT,
        _OVERLAY_WINDOW_TITLES,
        _SEARCH_INPUT_HINTS,
        _SOM_LOCK,
        _SOM_STATE,
        _abort_wait,
        _active_window_hwnd,
        _active_window_title,
        _annotate_canvas_seat_grid_b64,
        _browser_document_root,
        _collect_screen_text,
        _collect_spatial_ui_nodes,
        _collect_taskbar_fast,
        _collect_ui_elements,
        _detect_blocking_overlay_buttons,
        _detect_canvas_seat_map_ready,
        _ensure_ocr_worker,
        _extract_canvas_seat_rows,
        _find_any_ui_elements,
        _find_colocated_ui_pair,
        _find_ocr_matches,
        _find_row_seat_match,
        _find_text_or_ocr_anchors,
        _find_ui_elements_by_name,
        _get_som_snapshot_extras,
        _invalidate_som_tags,
        _is_auth_form_field,
        _is_browser_address_bar_name,
        _is_desktop_or_shell_foreground,
        _is_open_choice_utterance,
        _is_search_box_target_name,
        _is_seat_code_query,
        _is_transactional_button_target,
        _ocr_extract_lines,
        _screen_thumb,
        _sort_ui_reading_order,
        _thumb_changed,
        _tool_cancelled,
        _uia_find_all_cached,
        _uia_root,
        _verify_after_action,
        capture_screen_jpeg_b64,
        execute_goal_loop,
        get_som_tags_summary,
    )
    _GESTURE_TOGGLE_MIC_CB: Any
    _LAST_CLICKED_UI_TARGET: str
    _LAST_MEDIA_INTENT: str
    _LAST_MEDIA_TOGGLE_INTENT: str
    _LAST_MEDIA_TOGGLE_TS: float
    _LAST_PAUSE_ACTION_TS: float
    _LAST_PLAY_ACTION_TS: float
    _LAST_SEARCH_CLICK_TS: float
    _LAST_SEARCH_TYPED: str
    _LAST_SEARCH_TYPED_TS: float
    _PREFERRED_BROWSER: str

_LAST_WEB_TRANSITION_TS: float = 0.0
_LAST_SCREENSHOT_PATH: tuple[str, float] | None = None


def _folder_explicitly_mentioned(folder: str, utterance: str) -> bool:
    """Return True only if the user explicitly named that folder in their utterance."""
    fld = str(folder or "").strip().lower()
    utt = str(utterance or "").strip().lower()
    if not fld or not utt:
        return False
    aliases = {
        "downloads": ("download", "downloads"),
        "pictures": ("picture", "pictures", "photo", "photos", "screenshot", "screenshots"),
        "screenshots": ("screenshot", "screenshots", "picture", "pictures"),
        "desktop": ("desktop",),
        "documents": ("document", "documents", "docs"),
        "videos": ("video", "videos"),
        "music": ("music",),
    }
    words = aliases.get(fld, (fld,))
    return any(bool(re.search(rf"\b{re.escape(w)}\b", utt)) for w in words)


def _find_recent_screenshots(max_age_secs: float = 1800.0, limit: int = 5) -> list[dict]:
    """Return recent saved Screenshot_* image paths (from session cache or Pictures/Screenshots)."""
    now = time.time()
    out: list[dict] = []
    seen: set[str] = set()
    if _LAST_SCREENSHOT_PATH is not None:
        p_s, ts_s = _LAST_SCREENSHOT_PATH
        if p_s and os.path.isfile(p_s) and (now - ts_s) <= max_age_secs:
            norm = os.path.normcase(os.path.abspath(p_s))
            seen.add(norm)
            out.append({
                "name": os.path.basename(p_s),
                "path": p_s,
                "folder": os.path.basename(os.path.dirname(p_s)),
                "age_secs": int(max(0, now - ts_s)),
            })
    try:
        hits = disk_assistant.search_files(query="screenshot", file_type="image", folder="pictures", limit=10)
    except Exception:
        hits = []
    for h in hits or []:
        hp = str(h.get("path") or "")
        if not hp or not os.path.isfile(hp):
            continue
        norm = os.path.normcase(os.path.abspath(hp))
        if norm in seen:
            continue
        try:
            mtime = float(h.get("mtime") or os.path.getmtime(hp))
        except Exception:
            mtime = 0.0
        if mtime and (now - mtime) <= max_age_secs:
            seen.add(norm)
            out.append({
                "name": os.path.basename(hp),
                "path": hp,
                "folder": os.path.basename(os.path.dirname(hp)),
                "age_secs": int(max(0, now - mtime)),
            })
        if len(out) >= limit:
            break
    return out[:limit]


_SYS_CTRL_DOMAIN_SPECS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    (
        "bluetooth",
        ("bluetooth", "blue tooth", "bt"),
        "Use system_control(action='bluetooth', mode='on'/'off'/'toggle'/'get') for Bluetooth.",
    ),
    (
        "wifi",
        ("wifi", "wi-fi", "wi fi", "wlan", "internet", "network", "hotspot"),
        "Use system_control(action='wifi', mode='on'/'off'/'toggle'/'get') for Wi-Fi.",
    ),
    (
        "brightness",
        ("brightness", "bright", "dim", "dimmer", "backlight"),
        "Use system_control(action='brightness', mode='set'/'up'/'down'/'get', value=...) for brightness.",
    ),
    (
        "volume",
        ("volume", "loudness", "mute", "unmute", "speaker", "speakers", "audio", "sound"),
        "Volume is NOT a system_control action — use press_hotkey(['volumeup'/'volumedown'/'volumemute']) or OS audio controls instead.",
    ),
    (
        "dark_mode",
        ("dark mode", "light mode", "dark theme", "light theme", "night mode"),
        "Use system_control(action='dark_mode', mode='on'/'off'/'toggle'/'get') for theme.",
    ),
    (
        "battery",
        ("battery", "charging", "charge", "charger"),
        "Use system_control(action='battery') for battery status.",
    ),
    (
        "cpu_ram",
        ("cpu", "ram", "memory", "processor"),
        "Use system_control(action='cpu_ram') for CPU & RAM telemetry.",
    ),
    (
        "lock_pc",
        ("lock pc", "lock my pc", "lock laptop", "lock my laptop", "lock computer", "lock screen", "lock workstation"),
        "Use system_control(action='lock_pc') to lock the PC.",
    ),
    (
        "screenshot",
        ("screenshot", "screen shot", "capture screen", "snip"),
        "Use system_control(action='screenshot', folder=...) to take a screenshot.",
    ),
)


def _check_system_control_intent_mismatch(raw_action: str, utterance: str) -> dict | None:
    """Block wrong-domain system_control substitutions (e.g. toggling Wi-Fi when the user asked about Bluetooth)."""
    canon = system_controls.canonical_system_action(raw_action)
    if not canon or canon == "get_status":
        return None
    utt_low = str(utterance or "").strip().lower()
    if not utt_low:
        return None
    if "| latest user change:" in utt_low:
        tail = utt_low.split("| latest user change:")[-1].strip()
        if any(
            any(re.search(rf"\b{re.escape(kw)}\b", tail) for kw in keywords)
            for _, keywords, _ in _SYS_CTRL_DOMAIN_SPECS
        ):
            utt_low = tail

    mentioned: list[tuple[str, str]] = [
        (domain, hint)
        for domain, keywords, hint in _SYS_CTRL_DOMAIN_SPECS
        if any(re.search(rf"\b{re.escape(kw)}\b", utt_low) for kw in keywords)
    ]
    if not mentioned or canon in {dom for dom, _ in mentioned}:
        return None

    other_names = ", ".join(dom for dom, _ in mentioned)
    other_hints = " ".join(hint for _, hint in mentioned)
    return {
        "ok": False,
        "blocked_domain_mismatch": True,
        "error": (
            f"Blocked system_control(action='{raw_action}'): user asked about {other_names}, "
            f"not '{canon}'. {other_hints}"
        ),
    }


def _extract_ocr_text_lines(pil_im, *, timeout: float = 1.8) -> list[str]:
    """Run local Windows OCR on an image and return non-empty text lines."""
    try:
        lines = _ocr_extract_lines(img=pil_im, timeout=timeout)
        return [str(ln.get("t") or "").strip() for ln in lines if str(ln.get("t") or "").strip()]
    except Exception:
        return []


def _read_file_local_ocr(file_or_img_path: str) -> list[str]:
    """Run local Windows OCR directly over a disk PDF/image path for read_disk_file and folder_qa."""
    try:
        ext_loc = os.path.splitext(file_or_img_path)[1].lower()
        if ext_loc in (".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"):
            lines = _ocr_extract_lines(file_path=file_or_img_path, timeout=5.0 if ext_loc == ".pdf" else 2.5)
        else:
            with Image.open(file_or_img_path) as im_loc:
                lines = _ocr_extract_lines(img=im_loc.copy(), timeout=2.5)
        return [str(ln.get("t") or "").strip() for ln in lines if str(ln.get("t") or "").strip()]
    except Exception:
        return []


def _collect_smart_snip_uia_boxes() -> list[dict]:
    """Collect visible UIA element bounding boxes in the active window/document for target snipping."""
    out: list[dict] = []
    seen: set[tuple[str, int, int, int, int]] = set()
    try:
        with auto.UIAutomationInitializerInThread():
            import uiautomation.uiautomation as _u

            root = _uia_root("active")
            if not root or not root.Exists(0, 0):
                return out
            doc = _browser_document_root(root)
            sr = doc if doc is not None else root
            raw_el = getattr(sr, "Element", None)
            if raw_el is None or not hasattr(raw_el, "FindAllBuildCache"):
                return out
            uia = _u._AutomationClient.instance().IUIAutomation
            ct_names = (
                "ImageControl",
                "HyperlinkControl",
                "ButtonControl",
                "TextControl",
                "ListItemControl",
                "DataItemControl",
                "GroupControl",
            )
            ct_ids = [getattr(_u.ControlType, t) for t in ct_names if hasattr(_u.ControlType, t)]
            if not ct_ids:
                return out
            cond_ct = uia.CreateOrConditionFromArray(
                [uia.CreatePropertyCondition(_u.PropertyId.ControlTypeProperty, cid) for cid in ct_ids]
            )
            cond = uia.CreateAndCondition(
                cond_ct,
                uia.CreatePropertyCondition(_u.PropertyId.IsOffscreenProperty, False),
            )
            cr = uia.CreateCacheRequest()
            cr.AddProperty(_u.PropertyId.NameProperty)
            cr.AddProperty(_u.PropertyId.ControlTypeProperty)
            cr.AddProperty(_u.PropertyId.BoundingRectangleProperty)
            arr = raw_el.FindAllBuildCache(4, cond, cr)
            n = min(int(arr.Length or 0), 1200) if arr else 0
            for i in range(n):
                try:
                    el = arr.GetElement(i)
                    rc = el.CachedBoundingRectangle
                    if not rc or (rc.right - rc.left) <= 4 or (rc.bottom - rc.top) <= 4:
                        continue
                    ct = _u.ControlTypeNames.get(el.CachedControlType, "").replace("Control", "")
                    nm = " ".join((el.CachedName or "").split())
                    if not nm and ct not in ("Image", "Hyperlink", "Group", "Custom"):
                        continue
                    box_t = (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
                    key = (ct, box_t[0] // 4, box_t[1] // 4, box_t[2] // 4, box_t[3] // 4)
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append({"name": nm, "type": ct, "box": box_t})
                except Exception:
                    continue
    except Exception:
        pass
    return out


def _infer_snip_params_from_utterance(mode: str, target: str, utterance: str) -> tuple[str, str]:
    """Safely fill missing target or thumbnail mode when user named an explicit thumbnail/card in utterance."""
    utt = " ".join(str(utterance or "").strip().split())
    utt_low = utt.lower()
    m_out = mode
    t_out = target
    wants_thumb = bool(re.search(r"\b(?:thumbnail|thumb|image|photo|pic|picture|poster|cover|avatar)\b", utt_low))
    if wants_thumb and m_out in ("auto", "card"):
        m_out = "thumbnail"
    if not t_out and utt_low:
        m = re.search(
            r"\b(?:crop|snip|cut|capture)\s+(?:out\s+)?(?:only\s+)?(?:the\s+)?(.+?)\s+(?:thumbnail|thumb|image|photo|pic|picture|card|poster|chart|video)\b",
            utt_low,
        )
        if m:
            cand = re.sub(r"^(?:this|that|my|the)\s+", "", m.group(1).strip(" ,.!?\"'")).strip()
            if cand and cand not in ("screen", "window", "page", "current", "whole", "entire", "full"):
                t_out = cand
    return m_out, t_out


def run_tool(name: str, args: dict) -> tuple[dict, str | None]:
    """Execute a desktop tool safely. Returns (response_dict, optional_jpeg_b64)."""
    global _LAST_SEARCH_CLICK_TS, _LAST_CLICKED_UI_TARGET, _LAST_SEARCH_TYPED, _LAST_SEARCH_TYPED_TS, _PREFERRED_BROWSER, _LAST_MEDIA_INTENT, _LAST_MEDIA_TOGGLE_TS, _LAST_MEDIA_TOGGLE_INTENT, _LAST_PAUSE_ACTION_TS, _LAST_PLAY_ACTION_TS, _LAST_WEB_TRANSITION_TS, _LAST_SCREENSHOT_PATH
    if name == "click_ui_element" and args.get("tag_id") is not None and not str(args.get("name") or "").strip():
        name = "click_tag"
    if name not in ("list_open_windows", "list_installed_apps", "list_ui_elements", "see_screen", "click_tag"):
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
    if name == "recall_screen_history":
        q_rec = str(args.get("query") or "").strip() or (_LAST_USER_UTTERANCE or "recent screen activity")
        t_ago = args.get("time_ago_minutes")
        w_min = args.get("window_minutes")
        app_f = str(args.get("app") or "").strip()
        reopen_f = bool(args.get("reopen", False))

        def _recall_open_url(u: str) -> dict:
            r_u, _ = run_tool("open_app", {"name": u})
            return r_u

        def _recall_focus_win(t: str) -> dict:
            r_w, _ = run_tool("focus_window", {"title": t})
            return r_w

        try:
            keys_rec = load_gemini_keys()
        except Exception:
            keys_rec = []
        models_rec = list(dict.fromkeys([_fast_model(), _planner_model()]))
        return screen_recall.recall_screen_history(
            query=q_rec,
            time_ago_minutes=float(t_ago) if t_ago is not None else None,
            window_minutes=float(w_min) if w_min is not None else None,
            app_filter=app_f,
            reopen=reopen_f,
            local_ocr_fn=_extract_ocr_text_lines,
            gemini_keys=keys_rec,
            model_names=models_rec,
            open_url_fn=_recall_open_url,
            focus_window_fn=_recall_focus_win,
        )
    if name == "xray_screen":
        q_xr = str(args.get("query") or "").strip() or (_LAST_USER_UTTERANCE or "")
        focus_xr = str(args.get("focus") or "").strip()
        try:
            keys_xr = load_gemini_keys()
        except Exception:
            keys_xr = []
        models_xr = list(dict.fromkeys([_planner_model(), _fast_model()]))
        return (
            screen_xray.xray_screen(
                query=q_xr,
                focus=focus_xr,
                local_ocr_fn=lambda im: _extract_ocr_text_lines(im, timeout=1.6),
                gemini_keys=keys_xr,
                gemini_models=models_xr,
                status_cb=_report_status,
                total_budget_secs=23.0,
                cancel_fn=lambda: bool(APP_EXIT.is_set() or TURN_ABORT.is_set()),
            ),
            None,
        )
    if name == "app_audio":
        return audio_mixer.run_app_audio(args), None
    if name == "smart_snip":
        snip_mode = str(args.get("mode") or "auto").strip().lower()
        snip_target = str(args.get("target") or "").strip()
        snip_box = args.get("box") if args.get("box") is not None else args.get("region")
        if not snip_box:
            snip_mode, snip_target = _infer_snip_params_from_utterance(
                snip_mode, snip_target, _LAST_USER_UTTERANCE
            )
        snip_folder = str(args.get("folder") or "").strip()
        snip_file = str(args.get("filename") or "").strip()
        snip_clip = bool(args.get("copy_clipboard", True))
        _report_status("Cropping region cleanly...")
        def _snip_ocr_lines(im):
            try:
                _ensure_ocr_worker(ready_timeout=3.5)
            except Exception:
                pass
            return _ocr_extract_lines(img=im, timeout=2.5)

        snip_res, snip_img = smart_snip.snip_region(
            mode=snip_mode,
            folder=snip_folder,
            filename=snip_file,
            copy_clipboard=snip_clip,
            target=snip_target,
            box=snip_box,
            uia_boxes_fn=_collect_smart_snip_uia_boxes,
            ocr_lines_fn=_snip_ocr_lines,
        )
        if not snip_res.get("ok"):
            return snip_res, None
        snipped_path = str(snip_res.get("path") or "")
        if snipped_path:
            globals()["_LAST_SCREENSHOT_PATH"] = (snipped_path, time.time())
            try:
                disk_assistant.invalidate_index()
            except Exception:
                pass
        dest_app = str(args.get("app") or args.get("destination") or "").strip()
        dest_contact = str(args.get("contact") or "").strip()
        if not dest_app and dest_contact:
            dest_app = "whatsapp"
        want_open = bool(args.get("open", False)) and not dest_app
        if want_open and snipped_path:
            op_snip = disk_assistant.open_file_on_disk(snipped_path)
            merged_op = dict(snip_res)
            if isinstance(op_snip, dict):
                merged_op["opened"] = bool(op_snip.get("ok"))
                merged_op["open_result"] = op_snip
                if not op_snip.get("ok"):
                    merged_op["ok"] = False
                    merged_op["error"] = op_snip.get("error", f"Could not open cropped image '{snipped_path}'.")
                else:
                    merged_op["next_step"] = (
                        f"Cropped image saved to '{snipped_path}' and opened cleanly on screen. "
                        "Confirm briefly in 2-5 words; do NOT call open_app or click_ui_element again."
                    )
            return merged_op, snip_img
        if dest_app:
            d_low = dest_app.lower()
            send_flag = bool(args.get("send", True))
            cap_txt = str(args.get("caption") or "").strip()
            _report_status(f"Sending crop to {dest_contact or dest_app}...")
            if d_low == "whatsapp":
                send_res, send_img = run_tool(
                    "send_file_whatsapp",
                    {
                        "path": snipped_path,
                        "contact": dest_contact,
                        "caption": cap_txt,
                        "send": send_flag,
                        "capture_screen": False,
                    },
                )
            else:
                paste_args = {
                    "path": snipped_path,
                    "caption": cap_txt,
                    "send": send_flag,
                    "capture_screen": False,
                }
                if dest_contact:
                    paste_args["contact"] = dest_contact
                if d_low != "active":
                    paste_args["app"] = dest_app
                send_res, send_img = run_tool("paste_disk_file", paste_args)
            merged = dict(snip_res)
            if isinstance(send_res, dict):
                merged["send_result"] = send_res
                merged["sent"] = bool(send_res.get("ok"))
                if not send_res.get("ok"):
                    merged["ok"] = False
                    merged["error"] = send_res.get("error", "Could not send snipped image.")
                    merged["snipped_path"] = snipped_path
            return merged, (send_img or snip_img)
        if snipped_path and isinstance(snip_res, dict):
            snip_res["next_step"] = (
                f"Saved cropped image to exact path: {snipped_path}. "
                f"If asked to open or view it, call open_app({{'name': {snipped_path!r}}}) verbatim — NEVER invent or modify the filename."
            )
        return snip_res, snip_img
    if name == "transform_and_send_file":
        fq_t = str(args.get("file_query") or "").strip()
        p_t = str(args.get("path") or "").strip()
        ft_t = str(args.get("file_type") or "").strip()
        tf_t = str(args.get("time_filter") or "").strip()
        fld_t = str(args.get("folder") or "").strip()
        tgt_fmt = str(args.get("target_format") or "").strip()
        max_kb_raw = args.get("max_kb")
        max_kb_v = float(max_kb_raw) if max_kb_raw is not None else None
        pages_v = str(args.get("pages") or "").strip()
        max_w_v = int(args["max_width"]) if args.get("max_width") is not None else None
        max_h_v = int(args["max_height"]) if args.get("max_height") is not None else None
        trim_v = bool(args.get("trim_margins", False))
        dest_v = str(args.get("destination") or "").strip()
        app_v = str(args.get("app") or "").strip()
        contact_v = str(args.get("contact") or "").strip()
        caption_v = str(args.get("caption") or "").strip()
        use_dlg_v = bool(args.get("open_dialog", False))
        do_send_v = bool(args.get("send", True))

        if p_t and os.path.isfile(p_t):
            src_best = {"path": p_t, "name": os.path.basename(p_t)}
        else:
            if not fq_t and not ft_t:
                return {"ok": False, "error": "Specify file_query, file_type, or path to transform."}, None
            dest_low_mode = (dest_v or app_v).lower()
            chooser_mode_t = "send_whatsapp" if ("whatsapp" in dest_low_mode or (contact_v and not dest_v and not app_v)) else "open"
            resolved_t = resolve_ambiguous_file_choice(fq_t, mode=chooser_mode_t) if (fq_t and not (tf_t or fld_t)) else None
            if resolved_t is not None:
                src_best = resolved_t[0]
            else:
                src_best, all_hits_t = disk_assistant.find_best_file(
                    query=fq_t, file_type=ft_t, time_filter=tf_t, folder=fld_t
                )
                if src_best is None and not all_hits_t and fld_t and not _folder_explicitly_mentioned(fld_t, _LAST_USER_UTTERANCE):
                    src_best, all_hits_t = disk_assistant.find_best_file(
                        query=fq_t, file_type=ft_t, time_filter=tf_t, folder=""
                    )
                if src_best is None:
                    if all_hits_t:
                        shown_t, numbered_t = _emit_file_chooser(
                            all_hits_t,
                            query=fq_t or ft_t or fld_t,
                            mode=chooser_mode_t,
                            contact=contact_v,
                            caption=caption_v,
                        )
                        return {
                            "ok": False,
                            "ambiguous": True,
                            "chooser_shown": shown_t,
                            "matches": numbered_t,
                            "error": f"Multiple files matched '{fq_t}'; interactive chooser shown so you can pick the exact file first.",
                        }, None
                    return {"ok": False, "error": f"File '{fq_t or ft_t}' not found in user folders."}, None

        src_path_t = str(src_best["path"])
        if disk_assistant.is_sensitive_file(src_path_t):
            return {"ok": False, "error": "Refused to transform or share a protected secret/key file."}, None

        tr_res = file_transform.transform_file(
            src_path_t,
            target_format=tgt_fmt,
            max_kb=max_kb_v,
            pages=pages_v,
            max_width=max_w_v,
            max_height=max_h_v,
            trim_margins=trim_v,
            invalidate_index_fn=disk_assistant.invalidate_index,
            status_cb=_report_status,
        )
        if not tr_res.get("ok"):
            _report_status("", clear=True)
            return tr_res, None

        out_path_t = str(tr_res["output_path"])
        dismiss_file_chooser(chosen_path=src_path_t)

        # Optional immediate send/upload step cleanly reusing fast clipboard/WhatsApp pipelines
        dest_clean = (dest_v or app_v).strip()
        dest_low = dest_clean.lower()
        wants_upload = bool(dest_clean or contact_v)
        if not wants_upload:
            _report_status(f"Done: {os.path.basename(out_path_t)} ({tr_res['after_kb']} KB)")
            return tr_res, None

        _tgt_lbl = contact_v or dest_clean or "active window"
        _report_status(f"Ready ({tr_res['after_kb']} KB) — sending to {_tgt_lbl}...")

        utt_low_t = (_LAST_USER_UTTERANCE or "").lower()
        other_chat_t = any(k in utt_low_t for k in _SPLIT_CHAT_APP_HINTS if k != "whatsapp")
        is_wa_dest = (
            dest_low == "whatsapp"
            or (
                not dest_clean
                and bool(contact_v)
                and not other_chat_t
                and (
                    _canonical_app_key(_active_window_title()) == "whatsapp"
                    or _find_app_window("whatsapp", exclude_browsers=True) is not None
                )
            )
        )
        if is_wa_dest:
            send_res = _fast_send_file_in_whatsapp(
                out_path_t,
                target_friend=contact_v,
                caption=caption_v,
                send=do_send_v,
                open_dialog=use_dlg_v,
            )
        else:
            tgt_app_arg = "" if dest_low in ("active", "current", "here") else dest_clean
            send_res = _fast_send_or_paste_file(
                out_path_t,
                target_friend=contact_v,
                caption=caption_v,
                send=do_send_v,
                open_dialog=use_dlg_v,
                target_app=tgt_app_arg,
            )

        merged_res = {
            **tr_res,
            **send_res,
            "transformed_path": out_path_t,
            "output_path": out_path_t,
            "before_kb": tr_res.get("before_kb", 0.0),
            "after_kb": tr_res.get("after_kb", 0.0),
            "saved_percent": tr_res.get("saved_percent", 0.0),
        }
        if send_res.get("ok"):
            return merged_res, capture_screen_jpeg_b64(grid=True)
        out_bn = os.path.basename(out_path_t)
        merged_res["error"] = (
            f"{send_res.get('error') or 'Could not upload converted file directly.'} "
            f"(File is already saved at '{out_path_t}' — click the page's Upload/Choose File button and select '{out_bn}' directly without re-converting.)"
        )
        som_t_img = capture_screen_jpeg_b64(grid=True, som=True)
        som_t_tags = get_som_tags_summary()
        if som_t_tags:
            merged_res["tags"] = som_t_tags
        return merged_res, som_t_img
    if name == "find_disk_files":
        from ui.hologram_view import parse_recent_hologram_intent

        q_f = str(args.get("query") or "")
        ft_f = str(args.get("file_type") or "")
        tf_f = str(args.get("time_filter") or "")
        fld_f = str(args.get("folder") or "")
        lim_f = int(args.get("limit") or 8)
        holo_args = parse_recent_hologram_intent(
            _LAST_USER_UTTERANCE,
            query=q_f,
            file_type=ft_f,
            time_filter=tf_f,
            folder=fld_f,
            limit=lim_f,
        )
        if holo_args is not None:
            return run_tool("hologram_files", holo_args)
        want_open = bool(args.get("open_first"))
        explicit_no_open = bool(re.search(r"\b(?:without\s+open(?:ing)?|don'?t\s+open|do\s+not\s+open)\b", _LAST_USER_UTTERANCE.lower()))
        if want_open and explicit_no_open:
            want_open = False
        if want_open or _turn_wants_open_file(_LAST_USER_UTTERANCE):
            resolved = resolve_ambiguous_file_choice(q_f, mode="open")
            if resolved is not None and not tf_f and not fld_f:
                chosen_item, _meta = resolved
                op_r = disk_assistant.open_file_on_disk(chosen_item["path"])
                if op_r.get("ok"):
                    dismiss_file_chooser(chosen_path=chosen_item["path"])
                op_r["file"] = chosen_item
                return op_r, None
        if want_open:
            best, all_hits = disk_assistant.find_best_file(
                query=q_f, file_type=ft_f, time_filter=tf_f, folder=fld_f
            )
            if best is not None:
                op_r = disk_assistant.open_file_on_disk(best["path"])
                if op_r.get("ok"):
                    dismiss_file_chooser(chosen_path=best["path"])
                op_r["matches_count"] = len(all_hits)
                op_r["file"] = best
                return op_r, None
            if all_hits:
                shown, numbered = _emit_file_chooser(
                    all_hits, query=q_f or ft_f or fld_f, mode="open"
                )
                return {
                    "ok": True,
                    "opened": False,
                    "ambiguous": True,
                    "chooser_shown": shown,
                    "matches": numbered,
                    "note": (
                        "Search SUCCEEDED and NO file was opened yet (opened=false). "
                        "An interactive numbered list [1..N] is displayed on screen. "
                        "Ask briefly which file/number the user wants — NEVER claim a file is opened until you call find_disk_files/open_app and get opened: true."
                    ),
                }, None
            return {"ok": False, "matches": [], "error": f"No matching local files found for '{q_f or ft_f}'."}, None
        hits = disk_assistant.search_files(
            query=q_f, file_type=ft_f, time_filter=tf_f, folder=fld_f, limit=lim_f
        )
        if len(hits) >= 2 and _turn_wants_open_file(_LAST_USER_UTTERANCE):
            shown, numbered = _emit_file_chooser(
                hits[:8], query=q_f or ft_f or fld_f, mode="open"
            )
            return {
                "ok": True,
                "count": len(numbered),
                "chooser_shown": shown,
                "matches": numbered,
                "note": "Multiple files matched and the clickable numbered chooser list is displayed on screen for the user.",
            }, None
        return {"ok": True, "count": len(hits), "matches": hits}, None
    if name == "read_disk_file":
        q_r = str(args.get("query") or "").strip()
        p_r = str(args.get("path") or "").strip()
        ft_r = str(args.get("file_type") or "").strip()
        tf_r = str(args.get("time_filter") or "").strip()
        fld_r = str(args.get("folder") or "").strip()
        question_r = str(args.get("question") or "").strip()

        def _do_read(fpath: str, item_meta: dict | None = None) -> dict:
            res_rd = disk_assistant.read_file_content(
                fpath,
                question=question_r,
                local_ocr_fn=_read_file_local_ocr,
            )
            if isinstance(res_rd, dict) and item_meta:
                res_rd.setdefault("file", item_meta)
            return res_rd

        if p_r and os.path.isfile(p_r):
            res_rd = _do_read(p_r)
            if res_rd.get("ok"):
                dismiss_file_chooser(chosen_path=p_r)
            return res_rd, None

        resolved_r = resolve_ambiguous_file_choice(q_r, mode="read") if not (tf_r or fld_r) else None
        if resolved_r is None and not (tf_r or fld_r):
            resolved_r = resolve_ambiguous_file_choice(q_r, mode="open")
        if resolved_r is not None:
            chosen_item, snap_meta = resolved_r
            if not question_r and isinstance(snap_meta, dict) and str(snap_meta.get("mode") or "") == "read":
                question_r = str(snap_meta.get("caption") or "").strip()
            res_rd = _do_read(chosen_item["path"], chosen_item)
            if res_rd.get("ok"):
                dismiss_file_chooser(chosen_path=chosen_item["path"])
            return res_rd, None

        best_r, hits_r = disk_assistant.find_best_file(
            query=q_r, file_type=ft_r, time_filter=tf_r, folder=fld_r
        )
        if best_r is not None:
            res_rd = _do_read(best_r["path"], best_r)
            if res_rd.get("ok"):
                dismiss_file_chooser(chosen_path=best_r["path"])
            res_rd["matches_count"] = len(hits_r)
            return res_rd, None
        if hits_r:
            shown_r, numbered_r = _emit_file_chooser(
                hits_r,
                query=q_r or ft_r or fld_r,
                mode="read",
                caption=question_r,
            )
            return {
                "ok": True,
                "read": False,
                "ambiguous": True,
                "chooser_shown": shown_r,
                "matches": numbered_r,
                "note": (
                    "Search SUCCEEDED and NO file has been read yet (read=false). "
                    "An interactive numbered list [1..N] is displayed on screen. "
                    "Ask briefly which file/number the user wants to read — NEVER invent contents before reading the chosen file."
                ),
            }, None
        return {"ok": False, "read": False, "error": f"No matching local files found for '{q_r or ft_r}'."}, None
    if name == "compare_disk_files":
        q_qa = str(args.get("question") or "").strip() or (_LAST_USER_UTTERANCE or "")
        files_qa = [str(f).strip() for f in (args.get("files") or []) if str(f).strip()]
        query_qa = str(args.get("query") or "").strip()
        ft_qa = str(args.get("file_type") or "").strip()
        fld_qa = str(args.get("folder") or "").strip()
        tf_qa = str(args.get("time_filter") or "").strip()
        mode_qa = str(args.get("mode") or "auto").strip().lower()
        max_f_raw = args.get("max_files")
        max_f_qa = int(max_f_raw) if max_f_raw is not None else 6
        try:
            keys_qa = load_gemini_keys()
        except Exception:
            keys_qa = []
        models_qa = list(dict.fromkeys([_fast_model(), _planner_model()]))
        return (
            folder_qa.answer_multi_doc(
                question=q_qa,
                files=files_qa or None,
                query=query_qa,
                file_type=ft_qa,
                folder=fld_qa,
                time_filter=tf_qa,
                mode=mode_qa,
                max_files=max_f_qa,
                local_ocr_fn=_read_file_local_ocr,
                gemini_keys=keys_qa,
                gemini_models=models_qa,
                status_cb=_report_status,
                cancel_fn=lambda: bool(APP_EXIT.is_set() or TURN_ABORT.is_set()),
            ),
            None,
        )
    if name == "smart_write":
        sw_inst = str(args.get("instruction") or "").strip()
        sw_text = str(args.get("text") or "")
        sw_source = str(args.get("source") or "auto").strip().lower()
        sw_mode = str(args.get("mode") or "auto").strip().lower()
        sw_tone = str(args.get("tone") or "").strip()
        sw_dest = str(args.get("destination") or "active").strip().lower()
        sw_replace = args.get("replace")
        sw_screen = bool(args.get("include_screen", False))
        try:
            keys_sw = load_gemini_keys()
        except Exception:
            keys_sw = []
        models_sw = list(dict.fromkeys([_planner_model(), _fast_model()]))

        def _sw_wv2_focused() -> bool:
            try:
                fc_sw = auto.GetFocusedControl()
                if not fc_sw or not _is_wv2_focus_bridge(fc_sw):
                    return False
                fg_sw = int(_active_window_hwnd() or 0)
                wv2_sw = _WV2_LAST_FOCUS
                return bool(
                    wv2_sw
                    and fg_sw
                    and wv2_sw[0] == fg_sw
                    and (time.monotonic() - wv2_sw[2]) < 120.0
                    and wv2_sw[1] != "search"
                )
            except Exception:
                return False

        return (
            smart_writer.smart_write(
                instruction=sw_inst,
                text=sw_text,
                source=sw_source,
                mode=sw_mode,
                tone=sw_tone,
                destination=sw_dest,
                replace=bool(sw_replace) if sw_replace is not None else None,
                include_screen=sw_screen,
                active_title_fn=_active_window_title,
                wv2_focus_fn=_sw_wv2_focused,
                capture_screen_fn=lambda: capture_screen_jpeg_b64(grid=False),
                gemini_keys=keys_sw,
                gemini_models=models_sw,
                status_cb=_report_status,
                cancel_fn=lambda: bool(APP_EXIT.is_set() or TURN_ABORT.is_set()),
            ),
            None,
        )
    if name == "memory_vault":
        try:
            keys_mv = load_gemini_keys()
        except Exception:
            keys_mv = []
        models_mv = list(dict.fromkeys([_fast_model(), _planner_model()]))
        return (
            memory_graph.run_memory_vault(
                args,
                gemini_keys=keys_mv,
                gemini_models=models_mv,
                status_cb=_report_status,
            ),
            None,
        )
    if name == "hand_gestures":
        return (
            hand_gestures.run_hand_gestures_tool(
                args,
                run_tool_fn=run_tool,
                status_cb=_report_status,
                active_title_fn=_active_window_title,
                toggle_mic_fn=_GESTURE_TOGGLE_MIC_CB,
                app_exit_event=APP_EXIT,
            ),
            None,
        )
    if name == "create_document":
        dm_inst = str(args.get("instruction") or "").strip() or (_LAST_USER_UTTERANCE or "")
        dm_fmt = str(args.get("format_type") or "auto").strip().lower()
        dm_src = str(args.get("source") or "auto").strip().lower()
        dm_sq = str(args.get("source_query") or "").strip()
        dm_sp = str(args.get("source_path") or "").strip()
        dm_files = [str(f).strip() for f in (args.get("files") or []) if str(f).strip()]
        dm_fld = str(args.get("folder") or "").strip()
        dm_tf = str(args.get("time_filter") or "").strip()
        dm_screen = bool(args.get("include_screen", False))
        dm_web = bool(args.get("use_web_search", False))
        dm_title = str(args.get("title") or "").strip()
        dm_theme = str(args.get("theme") or "auto").strip()
        dm_sc_raw = args.get("slide_count")
        try:
            dm_sc = int(dm_sc_raw) if dm_sc_raw is not None else None
        except Exception:
            dm_sc = None
        dm_tone = str(args.get("tone") or "").strip()
        dm_outdir = str(args.get("output_dir") or "").strip()
        dm_send_to = str(args.get("send_to") or "").strip()
        dm_app = str(args.get("app") or "").strip()
        dm_open_raw = args.get("open_file")
        dm_open = bool(dm_open_raw) if dm_open_raw is not None else (not bool(dm_send_to or dm_app))

        if not dm_sp and dm_sq and not (dm_tf or dm_fld):
            resolved_dm = resolve_ambiguous_file_choice(dm_sq, mode="read") or resolve_ambiguous_file_choice(dm_sq, mode="open")
            if resolved_dm is not None:
                dm_sp = str(resolved_dm[0].get("path") or "")

        try:
            keys_dm = load_gemini_keys()
        except Exception:
            keys_dm = []
        models_dm = list(dict.fromkeys([_fast_model(), _planner_model()]))

        def _dm_screen_ocr() -> list[str]:
            try:
                im_dm = ImageGrab.grab()
                lines_dm = _ocr_extract_lines(img=im_dm, timeout=2.5)
                return [str(ln.get("t") or "").strip() for ln in lines_dm if str(ln.get("t") or "").strip()]
            except Exception:
                return []

        def _dm_status_cb(msg: str, persist: bool = False) -> None:
            if msg:
                _report_status(msg, persist=persist)
            else:
                _report_status("", clear=True)

        res_dm = doc_maker.create_document(
            instruction=dm_inst,
            format_type=dm_fmt,
            source=dm_src,
            source_query=dm_sq,
            source_path=dm_sp,
            files=dm_files or None,
            folder=dm_fld,
            time_filter=dm_tf,
            include_screen=dm_screen,
            use_web_search=dm_web,
            title=dm_title,
            theme=dm_theme,
            slide_count=dm_sc,
            tone=dm_tone,
            output_dir=dm_outdir,
            local_ocr_fn=_read_file_local_ocr,
            screen_ocr_fn=_dm_screen_ocr,
            capture_screen_fn=lambda: capture_screen_jpeg_b64(grid=False),
            gemini_keys=keys_dm,
            gemini_models=models_dm,
            open_file=dm_open,
            status_cb=_dm_status_cb,
            cancel_fn=_tool_cancelled,
        )
        if not res_dm.get("ok") and res_dm.get("ambiguous") and res_dm.get("matches"):
            shown_dm, numbered_dm = _emit_file_chooser(
                res_dm["matches"],
                query=dm_sq or dm_fld,
                mode="read",
            )
            return {
                "ok": False,
                "ambiguous": True,
                "chooser_shown": shown_dm,
                "matches": numbered_dm,
                "error": f"Multiple source files matched '{dm_sq or dm_fld}'; numbered chooser [1..N] shown on screen.",
            }, None
        if res_dm.get("ok") and res_dm.get("path"):
            dismiss_file_chooser(chosen_path=res_dm["path"])
            if dm_send_to:
                send_res = _fast_send_file_in_whatsapp(res_dm["path"], target_friend=dm_send_to, send=True)
                res_dm["shared"] = send_res
            elif dm_app:
                paste_res = _fast_send_or_paste_file(res_dm["path"], target_app=dm_app, send=True)
                res_dm["shared"] = paste_res
            if dm_open or dm_send_to or dm_app:
                return res_dm, capture_screen_jpeg_b64(grid=False)
        return res_dm, None
    if name == "hologram_files":
        act_h = str(args.get("action") or "show").strip().lower()
        if act_h in ("close", "hide"):
            return {"ok": True, "action": "close", "hologram_shown": _emit_hologram_view({"action": "close"})}, None
        if act_h in ("next", "prev", "spin_next", "spin_prev"):
            norm_act = "prev" if "prev" in act_h else "next"
            return {"ok": True, "action": norm_act, "hologram_shown": _emit_hologram_view({"action": norm_act})}, None
        if act_h == "focus":
            try:
                idx_h = max(1, int(args.get("index") or 1))
            except Exception:
                idx_h = 1
            return {"ok": True, "action": "focus", "index": idx_h, "hologram_shown": _emit_hologram_view({"action": "focus", "index": idx_h})}, None

        from ui.hologram_view import load_recent_hologram_files

        hq = str(args.get("query") or "").strip()
        hft = str(args.get("file_type") or "").strip()
        htf = str(args.get("time_filter") or "recent").strip()
        hfld = str(args.get("folder") or "").strip()
        try:
            hlim = max(1, min(8, int(args.get("limit") or 8)))
        except Exception:
            hlim = 8
        hits_h = load_recent_hologram_files(query=hq, file_type=hft, time_filter=htf, folder=hfld, limit=hlim)
        if not hits_h:
            return {"ok": False, "count": 0, "matches": [], "error": f"No recent files found for '{hq or hft or hfld or 'recent'}'."}, None
        shown_h = _emit_hologram_view({
            "action": "show",
            "query": hq,
            "file_type": hft,
            "time_filter": htf,
            "folder": hfld,
            "matches": [dict(x) for x in hits_h],
        })
        numbered_h = [{"choice": i, "name": x.get("name"), "path": x.get("path"), "ext": x.get("ext")} for i, x in enumerate(hits_h, 1)]
        return {
            "ok": True,
            "action": "show",
            "count": len(numbered_h),
            "hologram_shown": shown_h,
            "matches": numbered_h,
            "note": "Hologram File View is open on screen. Do NOT open files automatically unless the user clicks a card or asks for a specific number.",
        }, None
    if name == "reminder":
        def _rem_ctx_url() -> str:
            try:
                return screen_recall._read_foreground_browser_url(_active_window_hwnd(), _active_window_title())
            except Exception:
                return ""

        return (
            reminders.run_reminder_tool(
                args,
                context_title_fn=_active_window_title,
                context_url_fn=_rem_ctx_url,
                status_cb=_report_status,
            ),
            None,
        )
    if name == "organize_downloads":
        res_org = disk_assistant.organize_downloads(
            action=str(args.get("action") or "preview"),
            confirm=bool(args.get("confirm", False)),
            categories=list(args.get("categories") or []) or None,
        )
        return res_org, None
    if name in ("send_file_whatsapp", "paste_disk_file"):
        is_wa_tool = name == "send_file_whatsapp"
        fq = str(args.get("file_query") or "").strip()
        p_arg = str(args.get("path") or "").strip()
        contact = str(args.get("contact") or "").strip()
        app_arg = str(args.get("app") or "").strip()
        caption = str(args.get("caption") or "").strip()
        ft_w = str(args.get("file_type") or "").strip()
        tf_w = str(args.get("time_filter") or "").strip()
        fld_w = str(args.get("folder") or "").strip()
        do_send = bool(args.get("send", True))
        use_dlg = bool(args.get("open_dialog", False))
        cap_scr = bool(args.get("capture_screen", False))
        chooser_mode = "send_whatsapp" if is_wa_tool else "paste_file"

        if cap_scr:
            cap_res = system_controls.run_system_control({"action": "screenshot", "folder": "pictures"})
            cap_path = str(cap_res.get("path") or "")
            if not (cap_res.get("ok") and cap_path and os.path.isfile(cap_path)):
                return {"ok": False, "error": str(cap_res.get("error") or "Failed to capture live screenshot before sending.")}, None
            _LAST_SCREENSHOT_PATH = (cap_path, time.time())
            best = {"path": cap_path, "name": os.path.basename(cap_path)}
        elif p_arg and os.path.isfile(p_arg):
            best = {"path": p_arg}
        else:
            if not fq and not ft_w:
                return {"ok": False, "error": "Specify file_query/file_type/path or set capture_screen=true."}, None
            resolved_w = resolve_ambiguous_file_choice(fq, mode=chooser_mode) if (fq and not (tf_w or fld_w)) else None
            if resolved_w is not None:
                best = resolved_w[0]
            else:
                best, all_hits = disk_assistant.find_best_file(
                    query=fq, file_type=ft_w, time_filter=tf_w, folder=fld_w
                )
                if best is None and not all_hits and fld_w and not _folder_explicitly_mentioned(fld_w, _LAST_USER_UTTERANCE):
                    best, all_hits = disk_assistant.find_best_file(
                        query=fq, file_type=ft_w, time_filter=tf_w, folder=""
                    )
                if best is None:
                    if all_hits:
                        shown, numbered = _emit_file_chooser(
                            all_hits,
                            query=fq or ft_w or fld_w,
                            mode=chooser_mode,
                            contact=contact,
                            caption=caption,
                        )
                        return {
                            "ok": False,
                            "ambiguous": True,
                            "chooser_shown": shown,
                            "matches": numbered,
                            "error": f"Multiple files matched '{fq}'; interactive chooser shown on screen so the user can click or say which one to send.",
                        }, None
                    err_pay: dict[str, Any] = {
                        "ok": False,
                        "error": f"File '{fq or ft_w}' not found in user folders.",
                    }
                    if ft_w.lower() in ("", "image", "screenshot", "png", "jpg"):
                        recent_shots = _find_recent_screenshots(max_age_secs=1800.0, limit=5)
                        if recent_shots:
                            err_pay["recent_screenshots"] = recent_shots
                            err_pay["error"] = (
                                f"File '{fq or ft_w}' not found in user folders. "
                                "Recent screenshots are listed in 'recent_screenshots' — pass path=... if one matches, or set capture_screen=true to capture the live screen."
                            )
                    return err_pay, None
        if is_wa_tool:
            res_send = _fast_send_file_in_whatsapp(
                best["path"],
                target_friend=contact,
                caption=caption,
                send=do_send,
                open_dialog=use_dlg,
            )
        else:
            res_send = _fast_send_or_paste_file(
                best["path"],
                target_friend=contact,
                caption=caption,
                send=do_send,
                open_dialog=use_dlg,
                target_app=app_arg,
            )
        if res_send.get("ok"):
            dismiss_file_chooser(chosen_path=best["path"])
            return res_send, capture_screen_jpeg_b64(grid=True)
        if cap_scr and isinstance(res_send, dict) and best.get("path"):
            res_send["captured_path"] = best["path"]
            res_send["capture_saved"] = True
            res_send["error"] = (
                f"{res_send.get('error') or 'Send failed.'} "
                f"NOTE: Screenshot was already saved at path={best['path']!r} — if retrying after fixing/opening the destination app or chat, pass path={best['path']!r} and do NOT set capture_screen=true again."
            )
        som_err_img = capture_screen_jpeg_b64(grid=True, som=True)
        som_err_tags = get_som_tags_summary()
        if som_err_tags and isinstance(res_send, dict):
            res_send["tags"] = som_err_tags
        return res_send, som_err_img
    if name == "delete_chat_message":
        res_del = _delete_chat_message_fast(
            message_query=str(args.get("message_query") or "").strip(),
            contact=str(args.get("contact") or "").strip(),
            for_everyone=bool(args.get("for_everyone", True)),
        )
        return res_del, capture_screen_jpeg_b64(grid=True) if not res_del.get("ok") else None
    if name == "system_control":
        mismatch_err = _check_system_control_intent_mismatch(
            str(args.get("action") or ""),
            _LAST_USER_UTTERANCE,
        )
        if mismatch_err is not None:
            return mismatch_err, None
        sc_res = system_controls.run_system_control(args)
        if sc_res.get("ok") and str(sc_res.get("action") or "") == "screenshot" and sc_res.get("path"):
            _LAST_SCREENSHOT_PATH = (str(sc_res["path"]), time.time())
            sc_res = {
                **sc_res,
                "note": f"Saved to {sc_res['path']}. To share/send this screenshot next, pass path={sc_res['path']!r} to send_file_whatsapp or paste_disk_file.",
            }
        return sc_res, None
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
        is_date_q = bool(
            q_low_arg in ("mon", "tue", "wed", "thu", "fri", "sat", "sun", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
            or (q_low_arg.isdigit() and 1 <= int(q_low_arg) <= 31)
            or re.fullmatch(r"(?:[a-z]{3,9}\s+\d{1,2}|\d{1,2}\s+[a-z]{3,9})", q_low_arg)
        )
        skip_query_ocr = q_low_arg in ("search", "close", "pause", "play", "resume", "fullscreen", "full screen", "audio", "mute", "unmute", "volume")
        whole_pat_lu = rf"(?<![a-z0-9]){re.escape(q_low_arg)}(?![a-z0-9])" if q_low_arg else ""
        has_whole_tok = (
            any(re.search(whole_pat_lu, str(it.get("name") or "").lower()) for it in items)
            if (query and items and whole_pat_lu)
            else False
        )
        need_rich_fallback = bool(
            query
            and scope == "active"
            and not skip_query_ocr
            and (not items or ((is_date_q or len(q_low_arg) <= 3 or _is_seat_code_query(query)) and not has_whole_tok))
        )
        if need_rich_fallback:
            extra_items: list[dict] = []
            if _is_seat_code_query(query):
                extra_items = _find_row_seat_match(query, scope="active")
                if extra_items:
                    via = extra_items[0].get("via", "row_seat")
            if not extra_items and len(re.findall(r"[a-z0-9]+", q_low_arg)) >= 2:
                extra_items = _find_colocated_ui_pair(query, scope="active")
                if extra_items:
                    via = "spatial_pair"
            if not extra_items and (is_date_q or len(q_low_arg) <= 3 or not items):
                extra_items = _find_text_or_ocr_anchors(query, scope="active")[:40]
                if extra_items:
                    via = "text_or_ocr"
            if extra_items:
                items = extra_items
        if is_date_q and items and whole_pat_lu:
            exact_date_items = [it for it in items if re.search(whole_pat_lu, str(it.get("name") or "").lower())]
            if exact_date_items:
                items = exact_date_items
        if is_date_q and items and scope == "active":
            sp_nodes = _collect_spatial_ui_nodes(scope="active")
            for it in items:
                if str(it.get("name") or "").strip().lower() == q_low_arg:
                    companion = [
                        n for n in sp_nodes
                        if abs(n["cx"] - it["cx"]) <= 45 and 8 <= abs(n["cy"] - it["cy"]) <= 95
                        and n["name"].strip().lower() != q_low_arg
                    ]
                    if companion:
                        items_combo = sorted(companion[:2] + [{"name": it["name"], "cy": it["cy"]}], key=lambda n: n["cy"])
                        it["name"] = " ".join(str(c["name"]).strip() for c in items_combo)
        has_whole_after = (
            any(re.search(whole_pat_lu, str(it.get("name") or "").lower()) for it in items)
            if (is_date_q and items and whole_pat_lu)
            else bool(items)
        )
        res = {
            "ok": True,
            "scope": scope,
            "query": query,
            "active_window": _active_window_title(),
            "count": len(items),
            "elements": _format_ui_items(items),
        }
        if via != "uia":
            res["via"] = via
        img_lu = None
        if is_date_q and scope == "active":
            if not items or not has_whole_after:
                img_lu = capture_screen_jpeg_b64(grid=True, som=True)
                som_lu = get_som_tags_summary()
                if som_lu:
                    res["tags"] = som_lu
                res["hint"] = (
                    f"No exact visible date element matched '{query}'. Inspect the attached annotated screenshot/tags (or press ['home'] / scroll up to reach top date strip) and call click_ui_element with the combined weekday + day (e.g. 'SUN 03') or click_tag — "
                    "NEVER pick a time/slot on Today/default date if the requested date is not selected yet."
                )
            else:
                res["hint"] = (
                    "If switching calendar dates, click the matching combined date element via click_ui_element (or its coordinates) BEFORE selecting any time/slot."
                )
        if not query and scope == "active" and len(items) < 28:
            try:
                vis_txt = _collect_screen_text(max_items=40)
                if vis_txt:
                    res["visible_text"] = vis_txt
                is_br_doc = False
                with auto.UIAutomationInitializerInThread():
                    r_chk = _uia_root("active")
                    is_br_doc = bool(r_chk and r_chk.Exists(0, 0) and _browser_document_root(r_chk) is not None)
                sh_cur = pyautogui.size()[1]
                body_items = [it for it in items if int(it.get("cy") or 0) >= int(sh_cur * 0.28)]
                if is_br_doc and len(body_items) <= 4:
                    res["canvas_layout"] = True
                    c_rows_lu = _extract_canvas_seat_rows() if _detect_canvas_seat_map_ready() else []
                    if c_rows_lu:
                        res["canvas_seat_rows"] = c_rows_lu
                    res["hint"] = (
                        "This page appears to render its interactive layout visually (e.g. a <canvas> seat map or diagram) without clickable UIA body controls. "
                        "Inspect the red row `y=...` pointers on the screenshot and `canvas_seat_rows` (if present), then call click_screen(x, y) — do NOT repeat list_ui_elements."
                    )
            except Exception:
                pass
        return res, img_lu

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
        if is_wa and target == "chats":
            low_u_ch = _LAST_USER_UTTERANCE.lower()
            if (
                ("chats tab" not in low_u_ch and "main chats" not in low_u_ch)
                and re.search(r"\b(?:my\s+(?:chat|number|self|own\s+(?:chat|number))|naa\s+(?:chat|number)|to\s+myself|self\s+chat)\b", low_u_ch)
            ):
                return {
                    "ok": False,
                    "error": (
                        "Do NOT click the 'Chats' tab when the user asked to open their own conversation ('You'). "
                        "Search 'You' in 'Search or start a new chat' and click the '(You)' / phone-number self-chat row instead."
                    ),
                }, capture_screen_jpeg_b64(grid=True)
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
        near_q = str(args.get("near") or "").strip()
        allow_siv = (
            scope == "active"
            and not is_spotify
            and not near_q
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
            def _find_ui_once():
                try:
                    return _find_ui_elements_by_name(
                        target, scope=scope, allow_fuzzy=allow_fuzzy_find, allow_scroll_into_view=allow_siv
                    )
                except TypeError:
                    try:
                        return _find_ui_elements_by_name(target, scope=scope, allow_fuzzy=allow_fuzzy_find)
                    except TypeError:
                        return _find_ui_elements_by_name(target, scope=scope)

            candidates = _find_ui_once()
            if (
                not candidates
                and scope == "active"
                and not is_spotify
                and not is_split_chat
                and target not in _BROWSER_CHROME_NAMES
                and target not in _NON_ITEM_CHROME_TARGETS
                and bool(_window_browser_key(win_title_before))
                and (
                    _is_transactional_button_target(target)
                    or (time.monotonic() - _LAST_WEB_TRANSITION_TS) < 4.5
                )
            ):
                try:
                    has_active_root = _uia_root("active") is not None
                except Exception:
                    has_active_root = False
                if has_active_root:
                    dl_retry = time.monotonic() + 0.95
                    while not candidates and time.monotonic() < dl_retry:
                        if _abort_wait(0.18):
                            break
                        candidates = _find_ui_once()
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
                if not matching_edits and is_split_chat:
                    matching_edits = _find_search_edit(scope=scope, split_sidebar=True)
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
                    rail_cut = int(sw_f * 0.055)
                    if target == "you":
                        self_hits = [
                            c for c in non_echo
                            if c["cx"] >= rail_cut
                            and re.search(r"(?:^you\b|\(you\)(?:\s|$))", c["name"].strip().lower())
                            and "groups in common" not in c["name"].lower()
                        ]
                        if self_hits:
                            non_echo = self_hits
                        else:
                            # Never fall back to clicking the far-left rail Profile icon named 'You'
                            non_rail_you = [c for c in non_echo if c["cx"] >= rail_cut]
                            if non_rail_you:
                                non_echo = non_rail_you
                            elif any(c["cx"] < rail_cut for c in non_echo):
                                non_echo = []
                    chat_col_hits = [
                        c for c in non_echo
                        if rail_cut <= c["cx"] < int(sw_f * 0.48) and c["cy"] >= int(sh_f * 0.20)
                    ]
                    if chat_col_hits:
                        candidates = chat_col_hits
                    else:
                        sidebar_hits = [
                            c for c in non_echo
                            if (rail_cut if target == "you" else 0) < c["cx"] < int(sw_f * 0.48)
                            and c["cy"] >= int(sh_f * 0.20)
                        ]
                        if sidebar_hits:
                            candidates = sidebar_hits
                        else:
                            candidates = [
                                c for c in non_echo
                                if not (0 < c["cx"] < int(sw_f * 0.48) and c["cy"] < int(sh_f * 0.20))
                                and not (target == "you" and c["cx"] < rail_cut)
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
            has_direct_play_cand = any(
                h["type"] == "Button"
                and h["name"].lower().startswith(("play ", "play\xa0"))
                and _spotify_tokens_match(play_query_target, h["name"])
                for h in candidates
            )
            valid_play = (
                [
                    h for h in candidates
                    if h["name"].lower().startswith(("play ", "play\xa0"))
                    and _spotify_tokens_match(play_query_target, h["name"])
                ]
                if (not recent_sp_query or has_direct_play_cand)
                else []
            )
            if not valid_play and target != f"play {play_query_target}":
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
            non_shuffle = [
                c for c in candidates
                if "shuffle" not in c["name"].lower()
                and not c["name"].lower().startswith("now playing")
            ]
            if is_spotify and "now playing" not in target:
                play_ctrls = [c for c in non_shuffle if c["type"] in ("Button", "DataItem", "ListItem", "TableItem")]
                if play_ctrls:
                    non_shuffle = play_ctrls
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
        _u_low_media = (_LAST_USER_UTTERANCE or "").lower()
        _utt_wants_resume_only = bool(
            _u_low_media
            and re.search(r"\b(?:resum\w*|resuem|unpaus\w*|continu\w*)\b|\b(?:play)\b", _u_low_media)
            and not re.search(r"\b(?:pause|stop|hold|freeze)\b", _u_low_media)
        )
        if is_pause_req and _utt_wants_resume_only:
            return (
                {
                    "ok": False,
                    "wrong_media_action": True,
                    "error": (
                        f"Target '{args.get('name') or target}' is a Pause control, but the user asked to resume/play — "
                        "call click_ui_element({'name': 'Play'}) (or 'Play <song>' on Spotify) instead."
                    ),
                },
                capture_screen_jpeg_b64(grid=True),
            )
        _sp_has_ordinal = bool(re.search(r"\b(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th)\b|#\s*\d", _u_low_media))
        _sp_wants_current_play = bool(
            _utt_wants_resume_only
            and (
                not _LAST_SEARCH_TYPED
                or not _extract_requested_song_query(_u_low_media)
                or bool(re.search(r"\b(?:current|resum\w*|resuem|unpaus\w*|continu\w*|play\s+(?:it|this|that))\b", _u_low_media))
            )
        )
        if is_spotify and scope == "active" and is_play_req and target in ("play", "play video", "play reel", "resume", "unpause") and _sp_wants_current_play and not _sp_has_ordinal:
            p_sp_bar, r_sp_bar = _inspect_player_play_pause(scope=scope)
            if r_sp_bar is not None:
                candidates = [r_sp_bar]
                args = {k: v for k, v in args.items() if k != "index"}
            elif p_sp_bar is not None:
                return (
                    {
                        "ok": True,
                        "already_playing": True,
                        "note": "Spotify is already playing (Pause button is visible on the bottom player bar).",
                    },
                    capture_screen_jpeg_b64(grid=True),
                )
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
                is_fs_now = _is_browser_fullscreen(scope=scope)
                has_player_controls = bool(
                    is_fs_now
                    or _find_any_ui_elements(
                        ("fullscreen", "full screen", "exit full screen", "exit fullscreen", "mute", "unmute", "pause", "seek", "progress"),
                        scope=scope,
                        pref_types=("Button", "Slider", "MenuItem", "ToggleButton"),
                    )
                )
                if has_player_controls:
                    v_hits = _find_video_click_target(scope=scope)
                    if v_hits:
                        candidates = v_hits
                        via_video = True
            if not candidates and is_play_req and not is_spotify:
                _pr_pat = re.compile(r"^(?:[▶►▸▷>\|•·\-]+\s*)?(?:play|resume)$")
                _pr_queries = [target] + ([q for q in ("resume", "play") if q != target] if target in ("play", "resume") else ["play", "resume"])
                play_ocr: list[dict] = []
                for _pq in _pr_queries:
                    play_ocr = [
                        c for c in _find_text_or_ocr_anchors(_pq, scope=scope)
                        if _pr_pat.fullmatch(c["name"].strip().lower())
                    ]
                    if not play_ocr:
                        play_ocr = [
                            c for c in _find_ocr_matches(_pq)
                            if _pr_pat.fullmatch(c["name"].strip().lower())
                        ]
                    if play_ocr:
                        break
                if play_ocr:
                    candidates = [min(play_ocr, key=lambda c: (c["cy"], c["cx"]))]
                    via_ocr = True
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
            or target.startswith(("message...", "what do you want"))
        )
        skip_ocr_target = (
            is_pause_req
            or is_play_req
            or is_close_req
            or is_fullscreen_req
            or is_audio_req
            or is_input_target
            or (is_spotify and target.startswith(("play ", "play\xa0")))
            or target in _BROWSER_CHROME_NAMES
            or target in (
                "search", "search box", "search bar", "attach", "attach file", "new chat",
                "x", "✕", "×", "✖", "dislike", "like this", "like this video", "subscribe",
                "captions", "subtitles", "autoplay", "next video", "previous video", "audio & subtitles",
            )
        )
        if scope == "active" and target in ("search", "search bar", "search box", "search input"):
            if not candidates or all(c["type"] not in ("Edit", "ComboBox") for c in candidates):
                se_cands = _find_search_edit(scope=scope, split_sidebar=is_wa or is_split_chat)
                if se_cands:
                    candidates = se_cands
        if not candidates and scope == "active" and not skip_ocr_target:
            ocr_hits = []
            if _is_seat_code_query(target):
                ocr_hits = _find_row_seat_match(target, scope=scope)
            if not ocr_hits and len(re.findall(r"[0-9]+[a-z]+|[a-z]+|[0-9]+", target)) >= 2:
                ocr_hits = _find_colocated_ui_pair(target, scope=scope)
            if not ocr_hits:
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

        near_matched_name = ""
        scrolled_near_into_view = False

        def _filter_near_band(cands_in: list[dict], anchors_in: list[dict]) -> list[dict]:
            if not cands_in or not anchors_in:
                return []
            band_pairs = [
                (abs(c["cy"] - a["cy"]), c, a)
                for c in cands_in
                for a in anchors_in
                if abs(c["cy"] - a["cy"]) <= 185
            ]
            if not band_pairs:
                return []
            best_d = min(p[0] for p in band_pairs)
            lim_d = min(185, best_d + 80)
            row_ok: list[dict] = []
            seen_rk: set[tuple[str, int, int]] = set()
            for c in cands_in:
                if min(abs(c["cy"] - a["cy"]) for a in anchors_in) <= lim_d:
                    rk = (c["name"].lower(), c["cx"] // 4, c["cy"] // 4)
                    if rk not in seen_rk:
                        seen_rk.add(rk)
                        row_ok.append(c)
            if not row_ok:
                return []
            row_ok = _sort_ui_reading_order(row_ok)
            best_ay = min((a["cy"] for a in anchors_in), key=lambda ay: min(abs(c["cy"] - ay) for c in row_ok))
            if len(row_ok) > 1:
                row_ok.sort(key=lambda c: (abs(c["cy"] - best_ay), c["cx"]))
                first_y = row_ok[0]["cy"]
                same_y = [c for c in row_ok if abs(c["cy"] - first_y) <= 28]
                if len(same_y) == 1:
                    row_ok = same_y
            return row_ok

        if near_q and scope == "active":
            from difflib import SequenceMatcher as _SM_nq

            _GENERIC_ANCHOR_NOISE = frozenset({
                "cinema", "cinemas", "theatre", "theatres", "theater", "theaters",
                "multiplex", "mall", "imax", "screen", "screens", "plaza", "hall",
                "center", "centre", "laser", "dolby", "atmos", "barco", "4k", "3d",
            })
            _nq_toks = [tk for tk in re.findall(r"[a-z0-9]+", near_q.lower()) if len(tk) >= 2]
            _nq_dist_toks = [tk for tk in _nq_toks if tk not in _GENERIC_ANCHOR_NOISE] or list(_nq_toks)
            _nq_key_tok = max(_nq_dist_toks, key=len) if _nq_dist_toks else ""
            _nq_find_short = " ".join(_nq_dist_toks[:2]) if len(_nq_dist_toks) >= 2 else (_nq_dist_toks[0] if _nq_dist_toks else near_q)

            def _anchor_matches_fuzzy(lbl_text: str) -> bool:
                if not _nq_dist_toks:
                    return False
                low_l = str(lbl_text or "").lower()
                words_l = re.findall(r"[a-z0-9]+", low_l)[:12]
                if not words_l:
                    return False
                def _tok_ok(tk: str) -> bool:
                    if len(tk) <= 3:
                        return tk in words_l
                    return (tk in low_l) or any(_SM_nq(None, tk, w).ratio() >= 0.78 for w in words_l if len(w) >= 3)
                # Preserve lead brand token; require full match for <=2 distinctive tokens and N-1 for 3+.
                if not _tok_ok(_nq_dist_toks[0]):
                    return False
                hits_cnt = sum(1 for tk in _nq_dist_toks if _tok_ok(tk))
                req_hits = len(_nq_dist_toks) if len(_nq_dist_toks) <= 2 else max(2, len(_nq_dist_toks) - 1)
                return hits_cnt >= req_hits

            def _lookup_near_anchors(scroll_u: bool = False, use_ocr: bool = False, allow_dist_fuzzy: bool = True) -> list[dict]:
                # Require strict token match first so e.g. another Gachibowli venue cannot match 'AMB Cinemas: Gachibowli'.
                ah = _find_ui_elements_by_name(near_q, scope=scope, allow_fuzzy=False, allow_scroll_into_view=scroll_u)
                if not ah and _nq_find_short and _nq_find_short != near_q.lower():
                    ah = _find_ui_elements_by_name(_nq_find_short, scope=scope, allow_fuzzy=False, allow_scroll_into_view=scroll_u)
                if not ah:
                    ah = _find_text_or_ocr_anchors(near_q, scope=scope, allow_ocr=use_ocr)
                if not ah and _nq_find_short and _nq_find_short != near_q.lower():
                    ah = _find_text_or_ocr_anchors(_nq_find_short, scope=scope, allow_ocr=False)
                if not ah and allow_dist_fuzzy and _nq_dist_toks:
                    sp_pool = _collect_spatial_ui_nodes(scope=scope)
                    f_hits = [n for n in sp_pool if _anchor_matches_fuzzy(n["name"])]
                    if not f_hits and _nq_key_tok and len(_nq_key_tok) >= 4:
                        f_hits = _find_ui_elements_by_name(_nq_key_tok, scope=scope, allow_fuzzy=True, allow_scroll_into_view=scroll_u)
                        f_hits = [n for n in f_hits if _anchor_matches_fuzzy(n["name"])]
                    if f_hits:
                        ah = _sort_ui_reading_order(f_hits)
                return ah

            anchor_hits = _lookup_near_anchors(scroll_u=True, use_ocr=True)
            row_matched = _filter_near_band(candidates, anchor_hits)
            # If still offscreen in a browser tab, use instant Ctrl+F in-page find first, then bounded downward scroll.
            if (not anchor_hits or not row_matched) and not _abort_wait(0.0):
                try:
                    with auto.UIAutomationInitializerInThread():
                        _r_ns = _uia_root(scope)
                        _has_doc_ns = bool(_r_ns and _r_ns.Exists(0, 0) and _browser_document_root(_r_ns) is not None)
                except Exception:
                    _has_doc_ns = False
                _sw_ns, _sh_ns = pyautogui.size()
                _prev_th_ns = _screen_thumb()
                _is_browser_ns = _has_doc_ns and bool(_window_browser_key(_active_window_title()))
                _cf_term = _nq_key_tok if (_nq_key_tok and len(_nq_key_tok) >= 4 and len(_nq_dist_toks) >= 2) else _nq_find_short
                if _is_browser_ns and _prev_th_ns is not None and _cf_term:
                    for _cf_try in range(2):
                        if _abort_wait(0.01):
                            break
                        try:
                            pyautogui.hotkey("ctrl", "f")
                            if _abort_wait(0.08):
                                pyautogui.press("escape")
                                break
                            if _cf_try == 0:
                                _type_unicode_text(_cf_term, animate=False, interval=0.0)
                            pyautogui.press("enter")
                            if _abort_wait(0.16):
                                pyautogui.press("escape")
                                break
                            pyautogui.press("escape")
                            time.sleep(0.05)
                        except Exception:
                            break
                        anchor_hits = _lookup_near_anchors(scroll_u=False, use_ocr=False)
                        if anchor_hits:
                            candidates = _find_ui_elements_by_name(target, scope=scope) or candidates
                            row_matched = _filter_near_band(candidates, anchor_hits)
                            if row_matched:
                                scrolled_near_into_view = True
                                break
                        _cf_th = _screen_thumb()
                        if _cf_th is None or (not anchor_hits and not _thumb_changed(_prev_th_ns, _cf_th)):
                            break
                        _prev_th_ns = _cf_th
                if (not anchor_hits or not row_matched) and _is_browser_ns and _prev_th_ns is not None:
                    _ip_list = []
                    for _cand_ip in (_nq_find_short, _nq_key_tok, _nq_dist_toks[0] if _nq_dist_toks else ""):
                        if _cand_ip and len(_cand_ip) >= 3 and _cand_ip not in _ip_list:
                            _ip_list.append(_cand_ip)
                    for _ip_q in _ip_list:
                        if not _ip_q or _abort_wait(0.01):
                            break
                        if not _try_inpage_filter_search(_ip_q, scope=scope):
                            break
                        anchor_hits = _lookup_near_anchors(scroll_u=False, use_ocr=False)
                        if anchor_hits:
                            candidates = _find_ui_elements_by_name(target, scope=scope) or candidates
                            row_matched = _filter_near_band(candidates, anchor_hits)
                            if row_matched:
                                scrolled_near_into_view = True
                                break
                if (not anchor_hits or not row_matched) and _has_doc_ns and _prev_th_ns is not None:
                    pyautogui.moveTo(_sw_ns // 2, _sh_ns // 2, duration=0.02)
                    _lead_toks = _nq_dist_toks[:2] if len(_nq_dist_toks) >= 2 else _nq_dist_toks
                    for _sc_i in range(5):
                        if _abort_wait(0.01):
                            break
                        # If anchor is near bottom edge with clipped buttons below it, do a gentle half-scroll; else step 620 down.
                        _step_amt = -320 if (anchor_hits and not row_matched and max(a["cy"] for a in anchor_hits) > int(_sh_ns * 0.72)) else -620
                        pyautogui.scroll(_step_amt)
                        if _abort_wait(0.22):
                            break
                        _cur_th_ns = _screen_thumb()
                        if _cur_th_ns is None or not _thumb_changed(_prev_th_ns, _cur_th_ns):
                            break
                        _prev_th_ns = _cur_th_ns
                        _sp_sc = _collect_spatial_ui_nodes(scope=scope)
                        _has_nq = any(
                            near_q.lower() in n["name"].lower()
                            or (_nq_toks and all(tk in n["name"].lower() for tk in _nq_toks))
                            or (_lead_toks and all(tk in n["name"].lower() for tk in _lead_toks))
                            or _anchor_matches_fuzzy(n["name"])
                            for n in _sp_sc
                        )
                        if not _has_nq and not anchor_hits:
                            continue
                        anchor_hits = _lookup_near_anchors(scroll_u=False, use_ocr=False)
                        if anchor_hits:
                            candidates = _find_ui_elements_by_name(target, scope=scope) or candidates
                            row_matched = _filter_near_band(candidates, anchor_hits)
                            if row_matched:
                                scrolled_near_into_view = True
                                break
            if anchor_hits and row_matched:
                candidates = row_matched
                near_matched_name = anchor_hits[0]["name"]
                if not candidates[0].get("_scrolled_into_view") and scrolled_near_into_view:
                    candidates[0]["_scrolled_into_view"] = True
            else:
                som_near_img = capture_screen_jpeg_b64(grid=True, som=True)
                som_near_tags = get_som_tags_summary()
                err_near = {
                    "ok": False,
                    "active_window": _active_window_title(),
                    "near_not_found": True,
                    "error": (
                        f"Anchor '{near_q}' is not visible on screen (or scrolled offscreen) and did NOT click '{target}' from another row."
                        if not anchor_hits
                        else f"Found '{near_q}', but no '{target}' control appeared beside '{near_q}' (do NOT click a different row)."
                    )
                    + f" Inspect the refreshed screenshot, scroll down further (`scroll_screen({{'direction': 'down', 'amount': 600}})`) or use `['ctrl', 'f']`/in-page filter for '{near_q}'. NEVER claim '{near_q}' is selected or sold out unless visibly confirmed beside '{near_q}'.",
                }
                if som_near_tags:
                    err_near["tags"] = som_near_tags
                return err_near, som_near_img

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
            elif is_spotify and scope == "active" and target.startswith(("play ", "play\xa0")):
                sp_edits = _find_search_edit(scope="active")
                if sp_edits:
                    err_payload["opened_search_box"] = _format_ui_items(sp_edits, limit=2)
                _p_sp_e, _r_sp_e = _inspect_player_play_pause(scope="active", allow_hover=False)
                if _r_sp_e is not None:
                    err_payload["player_paused"] = True
                    err_payload["hint"] = (
                        f"Track button '{target}' is not visible on the current Spotify screen, and the bottom player bar shows 'Play' (PAUSED — NOT playing!). "
                        "NEVER say it is already playing after this error. Call click_ui_element({'name': 'Play'}) to resume the current song, or search the requested song in 'What do you want to play?'."
                    )
                else:
                    err_payload["hint"] = (
                        f"Track button '{target}' is not visible on the current Spotify screen — do NOT claim it is already playing. "
                        "Do NOT click a random playlist card — click 'What do you want to play?' (Search box) and search the song first."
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
            elif _is_seat_code_query(target) and scope == "active":
                err_payload["canvas_seat_map"] = True
                c_rows_cu = _extract_canvas_seat_rows() if _detect_canvas_seat_map_ready() else []
                if c_rows_cu:
                    err_payload["canvas_seat_rows"] = c_rows_cu
                if som_img and _detect_canvas_seat_map_ready():
                    som_img = _annotate_canvas_seat_grid_b64(som_img, row_ys_override=[r["y"] for r in c_rows_cu] if c_rows_cu else None)
                err_payload["hint"] = (
                    f"Seat '{target.upper()}' is not exposed as a clickable UIA/OCR control (seat layout is rendered on a visual <canvas>). "
                    "Match the red row `y=...` pointer beside the row letter on the screenshot to `canvas_seat_rows` and call click_screen(x, y) directly — do NOT loop list_ui_elements."
                )
            return err_payload, som_img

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
                                    0 if (is_spotify and c["cy"] >= int(sh_vp * 0.78)) else 1,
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
        if len(candidates) > 1 and _is_transactional_button_target(target):
            tx_prefix_btns = [
                c for c in candidates
                if c["type"] == "Button"
                and re.match(rf"^{re.escape(target)}(?:$|[\s₹$€£\d:])", c["name"].strip().lower())
            ]
            if tx_prefix_btns:
                candidates = [
                    max(
                        tx_prefix_btns,
                        key=lambda c: (
                            1 if re.search(r"[₹$€£]|\brs\.?\b|\d", c["name"].lower()) else 0,
                            1 if c["name"].strip().lower() == target else 0,
                            c["cy"],
                            c["cx"],
                        ),
                    )
                ]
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
        if len(candidates) > 1 and args.get("index") is None and not target.startswith("up"):
            non_up_folder = [c for c in candidates if not c["name"].strip().lower().startswith("up to ")]
            if len(non_up_folder) < len(candidates) and any(
                c["type"] in ("TreeItem", "ListItem", "DataItem", "MenuItem") for c in non_up_folder
            ):
                candidates = non_up_folder
        if len(candidates) > 1 and args.get("index") is None:
            edit_cands = [c for c in candidates if c["type"] in ("Edit", "ComboBox")]
            if edit_cands and all(c["type"] in ("Edit", "ComboBox", "Text", "Group", "Custom") for c in candidates):
                candidates = edit_cands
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
                    tag_hit_idx = None
                    if scope == "active":
                        with _SOM_LOCK:
                            if (time.monotonic() - float(_SOM_STATE.get("ts") or 0.0)) <= 8.0:
                                t_ent = _SOM_STATE["tags"].get(idx_1)
                                if t_ent:
                                    t_lbl = str(t_ent.get("name") or "").lower()
                                    tgt_toks = [tk for tk in re.findall(r"[a-z0-9]{3,}", target)]
                                    if t_lbl and tgt_toks and all(tk in t_lbl for tk in tgt_toks):
                                        tag_hit_idx = dict(t_ent)
                    if tag_hit_idx is not None:
                        candidates = [tag_hit_idx]
                    else:
                        return {
                            "ok": False,
                            "active_window": _active_window_title(),
                            "error": f"Only {len(candidates)} '{target}' elements found; requested index {idx_1} is out of range.",
                            "matches": _format_ui_items(candidates, limit=10),
                        }, capture_screen_jpeg_b64(grid=True)
        if (
            len(candidates) > 1
            and args.get("index") is None
            and not near_q
            and scope == "active"
            and not is_close_req
            and target not in ("delete", "remove", "cancel", "clear", "uninstall", "pay", "buy")
        ):
            c0_low = candidates[0]["name"].strip().lower()
            if (
                c0_low
                and all(c["name"].strip().lower() == c0_low for c in candidates[1:])
                and candidates[0]["type"] in ("Button", "Hyperlink", "ListItem", "TabItem", "MenuItem", "Text")
                and _is_open_choice_utterance(_LAST_USER_UTTERANCE)
            ):
                candidates = [candidates[0]]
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
        _is_date_pill_target = bool(
            re.search(
                r"\b(?:sun(?:day)?|mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|"
                r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b",
                target,
            )
            and re.search(r"\b\d{1,2}\b", target)
        )
        if (
            scope == "active"
            and match["type"] in ("Group", "Custom", "Pane", "Text")
            and not _is_date_pill_target
            and not args.get("double")
            and not is_close_req
            and not is_back_req
            and not is_pause_req
        ):
            try:
                _t_comp = re.sub(r"[^a-z0-9]+", "", target)
                _sub_toks = list(dict.fromkeys(
                    tk for tk in re.findall(r"[0-9]+[a-z]+|[a-z]+|[0-9]+", target.lower())
                    if len(tk) >= 2 and tk != _t_comp
                ))
                _inter_set = {"Button", "Hyperlink", "TabItem", "MenuItem", "ListItem"}
                _sp_nodes_st = _collect_spatial_ui_nodes(scope=scope) if _sub_toks else []

                def _collect_subtoken_hits(use_spatial: bool) -> list[tuple[tuple[int, int, int, int, int], dict]]:
                    found_ic: list[tuple[tuple[int, int, int, int, int], dict]] = []
                    for _st_idx, _st in enumerate(_sub_toks[:4]):
                        _is_chip_tok = bool(
                            re.match(r"^(?:[0-9]+[a-z]+|[a-z]+[0-9]+)$", _st)
                            or (_st_idx > 0 and len(_sub_toks) >= 2)
                        )
                        _tok_pen = 0 if _is_chip_tok else 1
                        if use_spatial:
                            _st_pat = re.compile(rf"(?<![a-z0-9]){re.escape(_st)}(?![a-z0-9])")
                            _hits_st = [
                                n for n in _sp_nodes_st
                                if _st_pat.search(n["name"].lower()) or (len(_st) >= 4 and _st in n["name"].lower())
                            ]
                        else:
                            _hits_st = _find_ui_elements_by_name(_st, scope=scope, allow_fuzzy=False)
                        _got_inter = False
                        for _hc in _hits_st:
                            if _hc["cx"] == match["cx"] and _hc["cy"] == match["cy"]:
                                continue
                            _hn_comp = re.sub(r"[^a-z0-9]+", "", _hc["name"].strip().lower())
                            if not _hn_comp or _hn_comp == _t_comp:
                                continue
                            dy = abs(_hc["cy"] - match["cy"])
                            dx = abs(_hc["cx"] - match["cx"])
                            if dy <= 85 and dx <= 340 and _hc["type"] in _inter_set:
                                _got_inter = True
                                _ex_pen = 0 if _hn_comp == _st else 1
                                found_ic.append(((0, _ex_pen, _tok_pen, 0, dy * 3 + dx), _hc))
                            elif dy <= 85 and dx <= 340 and len(_sub_toks) >= 2 and _hn_comp == _st and _hc["type"] in ("Group", "Text", "Custom"):
                                _hdr_pen = 0 if _hc["cy"] >= match["cy"] - 4 else 150
                                found_ic.append(((1, 0, _tok_pen, 0, _hdr_pen + dy * 3 + dx), _hc))
                        if not use_spatial and not _got_inter:
                            for _oc in _find_ocr_matches(_st):
                                _on_comp = re.sub(r"[^a-z0-9]+", "", _oc["name"].strip().lower())
                                if not _on_comp or _on_comp == _t_comp:
                                    continue
                                dy = abs(_oc["cy"] - match["cy"])
                                dx = abs(_oc["cx"] - match["cx"])
                                if dy <= 85 and dx <= 340 and not (_oc["cx"] == match["cx"] and _oc["cy"] == match["cy"]):
                                    _ex_pen = 0 if _on_comp == _st else 1
                                    # Prefer actionable sub-chips positioned below/beside container header
                                    _hdr_pen = 0 if _oc["cy"] >= match["cy"] else 150
                                    found_ic.append(((1, _ex_pen, _tok_pen, 1, _hdr_pen + dy * 3 + dx), _oc))
                    return found_ic

                _child_ic = _collect_subtoken_hits(use_spatial=True) if _sp_nodes_st else []
                if not _child_ic:
                    _child_ic = _collect_subtoken_hits(use_spatial=False)
                if _child_ic:
                    _child_ic.sort(key=lambda x: x[0])
                    match = _child_ic[0][1]
            except Exception:
                pass
        if (
            scope == "active"
            and not _is_date_pill_target
            and not re.fullmatch(r"0?\d{1,2}", target)
            and (
                match["type"] == "Text"
                or (
                    match["type"] in ("Group", "Custom")
                    and (is_input_target or _is_auth_form_field(match["name"]) or _is_auth_form_field(target))
                )
            )
            and not args.get("double")
            and not is_close_req
            and not is_back_req
            and not is_pause_req
        ):
            try:
                _m_low_lbl = match["name"].lower()
                with auto.UIAutomationInitializerInThread():
                    _r_lbl = _uia_root("active")
                    _d_lbl = _browser_document_root(_r_lbl) if (_r_lbl and _r_lbl.Exists(0, 0)) else None
                    _sr_lbl = _d_lbl if _d_lbl is not None else _r_lbl
                    _raw_edits = _uia_find_all_cached(_sr_lbl, ("EditControl", "ComboBoxControl"), include_unnamed=True) if (_sr_lbl and _sr_lbl.Exists(0, 0)) else []
                _near_edits = []
                for _en, _et, _ex, _ey in _raw_edits:
                    if _is_browser_address_bar_name(_en.lower()):
                        continue
                    dx = _ex - match["cx"]
                    dy = _ey - match["cy"]
                    same_row = abs(dy) <= 28 and -40 <= dx <= 380
                    just_below = 0 < dy <= 115 and abs(dx) <= 280
                    if same_row or just_below:
                        _lbl_pen = 0 if (_en and (_m_low_lbl in _en.lower() or target in _en.lower())) else 1
                        _type_pen = 0 if _et == "EditControl" else 1
                        _near_edits.append(((_type_pen, _lbl_pen, abs(dy) * 2 + abs(dx)), {"name": _en or match["name"], "type": _et.replace("Control", ""), "cx": _ex, "cy": _ey}))
                if _near_edits:
                    _near_edits.sort(key=lambda x: x[0])
                    match = _near_edits[0][1]
            except Exception:
                pass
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
            if input_focused_ok and scope == "active":
                _record_wv2_focus("search" if (selected_search or cleared_search_fallback) else (low_match_name or target))
        elif btn == "left" and scope == "active":
            is_chat_row_click = bool(
                is_split_chat
                and match["type"] in ("DataItem", "ListItem", "TableItem")
                and click_cx < int(sw_c * 0.48)
                and click_cy >= int(sh_c * 0.16)
                and target not in ("chats", "calls", "status", "updates", "channels", "communities", "archived", "meta ai", "groups in common")
                and "groups in common" not in low_match_name
            )
            if is_chat_row_click:
                # Verify that clicking the left sidebar row actually switched the right-pane chat before caching compose focus.
                chat_switched_ok = True
                active_chat_hdr = ""
                if is_wa:
                    def _wa_right_pane_matches() -> tuple[bool, str]:
                        st_r, _sw_r, _sh_r = _read_whatsapp_structured_state(scope="active")
                        hdr_r = str(st_r.get("header_contact") or "").strip()
                        comp_r = str(st_r.get("compose_name") or "").strip()
                        hdr_l = hdr_r.lower()
                        comp_l = comp_r.lower()
                        raw_clean_t = re.sub(r"\([^)]*\)", " ", target).strip()
                        toks_t = [tk for tk in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", raw_clean_t) if len(tk) >= 3]
                        digits_t = re.sub(r"\D+", "", target)
                        if target == "you" or "(you)" in target:
                            if hdr_l and ("you" in hdr_l or (digits_t and digits_t[-4:] in re.sub(r"\D+", "", hdr_l))):
                                return True, hdr_r
                            if comp_l and ("you" in comp_l or (digits_t and digits_t[-4:] in re.sub(r"\D+", "", comp_l))):
                                return True, hdr_r or comp_r
                            if not hdr_l and comp_l and any(w in comp_l for w in ("type a message", "write a message")):
                                return True, hdr_r or comp_r
                        if toks_t:
                            primary_tok = toks_t[0]
                            if hdr_l and (primary_tok in hdr_l or all(tk in hdr_l for tk in toks_t[:2])):
                                return True, hdr_r
                            if comp_l and (primary_tok in comp_l or all(tk in comp_l for tk in toks_t[:2])):
                                return True, hdr_r or comp_r
                        if hdr_l and toks_t and not any(tk in hdr_l for tk in toks_t):
                            return False, hdr_r
                        return bool(hdr_l or comp_l), hdr_r

                    dl_sw = time.monotonic() + 0.42
                    chat_switched_ok = False
                    active_chat_hdr = ""
                    time.sleep(0.12)
                    while time.monotonic() < dl_sw:
                        chat_switched_ok, active_chat_hdr = _wa_right_pane_matches()
                        if chat_switched_ok:
                            break
                        if active_chat_hdr and target != "you":
                            break
                        time.sleep(0.08)
                    if not chat_switched_ok:
                        pyautogui.moveTo(click_cx, click_cy, duration=0.02)
                        pyautogui.click(click_cx, click_cy, button="left")
                        time.sleep(0.24)
                        chat_switched_ok, active_chat_hdr = _wa_right_pane_matches()

                if chat_switched_ok:
                    _record_wv2_focus("compose")
                else:
                    _clear_wv2_focus()
                    som_sw_img = capture_screen_jpeg_b64(grid=True, som=True)
                    som_sw_tags = get_som_tags_summary()
                    err_sw = {
                        "ok": False,
                        "chat_not_opened": True,
                        "active_chat": active_chat_hdr,
                        "error": (
                            f"Clicked '{match['name']}' in the sidebar, but the open conversation remained '{active_chat_hdr}' instead of switching to '{target}'. "
                            "Do NOT send a message yet — click the exact chat row badge from tags or re-click the matching contact row first."
                        ),
                    }
                    if som_sw_tags:
                        err_sw["tags"] = som_sw_tags
                    return err_sw, som_sw_img
            else:
                _clear_wv2_focus()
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
        if near_matched_name:
            payload["near_matched"] = near_matched_name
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
            payload["note"] = "Cleared and focused search box (nothing searched or played yet); stay silent and call type_text directly in this turn."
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
        is_clear_search_btn = target in _CLEAR_SEARCH_TARGETS
        is_spotify_card_play = bool(
            is_spotify
            and match["type"] in ("Button", "DataItem", "ListItem")
            and (low_match_name.startswith(("play ", "play\xa0")) or (match["type"] == "Button" and is_play_req and args.get("index") is not None))
        )
        is_inline_opt_pill = bool(
            scope == "active"
            and not near_q
            and not args.get("double")
            and (
                (re.fullmatch(r"[1-9]|1[0-5]", target) and match["type"] in ("ListItem", "Button", "Text", "RadioButton", "Hyperlink"))
                or match["type"] in ("CheckBox", "RadioButton")
            )
        )
        is_media_btn_click = (is_pause_req or (is_play_req and not is_spotify_card_play)) and not via_video and scope == "active"
        is_nav_rich_click = bool(
            scope == "active"
            and not is_edit_focus_click
            and not is_clear_search_btn
            and not is_fullscreen_req
            and not is_media_btn_click
            and not is_spotify_card_play
            and not is_inline_opt_pill
            and match["type"] in ("Button", "Hyperlink", "TabItem", "MenuItem", "OCR", "Text")
        )
        is_seat_nav_click = target in ("select seats", "select seat", "proceed to seats", "book tickets") or bool(re.match(r"^\d{1,2}:\d{2}\s*(?:am|pm)\b", target))
        is_tx_click = _is_transactional_button_target(target)
        is_seat_canvas_nav = target in ("select seats", "select seat", "proceed to seats")
        if scope == "active" and (is_tx_click or is_seat_nav_click or is_nav_rich_click) and bool(_window_browser_key(win_title_before)):
            _LAST_WEB_TRANSITION_TS = time.monotonic()
        res_payload, res_img = _verify_after_action(
            payload,
            delay=(
                0.05 if (is_edit_focus_click or is_clear_search_btn)
                else (0.06 if is_inline_opt_pill
                else (0.18 if is_search_trigger
                else (0.04 if is_fullscreen_req
                else (0.06 if is_spotify_card_play
                else (0.16 if is_media_btn_click
                else (0.22 if via_video else (0.72 if (is_seat_nav_click or is_tx_click) else 0.28)))))))
            ),
            before_thumb=before_thumb,
            force_wait=bool(is_fullscreen_req),
            som=bool(via_video or is_nav_rich_click),
            before_title=win_title_before,
            media_intent=("pause" if is_pause_req else "play") if is_media_btn_click else None,
            include_snapshot=is_nav_rich_click,
            wait_canvas=is_seat_canvas_nav,
            post_change_settle=(0.24 if (is_seat_nav_click or is_tx_click) else 0.0),
        )
        if is_seat_canvas_nav and isinstance(res_payload, dict):
            res_payload["waited_for_canvas"] = True
        if is_edit_focus_click and not selected_search and not input_focused_ok and isinstance(res_payload, dict):
            res_payload["input_focus_unverified"] = True
            res_payload["note"] = (
                "Clicked input candidate, but keyboard focus could not be verified yet; "
                "if typing fails, click the Edit box badge directly via click_tag."
            )
        if (
            (is_tx_click or target in ("book tickets", "select seats"))
            and isinstance(res_payload, dict)
            and res_payload.get("ok")
            and "next_step" not in res_payload
            and not res_payload.get("seat_map_canvas_ready")
            and re.search(r"\b(?:buy|book|order|purchase|checkout|pay|payment|proceed|continue|complete|finish|qr)\b", _LAST_USER_UTTERANCE.lower())
        ):
            _modal_cands: list[str] = []
            for _el_m in (res_payload.get("visible_elements") or []) + (res_payload.get("tags") or []):
                _mn = str(_el_m.get("name") or "").strip()
                _ml = _mn.lower()
                same_clicked = (_ml == target) or (_ml.startswith("pay") and target.startswith("pay"))
                if _mn and not same_clicked and _mn not in _modal_cands and _is_transactional_button_target(_ml):
                    _modal_cands.append(_mn)
            if _modal_cands:
                if any(w in m_c.lower() for m_c in _modal_cands for w in ("accept", "agree", "select seats", "select seat")):
                    res_payload["modal_blocking"] = True
                res_payload["next_step"] = (
                    f"An intermediate action/dialog button ({', '.join(repr(x) for x in _modal_cands[:3])}) is now visible on screen — "
                    "Payment/QR screen is NOT open yet! Click that button to continue unless an unexpected choice or fee requires asking first."
                )
        if (is_search_trigger or is_clear_search_btn) and scope == "active":
            opened_edits = _find_search_edit(scope=scope, split_sidebar=is_wa or is_split_chat)
            if (not opened_edits or (match["cy"] >= int(sh_c * 0.18) and opened_edits[0]["cy"] < int(sh_c * 0.16))):
                time.sleep(0.10)
                inpage_focused = _focus_inpage_filter_search(scope=scope, record_focus=True)
                if inpage_focused is not None:
                    f_ex, f_ey, f_ename = inpage_focused
                    opened_edits = [{"name": f_ename, "type": "Edit", "cx": f_ex, "cy": f_ey}]
                elif not opened_edits:
                    opened_edits = _find_search_edit(scope=scope, split_sidebar=is_wa or is_split_chat)
            if opened_edits:
                res_payload["opened_search_box"] = _format_ui_items(opened_edits, limit=2)
                is_foc_trig = False
                try:
                    with auto.UIAutomationInitializerInThread():
                        is_foc_trig, _, _ = _focused_input_info("search")
                except Exception:
                    pass
                if not is_foc_trig:
                    pyautogui.moveTo(opened_edits[0]["cx"], opened_edits[0]["cy"], duration=0.02)
                    pyautogui.click(opened_edits[0]["cx"], opened_edits[0]["cy"], button="left")
                    is_foc_trig = _ensure_input_control_focused(
                        opened_edits[0]["name"],
                        opened_edits[0]["cx"],
                        opened_edits[0]["cy"],
                        scope=scope,
                        retry_click=True,
                        settle_timeout=0.16,
                    )
                if is_foc_trig:
                    is_search_trigger = False
                    res_payload.pop("is_search_trigger", None)
                    res_payload["selection_ready"] = True
                    _LAST_SEARCH_CLICK_TS = time.monotonic()
                    _LAST_CLICKED_UI_TARGET = "search"
                    _LAST_SEARCH_TYPED = ""
                    _LAST_SEARCH_TYPED_TS = 0.0
                    _record_wv2_focus("search")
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
                if not in_browser_fs and _window_browser_key(_active_window_title()):
                    v_fs_hits = _find_video_click_target(scope=scope)
                    if v_fs_hits:
                        vx, vy = v_fs_hits[0]["cx"], v_fs_hits[0]["cy"]
                        pyautogui.moveTo(vx, vy, duration=0.03)
                        pyautogui.doubleClick(vx, vy, button="left")
                        if _wait_for_fullscreen_state(True, timeout=0.45, scope=scope):
                            in_browser_fs = True
                            res_payload["via_double_click_fallback"] = True
                            res_img = capture_screen_jpeg_b64(grid=True)
                if in_browser_fs:
                    res_payload["fullscreen_verified"] = True
                    res_payload["fullscreen_active"] = True
                    res_payload["note"] = (
                        "Fullscreen is now active. Do NOT press 'f', click Fullscreen, or double-click again."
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
        elif is_inline_opt_pill and res_payload.get("screen_changed") is False:
            res_payload.pop("warning", None)
            res_payload["option_selected"] = match["name"]
            res_payload["note"] = (
                f"Option '{match['name']}' is active in the modal; click the confirmation/proceed button next."
            )
        elif not is_spotify_card_play and res_payload.get("screen_changed") is False and scope == "active" and res_payload.get("type") not in ("Edit", "ComboBox"):
            if not res_payload.get("tags") or not res_img:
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
            elif "matches" not in res_payload:
                try:
                    _existing_vis = [
                        {"name": ve["name"], "type": ve["type"], "cx": int(ve["x"]), "cy": int(ve["y"])}
                        for ve in (res_payload.get("visible_elements") or [])
                        if ve.get("name") and ve.get("x") is not None and ve.get("y") is not None
                    ]
                    _cand_pool = _existing_vis if _existing_vis else _collect_ui_elements("active", max_items=60)
                    _near_act = [
                        e for e in _cand_pool
                        if abs(e["cy"] - match["cy"]) <= 85 and abs(e["cx"] - match["cx"]) <= 340
                        and not (e["cx"] == match["cx"] and e["cy"] == match["cy"])
                    ]
                    if not _near_act:
                        _near_act = [
                            {"name": ln["t"], "type": "OCR", "cx": ln["cx"], "cy": ln["cy"]}
                            for ln in _ocr_extract_lines()
                            if ln.get("t") and len(ln["t"]) <= 40
                            and abs(ln["cy"] - match["cy"]) <= 100 and abs(ln["cx"] - match["cx"]) <= 340
                            and not (ln["cx"] == match["cx"] and ln["cy"] == match["cy"])
                        ]
                    if _near_act:
                        res_payload["matches"] = _format_ui_items(_near_act, limit=6)
                except Exception:
                    pass
            if is_close_req:
                res_payload["hint"] = (
                    "The clicked element did not change the screen — inspect the numbered SoM tags and click ONLY the corner '✕' / 'Close' badge "
                    "(pos 'top-left' or 'top-right') via click_tag(tag_id)."
                )
            else:
                res_payload["note"] = (
                    "Click produced no visual change — click the exact interactive Button/Link tag_id from tags (or matches) instead of guessing coordinates."
                )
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
            if low_match_name.startswith(("play ", "play\xa0")) and match["type"] in ("Button", "DataItem", "ListItem"):
                sp_confirm: bool | None = None
                t_sp_click = time.monotonic()
                dl_sp_v = t_sp_click + 1.55
                _abort_wait(0.38)
                while True:
                    sp_confirm = _spotify_playback_confirm_state(match["name"], scope=scope, click_xy=(click_cx, click_cy))
                    if sp_confirm is True:
                        break
                    if time.monotonic() >= dl_sp_v or _abort_wait(0.12):
                        break
                if _LAST_SPOTIFY_NOW_PLAYING:
                    res_payload["now_playing"] = _LAST_SPOTIFY_NOW_PLAYING
                if sp_confirm is True:
                    res_payload["playback_active"] = True
                    res_payload["media_resumed"] = True
                    res_payload["screen_changed"] = True
                    res_payload.pop("warning", None)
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
                if _fold_ascii(t) in _OVERLAY_WINDOW_TITLES:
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

    if name == "list_installed_apps":
        q_raw = str(args.get("query") or "").strip()
        q_low = " ".join(q_raw.lower().split())
        q_alnum = re.sub(r"[^a-z0-9]+", "", q_low)
        do_refresh = True if args.get("refresh") is None else bool(args.get("refresh"))
        items = _get_start_apps(force_refresh=do_refresh)
        native_apps: list[dict[str, str]] = []
        browser_pwa_apps: list[dict[str, str]] = []
        seen_nat: set[str] = set()
        for app_n, app_t in items:
            low_n = " ".join(app_n.lower().split())
            if not low_n or low_n.startswith("ms-resource:"):
                continue
            low_alnum = re.sub(r"[^a-z0-9]+", "", low_n)
            if q_low and (q_low not in low_n and (not q_alnum or q_alnum not in low_alnum)):
                continue
            is_pwa = _is_browser_pwa_entry(app_n, app_t)
            if is_pwa:
                browser_pwa_apps.append({"name": app_n, "target": app_t})
            else:
                if low_n in seen_nat:
                    continue
                seen_nat.add(low_n)
                native_apps.append({"name": app_n, "target": app_t})
        return {
            "ok": True,
            "query": q_raw,
            "refreshed": do_refresh,
            "native_installed": bool(native_apps),
            "native_apps": native_apps[:40],
            "browser_pwa_apps": browser_pwa_apps[:20],
        }, None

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
            _record_failed_close(needle)
            return {
                "ok": False,
                "error": f"No open window matching '{needle}'.",
                "note": "That file/window is NOT open. Do NOT claim it was closed and do NOT press Alt+F4 as a fallback.",
            }, None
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
        if _detect_canvas_seat_map_ready():
            c_rows = _extract_canvas_seat_rows()
            res["seat_map_canvas_ready"] = True
            if c_rows:
                res["canvas_seat_rows"] = c_rows
            res["message"] = (
                "Visual <canvas> seat map is loaded with red row `y=...` pointers on the left AND exact coordinates in `canvas_seat_rows`! "
                "NO seat is selected until a 'Pay' button appears — match the red `y=...` beside the requested row letter to `canvas_seat_rows` and call click_screen(x, y) directly."
            )
            if b64:
                b64 = _annotate_canvas_seat_grid_b64(b64, row_ys_override=[r["y"] for r in c_rows] if c_rows else None)
        if som_tags:
            res["tags"] = som_tags
        return res, b64

    if name == "open_app":
        raw_input = str(args.get("name") or "").strip()
        if not raw_input:
            return {"ok": False, "error": "App name or URL is required."}, None
        raw = raw_input.lower()
        app_query = raw_input
        req_browser = _browser_key_for_name(str(args.get("browser") or ""))
        if not req_browser and _LAST_AMBIGUOUS_FILES is not None:
            resolved_open = resolve_ambiguous_file_choice(raw_input, mode="open", exact_or_ordinal_only=True)
            if resolved_open is not None:
                chosen_o = resolved_open[0]
                op_ro = disk_assistant.open_file_on_disk(chosen_o["path"])
                if op_ro.get("ok"):
                    dismiss_file_chooser(chosen_path=chosen_o["path"])
                op_ro["file"] = chosen_o
                return op_ro, None
        if not req_browser and _is_local_file_target(raw_input):
            unquoted_f = raw_input.strip().strip('"').strip("'")
            if os.path.isfile(unquoted_f):
                op_direct = disk_assistant.open_file_on_disk(unquoted_f)
                if op_direct.get("ok"):
                    dismiss_file_chooser(chosen_path=unquoted_f)
                return op_direct, None
            if re.match(r"^[a-z]:[\\/]", unquoted_f, re.I):
                last_info = _LAST_SCREENSHOT_PATH
                hint_rec = ""
                if (
                    last_info is not None
                    and last_info[0]
                    and os.path.isfile(last_info[0])
                    and (time.time() - last_info[1]) <= 25.0
                    and os.path.normcase(os.path.dirname(last_info[0])) == os.path.normcase(os.path.dirname(unquoted_f))
                ):
                    hint_rec = f" Latest saved image in that folder is {last_info[0]!r}."
                return {
                    "ok": False,
                    "file_not_found": True,
                    "error": f"File path '{unquoted_f}' does not exist.{hint_rec} Never guess filenames or open the wrong video/app.",
                }, None
            best_f, amb_f = disk_assistant.find_best_file(query=unquoted_f)
            if best_f is not None:
                op_r = disk_assistant.open_file_on_disk(best_f["path"])
                if op_r.get("ok"):
                    dismiss_file_chooser(chosen_path=best_f["path"])
                op_r["file"] = best_f
                return op_r, None
            if amb_f:
                shown, numbered = _emit_file_chooser(amb_f, query=unquoted_f, mode="open")
                return {
                    "ok": True,
                    "opened": False,
                    "ambiguous": True,
                    "chooser_shown": shown,
                    "matches": numbered,
                    "note": (
                        f"Multiple local files match '{unquoted_f}' (opened=false, interactive list shown on screen). "
                        "Ask briefly which file/number the user wants without claiming it is opened yet."
                    ),
                }, None
            return {"ok": False, "error": f"Local file '{unquoted_f}' not found in user folders."}, None
        if raw == "spotify" or raw.startswith("spotify:"):
            launched_res = _launch_spotify_desktop()
            if launched_res is not None:
                return launched_res
        if ":" in raw and not raw.startswith(("http://", "https://")):
            import re as _re_uri
            if not _re_uri.match(r"^[a-z]:[\\/]", raw):
                if raw.startswith("whatsapp:"):
                    raw = "whatsapp"
                    app_query = "WhatsApp"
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
        browser_key = _browser_key_for_name(app_query)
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

        url = _resolve_url(app_query)
        explicit_web = _is_explicit_web_request(app_query, str(args.get("browser") or ""))

        # Always prefer native installed Windows system apps BEFORE opening web URLs/browsers unless web/browser was explicitly requested.
        if not explicit_web:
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
                    start_p = _find_start_app("paint", include_pwa=False)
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

            native_start = _find_start_app(
                app_query,
                include_pwa=False,
                exact_native_only=bool(url),
            )
            existing_native = _find_app_window(raw, exclude_browsers=True)
            if existing_native and url and not native_start:
                # For known website shortcuts (e.g. 'google', 'github'), only focus a non-browser window if its process/title actually IS that app.
                ex_hwnd = int(getattr(existing_native, "_hWnd", 0) or 0)
                _, ex_exe = _window_class_and_exe(ex_hwnd) if ex_hwnd else ("", "")
                ex_fold = _fold_ascii((getattr(existing_native, "title", "") or "").strip())
                r_fold = _fold_ascii(raw)
                alias_ex = _APP_PROC_ALIASES.get(r_fold, ())
                is_genuine_app = bool(
                    ex_exe in alias_ex
                    or (len(r_fold) >= 4 and r_fold in ex_exe.removesuffix(".exe"))
                    or ex_fold == r_fold
                )
                if not is_genuine_app:
                    existing_native = None
            if existing_native:
                _activate_window(existing_native)
                ready_other_ex = _wait_for_active_ui_ready(timeout=2.0, expected_app=raw)
                return _finalize_open_result(
                    {"ok": True, "focused": existing_native.title, "opened": app_query, "source": "native_window"},
                    ready_other_ex,
                    app_query,
                )
            if native_start:
                try:
                    return _launch_start_app(*native_start)
                except Exception:
                    pass

        if url:
            from urllib.parse import urlparse as _up_oa

            if req_browser:
                _PREFERRED_BROWSER = req_browser
            url_app_key = _canonical_app_key(app_query) or _canonical_app_key(url) or app_query
            url_disp = url_app_key.title() if url_app_key else app_query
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

        if explicit_web:
            existing_ex_fallback = _find_app_window(raw, exclude_browsers=True)
            if existing_ex_fallback:
                _activate_window(existing_ex_fallback)
                ready_ef = _wait_for_active_ui_ready(timeout=2.0, expected_app=raw)
                return _finalize_open_result({"ok": True, "focused": existing_ex_fallback.title, "opened": app_query}, ready_ef, app_query)
        pwa_fallback = _find_start_app(app_query, include_pwa=True, exact_native_only=False)
        if pwa_fallback:
            try:
                return _launch_start_app(*pwa_fallback)
            except Exception:
                pass
        if len(app_query.split()) > 4 or "." in app_query:
            return {
                "ok": False,
                "error": f"Could not find installed app '{raw_input}'. Use an exact app name or search inside an already-open app.",
            }, None
        return _open_via_windows_search(app_query)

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
        in_browser_tag = bool(_window_browser_key(cur_win))
        e_low = str(entry.get("name") or "").strip().lower()
        _sw_tg, _sh_tg = pyautogui.size()
        _is_canvas_safe_action = bool(
            re.search(
                r"\b(?:pay|accept|agree|continue|proceed|back|close|cancel|skip|filter|apply|confirm|select\s+seats?|retry|done|ok)\b|^0?(?:[1-9]|10)$",
                e_low,
            )
        )
        if (
            raw_btn == "left"
            and in_browser_tag
            and not _is_canvas_safe_action
            and (
                not e_low
                or entry.get("type") in ("Image", "Custom", "Group", "Pane", "Canvas", "Text")
                or int(_sh_tg * 0.22) <= int(entry.get("cy", 0)) <= int(_sh_tg * 0.86)
            )
            and _detect_canvas_seat_map_ready()
        ):
            c_rows_tg = _extract_canvas_seat_rows()
            err_tg = {
                "ok": False,
                "use_canvas_seat_rows": True,
                "seat_map_canvas_ready": True,
                "error": (
                    f"Refused blind click_tag(tag_id={tid}) inside the <canvas> seat map (it lands on unavailable/sold spots). "
                    "Choose a green Available `avail` (or `pair_x`) coordinate from `canvas_seat_rows` and pass it to click_screen(x, y) directly."
                ),
            }
            if c_rows_tg:
                err_tg["canvas_seat_rows"] = c_rows_tg
            c_img_tg = capture_screen_jpeg_b64(grid=True, som=False)
            if c_img_tg:
                c_img_tg = _annotate_canvas_seat_grid_b64(c_img_tg, row_ys_override=[r["y"] for r in c_rows_tg] if c_rows_tg else None)
            return err_tg, c_img_tg
        is_edit_tag = raw_btn == "left" and entry.get("type") in ("Edit", "ComboBox")
        is_seat_nav_tag = (
            e_low in ("select seats", "select seat", "proceed to seats", "book tickets")
            or bool(re.match(r"^\d{1,2}:\d{2}\s*(?:am|pm)\b", e_low))
            or _is_transactional_button_target(e_low)
        )
        tag_delay = 0.06 if is_edit_tag else (0.72 if is_seat_nav_tag else (0.38 if in_browser_tag else 0.14))
        tag_wait_canvas = e_low in ("select seats", "select seat", "proceed to seats")
        tag_som = (raw_btn == "left" and not is_edit_tag)
        if raw_btn == "left" and in_browser_tag:
            _LAST_WEB_TRANSITION_TS = time.monotonic()
        tag_res, tag_img = _perform_xy_click(
            entry["cx"],
            entry["cy"],
            button=raw_btn,
            double=bool(args.get("double")),
            extra={"clicked_tag": tid, "label": entry["name"], "type": entry["type"]},
            delay=tag_delay,
            som=tag_som,
            include_snapshot=bool(tag_som and in_browser_tag),
            wait_canvas=tag_wait_canvas,
            post_change_settle=(0.24 if is_seat_nav_tag else 0.0),
        )
        if is_edit_tag:
            is_s_tag = any(h in e_low for h in _SEARCH_INPUT_HINTS) or _is_search_box_target_name(e_low)
            if is_s_tag:
                _LAST_SEARCH_CLICK_TS = time.monotonic()
                _LAST_CLICKED_UI_TARGET = "search"
            else:
                _LAST_CLICKED_UI_TARGET = e_low or "edit"
            if _ensure_input_control_focused(entry["name"], entry["cx"], entry["cy"], scope="active", retry_click=False, settle_timeout=0.16):
                _record_wv2_focus("search" if is_s_tag else (e_low or "edit"))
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
                    if _is_wv2_focus_bridge(_fc_t):
                        fg_t = int(_active_window_hwnd() or 0)
                        wv2_t = _WV2_LAST_FOCUS
                        if wv2_t and fg_t and wv2_t[0] == fg_t and (time.monotonic() - wv2_t[2]) < 120.0:
                            foc_has_keyboard = True
                            if wv2_t[1] == "search":
                                _fc_names.append("search")
                            elif wv2_t[1] == "compose":
                                _fc_names.append("type a message")
                    else:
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
        did_pre_clear = False
        if text.strip() and (
            is_search_flow
            or (requested_submit and not (foc_has_keyboard and foc_is_compose_box))
            or (not foc_has_keyboard and not foc_is_compose_box and bool(_window_browser_key(before)))
        ):
            unfocused_reason = ""
            avail_search_edits: list[dict] = []
            recovered_focus = False
            try:
                with auto.UIAutomationInitializerInThread():
                    root_tt = _uia_root("active")
                    doc_tt = _browser_document_root(root_tt) if (root_tt and root_tt.Exists(0, 0)) else None
                    is_split_chat_tt = any(k in before.lower() for k in _SPLIT_CHAT_APP_HINTS)
                    if doc_tt is not None or is_split_chat_tt:
                        foc_ok, _, foc_type = _focused_input_info(low_target=last_clicked_field)
                        if not foc_ok and not is_search_flow:
                            for _ in range(3):
                                time.sleep(0.05)
                                foc_ok, _, foc_type = _focused_input_info(low_target=last_clicked_field)
                                if foc_ok:
                                    break
                        if not foc_ok and not is_search_flow and is_split_chat_tt and not was_auth_field:
                            # If focus slipped to a chat pane while a compose Edit box is visibly open, focus the compose box cleanly before typing.
                            comp_edits = _find_any_ui_elements(
                                ("type a message", "write a message", "type a message to"),
                                scope="active",
                                pref_types=("Edit", "RichEditBox", "ComboBox"),
                            )
                            if comp_edits:
                                comp_c = max(comp_edits, key=lambda c: (c["cy"], c["cx"]))
                                if _ensure_input_control_focused(
                                    comp_c["name"],
                                    comp_c["cx"],
                                    comp_c["cy"],
                                    scope="active",
                                    retry_click=True,
                                    settle_timeout=0.18,
                                ):
                                    _record_wv2_focus("compose")
                                    foc_has_keyboard = True
                                    foc_is_compose_box = True
                                    last_clicked_field = (comp_c["name"] or "").lower()
                                    recovered_focus = True
                        if not foc_ok and not recovered_focus:
                            if is_search_flow:
                                avail_search_edits = _find_search_edit(scope="active")
                                if avail_search_edits and (
                                    last_clicked_field == "search"
                                    or _is_search_box_target_name(last_clicked_field)
                                    or "what do you want" in last_clicked_field
                                    or (is_sp_before and requested_submit)
                                ):
                                    if _ensure_input_control_focused(
                                        avail_search_edits[0]["name"],
                                        avail_search_edits[0]["cx"],
                                        avail_search_edits[0]["cy"],
                                        scope="active",
                                        retry_click=True,
                                        settle_timeout=0.22,
                                    ):
                                        recovered_focus = True
                                        foc_is_search_box = True
                                        last_clicked_field = (avail_search_edits[0]["name"] or "search").lower()
                                        _record_wv2_focus("search")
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
            if (recovered_focus or not unfocused_reason) and (foc_is_search_box or (is_sp_before and last_clicked_field == "search")):
                _clear_focused_input_if_needed(last_clicked_field or "search")
                did_pre_clear = True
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
        sp_prev_doc_name = ""
        if requested_submit and text and from_search and is_sp_before:
            try:
                with auto.UIAutomationInitializerInThread():
                    _r_sp0 = _uia_root("active")
                    _d_sp0 = _browser_document_root(_r_sp0) if (_r_sp0 and _r_sp0.Exists(0, 0)) else None
                    if _d_sp0 is not None:
                        sp_prev_doc_name = str(getattr(_d_sp0, "Name", "") or "").strip()
            except Exception:
                sp_prev_doc_name = ""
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
            if from_search:
                _clear_wv2_focus()
                if is_sp_before:
                    _SPOTIFY_PLAY_CACHE.clear()
        if (from_search or whatsapp_search_box) and text.strip():
            _LAST_SEARCH_TYPED = text.strip().lower()
            _LAST_SEARCH_TYPED_TS = time.monotonic()
        _LAST_SEARCH_CLICK_TS = 0.0
        _LAST_CLICKED_UI_TARGET = ""
        matched_search_rows: list[str] = []
        wa_no_results = False
        if submitted and text and from_search and not was_auth_field:
            t_start = time.monotonic()
            sp_play_btns: list[str] = []
            def _sp_live_doc_name() -> str:
                try:
                    with auto.UIAutomationInitializerInThread():
                        _r_dn = _uia_root("active")
                        _d_dn = _browser_document_root(_r_dn) if (_r_dn and _r_dn.Exists(0, 0)) else None
                        return str(getattr(_d_dn, "Name", "") or "").strip() if _d_dn is not None else ""
                except Exception:
                    return ""

            if is_sp_before:
                sp_q_toks = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", text.lower()) if len(t) >= 3]
                prev_doc_low = sp_prev_doc_name.lower()
                sp_was_search_page = ("search for " in prev_doc_low) and bool(
                    sp_q_toks and not all(tk in prev_doc_low for tk in sp_q_toks[:2])
                )
                time.sleep(0.10)
                _sp_cached_el = None
                _sp_poll_i = 0
                route_wait_cap = 2.30
                post_route_settled = False
                while (time.monotonic() - t_start) < 3.45 and _sp_poll_i < 2:
                    elapsed_sp = time.monotonic() - t_start
                    cur_dn = _sp_live_doc_name()
                    cur_dn_low = cur_dn.lower()
                    route_switched = bool(cur_dn and cur_dn != sp_prev_doc_name)
                    query_in_doc = bool(sp_q_toks and any(tk in cur_dn_low for tk in sp_q_toks))
                    if not route_switched and not query_in_doc:
                        if elapsed_sp < route_wait_cap and not _abort_wait(0.06):
                            continue
                        # Never scan stale pre-navigation Home/old-search cards while Spotify hasn't even switched routes!
                        break
                    if _sp_poll_i == 0 and not post_route_settled:
                        post_route_settled = True
                        if _abort_wait(0.24):
                            break
                    if (3.45 - (time.monotonic() - t_start)) < 0.25 and _sp_poll_i >= 1:
                        break
                    _sp_poll_i += 1
                    _SPOTIFY_PLAY_CACHE.clear()
                    use_cached_el = None
                    if _sp_poll_i == 1:
                        try:
                            with auto.UIAutomationInitializerInThread():
                                _r_sp_p = _uia_root("active")
                                if _r_sp_p and _r_sp_p.Exists(0, 0):
                                    _d_sp_p = _browser_document_root(_r_sp_p)
                                    _sp_cached_el = getattr(_d_sp_p if _d_sp_p is not None else _r_sp_p, "Element", None)
                        except Exception:
                            _sp_cached_el = None
                        use_cached_el = _sp_cached_el
                    sp_win_now = _active_window_title() or before
                    sp_play_btns = _find_spotify_play_buttons(
                        text, scope="active", limit=6, require_match=True, _cached_raw_el=use_cached_el, _win_title=sp_win_now
                    )
                    if sp_play_btns:
                        break
                    if _abort_wait(0.14):
                        break
            else:
                time.sleep(0.16)
                if before_thumb is not None:
                    while (time.monotonic() - t_start) < 0.36:
                        cur = _screen_thumb()
                        if cur is not None and _thumb_changed(before_thumb, cur):
                            time.sleep(0.06)
                            break
                        time.sleep(0.04)
            _non_sp_search_next = (
                "Search/filter results loaded. Do NOT click the search bar, 'Close search', or '✕' (closing/clearing resets your filter!). "
                "Inspect the returned screenshot, visible_elements, and numbered tags directly and click the matching result or slot "
                "(or call click_ui_element with near=...) without unnecessary scrolling if it is already visible."
            )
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
                            if is_sp_before
                            else _non_sp_search_next
                        )
                    ),
                },
                delay=0.0,
                before_thumb=before_thumb,
                force_wait=False,
                som=not bool(sp_play_btns),
                before_title=before,
                include_snapshot=not bool(is_sp_before),
            )
            if is_sp_before and not sp_play_btns and isinstance(res_payload, dict) and (time.monotonic() - t_start) < 4.50:
                fin_dn = _sp_live_doc_name()
                fin_dn_low = fin_dn.lower()
                if (fin_dn and fin_dn != sp_prev_doc_name) or (sp_q_toks and any(tk in fin_dn_low for tk in sp_q_toks)):
                    sp_win_fin = _active_window_title() or before
                    sp_play_btns = _find_spotify_play_buttons(text, scope="active", limit=6, require_match=True, _win_title=sp_win_fin)
                if sp_play_btns:
                    res_payload["matching_play_buttons"] = sp_play_btns
                    res_payload["next_step"] = (
                        f"Spotify results loaded. Click the exact matching track button directly via click_ui_element({{'name': {sp_play_btns[0]!r}}}) "
                        f"(candidates: {sp_play_btns}) — do NOT guess click_tag(tag_id), do NOT call bare 'Play' index=1/2, and do NOT re-search."
                    )
        else:
            matched_search_rows: list[str] = []
            wa_no_results = False
            if whatsapp_search_box and text.strip():
                needle_toks = [t for t in text.strip().lower().split() if len(t) >= 2]
                sw_q, sh_q = pyautogui.size()
                dl_wa_s = time.monotonic() + 0.70
                time.sleep(0.08)
                while time.monotonic() < dl_wa_s:
                    try:
                        with auto.UIAutomationInitializerInThread():
                            r_ws = _uia_root("active")
                            doc_ws = _browser_document_root(r_ws) if (r_ws and r_ws.Exists(0, 0)) else None
                            sr_ws = doc_ws if doc_ws is not None else r_ws
                            if sr_ws is not None and sr_ws.Exists(0, 0):
                                rows_ws = _uia_find_all_cached(
                                    sr_ws,
                                    ("DataItemControl", "ListItemControl", "ButtonControl", "TextControl"),
                                    budget=0.12,
                                    max_scan=240,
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
                                        and not any(bad in low_cn for bad in ("search", "type a message", "chats", "unread", "archived", "groups in common", "is also in this group"))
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
                    time.sleep(0.05)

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
                elif whatsapp_search_box or any(k in before.lower() for k in _SPLIT_CHAT_APP_HINTS):
                    payload["note"] = (
                        f"{prefix}Search/filter results are updated — do NOT click 'Chats', 'Search', 'End icon button', or unrelated tags. "
                        "If a matching chat is visible, click it immediately; if 'No chats, contacts or messages found' is shown (or no match appears), tell the user it was not found."
                    )
                else:
                    payload["note"] = (
                        "Filter/search results updated on screen. NEVER click 'Close search' / '✕' (that clears the filter!). "
                        "Inspect the returned screenshot, visible_elements, and tags directly and click the matching item or its slot (e.g. click_ui_element with near=...) without scrolling if already visible."
                    )
            is_fast_chat_send = bool(submitted and not is_search_flow and not was_auth_field and (foc_is_compose_box or "whatsapp" in before.lower()))
            is_inpage_filter_rich = bool(from_search and not whatsapp_search_box and text)
            res_payload, res_img = _verify_after_action(
                payload,
                delay=(
                    0.0 if (matched_search_rows or wa_no_results)
                    else (0.28 if (whatsapp_search_box or is_inpage_filter_rich)
                    else (0.04 if is_fast_chat_send
                    else (0.12 if submitted else 0.06)))
                ),
                before_thumb=before_thumb,
                force_wait=False,
                som=is_inpage_filter_rich,
                before_title=before,
                include_snapshot=is_inpage_filter_rich,
            )
        if res_payload.get("screen_changed") is False and before_thumb is not None and (matched_search_rows or wa_no_results):
            try:
                cur_th_w = _screen_thumb()
                if cur_th_w is not None and _thumb_changed(before_thumb, cur_th_w):
                    res_payload["screen_changed"] = True
            except Exception:
                pass
        if (
            res_payload.get("screen_changed") is False
            and submitted
            and not is_search_flow
            and not was_auth_field
            and before_thumb is not None
        ):
            time.sleep(0.08)
            try:
                cur_th_post = _screen_thumb()
                if cur_th_post is not None and _thumb_changed(before_thumb, cur_th_post):
                    res_payload["screen_changed"] = True
            except Exception:
                pass
        if res_payload.get("screen_changed") is False and text.strip():
            confirmed_in_input = False
            compose_cleared = False
            focused_is_real_input = False
            focused_is_protected = False
            value_definitely_empty = False
            recovery_edit_cand: tuple[int, int, str, object] | None = None
            needle_low = text.strip().lower()
            is_chat_send = bool(submitted and not is_search_flow and not was_auth_field and (foc_is_compose_box or any(k in before.lower() for k in _SPLIT_CHAT_APP_HINTS)))

            def _scan_input_state() -> None:
                nonlocal confirmed_in_input, compose_cleared, focused_is_real_input, focused_is_protected, value_definitely_empty, recovery_edit_cand
                confirmed_in_input = False
                compose_cleared = False
                focused_is_real_input = False
                focused_is_protected = False
                value_definitely_empty = False
                recovery_edit_cand = None
                try:
                    with auto.UIAutomationInitializerInThread():
                        foc_chk = auto.GetFocusedControl()
                        foc_ct_s = getattr(foc_chk, "ControlTypeName", "") if foc_chk else ""
                        if foc_chk and foc_ct_s in _FOCUSED_INPUT_TYPES and getattr(foc_chk, "HasKeyboardFocus", None) is not False:
                            focused_is_real_input = True
                            try:
                                focused_is_protected = bool(getattr(foc_chk, "IsPassword", False)) or was_auth_field
                            except Exception:
                                focused_is_protected = bool(was_auth_field)
                            val_chk = None
                            try:
                                vp_chk = foc_chk.GetValuePattern()
                                val_chk = vp_chk.Value if vp_chk is not None else None
                            except Exception:
                                val_chk = None
                            is_combo_submit = bool(
                                submitted
                                and is_search_flow
                                and foc_ct_s == "ComboBoxControl"
                                and (val_chk is None or not str(val_chk).strip())
                            )
                            if (isinstance(val_chk, str) and needle_low in val_chk.lower()) or (
                                focused_is_protected and isinstance(val_chk, str) and len(val_chk.strip()) >= len(text.strip())
                            ) or (submitted and not is_search_flow and not is_chat_send) or is_combo_submit:
                                confirmed_in_input = True
                                if submitted and not is_search_flow and (val_chk is None or not str(val_chk).strip()):
                                    compose_cleared = True
                            elif not is_search_flow and foc_is_compose_box and val_chk is None and not is_chat_send:
                                confirmed_in_input = True
                            elif focused_is_protected and val_chk is None:
                                confirmed_in_input = True
                            elif isinstance(val_chk, str) and needle_low not in val_chk.lower():
                                value_definitely_empty = not val_chk.strip()
                        if not confirmed_in_input and (
                            _is_wv2_focus_bridge(foc_chk)
                            or _is_doc_focus_bridge(foc_chk)
                            or not focused_is_real_input
                        ):
                            root_chk = _uia_root("active")
                            if root_chk and root_chk.Exists(0, 0):
                                doc_chk = _browser_document_root(root_chk)
                                if submitted and is_search_flow and doc_chk is not None:
                                    dn_chk = str(getattr(doc_chk, "Name", "") or "").lower()
                                    q_toks_chk = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", needle_low) if len(t) >= 3]
                                    if (sp_prev_doc_name and dn_chk and dn_chk != sp_prev_doc_name.lower()) or (q_toks_chk and all(tk in dn_chk for tk in q_toks_chk)):
                                        confirmed_in_input = True
                                sr_chk = doc_chk if doc_chk is not None else root_chk
                                raw_chk = getattr(sr_chk, "Element", None)
                                if not confirmed_in_input and raw_chk is not None:
                                    import uiautomation.uiautomation as _uc
                                    uia_chk = _uc._AutomationClient.instance().IUIAutomation
                                    cond_chk = uia_chk.CreateOrConditionFromArray([
                                        uia_chk.CreatePropertyCondition(_uc.PropertyId.ControlTypeProperty, _uc.ControlType.EditControl),
                                        uia_chk.CreatePropertyCondition(_uc.PropertyId.ControlTypeProperty, _uc.ControlType.ComboBoxControl),
                                    ])
                                    cr_chk = uia_chk.CreateCacheRequest()
                                    cr_chk.AddProperty(_uc.PropertyId.NameProperty)
                                    cr_chk.AddProperty(_uc.PropertyId.ControlTypeProperty)
                                    cr_chk.AddProperty(_uc.PropertyId.BoundingRectangleProperty)
                                    cr_chk.AddProperty(_uc.PropertyId.IsOffscreenProperty)
                                    arr_chk = raw_chk.FindAllBuildCache(4, cond_chk, cr_chk)
                                    best_rec: tuple[tuple[int, int, int], tuple[int, int, str, object]] | None = None
                                    for i_chk in range(arr_chk.Length if arr_chk else 0):
                                        el_chk = arr_chk.GetElement(i_chk)
                                        if el_chk.CachedIsOffscreen:
                                            continue
                                        try:
                                            en_c = (el_chk.CachedName or "").strip()
                                            en_low_c = en_c.lower()
                                            if _is_browser_address_bar_name(en_low_c):
                                                continue
                                            ctrl_chk = auto.Control.CreateControlFromElement(el_chk)
                                            v_c = None
                                            try:
                                                vp_c = ctrl_chk.GetValuePattern()
                                                v_c = vp_c.Value if vp_c is not None else None
                                            except Exception:
                                                v_c = None
                                            if isinstance(v_c, str) and needle_low in v_c.lower():
                                                confirmed_in_input = True
                                                break
                                            is_ed_c = el_chk.CachedControlType == _uc.ControlType.EditControl
                                            rc_c = el_chk.CachedBoundingRectangle
                                            is_comp_rec = is_chat_send and any(w in en_low_c for w in _COMPOSE_INPUT_EXCLUDE_WORDS)
                                            if (
                                                is_ed_c
                                                and rc_c
                                                and (rc_c.right - rc_c.left) > 8
                                                and (rc_c.bottom - rc_c.top) > 8
                                                and (v_c is None or not str(v_c).strip())
                                                and (
                                                    (last_clicked_field and (last_clicked_field in en_low_c or en_low_c in last_clicked_field or not en_low_c))
                                                    or is_comp_rec
                                                )
                                            ):
                                                nm_rk = 0 if (is_comp_rec or (en_low_c and (last_clicked_field == en_low_c or last_clicked_field in en_low_c))) else (1 if en_low_c else 2)
                                                cand_rc = ((nm_rk, -int(rc_c.top) if is_chat_send else int(rc_c.top), int(rc_c.left)), ((int(rc_c.left) + int(rc_c.right)) // 2, (int(rc_c.top) + int(rc_c.bottom)) // 2, en_c, ctrl_chk))
                                                if best_rec is None or cand_rc[0] < best_rec[0]:
                                                    best_rec = cand_rc
                                        except Exception:
                                            continue
                                    if best_rec is not None:
                                        recovery_edit_cand = best_rec[1]
                except Exception:
                    pass

            _scan_input_state()
            if (
                not confirmed_in_input
                and (not submitted or is_chat_send)
                and not was_auth_field
                and recovery_edit_cand is not None
            ):
                try:
                    rx_c, ry_c, rname_c, rctrl_c = recovery_edit_cand
                    pyautogui.moveTo(rx_c, ry_c, duration=0.02)
                    pyautogui.click(rx_c, ry_c, button="left")
                    try:
                        with auto.UIAutomationInitializerInThread():
                            rctrl_c.SetFocus()
                    except Exception:
                        pass
                    time.sleep(0.06)
                    before_chat_app = any(w in before.lower() for w in ("whatsapp", "slack", "discord", "telegram", "teams", "instagram"))
                    _type_unicode_text(text, animate=True, allow_paste=False, soft_newline=before_chat_app)
                    if submitted:
                        pyautogui.press("enter")
                    time.sleep(0.12 if submitted else 0.08)
                    if before_thumb is not None:
                        cur_rec = _screen_thumb()
                        if cur_rec is not None and _thumb_changed(before_thumb, cur_rec):
                            res_payload["screen_changed"] = True
                            confirmed_in_input = True
                            if submitted and is_chat_send:
                                compose_cleared = True
                                _record_wv2_focus("compose")
                    if not confirmed_in_input:
                        _scan_input_state()
                    if confirmed_in_input:
                        res_payload["recovered_input_focus"] = True
                        rec_img = capture_screen_jpeg_b64(grid=True)
                        if rec_img:
                            res_img = rec_img
                except Exception:
                    pass
            if not confirmed_in_input and is_chat_send:
                _clear_wv2_focus()

            if confirmed_in_input:
                res_payload["screen_changed"] = True
                res_payload.pop("warning", None)
                if compose_cleared or (submitted and foc_is_compose_box and not is_search_flow):
                    res_payload["screen_changed"] = True
                    res_payload["message_sent"] = True
                    res_payload["note"] = "Message sent cleanly; compose box stays focused for direct follow-up replies."
                elif not (submitted and is_search_flow):
                    res_payload["confirmed_in_input"] = True
                    res_payload["note"] = (
                        "Typed into the focused input field — click the submit/next button ONCE and wait "
                        "(do NOT re-click the input box or re-type the same text)."
                    )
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
            elif (submitted and not was_auth_field) or is_search_flow or value_definitely_empty or not focused_is_real_input:
                res_payload["ok"] = False
                res_payload["input_not_focused"] = True
                res_payload.pop("search_submitted", None)
                res_payload.pop("next_step", None)
                res_payload.pop("note", None)
                res_payload.pop("warning", None)
                res_payload["error"] = (
                    "Typed text did not appear on screen (screen_changed=False — no input/search box was focused). "
                    "Do NOT claim you typed or searched! Inspect the numbered SoM tags or available_elements and click the actual Edit box before calling type_text."
                )
                if not res_payload.get("tags"):
                    som_img = capture_screen_jpeg_b64(grid=True, som=True)
                    som_tags = get_som_tags_summary()
                    if som_img:
                        res_img = som_img
                    if som_tags:
                        res_payload["tags"] = som_tags
            else:
                res_payload.pop("warning", None)
                res_payload["confirmed_in_input"] = True
                res_payload["note"] = (
                    "Typed into the focused input field — click the submit/next button ONCE and wait "
                    "(do NOT re-click the input box or re-type the same text)."
                )
        return res_payload, res_img

    if name == "press_hotkey":
        keys = [KEY_ALIASES.get(str(k).lower().strip(), str(k).lower().strip()) for k in (args.get("keys") or []) if str(k).strip()]
        if not keys:
            return {"ok": False, "error": "No keys provided."}, None
        requested_repeat = max(1, int(float(args.get("repeat") or 1)))
        repeat = min(60, requested_repeat)
        win_low = _active_window_title().lower()
        t_keys = tuple(keys)
        if sorted(t_keys) == ["alt", "f4"]:
            alt_f4_err = _check_safe_alt_f4(_active_window_title(), _LAST_USER_UTTERANCE)
            if alt_f4_err:
                return {
                    "ok": False,
                    "blocked_unsafe_alt_f4": True,
                    "error": alt_f4_err,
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
        verify_action_singles = {("escape",), ("delete",), ("enter",), ("home",), ("end",), ("f2",), ("f5",), ("f11",), ("f12",)} | media_toggle_hotkeys | fullscreen_hotkeys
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
        raw_amount = int(float(args.get("amount") or -400))
        direction = str(args.get("direction") or "vertical").strip().lower()
        horiz = direction.startswith("h") or direction in ("left", "right", "sideways")
        if direction == "down":
            amount = -abs(raw_amount)
        elif direction == "up":
            amount = abs(raw_amount)
        elif direction == "right":
            amount = -abs(raw_amount)
        elif direction == "left":
            amount = abs(raw_amount)
        else:
            amount = raw_amount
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
            som=True,
            include_snapshot=False,
        )
        if res_scr.get("screen_changed") is False:
            res_scr["note"] = (
                "The screen did not scroll (either already at the scroll limit or (x, y) is not over the scrollable panel). "
                "Inspect the screenshot before scrolling again and do NOT invert scroll direction unnecessarily."
            )
        return res_scr, img_scr

    return {"ok": False, "error": f"Unknown tool: {name}"}, None

