"""Standalone Quick Disk File Finder, Safe Confirmation-Gated Downloads Organizer,
and Fast WhatsApp File-Request Helpers for Jarvis-Beta.
"""

from __future__ import annotations

import base64
import datetime as _dt
import html
import io
import json
import math
import os
import pathlib
import re
import shutil
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from typing import Iterable

# --- Safe File Search Categories & Security Exclusions ---

STANDARD_USER_FOLDERS: tuple[str, ...] = (
    "Downloads",
    "Documents",
    "Desktop",
    "Pictures",
    "Videos",
    "Music",
)

FILE_TYPE_EXTENSIONS: dict[str, frozenset[str]] = {
    "pdf": frozenset({".pdf"}),
    "image": frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".heic", ".svg", ".ico", ".tif", ".tiff"}),
    "photo": frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".heic", ".tif", ".tiff"}),
    "picture": frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".heic", ".tif", ".tiff"}),
    "screenshot": frozenset({".png", ".jpg", ".jpeg", ".webp"}),
    "doc": frozenset({".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".md"}),
    "document": frozenset({".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".md"}),
    "word": frozenset({".doc", ".docx", ".rtf", ".odt"}),
    "ppt": frozenset({".ppt", ".pptx", ".odp", ".key"}),
    "presentation": frozenset({".ppt", ".pptx", ".odp", ".key"}),
    "slides": frozenset({".ppt", ".pptx", ".odp", ".key"}),
    "excel": frozenset({".xls", ".xlsx", ".csv", ".ods"}),
    "spreadsheet": frozenset({".xls", ".xlsx", ".csv", ".ods"}),
    "archive": frozenset({".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso"}),
    "zip": frozenset({".zip", ".rar", ".7z", ".tar", ".gz"}),
    "video": frozenset({".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".m4v", ".flv"}),
    "audio": frozenset({".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg", ".wma"}),
    "code": frozenset({
        ".py", ".pyw", ".java", ".js", ".ts", ".tsx", ".jsx", ".cpp", ".c", ".h", ".hpp",
        ".cs", ".go", ".rs", ".html", ".css", ".json", ".yaml", ".yml", ".xml", ".sql", ".sh",
    }),
    "text": frozenset({".txt", ".md", ".log", ".csv", ".json", ".rtf"}),
    "installer": frozenset({".exe", ".msi", ".msix", ".appx", ".bat", ".cmd"}),
}

DOWNLOAD_ORGANIZE_CATEGORIES: dict[str, frozenset[str]] = {
    "PDFs": frozenset({".pdf"}),
    "Images": frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".heic", ".svg", ".ico", ".tif", ".tiff"}),
    "Archives": frozenset({".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso"}),
    "Documents": frozenset({".doc", ".docx", ".txt", ".rtf", ".odt", ".md", ".xls", ".xlsx", ".csv", ".ods", ".ppt", ".pptx", ".odp"}),
    "Videos": frozenset({".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".m4v"}),
    "Audio": frozenset({".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg"}),
    "Installers": frozenset({".exe", ".msi", ".msix", ".appx"}),
}

_SKIP_DIR_NAMES = frozenset({
    "appdata", "application data", "local settings", "windows", "program files",
    "program files (x86)", "programdata", "$recycle.bin", "system volume information",
    "node_modules", "__pycache__", ".git", ".svn", ".hg", ".venv", "venv", "env",
    "site-packages", "dist-packages", "build", "dist", ".cache", ".pytest_cache",
    ".mypy_cache", ".idea", ".vs", ".gradle", ".m2", ".npm", ".cargo", ".rustup",
    ".conda", "miniconda3", "anaconda3", "scoop", "chocolatey", "obj", "target",
    "coverage", "logs", "temp", "tmp", "crashdumps", "thumbnails", "caches",
    "shadercache", "blob_storage", "contacts", "searches", "links", "saved games",
    "favorites", "3d objects", "intel", "amd", "nvidia",
})

_SKIP_TEMP_EXTENSIONS = frozenset({".tmp", ".crdownload", ".part", ".opdownload", ".download", ".lnk"})

_BLOCKED_SECRET_EXTENSIONS = frozenset({".pem", ".key", ".pfx", ".p12", ".kdbx", ".env", ".keystore", ".jks"})
_BLOCKED_SECRET_EXACT = frozenset({
    ".env", ".env.local", ".env.production", "id_rsa", "id_ed25519", "id_ecdsa",
    "credentials.json", "token.json", "secrets.json", "ntuser.dat", "desktop.ini", "thumbs.db",
})

_QUERY_STOPWORDS = frozenset({
    "i", "me", "my", "you", "your", "him", "her", "them", "it",
    "a", "an", "the", "this", "that", "these", "those", "any", "some",
    "file", "files", "folder", "find", "search", "open", "show", "get", "give",
    "send", "share", "attach", "forward", "please", "bro", "man", "hey", "jarvis",
    "which", "just", "did", "have", "want", "need", "got", "can", "could", "would",
    "downloaded", "download", "saved", "created", "modified", "from", "in", "on", "to",
    "today", "yesterday", "recent", "recently", "latest", "newest", "last", "week", "month",
    "for", "of", "and", "or", "with",
})

_TIME_FILTERS = ("today", "yesterday", "recent", "hour", "last_hour", "week", "7_days", "month")

_WA_SHARE_VERBS_RE = re.compile(
    r"\b(?:send|share|give|fwd|forward|attach|upload|mail|pass|drop|bhej|bhejo|bhejna|pampu|pampinchu|pampava|pamputava|pettu)\b",
    re.IGNORECASE,
)
_WA_NEED_VERBS_RE = re.compile(
    r"\b(?:need|want|chahiye|kavali|kavaali|looking\s+for|where\s+is|have\s+you\s+got|got\s+the)\b",
    re.IGNORECASE,
)
_WA_FILE_HINT_RE = re.compile(
    r"(?:\.[a-z0-9]{2,5}\b|\b(?:file|pdf|doc|docx|ppt|pptx|slides|presentation|excel|xlsx|csv|sheet|resume|cv|notes|manual|report|assignment|paper|code|zip|archive|folder|pic|photo|image|screenshot|video|song|audio|apk|exe|installer)\b)",
    re.IGNORECASE,
)
_WA_EXT_MAP = {
    "pdf": "pdf", "doc": "doc", "docx": "doc", "word": "doc", "ppt": "ppt", "pptx": "ppt",
    "slides": "ppt", "presentation": "ppt", "excel": "excel", "xlsx": "excel", "csv": "excel",
    "sheet": "excel", "zip": "zip", "archive": "archive", "rar": "archive", "7z": "archive",
    "pic": "image", "photo": "image", "image": "image", "screenshot": "screenshot",
    "video": "video", "audio": "audio", "song": "audio",
}


def _fold_ascii(text: str) -> str:
    norm = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in norm if not unicodedata.combining(ch)).lower()


def is_sensitive_file(path: str) -> bool:
    """Block sensitive secret/system files from automated search/sharing."""
    base = os.path.basename(path).lower()
    if not base or base.startswith("~$"):
        return True
    if base in _BLOCKED_SECRET_EXACT or base.startswith((".env.", "id_rsa", "id_ed25519")):
        return True
    ext = os.path.splitext(base)[1].lower()
    return ext in _BLOCKED_SECRET_EXTENSIONS


def get_downloads_dir(explicit: str = "") -> str:
    """Resolve the active Downloads folder path."""
    if explicit and os.path.isdir(explicit):
        return os.path.normpath(explicit)
    home = os.path.expanduser("~")
    for cand in (os.path.join(home, "Downloads"), os.path.join(home, "OneDrive", "Downloads")):
        if os.path.isdir(cand):
            return os.path.normpath(cand)
    return os.path.normpath(os.path.join(home, "Downloads"))


def get_search_roots(folder_hint: str = "", include_extra_user_dirs: bool = True) -> list[tuple[str, int]]:
    """Return ordered (folder_path, priority_rank) search roots."""
    roots: list[tuple[str, int]] = []
    seen: set[str] = set()
    home = os.path.expanduser("~")

    def _add(p: str, rank: int) -> None:
        if not p:
            return
        try:
            norm = os.path.normpath(p)
            key = norm.lower()
            if key not in seen and os.path.isdir(norm):
                seen.add(key)
                roots.append((norm, rank))
        except OSError:
            pass

    hint = str(folder_hint or "").strip().strip('"').strip("'")
    if hint:
        if os.path.isdir(hint):
            _add(hint, 0)
            return roots
        h_low = hint.lower()
        for fn in STANDARD_USER_FOLDERS:
            if h_low == fn.lower() or h_low in fn.lower():
                _add(os.path.join(home, fn), 0)
                _add(os.path.join(home, "OneDrive", fn), 0)
        cand_sub = os.path.join(home, hint)
        if os.path.isdir(cand_sub):
            _add(cand_sub, 0)
        if roots:
            return roots

    for idx, fn in enumerate(STANDARD_USER_FOLDERS):
        _add(os.path.join(home, fn), idx)
        _add(os.path.join(home, "OneDrive", fn), idx)

    if include_extra_user_dirs:
        base_rank = len(STANDARD_USER_FOLDERS) + 1
        try:
            with os.scandir(home) as it:
                for ent in it:
                    try:
                        if not ent.is_dir(follow_symlinks=False):
                            continue
                        nm = ent.name
                        nl = nm.lower()
                        if nm.startswith(".") or nl in _SKIP_DIR_NAMES or nm in STANDARD_USER_FOLDERS or nl == "onedrive":
                            continue
                        _add(ent.path, base_rank)
                    except OSError:
                        continue
        except OSError:
            pass
    return roots


class _DiskFileIndex:
    """Fast root-mtime-aware recursive directory cache with stale-while-revalidate & 1ms top-level merges."""

    def __init__(self, max_depth: int = 3, ttl_seconds: float = 180.0, stale_refresh_after: float = 25.0):
        self._max_depth = max_depth
        self._ttl = ttl_seconds
        self._stale_refresh_after = stale_refresh_after
        self._lock = threading.RLock()
        self._refreshing: set[str] = set()
        # root_key -> (scanned_at, root_dir_mtime, list_of_entry_tuples)
        # entry tuple: (name_raw, name_low, stem_low, name_fold, name_compact, ext_low, path, dir_low, mtime, size, depth)
        self._cache: dict[str, tuple[float, float, list[tuple]]] = {}

    @staticmethod
    def _make_entry(ent: os.DirEntry, dir_low: str, depth: int) -> tuple | None:
        try:
            nm = ent.name
            if not ent.is_file(follow_symlinks=False):
                return None
            if is_sensitive_file(nm):
                return None
            nl = nm.lower()
            ext = os.path.splitext(nl)[1]
            if ext in _SKIP_TEMP_EXTENSIONS:
                return None
            st = ent.stat(follow_symlinks=False)
            stem = os.path.splitext(nl)[0]
            fold = _fold_ascii(nl)
            compact = re.sub(r"[^a-z0-9\u0c00-\u0c7f]+", "", fold)
            return (
                nm, nl, stem, fold, compact, ext, ent.path, dir_low,
                float(st.st_mtime), int(st.st_size), depth,
            )
        except OSError:
            return None

    def _scan_root(self, root_dir: str) -> list[tuple]:
        entries: list[tuple] = []
        stack: list[tuple[str, int]] = [(root_dir, 0)]
        max_entries = 12000

        while stack and len(entries) < max_entries:
            cur_dir, depth = stack.pop()
            dir_low = cur_dir.lower()
            try:
                with os.scandir(cur_dir) as it:
                    subdirs: list[tuple[str, int]] = []
                    for ent in it:
                        try:
                            nm = ent.name
                            nl = nm.lower()
                            if ent.is_dir(follow_symlinks=False):
                                if depth < self._max_depth and not nm.startswith(".") and nl not in _SKIP_DIR_NAMES:
                                    subdirs.append((ent.path, depth + 1))
                                continue
                            rec = self._make_entry(ent, dir_low, depth)
                            if rec is not None:
                                entries.append(rec)
                                if len(entries) >= max_entries:
                                    break
                        except OSError:
                            continue
                    stack.extend(reversed(subdirs))
            except OSError:
                continue
        return entries

    def _merge_top_level(self, root_dir: str, prev_entries: list[tuple]) -> list[tuple]:
        """Refresh only depth-0 files in ~1ms when root dir_mtime changes, preserving cached subdirs."""
        dir_low = root_dir.lower()
        top_entries: list[tuple] = []
        try:
            with os.scandir(root_dir) as it:
                for ent in it:
                    rec = self._make_entry(ent, dir_low, 0)
                    if rec is not None:
                        top_entries.append(rec)
        except OSError:
            return prev_entries
        deep_entries = [e for e in prev_entries if e[10] > 0]
        return top_entries + deep_entries

    def _schedule_bg_refresh(self, root_dir: str) -> None:
        key = os.path.normpath(root_dir).lower()
        with self._lock:
            if key in self._refreshing:
                return
            self._refreshing.add(key)

        def _worker() -> None:
            try:
                if not os.path.isdir(root_dir):
                    return
                try:
                    dm = float(os.stat(root_dir).st_mtime)
                except OSError:
                    return
                fresh = self._scan_root(root_dir)
                with self._lock:
                    self._cache[key] = (time.monotonic(), dm, fresh)
            finally:
                with self._lock:
                    self._refreshing.discard(key)

        threading.Thread(target=_worker, daemon=True).start()

    def get_root_entries(self, root_dir: str, force_refresh: bool = False) -> list[tuple]:
        key = os.path.normpath(root_dir).lower()
        now = time.monotonic()
        try:
            dir_mtime = float(os.stat(root_dir).st_mtime)
        except OSError:
            return []

        need_bg_refresh = False
        stale_cached_entries: list[tuple] | None = None
        cached_list: list[tuple] | None = None
        with self._lock:
            cached = self._cache.get(key)
            if not force_refresh and cached is not None and (now - cached[0]) < self._ttl:
                if cached[1] == dir_mtime and abs(time.time() - dir_mtime) >= 1.5:
                    need_bg_refresh = (now - cached[0]) >= self._stale_refresh_after
                    stale_cached_entries = cached[2]
                else:
                    # Directory mtime changed (or active within 1.5s NTFS tick window): merge top-level files immediately in <1ms
                    cached_list = cached[2]

        if stale_cached_entries is not None:
            if need_bg_refresh:
                self._schedule_bg_refresh(root_dir)
            return stale_cached_entries

        if cached_list is not None:
            merged = self._merge_top_level(root_dir, cached_list)
            with self._lock:
                self._cache[key] = (now, dir_mtime, merged)
            self._schedule_bg_refresh(root_dir)
            return merged

        fresh = self._scan_root(root_dir)
        with self._lock:
            self._cache[key] = (now, dir_mtime, fresh)
        return fresh

    def last_scanned_age(self, root_dir: str) -> float:
        key = os.path.normpath(root_dir).lower()
        with self._lock:
            cached = self._cache.get(key)
            if cached is None:
                return float("inf")
            return max(0.0, time.monotonic() - cached[0])

    def invalidate(self, folder: str = "") -> None:
        with self._lock:
            if not folder:
                self._cache.clear()
            else:
                k = os.path.normpath(folder).lower()
                self._cache.pop(k, None)

    def warm(self) -> int:
        total = 0
        for root_dir, _rank in get_search_roots("", include_extra_user_dirs=True):
            total += len(self.get_root_entries(root_dir))
        return total


_DISK_INDEX = _DiskFileIndex(max_depth=3, ttl_seconds=180.0, stale_refresh_after=25.0)


# --- Gemini Semantic Disk File Search (Cached MRL Vectors + Cosine Ranking) ---

_EXT_SEMANTIC_LABELS: dict[str, str] = {
    ".pdf": "pdf document",
    ".doc": "word document",
    ".docx": "word document",
    ".rtf": "text document",
    ".txt": "text note",
    ".md": "markdown note",
    ".ppt": "powerpoint presentation slides",
    ".pptx": "powerpoint presentation slides",
    ".odp": "presentation slides",
    ".xls": "excel spreadsheet table",
    ".xlsx": "excel spreadsheet table",
    ".csv": "spreadsheet data table",
    ".png": "image picture photo",
    ".jpg": "image picture photo",
    ".jpeg": "image picture photo",
    ".webp": "image picture",
    ".mp4": "video movie clip",
    ".mkv": "video movie",
    ".mp3": "audio song recording",
    ".wav": "audio recording",
    ".zip": "archive compressed bundle",
    ".rar": "archive compressed bundle",
    ".7z": "archive compressed bundle",
    ".py": "python source code",
    ".java": "java source code",
}
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_TEXT_SNIPPET_EXTS = frozenset({".txt", ".md", ".csv", ".json", ".py", ".java"})


def _get_embedding_model() -> str:
    try:
        from core import jarvis_config
        jarvis_config.apply_env_defaults()
    except Exception:
        pass
    return os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001").strip() or "gemini-embedding-001"


def _get_reader_models() -> list[str]:
    """Return ordered Gemini models for fast, accurate non-opening binary document/image reading."""
    try:
        from core import jarvis_config
        jarvis_config.apply_env_defaults()
    except Exception:
        pass
    fast_m = os.getenv("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
    planner_m = os.getenv("DESKTOP_PLANNER_MODEL", "gemini-3.5-flash").strip() or "gemini-3.5-flash"
    return list(dict.fromkeys([fast_m, planner_m]))


def _semantic_search_enabled() -> bool:
    val = os.getenv("GEMINI_SEMANTIC_FILE_SEARCH", "1").strip().lower()
    return val not in ("0", "false", "no", "off")


def _load_api_keys_fast() -> list[str]:
    try:
        from core import jarvis_config
        return jarvis_config.load_gemini_keys()
    except Exception:
        keys = []
        for k in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GOOGLE_API_KEY"):
            v = os.getenv(k, "").strip()
            if v and v not in keys:
                keys.append(v)
        return keys


def _get_semantic_cache_path() -> pathlib.Path:
    try:
        from core import jarvis_config
        return jarvis_config.get_user_config_dir() / "semantic_file_vectors.json"
    except Exception:
        appdata = os.environ.get("APPDATA", "").strip()
        base = pathlib.Path(appdata) / "Jarvis-Beta" if appdata else pathlib.Path.home() / ".jarvis-beta"
        return base / "semantic_file_vectors.json"


def _build_semantic_descriptor(name: str, path: str, ext: str, size_bytes: int) -> str:
    stem = os.path.splitext(name)[0]
    words = _CAMEL_SPLIT_RE.sub(" ", stem).replace("_", " ").replace("-", " ").replace(".", " ")
    words = " ".join(words.split())
    rel_parts = pathlib.Path(os.path.dirname(path)).parts[-3:]
    folder_ctx = " / ".join(p for p in rel_parts if p and ":" not in p)
    kind_lbl = _EXT_SEMANTIC_LABELS.get(ext.lower(), ext.lstrip(".") or "file")
    desc = f"{words} ({kind_lbl}) | folder: {folder_ctx} | filename: {name}"
    if ext.lower() in _TEXT_SNIPPET_EXTS and 0 < size_bytes <= 16384:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                head = " ".join(f.read(240).split())[:180]
            if head:
                desc = f"{desc} | content: {head}"
        except OSError:
            pass
    return desc


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(float(x) * float(x) for x in vec))
    if norm <= 1e-12:
        return [0.0 for _ in vec]
    inv = 1.0 / norm
    return [round(float(x) * inv, 6) for x in vec]


def _cosine_dot(a: list[float], b: list[float]) -> float:
    if not a or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


class _SemanticFileIndex:
    """Disk-cached Gemini embedding store for meaning-based local file retrieval."""

    def __init__(self, dims: int = 256, max_cached: int = 2500):
        self._dims = dims
        self._max_cached = max_cached
        self._lock = threading.RLock()
        self._loaded_key: tuple[str, int] | None = None
        self._vecs: dict[str, tuple[str, list[float]]] = {}
        self._cooldown_until: float = 0.0

    def _ensure_loaded(self, model: str) -> None:
        key = (model, self._dims)
        with self._lock:
            if self._loaded_key == key:
                return
            self._loaded_key = key
            self._vecs = {}
            cpath = _get_semantic_cache_path()
            if not cpath.exists():
                return
            try:
                data = json.loads(cpath.read_text(encoding="utf-8"))
                if data.get("model") != model or int(data.get("dims") or 0) != self._dims:
                    return
                raw_items = data.get("items") or {}
                if isinstance(raw_items, dict):
                    for pk, entry in raw_items.items():
                        if isinstance(entry, dict) and isinstance(entry.get("v"), list) and len(entry["v"]) == self._dims:
                            self._vecs[str(pk)] = (str(entry.get("sig") or ""), [float(x) for x in entry["v"]])
            except Exception:
                pass

    def _save_to_disk(self, model: str) -> None:
        with self._lock:
            if self._loaded_key != (model, self._dims):
                return
            items_copy = dict(list(self._vecs.items())[-self._max_cached:])
        cpath = _get_semantic_cache_path()
        try:
            cpath.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "model": model,
                "dims": self._dims,
                "items": {k: {"sig": sig, "v": vec} for k, (sig, vec) in items_copy.items()},
            }
            tmp = cpath.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, cpath)
        except Exception:
            pass

    @staticmethod
    def _is_v2_model(model: str) -> bool:
        return "embedding-2" in model.lower()

    def _embed_batch(self, texts: list[str], *, task_type: str, model: str, api_key: str, timeout: float = 3.5) -> list[list[float]] | None:
        if not texts:
            return []
        is_v2 = self._is_v2_model(model)
        task_prefix = "retrieval_query | query:" if "QUERY" in task_type else "retrieval_document | content:"
        reqs = []
        for t in texts:
            rendered = f"task: {task_prefix} {t}" if is_v2 else t
            item: dict = {
                "model": f"models/{model}",
                "content": {"parts": [{"text": rendered}]},
                "outputDimensionality": self._dims,
            }
            if not is_v2:
                item["taskType"] = task_type
            reqs.append(item)
        body = json.dumps({"requests": reqs}).encode("utf-8")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents?key={api_key}"
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        embs = data.get("embeddings") or []
        if len(embs) != len(texts):
            return None
        return [_l2_normalize([float(x) for x in (e.get("values") or [])]) for e in embs]

    def _embed_query(self, query_text: str, *, model: str, keys: list[str], timeout: float = 2.8) -> list[float] | None:
        if time.monotonic() < self._cooldown_until:
            return None
        is_v2 = self._is_v2_model(model)
        rendered = f"task: retrieval_query | query: {query_text}" if is_v2 else query_text
        payload: dict = {
            "model": f"models/{model}",
            "content": {"parts": [{"text": rendered}]},
            "outputDimensionality": self._dims,
        }
        if not is_v2:
            payload["taskType"] = "RETRIEVAL_QUERY"
        body = json.dumps(payload).encode("utf-8")
        for api_key in keys[:2]:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent?key={api_key}"
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                vals = ((data.get("embedding") or {}).get("values")) or []
                if len(vals) == self._dims:
                    return _l2_normalize([float(x) for x in vals])
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    continue
                if e.code in (404, 429):
                    self._cooldown_until = time.monotonic() + 60.0
                    break
            except Exception:
                self._cooldown_until = time.monotonic() + 15.0
                break
        return None

    def ensure_documents_embedded(self, entries: list[tuple], *, max_new: int = 100, timeout: float = 3.5) -> int:
        if not entries or time.monotonic() < self._cooldown_until:
            return 0
        model = _get_embedding_model()
        keys = _load_api_keys_fast()
        if not keys:
            return 0
        self._ensure_loaded(model)
        missing: list[tuple[str, str, str]] = []
        with self._lock:
            for nm, _nl, _stem, _fold, _cmp, ext, fp, _dlow, mtime, size, _depth in entries:
                pk = fp.lower()
                sig = f"{int(mtime)}_{size}"
                prev = self._vecs.get(pk)
                if prev is not None and prev[0] == sig:
                    continue
                missing.append((pk, sig, _build_semantic_descriptor(nm, fp, ext, size)))
                if len(missing) >= max_new:
                    break
        if not missing:
            return 0
        added = 0
        for start in range(0, len(missing), 100):
            batch = missing[start:start + 100]
            texts = [x[2] for x in batch]
            vecs = None
            for api_key in keys[:2]:
                try:
                    vecs = self._embed_batch(texts, task_type="RETRIEVAL_DOCUMENT", model=model, api_key=api_key, timeout=timeout)
                    if vecs is not None:
                        break
                except urllib.error.HTTPError as e:
                    if e.code in (401, 403):
                        continue
                    if e.code in (404, 429):
                        self._cooldown_until = time.monotonic() + 60.0
                        break
                except Exception:
                    self._cooldown_until = time.monotonic() + 15.0
                    break
            if not vecs:
                break
            with self._lock:
                for (pk, sig, _desc), vec in zip(batch, vecs):
                    if len(vec) == self._dims:
                        self._vecs[pk] = (sig, vec)
                        added += 1
        if added:
            self._save_to_disk(model)
        return added

    def rank_candidates(self, query_text: str, entries: list[tuple], *, limit: int = 8, candidate_limit: int = 96) -> list[dict]:
        q_clean = " ".join(str(query_text or "").split())
        if not q_clean or not entries or not _semantic_search_enabled():
            return []
        keys = _load_api_keys_fast()
        if not keys:
            return []
        model = _get_embedding_model()
        self._ensure_loaded(model)
        # Prioritize newest & shallower candidate files for any missing embeddings
        sorted_cands = sorted(entries, key=lambda e: (e[10], -e[8]))[:max(20, candidate_limit)]
        self.ensure_documents_embedded(sorted_cands, max_new=min(100, max(20, candidate_limit)), timeout=3.0)
        q_vec = self._embed_query(q_clean, model=model, keys=keys, timeout=2.5)
        if not q_vec:
            return []
        scored: list[tuple[tuple[float, float], dict]] = []
        now_t = time.time()
        with self._lock:
            vecs_snap = dict(self._vecs)
        for nm, _nl, _stem, _fold, _cmp, ext, fp, _dlow, mtime, size, _depth in entries:
            item = vecs_snap.get(fp.lower())
            if item is None:
                continue
            sim = _cosine_dot(q_vec, item[1])
            if sim < 0.50:
                continue
            recency_bonus = 0.015 if (now_t - mtime) < 7 * 86400.0 else 0.0
            scored.append((
                (sim + recency_bonus, mtime),
                {
                    "name": nm,
                    "path": fp,
                    "folder": os.path.dirname(fp),
                    "ext": ext,
                    "size_bytes": size,
                    "mtime": mtime,
                    "modified": _dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M"),
                    "tier": 3,
                    "semantic_score": round(sim, 3),
                    "via": "semantic",
                },
            ))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [item for _k, item in scored[:max(1, int(limit or 8))]]


_SEMANTIC_INDEX = _SemanticFileIndex(dims=256, max_cached=2500)


def warm_semantic_index(max_files: int = 250) -> int:
    """Asynchronously embed uncached standard user files so semantic lookup needs only 1 query call."""
    if not _semantic_search_enabled() or not _load_api_keys_fast():
        return 0
    entries: list[tuple] = []
    seen: set[str] = set()
    for root_dir, _rank in get_search_roots("", include_extra_user_dirs=False):
        for ent in _DISK_INDEX.get_root_entries(root_dir):
            pk = ent[6].lower()
            if pk not in seen:
                seen.add(pk)
                entries.append(ent)
    entries.sort(key=lambda e: (e[10], -e[8]))
    return _SEMANTIC_INDEX.ensure_documents_embedded(entries[:max_files], max_new=max_files, timeout=4.0)


def _resolve_effective_roots(folder_hint: str, extra_roots: Iterable[str] | None) -> list[tuple[str, int]]:
    if extra_roots is not None:
        all_er = [(os.path.normpath(r), i) for i, r in enumerate(extra_roots) if os.path.isdir(r)]
        fh = str(folder_hint or "").strip().strip('"').strip("'").lower()
        if fh and all_er:
            fh_norm = os.path.normpath(fh).lower()
            filtered = [
                (r, i) for r, i in all_er
                if r.lower() == fh_norm or os.path.basename(r).lower() == fh
            ]
            if filtered:
                return filtered
        return all_er
    return get_search_roots(folder_hint, include_extra_user_dirs=False)


def search_files_semantic(
    query: str,
    *,
    file_type: str = "",
    time_filter: str = "",
    folder: str = "",
    limit: int = 8,
    extra_roots: Iterable[str] | None = None,
    force_refresh: bool = False,
    now_ts: float | None = None,
) -> list[dict]:
    """Meaning-based Gemini embedding search over disk files respecting folder, extension, and time filters."""
    if not _semantic_search_enabled():
        return []
    parsed = parse_natural_file_query(query=query, file_type=file_type, time_filter=time_filter, folder=folder)
    q_txt = (parsed["query"] or parsed["raw_query"]).strip()
    if len(q_txt) < 2:
        return []
    allowed_exts = _resolve_extensions(parsed["file_type"])
    t_min, t_max = _resolve_time_bounds(parsed["time_filter"], now_ts=now_ts)

    roots = _resolve_effective_roots(parsed["folder"], extra_roots)

    candidates: list[tuple] = []
    seen: set[str] = set()
    for root_dir, _rank in roots:
        for rec in _DISK_INDEX.get_root_entries(root_dir, force_refresh=force_refresh):
            pk = rec[6].lower()
            if pk in seen:
                continue
            mtime = rec[8]
            ext = rec[5]
            if t_min is not None and mtime < t_min:
                continue
            if t_max is not None and mtime >= t_max:
                continue
            if allowed_exts is not None and ext not in allowed_exts:
                continue
            seen.add(pk)
            candidates.append(rec)
    return _SEMANTIC_INDEX.rank_candidates(q_txt, candidates, limit=limit)


def warm_index() -> int:
    """Pre-warm fast user file index asynchronously."""
    return _DISK_INDEX.warm()


def invalidate_index(folder: str = "") -> None:
    """Invalidate cached directory snapshot after moves/edits."""
    _DISK_INDEX.invalidate(folder)


def _resolve_extensions(file_type: str) -> frozenset[str] | None:
    ft = str(file_type or "").strip().lower().lstrip(".")
    if not ft or ft in ("any", "all", "file", "files"):
        return None
    if ft in FILE_TYPE_EXTENSIONS:
        return FILE_TYPE_EXTENSIONS[ft]
    return frozenset({f".{ft}"})


def _resolve_time_bounds(time_filter: str, now_ts: float | None = None) -> tuple[float | None, float | None]:
    tf = " ".join(str(time_filter or "").strip().lower().split())
    if not tf:
        return None, None
    now = time.time() if now_ts is None else float(now_ts)
    local_now = _dt.datetime.fromtimestamp(now)
    midnight_today = local_now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

    if tf in ("today", "this day"):
        return midnight_today, None
    if tf == "yesterday":
        return midnight_today - 86400.0, midnight_today
    if tf in ("recent", "latest", "just now", "last_hour", "last hour", "hour", "1h"):
        return now - 7200.0 if tf in ("recent", "latest") else now - 3600.0, None
    if tf in ("week", "this week", "7_days", "last 7 days", "last week"):
        return now - 7 * 86400.0, None
    if tf in ("month", "this month", "30_days", "last month"):
        return now - 30 * 86400.0, None
    return None, None


def parse_natural_file_query(
    query: str = "",
    file_type: str = "",
    time_filter: str = "",
    folder: str = "",
) -> dict[str, str]:
    """Normalize structured or natural-language queries like 'the PDF I downloaded today' cleanly."""
    q_raw = re.sub(r"\.\.\.*$", "", str(query or "").strip().strip('"').strip("'")).strip()
    ft = str(file_type or "").strip().lower()
    tf = str(time_filter or "").strip().lower()
    fld = str(folder or "").strip()

    low = " ".join(q_raw.lower().split())
    if not tf:
        if "yesterday" in low:
            tf = "yesterday"
        elif "today" in low:
            tf = "today"
        elif any(p in low for p in ("last hour", "just downloaded", "recent")):
            tf = "recent"
        elif "last week" in low or "this week" in low:
            tf = "week"

    if not fld:
        for fn in STANDARD_USER_FOLDERS:
            if re.search(rf"\b{fn.lower()}\b|\bdownloaded\b", low) and fn == "Downloads":
                if "downloaded" in low or "downloads" in low:
                    fld = "Downloads"
                    break
            elif re.search(rf"\b{fn.lower()}\b", low):
                fld = fn
                break

    if not ft and low:
        m_ext = re.search(r"\.([a-z0-9]{2,5})\b", low)
        if m_ext:
            ft = m_ext.group(1)
        else:
            for k in ("pdf", "pptx", "ppt", "docx", "doc", "xlsx", "excel", "spreadsheet", "presentation", "slides", "image", "photo", "picture", "screenshot", "video", "audio", "zip", "archive"):
                if re.search(rf"\b{k}s?\b", low):
                    ft = k
                    break

    # Clean search keywords while keeping exact filenames like 'main.java'
    raw_toks = re.findall(r"[a-z0-9\u0c00-\u0c7f._-]+", low)
    kept = []
    for tok in raw_toks:
        tl = tok.lower()
        if tl in _QUERY_STOPWORDS:
            continue
        if "." not in tl and ft and tl in (ft, f"{ft}s"):
            continue
        if fld and tl in (fld.lower(),):
            continue
        kept.append(tok)
    clean_q = " ".join(kept).strip()

    return {
        "query": clean_q,
        "raw_query": q_raw,
        "file_type": ft,
        "time_filter": tf,
        "folder": fld,
    }


_GENERIC_DESCRIPTOR_TOKENS: frozenset[str] = frozenset({
    "card", "cards", "copy", "copies", "id", "number", "no", "details", "detail",
    "info", "information", "page", "pages", "scan", "scanned", "version", "edition",
    "original", "latest", "updated", "new", "form", "slip", "receipt", "bill",
    "certificate", "letter", "sheet", "pass",
})


def _stem_word_set(raw_name: str) -> set[str]:
    """Split camelCase and delimiters into normalized word tokens for accurate whole-word matching."""
    stem_raw = os.path.splitext(str(raw_name or ""))[0]
    split = _CAMEL_SPLIT_RE.sub(" ", stem_raw)
    return {w for w in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", _fold_ascii(split)) if w}


def _deduplicate_same_folder_copies(hits: list[dict]) -> list[dict]:
    """Collapse exact-size numbered browser duplicates like 'doc (1).pdf' and 'doc.pdf' in the same folder."""
    seen: set[tuple[str, str, str, int]] = set()
    out: list[dict] = []
    for h in hits:
        sz = int(h.get("size_bytes") or 0)
        nm_low = str(h.get("name") or "").lower()
        stem_low, ext = os.path.splitext(nm_low)
        base_stem = re.sub(r"\s*\(\d+\)\s*$", "", stem_low).strip()
        fld_low = str(h.get("folder") or "").lower()
        sig = (fld_low, base_stem, ext, sz)
        if sz > 0 and sig in seen:
            continue
        if sz > 0:
            seen.add(sig)
        out.append(h)
    return out


def search_files(
    query: str = "",
    *,
    file_type: str = "",
    time_filter: str = "",
    folder: str = "",
    limit: int = 8,
    search_extra_dirs: bool = True,
    extra_roots: Iterable[str] | None = None,
    force_refresh: bool = False,
    now_ts: float | None = None,
    allow_semantic: bool = True,
) -> list[dict]:
    """Search user disk folders quickly with whole-word/stem/token/recency ranking and Gemini semantic fallback."""
    parsed = parse_natural_file_query(query=query, file_type=file_type, time_filter=time_filter, folder=folder)
    q_eff = parsed["query"]
    q_raw_low = " ".join(parsed["raw_query"].lower().split())
    allowed_exts = _resolve_extensions(parsed["file_type"])
    t_min, t_max = _resolve_time_bounds(parsed["time_filter"], now_ts=now_ts)

    q_toks = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", _fold_ascii(q_eff)) if len(t) >= 2]
    q_compact = _fold_ascii(re.sub(r"[^a-z0-9\u0c00-\u0c7f]+", "", q_eff))
    core_toks = [t for t in q_toks if t not in _GENERIC_DESCRIPTOR_TOKENS]
    exact_ext = os.path.splitext(q_raw_low)[1].lower() if "." in q_raw_low else ""

    def _entry_dict(nm: str, fp: str, ext: str, size: int, mtime: float, tier: int) -> dict:
        return {
            "name": nm,
            "path": fp,
            "folder": os.path.dirname(fp),
            "ext": ext,
            "size_bytes": size,
            "mtime": mtime,
            "modified": _dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M"),
            "tier": tier,
        }

    def _scan_roots(roots_list: list[tuple[str, int]], *, use_core_only: bool = False) -> None:
        toks_target = core_toks if use_core_only else q_toks
        for root_dir, root_rank in roots_list:
            entries = _DISK_INDEX.get_root_entries(root_dir, force_refresh=force_refresh)
            for nm, nl, stem, fold, compact, ext, fp, dir_low, mtime, size, depth in entries:
                fp_key = fp.lower()
                if fp_key in seen_paths:
                    continue
                if t_min is not None and mtime < t_min:
                    continue
                if t_max is not None and mtime >= t_max:
                    continue
                if allowed_exts is not None and ext not in allowed_exts:
                    continue

                stem_words = _stem_word_set(nm) if toks_target else set()

                if use_core_only:
                    if not toks_target:
                        continue
                    all_word = all(t in stem_words for t in toks_target)
                    all_long_fold = all(t in stem_words or (len(t) >= 5 and t in fold) for t in toks_target)
                    if all_word:
                        tier = 2 if (not exact_ext or ext == exact_ext) else 3
                    elif all_long_fold:
                        tier = 3
                    else:
                        continue
                elif not q_eff and not q_raw_low:
                    tier = 4
                elif q_raw_low and nl == q_raw_low:
                    tier = 0
                elif q_eff and (nl == q_eff or stem == q_eff):
                    tier = 1
                elif q_toks and all(t in stem_words for t in q_toks):
                    tier = 2 if (not exact_ext or ext == exact_ext) else 3
                elif q_toks and all(t in stem_words or (len(t) >= 4 and t in fold) for t in q_toks):
                    tier = 2 if (q_eff in nl and (not exact_ext or ext == exact_ext)) else 3
                elif len(q_compact) >= 4 and q_compact in compact:
                    tier = 3
                elif q_eff and (q_eff in nl):
                    # Sub-word substring only (e.g. 'pan' inside 'panel.css'); kept strictly behind whole-word matches
                    tier = 4
                elif q_toks and all(t in fold for t in q_toks):
                    tier = 4
                elif not q_toks and len(q_compact) < 2 and (allowed_exts is not None or t_min is not None):
                    tier = 4
                else:
                    continue

                seen_paths.add(fp_key)
                scored.append(((tier, depth, root_rank, -mtime), _entry_dict(nm, fp, ext, size, mtime, tier)))

    scored: list[tuple[tuple[int, int, int, float], dict]] = []
    seen_paths: set[str] = set()

    if extra_roots is not None or parsed["folder"]:
        roots_std = _resolve_effective_roots(parsed["folder"], extra_roots)
        roots_extra: list[tuple[str, int]] = []
        _scan_roots(roots_std)
    else:
        roots_std = get_search_roots("", include_extra_user_dirs=False)
        _scan_roots(roots_std)
        std_keys = {r[0].lower() for r in roots_std}
        all_roots = get_search_roots("", include_extra_user_dirs=True)
        roots_extra = [r for r in all_roots if r[0].lower() not in std_keys]
        if search_extra_dirs and len(scored) < max(1, int(limit or 8)) and not any(s[0][0] <= 1 for s in scored):
            if roots_extra:
                _scan_roots(roots_extra)

    # Multi-word descriptor fallback (e.g. 'PAN card' -> matches 'SAI_PAN_UPDATED.pdf' when 'card' isn't in filename)
    if (
        not any(s[0][0] <= 3 for s in scored)
        and len(q_toks) >= 2
        and core_toks
        and len(core_toks) < len(q_toks)
    ):
        _scan_roots(roots_std, use_core_only=True)
        if search_extra_dirs and roots_extra and not any(s[0][0] <= 3 for s in scored):
            _scan_roots(roots_extra, use_core_only=True)

    # Exclude weak intra-word substring noise ('panel.css' for 'PAN') when real word/stem matches exist
    if q_toks and any(s[0][0] <= 3 for s in scored):
        scored = [s for s in scored if s[0][0] <= 3]

    scored.sort(key=lambda x: x[0])
    deduped = _deduplicate_same_folder_copies([item for _k, item in scored])
    results = deduped[:max(1, int(limit or 8))]
    if (
        not results
        and allow_semantic
        and len(parsed["query"]) >= 2
        and _semantic_search_enabled()
    ):
        results = search_files_semantic(
            query=query,
            file_type=file_type,
            time_filter=time_filter,
            folder=folder,
            limit=limit,
            extra_roots=extra_roots,
            force_refresh=force_refresh,
            now_ts=now_ts,
        )
    return results


def _has_ambiguous_candidates(group: list[dict], parsed_folder: str) -> bool:
    """Return True when a candidate group represents genuinely distinct files or different-version copies across folders."""
    if len(group) <= 1:
        return False
    distinct_names = {str(h.get("name") or "").lower() for h in group}
    if len(distinct_names) > 1:
        return True
    if not parsed_folder:
        versions = {
            (int(h.get("size_bytes") or 0), int(float(h.get("mtime") or 0.0) // 10))
            for h in group
        }
        if len(versions) > 1:
            return True
    return False


def find_best_file(
    query: str = "",
    *,
    file_type: str = "",
    time_filter: str = "",
    folder: str = "",
    extra_roots: Iterable[str] | None = None,
    allow_semantic: bool = True,
) -> tuple[dict | None, list[dict]]:
    """Return (single_best_match_dict, candidates_or_ambiguous_list)."""
    hits = search_files(
        query=query,
        file_type=file_type,
        time_filter=time_filter,
        folder=folder,
        limit=10,
        extra_roots=extra_roots,
        allow_semantic=False,
    )
    if not hits:
        # Refresh only if standard roots haven't been refreshed very recently
        std_roots = (
            [(os.path.normpath(r), i) for i, r in enumerate(extra_roots)]
            if extra_roots is not None
            else get_search_roots(folder, include_extra_user_dirs=False)
        )
        need_refresh = any(_DISK_INDEX.last_scanned_age(r) > 5.0 for r, _ in std_roots)
        if need_refresh:
            hits = search_files(
                query=query,
                file_type=file_type,
                time_filter=time_filter,
                folder=folder,
                limit=10,
                extra_roots=extra_roots,
                force_refresh=True,
                allow_semantic=False,
            )
    if not hits and allow_semantic:
        parsed_sem = parse_natural_file_query(query=query, file_type=file_type, time_filter=time_filter, folder=folder)
        if len(parsed_sem["query"]) >= 2:
            sem_hits = search_files_semantic(
                query=query,
                file_type=file_type,
                time_filter=time_filter,
                folder=folder,
                limit=8,
                extra_roots=extra_roots,
            )
            if sem_hits:
                core_sem_toks = [
                    t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", _fold_ascii(parsed_sem["query"]))
                    if len(t) >= 2
                    and t not in _GENERIC_DESCRIPTOR_TOKENS
                    and t not in _QUERY_STOPWORDS
                    and t not in {"at", "by", "as", "is", "be", "do", "go", "so", "up", "no"}
                ]
                lex_hits: list[dict] = []
                if core_sem_toks:
                    lex_hits = [
                        h for h in sem_hits
                        if any(
                            t in _stem_word_set(h.get("name", ""))
                            or t in _stem_word_set(os.path.basename(os.path.dirname(h.get("path", ""))))
                            for t in core_sem_toks
                        )
                    ]
                    if lex_hits:
                        sem_hits = lex_hits
                top_s = sem_hits[0]
                top_sc = float(top_s.get("semantic_score") or 0.0)
                if not lex_hits and top_sc < 0.60:
                    return None, []
                min_keep = max(0.56 if not lex_hits else 0.50, top_sc - 0.032)
                sem_hits = [
                    h for i, h in enumerate(sem_hits)
                    if i == 0 or float(h.get("semantic_score") or 0.0) >= min_keep
                ]
                sem_hits = _deduplicate_same_folder_copies(sem_hits)
                if len(sem_hits) == 1:
                    return sem_hits[0], sem_hits
                sec_sc = float(sem_hits[1].get("semantic_score") or 0.0) if len(sem_hits) > 1 else 0.0
                if top_sc >= 0.58 and (top_sc - sec_sc) >= 0.045:
                    return top_s, sem_hits
                return None, sem_hits[:8]
    if not hits:
        return None, []
    top = hits[0]
    if len(hits) == 1:
        return top, hits
    parsed = parse_natural_file_query(query=query, file_type=file_type, time_filter=time_filter, folder=folder)
    # If exact/stem filename match or strongly newest top-tier single winner:
    if top["tier"] in (0, 1):
        same_top = [h for h in hits if h["tier"] == top["tier"]]
        if _has_ambiguous_candidates(same_top, parsed["folder"]):
            return None, same_top[:8]
        # If user gave an extensionless stem (e.g. 'resume') and newer versioned siblings exist ('resume_2026.pdf'), offer choice
        q_eff = parsed["query"]
        if top["tier"] == 1 and q_eff and "." not in parsed["raw_query"]:
            top_mt = float(top.get("mtime") or 0.0)
            newer_siblings = [
                h for h in hits[1:]
                if float(h.get("mtime") or 0.0) > top_mt + 2.0
                and str(h.get("name") or "").lower().startswith(tuple(f"{q_eff}{sep}" for sep in (" ", "_", "-")))
            ]
            if newer_siblings:
                combined = [top, *newer_siblings]
                return None, combined[:8]
        return top, hits
    # Pure recency / type query ("open the PDF I downloaded today" vs generic "open pdf"):
    if not parsed["query"] and (parsed["time_filter"] or parsed["file_type"]):
        q_raw_low = " ".join(parsed["raw_query"].lower().split())
        has_recency_intent = bool(parsed["time_filter"]) or any(
            cue in q_raw_low for cue in ("latest", "newest", "most recent", "recent", "downloaded", "first", "top")
        )
        if not has_recency_intent and _has_ambiguous_candidates(hits, parsed["folder"]):
            return None, hits[:8]
        return top, hits
    same_tier = [h for h in hits if h["tier"] == top["tier"]]
    if _has_ambiguous_candidates(same_tier, parsed["folder"]):
        return None, same_tier[:8]
    return top, hits


def open_file_on_disk(path: str) -> dict:
    """Open an existing non-sensitive local file using Windows default application."""
    if not path or not os.path.isfile(path):
        return {"ok": False, "error": f"File does not exist: {path}"}
    if is_sensitive_file(path):
        return {"ok": False, "error": "Refused to open protected key/secret file."}
    try:
        os.startfile(path)
        return {"ok": True, "opened": os.path.basename(path), "path": path}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "path": path}


# --- Confirmation-Gated Safe Downloads Organizer ---

_ORG_LOCK = threading.Lock()
_PENDING_ORG_PLAN: dict | None = None


def _get_undo_manifest_path() -> pathlib.Path:
    try:
        from core import jarvis_config
        return jarvis_config.get_user_config_dir() / "downloads_organize_undo.json"
    except Exception:
        appdata = os.environ.get("APPDATA", "").strip()
        base = pathlib.Path(appdata) / "Jarvis-Beta" if appdata else pathlib.Path.home() / ".jarvis-beta"
        return base / "downloads_organize_undo.json"


def _classify_download_ext(ext: str, allowed_categories: set[str] | None = None) -> str | None:
    el = ext.lower()
    for cat, exts in DOWNLOAD_ORGANIZE_CATEGORIES.items():
        if el in exts:
            if allowed_categories is not None and cat.lower() not in allowed_categories:
                return None
            return cat
    return None


def _unique_dest_path(target_dir: str, filename: str, reserved_targets: set[str]) -> str:
    stem, ext = os.path.splitext(filename)
    cand = os.path.join(target_dir, filename)
    idx = 1
    while cand.lower() in reserved_targets or os.path.exists(cand):
        cand = os.path.join(target_dir, f"{stem} ({idx}){ext}")
        idx += 1
    reserved_targets.add(cand.lower())
    return cand


def _build_downloads_plan(downloads_dir: str, categories: list[str] | None = None) -> dict:
    allowed = {str(c).strip().lower() for c in categories if str(c).strip()} if categories else None
    moves: list[dict] = []
    by_category: dict[str, list[str]] = {}
    reserved: set[str] = set()

    if not os.path.isdir(downloads_dir):
        return {"ok": False, "error": f"Downloads folder not found: {downloads_dir}", "moves": [], "by_category": {}}

    try:
        with os.scandir(downloads_dir) as it:
            for ent in it:
                try:
                    if not ent.is_file(follow_symlinks=False):
                        continue
                    nm = ent.name
                    if nm.startswith((".", "~$")) or nm.lower() in ("desktop.ini", "thumbs.db"):
                        continue
                    ext = os.path.splitext(nm)[1].lower()
                    if not ext or ext in _SKIP_TEMP_EXTENSIONS:
                        continue
                    cat = _classify_download_ext(ext, allowed)
                    if not cat:
                        continue
                    dst_dir = os.path.join(downloads_dir, cat)
                    dst_path = _unique_dest_path(dst_dir, nm, reserved)
                    moves.append({
                        "src": ent.path,
                        "dst": dst_path,
                        "category": cat,
                        "name": nm,
                    })
                    by_category.setdefault(cat, []).append(nm)
                except OSError:
                    continue
    except OSError as exc:
        return {"ok": False, "error": str(exc), "moves": [], "by_category": {}}

    summary = {
        cat: {"count": len(names), "sample": names[:5]}
        for cat, names in sorted(by_category.items())
    }
    return {
        "ok": True,
        "downloads_dir": downloads_dir,
        "total_files": len(moves),
        "summary": summary,
        "moves": moves,
    }


def organize_downloads(
    action: str = "preview",
    *,
    confirm: bool = False,
    categories: list[str] | None = None,
    downloads_dir: str = "",
) -> dict:
    """Preview, confirmation-gated apply, or undo organization of top-level Downloads files."""
    global _PENDING_ORG_PLAN
    act = str(action or "preview").strip().lower()
    dl_dir = get_downloads_dir(downloads_dir)

    if act == "undo":
        manifest_path = _get_undo_manifest_path()
        if not manifest_path.exists():
            return {"ok": False, "error": "No recent Downloads organization run found to undo."}
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            return {"ok": False, "error": f"Failed to read undo manifest: {exc}"}
        moved_back = 0
        skipped: list[dict] = []
        created_dirs: set[str] = set()
        for item in reversed(data.get("moved", [])):
            src = item.get("src", "")
            dst = item.get("dst", "")
            if dst and os.path.exists(dst):
                created_dirs.add(os.path.dirname(dst))
                target_restore = src
                if os.path.exists(target_restore):
                    target_restore = _unique_dest_path(os.path.dirname(src), os.path.basename(src), set())
                try:
                    shutil.move(dst, target_restore)
                    moved_back += 1
                except OSError as exc:
                    skipped.append({"file": os.path.basename(dst), "error": str(exc)})
        # Remove now-empty category folders cleanly
        for d in created_dirs:
            try:
                if os.path.isdir(d) and not os.listdir(d):
                    os.rmdir(d)
            except OSError:
                pass
        try:
            manifest_path.unlink(missing_ok=True)
        except OSError:
            pass
        invalidate_index(dl_dir)
        return {
            "ok": True,
            "action": "undo",
            "restored_count": moved_back,
            "skipped": skipped,
        }

    # Always require explicit confirmation AND prior preview plan before moving files!
    if act in ("apply", "execute", "run", "clean"):
        with _ORG_LOCK:
            pending = _PENDING_ORG_PLAN
            pending_fresh = (
                pending is not None
                and pending.get("downloads_dir", "").lower() == dl_dir.lower()
                and (time.monotonic() - float(pending.get("created_at", 0.0))) <= 300.0
            )
            if not confirm or not pending_fresh:
                act = "preview"
            else:
                plan_moves = list(pending.get("moves") or [])
                _PENDING_ORG_PLAN = None

        if act != "preview":
            moved_records: list[dict] = []
            skipped_records: list[dict] = []
            counts_by_cat: dict[str, int] = {}
            for mv in plan_moves:
                src = mv["src"]
                dst = mv["dst"]
                cat = mv["category"]
                if not os.path.isfile(src):
                    continue
                try:
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    final_dst = dst
                    if os.path.exists(final_dst):
                        final_dst = _unique_dest_path(os.path.dirname(dst), os.path.basename(dst), set())
                    shutil.move(src, final_dst)
                    moved_records.append({"src": src, "dst": final_dst, "category": cat})
                    counts_by_cat[cat] = counts_by_cat.get(cat, 0) + 1
                except OSError as exc:
                    skipped_records.append({"name": mv["name"], "error": str(exc)})

            manifest_path = _get_undo_manifest_path()
            try:
                manifest_path.parent.mkdir(parents=True, exist_ok=True)
                manifest_path.write_text(
                    json.dumps({"downloads_dir": dl_dir, "moved": moved_records}, indent=2),
                    encoding="utf-8",
                )
            except OSError:
                pass
            invalidate_index(dl_dir)
            return {
                "ok": True,
                "action": "apply",
                "downloads_dir": dl_dir,
                "moved_count": len(moved_records),
                "by_category": counts_by_cat,
                "skipped": skipped_records,
                "undo_available": bool(moved_records),
            }

    # Preview mode
    plan = _build_downloads_plan(dl_dir, categories=categories)
    if not plan.get("ok"):
        return plan
    if plan["total_files"] == 0:
        with _ORG_LOCK:
            _PENDING_ORG_PLAN = None
        return {
            "ok": True,
            "action": "preview",
            "requires_confirmation": False,
            "downloads_dir": dl_dir,
            "total_files": 0,
            "summary": {},
            "note": "Downloads folder already has no unorganized loose files matching those categories.",
        }

    with _ORG_LOCK:
        _PENDING_ORG_PLAN = {
            "downloads_dir": dl_dir,
            "created_at": time.monotonic(),
            "moves": plan["moves"],
        }
    cat_summary_txt = ", ".join(f"{k}/ ({v['count']})" for k, v in plan["summary"].items())
    return {
        "ok": True,
        "action": "preview",
        "requires_confirmation": True,
        "downloads_dir": dl_dir,
        "total_files": plan["total_files"],
        "summary": plan["summary"],
        "note": (
            f"Ready to organize {plan['total_files']} loose file(s) in Downloads into category folders "
            f"({cat_summary_txt}). "
            "Ask the user to confirm before calling organize_downloads(action='apply', confirm=True)."
        ),
    }


# --- Fast WhatsApp Incoming File-Request Extractor ---

def extract_wa_file_request(message_text: str) -> dict | None:
    """Detect whether an incoming WhatsApp chat message is asking for a file and extract search terms."""
    msg = " ".join(str(message_text or "").strip().split())
    if not msg or len(msg) < 3 or len(msg) > 280:
        return None
    has_send_verb = bool(_WA_SHARE_VERBS_RE.search(msg))
    has_need_verb = bool(_WA_NEED_VERBS_RE.search(msg))
    has_file_hint = bool(_WA_FILE_HINT_RE.search(msg))
    if not ((has_send_verb or has_need_verb) and has_file_hint):
        # Also catch bare filename requests like "resume.pdf?" or "agentic trading.pdf"
        if not re.search(r"\b[a-z0-9_-]{2,}\.(?:pdf|docx?|pptx?|xlsx?|zip|rar|7z|png|jpe?g|mp4|mp3|java|py)\b", msg, re.IGNORECASE):
            return None

    low = msg.lower()
    # Extract explicit filename with extension first if present
    m_fn = re.search(
        r"([a-z0-9_\-\s]{2,80}?\.(?:pdf|docx?|pptx?|xlsx?|csv|txt|zip|rar|7z|png|jpe?g|mp4|mp3|java|py|cpp|c|html))\b",
        low,
    )
    ft = ""
    if m_fn:
        raw_fn = m_fn.group(1).strip()
        raw_fn = re.sub(
            r"^(?:(?:send|share|give|fwd|forward|attach|need|want|get|me|bro|ra|bhai|anna|plz|pls|please|that|the|my|your|our|a)\s+)+",
            "",
            raw_fn,
        ).strip()
        ext_found = os.path.splitext(raw_fn)[1].lstrip(".")
        ft = _WA_EXT_MAP.get(ext_found, ext_found)
        q_clean = parse_natural_file_query(query=raw_fn, file_type=ft)["query"]
        if q_clean or raw_fn:
            return {"query": q_clean or raw_fn, "file_type": ft, "raw_filename": raw_fn}

    # Determine extension / category hint from words
    for word, cat in _WA_EXT_MAP.items():
        if re.search(rf"\b{word}s?\b", low):
            ft = cat
            break

    # Extract meaningful topic words excluding conversational & file-request noise
    extra_noise = {
        "ra", "bey", "bhai", "anna", "dude", "yaar", "bro", "plz", "pls", "pampu",
        "pampinchu", "pampava", "pamputava", "bhej", "bhejo", "bhejna", "pettu",
        "chahiye", "kavali", "kavaali", "forward", "fwd", "attach", "upload",
        "can", "you", "could", "will", "would", "do", "need", "want", "have",
        "got", "where", "is", "are", "was", "quick", "fast", "now", "urgent",
        "urgently", "immediately", "asap", "time", "ipothundi", "mundu", "naku",
        "naaku", "oka", "okati", "chei", "chey", "mida", "meeda", "lo",
    }
    toks = re.findall(r"[a-z0-9\u0c00-\u0c7f_-]+", low)
    topic_toks: list[str] = []
    for tok in toks:
        tl = tok.lower()
        if tl in _QUERY_STOPWORDS or tl in extra_noise:
            continue
        if tl in ("pdf", "doc", "docx", "ppt", "pptx", "file", "files", "document", "documents", "slides", "presentation", "sheet", "excel", "photo", "pic", "image", "video", "archive", "zip"):
            continue
        topic_toks.append(tok)

    topic_q = " ".join(topic_toks).strip()
    if not topic_q and not ft:
        return None
    # Special strong keywords that double as both topic & file hint ("resume", "cv", "notes", "manual")
    for kw in ("resume", "cv", "syllabus", "timetable", "assignment", "manual", "notes"):
        if re.search(rf"\b{kw}\b", low) and kw not in topic_toks:
            topic_q = f"{kw} {topic_q}".strip()
    if not topic_q:
        return None
    return {"query": topic_q, "file_type": ft, "raw_filename": ""}


# --- Direct Non-Opening Disk File Content Reader ---

_READABLE_TEXT_EXTS: frozenset[str] = frozenset({
    ".txt", ".md", ".log", ".csv", ".tsv", ".json", ".yaml", ".yml", ".xml", ".sql",
    ".ini", ".cfg", ".toml", ".env.example", ".html", ".htm", ".css", ".rtf",
    ".py", ".pyw", ".java", ".js", ".ts", ".tsx", ".jsx", ".cpp", ".c", ".h", ".hpp",
    ".cs", ".go", ".rs", ".sh", ".bat", ".ps1",
})

_BINARY_IMAGE_MIME: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}

_OOXML_EXTS: frozenset[str] = frozenset({".docx", ".pptx", ".xlsx"})
_MAX_BINARY_READ_BYTES = 18 * 1024 * 1024
_MAX_TEXT_READ_BYTES = 512 * 1024
_READ_CACHE_LOCK = threading.RLock()
_READ_CONTENT_CACHE: dict[tuple[str, int, int, str], dict] = {}
_READ_CACHE_MAX = 64


def _clip_text_for_question(text: str, question: str = "", max_chars: int = 16000) -> tuple[str, bool]:
    """Normalize whitespace and keep the most relevant sections if text exceeds max_chars."""
    clean = re.sub(r"\n{3,}", "\n\n", str(text or "")).strip()
    if len(clean) <= max_chars:
        return clean, False

    q_words = [
        w for w in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", str(question or "").lower())
        if len(w) >= 3 and w not in _QUERY_STOPWORDS
    ]
    if q_words:
        lower = clean.lower()
        spans: list[tuple[int, int]] = []
        for kw in q_words[:6]:
            idx = 0
            found = 0
            while found < 4:
                pos = lower.find(kw, idx)
                if pos < 0:
                    break
                spans.append((max(0, pos - 450), min(len(clean), pos + 950)))
                idx = pos + len(kw)
                found += 1
        if spans:
            spans.sort()
            merged: list[list[int]] = [[0, min(len(clean), max_chars // 3)]]
            for s, e in spans:
                if s <= merged[-1][1] + 80:
                    merged[-1][1] = max(merged[-1][1], e)
                else:
                    merged.append([s, e])
            parts: list[str] = []
            budget = max_chars
            for s, e in merged:
                if budget <= 0:
                    break
                seg = clean[s:min(e, s + budget)].strip()
                if seg:
                    parts.append(seg)
                    budget -= len(seg) + 8
            joined = "\n...\n".join(parts).strip()
            if joined:
                return joined[:max_chars], True

    return clean[:max_chars].rstrip(), True


def _clean_markup_or_rtf(raw_text: str, ext: str) -> str:
    if ext in (".html", ".htm"):
        stripped = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1>", " ", raw_text)
        stripped = re.sub(r"(?s)<[^>]+>", " ", stripped)
        return " ".join(html.unescape(stripped).split())
    if ext == ".rtf":
        txt = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), raw_text)
        txt = re.sub(r"\{\\[*a-zA-Z]+[^}]*\}", " ", txt)
        txt = re.sub(r"\\[a-zA-Z]+-?\d*\s?", " ", txt)
        txt = txt.replace("{", " ").replace("}", " ")
        return re.sub(r"\s+", " ", txt).strip()
    return raw_text


def _read_plain_or_markup_text(path: str, ext: str, *, question: str = "", max_chars: int = 16000) -> dict:
    try:
        file_size = os.path.getsize(path)
        with open(path, "rb") as f:
            raw_bytes = f.read(_MAX_TEXT_READ_BYTES)
        raw_text = raw_bytes.decode("utf-8", errors="replace")
        if ext in (".html", ".htm", ".rtf"):
            raw_text = _clean_markup_or_rtf(raw_text, ext)
        clipped, was_clipped = _clip_text_for_question(raw_text, question=question, max_chars=max_chars)
        truncated = was_clipped or (file_size > _MAX_TEXT_READ_BYTES)
        return {
            "ok": True,
            "read": True,
            "opened": False,
            "path": path,
            "name": os.path.basename(path),
            "ext": ext,
            "via": "local_text",
            "content": clipped,
            "char_count": len(clipped),
            "truncated": truncated,
        }
    except OSError as exc:
        return {"ok": False, "read": False, "opened": False, "path": path, "error": str(exc)}


def _extract_docx_text(zf: zipfile.ZipFile) -> str:
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    names = [n for n in zf.namelist() if n == "word/document.xml"]
    extras = sorted(n for n in zf.namelist() if re.fullmatch(r"word/(?:header|footer)\d*\.xml", n))
    blocks: list[str] = []
    for xml_name in names + extras:
        try:
            root = ET.fromstring(zf.read(xml_name))
        except Exception:
            continue
        for p in root.iter(f"{w_ns}p"):
            chunks: list[str] = []
            for elem in p.iter():
                if elem.tag == f"{w_ns}t" and elem.text:
                    chunks.append(elem.text)
                elif elem.tag == f"{w_ns}tab":
                    chunks.append("\t")
                elif elem.tag == f"{w_ns}br":
                    chunks.append("\n")
            line = "".join(chunks).strip()
            if line:
                blocks.append(line)
    return "\n".join(blocks)


def _extract_pptx_text(zf: zipfile.ZipFile) -> str:
    a_ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    slides = []
    for n in zf.namelist():
        m = re.fullmatch(r"ppt/slides/slide(\d+)\.xml", n)
        if m:
            slides.append((int(m.group(1)), n))
    slides.sort(key=lambda x: x[0])

    out: list[str] = []
    for idx, sname in slides:
        lines: list[str] = []
        try:
            root = ET.fromstring(zf.read(sname))
            for p in root.iter(f"{a_ns}p"):
                txt = "".join(t.text or "" for t in p.iter(f"{a_ns}t")).strip()
                if txt:
                    lines.append(txt)
        except Exception:
            pass
        note_name = f"ppt/notesSlides/notesSlide{idx}.xml"
        if note_name in zf.namelist():
            try:
                nroot = ET.fromstring(zf.read(note_name))
                nlines = [
                    "".join(t.text or "" for t in p.iter(f"{a_ns}t")).strip()
                    for p in nroot.iter(f"{a_ns}p")
                ]
                ntext = " | ".join(x for x in nlines if x and not x.isdigit())
                if ntext:
                    lines.append(f"[Notes: {ntext}]")
            except Exception:
                pass
        if lines:
            out.append(f"[Slide {idx}]\n" + "\n".join(lines))
    return "\n\n".join(out)


def _extract_xlsx_text(zf: zipfile.ZipFile) -> str:
    main_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    s_tag = f"{{{main_ns}}}"
    shared: list[str] = []
    if "xl/sharedStrings.xml" in zf.namelist():
        try:
            sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sroot.findall(f"{s_tag}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{s_tag}t")))
        except Exception:
            pass

    sheet_names: dict[int, str] = {}
    if "xl/workbook.xml" in zf.namelist():
        try:
            wb = ET.fromstring(zf.read("xl/workbook.xml"))
            for idx, sh in enumerate(wb.iter(f"{s_tag}sheet"), 1):
                nm = sh.attrib.get("name")
                if nm:
                    sheet_names[idx] = nm
        except Exception:
            pass

    sheets = []
    for n in zf.namelist():
        m = re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", n)
        if m:
            sheets.append((int(m.group(1)), n))
    sheets.sort(key=lambda x: x[0])

    out: list[str] = []
    for idx, ws_name in sheets:
        title = sheet_names.get(idx, f"Sheet{idx}")
        rows_txt: list[str] = []
        try:
            root = ET.fromstring(zf.read(ws_name))
            for row in root.iter(f"{s_tag}row"):
                cells: list[str] = []
                for c in row.findall(f"{s_tag}c"):
                    ctype = c.attrib.get("t", "")
                    val = ""
                    if ctype == "inlineStr":
                        val = "".join(t.text or "" for t in c.iter(f"{s_tag}t"))
                    else:
                        v_el = c.find(f"{s_tag}v")
                        if v_el is not None and v_el.text is not None:
                            raw_v = v_el.text
                            if ctype == "s" and raw_v.isdigit():
                                si_i = int(raw_v)
                                val = shared[si_i] if 0 <= si_i < len(shared) else raw_v
                            else:
                                val = raw_v
                    cells.append(val.strip())
                if any(cells):
                    rows_txt.append(" | ".join(cells))
                if len(rows_txt) >= 250:
                    rows_txt.append("... (remaining rows truncated)")
                    break
        except Exception:
            continue
        if rows_txt:
            out.append(f"[Sheet: {title}]\n" + "\n".join(rows_txt))
    return "\n\n".join(out)


def _extract_ooxml_file(path: str, ext: str, *, question: str = "", max_chars: int = 16000) -> dict:
    if not zipfile.is_zipfile(path):
        return _read_plain_or_markup_text(path, ext, question=question, max_chars=max_chars)
    extractors = {
        ".docx": _extract_docx_text,
        ".pptx": _extract_pptx_text,
        ".xlsx": _extract_xlsx_text,
    }
    fn = extractors.get(ext)
    if fn is None:
        return {"ok": False, "read": False, "opened": False, "path": path, "error": f"Unsupported document type: {ext}"}
    try:
        with zipfile.ZipFile(path, "r") as zf:
            raw_text = fn(zf)
        clipped, was_clipped = _clip_text_for_question(raw_text, question=question, max_chars=max_chars)
        return {
            "ok": True,
            "read": True,
            "opened": False,
            "path": path,
            "name": os.path.basename(path),
            "ext": ext,
            "via": f"local_{ext.lstrip('.')}",
            "content": clipped,
            "char_count": len(clipped),
            "truncated": was_clipped,
        }
    except Exception as exc:
        return {"ok": False, "read": False, "opened": False, "path": path, "error": str(exc)}


def _prepare_binary_inline_payload(path: str, ext: str) -> tuple[str | None, str | None, str | None]:
    """Return (b64_data, mime_type, error_msg) keeping full readability for PDFs and images."""
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return None, None, str(exc)
    if size <= 0:
        return None, None, "File is empty."
    if size > _MAX_BINARY_READ_BYTES:
        return None, None, f"File is too large ({size / (1024 * 1024):.1f} MB) for instant inline reading."

    if ext == ".pdf":
        try:
            with open(path, "rb") as f:
                return base64.b64encode(f.read()).decode("ascii"), "application/pdf", None
        except OSError as exc:
            return None, None, str(exc)

    mime = _BINARY_IMAGE_MIME.get(ext)
    if not mime:
        return None, None, f"Unsupported binary format: {ext}"

    need_reencode = ext in (".bmp", ".tif", ".tiff") or size > (6 * 1024 * 1024)
    if not need_reencode:
        try:
            with open(path, "rb") as f:
                return base64.b64encode(f.read()).decode("ascii"), mime, None
        except OSError as exc:
            return None, None, str(exc)

    try:
        from PIL import Image
        with Image.open(path) as im:
            work = im.convert("RGB") if ext in (".tif", ".tiff") else im.copy()
            if max(work.size) > 2800:
                work.thumbnail((2800, 2800), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            out_mime = "image/png"
            work.save(buf, format="PNG")
            if buf.tell() > 7 * 1024 * 1024:
                buf = io.BytesIO()
                work.convert("RGB").save(buf, format="JPEG", quality=92)
                out_mime = "image/jpeg"
            return base64.b64encode(buf.getvalue()).decode("ascii"), out_mime, None
    except Exception as exc:
        return None, None, str(exc)


def _read_binary_via_gemini(
    path: str,
    ext: str,
    *,
    question: str = "",
    timeout: float = 6.5,
    local_ocr_fn=None,
) -> dict:
    b64_data, mime, prep_err = _prepare_binary_inline_payload(path, ext)
    if prep_err or not b64_data or not mime:
        return {"ok": False, "read": False, "opened": False, "path": path, "error": prep_err or "Failed to prepare file."}

    q_clean = " ".join(str(question or "").split())
    if q_clean:
        prompt = (
            "Inspect this full-resolution document carefully without guessing. "
            "Extract and answer the user's request accurately, quoting exact IDs, numbers, names, dates, totals, or text visible in the file. "
            "Never invent or mask characters you can read; only say a field is illegible if it is genuinely blurred or absent.\n"
            f"USER QUESTION: {q_clean}"
        )
    else:
        prompt = (
            "Inspect this full-resolution document carefully and extract all legible text and key structured details "
            "(document type, names, IDs/numbers, dates, totals, headings, bullet points) accurately without fabricating anything."
        )

    keys = _load_api_keys_fast()
    models = _get_reader_models()
    if mime.startswith("image/"):
        try:
            from features import llm_router

            mode_di, groq_keys_di = llm_router.route_config("DISK_IMAGE_PROVIDER")
            if mode_di in ("groq", "auto"):
                if groq_keys_di:
                    txt_g, model_g = llm_router.call_groq_chat(
                        feature_key="DISK_IMAGE_PROVIDER",
                        content_parts=[
                            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64_data}"}},
                            {"type": "text", "text": prompt},
                        ],
                        vision=True,
                        temperature=0.0,
                        max_tokens=1024,
                        timeout=min(float(timeout), 8.0),
                        api_keys=groq_keys_di,
                    )
                    if txt_g:
                        return {
                            "ok": True,
                            "read": True,
                            "opened": False,
                            "path": path,
                            "name": os.path.basename(path),
                            "ext": ext,
                            "via": f"groq_{model_g}",
                            "content": txt_g,
                            "char_count": len(txt_g),
                            "truncated": False,
                        }
                if mode_di == "groq":
                    keys = []
        except Exception:
            pass
    last_err = ""
    if keys and models:
        body = json.dumps({
            "contents": [{
                "role": "user",
                "parts": [
                    {"inlineData": {"mimeType": mime, "data": b64_data}},
                    {"text": prompt},
                ],
            }],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 1024},
        }).encode("utf-8")

        bad_keys: set[str] = set()
        for m_idx, model in enumerate(models):
            m_timeout = min(float(timeout), 6.5) if m_idx == 0 else min(float(timeout), 8.0)
            for api_key in keys[:3]:
                if api_key in bad_keys:
                    continue
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
                req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=m_timeout) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                    cands = data.get("candidates") or []
                    if cands:
                        parts = ((cands[0].get("content") or {}).get("parts")) or []
                        text = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
                        if text:
                            return {
                                "ok": True,
                                "read": True,
                                "opened": False,
                                "path": path,
                                "name": os.path.basename(path),
                                "ext": ext,
                                "via": f"gemini_{model}",
                                "content": text,
                                "char_count": len(text),
                                "truncated": False,
                            }
                except urllib.error.HTTPError as e:
                    last_err = f"HTTP {e.code}"
                    if e.code in (401, 403):
                        bad_keys.add(api_key)
                        continue
                    if e.code in (404, 429, 500, 502, 503, 504):
                        continue
                    break
                except Exception as exc:
                    last_err = str(exc)
                    continue

    # Offline / fallback extraction for local images AND PDFs using Windows OCR worker
    if (ext == ".pdf" or ext in _BINARY_IMAGE_MIME) and callable(local_ocr_fn):
        try:
            ocr_lines = local_ocr_fn(path) or []
            ocr_text = "\n".join(str(ln).strip() for ln in ocr_lines if str(ln).strip()).strip()
            if ocr_text:
                return {
                    "ok": True,
                    "read": True,
                    "opened": False,
                    "path": path,
                    "name": os.path.basename(path),
                    "ext": ext,
                    "via": "local_ocr",
                    "content": ocr_text,
                    "char_count": len(ocr_text),
                    "truncated": False,
                }
        except Exception:
            pass

    err_msg = last_err or ("No Gemini API key available to read binary document." if not keys else "Could not extract text from file.")
    return {"ok": False, "read": False, "opened": False, "path": path, "error": err_msg}


