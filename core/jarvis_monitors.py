"""Jarvis WhatsApp automation, Gemini decision watcher manager, and File Open dialog helpers."""


from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from PIL import Image
    from PIL import ImageGrab
    import base64
    import ctypes
    from features import disk_assistant
    import io
    import json
    from features import llm_router
    import numpy as np
    import os
    import pyautogui
    import re
    import threading
    import time
    import uiautomation as auto
    from core.jarvis_apps import (
        KEY_ALIASES,
        _activate_window,
        _all_browser_windows,
        _canonical_app_key,
        _clean_spoken_text,
        _find_app_window,
        _fold_ascii,
        _get_browser_tabs,
        _matching_windows,
        _report_status,
        _run_manage_tabs,
        _type_unicode_text,
        _window_browser_key,
        _window_class_and_exe,
    )
    from core.jarvis_media import (
        _COMPOSE_INPUT_EXCLUDE_WORDS,
        _FOCUSED_INPUT_TYPES,
        _SPLIT_CHAT_APP_HINTS,
        _clear_wv2_focus,
        _ensure_input_control_focused,
        _find_search_edit,
        _focused_input_info,
        _is_wv2_focus_bridge,
        _record_wv2_focus,
    )
    from core.jarvis_prompts import _decision_model, _fast_model, _planner_model, load_gemini_keys
    from core.jarvis_tools import run_tool
    from core.jarvis_vision import (
        APP_EXIT,
        _SEARCH_INPUT_HINTS,
        _active_window_hwnd,
        _active_window_title,
        _browser_document_root,
        _find_any_ui_elements,
        _find_ui_elements_by_name,
        _is_browser_address_bar_name,
        _is_search_box_target_name,
        _ocr_extract_lines,
        _screen_thumb,
        _thumb_changed,
        _uia_find_all_cached,
        _uia_root,
        _verify_after_action,
        _webview2_child_hwnd,
        capture_screen_jpeg_b64,
    )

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

    def _build_prompt(inc: str, ctx: list[str], dlg: list[str] | tuple[str, ...]) -> str:
        dlg_block = ("Recent conversation:\n" + "\n".join(dlg[-6:]) + "\n") if dlg else f"Recent incoming messages: {json.dumps(ctx[-4:], ensure_ascii=False)}\n"
        return (
            f"Friend/Contact: {friend_name or 'Friend'}\n"
            f"{dlg_block}"
            f"Newest incoming message to reply to: {inc}\n"
            f"User instruction: {instruction or 'Reply naturally and relevantly.'}\n"
            f"Do NOT repeat any of these previous replies: {list(avoid_replies)[-6:]}\n"
            "Write a fresh, directly relevant 1-line reply:"
        )

    def _build_body(inc: str, ctx: list[str], dlg: list[str] | tuple[str, ...]) -> bytes:
        return json.dumps({
            "systemInstruction": {"parts": [{"text": sys_msg}]},
            "contents": [{"role": "user", "parts": [{"text": _build_prompt(inc, ctx, dlg)}]}],
            "generationConfig": {"temperature": 0.65, "maxOutputTokens": 96},
        }).encode("utf-8")

    mode_wr, groq_keys_wr = llm_router.route_config("WA_REPLY_PROVIDER")
    if mode_wr in ("groq", "auto"):
        if groq_keys_wr:
            raw_g, _ = llm_router.call_groq_chat(
                feature_key="WA_REPLY_PROVIDER",
                system_text=sys_msg,
                user_text=_build_prompt(incoming_text, recent_context, recent_dialogue),
                vision=False,
                temperature=0.65,
                max_tokens=96,
                timeout=4.5,
                api_keys=groq_keys_wr,
            )
            clean_g = _clean_spoken_text(raw_g).strip().strip('"').strip("'")
            clean_g = " ".join(clean_g.splitlines()).strip()
            if clean_g:
                return clean_g
        if mode_wr == "groq":
            return ""

    candidates = list(dict.fromkeys([_fast_model(), _planner_model()]))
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
        wa_w = _find_app_window("whatsapp", exclude_browsers=True) or _find_app_window("whatsapp", exclude_browsers=False)
        if wa_w:
            _activate_window(wa_w)
            time.sleep(0.12)
        else:
            return {"ok": False, "error": "WhatsApp window is not open."}

    if sidebar_hit is not None:
        _clear_wv2_focus()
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
            elif _is_wv2_focus_bridge(fc):
                ok_c, _, _ = _focused_input_info("type a message")
                if ok_c:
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
        _record_wv2_focus("compose")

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



def _normalize_wa_contact_target(target_friend: str) -> tuple[str, bool, str]:
    """Normalize a WhatsApp target name and detect self-chat aliases ('You', 'my number', 'myself')."""
    import re as _re_wa

    tgt = " ".join(str(target_friend or "").strip().split())
    if not tgt:
        return "", False, ""
    low = tgt.lower()
    is_self = bool(
        _re_wa.fullmatch(
            r"(?:you|me|myself|self|(?:my|my\s+own|own|naa)\s+(?:number|chat|wa|whatsapp))",
            low,
        )
        or "(you)" in low
        or "message yourself" in low
    )
    if is_self and not _re_wa.search(r"\d{5,}", tgt):
        return tgt, True, "You"
    return tgt, is_self, tgt


def _wa_state_matches_target(
    state: dict,
    tgt: str,
    is_self: bool,
    scope: str = "active",
    require_identity: bool = True,
) -> bool:
    """Return True only when WhatsApp has an open compose box matching tgt (never passive announcement groups)."""
    import re as _re_wa

    comp = str(state.get("compose_name") or "").strip()
    if not comp:
        return False
    if not tgt:
        return True
    hdr = str(state.get("header_contact") or "").strip()
    hdr_l = hdr.lower()
    comp_l = comp.lower()
    digits_t = _re_wa.sub(r"\D+", "", tgt)
    if is_self:
        self_pat = r"(?:^you\b|\(you\)|message yourself|\bto\s+you\b)"
        if _re_wa.search(self_pat, hdr_l) or _re_wa.search(self_pat, comp_l):
            return True
        if digits_t and len(digits_t) >= 4:
            if digits_t[-4:] in _re_wa.sub(r"\D+", "", hdr_l) or digits_t[-4:] in _re_wa.sub(r"\D+", "", comp_l):
                return True
        pane_x = int(state.get("pane_x") or 320)
        try:
            hdr_self = _find_any_ui_elements(("message yourself", "(you)"), scope=scope)
            max_hdr_y = int((pyautogui.size()[1] or 1080) * 0.22)
            for h_el in hdr_self:
                if int(h_el.get("cx", 0)) >= pane_x and int(h_el.get("cy", 9999)) < max_hdr_y:
                    return True
        except Exception:
            pass
        if not require_identity and not hdr_l and comp_l in ("type a message", "write a message"):
            return True
        return False

    clean_t = _re_wa.sub(r"\([^)]*\)", " ", tgt.lower()).strip()
    toks = [tk for tk in _re_wa.findall(r"[a-z0-9\u0c00-\u0c7f]+", clean_t) if len(tk) >= 2]
    hay = f"{hdr_l} {comp_l}"
    if toks:
        if all(_re_wa.search(rf"\b{_re_wa.escape(tk)}\b", hay) for tk in toks[:3]):
            return True
        if len(toks) == 1 and toks[0] in hay:
            return True
    elif tgt.lower() in hay:
        return True
    if digits_t and len(digits_t) >= 4 and (
        digits_t[-4:] in _re_wa.sub(r"\D+", "", hdr_l) or digits_t[-4:] in _re_wa.sub(r"\D+", "", comp_l)
    ):
        return True
    if not require_identity and not hdr_l and comp_l in ("type a message", "write a message"):
        return True
    return False


