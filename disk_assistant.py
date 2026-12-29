"""Standalone Quick Disk File Finder, Safe Confirmation-Gated Downloads Organizer,
and Fast WhatsApp File-Request Helpers for Jarvis-Beta.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import pathlib
import re
import shutil
import threading
import time
import unicodedata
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
    ".mypy_cache", ".idea", ".vs", "contacts", "searches", "links", "saved games",
    "favorites", "3d objects", "intel", "amd", "nvidia",
})

_SKIP_TEMP_EXTENSIONS = frozenset({".tmp", ".crdownload", ".part", ".opdownload", ".download", ".lnk"})

_BLOCKED_SECRET_EXTENSIONS = frozenset({".pem", ".key", ".pfx", ".p12", ".kdbx", ".env", ".keystore", ".jks"})
_BLOCKED_SECRET_EXACT = frozenset({
    ".env", ".env.local", ".env.production", "id_rsa", "id_ed25519", "id_ecdsa",
    "credentials.json", "token.json", "secrets.json", "ntuser.dat", "desktop.ini", "thumbs.db",
})

_QUERY_STOPWORDS = frozenset({
    "a", "an", "the", "my", "this", "that", "these", "those", "any", "some",
    "file", "files", "folder", "find", "search", "open", "show", "get", "give",
    "send", "share", "attach", "forward", "please", "bro", "man", "hey", "jarvis",
    "downloaded", "download", "saved", "created", "modified", "from", "in", "on", "to",
    "today", "yesterday", "recent", "recently", "latest", "newest", "last", "week", "month",
    "me", "him", "her", "them", "you", "it", "for", "of", "and", "or", "with",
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
    """Fast root-mtime-aware recursive directory cache (no stale misses, <5ms warm lookup)."""

    def __init__(self, max_depth: int = 3, ttl_seconds: float = 10.0):
        self._max_depth = max_depth
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        # root_key -> (scanned_at, root_dir_mtime, list_of_entry_tuples)
        # entry tuple: (name_raw, name_low, stem_low, name_fold, name_compact, ext_low, path, dir_low, mtime, size)
        self._cache: dict[str, tuple[float, float, list[tuple]]] = {}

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
                            if not ent.is_file(follow_symlinks=False):
                                continue
                            if is_sensitive_file(nm):
                                continue
                            ext = os.path.splitext(nl)[1]
                            if ext in _SKIP_TEMP_EXTENSIONS:
                                continue
                            st = ent.stat(follow_symlinks=False)
                            stem = os.path.splitext(nl)[0]
                            fold = _fold_ascii(nl)
                            compact = re.sub(r"[^a-z0-9\u0c00-\u0c7f]+", "", fold)
                            entries.append((
                                nm, nl, stem, fold, compact, ext, ent.path, dir_low,
                                float(st.st_mtime), int(st.st_size), depth,
                            ))
                            if len(entries) >= max_entries:
                                break
                        except OSError:
                            continue
                    stack.extend(reversed(subdirs))
            except OSError:
                continue
        return entries

    def get_root_entries(self, root_dir: str, force_refresh: bool = False) -> list[tuple]:
        key = os.path.normpath(root_dir).lower()
        now = time.monotonic()
        try:
            dir_mtime = float(os.stat(root_dir).st_mtime)
        except OSError:
            return []

        with self._lock:
            cached = self._cache.get(key)
            if (
                not force_refresh
                and cached is not None
                and (now - cached[0]) < self._ttl
                and cached[1] == dir_mtime
            ):
                return cached[2]

        fresh = self._scan_root(root_dir)
        with self._lock:
            self._cache[key] = (now, dir_mtime, fresh)
        return fresh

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


_DISK_INDEX = _DiskFileIndex(max_depth=3, ttl_seconds=20.0)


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
) -> list[dict]:
    """Search user disk folders quickly with exact/stem/token/recency ranking."""
    parsed = parse_natural_file_query(query=query, file_type=file_type, time_filter=time_filter, folder=folder)
    q_eff = parsed["query"]
    q_raw_low = " ".join(parsed["raw_query"].lower().split())
    allowed_exts = _resolve_extensions(parsed["file_type"])
    t_min, t_max = _resolve_time_bounds(parsed["time_filter"], now_ts=now_ts)

    q_toks = [t for t in re.findall(r"[a-z0-9\u0c00-\u0c7f]+", _fold_ascii(q_eff)) if len(t) >= 2]
    q_compact = _fold_ascii(re.sub(r"[^a-z0-9\u0c00-\u0c7f]+", "", q_eff))

    # Build ordered roots (prioritize fast standard folders first, fall back to extra user dirs only when needed)
    def _scan_roots(roots_list: list[tuple[str, int]]) -> None:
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

                if not q_eff and not q_raw_low:
                    tier = 4
                elif q_raw_low and nl == q_raw_low:
                    tier = 0
                elif q_eff and (nl == q_eff or stem == q_eff):
                    tier = 1
                elif q_eff and (q_eff in nl):
                    if exact_ext and ext != exact_ext:
                        tier = 3
                    else:
                        tier = 2
                elif q_toks and all(t in fold for t in q_toks):
                    tier = 3 if (not exact_ext or ext == exact_ext) else 4
                elif len(q_compact) >= 4 and q_compact in compact:
                    tier = 3
                elif not q_toks and len(q_compact) < 2 and (allowed_exts is not None or t_min is not None):
                    tier = 4
                else:
                    continue

                seen_paths.add(fp_key)
                scored.append((
                    (tier, depth, root_rank, -mtime),
                    {
                        "name": nm,
                        "path": fp,
                        "folder": os.path.dirname(fp),
                        "ext": ext,
                        "size_bytes": size,
                        "mtime": mtime,
                        "modified": _dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M"),
                        "tier": tier,
                    },
                ))

    scored: list[tuple[tuple[int, int, int, float], dict]] = []
    seen_paths: set[str] = set()
    exact_ext = os.path.splitext(q_raw_low)[1].lower() if "." in q_raw_low else ""

    if extra_roots is not None:
        roots = [(os.path.normpath(r), i) for i, r in enumerate(extra_roots) if os.path.isdir(r)]
        _scan_roots(roots)
    elif parsed["folder"]:
        roots = get_search_roots(parsed["folder"], include_extra_user_dirs=False)
        _scan_roots(roots)
    else:
        std_roots = get_search_roots("", include_extra_user_dirs=False)
        _scan_roots(std_roots)
        if search_extra_dirs and len(scored) < max(1, int(limit or 8)) and not any(s[0][0] <= 1 for s in scored):
            std_keys = {r[0].lower() for r in std_roots}
            all_roots = get_search_roots("", include_extra_user_dirs=True)
            extra_only = [r for r in all_roots if r[0].lower() not in std_keys]
            if extra_only:
                _scan_roots(extra_only)

    scored.sort(key=lambda x: x[0])
    return [item for _k, item in scored[:max(1, int(limit or 8))]]


def find_best_file(
    query: str = "",
    *,
    file_type: str = "",
    time_filter: str = "",
    folder: str = "",
    extra_roots: Iterable[str] | None = None,
) -> tuple[dict | None, list[dict]]:
    """Return (single_best_match_dict, candidates_or_ambiguous_list)."""
    hits = search_files(
        query=query,
        file_type=file_type,
        time_filter=time_filter,
        folder=folder,
        limit=10,
        extra_roots=extra_roots,
    )
    if not hits:
        hits = search_files(
            query=query,
            file_type=file_type,
            time_filter=time_filter,
            folder=folder,
            limit=10,
            extra_roots=extra_roots,
            force_refresh=True,
        )
    if not hits:
        return None, []
    top = hits[0]
    if len(hits) == 1:
        return top, hits
    # If exact/stem filename match or strongly newest top-tier single winner:
    if top["tier"] in (0, 1):
        same_top = [h for h in hits if h["tier"] == top["tier"]]
        distinct = {h["name"].lower() for h in same_top}
        if len(distinct) == 1:
            return top, hits
        return None, same_top[:6]
    # Pure recency / type query ("open the PDF I downloaded today"): pick newest directly
    parsed = parse_natural_file_query(query=query, file_type=file_type, time_filter=time_filter, folder=folder)
    if not parsed["query"] and (parsed["time_filter"] or parsed["file_type"]):
        return top, hits
    same_tier = [h for h in hits if h["tier"] == top["tier"]]
    distinct = {h["name"].lower() for h in same_tier}
    if len(distinct) == 1:
        return top, hits
    # If multiple distinct files share the same fuzzy tier, expose matches if ambiguous
    return None, same_tier[:6]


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
        import jarvis_config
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
