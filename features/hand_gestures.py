"""Opt-in local webcam hand gesture controller (MediaPipe Tasks + OpenCV).

Disabled by default on startup (HAND_GESTURES=0). Toggle on/off per session
from the Menu UI switch or via voice/chat:
  - Open Palm (held steady ~0.55s): Play / Pause media (unlatches only after closing/lowering hand)
  - Finger on Lips (index raised on mouth ~0.25s): Toggle System or Mic Mute / Unmute
"""

from __future__ import annotations

from collections import deque
import ctypes
from ctypes import HRESULT, POINTER, c_float, c_uint, c_void_p, wintypes as wt
import math
import os
import pathlib
import threading
import time
import urllib.request
from typing import Any, Callable, Sequence

from core import jarvis_config

_HAND_MODEL_NAME = "hand_landmarker.task"
_FACE_MODEL_NAME = "face_landmarker.task"
_HAND_MODEL_URL = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task"
_FACE_MODEL_URL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task"

_STATE_LOCK = threading.RLock()
_ACTIVE_WATCHER: "HandGestureWatcher | None" = None

_VK_VOLUME_MUTE = 0xAD
_VK_MEDIA_PLAY_PAUSE = 0xB3
_EXTENDED_VKS = frozenset({0xAD, 0xB3})


def is_hand_gestures_enabled() -> bool:
    """Return True only when HAND_GESTURES is explicitly turned on in .env."""
    raw = str(jarvis_config.get_env_setting("HAND_GESTURES", "0") or "0").strip().lower()
    return raw in ("1", "true", "yes", "on", "enabled")


def get_mute_target() -> str:
    """Return 'mic' or 'system' from HAND_GESTURE_MUTE_TARGET (default 'system')."""
    raw = str(jarvis_config.get_env_setting("HAND_GESTURE_MUTE_TARGET", "system") or "system").strip().lower()
    return "mic" if raw in ("mic", "microphone", "jarvis", "jarvis_mic") else "system"


def _get_gesture_models_dir() -> pathlib.Path:
    return jarvis_config.get_user_config_dir() / "models" / "gestures"


def _gesture_model_paths() -> tuple[pathlib.Path, pathlib.Path] | None:
    base = _get_gesture_models_dir()
    hp = base / _HAND_MODEL_NAME
    fp = base / _FACE_MODEL_NAME
    if hp.is_file() and fp.is_file() and hp.stat().st_size > 100_000 and fp.stat().st_size > 100_000:
        return hp, fp
    return None


def ensure_gesture_models(
    *,
    allow_download: bool = True,
    status_cb: Callable[..., None] | None = None,
) -> tuple[pathlib.Path, pathlib.Path] | None:
    """Ensure MediaPipe hand & face .task files exist locally under AppData."""
    found = _gesture_model_paths()
    if found is not None or not allow_download:
        return found
    base = _get_gesture_models_dir()
    base.mkdir(parents=True, exist_ok=True)
    if callable(status_cb):
        try:
            status_cb("Downloading hand gesture models (once)...", persist=False)
        except Exception:
            pass
    for fname, url in ((_HAND_MODEL_NAME, _HAND_MODEL_URL), (_FACE_MODEL_NAME, _FACE_MODEL_URL)):
        dst = base / fname
        if dst.is_file() and dst.stat().st_size > 100_000:
            continue
        tmp = base / f"{fname}.part"
        try:
            urllib.request.urlretrieve(url, tmp)
            os.replace(tmp, dst)
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            return None
    return _gesture_model_paths()


def _dist2d(a: Any, b: Any) -> float:
    ax = float(getattr(a, "x", a[0] if isinstance(a, (tuple, list)) else 0.0))
    ay = float(getattr(a, "y", a[1] if isinstance(a, (tuple, list)) else 0.0))
    bx = float(getattr(b, "x", b[0] if isinstance(b, (tuple, list)) else 0.0))
    by = float(getattr(b, "y", b[1] if isinstance(b, (tuple, list)) else 0.0))
    return math.hypot(ax - bx, ay - by)


def _xy(pt: Any) -> tuple[float, float]:
    if isinstance(pt, (tuple, list)):
        return float(pt[0]), float(pt[1])
    return float(pt.x), float(pt.y)