def _wa_pick_sidebar_candidate(
    rows: list[tuple[str, str, int, int]],
    sw: int,
    sh: int,
    tgt: str,
    is_self: bool,
) -> tuple[int, int] | None:
    """Pick the highest-scoring WhatsApp sidebar row, excluding left navigation icons and group banners."""
    import re as _re_wa

    sw_v = sw or 1920
    sh_v = sh or 1080
    rail_cut = int(sw_v * 0.055)
    max_x = int(sw_v * 0.48)
    min_y = int(sh_v * 0.13)
    t_low = tgt.lower()
    clean_t = _re_wa.sub(r"\([^)]*\)", " ", t_low).strip()
    toks = [tk for tk in _re_wa.findall(r"[a-z0-9\u0c00-\u0c7f]+", clean_t) if len(tk) >= 2]
    digits_t = _re_wa.sub(r"\D+", "", tgt)

    best_score = -1
    best_xy: tuple[int, int] | None = None
    best_sort = (10**9, 10**9)
    for cname, ctype, cx, cy in rows:
        if cx < rail_cut or cx >= max_x or cy < min_y:
            continue
        low_cn = str(cname or "").strip().lower()
        if not low_cn or any(
            bad in low_cn
            for bad in (
                "groups in common",
                "is also in this group",
                "see more chat history",
                "search or start",
                "archived",
            )
        ):
            continue
        type_bonus = 30 if ctype in ("DataItemControl", "DataItem", "ListItemControl", "ListItem", "TableItemControl", "TableItem") else (10 if "Button" in ctype else 0)
        match_score = 0
        if is_self:
            if _re_wa.search(r"(?:^you\b|\(you\)|message yourself)", low_cn):
                match_score = 80 if ("(you)" in low_cn or "message yourself" in low_cn) else 50
            elif digits_t and len(digits_t) >= 4 and digits_t[-4:] in _re_wa.sub(r"\D+", "", low_cn):
                match_score = 60
            else:
                continue
        else:
            if low_cn == t_low or low_cn.startswith(t_low + " "):
                match_score = 60
            elif toks and all(_re_wa.search(rf"\b{_re_wa.escape(tk)}\b", low_cn) for tk in toks[:3]):
                match_score = 45
            elif digits_t and len(digits_t) >= 4 and digits_t[-4:] in _re_wa.sub(r"\D+", "", low_cn):
                match_score = 40
            elif t_low in low_cn:
                match_score = 25
            else:
                continue
        total_score = match_score + type_bonus
        sort_key = (cy, cx)
        if total_score > best_score or (total_score == best_score and sort_key < best_sort):
            best_score = total_score
            best_xy = (cx, cy)
            best_sort = sort_key
    return best_xy


def _click_and_verify_wa_chat(cx: int, cy: int, tgt: str, is_self: bool) -> bool:
    """Click a WhatsApp chat row and poll briefly until its compose box and header mount."""
    for attempt in range(2):
        pyautogui.moveTo(cx, cy, duration=0.015)
        pyautogui.click(cx, cy, button="left")
        dl = time.monotonic() + (0.50 if attempt == 0 else 0.40)
        time.sleep(0.14)
        while time.monotonic() < dl:
            st_chk, _sw_chk, _sh_chk = _read_whatsapp_structured_state(scope="active")
            if _wa_state_matches_target(st_chk, tgt, is_self, scope="active", require_identity=False):
                _record_wv2_focus("compose")
                return True
            time.sleep(0.06)
    return False


def _ensure_target_app_focused(app_name: str, launch_wait: float = 0.20) -> tuple[bool, str, str]:
    """Activate an open window/browser tab matching app_name, or launch it cleanly via open_app."""
    req = " ".join(str(app_name or "").strip().split())
    win_t = _active_window_title()
    if not req:
        return True, win_t, ""
    canon_req = _canonical_app_key(req).lower()
    req_low = req.lower()
    win_low = win_t.lower()
    if (canon_req and canon_req in win_low) or req_low in win_low:
        return True, win_t, ""

    tgt_w = _find_app_window(req, exclude_browsers=True) or _find_app_window(req, exclude_browsers=False)
    if tgt_w:
        _activate_window(tgt_w)
        time.sleep(0.12)
        return True, _active_window_title(), ""

    tab_target = req if len(req) > 3 else req.title()
    tab_res, _ = _run_manage_tabs({"action": "switch", "target": tab_target})
    if tab_res.get("ok"):
        time.sleep(0.15)
        return True, _active_window_title(), ""

    op_res, _ = run_tool("open_app", {"name": req})
    if not op_res.get("ok"):
        return False, win_t, str(op_res.get("error") or f"Could not open or focus '{req}'.")

    if op_res.get("still_opening"):
        dl_open = time.monotonic() + 1.80
        while time.monotonic() < dl_open:
            cur_t = _active_window_title()
            cur_l = cur_t.lower()
            if (canon_req and canon_req in cur_l) or req_low in cur_l:
                time.sleep(max(0.25, float(launch_wait)))
                return True, _active_window_title(), ""
            time.sleep(0.08)
    time.sleep(max(0.15, float(launch_wait)))
    return True, _active_window_title(), ""


