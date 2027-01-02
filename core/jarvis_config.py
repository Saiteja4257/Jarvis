"""Portable configuration, logging, resource paths, and first-run API key setup UI for Jarvis-Beta."""

from __future__ import annotations

import ctypes
import json
import os
import pathlib
import sys
import threading
import tkinter as tk
from tkinter import messagebox
import urllib.error
import urllib.request
import webbrowser

APP_NAME = "Jarvis-Beta"
PLACEHOLDER_KEY = "PASTE_YOUR_GEMINI_API_KEY_HERE"
AI_STUDIO_URL = "https://aistudio.google.com/apikey"
GROQ_CONSOLE_URL = "https://console.groq.com/keys"
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1"
GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"


_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


class ApiKeyAuthError(RuntimeError):
    """Raised when Gemini rejects all configured API keys."""


def is_frozen() -> bool:
    """Return True when running inside a packaged executable (PyInstaller/frozen)."""
    return bool(getattr(sys, "frozen", False))


def resource_path(filename: str) -> pathlib.Path:
    """Resolve a bundled read-only asset or core module path across source runs and PyInstaller builds."""
    rel = str(filename or "").replace("\\", "/").lstrip("/")
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        meipass = pathlib.Path(sys._MEIPASS)
        for sub in (rel, f"assets/{rel}", f"core/{rel}", f"ui/{rel}"):
            candidate = meipass / sub
            if candidate.exists():
                return candidate
        return meipass / rel
    if is_frozen():
        exe_dir = pathlib.Path(sys.executable).resolve().parent
        for sub in (rel, f"assets/{rel}", f"core/{rel}", f"ui/{rel}"):
            exe_candidate = exe_dir / sub
            if exe_candidate.exists():
                return exe_candidate
    for sub in (rel, f"assets/{rel}", f"core/{rel}", f"ui/{rel}"):
        repo_candidate = _REPO_ROOT / sub
        if repo_candidate.exists():
            return repo_candidate
    return _REPO_ROOT / rel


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


def _frozen_workspace_dir() -> pathlib.Path | None:
    """Return repo root when running frozen from <repo>\\dist so dev .env stays identical to desktop_jarvis.py."""
    if not is_frozen():
        return None
    try:
        exe_dir = pathlib.Path(sys.executable).resolve().parent
        if (
            exe_dir.name.lower() == "dist"
            and (exe_dir.parent / "desktop_jarvis.py").exists()
            and (exe_dir.parent / ".env").exists()
        ):
            return exe_dir.parent
    except OSError:
        pass
    return None


def get_save_env_path() -> pathlib.Path:
    """Choose the target .env path when saving keys from the setup UI."""
    ws_dir = _frozen_workspace_dir()
    if ws_dir is not None and os.access(ws_dir, os.W_OK):
        return ws_dir / ".env"
    if is_frozen():
        return get_user_env_path()
    repo_env = _REPO_ROOT / ".env"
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
        paths.append(pathlib.Path(sys.executable).resolve().parent / ".env")
        ws_dir = _frozen_workspace_dir()
        if ws_dir is not None:
            paths.append(ws_dir / ".env")
        paths.append(get_user_env_path())
    else:
        base_dir = _REPO_ROOT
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
    "FOLDER_QA_PROVIDER": "",
    "SMART_WRITER_PROVIDER": "auto",
    "MEMORY_GRAPH_PROVIDER": "auto",
    "DOC_MAKER_PROVIDER": "auto",
    "DOC_MAKER_GEMINI_MODEL": "gemini-3.5-flash-lite,gemini-3.5-flash",
    "DOC_MAKER_GROQ_MODEL": "openai/gpt-oss-120b,openai/gpt-oss-20b",
    "OFFLINE_VOICE": "1",
    "HAND_GESTURES": "0",
    "HAND_GESTURE_MUTE_TARGET": "system",
    "GROQ_CODE_MODEL": "llama-3.3-70b-versatile",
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


def set_env_setting(key: str, value: str | None, target_path: pathlib.Path | None = None) -> pathlib.Path:
    """Update a single key cleanly inside .env (or remove when value is None) and sync os.environ."""
    k = str(key or "").strip()
    if not k:
        raise ValueError("Environment key cannot be empty.")
    dest = target_path or get_save_env_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    clean_v = _clean_key(str(value or "")) if value is not None else ""
    existing_lines: list[str] = []
    if dest.exists():
        try:
            existing_lines = dest.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            existing_lines = []
    kept: list[str] = []
    replaced = False
    for raw_line in existing_lines:
        stripped = raw_line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            if stripped.split("=", 1)[0].strip() == k:
                if clean_v:
                    kept.append(f"{k}={clean_v}")
                replaced = True
                continue
        kept.append(raw_line)
    if not replaced and clean_v:
        kept.append(f"{k}={clean_v}")
    dest.write_text("\n".join(kept).rstrip() + "\n", encoding="utf-8")
    if clean_v:
        os.environ[k] = clean_v
        _ENV_FILE_SNAPSHOT[k] = clean_v
    else:
        os.environ.pop(k, None)
        _ENV_FILE_SNAPSHOT.pop(k, None)
    return dest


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


def _load_key_pair_for(primary_keys: tuple[str, ...], secondary_keys: tuple[str, ...], inline_key: str = "") -> tuple[str, str]:
    """Return (primary_key, secondary_key) from .env files then environment variables."""
    primary = _clean_key(inline_key)
    secondary = ""
    for env_path in get_env_search_paths():
        env_map = read_env_file(env_path)
        if not primary:
            for k in primary_keys:
                primary = _clean_key(env_map.get(k, ""))
                if primary:
                    break
        if not secondary:
            for k in secondary_keys:
                secondary = _clean_key(env_map.get(k, ""))
                if secondary:
                    break
    if not primary:
        for k in primary_keys:
            primary = _clean_key(os.getenv(k, ""))
            if primary:
                break
    if not secondary:
        for k in secondary_keys:
            secondary = _clean_key(os.getenv(k, ""))
            if secondary:
                break
    return primary, secondary


def load_gemini_key_pair(inline_key: str = "") -> tuple[str, str]:
    """Return (primary_key, secondary_key) for pre-filling the setup UI."""
    return _load_key_pair_for(("GEMINI_API_KEY", "GOOGLE_API_KEY"), ("GEMINI_API_KEY_2",), inline_key=inline_key)


def load_groq_key_pair(inline_key: str = "") -> tuple[str, str]:
    """Return (primary_groq_key, secondary_groq_key) for pre-filling the setup UI."""
    return _load_key_pair_for(("GROQ_API_KEY",), ("GROQ_API_KEY_2",), inline_key=inline_key)


FEATURE_ROUTING_KEYS: tuple[str, ...] = (
    "WA_REPLY_PROVIDER",
    "WA_EXTRACT_PROVIDER",
    "VISUAL_MONITOR_PROVIDER",
    "SCREEN_RECALL_PROVIDER",
    "DISK_IMAGE_PROVIDER",
    "FOLDER_QA_PROVIDER",
    "SMART_WRITER_PROVIDER",
    "DOC_MAKER_PROVIDER",
)


def load_setup_routing_settings() -> dict[str, str]:
    """Return current master and per-feature provider toggles resolved from .env/environ."""
    return {
        "SCREEN_XRAY_PROVIDER": (get_env_setting("SCREEN_XRAY_PROVIDER", "auto") or "auto").strip().lower(),
        "LLM_HELPER_PROVIDER": (get_env_setting("LLM_HELPER_PROVIDER", "gemini") or "gemini").strip().lower(),
        **{k: (get_env_setting(k, "") or "").strip().lower() for k in FEATURE_ROUTING_KEYS},
    }