def _is_finger_extended(lm: Sequence[Any], mcp: int, pip: int, tip: int) -> bool:
    wrist = lm[0]
    d_mcp = max(1e-5, _dist2d(wrist, lm[mcp]))
    d_pip = _dist2d(wrist, lm[pip])
    d_tip = _dist2d(wrist, lm[tip])
    return d_tip > d_pip * 1.10 and d_pip > d_mcp * 1.02 and d_tip > d_mcp * 1.24


def _is_thumb_extended(lm: Sequence[Any], hand_scale: float) -> bool:
    d_tip_pinky = _dist2d(lm[4], lm[17])
    d_mcp_pinky = _dist2d(lm[2], lm[17])
    d_tip_idx = _dist2d(lm[4], lm[5])
    return d_tip_pinky > d_mcp_pinky * 1.12 and d_tip_idx > hand_scale * 0.40


def extract_mouth_box(face_landmarks: Sequence[Any] | None) -> tuple[float, float, float] | None:
    """Return (mouth_cx, mouth_cy, mouth_half_width) from 478-point FaceLandmarker output."""
    if not face_landmarks or len(face_landmarks) < 292:
        return None
    ux, uy = _xy(face_landmarks[13])
    lx, ly = _xy(face_landmarks[14])
    cx1, _ = _xy(face_landmarks[61])
    cx2, _ = _xy(face_landmarks[291])
    mx = (ux + lx) * 0.5
    my = (uy + ly) * 0.5
    hw = max(0.03, abs(cx2 - cx1) * 0.65)
    return mx, my, hw


def classify_hand_snapshot(
    hand_landmarks: Sequence[Any] | None,
    mouth_box: tuple[float, float, float] | None = None,
) -> dict[str, Any]:
    """Classify one 21-point hand snapshot into Open Palm vs Finger-on-Lips."""
    if not hand_landmarks or len(hand_landmarks) < 21:
        return {"present": False}

    lm = hand_landmarks
    hand_scale = max(0.03, _dist2d(lm[0], lm[9]))
    ext_idx = _is_finger_extended(lm, 5, 6, 8)
    ext_mid = _is_finger_extended(lm, 9, 10, 12)
    ext_rng = _is_finger_extended(lm, 13, 14, 16)
    ext_pnk = _is_finger_extended(lm, 17, 18, 20)
    ext_thb = _is_thumb_extended(lm, hand_scale)
    open_count = int(ext_idx) + int(ext_mid) + int(ext_rng) + int(ext_pnk)

    palm_x, palm_y = _xy(lm[9])
    tip_x, tip_y = _xy(lm[8])
    mcp_x, mcp_y = _xy(lm[5])
    _, mid_tip_y = _xy(lm[12])

    is_open_palm = bool(open_count == 4 and ext_thb)
    mid_relaxed_under_idx = (not ext_mid) or (tip_y < mid_tip_y - hand_scale * 0.14)
    idx_dx = tip_x - mcp_x
    idx_dy = tip_y - mcp_y

    is_shh_pose = bool(
        ext_idx
        and mid_relaxed_under_idx
        and not ext_rng
        and not ext_pnk
        and idx_dy < 0
        and abs(idx_dy) > abs(idx_dx) * 0.75
    )

    finger_on_lips = False
    if is_shh_pose and mouth_box is not None:
        mx, my, m_hw = mouth_box
        thresh = max(0.10, hand_scale * 0.72, m_hw * 1.25)
        dip_x, dip_y = _xy(lm[7])
        d_tip = math.hypot(tip_x - mx, tip_y - my)
        d_dip = math.hypot(dip_x - mx, dip_y - my)
        finger_on_lips = min(d_tip, d_dip) <= thresh

    return {
        "present": True,
        "palm_x": palm_x,
        "palm_y": palm_y,
        "open_count": open_count,
        "is_open_palm": is_open_palm,
        "is_shh_pose": is_shh_pose,
        "finger_on_lips": finger_on_lips,
    }