def _select_split_chat_target(win_t: str, target_friend: str) -> tuple[bool, str]:
    """Select target_friend cleanly in a non-WhatsApp split-pane chat app (Telegram, Discord, Slack, Teams, etc.)."""
    tgt = " ".join(str(target_friend or "").strip().split())
    if not tgt:
        return True, ""
    sw, sh = pyautogui.size()
    sw_v, sh_v = sw or 1920, sh or 1080
    rail_cut = int(sw_v * 0.045)
    max_x = int(sw_v * 0.48)
    min_y = int(sh_v * 0.14)
    tgt_low = tgt.lower()

    if tgt_low in win_t.lower():
        return True, ""

    def _pick_row(min_row_y: int) -> dict | None:
        hits = _find_ui_elements_by_name(tgt, scope="active", allow_fuzzy=True)
        if any(
            int(h.get("cx", 0)) >= int(sw_v * 0.35) and int(h.get("cy", 9999)) < int(sh_v * 0.18)
            for h in hits
        ):
            return {"already_open": True}
        rows = [
            h for h in hits
            if rail_cut <= int(h.get("cx", 0)) < max_x and int(h.get("cy", 0)) >= min_row_y
        ]
        if not rows:
            return None
        rows.sort(key=lambda h: (0 if tgt_low == (h.get("name") or "").strip().lower() else 1, int(h.get("cy", 0))))
        return rows[0]

    picked = _pick_row(min_y)
    if picked is not None:
        if picked.get("already_open"):
            return True, ""
        pyautogui.moveTo(picked["cx"], picked["cy"], duration=0.015)
        pyautogui.click(picked["cx"], picked["cy"], button="left")
        time.sleep(0.22)
        return True, ""

    srch = _find_search_edit(scope="active", split_sidebar=True)
    if srch and _ensure_input_control_focused(srch[0]["name"], srch[0]["cx"], srch[0]["cy"], scope="active", retry_click=True, settle_timeout=0.16):
        pyautogui.hotkey("ctrl", "a")
        pyautogui.press("backspace")
        _type_unicode_text(tgt, animate=False, allow_paste=True, interval=0.0)
        time.sleep(0.28)
        picked2 = _pick_row(int(sh_v * 0.18))
        if picked2 is not None and not picked2.get("already_open"):
            pyautogui.moveTo(picked2["cx"], picked2["cy"], duration=0.015)
            pyautogui.click(picked2["cx"], picked2["cy"], button="left")
            time.sleep(0.22)
            return True, ""

    return False, f"Could not find chat or channel '{tgt}' in '{win_t}'."


def _ensure_whatsapp_ready_and_chat(target_friend: str = "", sidebar_hit: dict | None = None) -> tuple[bool, str]:
    """Activate WhatsApp (desktop or browser tab) and open target_friend chat with minimal latency."""
    ok_app, _win_wa, err_app = _ensure_target_app_focused("WhatsApp", launch_wait=0.35)
    if not ok_app:
        return False, err_app or "WhatsApp is not open."

    if sidebar_hit is not None:
        pyautogui.moveTo(sidebar_hit["cx"], sidebar_hit["cy"], duration=0.015)
        pyautogui.click(sidebar_hit["cx"], sidebar_hit["cy"], button="left")
        time.sleep(0.15)
        return True, ""

    tgt, is_self, search_q = _normalize_wa_contact_target(target_friend)
    st, sw_s, sh_s = _read_whatsapp_structured_state(scope="active")
    if not tgt:
        if str(st.get("compose_name") or "").strip():
            return True, ""
        # Give freshly activated WhatsApp a brief moment to expose compose edit control before failing
        dl_c = time.monotonic() + 0.35
        while time.monotonic() < dl_c:
            time.sleep(0.06)
            st, sw_s, sh_s = _read_whatsapp_structured_state(scope="active")
            if str(st.get("compose_name") or "").strip():
                return True, ""
        return True, ""

    if _wa_state_matches_target(st, tgt, is_self, scope="active", require_identity=True):
        return True, ""

    # Sidebar visible direct click (faster than searching): check structured sidebar rows + pane items
    sidebar_candidates: list[tuple[str, str, int, int]] = [
        (str(r[0]), "DataItemControl", int(r[1]), int(r[2]))
        for r in (st.get("sidebar_rows") or [])
    ]
    sw, sh = sw_s, sh_s
    picked_xy = _wa_pick_sidebar_candidate(sidebar_candidates, sw, sh, search_q, is_self)
    if picked_xy is None:
        items, sw_i, sh_i = _collect_wa_pane_items("active", allow_wa_window=True)
        sw = sw_i or sw
        sh = sh_i or sh
        pane_rows = [
            (str(row[0] or ""), str(row[1] or ""), int(row[2]), int(row[3]))
            for row in items
            if str(row[1] or "") in ("ListItemControl", "DataItemControl", "ButtonControl")
        ]
        picked_xy = _wa_pick_sidebar_candidate(pane_rows, sw, sh, search_q, is_self)

    if picked_xy is not None:
        if _click_and_verify_wa_chat(picked_xy[0], picked_xy[1], tgt, is_self):
            return True, ""

    # Search sidebar chat box cleanly and select matching row
    srch = _find_any_ui_elements(("search or start a new chat", "search"), scope="active", pref_types=("Edit", "ComboBox"))
    if not srch:
        srch = _find_search_edit(scope="active", split_sidebar=True)
    if not srch:
        return False, f"Could not find WhatsApp search box to open '{tgt}'."
    if not _ensure_input_control_focused(srch[0]["name"], srch[0]["cx"], srch[0]["cy"], scope="active", retry_click=True, settle_timeout=0.15):
        return False, "Failed to focus WhatsApp search box."
    _record_wv2_focus("search")
    pyautogui.hotkey("ctrl", "a")
    pyautogui.press("backspace")
    _type_unicode_text(search_q, animate=False, allow_paste=True, interval=0.0)
    time.sleep(0.28)
    hits = _find_ui_elements_by_name(search_q.lower(), scope="active", allow_fuzzy=True)
    search_rows = [
        (str(h.get("name") or ""), str(h.get("type") or ""), int(h["cx"]), int(h["cy"]))
        for h in hits
    ]
    row_xy = _wa_pick_sidebar_candidate(search_rows, sw, sh, search_q, is_self)
    if row_xy is None:
        return False, f"Contact '{tgt}' not found in WhatsApp."
    if not _click_and_verify_wa_chat(row_xy[0], row_xy[1], tgt, is_self):
        return False, f"Clicked '{tgt}' in WhatsApp, but its chat compose box did not open."
    return True, ""


