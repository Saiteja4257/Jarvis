"""Portable configuration, logging, resource paths, and first-run API key setup UI for Jarvis-Beta."""

from __future__ import annotations

import ctypes
import json
import os
import pathlib
import sys
import tkinter as tk
from tkinter import messagebox
import webbrowser

APP_NAME = "Jarvis-Beta"
PLACEHOLDER_KEY = "PASTE_YOUR_GEMINI_API_KEY_HERE"
AI_STUDIO_URL = "https://aistudio.google.com/apikey"


class ApiKeyAuthError(RuntimeError):
    """Raised when Gemini rejects all configured API keys."""


def is_frozen() -> bool:
    """Return True when running inside a packaged executable (PyInstaller/frozen)."""
    return bool(getattr(sys, "frozen", False))


def resource_path(filename: str) -> pathlib.Path:
    """Resolve a bundled read-only asset path across source runs and PyInstaller builds."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        candidate = pathlib.Path(sys._MEIPASS) / filename
        if candidate.exists():
            return candidate
    if is_frozen():
        exe_candidate = pathlib.Path(sys.executable).resolve().parent / filename
        if exe_candidate.exists():
            return exe_candidate
    return pathlib.Path(__file__).resolve().parent / filename


def get_user_config_dir() -> pathlib.Path:
    """Return the persistent per-user Windows config directory (%APPDATA%\\Jarvis-Beta)."""
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return pathlib.Path(appdata) / APP_NAME
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return pathlib.Path(local) / APP_NAME
    return pathlib.Path.home() / f".{APP_NAME.lower()}"


def get_user_env_path() -> pathlib.Path:
    """Return the persistent user .env path for storing API keys."""
    return get_user_config_dir() / ".env"


def get_save_env_path() -> pathlib.Path:
    """Choose the target .env path when saving keys from the setup UI."""
    if is_frozen():
        return get_user_env_path()
    repo_env = pathlib.Path(__file__).resolve().parent / ".env"
    try:
        repo_env.parent.mkdir(parents=True, exist_ok=True)
        if repo_env.exists() or os.access(repo_env.parent, os.W_OK):
            return repo_env
    except OSError:
        pass
    return get_user_env_path()


def get_env_search_paths() -> list[pathlib.Path]:
    """Return candidate .env paths ordered by priority."""
    paths: list[pathlib.Path] = []
    if is_frozen():
        paths.append(get_user_env_path())
        paths.append(pathlib.Path(sys.executable).resolve().parent / ".env")
    else:
        base_dir = pathlib.Path(__file__).resolve().parent
        paths.append(base_dir / ".env")
        paths.append(base_dir / "Aegis" / ".env")
        paths.append(get_user_env_path())
    unique: list[pathlib.Path] = []
    seen: set[pathlib.Path] = set()
    for p in paths:
        try:
            rp = p.resolve()
        except OSError:
            rp = p
        if rp not in seen:
            seen.add(rp)
            unique.append(p)
    return unique


def _clean_key(val: str) -> str:
    v = (val or "").strip().strip('"').strip("'").strip()
    if not v or v == PLACEHOLDER_KEY or v.upper().startswith("PASTE_"):
        return ""
    return v


def read_env_file(path: pathlib.Path) -> dict[str, str]:
    """Parse KEY=VALUE pairs from a .env file without modifying quotes inside values."""
    result: dict[str, str] = {}
    if not path.exists():
        return result
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return result
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k:
            result[k] = v.strip().strip('"').strip("'")
    return result


MODEL_ENV_DEFAULTS: dict[str, str] = {
    "GEMINI_LIVE_MODEL": "gemini-4-live",
    "DESKTOP_PLANNER_MODEL": "gemini-3.5-flash",
    "GEMINI_FAST_MODEL": "gemini-3.5-flash-lite",
    "GEMINI_DECISION_MODEL": "gemini-decision-2",
    "GEMINI_EMBEDDING_MODEL": "gemini-embedding-001",
    "GROQ_SEARCH_MODEL": "openai/gpt-oss-20b",
    "GROQ_VISION_MODEL": "qwen/qwen3.8-27b",
    "GROQ_FAST_MODEL": "llama-3.1-8b-instant",
    "GROQ_REASONING_EFFORT": "low",
    "SCREEN_XRAY_PROVIDER": "auto",
    "LLM_HELPER_PROVIDER": "gemini",
    "WA_REPLY_PROVIDER": "",
    "WA_EXTRACT_PROVIDER": "",
    "VISUAL_MONITOR_PROVIDER": "",
    "SCREEN_RECALL_PROVIDER": "",
    "DISK_IMAGE_PROVIDER": "",
}

_ENV_FILE_SNAPSHOT: dict[str, str] = {}


def apply_env_defaults() -> None:
    """Populate os.environ defaults (Gemini/Groq models, voice, provider) from .env files."""
    for env_path in reversed(get_env_search_paths()):
        for k, v in read_env_file(env_path).items():
            clean_v = _clean_key(v)
            if not clean_v:
                continue
            _ENV_FILE_SNAPSHOT[k] = clean_v
            if k not in os.environ:
                os.environ[k] = clean_v


def get_env_setting(key: str, default: str = "", *, prefer_env_file: bool = True) -> str:
    """Resolve an editable .env setting cleanly, picking up live .env edits while respecting process overrides."""
    raw_env = _clean_key(os.getenv(key, ""))
    if raw_env and raw_env != _ENV_FILE_SNAPSHOT.get(key, ""):
        return raw_env
    if prefer_env_file:
        for env_path in get_env_search_paths():
            val = _clean_key(read_env_file(env_path).get(key, ""))
            if val:
                return val
    if raw_env:
        return raw_env
    return default


def get_model_config() -> dict[str, str]:
    """Return all active Gemini and Groq model names resolved from .env / environment variables with defaults."""
    apply_env_defaults()
    return {
        k: (get_env_setting(k, default).strip() or default)
        for k, default in MODEL_ENV_DEFAULTS.items()
    }


VOICE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("Aoede", "Warm & clear (default)"),
    ("Puck", "Upbeat & energetic"),
    ("Charon", "Deep & steady"),
    ("Kore", "Crisp & balanced"),
    ("Fenrir", "Strong & expressive"),
    ("Leda", "Calm & gentle"),
    ("Orus", "Focused & firm"),
    ("Zephyr", "Bright & conversational"),
)

ACCENT_PRESETS: dict[str, dict] = {
    "ultramarine": {
        "label": "Ultramarine",
        "swatch": (59, 130, 246),
        "accent": (37, 99, 235, 255),
        "accent_hover": (29, 78, 216, 255),
        "accent_soft": (22, 36, 66, 255),
        "accent_border": (54, 98, 188, 255),
        "accent_bright": (108, 166, 255),
        "sb_hover": (96, 138, 224, 255),
        "wing_top": (54, 82, 148, 255),
        "wing_top_idle": (38, 60, 114, 255),
        "wing_bot": (28, 44, 84, 255),
        "wing_bot_idle": (22, 34, 66, 255),
        "wing_rim": (132, 178, 255),
    },
    "emerald": {
        "label": "Emerald",
        "swatch": (16, 185, 129),
        "accent": (5, 150, 105, 255),
        "accent_hover": (4, 120, 87, 255),
        "accent_soft": (14, 46, 38, 255),
        "accent_border": (38, 140, 106, 255),
        "accent_bright": (82, 224, 174),
        "sb_hover": (68, 190, 148, 255),
        "wing_top": (24, 112, 84, 255),
        "wing_top_idle": (18, 84, 64, 255),
        "wing_bot": (14, 62, 48, 255),
        "wing_bot_idle": (10, 46, 36, 255),
        "wing_rim": (96, 226, 180),
    },
    "violet": {
        "label": "Violet",
        "swatch": (139, 92, 246),
        "accent": (124, 58, 237, 255),
        "accent_hover": (109, 40, 217, 255),
        "accent_soft": (38, 24, 68, 255),
        "accent_border": (110, 74, 196, 255),
        "accent_bright": (176, 140, 255),
        "sb_hover": (148, 114, 228, 255),
        "wing_top": (92, 54, 156, 255),
        "wing_top_idle": (68, 40, 118, 255),
        "wing_bot": (48, 28, 86, 255),
        "wing_bot_idle": (36, 22, 64, 255),
        "wing_rim": (182, 146, 255),
    },
    "cyan": {
        "label": "Cyan",
        "swatch": (6, 182, 212),
        "accent": (8, 145, 178, 255),
        "accent_hover": (14, 116, 144, 255),
        "accent_soft": (14, 44, 56, 255),
        "accent_border": (38, 138, 166, 255),
        "accent_bright": (92, 214, 238),
        "sb_hover": (74, 184, 210, 255),
        "wing_top": (22, 108, 136, 255),
        "wing_top_idle": (18, 80, 102, 255),
        "wing_bot": (14, 60, 78, 255),
        "wing_bot_idle": (10, 44, 58, 255),
        "wing_rim": (108, 222, 244),
    },
    "amber": {
        "label": "Amber",
        "swatch": (245, 158, 11),
        "accent": (217, 119, 6, 255),
        "accent_hover": (180, 83, 9, 255),
        "accent_soft": (58, 38, 14, 255),
        "accent_border": (176, 114, 34, 255),
        "accent_bright": (252, 196, 84),
        "sb_hover": (220, 158, 62, 255),
        "wing_top": (148, 92, 24, 255),
        "wing_top_idle": (110, 68, 18, 255),
        "wing_bot": (84, 52, 14, 255),
        "wing_bot_idle": (62, 38, 10, 255),
        "wing_rim": (252, 204, 110),
    },
    "crimson": {
        "label": "Crimson",
        "swatch": (244, 63, 94),
        "accent": (225, 29, 72, 255),
        "accent_hover": (190, 18, 60, 255),
        "accent_soft": (62, 20, 32, 255),
        "accent_border": (182, 54, 82, 255),
        "accent_bright": (255, 126, 148),
        "sb_hover": (224, 92, 118, 255),
        "wing_top": (146, 36, 62, 255),
        "wing_top_idle": (108, 26, 46, 255),
        "wing_bot": (82, 20, 36, 255),
        "wing_bot_idle": (60, 14, 26, 255),
        "wing_rim": (255, 134, 158),
    },
}

SETTINGS_DEFAULTS: dict[str, object] = {
    "voice": "Aoede",
    "fps": 0.5,
    "spoken_speed": 1.0,
    "accent": "ultramarine",
    "start_replies": False,
    "start_mic_muted": False,
    "start_live_screen": True,
    "custom_live_prompt": "",
}

_VOICE_LOOKUP = {name.lower(): name for name, _ in VOICE_OPTIONS}


def get_settings_path() -> pathlib.Path:
    """Return the persistent user settings JSON path (%APPDATA%\\Jarvis-Beta\\settings.json)."""
    return get_user_config_dir() / "settings.json"


def _normalize_voice_name(raw_voice: object, fallback: str = "Aoede") -> str:
    txt = str(raw_voice or "").strip()
    if not txt:
        return fallback
    return _VOICE_LOOKUP.get(txt.lower(), txt)


def sanitize_ui_settings(raw: dict | None, base: dict | None = None) -> dict[str, object]:
    """Validate and clamp persistent Mascot Settings fields."""
    merged: dict[str, object] = dict(base if base is not None else SETTINGS_DEFAULTS)
    if isinstance(raw, dict):
        merged.update(raw)

    voice = _normalize_voice_name(merged.get("voice"), fallback="Aoede")
    try:
        fps = round(max(0.1, min(2.0, float(merged.get("fps", 0.5)))), 2)
    except (TypeError, ValueError):
        fps = 0.5
    try:
        spoken_speed = round(max(0.75, min(1.50, float(merged.get("spoken_speed", 1.0)))), 2)
    except (TypeError, ValueError):
        spoken_speed = 1.0
    accent = str(merged.get("accent") or "ultramarine").strip().lower()
    if accent not in ACCENT_PRESETS:
        accent = "ultramarine"

    custom_prompt = str(merged.get("custom_live_prompt") or "").replace("\r\n", "\n").strip()
    if len(custom_prompt) > 4000:
        custom_prompt = custom_prompt[:4000].rstrip()

    return {
        "voice": voice,
        "fps": fps,
        "spoken_speed": spoken_speed,
        "accent": accent,
        "start_replies": bool(merged.get("start_replies", False)),
        "start_mic_muted": bool(merged.get("start_mic_muted", False)),
        "start_live_screen": bool(merged.get("start_live_screen", True)),
        "custom_live_prompt": custom_prompt,
    }


def load_ui_settings(settings_path: pathlib.Path | None = None) -> dict[str, object]:
    """Load Mascot Settings from disk, seeding voice from GEMINI_LIVE_VOICE when unset."""
    apply_env_defaults()
    env_voice = _normalize_voice_name(os.getenv("GEMINI_LIVE_VOICE", "Aoede"), fallback="Aoede")
    base = dict(SETTINGS_DEFAULTS)
    base["voice"] = env_voice

    dest = settings_path or get_settings_path()
    raw: dict | None = None
    if dest.exists():
        try:
            loaded = json.loads(dest.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, ValueError):
            raw = None
    return sanitize_ui_settings(raw, base=base)


def _write_settings_atomic(cfg: dict[str, object], dest: pathlib.Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, dest)


def save_ui_settings(patch: dict[str, object], settings_path: pathlib.Path | None = None) -> dict[str, object]:
    """Merge patch into persistent Mascot Settings, write atomically, and sync GEMINI_LIVE_VOICE."""
    dest = settings_path or get_settings_path()
    current = load_ui_settings(settings_path=dest)
    updated = sanitize_ui_settings(patch, base=current)
    _write_settings_atomic(updated, dest)
    os.environ["GEMINI_LIVE_VOICE"] = str(updated["voice"])
    return updated


def reset_ui_settings(settings_path: pathlib.Path | None = None) -> dict[str, object]:
    """Restore Mascot Settings to factory defaults and persist."""
    dest = settings_path or get_settings_path()
    clean = sanitize_ui_settings({}, base=SETTINGS_DEFAULTS)
    _write_settings_atomic(clean, dest)
    os.environ["GEMINI_LIVE_VOICE"] = str(clean["voice"])
    return clean


def apply_startup_settings(args, argv: list[str] | None = None, settings_path: pathlib.Path | None = None) -> dict[str, object]:
    """Apply saved Mascot Settings onto parsed startup args without overriding explicit CLI flags."""
    cfg = load_ui_settings(settings_path=settings_path)
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    has_fps = any(tok == "--fps" or tok.startswith("--fps=") for tok in raw_argv)
    has_replies = "--replies" in raw_argv
    has_live_flag = ("--live-screen" in raw_argv) or ("--no-live-screen" in raw_argv)

    if not has_fps:
        args.fps = float(cfg["fps"])
    else:
        args.fps = round(max(0.1, min(2.0, float(getattr(args, "fps", cfg["fps"])))), 2)
    if not has_replies:
        args.replies = bool(cfg["start_replies"])
    if not has_live_flag:
        args.live_screen = bool(cfg["start_live_screen"])

    args.mic_muted = bool(cfg["start_mic_muted"])
    args.voice = str(cfg["voice"])
    args.spoken_speed = float(cfg["spoken_speed"])
    args.accent = str(cfg["accent"])
    args.custom_live_prompt = str(cfg["custom_live_prompt"])
    os.environ["GEMINI_LIVE_VOICE"] = args.voice
    return cfg


def _load_prefixed_keys(
    prefixes: tuple[str, ...],
    env_vars: tuple[str, ...],
    inline_key: str = "",
) -> list[str]:
    """Return unique API keys matching prefixes across inline override, live .env files, and os.environ."""
    keys: list[str] = []

    def _add(val: str) -> None:
        v = _clean_key(val)
        if v and v not in keys:
            keys.append(v)

    if inline_key:
        _add(inline_key)

    for env_var in env_vars:
        val_ev = os.getenv(env_var)
        if val_ev and _clean_key(val_ev) != _ENV_FILE_SNAPSHOT.get(env_var, ""):
            _add(val_ev)

    for env_path in get_env_search_paths():
        env_map = read_env_file(env_path)
        for k, v in env_map.items():
            if any(k.startswith(pfx) for pfx in prefixes):
                _add(v)

    for env_var in env_vars:
        val = os.getenv(env_var)
        if val:
            _add(val)

    return keys


def load_gemini_keys(inline_key: str = "") -> list[str]:
    """Return all unique configured Gemini API keys across inline override, .env files, and env vars."""
    return _load_prefixed_keys(
        ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GOOGLE_API_KEY"),
        inline_key=inline_key,
    )


def load_groq_keys(inline_key: str = "") -> list[str]:
    """Return all unique configured Groq API keys across inline override, .env files, and env vars."""
    return _load_prefixed_keys(
        ("GROQ_API_KEY",),
        ("GROQ_API_KEY", "GROQ_API_KEY_2", "GROQ_API_KEY_3"),
        inline_key=inline_key,
    )


def load_gemini_key_pair(inline_key: str = "") -> tuple[str, str]:
    """Return (primary_key, secondary_key) for pre-filling the setup UI."""
    primary = _clean_key(inline_key)
    secondary = ""
    for env_path in get_env_search_paths():
        env_map = read_env_file(env_path)
        if not primary:
            primary = _clean_key(env_map.get("GEMINI_API_KEY", "") or env_map.get("GOOGLE_API_KEY", ""))
        if not secondary:
            secondary = _clean_key(env_map.get("GEMINI_API_KEY_2", ""))
    if not primary:
        primary = _clean_key(os.getenv("GEMINI_API_KEY", "") or os.getenv("GOOGLE_API_KEY", ""))
    if not secondary:
        secondary = _clean_key(os.getenv("GEMINI_API_KEY_2", ""))
    return primary, secondary


def save_gemini_keys(primary_key: str, secondary_key: str = "", target_path: pathlib.Path | None = None) -> pathlib.Path:
    """Persist GEMINI_API_KEY and optional GEMINI_API_KEY_2 to .env and sync os.environ."""
    k1 = _clean_key(primary_key)
    k2 = _clean_key(secondary_key)
    if not k1:
        raise ValueError("Primary Gemini API key cannot be empty.")

    dest = target_path or get_save_env_path()
    dest.parent.mkdir(parents=True, exist_ok=True)

    existing_lines: list[str] = []
    if dest.exists():
        try:
            existing_lines = dest.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            existing_lines = []

    kept_lines: list[str] = []
    for raw_line in existing_lines:
        stripped = raw_line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key_name = stripped.split("=", 1)[0].strip()
            if key_name in ("GEMINI_API_KEY", "GEMINI_API_KEY_2"):
                continue
        kept_lines.append(raw_line)

    new_lines = [f"GEMINI_API_KEY={k1}"]
    if k2:
        new_lines.append(f"GEMINI_API_KEY_2={k2}")
    new_lines.extend(kept_lines)

    dest.write_text("\n".join(new_lines).rstrip() + "\n", encoding="utf-8")

    os.environ["GEMINI_API_KEY"] = k1
    if k2:
        os.environ["GEMINI_API_KEY_2"] = k2
    else:
        os.environ.pop("GEMINI_API_KEY_2", None)
    return dest


def setup_windowless_logging() -> pathlib.Path | None:
    """Redirect stdout/stderr to a UTF-8 log file when launched without a console window."""
    if sys.stdout is not None and sys.stderr is not None:
        return None
    log_dir = get_user_config_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "jarvis.log"
    try:
        if log_path.exists() and log_path.stat().st_size > 2 * 1024 * 1024:
            backup = log_dir / "jarvis.log.old"
            try:
                if backup.exists():
                    backup.unlink()
                log_path.replace(backup)
            except OSError:
                log_path.write_text("", encoding="utf-8")
        stream = open(log_path, "a", encoding="utf-8", errors="replace", buffering=1)
        if sys.stdout is None:
            sys.stdout = stream
        if sys.stderr is None:
            sys.stderr = stream
        return log_path
    except OSError:
        null_stream = open(os.devnull, "w", encoding="utf-8", errors="replace")
        if sys.stdout is None:
            sys.stdout = null_stream
        if sys.stderr is None:
            sys.stderr = null_stream
        return None


def is_api_key_error(err: object) -> bool:
    """Return True when an error string/exception indicates missing or rejected Gemini API keys."""
    if isinstance(err, ApiKeyAuthError):
        return True
    msg = str(err or "").lower()
    markers = (
        "no gemini api key",
        "api_key_invalid",
        "api key not valid",
        "invalid api key",
        "rejected by gemini",
        "permission_denied",
        "http 401",
        "http 403",
        "status code 401",
        "status code 403",
        "400 bad request",
    )
    return any(m in msg for m in markers)


def _enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _apply_win32_hd_icon(win: tk.Misc, ico_path: pathlib.Path) -> None:
    """Set native high-DPI ICON_BIG and ICON_SMALL via Win32 WM_SETICON so taskbar icons stay crisp."""
    if os.name != "nt" or not ico_path.exists():
        return
    try:
        from ctypes import wintypes as wt

        u32 = ctypes.windll.user32
        u32.GetParent.argtypes = [wt.HWND]
        u32.GetParent.restype = wt.HWND
        u32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
        u32.LoadImageW.restype = wt.HANDLE
        u32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u32.SendMessageW.restype = wt.LPARAM

        win.update_idletasks()
        hwnd = u32.GetParent(win.winfo_id()) or win.winfo_id()
        big_sz = max(48, int(u32.GetSystemMetrics(11)))
        small_sz = max(16, int(u32.GetSystemMetrics(49)))
        h_big = u32.LoadImageW(None, str(ico_path), 1, big_sz, big_sz, 0x0010)
        h_small = u32.LoadImageW(None, str(ico_path), 1, small_sz, small_sz, 0x0010)
        if h_big:
            u32.SendMessageW(hwnd, 0x0080, 1, h_big)
        if h_small:
            u32.SendMessageW(hwnd, 0x0080, 0, h_small)
        win._win32_hicons = (h_big, h_small)
    except Exception:
        pass


def _load_dialog_icon(size: int = 44):
    """Load an optional mascot ImageTk icon for the setup window."""
    try:
        from PIL import Image, ImageTk
    except Exception:
        return None
    ico_path = resource_path("jarvis_icon.ico")
    if ico_path.exists():
        try:
            with Image.open(ico_path) as img:
                thumb = img.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
                return ImageTk.PhotoImage(thumb)
        except Exception:
            pass
    png_path = resource_path("Curled Ultramarine Ribbon Mascot.png")
    if png_path.exists():
        try:
            with Image.open(png_path) as img:
                thumb = img.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
                return ImageTk.PhotoImage(thumb)
        except Exception:
            pass
    return None


def show_api_key_setup_dialog(
    parent: tk.Misc | None = None,
    force: bool = False,
    initial_error: str = "",
) -> bool:
    """Display a compact first-run UI asking for the two Gemini API keys.

    Returns True when valid keys are saved or already configured; False if cancelled.
    """
    existing_keys = load_gemini_keys()
    if not force and existing_keys:
        return True

    _enable_dpi_awareness()
    owns_root = parent is None
    win = tk.Tk() if owns_root else tk.Toplevel(parent)
    win.title(f"{APP_NAME} — API Key Setup")
    win.configure(bg="#0d1117")
    win.resizable(False, False)

    icon_photo = _load_dialog_icon(44)
    ico_path = resource_path("jarvis_icon.ico")
    if os.name == "nt" and ico_path.exists():
        try:
            win.iconbitmap(default=str(ico_path))
        except Exception:
            if icon_photo is not None:
                try:
                    win.iconphoto(True, icon_photo)
                except Exception:
                    pass
    elif icon_photo is not None:
        try:
            win.iconphoto(True, icon_photo)
        except Exception:
            pass

    k1_init, k2_init = load_gemini_key_pair()
    k1_var = tk.StringVar(value=k1_init)
    k2_var = tk.StringVar(value=k2_init)
    status_var = tk.StringVar(value="")
    saved = False

    bg = "#0d1117"
    card_bg = "#161b22"
    input_bg = "#0b0f14"
    border_fg = "#30363d"
    fg_main = "#f0f6fc"
    fg_muted = "#8b949e"
    accent = "#2563eb"
    accent_hover = "#1d4ed8"
    btn_muted = "#21262d"

    container = tk.Frame(win, bg=bg, padx=24, pady=20)
    container.pack(fill="both", expand=True)

    # Header
    hdr = tk.Frame(container, bg=bg)
    hdr.pack(fill="x", pady=(0, 14))
    if icon_photo is not None:
        icon_lbl = tk.Label(hdr, image=icon_photo, bg=bg)
        icon_lbl.image = icon_photo
        icon_lbl.pack(side="left", padx=(0, 12))
    title_col = tk.Frame(hdr, bg=bg)
    title_col.pack(side="left", fill="x", expand=True)
    tk.Label(
        title_col,
        text="Welcome to Jarvis-Beta",
        bg=bg,
        fg=fg_main,
        font=("Segoe UI", 14, "bold"),
        anchor="w",
    ).pack(fill="x")
    tk.Label(
        title_col,
        text="Enter your two Gemini API keys to enable voice, vision, and planning.",
        bg=bg,
        fg=fg_muted,
        font=("Segoe UI", 9),
        anchor="w",
        wraplength=460,
        justify="left",
    ).pack(fill="x", pady=(2, 0))

    # Prominent one-time setup notice so users immediately see it only asks once
    notice = tk.Frame(container, bg="#0f2342", highlightbackground="#388bfd", highlightthickness=1, padx=14, pady=10)
    notice.pack(fill="x", pady=(0, 12))
    tk.Label(
        notice,
        text="ONE-TIME SETUP — FIRST RUN ONLY",
        bg="#0f2342",
        fg="#79c0ff",
        font=("Segoe UI", 11, "bold"),
        anchor="w",
    ).pack(fill="x")
    tk.Label(
        notice,
        text="You only need to enter these keys once. They are saved on your PC and you won't be asked again.",
        bg="#0f2342",
        fg="#dbeafe",
        font=("Segoe UI", 9),
        anchor="w",
        wraplength=480,
        justify="left",
    ).pack(fill="x", pady=(2, 0))

    if initial_error:
        alert = tk.Frame(container, bg="#2c1618", highlightbackground="#da3633", highlightthickness=1, padx=10, pady=8)
        alert.pack(fill="x", pady=(0, 12))
        tk.Label(
            alert,
            text=initial_error,
            bg="#2c1618",
            fg="#ffa198",
            font=("Segoe UI", 9),
            anchor="w",
            justify="left",
            wraplength=500,
        ).pack(fill="x")

    # Card with both API key fields
    card = tk.Frame(container, bg=card_bg, highlightbackground=border_fg, highlightthickness=1, padx=16, pady=14)
    card.pack(fill="x")

    def _add_key_field(label_text: str, hint_text: str, var: tk.StringVar, top_pad: int = 0) -> tk.Entry:
        tk.Label(
            card,
            text=label_text,
            bg=card_bg,
            fg=fg_main,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(top_pad, 1))
        tk.Label(
            card,
            text=hint_text,
            bg=card_bg,
            fg=fg_muted,
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(fill="x", pady=(0, 5))

        row = tk.Frame(card, bg=input_bg, highlightbackground=border_fg, highlightthickness=1)
        row.pack(fill="x")
        entry = tk.Entry(
            row,
            textvariable=var,
            show="•",
            bg=input_bg,
            fg=fg_main,
            insertbackground=fg_main,
            relief="flat",
            font=("Consolas", 10),
            width=38,
        )
        entry.pack(side="left", fill="x", expand=True, padx=(8, 4), pady=7)

        visible = {"on": False}

        def _toggle():
            visible["on"] = not visible["on"]
            entry.configure(show="" if visible["on"] else "•")
            toggle_btn.configure(text="Hide" if visible["on"] else "Show")

        toggle_btn = tk.Button(
            row,
            text="Show",
            command=_toggle,
            takefocus=0,
            bg=btn_muted,
            fg=fg_muted,
            activebackground="#30363d",
            activeforeground=fg_main,
            relief="flat",
            bd=0,
            padx=9,
            pady=4,
            font=("Segoe UI", 8),
            cursor="hand2",
        )
        toggle_btn.pack(side="right", padx=(0, 4), pady=3)
        return entry

    e1 = _add_key_field(
        "Gemini API Key 1 (Primary)",
        "Used for Gemini Live real-time voice & screen vision",
        k1_var,
        top_pad=0,
    )
    e2 = _add_key_field(
        "Gemini API Key 2 (Backup & Planner)",
        "Used for automatic Live failover and multi-step goal planning",
        k2_var,
        top_pad=12,
    )

    # Link to Google AI Studio
    link_row = tk.Frame(container, bg=bg)
    link_row.pack(fill="x", pady=(10, 4))
    link_lbl = tk.Label(
        link_row,
        text="Get API keys at Google AI Studio (aistudio.google.com/apikey) ↗",
        bg=bg,
        fg="#58a6ff",
        font=("Segoe UI", 8, "underline"),
        cursor="hand2",
        anchor="w",
    )
    link_lbl.pack(side="left")
    link_lbl.bind("<Button-1>", lambda _e: webbrowser.open(AI_STUDIO_URL))

    save_target = get_save_env_path()
    tk.Label(
        container,
        text=f"Saved locally to: {save_target}",
        bg=bg,
        fg=fg_muted,
        font=("Segoe UI", 8),
        anchor="w",
        wraplength=520,
        justify="left",
    ).pack(fill="x", pady=(2, 0))

    status_lbl = tk.Label(
        container,
        textvariable=status_var,
        bg=bg,
        fg="#f85149",
        font=("Segoe UI", 9),
        anchor="w",
        wraplength=520,
        justify="left",
    )
    status_lbl.pack(fill="x", pady=(6, 0))

    def _on_save(_event=None):
        nonlocal saved
        k1 = _clean_key(k1_var.get())
        k2 = _clean_key(k2_var.get())
        if not k1:
            status_var.set("Please enter Gemini API Key 1 (Primary) to continue.")
            e1.focus_set()
            return
        if not k2:
            proceed = messagebox.askyesno(
                "Second Gemini Key Empty",
                "Gemini API Key 2 (Backup & Planner) is blank.\n\n"
                "Providing two keys gives you automatic failover and dedicated planner quota.\n"
                "Continue with only one key?",
                parent=win,
            )
            if not proceed:
                e2.focus_set()
                return
        elif k1 == k2:
            proceed = messagebox.askyesno(
                "Duplicate Keys Entered",
                "Key 1 and Key 2 are identical.\n\n"
                "Using two separate keys enables real failover & quota separation.\n"
                "Save anyway?",
                parent=win,
            )
            if not proceed:
                e2.focus_set()
                return

        try:
            save_gemini_keys(k1, k2, target_path=save_target)
        except Exception as exc:
            status_var.set(f"Could not save keys: {exc}")
            return
        saved = True
        win.destroy()

    def _on_cancel(_event=None):
        nonlocal saved
        saved = False
        win.destroy()

    # Action buttons
    btn_row = tk.Frame(container, bg=bg)
    btn_row.pack(fill="x", pady=(10, 0))

    cancel_btn = tk.Button(
        btn_row,
        text="Cancel",
        command=_on_cancel,
        bg=btn_muted,
        fg=fg_main,
        activebackground="#30363d",
        activeforeground=fg_main,
        relief="flat",
        bd=0,
        padx=16,
        pady=7,
        font=("Segoe UI", 9),
        cursor="hand2",
    )
    cancel_btn.pack(side="right", padx=(8, 0))

    save_btn = tk.Button(
        btn_row,
        text="Save & Start Jarvis",
        command=_on_save,
        bg=accent,
        fg="#ffffff",
        activebackground=accent_hover,
        activeforeground="#ffffff",
        relief="flat",
        bd=0,
        padx=18,
        pady=7,
        font=("Segoe UI", 9, "bold"),
        cursor="hand2",
    )
    save_btn.pack(side="right")

    win.bind("<Return>", _on_save)
    win.bind("<Escape>", _on_cancel)
    win.protocol("WM_DELETE_WINDOW", _on_cancel)

    # Center cleanly on primary monitor after layout
    win.update_idletasks()
    if os.name == "nt" and ico_path.exists():
        _apply_win32_hd_icon(win, ico_path)
    req_w = max(460, win.winfo_reqwidth())
    req_h = win.winfo_reqheight()
    sw = win.winfo_screenwidth()
    sh = win.winfo_screenheight()
    pos_x = max(20, (sw - req_w) // 2)
    pos_y = max(20, (sh - req_h) // 2)
    win.geometry(f"{req_w}x{req_h}+{pos_x}+{pos_y}")

    if not owns_root:
        win.grab_set()
    win.attributes("-topmost", True)
    win.lift()
    win.focus_force()
    win.after(150, lambda: win.winfo_exists() and win.attributes("-topmost", False))
    if not k1_var.get().strip():
        e1.focus_set()
    elif not k2_var.get().strip():
        e2.focus_set()
    else:
        save_btn.focus_set()

    if owns_root:
        win.mainloop()
    else:
        win.wait_window()
    return saved


def ensure_api_keys(force: bool = False, inline_key: str = "") -> bool:
    """Ensure at least one Gemini API key is configured, showing the first-run setup UI if needed."""
    if not force and load_gemini_keys(inline_key=inline_key):
        return True
    return show_api_key_setup_dialog(force=True)


def show_about_dialog(parent: tk.Misc | None = None) -> None:
    """Show a compact dark About dialog."""
    _enable_dpi_awareness()
    owns_root = parent is None
    win = tk.Tk() if owns_root else tk.Toplevel(parent)
    win.title(f"About {APP_NAME}")
    win.configure(bg="#0d1117")
    win.resizable(False, False)

    ico_path = resource_path("jarvis_icon.ico")
    if os.name == "nt" and ico_path.exists():
        try:
            win.iconbitmap(default=str(ico_path))
        except Exception:
            pass

    bg = "#0d1117"
    card_bg = "#161b22"
    border_fg = "#30363d"
    fg_main = "#f0f6fc"
    fg_muted = "#8b949e"

    container = tk.Frame(win, bg=bg, padx=24, pady=20)
    container.pack(fill="both", expand=True)

    hdr = tk.Frame(container, bg=bg)
    hdr.pack(fill="x", pady=(0, 14))
    icon_photo = _load_dialog_icon(48)
    if icon_photo is not None:
        lbl = tk.Label(hdr, image=icon_photo, bg=bg)
        lbl.image = icon_photo
        lbl.pack(side="left", padx=(0, 12))
    tcol = tk.Frame(hdr, bg=bg)
    tcol.pack(side="left", fill="x", expand=True)
    tk.Label(tcol, text=APP_NAME, bg=bg, fg=fg_main, font=("Segoe UI", 14, "bold"), anchor="w").pack(fill="x")
    tk.Label(
        tcol,
        text="Desktop Gemini Live Voice & Vision Assistant",
        bg=bg,
        fg=fg_muted,
        font=("Segoe UI", 9),
        anchor="w",
    ).pack(fill="x", pady=(2, 0))

    card = tk.Frame(container, bg=card_bg, highlightbackground=border_fg, highlightthickness=1, padx=16, pady=12)
    card.pack(fill="x")

    info_rows = [
        ("Voice & Vision", "Real-time Gemini Live voice assistant with live screen vision."),
        ("Windows Control", "UI Automation, built-in Windows OCR, and Set-of-Marks targeting."),
        ("Quick Controls", "Hover the mascot for Mic, Speaker, Live Screen, and Close. Drag to move."),
        ("Safety Exit", "Slam mouse to the top-left corner or say 'Quit Jarvis' anytime."),
    ]
    for idx, (heading, desc) in enumerate(info_rows):
        tk.Label(
            card,
            text=heading,
            bg=card_bg,
            fg=fg_main,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0 if idx == 0 else 8, 1))
        tk.Label(
            card,
            text=desc,
            bg=card_bg,
            fg=fg_muted,
            font=("Segoe UI", 8),
            anchor="w",
            wraplength=420,
            justify="left",
        ).pack(fill="x")

    tk.Label(
        container,
        text=f"Config: {get_save_env_path()}",
        bg=bg,
        fg=fg_muted,
        font=("Segoe UI", 8),
        anchor="w",
        wraplength=440,
        justify="left",
    ).pack(fill="x", pady=(10, 0))

    btn_row = tk.Frame(container, bg=bg)
    btn_row.pack(fill="x", pady=(12, 0))
    close_btn = tk.Button(
        btn_row,
        text="Close",
        command=win.destroy,
        bg="#2563eb",
        fg="#ffffff",
        activebackground="#1d4ed8",
        activeforeground="#ffffff",
        relief="flat",
        bd=0,
        padx=18,
        pady=6,
        font=("Segoe UI", 9, "bold"),
        cursor="hand2",
    )
    close_btn.pack(side="right")

    win.bind("<Return>", lambda _e: win.destroy())
    win.bind("<Escape>", lambda _e: win.destroy())
    win.protocol("WM_DELETE_WINDOW", win.destroy)

    win.update_idletasks()
    if os.name == "nt" and ico_path.exists():
        _apply_win32_hd_icon(win, ico_path)
    req_w = max(380, win.winfo_reqwidth())
    req_h = win.winfo_reqheight()
    pos_x = max(20, (win.winfo_screenwidth() - req_w) // 2)
    pos_y = max(20, (win.winfo_screenheight() - req_h) // 2)
    win.geometry(f"{req_w}x{req_h}+{pos_x}+{pos_y}")

    if not owns_root:
        win.grab_set()
    win.attributes("-topmost", True)
    win.lift()
    win.focus_force()
    win.after(150, lambda: win.winfo_exists() and win.attributes("-topmost", False))
    close_btn.focus_set()

    if owns_root:
        win.mainloop()
    else:
        win.wait_window()