class GestureStateTracker:
    """Temporal debouncer translating Open Palm -> pause_play and Finger on Lips -> mute."""

    def __init__(
        self,
        *,
        palm_hold_secs: float = 0.55,
        lips_hold_secs: float = 0.25,
        action_cooldown_secs: float = 0.90,
        unlatch_secs: float = 0.50,
        post_mute_suppress_secs: float = 0.85,
    ):
        self.palm_hold_secs = float(palm_hold_secs)
        self.lips_hold_secs = float(lips_hold_secs)
        self.action_cooldown_secs = float(action_cooldown_secs)
        self.unlatch_secs = float(unlatch_secs)
        self.post_mute_suppress_secs = float(post_mute_suppress_secs)

        self._palm_since: float | None = None
        self._palm_last_t: float = -1e9
        self._palm_latched: bool = False
        self._palm_keep_t: float = -1e9
        self._palm_pts: deque[tuple[float, float, float]] = deque(maxlen=12)

        self._lips_since: float | None = None
        self._lips_latched: bool = False
        self._lips_keep_t: float = -1e9

        self._palm_suppress_until: float = -1e9
        self._last_fire: dict[str, float] = {}

    def _cooldown_ok(self, key: str, now: float) -> bool:
        return (now - self._last_fire.get(key, -1e9)) >= self.action_cooldown_secs

    def _mark_fired(self, key: str, now: float) -> None:
        self._last_fire[key] = now

    def _reset_palm_hold(self) -> None:
        self._palm_since = None
        self._palm_last_t = -1e9
        self._palm_pts.clear()

    def update(
        self,
        snap: dict[str, Any],
        now: float | None = None,
    ) -> str | None:
        """Process one classified snapshot at monotonic `now`. Returns 'pause_play', 'mute', or None."""
        t = time.monotonic() if now is None else float(now)
        if not snap or not snap.get("present"):
            if self._palm_latched and (t - self._palm_keep_t) >= self.unlatch_secs:
                self._palm_latched = False
            if self._lips_latched and (t - self._lips_keep_t) >= 0.25:
                self._lips_latched = False
            self._reset_palm_hold()
            self._lips_since = None
            return None

        px = float(snap["palm_x"])
        py = float(snap["palm_y"])
        open_count = int(snap.get("open_count", 0))

        # 1. Finger-on-lips mute / unmute
        on_lips = bool(snap.get("finger_on_lips"))
        if self._lips_latched and (t - self._lips_keep_t) >= 0.25:
            self._lips_latched = False
        if on_lips:
            self._lips_keep_t = t
            self._reset_palm_hold()
            if self._lips_since is None:
                self._lips_since = t
            elif not self._lips_latched and (t - self._lips_since) >= self.lips_hold_secs and self._cooldown_ok("mute", t):
                self._lips_latched = True
                self._palm_suppress_until = t + self.post_mute_suppress_secs
                self._mark_fired("mute", t)
                return "mute"
            return None
        self._lips_since = None

        # 2. Steady Open Palm -> Play / Pause toggle (stays latched while open/semi-open hand stays up)
        if self._palm_latched and (t - self._palm_keep_t) >= self.unlatch_secs:
            self._palm_latched = False
        if open_count >= 2:
            self._palm_keep_t = t

        if not snap.get("is_open_palm") or self._palm_latched or t < self._palm_suppress_until:
            self._reset_palm_hold()
            return None

        if (t - self._palm_last_t) > 0.45:
            self._palm_since = t
            self._palm_pts.clear()
        self._palm_last_t = t

        prev = self._palm_pts[-1] if self._palm_pts else None
        self._palm_pts.append((t, px, py))
        win = max(0.40, self.palm_hold_secs + 0.15)
        while len(self._palm_pts) > 2 and (t - self._palm_pts[0][0]) > win:
            self._palm_pts.popleft()
        xs = [p[1] for p in self._palm_pts]
        ys = [p[2] for p in self._palm_pts]
        jump = math.hypot(px - prev[1], py - prev[2]) if prev and (t - prev[0]) < 0.25 else 0.0
        steady = len(self._palm_pts) >= 2 and (max(xs) - min(xs)) <= 0.065 and (max(ys) - min(ys)) <= 0.065 and jump <= 0.028
        if not steady:
            self._palm_since = t if len(self._palm_pts) >= 2 else (self._palm_since or t)
            return None

        if self._palm_since is None:
            self._palm_since = t
        elif (t - self._palm_since) >= self.palm_hold_secs and self._cooldown_ok("pause_play", t):
            self._palm_latched = True
            self._palm_keep_t = t
            self._mark_fired("pause_play", t)
            return "pause_play"

        return None


