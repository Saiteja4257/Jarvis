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

from core import jarvis_config
from features import audio_mixer
from features import disk_assistant
from features import doc_maker
from features import file_transform
from features import folder_qa
from features import hand_gestures
from features import llm_router
from features import memory_graph
from features import offline_commands
from features import reminders
from features import screen_recall
from features import screen_xray
from features import smart_snip
from features import smart_writer
from features import system_controls

_GESTURE_TOGGLE_MIC_CB = None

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

__DJ_NS__ = globals()
_JARVIS_PART_FILES = (
    "core/jarvis_prompts.py",
    "core/jarvis_vision.py",
    "core/jarvis_apps.py",
    "core/jarvis_media.py",
    "core/jarvis_monitors.py",
    "core/jarvis_tools.py",
)
for _part_name in _JARVIS_PART_FILES:
    _part_path = jarvis_config.resource_path(_part_name)
    exec(compile(_part_path.read_text(encoding="utf-8"), str(_part_path), "exec"), __DJ_NS__)

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.jarvis_apps import (
        KEY_ALIASES,
        _AMBIGUOUS_RESOLVED_SEQ,
        _LAST_AMBIGUOUS_FILES,
        _active_window_matches_app,
        _build_queue_hint,
        _canonical_app_key,
        _check_network_reachable,
        _clean_spoken_text,
        _extract_action_queue,
        _first_requested_open_app,
        _format_ui_items,
        _get_start_apps,
        _has_pending_in_app_work,
        _is_active_target_closed_or_left,
        _is_network_error,
        _is_pending_app_still_present,
        _is_pure_open_app_command,
        _os_internet_connected,
        _report_status,
        _run_daemon_async,
        _turn_wants_open_file,
        _turn_wants_read_file,
        _turn_wants_screen_check,
        _turn_wants_send_or_verify,
        _user_dismissed_pending_app,
        _wait_for_active_ui_ready,
        _window_browser_key,
        dismiss_file_chooser,
    )
    from core.jarvis_media import (
        _CLEAR_SEARCH_TARGETS,
        _FULLSCREEN_TARGETS,
        _SEARCH_BOX_EXPLICIT_TARGETS,
        _VIDEO_PAUSE_TARGETS,
        _VIDEO_PLAY_TARGETS,
        _extract_requested_song_query,
        _find_search_edit,
        _focus_inpage_filter_search,
        _find_spotify_play_buttons,
        _is_spotify_window,
        _perform_xy_click,
        _should_autoplay_spotify_search,
        _spotify_norm_title,
        _try_inpage_filter_search,
    )
    from core.jarvis_monitors import (
        _MONITOR_MANAGER,
        _collect_wa_pane_items,
        _extract_monitor_action_steps,
        _extract_whatsapp_incoming_delta,
        _focus_and_send_chat_reply,
        _is_conditional_monitor_request,
        _try_handle_wa_monitor_file_request,
    )
    from core.jarvis_prompts import (
        BLOCK_SIZE,
        GEMINI_API_KEY,
        INPUT_RATE,
        MODEL,
        OUTPUT_RATE,
        SYSTEM_INSTRUCTION,
        TOOLS,
        VOICE,
        _is_explicit_web_request,
        _resolve_url,
        load_gemini_keys,
    )
    from core.jarvis_tools import run_tool
    from core.jarvis_vision import (
        APP_EXIT,
        GOAL_ACTIVE,
        GOAL_CANCEL,
        STOP_WORDS,
        TURN_ABORT,
        _ADDRESS_BAR_TARGETS,
        _BROWSER_NAV_TARGETS,
        _FORM_SUBMIT_TARGETS,
        _LAST_CLICKED_UI_TARGET,
        _SEARCH_INPUT_HINTS,
        _TEXT_PLACEHOLDER_HINTS,
        _active_window_bbox,
        _active_window_hwnd,
        _active_window_title,
        _begin_active_turn_token,
        _collect_spatial_ui_nodes,
        _detect_canvas_seat_map_ready,
        _ensure_ocr_worker,
        _grid_overlay,
        _is_abort_stop_phrase,
        _is_auth_form_field,
        _is_open_choice_utterance,
        _is_search_box_target_name,
        _is_transactional_button_target,
        _ocr_extract_lines,
        _run_tool_with_turn_token,
        _should_route_idle_stop_to_media,
        _stop_ocr_worker,
        _thumb_changed,
        _tool_cancelled,
        cancel_active_goal,
        capture_screen_jpeg_b64,
        get_som_tags_summary,
    )
    _FILE_CHOOSER_CALLBACK: Any
    _HOLOGRAM_VIEW_CALLBACK: Any
    _LAST_FS_INTENT: str
    _LAST_MEDIA_INTENT: str
    _LAST_MEDIA_TOGGLE_INTENT: str
    _LAST_MEDIA_TOGGLE_TS: float
    _LAST_PAUSE_ACTION_TS: float
    _LAST_PLAY_ACTION_TS: float
    _LAST_USER_UTTERANCE: str
    _STATUS_CALLBACK: Any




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


_SPEC_TOK_RE = re.compile(r"\b\d+(?::\d+)?\b|\b[a-z]+\d+\b")
_SENTENCE_ABBREV_RE = re.compile(r"^(?:mr|mrs|ms|dr|vs|st|e\.g|i\.e)\.$", re.IGNORECASE)
_TLD_PARTS = frozenset({"com", "in", "org", "net", "io", "co", "gov", "edu", "ai", "dev"})


