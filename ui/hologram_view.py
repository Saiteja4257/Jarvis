"""Opt-in floating Hologram File View overlay (HD 2x orbital carousel with continuous growth & AA rings).

Isolated additive UI module rendering recent/matching files as high-DPI frosted midnight-blue
glass cards on a per-pixel layered Win32 window via ui.layered_window, with continuous smooth
card scaling while orbiting, analytical anti-aliased orbit rings, fluid scroll/swipe, and keyboard focus.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import ctypes as ct
from ctypes import wintypes as wt
import math
import os
import re
import threading
import time
import tkinter as tk
from typing import Any

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

try:
    import cv2 as _cv2
except Exception:
    _cv2 = None

from ui import layered_window

_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".heic", ".tif", ".tiff"})
_ORBIT_BINS = 90
_YAW_BUCKETS = 9


def _pil_to_premul_rgba(im: Image.Image) -> np.ndarray:
    """Convert any PIL image into contiguous premultiplied uint8 RGBa array for SIMD compositing."""
    return np.ascontiguousarray(np.array(im.convert("RGBa"), dtype=np.uint8))


def _perspective_matrix_for_quad(
    src_w: float,
    src_h: float,
    cx: float,
    cy: float,
    w_f: float,
    h_f: float,
    yaw: float,
) -> tuple[Any, int, int, int, int]:
    """Compute continuous subpixel perspective transform matrix and tight integer crop box."""
    x0 = math.floor(cx - w_f * 0.5) - 2
    y0 = math.floor(cy - h_f * 0.5) - 2
    bw = math.ceil(w_f) + 5
    bh = math.ceil(h_f) + 5
    px_c = cx - x0
    py_c = cy - y0
    yaw_c = max(-1.0, min(1.0, yaw))
    sq = h_f * 0.058 * abs(yaw_c)
    ix = w_f * 0.042 * abs(yaw_c)
    left = px_c - w_f * 0.5 + ix
    right = px_c + w_f * 0.5 - ix
    top = py_c - h_f * 0.5
    bot = py_c + h_f * 0.5
    src = np.float32([[0.0, 0.0], [float(src_w), 0.0], [float(src_w), float(src_h)], [0.0, float(src_h)]])
    if yaw_c < 0.0:
        dst = np.float32([[left, top + sq], [right, top], [right, bot], [left, bot - sq]])
    else:
        dst = np.float32([[left, top], [right, top + sq], [right, bot - sq], [left, bot]])
    return _cv2.getPerspectiveTransform(src, dst), x0, y0, bw, bh


def _composite_premul_rgba(
    dst_arr: np.ndarray,
    src_arr: np.ndarray,
    dx: int,
    dy: int,
    opacity: float = 1.0,
) -> None:
    """Alpha-composite premultiplied uint8 RGBa patch onto stage buffer via SIMD OpenCV."""
    sh, sw = src_arr.shape[:2]
    dh, dw = dst_arr.shape[:2]
    sx0, sy0 = max(0, dx), max(0, dy)
    sx1, sy1 = min(dw, dx + sw), min(dh, dy + sh)
    if sx1 <= sx0 or sy1 <= sy0:
        return
    ps = src_arr[sy0 - dy : sy1 - dy, sx0 - dx : sx1 - dx]
    if opacity < 0.995:
        ps = _cv2.convertScaleAbs(ps, alpha=max(0.0, float(opacity)))
    ds = dst_arr[sy0:sy1, sx0:sx1]
    inv = 255 - ps[:, :, 3:4]
    inv4 = _cv2.merge([inv, inv, inv, inv])
    ds[:] = _cv2.add(ps, _cv2.multiply(ds, inv4, scale=1.0 / 255.0))


def _perspective_coeffs(dst_pts: list[tuple[float, float]], src_pts: list[tuple[float, float]]) -> tuple[float, ...]:
    """Solve Pillow PERSPECTIVE matrix mapping destination quad back to source rectangle."""
    matrix = []
    rhs = []
    for (x, y), (sx, sy) in zip(dst_pts, src_pts):
        matrix.append([x, y, 1.0, 0.0, 0.0, 0.0, -sx * x, -sx * y])
        matrix.append([0.0, 0.0, 0.0, x, y, 1.0, -sy * x, -sy * y])
        rhs.append(sx)
        rhs.append(sy)
    sol = np.linalg.solve(np.asarray(matrix, dtype=np.float64), np.asarray(rhs, dtype=np.float64))
    return tuple(float(v) for v in sol)


def _warp_yaw_15x_aa(hi_2x: Image.Image, cw_1x: int, ch_1x: int, yaw_sign: float) -> Image.Image:
    """Warp 2x HD master cleanly onto 1.5x canvas with BICUBIC so borders never stair-step."""
    w15 = max(72, round(cw_1x * 1.5))
    h15 = max(72, round(ch_1x * 1.5))
    if abs(yaw_sign) <= 0.045:
        return hi_2x.convert("RGBa").resize((w15, h15), Image.Resampling.LANCZOS).convert("RGBA")

    squeeze_y = round(h15 * 0.058 * min(1.0, abs(yaw_sign)))
    inset_x = round(w15 * 0.042 * min(1.0, abs(yaw_sign)))
    if yaw_sign < 0.0:
        dst = [(inset_x, squeeze_y), (w15 - inset_x, 0), (w15 - inset_x, h15), (inset_x, h15 - squeeze_y)]
    else:
        dst = [(inset_x, 0), (w15 - inset_x, squeeze_y), (w15 - inset_x, h15 - squeeze_y), (inset_x, h15)]
    src = [(0, 0), (hi_2x.width, 0), (hi_2x.width, hi_2x.height), (0, hi_2x.height)]
    coeffs = _perspective_coeffs(dst, src)
    return hi_2x.transform((w15, h15), Image.Transform.PERSPECTIVE, coeffs, Image.Resampling.BICUBIC)


def _relative_time_label(mtime: float | None, now_ts: float | None = None) -> str:
    """Format compact recency string for file cards."""
    if not mtime:
        return ""
    now_v = time.time() if now_ts is None else now_ts
    delta = max(0.0, now_v - float(mtime))
    if delta < 90:
        return "Just now"
    if delta < 3600:
        return f"{round(delta / 60)}m ago"
    if delta < 86400:
        return f"{round(delta / 3600)}h ago"
    days = round(delta / 86400)
    if days == 1:
        return "Yesterday"
    if days < 7:
        return f"{days}d ago"
    return time.strftime("%b %d", time.localtime(float(mtime)))


def _vgrad_rgba(w: int, h: int, top_rgba: tuple[int, int, int, int], mid_rgba: tuple[int, int, int, int], bot_rgba: tuple[int, int, int, int]) -> Image.Image:
    """Build smooth 3-stop vertical RGBA gradient fast via NumPy."""
    t = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    out = np.empty((h, w, 4), dtype=np.uint8)
    m = t <= 0.52
    u1 = np.where(m, t / 0.52, 0.0)
    u2 = np.where(~m, (t - 0.52) / 0.48, 0.0)
    for k in range(4):
        col = np.where(
            m,
            top_rgba[k] + (mid_rgba[k] - top_rgba[k]) * u1,
            mid_rgba[k] + (bot_rgba[k] - mid_rgba[k]) * u2,
        )
        out[:, :, k] = np.clip(np.rint(col), 0, 255).astype(np.uint8)
    return Image.fromarray(out, mode="RGBA")


def _draw_hd_rounded_panel(
    target: Image.Image,
    box: tuple[int, int, int, int],
    radius: int,
    stops: tuple[tuple[int, int, int, int], tuple[int, int, int, int], tuple[int, int, int, int]],
    border_rgba: tuple[int, int, int, int],
    *,
    border_w: int = 2,
    top_sheen_a: int = 44,
) -> None:
    """Draw HD vertical-gradient frosted glass card with crisp specular lip on high-res 2x canvas."""
    x1, y1, x2, y2 = (round(v) for v in box)
    bw, bh = max(4, x2 - x1), max(4, y2 - y1)
    r = max(2, min(radius, bw // 2 - 1, bh // 2 - 1))

    grad = _vgrad_rgba(bw, bh, stops[0], stops[1], stops[2])
    mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, bw - 1, bh - 1), r, fill=255)
    body = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    body.paste(grad, (0, 0), mask)

    if top_sheen_a > 0:
        sheen = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        ImageDraw.Draw(sheen).rounded_rectangle(
            (max(1, border_w), max(1, border_w), bw - 1 - max(1, border_w), bh - 1 - max(1, border_w)),
            max(2, r - border_w),
            outline=(215, 236, 255, 255),
            width=max(2, border_w),
        )
        t_sh = np.linspace(1.0, 0.0, bh, dtype=np.float32)[:, None] ** 2.2
        s_fade = Image.fromarray(np.broadcast_to(np.clip(np.rint(t_sh * top_sheen_a), 0, 255).astype(np.uint8), (bh, bw)), mode="L")
        sheen.putalpha(ImageChops.multiply(sheen.getchannel("A"), s_fade))
        body.alpha_composite(sheen)

    rim = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle((0, 0, bw - 1, bh - 1), r, outline=border_rgba, width=border_w)
    body.alpha_composite(rim)
    target.alpha_composite(body, (x1, y1))


def _draw_vector_glyph(target: Image.Image, box: tuple[int, int, int, int], kind: str, rgb: tuple[int, int, int], stroke_scale: float = 1.0) -> None:
    """Draw crisp 4x-AA vector 'close' (X) or 'open' (arrow) glyph without font glyph dependency."""
    x1, y1, x2, y2 = box
    w, h = max(8, x2 - x1), max(8, y2 - y1)
    s = 4
    hi = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(hi)
    col = (*rgb, 255)
    lw = max(4, round(1.85 * s * stroke_scale))
    cx, cy = (w * s) * 0.5, (h * s) * 0.5
    if kind == "close":
        r = min(w, h) * s * 0.22
        d.line((cx - r, cy - r, cx + r, cy + r), fill=col, width=lw)
        d.line((cx - r, cy + r, cx + r, cy - r), fill=col, width=lw)
    else:
        r = min(w, h) * s * 0.23
        d.line((cx - r, cy + r, cx + r, cy - r), fill=col, width=lw)
        d.line((cx - r * 0.15, cy - r, cx + r, cy - r), fill=col, width=lw)
        d.line((cx + r, cy - r, cx + r, cy + r * 0.15), fill=col, width=lw)
    small = hi.convert("RGBa").resize((w, h), Image.Resampling.LANCZOS).convert("RGBA")
    target.alpha_composite(small, (x1, y1))


def _fit_rounded_thumb(im: Image.Image, w: int, h: int, radius: int = 16) -> Image.Image:
    """Fit a thumbnail cleanly into exact (w, h) pixels with anti-aliased rounded corners & glass border."""
    fitted = ImageOps.fit(im.convert("RGBA"), (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.25))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius, fill=255)
    fitted.putalpha(ImageChops.darker(fitted.getchannel("A"), mask))
    rim = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle((0, 0, w - 1, h - 1), radius, outline=(210, 230, 255, 58), width=2)
    fitted.alpha_composite(rim)
    return fitted


def _render_vector_thumb_hd(ext: str, W: int, H: int, tint_fg: tuple[int, int, int]) -> Image.Image:
    """Render HD 2x vector preview graphic with depth & glass sheen when no file raster exists."""
    e = str(ext or "").lower()
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    r = max(12, round(H * 0.09))

    if e in (".ppt", ".pptx", ".odp", ".key"):
        d.rounded_rectangle((0, 0, W - 1, H - 1), r, fill=(236, 242, 252, 255), outline=(176, 196, 232, 255), width=2)
        d.rectangle((0, 0, W, round(H * 0.22)), fill=(24, 56, 126, 255))
        d.rounded_rectangle((round(W * 0.06), round(H * 0.07), round(W * 0.45), round(H * 0.14)), 6, fill=(144, 190, 255, 235))
        lw_x1, lw_y1, lw_x2, lw_y2 = round(W * 0.06), round(H * 0.29), W // 2 - round(W * 0.025), H - round(H * 0.10)
        d.rounded_rectangle((lw_x1, lw_y1, lw_x2, lw_y2), 10, fill=(255, 255, 255, 255), outline=(212, 224, 242, 255), width=2)
        cw_w = lw_x2 - lw_x1
        ch_h = lw_y2 - lw_y1
        pts = [
            (lw_x1 + round(cw_w * 0.10), lw_y1 + round(ch_h * 0.78)),
            (lw_x1 + round(cw_w * 0.32), lw_y1 + round(ch_h * 0.48)),
            (lw_x1 + round(cw_w * 0.52), lw_y1 + round(ch_h * 0.60)),
            (lw_x1 + round(cw_w * 0.74), lw_y1 + round(ch_h * 0.26)),
            (lw_x1 + round(cw_w * 0.90), lw_y1 + round(ch_h * 0.36)),
        ]
        d.line(pts, fill=(48, 110, 238, 255), width=max(4, round(W * 0.012)))
        bx0, bx1 = W // 2 + round(W * 0.025), W - round(W * 0.06)
        d.rounded_rectangle((bx0, lw_y1, bx1, lw_y2), 10, fill=(255, 255, 255, 255), outline=(212, 224, 242, 255), width=2)
        bw_in = bx1 - bx0
        for j, frac in enumerate((0.40, 0.66, 0.52, 0.80, 0.60)):
            bar_x1 = bx0 + round(bw_in * (0.10 + j * 0.175))
            bar_w = max(8, round(bw_in * 0.115))
            bar_top = lw_y2 - round(ch_h * 0.14) - round(ch_h * 0.68 * frac)
            d.rounded_rectangle((bar_x1, bar_top, bar_x1 + bar_w, lw_y2 - round(ch_h * 0.14)), 4, fill=(44, 102, 224, 255))
    elif e in (".xls", ".xlsx", ".csv", ".ods"):
        d.rounded_rectangle((0, 0, W - 1, H - 1), r, fill=(14, 38, 30, 255), outline=(58, 168, 122, 210), width=2)
        d.rectangle((0, 0, W, round(H * 0.20)), fill=(20, 108, 72, 255))
        for ri in range(1, 5):
            yy = ri * (H // 5)
            d.line((0, yy, W, yy), fill=(52, 138, 100, 135), width=2)
        for ci in range(1, 5):
            xx = ci * (W // 5)
            d.line((xx, 0, xx, H), fill=(52, 138, 100, 135), width=2)
        d.rectangle((W // 5 + 3, 2 * (H // 5) + 3, 2 * (W // 5) - 3, 3 * (H // 5) - 3), fill=(52, 198, 136, 135))
        d.rectangle((3 * (W // 5) + 3, 3 * (H // 5) + 3, 4 * (W // 5) - 3, 4 * (H // 5) - 3), fill=(52, 198, 136, 95))
    elif e in (".py", ".pyw", ".js", ".ts", ".tsx", ".jsx", ".json", ".html", ".css", ".md", ".txt"):
        d.rounded_rectangle((0, 0, W - 1, H - 1), r, fill=(16, 22, 36, 255), outline=(74, 106, 158, 200), width=2)
        d.rectangle((0, 0, W, round(H * 0.16)), fill=(24, 32, 50, 255))
        colors = ((120, 182, 252, 235), (112, 214, 170, 235), (202, 160, 250, 235), (168, 186, 214, 225))
        for k in range(5):
            yy = round(H * (0.24 + k * 0.14))
            lw = max(48, round(W * (0.76 - (k % 3) * 0.18)))
            d.rounded_rectangle((round(W * 0.08), yy, round(W * 0.08) + lw, yy + max(6, round(H * 0.055))), 4, fill=colors[k % len(colors)])
    else:
        pw = int(H * 0.78)
        px = (W - pw) // 2
        d.rounded_rectangle((px + 6, 8, px + pw + 6, H - 1), 14, fill=(0, 0, 0, 90))
        d.rounded_rectangle((px, 0, px + pw, H - 6), 14, fill=(245, 248, 254, 255), outline=(184, 198, 226, 255), width=2)
        hdr_col = (*tint_fg, 245) if e == ".pdf" else (44, 108, 228, 255)
        d.rounded_rectangle((px + round(pw * 0.14), round(H * 0.12), px + round(pw * 0.74), round(H * 0.21)), 4, fill=hdr_col)
        for k in range(5):
            yy = round(H * (0.30 + k * 0.115))
            lw = round(pw * (0.72 - (k % 2) * 0.16))
            d.rounded_rectangle((px + round(pw * 0.14), yy, px + round(pw * 0.14) + lw, yy + max(5, round(H * 0.045))), 3, fill=(154, 168, 192, 232))

    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, W - 1, H - 1), r, fill=255)
    im.putalpha(ImageChops.darker(im.getchannel("A"), mask))
    return im


def _load_image_thumb_sync(path: str, w: int, h: int) -> Image.Image | None:
    try:
        if not path or not os.path.isfile(path):
            return None
        with Image.open(path) as raw:
            try:
                raw.draft("RGB", (w * 2, h * 2))
            except Exception:
                pass
            im = ImageOps.exif_transpose(raw)
            return _fit_rounded_thumb(im, w, h, radius=16)
    except Exception:
        return None


def _load_pdf_thumb_sync(path: str, w: int, h: int) -> Image.Image | None:
    try:
        from features import file_transform
        pages, _total = file_transform._winrt_render_pdf_pages(
            path, [0], max_width=max(260, w), min_width=max(180, w // 2), timeout=4.5
        )
        if pages:
            return _fit_rounded_thumb(pages[0], w, h, radius=16)
    except Exception:
        return None
    return None


def load_recent_hologram_files(
    *,
    query: str = "",
    file_type: str = "",
    time_filter: str = "recent",
    folder: str = "",
    limit: int = 8,
) -> list[dict]:
    """Query recent/matching safe user files without side effects, sorted newest-first when browsing."""
    from features import disk_assistant

    cap = max(1, min(9, int(limit or 8)))
    hits = disk_assistant.search_files(
        query=query,
        file_type=file_type,
        time_filter=time_filter,
        folder=folder,
        limit=cap,
        allow_semantic=bool(query.strip()),
    )
    if len(hits) < 4 and time_filter and not query and not folder:
        broad = disk_assistant.search_files(
            query="",
            file_type=file_type,
            time_filter="",
            folder="",
            limit=cap,
            allow_semantic=False,
        )
        seen = {str(x.get("path") or "").lower() for x in hits}
        for row in broad:
            pk = str(row.get("path") or "").lower()
            if pk and pk not in seen:
                seen.add(pk)
                hits.append(row)
                if len(hits) >= cap:
                    break
    if not query.strip():
        hits.sort(key=lambda x: -float(x.get("mtime") or 0.0))
    return hits[:cap]


_HOLO_EXCLUDED_ACTION_RE = re.compile(
    r"\b(?:without\s+open(?:ing)?|read|summari[sz]e|explain|compare|diff|delete|remove|clean\s*up|organize|compress|shrink|convert|send|share|paste|attach|upload)\b",
    re.I,
)
_HOLO_BROWSE_RE = re.compile(
    r"\b(?:"
    r"(?:open|show|display|view|list|browse|see|launch)\s+(?:all\s+|me\s+)?(?:my\s+|the\s+)?(?:hologram(?:\s+file)?\s+view|(?:recent|latest|newest|today'?s)\s+(?:files|documents|docs|pdfs?|ppts?|slides|images|photos|screenshots|downloads|items)|(?:files|downloads)\s+(?:i\s+|we\s+)?(?:opened|downloaded|saved|edited|used)?\s*(?:recently|today))"
    r"|what\s+(?:are|were)\s+(?:my\s+|the\s+)?(?:recent|latest|newest)\s+(?:files|documents|docs|pdfs?|ppts?|slides|images|photos|screenshots|downloads)"
    r"|(?:my\s+)?(?:recent|latest|newest)\s+(?:files|downloads)"
    r"|hologram(?:\s+file)?\s+view"
    r")\b",
    re.I,
)
_HOLO_GENERIC_WORDS = frozenset({
    "all", "are", "browse", "can", "could", "display", "doc", "docs", "document", "documents",
    "download", "downloaded", "downloads", "edited", "file", "files", "find", "folder", "from",
    "hologram", "i", "image", "images", "in", "items", "just", "last", "latest", "list", "look",
    "me", "my", "newest", "now", "of", "on", "open", "opened", "orbit", "pdf", "pdfs", "photo",
    "photos", "pic", "pics", "picture", "pictures", "please", "ppt", "ppts", "presentation",
    "presentations", "recent", "recently", "saved", "screenshot", "screenshots", "see", "show",
    "slides", "the", "these", "this", "today", "todays", "used", "view", "we", "week", "were",
    "what", "whats", "with", "you",
})


def parse_recent_hologram_intent(
    utterance: str,
    *,
    query: str = "",
    file_type: str = "",
    time_filter: str = "",
    folder: str = "",
    limit: int = 8,
    allow_nav: bool = False,
) -> dict[str, Any] | None:
    """Detect natural 'open/show my recent files' browsing intents for HologramFileView without breaking named-file open."""
    raw = " ".join(str(utterance or "").strip().split())
    if not raw:
        return None
    low = raw.lower()
    if _HOLO_EXCLUDED_ACTION_RE.search(low):
        return None

    if allow_nav:
        if re.match(r"^(?:close|hide|exit|dismiss)\s+(?:the\s+)?hologram(?:\s+(?:file\s+)?view)?$", low):
            return {"action": "close"}
        if re.match(r"^(?:(?:spin|scroll|go|move)\s+)?(?:hologram\s+)?(?:next|right)(?:\s+card)?$", low):
            return {"action": "next"}
        if re.match(r"^(?:(?:spin|scroll|go|move)\s+)?(?:hologram\s+)?(?:prev(?:ious)?|back|left)(?:\s+card)?$", low):
            return {"action": "prev"}

    if not _HOLO_BROWSE_RE.search(low):
        return None

    # Keep specific named file lookups ('open my recent resume', 'open Verisk PDF') on normal find_disk_files unless user asked for hologram
    explicit_holo = ("hologram" in low)
    if not explicit_holo:
        for txt in (low, str(query or "").lower()):
            tokens = [t.strip("'") for t in re.findall(r"[a-z0-9']+", txt)]
            specific = [t for t in tokens if t and t not in _HOLO_GENERIC_WORDS and t not in ("desktop", "documents", "pictures", "videos", "music")]
            if specific:
                return None

    ft = str(file_type or "").strip().lower()
    if not ft:
        if re.search(r"\bpdfs?\b", low):
            ft = "pdf"
        elif re.search(r"\b(?:ppts?|slides|presentations?)\b", low):
            ft = "ppt"
        elif re.search(r"\bscreenshots?\b", low):
            ft = "screenshot"
        elif re.search(r"\b(?:images?|photos?|pics?|pictures?)\b", low):
            ft = "image"
        elif re.search(r"\b(?:docs?|documents?)\b", low):
            ft = "word"

    fld = str(folder or "").strip()
    if not fld:
        for f_name in ("Downloads", "Documents", "Desktop", "Pictures", "Videos", "Music"):
            if re.search(rf"\b{f_name.lower()}\b", low):
                fld = f_name
                break

    tf = str(time_filter or "").strip().lower() or ("today" if re.search(r"\btoday'?s?\b", low) else "recent")
    return {
        "action": "show",
        "query": str(query or "").strip() if explicit_holo else "",
        "file_type": ft,
        "time_filter": tf,
        "folder": fld,
        "limit": max(1, min(8, int(limit or 8))),
    }


class HologramFileView:
    """Floating HD 3D orbital carousel with unified gradual card scaling and analytical AA rings."""

    CARD_W = 308
    CARD_H = 328
    CARD_PAD = 18
    MAX_CARDS = 8

    def __init__(self, overlay: Any, *, ui_helpers: dict[str, Any]):
        self.overlay = overlay
        self._ui = dict(ui_helpers)
        self._closing = False
        self._visible = False
        self._shown_native = False
        self._alpha = 0.0
        self._alpha_target = 0.0

        self._items: list[dict] = []
        self._query_label = ""
        self._loading = False
        self._load_gen = 0
        self._thumb_gen = 0
        self._thumbs: dict[str, Image.Image] = {}
        self._dirty_thumb_paths: set[str] = set()
        self._prev_fg_hwnd = 0

        # Smooth continuous rotation physics (locked 60Hz phase + real wall-clock dt)
        self._scroll_pos = 0.0
        self._scroll_target = 0.0
        self._scroll_vel = 0.0
        self._last_step_t = time.monotonic()
        self._next_frame_t = 0.0
        self._last_frame_present_t = 0.0
        self._anim_after_id = None
        self._last_wheel_t = 0.0
        self._wheel_snap_pending = False

        self._drag_start_x = 0.0
        self._drag_start_y = 0.0
        self._drag_base_pos = 0.0
        self._dragging = False
        self._drag_moved = False
        self._last_drag_x = 0.0
        self._last_drag_t = 0.0
        self._drag_vel = 0.0

        self._hover_zone: str | None = None
        self._hits: list[tuple[int, int, int, int, str, Any]] = []
        self._master_lock = threading.Lock()
        self._master_cache: dict[tuple[str, str], Image.Image] = {}
        self._master_2x_cache: dict[tuple[str, str], Image.Image] = {}
        self._mip_cache: dict[tuple[str, str], tuple[np.ndarray, np.ndarray, int, int]] = {}
        self._yaw15_cache: dict[tuple[str, str, int], Image.Image] = {}
        self._card_shell_2x: Image.Image | None = None
        self._spot_halo_cache: dict[Any, Image.Image] = {}
        self._spot_halo_arr_cache: dict[int, np.ndarray] = {}
        self._close_btn_cache: dict[bool, Image.Image] = {}
        self._close_btn_arr_cache: dict[bool, np.ndarray] = {}
        self._orbit_card_cache: dict[tuple[str, str, int, int], Image.Image] = {}
        self._stage_bg_cache: dict[Any, Image.Image] = {}
        self._stage_bg_arr_cache: dict[Any, np.ndarray] = {}
        self._stage_frame_buf: np.ndarray | None = None
        self._last_render_key = None
        self._cur_pos = (0, 0)
        self._cur_size = (1, 1)

        win = self.win = tk.Toplevel(overlay.root)
        win.withdraw()
        win.title("Jarvis-Beta Hologram Files")
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.geometry("1x1+0+0")
        win.configure(cursor="hand2")
        self.hwnd = layered_window.enable(win, click_through=False, no_activate=False)

        win.bind("<Motion>", self._on_motion)
        win.bind("<Leave>", lambda _e: self._set_hover(None))
        win.bind("<ButtonPress-1>", self._on_press)
        win.bind("<B1-Motion>", self._on_drag)
        win.bind("<ButtonRelease-1>", self._on_release)
        win.bind("<Button-3>", lambda _e: self.hide())
        win.bind("<MouseWheel>", self._on_wheel)
        win.bind("<Left>", lambda _e: self.step_orbit(-1))
        win.bind("<Right>", lambda _e: self.step_orbit(1))
        win.bind("<Up>", lambda _e: self.step_orbit(-1))
        win.bind("<Down>", lambda _e: self.step_orbit(1))
        win.bind("<Return>", lambda _e: self.open_active_slot())
        win.bind("<Escape>", lambda _e: self.hide())
        win.bind("<Key>", self._on_key)
        win.bind("<Destroy>", self._on_destroy, add="+")

    def is_alive(self) -> bool:
        try:
            return (not self._closing) and bool(self.win and self.win.winfo_exists())
        except Exception:
            return False

    def is_visible(self) -> bool:
        return bool(self._visible and self.is_alive())

    def is_animating(self) -> bool:
        if not self._visible or self._closing or self._dragging:
            return False
        if abs(self._scroll_target - self._scroll_pos) > 0.002 or abs(self._scroll_vel) > 0.01:
            return True
        if abs(self._alpha_target - self._alpha) > 0.01:
            return True
        return bool(self._wheel_snap_pending)

    def _schedule_anim(self, delay_ms: int = 1) -> None:
        if self._closing or not self.is_alive():
            return
        if self._anim_after_id is not None:
            return
        try:
            if delay_ms <= 2:
                self._next_frame_t = time.monotonic()
            self._anim_after_id = self.win.after(max(1, int(delay_ms)), self._anim_pulse)
        except Exception:
            self._anim_after_id = None

    def _anim_pulse(self) -> None:
        self._anim_after_id = None
        if self._closing or not self._visible or not self.is_alive():
            return
        still_going = self.step_animation(0.016)
        if still_going and not self._closing and self._visible:
            now_t = time.monotonic()
            # Constant-phase 60Hz frame clock keeps motion rock-steady across variable system load
            if self._next_frame_t <= 0.0:
                self._next_frame_t = now_t + 0.016
            else:
                self._next_frame_t = max(now_t + 0.002, self._next_frame_t + 0.016)
            delay_ms = max(1, round((self._next_frame_t - now_t) * 1000.0))
            try:
                self._anim_after_id = self.win.after(delay_ms, self._anim_pulse)
            except Exception:
                self._anim_after_id = None
        else:
            self._next_frame_t = 0.0

    def _stage_geometry(self) -> tuple[int, int, int, int, float]:
        """Compute responsive layered canvas box (px, py, w, h, ui_scale) below the mascot."""
        sw, sh = self.overlay._screen_size()
        wa_l, wa_t, wa_r, wa_b = self._ui["get_work_area"](sw, sh)
        work_w = max(560, wa_r - wa_l)
        work_h = max(380, wa_b - wa_t)

        anchor_top = self.overlay.top + int(self._ui.get("mascot_h", 132)) + 2
        cp = getattr(self.overlay, "_chat_panel", None)
        if getattr(self.overlay, "chat_open", False) and cp is not None and cp.is_visible():
            _, pill_y = self.overlay._quick_pill_pos()
            anchor_top = max(anchor_top, pill_y + int(self._ui.get("quick_h", 52)) + 4)

        avail_h = max(380, (wa_b - 6) - anchor_top)
        if avail_h < 420 and (anchor_top - wa_t) > avail_h:
            avail_h = max(380, work_h - 140)

        w = min(1320, max(800, work_w - 22))
        h = min(566, max(430, avail_h))
        card_scale = max(0.80, min(1.03, min((w - 100) / 1120.0, h / 516.0)))

        center_x = getattr(self.overlay, "mascot_x", sw // 2 - 52) + int(self._ui.get("mascot_w", 104)) // 2
        px = max(wa_l + 8, min(max(wa_l + 8, wa_r - w - 8), center_x - w // 2))
        if anchor_top + h <= wa_b - 4:
            py = anchor_top
        else:
            py = max(wa_t + 8, wa_b - h - 8)
        return round(px), round(py), round(w), round(h), card_scale

    @staticmethod
    def _orbit_metrics(win_w: int, win_h: int, card_scale: float) -> tuple[int, int, int, int]:
        """Single source of truth for orbit center & radii across backdrop and card placement."""
        ox_c = win_w // 2
        oy_c = round(win_h * 0.448)
        rx = max(230, round((win_w - HologramFileView.CARD_W * card_scale - 20) * 0.495))
        ry = max(68, round(win_h * 0.210))
        return ox_c, oy_c, rx, ry

    def _capture_prev_fg(self) -> None:
        if os.name != "nt":
            return
        try:
            u32 = ct.WinDLL("user32", use_last_error=True)
            fg = int(u32.GetForegroundWindow() or 0)
            own = {
                int(getattr(self, "hwnd", 0) or 0),
                int(getattr(self.overlay, "hwnd", 0) or 0),
                int(getattr(self.overlay, "caption_hwnd", 0) or 0),
                int(getattr(getattr(self.overlay, "_menu_panel", None), "hwnd", 0) or 0),
            }
            if fg and fg not in own:
                self._prev_fg_hwnd = fg
        except Exception:
            pass

    def _activate_for_keys(self) -> None:
        """Give Hologram View real Win32 keyboard focus so Left/Right/1-9/Esc work immediately."""
        if self._closing or not self.is_alive():
            return
        if os.name == "nt" and self.hwnd:
            try:
                u32 = ct.WinDLL("user32", use_last_error=True)
                k32 = ct.WinDLL("kernel32", use_last_error=True)
                u32.GetForegroundWindow.restype = wt.HWND
                u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
                u32.GetWindowThreadProcessId.restype = wt.DWORD
                u32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
                u32.AttachThreadInput.restype = wt.BOOL
                u32.SetForegroundWindow.argtypes = [wt.HWND]
                u32.SetForegroundWindow.restype = wt.BOOL
                k32.GetCurrentThreadId.restype = wt.DWORD

                fg = u32.GetForegroundWindow()
                cur_tid = k32.GetCurrentThreadId()
                fg_tid = u32.GetWindowThreadProcessId(fg, None) if fg else 0
                attached = bool(fg_tid and cur_tid and fg_tid != cur_tid and u32.AttachThreadInput(fg_tid, cur_tid, True))
                try:
                    u32.SetForegroundWindow(wt.HWND(int(self.hwnd)))
                finally:
                    if attached:
                        u32.AttachThreadInput(fg_tid, cur_tid, False)
            except Exception:
                pass
        try:
            self.win.lift()
            self.win.focus_force()
        except Exception:
            try:
                self.win.focus_set()
            except Exception:
                pass

    def _restore_prev_fg(self) -> None:
        if os.name != "nt" or not self._prev_fg_hwnd:
            return
        try:
            u32 = ct.WinDLL("user32", use_last_error=True)
            if u32.IsWindow(wt.HWND(self._prev_fg_hwnd)):
                u32.SetForegroundWindow(wt.HWND(self._prev_fg_hwnd))
        except Exception:
            pass
        self._prev_fg_hwnd = 0

    def toggle_recent(self) -> None:
        if self._visible:
            self.hide()
        else:
            self.open_recent_async()

    def open_recent_async(
        self,
        *,
        query: str = "",
        file_type: str = "",
        time_filter: str = "recent",
        folder: str = "",
        limit: int = 8,
    ) -> None:
        """Prepare recent files, thumbnails, and initial orbit frame off-thread before smooth reveal."""
        if self._closing or not self.is_alive():
            return
        self._capture_prev_fg()
        self._load_gen += 1
        gen = self._load_gen
        label = str(query or file_type or folder or "Recent Files").strip()
        px, py, win_w, win_h, card_scale = self._stage_geometry()

        def _prepare_worker() -> None:
            try:
                hits = load_recent_hologram_files(
                    query=query, file_type=file_type, time_filter=time_filter, folder=folder, limit=limit
                )
            except Exception:
                hits = []
            items = [dict(x) for x in hits[: self.MAX_CARDS] if x.get("path")]

            tw = (self.CARD_W - 36) * 2
            th = 128 * 2
            preloaded_thumbs: dict[str, Image.Image] = {}
            for it in items:
                if self._closing or gen != self._load_gen:
                    return
                fp = str(it.get("path") or "")
                ext = str(it.get("ext") or os.path.splitext(fp)[1] or "").lower()
                if ext in _IMAGE_EXTS and fp:
                    t_im = _load_image_thumb_sync(fp, tw, th)
                    if t_im is not None:
                        preloaded_thumbs[f"{fp.lower()}::{int(float(it.get('mtime') or 0))}"] = t_im

            self._thumbs.update(preloaded_thumbs)
            try:
                if _cv2 is not None:
                    self._get_stage_backdrop_arr(win_w, win_h, card_scale)
                    self._get_close_btn_arr(False)
                    self._get_close_btn_arr(True)
                    self._get_spot_halo_arr(card_scale)
                else:
                    self._get_stage_backdrop(win_w, win_h, card_scale)
                    self._get_close_btn_img(False)
                    self._get_close_btn_img(True)
                    self._get_spot_halo_1x(card_scale)
                if items:
                    with ThreadPoolExecutor(max_workers=4) as ex:
                        list(ex.map(
                            lambda pair: self._build_initial_card(pair[0], pair[1], len(items), card_scale),
                            enumerate(items),
                        ))
            except Exception:
                pass

            def _present_ready() -> None:
                if self._closing or gen != self._load_gen or not self.is_alive():
                    return
                self._loading = False
                self._apply_items(items, label=label, prewarm_images_done=True)

            try:
                self.overlay.root.after(0, _present_ready)
            except Exception:
                pass

        threading.Thread(target=_prepare_worker, name="JarvisHologramPrepare", daemon=True).start()

    def _build_initial_card(self, idx: int, item: dict, n: int, card_scale: float) -> None:
        if _cv2 is not None:
            self._get_card_mips(item, idx + 1, None)
            if idx == 0:
                for hov in ("open", "read", "send"):
                    self._get_card_mips(item, 1, hov)
            return
        ang_deg = 90.0 + idx * (360.0 / max(1, n))
        bin_i = round((ang_deg % 360.0) / (360.0 / _ORBIT_BINS)) % _ORBIT_BINS
        self._get_card_master_pair(item, idx + 1, None)
        if idx == 0:
            for hov in ("open", "read", "send"):
                self._get_card_master_pair(item, 1, hov)
        else:
            self._get_orbit_card(item, idx + 1, None, bin_i, card_scale)

    def show_payload(self, payload: dict) -> None:
        """Handle explicit open/spin/focus/close directives pushed from session tools."""
        if self._closing or not self.is_alive() or not isinstance(payload, dict):
            return
        act = str(payload.get("action") or "show").strip().lower()
        if act == "close":
            self.hide()
            return
        if act == "next":
            if self._visible and self._items:
                self.step_orbit(1)
            return
        if act == "prev":
            if self._visible and self._items:
                self.step_orbit(-1)
            return
        if act == "focus":
            try:
                idx_0 = max(0, int(payload.get("index") or 1) - 1)
            except Exception:
                idx_0 = 0
            if self._visible and self._items:
                self.focus_index(idx_0 % len(self._items))
            return

        self._capture_prev_fg()
        matches = [m for m in (payload.get("matches") or []) if isinstance(m, dict) and m.get("path")]
        label = str(payload.get("label") or payload.get("query") or payload.get("file_type") or "Recent Files").strip()
        self._load_gen += 1
        gen = self._load_gen
        px, py, win_w, win_h, card_scale = self._stage_geometry()
        items = matches[: self.MAX_CARDS]

        def _prep_payload() -> None:
            tw = (self.CARD_W - 36) * 2
            th = 128 * 2
            for it in items:
                if self._closing or gen != self._load_gen:
                    return
                fp = str(it.get("path") or "")
                ext = str(it.get("ext") or os.path.splitext(fp)[1] or "").lower()
                ck = f"{fp.lower()}::{int(float(it.get('mtime') or 0))}"
                if ext in _IMAGE_EXTS and fp and ck not in self._thumbs:
                    t_im = _load_image_thumb_sync(fp, tw, th)
                    if t_im is not None:
                        self._thumbs[ck] = t_im
            try:
                if _cv2 is not None:
                    self._get_stage_backdrop_arr(win_w, win_h, card_scale)
                    self._get_close_btn_arr(False)
                    self._get_close_btn_arr(True)
                    self._get_spot_halo_arr(card_scale)
                else:
                    self._get_stage_backdrop(win_w, win_h, card_scale)
                    self._get_close_btn_img(False)
                    self._get_close_btn_img(True)
                    self._get_spot_halo_1x(card_scale)
                if items:
                    with ThreadPoolExecutor(max_workers=4) as ex:
                        list(ex.map(
                            lambda pair: self._build_initial_card(pair[0], pair[1], len(items), card_scale),
                            enumerate(items),
                        ))
            except Exception:
                pass

            def _apply_now() -> None:
                if self._closing or gen != self._load_gen or not self.is_alive():
                    return
                self._loading = False
                self._apply_items(items, label=label, prewarm_images_done=True)

            try:
                self.overlay.root.after(0, _apply_now)
            except Exception:
                pass

        threading.Thread(target=_prep_payload, name="JarvisHologramPayloadPrep", daemon=True).start()

    def _apply_items(self, items: list[dict], *, label: str = "Recent Files", prewarm_images_done: bool = False) -> None:
        self._items = [dict(x) for x in items[: self.MAX_CARDS] if x.get("path")]
        self._query_label = label
        self._scroll_pos = 0.0
        self._scroll_target = 0.0
        self._scroll_vel = 0.0
        self._last_step_t = time.monotonic()
        self._wheel_snap_pending = False
        self._hover_zone = None
        if not prewarm_images_done:
            with self._master_lock:
                self._master_cache.clear()
                self._master_2x_cache.clear()
                self._mip_cache.clear()
                self._yaw15_cache.clear()
                self._orbit_card_cache.clear()
        self._last_render_key = None
        self._thumb_gen += 1
        cur_gen = self._thumb_gen
        self._visible = True
        self._alpha = 0.04 if not self._shown_native else max(self._alpha, 0.85)
        self._alpha_target = 1.0
        self._render_now(force=True)
        self._activate_for_keys()
        self._schedule_anim(1)

        if self._items:
            px, py, win_w, win_h, card_scale = self._stage_geometry()
            threading.Thread(
                target=self._prewarm_orbit_and_pdfs_worker,
                args=([dict(x) for x in self._items], cur_gen, card_scale, prewarm_images_done),
                name="JarvisHologramOrbitWarm",
                daemon=True,
            ).start()

    def _prewarm_orbit_and_pdfs_worker(self, items: list[dict], gen: int, card_scale: float, skip_images: bool) -> None:
        """Quietly prepare card mipmaps (or fallback orbit bins) and load live PDF/image previews."""
        n = len(items)
        bins_per_slot = max(4, round(_ORBIT_BINS / max(1, n)))
        front_bin = round(90.0 / (360.0 / _ORBIT_BINS)) % _ORBIT_BINS
        ordered_bins = sorted(
            range(_ORBIT_BINS),
            key=lambda b: min((b - front_bin) % _ORBIT_BINS, (front_bin - b) % _ORBIT_BINS),
        )

        try:
            for idx, it in enumerate(items):
                if self._closing or gen != self._thumb_gen:
                    return
                if _cv2 is not None:
                    self._get_card_mips(it, idx + 1, None)
                else:
                    self._get_card_master_pair(it, idx + 1, None)

            if _cv2 is None:
                yaw_tasks = [(idx, yq) for yq in range(-_YAW_BUCKETS, _YAW_BUCKETS + 1) for idx in range(n)]
                with ThreadPoolExecutor(max_workers=2) as ex:
                    for off in range(0, len(yaw_tasks), 6):
                        if self._closing or gen != self._thumb_gen:
                            return
                        list(ex.map(
                            lambda p: self._get_yaw15_card(items[p[0]], p[0] + 1, None, p[1] / float(_YAW_BUCKETS)),
                            yaw_tasks[off:off + 6],
                        ))
                        if abs(self._scroll_target - self._scroll_pos) > 0.01 or self._dragging:
                            time.sleep(0.020)

                    batch = [(idx, b) for b in ordered_bins for idx in range(n)]
                    for offset in range(0, len(batch), 10):
                        if self._closing or gen != self._thumb_gen:
                            return
                        list(ex.map(lambda pair: self._get_orbit_card(items[pair[0]], pair[0] + 1, None, pair[1], card_scale), batch[offset:offset + 10]))
                        if abs(self._scroll_target - self._scroll_pos) > 0.01 or self._dragging:
                            time.sleep(0.022)
                        else:
                            time.sleep(0.002)
        except Exception:
            pass

        tw = (self.CARD_W - 36) * 2
        th = 128 * 2
        for idx, it in enumerate(items):
            if self._closing or gen != self._thumb_gen:
                return
            while (self.is_animating() or abs(self._scroll_target - self._scroll_pos) > 0.001 or self._dragging) and not self._closing:
                time.sleep(0.025)
                if gen != self._thumb_gen:
                    return
            fp = str(it.get("path") or "")
            if not fp:
                continue
            ext = str(it.get("ext") or os.path.splitext(fp)[1] or "").lower()
            cache_key = f"{fp.lower()}::{int(float(it.get('mtime') or 0))}"
            if cache_key in self._thumbs:
                continue
            thumb = None
            if ext in _IMAGE_EXTS and not skip_images:
                thumb = _load_image_thumb_sync(fp, tw, th)
            elif ext == ".pdf":
                thumb = _load_pdf_thumb_sync(fp, tw, th)
            if thumb is not None and gen == self._thumb_gen and not self._closing:
                self._thumbs[cache_key] = thumb
                prefix = f"{fp.lower()}::"
                with self._master_lock:
                    for d_map in (self._master_cache, self._master_2x_cache, self._mip_cache, self._yaw15_cache, self._orbit_card_cache):
                        for k in [kk for kk in d_map if str(kk[0]).startswith(prefix)]:
                            d_map.pop(k, None)
                try:
                    self._build_initial_card(idx, it, n, card_scale)
                    if _cv2 is None:
                        for b in ordered_bins[: bins_per_slot * 2]:
                            if self._closing or gen != self._thumb_gen:
                                return
                            self._get_orbit_card(it, idx + 1, None, b, card_scale)
                except Exception:
                    pass
                self._dirty_thumb_paths.add(prefix)

    def _item_thumb(self, item: dict, w: int, h: int, tint_fg: tuple[int, int, int]) -> Image.Image:
        fp = str(item.get("path") or "")
        ext = str(item.get("ext") or os.path.splitext(fp)[1] or "").lower()
        cache_key = f"{fp.lower()}::{int(float(item.get('mtime') or 0))}"
        live_im = self._thumbs.get(cache_key)
        if live_im is not None:
            if live_im.size == (w, h):
                return live_im
            return live_im.resize((w, h), Image.Resampling.LANCZOS)
        return _render_vector_thumb_hd(ext, w, h, tint_fg)

    def _get_card_shell_2x(self) -> Image.Image:
        """Build & cache static HD 2x frosted sapphire glass shell + drop shadow ONCE for all unified cards."""
        with self._master_lock:
            cached = self._card_shell_2x
        if cached is not None:
            return cached.copy()

        s = 2
        W, H, PAD = self.CARD_W * s, self.CARD_H * s, self.CARD_PAD * s
        CW, CH = (self.CARD_W + 2 * self.CARD_PAD) * s, (self.CARD_H + 2 * self.CARD_PAD) * s
        shell = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))

        sh = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle(
            (PAD, PAD + 7 * s, PAD + W, PAD + H + 7 * s),
            radius=17 * s,
            fill=(0, 0, 0, 165),
        )
        shell.alpha_composite(sh.filter(ImageFilter.GaussianBlur(radius=6.5 * s)))

        stops = ((25, 43, 84, 218), (15, 26, 52, 222), (10, 18, 38, 228))
        bdr_rgba = (154, 198, 255, 168)
        _draw_hd_rounded_panel(
            shell, (PAD, PAD, PAD + W, PAD + H), 16 * s, stops, bdr_rgba,
            border_w=max(2, round(1.15 * s)), top_sheen_a=46,
        )
        with self._master_lock:
            self._card_shell_2x = shell
        return shell.copy()

    def _get_spot_halo_1x(self, card_scale: float) -> Image.Image:
        """Cached soft blue spotlight rim glow composited gradually as any card glides to front."""
        sq = round(card_scale * 48)
        with self._master_lock:
            cached = self._spot_halo_cache.get(sq)
        if cached is not None:
            return cached

        s = 2
        W, H, PAD = self.CARD_W * s, self.CARD_H * s, self.CARD_PAD * s
        CW1, CH1 = self.CARD_W + 2 * self.CARD_PAD, self.CARD_H + 2 * self.CARD_PAD
        CW, CH = CW1 * s, CH1 * s
        halo = Image.new("RGBA", (CW, CH), (0, 0, 0, 0))
        ImageDraw.Draw(halo).rounded_rectangle(
            (PAD - 2 * s, PAD - 2 * s, PAD + W + 2 * s, PAD + H + 2 * s),
            radius=18 * s,
            outline=(92, 174, 255, 175),
            width=4 * s,
        )
        halo_blur = halo.filter(ImageFilter.GaussianBlur(radius=3.5 * s))
        ImageDraw.Draw(halo_blur).rounded_rectangle(
            (PAD, PAD, PAD + W, PAD + H),
            radius=16 * s,
            outline=(152, 210, 255, 195),
            width=max(2, round(1.3 * s)),
        )
        out_w = max(48, round(CW1 * card_scale))
        out_h = max(48, round(CH1 * card_scale))
        halo_1x = halo_blur.convert("RGBa").resize((out_w, out_h), Image.Resampling.LANCZOS).convert("RGBA")
        with self._master_lock:
            if len(self._spot_halo_cache) > 8:
                self._spot_halo_cache.clear()
            self._spot_halo_cache[sq] = halo_1x
        return halo_1x

    def _get_card_master_pair(self, item: dict, idx_1: int, hover_btn: str | None) -> tuple[Image.Image, Image.Image]:
        """Build & cache unified HD 2x glass card + crisp LANCZOS 1x counterpart."""
        fp = str(item.get("path") or "")
        cache_k = (f"{fp.lower()}::{idx_1}::{int(float(item.get('mtime') or 0))}", str(hover_btn or ""))
        with self._master_lock:
            m1 = self._master_cache.get(cache_k)
            m2 = self._master_2x_cache.get(cache_k)
        if m1 is not None and m2 is not None:
            return m1, m2

        s = 2
        W1, H1, PAD1 = self.CARD_W, self.CARD_H, self.CARD_PAD
        CW1, CH1 = W1 + 2 * PAD1, H1 + 2 * PAD1
        W, H, PAD = W1 * s, H1 * s, PAD1 * s
        canvas2x = self._get_card_shell_2x()

        draw_text = self._ui["draw_ui_text"]
        trunc_text = self._ui["truncate_ui_text"]
        ext_style = self._ui["ext_pill_style"]
        fmt_folder = self._ui["format_folder_short"]
        fmt_size = self._ui["format_file_size_short"]

        hx = PAD + 16 * s
        hy = PAD + 14 * s
        fname = str(item.get("name") or os.path.basename(fp) or "file")
        title = f"[{idx_1}] {fname}"
        disp_t = trunc_text(title, 15, 600, W1 - 32)
        draw_text(canvas2x, (hx, hy), disp_t, 15 * s, (244, 248, 255), weight=600, max_width=(W - 32 * s))

        ext = str(item.get("ext") or os.path.splitext(fp)[1] or "").lower()
        lbl, tint_bg, tint_fg = ext_style(ext)

        tw = W - 34 * s
        th = 128 * s
        tx = PAD + 17 * s
        ty = PAD + 46 * s
        thumb = self._item_thumb(item, tw, th, tint_fg)
        canvas2x.alpha_composite(thumb, (tx, ty))

        pill_y = ty + th + 13 * s
        pill_w = 54 * s
        pill_h = 23 * s
        pill_stops = (
            (min(255, tint_bg[0] + 24), min(255, tint_bg[1] + 24), min(255, tint_bg[2] + 24), 228),
            (tint_bg[0], tint_bg[1], tint_bg[2], 224),
            (max(0, tint_bg[0] - 18), max(0, tint_bg[1] - 18), max(0, tint_bg[2] - 18), 232),
        )
        _draw_hd_rounded_panel(
            canvas2x, (hx, pill_y, hx + pill_w, pill_y + pill_h), pill_h // 2,
            pill_stops, (*tint_fg, 195), border_w=2, top_sheen_a=40,
        )
        draw_text(
            canvas2x, (hx, pill_y + 4 * s), lbl, 11 * s, (255, 255, 255),
            weight=700, max_width=pill_w, align="center", fixed_width=pill_w,
        )

        if item.get("size_bytes") is not None:
            sz_txt = fmt_size(item.get("size_bytes"))
            if sz_txt:
                draw_text(canvas2x, (hx + pill_w + 10 * s, pill_y + 4 * s), sz_txt, 11 * s, (176, 196, 228), weight=500, max_width=95 * s)

        fld = fmt_folder(str(item.get("folder") or ""))
        rel_t = _relative_time_label(item.get("mtime"))
        meta = f"{fld} · {rel_t}" if (fld and rel_t) else (fld or rel_t or "")
        meta_1x = trunc_text(meta, 12, 400, W1 - 44)
        meta_y = pill_y + pill_h + 9 * s
        draw_text(canvas2x, (hx, meta_y), meta_1x, 12 * s, (174, 194, 226), weight=400, max_width=(W - 44 * s))

        # Unified bottom action bar present on every card -> zero sudden element pop while scrolling
        by = PAD + H - 45 * s
        bw = (W - 32 * s - 14 * s) // 3
        bh = 30 * s
        for ai, (act_id, albl) in enumerate((("open", "Open"), ("read", "Read"), ("send", "Send"))):
            bx1 = hx + ai * (bw + 7 * s)
            is_prim = (ai == 0)
            is_hov = (hover_btn == act_id)
            if is_prim:
                b_stops = ((78, 144, 248, 242), (48, 106, 218, 236), (34, 82, 186, 240)) if is_hov else ((58, 118, 228, 228), (42, 92, 194, 224), (30, 70, 162, 232))
                b_bdr = (190, 226, 255, 245) if is_hov else (148, 202, 255, 212)
            else:
                b_stops = ((56, 82, 128, 235), (42, 62, 102, 232), (30, 46, 80, 236)) if is_hov else ((38, 56, 94, 216), (28, 42, 74, 214), (22, 34, 62, 222))
                b_bdr = (180, 208, 250, 220) if is_hov else (146, 178, 228, 140)
            _draw_hd_rounded_panel(canvas2x, (bx1, by, bx1 + bw, by + bh), 9 * s, b_stops, b_bdr, border_w=2, top_sheen_a=44 if is_prim else 24)
            draw_text(canvas2x, (bx1, by + 6 * s), albl, 12 * s, (246, 250, 255), weight=600, max_width=bw, align="center", fixed_width=bw)

        master1x = canvas2x.convert("RGBa").resize((CW1, CH1), Image.Resampling.LANCZOS).convert("RGBA")
        with self._master_lock:
            if len(self._master_cache) > 72:
                self._master_cache.clear()
                self._master_2x_cache.clear()
            self._master_cache[cache_k] = master1x
            self._master_2x_cache[cache_k] = canvas2x
        return master1x, canvas2x

    def _get_spot_halo_for_size(self, card_scale: float, size: tuple[int, int]) -> Image.Image:
        """Cached soft blue spotlight rim glow at exact card size (zero resize per frame)."""
        hk = (size[0], size[1])
        with self._master_lock:
            cached = self._spot_halo_cache.get(hk)
        if cached is not None:
            return cached
        base = self._get_spot_halo_1x(card_scale)
        im = base if size == base.size else base.resize(size, Image.Resampling.BILINEAR)
        with self._master_lock:
            if len(self._spot_halo_cache) > 48:
                self._spot_halo_cache.clear()
            self._spot_halo_cache[hk] = im
        return im

    def _get_yaw15_card(self, item: dict, idx_1: int, hover_btn: str | None, yaw_sign: float) -> tuple[Image.Image, int, int]:
        """Return pre-baked 1.5x supersampled perspective card paired with 1x dimensions (zero jaggy edges)."""
        yq = 0 if abs(yaw_sign) <= 0.045 else round(max(-1.0, min(1.0, yaw_sign)) * _YAW_BUCKETS)
        fp = str(item.get("path") or "")
        yk = (f"{fp.lower()}::{idx_1}::{int(float(item.get('mtime') or 0))}", str(hover_btn or ""), yq)
        m1, m2 = self._get_card_master_pair(item, idx_1, hover_btn)
        with self._master_lock:
            cached = self._yaw15_cache.get(yk)
        if cached is not None:
            return cached, m1.width, m1.height

        w15 = _warp_yaw_15x_aa(m2, m1.width, m1.height, yq / float(_YAW_BUCKETS))
        with self._master_lock:
            if len(self._yaw15_cache) > 160:
                self._yaw15_cache.clear()
            self._yaw15_cache[yk] = w15
        return w15, m1.width, m1.height

    def _get_orbit_card(
        self,
        item: dict,
        idx_1: int,
        hover_btn: str | None,
        bin_i: int,
        card_scale: float,
    ) -> Image.Image:
        """Return silky-smooth 1.5x->LANCZOS HD card for discrete 3-deg orbit bin (zero jagged rims)."""
        fp = str(item.get("path") or "")
        csq = round(card_scale * 48)
        ok = (f"{fp.lower()}::{idx_1}::{int(float(item.get('mtime') or 0))}", str(hover_btn or ""), int(bin_i) % _ORBIT_BINS, csq)
        with self._master_lock:
            cached = self._orbit_card_cache.get(ok)
        if cached is not None:
            return cached

        ang = math.radians((bin_i % _ORBIT_BINS) * (360.0 / _ORBIT_BINS))
        sin_a = math.sin(ang)
        cos_a = math.cos(ang)
        depth_z = (sin_a + 1.0) * 0.5
        sc = card_scale * (0.58 + 0.42 * (depth_z ** 1.38))
        yaw = cos_a * (0.94 - 0.14 * depth_z)

        w15, cw1, ch1 = self._get_yaw15_card(item, idx_1, hover_btn, yaw)
        sw = max(48, round(cw1 * sc))
        sh = max(48, round(ch1 * sc))
        if abs(yaw) <= 0.045 and (sw, sh) == (cw1, ch1):
            m1, _ = self._get_card_master_pair(item, idx_1, hover_btn)
            out = m1
        else:
            # LANCZOS from 1.5x supersampled yaw master eliminates both curve staircases and blur!
            out = w15.convert("RGBa").resize((sw, sh), Image.Resampling.LANCZOS).convert("RGBA")

        with self._master_lock:
            if len(self._orbit_card_cache) > 960:
                self._orbit_card_cache.clear()
            self._orbit_card_cache[ok] = out
        return out

    def _get_card_mips(
        self,
        item: dict,
        idx_1: int,
        hover_btn: str | None,
    ) -> tuple[np.ndarray, np.ndarray, int, int]:
        """Build & cache premultiplied 1.0x and LANCZOS 0.78x mipmaps for zero-jitter subpixel warps."""
        fp = str(item.get("path") or "")
        mk = (f"{fp.lower()}::{idx_1}::{int(float(item.get('mtime') or 0))}", str(hover_btn or ""))
        with self._master_lock:
            cached = self._mip_cache.get(mk)
        if cached is not None:
            return cached

        m1, m2 = self._get_card_master_pair(item, idx_1, hover_btn)
        cw1, ch1 = m1.width, m1.height
        mip_1x = _pil_to_premul_rgba(m1)
        m08_pil = m2.convert("RGBa").resize((max(48, round(cw1 * 0.78)), max(48, round(ch1 * 0.78))), Image.Resampling.LANCZOS)
        mip_08x = np.ascontiguousarray(np.array(m08_pil, dtype=np.uint8))
        entry = (mip_1x, mip_08x, cw1, ch1)
        with self._master_lock:
            if len(self._mip_cache) > 48:
                self._mip_cache.clear()
            self._mip_cache[mk] = entry
        return entry

    def _get_spot_halo_arr(self, card_scale: float) -> np.ndarray:
        sq = round(card_scale * 48)
        with self._master_lock:
            cached = self._spot_halo_arr_cache.get(sq)
        if cached is not None:
            return cached
        arr = _pil_to_premul_rgba(self._get_spot_halo_1x(card_scale))
        with self._master_lock:
            if len(self._spot_halo_arr_cache) > 8:
                self._spot_halo_arr_cache.clear()
            self._spot_halo_arr_cache[sq] = arr
        return arr

    def _get_close_btn_arr(self, hov_close: bool) -> np.ndarray:
        with self._master_lock:
            cached = self._close_btn_arr_cache.get(hov_close)
        if cached is not None:
            return cached
        arr = _pil_to_premul_rgba(self._get_close_btn_img(hov_close))
        with self._master_lock:
            self._close_btn_arr_cache[hov_close] = arr
        return arr

    def _get_stage_backdrop_arr(self, win_w: int, win_h: int, card_scale: float) -> np.ndarray:
        s_key = (win_w, win_h, round(card_scale * 48))
        with self._master_lock:
            cached = self._stage_bg_arr_cache.get(s_key)
        if cached is not None:
            return cached.copy()
        arr = _pil_to_premul_rgba(self._get_stage_backdrop(win_w, win_h, card_scale))
        with self._master_lock:
            if len(self._stage_bg_arr_cache) > 8:
                self._stage_bg_arr_cache.clear()
            self._stage_bg_arr_cache[s_key] = arr
        return arr.copy()

    def _get_close_btn_img(self, hov_close: bool) -> Image.Image:
        """Render & cache crisp 2x->1x frosted circular Close (X) button separately from stage backdrop."""
        with self._master_lock:
            cached = self._close_btn_cache.get(hov_close)
        if cached is not None:
            return cached

        cb_sz = 36
        s2 = 2
        cb_s2 = cb_sz * s2
        pad_c = 8 * s2
        cw2 = cb_s2 + pad_c * 2
        btn_hi = Image.new("RGBA", (cw2, cw2), (0, 0, 0, 0))
        sh_b = Image.new("RGBA", (cw2, cw2), (0, 0, 0, 0))
        ImageDraw.Draw(sh_b).ellipse((pad_c, pad_c + 2 * s2, pad_c + cb_s2, pad_c + cb_s2 + 2 * s2), fill=(0, 0, 0, 175))
        btn_hi.alpha_composite(sh_b.filter(ImageFilter.GaussianBlur(radius=3 * s2)))

        c_fill = (198, 46, 66, 242) if hov_close else (22, 36, 70, 236)
        c_bdr = (255, 194, 200, 242) if hov_close else (164, 212, 255, 222)
        fill_disc = Image.new("RGBA", (cw2, cw2), (0, 0, 0, 0))
        ImageDraw.Draw(fill_disc).ellipse((pad_c, pad_c, pad_c + cb_s2, pad_c + cb_s2), fill=c_fill)
        rim_disc = Image.new("RGBA", (cw2, cw2), (0, 0, 0, 0))
        ImageDraw.Draw(rim_disc).ellipse((pad_c, pad_c, pad_c + cb_s2, pad_c + cb_s2), outline=c_bdr, width=max(2, round(1.35 * s2)))
        fill_disc.alpha_composite(rim_disc)
        btn_hi.alpha_composite(fill_disc)
        _draw_vector_glyph(btn_hi, (pad_c, pad_c, pad_c + cb_s2, pad_c + cb_s2), "close", (255, 255, 255) if hov_close else (240, 247, 255), stroke_scale=1.14)
        btn_1x = btn_hi.convert("RGBa").resize((cb_sz + 16, cb_sz + 16), Image.Resampling.LANCZOS).convert("RGBA")
        with self._master_lock:
            self._close_btn_cache[hov_close] = btn_1x
        return btn_1x

    def _get_stage_backdrop(self, win_w: int, win_h: int, card_scale: float) -> Image.Image:
        """Render & cache pure analytical subpixel-AA holographic ellipse track + radial bloom (zero jaggies!)."""
        ox_c, oy_c, rx, ry = self._orbit_metrics(win_w, win_h, card_scale)
        s_key = (win_w, win_h, round(card_scale * 48))
        with self._master_lock:
            cached = self._stage_bg_cache.get(s_key)
        if cached is not None:
            return cached.copy()

        # Quarter-res numpy radial sapphire bloom upscaled smoothly (< 4ms)
        hw, hh = max(16, win_w // 2), max(16, win_h // 2)
        yy_b, xx_b = np.mgrid[0:hh, 0:hw]
        nx = (xx_b - ox_c * 0.5) / float(max(60, rx * 0.56))
        ny = (yy_b - (oy_c + ry * 0.16) * 0.5) / float(max(30, ry * 0.72))
        bloom = np.exp(-1.55 * (nx * nx + ny * ny)) * 42.0
        bg_arr = np.zeros((hh, hw, 4), dtype=np.uint8)
        bg_arr[:, :, 0] = 36
        bg_arr[:, :, 1] = 116
        bg_arr[:, :, 2] = 248
        bg_arr[:, :, 3] = np.clip(np.rint(bloom), 0, 255).astype(np.uint8)
        bg = Image.fromarray(bg_arr, mode="RGBA").resize((win_w, win_h), Image.Resampling.BILINEAR)

        # Analytical subpixel ellipse SDF over the tight orbit crop (no Pillow 1x staircase jaggies!)
        pad_e = 18
        x0 = max(0, ox_c - rx - pad_e)
        y0 = max(0, oy_c - ry - pad_e)
        x1 = min(win_w, ox_c + rx + pad_e)
        y1 = min(win_h, oy_c + ry + pad_e)
        ew, eh = max(4, x1 - x0), max(4, y1 - y0)

        yy_e, xx_e = np.mgrid[y0:y1, x0:x1]
        dx = (xx_e + 0.5) - ox_c
        dy = (yy_e + 0.5) - oy_c

        # Outer precision ellipse + halo (exact perpendicular pixel distance via gradient normalization)
        rx_f, ry_f = float(rx), float(ry)
        s_out = np.sqrt((dx / rx_f) ** 2 + (dy / ry_f) ** 2)
        grad_out = np.sqrt((dx / (rx_f * rx_f)) ** 2 + (dy / (ry_f * ry_f)) ** 2) + 1e-8
        d_out = np.abs(s_out - 1.0) * np.maximum(s_out, 0.2) / grad_out

        # Smooth front brightness modulation (bright cyan-blue in front, soft fade in rear, no hard arc seams)
        front_mod = 0.34 + 0.66 * (np.clip((dy / ry_f + 1.0) * 0.5, 0.0, 1.0) ** 1.35)
        halo_a = np.exp(-0.5 * (d_out / 3.4) ** 2) * (62.0 * front_mod)
        # Anti-aliased ~1.4px core line slightly thicker/brighter toward front
        half_w = 0.62 + 0.32 * front_mod
        core_a = np.clip((half_w + 0.65 - d_out) / 1.3, 0.0, 1.0) * (225.0 * front_mod)

        # Inner subtle concentric track (0.90x)
        irx_f, iry_f = rx_f * 0.90, ry_f * 0.88
        s_in = np.sqrt((dx / irx_f) ** 2 + (dy / iry_f) ** 2)
        grad_in = np.sqrt((dx / (irx_f * irx_f)) ** 2 + (dy / (iry_f * iry_f)) ** 2) + 1e-8
        d_in = np.abs(s_in - 1.0) * np.maximum(s_in, 0.2) / grad_in
        inner_a = np.clip((1.05 - d_in) / 1.3, 0.0, 1.0) * (68.0 * front_mod)

        tot_a = np.clip(np.maximum(halo_a, np.maximum(core_a, inner_a)), 0.0, 255.0)
        core_w = np.clip(core_a / np.maximum(tot_a, 1e-5), 0.0, 1.0)
        ring_arr = np.empty((eh, ew, 4), dtype=np.uint8)
        ring_arr[:, :, 0] = np.clip(np.rint(92.0 + 96.0 * core_w * front_mod), 0, 255).astype(np.uint8)
        ring_arr[:, :, 1] = np.clip(np.rint(170.0 + 58.0 * core_w * front_mod), 0, 255).astype(np.uint8)
        ring_arr[:, :, 2] = 255
        ring_arr[:, :, 3] = np.rint(tot_a).astype(np.uint8)
        bg.alpha_composite(Image.fromarray(ring_arr, mode="RGBA"), (x0, y0))

        with self._master_lock:
            if len(self._stage_bg_cache) > 8:
                self._stage_bg_cache.clear()
            self._stage_bg_cache[s_key] = bg
        return bg.copy()

    def _render_frame(self, win_w: int, win_h: int, card_scale: float) -> tuple[Image.Image, list[tuple[int, int, int, int, str, Any]]]:
        hits: list[tuple[int, int, int, int, str, Any]] = []
        hov_close = (self._hover_zone == "close")

        cb_sz = 36
        cb_x1 = win_w - cb_sz - 14
        cb_y1 = 12
        cb_box = (cb_x1 - 4, cb_y1 - 4, cb_x1 + cb_sz + 4, cb_y1 + cb_sz + 4)
        hits.append((*cb_box, "close", None))

        if not self._items:
            canvas = self._get_stage_backdrop(win_w, win_h, card_scale)
            bw, bh = min(360, win_w - 60), 74
            bx1 = (win_w - bw) // 2
            by1 = (win_h - bh) // 2
            _draw_hd_rounded_panel(
                canvas, (bx1, by1, bx1 + bw, by1 + bh), 16,
                ((22, 38, 74, 224), (14, 24, 48, 226), (10, 18, 38, 230)),
                (128, 184, 255, 195), border_w=2, top_sheen_a=32,
            )
            msg = f"No recent files found ({self._query_label})"
            self._ui["draw_ui_text"](canvas, (bx1, by1 + 27), msg, 13, (236, 242, 255), weight=600, max_width=bw - 24, align="center", fixed_width=bw)
            canvas.alpha_composite(self._get_close_btn_img(hov_close), (cb_x1 - 8, cb_y1 - 8))
            return canvas, hits

        ox_c, oy_c, rx, ry = self._orbit_metrics(win_w, win_h, card_scale)
        n = len(self._items)
        front_idx = round(self._scroll_pos) % n
        settled = abs(self._scroll_pos - round(self._scroll_pos)) <= 0.0025 and abs(self._scroll_vel) <= 0.025 and not self._dragging

        placed = []
        for idx, it in enumerate(self._items):
            rel = (idx - self._scroll_pos) % n
            if rel > n / 2.0:
                rel -= n
            ang_deg = 90.0 + rel * (360.0 / n)
            ang = math.radians(ang_deg)
            placed.append((math.sin(ang), math.cos(ang), idx, it, rel))
        placed.sort(key=lambda r: r[0])

        card_hits: list[tuple[int, int, int, int, str, Any]] = []
        use_fast_cv = _cv2 is not None
        stage_arr = self._get_stage_backdrop_arr(win_w, win_h, card_scale) if use_fast_cv else None
        canvas = None if use_fast_cv else self._get_stage_backdrop(win_w, win_h, card_scale)
        halo_arr = self._get_spot_halo_arr(card_scale) if use_fast_cv else None
        pad_ratio_x = self.CARD_PAD / (self.CARD_W + 2 * self.CARD_PAD)
        pad_ratio_y = self.CARD_PAD / (self.CARD_H + 2 * self.CARD_PAD)

        for sin_a, cos_a, idx, it, rel in placed:
            front_w = max(0.0, 1.0 - abs(rel) / 0.48) ** 1.5
            is_front = (idx == front_idx and abs(rel) < 0.30)
            hov_b = self._hover_zone if (is_front and settled and self._hover_zone in ("open", "read", "send")) else None
            cx = ox_c + rx * cos_a
            cy = oy_c + ry * sin_a

            if use_fast_cv:
                depth_z = (sin_a + 1.0) * 0.5
                sc = card_scale * (0.58 + 0.42 * (depth_z ** 1.38))
                yaw = cos_a * (0.94 - 0.14 * depth_z)
                mip_1x, mip_08x, cw1, ch1 = self._get_card_mips(it, idx + 1, hov_b)
                w_f = cw1 * sc
                h_f = ch1 * sc
                if settled and abs(rel) < 0.004 and abs(w_f - cw1) < 1.2:
                    dx_0 = round(cx - cw1 * 0.5)
                    dy_0 = round(cy - ch1 * 0.5)
                    if front_w > 0.12 and halo_arr is not None:
                        _composite_premul_rgba(stage_arr, halo_arr, dx_0, dy_0, opacity=min(1.0, (front_w - 0.12) / 0.88))
                    _composite_premul_rgba(stage_arr, mip_1x, dx_0, dy_0)
                else:
                    mip_src = mip_1x if sc >= 0.82 else mip_08x
                    mh, mw = mip_src.shape[:2]
                    mat_c, x0, y0, bw, bh = _perspective_matrix_for_quad(mw, mh, cx, cy, w_f, h_f, yaw)
                    if front_w > 0.14 and halo_arr is not None:
                        hh_m, hw_m = halo_arr.shape[:2]
                        mat_h, hx0, hy0, hbw, hbh = _perspective_matrix_for_quad(hw_m, hh_m, cx, cy, w_f, h_f, yaw)
                        halo_p = _cv2.warpPerspective(
                            halo_arr, mat_h, (hbw, hbh),
                            flags=_cv2.INTER_LINEAR,
                            borderMode=_cv2.BORDER_CONSTANT,
                            borderValue=(0, 0, 0, 0),
                        )
                        _composite_premul_rgba(stage_arr, halo_p, hx0, hy0, opacity=min(1.0, (front_w - 0.14) / 0.86))
                    card_p = _cv2.warpPerspective(
                        mip_src, mat_c, (bw, bh),
                        flags=_cv2.INTER_CUBIC if sc >= 0.78 else _cv2.INTER_LINEAR,
                        borderMode=_cv2.BORDER_CONSTANT,
                        borderValue=(0, 0, 0, 0),
                    )
                    _composite_premul_rgba(stage_arr, card_p, x0, y0)
                x1 = round(cx - w_f * (0.5 - pad_ratio_x))
                y1 = round(cy - h_f * (0.5 - pad_ratio_y))
                x2 = round(cx + w_f * (0.5 - pad_ratio_x))
                y2 = round(cy + h_f * (0.5 - pad_ratio_y))
            else:
                ang_deg = (90.0 + rel * (360.0 / n)) % 360.0
                bin_i = round(ang_deg / (360.0 / _ORBIT_BINS)) % _ORBIT_BINS
                b_ang = math.radians(bin_i * (360.0 / _ORBIT_BINS))
                depth_z = (math.sin(b_ang) + 1.0) * 0.5
                sc = card_scale * (0.58 + 0.42 * (depth_z ** 1.38))
                im_c = self._get_orbit_card(it, idx + 1, hov_b, bin_i, card_scale)
                dx = round(cx - im_c.width / 2)
                dy = round(cy - im_c.height / 2)
                if (front_w > 0.12 and settled) or front_w > 0.22:
                    canvas.alpha_composite(self._get_spot_halo_for_size(card_scale, im_c.size), (dx, dy))
                canvas.alpha_composite(im_c, (dx, dy))
                pad_w = round(im_c.width * pad_ratio_x)
                pad_h = round(im_c.height * pad_ratio_y)
                x1 = dx + pad_w
                y1 = dy + pad_h
                x2 = dx + im_c.width - pad_w
                y2 = dy + im_c.height - pad_h

            if is_front:
                cw_i = max(80, x2 - x1)
                bh_i = max(22, round(29 * sc))
                by1_i = y2 - round(44 * sc)
                bx0_i = x1 + round(16 * sc)
                bw_i = max(32, (cw_i - round(32 * sc) - round(14 * sc)) // 3)
                gap_i = round(7 * sc)
                btn_hits = []
                for ai, act_id in enumerate(("open", "read", "send")):
                    abx1 = bx0_i + ai * (bw_i + gap_i)
                    btn_hits.append((abx1, by1_i, abx1 + bw_i, by1_i + bh_i, act_id, dict(it)))
                card_hits.extend(reversed(btn_hits))
                card_hits.append((x1, y1, x2, y2, "spot_body", dict(it)))
            else:
                card_hits.append((x1, y1, x2, y2, f"card:{idx}", idx))

        hits.extend(reversed(card_hits))
        if use_fast_cv:
            _composite_premul_rgba(stage_arr, self._get_close_btn_arr(hov_close), cb_x1 - 8, cb_y1 - 8)
            self._stage_frame_buf = stage_arr
            return Image.frombuffer("RGBa", (win_w, win_h), stage_arr, "raw", "RGBa", 0, 1), hits
        canvas.alpha_composite(self._get_close_btn_img(hov_close), (cb_x1 - 8, cb_y1 - 8))
        return canvas, hits

    def _render_now(self, force: bool = False) -> None:
        if self._closing or not self._visible or not self.is_alive():
            return
        px, py, win_w, win_h, card_scale = self._stage_geometry()
        n = len(self._items)
        pos_q = round(self._scroll_pos * 3200) if n else 0
        key = (
            self._loading,
            n,
            self._query_label,
            pos_q,
            self._hover_zone,
            len(self._thumbs),
            win_w,
            win_h,
            px,
            py,
        )
        if not force and key == self._last_render_key:
            return
        self._last_render_key = key

        img, hits = self._render_frame(win_w, win_h, card_scale)
        self._hits = hits
        first_map = not self._shown_native
        pos_changed = first_map or ((px, py) != self._cur_pos) or (img.size != self._cur_size)
        self._cur_pos = (px, py)
        self._cur_size = img.size
        slide_y = round((1.0 - self._alpha) * 14) if self._alpha < 0.99 else 0
        op = max(1, min(255, round(self._alpha * 255)))
        try:
            if first_map:
                self.win.geometry(f"{win_w}x{win_h}+{px}+{py}")
                self.win.deiconify()
                self.win.update_idletasks()
                if os.name == "nt":
                    self.hwnd = layered_window.enable(self.win, click_through=False, no_activate=False)
                self._shown_native = True
            elif pos_changed:
                self.win.geometry(f"{win_w}x{win_h}+{px}+{py}")
            layered_window.present(self.hwnd, img, px, py - slide_y, opacity=op)
            self._last_frame_present_t = time.monotonic()
            if os.name == "nt" and pos_changed:
                set_pos = self._ui["win32_set_pos"]
                if callable(set_pos) and self.hwnd:
                    set_pos(self.hwnd, -1, px, py - slide_y, win_w, win_h, 0x0040)
        except Exception:
            pass

    def step_animation(self, _dt: float = 0.016) -> bool:
        """Advance smooth spring-damped orbit rotation, snap, and hardware fade using real wall-clock dt."""
        if not self._visible or not self.is_alive():
            return False

        now_t = time.monotonic()
        dt_c = max(0.004, min(0.032, now_t - self._last_step_t))
        self._last_step_t = now_t

        if self._dirty_thumb_paths:
            self._dirty_thumb_paths.clear()
            self._render_now(force=True)

        if self._wheel_snap_pending and not self._dragging and (now_t - self._last_wheel_t) >= 0.085:
            self._wheel_snap_pending = False
            self._scroll_target = float(round(self._scroll_target))

        changed = False

        if not self._dragging and self._items:
            disp = self._scroll_pos - self._scroll_target
            if abs(disp) > 0.002 or abs(self._scroll_vel) > 0.012:
                # Critically damped second-order spring -> smooth acceleration & glide with zero abrupt stops
                omega = 13.0
                steps = 2
                sdt = dt_c / steps
                for _ in range(steps):
                    accel = -(omega * omega) * (self._scroll_pos - self._scroll_target) - 2.0 * omega * self._scroll_vel
                    self._scroll_vel += accel * sdt
                    self._scroll_pos += self._scroll_vel * sdt
                if abs(self._scroll_pos - self._scroll_target) <= 0.0025 and abs(self._scroll_vel) <= 0.025:
                    self._scroll_pos = float(self._scroll_target)
                    self._scroll_vel = 0.0
                self._render_now(force=False)
                changed = True
            elif self._scroll_pos != self._scroll_target:
                self._scroll_pos = float(self._scroll_target)
                self._scroll_vel = 0.0
                self._render_now(force=False)

        if abs(self._alpha_target - self._alpha) > 0.01:
            rate = 18.0 if self._alpha_target > self._alpha else 20.0
            self._alpha += (self._alpha_target - self._alpha) * (1.0 - math.exp(-rate * dt_c))
            if abs(self._alpha_target - self._alpha) <= 0.015:
                self._alpha = self._alpha_target
            if self._alpha_target == 0.0 and self._alpha <= 0.02:
                self._finish_hide(restore_focus=True)
                return False
            try:
                if layered_window.is_valid(self.hwnd):
                    slide_y = round((1.0 - self._alpha) * 14)
                    layered_window.update_transform(
                        self.hwnd, self._cur_pos[0], self._cur_pos[1] - slide_y, max(4, min(255, round(self._alpha * 255)))
                    )
            except Exception:
                pass
            changed = True

        return changed or self._wheel_snap_pending

    def sync_position(self) -> None:
        if not self._visible or not self.is_alive():
            return
        px, py, win_w, win_h, _ = self._stage_geometry()
        if (px, py) == self._cur_pos and (win_w, win_h) == self._cur_size:
            return
        if (win_w, win_h) != self._cur_size:
            self._render_now(force=True)
            return
        self._cur_pos = (px, py)
        try:
            if layered_window.is_valid(self.hwnd):
                slide_y = round((1.0 - self._alpha) * 14)
                layered_window.update_transform(
                    self.hwnd, px, py - slide_y, max(4, min(255, round(self._alpha * 255)))
                )
        except Exception:
            self._render_now(force=True)

    def step_orbit(self, delta_slots: int) -> str:
        if not self._items:
            return "break"
        self._wheel_snap_pending = False
        was_idle = abs(self._scroll_target - self._scroll_pos) <= 0.01 and abs(self._scroll_vel) <= 0.02
        self._scroll_target = float(round(self._scroll_target) + int(delta_slots))
        if was_idle:
            self._last_step_t = time.monotonic() - 0.010
        self._schedule_anim(1)
        return "break"

    def focus_index(self, idx_0: int) -> None:
        if not self._items:
            return
        self._wheel_snap_pending = False
        n = len(self._items)
        rel = (idx_0 - round(self._scroll_pos)) % n
        if rel > n / 2.0:
            rel -= n
        was_idle = abs(self._scroll_target - self._scroll_pos) <= 0.01 and abs(self._scroll_vel) <= 0.02
        self._scroll_target = float(round(self._scroll_pos) + rel)
        if was_idle:
            self._last_step_t = time.monotonic() - 0.010
        self._schedule_anim(1)

    def open_active_slot(self) -> None:
        if not self._items:
            return
        front_idx = round(self._scroll_pos) % len(self._items)
        self.overlay.hologram_file_action(self._items[front_idx], "open")

    def hide(self, *, instant: bool = False) -> None:
        if not self._visible and not self._shown_native:
            return
        if instant:
            self._finish_hide(restore_focus=False)
            return
        self._alpha_target = 0.0
        self._hover_zone = None
        self._schedule_anim(1)

    def _finish_hide(self, *, restore_focus: bool = False) -> None:
        if self._anim_after_id is not None:
            try:
                self.win.after_cancel(self._anim_after_id)
            except Exception:
                pass
            self._anim_after_id = None
        self._visible = False
        self._shown_native = False
        self._hover_zone = None
        self._dragging = False
        self._drag_moved = False
        self._scroll_vel = 0.0
        self._wheel_snap_pending = False
        self._hits = []
        self._last_render_key = None
        self._load_gen += 1
        self._thumb_gen += 1
        self._alpha = 0.0
        self._alpha_target = 0.0
        if self.hwnd:
            layered_window.release(self.hwnd)
        if self.is_alive():
            try:
                self.win.withdraw()
            except Exception:
                pass
        if restore_focus:
            self._restore_prev_fg()
        if hasattr(self.overlay, "sync_monitor_count"):
            try:
                self.overlay.sync_monitor_count(force_menu=True)
            except Exception:
                pass

    def destroy(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self._anim_after_id is not None:
            try:
                self.win.after_cancel(self._anim_after_id)
            except Exception:
                pass
            self._anim_after_id = None
        self._visible = False
        self._shown_native = False
        self._load_gen += 1
        self._thumb_gen += 1
        if self.hwnd:
            layered_window.release(self.hwnd)
        with self._master_lock:
            self._master_cache.clear()
            self._master_2x_cache.clear()
            self._mip_cache.clear()
            self._yaw15_cache.clear()
            self._card_shell_2x = None
            self._spot_halo_cache.clear()
            self._spot_halo_arr_cache.clear()
            self._close_btn_cache.clear()
            self._close_btn_arr_cache.clear()
            self._orbit_card_cache.clear()
            self._stage_bg_cache.clear()
            self._stage_bg_arr_cache.clear()
            self._stage_frame_buf = None
        try:
            if self.win and self.win.winfo_exists():
                self.win.destroy()
        except Exception:
            pass

    def _on_destroy(self, event) -> None:
        if event.widget is self.win:
            self._closing = True

    def _hit_at(self, lx: int, ly: int) -> tuple[str | None, Any]:
        for x1, y1, x2, y2, zname, data in self._hits:
            if x1 <= lx <= x2 and y1 <= ly <= y2:
                return zname, data
        return None, None

    def _set_hover(self, zone: str | None) -> None:
        if zone != self._hover_zone:
            self._hover_zone = zone
            if not self._dragging:
                self._render_now(force=False)

    def _on_motion(self, event) -> None:
        if self._dragging:
            return
        zname, _ = self._hit_at(event.x, event.y)
        self._set_hover(zname)

    def _on_press(self, event) -> None:
        self._drag_start_x = float(event.x)
        self._drag_start_y = float(event.y)
        self._drag_base_pos = float(self._scroll_pos)
        self._wheel_snap_pending = False
        self._dragging = True
        self._drag_moved = False
        self._last_drag_x = float(event.x)
        self._last_drag_t = time.monotonic()
        self._drag_vel = 0.0
        self._activate_for_keys()

    def _on_drag(self, event) -> None:
        if not self._dragging or not self._items:
            return
        dx = float(event.x) - self._drag_start_x
        if not self._drag_moved and (abs(dx) > 6.0 or abs(float(event.y) - self._drag_start_y) > 6.0):
            self._drag_moved = True
            self._hover_zone = None
        if self._drag_moved:
            px_per_slot = max(95.0, float(self._cur_size[0]) * 0.145)
            new_pos = self._drag_base_pos - (dx / px_per_slot)
            now_t = time.monotonic()
            dt_d = max(0.004, now_t - self._last_drag_t)
            inst_vel = -((float(event.x) - self._last_drag_x) / px_per_slot) / dt_d
            self._drag_vel = self._drag_vel * 0.45 + inst_vel * 0.55
            self._last_drag_x = float(event.x)
            self._last_drag_t = now_t
            self._scroll_pos = new_pos
            self._scroll_target = new_pos
            self._render_now(force=False)

    def _on_release(self, event) -> None:
        was_dragged = self._drag_moved
        self._dragging = False
        self._drag_moved = False
        if was_dragged and self._items:
            projected = self._scroll_pos + max(-1.8, min(1.8, self._drag_vel * 0.16))
            self._scroll_vel = self._drag_vel * 0.55
            self._scroll_target = float(round(projected))
            self._last_step_t = time.monotonic() - 0.008
            self._schedule_anim(1)
            return

        zname, data = self._hit_at(event.x, event.y)
        if zname == "close":
            self.hide()
            return
        if zname in ("open", "read", "send") and isinstance(data, dict):
            self.overlay.hologram_file_action(data, zname)
            return
        if zname == "spot_body" and isinstance(data, dict):
            self.overlay.hologram_file_action(data, "open")
            return
        if zname and zname.startswith("card:") and isinstance(data, int):
            self.focus_index(data)

    def _on_wheel(self, event) -> str:
        if not self._items:
            return "break"
        raw_delta = float(getattr(event, "delta", 0))
        if abs(raw_delta) < 2.0:
            return "break"
        now_w = time.monotonic()
        was_idle = abs(self._scroll_target - self._scroll_pos) <= 0.01 and abs(self._scroll_vel) <= 0.02
        if abs(raw_delta) >= 100.0:
            # Discrete mouse-wheel detents step cleanly 1 full slot immediately (zero secondary snap hitch!)
            detents = round(raw_delta / 120.0) or (1 if raw_delta > 0 else -1)
            self._wheel_snap_pending = False
            self._scroll_target = float(round(self._scroll_target) - detents)
        else:
            # Precision trackpad micro-deltas glide smoothly and settle softly once fingers pause
            self._last_wheel_t = now_w
            self._wheel_snap_pending = True
            self._scroll_target = float(self._scroll_target - (raw_delta / 120.0))
        if was_idle:
            self._last_step_t = now_w - 0.010
        self._schedule_anim(1)
        return "break"

    def _on_key(self, event) -> None:
        sym = str(getattr(event, "keysym", "") or "")
        if sym in ("1", "2", "3", "4", "5", "6", "7", "8", "9"):
            idx = int(sym) - 1
            if 0 <= idx < len(self._items):
                self.focus_index(idx)