def _send_vk(vk: int) -> bool:
    """Send a hardware-scancoded Win32 SendInput single key press/release without touching mouse failsafe."""
    if os.name != "nt":
        return False
    try:
        class _MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", wt.LONG),
                ("dy", wt.LONG),
                ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD),
                ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class _KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", wt.WORD),
                ("wScan", wt.WORD),
                ("dwFlags", wt.DWORD),
                ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class _HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]

        class _INPUT_UNION(ctypes.Union):
            _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

        class _INPUT(ctypes.Structure):
            _fields_ = [("type", wt.DWORD), ("union", _INPUT_UNION)]

        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.MapVirtualKeyW.argtypes = [wt.UINT, wt.UINT]
        u32.MapVirtualKeyW.restype = wt.UINT
        u32.SendInput.argtypes = [wt.UINT, POINTER(_INPUT), ctypes.c_int]
        u32.SendInput.restype = wt.UINT

        KEYEVENTF_EXTENDEDKEY = 0x0001
        KEYEVENTF_KEYUP = 0x0002
        scan = int(u32.MapVirtualKeyW(int(vk), 0) or 0)
        ext = KEYEVENTF_EXTENDEDKEY if int(vk) in _EXTENDED_VKS else 0

        dn = _INPUT()
        dn.type = 1
        dn.union.ki.wVk = int(vk)
        dn.union.ki.wScan = scan
        dn.union.ki.dwFlags = ext

        up = _INPUT()
        up.type = 1
        up.union.ki.wVk = int(vk)
        up.union.ki.wScan = scan
        up.union.ki.dwFlags = ext | KEYEVENTF_KEYUP

        arr = (_INPUT * 2)(dn, up)
        return int(u32.SendInput(2, arr, ctypes.sizeof(_INPUT))) == 2
    except Exception:
        return False


def _toggle_system_mute_coreaudio() -> tuple[bool, bool | None]:
    """Toggle default Windows render endpoint mute via CoreAudio and report resulting state."""
    if os.name == "nt":
        try:
            import comtypes
            from comtypes import CLSCTX_ALL, COMMETHOD
            from features import audio_mixer

            class _IAudioEndpointVolume(comtypes.IUnknown):
                _iid_ = comtypes.GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
                _methods_ = [
                    COMMETHOD([], HRESULT, "RegisterControlChangeNotify", (["in"], c_void_p, "pNotify")),
                    COMMETHOD([], HRESULT, "UnregisterControlChangeNotify", (["in"], c_void_p, "pNotify")),
                    COMMETHOD([], HRESULT, "GetChannelCount", (["out"], POINTER(c_uint), "pnChannelCount")),
                    COMMETHOD([], HRESULT, "SetMasterVolumeLevel", (["in"], c_float, "fLevelDB"), (["in"], POINTER(comtypes.GUID), "pguidEventContext")),
                    COMMETHOD([], HRESULT, "SetMasterVolumeLevelScalar", (["in"], c_float, "fLevel"), (["in"], POINTER(comtypes.GUID), "pguidEventContext")),
                    COMMETHOD([], HRESULT, "GetMasterVolumeLevel", (["out"], POINTER(c_float), "pfLevelDB")),
                    COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out"], POINTER(c_float), "pfLevel")),
                    COMMETHOD([], HRESULT, "SetChannelVolumeLevel", (["in"], c_uint, "nChannel"), (["in"], c_float, "fLevelDB"), (["in"], POINTER(comtypes.GUID), "pguidEventContext")),
                    COMMETHOD([], HRESULT, "SetChannelVolumeLevelScalar", (["in"], c_uint, "nChannel"), (["in"], c_float, "fLevel"), (["in"], POINTER(comtypes.GUID), "pguidEventContext")),
                    COMMETHOD([], HRESULT, "GetChannelVolumeLevel", (["in"], c_uint, "nChannel"), (["out"], POINTER(c_float), "pfLevelDB")),
                    COMMETHOD([], HRESULT, "GetChannelVolumeLevelScalar", (["in"], c_uint, "nChannel"), (["out"], POINTER(c_float), "pfLevel")),
                    COMMETHOD([], HRESULT, "SetMute", (["in"], wt.BOOL, "bMute"), (["in"], POINTER(comtypes.GUID), "pguidEventContext")),
                    COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(wt.BOOL), "pbMute")),
                ]

            with audio_mixer._com_apartment():
                enum = comtypes.CoCreateInstance(audio_mixer._CLSID_MMDEVICE_ENUMERATOR, audio_mixer.IMMDeviceEnumerator, CLSCTX_ALL)
                dev = enum.GetDefaultAudioEndpoint(0, 1)
                ptr = dev.Activate(ctypes.byref(_IAudioEndpointVolume._iid_), CLSCTX_ALL, None)
                ep = ctypes.cast(ptr, POINTER(_IAudioEndpointVolume))
                cur = bool(ep.GetMute())
                ep.SetMute(not cur, None)
                return True, bool(ep.GetMute())
        except Exception:
            pass
    ok = _send_vk(_VK_VOLUME_MUTE)
    return ok, None