def _user_requested_file_dialog(utterance: str) -> bool:
    """Return True only when the user explicitly asked to open/use the Windows File Open dialog."""
    low = " ".join(str(utterance or "").strip().lower().split())
    if not low:
        return False
    return bool(
        re.search(
            r"\b(?:open|show|use)\s+(?:the\s+|a\s+)?(?:file\s+)?(?:dialog|picker|chooser|browse\s+window)\b"
            r"|\bfile\s+open\s+dialog\b|\bopen\s+file\s+dialog\b|\bbrowse\s+files?\b",
            low,
        )
    )


def _focus_active_paste_target(window_title: str = "") -> tuple[bool, str]:
    """Focus the active app's message/composer input box (without touching address/search bars) prior to Ctrl+V file paste."""
    win_t = window_title or _active_window_title()
    win_low = win_t.lower()
    if "file explorer" in win_low or ":\\" in win_t:
        return True, win_t
    try:
        foc_ok, _, foc_type = _focused_input_info()
        if foc_ok:
            return True, foc_type
    except Exception:
        pass
    try:
        sw, sh = pyautogui.size()
        with auto.UIAutomationInitializerInThread():
            root = _uia_root("active")
            if not root or not root.Exists(0, 0):
                return False, ""
            doc = _browser_document_root(root)
            sr = doc if doc is not None else root
            edits = _uia_find_all_cached(
                sr,
                ("EditControl", "RichEditBoxControl", "ComboBoxControl"),
                include_unnamed=True,
                budget=0.16,
                max_scan=200,
            ) or []
        cands: list[tuple[tuple[int, int, int], tuple[str, int, int]]] = []
        for en, _et, ex, ey in edits:
            low = " ".join((en or "").strip().lower().split())
            if _is_browser_address_bar_name(low) or _is_search_box_target_name(low):
                continue
            if any(h in low for h in _SEARCH_INPUT_HINTS):
                continue
            is_comp = any(w in low for w in _COMPOSE_INPUT_EXCLUDE_WORDS) or any(
                k in low for k in ("ask anything", "message", "prompt", "reply", "comment", "caption", "chat", "type")
            )
            in_bottom = ey >= int(sh * 0.45)
            cands.append(((0 if is_comp else 1, 0 if in_bottom else 1, -ey), (en or "composer", ex, ey)))
        if cands:
            cands.sort(key=lambda item: item[0])
            ename, ecx, ecy = cands[0][1]
            _ensure_input_control_focused(ename, ecx, ecy, scope="active", retry_click=True, settle_timeout=0.16)
            return True, ename
    except Exception:
        pass
    return False, ""


def _wait_paste_preview_and_send(
    caption: str = "",
    send: bool = True,
    is_wa: bool = False,
    fname: str = "",
    timeout: float = 1.60,
    before_thumb: np.ndarray | None = None,
    require_strong_preview: bool = False,
) -> tuple[bool, str]:
    """Wait until clipboard attachment preview/card appears, apply optional caption, click Send/Enter, and verify preview closed."""
    dl = time.monotonic() + max(0.35, float(timeout))
    preview_ready = False
    send_btn = None
    cap_seen_at = 0.0
    stem = os.path.splitext(os.path.basename(fname or ""))[0].lower().strip()
    sw, sh = pyautogui.size()

    def _scan_preview_controls() -> tuple[bool, dict | None, bool, bool]:
        cap_hits = _find_any_ui_elements(
            ("add a caption", "add caption", "type a message", "add a comment"),
            scope="active",
            pref_types=("Edit", "RichEditBox", "Text"),
        )
        has_c = any(
            w in (e["name"] or "").lower()
            for e in cap_hits
            for w in ("add a caption", "add caption", "add a comment")
        )
        sends_raw = _find_any_ui_elements(
            ("send", "send message", "upload", "post"),
            scope="active",
            pref_types=("Button", "MenuItem", "Image", "Pane"),
        )
        sends = [
            b for b in sends_raw
            if not any(v in b["name"].lower() for v in ("voice", "record", "audio", "whatsapp"))
            and (
                b["name"].strip().lower() in ("send", "send message", "upload", "post")
                or b["name"].strip().lower().startswith("send ")
            )
        ]
        sends.sort(key=lambda b: (b["cy"], b["cx"]))
        s_btn = sends[-1] if sends else None
        has_file_card = False
        if not is_wa and (stem and len(stem) >= 3):
            file_hits = _find_ui_elements_by_name(stem, scope="active", allow_fuzzy=False)
            has_file_card = any(h["cy"] >= int(sh * 0.25) for h in file_hits)
        chg = before_thumb is None or _thumb_changed(before_thumb, _screen_thumb())
        return has_c, s_btn, has_file_card, chg

    while time.monotonic() < dl:
        has_cap, send_btn, has_file_card, changed = _scan_preview_controls()
        now_w = time.monotonic()
        if send_btn is not None and (has_cap or has_file_card or changed):
            preview_ready = True
            break
        if has_cap:
            if cap_seen_at <= 0.0:
                cap_seen_at = now_w
            # Give the preview overlay up to 0.65s after "Add a caption" mounts so the Send Button finishes rendering.
            if (now_w - cap_seen_at) >= 0.65 or (dl - now_w) <= 0.08:
                preview_ready = True
                break
        elif not is_wa and (has_file_card or (not require_strong_preview and changed and (now_w + timeout - dl) >= 0.35)):
            preview_ready = True
            break
        time.sleep(0.05)

    if not preview_ready:
        return False, "no_preview"

    if caption:
        cap_edits = _find_any_ui_elements(("add a caption", "add caption", "add a comment", "type a message", "message"), scope="active", pref_types=("Edit", "RichEditBox"))
        if cap_edits:
            cap_tgt = max(cap_edits, key=lambda c: c["cy"])
            _ensure_input_control_focused(cap_tgt["name"], cap_tgt["cx"], cap_tgt["cy"], scope="active", retry_click=False, settle_timeout=0.10)
        _type_unicode_text(caption, animate=False, allow_paste=True, interval=0.0, soft_newline=True)
        time.sleep(0.05)

    if not send:
        return True, "preview_attached"

    def _is_preview_still_open() -> bool:
        has_c2, _, _, _ = _scan_preview_controls()
        return has_c2

    def _wait_sent_settled(th_before_send: np.ndarray | None) -> bool:
        dl_s = time.monotonic() + 0.65
        while time.monotonic() < dl_s:
            has_c_chk, _, _, _ = _scan_preview_controls()
            if is_wa:
                if not has_c_chk and (th_before_send is None or _thumb_changed(th_before_send, _screen_thumb())):
                    return True
            else:
                if not has_c_chk:
                    if th_before_send is None or _thumb_changed(th_before_send, _screen_thumb()):
                        return True
            time.sleep(0.05)
        return not _is_preview_still_open()

    th_before_click = _screen_thumb()
    if send_btn is not None:
        pyautogui.moveTo(send_btn["cx"], send_btn["cy"], duration=0.015)
        pyautogui.click(send_btn["cx"], send_btn["cy"], button="left")
        if _wait_sent_settled(th_before_click):
            return True, "preview_send_button"

    # Re-scan once for Send button (e.g. if caption focus finished mounting it) before Enter fallback
    _, send_btn2, _, _ = _scan_preview_controls()
    if send_btn2 is not None:
        th_b2 = _screen_thumb()
        pyautogui.moveTo(send_btn2["cx"], send_btn2["cy"], duration=0.015)
        pyautogui.click(send_btn2["cx"], send_btn2["cy"], button="left")
        if _wait_sent_settled(th_b2):
            return True, "preview_send_button"

    # For general composers/chats (and caption preview where Send button uses custom icon), press Enter if appropriate
    win_l_now = _active_window_title().lower()
    is_doc_or_explorer = any(d in win_l_now for d in ("notepad", "word", "file explorer", "paint"))
    if (is_wa or has_cap or not is_doc_or_explorer):
        th_b_ent = _screen_thumb()
        pyautogui.press("enter")
        if _wait_sent_settled(th_b_ent):
            return True, "preview_send_enter"

    # Last clean UIA check in bottom-right corner if WhatsApp-style preview modal is STILL visibly open
    if is_wa and _is_preview_still_open():
        try:
            with auto.UIAutomationInitializerInThread():
                r_sb = _uia_root("active")
                sr_sb = (_browser_document_root(r_sb) or r_sb) if (r_sb and r_sb.Exists(0, 0)) else None
                if sr_sb is not None and sr_sb.Exists(0, 0):
                    br_btns = _uia_find_all_cached(sr_sb, ("ButtonControl",), include_unnamed=True, budget=0.14, max_scan=180) or []
                    corner_btns = [
                        (bn, bx, by) for bn, _bt, bx, by in br_btns
                        if bx >= int(sw * 0.78) and by >= int(sh * 0.74)
                        and not any(v in (bn or "").lower() for v in ("voice", "record", "emoji", "mic"))
                    ]
                    if corner_btns:
                        corner_btns.sort(key=lambda b: (b[1], b[2]))
                        _, sbx, sby = corner_btns[-1]
                        th_b_cb = _screen_thumb()
                        pyautogui.moveTo(sbx, sby, duration=0.015)
                        pyautogui.click(sbx, sby, button="left")
                        if _wait_sent_settled(th_b_cb):
                            return True, "preview_send_corner"
        except Exception:
            pass
        return False, "preview_send_unverified"

    if is_doc_or_explorer:
        return True, "pasted_only"
    return False, "preview_send_unverified"