def read_file_content(
    path: str,
    *,
    question: str = "",
    max_chars: int = 16000,
    local_ocr_fn=None,
    timeout: float = 6.5,
) -> dict:
    """Read local document, code, or image content directly from disk WITHOUT opening any viewer app."""
    if not path or not os.path.isfile(path):
        return {"ok": False, "read": False, "opened": False, "error": f"File does not exist: {path}"}
    if is_sensitive_file(path):
        return {"ok": False, "read": False, "opened": False, "error": "Refused to read protected key/secret file."}

    q_cache_key = " ".join(str(question or "").strip().lower().split())
    cache_sig: tuple[str, int, int, str] | None = None
    try:
        st = os.stat(path)
        cache_sig = (os.path.normpath(path).lower(), int(st.st_mtime), int(st.st_size), q_cache_key)
        with _READ_CACHE_LOCK:
            hit = _READ_CONTENT_CACHE.get(cache_sig)
            if isinstance(hit, dict) and hit.get("ok"):
                out_hit = dict(hit)
                out_hit["cached"] = True
                return out_hit
    except OSError:
        cache_sig = None

    ext = os.path.splitext(path)[1].lower()
    if ext in _READABLE_TEXT_EXTS:
        res = _read_plain_or_markup_text(path, ext, question=question, max_chars=max_chars)
    elif ext in _OOXML_EXTS:
        res = _extract_ooxml_file(path, ext, question=question, max_chars=max_chars)
    elif ext == ".pdf" or ext in _BINARY_IMAGE_MIME:
        res = _read_binary_via_gemini(
            path,
            ext,
            question=question,
            timeout=timeout,
            local_ocr_fn=local_ocr_fn,
        )
    else:
        # Fallback check for unknown/extensionless plain-text files
        res = None
        try:
            with open(path, "rb") as f:
                sample = f.read(4096)
            if b"\x00" not in sample:
                res = _read_plain_or_markup_text(path, ext, question=question, max_chars=max_chars)
        except OSError as exc:
            res = {"ok": False, "read": False, "opened": False, "path": path, "error": str(exc)}
        if res is None:
            res = {
                "ok": False,
                "read": False,
                "opened": False,
                "unsupported": True,
                "path": path,
                "error": f"Unsupported binary file format '{ext or 'unknown'}' for direct text extraction.",
            }

    if cache_sig is not None and isinstance(res, dict) and res.get("ok"):
        with _READ_CACHE_LOCK:
            if len(_READ_CONTENT_CACHE) >= _READ_CACHE_MAX:
                oldest_k = next(iter(_READ_CONTENT_CACHE))
                _READ_CONTENT_CACHE.pop(oldest_k, None)
            _READ_CONTENT_CACHE[cache_sig] = dict(res)
    return res