def _emit_status(msg: str, status_cb: Callable[..., None] | None) -> None:
    print(msg, flush=True)
    if callable(status_cb):
        try:
            status_cb(msg, persist=False)
        except Exception:
            pass


def dispatch_gesture_event(
    event_name: str,
    *,
    run_tool_fn: Callable[[str, dict[str, Any]], tuple[dict[str, Any], str | None]] | None = None,
    status_cb: Callable[..., None] | None = None,
    active_title_fn: Callable[[], str] | None = None,
    toggle_mic_fn: Callable[[], bool] | None = None,
    mute_target: str | None = None,
    hotkey_fn: Callable[[Sequence[int]], bool] | None = None,
    toggle_system_mute_fn: Callable[[], tuple[bool, bool | None]] | None = None,
) -> dict[str, Any]:
    """Execute Play/Pause (Open Palm) or Mute/Unmute (Finger on Lips) cleanly."""
    ev = str(event_name or "").strip().lower()
    if ev == "pause_play":
        if callable(hotkey_fn):
            ok = bool(hotkey_fn([_VK_MEDIA_PLAY_PAUSE]))
        else:
            ok = _send_vk(_VK_MEDIA_PLAY_PAUSE)
        if not ok and callable(run_tool_fn):
            res, _ = run_tool_fn("press_hotkey", {"keys": ["playpause"]})
            ok = bool(res.get("ok"))
        msg = "[GESTURE] Play / Pause"
        _emit_status(msg, status_cb)
        return {"ok": ok, "event": ev, "message": msg}

    if ev == "mute":
        tgt = (mute_target or get_mute_target()).lower()
        if tgt == "mic" and callable(toggle_mic_fn):
            mic_muted = bool(toggle_mic_fn())
            msg = "[GESTURE] Mic muted (finger on lips again to unmute)" if mic_muted else "[GESTURE] Mic unmuted"
            _emit_status(msg, status_cb)
            return {"ok": True, "event": ev, "target": "mic", "muted": mic_muted, "message": msg}

        sys_fn = toggle_system_mute_fn if callable(toggle_system_mute_fn) else _toggle_system_mute_coreaudio
        ok, new_muted = sys_fn()
        if new_muted is True:
            msg = "[GESTURE] System muted (finger on lips again to unmute)"
        elif new_muted is False:
            msg = "[GESTURE] System unmuted"
        else:
            msg = "[GESTURE] Toggled system mute (finger on lips again to unmute)"
        _emit_status(msg, status_cb)
        return {"ok": ok, "event": ev, "target": "system", "muted": new_muted, "message": msg}

    return {"ok": False, "error": f"Unknown gesture event: {event_name}"}