def _wait_and_send_wa_preview(caption: str = "", timeout: float = 1.60, before_thumb: np.ndarray | None = None) -> tuple[bool, str]:
    """Wait until WhatsApp file attachment preview appears, apply optional caption, and click Send."""
    return _wait_paste_preview_and_send(
        caption=caption,
        send=True,
        is_wa=True,
        timeout=timeout,
        before_thumb=before_thumb,
    )


def _fast_send_or_paste_file(
    file_path: str,
    target_friend: str = "",
    caption: str = "",
    *,
    send: bool = True,
    open_dialog: bool = False,
    sidebar_hit: dict | None = None,
    force_wa: bool = False,
    target_app: str = "",
) -> dict:
    """Attach/paste any local file instantly via clipboard CF_HDROP + Ctrl+V and send (only opening a dialog if explicitly requested)."""
    t0 = time.monotonic()
    if not file_path or not os.path.isfile(file_path):
        return {"ok": False, "error": f"File not found: {file_path}"}
    if disk_assistant.is_sensitive_file(file_path):
        return {"ok": False, "error": "Refused to share protected key/secret file."}

    fname = os.path.basename(file_path)
    app_req = " ".join(str(target_app or "").strip().split())
    if _canonical_app_key(app_req).lower() == "whatsapp":
        force_wa = True
    win_t = _active_window_title()
    win_low = win_t.lower()
    utt_low = (_LAST_USER_UTTERANCE or "").lower()
    other_chat_app_in_utt = any(k in utt_low for k in _SPLIT_CHAT_APP_HINTS if k != "whatsapp")
    is_wa_mode = (
        bool(force_wa)
        or (not app_req and ("whatsapp" in win_low))
        or bool(sidebar_hit is not None)
        or (
            not app_req
            and not other_chat_app_in_utt
            and bool(target_friend)
            and _find_app_window("whatsapp", exclude_browsers=True) is not None
            and not any(k in win_low for k in _SPLIT_CHAT_APP_HINTS if k != "whatsapp")
        )
    )

    if is_wa_mode:
        ok_chat, err_chat = _ensure_whatsapp_ready_and_chat(target_friend=target_friend, sidebar_hit=sidebar_hit)
        if not ok_chat:
            return {"ok": False, "error": err_chat}
        win_t = _active_window_title()
        # Dismiss any stray Attach flyout menu left open from a prior attempt so Ctrl+V hits the compose box.
        stale_menu = _find_any_ui_elements(("photos & videos", "photos & video", "document"), scope="active", pref_types=("MenuItem", "Button", "ListItem", "Text"))
        if stale_menu and not (open_dialog or _user_requested_file_dialog(_LAST_USER_UTTERANCE)):
            pyautogui.press("escape")
            time.sleep(0.08)

        # Wait briefly (up to 0.90s) for compose Edit box to finish mounting after chat open/switch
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
            edits: list[dict] = []
            dl_comp = time.monotonic() + 0.90
            right_pane_x = int((pyautogui.size()[0] or 1920) * 0.30)
            while time.monotonic() < dl_comp:
                raw_edits = _find_any_ui_elements(("type a message", "write a message"), scope="active", pref_types=("Edit",))
                edits = [e for e in raw_edits if int(e.get("cx", 0)) >= right_pane_x] or raw_edits
                if edits:
                    break
                time.sleep(0.05)
            if not edits:
                return {"ok": False, "error": "WhatsApp compose message box not open."}
            if target_friend:
                _tgt_n, _is_self_n, _sq_n = _normalize_wa_contact_target(target_friend)
                tl = (_sq_n if _is_self_n else target_friend).lower()
                t_ed = [e for e in edits if tl in (e["name"] or "").lower()]
                if t_ed:
                    edits = t_ed
            foc_ok = _ensure_input_control_focused(
                edits[0]["name"],
                edits[0]["cx"],
                edits[0]["cy"],
                scope="active",
                retry_click=True,
                settle_timeout=0.14,
            )
            if not foc_ok:
                foc_ok = _ensure_input_control_focused(
                    edits[0]["name"],
                    edits[0]["cx"],
                    edits[0]["cy"],
                    scope="active",
                    retry_click=True,
                    settle_timeout=0.22,
                )
            if not foc_ok:
                return {"ok": False, "error": "Failed to focus WhatsApp compose message box."}
            _record_wv2_focus("compose")
    else:
        if app_req:
            ok_app, win_t, err_app = _ensure_target_app_focused(app_req, launch_wait=0.20)
            if not ok_app:
                return {"ok": False, "error": err_app}
            win_low = win_t.lower()
        if target_friend and any(k in win_low for k in _SPLIT_CHAT_APP_HINTS):
            ok_chat_g, err_chat_g = _select_split_chat_target(win_t, target_friend)
            if not ok_chat_g:
                return {"ok": False, "error": err_chat_g}
        foc_ok_gen, _ = _focus_active_paste_target(win_t)
        if not foc_ok_gen and (app_req or target_friend):
            time.sleep(0.20)
            foc_ok_gen, _ = _focus_active_paste_target(win_t)

    # Fast-path ONLY if a Windows File Open dialog title is already active (e.g. user/button already opened it)
    if _looks_like_file_dialog_title(win_t):
        open_dlg_hwnd = _active_window_hwnd()
        if open_dlg_hwnd and _is_file_open_dialog(open_dlg_hwnd, win_t):
            ok_sub_fast, err_sub_fast = _submit_file_in_open_dialog(open_dlg_hwnd, file_path)
            if not ok_sub_fast:
                return {"ok": False, "error": err_sub_fast or "Failed to submit file in open File dialog."}
            return {
                "ok": True,
                "sent_file": fname,
                "full_path": file_path,
                "app": win_t,
                "contact": target_friend or ("active_chat" if is_wa_mode else "active_window"),
                "via": "open_dialog_direct",
                "elapsed_sec": round(time.monotonic() - t0, 2),
            }

    paste_target_focused = True if is_wa_mode else bool(foc_ok_gen)
    use_dialog = bool(open_dialog or _user_requested_file_dialog(_LAST_USER_UTTERANCE))
    if not use_dialog:
        last_reason = ""
        for attempt in range(2):
            if _set_clipboard_files([file_path]):
                before_th = _screen_thumb()
                time.sleep(0.03)
                pyautogui.hotkey("ctrl", "v")
                sent_ok, via_reason = _wait_paste_preview_and_send(
                    caption=caption,
                    send=send,
                    is_wa=is_wa_mode,
                    fname=fname,
                    timeout=1.60 if attempt == 0 else 1.20,
                    before_thumb=before_th,
                    require_strong_preview=not paste_target_focused,
                )
                last_reason = via_reason
                if sent_ok:
                    return {
                        "ok": True,
                        "sent_file": fname,
                        "full_path": file_path,
                        "app": win_t,
                        "contact": target_friend or ("active_chat" if is_wa_mode else "active_window"),
                        "via": f"clipboard_hdrop:{via_reason}",
                        "elapsed_sec": round(time.monotonic() - t0, 2),
                    }
                if via_reason == "preview_send_unverified":
                    return {
                        "ok": False,
                        "preview_still_open": True,
                        "error": f"Attached '{fname}' in preview, but could not automatically trigger Send — click 'Send' from the refreshed screenshot.",
                    }
            if attempt == 0:
                if is_wa_mode:
                    edits_r = _find_any_ui_elements(("type a message", "write a message"), scope="active", pref_types=("Edit",))
                    if edits_r:
                        _ensure_input_control_focused(edits_r[0]["name"], edits_r[0]["cx"], edits_r[0]["cy"], scope="active", retry_click=True, settle_timeout=0.14)
                else:
                    _focus_active_paste_target(win_t)
        return {
            "ok": False,
            "clipboard_paste_failed": True,
            "reason": last_reason,
            "error": (
                f"Could not attach '{fname}' via clipboard paste (Ctrl+V) in '{win_t}' (File Open dialog was NOT opened because none was requested). "
                "Focus the target compose/upload box first, or explicitly ask to open the file dialog."
            ),
        }

    # Explicit File Open dialog path (ONLY when user requested a dialog / open_dialog=True)
    already_doc = _find_any_ui_elements(("document",), scope="active", pref_types=("Button", "MenuItem", "ListItem", "Text"))
    doc_btn = already_doc[0] if already_doc else None
    if doc_btn is None:
        att = _find_any_ui_elements(("attach", "attach file", "upload", "add attachment"), scope="active", pref_types=("Button",))
        if not att:
            return {"ok": False, "error": f"Could not locate Attach/Upload button in '{win_t}'."}
        pyautogui.moveTo(att[0]["cx"], att[0]["cy"], duration=0.015)
        pyautogui.click(att[0]["cx"], att[0]["cy"], button="left")
        dl_menu = time.monotonic() + 1.0
        while time.monotonic() < dl_menu:
            docs = _find_any_ui_elements(("document", "photos & videos", "upload"), scope="active", pref_types=("Button", "MenuItem", "ListItem", "Text"))
            if docs:
                doc_btn = docs[0]
                break
            time.sleep(0.04)
        if doc_btn is None and _is_file_open_dialog(_active_window_hwnd()):
            doc_btn = {"skip_doc_click": True}
    if doc_btn is None:
        return {"ok": False, "error": "Attachment file-picker option did not appear."}
    if not doc_btn.get("skip_doc_click"):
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

    sent_ok2, via2 = _wait_paste_preview_and_send(caption=caption, send=send, is_wa=is_wa_mode, fname=fname, timeout=1.60, before_thumb=None)
    if not sent_ok2 and via2 == "preview_send_unverified":
        return {
            "ok": False,
            "preview_still_open": True,
            "error": f"Attached '{fname}' from dialog, but Send could not be confirmed automatically.",
        }
    return {
        "ok": True,
        "sent_file": fname,
        "full_path": file_path,
        "app": win_t,
        "contact": target_friend or ("active_chat" if is_wa_mode else "active_window"),
        "via": "attach_dialog_direct",
        "elapsed_sec": round(time.monotonic() - t0, 2),
    }