def save_api_setup(
    gemini_primary: str,
    gemini_secondary: str = "",
    groq_primary: str | None = None,
    groq_secondary: str | None = None,
    routing_updates: dict[str, str] | None = None,
    target_path: pathlib.Path | None = None,
) -> pathlib.Path:
    """Persist Gemini keys and optional Groq/routing settings to .env and sync os.environ."""
    g1 = _clean_key(gemini_primary)
    g2 = _clean_key(gemini_secondary)
    if not g1:
        raise ValueError("Primary Gemini API key cannot be empty.")

    dest = target_path or get_save_env_path()
    dest.parent.mkdir(parents=True, exist_ok=True)

    updates: dict[str, str | None] = {
        "GEMINI_API_KEY": g1,
        "GEMINI_API_KEY_2": g2 if g2 else None,
    }
    if groq_primary is not None:
        q1 = _clean_key(groq_primary)
        updates["GROQ_API_KEY"] = q1 if q1 else None
    if groq_secondary is not None:
        q2 = _clean_key(groq_secondary)
        updates["GROQ_API_KEY_2"] = q2 if q2 else None
    if routing_updates:
        for rk, rv in routing_updates.items():
            clean_rv = _clean_key(str(rv or "")).lower()
            if rk in ("SCREEN_XRAY_PROVIDER", "LLM_HELPER_PROVIDER"):
                if clean_rv in ("auto", "groq", "gemini"):
                    updates[rk] = clean_rv
            elif rk in FEATURE_ROUTING_KEYS:
                updates[rk] = clean_rv if clean_rv in ("auto", "groq", "gemini") else None

    existing_lines: list[str] = []
    if dest.exists():
        try:
            existing_lines = dest.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            existing_lines = []

    kept_lines: list[str] = []
    managed_order = (
        "GEMINI_API_KEY",
        "GEMINI_API_KEY_2",
        "GROQ_API_KEY",
        "GROQ_API_KEY_2",
        "SCREEN_XRAY_PROVIDER",
        "LLM_HELPER_PROVIDER",
        *FEATURE_ROUTING_KEYS,
    )
    in_place: set[str] = set()
    for raw_line in existing_lines:
        stripped = raw_line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key_name = stripped.split("=", 1)[0].strip()
            if key_name in updates:
                new_val = updates[key_name]
                if new_val:
                    kept_lines.append(f"{key_name}={new_val}")
                    in_place.add(key_name)
                continue
        kept_lines.append(raw_line)

    prepend_lines: list[str] = []
    append_lines: list[str] = []
    for k in managed_order:
        if k in updates and k not in in_place and updates[k]:
            line = f"{k}={updates[k]}"
            if k.startswith("GEMINI_API_KEY") or k.startswith("GROQ_API_KEY"):
                prepend_lines.append(line)
            else:
                append_lines.append(line)

    all_lines = prepend_lines + kept_lines + append_lines
    dest.write_text("\n".join(all_lines).rstrip() + "\n", encoding="utf-8")

    for k, val in updates.items():
        if val:
            os.environ[k] = val
            _ENV_FILE_SNAPSHOT[k] = val
        else:
            os.environ.pop(k, None)
            _ENV_FILE_SNAPSHOT.pop(k, None)
    return dest


def save_gemini_keys(primary_key: str, secondary_key: str = "", target_path: pathlib.Path | None = None) -> pathlib.Path:
    """Persist GEMINI_API_KEY and optional GEMINI_API_KEY_2 to .env and sync os.environ."""
    return save_api_setup(primary_key, secondary_key, target_path=target_path)


def probe_gemini_key(api_key: str, timeout: float = 4.0) -> tuple[bool, str]:
    """Run a lightweight zero-token GET check against Gemini API for setup diagnostics."""
    k = _clean_key(api_key)
    if not k:
        return False, "Not configured"
    req = urllib.request.Request(
        f"{GEMINI_MODELS_URL}&key={k}",
        headers={"Accept": "application/json", "User-Agent": f"{APP_NAME}/1.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if 200 <= getattr(resp, "status", 200) < 300:
                return True, "Connected (Gemini API ready)"
            return False, f"Unexpected status HTTP {getattr(resp, 'status', '?')}"
    except urllib.error.HTTPError as e:
        return False, f"Rejected by Gemini (HTTP {e.code})"
    except Exception as exc:
        return False, f"Connection error ({type(exc).__name__})"


def probe_groq_key(api_key: str, timeout: float = 4.0) -> tuple[bool, str]:
    """Run a lightweight zero-token GET check against Groq API for setup diagnostics."""
    k = _clean_key(api_key)
    if not k:
        return False, "Not configured"
    req = urllib.request.Request(
        GROQ_MODELS_URL,
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {k}",
            "User-Agent": f"{APP_NAME}/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if 200 <= getattr(resp, "status", 200) < 300:
                return True, "Connected (Groq API ready)"
            return False, f"Unexpected status HTTP {getattr(resp, 'status', '?')}"
    except urllib.error.HTTPError as e:
        return False, f"Rejected by Groq (HTTP {e.code})"
    except Exception as exc:
        return False, f"Connection error ({type(exc).__name__})"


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


def _apply_win32_dark_chrome(
    win: tk.Misc,
    caption_bgr: int = 0x00212121,
    text_bgr: int = 0x00F6F6F6,
    border_bgr: int = 0x00343232,
) -> None:
    """Apply Menu Desktop dark DWM frame styling (#212121 titlebar, rounded frame, taskbar entry)."""
    if os.name != "nt":
        return
    try:
        win.update_idletasks()
        u32 = ctypes.windll.user32
        dwm = ctypes.windll.dwmapi
        hwnd = int(u32.GetParent(win.winfo_id()) or win.winfo_id())
        GWL_EXSTYLE = -20
        ex = int(u32.GetWindowLongW(hwnd, GWL_EXSTYLE))
        new_ex = (ex | 0x00040000) & (~0x00000080)  # WS_EX_APPWINDOW & ~WS_EX_TOOLWINDOW
        if new_ex != ex:
            u32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_ex)
        for attr, val in (
            (20, 1),          # DWMWA_USE_IMMERSIVE_DARK_MODE
            (19, 1),          # Win10 dark fallback
            (33, 2),          # DWMWCP_ROUND
            (34, border_bgr), # DWMWA_BORDER_COLOR
            (35, caption_bgr),# DWMWA_CAPTION_COLOR (#212121)
            (36, text_bgr),   # DWMWA_TEXT_COLOR (#f6f6f6)
        ):
            try:
                cv = ctypes.c_int(val)
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(cv), ctypes.sizeof(cv))
            except Exception:
                pass
        u32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0023)
    except Exception:
        pass


_SETUP_UI: dict[str, str] = {
    "bg_win": "#212121",
    "bg_side": "#171717",
    "bg_card": "#28282d",
    "bg_inset": "#1e1e22",
    "bg_input": "#1a1a1e",
    "bg_pill": "#303035",
    "bg_pill_hover": "#3d3d45",
    "bg_nav_hover": "#242429",
    "border_hair": "#323237",
    "border_card": "#3c3c42",
    "border_strong": "#585862",
    "fg_main": "#f6f6f8",
    "fg_sec": "#ceced6",
    "fg_muted": "#a2a2ac",
    "btn_primary": "#f4f4f6",
    "btn_primary_hover": "#ffffff",
    "btn_primary_fg": "#0f0f0f",
    "blue": "#60a5fa",
    "blue_bg": "#1e2e48",
    "blue_bdr": "#3b62a0",
    "violet": "#a78bfa",
    "violet_bg": "#2d2444",
    "violet_bdr": "#604a96",
    "emerald": "#34d399",
    "emerald_bg": "#16342a",
    "emerald_bdr": "#2a7658",
    "amber": "#fbbf24",
    "amber_bg": "#382a14",
    "amber_bdr": "#8a621c",
    "red": "#f87171",
    "red_bg": "#2c1618",
    "red_bdr": "#da3633",
}