class HandGestureWatcher:
    """Background webcam hand-gesture daemon using MediaPipe Tasks (Hand + lazy cached Face landmarker)."""

    def __init__(
        self,
        *,
        run_tool_fn: Callable[[str, dict[str, Any]], tuple[dict[str, Any], str | None]] | None = None,
        status_cb: Callable[..., None] | None = None,
        active_title_fn: Callable[[], str] | None = None,
        toggle_mic_fn: Callable[[], bool] | None = None,
        app_exit_event: threading.Event | None = None,
        camera_index: int | None = None,
        target_fps: float | None = None,
    ):
        self._run_tool_fn = run_tool_fn
        self._status_cb = status_cb
        self._active_title_fn = active_title_fn
        self._toggle_mic_fn = toggle_mic_fn
        self._app_exit = app_exit_event
        if camera_index is None:
            try:
                camera_index = int(jarvis_config.get_env_setting("HAND_GESTURE_CAMERA_INDEX", "0") or 0)
            except Exception:
                camera_index = 0
        if target_fps is None:
            try:
                target_fps = float(jarvis_config.get_env_setting("HAND_GESTURE_FPS", "12") or 12)
            except Exception:
                target_fps = 12.0
        self._camera_index = int(camera_index)
        self._target_fps = max(5.0, min(24.0, float(target_fps)))
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._ready_evt = threading.Event()
        self._start_err: str = ""

    def is_running(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive() and not self._stop_evt.is_set())

    def start(self, *, wait_ready_timeout: float = 12.0) -> tuple[bool, str]:
        if self.is_running():
            return True, "Hand gestures are already active."
        try:
            import cv2  # noqa: F401
            import mediapipe as mp  # noqa: F401
        except Exception as exc:
            return False, f"Optional gesture packages missing (install mediapipe): {exc}"

        models = ensure_gesture_models(allow_download=True, status_cb=self._status_cb)
        if models is None:
            return False, "Could not load or download MediaPipe hand/face gesture models."

        self._stop_evt.clear()
        self._ready_evt.clear()
        self._start_err = ""
        self._thread = threading.Thread(target=self._run_loop, args=(models[0], models[1]), name="JarvisGestures", daemon=True)
        self._thread.start()
        self._ready_evt.wait(timeout=max(1.0, float(wait_ready_timeout)))
        if self._start_err:
            self.stop()
            return False, self._start_err
        if not self.is_running():
            return False, "Hand gesture watcher did not start."
        msg = "Hand gestures enabled (Open palm=Play/Pause, Finger on lips=Mute/Unmute)."
        if callable(self._status_cb):
            try:
                self._status_cb("[GESTURE] " + msg, persist=False)
            except Exception:
                pass
        return True, msg

    def stop(self) -> None:
        self._stop_evt.set()
        t = self._thread
        self._thread = None
        if t is not None and t.is_alive():
            t.join(timeout=2.0)

    def _run_loop(self, hand_model: pathlib.Path, face_model: pathlib.Path) -> None:
        import cv2
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision as mp_vision

        cap = None
        hand_lm = None
        face_lm = None
        try:
            backend = getattr(cv2, "CAP_DSHOW", 0) if os.name == "nt" else 0
            cap = cv2.VideoCapture(self._camera_index, backend)
            if not cap.isOpened():
                cap = cv2.VideoCapture(self._camera_index)
            if not cap.isOpened():
                self._start_err = f"No accessible webcam at index {self._camera_index}."
                return
            try:
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 320)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 240)
                cap.set(cv2.CAP_PROP_FPS, self._target_fps)
            except Exception:
                pass

            hand_opts = mp_vision.HandLandmarkerOptions(
                base_options=mp_python.BaseOptions(model_asset_path=str(hand_model)),
                running_mode=mp_vision.RunningMode.VIDEO,
                num_hands=1,
                min_hand_detection_confidence=0.60,
                min_hand_presence_confidence=0.55,
                min_tracking_confidence=0.55,
            )
            face_opts = mp_vision.FaceLandmarkerOptions(
                base_options=mp_python.BaseOptions(model_asset_path=str(face_model)),
                running_mode=mp_vision.RunningMode.IMAGE,
                num_faces=1,
                min_face_detection_confidence=0.55,
                min_face_presence_confidence=0.55,
            )
            hand_lm = mp_vision.HandLandmarker.create_from_options(hand_opts)
            face_lm = mp_vision.FaceLandmarker.create_from_options(face_opts)
            self._ready_evt.set()
            print("[GESTURE] Webcam hand-gesture watcher active.", flush=True)

            tracker = GestureStateTracker()
            t0 = time.monotonic()
            last_ts_ms = -1
            last_mouth_box: tuple[float, float, float] | None = None
            last_mouth_ts = -1e9
            frame_idx = 0
            interval = 1.0 / self._target_fps
            while not self._stop_evt.is_set():
                if self._app_exit is not None and self._app_exit.is_set():
                    break
                frame_t0 = time.monotonic()
                frame_idx += 1
                ok, frame_bgr = cap.read()
                if not ok or frame_bgr is None:
                    time.sleep(0.08)
                    continue
                if frame_bgr.shape[1] > 480:
                    h_new = max(120, round(frame_bgr.shape[0] * (320.0 / frame_bgr.shape[1])))
                    frame_bgr = cv2.resize(frame_bgr, (320, h_new))
                frame_rgb = cv2.cvtColor(cv2.flip(frame_bgr, 1), cv2.COLOR_BGR2RGB)
                mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=frame_rgb)
                ts_ms = max(last_ts_ms + 1, int((frame_t0 - t0) * 1000.0))
                last_ts_ms = ts_ms

                h_res = hand_lm.detect_for_video(mp_img, ts_ms)
                first_hand = (h_res.hand_landmarks[0] if getattr(h_res, "hand_landmarks", None) else None)
                prelim = classify_hand_snapshot(first_hand, mouth_box=None)

                want_face = bool(prelim.get("is_shh_pose")) or (
                    prelim.get("present") and (frame_idx % 8 == 0 or last_mouth_box is None)
                )
                if want_face:
                    f_res = face_lm.detect(mp_img)
                    first_face = (f_res.face_landmarks[0] if getattr(f_res, "face_landmarks", None) else None)
                    detected_mouth = extract_mouth_box(first_face)
                    if detected_mouth is not None:
                        last_mouth_box = detected_mouth
                        last_mouth_ts = frame_t0

                if prelim.get("is_shh_pose"):
                    active_mouth = last_mouth_box if (frame_t0 - last_mouth_ts) <= 3.5 else None
                    snap = classify_hand_snapshot(first_hand, mouth_box=active_mouth)
                else:
                    snap = prelim

                ev = tracker.update(snap, now=frame_t0)
                if ev:
                    try:
                        dispatch_gesture_event(
                            ev,
                            run_tool_fn=self._run_tool_fn,
                            status_cb=self._status_cb,
                            active_title_fn=self._active_title_fn,
                            toggle_mic_fn=self._toggle_mic_fn,
                        )
                    except Exception as exc_d:
                        print(f"[GESTURE] Action error ({ev}): {exc_d}", flush=True)

                spent = time.monotonic() - frame_t0
                idle_step = interval if prelim.get("present") else max(interval, 0.11)
                rem = idle_step - spent
                if rem > 0.002:
                    self._stop_evt.wait(timeout=rem)
        except Exception as exc:
            self._start_err = str(exc) or type(exc).__name__
        finally:
            self._ready_evt.set()
            for obj_nm, closer_nm in ((cap, "release"), (hand_lm, "close"), (face_lm, "close")):
                if obj_nm is not None:
                    try:
                        getattr(obj_nm, closer_nm)()
                    except Exception:
                        pass
            print("[GESTURE] Webcam released cleanly.", flush=True)