def _fast_send_file_in_whatsapp(
    file_path: str,
    target_friend: str = "",
    caption: str = "",
    sidebar_hit: dict | None = None,
    send: bool = True,
    open_dialog: bool = False,
) -> dict:
    """Attach a local file directly in WhatsApp (instant CF_HDROP Ctrl+V paste; dialog only when explicitly requested)."""
    return _fast_send_or_paste_file(
        file_path=file_path,
        target_friend=target_friend,
        caption=caption,
        send=send,
        open_dialog=open_dialog,
        sidebar_hit=sidebar_hit,
        force_wa=True,
    )


def _call_gemini_decision(
    input_items: list[dict] | str,
    questions: dict[str, dict],
    *,
    keys: list[str] | None = None,
    model: str | None = None,
    timeout: float = 3.5,
) -> dict | None:
    """Call Gemini Decisions API (v1beta/decisions) for zero-output-token single-pass noul/choice/score checks."""
    import urllib.error
    import urllib.request

    dec_model = (model or _decision_model()).strip()
    if not dec_model or dec_model.lower() in ("off", "none", "disabled", "0"):
        return None
    use_keys = list(keys or load_gemini_keys())
    if not use_keys:
        return None
    with _MONITOR_GEN_LOCK:
        lat_snap = dict(_MONITOR_KEY_LATENCY)
        bad_snap = dict(_MONITOR_BAD_UNTIL)
    ordered = [
        k for _i, k in sorted(enumerate(use_keys), key=lambda kv: (lat_snap.get(kv[1], 10.0 + kv[0]), kv[0]))
    ]
    body = json.dumps({
        "model": dec_model,
        "input": input_items,
        "questions": questions,
    }).encode("utf-8")
    url_base = "https://generativelanguage.googleapis.com/v1beta/decisions"
    for api_key in ordered:
        if APP_EXIT.is_set() or bad_snap.get((api_key, dec_model), 0.0) > time.monotonic():
            continue
        req = urllib.request.Request(
            f"{url_base}?key={api_key}",
            data=body,
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            method="POST",
        )
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            answers = data.get("answers")
            if isinstance(answers, dict):
                with _MONITOR_GEN_LOCK:
                    _MONITOR_KEY_LATENCY[api_key] = time.perf_counter() - t0
                return answers
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                with _MONITOR_GEN_LOCK:
                    _MONITOR_BAD_UNTIL[(api_key, dec_model)] = time.monotonic() + 300.0
                continue
            if e.code in (400, 404, 429):
                with _MONITOR_GEN_LOCK:
                    _MONITOR_BAD_UNTIL[(api_key, dec_model)] = time.monotonic() + 180.0
                return None
        except Exception:
            with _MONITOR_GEN_LOCK:
                _MONITOR_BAD_UNTIL[(api_key, dec_model)] = time.monotonic() + 25.0
            continue
    return None