def _is_duplicate_spoken_reply(
    cand_norm: str,
    recent_replies: list[tuple[str, float]],
    now_t: float | None = None,
    window_s: float = 15.0,
    *,
    streaming: bool = False,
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
    cand_plain = re.sub(r"[\"'\u201c\u201d\u2018\u2019]+", "", cand_c)
    cand_words = cand_plain.split()
    cand_ended = cand_c[-1:] in ".!?।…"
    cand_nums = set(_SPEC_TOK_RE.findall(cand_c))
    cand_is_q = cand_c.endswith("?")
    cand_toks = {
        w for w in re.findall(r"[a-z0-9]+", cand_plain)
        if len(w) >= 4 and w not in _SPOKEN_DUP_STOPWORDS
    }
    paste_verbs = {"pasted", "paste", "copied", "copy", "sent", "send", "confirmed", "logged"}
    allow_fuzzy = (not streaming) or (len(cand_c) >= 18 and cand_ended)
    for prev_norm, _ in active:
        prev_c = " ".join(str(prev_norm or "").replace("i've", "i have").replace("it's", "it is").split()).lower()
        if not prev_c:
            continue
        prev_plain = re.sub(r"[\"'\u201c\u201d\u2018\u2019]+", "", prev_c)
        if cand_c == prev_c or cand_plain == prev_plain:
            return True
        prev_nums = set(_SPEC_TOK_RE.findall(prev_c))
        if cand_nums and prev_nums and cand_nums != prev_nums:
            continue
        if streaming and not cand_ended and len(cand_plain) >= 4:
            # Hold early streaming words if they closely mirror the start of a recently spoken sentence (prevents flushing Tenglish ASR variants like 'chesi' vs 'chesthi' mid-chunk).
            if prev_plain.startswith(cand_plain):
                return True
            if len(cand_words) <= 8 and len(prev_plain) >= min(len(cand_plain), 12):
                head_sim = SequenceMatcher(None, cand_plain, prev_plain[: len(cand_plain) + 6]).ratio()
                if head_sim >= 0.78:
                    return True
            if len(cand_plain) >= 18 and len(prev_plain) >= 16:
                if SequenceMatcher(None, cand_plain, prev_plain).ratio() >= 0.78:
                    return True
        if not streaming and prev_c.startswith(cand_c):
            if len(cand_c) >= 12 or len(cand_words) >= 3 or (cand_ended and len(cand_c) >= 5):
                return True
        if not allow_fuzzy:
            continue
        prev_is_q = prev_c.endswith("?")
        if len(cand_plain) >= 16 and len(prev_plain) >= 16:
            if SequenceMatcher(None, cand_plain, prev_plain).ratio() >= 0.78:
                return True
        if cand_toks and not (cand_is_q and not prev_is_q):
            prev_toks = {
                w for w in re.findall(r"[a-z0-9]+", prev_plain)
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


def _merge_reply_chunk(cur_text: str, chunk: str) -> str:
    """Append an incremental or cumulative transcription chunk without duplicating overlapping prefixes."""
    ch = _clean_spoken_text(chunk)
    if not ch:
        return cur_text
    if not cur_text:
        return ch.lstrip() if ch and not ch.strip() else ch
    if not ch.strip():
        return cur_text if cur_text[-1].isspace() else (cur_text + " ")

    cur_s = cur_text.strip()
    ch_s = ch.strip()
    cur_norm = " ".join(cur_s.split()).lower()
    ch_norm = " ".join(ch_s.split()).lower()
    if not ch_norm:
        return cur_text

    if ch_norm == cur_norm and (len(ch_norm) >= 4 or ch_norm[-1:] in ".!?।…"):
        return cur_text

    cur_words = cur_s.split()
    ch_words = ch_s.split()
    if len(cur_norm) >= 6 and (len(cur_words) >= 2 or len(cur_s) >= 8):
        ch_l = ch.lstrip()
        if ch_l.lower().startswith(cur_s.lower()):
            delta = ch_l[len(cur_s):]
            if not delta:
                return cur_text
            if cur_text[-1].isspace():
                delta = delta.lstrip()
            ch = delta
            ch_s = ch.strip()
            ch_words = ch_s.split()
        elif len(ch_words) > len(cur_words) and [w.lower() for w in ch_words[:len(cur_words)]] == [w.lower() for w in cur_words]:
            delta = " ".join(ch_words[len(cur_words):])
            if not delta:
                return cur_text
            ch = (" " + delta) if not cur_text[-1].isspace() else delta
            ch_s = delta
            ch_words = ch_s.split()

    ch_norm = " ".join(ch_s.split()).lower()
    if len(ch_words) >= 2 and len(ch_norm) >= 12 and cur_norm.endswith(ch_norm):
        return cur_text

    max_k = min(len(cur_words), len(ch_words), 8)
    for k in range(max_k, 1, -1):
        tail_k = [w.lower() for w in cur_words[-k:]]
        head_k = [w.lower() for w in ch_words[:k]]
        if tail_k == head_k and sum(len(w) for w in tail_k) + (k - 1) >= 6:
            if k == len(ch_words):
                return cur_text
            rem = " ".join(ch_words[k:])
            ch = (" " + rem) if (not cur_text[-1].isspace() and rem and rem[0] not in ".,!?;:") else rem
            break

    if (
        not cur_text[-1].isspace()
        and not ch[0].isspace()
        and cur_text[-1] in ".!?।…"
        and ch[0].isalnum()
    ):
        first_tok = ch.split()[0].strip(".,!?;:\"'").lower()
        if cur_text[-1] != "." or (first_tok not in _TLD_PARTS and (ch[0].isupper() or len(cur_text) >= 3 and not cur_text[-2].isdigit())):
            return cur_text + " " + ch
    return cur_text + ch


def _split_completed_sentences(text: str) -> tuple[list[str], str]:
    """Split text into finalized sentences plus any incomplete trailing fragment."""
    s = " ".join(str(text or "").split())
    if not s:
        return [], ""
    completed: list[str] = []
    start = 0
    for m in re.finditer(r"([.!?।…]+)([\"'\)\]]*)(?=\s+|$)", s):
        punct = m.group(1)
        end_idx = m.end()
        if punct == "." and start < m.start():
            tok = s[start:m.start() + 1].rsplit(None, 1)[-1]
            if _SENTENCE_ABBREV_RE.search(tok) or (tok.lower() == "no." and bool(re.match(r"\s+\d", s[end_idx:]))):
                continue
        if end_idx == len(s) and punct == "." and len(s[start:].strip()) <= 4:
            continue
        seg = s[start:end_idx].strip()
        if seg:
            completed.append(seg)
        start = end_idx
        while start < len(s) and s[start].isspace():
            start += 1
    tail = s[start:].strip()
    return completed, tail


def _dedupe_reply_sentences(
    text: str,
    recent_replies: list[tuple[str, float]] | None = None,
    now_t: float | None = None,
    window_s: float = 15.0,
    *,
    is_final: bool = False,
    stream_started: bool = False,
) -> tuple[str, str]:
    """Remove duplicate sentences within a reply or repeated from recent_replies; return (kept_text, visible_text)."""
    t_now = time.monotonic() if now_t is None else float(now_t)
    completed, tail = _split_completed_sentences(text)
    seen_history: list[tuple[str, float]] = [
        (n, t) for n, t in (recent_replies or ()) if (t_now - t) < window_s
    ]
    kept: list[str] = []
    for idx, sent in enumerate(completed):
        s_norm = " ".join(sent.split()).lower()
        if not s_norm:
            continue
        # Once sentence 0 already began streaming visibly, keep it anchored unless trailing repeats arrive.
        protect_live_first = (idx == 0 and stream_started and not is_final and not tail and len(completed) == 1)
        if not protect_live_first and kept:
            if _is_duplicate_spoken_reply(s_norm, seen_history, now_t=t_now, window_s=window_s, streaming=False):
                continue
        elif not protect_live_first and not kept:
            if not stream_started and _is_duplicate_spoken_reply(s_norm, seen_history, now_t=t_now, window_s=window_s, streaming=False):
                continue
        kept.append(sent)
        seen_history.append((s_norm, t_now))

    kept_parts = list(kept)
    if tail:
        kept_parts.append(tail)
    kept_text = " ".join(kept_parts).strip()

    if kept and tail and not is_final:
        tail_c = " ".join(tail.replace("i've", "i have").replace("it's", "it is").split()).lower()
        if len(tail_c) >= 2 and any(
            " ".join(str(pn or "").replace("i've", "i have").replace("it's", "it is").split()).lower().startswith(tail_c)
            for pn, _ in seen_history
        ):
            return kept_text, " ".join(kept).strip()

    return kept_text, kept_text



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
    turn_ui_cache: dict | None = None,
) -> dict | None:
    """Return a short-circuit result dict if a tool call is redundant/looping, else None."""
    if (
        name in ("open_app", "close_window", "click_ui_element", "click_screen", "click_tag", "type_text", "press_hotkey", "manage_tabs", "send_file_whatsapp", "paste_disk_file", "delete_chat_message")
        or (
            name == "transform_and_send_file"
            and bool(str(args.get("destination") or args.get("contact") or args.get("app") or "").strip())
        )
        or (
            name == "system_control"
            and system_controls.canonical_system_action(str(args.get("action") or "")) in ("lock_pc", "wifi", "bluetooth", "dark_mode", "brightness", "screenshot")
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
    if (
        turn_opened_apps is not None
        and not turn_opened_apps
        and not turn_closed_windows
        and name in (
            "click_ui_element",
            "click_tag",
            "click_screen",
            "type_text",
            "scroll_screen",
            "list_ui_elements",
            "press_hotkey",
            "delete_chat_message",
            "send_file_whatsapp",
            "paste_disk_file",
        )
        and not (name == "click_ui_element" and str(args.get("scope") or "").strip().lower() == "taskbar")
    ):
        req_open = _first_requested_open_app(turn_user_text)
        if req_open is not None:
            canon_req, disp_req = req_open
            cur_win_title = _active_window_title()
            if not _active_window_matches_app(cur_win_title, active_app_scope, canon_req, disp_req):
                return {
                    "ok": False,
                    "must_open_app_first": True,
                    "expected_app": disp_req,
                    "error": (
                        f"'{disp_req}' is not open or focused yet (currently active: '{cur_win_title}'). "
                        f"Call open_app({{'name': {disp_req!r}}}) FIRST before calling {name}."
                    ),
                }
    if (
        turn_opened_apps is not None
        and name in (
            "click_ui_element",
            "click_tag",
            "click_screen",
            "type_text",
            "scroll_screen",
            "press_hotkey",
            "delete_chat_message",
            "send_file_whatsapp",
            "paste_disk_file",
        )
        and not (name == "click_ui_element" and str(args.get("scope") or "").strip().lower() == "taskbar")
    ):
        pure_open = _is_pure_open_app_command(turn_user_text)
        if pure_open is not None and (
            turn_opened_apps
            or _active_window_matches_app(_active_window_title(), active_app_scope, pure_open[0], pure_open[1])
        ):
            return {
                "ok": False,
                "unrequested_action_blocked": True,
                "error": (
                    f"User ONLY asked to '{turn_user_text}' — do NOT repeat searches, typing, clicks, or purchases from earlier turns. "
                    f"Confirm '{pure_open[1]}' is open and STOP."
                ),
            }
    if (
        name == "click_ui_element"
        and str(args.get("name") or "").strip().lower() in _VIDEO_PLAY_TARGETS
        and ("spotify" in (active_app_scope or "").lower() or _is_spotify_window(scope="active"))
    ):
        req_song = _extract_requested_song_query(turn_user_text)
        if req_song:
            req_sn = _spotify_norm_title(req_song)
            searched_song = any(
                not str(q).startswith("__")
                and q
                and (req_sn in _spotify_norm_title(str(q)) or _spotify_norm_title(str(q)) in req_sn)
                for _sc, q in (turn_submitted_queries or ())
            )
            if not searched_song and not _find_spotify_play_buttons(req_song, scope="active", limit=1, require_match=True):
                return {
                    "ok": False,
                    "wrong_track_play_blocked": True,
                    "error": (
                        f"Blocked clicking bare 'Play' because '{req_song}' is NOT visible on the current Spotify screen. "
                        f"Click 'What do you want to play?' (Search box), search '{req_song}', then click 'Play {req_song}'."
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
    if (
        name == "click_screen"
        and turn_media_state is not None
        and "checkout_started" in turn_media_state
        and not _detect_canvas_seat_map_ready()
    ):
        return {
            "ok": False,
            "checkout_already_active": True,
            "error": (
                "Checkout has already progressed past the seat map (seat layout is no longer active). "
                "Do NOT re-click blind seat coordinates — inspect the current popup/payment tags and click the visible checkout button ('Accept', 'Skip', 'Pay', 'UPI', etc.)."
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
        explicit_web_req = _is_explicit_web_request(raw_app, str(args.get("browser") or ""))
        app_key = (_resolve_url(raw_app) if explicit_web_req else None) or " ".join(raw_app.lower().split())
        canon_key = _canonical_app_key(raw_app)
        user_low = turn_user_text.lower()
        explicit_browser_switch = bool(
            args.get("browser") or (explicit_web_req and _resolve_url(raw_app))
        ) and any(bk in user_low for bk in ("chrome", "edge", "coc", "cốc", "firefox", "brave", "browser")) and "desktop" not in user_low
        # Allow refocusing an earlier app when another app was opened in between, unless this is an explicit web/URI launch.
        is_web_or_uri_fallback = bool(args.get("browser") or explicit_web_req or ":" in raw_app)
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
            lead_tx_word = re.split(r"[\s₹$€£\d:]+", t_target)[0] if t_target else ""
            if _is_transactional_button_target(t_target) and (
                any((sc, tx_sig) in turn_typed_signatures for sc in active_scopes)
                or (
                    lead_tx_word
                    and any((sc, f"__clicked_tx_verb__:{lead_tx_word}") in turn_typed_signatures for sc in active_scopes)
                )
            ):
                return {
                    "ok": True,
                    "already_submitted": True,
                    "note": (
                        f"Already clicked '{args.get('name')}' earlier in this turn; "
                        "wait for the screen to respond or handle any opened popup instead of clicking it twice."
                    ),
                }
            if t_target in ("go back", "back") and turn_ui_cache is not None:
                seat_ts = float(turn_ui_cache.get("seat_nav_ts") or 0.0)
                if seat_ts and (time.monotonic() - seat_ts) < 6.0 and not re.search(r"\b(?:go\s+back|come\s+back|previous|back)\b", str(turn_user_text or "").lower()):
                    return {
                        "ok": False,
                        "premature_back_blocked": True,
                        "error": (
                            "Just clicked 'Select Seats' — do NOT click 'Go back' while the seat layout loads or is visible! "
                            "Wait for/inspect the seat map screenshot and click an available green seat."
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
                        "Use send_file_whatsapp / paste_disk_file to attach files cleanly without opening a browser tab or file dialog."
                    ),
                }
            if hk == ("ctrl", "t") and "tab" not in low_u_hk and (turn_opened_apps or _window_browser_key(win_t_hk)):
                return {
                    "ok": False,
                    "blocked_new_tab": True,
                    "error": (
                        "Do NOT press Ctrl+T to open a blank New Tab while the target webpage is already open — "
                        "interact with the visible webpage directly instead."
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
    if name == "list_ui_elements" and turn_ui_cache is not None:
        l_scope = "taskbar" if str(args.get("scope") or "active").lower() == "taskbar" else "active"
        l_query = " ".join(str(args.get("query") or "").strip().lower().split())
        l_sig = (l_scope, l_query)
        if turn_ui_cache.get("last_list_sig") == l_sig:
            return {
                "ok": False,
                "loop_blocked": True,
                "error": (
                    f"Blocked repeating identical list_ui_elements(scope='{l_scope}', query='{args.get('query', '')}') with no UI action in between. "
                    "Use the elements/visible_text already returned, inspect the 0..1000 screenshot grid for click_screen(x, y) if this is a visual <canvas> layout, or take an action first."
                ),
            }
        if not l_query and l_scope == "active":
            em_cnt = int(turn_ui_cache.get("empty_list_count", 0))
            if em_cnt >= 2 and turn_ui_cache.get("last_list_win") == _active_window_title():
                return {
                    "ok": False,
                    "loop_blocked": True,
                    "error": (
                        "Already scanned active UI elements repeatedly without clicking/scrolling. "
                        "Inspect the screenshot's 0..1000 coordinate grid directly (e.g. for <canvas> seat maps, dates, or visual tiles) and click_screen(x, y), or click a known button."
                    ),
                }
    if name == "see_screen" and turn_ui_cache is not None:
        req_scope = str(args.get("scope") or "").strip().lower()
        req_reg = str(args.get("region") or "").strip()
        if not req_scope and not req_reg and turn_ui_cache.get("had_tags_and_elems"):
            age_ss = time.monotonic() - float(turn_ui_cache.get("fresh_ready_ts") or 0.0)
            if age_ss <= 1.45 and turn_ui_cache.get("fresh_ready_win") == _active_window_title():
                return {
                    "ok": True,
                    "already_captured": True,
                    "note": (
                        "A fresh screenshot with numbered `tags` and `visible_elements` was ALREADY returned by your immediately preceding tool — "
                        "act directly from it instead of calling see_screen again."
                    ),
                }
    if name in ("type_text", "click_screen", "click_tag", "click_ui_element", "close_window", "focus_window", "see_screen", "read_disk_file"):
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
        max_same = (
            1 if (name == "click_tag" or (name == "click_ui_element" and str(args.get("name") or "").strip().lower() in _FULLSCREEN_TARGETS))
            else (3 if name == "see_screen" else 2)
        )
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


def _build_live_system_instruction(custom_live_prompt: str = "") -> str:
    """Build session system instructions with live today/tomorrow calendar anchor and reliability guidance."""
    import datetime

    now_dt = datetime.datetime.now()
    tmr_dt = now_dt + datetime.timedelta(days=1)
    live_rules = (
        f"\n\nCURRENT DATE ANCHOR: Today is {now_dt.strftime('%A, %d %b %Y')} "
        f"(date tab e.g. '{now_dt.strftime('%a').upper()} {now_dt.strftime('%d')}'). "
        f"Tomorrow is {tmr_dt.strftime('%A, %d %b %Y')} "
        f"(date tab e.g. '{tmr_dt.strftime('%a').upper()} {tmr_dt.strftime('%d')}'). "
        f"Local time: {now_dt.strftime('%I:%M %p').lstrip('0')}.\n"
        "LONGER MULTI-STEP WORKFLOWS, AMBIGUITY & ADAPTATION RULES:\n"
        "A. ZERO WASTED CALLS: Whenever open_app (with ui_ready=true), click_ui_element, scroll_screen, or type_text ALREADY returns a fresh screenshot (and tags/visible_elements), act directly from it — NEVER call see_screen({}) redundantly unless still_opening=true or the screen looks half-loaded/unchanged. NEVER repeat list_ui_elements({}) consecutively. If the target movie/product card is ALREADY visible on screen, click it directly — NEVER also click 'Search'. NEVER invent guessed deep booking URLs (like /movie-id/20261231) — open the main site URL and navigate cleanly via UI clicks. On Windows Calculator, pass math expressions directly via type_text(text='18*5', press_enter=True) instead of clicking digit buttons.\n"
        "B. STRICT BOOKING / RESERVATION ORDER (Movies, Events, Travel, Dining): Select Date FIRST from visible date pills/date_candidates once on the showtimes/dates page (do NOT scroll up/down or press ['ctrl', 'f'] when dates or slots are already visible; NEVER click a top-bar sitewide 'Search for Movies, Events...' box after entering showtimes — use the filter icon below the date strip or pass near='<venue>' directly on the slot; change City only if the current city is wrong; never click bare weekday like 'THU' alone or the movie header link which navigates back) -> Showtime -> Ticket Count -> Seat Selection -> Click Pay/Proceed to Checkout, then STOP at Checkout/Pay.\n"
        "C. VISUAL / CANVAS SEAT MAPS (e.g. BookMyShow): Never ask confirmation BEFORE picking seats or say 'manual selection required' when a seat (or fallback) was requested! If list_ui_elements exposes no seat controls or returns canvas_layout=true / seat_map_canvas_ready=true, do NOT loop list_ui_elements, click top-bar showtimes, or call execute_goal. NEVER click grey/sold seats or blank white margins; use exact green `avail` coordinates from `canvas_seat_rows` (or click a visibly green-bordered available seat aligned with red `y=` row markers), verify `seat_selected=true` with a visible 'Pay' button FIRST, then click 'Pay' if payment was requested — NEVER claim a seat is selected or Payment page is open while still on the seat map.\n"
        "D. GENUINE AMBIGUITY (ASK ONCE): If multiple valid options match an underspecified request (e.g. 'evening show' matches both 04:35 PM and 07:40 PM at the same theater, multiple formats/screens, multiple variants/contacts/files, or a requested seat is sold when the user did NOT ask for a fallback), ask ONE concise clarifying question listing the visible choices and wait — once the user answers, continue and finish ALL remaining steps of the workflow.\n"
        "E. MID-TASK ADAPTATION: If the user changes a detail or gives a new instruction while you are mid-task (via voice OR chat), immediately drop the superseded parameter/step and adapt from the current screen cleanly."
    )
    base_inst = f"{SYSTEM_INSTRUCTION}{live_rules}"
    if custom_live_prompt:
        base_inst = f"{base_inst}\n\nUSER CUSTOM GEMINI LIVE MODIFICATIONS:\n{custom_live_prompt}"
    return base_inst


def _looks_like_ambient_speech_during_chat(text: str, active_chat_text: str = "") -> bool:
    """Return True when background mic speech is likely room/TV bleed rather than an intentional command over [CHAT]."""
    raw = " ".join(str(text or "").strip().split())
    if not raw:
        return True
    if _is_abort_stop_phrase(raw):
        return False

    low = raw.lower()
    if "jarvis" in low:
        return False

    if any(w in low for w in ("hey siri", "alexa", "ok google", "hey google")):
        return True
    chat_ascii = bool(active_chat_text) and all(ord(ch) < 128 for ch in active_chat_text)
    if chat_ascii and any(ord(ch) > 127 for ch in raw):
        return True
    override_or_action_cues = (
        "stop", "cancel", "abort", "wait", "instead", "actually", "change", "switch",
        "no", "not", "tomorrow", "today", "seat", "ticket", "tickets", "pay", "confirm",
        "yes", "proceed", "open", "close", "play", "pause", "resume", "search", "select",
        "book", "scroll", "click", "delete", "send", "pm", "am", "morning", "evening",
        "afternoon", "night", "first", "second", "third", "option",
    )
    toks = re.findall(r"[a-z0-9]+", low)
    if any(t in override_or_action_cues for t in toks):
        return False

    return True


def _classify_mid_task_update(new_text: str, prev_text: str = "") -> str:
    """Classify a mid-task user update as 'pivot' (switch to new task/app) vs 'refine' (adjust constraint/answer)."""
    low = " ".join(str(new_text or "").strip().lower().split())
    prev_low = " ".join(str(prev_text or "").strip().lower().split())
    if not low:
        return "refine"
    if any(p in low for p in ("forget that", "forget it", "leave that", "nevermind", "never mind", "drop that", "cancel that")):
        return "pivot"
    if re.search(r"\b(?:i(?:'ve|'d)?\s+(?:just\s+|already\s+)?closed|already\s+closed|nen(?:u)?\s+(?:[\w.-]+\s+){0,2}close\s+ches(?:a|ina|anu|esanu|esa)|close\s+ches(?:a|ina|anu|esanu|esa))\b", low):
        return "pivot"
    m_open = re.search(r"\b(?:instead\s+)?(?:open|launch|go\s+to|switch\s+to)\s+(?:the\s+)?([a-z0-9.]+)", low)
    if m_open:
        tgt_app = _canonical_app_key(m_open.group(1))
        if tgt_app and tgt_app not in prev_low:
            return "pivot"
    if re.search(r"^(?:actually|instead|no[,\s]+)\s*(?:open|play|search|launch|switch|go\s+to)\b", low):
        if any(w in low for w in ("youtube", "spotify", "whatsapp", "notepad", "powerpoint", "amazon", "flipkart", "swiggy", "zomato", "chrome", "edge", "explorer", "calculator", "gmail", "bookmyshow")):
            return "pivot"
    return "refine"


_BARE_RESUME_PHRASES = frozenset({
    "continue", "continue now", "continue it", "continue that", "continue please",
    "go ahead", "go on", "carry on", "proceed", "keep going",
    "do it", "okay do it", "ok do it", "just do it",
    "try again", "complete it", "finish it", "ok continue", "okay continue", "next step",
})


def _is_bare_resume_phrase(text: str) -> bool:
    """Return True when the user gives a short bare continuation cue ('continue', 'proceed', 'go ahead')."""
    s = " ".join(str(text or "").strip().lower().split())
    s = re.sub(r"^(?:hey\s+jarvis|ok(?:ay)?\s+jarvis|jarvis)[,.\s]+", "", s).strip(" .,!?")
    return s in _BARE_RESUME_PHRASES


_AUTO_CHOICE_RE = re.compile(
    r"\b(?:any\s*time|any\s*where|anything|any|your\s+wish|you\s+decide|whichever|whatever)\b",
    re.IGNORECASE,
)

_RELATIVE_DAY_OFFSETS: tuple[tuple[re.Pattern[str], int], ...] = (
    (re.compile(r"\bday\s+after\s+tomorrow\b", re.IGNORECASE), 2),
    (re.compile(r"\btomorrow\b", re.IGNORECASE), 1),
    (re.compile(r"\btoday\b", re.IGNORECASE), 0),
)

_WEEKDAY_MAP: dict[str, int] = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}

_MONTH_MAP: dict[str, int] = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6,
    "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

_WEEKDAY_RE = re.compile(
    r"\b(next\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
    re.IGNORECASE,
)
_MONTH_DAY_RE = re.compile(
    r"\b(?:(\d{1,2})(?:st|nd|rd|th)?\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"|(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?)\b",
    re.IGNORECASE,
)
_ORDINAL_ON_DAY_RE = re.compile(r"\bon\s+(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\b", re.IGNORECASE)


_DATE_TYPO_ALIASES: dict[str, str] = {
    "tmr": "tomorrow", "tmrw": "tomorrow", "tmmrw": "tomorrow",
    "2moro": "tomorrow", "2mrw": "tomorrow", "tdy": "today",
}
_DATE_FUZZY_WORDS: tuple[str, ...] = (
    "tomorrow", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
)


def _normalize_date_typos(text: str) -> str:
    """Normalize common typing/STT misspellings of relative-day and weekday words."""
    import difflib

    words = str(text or "").split()
    out: list[str] = []
    for raw_w in words:
        m_w = re.match(r"^([^a-z0-9]*)([a-z0-9]+)([^a-z0-9]*)$", raw_w, re.IGNORECASE)
        if not m_w:
            out.append(raw_w)
            continue
        pre, core, suf = m_w.group(1), m_w.group(2), m_w.group(3)
        low_c = core.lower()
        repl = _DATE_TYPO_ALIASES.get(low_c)
        if repl is None and len(low_c) >= 6 and low_c.isalpha():
            cands = [w for w in _DATE_FUZZY_WORDS if w[0] == low_c[0]]
            hit = difflib.get_close_matches(low_c, cands, n=1, cutoff=0.78)
            if hit:
                repl = hit[0]
        out.append(f"{pre}{repl or core}{suf}")
    return " ".join(out)


def _resolve_requested_date(text: str, now_dt=None):
    """Resolve relative, weekday, or calendar dates (even with common typos) into a concrete datetime."""
    import datetime

    s = _normalize_date_typos(" ".join(str(text or "").strip().split()))
    if not s:
        return None
    ref = now_dt if now_dt is not None else datetime.datetime.now()

    for rx, offset in _RELATIVE_DAY_OFFSETS:
        if rx.search(s):
            return ref + datetime.timedelta(days=offset)

    m_md = _MONTH_DAY_RE.search(s)
    if m_md:
        day_s = m_md.group(1) or m_md.group(4)
        mon_s = (m_md.group(2) or m_md.group(3) or "").lower()
        mon = _MONTH_MAP.get(mon_s)
        day = int(day_s or 0)
        if mon and 1 <= day <= 31:
            try:
                cand = datetime.datetime(ref.year, mon, day)
                if (cand.date() - ref.date()).days < -30:
                    cand = datetime.datetime(ref.year + 1, mon, day)
                return cand
            except ValueError:
                return None

    m_wd = _WEEKDAY_RE.search(s)
    if m_wd:
        wd = _WEEKDAY_MAP.get(m_wd.group(2).lower())
        if wd is not None:
            delta = (wd - ref.weekday()) % 7
            if m_wd.group(1) and delta == 0:
                delta = 7
            return ref + datetime.timedelta(days=delta)

    m_ord = _ORDINAL_ON_DAY_RE.search(s)
    if m_ord:
        day = int(m_ord.group(1))
        if 1 <= day <= 31:
            yr, mo = ref.year, ref.month
            if day < ref.day:
                mo += 1
                if mo > 12:
                    mo = 1
                    yr += 1
            try:
                return datetime.datetime(yr, mo, day)
            except ValueError:
                return None
    return None


def _clicked_labels_match_date(labels, target_dt) -> bool:
    """Return True once any clicked UI label in this turn already selected target_dt."""
    if not labels or target_dt is None:
        return False
    wd_abbr = target_dt.strftime("%a").lower()
    wd_full = target_dt.strftime("%A").lower()
    mon_abbr = target_dt.strftime("%b").lower()
    day2 = f"{target_dt.day:02d}"
    day_pat = re.compile(rf"\b0?{target_dt.day}\b")
    ord_pat = re.compile(rf"^{target_dt.day}(?:st|nd|rd|th)$")
    for raw in labels:
        lbl = " ".join(str(raw or "").strip().lower().split())
        if not lbl:
            continue
        if lbl == wd_abbr or wd_full in lbl or ord_pat.fullmatch(lbl):
            return True
        if len(day2) == 2 and lbl == day2:
            return True
        if day_pat.search(lbl) and (wd_abbr in lbl or mon_abbr in lbl):
            return True
    return False


_TIME_SLOT_CLICK_RE = re.compile(
    r"\b(?:[01]?\d|2[0-3]):[0-5]\d(?:\s*(?:am|pm))?\b|\b(?:1[0-2]|0?[1-9])\s*(?:am|pm)\b",
    re.I,
)
_DATE_STRIP_WORDS = frozenset({
    "sun", "mon", "tue", "wed", "thu", "fri", "sat",
    "sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
    "today", "tomorrow",
})


def _window_title_shows_date(title: str, target_dt) -> bool:
    """Return True when the active window title explicitly displays target_dt."""
    if not title or target_dt is None:
        return False
    low = " ".join(str(title).lower().split())
    iso_s = target_dt.strftime("%Y-%m-%d")
    dmy_dash = target_dt.strftime("%d-%m-%Y")
    dmy_slash = target_dt.strftime("%d/%m/%Y")
    if iso_s in low or dmy_dash in low or dmy_slash in low:
        return True
    mon_abbr = target_dt.strftime("%b").lower()
    mon_full = target_dt.strftime("%B").lower()
    day_re = rf"0?{target_dt.day}"
    return bool(
        re.search(rf"\b{day_re}\s+(?:{mon_abbr}|{mon_full})\b|\b(?:{mon_abbr}|{mon_full})\s+{day_re}\b", low)
    )


def _extract_requested_slot_label(name: str, args: dict, som_tags: list[dict] | None = None) -> str:
    """Extract the UI label targeted by a click action when inspectable without guessing."""
    if name == "click_ui_element":
        return str(args.get("name") or "").strip()
    if name == "click_tag" and args.get("tag_id") is not None and som_tags:
        try:
            tid = int(float(args["tag_id"]))
        except (TypeError, ValueError):
            return ""
        for tag in som_tags:
            if tag.get("tag") == tid:
                return str(tag.get("name") or "").strip()
        return ""
    if name == "click_screen" and args.get("x") is not None and args.get("y") is not None and som_tags:
        try:
            nx, ny = float(args["x"]), float(args["y"])
        except (TypeError, ValueError):
            return ""
        best_lbl = ""
        best_d2 = 45.0 * 45.0
        for tag in som_tags:
            lbl = str(tag.get("name") or "").strip()
            xy = tag.get("xy") or []
            if len(xy) != 2 or not _TIME_SLOT_CLICK_RE.search(lbl):
                continue
            d2 = (float(xy[0]) - nx) ** 2 + (float(xy[1]) - ny) ** 2
            if d2 <= best_d2:
                best_d2 = d2
                best_lbl = lbl
        return best_lbl
    return ""


def _click_xy_norm(name: str, args: dict, res: dict) -> tuple[float, float] | None:
    """Return normalized (0..1000) screen coordinates of a completed click tool call."""
    sw, sh = pyautogui.size()
    for key in ("xy", "clicked_px"):
        pt = res.get(key)
        if isinstance(pt, (list, tuple)) and len(pt) == 2:
            try:
                return (
                    round(float(pt[0]) / max(1, sw - 1) * 1000),
                    round(float(pt[1]) / max(1, sh - 1) * 1000),
                )
            except (TypeError, ValueError):
                pass
    if name == "click_screen" and args.get("x") is not None and args.get("y") is not None:
        try:
            return float(args["x"]), float(args["y"])
        except (TypeError, ValueError):
            return None
    return None


def _locate_date_candidates_scored(target_dt) -> list[tuple[int, dict, dict]]:
    """Locate scored target_dt date controls in active window -> [(score, raw_item, norm_item), ...]."""
    if target_dt is None:
        return []
    from datetime import timedelta

    sw, sh = pyautogui.size()
    wb = _active_window_bbox()
    if wb and wb[2] > wb[0] and wb[3] > wb[1]:
        wx1, wy1, wx2, wy2 = wb
    else:
        wx1, wy1, wx2, wy2 = 0, 0, sw, sh
    wh = max(1, wy2 - wy1)
    top_cut_y = wy1 + wh * 0.58
    top_band = (wx1, wy1, wx2, min(wy2, max(wy1 + 260, int(top_cut_y))))

    items: list[dict] = []
    try:
        for n in _collect_spatial_ui_nodes(scope="active", max_scan=420, budget=0.14):
            items.append({
                "name": str(n.get("name") or "").strip(),
                "type": str(n.get("type") or "Control"),
                "cx": int(n.get("cx", 0)),
                "cy": int(n.get("cy", 0)),
                "source": "uia",
            })
    except Exception:
        pass
    try:
        for ln in _ocr_extract_lines(region_bbox=top_band, timeout=0.95):
            ltxt = str(ln.get("t") or "").strip()
            if ltxt:
                items.append({
                    "name": ltxt,
                    "type": "OCR",
                    "cx": int(ln.get("cx", 0)),
                    "cy": int(ln.get("cy", 0)),
                    "source": "ocr_line",
                })
            for w in ln.get("words") or []:
                wtxt = str(w.get("t") or "").strip()
                if wtxt:
                    items.append({
                        "name": wtxt,
                        "type": "OCRWord",
                        "cx": int(w.get("cx", 0)),
                        "cy": int(w.get("cy", 0)),
                        "source": "ocr_word",
                    })
    except Exception:
        pass

    if not items:
        return []

    day2 = f"{target_dt.day:02d}"
    wd_abbr = target_dt.strftime("%a").lower()
    wd_full = target_dt.strftime("%A").lower()
    mon_abbr = target_dt.strftime("%b").lower()
    prev_dt = target_dt - timedelta(days=1)
    next_dt = target_dt + timedelta(days=1)
    adj_days = {str(prev_dt.day), f"{prev_dt.day:02d}", str(next_dt.day), f"{next_dt.day:02d}"}
    strip_tokens = _DATE_STRIP_WORDS | adj_days
    day_re = re.compile(rf"\b0?{target_dt.day}\b")
    num_only_re = re.compile(rf"^0?{target_dt.day}$")

    tokenized = []
    for it in items:
        low = " ".join(it["name"].lower().split())
        toks = set(re.findall(r"[a-z0-9]+", low))
        tokenized.append((it, low, toks))

    scored: list[tuple[int, dict]] = []
    for it, low, toks in tokenized:
        if not low:
            continue
        # Skip multi-day OCR horizontal lines (e.g. 'SAT 02 SUN 03 MON 04') whose midpoint misses the specific pill.
        if it["source"] == "ocr_line" and len(toks) > 4 and bool(toks & adj_days):
            continue
        score = 0
        has_day_word = bool(day_re.search(low))
        has_wd_or_mon = wd_abbr in toks or wd_full in toks or mon_abbr in toks
        if has_day_word and has_wd_or_mon:
            score = 100
        elif num_only_re.fullmatch(low):
            has_date_neighbor = False
            strong_neighbor = False
            for oit, _olow, otoks in tokenized:
                if oit is it or not (otoks & strip_tokens):
                    continue
                dx = abs(oit["cx"] - it["cx"])
                dy = abs(oit["cy"] - it["cy"])
                same_row = dy <= 45 and 14 <= dx <= 360
                stacked_pill = dx <= 45 and 8 <= dy <= 85
                if same_row or stacked_pill:
                    has_date_neighbor = True
                    if otoks & ({wd_abbr, wd_full, mon_abbr} | adj_days):
                        strong_neighbor = True
                        break
            if has_date_neighbor:
                score = 65 + (15 if low == day2 else 0) + (15 if strong_neighbor else 0)
        elif low in (wd_abbr, wd_full):
            for oit, olow, _otoks in tokenized:
                if oit is it:
                    continue
                dx = abs(oit["cx"] - it["cx"])
                dy = abs(oit["cy"] - it["cy"])
                if num_only_re.fullmatch(olow) and ((dx <= 45 and 8 <= dy <= 85) or (dy <= 40 and 14 <= dx <= 160)):
                    score = 75
                    break
        if score <= 0:
            continue
        if it["source"] == "uia":
            score += 15
        if it["cy"] <= top_cut_y:
            score += 10
        scored.append((score, it))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["cy"], pair[1]["cx"]))
    deduped_pairs: list[tuple[int, dict]] = []
    for sc, cand in scored:
        if any((cand["cx"] - prev["cx"]) ** 2 + (cand["cy"] - prev["cy"]) ** 2 <= 32 * 32 for _psc, prev in deduped_pairs):
            continue
        deduped_pairs.append((sc, cand))
        if len(deduped_pairs) >= 6:
            break
    formatted = _format_ui_items([cand for _sc, cand in deduped_pairs], limit=6)
    return [(deduped_pairs[i][0], deduped_pairs[i][1], formatted[i]) for i in range(len(formatted))]


def _locate_date_candidates_for_target(target_dt) -> list[dict]:
    """Locate normalized 0..1000 target_dt date controls in the active window."""
    return [fmt for _sc, _raw, fmt in _locate_date_candidates_scored(target_dt)]


_GLOBAL_TOP_SEARCH_RE = re.compile(
    r"\bsearch\s+(?:for\s+)?(?:movies?|events?|plays?|sports?|activities?|shows?|products?|brands?|everything|all|amazon|flipkart|restaurants?)\b",
    re.I,
)
_IN_LISTING_LABEL_RE = re.compile(r"\b(?:book|tickets?|showtimes?|reserve|schedule|buy\s+tickets?|select\s+seats?)\b", re.I)


def _check_global_search_redirect(
    name: str,
    args: dict,
    turn_user_text: str,
    turn_clicked_labels: list[str],
    turn_date_selected: bool,
) -> tuple[dict | None, str | None]:
    """Prevent clicking global sitewide top-bar search after entering a showtimes/listing page; focus in-page filter instead."""
    if name not in ("click_ui_element", "click_tag") or not turn_user_text:
        return None, None
    in_listing = bool(
        turn_date_selected
        or "showtime" in _active_window_title().lower()
        or any(_IN_LISTING_LABEL_RE.search(lbl) for lbl in (turn_clicked_labels or []))
    )
    if not in_listing:
        return None, None
    try:
        som_tags = get_som_tags_summary()
    except Exception:
        som_tags = []
    tgt_lbl = _extract_requested_slot_label(name, args, som_tags=som_tags)
    if not tgt_lbl or not _GLOBAL_TOP_SEARCH_RE.search(tgt_lbl):
        return None, None
    if re.search(r"\b(?:another|different|new)\s+(?:movie|film|show|event|product|item)\b", turn_user_text, re.I):
        return None, None

    inpage_focused = None
    try:
        inpage_focused = _focus_inpage_filter_search(scope="active", record_focus=True)
    except Exception:
        inpage_focused = None
    try:
        fresh_img = capture_screen_jpeg_b64(grid=True, som=True)
    except Exception:
        fresh_img = None
    try:
        fresh_tags = get_som_tags_summary()
    except Exception:
        fresh_tags = []

    err: dict[str, Any] = {
        "ok": False,
        "wrong_global_search": True,
        "blocked_target": tgt_lbl,
    }
    if inpage_focused is not None:
        _ex, _ey, ename = inpage_focused
        err["redirected_to_inpage_filter"] = ename
        err["selection_ready"] = True
        err["error"] = (
            f"Blocked clicking global top-bar '{tgt_lbl}' because it leaves this showtimes/listing page. "
            f"Opened and focused the page's in-page filter box ('{ename}') instead — call type_text({{'text': '<short venue name>', 'press_enter': True}}) right now."
        )
    else:
        err["error"] = (
            f"Blocked clicking global top-bar '{tgt_lbl}' while already inside this showtimes/listing page (it would navigate away). "
            f"Scroll down or call click_ui_element({{'name': '<slot>', 'near': '<venue>'}}) directly instead."
        )
    if fresh_tags:
        err["tags"] = fresh_tags
    return err, fresh_img


_VENUE_PREPOSITION_RE = re.compile(r"\b(?:in|at)\s+([a-z0-9][a-z0-9:'&\-\s]{1,65})", re.I)
_VENUE_STOP_BOUNDARY_RE = re.compile(
    r"\b(?:for\s+(?:today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday|tonight|morning|evening|night)"
    r"|today|tomorrow|day\s+after\s+tomorrow|any\s*time|anywhere|anything|your\s+wish"
    r"|monday|tuesday|wednesday|thursday|friday|saturday|sunday"
    r"|theatre|theater|showtimes?|ahow|show|tickets?|seats?|morning|afternoon|evening|night"
    r"|\d{1,2}[:\s]\d{2}(?:\s*(?:am|pm))?|\d{1,2}\s*(?:am|pm))\b",
    re.I,
)
_NON_VENUE_WORDS = frozenset({
    "chrome", "edge", "brave", "firefox", "safari", "browser", "bookmyshow", "youtube", "spotify",
    "whatsapp", "notepad", "explorer", "downloads", "documents", "pictures", "desktop",
    "english", "hindi", "telugu", "tamil", "kannada", "malayalam", "marathi", "bengali",
    "2d", "3d", "4dx", "imax", "dolby", "background", "foreground", "full", "fullscreen",
    "this", "that", "here", "screen", "the", "a", "an", "my",
})
_CLOSE_FILTER_CLICK_RE = re.compile(r"^(?:close|clear|cancel)\s+search$|^clear\s+filter$", re.I)


def _extract_requested_venue(text: str) -> str:
    """Extract an explicit venue/location constraint (e.g. 'in amb cinemas') cleanly without app/language false hits."""
    s = " ".join(str(text or "").strip().split())
    if not s:
        return ""
    # Prefer the latest segment first when user switched constraints via clarification/refinement.
    segments = [seg.strip() for seg in re.split(r"\|\s*(?:LATEST\s+USER\s+CHANGE|CLARIFICATION\s+ANSWER)\s*:\s*", s) if seg.strip()]
    for seg in reversed(segments):
        for m in _VENUE_PREPOSITION_RE.finditer(seg):
            raw = m.group(1).strip(" ,.-:")
            cut = _VENUE_STOP_BOUNDARY_RE.search(raw)
            if cut and cut.start() > 0:
                raw = raw[:cut.start()].strip(" ,.-:")
            elif cut and cut.start() == 0:
                continue
            words = re.findall(r"[a-z0-9]+", raw.lower())
            if not words:
                continue
            while words and words[0] in ("the", "a", "an"):
                words.pop(0)
            if not words or all(w in _NON_VENUE_WORDS for w in words):
                continue
            if len(words) == 1 and (words[0] in _NON_VENUE_WORDS or len(words[0]) < 3):
                continue
            return " ".join(raw.split())[:60]
    return ""


def _venue_already_confirmed(venue: str, active_filter: str, clicked_labels: list[str], win_title: str) -> bool:
    """Return True if the requested venue is already active via filter search, clicked item, or title."""
    v_toks = [t for t in re.findall(r"[a-z0-9]+", str(venue or "").lower()) if len(t) >= 3 and t not in _NON_VENUE_WORDS]
    if not v_toks:
        return False
    pools = [str(active_filter or "").lower(), str(win_title or "").lower()] + [str(c or "").lower() for c in (clicked_labels or [])]
    for p in pools:
        if not p:
            continue
        if v_toks[0] in p and sum(1 for tk in v_toks if tk in p) >= max(1, len(v_toks) // 2):
            return True
    return False


def _apply_pre_slot_venue_and_filter_guards(
    name: str,
    args: dict,
    turn_user_text: str,
    turn_clicked_labels: list[str],
    turn_active_inpage_filter: str,
) -> tuple[dict | None, dict]:
    """Keep active filter intact (block speculative Close search) and enforce explicit 'in <venue>' constraints on slots."""
    if name not in ("click_ui_element", "click_tag", "click_screen") or not turn_user_text:
        return None, args
    if (
        name == "click_ui_element"
        and turn_active_inpage_filter
        and _CLOSE_FILTER_CLICK_RE.match(" ".join(str(args.get("name") or "").strip().lower().split()))
        and not re.search(r"\b(?:clear|reset|close|cancel)\b", turn_user_text.lower())
    ):
        return {
            "ok": False,
            "close_search_clears_filter": True,
            "error": (
                f"Blocked '{args.get('name')}' because '{turn_active_inpage_filter}' filter is active (closing/clearing search resets the filtered list!). "
                f"Click a matching visible item or pass near={turn_active_inpage_filter!r} on your target slot directly."
            ),
        }, args

    req_venue = _extract_requested_venue(turn_user_text)
    if not req_venue:
        return None, args
    if name == "click_ui_element" and args.get("near"):
        return None, args

    try:
        som_tags = get_som_tags_summary()
    except Exception:
        som_tags = []
    slot_lbl = _extract_requested_slot_label(name, args, som_tags=som_tags)
    if not slot_lbl or not _TIME_SLOT_CLICK_RE.search(slot_lbl):
        return None, args
    if _venue_already_confirmed(req_venue, turn_active_inpage_filter, turn_clicked_labels, _active_window_title()):
        return None, args

    if name == "click_ui_element":
        new_args = {k: v for k, v in args.items() if k != "index"}
        new_args["near"] = req_venue
        print(f"[VENUE_GUARD] Enforced near={req_venue!r} on slot '{slot_lbl}'", flush=True)
        return None, new_args

    return {
        "ok": False,
        "wrong_venue_unfiltered": True,
        "requested_venue": req_venue,
        "blocked_slot": slot_lbl,
        "error": (
            f"Blocked bare slot '{slot_lbl}' via {name} because user requested '{req_venue}', which has not been filtered or matched yet. "
            f"Call click_ui_element({{'name': {slot_lbl!r}, 'near': {req_venue!r}}}) directly instead."
        ),
    }, args


def _check_pre_slot_date_gate(
    name: str,
    args: dict,
    turn_user_text: str,
    turn_clicked_labels: list[str],
    turn_date_selected: bool,
    gate_blocks: int = 0,
) -> tuple[dict | None, str | None, list[dict] | None, bool]:
    """Block premature clock-slot clicks on a non-today date and auto-click verified date pills as fallback."""
    if turn_date_selected or name not in ("click_ui_element", "click_tag", "click_screen"):
        return None, None, None, False
    from datetime import datetime

    now_dt = datetime.now()
    target_dt = _resolve_requested_date(turn_user_text, now_dt=now_dt)
    if target_dt is None or target_dt.date() == now_dt.date():
        return None, None, None, False

    try:
        som_tags = get_som_tags_summary()
    except Exception:
        som_tags = []
    slot_lbl = _extract_requested_slot_label(name, args, som_tags=som_tags)
    if not slot_lbl or not _TIME_SLOT_CLICK_RE.search(slot_lbl):
        return None, None, None, False

    if (
        _clicked_labels_match_date([slot_lbl], target_dt)
        or _clicked_labels_match_date(turn_clicked_labels, target_dt)
        or _window_title_shows_date(_active_window_title(), target_dt)
    ):
        return None, None, None, False

    scored_cands = _locate_date_candidates_scored(target_dt)
    if not scored_cands and _window_browser_key(_active_window_title()):
        try:
            pyautogui.press("home")
            time.sleep(0.38)
            scored_cands = _locate_date_candidates_scored(target_dt)
        except Exception:
            pass
    cands = [fmt for _sc, _raw, fmt in scored_cands]

    tab_lbl = f"{target_dt.strftime('%a').upper()} {target_dt.strftime('%d')}"
    day_lbl = f"{target_dt.day:02d}"

    # Deterministic fallback: if we located an unambiguous date pill (score >= 85), select it automatically once.
    if scored_cands and scored_cands[0][0] >= 85:
        _best_sc, best_raw, best_fmt = scored_cands[0]
        try:
            xy_res, xy_img = _perform_xy_click(
                int(best_raw["cx"]),
                int(best_raw["cy"]),
                delay=0.48,
                som=True,
                include_snapshot=True,
                post_change_settle=0.12,
            )
        except Exception:
            xy_res, xy_img = None, None
        if isinstance(xy_res, dict) and xy_res.get("ok"):
            err_auto: dict[str, Any] = {
                "ok": False,
                "date_not_selected_yet": False,
                "auto_selected_date": best_fmt["name"],
                "requested_date": target_dt.strftime("%Y-%m-%d"),
                "requested_day_label": tab_lbl,
                "blocked_slot": slot_lbl,
                "date_candidates": cands,
                "active_window": _active_window_title(),
                "hint": f"Screen & tags ALREADY reflect '{tab_lbl}' — inspect the visible timeslots directly without calling see_screen().",
                "error": (
                    f"Blocked stale slot '{slot_lbl}' because {target_dt.strftime('%A, %d %b')} ('{tab_lbl}' / '{day_lbl}') "
                    f"was not selected yet. Fallback auto-clicked date '{best_fmt['name']}' at (x={best_fmt['x']}, y={best_fmt['y']}) "
                    f"and refreshed the screen — immediately select the best available time slot from this updated screenshot."
                ),
            }
            if xy_res.get("tags"):
                err_auto["tags"] = xy_res["tags"]
            if xy_res.get("visible_elements") is not None:
                err_auto["visible_elements"] = xy_res["visible_elements"]
            return err_auto, xy_img, cands, True

    try:
        fresh_img = capture_screen_jpeg_b64(grid=True, som=True)
    except Exception:
        fresh_img = None
    try:
        fresh_tags = get_som_tags_summary()
    except Exception:
        fresh_tags = []

    err: dict[str, Any] = {
        "ok": False,
        "date_not_selected_yet": True,
        "requested_date": target_dt.strftime("%Y-%m-%d"),
        "requested_day_label": tab_lbl,
        "blocked_slot": slot_lbl,
    }
    if gate_blocks >= 2:
        err["stop_and_inform_user"] = True
        err["error"] = (
            f"Requested date {target_dt.strftime('%A, %d %b')} ('{tab_lbl}' / '{day_lbl}') could not be selected after fallback retries. "
            f"Stop scrolling/retrying and briefly inform the user."
        )
    elif cands:
        err["date_candidates"] = cands
        err["error"] = (
            f"Blocked clicking clock slot '{slot_lbl}' because user requested {target_dt.strftime('%A, %d %b')} "
            f"('{tab_lbl}' / '{day_lbl}'), which has NOT been selected yet. "
            f"Click the requested date FIRST using date_candidates ({cands[0]['name']!r} at x={cands[0]['x']}, y={cands[0]['y']} via click_screen), "
            f"then inspect the refreshed screen before selecting a time slot."
        )
    else:
        err["error"] = (
            f"Blocked clicking clock slot '{slot_lbl}' because user requested {target_dt.strftime('%A, %d %b')} "
            f"('{tab_lbl}' / '{day_lbl}'), which has NOT been selected yet. "
            f"Look for a visible date selector/calendar dropdown and click '{tab_lbl}' / '{day_lbl}' FIRST, or stop and inform the user if unavailable."
        )
    if fresh_tags:
        err["tags"] = fresh_tags
    return err, fresh_img, cands, False


_BOOKING_TRANSITION_RE = re.compile(
    r"\b(?:book|tickets?|showtimes?|reserve|schedule|availability|flights?|trains?|buses?)\b",
    re.I,
)
_DATE_CUE_RESULT_RE = re.compile(
    r"\b(?:today|tomorrow|sun|mon|tue|wed|thu|fri|sat)\b",
    re.I,
)


def _extract_date_candidates_from_result(res: dict, target_dt) -> list[dict]:
    """Zero-cost fast match for target_dt directly from already-captured visible_elements and tags."""
    if not isinstance(res, dict) or target_dt is None:
        return []
    wd_abbr = target_dt.strftime("%a").lower()
    wd_full = target_dt.strftime("%A").lower()
    mon_abbr = target_dt.strftime("%b").lower()
    day2 = f"{target_dt.day:02d}"
    day_re = re.compile(rf"\b0?{target_dt.day}\b")
    out: list[dict] = []
    seen_xy: set[tuple[int, int]] = set()
    for key in ("visible_elements", "tags"):
        seq = res.get(key)
        if not isinstance(seq, list):
            continue
        for item in seq:
            if not isinstance(item, dict):
                continue
            nm = str(item.get("name") or "").strip()
            low = " ".join(nm.lower().split())
            if not low:
                continue
            toks = set(re.findall(r"[a-z0-9]+", low))
            strong = (day_re.search(low) and (wd_abbr in toks or wd_full in toks or mon_abbr in toks)) or (low == day2)
            if not strong:
                continue
            if "x" in item and "y" in item:
                nx, ny = int(item["x"]), int(item["y"])
            elif isinstance(item.get("xy"), (list, tuple)) and len(item["xy"]) == 2:
                nx, ny = int(item["xy"][0]), int(item["xy"][1])
            else:
                continue
            k = (nx // 12, ny // 12)
            if k in seen_xy:
                continue
            seen_xy.add(k)
            out.append({"name": nm, "type": str(item.get("type") or "Control"), "x": nx, "y": ny})
    return out[:6]


def _should_preserve_selected_date(
    new_goal: str,
    prev_date_iso: str,
    prev_hwnd: int,
    cur_hwnd: int,
) -> bool:
    """Return True when continuing on the same window & resolved calendar date so date isn't re-clicked."""
    if not prev_date_iso:
        return False
    if prev_hwnd and cur_hwnd and cur_hwnd != prev_hwnd:
        return False
    dt = _resolve_requested_date(new_goal)
    return dt is not None and dt.strftime("%Y-%m-%d") == prev_date_iso


def _has_clock_slots_in_result(res: dict) -> bool:
    """Return True when a tool result already exposes clock-time slot items (e.g. '08:25 AM')."""
    if not isinstance(res, dict):
        return False
    for key in ("tags", "visible_elements"):
        seq = res.get(key)
        if not isinstance(seq, list):
            continue
        for item in seq:
            if isinstance(item, dict) and _TIME_SLOT_CLICK_RE.search(str(item.get("name") or "")):
                return True
    return False


def _should_probe_date_candidates(last_nm: str, last_args: dict, last_r: dict) -> tuple[bool, bool]:
    """Return (should_probe, is_booking_nav) when a completed step likely landed on a date-selectable page."""
    if _has_clock_slots_in_result(last_r):
        return True, False
    if last_nm in ("click_ui_element", "click_tag"):
        clicked_txt = " ".join(
            str(v or "") for v in ((last_args or {}).get("name"), last_r.get("clicked"), last_r.get("label"))
        )
        if _BOOKING_TRANSITION_RE.search(clicked_txt):
            return True, True
    if last_nm in ("see_screen", "list_ui_elements", "press_hotkey", "scroll_screen"):
        for key in ("tags", "visible_elements"):
            seq = last_r.get(key)
            if isinstance(seq, list) and any(
                isinstance(it, dict) and _DATE_CUE_RESULT_RE.search(str(it.get("name") or ""))
                for it in seq
            ):
                return True, False
    return False, False


def _auto_choice_goal_note(
    text: str,
    now_dt=None,
    clicked_labels=None,
    date_confirmed: bool = False,
    date_candidates: list[dict] | None = None,
) -> str:
    """Return explicit resolved-date constraint & non-stopping auto-choice guidance across any workflow."""
    from datetime import datetime as _dt_ac

    s = " ".join(str(text or "").strip().split())
    notes: list[str] = []
    ref_dt = now_dt if now_dt is not None else _dt_ac.now()
    target_dt = _resolve_requested_date(s, now_dt=ref_dt)
    if (
        target_dt is not None
        and target_dt.date() != ref_dt.date()
        and not date_confirmed
        and not _clicked_labels_match_date(clicked_labels, target_dt)
    ):
        tab_lbl = f"{target_dt.strftime('%a').upper()} {target_dt.strftime('%d')}"
        day_lbl = f"{target_dt.day:02d}"
        if date_candidates:
            c0 = date_candidates[0]
            notes.append(
                f" DATE CONSTRAINT: User requested {target_dt.strftime('%A, %d %b')} ('{tab_lbl}' / '{day_lbl}'). "
                f"Click date_candidates[0] ({c0['name']!r} at x={c0['x']}, y={c0['y']} via click_screen) FIRST right now BEFORE filtering venues or picking a time slot."
            )
        else:
            notes.append(
                f" DATE CONSTRAINT: User requested {target_dt.strftime('%A, %d %b')} (date pill/tab e.g. '{tab_lbl}' / '{day_lbl}') — "
                f"click '{tab_lbl}' or '{day_lbl}' FIRST once visible (do NOT scroll unnecessarily when dates/slots are visible; NEVER click a time slot on Today's date)."
            )
    if _AUTO_CHOICE_RE.search(s):
        notes.append(
            " Honor every explicit constraint stated by the user (date, location, app/provider, quantity), and ONLY pick the first/best available option for unspecified choices (such as time/slot when 'anytime') — NEVER stop to ask the user to pick."
        )
    return "".join(notes)


def _is_post_reply_refinement(tx_str: str, resumable_goal: str, resumable_app: str, age_s: float) -> bool:
    """Return True when a follow-up utterance adjusts an active paused/recent goal rather than starting a fresh query."""
    if not resumable_goal or age_s > 240.0:
        return False
    low = " ".join(str(tx_str or "").strip().lower().split())
    if not low or _is_pure_open_app_command(tx_str) is not None:
        return False
    if re.match(r"^(?:what|why|how|who|when|where|tell\s+me|explain|can\s+you|check|describe|summarize|read)\b", low):
        return False
    if _classify_mid_task_update(tx_str, resumable_goal) != "refine":
        return False
    if re.search(r"\b(?:instead|actually|change|switch|rather|make\s+it|want\s+\d+|i\s+meant|meant|prefer)\b", low):
        return True
    if re.search(r"^(?:no|not|use|select|pick|try|book|choose)[,\s]+\w+", low):
        return True
    # Standalone new commands or status observations inside the active app are independent turns, not goal refinements.
    if re.match(
        r"^(?:play|pause|stop|resume|unpause|search|find|scroll|mute|unmute|volume|click|type|write|send|close|open|turn|skip|next|previous|you|it\b|this\b|that\b|hey\b|did\s+not|didn't|not\s+)",
        low,
    ):
        return False
    if resumable_app and len(low.split()) <= 6:
        try:
            if _active_window_matches_app(_active_window_title(), "", resumable_app, resumable_app):
                return True
        except Exception:
            pass
    return False


async def main(
    live_screen: bool = False,
    fps: float = 0.5,
    model: str = MODEL,
    on_reply=None,
    text_input_queue=None,
    on_user_text=None,
    on_file_chooser=None,
    on_hologram_view=None,
    on_toggle_mic=None,
):
    global _STATUS_CALLBACK, _FILE_CHOOSER_CALLBACK, _HOLOGRAM_VIEW_CALLBACK, _GESTURE_TOGGLE_MIC_CB
    APP_EXIT.clear()
    TURN_ABORT.clear()

    def _status_reply_cb(msg: str, done: bool = False, persist: bool = False, is_status: bool = True):
        if on_reply is None:
            return
        try:
            on_reply(msg, done, persist=persist, is_status=is_status)
        except TypeError:
            try:
                on_reply(msg, done, persist=persist)
            except TypeError:
                on_reply(msg, done)

    _STATUS_CALLBACK = _status_reply_cb if on_reply is not None else None
    _FILE_CHOOSER_CALLBACK = on_file_chooser
    _HOLOGRAM_VIEW_CALLBACK = on_hologram_view
    _GESTURE_TOGGLE_MIC_CB = on_toggle_mic
    def _warm_disk_and_semantic() -> None:
        try:
            disk_assistant.warm_index()
            disk_assistant.warm_semantic_index()
        except Exception:
            pass

    threading.Thread(target=_get_start_apps, daemon=True).start()
    threading.Thread(target=_ensure_ocr_worker, daemon=True).start()
    threading.Thread(target=_warm_disk_and_semantic, daemon=True).start()
    screen_recall.start_recorder(app_exit_event=APP_EXIT)
    hand_gestures.start_if_enabled(
        run_tool_fn=run_tool,
        status_cb=_report_status,
        active_title_fn=_active_window_title,
        toggle_mic_fn=_GESTURE_TOGGLE_MIC_CB,
        app_exit_event=APP_EXIT,
    )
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
    eff_system_instruction = _build_live_system_instruction(custom_live_prompt)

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
        pending_offline_chats: list[str] = []

        async def _wait_until_network_back() -> bool:
            """Poll DNS/TCP while handling local [CHAT] and optional offline voice commands cleanly."""
            voice_q: asyncio.Queue[str] = asyncio.Queue(maxsize=32)
            wake_off = asyncio.Event()
            reg_fn = getattr(text_input_queue, "register_async_wake", None) if text_input_queue is not None else None
            if callable(reg_fn):
                reg_fn(loop, wake_off)

            def _offline_status_or_reply(msg: str, persist: bool = False) -> None:
                if on_reply is not None:
                    try:
                        on_reply(msg, True, persist=persist, is_status=False)
                        return
                    except TypeError:
                        try:
                            on_reply(msg, True)
                            return
                        except Exception:
                            pass
                    except Exception:
                        pass
                _report_status(msg, persist=persist)

            voice_bridge = None
            if offline_commands.is_offline_voice_enabled():
                def _on_off_voice(cmd_txt: str) -> None:
                    def _push():
                        if not voice_q.full():
                            voice_q.put_nowait(cmd_txt)
                        wake_off.set()
                    try:
                        loop.call_soon_threadsafe(_push)
                    except Exception:
                        pass

                def _off_app_names() -> list[str]:
                    try:
                        return [str(nm) for nm, _ in (_get_start_apps() or ())]
                    except Exception:
                        return []

                voice_bridge = offline_commands.OfflineVoiceBridge(
                    on_command=_on_off_voice,
                    app_names_fn=_off_app_names,
                )
                if voice_bridge.start():
                    mode_lbl = "Moonshine ONNX" if getattr(voice_bridge, "backend", "") == "sherpa" else "Windows Speech"
                    print(f"[OFFLINE VOICE] Listening locally via {mode_lbl}.", flush=True)
                else:
                    voice_bridge = None

            async def _drain_mic_pcm_loop() -> None:
                while not APP_EXIT.is_set():
                    while not mic_queue.empty():
                        try:
                            chk = mic_queue.get_nowait()
                            if voice_bridge is not None:
                                voice_bridge.feed_pcm(chk)
                        except asyncio.QueueEmpty:
                            break
                    await asyncio.sleep(0.03)

            async def _offline_command_worker() -> None:
                while not APP_EXIT.is_set():
                    wake_off.clear()
                    # Flush any [CHAT] command captured right as internet dropped before polling queue
                    while not APP_EXIT.is_set() and pending_offline_chats:
                        txt_pre = "\n".join(ln.rstrip() for ln in str(pending_offline_chats.pop(0) or "").strip().splitlines()).strip()
                        if not txt_pre:
                            continue
                        print(f"[OFFLINE CHAT] {txt_pre}", flush=True)
                        if callable(on_user_text):
                            try:
                                on_user_text(txt_pre, is_speech=False)
                            except Exception:
                                pass
                        await asyncio.to_thread(
                            offline_commands.handle_offline_command,
                            txt_pre,
                            run_tool_fn=run_tool,
                            status_cb=_offline_status_or_reply,
                        )
                    # Handle typed [CHAT] commands offline
                    if text_input_queue is not None:
                        while not APP_EXIT.is_set():
                            try:
                                raw_off = text_input_queue.get_nowait()
                            except Exception:
                                break
                            txt_off = "\n".join(ln.rstrip() for ln in str(raw_off or "").strip().splitlines()).strip()
                            if not txt_off:
                                continue
                            print(f"[OFFLINE CHAT] {txt_off}", flush=True)
                            if callable(on_user_text):
                                try:
                                    on_user_text(txt_off, is_speech=False)
                                except Exception:
                                    pass
                            await asyncio.to_thread(
                                offline_commands.handle_offline_command,
                                txt_off,
                                run_tool_fn=run_tool,
                                status_cb=_offline_status_or_reply,
                            )
                    # Handle spoken offline commands
                    while not APP_EXIT.is_set() and not voice_q.empty():
                        try:
                            v_txt = voice_q.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                        print(f"[OFFLINE VOICE] {v_txt}", flush=True)
                        if callable(on_user_text):
                            try:
                                on_user_text(v_txt, is_speech=True)
                            except Exception:
                                pass
                        await asyncio.to_thread(
                            offline_commands.handle_offline_command,
                            v_txt,
                            run_tool_fn=run_tool,
                            status_cb=_offline_status_or_reply,
                            from_voice=True,
                        )
                    try:
                        await asyncio.wait_for(wake_off.wait(), timeout=0.06)
                    except asyncio.TimeoutError:
                        pass

            mic_task = asyncio.create_task(_drain_mic_pcm_loop())
            off_task = asyncio.create_task(_offline_command_worker())
            try:
                while not APP_EXIT.is_set():
                    if await _run_daemon_async(_os_internet_connected, timeout=0.4, default=False):
                        ok_net, _ = await _run_daemon_async(
                            _check_network_reachable, "generativelanguage.googleapis.com", 443, 1.0,
                            timeout=1.2, default=(False, 1200.0),
                        )
                        if ok_net and not APP_EXIT.is_set():
                            return True
                    for _ in range(4):
                        if APP_EXIT.is_set():
                            return False
                        await asyncio.sleep(0.15)
                    try:
                        due_off = await asyncio.to_thread(reminders.pop_due_reminders)
                        for d_off in due_off:
                            off_msg = f"Reminder: {d_off.get('task', '')}"
                            if d_off.get("missed_by"):
                                off_msg += f" (missed by {d_off['missed_by']})"
                            _offline_status_or_reply(off_msg, persist=False)
                    except Exception:
                        pass
                return False
            finally:
                mic_task.cancel()
                off_task.cancel()
                await asyncio.gather(mic_task, off_task, return_exceptions=True)
                if voice_bridge is not None:
                    voice_bridge.stop()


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
                    pre_os_ok = await _run_daemon_async(_os_internet_connected, timeout=0.4, default=True)
                    if APP_EXIT.is_set():
                        break
                    if not pre_os_ok:
                        saw_net_err = True
                        if net_state != "offline":
                            net_state = "offline"
                            was_degraded = True
                            _report_status("No internet connection. Waiting to reconnect...", persist=True)
                    else:
                        for idx, api_key in enumerate(ordered_keys):
                            if APP_EXIT.is_set():
                                break
                            ws_url = f"{ws_base}?key={api_key}"
                            try:
                                conn = await ws_stack.enter_async_context(
                                    websockets.connect(ws_url, open_timeout=8, close_timeout=0.35, max_size=None, ping_interval=None)
                                )
                                await conn.send(setup_payload)
                                try:
                                    setup_msg = json.loads(await asyncio.wait_for(conn.recv(), timeout=8))
                                except Exception:
                                    setup_msg = {}
                                if "setupComplete" not in setup_msg:
                                    await ws_stack.aclose()
                                    conn = await ws_stack.enter_async_context(
                                        websockets.connect(ws_url, open_timeout=8, close_timeout=0.35, max_size=None, ping_interval=None)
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
                                    net_ok, _ = await _run_daemon_async(
                                        _check_network_reachable, "generativelanguage.googleapis.com", 443, 1.2,
                                        timeout=1.4, default=(False, 1400.0),
                                    )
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
                turn_clicked_labels: list[str] = []
                turn_date_selected: bool = False
                turn_date_gate_blocks: int = 0
                turn_pending_date_cands: list[dict] = []
                turn_active_inpage_filter: str = ""
                turn_active_app: str = ""
                turn_active_hwnd: int = 0
                turn_active_is_browser: bool = False
                last_resumable_goal: str = ""
                last_resumable_app: str = ""
                last_resumable_hwnd: int = 0
                last_resumable_is_browser: bool = False
                last_resumable_opened: set[str] = set()
                last_resumable_opened_order: list[str] = []
                last_resumable_ts: float = 0.0
                last_resumable_date_iso: str = ""
                last_resumable_date_hwnd: int = 0
                turn_seq: int = 0
                turn_origin: str = "speech"
                turn_ui_cache: dict = {}
                paused_clarification_goal: str = ""
                clar_resolved_seq_at_pause: int = -1
                last_model_question_ts: float = 0.0
                turn_tool_token: int = _begin_active_turn_token()
                last_in_tx_ts: float = 0.0
                last_reply_done_t: float = 0.0
                reply_finished_after_tx: bool = True
                turn_nav_blocked_reason: str | None = None
                reply_chunks: list[str] = []
                reply_text_chunks: list[str] = []
                raw_reply_buf: str = ""
                reply_emitted_text: str = ""
                turn_flushed = False
                recent_replies: list[tuple[str, float]] = []
                disconnect_reason = ""
                session_offline_evt = asyncio.Event()
                last_net_ok_t = time.monotonic()

                async def _trigger_offline_now(reason: str = "network lost") -> None:
                    nonlocal disconnect_reason, net_state, was_degraded
                    disconnect_reason = reason
                    session_offline_evt.set()
                    if net_state != "offline":
                        net_state = "offline"
                        was_degraded = True
                        _report_status("No internet connection. Waiting to reconnect...", persist=True)
                    try:
                        tr = getattr(gws, "transport", None)
                        if tr is not None:
                            tr.abort()
                    except Exception:
                        pass
                    try:
                        await asyncio.wait_for(gws.close(), timeout=0.25)
                    except Exception:
                        pass

                def _dispatch_user_text(txt_u: str, is_speech: bool = True) -> None:
                    if on_user_text is None or not txt_u:
                        return
                    try:
                        on_user_text(txt_u, is_speech=is_speech)
                    except TypeError:
                        try:
                            on_user_text(txt_u)
                        except Exception:
                            pass
                    except Exception:
                        pass

                def _is_mid_turn_correction(tx_str: str) -> bool:
                    low_m = " ".join(str(tx_str or "").strip().lower().split())
                    if not low_m:
                        return False

                    if re.search(r"\b(?:instead|actually|change|switch|rather|forget|nevermind|never mind|cancel that|leave that|make it|want\s+\d+|i\s+want|i\s+meant|meant|prefer)\b", low_m):
                        return True
                    if re.search(r"^(?:no|not|wait)[,\s]+\w+", low_m):
                        return True
                    if re.search(r"^(?:open|play|book|select|search|close|scroll|click|buy|order|go\s+to|try|pick|use|type|send|find|add|skip|remove)\b", low_m) and len(low_m.split()) >= 2:
                        return True
                    return False


                def _begin_user_turn(raw_text: str, *, is_speech: bool = True) -> bool:
                    """Reset, adapt, or extend turn state for a spoken or typed user utterance. Return False if ignored/aborted."""
                    global _LAST_MEDIA_INTENT, _LAST_FS_INTENT, _LAST_PAUSE_ACTION_TS, _LAST_PLAY_ACTION_TS, _LAST_MEDIA_TOGGLE_TS, _LAST_MEDIA_TOGGLE_INTENT, _LAST_USER_UTTERANCE
                    nonlocal turn_nav_blocked_reason, turn_user_text, turn_action_clauses, turn_date_selected, turn_date_gate_blocks, turn_active_inpage_filter
                    nonlocal turn_active_app, turn_active_hwnd, turn_active_is_browser, turn_seq, last_in_tx_ts, reply_finished_after_tx
                    nonlocal turn_origin, turn_ui_cache, paused_clarification_goal, clar_resolved_seq_at_pause, last_model_question_ts, turn_tool_token
                    nonlocal last_resumable_goal, last_resumable_app, last_resumable_hwnd, last_resumable_is_browser, last_resumable_opened, last_resumable_opened_order, last_resumable_ts, last_resumable_date_iso, last_resumable_date_hwnd
                    tx_clean = str(raw_text or "").strip()
                    if not tx_clean:
                        return False

                    now_tx = time.monotonic()
                    was_busy_turn = bool(turn_pending_apps or tool_lock.locked() or tool_tasks or not reply_finished_after_tx)
                    if is_speech and turn_origin == "chat" and was_busy_turn and (now_tx - last_in_tx_ts) < 45.0:
                        if _looks_like_ambient_speech_during_chat(tx_clean, turn_user_text):
                            return False

                    recent_replies.clear()
                    _LAST_PAUSE_ACTION_TS = 0.0
                    _LAST_PLAY_ACTION_TS = 0.0
                    _LAST_MEDIA_TOGGLE_TS = 0.0
                    _LAST_MEDIA_TOGGLE_INTENT = ""
                    is_idle_now = not bool(
                        turn_pending_apps
                        or tool_lock.locked()
                        or tool_tasks
                        or GOAL_ACTIVE.is_set()
                        or (not reply_finished_after_tx and not TURN_ABORT.is_set())
                    )
                    is_abort_stop = _is_abort_stop_phrase(tx_clean)
                    if is_abort_stop and _should_route_idle_stop_to_media(
                        tx_clean,
                        is_idle_now,
                        active_audio_fn=lambda: any(
                            a.get("active") for a in (audio_mixer.run_app_audio({"action": "list"}).get("apps") or [])
                        ),
                    ):
                        is_abort_stop = False
                    if is_abort_stop:
                        if any(w in tx_clean.lower() for w in ("stop everything", "stop all", "cancel everything", "cancel all")):
                            _MONITOR_MANAGER.clear_all()
                        turn_seq += 1
                        turn_tool_token = _begin_active_turn_token()
                        TURN_ABORT.set()
                        cancel_active_goal(f"{'Spoke' if is_speech else 'Typed'} '{tx_clean}'")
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
                        reply_chunks.clear()
                        reply_text_chunks.clear()
                        raw_reply_buf = ""
                        reply_emitted_text = ""
                        turn_flushed = False
                        turn_executed_steps.clear()
                        turn_clicked_labels.clear()
                        turn_date_selected = False
                        turn_date_gate_blocks = 0
                        turn_pending_date_cands.clear()
                        turn_active_inpage_filter = ""
                        turn_action_clauses.clear()
                        turn_ui_cache.clear()
                        dismiss_file_chooser()
                        paused_clarification_goal = ""
                        turn_active_app = ""
                        turn_active_hwnd = 0
                        turn_active_is_browser = False
                        turn_user_text = ""
                        last_resumable_goal = ""
                        last_resumable_app = ""
                        last_resumable_hwnd = 0
                        last_resumable_is_browser = False
                        last_resumable_opened.clear()
                        last_resumable_opened_order.clear()
                        last_resumable_ts = 0.0
                        last_resumable_date_iso = ""
                        last_resumable_date_hwnd = 0
                        _LAST_USER_UTTERANCE = ""
                        turn_nav_blocked_reason = None
                        reply_finished_after_tx = False
                        _report_status("Stopped.")
                    else:
                        mid_override = was_busy_turn and (not is_speech or _is_mid_turn_correction(tx_clean))
                        is_cont = (
                            is_speech
                            and not mid_override
                            and bool(turn_user_text)
                            and not reply_finished_after_tx
                            and not TURN_ABORT.is_set()
                            and ((now_tx - last_in_tx_ts) < 22.0 or bool(turn_pending_apps) or tool_lock.locked() or bool(tool_tasks))
                        )
                        if is_cont:
                            turn_user_text = f"{turn_user_text} {tx_clean}".strip()
                            turn_action_clauses = _extract_action_queue(turn_user_text)
                        else:
                            prev_goal_text = turn_user_text
                            pre_clar_goal = (
                                paused_clarification_goal
                                if (
                                    paused_clarification_goal
                                    and (now_tx - last_model_question_ts) < 120.0
                                    and clar_resolved_seq_at_pause == _AMBIGUOUS_RESOLVED_SEQ
                                )
                                else ""
                            )
                            prev_turn_origin = turn_origin
                            prev_in_tx_ts = last_in_tx_ts
                            turn_seq += 1
                            turn_tool_token = _begin_active_turn_token()
                            TURN_ABORT.clear()
                            turn_origin = "speech" if is_speech else "chat"
                            turn_tool_counts.clear()
                            turn_submitted_queries.clear()
                            turn_typed_signatures.clear()
                            turn_pending_apps.clear()
                            turn_pending_meta.clear()
                            turn_closed_windows.clear()
                            turn_closed_tabs.clear()
                            turn_media_state.clear()
                            turn_failed_sigs.clear()
                            turn_executed_steps.clear()
                            turn_clicked_labels.clear()
                            _prev_res_date_iso = last_resumable_date_iso
                            _prev_res_date_hwnd = last_resumable_date_hwnd
                            turn_date_selected = False
                            turn_date_gate_blocks = 0
                            turn_pending_date_cands.clear()
                            turn_active_inpage_filter = ""
                            turn_ui_cache.clear()
                            turn_nav_blocked_reason = None
                            _preserve_date_ok = False
                            if mid_override:
                                player.clear()
                                upd_kind = _classify_mid_task_update(tx_clean, prev_goal_text)
                                if upd_kind == "pivot":
                                    turn_opened_apps.clear()
                                    turn_opened_apps_order.clear()
                                    turn_active_app = ""
                                    turn_active_hwnd = 0
                                    turn_active_is_browser = False
                                    paused_clarification_goal = ""
                                    turn_user_text = tx_clean
                                    last_resumable_goal = turn_user_text
                                    last_resumable_app = ""
                                    last_resumable_hwnd = 0
                                    last_resumable_is_browser = False
                                    last_resumable_opened.clear()
                                    last_resumable_opened_order.clear()
                                    last_resumable_ts = now_tx
                                else:
                                    # Append adjacent spoken correction fragments within the same utterance; replace on distinct updates.
                                    if (
                                        is_speech
                                        and prev_turn_origin == "speech"
                                        and (now_tx - prev_in_tx_ts) < 4.5
                                        and " | LATEST USER CHANGE: " in prev_goal_text
                                    ):
                                        turn_user_text = f"{prev_goal_text} {tx_clean}"
                                    else:
                                        base_g = prev_goal_text.split(" | LATEST USER CHANGE:")[0].strip() if prev_goal_text else ""
                                        turn_user_text = f"{base_g} | LATEST USER CHANGE: {tx_clean}" if base_g else tx_clean
                                    paused_clarification_goal = ""
                                    last_resumable_goal = turn_user_text
                                    last_resumable_ts = now_tx
                                    _preserve_date_ok = True
                            elif not pre_clar_goal and _is_bare_resume_phrase(tx_clean) and last_resumable_goal and (now_tx - last_resumable_ts) < 240.0:
                                turn_user_text = last_resumable_goal
                                turn_opened_apps.clear()
                                turn_opened_apps.update(last_resumable_opened)
                                turn_opened_apps_order[:] = list(last_resumable_opened_order)
                                turn_active_app = last_resumable_app
                                turn_active_hwnd = last_resumable_hwnd
                                turn_active_is_browser = last_resumable_is_browser
                                last_resumable_ts = now_tx
                                paused_clarification_goal = ""
                                _preserve_date_ok = True
                            elif not pre_clar_goal and last_resumable_goal and _is_post_reply_refinement(tx_clean, last_resumable_goal, last_resumable_app, now_tx - last_resumable_ts):
                                turn_opened_apps.clear()
                                turn_opened_apps.update(last_resumable_opened)
                                turn_opened_apps_order[:] = list(last_resumable_opened_order)
                                turn_active_app = last_resumable_app
                                turn_active_hwnd = last_resumable_hwnd
                                turn_active_is_browser = last_resumable_is_browser
                                base_g = last_resumable_goal.split(" | LATEST USER CHANGE:")[0].strip()
                                turn_user_text = f"{base_g} | LATEST USER CHANGE: {tx_clean}" if base_g else tx_clean
                                last_resumable_goal = turn_user_text
                                last_resumable_ts = now_tx
                                paused_clarification_goal = ""
                                _preserve_date_ok = True
                            else:
                                is_clar_refine = bool(pre_clar_goal and _classify_mid_task_update(tx_clean, pre_clar_goal) == "refine")
                                if is_clar_refine:
                                    turn_user_text = f"{pre_clar_goal} | CLARIFICATION ANSWER: {tx_clean}"
                                    _preserve_date_ok = True
                                else:
                                    turn_opened_apps.clear()
                                    turn_opened_apps_order.clear()
                                    turn_active_app = ""
                                    turn_active_hwnd = 0
                                    turn_active_is_browser = False
                                    turn_user_text = tx_clean
                                paused_clarification_goal = ""
                                if not re.match(r"^(?:what|why|how|who|when|where|hi|hello|hey|thanks|thank\s+you)\b", turn_user_text.lower()):
                                    last_resumable_goal = turn_user_text
                                    if not is_clar_refine:
                                        last_resumable_app = ""
                                        last_resumable_hwnd = 0
                                        last_resumable_is_browser = False
                                        last_resumable_opened.clear()
                                        last_resumable_opened_order.clear()
                                    last_resumable_ts = now_tx
                            _cur_hw_chk = int(turn_active_hwnd or last_resumable_hwnd or _active_window_hwnd() or 0)
                            if _preserve_date_ok and _should_preserve_selected_date(turn_user_text, _prev_res_date_iso, _prev_res_date_hwnd, _cur_hw_chk):
                                turn_date_selected = True
                                last_resumable_date_iso = _prev_res_date_iso
                                last_resumable_date_hwnd = _prev_res_date_hwnd or _cur_hw_chk
                            else:
                                last_resumable_date_iso = ""
                                last_resumable_date_hwnd = 0
                            turn_action_clauses = _extract_action_queue(turn_user_text)
                        _LAST_USER_UTTERANCE = turn_user_text
                        reply_finished_after_tx = False
                        if not is_cont and not is_abort_stop and on_reply is not None:
                            on_reply("", True, persist=False, is_status=False)
                        if is_speech:
                            _dispatch_user_text(turn_user_text, is_speech=True)
                    last_in_tx_ts = now_tx
                    import re as _re_tx
                    low = tx_clean.lower()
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
                        cancel_active_goal(f"{'Spoke' if is_speech else 'Typed'} '{tx_clean}'")
                    return not is_abort_stop

                async def ws_send(payload: str) -> bool:
                    if session_offline_evt.is_set():
                        return False
                    try:
                        async with ws_send_lock:
                            if session_offline_evt.is_set():
                                return False
                            await gws.send(payload)
                        return True
                    except (websockets.exceptions.ConnectionClosed, asyncio.CancelledError, RuntimeError, OSError):
                        return False


                def _is_dup_reply(cand_norm: str, *, streaming: bool = False) -> bool:
                    nonlocal recent_replies
                    now_t = time.monotonic()
                    recent_replies = [(n, t) for n, t in recent_replies if (now_t - t) < 15.0]
                    return _is_duplicate_spoken_reply(
                        cand_norm, recent_replies, now_t=now_t, window_s=15.0, streaming=streaming
                    )

                def _emit_chunk_or_buffer(chunk: str):
                    nonlocal turn_flushed, raw_reply_buf, reply_emitted_text
                    cleaned = _clean_spoken_text(chunk)
                    if not cleaned:
                        return
                    merged = _merge_reply_chunk(raw_reply_buf, cleaned)
                    if merged == raw_reply_buf:
                        return
                    merged_clean = _clean_spoken_text(merged)
                    trailing_ws = " " if (merged_clean and merged_clean[-1].isspace()) else ""
                    now_t = time.monotonic()
                    kept_text, visible_text = _dedupe_reply_sentences(
                        merged_clean,
                        recent_replies=recent_replies,
                        now_t=now_t,
                        window_s=15.0,
                        is_final=False,
                        stream_started=turn_flushed,
                    )
                    kept_norm = " ".join(kept_text.split())
                    merged_norm = " ".join(merged_clean.split())
                    if kept_norm and kept_norm == merged_norm:
                        raw_reply_buf = merged_clean
                    else:
                        raw_reply_buf = (kept_text + trailing_ws) if kept_text else ""
                    reply_chunks.clear()
                    if kept_text:
                        reply_chunks.append(raw_reply_buf or kept_text)
                    vis_norm = " ".join(visible_text.split()).lower()
                    if not vis_norm:
                        return
                    if not turn_flushed:
                        if _is_dup_reply(vis_norm, streaming=True):
                            return
                        turn_flushed = True
                    if visible_text == reply_emitted_text:
                        return
                    if reply_emitted_text and visible_text.startswith(reply_emitted_text):
                        delta_print = visible_text[len(reply_emitted_text):]
                    else:
                        delta_print = visible_text
                    reply_emitted_text = visible_text
                    if delta_print:
                        print(f"[JARVIS] {delta_print}", flush=True)
                    if on_reply is not None:
                        on_reply(visible_text, False)

                def _finish_reply_turn():
                    nonlocal turn_flushed, recent_replies, reply_finished_after_tx, last_reply_done_t, paused_clarification_goal, clar_resolved_seq_at_pause, last_model_question_ts, raw_reply_buf, reply_emitted_text
                    if not reply_chunks and not raw_reply_buf:
                        turn_flushed = False
                        raw_reply_buf = ""
                        reply_emitted_text = ""
                        return
                    now_t = time.monotonic()
                    src_text = _clean_spoken_text(raw_reply_buf or "".join(reply_chunks))
                    _, final_visible = _dedupe_reply_sentences(
                        src_text,
                        recent_replies=recent_replies,
                        now_t=now_t,
                        window_s=15.0,
                        is_final=True,
                        stream_started=turn_flushed,
                    )
                    if turn_flushed and not final_visible:
                        final_visible = reply_emitted_text
                    cur_text = " ".join(final_visible.split())
                    cur_norm = cur_text.lower()
                    is_dup = not turn_flushed and _is_dup_reply(cur_norm, streaming=False)
                    if not is_dup and cur_text:
                        if not turn_flushed:
                            print(f"[JARVIS] {cur_text}", flush=True)
                        elif reply_emitted_text and cur_text != reply_emitted_text:
                            if cur_text.startswith(reply_emitted_text):
                                tail_p = cur_text[len(reply_emitted_text):].strip()
                                if tail_p:
                                    print(f"[JARVIS] {tail_p}", flush=True)
                            else:
                                print(f"[JARVIS] {cur_text}", flush=True)
                        if on_reply is not None:
                            on_reply(cur_text, True)
                        reply_finished_after_tx = True
                        last_reply_done_t = now_t
                        recent_replies.append((cur_norm, now_t))
                        done_sents, _ = _split_completed_sentences(cur_text)
                        for ds in done_sents:
                            ds_norm = " ".join(ds.split()).lower()
                            if ds_norm and ds_norm != cur_norm and (len(ds_norm) >= 12 or len(ds_norm.split()) >= 3):
                                recent_replies.append((ds_norm, now_t))
                        if len(recent_replies) > 16:
                            recent_replies = recent_replies[-16:]
                        clar_cues = (
                            "?", "which one", "which show", "which seat", "should i", "would you like me to",
                            "please confirm", "which option", "prefer", "cheppu", "kaavalo", "kavalo",
                            "edhanna", "cheymantava", "cheyamantava",
                        )
                        if any(c in cur_text or c in cur_norm for c in clar_cues) and turn_user_text and not TURN_ABORT.is_set():
                            paused_clarification_goal = turn_user_text
                            clar_resolved_seq_at_pause = _AMBIGUOUS_RESOLVED_SEQ
                            last_model_question_ts = now_t
                        else:
                            paused_clarification_goal = ""
                    reply_chunks.clear()
                    raw_reply_buf = ""
                    reply_emitted_text = ""
                    turn_flushed = False

                async def handle_tool_call(tc: dict, expected_seq: int | None = None, expected_tok: int | None = None):
                    nonlocal turn_nav_blocked_reason, turn_active_app, turn_active_hwnd, turn_active_is_browser, turn_date_selected, turn_date_gate_blocks, turn_pending_date_cands, turn_active_inpage_filter
                    nonlocal last_resumable_goal, last_resumable_app, last_resumable_hwnd, last_resumable_is_browser, last_resumable_opened, last_resumable_opened_order, last_resumable_ts, last_resumable_date_iso, last_resumable_date_hwnd
                    nonlocal turn_flushed, raw_reply_buf, reply_emitted_text
                    def _turn_aborted() -> bool:
                        if TURN_ABORT.is_set() or APP_EXIT.is_set():
                            return True
                        return expected_seq is not None and expected_seq != turn_seq
                    def _abort_payload() -> dict:
                        if TURN_ABORT.is_set() or APP_EXIT.is_set():
                            return {
                                "ok": False,
                                "cancelled": True,
                                "aborted_by_user": True,
                                "error": "Stopped by user. Do NOT execute remaining queued actions or retry.",
                            }
                        return {
                            "ok": False,
                            "cancelled": True,
                            "superseded_by_user_update": True,
                            "error": "User updated or changed the request mid-task. Abandon this superseded action and adapt immediately to the user's latest instruction.",
                        }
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
                            last_fc_args: dict = {}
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
                                        "response": {"result": _abort_payload()},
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
                                    turn_ui_cache=turn_ui_cache,
                                )
                                if blocked is not None:
                                    responses.append({"id": fc_id, "name": name, "response": {"result": blocked}})
                                    continue
                                if turn_user_text:
                                    redir_err, redir_img = await asyncio.to_thread(
                                        _check_global_search_redirect,
                                        name,
                                        args,
                                        turn_user_text,
                                        list(turn_clicked_labels),
                                        turn_date_selected,
                                    )
                                    if redir_err is not None:
                                        if redir_img:
                                            pending_images.append(redir_img)
                                        if redir_err.get("selection_ready"):
                                            batch_input_blocked_reason = None
                                            turn_nav_blocked_reason = None
                                        batch_queue_halt_reason = redir_err.get("error") or "Use the in-page filter instead of the global site search."
                                        print(f"[GUARD] Redirected global search '{redir_err.get('blocked_target', '')}' -> {redir_err.get('redirected_to_inpage_filter', 'blocked')}", flush=True)
                                        responses.append({"id": fc_id, "name": name, "response": {"result": redir_err}})
                                        continue
                                if not turn_date_selected and turn_user_text:
                                    gate_err, gate_img, gate_cands, gate_auto_ok = await asyncio.to_thread(
                                        _check_pre_slot_date_gate,
                                        name,
                                        args,
                                        turn_user_text,
                                        list(turn_clicked_labels),
                                        turn_date_selected,
                                        turn_date_gate_blocks,
                                    )
                                    if gate_err is not None:
                                        if gate_cands:
                                            turn_pending_date_cands = list(gate_cands)
                                        if gate_img:
                                            pending_images.append(gate_img)
                                        if gate_auto_ok:
                                            turn_date_selected = True
                                            if gate_err.get("requested_date"):
                                                last_resumable_date_iso = str(gate_err["requested_date"])
                                                last_resumable_date_hwnd = int(turn_active_hwnd or await asyncio.to_thread(_active_window_hwnd) or 0)
                                            print(f"[FALLBACK] Auto-clicked requested date '{gate_err.get('auto_selected_date', '')}' before slot '{gate_err.get('blocked_slot', '')}'", flush=True)
                                        else:
                                            turn_date_gate_blocks += 1
                                            print(f"[GATE] Blocked premature slot click on {name}: {gate_err.get('blocked_slot', '')}", flush=True)
                                        batch_queue_halt_reason = gate_err.get("error") or "Select the requested date before picking a time slot."
                                        responses.append({"id": fc_id, "name": name, "response": {"result": gate_err}})
                                        continue
                                if turn_user_text:
                                    vg_err, args = await asyncio.to_thread(
                                        _apply_pre_slot_venue_and_filter_guards,
                                        name,
                                        args,
                                        turn_user_text,
                                        list(turn_clicked_labels),
                                        turn_active_inpage_filter,
                                    )
                                    if vg_err is not None:
                                        batch_queue_halt_reason = vg_err.get("error") or "Venue/filter guard triggered."
                                        print(f"[VENUE_GUARD] Blocked {name}: {vg_err.get('blocked_slot', args.get('name', ''))}", flush=True)
                                        responses.append({"id": fc_id, "name": name, "response": {"result": vg_err}})
                                        continue
                                if (
                                    turn_active_app
                                    and turn_active_app not in turn_pending_apps
                                    and turn_active_app in turn_opened_apps
                                    and name in ("click_ui_element", "click_tag", "click_screen", "type_text", "scroll_screen", "list_ui_elements")
                                    and not (name == "click_ui_element" and str(args.get("scope") or "").strip().lower() == "taskbar")
                                ):
                                    vanished_err = await asyncio.to_thread(
                                        _is_active_target_closed_or_left,
                                        turn_active_app,
                                        turn_active_hwnd,
                                        turn_active_is_browser,
                                    )
                                    if vanished_err:
                                        try:
                                            v_img = await asyncio.to_thread(capture_screen_jpeg_b64, grid=True)
                                            if v_img:
                                                pending_images.append(v_img)
                                        except Exception:
                                            pass
                                        batch_queue_halt_reason = vanished_err
                                        turn_active_app = ""
                                        turn_active_hwnd = 0
                                        turn_active_is_browser = False
                                        last_resumable_goal = ""
                                        last_resumable_app = ""
                                        last_resumable_hwnd = 0
                                        last_resumable_is_browser = False
                                        last_resumable_opened.clear()
                                        last_resumable_opened_order.clear()
                                        responses.append({
                                            "id": fc_id,
                                            "name": name,
                                            "response": {"result": {
                                                "ok": False,
                                                "user_closed_or_left_target": True,
                                                "error": vanished_err,
                                            }},
                                        })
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
                                            try:
                                                _phw = await asyncio.to_thread(_active_window_hwnd)
                                                _ptl = await asyncio.to_thread(_active_window_title)
                                                if _phw and (
                                                    _active_window_matches_app(_ptl, "", pend_app, pend_app)
                                                    or bool(_window_browser_key(_ptl))
                                                ):
                                                    turn_active_hwnd = _phw
                                                    turn_active_is_browser = bool(
                                                        str(pend_meta.get("expected_url") or "").startswith(("http://", "https://"))
                                                        or _window_browser_key(_ptl)
                                                    )
                                            except Exception:
                                                pass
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
                                tool_timeout = (
                                    26.0 if name == "open_app"
                                    else (60.0 if name == "execute_goal" else (75.0 if name == "create_document" else (28.0 if name in ("xray_screen", "compare_disk_files") else (18.0 if name in ("read_disk_file", "smart_snip", "smart_write", "memory_vault") else 9.0))))
                                )
                                t_tool0 = time.monotonic()
                                img_b64 = None
                                call_cancel_ev = threading.Event()
                                try:
                                    res, img_b64 = await asyncio.wait_for(
                                        asyncio.to_thread(_run_tool_with_turn_token, expected_tok, run_tool, name, args, cancel_event=call_cancel_ev),
                                        timeout=tool_timeout,
                                    )
                                    if img_b64:
                                        pending_images.append(img_b64)
                                except asyncio.TimeoutError:
                                    call_cancel_ev.set()
                                    print(f"[TOOL_TIMEOUT] {name} after {time.monotonic() - t_tool0:.2f}s", flush=True)
                                    if name == "create_document":
                                        _report_status("", clear=True)
                                        res = {
                                            "ok": False,
                                            "timeout": True,
                                            "error": (
                                                f"Document generation timed out after {int(tool_timeout)}s. "
                                                "Tell the user generation took too long and ask if they want to retry — do NOT retry automatically."
                                            ),
                                        }
                                    elif name == "xray_screen":
                                        res = {
                                            "ok": False,
                                            "timeout": True,
                                            "error": (
                                                f"Screen X-Ray timed out after {int(tool_timeout)}s waiting for live web search. "
                                                "Tell the user briefly without switching tabs unless they ask to open a search page."
                                            ),
                                        }
                                    else:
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
                                        res = _abort_payload()
                                    responses.append({"id": fc_id, "name": name, "response": {"result": res}})
                                    continue
                                if isinstance(res, dict):
                                    if name == "list_ui_elements" and res.get("ok"):
                                        _ls = "taskbar" if str(args.get("scope") or "active").lower() == "taskbar" else "active"
                                        _lq = " ".join(str(args.get("query") or "").strip().lower().split())
                                        turn_ui_cache["last_list_sig"] = (_ls, _lq)
                                        turn_ui_cache["last_list_win"] = str(res.get("active_window") or "")
                                        if not _lq and _ls == "active":
                                            turn_ui_cache["empty_list_count"] = int(turn_ui_cache.get("empty_list_count", 0)) + 1
                                    elif name == "see_screen":
                                        turn_ui_cache["last_list_sig"] = None
                                        turn_ui_cache["empty_list_count"] = 0
                                        if img_b64 and res.get("ok"):
                                            turn_ui_cache["fresh_ready_ts"] = time.monotonic()
                                            turn_ui_cache["fresh_ready_win"] = str(res.get("active_window") or "")
                                            turn_ui_cache["had_tags_and_elems"] = bool(res.get("tags") and res.get("visible_elements") is not None)
                                    elif name in ("open_app", "click_ui_element", "click_tag", "click_screen", "type_text", "press_hotkey", "scroll_screen", "focus_window", "manage_tabs"):
                                        turn_ui_cache["last_list_sig"] = None
                                        turn_ui_cache["empty_list_count"] = 0
                                        if res.get("ok") and img_b64 and not res.get("still_opening"):
                                            turn_ui_cache["fresh_ready_ts"] = time.monotonic()
                                            turn_ui_cache["fresh_ready_win"] = str(res.get("active_window") or "")
                                            turn_ui_cache["had_tags_and_elems"] = bool(res.get("tags") and res.get("visible_elements") is not None)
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
                                            turn_media_state.discard("checkout_started")
                                        if res.get("seat_map_canvas_ready") or res.get("waited_for_canvas"):
                                            turn_ui_cache["seat_nav_ts"] = time.monotonic()
                                            turn_media_state.discard("checkout_started")
                                        if _is_transactional_button_target(c_tgt_low) and not res.get("already_submitted") and res.get("screen_changed") is not False:
                                            c_sc_tx = turn_active_app or _canonical_app_key(_active_window_title()) or "desktop"
                                            c_bk_tx = _window_browser_key(_active_window_title())
                                            tx_k = f"__clicked_tx__:{c_tgt_low}:{args.get('index', '')}"
                                            turn_typed_signatures.add((c_sc_tx, tx_k))
                                            if c_bk_tx and c_bk_tx != c_sc_tx:
                                                turn_typed_signatures.add((c_bk_tx, tx_k))
                                            clicked_actual = " ".join(str(res.get("clicked") or "").strip().lower().split())
                                            if clicked_actual and clicked_actual != c_tgt_low:
                                                act_k = f"__clicked_tx__:{clicked_actual}:{args.get('index', '')}"
                                                turn_typed_signatures.add((c_sc_tx, act_k))
                                                if c_bk_tx and c_bk_tx != c_sc_tx:
                                                    turn_typed_signatures.add((c_bk_tx, act_k))
                                            lead_w = re.split(r"[\s₹$€£\d:]+", c_tgt_low)[0] if c_tgt_low else ""
                                            if lead_w and (lead_w == c_tgt_low or (clicked_actual and lead_w != clicked_actual)):
                                                verb_k = f"__clicked_tx_verb__:{lead_w}"
                                                turn_typed_signatures.add((c_sc_tx, verb_k))
                                                if c_bk_tx and c_bk_tx != c_sc_tx:
                                                    turn_typed_signatures.add((c_bk_tx, verb_k))
                                            if not res.get("seat_map_canvas_ready") and not res.get("waited_for_canvas"):
                                                turn_media_state.add("checkout_started")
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
                                        try:
                                            turn_active_hwnd = int(await asyncio.to_thread(_active_window_hwnd) or 0)
                                            turn_active_is_browser = bool(_window_browser_key(await asyncio.to_thread(_active_window_title)))
                                        except Exception:
                                            turn_active_hwnd = 0
                                if name == "open_app" and isinstance(res, dict) and res.get("ok"):
                                    raw_app = str(args.get("name") or "").strip()
                                    res_opened = str(res.get("opened") or "")
                                    opened_is_url = res_opened.startswith(("http://", "https://"))
                                    app_key = (res_opened if opened_is_url else "") or " ".join(raw_app.lower().split())
                                    canon_app = _canonical_app_key(raw_app)
                                    if app_key:
                                        turn_opened_apps.add(app_key)
                                    if canon_app:
                                        turn_opened_apps.add(canon_app)
                                        if not turn_opened_apps_order or turn_opened_apps_order[-1] != canon_app:
                                            turn_opened_apps_order.append(canon_app)
                                        turn_active_app = canon_app
                                        turn_active_is_browser = bool(
                                            opened_is_url
                                            or res.get("source") in ("browser_tab", "browser_url")
                                            or _window_browser_key(str(res.get("focused") or ""))
                                        )
                                        turn_active_hwnd = 0
                                        if not res.get("still_opening"):
                                            try:
                                                _ohw = int(await asyncio.to_thread(_active_window_hwnd) or 0)
                                                _otl = await asyncio.to_thread(_active_window_title)
                                                if _ohw and (
                                                    _ohw != pre_open_hwnd
                                                    or _active_window_matches_app(_otl, "", canon_app, raw_app)
                                                    or (turn_active_is_browser and bool(_window_browser_key(_otl)))
                                                ):
                                                    turn_active_hwnd = _ohw
                                                    turn_active_is_browser = turn_active_is_browser or bool(_window_browser_key(_otl))
                                            except Exception:
                                                pass
                                        if res.get("still_opening"):
                                            turn_pending_apps.add(canon_app)
                                            turn_pending_meta[canon_app] = {
                                                "expected_app": raw_app or canon_app,
                                                "expected_url": res_opened if opened_is_url else "",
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
                                    try:
                                        turn_active_hwnd = int(await asyncio.to_thread(_active_window_hwnd) or 0)
                                        turn_active_is_browser = bool(_window_browser_key(str(res.get("focused") or "")))
                                    except Exception:
                                        pass
                                elif (
                                    name in ("click_ui_element", "click_tag", "type_text", "click_screen")
                                    and isinstance(res, dict)
                                    and res.get("ok")
                                    and turn_active_app
                                    and not turn_active_hwnd
                                ):
                                    try:
                                        _ihw = int(await asyncio.to_thread(_active_window_hwnd) or 0)
                                        _itl = await asyncio.to_thread(_active_window_title)
                                        if _ihw and (
                                            _active_window_matches_app(_itl, "", turn_active_app, turn_active_app)
                                            or (turn_active_is_browser and bool(_window_browser_key(_itl)))
                                        ):
                                            turn_active_hwnd = _ihw
                                    except Exception:
                                        pass
                                if last_resumable_goal and turn_active_app:
                                    last_resumable_app = turn_active_app
                                    last_resumable_hwnd = turn_active_hwnd
                                    last_resumable_is_browser = turn_active_is_browser
                                    last_resumable_opened = set(turn_opened_apps)
                                    last_resumable_opened_order = list(turn_opened_apps_order)
                                    last_resumable_ts = time.monotonic()
                                if isinstance(res, dict) and res.get("ok"):
                                    step_scope = turn_active_app or _canonical_app_key(_active_window_title()) or "desktop"
                                    bkey_s = _window_browser_key(_active_window_title())
                                    turn_executed_steps.append(f"{step_scope}:{name}")
                                    if name == "click_ui_element" and args.get("near") and res.get("near_matched"):
                                        turn_clicked_labels.append(str(res["near_matched"]).strip())
                                    if name in ("click_ui_element", "click_tag", "click_screen"):
                                        _cl_vals = [
                                            str(v).strip()
                                            for v in (res.get("clicked"), res.get("label"))
                                            if str(v or "").strip()
                                        ]
                                        if name == "click_ui_element" and args.get("name"):
                                            _arg_nm = str(args["name"]).strip()
                                            if _arg_nm and _arg_nm not in _cl_vals:
                                                if not _cl_vals or any(_cl.lower() in _arg_nm.lower() for _cl in _cl_vals):
                                                    _cl_vals.append(_arg_nm)
                                        for _cl_v in _cl_vals:
                                            turn_clicked_labels.append(_cl_v)
                                        _req_dt_ok = _resolve_requested_date(turn_user_text)
                                        if _req_dt_ok is not None and not turn_date_selected:
                                            if _clicked_labels_match_date(_cl_vals, _req_dt_ok):
                                                turn_date_selected = True
                                            elif turn_pending_date_cands:
                                                _xy_n = _click_xy_norm(name, args, res)
                                                if _xy_n is not None and any(
                                                    abs(_xy_n[0] - float(c["x"])) <= 45 and abs(_xy_n[1] - float(c["y"])) <= 45
                                                    for c in turn_pending_date_cands
                                                ):
                                                    turn_date_selected = True
                                            if turn_date_selected:
                                                last_resumable_date_iso = _req_dt_ok.strftime("%Y-%m-%d")
                                                last_resumable_date_hwnd = int(turn_active_hwnd or await asyncio.to_thread(_active_window_hwnd) or 0)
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
                                    elif res.get("ok") is False and not res.get("must_open_app_first"):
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
                                    _box_nm_f = str(res.get("search_box_name") or "").lower()
                                    if q_norm and res.get("search_submitted") and not _is_spotify_window() and "whatsapp" not in (_active_window_title() or "").lower():
                                        turn_active_inpage_filter = str(args.get("text") or "").strip()
                                    elif _box_nm_f and "clear" in _box_nm_f:
                                        turn_active_inpage_filter = ""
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
                                last_fc_args = args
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
                            if responses and turn_user_text and not _turn_aborted():
                                last_r = responses[-1].get("response", {}).get("result")
                                last_nm = responses[-1].get("name")
                                if (
                                    isinstance(last_r, dict)
                                    and last_r.get("ok")
                                    and last_nm in ("click_ui_element", "click_tag", "type_text", "scroll_screen", "list_ui_elements", "press_hotkey", "see_screen")
                                    and "next_step" not in last_r
                                    and "pasted_message_sent" not in last_r
                                ):
                                    if (
                                        last_nm == "click_ui_element"
                                        and last_r.get("selection_ready")
                                        and not turn_submitted_queries
                                        and not re.match(
                                            r"^(?:only\s+|just\s+|please\s+)?(?:click|focus|clear|select|open)\s+(?:the\s+)?(?:search(?:\s+bar|\s+box|\s+input)?|what\s+do\s+you\s+want\s+to\s+play\??)$",
                                            turn_user_text.strip().lower(),
                                        )
                                    ):
                                        req_song_s = _extract_requested_song_query(turn_user_text)
                                        if req_song_s:
                                            last_r["next_step"] = (
                                                f"Search box is now focused and cleared (neither searched nor playing '{req_song_s}' yet). "
                                                f"Stay SILENT — do NOT speak to the user or end your turn; immediately call type_text({{'text': {req_song_s!r}, 'press_enter': True}}) right now."
                                            )
                                        elif re.search(r"\b(?:play|search|find|open|go\s+to|message|send|type|write)\b", turn_user_text.lower()):
                                            last_r["next_step"] = (
                                                "Search box is now focused and cleared (nothing searched or selected yet). "
                                                "Stay SILENT — do NOT speak to the user or end your turn; immediately call type_text with the requested query right now."
                                            )
                                    elif (
                                        " | LATEST USER CHANGE: " in turn_user_text
                                        or " | CLARIFICATION ANSWER: " in turn_user_text
                                        or re.search(r"\b(?:buy|book|select|reserve|schedule|order|purchase|checkout|pay|payment|proceed|continue|complete|finish|subscribe|apply|submit|register|qr)\b", turn_user_text.lower())
                                    ):
                                        from datetime import datetime as _dt_gs

                                        _gs_now = _dt_gs.now()
                                        _gs_req_dt = _resolve_requested_date(turn_user_text, now_dt=_gs_now)
                                        _proactive_cands: list[dict] = []
                                        if (
                                            _gs_req_dt is not None
                                            and _gs_req_dt.date() != _gs_now.date()
                                            and not turn_date_selected
                                            and not _clicked_labels_match_date(turn_clicked_labels, _gs_req_dt)
                                            and not _window_title_shows_date(_active_window_title(), _gs_req_dt)
                                        ):
                                            _proactive_cands = _extract_date_candidates_from_result(last_r, _gs_req_dt)
                                            if not _proactive_cands:
                                                _probe_now, _probe_nav = _should_probe_date_candidates(last_nm, last_fc_args, last_r)
                                                if _probe_now:
                                                    _proactive_cands = await asyncio.to_thread(_locate_date_candidates_for_target, _gs_req_dt)
                                            if _proactive_cands:
                                                turn_pending_date_cands = list(_proactive_cands)
                                                last_r["date_candidates"] = _proactive_cands
                                        auto_note = _auto_choice_goal_note(
                                            turn_user_text,
                                            now_dt=_gs_now,
                                            clicked_labels=turn_clicked_labels,
                                            date_confirmed=turn_date_selected,
                                            date_candidates=_proactive_cands or None,
                                        )
                                        has_open_choice = bool(_AUTO_CHOICE_RE.search(turn_user_text))
                                        stop_note = "(only stop at final payment authorization/QR/OTP)." if has_open_choice else "(only stop at final payment authorization/QR/OTP or explicit user ambiguity)."
                                        last_r["goal_state"] = {
                                            "active_goal": turn_user_text[:240],
                                            "reminder": (
                                                "Continue immediately from the updated screenshot to finish remaining steps of active_goal. "
                                                "Stay SILENT while running intermediate actions, and ONLY click an intermediate confirmation/skip/continue popup "
                                                "if that exact button is visibly present in this screenshot/tags/visible_elements (NEVER guess 'Accept'/'Pay' if not shown, "
                                                "and NEVER claim Checkout/Payment is open until payment options visibly appear) "
                                                + stop_note
                                                + auto_note
                                            ),
                                        }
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
                                any_tool_err = any(
                                    isinstance(r_it.get("response", {}).get("result"), dict)
                                    and r_it["response"]["result"].get("ok") is False
                                    for r_it in responses
                                )
                                if any_tool_err:
                                    # Stop optimistic narration that was streaming in parallel with an action that just failed.
                                    last_errored = responses[-1].get("response", {}).get("result")
                                    if isinstance(last_errored, dict) and not last_errored.get("auto_selected_date"):
                                        if turn_flushed or reply_chunks or raw_reply_buf:
                                            player.clear()
                                            reply_chunks.clear()
                                            raw_reply_buf = ""
                                            reply_emitted_text = ""
                                            turn_flushed = False
                                            if on_reply is not None:
                                                on_reply("", True, persist=False, is_status=False)
                                        last_errored.setdefault(
                                            "speech_guard",
                                            "Action failed (ok=False) — do NOT claim the step, seat selection, or payment screen succeeded; inspect the updated screenshot/error first.",
                                        )
                                elif reply_chunks or raw_reply_buf:
                                    _finish_reply_turn()
                                await ws_send(json.dumps({"toolResponse": {"functionResponses": responses}}))
                            if APP_EXIT.is_set():
                                await asyncio.sleep(0.12)
                                if hasattr(gws, "close"):
                                    await gws.close()
                                return
                    except asyncio.CancelledError:
                        return

                async def send_mic():
                    while not session_offline_evt.is_set():
                        chunk = await mic_queue.get()
                        if session_offline_evt.is_set():
                            return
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
                                t = asyncio.create_task(handle_tool_call(tc, expected_seq=turn_seq, expected_tok=turn_tool_token))
                                tool_tasks.add(t)
                                t.add_done_callback(tool_tasks.discard)
                                continue

                            sc = msg.get("serverContent") or {}
                            if sc.get("interrupted"):
                                player.clear()
                                reply_text_chunks.clear()
                                _finish_reply_turn()

                            in_tx = (sc.get("inputTranscription") or {}).get("text")
                            if in_tx:
                                print(f"[YOU]   {in_tx}", flush=True)
                                if in_tx.strip():
                                    _begin_user_turn(in_tx.strip(), is_speech=True)

                            for part in (sc.get("modelTurn") or {}).get("parts") or []:
                                data = (part.get("inlineData") or {}).get("data")
                                if data:
                                    player.push(base64.b64decode(data))
                                elif not part.get("thought") and isinstance(part.get("text"), str) and part["text"]:
                                    reply_text_chunks.append(part["text"])

                            out_tx_obj = sc.get("outputTranscription") or {}
                            out_tx = out_tx_obj.get("text")
                            if out_tx:
                                _emit_chunk_or_buffer(out_tx)
                            if out_tx_obj.get("finished") and reply_chunks:
                                cur_end_tx = _clean_spoken_text("".join(reply_chunks)).rstrip()
                                if cur_end_tx and re.search(r"[.!?।…][\"'\)\]]*$", cur_end_tx):
                                    _finish_reply_turn()

                            if sc.get("turnComplete"):
                                if hasattr(player, "flush"):
                                    player.flush()
                                if not reply_chunks and reply_text_chunks:
                                    _emit_chunk_or_buffer("".join(reply_text_chunks))
                                reply_text_chunks.clear()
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
                        try:
                            screen_recall.maybe_record_frame(raw_img, thumb_arr)
                        except Exception:
                            pass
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

                    while not session_offline_evt.is_set():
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
                    pending_reminders: _dq_mon[dict] = _dq_mon(maxlen=20)
                    last_rem_check = 0.0
                    while not APP_EXIT.is_set():
                        await asyncio.sleep(0.35)
                        if APP_EXIT.is_set():
                            break
                        now_rem = time.monotonic()
                        if (now_rem - last_rem_check) >= 0.9:
                            last_rem_check = now_rem
                            try:
                                due_rems = await asyncio.to_thread(reminders.pop_due_reminders)
                            except Exception as e_rem:
                                print(f"[REMINDER_ERR] {e_rem}", flush=True)
                                due_rems = []
                            for rem_evt in due_rems:
                                rem_lbl = f"Reminder: {rem_evt.get('task', '')}"
                                if rem_evt.get("missed_by"):
                                    rem_lbl += f" (overdue by {rem_evt['missed_by']})"
                                print(f"[REMINDER] {rem_lbl}", flush=True)
                                _report_status(rem_lbl)
                                pending_reminders.append(rem_evt)
                        if pending_reminders and not tool_lock.locked() and not reply_chunks and not tool_tasks:
                            due_r = pending_reminders.popleft()
                            r_task = str(due_r.get("task") or "").strip()
                            r_ctx = str(due_r.get("context_title") or "").strip()
                            r_url = str(due_r.get("context_url") or "").strip()
                            r_miss = f" (overdue by {due_r['missed_by']})" if due_r.get("missed_by") else ""
                            r_extra = f" Context: {r_ctx}." if r_ctx else ""
                            if r_url:
                                r_extra += f" URL: {r_url}."
                            rem_prompt = (
                                f"[REMINDER DUE]{r_miss} Notify the user briefly in 1 short spoken sentence "
                                f"about their reminder: '{r_task}'.{r_extra}"
                            )
                            await ws_send(json.dumps({
                                "clientContent": {
                                    "turns": [{"role": "user", "parts": [{"text": rem_prompt}]}],
                                    "turnComplete": True,
                                }
                            }))
                        if pending_ai_events and not tool_lock.locked() and not reply_chunks and not tool_tasks:
                            p_evt = pending_ai_events.popleft()
                            p_rule = p_evt["rule"]
                            p_mid = p_rule["id"]
                            p_desc = p_evt.get("incoming") or p_evt.get("matched_text") or p_evt.get("active_window") or p_rule.get("condition") or p_rule.get("watch_type")
                            rule_goal = str(p_rule.get("then_instruction") or p_rule.get("reply_text") or "").strip()
                            if rule_goal:
                                if _is_conditional_monitor_request(rule_goal) is not None:
                                    rule_goal_clean = re.sub(
                                        r"^(?:when|whenever|if|once|as\s+soon\s+as)\s+[^,]+,\s*",
                                        "",
                                        rule_goal,
                                        flags=re.IGNORECASE,
                                    ).strip() or rule_goal
                                else:
                                    rule_goal_clean = rule_goal
                                _begin_user_turn(rule_goal_clean, is_speech=False)
                                rule_goal = rule_goal_clean
                            auto_choice_note = _auto_choice_goal_note(rule_goal)
                            prompt_m = (
                                f"[MONITOR TRIGGERED #{p_mid}] Condition matched ({p_rule['watch_type']}): {p_desc}. "
                                f"Execute the user's rule now: {rule_goal or 'Notify the user cleanly.'}{auto_choice_note}"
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
                    nonlocal disconnect_reason, net_state, was_degraded, last_net_ok_t
                    missed_pings = 0
                    last_tcp_t = time.monotonic()
                    last_ping_t = time.monotonic()

                    while not APP_EXIT.is_set() and not session_offline_evt.is_set():
                        await asyncio.sleep(0.45)
                        if APP_EXIT.is_set() or session_offline_evt.is_set():
                            return
                        now_w = time.monotonic()
                        os_ok = await _run_daemon_async(_os_internet_connected, timeout=0.35, default=True)
                        if not os_ok:
                            ok_chk, _ = await _run_daemon_async(
                                _check_network_reachable, "generativelanguage.googleapis.com", 443, 0.7,
                                timeout=0.9, default=(False, 900.0),
                            )
                            if not ok_chk:
                                await _trigger_offline_now("network lost")
                                return
                        if (now_w - last_tcp_t) >= 1.2:
                            last_tcp_t = now_w
                            ok_tcp, tcp_ms = await _run_daemon_async(
                                _check_network_reachable, "generativelanguage.googleapis.com", 443, 0.85,
                                timeout=1.0, default=(False, 1000.0),
                            )
                            if not ok_tcp:
                                await _trigger_offline_now("network lost")
                                return
                            last_net_ok_t = time.monotonic()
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
                            last_net_ok_t = time.monotonic()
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
                            ok_net, _ = await _run_daemon_async(
                                _check_network_reachable, "generativelanguage.googleapis.com", 443, 0.85,
                                timeout=1.0, default=(False, 1000.0),
                            )
                            if not ok_net:
                                await _trigger_offline_now("network lost")
                                return
                            if missed_pings >= 2:
                                disconnect_reason = "connection timed out"
                                if net_state != "slow":
                                    net_state = "slow"
                                    was_degraded = True
                                    _report_status("Slow network — reconnecting...", persist=True)
                                try:
                                    await asyncio.wait_for(gws.close(), timeout=0.3)
                                except Exception:
                                    pass
                                return
                        except (websockets.exceptions.ConnectionClosed, OSError, RuntimeError):
                            return

                async def send_text_inputs():
                    nonlocal last_net_ok_t
                    if text_input_queue is None:
                        return
                    wake_evt = asyncio.Event()
                    reg_fn = getattr(text_input_queue, "register_async_wake", None)
                    if callable(reg_fn):
                        reg_fn(loop, wake_evt)
                    try:
                        while not APP_EXIT.is_set() and not session_offline_evt.is_set():
                            wake_evt.clear()
                            while not APP_EXIT.is_set() and not session_offline_evt.is_set():
                                try:
                                    raw_msg = text_input_queue.get_nowait()
                                except Exception:
                                    break
                                txt_clean = "\n".join(ln.rstrip() for ln in str(raw_msg or "").strip().splitlines()).strip()
                                if not txt_clean:
                                    continue
                                if session_offline_evt.is_set() or net_state == "offline":
                                    pending_offline_chats.append(txt_clean)
                                    return
                                os_ok_tx = await _run_daemon_async(_os_internet_connected, timeout=0.25, default=True)
                                if not os_ok_tx or net_state == "slow" or (time.monotonic() - last_net_ok_t) >= 1.2:
                                    ok_tx_net, _ = await _run_daemon_async(
                                        _check_network_reachable, "generativelanguage.googleapis.com", 443, 0.85,
                                        timeout=1.0, default=(False, 1000.0),
                                    )
                                    if not ok_tx_net:
                                        pending_offline_chats.append(txt_clean)
                                        await _trigger_offline_now("network lost")
                                        return
                                    last_net_ok_t = time.monotonic()
                                print(f"[CHAT]  {txt_clean}", flush=True)
                                reply_text_chunks.clear()
                                if reply_chunks:
                                    _finish_reply_turn()
                                pre_clar_goal = paused_clarification_goal if clar_resolved_seq_at_pause == _AMBIGUOUS_RESOLVED_SEQ else ""
                                pre_busy_goal = turn_user_text if (tool_lock.locked() or tool_tasks or turn_pending_apps or not reply_finished_after_tx) else ""
                                pre_resume_goal_snap = last_resumable_goal
                                pre_resume_mode = ""
                                if not _is_abort_stop_phrase(txt_clean) and not pre_clar_goal and not pre_busy_goal and pre_resume_goal_snap:
                                    if _is_bare_resume_phrase(txt_clean) and (time.monotonic() - last_resumable_ts) < 240.0:
                                        pre_resume_mode = "bare_resume"
                                    elif _is_post_reply_refinement(txt_clean, pre_resume_goal_snap, last_resumable_app, time.monotonic() - last_resumable_ts):
                                        pre_resume_mode = "post_refine"
                                if not _begin_user_turn(txt_clean, is_speech=False):
                                    continue
                                wire_text = txt_clean
                                if _is_abort_stop_phrase(txt_clean):
                                    wire_text = (
                                        f"{txt_clean}\n"
                                        "[MEDIA PAUSE/STOP: User is idle while media is playing/open — call click_ui_element({'name': 'Pause'}) now to pause media cleanly.]"
                                    )
                                else:
                                    if pre_clar_goal and _classify_mid_task_update(txt_clean, pre_clar_goal) == "refine":
                                        wire_text = (
                                            f"{txt_clean}\n"
                                            f"[SYSTEM CONTEXT: User answered your clarifying question for goal: '{pre_clar_goal[:240]}'. "
                                            "Apply this answer and finish ALL remaining steps of that goal.]"
                                        )
                                    elif pre_busy_goal:
                                        kind_m = _classify_mid_task_update(txt_clean, pre_busy_goal)
                                        if kind_m == "pivot":
                                            wire_text = (
                                                f"{txt_clean}\n"
                                                "[MID-TASK USER PIVOT: Abandon the previous unrequested steps cleanly and execute only this new request.]"
                                            )
                                        else:
                                            wire_text = (
                                                f"{txt_clean}\n"
                                                "[MID-TASK USER UPDATE: Adapt immediately from the current screen using this updated requirement and complete remaining steps.]"
                                            )
                                    elif pre_resume_mode == "bare_resume":
                                        wire_text = (
                                            f"{txt_clean}\n"
                                            f"[SYSTEM CONTEXT: User asked to continue the incomplete goal: '{pre_resume_goal_snap[:240]}'. "
                                            "Inspect the current screen and complete ALL remaining steps (do NOT stop partway until the requested checkout/confirmation or final step).]"
                                        )
                                    elif pre_resume_mode == "post_refine":
                                        wire_text = (
                                            f"{txt_clean}\n"
                                            f"[SYSTEM CONTEXT: Adapt the ongoing goal '{pre_resume_goal_snap[:240]}' with this updated requirement from the current screen and complete ALL remaining steps.]"
                                        )
                                    else:
                                        pure_open_tx = _is_pure_open_app_command(txt_clean)
                                        if pure_open_tx is not None:
                                            wire_text = (
                                                f"{txt_clean}\n"
                                                f"[STANDALONE REQUEST: Only open '{pure_open_tx[1]}' and stop. Do NOT repeat searches, typing, or purchases from earlier turns.]"
                                            )
                                        elif _turn_wants_screen_check(txt_clean):
                                            wire_text = (
                                                f"{txt_clean}\n"
                                                "[TOOL REQUIRED: Call see_screen() right now to inspect the fresh full-resolution screen BEFORE claiming anything is visible or delivered.]"
                                            )
                                        elif _turn_wants_send_or_verify(txt_clean):
                                            wire_text = (
                                                f"{txt_clean}\n"
                                                "[EXPLICIT USER SEND/VERIFY: User explicitly asked to send/resend or reported the previous message/file wasn't sent. NEVER refuse saying 'already sent' or 'spam' — call see_screen() to check or execute the send tool cleanly right now.]"
                                            )
                                        elif _turn_wants_read_file(txt_clean):
                                            wire_text = (
                                                f"{txt_clean}\n"
                                                "[TOOL REQUIRED: Call read_disk_file to inspect the file directly from disk WITHOUT opening any viewer window. NEVER fabricate or guess file contents.]"
                                            )
                                        elif _turn_wants_open_file(txt_clean) and (_LAST_AMBIGUOUS_FILES is not None or re.search(r"\b(resume|cv|pdf|file|document|doc|excel|ppt|photo|image)\b", txt_clean.lower())):
                                            wire_text = (
                                                f"{txt_clean}\n"
                                                "[TOOL REQUIRED: Call find_disk_files or open_app to perform this file action. NEVER claim any file is opened or closed without executing the tool and verifying ok:true/opened:true in THIS turn.]"
                                            )
                                        elif re.search(
                                            r"\b(?:(?:current|existing|same)\s+(?:song|track|music)|is\s+paused|played\s+and\s+(?:paused|resumed)|did\s+not\s+(?:play|resume|pause)|didn'?t\s+(?:play|resume|pause))\b",
                                            txt_clean.lower(),
                                        ):
                                            wire_text = (
                                                f"{txt_clean}\n"
                                                "[TOOL REQUIRED: Check or toggle live playback via click_ui_element({'name': 'Play'}) or click_ui_element({'name': 'Pause'}) — NEVER claim 'already playing' from cached screen frames without executing a tool.]"
                                            )
                                        elif _is_spotify_window(scope="active") and _extract_requested_song_query(txt_clean):
                                            req_s_tx = _extract_requested_song_query(txt_clean)
                                            wire_text = (
                                                f"{txt_clean}\n"
                                                f"[SPOTIFY PLAY: Stay SILENT until playback starts — search {req_s_tx!r} (via type_text or Search -> type_text) and do NOT stop or narrate after focusing the search bar.]"
                                            )
                                ok = await ws_send(json.dumps({
                                    "clientContent": {
                                        "turns": [{"role": "user", "parts": [{"text": wire_text}]}],
                                        "turnComplete": True,
                                    }
                                }))
                                if not ok:
                                    ok_aft_tx = False if session_offline_evt.is_set() else (
                                        await _run_daemon_async(
                                            _check_network_reachable, "generativelanguage.googleapis.com", 443, 0.7,
                                            timeout=0.85, default=(False, 900.0),
                                        )
                                    )[0]
                                    if not ok_aft_tx:
                                        pending_offline_chats.append(txt_clean)
                                        await _trigger_offline_now("network lost")
                                    else:
                                        try:
                                            text_input_queue.put(txt_clean)
                                        except Exception:
                                            pass
                                    return
                            try:
                                await asyncio.wait_for(wake_evt.wait(), timeout=0.15 if not callable(reg_fn) else 1.0)
                            except asyncio.TimeoutError:
                                pass
                    except asyncio.CancelledError:
                        return

                tasks = [
                    asyncio.create_task(send_mic()),
                    asyncio.create_task(recv_gemini()),
                    asyncio.create_task(run_monitors()),
                    asyncio.create_task(network_watchdog()),
                ]
                if text_input_queue is not None:
                    tasks.append(asyncio.create_task(send_text_inputs()))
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
            if session_offline_evt.is_set() or net_state == "offline":
                ok_after = False
            else:
                ok_after, _ = await _run_daemon_async(
                    _check_network_reachable, "generativelanguage.googleapis.com", 443, 1.2,
                    timeout=1.4, default=(False, 1400.0),
                )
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
        screen_recall.stop_recorder()
        hand_gestures.stop_watcher()
        _MONITOR_MANAGER.clear_all()
        dismiss_file_chooser()
        _STATUS_CALLBACK = None
        _FILE_CHOOSER_CALLBACK = None
        _HOLOGRAM_VIEW_CALLBACK = None
        _GESTURE_TOGGLE_MIC_CB = None
        mic_stream.stop()
        mic_stream.close()
        player.stop()
        _stop_ocr_worker()


if __name__ == "__main__":
    # Alias __main__ as 'desktop_jarvis' so overlay helpers always resolve _MONITOR_MANAGER and callbacks cleanly.
    sys.modules.setdefault("desktop_jarvis", sys.modules[__name__])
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
        from ui.overlay import Overlay, Session, run_session

        ui = Overlay(cli_args, Session, run_session)
        ui.start()
        ui.run()
    except KeyboardInterrupt:
        APP_EXIT.set()
        screen_recall.stop_recorder()
        hand_gestures.stop_watcher()
        _stop_ocr_worker()
        if ui is not None:
            ui.quit()
            worker = getattr(ui, "worker", None)
            if worker is not None and worker.is_alive():
                worker.join(timeout=1.5)
        print("\nBye!")
        sys.exit(0)