def start_if_enabled(
    *,
    run_tool_fn: Callable[[str, dict[str, Any]], tuple[dict[str, Any], str | None]] | None = None,
    status_cb: Callable[..., None] | None = None,
    active_title_fn: Callable[[], str] | None = None,
    toggle_mic_fn: Callable[[], bool] | None = None,
    app_exit_event: threading.Event | None = None,
) -> bool:
    """Start the background hand gesture watcher only when HAND_GESTURES=1."""
    if not is_hand_gestures_enabled():
        return False
    res = start_watcher(
        run_tool_fn=run_tool_fn,
        status_cb=status_cb,
        active_title_fn=active_title_fn,
        toggle_mic_fn=toggle_mic_fn,
        app_exit_event=app_exit_event,
        persist_env=False,
    )
    return bool(res.get("ok"))


def start_watcher(
    *,
    run_tool_fn: Callable[[str, dict[str, Any]], tuple[dict[str, Any], str | None]] | None = None,
    status_cb: Callable[..., None] | None = None,
    active_title_fn: Callable[[], str] | None = None,
    toggle_mic_fn: Callable[[], bool] | None = None,
    app_exit_event: threading.Event | None = None,
    persist_env: bool = False,
) -> dict[str, Any]:
    global _ACTIVE_WATCHER
    with _STATE_LOCK:
        if _ACTIVE_WATCHER is not None and _ACTIVE_WATCHER.is_running():
            return {"ok": True, "active": True, "message": "Hand gestures are already active."}
        w = HandGestureWatcher(
            run_tool_fn=run_tool_fn,
            status_cb=status_cb,
            active_title_fn=active_title_fn,
            toggle_mic_fn=toggle_mic_fn,
            app_exit_event=app_exit_event,
        )
        ok, msg = w.start()
        if not ok:
            return {"ok": False, "active": False, "error": msg}
        _ACTIVE_WATCHER = w
    if persist_env:
        try:
            jarvis_config.set_env_setting("HAND_GESTURES", "1")
        except Exception:
            pass
    return {
        "ok": True,
        "active": True,
        "mute_target": get_mute_target(),
        "message": msg,
    }