def _extract_wa_file_query_with_llm(incoming_text: str) -> dict | None:
    """Decision-gated fast fallback query extractor when a WhatsApp file request uses natural/mixed phrasing."""
    import urllib.request

    def _parse_extract_obj(obj: dict) -> dict | None:
        if obj.get("is_file_request") and str(obj.get("query") or obj.get("file_type") or "").strip():
            return {
                "query": str(obj.get("query") or "").strip(),
                "file_type": str(obj.get("file_type") or "").strip().lower(),
            }
        return None

    mode_we, groq_keys_we = llm_router.route_config("WA_EXTRACT_PROVIDER")
    keys = load_gemini_keys()

    if mode_we != "groq":
        if not keys:
            return None
        dec_ans = _call_gemini_decision(
            str(incoming_text),
            {
                "is_file_request": {
                    "type": "noul",
                    "instructions": "Is the sender asking the user to send, share, or look up a local file, document, PDF, slides, sheet, photo, video, or archive?",
                }
            },
            keys=keys,
            timeout=2.2,
        )
        if dec_ans is not None:
            gate = dec_ans.get("is_file_request") or {}
            if float(gate.get("noul") or 0.0) < 0.45:
                return None

    prompt = (
        "Does this WhatsApp message ask to send a local file/document/photo/slides? "
        f"Message: {incoming_text!r}\n"
        'Reply ONLY strict JSON: {"is_file_request": true/false, "query": "clean keywords", "file_type": "pdf/doc/ppt/excel/archive/image/video or empty"}'
    )
    if mode_we in ("groq", "auto"):
        if groq_keys_we:
            raw_g, _ = llm_router.call_groq_chat(
                feature_key="WA_EXTRACT_PROVIDER",
                user_text=prompt,
                vision=False,
                temperature=0.0,
                max_tokens=64,
                timeout=2.2,
                api_keys=groq_keys_we,
            )
            obj_g = llm_router.extract_json_dict(raw_g)
            if obj_g is not None:
                return _parse_extract_obj(obj_g)
        if mode_we == "groq":
            return None

    if not keys:
        return None
    body = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 64},
    }).encode("utf-8")
    fast_m = _fast_model()
    for api_key in keys[:2]:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{fast_m}:generateContent?key={api_key}"
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=2.2) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            txt = "".join(
                str(p.get("text") or "")
                for p in (((data.get("candidates") or [{}])[0]).get("content") or {}).get("parts") or []
            ).strip()
            obj = llm_router.extract_json_dict(txt)
            if obj is not None:
                return _parse_extract_obj(obj)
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
    fg_h0 = int(_active_window_hwnd() or 0)
    is_wv2_host = bool(fg_h0 and _webview2_child_hwnd(fg_h0)[0] != 0)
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
                        # Never scan outer WinUIDesktopWin32WindowClass root via FindAllBuildCache (freezes 6-9s in C++ UIA).
                        if root is not sr and not is_wv2_host:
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
                return (_uia_find_all_cached(sr, ("ButtonControl", "MenuItemControl"), budget=0.12, max_scan=320) or []), bar_min_y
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
                if bl == "delete" and bt in ("ButtonControl", "MenuItemControl") and by >= bar_min_y:
                    trash_btns.append(item)
                if bl == "unsend" and "generic" not in choices:
                    choices["generic"] = item
                elif bl in ("delete", "remove", "confirm") and bt in ("ButtonControl", "MenuItemControl") and "generic" not in choices:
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

    is_wv2_desktop = (not in_browser) and bool(_active_window_hwnd() and _webview2_child_hwnd(_active_window_hwnd())[0] != 0)

    def _find_hover_options_btn() -> dict | None:
        # Fast direct single-pass UIA scan (~35ms); fall back to _find_any_ui_elements only in browser/non-WV2-desktop hosts.
        near_opts: list[dict] = []
        try:
            with auto.UIAutomationInitializerInThread():
                root_o = _uia_root("active")
                if root_o and root_o.Exists(0, 0):
                    sr_o = _browser_document_root(root_o) or root_o
                    btns_o = _uia_find_all_cached(sr_o, ("ButtonControl", "MenuItemControl"), budget=0.10, max_scan=360) or []
                    for bn_o, bt_o, bx_o, by_o in btns_o:
                        bl_o = " ".join(bn_o.lower().split())
                        if bl_o in ("open message options", "message options", "more options") or "open message options" in bl_o:
                            if bx_o >= pane_x - 20 and (by1 - 36) <= by_o <= (by2 + 36):
                                near_opts.append({"name": bn_o, "type": bt_o.replace("Control", ""), "cx": bx_o, "cy": by_o})
        except Exception:
            pass
        if not near_opts and not is_wv2_desktop:
            try:
                cands_o = _find_any_ui_elements(("open message options", "message options", "more options"), scope="active") or []
            except Exception:
                cands_o = []
            for c_o in cands_o:
                cx_o, cy_o = int(c_o.get("cx", 0)), int(c_o.get("cy", 0))
                if cx_o >= pane_x - 20 and (by1 - 36) <= cy_o <= (by2 + 36):
                    near_opts.append(c_o)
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

    ok_del = False
    del_lbl = ""
    opt_btn = None
    via_method = "open_message_options"

    if is_wv2_desktop:
        # Native WhatsApp Desktop opens its message menu directly on right-click without a hover chevron.
        via_method = "right_click_bubble"
        pyautogui.moveTo(alt_hx, alt_hy, duration=0.015)
        pyautogui.click(alt_hx, alt_hy, button="right")
        ok_del, del_lbl = _click_popup_menu_delete(timeout=1.05, pane_x=pane_x)

    if not ok_del:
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
        if opt_btn is not None:
            via_method = "open_message_options"
            pyautogui.moveTo(opt_btn["cx"], opt_btn["cy"], duration=0.012)
            pyautogui.click(opt_btn["cx"], opt_btn["cy"], button="left")
            ok_del, del_lbl = _click_popup_menu_delete(timeout=1.05, pane_x=pane_x)
            if not ok_del and not in_browser and not is_wv2_desktop:
                pyautogui.moveTo(alt_hx, alt_hy, duration=0.02)
                pyautogui.click(alt_hx, alt_hy, button="right")
                via_method = "right_click_fallback"
                ok_del, del_lbl = _click_popup_menu_delete(timeout=0.75, pane_x=pane_x)
        elif not in_browser and not is_wv2_desktop:
            # Non-WebView2 native chat right-click context menu fallback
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
    """Check a visual/semantic monitor condition via single-pass Gemini Decisions API, falling back to fast multimodal API."""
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

    mode_vm, groq_keys_vm = llm_router.route_config("VISUAL_MONITOR_PROVIDER")
    keys = load_gemini_keys()
    raw_order = keys[1:] + keys[:1] if len(keys) > 1 else keys

    if mode_vm != "groq":
        dec_ans = _call_gemini_decision(
            [
                {"type": "image", "mime_type": "image/jpeg", "data": b64_img},
                {"type": "text", "text": f"Active window hint: {target or 'any'}"},
            ],
            {
                "matched": {
                    "type": "noul",
                    "instructions": f"Is this screen monitor condition CLEARLY and CURRENTLY TRUE on the screenshot right now: {cond_s}?",
                }
            },
            keys=raw_order,
            timeout=3.5,
        )
        if dec_ans is not None and isinstance(dec_ans.get("matched"), dict):
            prob = float(dec_ans["matched"].get("noul") or 0.0)
            return prob >= 0.72, f"{cond_s} (decision p={prob:.2f})"

    sys_msg = (
        "Inspect the screenshot carefully and decide strictly whether the user's monitor condition is CURRENTLY TRUE on screen. "
        'Reply ONLY JSON: {"matched": true or false, "reason": "short 3-8 word phrase"}.'
    )
    prompt = f"Active window hint: {target or 'any'}\nCondition to check: {cond_s}\nIs this condition visibly TRUE right now?"
    if mode_vm in ("groq", "auto"):
        if groq_keys_vm:
            raw_g, _ = llm_router.call_groq_chat(
                feature_key="VISUAL_MONITOR_PROVIDER",
                system_text=sys_msg,
                content_parts=[
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"}},
                    {"type": "text", "text": prompt},
                ],
                vision=True,
                temperature=0.0,
                max_tokens=64,
                timeout=4.5,
                api_keys=groq_keys_vm,
            )
            parsed_g = llm_router.extract_json_dict(raw_g)
            if parsed_g is not None:
                return bool(parsed_g.get("matched")), str(parsed_g.get("reason") or cond_s).strip()
        if mode_vm == "groq":
            return False, ""

    with _MONITOR_GEN_LOCK:
        lat_snap = dict(_MONITOR_KEY_LATENCY)
        bad_snap = dict(_MONITOR_BAD_UNTIL)
    reply_keys = [k for _i, k in sorted(enumerate(raw_order), key=lambda kv: (lat_snap.get(kv[1], 10.0 + kv[0]), kv[0]))]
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

    candidates = list(dict.fromkeys([_fast_model(), _planner_model()]))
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
                    "dynamic_ai_reply": ttype == "auto_reply" and not effective_reply_text,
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
                "dynamic_ai_reply": ttype == "auto_reply" and not effective_reply_text,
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

    def record_sent_reply(self, mid: str, sent_text: str) -> None:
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

    def update_wa_baseline(self, mid: str, counts: dict[str, int]) -> None:
        with self._lock:
            r = self._rules.get(mid)
            if r is not None:
                r["baseline"]["seen_counts"] = dict(counts or {})

    def evaluate_due_rules(self) -> list[dict]:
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
            if now - r["last_triggered_at"] < r["cooldown"]:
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


def _looks_like_file_dialog_title(win_title: str) -> bool:
    """Return True if a window title matches a standard Windows File Open/Attach dialog."""
    wt = " ".join(str(win_title or "").strip().lower().split())
    return (
        wt in ("open", "select file", "choose file", "choose files", "open file", "insert picture", "insert image", "attach file")
        or wt.endswith((" open", " select file", " choose file", " attach file"))
    )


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

    return _looks_like_file_dialog_title(win_title or _active_window_title())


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