def _load_dialog_icon(size: int = 44, orb: bool = False):
    """Load an optional mascot ImageTk icon (optionally circular orb badge for Setup UI)."""
    try:
        from PIL import Image, ImageDraw, ImageTk
    except Exception:
        return None
    if orb:
        png_path = resource_path("assets/Curled Ultramarine Ribbon Mascot.png")
        src_path = png_path if png_path.exists() else resource_path("assets/jarvis_icon.ico")
        if src_path.exists():
            try:
                with Image.open(src_path) as img:
                    s = max(size * 2, 64)
                    bg = Image.new("RGBA", (s, s), (24, 34, 62, 255))
                    fg = img.convert("RGBA").resize((s, s), Image.Resampling.LANCZOS)
                    bg.alpha_composite(fg)
                    mask = Image.new("L", (s, s), 0)
                    ImageDraw.Draw(mask).ellipse((0, 0, s - 1, s - 1), fill=255)
                    out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
                    out.paste(bg, (0, 0), mask)
                    ImageDraw.Draw(out).ellipse((0, 0, s - 1, s - 1), outline=(92, 128, 210, 225), width=max(2, s // 22))
                    return ImageTk.PhotoImage(out.resize((size, size), Image.Resampling.LANCZOS))
            except Exception:
                pass
    for fname in ("assets/jarvis_icon.ico", "assets/Curled Ultramarine Ribbon Mascot.png"):
        fpath = resource_path(fname)
        if fpath.exists():
            try:
                with Image.open(fpath) as img:
                    thumb = img.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
                    return ImageTk.PhotoImage(thumb)
            except Exception:
                pass
    return None


def _hex_to_rgba(color_hex: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = color_hex.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha


def _make_rrect_photo(
    cache: dict,
    w: int,
    h: int,
    rad: int,
    fill_hex: str,
    border_hex: str | None = None,
    bg_hex: str = "#212121",
):
    """Render a 2x-supersampled anti-aliased rounded rectangle ImageTk image (cached on dialog)."""
    if w <= 2 or h <= 2:
        return None
    key = (w, h, rad, fill_hex, border_hex, bg_hex)
    if key in cache:
        return cache[key]
    try:
        from PIL import Image, ImageDraw, ImageTk
    except Exception:
        return None
    s = 2
    img = Image.new("RGBA", (w * s, h * s), _hex_to_rgba(bg_hex, 255))
    drw = ImageDraw.Draw(img)
    r = max(2, min(rad, min(w, h) // 2)) * s
    drw.rounded_rectangle(
        (0, 0, w * s - 1, h * s - 1),
        radius=r,
        fill=_hex_to_rgba(fill_hex, 255),
        outline=_hex_to_rgba(border_hex, 255) if border_hex else None,
        width=s if border_hex else 0,
    )
    photo = ImageTk.PhotoImage(img.resize((w, h), Image.Resampling.LANCZOS))
    cache[key] = photo
    return photo


def show_api_key_setup_dialog(
    parent: tk.Misc | None = None,
    force: bool = False,
    initial_error: str = "",
) -> bool:
    """Display the Menu-matched Split Sidebar Workspace first-run UI for Gemini & Groq setup.

    Returns True when valid keys are saved or already configured; False if cancelled.
    """
    existing_keys = load_gemini_keys()
    if not force and existing_keys:
        return True

    _enable_dpi_awareness()
    owns_root = parent is None
    win = tk.Tk() if owns_root else tk.Toplevel(parent)
    win.title(f"{APP_NAME} — First-Time Setup")
    C = _SETUP_UI
    win.configure(bg=C["bg_win"])
    win.resizable(True, True)

    try:
        dpi = float(win.winfo_fpixels("1i"))
    except Exception:
        dpi = 96.0
    ui_scale = max(1.0, min(2.0, dpi / 96.0))

    def px(val: float) -> int:
        return max(1, round(val * ui_scale))

    win.minsize(px(740), px(510))

    orb_photo = _load_dialog_icon(px(40), orb=True)
    ico_photo = _load_dialog_icon(44, orb=False)
    ico_path = resource_path("assets/jarvis_icon.ico")
    if os.name == "nt" and ico_path.exists():
        try:
            win.iconbitmap(default=str(ico_path))
        except Exception:
            if ico_photo is not None:
                try:
                    win.iconphoto(True, ico_photo)
                except Exception:
                    pass
    elif ico_photo is not None:
        try:
            win.iconphoto(True, ico_photo)
        except Exception:
            pass

    g1_init, g2_init = load_gemini_key_pair()
    q1_init, q2_init = load_groq_key_pair()
    routing_init = load_setup_routing_settings()

    g1_var = tk.StringVar(value=g1_init)
    g2_var = tk.StringVar(value=g2_init)
    q1_var = tk.StringVar(value=q1_init)
    q2_var = tk.StringVar(value=q2_init)

    routing_vars: dict[str, tk.StringVar] = {
        "SCREEN_XRAY_PROVIDER": tk.StringVar(value=routing_init.get("SCREEN_XRAY_PROVIDER", "auto")),
        "LLM_HELPER_PROVIDER": tk.StringVar(value=routing_init.get("LLM_HELPER_PROVIDER", "gemini")),
        **{k: tk.StringVar(value=routing_init.get(k, "")) for k in FEATURE_ROUTING_KEYS},
    }

    status_var = tk.StringVar(value="")
    img_cache: dict = {}
    saved = False
    testing_state = {"running": False}
    diag_state: dict[str, tuple[str, str]] = {
        "g1": ("pending", "Not tested yet — click Test Keys below."),
        "g2": ("pending", "Not configured." if not g2_init else "Not tested yet."),
        "q1": ("pending", "Optional — add a Groq key for <1s Screen X-Ray." if not q1_init else "Not tested yet."),
        "q2": ("pending", "Optional backup Groq key." if not q2_init else "Not tested yet."),
    }

    from tkinter import font as tkfont

    def _measure_txt(text: str, size_pt: int, bold: bool = False, mono: bool = False) -> tuple[int, int]:
        fam = "Consolas" if mono else "Segoe UI"
        f_obj = tkfont.Font(family=fam, size=size_pt, weight="bold" if bold else "normal")
        return max(1, f_obj.measure(text)), max(1, f_obj.metrics("linespace"))

    class _RoundedContainer(tk.Canvas):
        def __init__(self, master, *, radius: int = 12, fill: str = C["bg_card"], border: str | None = C["border_card"], outer_bg: str = C["bg_win"], pad_x: int = 16, pad_y: int = 14):
            super().__init__(master, bg=outer_bg, highlightthickness=0, bd=0)
            self._rad = px(radius)
            self._fill = fill
            self._border = border
            self._outer_bg = outer_bg
            self._px = px(pad_x)
            self._py = px(pad_y)
            self.body = tk.Frame(self, bg=fill)
            self._win_id = self.create_window(self._px, self._py, window=self.body, anchor="nw")
            self._img_id = None
            self._last_sz = (0, 0)
            self._draw_scheduled = False
            self.bind("<Configure>", self._on_resize)
            self.body.bind("<Configure>", self._on_body_resize)

        def set_style(self, *, fill: str | None = None, border: str | None = None) -> None:
            if fill is not None:
                self._fill = fill
                self.body.configure(bg=fill)
            self._border = border
            self._last_sz = (0, 0)
            self._redraw()

        def _on_body_resize(self, _e=None) -> None:
            req_h = max(20, self.body.winfo_reqheight() + self._py * 2)
            cur_h = int(float(self.cget("height") or 0))
            if abs(cur_h - req_h) >= 1:
                self.configure(height=req_h)
            if not self._draw_scheduled:
                self._draw_scheduled = True
                self.after_idle(self._redraw)

        def _on_resize(self, _e=None) -> None:
            w = max(20, self.winfo_width())
            inner_w = max(10, w - self._px * 2)
            if int(float(self.itemcget(self._win_id, "width") or 0)) != inner_w:
                self.itemconfigure(self._win_id, width=inner_w)
            if not self._draw_scheduled:
                self._draw_scheduled = True
                self.after_idle(self._redraw)

        def _redraw(self) -> None:
            self._draw_scheduled = False
            if not self.winfo_exists():
                return
            w = max(20, self.winfo_width())
            h = max(20, self.body.winfo_reqheight() + self._py * 2)
            if (w, h) == self._last_sz and self._img_id is not None:
                return
            self._last_sz = (w, h)
            photo = _make_rrect_photo(img_cache, w, h, self._rad, self._fill, self._border, self._outer_bg)
            if photo is not None:
                if self._img_id is None:
                    self._img_id = self.create_image(0, 0, anchor="nw", image=photo)
                    self.tag_lower(self._img_id)
                else:
                    self.itemconfigure(self._img_id, image=photo)
                self._photo_ref = photo
            else:
                self.configure(bg=self._fill, highlightbackground=self._border or self._fill, highlightthickness=1 if self._border else 0)

    def _make_badge_label(parent_w, text: str, fg_hex: str, bg_hex: str, bdr_hex: str, outer_bg: str, size_pt: int = 8) -> tk.Canvas:
        tw, th = _measure_txt(text, size_pt, bold=True)
        bw = tw + px(16)
        bh = max(px(20), th + px(5))
        c = tk.Canvas(parent_w, width=bw, height=bh, bg=outer_bg, highlightthickness=0, bd=0)
        ph = _make_rrect_photo(img_cache, bw, bh, bh // 2, bg_hex, bdr_hex, outer_bg)
        if ph is not None:
            c.create_image(0, 0, anchor="nw", image=ph)
            c._ph = ph
        else:
            c.configure(bg=bg_hex, highlightbackground=bdr_hex, highlightthickness=1)
        c.create_text(bw // 2, bh // 2, text=text, fill=fg_hex, font=("Segoe UI", size_pt, "bold"), anchor="center")
        return c

    class _PillBtn(tk.Canvas):
        def __init__(
            self,
            master,
            text: str,
            command,
            *,
            outer_bg: str = C["bg_win"],
            fill: str = C["bg_pill"],
            hover_fill: str = C["bg_pill_hover"],
            border: str | None = C["border_strong"],
            fg: str = C["fg_main"],
            size_pt: int = 9,
            bold: bool = True,
            pad_x: int = 16,
            height_px: int = 34,
            radius: int = 8,
            min_w: int = 0,
        ):
            tw, _ = _measure_txt(text, size_pt, bold=bold)
            bw = max(px(min_w), tw + px(pad_x * 2))
            bh = px(height_px)
            super().__init__(master, width=bw, height=bh, bg=outer_bg, highlightthickness=0, bd=0, cursor="hand2")
            self._cmd = command
            self._text = text
            self._bw = bw
            self._bh = bh
            self._rad = px(radius)
            self._outer_bg = outer_bg
            self._fill = fill
            self._hover_fill = hover_fill
            self._border = border
            self._fg = fg
            self._font = ("Segoe UI", size_pt, "bold" if bold else "normal")
            self._hover = False
            self._img_id = None
            self._txt_id = None
            self._draw()
            self.bind("<Enter>", lambda _e: self._set_hover(True))
            self.bind("<Leave>", lambda _e: self._set_hover(False))
            self.bind("<Button-1>", self._on_click)

        def set_colors(self, *, fill: str, hover_fill: str, border: str | None, fg: str) -> None:
            self._fill = fill
            self._hover_fill = hover_fill
            self._border = border
            self._fg = fg
            self._draw()

        def set_text(self, text: str) -> None:
            self._text = text
            self._draw()

        def _set_hover(self, on: bool) -> None:
            if self._hover != on:
                self._hover = on
                self._draw()

        def _on_click(self, _e=None) -> None:
            if callable(self._cmd):
                self._cmd()

        def _draw(self) -> None:
            cur_fill = self._hover_fill if self._hover else self._fill
            ph = _make_rrect_photo(img_cache, self._bw, self._bh, self._rad, cur_fill, self._border, self._outer_bg)
            if ph is not None:
                if self._img_id is None:
                    self._img_id = self.create_image(0, 0, anchor="nw", image=ph)
                else:
                    self.itemconfigure(self._img_id, image=ph)
                self._ph = ph
            else:
                self.configure(bg=cur_fill)
            if self._txt_id is None:
                self._txt_id = self.create_text(self._bw // 2, self._bh // 2, text=self._text, fill=self._fg, font=self._font, anchor="center")
            else:
                self.itemconfigure(self._txt_id, text=self._text, fill=self._fg)

    # Outer split shell (#171717 sidebar | 1px divider | #212121 main canvas)
    shell = tk.Frame(win, bg=C["bg_win"])
    shell.pack(fill="both", expand=True)

    sidebar = tk.Frame(shell, bg=C["bg_side"], width=px(228))
    sidebar.pack(side="left", fill="y")
    sidebar.pack_propagate(False)

    tk.Frame(shell, bg=C["border_hair"], width=1).pack(side="left", fill="y")

    right_col = tk.Frame(shell, bg=C["bg_win"])
    right_col.pack(side="left", fill="both", expand=True)

    # --- Sidebar Content ---
    side_hdr = tk.Frame(sidebar, bg=C["bg_side"], padx=px(16), pady=px(18))
    side_hdr.pack(fill="x")
    if orb_photo is not None:
        orb_lbl = tk.Label(side_hdr, image=orb_photo, bg=C["bg_side"])
        orb_lbl.image = orb_photo
        orb_lbl.pack(side="left", padx=(0, px(10)))
    brand_col = tk.Frame(side_hdr, bg=C["bg_side"])
    brand_col.pack(side="left", fill="x", expand=True)
    tk.Label(brand_col, text="Jarvis-Beta", bg=C["bg_side"], fg=C["fg_main"], font=("Segoe UI", 12, "bold"), anchor="w").pack(fill="x")
    tk.Label(brand_col, text="First-Time Setup", bg=C["bg_side"], fg=C["fg_muted"], font=("Segoe UI", 8), anchor="w").pack(fill="x")

    nav_wrap = tk.Frame(sidebar, bg=C["bg_side"], padx=px(12))
    nav_wrap.pack(fill="x", pady=(px(4), 0))

    nav_items_spec = (
        ("keys", "API Keys", "Gemini + Groq", C["blue"]),
        ("routing", "AI Routing", "Auto speed/quota", C["violet"]),
        ("diag", "Diagnostics", "Verify connection", C["emerald"]),
    )
    active_tab = {"id": "keys"}
    nav_widgets: dict[str, tuple[tk.Canvas, dict]] = {}

    def _draw_nav_row(tid: str) -> None:
        c, meta = nav_widgets[tid]
        is_act = (active_tab["id"] == tid)
        is_hov = meta["hover"]
        bw, bh = meta["w"], meta["h"]
        fill = C["bg_pill"] if is_act else (C["bg_nav_hover"] if is_hov else C["bg_side"])
        bdr = C["border_card"] if is_act else None
        c.delete("all")
        ph = _make_rrect_photo(img_cache, bw, bh, px(9), fill, bdr, C["bg_side"])
        if ph is not None:
            c.create_image(0, 0, anchor="nw", image=ph)
            c._ph = ph
        dr = px(4)
        dx, dy = px(14), bh // 2
        c.create_oval(dx - dr, dy - dr, dx + dr, dy + dr, fill=meta["dot"], outline="")
        c.create_text(px(28), px(15), text=meta["title"], fill=C["fg_main"] if is_act else C["fg_sec"], font=("Segoe UI", 9, "bold" if is_act else "normal"), anchor="w")
        c.create_text(px(28), px(31), text=meta["sub"], fill=C["fg_muted"], font=("Segoe UI", 8), anchor="w")

    tab_frames: dict[str, tk.Frame] = {}
    hero_titles = {
        "keys": ("Connect Your AI Providers", "Saved securely on your PC — runs once cleanly."),
        "routing": ("Hybrid AI Routing", "Choose when Jarvis prefers Groq speed (<1s) vs. Gemini."),
        "diag": ("Connection Diagnostics", "Verify Gemini and Groq API keys with zero-token health checks."),
    }
    hero_title_var = tk.StringVar(value=hero_titles["keys"][0])
    hero_sub_var = tk.StringVar(value=hero_titles["keys"][1])

    def _switch_tab(tid: str) -> None:
        if tid not in tab_frames:
            return
        active_tab["id"] = tid
        for k_id in nav_widgets:
            _draw_nav_row(k_id)
        for k_id, fr in tab_frames.items():
            if k_id == tid:
                fr.pack(fill="both", expand=True)
            else:
                fr.pack_forget()
        hero_title_var.set(hero_titles[tid][0])
        hero_sub_var.set(hero_titles[tid][1])
        body_canvas.yview_moveto(0.0)
        body_canvas.after_idle(_sync_scroll_region)

    nav_w_px = px(204)
    nav_h_px = px(46)
    for tid, t_title, t_sub, t_dot in nav_items_spec:
        nc = tk.Canvas(nav_wrap, width=nav_w_px, height=nav_h_px, bg=C["bg_side"], highlightthickness=0, bd=0, cursor="hand2")
        nc.pack(pady=(0, px(4)))
        nav_widgets[tid] = (nc, {"title": t_title, "sub": t_sub, "dot": t_dot, "w": nav_w_px, "h": nav_h_px, "hover": False})
        _draw_nav_row(tid)
        nc.bind("<Enter>", lambda _e, t=tid: (nav_widgets[t][1].__setitem__("hover", True), _draw_nav_row(t)))
        nc.bind("<Leave>", lambda _e, t=tid: (nav_widgets[t][1].__setitem__("hover", False), _draw_nav_row(t)))
        nc.bind("<Button-1>", lambda _e, t=tid: _switch_tab(t))

    # Bottom Sidebar SETUP STATUS Card
    status_box_wrap = tk.Frame(sidebar, bg=C["bg_side"], padx=px(12), pady=px(14))
    status_box_wrap.pack(side="bottom", fill="x")
    side_status_card = _RoundedContainer(status_box_wrap, radius=10, fill=C["bg_inset"], border=C["border_hair"], outer_bg=C["bg_side"], pad_x=12, pad_y=11)
    side_status_card.pack(fill="x")
    tk.Label(side_status_card.body, text="SETUP STATUS", bg=C["bg_inset"], fg=C["fg_muted"], font=("Segoe UI", 8, "bold"), anchor="w").pack(fill="x", pady=(0, px(6)))

    side_dot_rows: dict[str, tuple[tk.Canvas, tk.Label, str]] = {}
    for s_key, s_title, init_msg in (
        ("g1", "Gemini Primary", "Required"),
        ("g2", "Gemini Backup", "Recommended"),
        ("q1", "Groq Key", "Optional • Speed"),
    ):
        row_f = tk.Frame(side_status_card.body, bg=C["bg_inset"])
        row_f.pack(fill="x", pady=(0, px(5)))
        dot_c = tk.Canvas(row_f, width=px(10), height=px(14), bg=C["bg_inset"], highlightthickness=0, bd=0)
        dot_c.pack(side="left", anchor="n", pady=(px(2), 0), padx=(0, px(7)))
        dot_c.create_oval(px(1), px(3), px(8), px(10), fill=C["amber"], outline="", tags="dot")
        t_col = tk.Frame(row_f, bg=C["bg_inset"])
        t_col.pack(side="left", fill="x", expand=True)
        tk.Label(t_col, text=s_title, bg=C["bg_inset"], fg=C["fg_sec"], font=("Segoe UI", 8, "bold"), anchor="w").pack(fill="x")
        st_l = tk.Label(t_col, text=init_msg, bg=C["bg_inset"], fg=C["fg_muted"], font=("Segoe UI", 8), anchor="w")
        st_l.pack(fill="x")
        side_dot_rows[s_key] = (dot_c, st_l, s_title)

    # --- Right Main Workspace ---
    right_top = tk.Frame(right_col, bg=C["bg_win"], padx=px(24), pady=px(16))
    right_top.pack(fill="x")
    hdr_row = tk.Frame(right_top, bg=C["bg_win"])
    hdr_row.pack(fill="x")
    tk.Label(hdr_row, textvariable=hero_title_var, bg=C["bg_win"], fg=C["fg_main"], font=("Segoe UI", 16, "bold"), anchor="w").pack(side="left", fill="x", expand=True)
    _make_badge_label(hdr_row, "ONE-TIME SETUP", C["blue"], C["blue_bg"], C["blue_bdr"], C["bg_win"], size_pt=8).pack(side="right")

    save_target = get_save_env_path()
    tk.Label(right_top, textvariable=hero_sub_var, bg=C["bg_win"], fg=C["fg_muted"], font=("Segoe UI", 9), anchor="w").pack(fill="x", pady=(px(3), 0))

    if initial_error:
        err_wrap = tk.Frame(right_col, bg=C["bg_win"], padx=px(24))
        err_wrap.pack(fill="x", pady=(0, px(8)))
        err_card = _RoundedContainer(err_wrap, radius=10, fill=C["red_bg"], border=C["red_bdr"], outer_bg=C["bg_win"], pad_x=12, pad_y=8)
        err_card.pack(fill="x")
        tk.Label(err_card.body, text=initial_error, bg=C["red_bg"], fg="#fecaca", font=("Segoe UI", 9), anchor="w", justify="left", wraplength=px(540)).pack(fill="x")

    # Scrollable center container (smoothly handles Groq backup expand & AI Routing view on any laptop height)
    scroll_host = tk.Frame(right_col, bg=C["bg_win"])
    scroll_host.pack(fill="both", expand=True)

    body_canvas = tk.Canvas(scroll_host, bg=C["bg_win"], highlightthickness=0, bd=0)
    body_canvas.pack(side="left", fill="both", expand=True)
    body_inner = tk.Frame(body_canvas, bg=C["bg_win"], padx=px(24))
    body_win_id = body_canvas.create_window(0, 0, window=body_inner, anchor="nw")

    def _sync_scroll_region(_e=None) -> None:
        if not body_canvas.winfo_exists():
            return
        cw = max(100, body_canvas.winfo_width())
        if int(float(body_canvas.itemcget(body_win_id, "width") or 0)) != cw:
            body_canvas.itemconfigure(body_win_id, width=cw)
        bbox = body_canvas.bbox("all")
        if bbox:
            body_canvas.configure(scrollregion=(0, 0, cw, bbox[3] + px(6)))

    body_canvas.bind("<Configure>", _sync_scroll_region)
    body_inner.bind("<Configure>", _sync_scroll_region)

    def _on_wheel(ev) -> None:
        if not body_canvas.winfo_exists():
            return
        bbox = body_canvas.bbox("all")
        if bbox and bbox[3] > body_canvas.winfo_height():
            delta = -1 if int(getattr(ev, "delta", 0)) > 0 else 1
            body_canvas.yview_scroll(delta * 2, "units")

    win.bind("<MouseWheel>", _on_wheel)

    # Rounded Input Field Component (recessed #1a1a1e well + placeholder + Show/Hide pill)
    def _build_key_entry(
        parent_frame: tk.Frame,
        label_text: str,
        hint_text: str,
        var: tk.StringVar,
        placeholder: str,
        *,
        top_pad: int = 0,
        right_badge: tuple[str, str, str, str] | None = None,
    ) -> tk.Entry:
        lbl_row = tk.Frame(parent_frame, bg=C["bg_card"])
        lbl_row.pack(fill="x", pady=(px(top_pad), px(2)))
        tk.Label(lbl_row, text=label_text, bg=C["bg_card"], fg=C["fg_main"], font=("Segoe UI", 9, "bold"), anchor="w").pack(side="left")
        if right_badge:
            rb_t, rb_fg, rb_bg, rb_bdr = right_badge
            _make_badge_label(lbl_row, rb_t, rb_fg, rb_bg, rb_bdr, C["bg_card"], size_pt=7).pack(side="right")

        if hint_text:
            tk.Label(parent_frame, text=hint_text, bg=C["bg_card"], fg=C["fg_muted"], font=("Segoe UI", 8), anchor="w").pack(fill="x", pady=(0, px(5)))

        well = _RoundedContainer(parent_frame, radius=8, fill=C["bg_input"], border=C["border_card"], outer_bg=C["bg_card"], pad_x=10, pad_y=4)
        well.pack(fill="x")

        entry_host = tk.Frame(well.body, bg=C["bg_input"])
        entry_host.pack(side="left", fill="x", expand=True, padx=(0, px(6)))

        entry = tk.Entry(
            entry_host,
            textvariable=var,
            show="•",
            bg=C["bg_input"],
            fg=C["fg_main"],
            insertbackground=C["fg_main"],
            relief="flat",
            bd=0,
            font=("Consolas", 10),
        )
        entry.pack(fill="x", pady=px(3))

        ph_lbl = tk.Label(
            entry_host,
            text=placeholder,
            bg=C["bg_input"],
            fg="#6f6f7a",
            font=("Consolas", 9),
            anchor="w",
            cursor="xterm",
        )
        ph_lbl.bind("<Button-1>", lambda _e: entry.focus_set())

        def _sync_placeholder(*_a) -> None:
            try:
                has_txt = bool(var.get())
                has_foc = (win.focus_get() is entry)
            except Exception:
                has_txt, has_foc = bool(var.get()), False
            if has_txt or has_foc:
                ph_lbl.place_forget()
            else:
                ph_lbl.place(x=0, y=px(2), relwidth=1.0)

        entry.bind("<FocusIn>", lambda _e: (well.set_style(border=C["blue"]), _sync_placeholder()))
        entry.bind("<FocusOut>", lambda _e: (well.set_style(border=C["border_card"]), _sync_placeholder()))
        var.trace_add("write", _sync_placeholder)

        visible_state = {"on": False}

        def _toggle_show() -> None:
            visible_state["on"] = not visible_state["on"]
            entry.configure(show="" if visible_state["on"] else "•")
            show_btn.set_text("Hide" if visible_state["on"] else "Show")

        show_btn = _PillBtn(
            well.body,
            "Show",
            _toggle_show,
            outer_bg=C["bg_input"],
            fill=C["bg_pill"],
            hover_fill=C["bg_pill_hover"],
            border=C["border_hair"],
            fg=C["fg_sec"],
            size_pt=8,
            bold=False,
            pad_x=10,
            height_px=24,
            radius=6,
            min_w=48,
        )
        show_btn.pack(side="right", pady=px(1))
        win.after_idle(_sync_placeholder)
        return entry

    # ==========================
    # TAB 1: API KEYS
    # ==========================
    page_keys = tk.Frame(body_inner, bg=C["bg_win"])
    tab_frames["keys"] = page_keys

    # Card 1: Gemini API Keys
    gem_card = _RoundedContainer(page_keys, radius=12, fill=C["bg_card"], border=C["border_card"], outer_bg=C["bg_win"], pad_x=16, pad_y=14)
    gem_card.pack(fill="x", pady=(0, px(12)))

    g_hdr = tk.Frame(gem_card.body, bg=C["bg_card"])
    g_hdr.pack(fill="x", pady=(0, px(8)))
    tk.Label(g_hdr, text="Gemini API Keys", bg=C["bg_card"], fg=C["fg_main"], font=("Segoe UI", 11, "bold")).pack(side="left", padx=(0, px(8)))
    _make_badge_label(g_hdr, "REQUIRED", C["blue"], C["blue_bg"], C["blue_bdr"], C["bg_card"], size_pt=7).pack(side="left")

    g_link = tk.Label(g_hdr, text="Google AI Studio ->", bg=C["bg_card"], fg=C["blue"], font=("Segoe UI", 9, "bold"), cursor="hand2")
    g_link.pack(side="right")
    g_link.bind("<Button-1>", lambda _e: webbrowser.open(AI_STUDIO_URL))

    e1 = _build_key_entry(
        gem_card.body,
        "Gemini Key 1 (Primary)",
        "Real-time Live voice, screen vision & core responses",
        g1_var,
        "Paste primary AIza... key",
        top_pad=2,
    )
    e2 = _build_key_entry(
        gem_card.body,
        "Gemini Key 2 (Backup & Planner)",
        "",
        g2_var,
        "Paste backup key for failover & multi-step planner...",
        top_pad=10,
        right_badge=("RECOMMENDED", C["emerald"], C["emerald_bg"], C["emerald_bdr"]),
    )

    # Card 2: Groq API Key
    groq_card = _RoundedContainer(page_keys, radius=12, fill=C["bg_card"], border=C["border_card"], outer_bg=C["bg_win"], pad_x=16, pad_y=14)
    groq_card.pack(fill="x", pady=(0, px(8)))

    q_hdr = tk.Frame(groq_card.body, bg=C["bg_card"])
    q_hdr.pack(fill="x", pady=(0, px(8)))
    tk.Label(q_hdr, text="Groq API Key", bg=C["bg_card"], fg=C["fg_main"], font=("Segoe UI", 11, "bold")).pack(side="left", padx=(0, px(8)))
    _make_badge_label(q_hdr, "OPTIONAL • <1s SPEED", C["violet"], C["violet_bg"], C["violet_bdr"], C["bg_card"], size_pt=7).pack(side="left")

    q_link = tk.Label(q_hdr, text="Groq Console ->", bg=C["bg_card"], fg=C["violet"], font=("Segoe UI", 9, "bold"), cursor="hand2")
    q_link.pack(side="right")
    q_link.bind("<Button-1>", lambda _e: webbrowser.open(GROQ_CONSOLE_URL))

    _build_key_entry(
        groq_card.body,
        "Groq Key (Screen X-Ray & Fast Helpers)",
        "Live web price/repo search + fast background chat/vision routing",
        q1_var,
        "Optional — paste gsk_... key (or leave blank to skip)",
        top_pad=2,
    )

    # Optional expandable Groq Key 2 row
    q2_wrap = tk.Frame(groq_card.body, bg=C["bg_card"])
    q2_shown = {"on": bool(q2_init)}
    q2_toggle_lbl = tk.Label(
        groq_card.body,
        text="- Hide backup Groq key" if q2_shown["on"] else "+ Add backup Groq key (optional)",
        bg=C["bg_card"],
        fg=C["fg_sec"],
        font=("Segoe UI", 8, "bold"),
        cursor="hand2",
        anchor="w",
    )
    q2_toggle_lbl.pack(fill="x", pady=(px(7), 0))
    _build_key_entry(
        q2_wrap,
        "Groq Key 2 (Backup)",
        "",
        q2_var,
        "Optional second gsk_... key for extra rate-limit headroom",
        top_pad=6,
    )
    if q2_shown["on"]:
        q2_wrap.pack(fill="x")

    def _toggle_q2(_e=None) -> None:
        q2_shown["on"] = not q2_shown["on"]
        if q2_shown["on"]:
            q2_wrap.pack(fill="x", before=hybrid_row)
            q2_toggle_lbl.configure(text="- Hide backup Groq key")
        else:
            q2_wrap.pack_forget()
            q2_toggle_lbl.configure(text="+ Add backup Groq key (optional)")
        body_canvas.after_idle(_sync_scroll_region)

    q2_toggle_lbl.bind("<Button-1>", _toggle_q2)

    # Hybrid Mode Preset Pill Row
    hybrid_row = tk.Frame(groq_card.body, bg=C["bg_card"])
    hybrid_row.pack(fill="x", pady=(px(10), 0))
    tk.Label(hybrid_row, text="Hybrid Mode:", bg=C["bg_card"], fg=C["fg_muted"], font=("Segoe UI", 8, "bold")).pack(side="left", padx=(0, px(8)))

    hybrid_specs = (
        ("auto_best", "Auto (Best)", "auto", "gemini"),
        ("groq_fast", "Groq Priority", "auto", "auto"),
        ("gemini_only", "Gemini Only", "gemini", "gemini"),
    )
    hybrid_btns: dict[str, _PillBtn] = {}

    def _current_preset_id() -> str:
        xr = routing_vars["SCREEN_XRAY_PROVIDER"].get()
        hlp = routing_vars["LLM_HELPER_PROVIDER"].get()
        if xr == "gemini" and hlp == "gemini":
            return "gemini_only"
        if xr == "auto" and hlp == "auto":
            return "groq_fast"
        if xr == "auto" and hlp == "gemini":
            return "auto_best"
        return ""

    def _sync_hybrid_pills(*_a) -> None:
        cur_p = _current_preset_id()
        for pid, pbtn in hybrid_btns.items():
            act = (pid == cur_p)
            pbtn.set_colors(
                fill=C["bg_pill"] if act else C["bg_input"],
                hover_fill=C["bg_pill_hover"],
                border=C["fg_sec"] if act else C["border_hair"],
                fg=C["fg_main"] if act else C["fg_muted"],
            )

    def _pick_hybrid(xr_val: str, hlp_val: str) -> None:
        routing_vars["SCREEN_XRAY_PROVIDER"].set(xr_val)
        routing_vars["LLM_HELPER_PROVIDER"].set(hlp_val)
        _sync_hybrid_pills()

    for pid, p_label, p_xr, p_hlp in hybrid_specs:
        hb = _PillBtn(
            hybrid_row,
            p_label,
            lambda x=p_xr, h=p_hlp: _pick_hybrid(x, h),
            outer_bg=C["bg_card"],
            fill=C["bg_input"],
            hover_fill=C["bg_pill_hover"],
            border=C["border_hair"],
            fg=C["fg_muted"],
            size_pt=8,
            bold=True,
            pad_x=10,
            height_px=25,
            radius=7,
        )
        hb.pack(side="left", padx=(0, px(6)))
        hybrid_btns[pid] = hb

    # ==========================
    # TAB 2: AI ROUTING
    # ==========================
    page_routing = tk.Frame(body_inner, bg=C["bg_win"])
    tab_frames["routing"] = page_routing

    route_card1 = _RoundedContainer(page_routing, radius=12, fill=C["bg_card"], border=C["border_card"], outer_bg=C["bg_win"], pad_x=16, pad_y=14)
    route_card1.pack(fill="x", pady=(0, px(12)))
    tk.Label(route_card1.body, text="Master Provider Routing", bg=C["bg_card"], fg=C["fg_main"], font=("Segoe UI", 11, "bold"), anchor="w").pack(fill="x", pady=(0, px(4)))
    tk.Label(route_card1.body, text="Live Voice, Vision & Action Planner always run on Gemini. Control Screen X-Ray & background helpers below.", bg=C["bg_card"], fg=C["fg_muted"], font=("Segoe UI", 8), anchor="w", wraplength=px(520), justify="left").pack(fill="x", pady=(0, px(10)))

    routing_btn_groups: list[tuple[tk.StringVar, dict[str, _PillBtn]]] = []

    def _add_routing_row(parent_w: tk.Frame, title_txt: str, desc_txt: str, var: tk.StringVar, opts: tuple[tuple[str, str], ...]) -> None:
        r_f = tk.Frame(parent_w, bg=C["bg_card"])
        r_f.pack(fill="x", pady=(0, px(9)))
        l_col = tk.Frame(r_f, bg=C["bg_card"])
        l_col.pack(side="left", fill="x", expand=True)
        tk.Label(l_col, text=title_txt, bg=C["bg_card"], fg=C["fg_main"], font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x")
        if desc_txt:
            tk.Label(l_col, text=desc_txt, bg=C["bg_card"], fg=C["fg_muted"], font=("Segoe UI", 8), anchor="w").pack(fill="x")
        p_col = tk.Frame(r_f, bg=C["bg_card"])
        p_col.pack(side="right")
        btns: dict[str, _PillBtn] = {}
        for o_val, o_lbl in opts:
            b = _PillBtn(
                p_col,
                o_lbl,
                lambda v=o_val, vr=var: vr.set(v),
                outer_bg=C["bg_card"],
                fill=C["bg_input"],
                hover_fill=C["bg_pill_hover"],
                border=C["border_hair"],
                fg=C["fg_muted"],
                size_pt=8,
                bold=True,
                pad_x=9,
                height_px=24,
                radius=6,
            )
            b.pack(side="left", padx=(px(5), 0))
            btns[o_val] = b
        routing_btn_groups.append((var, btns))

    _master_opts = (("auto", "Auto"), ("groq", "Groq"), ("gemini", "Gemini"))
    _add_routing_row(route_card1.body, "Screen X-Ray (SCREEN_XRAY_PROVIDER)", "Live web price, spec & repo lookups over screen", routing_vars["SCREEN_XRAY_PROVIDER"], _master_opts)
    _add_routing_row(route_card1.body, "Background Helpers (LLM_HELPER_PROVIDER)", "Default provider when helper toggle is Inherit", routing_vars["LLM_HELPER_PROVIDER"], _master_opts)

    route_card2 = _RoundedContainer(page_routing, radius=12, fill=C["bg_card"], border=C["border_card"], outer_bg=C["bg_win"], pad_x=16, pad_y=14)
    route_card2.pack(fill="x", pady=(0, px(8)))
    tk.Label(route_card2.body, text="Per-Feature Overrides", bg=C["bg_card"], fg=C["fg_main"], font=("Segoe UI", 11, "bold"), anchor="w").pack(fill="x", pady=(0, px(8)))

    _feat_opts = (("", "Inherit"), ("auto", "Auto"), ("groq", "Groq"), ("gemini", "Gemini"))
    for fk, ft, fd in (
        ("WA_REPLY_PROVIDER", "WhatsApp Auto-Reply", "Reply drafts for unread messages"),
        ("WA_EXTRACT_PROVIDER", "WhatsApp File Request", "Detect requested resume/PDFs in chat"),
        ("VISUAL_MONITOR_PROVIDER", "Visual Screen Monitor", "Watch for screen alerts / popups"),
        ("SCREEN_RECALL_PROVIDER", "Visual Time-Machine", "Recall frames captured on screen"),
        ("DISK_IMAGE_PROVIDER", "Disk Image Reader", "Summarize local JPG/PNG images (PDF stays Gemini)"),
        ("FOLDER_QA_PROVIDER", "Multi-Doc Compare & Q&A", "Compare 2+ PDFs, resumes & folder docs"),
        ("SMART_WRITER_PROVIDER", "Smart Writer & Code Paste", "Polish emails/DMs & LeetCode/IDE code paste"),
        ("DOC_MAKER_PROVIDER", "Auto Slide & Doc Maker", "Generate PowerPoint, Word, PDF & Excel files"),
    ):
        _add_routing_row(route_card2.body, ft, fd, routing_vars[fk], _feat_opts)

    def _sync_routing_pills(*_a) -> None:
        _sync_hybrid_pills()
        for rvar, rbtns in routing_btn_groups:
            cur_v = (rvar.get() or "").strip().lower()
            for ov, obtn in rbtns.items():
                act = (ov == cur_v)
                obtn.set_colors(
                    fill=C["bg_pill"] if act else C["bg_input"],
                    hover_fill=C["bg_pill_hover"],
                    border=C["fg_sec"] if act else C["border_hair"],
                    fg=C["fg_main"] if act else C["fg_muted"],
                )

    for r_var in routing_vars.values():
        r_var.trace_add("write", _sync_routing_pills)
    _sync_routing_pills()

    # ==========================
    # TAB 3: DIAGNOSTICS
    # ==========================
    page_diag = tk.Frame(body_inner, bg=C["bg_win"])
    tab_frames["diag"] = page_diag

    diag_card = _RoundedContainer(page_diag, radius=12, fill=C["bg_card"], border=C["border_card"], outer_bg=C["bg_win"], pad_x=16, pad_y=14)
    diag_card.pack(fill="x", pady=(0, px(12)))
    d_hdr = tk.Frame(diag_card.body, bg=C["bg_card"])
    d_hdr.pack(fill="x", pady=(0, px(10)))
    tk.Label(d_hdr, text="API Connectivity & Config Health", bg=C["bg_card"], fg=C["fg_main"], font=("Segoe UI", 11, "bold")).pack(side="left")

    diag_rows_ui: dict[str, tuple[tk.Canvas, tk.Label]] = {}
    for dk, dtitle in (
        ("g1", "Gemini Key 1 (Primary)"),
        ("g2", "Gemini Key 2 (Backup & Planner)"),
        ("q1", "Groq Key 1 (X-Ray & Helpers)"),
        ("q2", "Groq Key 2 (Backup)"),
        ("env", f"Local Config File ({save_target.name})"),
    ):
        dr_f = tk.Frame(diag_card.body, bg=C["bg_card"])
        dr_f.pack(fill="x", pady=(0, px(8)))
        d_dot = tk.Canvas(dr_f, width=px(12), height=px(14), bg=C["bg_card"], highlightthickness=0, bd=0)
        d_dot.pack(side="left", anchor="n", pady=(px(2), 0), padx=(0, px(8)))
        d_dot.create_oval(px(1), px(3), px(9), px(11), fill=C["fg_muted"], outline="", tags="dot")
        d_col = tk.Frame(dr_f, bg=C["bg_card"])
        d_col.pack(side="left", fill="x", expand=True)
        tk.Label(d_col, text=dtitle, bg=C["bg_card"], fg=C["fg_main"], font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x")
        init_txt = f"Writable path: {save_target}" if dk == "env" else diag_state[dk][1]
        d_msg = tk.Label(d_col, text=init_txt, bg=C["bg_card"], fg=C["fg_muted"], font=("Segoe UI", 8), anchor="w", wraplength=px(480), justify="left")
        d_msg.pack(fill="x")
        diag_rows_ui[dk] = (d_dot, d_msg)

    _state_dot_map = {
        "ok": C["emerald"],
        "err": C["red"],
        "warn": C["amber"],
        "testing": C["blue"],
        "pending": C["fg_muted"],
    }

    def _refresh_side_status(*_a) -> None:
        vg1 = _clean_key(g1_var.get())
        vg2 = _clean_key(g2_var.get())
        vq1 = _clean_key(q1_var.get())

        def _set_side(k_s: str, dot_col: str, txt: str, txt_col: str) -> None:
            dc, lbl, _ = side_dot_rows[k_s]
            dc.itemconfigure("dot", fill=dot_col)
            lbl.configure(text=txt, fg=txt_col)

        if vg1:
            g1_ok = (diag_state["g1"][0] == "ok")
            _set_side("g1", C["emerald"] if g1_ok else C["blue"], "Verified ✓" if g1_ok else "Entered", C["emerald"] if g1_ok else C["fg_sec"])
        else:
            _set_side("g1", C["amber"], "Required", C["amber"])

        if vg2:
            _set_side("g2", C["emerald"], "Duplicate key" if vg2 == vg1 else "Failover ready", C["amber"] if vg2 == vg1 else C["fg_sec"])
        else:
            _set_side("g2", C["fg_muted"], "Recommended", C["fg_muted"])

        if vq1:
            q1_ok = (diag_state["q1"][0] == "ok")
            _set_side("q1", C["emerald"] if q1_ok else C["violet"], "Verified (<1s X-Ray)" if q1_ok else "Speed boost ready", C["emerald"] if q1_ok else C["fg_sec"])
        else:
            _set_side("q1", C["violet"], "Optional • Speed", C["fg_muted"])

    for k_v in (g1_var, g2_var, q1_var, q2_var):
        k_v.trace_add("write", _refresh_side_status)
    _refresh_side_status()

    def _update_diag_row(dk: str, st: str, msg: str) -> None:
        diag_state[dk] = (st, msg)
        if dk in diag_rows_ui:
            dot_c, msg_l = diag_rows_ui[dk]
            dot_col = _state_dot_map.get(st, C["fg_muted"])
            dot_c.itemconfigure("dot", fill=dot_col)
            msg_l.configure(text=msg, fg=C["red"] if st == "err" else (C["emerald"] if st == "ok" else C["fg_sec"]))
        _refresh_side_status()

    def _run_key_diagnostics(open_diag: bool = False) -> None:
        if testing_state["running"]:
            return
        kg1 = _clean_key(g1_var.get())
        kg2 = _clean_key(g2_var.get())
        kq1 = _clean_key(q1_var.get())
        kq2 = _clean_key(q2_var.get())
        if not (kg1 or kg2 or kq1 or kq2):
            status_lbl.configure(fg=C["red"])
            status_var.set("Enter at least one API key first before testing.")
            return
        if open_diag:
            _switch_tab("diag")
        testing_state["running"] = True
        status_lbl.configure(fg=C["blue"])
        status_var.set("Testing configured API keys...")

        for dk, kval, blank_msg in (
            ("g1", kg1, "Required primary key not entered."),
            ("g2", kg2, "Not entered (optional failover)."),
            ("q1", kq1, "Not entered (optional <1s Screen X-Ray)."),
            ("q2", kq2, "Not entered (optional backup Groq key)."),
        ):
            _update_diag_row(dk, "testing" if kval else "pending", "Checking endpoint..." if kval else blank_msg)

        def _worker() -> None:
            results: dict[str, tuple[str, str]] = {}
            if kg1:
                ok1, msg1 = probe_gemini_key(kg1)
                results["g1"] = ("ok" if ok1 else "err", msg1)
            if kg2:
                if kg2 == kg1:
                    results["g2"] = ("warn", "Matches Key 1 (separate keys recommended for failover)")
                else:
                    ok2, msg2 = probe_gemini_key(kg2)
                    results["g2"] = ("ok" if ok2 else "err", msg2)
            if kq1:
                okq1, msgq1 = probe_groq_key(kq1)
                results["q1"] = ("ok" if okq1 else "err", msgq1)
            if kq2:
                if kq2 == kq1:
                    results["q2"] = ("warn", "Matches Groq Key 1")
                else:
                    okq2, msgq2 = probe_groq_key(kq2)
                    results["q2"] = ("ok" if okq2 else "err", msgq2)

            def _apply_ui() -> None:
                testing_state["running"] = False
                if not win.winfo_exists():
                    return
                for dk, (st, msg) in results.items():
                    _update_diag_row(dk, st, msg)
                env_ok = True
                try:
                    save_target.parent.mkdir(parents=True, exist_ok=True)
                    env_msg = f"Ready: {save_target}"
                except OSError as exc:
                    env_ok = False
                    env_msg = f"Config path error: {exc}"
                _update_diag_row("env", "ok" if env_ok else "err", env_msg)
                err_cnt = sum(1 for st, _ in results.values() if st == "err")
                ok_cnt = sum(1 for st, _ in results.values() if st == "ok")
                if err_cnt:
                    status_lbl.configure(fg=C["red"])
                    status_var.set(f"Check failed on {err_cnt} key{'s' if err_cnt > 1 else ''} — see Diagnostics.")
                else:
                    status_lbl.configure(fg=C["emerald"])
                    status_var.set(f"Verified {ok_cnt} API key{'s' if ok_cnt != 1 else ''} ✓")

            try:
                win.after(0, _apply_ui)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    _PillBtn(
        diag_card.body,
        "Run Connection Test",
        lambda: _run_key_diagnostics(open_diag=False),
        outer_bg=C["bg_card"],
        fill=C["bg_pill"],
        hover_fill=C["bg_pill_hover"],
        border=C["border_strong"],
        fg=C["fg_main"],
        size_pt=9,
        bold=True,
        pad_x=14,
        height_px=30,
        radius=7,
    ).pack(anchor="w", pady=(px(4), 0))

    # Show default tab
    _switch_tab("keys")

    # --- Persistent Footer Bar ---
    footer = tk.Frame(right_col, bg=C["bg_win"], padx=px(24), pady=px(14))
    footer.pack(side="bottom", fill="x")

    info_row = tk.Frame(footer, bg=C["bg_win"])
    info_row.pack(fill="x", pady=(0, px(8)))
    tk.Label(info_row, text=f"Config: {save_target}", bg=C["bg_win"], fg=C["fg_muted"], font=("Segoe UI", 8), anchor="w").pack(side="left")
    status_lbl = tk.Label(info_row, textvariable=status_var, bg=C["bg_win"], fg=C["red"], font=("Segoe UI", 8, "bold"), anchor="e")
    status_lbl.pack(side="right")

    action_row = tk.Frame(footer, bg=C["bg_win"])
    action_row.pack(fill="x")

    def _on_save(_event=None) -> None:
        nonlocal saved
        k1 = _clean_key(g1_var.get())
        k2 = _clean_key(g2_var.get())
        q1 = _clean_key(q1_var.get())
        q2 = _clean_key(q2_var.get())
        if not k1:
            _switch_tab("keys")
            status_lbl.configure(fg=C["red"])
            status_var.set("Please enter Gemini API Key 1 (Primary) to continue.")
            e1.focus_set()
            return
        if not k2:
            proceed = messagebox.askyesno(
                "Second Gemini Key Empty",
                "Gemini API Key 2 (Backup & Planner) is blank.\n\n"
                "Providing two keys gives you automatic failover and dedicated planner quota.\n"
                "Continue with only one Gemini key?",
                parent=win,
            )
            if not proceed:
                _switch_tab("keys")
                e2.focus_set()
                return
        elif k1 == k2:
            proceed = messagebox.askyesno(
                "Duplicate Gemini Keys Entered",
                "Gemini Key 1 and Key 2 are identical.\n\n"
                "Using two separate keys enables real failover & quota separation.\n"
                "Save anyway?",
                parent=win,
            )
            if not proceed:
                _switch_tab("keys")
                e2.focus_set()
                return
        if q1 and q2 and q1 == q2:
            status_lbl.configure(fg=C["amber"])
            status_var.set("Groq Key 1 and Key 2 are identical; keeping unique key cleanly.")
            q2 = ""

        r_updates = {rk: rv.get() for rk, rv in routing_vars.items()}
        try:
            save_api_setup(
                k1,
                k2,
                groq_primary=q1,
                groq_secondary=q2,
                routing_updates=r_updates,
                target_path=save_target,
            )
        except Exception as exc:
            status_lbl.configure(fg=C["red"])
            status_var.set(f"Could not save settings: {exc}")
            return
        saved = True
        win.destroy()

    def _on_cancel(_event=None) -> None:
        nonlocal saved
        saved = False
        win.destroy()

    _PillBtn(
        action_row,
        "Test Keys",
        lambda: _run_key_diagnostics(open_diag=False),
        outer_bg=C["bg_win"],
        fill=C["bg_pill"],
        hover_fill=C["bg_pill_hover"],
        border=C["border_strong"],
        fg=C["fg_main"],
        size_pt=9,
        bold=True,
        pad_x=16,
        height_px=36,
        radius=8,
    ).pack(side="left")

    save_btn = _PillBtn(
        action_row,
        "Save & Start Jarvis",
        _on_save,
        outer_bg=C["bg_win"],
        fill=C["btn_primary"],
        hover_fill=C["btn_primary_hover"],
        border=C["btn_primary_hover"],
        fg=C["btn_primary_fg"],
        size_pt=9,
        bold=True,
        pad_x=20,
        height_px=36,
        radius=8,
    )
    save_btn.pack(side="right")

    _PillBtn(
        action_row,
        "Cancel",
        _on_cancel,
        outer_bg=C["bg_win"],
        fill=C["bg_pill"],
        hover_fill=C["bg_pill_hover"],
        border=C["border_strong"],
        fg=C["fg_main"],
        size_pt=9,
        bold=True,
        pad_x=18,
        height_px=36,
        radius=8,
    ).pack(side="right", padx=(0, px(10)))

    win.bind("<Return>", _on_save)
    win.bind("<Escape>", _on_cancel)
    win.protocol("WM_DELETE_WINDOW", _on_cancel)

    # Size and center cleanly on primary monitor + apply Menu-style Win32 Dark Frame
    win.update_idletasks()
    if os.name == "nt" and ico_path.exists():
        _apply_win32_hd_icon(win, ico_path)
    _apply_win32_dark_chrome(win)
    req_w = max(px(850), win.winfo_reqwidth())
    req_h = max(px(590), win.winfo_reqheight())
    sw = win.winfo_screenwidth()
    sh = win.winfo_screenheight()
    win_w = min(req_w, max(px(740), sw - px(60)))
    win_h = min(req_h, max(px(510), sh - px(90)))
    pos_x = max(20, (sw - win_w) // 2)
    pos_y = max(20, (sh - win_h) // 2)
    win.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
    win.after_idle(_sync_scroll_region)

    if not owns_root:
        win.grab_set()
    win.attributes("-topmost", True)
    win.lift()
    win.focus_force()
    win.after(150, lambda: win.winfo_exists() and win.attributes("-topmost", False))
    if not g1_var.get().strip():
        e1.focus_set()
    elif not g2_var.get().strip():
        e2.focus_set()
    else:
        win.focus_set()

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

    ico_path = resource_path("assets/jarvis_icon.ico")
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