def stop_watcher(*, persist_env: bool = False, status_cb: Callable[..., None] | None = None) -> dict[str, Any]:
    global _ACTIVE_WATCHER
    with _STATE_LOCK:
        w = _ACTIVE_WATCHER
        _ACTIVE_WATCHER = None
    if w is not None:
        w.stop()
    if persist_env:
        try:
            jarvis_config.set_env_setting("HAND_GESTURES", "0")
        except Exception:
            pass
    msg = "[GESTURE] Hand gestures disabled."
    if callable(status_cb):
        try:
            status_cb(msg, persist=False)
        except Exception:
            pass
    return {"ok": True, "active": False, "message": msg}


def get_status() -> dict[str, Any]:
    with _STATE_LOCK:
        active = bool(_ACTIVE_WATCHER is not None and _ACTIVE_WATCHER.is_running())
    return {
        "ok": True,
        "active": active,
        "enabled_in_env": is_hand_gestures_enabled(),
        "mute_target": get_mute_target(),
        "models_cached": _gesture_model_paths() is not None,
    }


def run_hand_gestures_tool(
    args: dict[str, Any],
    *,
    run_tool_fn: Callable[[str, dict[str, Any]], tuple[dict[str, Any], str | None]] | None = None,
    status_cb: Callable[..., None] | None = None,
    active_title_fn: Callable[[], str] | None = None,
    toggle_mic_fn: Callable[[], bool] | None = None,
    app_exit_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Tool handler for starting, stopping, toggling, or configuring hand gesture mode (session-only)."""
    action = str((args or {}).get("action") or "status").strip().lower()
    mute_tgt_arg = str((args or {}).get("mute_target") or "").strip().lower()
    if mute_tgt_arg in ("mic", "system"):
        try:
            jarvis_config.set_env_setting("HAND_GESTURE_MUTE_TARGET", mute_tgt_arg)
        except Exception:
            pass

    if action == "toggle":
        action = "stop" if get_status().get("active") else "start"

    if action == "start":
        return start_watcher(
            run_tool_fn=run_tool_fn,
            status_cb=status_cb,
            active_title_fn=active_title_fn,
            toggle_mic_fn=toggle_mic_fn,
            app_exit_event=app_exit_event,
            persist_env=False,
        )
    if action == "stop":
        return stop_watcher(persist_env=False, status_cb=status_cb)
    if action == "set_mute_target":
        if mute_tgt_arg not in ("mic", "system"):
            return {"ok": False, "error": "mute_target must be 'system' or 'mic'."}
        return {"ok": True, **get_status(), "message": f"Gesture mute target set to {mute_tgt_arg}."}
    return get_status()
