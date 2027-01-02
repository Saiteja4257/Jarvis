"""Top-center Windows voice control with 4x-supersampled Ultramarine Mascot UI, smooth bounce, and blinking eyes."""
import asyncio
import ctypes as ct
from ctypes import wintypes as wt
import math
import os
import queue
import random
import sys
import threading
import time
import tkinter as tk
from collections import deque
from functools import lru_cache
from pathlib import Path
from tkinter import messagebox

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageTk

from core import jarvis_config
from ui import layered_window
from ui.hologram_view import HologramFileView

WIDTH = 120
HEIGHT = 132
PILL_WIDTH = 536
EXPANDED_WIDTH = 568
PAD_X = (EXPANDED_WIDTH - PILL_WIDTH) // 2
PILL_CY = HEIGHT // 2
CAPTION_TOP = 8 + HEIGHT - 2
CAPTION_MAX_W = 580
SCALE = 4
MIC_X, MIC_Y = 52, PILL_CY
SPEAKER_X, SPEAKER_Y = 114, PILL_CY
LIVE_X, LIVE_Y = 176, PILL_CY
LIVE_RECT = (LIVE_X - 22, PILL_CY - 22, LIVE_X + 22, PILL_CY + 22)
CHAT_X, CHAT_Y = 360, PILL_CY
MENU_X, MENU_Y = 422, PILL_CY
CLOSE_X, CLOSE_Y = 484, PILL_CY
MASCOT_SIZE = 115
MASCOT_PATH = jarvis_config.resource_path("assets/Curled Ultramarine Ribbon Mascot.png")


def _outer_bg_mask(cand: np.ndarray) -> np.ndarray:
    """Return boolean mask of background pixels connected to the image border."""
    h, w = cand.shape
    runs_per_row = []
    q = deque()
    visited = set()
    for y in range(h):
        p = np.pad(cand[y], 1)
        starts = np.flatnonzero(~p[:-1] & p[1:])
        ends = np.flatnonzero(p[:-1] & ~p[1:])
        row_runs = list(zip(starts.tolist(), ends.tolist()))
        runs_per_row.append(row_runs)
        for idx, (x0, x1) in enumerate(row_runs):
            if y == 0 or y == h - 1 or x0 == 0 or x1 == w:
                q.append((y, idx, x0, x1))
                visited.add((y, idx))

    outer_bg = np.zeros((h, w), dtype=bool)
    while q:
        y, idx, x0, x1 = q.popleft()
        outer_bg[y, x0:x1] = True
        for ny in (y - 1, y + 1):
            if 0 <= ny < h:
                for nidx, (nx0, nx1) in enumerate(runs_per_row[ny]):
                    if (ny, nidx) not in visited and nx0 < x1 and x0 < nx1:
                        visited.add((ny, nidx))
                        q.append((ny, nidx, nx0, nx1))
    return outer_bg


@lru_cache(maxsize=1)
def _mascot_4x() -> Image.Image:
    """Extract silky-smooth, zero-white-fringe transparent cutout of Curled Ultramarine Ribbon Mascot at 4x."""
    with Image.open(MASCOT_PATH) as src:
        work = src.convert("RGBA").resize((627, 627), Image.Resampling.LANCZOS)
    arr = np.asarray(work, dtype=np.float32)
    rgb = arr[:, :, :3]
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    outer_bg = _outer_bg_mask(chroma <= 32.0)
    fg = ~outer_bg

    ys, xs = np.where(fg)
    x1, y1, x2, y2 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1

    # Contract rim slightly inward and Gaussian-feather so studio white bounce never creates a jagged white edge
    core_mask = Image.fromarray(fg.astype(np.uint8) * 255, mode="L").filter(ImageFilter.MinFilter(5))
    alpha_f = np.asarray(core_mask.filter(ImageFilter.GaussianBlur(radius=1.8)), dtype=np.float32) / 255.0

    # Replace edge pixel colors cleanly by bleeding pure interior ultramarine fur outward
    valid = (np.asarray(core_mask) == 255) & (chroma > 45.0)
    rgb_pure = rgb.copy()
    for _ in range(4):
        need = (~valid) & (alpha_f > 0.01)
        if not need.any():
            break
        acc = np.zeros_like(rgb_pure)
        cnt = np.zeros(rgb_pure.shape[:2], dtype=np.float32)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            sv = np.roll(valid, (dy, dx), axis=(0, 1))
            sr = np.roll(rgb_pure, (dy, dx), axis=(0, 1))
            hit = need & sv
            acc[hit] += sr[hit]
            cnt[hit] += 1.0
        fill = need & (cnt > 0)
        rgb_pure[fill] = acc[fill] / cnt[fill][:, None]
        valid[fill] = True

    alpha_smooth = np.clip((alpha_f - 0.12) / 0.78, 0.0, 1.0)
    cut = Image.fromarray(np.dstack([rgb_pure, np.clip(alpha_smooth * 255.0, 0.0, 255.0)]).astype(np.uint8), "RGBA")
    cut = cut.crop((x1, y1, x2, y2))

    target = MASCOT_SIZE * SCALE
    fit = target / max(cut.size)
    scaled = cut.convert("RGBa").resize((round(cut.width * fit), round(cut.height * fit)), Image.Resampling.LANCZOS).convert("RGBA")

    hi = (WIDTH * SCALE, HEIGHT * SCALE)
    canvas = Image.new("RGBA", hi)
    canvas.alpha_composite(scaled, ((hi[0] - scaled.width) // 2, (hi[1] - scaled.height) // 2))
    return canvas


@lru_cache(maxsize=1)
def _mascot_eye_rig():
    """Return (closed_face_base_4x, [(x0, y0, x1, y1, eye_rgba), ...]) for seamless natural blinking."""
    base = _mascot_4x()
    arr = np.asarray(base, dtype=np.float32)
    r, b, a = arr[:, :, 0], arr[:, :, 2], arr[:, :, 3]
    eye_mask = (a > 200) & (r > 165) & (r >= b - 20)
    cx = base.width // 2
    face_arr = arr.copy()
    eyes = []

    for side_sel in (np.arange(base.width)[None, :] < cx, np.arange(base.width)[None, :] >= cx):
        sel = eye_mask & side_sel
        ey, ex = np.where(sel)
        if ey.size == 0:
            continue
        x0, y0 = max(1, int(ex.min()) - 4), max(1, int(ey.min()) - 4)
        x1, y1 = min(base.width - 1, int(ex.max()) + 5), min(base.height - 1, int(ey.max()) + 5)
        sub = arr[y0:y1, x0:x1]
        sr = sub[:, :, 0]
        whiteness = np.clip((sr - 40.0) / 140.0, 0.0, 1.0)
        patch_u8 = np.clip(whiteness * 255.0, 0, 255).astype(np.uint8)
        dil = np.asarray(Image.fromarray(patch_u8).filter(ImageFilter.MaxFilter(5)))
        blur = np.asarray(Image.fromarray(dil).filter(ImageFilter.GaussianBlur(radius=1.8))) / 255.0
        blend_m = np.maximum(whiteness, blur)

        w_p = x1 - x0
        left_edge = arr[y0:y1, max(0, x0 - 4):x0 + 1, :3].mean(axis=1, keepdims=True)
        right_edge = arr[y0:y1, x1 - 1:min(base.width, x1 + 4), :3].mean(axis=1, keepdims=True)
        t_x = np.linspace(0.0, 1.0, w_p, dtype=np.float32)[None, :, None]
        face_patch = left_edge * (1.0 - t_x) + right_edge * t_x
        face_arr[y0:y1, x0:x1, :3] = sub[:, :, :3] * (1.0 - blend_m[:, :, None]) + face_patch * blend_m[:, :, None]

        eye_rgba = np.zeros((y1 - y0, w_p, 4), dtype=np.uint8)
        eye_rgba[:, :, :3] = np.clip(sub[:, :, :3], 0, 255).astype(np.uint8)
        eye_rgba[:, :, 3] = np.clip(np.clip((sr - 28.0) / 110.0, 0.0, 1.0) * 255.0, 0, 255).astype(np.uint8)
        eyes.append((x0, y0, x1, y1, Image.fromarray(eye_rgba, "RGBA")))

    return Image.fromarray(face_arr.astype(np.uint8), "RGBA"), eyes


@lru_cache(maxsize=16)
def _mascot_blink_premul(blink_q: int) -> Image.Image:
    """Return premultiplied 4x mascot canvas for quantized blink step 0 (open) .. 10 (closed)."""
    if blink_q <= 0:
        return _mascot_4x().convert("RGBa")
    closed_base, eyes = _mascot_eye_rig()
    bval = min(1.0, max(0.0, blink_q / 10.0))
    open_frac = 1.0 - bval
    frame4 = closed_base.copy()
    for x0, y0, x1, y1, eye_img in eyes:
        w_p, h_p = eye_img.size
        pivot_y = y0 + round(h_p * 0.60)
        if open_frac > 0.08:
            nh = max(2, round(h_p * open_frac))
            squashed = eye_img.convert("RGBa").resize((w_p, nh), Image.Resampling.LANCZOS).convert("RGBA")
            cy_off = round(0.10 * h_p * (1.0 - open_frac))
            py = y0 + (h_p - nh) // 2 + cy_off
            frame4.alpha_composite(squashed, (x0, py))
        if bval > 0.65:
            crease_a = round(min(1.0, (bval - 0.65) / 0.35) * 195)
            ImageDraw.Draw(frame4).arc((x0 + 5, pivot_y - 6, x1 - 5, pivot_y + 7), 15, 165, fill=(2, 5, 22, crease_a), width=4)
    return frame4.convert("RGBa")


@lru_cache(maxsize=16)
def _mascot_blink_2x_premul(blink_q: int) -> Image.Image:
    """Cached 2x premultiplied mascot canvas for ultra-fast subpixel bounce transforms."""
    return _mascot_blink_premul(blink_q).resize((WIDTH * 2, HEIGHT * 2), Image.Resampling.LANCZOS)


@lru_cache(maxsize=16)
def _mascot_static_1x(blink_q: int) -> Image.Image:
    """Cached 1x resting mascot image for the given blink step."""
    return _mascot_blink_premul(blink_q).resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS).convert("RGBA")


def _mascot_transformed_1x(blink_q: int, bounce_y: float) -> Image.Image:
    """Render subpixel-smooth bouncing & squash-stretch mascot at 1x via single-pass 2x->1x BICUBIC transform."""
    if abs(bounce_y) < 0.01:
        return _mascot_static_1x(blink_q)
    sy = max(0.93, min(1.07, 1.0 - 0.010 * bounce_y))
    sx = 1.0 / math.sqrt(sy)
    cx, cy = WIDTH * 0.5, PILL_CY
    s2 = 2.0
    matrix = (
        s2 / sx, 0.0, cx * s2 * (1.0 - 1.0 / sx),
        0.0, s2 / sy, cy * s2 - (s2 / sy) * (cy + bounce_y),
    )
    return _mascot_blink_2x_premul(blink_q).transform((WIDTH, HEIGHT), Image.Transform.AFFINE, matrix, resample=Image.Resampling.BICUBIC).convert("RGBA")


@lru_cache(maxsize=1)
def _skydive_icon_1x():
    """Crisp 1x Ultramarine mascot icon downsampled with premultiplied RGBa."""
    return _mascot_static_1x(0)


def skydive_icon():
    return _skydive_icon_1x()


@lru_cache(maxsize=24)
def _skydive_halo_1x(color_hex: str, active: bool, hovered: bool):
    """Solid 3D cast shadow + contour status aura hugging the Ultramarine mascot."""
    hi = (WIDTH * SCALE, HEIGHT * SCALE)
    mask = _mascot_4x().getchannel("A")
    rgb = tuple(int(color_hex[i:i+2], 16) for i in (1, 3, 5))

    shade = Image.new("RGBA", hi)
    cast_mask = mask.point(lambda p: round(p * 0.65))
    cast_img = Image.new("RGBA", hi, (0, 0, 0, 0))
    cast_img.putalpha(cast_mask)
    shade.alpha_composite(cast_img, (0, 2 * SCALE))

    halo_alpha = (95 if hovered else 75) if active else (65 if hovered else 40)
    halo_mask = mask.filter(ImageFilter.MaxFilter(5)).point(lambda p: round(p * (halo_alpha / 255.0)))
    glow = Image.new("RGBA", hi, (*rgb, 0))
    glow.putalpha(halo_mask)
    shade.alpha_composite(glow)

    blur_r = (3.4 if hovered else 2.9) * SCALE
    return shade.filter(ImageFilter.GaussianBlur(radius=blur_r)).convert("RGBa").resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS).convert("RGBA")


@lru_cache(maxsize=24)
def _halo_premul(color_hex: str, active: bool, hovered: bool):
    return _skydive_halo_1x(color_hex, active, hovered).convert("RGBa")


def _halo_transformed_1x(color_hex: str, active: bool, hovered: bool, bounce_y: float) -> Image.Image:
    if abs(bounce_y) < 0.01:
        return _skydive_halo_1x(color_hex, active, hovered)
    sy = max(0.93, min(1.07, 1.0 - 0.010 * bounce_y))
    sx = 1.0 / math.sqrt(sy)
    cx, cy = WIDTH * 0.5, PILL_CY
    matrix = (
        1.0 / sx, 0.0, cx * (1.0 - 1.0 / sx),
        0.0, 1.0 / sy, cy - (1.0 / sy) * (cy + bounce_y * 0.85),
    )
    return _halo_premul(color_hex, active, hovered).transform((WIDTH, HEIGHT), Image.Transform.AFFINE, matrix, resample=Image.Resampling.BILINEAR).convert("RGBA")


@lru_cache(maxsize=1)
def _implode_grid():
    """Precomputed polar/Cartesian mesh on the 1x mascot canvas for 3D spherical implosion."""
    cx, cy = WIDTH * 0.5, float(PILL_CY)
    ys, xs = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
    dx = xs - cx
    dy = ys - cy
    r = np.hypot(dx, dy)
    theta = np.arctan2(dy, dx)
    r0 = float(MASCOT_SIZE) * 0.53
    return cx, cy, dx, dy, r, theta, r0


@lru_cache(maxsize=16)
def _mascot_implode_src(blink_q: int) -> np.ndarray:
    """Premultiplied 2x float32 (2H, 2W, 4) mascot buffer for ultra-smooth spherical sampling."""
    arr = np.asarray(_mascot_blink_2x_premul(blink_q).convert("RGBA"), dtype=np.float32)
    a = arr[:, :, 3:4] / 255.0
    return np.concatenate([arr[:, :, :3] * a, arr[:, :, 3:4]], axis=2)


def _bilinear_sample(src: np.ndarray, sx: np.ndarray, sy: np.ndarray) -> np.ndarray:
    """Vectorized bilinear interpolation on premultiplied 2x RGBA float32 buffer."""
    h, w, _ = src.shape
    sx_c = np.clip(sx * 2.0, 0.0, w - 1.001)
    sy_c = np.clip(sy * 2.0, 0.0, h - 1.001)
    x0 = np.floor(sx_c).astype(np.int32)
    y0 = np.floor(sy_c).astype(np.int32)
    x1 = np.minimum(w - 1, x0 + 1)
    y1 = np.minimum(h - 1, y0 + 1)
    fx = (sx_c - x0)[:, :, None]
    fy = (sy_c - y0)[:, :, None]
    return (
        src[y0, x0] * (1.0 - fx) * (1.0 - fy)
        + src[y0, x1] * fx * (1.0 - fy)
        + src[y1, x0] * (1.0 - fx) * fy
        + src[y1, x1] * fx * fy
    )


_IMPLODE_STEPS = 45


def _render_implode_1x(blink_q: int, implode_u: float) -> Image.Image:
    """Compute one 3D spherical implosion frame (pure ultramarine, zero white flash)."""
    u = max(0.0, min(1.0, float(implode_u)))
    if u <= 0.0:
        return _mascot_static_1x(blink_q)
    if u >= 1.0:
        return Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))

    cx, cy, dx, dy, r, theta, r0 = _implode_grid()
    src = _mascot_implode_src(blink_q)

    # Single continuous C2-smooth quintic ease-in-out curve + smooth swell (zero kinks)
    ease = u * u * u * (10.0 + u * (-15.0 + 6.0 * u))
    swell = (0.03 * (math.sin(math.pi * (u / 0.30)) ** 2)) if u < 0.30 else 0.0
    r_cur = max(0.5, r0 * ((1.0 - ease) ** 1.12) * (1.0 + swell))

    rn = r / r_cur
    rn_in = np.minimum(1.0, rn)
    z = np.sqrt(np.maximum(0.0, 1.0 - rn_in * rn_in))

    # 3D spherical depth pull + subtle inward ribbon twist
    r_src = r0 * (rn_in ** (1.0 + 0.55 * ease)) * (1.0 - 0.14 * (1.0 - z) * ease)
    twist = -1.10 * (ease ** 1.35) * (1.0 - 0.30 * rn_in)
    ang = theta + twist
    sampled = _bilinear_sample(src, cx + r_src * np.cos(ang), cy + r_src * np.sin(ang))

    edge_t = np.clip((1.03 - rn) / 0.09, 0.0, 1.0)
    edge_aa = (0.5 - 0.5 * np.cos(math.pi * edge_t))[:, :, None]
    # Pure 3D depth shading (no white color added)
    shade = np.clip(0.68 + 0.32 * z - 0.35 * ease * (1.0 - z), 0.25, 1.0)[:, :, None]
    if u <= 0.55:
        fade = 1.0
    else:
        ft = (u - 0.55) / 0.45
        fade = 1.0 - ft * ft * ft * (10.0 + ft * (-15.0 + 6.0 * ft))

    rgb_p = sampled[:, :, :3] * shade * edge_aa * fade
    a_p = sampled[:, :, 3:4] * edge_aa * fade

    a_safe = np.maximum(a_p, 1e-4)
    rgb = np.where(a_p > 0.5, np.clip(rgb_p / (a_safe / 255.0), 0.0, 255.0), 0.0)
    out = np.concatenate([rgb, np.clip(a_p, 0.0, 255.0)], axis=2).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


@lru_cache(maxsize=64)
def _implode_cached_1x(blink_q: int, step_q: int) -> Image.Image:
    """Pre-baked 1x implosion frame for lag-free playback."""
    return _render_implode_1x(blink_q, step_q / float(_IMPLODE_STEPS))


def _implode_mascot_1x(blink_q: int, implode_u: float) -> Image.Image:
    u = max(0.0, min(1.0, float(implode_u)))
    step_q = max(0, min(_IMPLODE_STEPS, round(u * _IMPLODE_STEPS)))
    return _implode_cached_1x(blink_q, step_q)


@lru_cache(maxsize=32)
def _halo_faded_1x(color_hex: str, active: bool, fade_q: int) -> Image.Image:
    base = _skydive_halo_1x(color_hex, active, False)
    if fade_q >= 10:
        return base
    if fade_q <= 0:
        return Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    out = base.copy()
    scale = fade_q / 10.0
    out.putalpha(out.getchannel("A").point(lambda p: round(p * scale)))
    return out


@lru_cache(maxsize=16)
def _font(size, bold=False, scaled=True):
    name = "segoeuib.ttf" if bold else "SegUIVar.ttf"
    path = Path(os.environ["WINDIR"]) / "Fonts" / name
    if not path.is_file():
        path = Path(os.environ["WINDIR"]) / "Fonts" / ("segoeuib.ttf" if bold else "seguisb.ttf")
    px = round(size * (SCALE if scaled else 1))
    return ImageFont.truetype(str(path), px)


def _vgrad(width: int, height: int, stops: list[tuple[float, tuple[int, int, int, int]]]) -> Image.Image:
    """Build a smooth vertical gradient RGBA image of size (width, height)."""
    strip = bytearray(height * 4)
    for y in range(height):
        t = y / max(1, height - 1)
        s0, s1 = stops[0], stops[-1]
        for i in range(len(stops) - 1):
            if stops[i][0] <= t <= stops[i + 1][0]:
                s0, s1 = stops[i], stops[i + 1]
                break
        span = max(1e-6, s1[0] - s0[0])
        u = max(0.0, min(1.0, (t - s0[0]) / span))
        off = y * 4
        for c in range(4):
            strip[off + c] = round(s0[1][c] + (s1[1][c] - s0[1][c]) * u)
    return Image.frombytes("RGBA", (1, height), bytes(strip)).resize((width, height), Image.Resampling.NEAREST)


def _draw_bevel_pill(
    target: Image.Image,
    box,
    radius: int,
    stops,
    top_rim_alpha=125,
    bot_rim_alpha=18,
    rim_rgb=(220, 236, 255),
    scale: int | None = None,
):
    """Composite a solid 3D vertically shaded & rim-lit rounded pill onto target."""
    s = SCALE if scale is None else scale
    x1, y1, x2, y2 = (round(v) for v in box)
    bw, bh = max(1, x2 - x1), max(1, y2 - y1)
    fill_img = _vgrad(bw, bh, stops)
    mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, bw - 1, bh - 1), radius, fill=255)
    body = Image.new("RGBA", (bw, bh))
    body.paste(fill_img, (0, 0), mask)

    # Top-bright -> bottom-subtle 3D specular rim highlight
    rim = Image.new("RGBA", (bw, bh))
    ImageDraw.Draw(rim).rounded_rectangle((0, 0, bw - 1, bh - 1), radius, outline=(*rim_rgb, 255), width=max(1, round(1.25 * s)))
    rim_fade = _vgrad(bw, bh, [(0.0, (0, 0, 0, top_rim_alpha)), (0.45, (0, 0, 0, max(12, top_rim_alpha // 3))), (1.0, (0, 0, 0, bot_rim_alpha))])
    rim.putalpha(ImageChops.multiply(rim.getchannel("A"), rim_fade.getchannel("A")))
    body.alpha_composite(rim)
    target.alpha_composite(body, (x1, y1))


def _draw_bevel_disk(target: Image.Image, cx: float, cy: float, r: float, stops, top_rim_alpha=110, rim_rgb=(230, 240, 255)):
    """Composite a recessed dark socket + raised 3D metallic dome button onto target."""
    s = SCALE
    d = ImageDraw.Draw(target)
    # Recessed dark bezel groove + subtle underside drop shadow
    sr = (r + 1.6) * s
    d.ellipse((cx*s - sr, cy*s - sr, cx*s + sr, cy*s + sr + 1.2*s), fill=(16, 16, 18, 225))
    rr = round(r * s)
    bw = bh = rr * 2 + 1
    fill_img = _vgrad(bw, bh, stops)
    mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, bw - 1, bh - 1), fill=255)
    dome = Image.new("RGBA", (bw, bh))
    dome.paste(fill_img, (0, 0), mask)
    rim = Image.new("RGBA", (bw, bh))
    ImageDraw.Draw(rim).ellipse((0, 0, bw - 1, bh - 1), outline=(*rim_rgb, 255), width=round(1.15 * s))
    rim_fade = _vgrad(bw, bh, [(0.0, (0, 0, 0, top_rim_alpha)), (0.5, (0, 0, 0, max(10, top_rim_alpha // 4))), (1.0, (0, 0, 0, 12))])
    rim.putalpha(ImageChops.multiply(rim.getchannel("A"), rim_fade.getchannel("A")))
    dome.alpha_composite(rim)
    target.alpha_composite(dome, (round(cx*s) - rr, round(cy*s) - rr))


def _draw_hd_text(target: Image.Image, xy, text: str, font_spec, fill_rgb: tuple[int, int, int], anchor="lm", shadow=False):
    """Draw crisp 1x native-hinted L-mask text using Segoe UI Variable / Bold (no 4x blur or dark-fringe)."""
    x, y = xy
    size, bold = font_spec if isinstance(font_spec, tuple) else (15.0, False)
    font_1x = _font(round(size), bold=bold, scaled=False)
    tmask = Image.new("L", target.size, 0)
    ImageDraw.Draw(tmask).text((round(x), round(y)), text, font=font_1x, anchor=anchor, fill=255)
    fg = Image.new("RGBA", target.size, (*fill_rgb, 0))
    fg.putalpha(tmask)
    target.alpha_composite(fg)


def _sdf_pill_pixel(
    x: int,
    y: int,
    cx: float,
    cy: float,
    ix: float,
    iy: float,
    r: float,
    y0: float,
    h_box: float,
    stops,
    rim_rgb: tuple[int, int, int],
    top_rim_a: float,
    mid_rim_a: float,
    bot_rim_a: float,
    rim_w: float,
    sub: int,
) -> tuple[tuple[int, int, int, int], int]:
    """Evaluate 8x8 subpixel-integrated RGBA color and exterior alpha mask for a rounded pill pixel."""
    py_c = y + 0.5
    t_y = max(0.0, min(1.0, (py_c - y0) / h_box))

    # Interpolate body gradient at pixel row
    fr, fg, fb, fa = (float(v) for v in stops[-1][1])
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t_y <= t1:
            u = 0.0 if t1 == t0 else (t_y - t0) / (t1 - t0)
            fr = c0[0] + (c1[0] - c0[0]) * u
            fg = c0[1] + (c1[1] - c0[1]) * u
            fb = c0[2] + (c1[2] - c0[2]) * u
            fa = c0[3] + (c1[3] - c0[3]) * u
            break

    if t_y <= 0.45:
        ra_u = t_y / 0.45
        ra = (top_rim_a + (mid_rim_a - top_rim_a) * ra_u) / 255.0
    else:
        ra_u = (t_y - 0.45) / 0.55
        ra = (mid_rim_a + (bot_rim_a - mid_rim_a) * ra_u) / 255.0

    # Quick center SDF accept/reject before subpixel integration
    qx0 = abs((x + 0.5) - cx) - ix
    qy0 = abs(py_c - cy) - iy
    sd0 = math.hypot(max(qx0, 0.0), max(qy0, 0.0)) + min(max(qx0, qy0), 0.0) - r
    if sd0 > 1.5:
        return (0, 0, 0, 0), 0
    if sd0 < -(rim_w + 1.5):
        return (round(fr), round(fg), round(fb), round(fa)), 255

    inv_sub = 1.0 / sub
    inv_samples = 1.0 / (sub * sub)
    fill_acc = 0.0
    rim_acc = 0.0
    for sy in range(sub):
        sy_pos = y + (sy + 0.5) * inv_sub
        qy = abs(sy_pos - cy) - iy
        my = qy if qy > 0.0 else 0.0
        for sx in range(sub):
            sx_pos = x + (sx + 0.5) * inv_sub
            qx = abs(sx_pos - cx) - ix
            mx = qx if qx > 0.0 else 0.0
            inside = qx if qx > qy else qy
            if inside > 0.0:
                inside = 0.0
            sd = math.hypot(mx, my) + inside - r
            if sd <= 0.0:
                fill_acc += 1.0
                if sd >= -rim_w:
                    rim_acc += 1.0

    f_cov = fill_acc * inv_samples
    mask_byte = min(255, round(f_cov * 255.0))
    if f_cov <= 0.0:
        return (0, 0, 0, 0), 0

    r_cov = rim_acc * inv_samples
    a_base = fa / 255.0
    r_eff = ra * (r_cov / f_cov)
    out_a_norm = r_eff + a_base * (1.0 - r_eff)
    if out_a_norm <= 1e-6:
        return (0, 0, 0, 0), mask_byte
    rr = (rim_rgb[0] * r_eff + fr * a_base * (1.0 - r_eff)) / out_a_norm
    rg = (rim_rgb[1] * r_eff + fg * a_base * (1.0 - r_eff)) / out_a_norm
    rb = (rim_rgb[2] * r_eff + fb * a_base * (1.0 - r_eff)) / out_a_norm
    out_a = min(255, round(out_a_norm * f_cov * 255.0))
    return (min(255, round(rr)), min(255, round(rg)), min(255, round(rb)), out_a), mask_byte


_PILL_GLASS_STOPS = (
    (0.0, (22, 34, 58, 192)),
    (0.55, (16, 26, 46, 190)),
    (1.0, (12, 20, 38, 194)),
)
_PILL_RIM_RGB = (190, 218, 255)


@lru_cache(maxsize=4)
def _pill_sdf_slices(
    height: int,
    x_inset: float,
    y0: float,
    y1: float,
    radius: float,
    rim_w: float = 1.05,
    sub: int = 8,
):
    """Cached exact 8x8 SDF left-cap and 1px center column for any full-height capsule bar."""
    stops = _PILL_GLASS_STOPS
    rim_rgb = _PILL_RIM_RGB
    h_box = y1 - y0
    cy = (y0 + y1) * 0.5
    hy = h_box * 0.5
    r = min(radius, hy)
    cap_w = int(math.ceil(x_inset + r)) + 2
    # Evaluate against a wide reference pill so left cap and middle column are exact for any width >= 2*cap_w
    ref_cx = x_inset + r + 100.0
    ix = 100.0
    iy = hy - r

    cap_rgba_buf = bytearray(cap_w * height * 4)
    cap_mask_buf = bytearray(cap_w * height)
    mid_rgba_buf = bytearray(height * 4)
    mid_mask_buf = bytearray(height)

    y_start = max(0, int(math.floor(y0 - 2)))
    y_end = min(height, int(math.ceil(y1 + 2)))
    mid_x = int(ref_cx)

    for y in range(y_start, y_end):
        row_px = y * cap_w
        for x in range(cap_w):
            c, m = _sdf_pill_pixel(
                x, y, ref_cx, cy, ix, iy, r, y0, h_box,
                stops, rim_rgb, 84.0, 40.0, 34.0, rim_w, sub,
            )
            off = (row_px + x) * 4
            cap_rgba_buf[off:off + 4] = bytes(c)
            cap_mask_buf[row_px + x] = m
        cm, mm = _sdf_pill_pixel(
            mid_x, y, ref_cx, cy, ix, iy, r, y0, h_box,
            stops, rim_rgb, 84.0, 40.0, 34.0, rim_w, sub,
        )
        moff = y * 4
        mid_rgba_buf[moff:moff + 4] = bytes(cm)
        mid_mask_buf[y] = mm

    cap_rgba = Image.frombytes("RGBA", (cap_w, height), bytes(cap_rgba_buf))
    cap_mask = Image.frombytes("L", (cap_w, height), bytes(cap_mask_buf))
    mid_rgba = Image.frombytes("RGBA", (1, height), bytes(mid_rgba_buf))
    mid_mask = Image.frombytes("L", (1, height), bytes(mid_mask_buf))
    return cap_w, cap_rgba, cap_mask, mid_rgba, mid_mask


def _compose_sdf_pill(width: int):
    """Build exact 1x SDF pill RGBA body and interior alpha mask for any width."""
    x_inset = 6.0
    y0, y1 = float(PILL_CY - 31), float(PILL_CY + 31)
    cap_w, cap_rgba, cap_mask, mid_rgba, mid_mask = _pill_sdf_slices(
        HEIGHT, x_inset, y0, y1, 31.0, 1.05, 8
    )
    if width >= 2 * cap_w:
        body = Image.new("RGBA", (width, HEIGHT), (0, 0, 0, 0))
        mask = Image.new("L", (width, HEIGHT), 0)
        mid_w = width - 2 * cap_w
        body.paste(cap_rgba, (0, 0))
        mask.paste(cap_mask, (0, 0))
        if mid_w > 0:
            body.paste(mid_rgba.resize((mid_w, HEIGHT), Image.Resampling.NEAREST), (cap_w, 0))
            mask.paste(mid_mask.resize((mid_w, HEIGHT), Image.Resampling.NEAREST), (cap_w, 0))
        body.paste(cap_rgba.transpose(Image.Transpose.FLIP_LEFT_RIGHT), (width - cap_w, 0))
        mask.paste(cap_mask.transpose(Image.Transpose.FLIP_LEFT_RIGHT), (width - cap_w, 0))
        return body, mask

    # Narrow fallback (collapsed transitions < 2*cap_w)
    stops = _PILL_GLASS_STOPS
    x0 = min(x_inset, max(0.0, (width - 2.0) * 0.5))
    x1 = width - x0
    hx = max(1.0, (x1 - x0) * 0.5)
    hy = (y1 - y0) * 0.5
    r = min(31.0, hx, hy)
    cx = width * 0.5
    cy = (y0 + y1) * 0.5
    ix = hx - r
    iy = hy - r
    rgba_buf = bytearray(width * HEIGHT * 4)
    mask_buf = bytearray(width * HEIGHT)
    for y in range(max(0, int(math.floor(y0 - 2))), min(HEIGHT, int(math.ceil(y1 + 2)))):
        row_off = y * width
        for x in range(width):
            c, m = _sdf_pill_pixel(
                x, y, cx, cy, ix, iy, r, y0, y1 - y0,
                stops, _PILL_RIM_RGB, 84.0, 40.0, 34.0, 1.05, 8,
            )
            off = (row_off + x) * 4
            rgba_buf[off:off + 4] = bytes(c)
            mask_buf[row_off + x] = m
    return Image.frombytes("RGBA", (width, HEIGHT), bytes(rgba_buf)), Image.frombytes("L", (width, HEIGHT), bytes(mask_buf))


@lru_cache(maxsize=128)
def _pill_backdrop_1x(width: int, alpha_scale: float = 1.0):
    """Frosted dark-slate glass bar with 8x8 analytical SDF border/rim and soft drop shadow."""
    body, mask = _compose_sdf_pill(width)

    # Soft blurred drop shadow derived from the exact SDF mask, safely inside left/right bounds
    shadow_a = Image.new("L", (width, HEIGHT), 0)
    sa_scaled = mask.point(lambda p: round(p * (128.0 / 255.0) * alpha_scale))
    shadow_a.paste(sa_scaled.crop((0, 0, width, HEIGHT - 2)), (0, 2))
    shadow_a = shadow_a.filter(ImageFilter.GaussianBlur(radius=2.0))
    layer = Image.new("RGBA", (width, HEIGHT), (0, 0, 0, 0))
    layer.putalpha(shadow_a)

    if alpha_scale < 0.99:
        body = body.copy()
        body.putalpha(body.getchannel("A").point(lambda p: round(p * alpha_scale)))
    layer.alpha_composite(body)
    return layer


@lru_cache(maxsize=128)
def _pill_clip_mask_1x(width: int):
    """Exact 8x8 analytical SDF interior alpha mask matching the frosted glass pill body."""
    _, mask = _compose_sdf_pill(width)
    return mask


@lru_cache(maxsize=64)
def _glass_circle_tile(
    rr: int,
    fill_rgba: tuple[int, int, int, int],
    rim_col: tuple[int, int, int, int],
    rim_w: float,
) -> Image.Image:
    """Cached 4x-supersampled circle tile using exact radial SDF for uniform 360-degree rim smoothness."""
    bw = rr * 2 + 1
    buf = bytearray(bw * bw * 4)
    r_in = rr - rim_w
    fr, fg, fb, fa = fill_rgba
    cr, cg, cb, ca = rim_col
    fa_n = fa / 255.0
    ca_n = ca / 255.0

    for y in range(bw):
        dy = y - rr
        row_off = y * bw * 4
        for x in range(bw):
            dx = x - rr
            d = math.hypot(dx, dy)
            if d >= rr + 0.75:
                continue
            outer_cov = min(1.0, max(0.0, (rr + 0.75 - d) / 1.5))
            rim_cov = min(1.0, max(0.0, (d - (r_in - 0.75)) / 1.5))
            r_eff = ca_n * rim_cov
            out_a_norm = r_eff + fa_n * (1.0 - r_eff)
            if out_a_norm <= 1e-6:
                continue
            or_ = (cr * r_eff + fr * fa_n * (1.0 - r_eff)) / out_a_norm
            og_ = (cg * r_eff + fg * fa_n * (1.0 - r_eff)) / out_a_norm
            ob_ = (cb * r_eff + fb * fa_n * (1.0 - r_eff)) / out_a_norm
            oa_ = min(255, round(out_a_norm * outer_cov * 255.0))
            off = row_off + x * 4
            buf[off:off + 4] = bytes((min(255, round(or_)), min(255, round(og_)), min(255, round(ob_)), oa_))
    return Image.frombytes("RGBA", (bw, bw), bytes(buf))


def _draw_glass_circle_btn(
    canvas,
    cx: float,
    cy: float,
    radius: float,
    *,
    fill_rgba: tuple[int, int, int, int],
    rim_rgba: tuple[int, int, int, int],
    active_ring: tuple[int, int, int, int] | None = None,
) -> None:
    """Draw a 4x-supersampled translucent circular button with exact radial SDF rim."""
    s = SCALE
    rr = round(radius * s)
    bx, by = round(cx * s) - rr, round(cy * s) - rr
    rim_col = active_ring if active_ring is not None else rim_rgba
    rim_w = (1.45 if active_ring is not None else 1.1) * s
    tile = _glass_circle_tile(rr, tuple(fill_rgba), tuple(rim_col), rim_w)
    canvas.alpha_composite(tile, (bx, by))


def _glass_btn_palette(hovered: bool, *, muted: bool = False, accent_open: bool = False, accent: str = "ultramarine", live_active: bool = False):
    """Resolve uniform Sample-1 subtle blue frosted circle fill, rim, ring, and outline stroke."""
    if accent_open:
        ap = _get_accent_preset(accent)
        rgb = ap["wing_top"] if hovered else ap["wing_top_idle"]
        return (rgb[0], rgb[1], rgb[2], 228), (*ap["wing_rim"], 195 if hovered else 150), None, (255, 255, 255, 255)
    if muted:
        return (
            (34, 48, 76, 138) if hovered else (24, 36, 60, 118),
            (196, 222, 255, 86 if hovered else 42),
            None,
            (176, 192, 220, 255) if hovered else (150, 168, 198, 255),
        )
    if hovered:
        return (56, 82, 128, 178), (205, 228, 255, 118), ((120, 175, 255, 175) if live_active else None), (255, 255, 255, 255)
    if live_active:
        return (42, 62, 102, 156), (132, 184, 255, 128), None, (242, 247, 255, 255)
    return (38, 56, 92, 142), (196, 222, 255, 58), None, (236, 243, 255, 255)


def _draw_mic_vector(canvas, draw, x, y, muted, hovered):
    s = SCALE
    fill_c, rim_c, ring_c, fg = _glass_btn_palette(hovered, muted=muted)
    _draw_glass_circle_btn(canvas, x, y, 21.0, fill_rgba=fill_c, rim_rgba=rim_c, active_ring=ring_c)
    w = round(1.8 * s)
    draw.rounded_rectangle(((x - 3.6) * s, (y - 10.0) * s, (x + 3.6) * s, (y + 1.5) * s), round(3.6 * s), outline=fg, width=w)
    draw.arc(((x - 7.0) * s, (y - 4.0) * s, (x + 7.0) * s, (y + 5.8) * s), 0, 180, fill=fg, width=w)
    draw.line((x * s, (y + 5.8) * s, x * s, (y + 10.0) * s), fill=fg, width=w)
    draw.line(((x - 4.0) * s, (y + 10.0) * s, (x + 4.0) * s, (y + 10.0) * s), fill=fg, width=w)
    if muted:
        draw.line(((x - 8.8) * s, (y + 8.8) * s, (x + 8.8) * s, (y - 8.8) * s), fill=(255, 255, 255, 240), width=round(2.1 * s))


def _draw_speaker_vector(canvas, draw, x, y, muted, hovered):
    s = SCALE
    fill_c, rim_c, ring_c, fg = _glass_btn_palette(hovered, muted=muted)
    _draw_glass_circle_btn(canvas, x, y, 21.0, fill_rgba=fill_c, rim_rgba=rim_c, active_ring=ring_c)
    w = round(1.8 * s)
    pts = [
        (x - 8.5, y - 3.5), (x - 4.8, y - 3.5), (x - 0.5, y - 7.5),
        (x - 0.5, y + 7.5), (x - 4.8, y + 3.5), (x - 8.5, y + 3.5),
    ]
    draw.polygon([(px * s, py * s) for px, py in pts], outline=fg, width=w)
    if not muted:
        draw.arc(((x - 3.5) * s, (y - 5.2) * s, (x + 5.2) * s, (y + 5.2) * s), -48, 48, fill=fg, width=w)
        draw.arc(((x - 6.0) * s, (y - 8.8) * s, (x + 8.8) * s, (y + 8.8) * s), -48, 48, fill=fg, width=w)
    else:
        draw.line(((x + 3.0) * s, (y - 3.4) * s, (x + 9.4) * s, (y + 3.4) * s), fill=(245, 248, 255, 255), width=w)
        draw.line(((x + 3.0) * s, (y + 3.4) * s, (x + 9.4) * s, (y - 3.4) * s), fill=(245, 248, 255, 255), width=w)


def _draw_live_vector(canvas, draw, x, y, live, hovered):
    s = SCALE
    fill_c, rim_c, ring_c, fg = _glass_btn_palette(hovered, muted=not live, live_active=live)
    _draw_glass_circle_btn(canvas, x, y, 21.0, fill_rgba=fill_c, rim_rgba=rim_c, active_ring=ring_c)
    w = round(1.8 * s)
    draw.rounded_rectangle(((x - 9.0) * s, (y - 7.0) * s, (x + 9.0) * s, (y + 4.5) * s), round(2.2 * s), outline=fg, width=w)
    draw.line(((x - 4.5) * s, (y + 8.5) * s, (x + 4.5) * s, (y + 8.5) * s), fill=fg, width=w)
    draw.line((x * s, (y + 4.5) * s, x * s, (y + 8.5) * s), fill=fg, width=w)


def _get_accent_preset(accent: str | None = None) -> dict:
    key = (accent or _ACTIVE_ACCENT or "ultramarine").strip().lower()
    return jarvis_config.ACCENT_PRESETS.get(key, jarvis_config.ACCENT_PRESETS["ultramarine"])


def _draw_chat_vector(canvas, draw, x, y, chat_open, hovered, accent: str = "ultramarine"):
    s = SCALE
    fill_c, rim_c, ring_c, fg = _glass_btn_palette(hovered, accent_open=chat_open, accent=accent)
    _draw_glass_circle_btn(canvas, x, y, 21.0, fill_rgba=fill_c, rim_rgba=rim_c, active_ring=ring_c)
    w = round(1.8 * s)
    draw.rounded_rectangle(((x - 8.5) * s, (y - 6.8) * s, (x + 8.5) * s, (y + 4.6) * s), round(4.0 * s), outline=fg, width=w)
    draw.line(((x - 4.2) * s, (y - 2.2) * s, (x + 4.2) * s, (y - 2.2) * s), fill=fg, width=w)
    draw.line(((x - 4.2) * s, (y + 1.0) * s, (x + 1.6) * s, (y + 1.0) * s), fill=fg, width=w)
    draw.line(((x - 4.8) * s, (y + 4.6) * s, (x - 7.0) * s, (y + 8.4) * s), fill=fg, width=w)
    draw.line(((x - 7.0) * s, (y + 8.4) * s, (x - 1.2) * s, (y + 4.6) * s), fill=fg, width=w)


def _get_desktop_jarvis():
    """Return the active desktop_jarvis module (imported or __main__) without triggering heavy imports."""
    dj = sys.modules.get("desktop_jarvis")
    if dj is not None:
        return dj
    main_mod = sys.modules.get("__main__")
    if main_mod is not None and (hasattr(main_mod, "_MONITOR_MANAGER") or hasattr(main_mod, "__DJ_NS__")):
        return main_mod
    return None


def _get_monitor_manager():
    """Return desktop_jarvis._MONITOR_MANAGER without forcing heavy module imports if unloaded."""
    dj = _get_desktop_jarvis()
    return getattr(dj, "_MONITOR_MANAGER", None) if dj is not None else None


def _read_active_monitors() -> list[dict]:
    """Read-only snapshot of active _MONITOR_MANAGER rules via list_rules()."""
    mm = _get_monitor_manager()
    if mm is None or not hasattr(mm, "list_rules"):
        return []
    try:
        res = mm.list_rules()
        if isinstance(res, dict):
            return list(res.get("monitors") or [])
    except Exception:
        pass
    return []


def _active_monitor_count() -> int:
    """Return current active monitor rule count cleanly."""
    return len(_read_active_monitors())


def _get_hand_gestures():
    """Return hand_gestures module if loaded without forcing eager imports on startup."""
    return sys.modules.get("hand_gestures")


def _gestures_active() -> bool:
    """Return True when the webcam hand-gesture watcher is currently running."""
    hg = _get_hand_gestures()
    if hg is None or not hasattr(hg, "get_status"):
        return False
    try:
        return bool(hg.get_status().get("active"))
    except Exception:
        return False


def _draw_menu_vector(canvas, draw, x, y, menu_open, hovered, accent: str = "ultramarine", monitor_count: int = 0):
    s = SCALE
    fill_c, rim_c, ring_c, fg = _glass_btn_palette(hovered, accent_open=menu_open, accent=accent)
    _draw_glass_circle_btn(canvas, x, y, 21.0, fill_rgba=fill_c, rim_rgba=rim_c, active_ring=ring_c)

    # Crisp 3-line menu icon
    w = round(1.9 * s)
    for bar_y in (-4.8, 0.0, 4.8):
        draw.line(((x - 7.0) * s, (y + bar_y) * s, (x + 7.0) * s, (y + bar_y) * s), fill=fg, width=w)

    mon_cap = min(10, max(0, int(monitor_count or 0)))
    if mon_cap > 0:
        badge_stops = [(0.0, (52, 211, 153, 255)), (1.0, (5, 150, 105, 255))]
        by_b = y - 13.5
        if mon_cap <= 9:
            _draw_bevel_disk(
                canvas, x + 13.0, by_b, 6.6, badge_stops, top_rim_alpha=180, rim_rgb=(209, 250, 229)
            )
        else:
            bx_b = x + 12.0
            bh_w, bh_h = 8.8, 6.5
            draw.rounded_rectangle(
                ((bx_b - bh_w - 1.5) * s, (by_b - bh_h - 1.5) * s, (bx_b + bh_w + 1.5) * s, (by_b + bh_h + 2.2) * s),
                round((bh_h + 1.6) * s),
                fill=(16, 16, 18, 225),
            )
            _draw_bevel_pill(
                canvas,
                ((bx_b - bh_w) * s, (by_b - bh_h) * s, (bx_b + bh_w) * s, (by_b + bh_h) * s),
                round(bh_h * s),
                badge_stops,
                top_rim_alpha=180,
                bot_rim_alpha=24,
                rim_rgb=(209, 250, 229),
            )


def _draw_close_vector(canvas, draw, x, y, hovered):
    s = SCALE
    fill_c, rim_c, ring_c, fg = _glass_btn_palette(hovered)
    _draw_glass_circle_btn(canvas, x, y, 21.0, fill_rgba=fill_c, rim_rgba=rim_c, active_ring=ring_c)
    r = 6.5
    w = round(1.9 * s)
    draw.line(((x - r) * s, (y - r) * s, (x + r) * s, (y + r) * s), fill=fg, width=w)
    draw.line(((x - r) * s, (y + r) * s, (x + r) * s, (y - r) * s), fill=fg, width=w)


def _layout_coords(layout: str = "center") -> dict:
    """Single source of truth for control positions across centered, right-expanding, and left-expanding layouts."""
    if layout == "right":
        lw_shift, rw_shift, icon_x = WIDTH, 0, PAD_X
    elif layout == "left":
        lw_shift, rw_shift, icon_x = 0, -WIDTH, PAD_X + PILL_WIDTH - WIDTH
    else:
        lw_shift, rw_shift, icon_x = 0, 0, (EXPANDED_WIDTH - WIDTH) // 2
    return {
        "layout": layout,
        "lw_shift": lw_shift,
        "rw_shift": rw_shift,
        "icon_x": icon_x,
        "icon_cx": icon_x + WIDTH // 2,
        "mic_x": MIC_X + lw_shift,
        "speaker_x": SPEAKER_X + lw_shift,
        "live_x": LIVE_X + lw_shift,
        "live_rect": (LIVE_RECT[0] + lw_shift, LIVE_RECT[1], LIVE_RECT[2] + lw_shift, LIVE_RECT[3]),
        "chat_x": CHAT_X + rw_shift,
        "menu_x": MENU_X + rw_shift,
        "close_x": CLOSE_X + rw_shift,
    }


@lru_cache(maxsize=96)
def _wings_1x(
    state: str,
    live: bool,
    muted: bool,
    mic_muted: bool,
    hover_btn,
    layout: str = "center",
    menu_open: bool = False,
    accent: str = "ultramarine",
    chat_open: bool = False,
    monitor_count: int = 0,
):
    """Render sleek frosted-slate circular outline controls symmetrically on both mascot wings."""
    mon_cap = min(10, max(0, int(monitor_count or 0)))
    cfg = _layout_coords(layout)
    hi = (PILL_WIDTH * SCALE, HEIGHT * SCALE)
    canvas = Image.new("RGBA", hi)
    draw = ImageDraw.Draw(canvas)

    _draw_mic_vector(canvas, draw, cfg["mic_x"], MIC_Y, mic_muted, hover_btn == "mic")
    _draw_speaker_vector(canvas, draw, cfg["speaker_x"], SPEAKER_Y, muted, hover_btn == "speaker")
    _draw_live_vector(canvas, draw, cfg["live_x"], LIVE_Y, live, hover_btn == "live")
    _draw_chat_vector(canvas, draw, cfg["chat_x"], CHAT_Y, chat_open, hover_btn == "chat", accent=accent)
    _draw_menu_vector(canvas, draw, cfg["menu_x"], MENU_Y, menu_open, hover_btn == "menu", accent=accent, monitor_count=mon_cap)
    _draw_close_vector(canvas, draw, cfg["close_x"], CLOSE_Y, hover_btn == "close")

    full = canvas.convert("RGBa").resize((PILL_WIDTH, HEIGHT), Image.Resampling.LANCZOS).convert("RGBA")
    if mon_cap > 0:
        b_lbl = "9+" if mon_cap > 9 else str(mon_cap)
        b_cx = cfg["menu_x"] + (12.0 if mon_cap > 9 else 13.0)
        b_cy = MENU_Y - 13.5
        _draw_hd_text(full, (b_cx, b_cy - 0.5), b_lbl, (9.0 if mon_cap > 9 else 10.0, True), (255, 255, 255), anchor="mm")

    if layout == "right":
        return full.crop((WIDTH, 0, PILL_WIDTH, HEIGHT)), None
    if layout == "left":
        return full.crop((0, 0, PILL_WIDTH - WIDTH, HEIGHT)), None
    left_wing = full.crop((0, 0, (PILL_WIDTH - WIDTH) // 2, HEIGHT))
    right_wing = full.crop(((PILL_WIDTH + WIDTH) // 2, 0, PILL_WIDTH, HEIGHT))
    return left_wing, right_wing


def _slice_pill_image(full: Image.Image, cur_w: int, alpha_scale: float = 1.0):
    """Slice (or cleanly overshoot-stretch) an intermediate pill image from the cached resting asset (~0.05ms)."""
    if cur_w == PILL_WIDTH:
        out = full
    elif cur_w < PILL_WIDTH:
        left_w = cur_w // 2
        right_w = cur_w - left_w
        out = Image.new(full.mode, (cur_w, HEIGHT))
        out.paste(full.crop((0, 0, left_w, HEIGHT)), (0, 0))
        out.paste(full.crop((PILL_WIDTH - right_w, 0, PILL_WIDTH, HEIGHT)), (left_w, 0))
    else:
        half = PILL_WIDTH // 2
        extra = cur_w - PILL_WIDTH
        out = Image.new(full.mode, (cur_w, HEIGHT))
        out.paste(full.crop((0, 0, half, HEIGHT)), (0, 0))
        strip = full.crop((half, 0, half + 1, HEIGHT)).resize((extra, HEIGHT), Image.Resampling.NEAREST)
        out.paste(strip, (half, 0))
        out.paste(full.crop((half, 0, PILL_WIDTH, HEIGHT)), (half + extra, 0))
    if alpha_scale < 0.99:
        out = out.copy()
        if full.mode == "L":
            out = out.point(lambda p: round(p * alpha_scale))
        else:
            out.putalpha(out.getchannel("A").point(lambda p: round(p * alpha_scale)))
    return out


def _sliced_backdrop(cur_w: int, alpha_scale: float):
    return _slice_pill_image(_pill_backdrop_1x(PILL_WIDTH, 1.0), cur_w, alpha_scale)


def render_frame(
    width,
    state,
    live,
    muted=True,
    mic_muted=False,
    hover_btn=None,
    progress=None,
    bounce_y=0.0,
    blink=0.0,
    implode=0.0,
    layout: str = "center",
    menu_open: bool = False,
    accent: str = "ultramarine",
    chat_open: bool = False,
    monitor_count: int = 0,
):
    if progress is None:
        progress = 1.0 if width > WIDTH else 0.0
    progress = max(0.0, min(1.08, float(progress)))

    frame = Image.new("RGBA", (width, HEIGHT))
    mid = width // 2
    cfg = _layout_coords(layout)
    active = bool(state)
    color = "#ffffff" if active else "#c8ccd4"
    shade_color = color if active else ("#d0d4dc" if progress > 0.1 else "#040406")

    vis_w = round(WIDTH + (PILL_WIDTH - WIDTH) * progress)
    if vis_w % 2:
        vis_w += 1
    vis_w = min(width, max(WIDTH, vis_w))

    icon_x = cfg["icon_x"] if width == EXPANDED_WIDTH else (mid - WIDTH // 2)
    if vis_w > WIDTH + 4 and progress > 0.02:
        if layout == "right" and width == EXPANDED_WIDTH:
            pill_left = PAD_X
        elif layout == "left" and width == EXPANDED_WIDTH:
            pill_left = PAD_X + PILL_WIDTH - vis_w
        else:
            pill_left = mid - vis_w // 2
        backdrop_alpha = min(1.0, progress / 0.35)
        backdrop = _sliced_backdrop(vis_w, backdrop_alpha)
        frame.alpha_composite(backdrop, (pill_left, 0))

        if progress > 0.14:
            wing_alpha = min(1.0, (progress - 0.14) / 0.55)
            wing_hover = hover_btn if hover_btn in ("mic", "speaker", "live", "chat", "menu", "close") else None
            part_a, part_b = _wings_1x(
                state, live, muted, mic_muted, wing_hover, layout, menu_open, accent,
                chat_open=chat_open, monitor_count=monitor_count,
            )
            ctrl_w = vis_w - WIDTH
            wings = Image.new("RGBA", (vis_w, HEIGHT))
            if layout == "right":
                take = min(part_a.width, ctrl_w)
                if take > 4:
                    seg = part_a.crop((part_a.width - take, 0, part_a.width, HEIGHT))
                    wings.paste(seg, (WIDTH, 0))
            elif layout == "left":
                take = min(part_a.width, ctrl_w)
                if take > 4:
                    seg = part_a.crop((0, 0, take, HEIGHT))
                    wings.paste(seg, (0, 0))
            else:
                wing_len = part_a.width
                half_wing = min(wing_len, ctrl_w // 2)
                if half_wing > 4:
                    shift = max(0, wing_len - half_wing)
                    lw_part = part_a.crop((shift, 0, wing_len, HEIGHT))
                    rw_part = part_b.crop((0, 0, wing_len - shift, HEIGHT))
                    wings.paste(lw_part, (0, 0))
                    wings.paste(rw_part, (vis_w - rw_part.width, 0))
            clip = _slice_pill_image(_pill_clip_mask_1x(PILL_WIDTH), vis_w, wing_alpha)
            wings.putalpha(ImageChops.darker(wings.getchannel("A"), clip))
            frame.alpha_composite(wings, (pill_left, 0))

    blink_q = max(0, min(10, round(float(blink) * 10)))
    implode_u = max(0.0, min(1.0, float(implode)))
    if implode_u > 0.0:
        fade_q = max(0, min(10, round((1.0 - implode_u * 2.5) * 10)))
        if fade_q > 0:
            frame.alpha_composite(_halo_faded_1x(shade_color, active, fade_q), (icon_x, 0))
        frame.alpha_composite(_implode_mascot_1x(blink_q, implode_u), (icon_x, 0))
    else:
        halo_img = _halo_transformed_1x(shade_color, active, progress > 0.1, bounce_y)
        frame.alpha_composite(halo_img, (icon_x, 0))
        frame.alpha_composite(_mascot_transformed_1x(blink_q, bounce_y), (icon_x, 0))
    return frame


class _BMIHeader(ct.Structure):
    _fields_ = [
        ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
    ]


@lru_cache(maxsize=1)
def _gdi_text_apis():
    """Return 64-bit-safe typed WinDLL (user32, gdi32) handles for shaped caption rendering."""
    if os.name != "nt":
        return None, None
    user32 = ct.WinDLL("user32", use_last_error=True)
    gdi32 = ct.WinDLL("gdi32", use_last_error=True)
    user32.DrawTextW.argtypes = [wt.HDC, wt.LPCWSTR, ct.c_int, ct.POINTER(wt.RECT), wt.UINT]
    user32.DrawTextW.restype = ct.c_int
    gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
    gdi32.CreateCompatibleDC.restype = wt.HDC
    gdi32.CreateFontW.argtypes = [
        ct.c_int, ct.c_int, ct.c_int, ct.c_int, ct.c_int,
        wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.LPCWSTR,
    ]
    gdi32.CreateFontW.restype = wt.HFONT
    gdi32.SelectObject.argtypes = [wt.HDC, wt.HANDLE]
    gdi32.SelectObject.restype = wt.HANDLE
    gdi32.CreateDIBSection.argtypes = [
        wt.HDC, ct.POINTER(_BMIHeader), wt.UINT, ct.POINTER(ct.c_void_p), wt.HANDLE, wt.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wt.HBITMAP
    gdi32.PatBlt.argtypes = [wt.HDC, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.DWORD]
    gdi32.PatBlt.restype = wt.BOOL
    gdi32.SetBkMode.argtypes = [wt.HDC, ct.c_int]
    gdi32.SetBkMode.restype = ct.c_int
    gdi32.SetTextColor.argtypes = [wt.HDC, wt.DWORD]
    gdi32.SetTextColor.restype = wt.DWORD
    gdi32.DeleteObject.argtypes = [wt.HANDLE]
    gdi32.DeleteObject.restype = wt.BOOL
    gdi32.DeleteDC.argtypes = [wt.HDC]
    gdi32.DeleteDC.restype = wt.BOOL
    return user32, gdi32


def _gdi_caption_mask(text: str, font_name: str = "Nirmala UI", height_px: int = 26, weight: int = 500, max_width: int = 532, ss: int = 3) -> Image.Image:
    """Shape multilingual text (English/Telugu/Hindi) via 4x-supersampled GDI DrawTextW for silky-smooth AA."""
    user32, gdi32 = _gdi_text_apis()
    if not (user32 and gdi32):
        f = _font(height_px * 3, bold=False, scaled=False)
        box = f.getbbox(text) or (0, 0, 60, 60)
        hi_m = Image.new("L", (max(3, box[2] - box[0] + 18), max(3, box[3] - box[1] + 18)), 0)
        ImageDraw.Draw(hi_m).text((9, 9), text, font=f, fill=255)
        return hi_m.resize((max(1, hi_m.width // 3), max(1, hi_m.height // 3)), Image.Resampling.LANCZOS)

    flags = 0x0811  # DT_WORDBREAK | DT_CENTER | DT_NOPREFIX
    hdc = gdi32.CreateCompatibleDC(None)
    if not hdc:
        raise ct.WinError(ct.get_last_error())
    hfont = gdi32.CreateFontW(-(height_px * ss), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 4, 0, font_name)
    if not hfont:
        gdi32.DeleteDC(hdc)
        raise ct.WinError(ct.get_last_error())
    old_font = gdi32.SelectObject(hdc, hfont)
    hbmp = old_bmp = None
    try:
        rc = wt.RECT(0, 0, max_width * ss, 800 * ss)
        user32.DrawTextW(hdc, text, -1, ct.byref(rc), flags | 0x0400)
        tw = max(8, min(max_width, round((rc.right + 4 * ss) / ss)))
        th = max(8, round((rc.bottom + 2 * ss) / ss))
        w, h = tw * ss, th * ss
        rc = wt.RECT(0, 0, w, h)
        bmi = _BMIHeader(ct.sizeof(_BMIHeader), w, -h, 1, 32)
        bits = ct.c_void_p()
        hbmp = gdi32.CreateDIBSection(hdc, ct.byref(bmi), 0, ct.byref(bits), None, 0)
        if not hbmp or not bits.value:
            raise ct.WinError(ct.get_last_error())
        old_bmp = gdi32.SelectObject(hdc, hbmp)
        gdi32.PatBlt(hdc, 0, 0, w, h, 0x00000042)
        gdi32.SetBkMode(hdc, 1)
        gdi32.SetTextColor(hdc, 0x00FFFFFF)
        user32.DrawTextW(hdc, text, -1, ct.byref(rc), flags)
        buf = (ct.c_ubyte * (w * h * 4)).from_address(bits.value)
        arr = np.frombuffer(buf, dtype=np.uint8).reshape((h, w, 4))
        m_hi = Image.fromarray(arr[:, :, 1].copy(), mode="L")
        return m_hi.resize((tw, th), Image.Resampling.LANCZOS)
    finally:
        if old_bmp:
            gdi32.SelectObject(hdc, old_bmp)
        if hbmp:
            gdi32.DeleteObject(hbmp)
        if old_font:
            gdi32.SelectObject(hdc, old_font)
        gdi32.DeleteObject(hfont)
        gdi32.DeleteDC(hdc)


_CAPTION_FEATHER = 26.0
_CAPTION_SHADOW_LUT = [round(p * 0.85) for p in range(256)]


@lru_cache(maxsize=104)
def _caption_alpha_lut(pct: int) -> list[int]:
    """Return cached 256-entry opacity scale LUT for smooth fade without per-pixel Python lambdas."""
    a = max(0.0, min(1.0, pct / 100.0))
    return [round(p * a) for p in range(256)]


@lru_cache(maxsize=64)
def _caption_card_bg(card_w: int, card_h: int) -> Image.Image:
    """Build and cache 1x antialiased 3D black caption pill backdrop keyed strictly by (card_w, card_h)."""
    margin_x, margin_top, margin_bot = 6, 4, 8
    w, h = card_w + margin_x * 2, card_h + margin_top + margin_bot
    bg_s = 2
    hi_w, hi_h = w * bg_s, h * bg_s
    layer = Image.new("RGBA", (hi_w, hi_h))
    shadow = Image.new("RGBA", (hi_w, hi_h))
    radius = min(24, card_h // 2) * bg_s
    ImageDraw.Draw(shadow).rounded_rectangle(
        (margin_x * bg_s, (margin_top + 2) * bg_s, (w - margin_x) * bg_s, (h - margin_bot + 2) * bg_s),
        radius, fill=(0, 0, 0, 200),
    )
    layer.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(radius=2.5 * bg_s)))
    ImageDraw.Draw(layer).rounded_rectangle(
        (margin_x * bg_s, margin_top * bg_s, (w - margin_x) * bg_s, (h - margin_bot) * bg_s),
        radius, fill=(0, 0, 0, 255),
    )
    _draw_bevel_pill(
        layer,
        ((margin_x + 1) * bg_s, (margin_top + 1) * bg_s, (w - margin_x - 1) * bg_s, (h - margin_bot - 1) * bg_s),
        max(4, radius - bg_s),
        stops=[(0.0, (5, 5, 6, 255)), (0.4, (1, 1, 2, 255)), (1.0, (0, 0, 0, 255))],
        top_rim_alpha=38, bot_rim_alpha=10, rim_rgb=(96, 104, 120),
        scale=bg_s,
    )
    return layer.convert("RGBa").resize((w, h), Image.Resampling.LANCZOS).convert("RGBA")


def _is_continuing_caption(prev_txt: str, curr_txt: str) -> bool:
    """Return True when curr_txt continues an ongoing caption stream (or rolls forward after trimming)."""
    p_low = " ".join(str(prev_txt or "").split()).lower()
    c_low = " ".join(str(curr_txt or "").split()).lower()
    if not p_low or not c_low:
        return False
    if c_low.startswith(p_low[:min(len(p_low), 12)]):
        return True
    p_words = p_low.split()
    if len(p_words) >= 2:
        tail_phrase = " ".join(p_words[-min(len(p_words), 4):])
        if len(tail_phrase) >= 8 and tail_phrase in c_low:
            return True
    return False


def _extract_line_spans(m_arr: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Find (y0, y1, x0, x1) ink bands per wrapped line while keeping Indic diacritics unified."""
    if m_arr.size == 0:
        return []
    row_ink = m_arr.max(axis=1) > 8
    raw_bands = []
    in_band = False
    start = 0
    for y, has in enumerate(row_ink):
        if has and not in_band:
            start = y
            in_band = True
        elif not has and in_band:
            raw_bands.append([start, y])
            in_band = False
    if in_band:
        raw_bands.append([start, len(row_ink)])

    merged = []
    for y0, y1 in raw_bands:
        if merged and y0 - merged[-1][1] <= 4:
            merged[-1][1] = y1
        else:
            merged.append([y0, y1])

    spans = []
    for y0, y1 in merged:
        cols = np.flatnonzero(m_arr[y0:y1].max(axis=0) > 6)
        if cols.size:
            spans.append((y0, y1, int(cols[0]), int(cols[-1]) + 1))
    return spans


@lru_cache(maxsize=24)
def _caption_parts(text: str):
    """Build and cache (card_bg, m_arr, text_xy, line_spans, reveal_end, full_card) for progressive reveal."""
    clean = " ".join(text.split())
    if not clean:
        blank = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
        return blank, np.zeros((1, 1), dtype=np.uint8), (0, 0), [], 0.0, blank

    # Keep live streaming replies compact (up to ~4 lines by trimming oldest words if needed)
    max_text_w = CAPTION_MAX_W - 44
    words = clean.split(" ")
    mask = _gdi_caption_mask(clean, max_width=max_text_w)
    if mask.height > 152 and len(words) > 10:
        est_keep = max(8, int(len(words) * 136.0 / max(153, mask.height)))
        if est_keep < len(words):
            words = words[-est_keep:]
            mask = _gdi_caption_mask("… " + " ".join(words), max_width=max_text_w)
    while mask.height > 152 and len(words) > 6:
        words = words[max(2, len(words) // 4):]
        mask = _gdi_caption_mask("… " + " ".join(words), max_width=max_text_w)

    pad_x, pad_y = 22, 12
    raw_cw = max(120, mask.width + pad_x * 2)
    card_w = min(CAPTION_MAX_W, ((raw_cw + 31) // 32) * 32)
    card_h = max(48, mask.height + pad_y * 2)
    margin_x, margin_top = 6, 4
    card_bg = _caption_card_bg(card_w, card_h)

    tx = margin_x + (card_w - mask.width) // 2
    ty = margin_top + (card_h - mask.height) // 2
    full_card = card_bg.copy()
    sh_img = Image.new("RGBA", mask.size, (0, 0, 0, 0))
    sh_img.putalpha(mask.point(_CAPTION_SHADOW_LUT))
    full_card.alpha_composite(sh_img, (tx, ty + 1))
    fg_img = Image.new("RGBA", mask.size, (245, 248, 255, 0))
    fg_img.putalpha(mask)
    full_card.alpha_composite(fg_img, (tx, ty))

    m_arr = np.asarray(mask, dtype=np.uint8)
    spans = _extract_line_spans(m_arr)
    reveal_end = float(sum(x1 - x0 for _, _, x0, x1 in spans)) + _CAPTION_FEATHER
    return card_bg, m_arr, (tx, ty), spans, reveal_end, full_card


def render_caption(text: str, reveal_px: float | None = None) -> Image.Image:
    """Render pure-black 3D caption card, optionally at an intermediate letter-by-letter reveal offset."""
    card_bg, m_arr, (tx, ty), spans, reveal_end, full_card = _caption_parts(text)
    if not spans or reveal_px is None or reveal_px >= reveal_end:
        return full_card

    rem = max(0.0, float(reveal_px))
    if rem <= 0.0:
        return card_bg

    vis_arr = np.zeros_like(m_arr)
    for y0, y1, x0, x1 in spans:
        if rem <= 0.0:
            break
        lw = x1 - x0
        if rem >= lw + _CAPTION_FEATHER:
            vis_arr[y0:y1, x0:x1] = m_arr[y0:y1, x0:x1]
        else:
            xs = np.arange(lw, dtype=np.float32)
            u = np.clip((rem - xs) / _CAPTION_FEATHER, 0.0, 1.0)
            ramp = u * u * (3.0 - 2.0 * u)
            vis_arr[y0:y1, x0:x1] = (m_arr[y0:y1, x0:x1].astype(np.float32) * ramp[None, :]).astype(np.uint8)
        rem -= lw

    vis_mask = Image.fromarray(vis_arr, mode="L")
    out = card_bg.copy()
    sh_img = Image.new("RGBA", vis_mask.size, (0, 0, 0, 0))
    sh_img.putalpha(vis_mask.point(_CAPTION_SHADOW_LUT))
    out.alpha_composite(sh_img, (tx, ty + 1))
    fg_img = Image.new("RGBA", vis_mask.size, (245, 248, 255, 0))
    fg_img.putalpha(vis_mask)
    out.alpha_composite(fg_img, (tx, ty))
    return out




_ACTIVE_ACCENT = "ultramarine"

_MENU_RGBA = {
    "bg_outer": (17, 18, 22, 255),
    "bg_header": (21, 23, 28, 255),
    "bg_sidebar": (20, 22, 27, 255),
    "bg_content": (24, 26, 32, 255),
    "bg_card": (29, 32, 39, 255),
    "bg_card_hover": (37, 41, 50, 255),
    "bg_pill": (33, 36, 44, 255),
    "bg_pill_hover": (44, 48, 59, 255),
    "bg_code": (17, 19, 24, 255),
    "border": (46, 50, 61, 255),
    "border_strong": (66, 73, 90, 255),
    "accent": (37, 99, 235, 255),
    "accent_hover": (29, 78, 216, 255),
    "accent_soft": (22, 36, 66, 255),
    "accent_border": (54, 98, 188, 255),
    "danger_bg": (44, 23, 28, 255),
    "danger_border": (118, 46, 56, 255),
}

_MENU_RGB = {
    "accent_bright": (108, 166, 255),
    "fg_main": (245, 248, 255),
    "fg_sec": (190, 200, 218),
    "fg_muted": (134, 143, 162),
    "danger_fg": (252, 165, 165),
}


def _apply_menu_accent(accent_name: str) -> str:
    """Apply an accent preset across Mascot Menu palettes and clear themed sprite caches."""
    global _ACTIVE_ACCENT
    key = (accent_name or "ultramarine").strip().lower()
    if key not in jarvis_config.ACCENT_PRESETS:
        key = "ultramarine"
    _ACTIVE_ACCENT = key
    ap = jarvis_config.ACCENT_PRESETS[key]
    _MENU_RGBA["accent"] = ap["accent"]
    _MENU_RGBA["accent_hover"] = ap["accent_hover"]
    _MENU_RGBA["accent_soft"] = ap["accent_soft"]
    _MENU_RGBA["accent_border"] = ap["accent_border"]
    _MENU_RGB["accent_bright"] = ap["accent_bright"]
    try:
        _menu_switch_img.cache_clear()
        _wings_1x.cache_clear()
    except Exception:
        pass
    return key

_GUIDE_CONTROLS = [
    ("Mic", "Mute or unmute voice"),
    ("Speaker", "Voice replies or captions"),
    ("Live", "Continuous or on-demand view"),
    ("Chat", "Toggle Talk or type bar"),
    ("Menu ≡", "Side Menu & Desktop App"),
    ("Close ✕", "Exit or cursor (0, 0)"),
]

_GUIDE_STEPS = [
    ("1", "Speak or Type Naturally", "Ask in English, Telugu, or Tenglish — Jarvis acts right away.", '"Open YouTube"  •  "What is on my screen?"'),
    ("2", "Combine Multi-Step Requests", "Chain multiple apps or actions cleanly in a single sentence.", '"Open Spotify, play Shape of You, then Notepad"'),
    ("3", "Set Monitors & Stop Anytime", 'Watch chats or Skip Ad buttons automatically, or say "Stop".', '"Reply when a friend texts"  •  "Stop"'),
]

_FEATURES_CATALOG = [
    (
        "VOICE & VISION",
        "Hands-Free Voice & Screen Reading",
        [
            "Real-time Gemini Live voice with captions and live or on-demand screen reading.",
        ],
    ),
    (
        "APPS & TABS",
        "Apps, Websites & Browser Tabs",
        [
            "Opens Windows apps and websites in Chrome, Cốc Cốc, Edge, Brave, or Firefox, and manages tabs.",
        ],
    ),
    (
        "MEDIA",
        "Spotify, YouTube & Streaming Controls",
        [
            "Plays tracks or shows and controls pause, resume, fullscreen, skip, and mute across players.",
        ],
    ),
    (
        "CHATS & FILES",
        "Chats, Disk Files & Reader",
        [
            "Sends files or live screenshots across WhatsApp & apps, reads PDFs without opening, and organizes Downloads.",
        ],
    ),
    (
        "TIME-MACHINE",
        "Visual Screen Recall (60m)",
        [
            "Recalls errors, prices & GitHub repos seen in the last 60 minutes from deduped history and reopens them.",
        ],
    ),
    (
        "FILE STUDIO",
        "Offline Shrink, Convert & Upload",
        [
            "Compresses PDFs/images under target KB, extracts pages, and converts PNG <-> JPG <-> PDF locally.",
        ],
    ),
    (
        "MONITORS",
        "Background Rules (If X -> Do Y)",
        [
            "Auto-replies to incoming messages, clicks Skip Ad, or triggers actions when windows or text appear.",
        ],
    ),
    (
        "SYSTEM",
        "Windows Controls & Quick Screenshots",
        [
            "Controls brightness, Wi-Fi, Bluetooth, Dark Mode, Lock PC, battery/CPU info, and saves screenshots.",
        ],
    ),
    (
        "SCREEN X-RAY",
        "Live Deal & GitHub Repo Lookup",
        [
            "Checks live Flipkart/Amazon prices or finds GitHub tools shown on screen without switching tabs.",
        ],
    ),
    (
        "AI ROUTER",
        "Hybrid Groq & Gemini (.env Toggles)",
        [
            "Switches Screen X-Ray and background helpers live between Groq and Gemini with automatic failover.",
        ],
    ),
    (
        "SMART SNIP",
        "Thumbnail, QR & Modal Auto-Cropper",
        [
            "Crops named thumbnails, cards, QR codes, or popups to Pictures\\Snips & clipboard and sends directly.",
        ],
    ),
    (
        "APP AUDIO",
        "Per-App Windows Volume Mixer",
        [
            "Sets, steps, mutes, or ducks background audio per app (Spotify, Chrome, Discord) via Core Audio.",
        ],
    ),
    (
        "DOCS Q&A",
        "Multi-Doc Cross-Compare Q&A",
        [
            "Compares 2+ PDFs, resumes, or folders side-by-side via pypdf without opening viewer windows.",
        ],
    ),
    (
        "SMART WRITER",
        "Tone Rewriter & Clean Code Paster",
        [
            "Polishes Gmail, LinkedIn & Slack drafts or Tenglish notes and pastes clean LeetCode/IDE code via Ctrl+V.",
        ],
    ),
    (
        "MEMORY VAULT",
        "Long-Term Personal Memory Graph",
        [
            "Saves & recalls dates, balances, IDs, and commitments locally in memory.json using 256-dim vectors.",
        ],
    ),
    (
        "OFFLINE (DEV)",
        "Offline Fallback Mode (Under Development)",
        [
            "Handles local [CHAT] app, file, Wi-Fi/volume & memory commands without internet; local voice STT is in progress.",
        ],
    ),
    (
        "GESTURES (DEV)",
        "Webcam Hand Gestures (Under Development)",
        [
            "Opt-in webcam mode (Open Palm=Play/Pause, Finger on Lips=Mute/Unmute); runs on local CPU with zero AI quota.",
        ],
    ),
    (
        "WORKFLOW GUARDS",
        "Smart Date, Venue & Canvas Guards",
        [
            "Enforces requested dates & venues first, matches partial names fuzzily, and guards canvas seat clicks.",
        ],
    ),
    (
        "DOC MAKER",
        "Auto Slide & Document Maker",
        [
            "Creates styled .pptx decks, .docx reports, vector .pdf handouts & .xlsx workbooks from topics, files, or screen.",
        ],
    ),
    (
        "REMINDERS",
        "Persistent Timers & Work Reminders",
        [
            "Saves timed tasks in reminders.json (survives restarts) and alerts with a soft 2-note chime & HUD caption.",
        ],
    ),
    (
        "HOLOGRAM VIEW",
        "Opt-In 3D Hologram File View",
        [
            "Orbits recent or matching files in frosted glass cards with wheel/drag/arrow navigation and Open/Read/Send.",
        ],
    ),
]

_VOICE_EXAMPLES = [
    ("Apps & Tabs", '"Open Spotify"  •  "Open Amazon in Chrome"  •  "Close inactive tabs"  •  "Go back"'),
    ("Media", '"Play Shape of You"  •  "Pause"  •  "Go fullscreen"  •  "Skip 30s ahead"  •  "Mute"'),
    ("App Audio", '"Set Spotify volume to 50%"  •  "Duck other apps for Discord"  •  "Mute Chrome"'),
    ("Smart Snip", '"Crop the YouTube thumbnail"  •  "Snip only this QR code"  •  "Send cropped popup to Shashank"'),
    ("Chats & Files", '"Send resume to Shashank"  •  "Read PAN number without opening"  •  "Send this QR to my number"'),
    ("Multi-Doc Q&A", '"Compare Verisk_resume.pdf and verisk_updated.pdf"  •  "Where is PAN mentioned in Downloads?"'),
    ("Smart Writer", '"Rewrite this Gmail box concisely & politely"  •  "Solve this LeetCode in Python"'),
    ("Doc Maker", '"Make an 8-slide PPT on RAG"  •  "Make slides from Stockify PDF"  •  "Create Excel budget tracker"'),
    ("Memory Vault", '"Remember Rohit owes me 500"  •  "Who owes me money?"  •  "Forget dinner money"'),
    ("Reminders", '"Remind me in 10 min to push code"  •  "Remind me at 5:30 PM to join call"  •  "What reminders do I have?"'),
    ("Hologram View", '"Show hologram view"  •  "Show recent PDFs in hologram"  •  "Next card"  •  "Close hologram"'),
    ("Offline (Dev)", 'Chat: "Open PowerPoint"  •  "Open Verisk PDF"  •  "Battery"  •  Voice (Dev): "Open Notepad"'),
    ("Gestures (Dev)", '"Turn on hand gestures"  •  "Set gesture mute to mic"  •  "Turn off hand gestures"'),
    ("Time-Machine", '"What error did I see 15 min ago?"  •  "Pull back up that GitHub repo"'),
    ("Screen X-Ray", '"Check if this laptop price is good"  •  "Find that GitHub tool in this video"  •  "Open the Flipkart deal"'),
    ("File Studio", '"Compress resume under 1 MB and send"  •  "Convert PAN PNG to JPG under 200 KB"'),
    ("System & Safety", '"Lower brightness to 40%"  •  "Take a screenshot"  •  "Stop"  •  "Quit Jarvis"'),
]

_SHORTCUT_GROUPS = [
    ("PowerPoint & Notes", "Ctrl+M (New slide)  •  Ctrl+N (New)  •  Ctrl+S (Save)  •  F5 (Slideshow)"),
    ("Browser & Explorer", "Alt+Left (Back)  •  Ctrl+T / W (Tab)  •  Ctrl+Shift+N (Folder)  •  F2 (Rename)"),
    ("YouTube & Windows", "k (Play/Pause)  •  m (Mute)  •  Win+D (Desktop)  •  Win+E (Explorer)"),
]

_SEGUIVAR_PATH = r"C:\Windows\Fonts\SegUIVar.ttf"
_UI_TEXT_GAMMA_LUT: list[int] = [min(255, round(255.0 * ((i / 255.0) ** 0.76))) for i in range(256)]


@lru_cache(maxsize=64)
def _seguivar_font(px_4x: int, wght: int, opsz: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(_SEGUIVAR_PATH, max(8, int(px_4x)))
    try:
        f.set_variation_by_axes([max(300, min(700, int(wght))), max(5, min(36, int(opsz)))])
    except Exception:
        pass
    return f


def _wrap_ft_lines(text: str, font: ImageFont.FreeTypeFont, max_w_hi: int) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        if not para:
            lines.append("")
            continue
        if font.getlength(para) <= max_w_hi:
            lines.append(para)
            continue
        cur = ""
        for word in para.split(" "):
            cand = word if not cur else f"{cur} {word}"
            if font.getlength(cand) <= max_w_hi:
                cur = cand
                continue
            if cur:
                lines.append(cur)
                cur = ""
            if font.getlength(word) <= max_w_hi:
                cur = word
            else:
                chunk = ""
                for ch in word:
                    if chunk and font.getlength(chunk + ch) > max_w_hi:
                        lines.append(chunk)
                        chunk = ch
                    else:
                        chunk += ch
                cur = chunk
        if cur:
            lines.append(cur)
    return lines or [text]


@lru_cache(maxsize=768)
def _ui_text_mask(
    text: str,
    height_px: int,
    weight: int = 400,
    max_width: int = 600,
    align: str = "left",
    font_name: str = "Segoe UI",
) -> Image.Image:
    """Render silky-smooth, zero-jaggies UI text via 4x SegUIVar (FreeType + optical size + sRGB gamma LUT), with 4x GDI fallback."""
    if not text:
        return Image.new("L", (1, max(1, height_px)), 0)

    # Primary smooth path: Windows 11 Segoe UI Variable rendered at 4x + LANCZOS + sRGB gamma stem LUT
    if font_name in ("Segoe UI", "Segoe UI Variable Text") and os.path.exists(_SEGUIVAR_PATH) and all(ord(c) <= 0x2FFF for c in text):
        ss = 3
        wght = 675 if weight >= 700 else (610 if weight >= 600 else 435)
        opsz = max(8, min(36, round(height_px * 0.88)))
        f = _seguivar_font(max(8, round(height_px * 1.03)) * ss, wght, opsz)
        max_w_hi = max(16, int(max_width)) * ss
        lines = _wrap_ft_lines(text, f, max_w_hi)
        ascent, descent = f.getmetrics()
        line_h = max(ss * 4, round((ascent + descent) * 1.08))
        line_widths = [max(0, round(f.getlength(ln))) for ln in lines]
        w_hi = max(4 * ss, min(max_w_hi, max(line_widths, default=0) + 6 * ss))
        h_hi = max(4 * ss, (len(lines) - 1) * line_h + ascent + descent + 3 * ss)
        m_hi = Image.new("L", (w_hi, h_hi), 0)
        d = ImageDraw.Draw(m_hi)
        for idx, (ln, lw) in enumerate(zip(lines, line_widths)):
            lx = max(0, (w_hi - lw) // 2) if align == "center" else 2
            d.text((lx, idx * line_h), ln, font=f, fill=255)
        tw = max(4, round(w_hi / ss))
        th = max(4, round(h_hi / ss))
        return m_hi.resize((tw, th), Image.Resampling.LANCZOS).point(_UI_TEXT_GAMMA_LUT)

    user32, gdi32 = _gdi_text_apis()
    if not (user32 and gdi32):
        f = _font(height_px * 3, bold=(weight >= 600), scaled=False)
        box = f.getbbox(text) or (0, 0, 40, 40)
        hi_m = Image.new("L", (max(3, box[2] - box[0] + 18), max(3, box[3] - box[1] + 18)), 0)
        ImageDraw.Draw(hi_m).text((6, 4), text, font=f, fill=255)
        return hi_m.resize((max(1, hi_m.width // 3), max(1, hi_m.height // 3)), Image.Resampling.LANCZOS)

    ss = 4
    flags = 0x0810  # DT_WORDBREAK | DT_NOPREFIX
    if align == "center":
        flags |= 0x0001  # DT_CENTER
    hdc = gdi32.CreateCompatibleDC(None)
    if not hdc:
        raise ct.WinError(ct.get_last_error())
    qual = 4  # ANTIALIASED_QUALITY at 4x avoids 1x GDI ClearType stair-stepping
    hfont = gdi32.CreateFontW(-(height_px * ss), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, qual, 0, font_name)
    if not hfont:
        gdi32.DeleteDC(hdc)
        raise ct.WinError(ct.get_last_error())
    old_font = gdi32.SelectObject(hdc, hfont)
    hbmp = old_bmp = None
    try:
        rc = wt.RECT(0, 0, max(16, max_width) * ss, 2000 * ss)
        user32.DrawTextW(hdc, text, -1, ct.byref(rc), flags | 0x0400)
        tw = max(4, min(max(16, max_width), round((rc.right + 4 * ss) / ss)))
        th = max(4, round((rc.bottom + 3 * ss) / ss))
        w, h = tw * ss, th * ss
        rc = wt.RECT(0, 0, w, h)
        bmi = _BMIHeader(ct.sizeof(_BMIHeader), w, -h, 1, 32)
        bits = ct.c_void_p()
        hbmp = gdi32.CreateDIBSection(hdc, ct.byref(bmi), 0, ct.byref(bits), None, 0)
        if not hbmp or not bits.value:
            raise ct.WinError(ct.get_last_error())
        old_bmp = gdi32.SelectObject(hdc, hbmp)
        gdi32.PatBlt(hdc, 0, 0, w, h, 0x00000042)
        gdi32.SetBkMode(hdc, 1)
        gdi32.SetTextColor(hdc, 0x00FFFFFF)
        user32.DrawTextW(hdc, text, -1, ct.byref(rc), flags)
        buf = (ct.c_ubyte * (w * h * 4)).from_address(bits.value)
        arr = np.frombuffer(buf, dtype=np.uint8).reshape((h, w, 4))
        m_hi = Image.fromarray(arr[:, :, 1].copy(), mode="L")
        return m_hi.resize((tw, th), Image.Resampling.LANCZOS).point(_UI_TEXT_GAMMA_LUT)
    finally:
        if old_bmp:
            gdi32.SelectObject(hdc, old_bmp)
        if hbmp:
            gdi32.DeleteObject(hbmp)
        if old_font:
            gdi32.SelectObject(hdc, old_font)
        gdi32.DeleteObject(hfont)
        gdi32.DeleteDC(hdc)


def _draw_ui_text(
    target: Image.Image,
    xy: tuple[float, float],
    text: str,
    height_px: int,
    rgb: tuple[int, int, int],
    weight: int = 400,
    max_width: int = 600,
    align: str = "left",
    fixed_width: int | None = None,
) -> tuple[int, int]:
    """Composite smooth 4x-supersampled GDI text onto target RGBA canvas and return (w, h)."""
    mask = _ui_text_mask(text, height_px, weight=weight, max_width=max_width, align=align)
    fg = Image.new("RGBA", mask.size, (*rgb, 0))
    fg.putalpha(mask)
    x = round(xy[0])
    y = round(xy[1])
    if align == "center" and fixed_width is not None:
        x = round(xy[0] + max(0, fixed_width - mask.width) / 2)
    target.alpha_composite(fg, (x, y))
    return mask.size


@lru_cache(maxsize=256)
def _rounded_box_template_1x(
    radius: int,
    fill_rgba: tuple[int, int, int, int],
    border_rgba: tuple[int, int, int, int] | None,
    top_sheen_a: int = 0,
) -> tuple[Image.Image, int]:
    """Render a 4x-supersampled 9-slice corner/edge template for silky-smooth rounded boxes."""
    s = SCALE
    pad = max(3, radius + 3)
    t_sz = pad * 2 + 1
    hi = Image.new("RGBA", (t_sz * s, t_sz * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(hi)
    d.rounded_rectangle(
        (0, 0, t_sz * s - 1, t_sz * s - 1),
        radius * s,
        fill=fill_rgba,
        outline=border_rgba,
        width=s if border_rgba else 0,
    )
    if top_sheen_a > 0:
        sheen = Image.new("RGBA", (t_sz * s, t_sz * s), (0, 0, 0, 0))
        ImageDraw.Draw(sheen).rounded_rectangle(
            (s, s, t_sz * s - 1 - s, t_sz * s - 1 - s),
            max(s, (radius - 1) * s),
            outline=(255, 255, 255, top_sheen_a),
            width=s,
        )
        sheen_mask = Image.new("L", (t_sz * s, t_sz * s), 0)
        ImageDraw.Draw(sheen_mask).rectangle((0, 0, t_sz * s, max(2 * s, radius * s)), fill=255)
        sheen.putalpha(ImageChops.darker(sheen.getchannel("A"), sheen_mask))
        hi.alpha_composite(sheen)
    tmpl = hi.convert("RGBa").resize((t_sz, t_sz), Image.Resampling.LANCZOS).convert("RGBA")
    return tmpl, pad


def _draw_rounded_card(
    target: Image.Image,
    box: tuple[int, int, int, int],
    radius: int,
    fill_rgba: tuple[int, int, int, int],
    border_rgba: tuple[int, int, int, int] | None = None,
    top_sheen_a: int = 0,
) -> None:
    """Draw a razor-sharp 4x-AA slightly-rounded rectangle onto target using 9-slice assembly."""
    x1, y1, x2, y2 = (round(v) for v in box)
    w, h = x2 - x1, y2 - y1
    if w <= 2 or h <= 2:
        return
    r = max(2, min(round(radius), (w - 2) // 2, (h - 2) // 2))
    tmpl, pad = _rounded_box_template_1x(r, fill_rgba, border_rgba, top_sheen_a)
    t_sz = tmpl.width
    if w < t_sz or h < t_sz:
        # Direct 4x render for ultra-small pills
        s = SCALE
        hi = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
        ImageDraw.Draw(hi).rounded_rectangle(
            (0, 0, w * s - 1, h * s - 1),
            r * s,
            fill=fill_rgba,
            outline=border_rgba,
            width=s if border_rgba else 0,
        )
        small = hi.convert("RGBa").resize((w, h), Image.Resampling.LANCZOS).convert("RGBA")
        target.alpha_composite(small, (x1, y1))
        return

    card = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    # Corners
    card.paste(tmpl.crop((0, 0, pad, pad)), (0, 0))
    card.paste(tmpl.crop((t_sz - pad, 0, t_sz, pad)), (w - pad, 0))
    card.paste(tmpl.crop((0, t_sz - pad, pad, t_sz)), (0, h - pad))
    card.paste(tmpl.crop((t_sz - pad, t_sz - pad, t_sz, t_sz)), (w - pad, h - pad))
    # Top & bottom edges
    mid_w = w - 2 * pad
    mid_h = h - 2 * pad
    if mid_w > 0:
        card.paste(tmpl.crop((pad, 0, pad + 1, pad)).resize((mid_w, pad), Image.Resampling.NEAREST), (pad, 0))
        card.paste(tmpl.crop((pad, t_sz - pad, pad + 1, t_sz)).resize((mid_w, pad), Image.Resampling.NEAREST), (pad, h - pad))
    if mid_h > 0:
        card.paste(tmpl.crop((0, pad, pad, pad + 1)).resize((pad, mid_h), Image.Resampling.NEAREST), (0, pad))
        card.paste(tmpl.crop((t_sz - pad, pad, t_sz, pad + 1)).resize((pad, mid_h), Image.Resampling.NEAREST), (w - pad, pad))
    if mid_w > 0 and mid_h > 0:
        card.paste(Image.new("RGBA", (mid_w, mid_h), fill_rgba), (pad, pad))
    target.alpha_composite(card, (x1, y1))


@lru_cache(maxsize=8)
def _menu_mascot_badge(px_size: int) -> Image.Image:
    """Return crisp circular-framed mini Ultramarine Mascot image for the Menu header."""
    base = _mascot_static_1x(0)
    return base.resize((px_size, px_size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=32)
def _menu_switch_img(on: bool, w_px: int, h_px: int, accent: str = "ultramarine") -> Image.Image:
    """Render a 4x-supersampled matte charcoal / active-accent 3D pill toggle switch."""
    s = SCALE
    hi_w, hi_h = w_px * s, h_px * s
    img = Image.new("RGBA", (hi_w, hi_h), (0, 0, 0, 0))
    rad = (hi_h - 2 * s) // 2
    if on:
        ap = _get_accent_preset(accent)
        top_c = (*ap["swatch"], 255)
        bot_c = ap["accent"]
        stops = [(0.0, top_c), (1.0, bot_c)]
        rim_rgb, rim_a = ap["accent_bright"], 185
        knob_stops = [(0.0, (255, 255, 255, 255)), (1.0, (218, 228, 248, 255))]
        knob_cx = w_px - h_px * 0.5
    else:
        stops = [(0.0, (40, 43, 52, 255)), (1.0, (26, 28, 35, 255))]
        rim_rgb, rim_a = (110, 118, 136), 95
        knob_stops = [(0.0, (186, 192, 206, 255)), (1.0, (132, 138, 154, 255))]
        knob_cx = h_px * 0.5
    _draw_bevel_pill(img, (s, s, hi_w - s, hi_h - s), rad, stops, top_rim_alpha=rim_a, bot_rim_alpha=24, rim_rgb=rim_rgb)
    _draw_bevel_disk(img, knob_cx, h_px * 0.5, max(4.0, h_px * 0.34), knob_stops, top_rim_alpha=150, rim_rgb=(255, 255, 255))
    return img.convert("RGBa").resize((w_px, h_px), Image.Resampling.LANCZOS).convert("RGBA")


@lru_cache(maxsize=24)
def _menu_dot_img(rgb: tuple[int, int, int], size_px: int) -> Image.Image:
    """Render crisp 4x-supersampled glowing status dot."""
    s = SCALE
    hi = size_px * s
    img = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = s
    d.ellipse((pad, pad, hi - pad, hi - pad), fill=(*rgb, 255))
    d.ellipse((hi * 0.28, hi * 0.22, hi * 0.52, hi * 0.46), fill=(255, 255, 255, 210))
    return img.convert("RGBa").resize((size_px, size_px), Image.Resampling.LANCZOS).convert("RGBA")


def _apply_dwm_rounded_style(win: tk.Misc, border_bgr: int = 0x003D322D, disable_os_anim: bool = False):
    """Apply Windows 11 DWM rounded corners, bezel border, and optional OS transition disable; return HWND."""
    if os.name != "nt":
        return None
    try:
        win.update_idletasks()
        user32 = ct.WinDLL("user32", use_last_error=True)
        dwmapi = ct.WinDLL("dwmapi", use_last_error=True)
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        if disable_os_anim:
            no_anim = ct.c_int(1)  # DWMWA_TRANSITIONS_FORCEDISABLED
            dwmapi.DwmSetWindowAttribute(hwnd, 3, ct.byref(no_anim), ct.sizeof(no_anim))
        corner_pref = ct.c_int(2)  # DWMWCP_ROUND
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ct.byref(corner_pref), ct.sizeof(corner_pref))
        bcol = ct.c_int(border_bgr)  # DWMWA_BORDER_COLOR
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ct.byref(bcol), ct.sizeof(bcol))
        return hwnd
    except Exception:
        return None


@lru_cache(maxsize=1)
def _win32_window_anim_apis():
    """Return cached typed (SetWindowPos, SetLayeredWindowAttributes) handles for 0.2ms slide+fade."""
    if os.name != "nt":
        return None, None
    u32 = ct.WinDLL("user32", use_last_error=True)
    u32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT]
    u32.SetWindowPos.restype = wt.BOOL
    u32.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.COLORREF, ct.c_ubyte, wt.DWORD]
    u32.SetLayeredWindowAttributes.restype = wt.BOOL
    return u32.SetWindowPos, u32.SetLayeredWindowAttributes




def _place_hwnd_behind(hwnd_move, hwnd_above) -> None:
    """Place hwnd_move directly beneath hwnd_above in Win32 z-order without stealing focus."""
    if os.name != "nt" or not hwnd_move or not hwnd_above:
        return
    try:
        u32 = ct.WinDLL("user32", use_last_error=True)
        u32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT]
        u32.SetWindowPos.restype = wt.BOOL
        u32.SetWindowPos(hwnd_move, hwnd_above, 0, 0, 0, 0, 0x0013)  # SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
    except Exception:
        pass



def _get_work_area(fallback_sw: int, fallback_sh: int) -> tuple[int, int, int, int]:
    """Return Windows taskbar-safe desktop work area (left, top, right, bottom)."""
    if os.name == "nt":
        try:
            rc = wt.RECT()
            if ct.WinDLL("user32", use_last_error=True).SystemParametersInfoW(48, 0, ct.byref(rc), 0):
                return rc.left, rc.top, rc.right, rc.bottom
        except Exception:
            pass
    return 0, 0, fallback_sw, max(400, fallback_sh - 48)


def _apply_desktop_app_chrome(
    win: tk.Misc,
    caption_bgr: int = 0x00212121,
    text_bgr: int = 0x00F6F6F6,
    border_bgr: int = 0x00343232,
):
    """Apply real Windows Desktop frame styling (Taskbar entry, dark #212121 titlebar, Min/Max/Close)."""
    if os.name != "nt":
        return None
    try:
        try:
            ico = jarvis_config.resource_path("assets/jarvis_icon.ico")
            if ico.exists():
                win.iconbitmap(default=str(ico))
        except Exception:
            pass
        win.update_idletasks()
        user32 = ct.WinDLL("user32", use_last_error=True)
        dwmapi = ct.WinDLL("dwmapi", use_last_error=True)
        hwnd = int(user32.GetParent(win.winfo_id()) or win.winfo_id())
        GWL_EXSTYLE = -20
        WS_EX_APPWINDOW = 0x00040000
        WS_EX_LAYERED = 0x00080000
        WS_EX_TOOLWINDOW = 0x00000080
        ex = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
        new_ex = (ex | WS_EX_APPWINDOW | WS_EX_LAYERED) & (~WS_EX_TOOLWINDOW)
        if new_ex != ex:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_ex)
        for attr, val in (
            (20, 1),           # DWMWA_USE_IMMERSIVE_DARK_MODE
            (19, 1),           # Legacy Win10 dark mode fallback
            (33, 2),           # DWMWCP_ROUND
            (34, border_bgr),  # DWMWA_BORDER_COLOR
            (35, caption_bgr), # DWMWA_CAPTION_COLOR (#212121)
            (36, text_bgr),    # DWMWA_TEXT_COLOR (#f6f6f6)
        ):
            try:
                cv = ct.c_int(val)
                dwmapi.DwmSetWindowAttribute(hwnd, attr, ct.byref(cv), ct.sizeof(cv))
            except Exception:
                pass
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0023)  # SWP_NOMOVE | SWP_NOSIZE | SWP_FRAMECHANGED (HWND_TOP)
        return hwnd
    except Exception:
        return None


# ---------------------------------------------------------------------------
# ChatGPT Desktop Grey-Black Workspace (Two-Stage: Side Menu -> Desktop App)
# ---------------------------------------------------------------------------
_CG_RGBA: dict[str, tuple[int, int, int, int]] = {
    "shell_border": (48, 48, 52, 255),
    "bg_sidebar": (23, 23, 23, 255),        # #171717 matte left sidebar
    "bg_main": (33, 33, 33, 255),           # #212121 main desktop canvas
    "bg_card": (40, 40, 45, 255),           # #28282d clean elevated card
    "bg_card_hover": (50, 50, 56, 255),
    "bg_nav_hover": (36, 36, 39, 255),
    "bg_nav_active": (48, 48, 53, 255),     # #303035 active nav pill
    "bg_pill": (48, 48, 53, 255),
    "bg_pill_hover": (62, 62, 68, 255),
    "bg_code": (26, 26, 30, 255),           # #1a1a1e clean inset box
    "border_hair": (50, 50, 55, 255),
    "border_card": (60, 60, 66, 255),
    "border_strong": (82, 82, 92, 255),
    "btn_primary": (244, 244, 246, 255),    # #f4f4f6 primary button
    "btn_primary_bdr": (255, 255, 255, 255),
    "sw_on_track": (240, 240, 244, 255),
    "sw_on_knob": (23, 23, 23, 255),
    "sw_off_track": (58, 58, 64, 255),
    "sw_off_knob": (162, 162, 170, 255),
    "sb_idle": (76, 76, 82, 255),
    "sb_hover": (122, 122, 130, 255),
}

_CG_RGB: dict[str, tuple[int, int, int]] = {
    "fg_main": (246, 246, 248),             # #f6f6f8 crisp white
    "fg_sec": (206, 206, 214),              # #ceced6 high-legibility grey
    "fg_muted": (162, 162, 172),            # #a2a2ac calm labels/hints
    "fg_dark": (15, 15, 15),
    "fg_warn": (251, 191, 36),
    "blue": (96, 165, 250),
    "violet": (167, 139, 250),
    "emerald": (52, 211, 153),
    "teal": (45, 212, 191),
    "amber": (251, 191, 36),
    "slate": (203, 213, 225),
}

_CG_ICON_CACHE: dict[tuple, Image.Image] = {}
_CG_SWITCH_CACHE: dict[tuple[bool, int, int], Image.Image] = {}


def _cg_nav_icon(kind: str, size_px: int, rgb: tuple[int, int, int]) -> Image.Image:
    """Render crisp 4x-AA monochrome vector outline icons for Side Menu and Toolbar."""
    key = ("nav", kind, size_px, rgb)
    cached = _CG_ICON_CACHE.get(key)
    if cached is not None:
        return cached
    ss = 4
    S = max(32, size_px * ss)
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    col = (*rgb, 255)
    w = max(2, round(1.55 * ss))
    p = round(S * 0.16)
    cx, cy = S // 2, S // 2

    if kind == "how_to":
        r_big = S * 0.30
        pts = [
            (cx, cy - r_big),
            (cx + r_big * 0.28, cy - r_big * 0.28),
            (cx + r_big, cy),
            (cx + r_big * 0.28, cy + r_big * 0.28),
            (cx, cy + r_big),
            (cx - r_big * 0.28, cy + r_big * 0.28),
            (cx - r_big, cy),
            (cx - r_big * 0.28, cy - r_big * 0.28),
        ]
        d.polygon(pts, outline=col, width=w)
        sx, sy = S * 0.78, S * 0.24
        sr = S * 0.11
        d.line((sx, sy - sr, sx, sy + sr), fill=col, width=max(2, w - 1))
        d.line((sx - sr, sy, sx + sr, sy), fill=col, width=max(2, w - 1))
    elif kind == "features":
        gap = max(2, round(S * 0.10))
        bw = (S - p * 2 - gap) // 2
        rad = max(2, round(bw * 0.26))
        for rx in (0, 1):
            for ry in (0, 1):
                x0 = p + rx * (bw + gap)
                y0 = p + ry * (bw + gap)
                d.rounded_rectangle((x0, y0, x0 + bw, y0 + bw), radius=rad, outline=col, width=w)
    elif kind == "commands":
        bars = [0.34, 0.72, 0.50, 0.82, 0.40]
        xs = [p + i * (S - p * 2) / 4.0 for i in range(5)]
        for bx, bh in zip(xs, bars):
            half = (S - p * 2) * bh * 0.5
            d.line((bx, cy - half, bx, cy + half), fill=col, width=w)
    elif kind == "settings":
        rows = [(0.30, 0.68), (0.52, 0.34), (0.74, 0.62)]
        kr = max(3, round(S * 0.085))
        for ry_f, kx_f in rows:
            yy = S * ry_f
            kx = p + (S - p * 2) * kx_f
            d.line((p, yy, kx - kr, yy), fill=col, width=w)
            d.line((kx + kr, yy, S - p, yy), fill=col, width=w)
            d.ellipse((kx - kr, yy - kr, kx + kr, yy + kr), outline=col, width=w)
    elif kind == "about":
        d.ellipse((p, p, S - p, S - p), outline=col, width=w)
        dot_r = max(2, round(S * 0.045))
        d.ellipse((cx - dot_r, S * 0.31 - dot_r, cx + dot_r, S * 0.31 + dot_r), fill=col)
        d.line((cx, S * 0.46, cx, S * 0.69), fill=col, width=w)
    elif kind == "sidebar":
        rad = max(3, round(S * 0.16))
        d.rounded_rectangle((p, p + ss, S - p, S - p - ss), radius=rad, outline=col, width=w)
        div_x = p + round((S - p * 2) * 0.36)
        d.line((div_x, p + ss, div_x, S - p - ss), fill=col, width=w)
    elif kind == "back":
        d.line((S * 0.62, S * 0.25, S * 0.34, cy), fill=col, width=w)
        d.line((S * 0.34, cy, S * 0.62, S * 0.75), fill=col, width=w)
    elif kind == "chevron":
        d.line((S * 0.38, S * 0.26, S * 0.64, cy), fill=col, width=w)
        d.line((S * 0.64, cy, S * 0.38, S * 0.74), fill=col, width=w)
    elif kind == "close":
        c0 = S * 0.28
        c1 = S * 0.72
        d.line((c0, c0, c1, c1), fill=col, width=w)
        d.line((c1, c0, c0, c1), fill=col, width=w)
    elif kind == "chat":
        rad = max(3, round(S * 0.18))
        d.rounded_rectangle((p, p + ss, S - p, S - p - ss * 2), radius=rad, outline=col, width=w)
        d.line((S * 0.32, S * 0.44, S * 0.68, S * 0.44), fill=col, width=max(2, w - 1))
        d.line((S * 0.32, S * 0.58, S * 0.56, S * 0.58), fill=col, width=max(2, w - 1))

    out = im.resize((size_px, size_px), Image.Resampling.LANCZOS)
    _CG_ICON_CACHE[key] = out
    return out


def _cg_emblem_icon(kind: str, box_px: int, tint_rgb: tuple[int, int, int]) -> Image.Image:
    """Render a crisp 4x-AA tinted rounded-square emblem icon for Features, How-to, and Settings."""
    key = ("emblem", kind, box_px, tint_rgb)
    cached = _CG_ICON_CACHE.get(key)
    if cached is not None:
        return cached
    ss = 4
    S = max(48, box_px * ss)
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    rad = round(S * 0.26)
    bg_rgba = (*tint_rgb, 34)
    bdr_rgba = (*tint_rgb, 118)
    d.rounded_rectangle((ss, ss, S - ss - 1, S - ss - 1), radius=rad, fill=bg_rgba, outline=bdr_rgba, width=max(2, ss // 2))
    fg_rgb = tuple(min(255, round(c * 0.45 + 255 * 0.55)) for c in tint_rgb)
    col = (*fg_rgb, 255)
    w = max(3, round(S * 0.055))
    cx, cy = S * 0.5, S * 0.5

    if kind in ("voice", "wave"):
        heights = [0.22, 0.46, 0.32, 0.50, 0.24]
        for i, hf in enumerate(heights):
            bx = S * (0.28 + i * 0.11)
            half = S * hf * 0.5
            d.line((bx, cy - half, bx, cy + half), fill=col, width=w)
    elif kind == "apps":
        gap = S * 0.09
        bw = S * 0.19
        x0 = cx - bw - gap * 0.5
        y0 = cy - bw - gap * 0.5
        for rx in (0, 1):
            for ry in (0, 1):
                px = x0 + rx * (bw + gap)
                py = y0 + ry * (bw + gap)
                fill_c = col if (rx == 0 and ry == 0) else None
                d.rounded_rectangle((px, py, px + bw, py + bw), radius=S * 0.05, outline=col, fill=fill_c, width=w)
    elif kind == "media":
        r_c = S * 0.26
        d.ellipse((cx - r_c, cy - r_c, cx + r_c, cy + r_c), outline=col, width=w)
        pts = [(cx - S * 0.06, cy - S * 0.11), (cx + S * 0.12, cy), (cx - S * 0.06, cy + S * 0.11)]
        d.polygon(pts, fill=col)
    elif kind == "chat_files":
        d.rounded_rectangle((S * 0.23, S * 0.28, S * 0.77, S * 0.68), radius=S * 0.09, outline=col, width=w)
        d.line((S * 0.34, S * 0.44, S * 0.66, S * 0.44), fill=col, width=w)
        d.line((S * 0.34, S * 0.55, S * 0.56, S * 0.55), fill=col, width=w)
        d.line((S * 0.35, S * 0.68, S * 0.29, S * 0.77), fill=col, width=w)
    elif kind == "monitors":
        r1 = S * 0.27
        r2 = S * 0.13
        d.ellipse((cx - r1, cy - r1, cx + r1, cy + r1), outline=col, width=w)
        d.ellipse((cx - r2, cy - r2, cx + r2, cy + r2), outline=col, width=w)
        dr = S * 0.05
        d.ellipse((cx - dr, cy - dr, cx + dr, cy + dr), fill=col)
    elif kind == "system":
        rows = [(0.34, 0.64), (0.50, 0.36), (0.66, 0.60)]
        kr = S * 0.065
        for ry_f, kx_f in rows:
            yy = S * ry_f
            kx = S * kx_f
            d.line((S * 0.24, yy, kx - kr, yy), fill=col, width=w)
            d.line((kx + kr, yy, S * 0.76, yy), fill=col, width=w)
            d.ellipse((kx - kr, yy - kr, kx + kr, yy + kr), outline=col, fill=(*tint_rgb, 180), width=w)
    elif kind == "chain":
        d.line((S * 0.27, S * 0.35, S * 0.46, cy), fill=col, width=w)
        d.line((S * 0.46, cy, S * 0.27, S * 0.65), fill=col, width=w)
        d.line((S * 0.53, S * 0.35, S * 0.72, cy), fill=col, width=w)
        d.line((S * 0.72, cy, S * 0.53, S * 0.65), fill=col, width=w)
    elif kind == "shield":
        pts = [
            (cx, S * 0.22),
            (S * 0.74, S * 0.31),
            (S * 0.71, S * 0.58),
            (cx, S * 0.78),
            (S * 0.29, S * 0.58),
            (S * 0.26, S * 0.31),
        ]
        d.polygon(pts, outline=col, width=w)
        d.line((S * 0.38, cy, S * 0.47, S * 0.59), fill=col, width=w)
        d.line((S * 0.47, S * 0.59, S * 0.64, S * 0.41), fill=col, width=w)
    elif kind == "mic":
        d.rounded_rectangle((S * 0.41, S * 0.24, S * 0.59, S * 0.54), radius=S * 0.09, outline=col, width=w)
        d.arc((S * 0.32, S * 0.32, S * 0.68, S * 0.64), start=0, end=180, fill=col, width=w)
        d.line((cx, S * 0.64, cx, S * 0.76), fill=col, width=w)
        d.line((S * 0.39, S * 0.76, S * 0.61, S * 0.76), fill=col, width=w)
    elif kind == "speaker":
        pts = [(S * 0.26, S * 0.43), (S * 0.37, S * 0.43), (S * 0.50, S * 0.31), (S * 0.50, S * 0.69), (S * 0.37, S * 0.57), (S * 0.26, S * 0.57)]
        d.polygon(pts, fill=col)
        d.arc((S * 0.50, S * 0.38, S * 0.64, S * 0.62), start=-55, end=55, fill=col, width=w)
        d.arc((S * 0.54, S * 0.30, S * 0.74, S * 0.70), start=-55, end=55, fill=col, width=w)
    elif kind == "live":
        r1 = S * 0.25
        d.ellipse((cx - r1, cy - r1, cx + r1, cy + r1), outline=col, width=w)
        dr = S * 0.09
        d.ellipse((cx - dr, cy - dr, cx + dr, cy + dr), fill=col)
    elif kind == "chat":
        d.rounded_rectangle((S * 0.25, S * 0.29, S * 0.75, S * 0.67), radius=S * 0.09, outline=col, width=w)
        d.line((S * 0.36, S * 0.44, S * 0.64, S * 0.44), fill=col, width=w)
        d.line((S * 0.36, S * 0.54, S * 0.55, S * 0.54), fill=col, width=w)
    elif kind == "menu":
        for yf in (0.35, 0.50, 0.65):
            d.line((S * 0.28, S * yf, S * 0.72, S * yf), fill=col, width=w)
    elif kind == "close":
        d.line((S * 0.32, S * 0.32, S * 0.68, S * 0.68), fill=col, width=w)
        d.line((S * 0.68, S * 0.32, S * 0.32, S * 0.68), fill=col, width=w)
    elif kind == "check":
        r_c = S * 0.26
        d.ellipse((cx - r_c, cy - r_c, cx + r_c, cy + r_c), outline=col, width=w)
        d.line((S * 0.37, cy + S * 0.01, S * 0.47, S * 0.60), fill=col, width=w)
        d.line((S * 0.47, S * 0.60, S * 0.65, S * 0.39), fill=col, width=w)
    elif kind == "recall":
        r_c = S * 0.27
        d.arc((cx - r_c, cy - r_c, cx + r_c, cy + r_c), start=25, end=315, fill=col, width=w)
        d.line((cx, cy, cx, S * 0.34), fill=col, width=w)
        d.line((cx, cy, S * 0.62, S * 0.56), fill=col, width=w)
        d.polygon([(S * 0.26, S * 0.28), (S * 0.38, S * 0.24), (S * 0.32, S * 0.38)], fill=col)
    elif kind == "transform":
        d.rounded_rectangle((S * 0.24, S * 0.26, S * 0.56, S * 0.62), radius=S * 0.06, outline=col, width=w)
        d.rounded_rectangle((S * 0.44, S * 0.38, S * 0.76, S * 0.74), radius=S * 0.06, outline=col, fill=(*tint_rgb, 90), width=w)
        d.line((S * 0.52, S * 0.51, S * 0.68, S * 0.51), fill=col, width=w)
        d.line((S * 0.52, S * 0.61, S * 0.64, S * 0.61), fill=col, width=w)
    elif kind == "xray":
        r_g = S * 0.20
        gx, gy = S * 0.44, S * 0.44
        d.ellipse((gx - r_g, gy - r_g, gx + r_g, gy + r_g), outline=col, fill=(*tint_rgb, 55), width=w)
        d.line((gx + r_g * 0.68, gy + r_g * 0.68, S * 0.76, S * 0.76), fill=col, width=max(w + 1, round(w * 1.2)))
        d.line((gx - S * 0.07, gy, gx + S * 0.07, gy), fill=col, width=max(2, w - 1))
        d.line((gx, gy - S * 0.07, gx, gy + S * 0.07), fill=col, width=max(2, w - 1))
    elif kind == "router":
        nr = S * 0.085
        left_pt = (S * 0.30, cy)
        top_r = (S * 0.68, S * 0.33)
        bot_r = (S * 0.68, S * 0.67)
        d.line((left_pt[0], left_pt[1], top_r[0], top_r[1]), fill=col, width=w)
        d.line((left_pt[0], left_pt[1], bot_r[0], bot_r[1]), fill=col, width=w)
        d.line((top_r[0], top_r[1], bot_r[0], bot_r[1]), fill=col, width=max(2, w - 1))
        for nx, ny, fill_n in ((left_pt[0], left_pt[1], col), (top_r[0], top_r[1], (*tint_rgb, 210)), (bot_r[0], bot_r[1], (*tint_rgb, 140))):
            d.ellipse((nx - nr, ny - nr, nx + nr, ny + nr), fill=fill_n, outline=col, width=max(2, w - 1))
    elif kind == "snip":
        c0, c1, arm = S * 0.24, S * 0.76, S * 0.14
        for sx, sy, dx, dy in ((c0, c0, arm, arm), (c1, c0, -arm, arm), (c0, c1, arm, -arm), (c1, c1, -arm, -arm)):
            d.line((sx, sy, sx + dx, sy), fill=col, width=w)
            d.line((sx, sy, sx, sy + dy), fill=col, width=w)
        d.rounded_rectangle((S * 0.35, S * 0.37, S * 0.65, S * 0.63), radius=S * 0.04, fill=(*tint_rgb, 95), outline=col, width=max(2, w - 1))
    elif kind == "docs_qa":
        d.rounded_rectangle((S * 0.21, S * 0.23, S * 0.54, S * 0.66), radius=S * 0.05, outline=col, width=w)
        d.rounded_rectangle((S * 0.45, S * 0.33, S * 0.79, S * 0.77), radius=S * 0.05, fill=(*tint_rgb, 90), outline=col, width=w)
        d.line((S * 0.30, S * 0.38, S * 0.45, S * 0.38), fill=col, width=max(2, w - 1))
        d.line((S * 0.53, S * 0.48, S * 0.71, S * 0.48), fill=col, width=max(2, w - 1))
        d.line((S * 0.53, S * 0.59, S * 0.67, S * 0.59), fill=col, width=max(2, w - 1))
    elif kind == "writer":
        d.line((S * 0.26, S * 0.72, S * 0.66, S * 0.32), fill=col, width=max(w + 1, round(w * 1.25)))
        d.polygon([(S * 0.24, S * 0.74), (S * 0.36, S * 0.71), (S * 0.27, S * 0.62)], fill=col)
        d.line((S * 0.60, S * 0.26, S * 0.74, S * 0.40), fill=col, width=w)
        d.line((S * 0.50, S * 0.25, S * 0.50, S * 0.37), fill=col, width=max(2, w - 1))
        d.line((S * 0.44, S * 0.31, S * 0.56, S * 0.31), fill=col, width=max(2, w - 1))
    elif kind == "hologram":
        d.arc((S * 0.16, S * 0.38, S * 0.84, S * 0.72), start=355, end=185, fill=(*tint_rgb, 210), width=max(2, w - 1))
        d.rounded_rectangle((S * 0.32, S * 0.24, S * 0.68, S * 0.68), radius=S * 0.08, fill=(*tint_rgb, 95), outline=col, width=w)
        d.line((S * 0.41, S * 0.39, S * 0.59, S * 0.39), fill=col, width=max(2, w - 1))
        d.line((S * 0.41, S * 0.50, S * 0.55, S * 0.50), fill=col, width=max(2, w - 1))

    out = im.resize((box_px, box_px), Image.Resampling.LANCZOS)
    _CG_ICON_CACHE[key] = out
    return out


def _cg_track_img(frac: float, w: int, h: int, fill_rgb: tuple[int, int, int]) -> Image.Image:
    """Render a sleek 4x-AA visual horizontal progress bar with glowing thumb."""
    f = max(0.0, min(1.0, float(frac)))
    key = ("track", round(f, 3), w, h, fill_rgb)
    cached = _CG_ICON_CACHE.get(key)
    if cached is not None:
        return cached
    ss = 4
    sw, sh = w * ss, h * ss
    im = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    th = max(6, round(sh * 0.32))
    ty1 = (sh - th) // 2
    ty2 = ty1 + th
    r = th // 2
    kr = max(4, round(sh * 0.42))
    usable = max(1, sw - kr * 2)
    kx = kr + round(usable * f)
    d.rounded_rectangle((kr // 2, ty1, sw - kr // 2, ty2), radius=r, fill=(56, 56, 64, 255))
    d.rounded_rectangle((kr // 2, ty1, max(kr // 2 + th, kx), ty2), radius=r, fill=(*fill_rgb, 235))
    d.ellipse((kx - kr, sh // 2 - kr, kx + kr, sh // 2 + kr), fill=(246, 246, 250, 255), outline=(*fill_rgb, 255), width=max(2, ss // 2))
    out = im.resize((w, h), Image.Resampling.LANCZOS)
    _CG_ICON_CACHE[key] = out
    return out


def _cg_switch_img(on: bool, w: int, h: int) -> Image.Image:
    """Render a crisp 4x-AA monochrome toggle switch."""
    key = (on, w, h)
    cached = _CG_SWITCH_CACHE.get(key)
    if cached is not None:
        return cached
    ss = 4
    sw, sh = w * ss, h * ss
    im = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    track_col = _CG_RGBA["sw_on_track"] if on else _CG_RGBA["sw_off_track"]
    knob_col = _CG_RGBA["sw_on_knob"] if on else _CG_RGBA["sw_off_knob"]
    d.rounded_rectangle((0, 0, sw - 1, sh - 1), sh // 2, fill=track_col)
    pad = max(2, round(sh * 0.15))
    kd = sh - pad * 2
    kx0 = (sw - pad - kd) if on else pad
    d.ellipse((kx0, pad, kx0 + kd, pad + kd), fill=knob_col)
    out = im.resize((w, h), Image.Resampling.LANCZOS)
    _CG_SWITCH_CACHE[key] = out
    return out


_FEATURES_BENTO: tuple[tuple[str, tuple[int, int, int], str, str, str, tuple[str, ...]], ...] = (
    (
        "voice", _CG_RGB["blue"], "VOICE & VISION", "Hands-Free Voice & Screen",
        "Speak naturally in English, Telugu, or Tenglish with real-time screen understanding.",
        ("Live 0.5 FPS", "Captions", "Auto-Reconnect"),
    ),
    (
        "apps", _CG_RGB["violet"], "APPS & TABS", "Fast App & Tab Control",
        "Opens Windows apps and sites in Chrome, Cốc Cốc, Edge, or Brave and switches tabs cleanly.",
        ("Smart Wait", "Multi-Browser", "Tab Cleanup"),
    ),
    (
        "media", _CG_RGB["emerald"], "MEDIA & VIDEO", "Music & Streaming",
        "Searches and verifies playback on Spotify, YouTube, Hotstar & Prime without misclicks.",
        ("Exact Play", "10s Skip", "Fullscreen"),
    ),
    (
        "chat_files", _CG_RGB["teal"], "CHATS & FILES", "Cross-App Share & Reader",
        "Pastes files or live captures into WhatsApp & apps, reads PDFs offline & cleans Downloads.",
        ("Multi-App Paste", "Read Without Open", "Delete Msg"),
    ),
    (
        "recall", _CG_RGB["blue"], "TIME-MACHINE", "Visual Screen Recall (60m)",
        "Recalls errors, prices & GitHub repos seen in the last 60 min from deduped history and reopens them.",
        ("60m Memory", "Lazy OCR", "Pull Back Up"),
    ),
    (
        "transform", _CG_RGB["emerald"], "FILE STUDIO", "Offline Shrink & Convert",
        "Shrinks PDFs & images under exact KB targets, extracts pages & converts PNG <-> JPG <-> PDF locally.",
        ("Under X KB", "PNG<->JPG<->PDF", "Auto-Upload"),
    ),
    (
        "monitors", _CG_RGB["amber"], "MONITORS", "Background Rules (If X -> Do Y)",
        "Auto-replies to selected contacts, clicks Skip Ad, or triggers actions on screen changes.",
        ("Auto-Reply", "Skip Ad", "Screen Watch"),
    ),
    (
        "system", _CG_RGB["slate"], "SYSTEM", "Windows Controls & Text Bar",
        "Adjusts brightness, Wi-Fi, Bluetooth, Dark Mode, Lock PC, system status & screenshots.",
        ("Brightness", "Screenshots", "Talk / Type"),
    ),
    (
        "xray", _CG_RGB["teal"], "SCREEN X-RAY", "Live Deal & Repo Lookup",
        "Checks Flipkart/Amazon prices or finds GitHub tools shown on screen without leaving your tab.",
        ("Live Deals", "GitHub Lookup", "No Tab Switch"),
    ),
    (
        "router", _CG_RGB["violet"], "AI ROUTER", "Hybrid Groq & Gemini (.env)",
        "Toggles X-Ray, WhatsApp replies, Monitors, Recall, Doc Q&A & Smart Writer live via .env.",
        ("Groq + Gemini", "Auto Failover", "Live .env"),
    ),
    (
        "snip", _CG_RGB["teal"], "SMART SNIP", "Thumbnail, QR & Modal Crop",
        "Crops named thumbnails, cards, QR codes, or popups to clipboard and sends across apps.",
        ("Target / Box", "QR & Modal", "Clip + Send"),
    ),
    (
        "speaker", _CG_RGB["amber"], "APP AUDIO", "Per-App Volume Mixer",
        "Sets volume, mutes, or lowers other background apps per process using Windows Core Audio.",
        ("Per-App %", "Duck Others", "No Mixer UI"),
    ),
    (
        "docs_qa", _CG_RGB["blue"], "DOCS Q&A", "Multi-Doc Compare & Q&A",
        "Compares 2+ PDFs, resumes, or folders side-by-side via pypdf & OCR without opening viewers.",
        ("Side-by-Side", "Folder Scan", "No Viewer"),
    ),
    (
        "writer", _CG_RGB["violet"], "SMART WRITER", "Tone Polish & Code Paster",
        "Rewrites scrolled Gmail/LinkedIn/Slack drafts, Tenglish notes & LeetCode solutions via Ctrl+V.",
        ("Full Draft Read", "Tenglish->Prose", "LeetCode Paste"),
    ),
    (
        "router", _CG_RGB["emerald"], "MEMORY VAULT", "Personal Memory Graph",
        "Remembers & recalls commitments, IDs, dates & balances locally in memory.json (256-dim vectors).",
        ("Save & Recall", "Settle / Forget", "No Secrets Saved"),
    ),
    (
        "system", _CG_RGB["amber"], "OFFLINE (DEV)", "Offline Mode (Under Development)",
        "Runs [CHAT] app, file, Wi-Fi/volume & memory actions offline; Moonshine local voice is in dev.",
        ("[CHAT] Works", "Local Files", "Voice In Dev"),
    ),
    (
        "system", _CG_RGB["amber"], "GESTURES (DEV)", "Hand Gestures (Under Development)",
        "Opt-in webcam mode (Palm=Play/Pause, Lips=Mute/Unmute); off by default with zero AI quota.",
        ("Opt-In Toggle", "MediaPipe CPU", "Under Dev"),
    ),
    (
        "apps", _CG_RGB["blue"], "WORKFLOW GUARDS", "Date, Venue & Canvas Guards",
        "Enforces requested dates & in-page venue filters first, fuzzy matches partial names & guards canvas seats.",
        ("Auto Date Gate", "Venue Guard", "Canvas Safe"),
    ),
    (
        "docs_qa", _CG_RGB["violet"], "DOC MAKER", "Auto Slide & Document Maker",
        "Generates styled .pptx decks, .docx reports, vector .pdf handouts & .xlsx workbooks via Groq/Gemini.",
        ("PPTX / DOCX", "PDF / XLSX", "Sticky Progress"),
    ),
    (
        "monitors", _CG_RGB["emerald"], "REMINDERS", "Timers & Work Reminders",
        "Persists reminders in reminders.json with optional page context, chimes softly & works across restarts.",
        ("reminders.json", "2-Note Chime", "Snooze / Cancel"),
    ),
    (
        "hologram", _CG_RGB["blue"], "HOLOGRAM VIEW", "3D Hologram File View",
        "Orbits recent or searched files on tilted glass cards with PDF/image previews & Open/Read/Send.",
        ("3D Orbit Cards", "Wheel / Arrows", "Open·Read·Send"),
    ),
)

_VOICE_CARDS: tuple[tuple[str, tuple[int, int, int], str, tuple[str, ...]], ...] = (
    ("apps", _CG_RGB["violet"], "Apps & Tabs", ('"Open Spotify"', '"Open Amazon in Chrome"', '"Close inactive tabs"', '"Go back"')),
    ("media", _CG_RGB["emerald"], "Music & Video", ('"Play Shape of You"', '"Pause"', '"Go fullscreen"', '"Skip 30s ahead"', '"Mute"')),
    ("speaker", _CG_RGB["amber"], "Per-App Audio Mixer", ('"Set Spotify volume to 50%"', '"Mute Chrome"', '"Duck other apps for Discord"')),
    ("snip", _CG_RGB["teal"], "Smart Snip & QR Crop", ('"Crop the YouTube thumbnail"', '"Crop only this QR code"', '"Send cropped popup to Shashank"')),
    ("chat_files", _CG_RGB["teal"], "Chats & File Reader", ('"Send resume to Shashank"', '"Send this QR to my number"', '"Read PAN number without opening"')),
    ("docs_qa", _CG_RGB["blue"], "Multi-Doc Compare & Q&A", ('"Compare Verisk_resume.pdf and verisk_updated.pdf"', '"Check where PAN is in Downloads"')),
    ("writer", _CG_RGB["violet"], "Smart Writer & Code Paste", ('"Rewrite this Gmail box concisely & politely"', '"Turn into a recruiter DM"', '"Solve this LeetCode in Python"')),
    ("docs_qa", _CG_RGB["violet"], "Auto Slide & Document Maker", ('"Make an 8-slide PPT on RAG"', '"Make slides from Stockify PDF"', '"Build Excel budget tracker"')),
    ("router", _CG_RGB["emerald"], "Personal Memory Vault", ('"Remember Rohit owes me 500"', '"Who owes me money?"', '"Rohit paid back"', '"Forget dinner money"')),
    ("monitors", _CG_RGB["emerald"], "Timers & Work Reminders", ('"Remind me in 10 minutes to push code"', '"Remind me about this at 5:30 PM"', '"What reminders do I have?"')),
    ("hologram", _CG_RGB["blue"], "3D Hologram File View", ('"Show my recent files in hologram view"', '"Show recent PDFs in hologram"', '"Spin hologram next"', '"Close hologram"')),
    ("system", _CG_RGB["amber"], "Offline Fallback (Under Dev)", ('Chat: "Open PowerPoint"', 'Chat: "Open Verisk PDF"', 'Chat: "Battery"', 'Voice (Dev): "Open Notepad"')),
    ("system", _CG_RGB["amber"], "Hand Gestures (Under Dev)", ('"Turn on hand gestures"', '"Set gesture mute to mic"', '"Turn off hand gestures"')),
    ("recall", _CG_RGB["blue"], "Visual Time-Machine", ('"What error did I see 15 min ago?"', '"What was that Amazon price?"', '"Pull back up that GitHub repo"')),
    ("xray", _CG_RGB["teal"], "Live Screen X-Ray", ('"Check if this laptop price is good"', '"Compare on Flipkart and Amazon"', '"Find that GitHub tool in this video"')),
    ("transform", _CG_RGB["emerald"], "Offline File Studio", ('"Compress Verisk PDF under 1 MB"', '"Convert PAN PNG to JPG under 200 KB"', '"Extract pages 1-2"')),
    ("system", _CG_RGB["slate"], "System & Safety", ('"Lower brightness to 40%"', '"Take a screenshot"', '"Stop"', '"Quit Jarvis"')),
)

_KEYCAP_SHORTCUTS: tuple[tuple[str, tuple[tuple[tuple[str, ...], str], ...]], ...] = (
    (
        "PowerPoint & Notes",
        (
            (("Ctrl", "M"), "New slide"),
            (("Ctrl", "N"), "New file"),
            (("Ctrl", "S"), "Save document"),
            (("F5",), "Start slideshow"),
        ),
    ),
    (
        "Browser & Explorer",
        (
            (("Alt", "Left"), "Navigate back"),
            (("Ctrl", "T"), "New browser tab"),
            (("Ctrl", "W"), "Close tab"),
            (("F2",), "Rename file"),
        ),
    ),
    (
        "Media & Windows OS",
        (
            (("K",), "Play / Pause"),
            (("M",), "Mute / Unmute"),
            (("Win", "D"), "Show desktop"),
            (("Win", "E"), "Open Explorer"),
        ),
    ),
    (
        "Hologram File View",
        (
            (("Left / Right",), "Spin cards"),
            (("1 - 8",), "Focus card"),
            (("Enter",), "Open front card"),
            (("Esc",), "Close view"),
        ),
    ),
)

_PROMPT_TEMPLATES: tuple[tuple[str, str], ...] = (
    ("Short & direct", "Always keep answers brief, direct, and under two sentences unless asked for detail."),
    ("Tenglish mode", "Respond naturally in friendly Tenglish while keeping tool actions accurate and fast."),
    ("Coding helper", "Act as a concise Windows developer assistant focused on clean keyboard shortcuts."),
)


_MONITOR_ACTION_LABELS: dict[str, str] = {
    "auto_reply": "WhatsApp reply",
    "auto_send_file": "Auto-send file",
    "click_ui": "Auto-click",
    "type_text": "Auto-type",
    "hotkey": "Hotkey",
    "open_app": "Open app",
    "close_window": "Close window",
    "manage_tabs": "Switch tab",
    "notify_ai": "Notify Jarvis",
    "agent_task": "Auto task",
}


def _format_monitor_entry(rule: dict) -> tuple[str, str, tuple[int, int, int]]:
    """Format a live _MONITOR_MANAGER rule dict into (title, subtitle, dot_rgb) for the Mascot Menu."""
    wtype = str(rule.get("watch_type") or "").strip().lower()
    ttype = str(rule.get("then_type") or "").strip().lower()
    target = str(rule.get("target") or "").strip()
    cond = str(rule.get("condition") or "").strip()
    once = bool(rule.get("once", True))
    trig = int(rule.get("triggers_count") or 0)
    act_lbl = _MONITOR_ACTION_LABELS.get(ttype, ttype.replace("_", " ").title() or "Action")

    if wtype == "whatsapp_chat":
        dot_rgb = _CG_RGB["emerald"]
        title = target or "WhatsApp chat"
        parts = ["Auto-send file" if ttype == "auto_send_file" else "WhatsApp reply"]
        if cond and cond.lower() != target.lower():
            parts.append(cond)
    elif wtype == "ui_element":
        dot_rgb = _CG_RGB["amber"]
        title = cond or target or "UI element"
        parts = [act_lbl]
        if target and target.lower() not in title.lower():
            parts.append(target)
    elif wtype == "window_title":
        dot_rgb = _CG_RGB["violet"]
        title = cond or target or "Window title"
        parts = [act_lbl]
    else:
        dot_rgb = _CG_RGB["teal"] if wtype == "screen_text" else _CG_RGB["blue"]
        title = cond or target or ("Screen change" if wtype == "screen_change" else "Screen watcher")
        parts = [act_lbl]
        if target and target.lower() not in title.lower():
            parts.append(target)

    parts.append(f"{trig}x" if trig > 0 else ("once" if once else "watching"))
    return title, " · ".join(parts), dot_rgb


class _DesktopWorkspacePanel:
    """ChatGPT-Desktop-inspired grey-black workspace with Two-Stage UX:
    1) Stage 1 ('menu'): Compact #171717 floating Side Menu popover under the mascot.
    2) Stage 2 ('desktop'): Genuine Windows Desktop Application window (overrideredirect=False,
       dark #212121 native titlebar, real Minimize / Maximize / Close buttons, Taskbar icon,
       resizable layout, #171717 collapsible sidebar, and rich visual content views).
    """

    TABS: tuple[tuple[str, str, str], ...] = (
        ("how_to", "How to Use", "Visual guide to getting started and mascot controls"),
        ("features", "Features", "Capabilities across voice, apps, media, monitors, and Windows"),
        ("commands", "Voice & Shortcuts", "Spoken commands and keyboard shortcuts Jarvis uses first"),
        ("settings", "Settings", "Fast presets, fine tuning, voices, startup defaults, and instructions"),
        ("about", "About & Keys", "Session details, runtime stats, and Gemini API keys"),
    )

    def __init__(self, overlay: "Overlay", initial_tab: str | None = None, start_hidden: bool = False):
        self.overlay = overlay
        valid_ids = {t[0] for t in self.TABS}
        self._closing = False
        self._swapping_win = False
        self._view_mode = "desktop" if (initial_tab in valid_ids) else "menu"
        self.active_tab = initial_tab if (initial_tab in valid_ids) else "how_to"
        self._sidebar_collapsed = False
        self._user_moved = False

        # Hover & interaction states
        self._hover_side: str | None = None
        self._hover_top: str | None = None
        self._hover_view: str | None = None
        self._hover_sb = False
        self._side_hits: list[tuple[int, int, int, int, str, object]] = []
        self._top_hits: list[tuple[int, int, int, int, str, object]] = []
        self._view_hits: list[tuple[int, int, int, int, str, object]] = []
        self._drag_origin: tuple[int, int, int, int, bool] | None = None
        self._last_side_key = None
        self._last_top_key = None
        self._last_sb_key = None
        self._tab_cache: dict[str, tuple[Image.Image, list[tuple[int, int, int, int, str, object]]]] = {}

        # 120Hz critically damped scroll & resize debounce
        self._scroll_y = 0.0
        self._scroll_target = 0.0
        self._max_scroll = 0.0
        self._scroll_vel = 0.0
        self._total_scroll_h = 0.0
        self._scroll_after_id = None
        self._resize_after_id = None
        self._pending_resize: tuple[int, int] | None = None
        self._last_scroll_ts = time.monotonic()
        self._sb_drag_origin = None

        # Tk image & widget refs
        self.win: tk.Toplevel | None = None
        self.hwnd = None
        self._wheel_bind_id = None
        self._side_photo = None
        self._top_photo = None
        self._view_photo = None
        self._sb_photo = None
        self._view_hov_photo = None
        self._side_pil = None
        self._top_pil = None
        self._view_pil = None
        self._sb_thumb_pil = None
        self._sb_thumb_idle = None
        self._sb_thumb_hover = None

        # Settings prompt state
        self._prompt_text: tk.Text | None = None
        self._prompt_win_id: int | None = None
        self._pending_prompt_box = None
        self._pending_prompt_val = ""
        self._draft_prompt: str = str(getattr(overlay, "custom_live_prompt", "") or "")
        self._settings_status_msg: str = ""

        root = overlay.root
        try:
            dpi = float(root.winfo_fpixels("1i"))
        except Exception:
            dpi = 96.0
        self.scale = max(1.0, min(2.0, dpi / 96.0))

        self.f_hero = self._px(22.0)
        self.f_h1 = self._px(16.0)
        self.f_h2 = self._px(14.5)
        self.f_title = self._px(13.5)
        self.f_body = self._px(12.5)
        self.f_small = self._px(11.5)
        self.f_micro = self._px(10.0)

        self.sidebar_w = self._px(284)
        self.menu_w = self._px(298)
        self.top_h = self._px(48)
        self.sb_w = self._px(12)
        self.content_pad = self._px(26)

        self._update_metrics()
        self._build_shell(start_hidden=start_hidden)

    def _px(self, logical_px: float) -> int:
        return max(1, round(logical_px * self.scale))

    def _measure_sidebar_height(self, mon_count: int | None = None) -> int:
        cnt = _active_monitor_count() if mon_count is None else max(0, int(mon_count))
        vis_rows = min(3, cnt)
        if cnt <= 0:
            mon_h = self._px(20) + self._px(26) + self._px(7)
        else:
            mon_h = self._px(20) + vis_rows * self._px(31) + max(0, vis_rows - 1) * self._px(2) + self._px(5)
            if cnt > vis_rows:
                mon_h += self._px(14)
        return (
            self._px(42)
            + self._px(15)
            + len(self.TABS) * self._px(30)
            + self._px(12)
            + mon_h
            + self._px(10)
            + self._px(14)
            + 5 * self._px(32)
            + self._px(10)
            + self._px(65)
            + self._px(8)
        )

    def _menu_max_height(self) -> int:
        sw, sh = self.overlay._screen_size()
        _wa_l, wa_t, _wa_r, wa_b = _get_work_area(sw, sh)
        if self.overlay.top < sh * 0.4:
            below_y = self.overlay.top + HEIGHT + 6
            return max(360, (wa_b - 8) - below_y)
        return max(360, (wa_b - wa_t) - 24)

    def _sync_menu_height(self, mon_count: int) -> None:
        """Adjust Stage 1 Side Menu height smoothly when active monitor count changes."""
        if self._closing or self._view_mode != "menu" or not self.is_alive():
            return
        if getattr(self.overlay, "_genie_mode", None) is not None:
            return
        max_h = self._menu_max_height()
        need_h = self._measure_sidebar_height(mon_count)
        target_h = min(max_h, max(need_h + 2, self._px(506)))
        if abs(target_h - self.win_h) < 2:
            return
        self.win_h = target_h
        self._recalc_interior()
        try:
            self._side_canvas.configure(width=self.cur_side_w, height=self.win_h - 2)
            px, py = self._compute_position()
            self.win.geometry(f"{self.win_w}x{self.win_h}+{px}+{py}")
        except Exception:
            pass

    def _action_stop_monitor(self, monitor_id: str) -> None:
        mm = _get_monitor_manager()
        if mm is not None and hasattr(mm, "stop_rule"):
            try:
                mm.stop_rule(monitor_id=str(monitor_id or "").strip())
            except Exception:
                pass
        self._hover_side = None
        self.overlay.sync_monitor_count(force_menu=True)

    def _action_stop_all_monitors(self) -> None:
        mm = _get_monitor_manager()
        if mm is not None and hasattr(mm, "stop_all"):
            try:
                mm.stop_all()
            except Exception:
                pass
        self._hover_side = None
        self._hover_top = None
        self.overlay.sync_monitor_count(force_menu=True)

    def _recalc_interior(self) -> None:
        if self._view_mode == "menu":
            self.cur_side_w = self.win_w - 2
            self.right_w = 0
            self.view_w = 0
            self.view_h = 0
            self.col_w = 0
        else:
            pad_outer = 0 if self._view_mode == "desktop" else 2
            self.cur_side_w = 0 if self._sidebar_collapsed else self.sidebar_w
            sep_w = 0 if self._sidebar_collapsed else 1
            self.right_w = max(240, (self.win_w - pad_outer) - self.cur_side_w - sep_w)
            self.view_w = max(220, self.right_w - self.sb_w - self._px(4))
            self.view_h = max(180, (self.win_h - pad_outer) - self.top_h - 1)
            self.col_w = min(self.view_w - self.content_pad * 2, self._px(780))
        self.panel_w = self.win_w
        self.panel_h = self.win_h

    def _update_metrics(self) -> None:
        sw, sh = self.overlay._screen_size()
        wa_l, wa_t, wa_r, wa_b = _get_work_area(sw, sh)
        wa_w = max(480, wa_r - wa_l)
        need_side_h = self._measure_sidebar_height()
        if self._view_mode == "menu":
            self.win_w = min(wa_w - 16, self.menu_w)
            max_h = self._menu_max_height()
            self.win_h = min(max_h, max(need_side_h + 2, self._px(506)))
        else:
            self.win_w = max(min(wa_w - 40, 680), min(wa_w - self._px(64), self._px(1040)))
            min_top = (self.overlay.top + HEIGHT + self._px(8)) if self.overlay.top < sh * 0.4 else (wa_t + self._px(12))
            titlebar_h = self._px(36)
            max_client_h = max(400, (wa_b - self._px(10)) - min_top - titlebar_h)
            self.win_h = min(max_client_h, max(need_side_h + 8, self._px(640)))
        self._recalc_interior()

    def _apply_packing(self) -> None:
        self._side_canvas.pack_forget()
        self._vsep.pack_forget()
        self._main_col.pack_forget()
        if self._view_mode == "menu":
            self._side_canvas.configure(width=self.cur_side_w, height=self.win_h - 2)
            self._side_canvas.pack(side="left", fill="both", expand=True)
        else:
            if not self._sidebar_collapsed:
                self._side_canvas.configure(width=self.cur_side_w, height=self.win_h)
                self._side_canvas.pack(side="left", fill="y")
                self._vsep.pack(side="left", fill="y")
            self._top_canvas.configure(width=self.right_w, height=self.top_h)
            self._sb_canvas.configure(width=self.sb_w, height=self.view_h)
            self._view_canvas.configure(width=self.view_w, height=self.view_h)
            self._main_col.pack(side="left", fill="both", expand=True)

    def _compute_position(self) -> tuple[int, int]:
        sw, sh = self.overlay._screen_size()
        wa_l, wa_t, wa_r, wa_b = _get_work_area(sw, sh)
        if self._view_mode == "desktop":
            outer_h = self.win_h + self._px(34)
            x = max(wa_l + 12, min(max(wa_l + 12, wa_r - self.win_w - 24), wa_l + ((wa_r - wa_l) - self.win_w) // 2))
            min_y = (self.overlay.top + HEIGHT + self._px(8)) if self.overlay.top < sh * 0.4 else (wa_t + self._px(12))
            avail_h = max(outer_h, (wa_b - self._px(8)) - min_y)
            y = min_y + max(0, (avail_h - outer_h) // 2)
            return x, y
        center_x = self.overlay.mascot_x + WIDTH // 2
        x = max(wa_l + 12, min(max(wa_l + 12, wa_r - self.win_w - 12), center_x - self.win_w // 2))
        below_y = self.overlay.top + HEIGHT + 6
        if below_y + self.win_h > wa_b - 8 and (self.overlay.top - self.win_h - 6) >= wa_t + 4:
            y = self.overlay.top - self.win_h - 6
        else:
            y = min(max(wa_t + 4, wa_b - self.win_h - 8), below_y)
        return x, y

    def _build_shell(self, start_hidden: bool = False) -> None:
        is_desktop = (self._view_mode == "desktop")
        root = self.overlay.root
        win = self.win = tk.Toplevel(root)
        win.withdraw()
        win.title("Jarvis-Beta Menu")
        win.overrideredirect(not is_desktop)
        win.attributes("-topmost", not is_desktop)
        win.attributes("-alpha", 0.0 if start_hidden else 1.0)

        if is_desktop:
            win.configure(bg="#212121")
            win.resizable(True, True)
            win.minsize(max(620, self._px(720)), max(440, self._px(480)))
        else:
            win.configure(bg="#2e2e32")

        px_x, px_y = self._compute_position()
        win.geometry(f"{self.win_w}x{self.win_h}+{px_x}+{px_y}")

        self._shell = tk.Frame(win, bg="#171717")
        self._shell.pack(fill="both", expand=True, padx=0 if is_desktop else 1, pady=0 if is_desktop else 1)

        self._side_canvas = tk.Canvas(
            self._shell,
            width=self.cur_side_w,
            height=self.win_h if is_desktop else (self.win_h - 2),
            bg="#171717",
            highlightthickness=0,
            bd=0,
            cursor="arrow",
        )
        self._side_img_id = self._side_canvas.create_image(0, 0, anchor="nw")
        self._side_canvas.bind("<Motion>", self._on_side_motion)
        self._side_canvas.bind("<Leave>", lambda _e: self._set_side_hover(None))
        self._side_canvas.bind("<Button-1>", self._on_side_press)
        self._side_canvas.bind("<B1-Motion>", self._on_drag)
        self._side_canvas.bind("<ButtonRelease-1>", self._on_side_release)

        self._vsep = tk.Frame(self._shell, bg="#2a2a2e", width=1)
        self._main_col = tk.Frame(self._shell, bg="#212121")

        self._top_canvas = tk.Canvas(
            self._main_col,
            width=self.right_w,
            height=self.top_h,
            bg="#212121",
            highlightthickness=0,
            bd=0,
            cursor="arrow",
        )
        self._top_canvas.pack(fill="x")
        self._top_img_id = self._top_canvas.create_image(0, 0, anchor="nw")
        self._top_canvas.bind("<Motion>", self._on_top_motion)
        self._top_canvas.bind("<Leave>", lambda _e: self._set_top_hover(None))
        self._top_canvas.bind("<Button-1>", self._on_top_press)
        self._top_canvas.bind("<B1-Motion>", self._on_drag)
        self._top_canvas.bind("<ButtonRelease-1>", self._on_top_release)

        tk.Frame(self._main_col, bg="#2e2e32", height=1).pack(fill="x")

        scroll_wrap = tk.Frame(self._main_col, bg="#212121")
        scroll_wrap.pack(fill="both", expand=True)

        self._sb_canvas = tk.Canvas(
            scroll_wrap,
            width=self.sb_w,
            height=self.view_h,
            bg="#212121",
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._sb_canvas.pack(side="right", fill="y", padx=(0, self._px(4)))
        self._sb_img_id = self._sb_canvas.create_image(0, 0, anchor="nw")
        self._sb_canvas.bind("<Enter>", lambda _e: self._set_sb_hover(True))
        self._sb_canvas.bind("<Leave>", lambda _e: self._set_sb_hover(False))
        self._sb_canvas.bind("<Button-1>", self._on_sb_press)
        self._sb_canvas.bind("<B1-Motion>", self._on_sb_drag)
        self._sb_canvas.bind("<ButtonRelease-1>", self._on_sb_release)

        self._view_canvas = tk.Canvas(
            scroll_wrap,
            width=self.view_w,
            height=self.view_h,
            bg="#212121",
            highlightthickness=0,
            bd=0,
            yscrollincrement=1,
        )
        self._view_canvas.pack(side="left", fill="both", expand=True)
        self._tab_img_id = self._view_canvas.create_image(0, 0, anchor="nw")
        self._view_hov_id = self._view_canvas.create_image(0, 0, anchor="nw")
        self._view_canvas.bind("<Motion>", self._on_view_motion)
        self._view_canvas.bind("<Leave>", lambda _e: self._set_view_hover(None))
        self._view_canvas.bind("<Button-1>", self._on_view_click)

        def _nav_scroll(action):
            try:
                if self._prompt_text is not None and self.win is not None and self.win.focus_get() is self._prompt_text:
                    return
            except Exception:
                pass
            if self._view_mode == "desktop":
                action()

        win.bind("<Escape>", lambda _e: self.overlay.close_menu())
        win.bind("<Up>", lambda _e: _nav_scroll(lambda: self.scroll_by(-self._px(54))))
        win.bind("<Down>", lambda _e: _nav_scroll(lambda: self.scroll_by(self._px(54))))
        win.bind("<Prior>", lambda _e: _nav_scroll(lambda: self.scroll_by(-self.view_h * 0.80)))
        win.bind("<Next>", lambda _e: _nav_scroll(lambda: self.scroll_by(self.view_h * 0.80)))
        win.bind("<Home>", lambda _e: _nav_scroll(lambda: self.scroll_to(0.0)))
        win.bind("<End>", lambda _e: _nav_scroll(lambda: self.scroll_to(self._max_scroll)))
        if is_desktop:
            win.bind("<Configure>", self._on_win_configure)
            win.bind("<F11>", lambda _e: self._toggle_fullscreen())
        win.protocol("WM_DELETE_WINDOW", self.overlay.close_menu)

        self._wheel_bind_id = win.bind_all("<MouseWheel>", self._on_mousewheel, add="+")
        win.bind("<Destroy>", self._on_destroy, add="+")

        self._last_side_key = None
        self._last_top_key = None
        self._last_sb_key = None
        self._apply_packing()
        if is_desktop:
            self.hwnd = _apply_desktop_app_chrome(win)
            self.render_tab(self.active_tab)
        else:
            self._render_sidebar(force=True)
            self.hwnd = _apply_dwm_rounded_style(win, border_bgr=0x00343030, disable_os_anim=True)

        if not start_hidden:
            self.reveal(alpha=1.0, focus=True)
        else:
            try:
                win.deiconify()
                if not is_desktop:
                    _place_hwnd_behind(self.hwnd, self.overlay.hwnd)
                win.update()
            except Exception:
                pass

    def _toggle_fullscreen(self) -> None:
        if self._closing or not self.is_alive() or self._view_mode != "desktop":
            return
        try:
            cur = bool(self.win.attributes("-fullscreen"))
            self.win.attributes("-fullscreen", not cur)
            self.win.update_idletasks()
            self.overlay._update_fullscreen_visibility(force=True)
        except Exception:
            pass

    def is_zoomed(self) -> bool:
        try:
            if not self.win or not self.win.winfo_exists():
                return False
            if self.win.state() == "zoomed" or bool(self.win.attributes("-fullscreen")):
                return True
            if os.name == "nt" and self.hwnd:
                return bool(ct.WinDLL("user32", use_last_error=True).IsZoomed(self.hwnd))
        except Exception:
            pass
        return False

    def is_minimized(self) -> bool:
        try:
            return bool(self.win and self.win.winfo_exists() and self.win.state() == "iconic")
        except Exception:
            return False

    def restore_from_taskbar(self) -> None:
        if self._closing or not self.is_alive():
            return
        try:
            self.win.deiconify()
            if self.win.state() == "iconic":
                self.win.state("normal")
            self.win.lift()
            self.win.focus_force()
            self.win.update()
            self.overlay._update_fullscreen_visibility(force=True)
        except Exception:
            pass

    def _on_win_configure(self, event) -> None:
        if self._closing or self._swapping_win or self._view_mode != "desktop" or event.widget is not self.win:
            return
        self.overlay._update_fullscreen_visibility()
        try:
            if self.win.state() == "iconic":
                return
        except Exception:
            pass
        nw, nh = int(event.width), int(event.height)
        if nw < 420 or nh < 300 or (nw == self.win_w and nh == self.win_h):
            return
        self._pending_resize = (nw, nh)
        if self._resize_after_id is None and self.win is not None:
            self._resize_after_id = self.win.after(20, self._apply_resize)

    def _apply_resize(self) -> None:
        self._resize_after_id = None
        if self._closing or self._swapping_win or self._view_mode != "desktop" or not self.is_alive():
            return
        if self._pending_resize is None:
            return
        nw, nh = self._pending_resize
        self._pending_resize = None
        if nw == self.win_w and nh == self.win_h:
            return
        self.win_w = nw
        self.win_h = nh
        self._tab_cache.clear()
        self._recalc_interior()
        self._apply_packing()
        self._render_sidebar(force=True)
        self._render_topbar(force=True)
        self.render_tab(self.active_tab, preserve_scroll=True)
        self.overlay._update_fullscreen_visibility(force=True)

    def set_view_mode(self, mode: str, tab_id: str | None = None) -> None:
        if self._closing or not self.is_alive():
            return
        if mode not in ("menu", "desktop"):
            mode = "desktop"
        valid_ids = {t[0] for t in self.TABS}
        if tab_id in valid_ids:
            self.active_tab = tab_id
        self.overlay._stop_genie(hide_window=False)

        mode_changed = (mode != self._view_mode)
        if not mode_changed:
            if tab_id in valid_ids and mode == "desktop":
                self.render_tab(tab_id)
            self.restore_from_taskbar()
            return

        if self._prompt_text is not None:
            self._sync_draft_from_widget()
            self._clear_prompt_widget()
        for attr in ("_scroll_after_id", "_resize_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None and self.win is not None:
                try:
                    self.win.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)

        old_win = self.win
        self._swapping_win = True
        try:
            if old_win is not None:
                try:
                    old_win.withdraw()
                except Exception:
                    pass
            self._view_mode = mode
            if mode == "desktop":
                self._sidebar_collapsed = False
            self._user_moved = False
            self._hover_side = None
            self._hover_top = None
            self._hover_view = None
            self._tab_cache.clear()
            self._update_metrics()
            self._build_shell(start_hidden=False)
            if old_win is not None:
                try:
                    old_win.destroy()
                except Exception:
                    pass
            self.overlay._update_fullscreen_visibility(force=True)
        finally:
            self._swapping_win = False

    def select_section(self, tab_id: str) -> None:
        if self._closing or not self.is_alive():
            return
        if self._view_mode != "desktop":
            self.set_view_mode("desktop", tab_id=tab_id)
        else:
            self.render_tab(tab_id)

    def collapse_to_menu(self) -> None:
        if self._view_mode != "menu":
            self.set_view_mode("menu")

    def toggle_sidebar(self) -> None:
        if self._closing or not self.is_alive() or self._view_mode != "desktop":
            return
        self._sidebar_collapsed = not self._sidebar_collapsed
        self._hover_side = None
        self._hover_top = None
        self._tab_cache.clear()
        self._recalc_interior()

        hwnd = getattr(self, "hwnd", None)
        set_lwa = _win32_window_anim_apis()[1] if (os.name == "nt" and hwnd) else None
        try:
            if set_lwa:
                set_lwa(hwnd, 0, 0, 2)
            self._apply_packing()
            if not self._sidebar_collapsed:
                self._render_sidebar(force=True)
            self._render_topbar(force=True)
            self.render_tab(self.active_tab, preserve_scroll=True)
            self.win.update_idletasks()
            if set_lwa:
                set_lwa(hwnd, 0, 255, 2)
            self.win.update()
        except Exception:
            pass

    def reveal(self, alpha: float = 1.0, focus: bool = True) -> None:
        if self._closing or not self.is_alive():
            return
        try:
            if not self.win.winfo_viewable():
                self.win.deiconify()
            px, py = self._compute_position()
            self.set_transform(px, py, round(max(0.0, min(1.0, alpha)) * 255))
            if self._view_mode == "desktop":
                self.win.attributes("-topmost", False)
                if os.name == "nt" and self.hwnd:
                    try:
                        ct.WinDLL("user32", use_last_error=True).SetWindowPos(self.hwnd, 0, 0, 0, 0, 0, 0x0013)  # HWND_TOP
                    except Exception:
                        pass
            else:
                self.win.attributes("-topmost", True)
            self.win.lift()
            if focus:
                self.win.focus_force()
            self.win.update()
            self.overlay._update_fullscreen_visibility(force=True)
        except Exception:
            pass

    def set_transform(self, x: int, y: int, opacity: int) -> None:
        if self._closing or not self.is_alive():
            return
        hwnd = getattr(self, "hwnd", None)
        op = max(0, min(255, int(opacity)))
        if os.name == "nt" and hwnd:
            set_pos, set_lwa = _win32_window_anim_apis()
            if set_pos and set_lwa:
                set_pos(hwnd, 0, round(x), round(y), 0, 0, 0x0015)  # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
                set_lwa(hwnd, 0, op, 2)
                return
        try:
            self.win.geometry(f"+{round(x)}+{round(y)}")
            self.win.attributes("-alpha", op / 255.0)
        except Exception:
            pass

    def hide(self) -> None:
        if not self.is_alive():
            return
        try:
            self.win.withdraw()
        except Exception:
            pass

    def current_box(self) -> tuple[int, int, int, int]:
        try:
            if self.win and self.win.winfo_exists() and self.win.winfo_viewable():
                if os.name == "nt" and self.hwnd:
                    rc = wt.RECT()
                    if ct.WinDLL("user32", use_last_error=True).GetWindowRect(self.hwnd, ct.byref(rc)):
                        return rc.left, rc.top, max(1, rc.right - rc.left), max(1, rc.bottom - rc.top)
                return self.win.winfo_x(), self.win.winfo_y(), self.win_w, self.win_h
        except Exception:
            pass
        px, py = self._compute_position()
        return px, py, self.win_w, self.win_h

    def capture_composite(self) -> Image.Image:
        """Assemble full crisp rounded RGBA composite of the active Side Menu or Desktop View."""
        comp = Image.new("RGBA", (self.win_w, self.win_h), _CG_RGBA["bg_sidebar"])
        d = ImageDraw.Draw(comp)
        if self._view_mode == "menu":
            d.rectangle((0, 0, self.win_w - 1, self.win_h - 1), outline=_CG_RGBA["shell_border"], width=1)
            if self._side_pil is not None:
                comp.alpha_composite(self._side_pil, (1, 1))
            mask = Image.new("L", (self.win_w, self.win_h), 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, self.win_w - 1, self.win_h - 1), self._px(10), fill=255)
            comp.putalpha(mask)
            return comp

        rx = 0
        if not self._sidebar_collapsed:
            if self._side_pil is not None:
                comp.alpha_composite(self._side_pil, (0, 0))
            div_x = self.cur_side_w
            d.line((div_x, 0, div_x, self.win_h - 1), fill=(44, 44, 48, 255), width=1)
            rx = div_x + 1
        d.rectangle((rx, 0, self.win_w - 1, self.win_h - 1), fill=_CG_RGBA["bg_main"])
        if self._top_pil is not None:
            comp.alpha_composite(self._top_pil, (rx, 0))
        tdiv_y = self.top_h
        d.line((rx, tdiv_y, self.win_w - 1, tdiv_y), fill=(46, 46, 50, 255), width=1)
        vy = tdiv_y + 1
        if self._view_pil is not None:
            sy0 = max(0, min(max(0, self._view_pil.height - self.view_h), round(self._scroll_y)))
            vis = self._view_pil.crop((0, sy0, self.view_w, min(self._view_pil.height, sy0 + self.view_h))).convert("RGBA")
            comp.alpha_composite(vis, (rx, vy))
        metrics = self._scrollbar_metrics()
        if metrics is not None and self._sb_thumb_pil is not None:
            ty, _ = metrics
            sx = self.win_w - self._px(4) - self.sb_w
            comp.alpha_composite(self._sb_thumb_pil, (sx, vy + ty))
        return comp

    def sync_position(self) -> None:
        if self._closing or not self.is_alive() or self._drag_origin is not None:
            return
        if self._user_moved or self._view_mode == "desktop":
            return
        x, y = self._compute_position()
        try:
            self.win.geometry(f"+{x}+{y}")
        except Exception:
            pass

    def is_alive(self) -> bool:
        try:
            return bool(self.win and self.win.winfo_exists())
        except Exception:
            return False

    def destroy(self) -> None:
        self._closing = True
        for attr in ("_scroll_after_id", "_resize_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None and self.win is not None:
                try:
                    self.win.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        try:
            if getattr(self, "_wheel_bind_id", None) and self.win:
                self.win.unbind_all("<MouseWheel>")
        except Exception:
            pass
        try:
            if self.win and self.win.winfo_exists():
                self.win.destroy()
        except Exception:
            pass
        if not self.overlay.closing:
            try:
                self.overlay.root.after(15, lambda: self.overlay._update_fullscreen_visibility(force=True))
            except Exception:
                pass

    def _on_destroy(self, event) -> None:
        if not self._swapping_win and event.widget is self.win:
            self._closing = True
            self._tab_cache.clear()
            try:
                self.win.unbind_all("<MouseWheel>")
            except Exception:
                pass

    def _runtime_status_info(self) -> tuple[str, tuple[int, int, int]]:
        sess = self.overlay.session
        raw_state = ("Stopping" if sess.stop.is_set() else (sess.state or "Standby")) if sess else "Standby"
        st_display = "Mic muted" if (self.overlay.mic_muted and raw_state in ("Listening", "Standby")) else raw_state
        net_warn = self.overlay._cap_text if (self.overlay._cap_persist and self.overlay._cap_text) else ""
        if net_warn:
            return f"{st_display}  •  {net_warn}", (251, 191, 36)
        if self.overlay.mic_muted:
            return f"{st_display}  •  {'Live' if self.overlay.live else 'On demand'}", (251, 191, 36)
        if raw_state in ("Standby", "Stopping"):
            return f"{st_display}  •  {'Live' if self.overlay.live else 'On demand'}", (162, 162, 172)
        return f"{st_display}  •  {'Live screen' if self.overlay.live else 'On demand'}", (246, 246, 248)

    # --- ChatGPT Side Menu Canvas (#171717) ---
    def _render_sidebar(self, force: bool = False) -> None:
        if self._closing or not self.is_alive():
            return
        if self._view_mode == "desktop" and self._sidebar_collapsed:
            return

        w = self.cur_side_w
        h = self.win_h if self._view_mode == "desktop" else (self.win_h - 2)
        mons = _read_active_monitors()
        mon_sig = tuple(
            (
                str(r.get("id") or ""),
                str(r.get("watch_type") or ""),
                str(r.get("target") or ""),
                str(r.get("condition") or ""),
                str(r.get("then_type") or ""),
                int(r.get("triggers_count") or 0),
                bool(r.get("once", True)),
            )
            for r in mons
        )
        self._sync_menu_height(len(mons))
        h = self.win_h if self._view_mode == "desktop" else (self.win_h - 2)
        keys_cnt = len(jarvis_config.load_gemini_keys())
        sess = self.overlay.session
        raw_state = ("Stopping" if sess.stop.is_set() else (sess.state or "Standby")) if sess else "Standby"
        gest_on = _gestures_active()
        gest_busy = bool(getattr(self.overlay, "_gestures_busy", False))
        holo_on = self.overlay.is_hologram_visible()
        key = (
            self._view_mode, self.active_tab, self.overlay.live, self.overlay.mic_muted,
            self.overlay.muted, gest_on, gest_busy, holo_on, self.overlay.fps, self.overlay.voice, raw_state,
            keys_cnt, self._hover_side, mon_sig, w, h,
        )
        if not force and key == self._last_side_key:
            return
        self._last_side_key = key

        img = Image.new("RGBA", (w, h), _CG_RGBA["bg_sidebar"])
        draw = ImageDraw.Draw(img)
        hits: list[tuple[int, int, int, int, str, object]] = []
        pad_x = self._px(12)

        top_bar_h = self._px(42)
        badge_sz = self._px(24)
        img.alpha_composite(_menu_mascot_badge(badge_sz), (pad_x, (top_bar_h - badge_sz) // 2))
        title_x = pad_x + badge_sz + self._px(10)
        _, th = _draw_ui_text(img, (title_x, self._px(4)), "Jarvis-Beta", self._px(13.5), _CG_RGB["fg_main"], weight=700, max_width=155)
        st_txt, dot_col = self._runtime_status_info()
        dot_sz = self._px(6)
        sub_y = self._px(4) + th + self._px(1)
        img.alpha_composite(_menu_dot_img(dot_col, dot_sz), (title_x, sub_y + self._px(4)))
        short_st = st_txt.split("•")[0].strip()
        _draw_ui_text(img, (title_x + dot_sz + self._px(6), sub_y), short_st, self.f_micro, _CG_RGB["fg_muted"], weight=400, max_width=125)

        btn_sz = self._px(26)
        bx1 = w - pad_x - btn_sz
        by1 = (top_bar_h - btn_sz) // 2
        if self._view_mode == "menu":
            hov_close = (self._hover_side == "side_close")
            if hov_close:
                _draw_rounded_card(img, (bx1, by1, bx1 + btn_sz, by1 + btn_sz), self._px(7), _CG_RGBA["bg_pill_hover"])
            ic = _cg_nav_icon("close", self._px(14), _CG_RGB["fg_main"] if hov_close else _CG_RGB["fg_sec"])
            img.alpha_composite(ic, (bx1 + (btn_sz - ic.width) // 2, by1 + (btn_sz - ic.height) // 2))
            hits.append((bx1, by1, bx1 + btn_sz, by1 + btn_sz, "side_close", self.overlay.close_menu))
        else:
            hov_col = (self._hover_side == "side_collapse")
            if hov_col:
                _draw_rounded_card(img, (bx1, by1, bx1 + btn_sz, by1 + btn_sz), self._px(7), _CG_RGBA["bg_pill_hover"])
            ic = _cg_nav_icon("sidebar", self._px(16), _CG_RGB["fg_main"] if hov_col else _CG_RGB["fg_sec"])
            img.alpha_composite(ic, (bx1 + (btn_sz - ic.width) // 2, by1 + (btn_sz - ic.height) // 2))
            hits.append((bx1, by1, bx1 + btn_sz, by1 + btn_sz, "side_collapse", self.toggle_sidebar))

        y = top_bar_h + self._px(1)
        _draw_ui_text(img, (pad_x + self._px(4), y), "MENU", self.f_micro, _CG_RGB["fg_muted"], weight=700, max_width=w - pad_x * 2)
        y += self._px(14)

        nav_h = self._px(28)
        nav_gap = self._px(2)
        nav_r = self._px(8)
        for tid, label, _sub in self.TABS:
            bid = f"nav_{tid}"
            selected = (self._view_mode == "desktop" and self.active_tab == tid)
            hovered = (self._hover_side == bid)
            if selected:
                _draw_rounded_card(img, (pad_x, y, w - pad_x, y + nav_h), nav_r, _CG_RGBA["bg_nav_active"], _CG_RGBA["border_card"])
            elif hovered:
                _draw_rounded_card(img, (pad_x, y, w - pad_x, y + nav_h), nav_r, _CG_RGBA["bg_nav_hover"])

            ic_col = _CG_RGB["fg_main"] if (selected or hovered) else _CG_RGB["fg_sec"]
            ic = _cg_nav_icon(tid, self._px(16), ic_col)
            img.alpha_composite(ic, (pad_x + self._px(10), y + (nav_h - ic.height) // 2))

            tx = pad_x + self._px(34)
            tm = _ui_text_mask(label, self.f_body, weight=600 if selected else 400, max_width=w - tx - self._px(28))
            _draw_ui_text(
                img, (tx, y + (nav_h - tm.height) // 2),
                label, self.f_body, _CG_RGB["fg_main"] if (selected or hovered) else _CG_RGB["fg_sec"],
                weight=600 if selected else 400, max_width=w - tx - self._px(28),
            )
            if self._view_mode == "menu":
                chev = _cg_nav_icon("chevron", self._px(14), _CG_RGB["fg_main"] if hovered else _CG_RGB["fg_muted"])
                img.alpha_composite(chev, (w - pad_x - chev.width - self._px(8), y + (nav_h - chev.height) // 2))
            hits.append((pad_x, y, w - pad_x, y + nav_h, bid, lambda t=tid: self.select_section(t)))
            y += nav_h + nav_gap

        y += self._px(4)
        draw.line((pad_x, y, w - pad_x, y), fill=_CG_RGBA["border_hair"], width=1)
        y += self._px(8)

        # --- Active Monitors & Quick Stop Strip (strictly pinned above Controls & Footer) ---
        foot_h = self._px(65)
        fy = h - foot_h - self._px(5)
        ctrl_reserve = self._px(14) + 5 * self._px(30) + 4 * self._px(2) + self._px(18)

        mon_hdr_y = y
        mon_lbl = f"MONITORS ({len(mons)})" if mons else "MONITORS"
        _draw_ui_text(img, (pad_x + self._px(4), mon_hdr_y), mon_lbl, self.f_micro, _CG_RGB["fg_muted"], weight=700, max_width=w - pad_x * 2 - self._px(72))
        if mons:
            sa_lbl = "Stop All"
            sa_m = _ui_text_mask(sa_lbl, self.f_micro, weight=700, max_width=80)
            sa_w = sa_m.width + self._px(14)
            sa_h = self._px(18)
            sa_x2 = w - pad_x
            sa_x1 = sa_x2 - sa_w
            sa_y1 = mon_hdr_y - self._px(2)
            hov_sa = (self._hover_side == "mon_stop_all")
            sa_fill = (239, 68, 68, 52) if hov_sa else _CG_RGBA["bg_code"]
            sa_bdr = (248, 113, 113, 195) if hov_sa else (248, 113, 113, 115)
            sa_fg = (254, 215, 215) if hov_sa else (252, 165, 165)
            _draw_rounded_card(img, (sa_x1, sa_y1, sa_x2, sa_y1 + sa_h), self._px(6), sa_fill, sa_bdr)
            _draw_ui_text(img, (sa_x1 + (sa_w - sa_m.width) // 2, sa_y1 + (sa_h - sa_m.height) // 2), sa_lbl, self.f_micro, sa_fg, weight=700, max_width=sa_w)
            hits.append((sa_x1, sa_y1, sa_x2, sa_y1 + sa_h, "mon_stop_all", self._action_stop_all_monitors))
        else:
            none_m = _ui_text_mask("0 active", self.f_micro, weight=600, max_width=80)
            _draw_ui_text(img, (w - pad_x - none_m.width - self._px(4), mon_hdr_y), "0 active", self.f_micro, _CG_RGB["fg_muted"], weight=600, max_width=80)
        y += self._px(20)

        rows_budget = max(0, (fy - ctrl_reserve - self._px(4)) - y)
        if not mons:
            empty_h = self._px(26)
            if rows_budget >= empty_h:
                _draw_rounded_card(img, (pad_x, y, w - pad_x, y + empty_h), self._px(7), _CG_RGBA["bg_code"], _CG_RGBA["border_hair"])
                dot_e = self._px(6)
                img.alpha_composite(_menu_dot_img((120, 122, 134), dot_e), (pad_x + self._px(10), y + (empty_h - dot_e) // 2))
                em = _ui_text_mask("No active watchers", self.f_micro, weight=400, max_width=w - pad_x * 2 - 28)
                _draw_ui_text(img, (pad_x + self._px(22), y + (empty_h - em.height) // 2), "No active watchers", self.f_micro, _CG_RGB["fg_muted"], weight=400, max_width=w - pad_x * 2 - 28)
                y += empty_h + self._px(7)
        else:
            m_row_h = self._px(31)
            m_gap = self._px(2)
            row_step = m_row_h + m_gap
            fit_all = max(0, (rows_budget + m_gap) // row_step)
            if len(mons) <= min(3, fit_all):
                show_n = len(mons)
            else:
                fit_with_hint = max(0, (rows_budget - self._px(14) + m_gap) // row_step)
                show_n = min(3, len(mons), fit_with_hint)
            stop_w = self._px(42)
            stop_h = self._px(19)
            mdot_sz = self._px(7)
            for idx_m, rule in enumerate(mons[:show_n]):
                mid = str(rule.get("id") or "")
                m_title, m_sub, m_rgb = _format_monitor_entry(rule)
                _draw_rounded_card(img, (pad_x, y, w - pad_x, y + m_row_h), self._px(7), _CG_RGBA["bg_code"], _CG_RGBA["border_hair"])
                img.alpha_composite(_menu_dot_img(m_rgb, mdot_sz), (pad_x + self._px(9), y + self._px(7)))
                txt_x = pad_x + self._px(22)
                txt_max_w = max(40, (w - pad_x - stop_w - self._px(12)) - txt_x)
                _draw_ui_text(img, (txt_x, y + self._px(1)), m_title, self.f_small, _CG_RGB["fg_main"], weight=600, max_width=txt_max_w)
                _draw_ui_text(img, (txt_x, y + self._px(15)), m_sub, self.f_micro, _CG_RGB["fg_muted"], weight=400, max_width=txt_max_w)

                sx2 = w - pad_x - self._px(6)
                sx1 = sx2 - stop_w
                sy1 = y + (m_row_h - stop_h) // 2
                bid_s = f"mon_stop_{mid or idx_m}"
                hov_s = (self._hover_side == bid_s)
                s_fill = (239, 68, 68, 52) if hov_s else _CG_RGBA["bg_pill"]
                s_bdr = (248, 113, 113, 195) if hov_s else _CG_RGBA["border_card"]
                s_fg = (254, 215, 215) if hov_s else _CG_RGB["fg_sec"]
                _draw_rounded_card(img, (sx1, sy1, sx2, sy1 + stop_h), self._px(6), s_fill, s_bdr)
                sm_btn = _ui_text_mask("Stop", self.f_micro, weight=700, max_width=stop_w - 4)
                _draw_ui_text(img, (sx1 + (stop_w - sm_btn.width) // 2, sy1 + (stop_h - sm_btn.height) // 2), "Stop", self.f_micro, s_fg, weight=700, max_width=stop_w - 4)
                hits.append((sx1, sy1, sx2, sy1 + stop_h, bid_s, lambda m_id=mid: self._action_stop_monitor(m_id)))
                y += row_step
            if len(mons) > show_n and (y + self._px(14)) <= (fy - ctrl_reserve - self._px(2)):
                extra_txt = f"+{len(mons) - show_n} more active — Stop All clears all"
                _draw_ui_text(img, (pad_x + self._px(6), y), extra_txt, self.f_micro, _CG_RGB["fg_muted"], weight=400, max_width=w - pad_x * 2)
                y += self._px(14)
            y += self._px(5)

        y += self._px(2)
        draw.line((pad_x, y, w - pad_x, y), fill=_CG_RGBA["border_hair"], width=1)
        y += self._px(8)

        _draw_ui_text(img, (pad_x + self._px(4), y), "CONTROLS", self.f_micro, _CG_RGB["fg_muted"], weight=700, max_width=w - pad_x * 2)
        y += self._px(14)

        sw_rows = [
            ("sw_live", "Live Screen", f"{self.overlay.fps:g} FPS" if self.overlay.live else "Off", self.overlay.live, self.overlay.toggle_live),
            ("sw_mic", "Microphone", "Muted" if self.overlay.mic_muted else "Listening", not self.overlay.mic_muted, self.overlay.toggle_mic),
            ("sw_spk", "Speaker Voice", "Muted" if self.overlay.muted else "Active", not self.overlay.muted, self.overlay.toggle_speaker),
            ("sw_gest", "Hand Gestures (Dev)", "Working..." if gest_busy else ("Webcam active (Dev)" if gest_on else "Under dev • Off"), gest_on, self.overlay.toggle_gestures),
            ("sw_holo", "Hologram View", "Orbit open" if holo_on else "Recent files orbit", holo_on, self.overlay.toggle_hologram),
        ]
        row_h = self._px(30)
        row_gap = self._px(2)
        sw_w, sw_h = self._px(32), self._px(18)
        for bid, title, sub, is_on, cb in sw_rows:
            hovered = (self._hover_side == bid)
            if hovered:
                _draw_rounded_card(img, (pad_x, y, w - pad_x, y + row_h), self._px(7), _CG_RGBA["bg_nav_hover"])
            _draw_ui_text(img, (pad_x + self._px(10), y + self._px(1)), title, self.f_small, _CG_RGB["fg_main"], weight=600, max_width=w - pad_x * 2 - sw_w - 22)
            _draw_ui_text(img, (pad_x + self._px(10), y + self._px(15)), sub, self.f_micro, _CG_RGB["fg_sec"] if is_on else _CG_RGB["fg_muted"], weight=400, max_width=w - pad_x * 2 - sw_w - 22)
            sw_img = _cg_switch_img(is_on, sw_w, sw_h)
            img.alpha_composite(sw_img, (w - pad_x - sw_w - self._px(8), y + (row_h - sw_h) // 2))
            hits.append((pad_x, y, w - pad_x, y + row_h, bid, cb))
            y += row_h + row_gap

        draw.line((pad_x, fy, w - pad_x, fy), fill=_CG_RGBA["border_hair"], width=1)
        fy += self._px(5)

        cta_h = self._px(29)
        hov_chat = (self._hover_side == "foot_chat")
        _draw_rounded_card(
            img, (pad_x, fy, w - pad_x, fy + cta_h), self._px(7),
            _CG_RGBA["bg_pill_hover"] if hov_chat else _CG_RGBA["bg_pill"],
            _CG_RGBA["border_strong"] if hov_chat else _CG_RGBA["border_card"],
        )
        ic_c = _cg_nav_icon("chat", self._px(15), _CG_RGB["fg_main"])
        img.alpha_composite(ic_c, (pad_x + self._px(11), fy + (cta_h - ic_c.height) // 2))
        talk_m = _ui_text_mask("Talk or Type", self.f_small, weight=600, max_width=w - pad_x * 2 - 42)
        _draw_ui_text(img, (pad_x + self._px(33), fy + (cta_h - talk_m.height) // 2), "Talk or Type", self.f_small, _CG_RGB["fg_main"], weight=600, max_width=w - pad_x * 2 - 42)
        hits.append((pad_x, fy, w - pad_x, fy + cta_h, "foot_chat", lambda: (self.overlay.close_menu(animate=False), self.overlay.open_chat())))
        fy += cta_h + self._px(4)

        chip_gap = self._px(5)
        chip_w = (w - pad_x * 2 - chip_gap * 2) // 3
        chip_h = self._px(26)
        foot_btns = [
            ("foot_keys", f"Keys ({keys_cnt})" if keys_cnt else "API Keys", self.overlay._open_key_setup),
            ("foot_reconn", "Reconnect", self.overlay.reconnect_session),
            ("foot_quit", "Quit", self.overlay.quit),
        ]
        for idx, (bid, lbl, cb) in enumerate(foot_btns):
            cx1 = pad_x + idx * (chip_w + chip_gap)
            cx2 = cx1 + chip_w
            hovered = (self._hover_side == bid)
            fill = _CG_RGBA["bg_pill_hover"] if hovered else _CG_RGBA["bg_code"]
            bdr = _CG_RGBA["border_strong"] if hovered else _CG_RGBA["border_hair"]
            _draw_rounded_card(img, (cx1, fy, cx2, fy + chip_h), self._px(7), fill, bdr)
            m = _ui_text_mask(lbl, self.f_micro, weight=600, max_width=chip_w - 6)
            fg = (248, 132, 132) if (bid == "foot_quit" and hovered) else (_CG_RGB["fg_main"] if hovered else _CG_RGB["fg_sec"])
            _draw_ui_text(img, (cx1 + (chip_w - m.width) // 2, fy + (chip_h - m.height) // 2), lbl, self.f_micro, fg, weight=600, max_width=chip_w - 6)
            hits.append((cx1, fy, cx2, fy + chip_h, bid, cb))

        self._side_hits = hits
        self._side_pil = img
        self._side_photo = ImageTk.PhotoImage(img)
        self._side_canvas.itemconfigure(self._side_img_id, image=self._side_photo)

    def _render_topbar(self, force: bool = False) -> None:
        if self._closing or not self.is_alive() or self._view_mode != "desktop":
            return
        w, h = self.right_w, self.top_h
        st_txt, dot_col = self._runtime_status_info()
        model_name = getattr(self.overlay.args, "model", None) or os.getenv("GEMINI_LIVE_MODEL", "gemini-4-live").strip() or "gemini-4-live"
        mon_cnt = _active_monitor_count()
        key = (self.active_tab, self._sidebar_collapsed, st_txt, model_name, mon_cnt, self._hover_top, w, h)
        if not force and key == self._last_top_key:
            return
        self._last_top_key = key

        img = Image.new("RGBA", (w, h), _CG_RGBA["bg_main"])
        hits: list[tuple[int, int, int, int, str, object]] = []
        pad_x = self._px(18)
        x = pad_x

        if self._sidebar_collapsed:
            bsz = self._px(30)
            by = (h - bsz) // 2
            hov = (self._hover_top == "top_expand")
            if hov:
                _draw_rounded_card(img, (x, by, x + bsz, by + bsz), self._px(7), _CG_RGBA["bg_pill"])
            ic = _cg_nav_icon("sidebar", self._px(16), _CG_RGB["fg_main"] if hov else _CG_RGB["fg_sec"])
            img.alpha_composite(ic, (x + (bsz - ic.width) // 2, by + (bsz - ic.height) // 2))
            hits.append((x, by, x + bsz, by + bsz, "top_expand", self.toggle_sidebar))
            x += bsz + self._px(8)

        m_lbl = "Menu"
        tm = _ui_text_mask(m_lbl, self.f_small, weight=600, max_width=120)
        bw = self._px(14) + self._px(10) + tm.width + self._px(14)
        bh = self._px(30)
        by = (h - bh) // 2
        hov_m = (self._hover_top == "top_menu")
        _draw_rounded_card(
            img, (x, by, x + bw, by + bh), self._px(7),
            _CG_RGBA["bg_pill_hover"] if hov_m else _CG_RGBA["bg_card"],
            _CG_RGBA["border_strong"] if hov_m else _CG_RGBA["border_card"],
        )
        bic = _cg_nav_icon("back", self._px(13), _CG_RGB["fg_main"] if hov_m else _CG_RGB["fg_sec"])
        img.alpha_composite(bic, (x + self._px(8), by + (bh - bic.height) // 2))
        _draw_ui_text(img, (x + self._px(24), by + (bh - tm.height) // 2), m_lbl, self.f_small, _CG_RGB["fg_main"], weight=600, max_width=110)
        hits.append((x, by, x + bw, by + bh, "top_menu", self.collapse_to_menu))
        x += bw + self._px(12)

        tab_title = next((lbl for tid, lbl, _s in self.TABS if tid == self.active_tab), "Workspace")
        tt_m = _ui_text_mask(tab_title, self._px(14.5), weight=700, max_width=280)
        tt_w, _ = _draw_ui_text(img, (x, (h - tt_m.height) // 2), tab_title, self._px(14.5), _CG_RGB["fg_main"], weight=700, max_width=280)
        x += tt_w + self._px(10)

        mm = _ui_text_mask(model_name, self.f_micro, weight=600, max_width=170)
        mw = mm.width + self._px(14)
        mh = mm.height + self._px(8)
        my = (h - mh) // 2
        _draw_rounded_card(img, (x, my, x + mw, my + mh), self._px(6), _CG_RGBA["bg_card"], _CG_RGBA["border_card"])
        _draw_ui_text(img, (x + self._px(7), my + (mh - mm.height) // 2), model_name, self.f_micro, _CG_RGB["fg_sec"], weight=600, max_width=160)

        sm = _ui_text_mask(st_txt, self.f_micro, weight=600, max_width=270)
        dot_sz = self._px(7)
        sw_pill = self._px(12) + dot_sz + self._px(6) + sm.width + self._px(12)
        sh_pill = self._px(28)
        sx1 = w - pad_x - sw_pill
        sy1 = (h - sh_pill) // 2
        _draw_rounded_card(img, (sx1, sy1, sx1 + sw_pill, sy1 + sh_pill), sh_pill // 2, _CG_RGBA["bg_card"], _CG_RGBA["border_card"])
        img.alpha_composite(_menu_dot_img(dot_col, dot_sz), (sx1 + self._px(10), sy1 + (sh_pill - dot_sz) // 2))
        _draw_ui_text(img, (sx1 + self._px(10) + dot_sz + self._px(6), sy1 + (sh_pill - sm.height) // 2), st_txt, self.f_micro, _CG_RGB["fg_sec"], weight=600, max_width=260)

        if self._sidebar_collapsed and mon_cnt > 0:
            m_txt = f"{mon_cnt} Watcher{'s' if mon_cnt != 1 else ''} · Stop All"
            m_m = _ui_text_mask(m_txt, self.f_micro, weight=700, max_width=190)
            mw_p = self._px(10) + dot_sz + self._px(6) + m_m.width + self._px(12)
            mx2 = sx1 - self._px(8)
            mx1 = mx2 - mw_p
            if mx1 >= x + mw + self._px(8):
                hov_ms = (self._hover_top == "top_mon_stop_all")
                ms_fill = (239, 68, 68, 48) if hov_ms else _CG_RGBA["bg_card"]
                ms_bdr = (248, 113, 113, 190) if hov_ms else (16, 185, 129, 140)
                ms_fg = (254, 215, 215) if hov_ms else _CG_RGB["fg_main"]
                _draw_rounded_card(img, (mx1, sy1, mx2, sy1 + sh_pill), sh_pill // 2, ms_fill, ms_bdr)
                img.alpha_composite(_menu_dot_img((248, 113, 113) if hov_ms else _CG_RGB["emerald"], dot_sz), (mx1 + self._px(10), sy1 + (sh_pill - dot_sz) // 2))
                _draw_ui_text(img, (mx1 + self._px(10) + dot_sz + self._px(6), sy1 + (sh_pill - m_m.height) // 2), m_txt, self.f_micro, ms_fg, weight=700, max_width=190)
                hits.append((mx1, sy1, mx2, sy1 + sh_pill, "top_mon_stop_all", self._action_stop_all_monitors))

        self._top_hits = hits
        self._top_pil = img
        self._top_photo = ImageTk.PhotoImage(img)
        self._top_canvas.itemconfigure(self._top_img_id, image=self._top_photo)

    # --- Sidebar & Topbar Events ---
    def _hit_in_list(self, hits, x: float, y: float):
        for item in hits:
            if item[0] <= x <= item[2] and item[1] <= y <= item[3]:
                return item
        return None

    def _set_side_hover(self, bid) -> None:
        if bid != self._hover_side:
            self._hover_side = bid
            self._side_canvas.configure(cursor="hand2" if bid else "arrow")
            self._render_sidebar()

    def _on_side_motion(self, event) -> None:
        hit = self._hit_in_list(self._side_hits, event.x, event.y)
        self._set_side_hover(hit[4] if hit else None)

    def _on_side_press(self, event) -> None:
        hit = self._hit_in_list(self._side_hits, event.x, event.y)
        if hit:
            self._drag_origin = None
            hit[5]()
            return
        if event.y <= self._px(54):
            cur_x, cur_y, _, _ = self.current_box()
            self._drag_origin = (event.x_root, event.y_root, cur_x, cur_y, False)

    def _on_side_release(self, _event) -> None:
        self._drag_origin = None

    def _set_top_hover(self, bid) -> None:
        if bid != self._hover_top:
            self._hover_top = bid
            self._top_canvas.configure(cursor="hand2" if bid else "arrow")
            self._render_topbar()

    def _on_top_motion(self, event) -> None:
        hit = self._hit_in_list(self._top_hits, event.x, event.y)
        self._set_top_hover(hit[4] if hit else None)

    def _on_top_press(self, event) -> None:
        hit = self._hit_in_list(self._top_hits, event.x, event.y)
        if hit:
            self._drag_origin = None
            hit[5]()
            return
        cur_x, cur_y, _, _ = self.current_box()
        self._drag_origin = (event.x_root, event.y_root, cur_x, cur_y, False)

    def _on_drag(self, event) -> None:
        if not self._drag_origin:
            return
        sx, sy, wx, wy, moved = self._drag_origin
        dx = event.x_root - sx
        dy = event.y_root - sy
        if not moved and (abs(dx) + abs(dy)) < 4:
            return
        self._user_moved = True
        self._drag_origin = (sx, sy, wx, wy, True)
        sw, sh = self.overlay._screen_size()
        nx = max(8, min(max(8, sw - self.win_w - 8), wx + dx))
        ny = max(8, min(max(8, sh - self.win_h - 40), wy + dy))
        self.set_transform(nx, ny, 255)

    def _on_top_release(self, _event) -> None:
        self._drag_origin = None

    # --- Settings Action Helpers ---
    def _clear_prompt_widget(self) -> None:
        if self._prompt_win_id is not None:
            try:
                self._view_canvas.delete(self._prompt_win_id)
            except Exception:
                pass
            self._prompt_win_id = None
        if self._prompt_text is not None:
            try:
                self._prompt_text.destroy()
            except Exception:
                pass
            self._prompt_text = None

    def _sync_draft_from_widget(self) -> str:
        if self._prompt_text is not None:
            try:
                if self._prompt_text.winfo_exists():
                    self._draft_prompt = self._prompt_text.get("1.0", "end-1c").replace("\r\n", "\n")
            except Exception:
                pass
        return self._draft_prompt

    def _mount_prompt_widget(self, box: tuple[int, int, int, int], text_val: str) -> None:
        self._clear_prompt_widget()
        bx1, by1, bx2, by2 = box
        pad_in = self._px(10)
        tw = max(140, (bx2 - bx1) - pad_in * 2)
        th = max(60, (by2 - by1) - pad_in * 2)
        txt = tk.Text(
            self._view_canvas,
            bg="#1a1a1e",
            fg="#f6f6f8",
            insertbackground="#f6f6f8",
            selectbackground="#3a3a44",
            selectforeground="#ffffff",
            relief="flat",
            bd=0,
            highlightthickness=0,
            wrap="word",
            font=("Segoe UI Variable Text", 11),
            undo=True,
        )
        txt.insert("1.0", text_val or "")
        txt.bind("<Escape>", lambda _e: (self.overlay.close_menu(), "break")[1])
        txt.bind("<Control-s>", lambda _e: (self._action_save_prompt(reconnect=None), "break")[1])
        txt.bind("<Control-S>", lambda _e: (self._action_save_prompt(reconnect=None), "break")[1])
        txt.bind("<KeyRelease>", lambda _e: self._sync_draft_from_widget())
        txt.bind("<FocusOut>", lambda _e: self._sync_draft_from_widget())
        self._prompt_text = txt
        self._prompt_win_id = self._view_canvas.create_window(
            bx1 + pad_in, by1 + pad_in, window=txt, width=tw, height=th, anchor="nw"
        )

    def _needs_session_reconnect(self, cfg: dict[str, object]) -> bool:
        sv = str(cfg.get("voice") or "")
        sp = str(cfg.get("custom_live_prompt") or "").strip()
        cur_p = self._sync_draft_from_widget().strip()
        return (
            sv != getattr(self.overlay, "_session_voice", sv)
            or sp != getattr(self.overlay, "_session_prompt", sp)
            or cur_p != sp
        )

    def _action_save_prompt(self, reconnect: bool | None = None) -> None:
        raw_txt = self._sync_draft_from_widget().strip()
        saved = jarvis_config.save_ui_settings({"custom_live_prompt": raw_txt})
        self.overlay.custom_live_prompt = str(saved["custom_live_prompt"])
        self._draft_prompt = self.overlay.custom_live_prompt
        self.overlay.args.custom_live_prompt = self.overlay.custom_live_prompt
        should_reconn = self._needs_session_reconnect(saved) if reconnect is None else reconnect
        if should_reconn:
            self._settings_status_msg = "Saved settings & reconnecting Gemini Live..."
            self.overlay._session_voice = str(saved["voice"])
            self.overlay._session_prompt = str(saved["custom_live_prompt"])
            self.render_tab("settings", preserve_scroll=True)
            self.overlay.reconnect_session()
        else:
            self._settings_status_msg = "Settings saved ✓"
            self.render_tab("settings", preserve_scroll=True)

    def _action_clear_prompt(self) -> None:
        self._draft_prompt = ""
        saved = jarvis_config.save_ui_settings({"custom_live_prompt": ""})
        self.overlay.custom_live_prompt = ""
        self.overlay.args.custom_live_prompt = ""
        self._settings_status_msg = "Custom prompt cleared (reconnect to apply)."
        self.render_tab("settings", preserve_scroll=True)

    def _action_apply_prompt_template(self, text_val: str) -> None:
        self._draft_prompt = text_val
        self._settings_status_msg = "Applied template — click Save & Reconnect to apply live."
        self.render_tab("settings", preserve_scroll=True)

    def _action_reset_defaults(self) -> None:
        saved = jarvis_config.reset_ui_settings()
        self._draft_prompt = str(saved["custom_live_prompt"])
        self.overlay.apply_saved_settings(saved, reconnect_if_needed=False)
        self._settings_status_msg = "Restored defaults ✓"
        self.render_tab("settings", preserve_scroll=True)

    def _action_set_fps(self, target_fps: float) -> None:
        self.overlay.set_fps(round(target_fps, 2))
        self.render_tab("settings", preserve_scroll=True)

    def _action_step_fps(self, delta: float) -> None:
        cfg = jarvis_config.load_ui_settings()
        self.overlay.set_fps(round(float(cfg["fps"]) + delta, 2))
        self.render_tab("settings", preserve_scroll=True)

    def _action_set_speed(self, target_speed: float) -> None:
        self.overlay.set_spoken_speed(round(target_speed, 2))
        self.render_tab("settings", preserve_scroll=True)

    def _action_step_speed(self, delta: float) -> None:
        cfg = jarvis_config.load_ui_settings()
        self.overlay.set_spoken_speed(round(float(cfg["spoken_speed"]) + delta, 2))
        self.render_tab("settings", preserve_scroll=True)

    def _action_pick_voice(self, voice_name: str) -> None:
        self.overlay.set_voice(voice_name)
        self.render_tab("settings", preserve_scroll=True)

    def _action_pick_accent(self, accent_key: str) -> None:
        self.overlay.set_accent(accent_key)

    def _action_toggle_startup(self, key: str, new_val: bool) -> None:
        self.overlay.set_startup_flag(key, new_val)
        self.render_tab("settings", preserve_scroll=True)

    def refresh_theme(self) -> None:
        if self._closing or not self.is_alive():
            return
        self._tab_cache.clear()
        self._render_sidebar(force=True)
        if self._view_mode == "desktop":
            self._render_topbar(force=True)
            if self.active_tab in ("settings", "about"):
                self.render_tab(self.active_tab, preserve_scroll=True)
            else:
                self._prepare_scrollbar_thumbs()
                self._update_scrollbar(force=True)

    # --- Visual, High-Quality Editorial Surfaces (#212121) ---
    def _build_tab_surface(self, tab_id: str) -> tuple[Image.Image, list[tuple[int, int, int, int, str, object]]]:
        if tab_id in self._tab_cache and tab_id not in ("about", "settings"):
            return self._tab_cache[tab_id]

        w = max(240, self.view_w)
        cw = max(220, min(w - self.content_pad * 2, self.col_w))
        pad = max(self._px(14), (w - cw) // 2)
        r_card = self._px(12)
        r_pill = self._px(8)
        r_tag = self._px(6)
        inner_pad = self._px(16)
        inner_w = cw - inner_pad * 2
        ops: list = []
        hits: list[tuple[int, int, int, int, str, object]] = []
        y = self._px(24)
        self._pending_prompt_box = None
        self._pending_prompt_val = ""

        def measure(txt: str, px: int, wt: int, mw: int) -> tuple[int, int]:
            m = _ui_text_mask(txt, px, weight=wt, max_width=mw)
            return m.width, m.height

        hero_title, hero_sub = next(((lbl, sub) for tid, lbl, sub in self.TABS if tid == tab_id), ("Workspace", ""))
        _, h_t = measure(hero_title, self.f_hero, 700, cw)
        ops.append(("text", pad, y, hero_title, self.f_hero, _CG_RGB["fg_main"], 700, cw))
        y += h_t + self._px(5)
        _, h_s = measure(hero_sub, self.f_body, 400, cw)
        ops.append(("text", pad, y, hero_sub, self.f_body, _CG_RGB["fg_muted"], 400, cw))
        y += h_s + self._px(18)

        def add_section_hdr(title: str) -> None:
            nonlocal y
            _, th = measure(title, self.f_h2, 700, cw)
            ops.append(("text", pad, y, title, self.f_h2, _CG_RGB["fg_main"], 700, cw))
            y += th + self._px(10)

        def add_cta_button(bx: int, by: int, label: str, primary: bool, bid: str, cb) -> int:
            tw, th = measure(label, self.f_small, 700, 340)
            bw = tw + self._px(26)
            bh = th + self._px(13)
            fill = _CG_RGBA["btn_primary"] if primary else _CG_RGBA["bg_pill"]
            bdr = _CG_RGBA["btn_primary_bdr"] if primary else _CG_RGBA["border_strong"]
            fg = _CG_RGB["fg_dark"] if primary else _CG_RGB["fg_main"]
            ops.append(("rect", (bx, by, bx + bw, by + bh), r_pill, fill, bdr, 0))
            ops.append(("text", bx + (bw - tw) // 2, by + (bh - th) // 2, label, self.f_small, fg, 700, 340))
            hits.append((bx, by, bx + bw, by + bh, bid, cb))
            return bw

        def add_quote_chips(target_ops: list, sx: int, sy: int, max_w: int, quotes: tuple[str, ...]) -> int:
            cx_q = sx
            cy_q = sy
            row_h_q = self._px(24)
            gap_x = self._px(7)
            gap_y = self._px(6)
            for qtxt in quotes:
                qw, qh = measure(qtxt, self.f_micro, 600, max_w - self._px(20))
                pw = qw + self._px(18)
                ph = max(row_h_q, qh + self._px(8))
                if cx_q > sx and (cx_q + pw) > (sx + max_w):
                    cx_q = sx
                    cy_q += ph + gap_y
                target_ops.append(("rect", (cx_q, cy_q, cx_q + pw, cy_q + ph), self._px(6), _CG_RGBA["bg_code"], _CG_RGBA["border_card"], 0))
                target_ops.append(("text", cx_q + (pw - qw) // 2, cy_q + (ph - qh) // 2, qtxt, self.f_micro, _CG_RGB["fg_main"], 600, max_w))
                cx_q += pw + gap_x
            return (cy_q + row_h_q) - sy

        if tab_id == "how_to":
            # 1. Visual Hero Card with 3D Jarvis Mascot Orb & Live Status Legend
            cy = y
            sy = cy + inner_pad
            orb_sz = self._px(54)
            orb_im = _menu_mascot_badge(orb_sz)
            h_ops: list = [("img", (pad + inner_pad, sy + self._px(2)), orb_im)]
            tx = pad + inner_pad + orb_sz + self._px(16)
            tw_h = inner_w - orb_sz - self._px(16)
            hero_t = "Your Hands-Free Desktop Assistant"
            _, h1 = measure(hero_t, self.f_h2, 700, tw_h)
            h_ops.append(("text", tx, sy, hero_t, self.f_h2, _CG_RGB["fg_main"], 700, tw_h))
            hero_d = "Speak naturally anytime or toggle Talk / Type under the mascot. Maximizing or running full-screen apps automatically hides the mascot."
            _, h2 = measure(hero_d, self.f_small, 400, tw_h)
            h_ops.append(("text", tx, sy + h1 + self._px(4), hero_d, self.f_small, _CG_RGB["fg_sec"], 400, tw_h))

            ly = sy + h1 + self._px(4) + h2 + self._px(10)
            lx = tx
            dot_sz = self._px(8)
            for dot_rgb, lbl_s in (((246, 246, 248), "Active"), ((148, 152, 166), "Standby"), ((251, 191, 36), "Muted / Reconnect")):
                h_ops.append(("dot", (lx + dot_sz // 2, ly + self._px(7)), dot_sz * 0.5, dot_rgb))
                lw, _ = measure(lbl_s, self.f_micro, 600, 190)
                h_ops.append(("text", lx + dot_sz + self._px(6), ly, lbl_s, self.f_micro, _CG_RGB["fg_sec"], 600, 190))
                lx += dot_sz + self._px(6) + lw + self._px(16)

            h_end = max(sy + orb_sz + inner_pad, ly + self._px(16) + inner_pad)
            ops.append(("rect", (pad, cy, pad + cw, h_end), r_card, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
            ops.extend(h_ops)
            y = h_end + self._px(18)

            # 2. Visual 3-Step Quick Start with Vector Emblems + Quote Pills
            add_section_hdr("Quick Start")
            step_rows = [
                ("voice", _CG_RGB["blue"], "1. Speak or Type Commands", "Ask in English, Telugu, or Tenglish — Jarvis sees the active screen and acts cleanly.", ('"Open YouTube"', '"What is on my screen?"')),
                ("chain", _CG_RGB["teal"], "2. Chain Multi-Step Requests", "Combine apps, media playback, and typing smoothly in a single sentence.", ('"Open Spotify, play Shape of You, then Notepad"',)),
                ("shield", _CG_RGB["emerald"], "3. Smart Monitors & Instant Stop", 'Watch chats or ads in the background, or say "Stop" anytime to cancel.', ('"Reply when a friend texts"', '"Auto-click Skip Ad"', '"Stop"')),
            ]
            em_sz = self._px(38)
            for ekind, etint, sttl, sdesc, quotes in step_rows:
                cy = y
                sy = cy + inner_pad
                c_ops = [("img", (pad + inner_pad, sy), _cg_emblem_icon(ekind, em_sz, etint))]
                tx = pad + inner_pad + em_sz + self._px(14)
                tw_s = inner_w - em_sz - self._px(14)
                _, th_s = measure(sttl, self.f_title, 700, tw_s)
                c_ops.append(("text", tx, sy, sttl, self.f_title, _CG_RGB["fg_main"], 700, tw_s))
                sy_t = sy + th_s + self._px(4)
                _, dh_s = measure(sdesc, self.f_small, 400, tw_s)
                c_ops.append(("text", tx, sy_t, sdesc, self.f_small, _CG_RGB["fg_sec"], 400, tw_s))
                sy_t += dh_s + self._px(9)
                qh_s = add_quote_chips(c_ops, tx, sy_t, tw_s, quotes)
                sy_end = max(sy + em_sz, sy_t + qh_s) + inner_pad
                ops.append(("rect", (pad, cy, pad + cw, sy_end), r_card, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
                ops.extend(c_ops)
                y = sy_end + self._px(10)

            y += self._px(8)
            add_section_hdr("Mascot Bar Icons")
            cy = y
            sy = cy + inner_pad
            grid_ops = []
            col_gap = self._px(18)
            col_w_2 = (inner_w - col_gap) // 2
            ic_sz = self._px(32)
            bar_icons = [
                ("mic", _CG_RGB["blue"], "Mic", "Mute or unmute voice input"),
                ("speaker", _CG_RGB["emerald"], "Speaker", "Voice replies vs silent captions"),
                ("live", _CG_RGB["amber"], "Live Screen", "Continuous vs on-demand view"),
                ("chat", _CG_RGB["teal"], "Chat", "Toggle Talk or type text bar"),
                ("menu", _CG_RGB["violet"], "Menu", "Open Side Menu & Desktop App"),
                ("close", _CG_RGB["slate"], "Close", "Exit app (or cursor to 0, 0)"),
            ]
            for idx in range(0, len(bar_icons), 2):
                pair = bar_icons[idx : idx + 2]
                if idx > 0:
                    sy += self._px(10)
                    grid_ops.append(("line", (pad + inner_pad, sy, pad + cw - inner_pad, sy), _CG_RGBA["border_hair"]))
                    sy += self._px(10)
                row_h_2 = ic_sz
                for col_i, (ekind, etint, bname, bdesc) in enumerate(pair):
                    bx = pad + inner_pad + col_i * (col_w_2 + col_gap)
                    grid_ops.append(("img", (bx, sy), _cg_emblem_icon(ekind, ic_sz, etint)))
                    tx = bx + ic_sz + self._px(10)
                    tw_b = col_w_2 - ic_sz - self._px(10)
                    _, nh_b = measure(bname, self.f_small, 700, tw_b)
                    _, dh_b = measure(bdesc, self.f_micro, 400, tw_b)
                    grid_ops.append(("text", tx, sy + self._px(1), bname, self.f_small, _CG_RGB["fg_main"], 700, tw_b))
                    grid_ops.append(("text", tx, sy + nh_b + self._px(3), bdesc, self.f_micro, _CG_RGB["fg_sec"], 400, tw_b))
                    row_h_2 = max(row_h_2, nh_b + dh_b + self._px(5))
                sy += row_h_2
            sy += inner_pad
            ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
            ops.extend(grid_ops)
            y = sy + self._px(16)

            bw1 = add_cta_button(pad, y, "Explore Features ->", True, "cta_features", lambda: self.render_tab("features"))
            add_cta_button(pad + bw1 + self._px(10), y, "Voice & Shortcuts ->", False, "cta_commands", lambda: self.render_tab("commands"))
            y += self._px(44)

        elif tab_id == "features":
            # 2-Column Visual Bento Grid (capability cards with custom vector emblems & chips)
            gap_col = self._px(12)
            b_w = (cw - gap_col) // 2
            b_inner = b_w - inner_pad * 2
            em_sz = self._px(38)
            for idx in range(0, len(_FEATURES_BENTO), 2):
                pair = _FEATURES_BENTO[idx : idx + 2]
                # Pre-measure both cards in the row so heights match cleanly
                card_builds = []
                row_max_h = 0
                for col_i, (ekind, etint, tag, title, desc, chips) in enumerate(pair):
                    bx = pad + col_i * (b_w + gap_col)
                    cy = y
                    sy = cy + inner_pad
                    c_ops = [("img", (bx + inner_pad, sy), _cg_emblem_icon(ekind, em_sz, etint))]
                    tx = bx + inner_pad + em_sz + self._px(12)
                    tw_r = b_inner - em_sz - self._px(12)
                    _, tag_h = measure(tag, self.f_micro, 700, tw_r)
                    c_ops.append(("text", tx, sy + self._px(1), tag, self.f_micro, etint, 700, tw_r))
                    _, ttl_h = measure(title, self.f_title, 700, tw_r)
                    c_ops.append(("text", tx, sy + tag_h + self._px(2), title, self.f_title, _CG_RGB["fg_main"], 700, tw_r))
                    sy_body = max(sy + em_sz, sy + tag_h + ttl_h + self._px(4)) + self._px(10)
                    _, dh = measure(desc, self.f_small, 400, b_inner)
                    c_ops.append(("text", bx + inner_pad, sy_body, desc, self.f_small, _CG_RGB["fg_sec"], 400, b_inner))
                    sy_chips = sy_body + dh + self._px(10)
                    # Chip row along bottom of card
                    cx_c = bx + inner_pad
                    ch_h = self._px(22)
                    for ch_lbl in chips:
                        chw, chm_h = measure(ch_lbl, self.f_micro, 600, b_inner)
                        cpw = chw + self._px(14)
                        if cx_c + cpw > bx + b_w - inner_pad + 2:
                            break
                        c_ops.append(("rect", (cx_c, sy_chips, cx_c + cpw, sy_chips + ch_h), self._px(6), _CG_RGBA["bg_code"], _CG_RGBA["border_hair"], 0))
                        c_ops.append(("text", cx_c + (cpw - chw) // 2, sy_chips + (ch_h - chm_h) // 2, ch_lbl, self.f_micro, _CG_RGB["fg_sec"], 600, cpw))
                        cx_c += cpw + self._px(6)
                    need_h = (sy_chips + ch_h + inner_pad) - cy
                    row_max_h = max(row_max_h, need_h)
                    card_builds.append((bx, cy, c_ops))
                for bx, cy, c_ops in card_builds:
                    ops.append(("rect", (bx, cy, bx + b_w, cy + row_max_h), r_card, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
                    ops.extend(c_ops)
                y += row_max_h + self._px(12)

            bw1 = add_cta_button(pad, y, "Voice & Shortcuts ->", True, "cta_commands", lambda: self.render_tab("commands"))
            add_cta_button(pad + bw1 + self._px(10), y, "Open Settings ->", False, "cta_settings", lambda: self.render_tab("settings"))
            y += self._px(44)

        elif tab_id == "commands":
            # 1. Try Saying (Visual Category Icons + Phrase Pills)
            add_section_hdr("Try Saying")
            cy = y
            sy = cy + inner_pad
            c_ops = []
            ic_sz = self._px(34)
            for idx, (ekind, etint, cat, phrases) in enumerate(_VOICE_CARDS):
                if idx > 0:
                    sy += self._px(11)
                    c_ops.append(("line", (pad + inner_pad, sy, pad + cw - inner_pad, sy), _CG_RGBA["border_hair"]))
                    sy += self._px(11)
                c_ops.append(("img", (pad + inner_pad, sy), _cg_emblem_icon(ekind, ic_sz, etint)))
                tx = pad + inner_pad + ic_sz + self._px(12)
                tw_c = inner_w - ic_sz - self._px(12)
                _, ch = measure(cat, self.f_small, 700, tw_c)
                c_ops.append(("text", tx, sy, cat, self.f_small, _CG_RGB["fg_main"], 700, tw_c))
                qh = add_quote_chips(c_ops, tx, sy + ch + self._px(6), tw_c, phrases)
                sy += max(ic_sz, ch + self._px(6) + qh)
            sy += inner_pad
            ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
            ops.extend(c_ops)
            y = sy + self._px(18)

            # 2. Essential Shortcuts (Tactile 3D Keycaps!)
            add_section_hdr("Essential Shortcuts")
            for group_title, combos in _KEYCAP_SHORTCUTS:
                cy = y
                sy = cy + inner_pad
                sc_ops = []
                _, gh_t = measure(group_title, self.f_title, 700, inner_w)
                sc_ops.append(("text", pad + inner_pad, sy, group_title, self.f_title, _CG_RGB["fg_main"], 700, inner_w))
                sy += gh_t + self._px(10)

                col_gap = self._px(16)
                col_w_2 = (inner_w - col_gap) // 2
                cap_h = self._px(24)
                for idx in range(0, len(combos), 2):
                    if idx > 0:
                        sy += cap_h + self._px(9)
                    for col_i, (keys_t, desc) in enumerate(combos[idx : idx + 2]):
                        bx = pad + inner_pad + col_i * (col_w_2 + col_gap)
                        kx = bx
                        for ki, k_lbl in enumerate(keys_t):
                            if ki > 0:
                                pw, ph = measure("+", self.f_micro, 600, 20)
                                sc_ops.append(("text", kx + self._px(2), sy + (cap_h - ph) // 2, "+", self.f_micro, _CG_RGB["fg_muted"], 600, 20))
                                kx += pw + self._px(5)
                            kw, kh = measure(k_lbl, self.f_micro, 700, 80)
                            cap_w = max(self._px(24), kw + self._px(14))
                            # Tactile 3D keycap bevel card
                            sc_ops.append(("rect", (kx, sy + self._px(2), kx + cap_w, sy + cap_h + self._px(2)), self._px(5), (20, 20, 24, 255), None, 0))
                            sc_ops.append(("rect", (kx, sy, kx + cap_w, sy + cap_h), self._px(5), (46, 46, 54, 255), (84, 84, 96, 255), 0))
                            sc_ops.append(("text", kx + (cap_w - kw) // 2, sy + (cap_h - kh) // 2, k_lbl, self.f_micro, _CG_RGB["fg_main"], 700, cap_w))
                            kx += cap_w + self._px(3)
                        dw_r = max(40, (bx + col_w_2) - (kx + self._px(8)))
                        _, dh_r = measure(desc, self.f_small, 400, dw_r)
                        sc_ops.append(("text", kx + self._px(8), sy + (cap_h - dh_r) // 2, desc, self.f_small, _CG_RGB["fg_sec"], 400, dw_r))
                sy += cap_h + inner_pad
                ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
                ops.extend(sc_ops)
                y = sy + self._px(10)

        elif tab_id == "settings":
            cfg = jarvis_config.load_ui_settings()
            cur_accent = str(cfg["accent"])
            cur_fps = float(cfg["fps"])
            cur_voice = str(cfg["voice"])
            cur_speed = float(cfg["spoken_speed"])
            reconn_needed = self._needs_session_reconnect(cfg)

            # Live Status Summary Chips Row + Optional Reconnect Banner
            sum_chips = (
                f"Voice: {cur_voice}",
                f"{cur_fps:g} FPS",
                f"{cur_speed:g}x Tempo",
                f"{jarvis_config.ACCENT_PRESETS[cur_accent]['label']}",
            )
            sx_c = pad
            ch_h = self._px(26)
            for s_lbl in sum_chips:
                sw_t, sh_t = measure(s_lbl, self.f_micro, 600, 200)
                cpw = sw_t + self._px(18)
                ops.append(("rect", (sx_c, y, sx_c + cpw, y + ch_h), ch_h // 2, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
                ops.append(("text", sx_c + (cpw - sw_t) // 2, y + (ch_h - sh_t) // 2, s_lbl, self.f_micro, _CG_RGB["fg_sec"], 600, cpw))
                sx_c += cpw + self._px(8)
            y += ch_h + self._px(12)

            if self._settings_status_msg or reconn_needed:
                status_txt = (
                    self._settings_status_msg
                    or "Voice or Custom Instructions changed — click Save & Reconnect to apply live."
                )
                cy = y
                sy = cy + self._px(10)
                _, sth = measure(status_txt, self.f_small, 600, inner_w)
                h_end = sy + sth + self._px(10)
                bdr_st = (210, 165, 50, 200) if reconn_needed else _CG_RGBA["border_strong"]
                ops.append(("rect", (pad, cy, pad + cw, h_end), r_card, _CG_RGBA["bg_code"], bdr_st, 0))
                ops.append(("text", pad + inner_pad, sy, status_txt, self.f_small, _CG_RGB["fg_warn"] if reconn_needed else _CG_RGB["emerald"], 600, inner_w))
                y = h_end + self._px(14)

            # 1. Mascot Appearance Tint
            add_section_hdr("Appearance")
            cy = y
            sy = cy + inner_pad
            sv_ops = []
            acc_items = list(jarvis_config.ACCENT_PRESETS.items())
            cols = 3
            gap = self._px(8)
            pill_w = (inner_w - gap * (cols - 1)) // cols
            pill_h = self._px(36)
            dot_r = self._px(5.5)
            for idx, (akey, preset) in enumerate(acc_items):
                r_i, c_i = divmod(idx, cols)
                px1 = pad + inner_pad + c_i * (pill_w + gap)
                py1 = sy + r_i * (pill_h + self._px(8))
                selected = (akey == cur_accent)
                fill = _CG_RGBA["bg_nav_active"] if selected else _CG_RGBA["bg_code"]
                bdr = (242, 242, 246, 225) if selected else _CG_RGBA["border_hair"]
                sv_ops.append(("rect", (px1, py1, px1 + pill_w, py1 + pill_h), r_pill, fill, bdr, 0))
                sv_ops.append(("dot", (px1 + self._px(15), py1 + pill_h // 2), dot_r, preset["swatch"]))
                lbl = str(preset["label"])
                _, lh = measure(lbl, self.f_small, 700 if selected else 400, pill_w - self._px(44))
                sv_ops.append(("text", px1 + self._px(27), py1 + (pill_h - lh) // 2, lbl, self.f_small, _CG_RGB["fg_main"] if selected else _CG_RGB["fg_sec"], 700 if selected else 400, pill_w - self._px(44)))
                if selected:
                    ck_sz = self._px(18)
                    sv_ops.append(("img", (px1 + pill_w - ck_sz - self._px(8), py1 + (pill_h - ck_sz) // 2), _cg_emblem_icon("check", ck_sz, _CG_RGB["fg_main"])))
                hits.append((px1, py1, px1 + pill_w, py1 + pill_h, f"set_acc_{akey}", lambda ak=akey: self._action_pick_accent(ak)))
            rows_n = (len(acc_items) + cols - 1) // cols
            sy += rows_n * pill_h + max(0, rows_n - 1) * self._px(8) + inner_pad
            ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
            ops.extend(sv_ops)
            y = sy + self._px(16)

            # 2. Speech & Vision Tuning (Stepper + Track Bar + 1-Click Presets!)
            add_section_hdr("Speech & Vision Tuning")
            cy = y
            sy = cy + inner_pad
            tune_ops = []

            def add_tuned_block(
                row_y: int, ekind: str, etint: tuple[int, int, int],
                title: str, sub: str, val_lbl: str, frac: float,
                bid_dec: str, bid_inc: str, on_dec, on_inc,
                presets: tuple[tuple[str, float], ...], cur_val: float, bid_pfx: str, on_preset,
            ) -> int:
                ic_s = self._px(30)
                tune_ops.append(("img", (pad + inner_pad, row_y + self._px(2)), _cg_emblem_icon(ekind, ic_s, etint)))
                tx = pad + inner_pad + ic_s + self._px(12)
                _, t_h = measure(title, self.f_small, 700, inner_w - self._px(210))
                tune_ops.append(("text", tx, row_y + self._px(1), title, self.f_small, _CG_RGB["fg_main"], 700, inner_w - self._px(210)))
                tune_ops.append(("text", tx, row_y + t_h + self._px(3), sub, self.f_micro, _CG_RGB["fg_muted"], 400, inner_w - self._px(210)))

                btn_s = self._px(30)
                val_w = self._px(78)
                rx = pad + cw - inner_pad
                x_inc = rx - btn_s
                x_val = x_inc - self._px(6) - val_w
                x_dec = x_val - self._px(6) - btn_s
                by = row_y + self._px(3)
                for bx_i, glyph, bid_i, fn_i in ((x_dec, "−", bid_dec, on_dec), (x_inc, "+", bid_inc, on_inc)):
                    tune_ops.append(("rect", (bx_i, by, bx_i + btn_s, by + btn_s), r_tag, _CG_RGBA["bg_pill"], _CG_RGBA["border_strong"], 0))
                    gw, gh = measure(glyph, self.f_body, 700, btn_s)
                    tune_ops.append(("text", bx_i + (btn_s - gw) // 2, by + (btn_s - gh) // 2, glyph, self.f_body, _CG_RGB["fg_main"], 700, btn_s))
                    hits.append((bx_i, by, bx_i + btn_s, by + btn_s, bid_i, fn_i))
                tune_ops.append(("rect", (x_val, by, x_val + val_w, by + btn_s), r_tag, _CG_RGBA["bg_code"], _CG_RGBA["border_hair"], 0))
                vw, vh = measure(val_lbl, self.f_small, 700, val_w)
                tune_ops.append(("text", x_val + (val_w - vw) // 2, by + (btn_s - vh) // 2, val_lbl, self.f_small, _CG_RGB["fg_main"], 700, val_w))

                # Visual Track Bar + Quick Preset Chips
                tr_y = row_y + max(ic_s + self._px(6), btn_s + self._px(10))
                tr_h = self._px(12)
                tune_ops.append(("img", (tx, tr_y), _cg_track_img(frac, max(160, (pad + cw - inner_pad) - tx), tr_h, etint)))

                pr_y = tr_y + tr_h + self._px(9)
                pr_x = tx
                pr_h = self._px(25)
                for p_lbl, p_val in presets:
                    pw_p, ph_p = measure(p_lbl, self.f_micro, 600, 140)
                    bw_p = pw_p + self._px(18)
                    is_p = abs(cur_val - p_val) < 0.015
                    fill_p = _CG_RGBA["btn_primary"] if is_p else _CG_RGBA["bg_code"]
                    bdr_p = _CG_RGBA["btn_primary_bdr"] if is_p else _CG_RGBA["border_card"]
                    fg_p = _CG_RGB["fg_dark"] if is_p else _CG_RGB["fg_sec"]
                    tune_ops.append(("rect", (pr_x, pr_y, pr_x + bw_p, pr_y + pr_h), self._px(6), fill_p, bdr_p, 0))
                    tune_ops.append(("text", pr_x + (bw_p - pw_p) // 2, pr_y + (pr_h - ph_p) // 2, p_lbl, self.f_micro, fg_p, 600, bw_p))
                    hits.append((pr_x, pr_y, pr_x + bw_p, pr_y + pr_h, f"{bid_pfx}_{p_val}", lambda v=p_val: on_preset(v)))
                    pr_x += bw_p + self._px(8)
                return (pr_y + pr_h) - row_y

            sy += add_tuned_block(
                sy, "live", _CG_RGB["amber"],
                "Live Screen Capture (FPS)", "Higher FPS reacts faster to visual changes", f"{cur_fps:g} FPS",
                (cur_fps - 0.1) / 1.9, "set_fps_dec", "set_fps_inc",
                lambda: self._action_step_fps(-0.1), lambda: self._action_step_fps(+0.1),
                (("0.25 Eco", 0.25), ("0.5 Balanced", 0.5), ("1.0 Fast", 1.0), ("2.0 Real-Time", 2.0)),
                cur_fps, "set_fps_p", self._action_set_fps,
            ) + self._px(14)

            tune_ops.append(("line", (pad + inner_pad, sy, pad + cw - inner_pad, sy), _CG_RGBA["border_hair"]))
            sy += self._px(14)

            sy += add_tuned_block(
                sy, "speaker", _CG_RGB["emerald"],
                "Spoken Playback Speed", "Applies live without changing voice pitch", f"{cur_speed:g}x",
                (cur_speed - 0.75) / 0.75, "set_spd_dec", "set_spd_inc",
                lambda: self._action_step_speed(-0.05), lambda: self._action_step_speed(+0.05),
                (("0.85x Calm", 0.85), ("1.0x Normal", 1.0), ("1.2x Brisk", 1.2), ("1.4x Fast", 1.4)),
                cur_speed, "set_spd_p", self._action_set_speed,
            ) + inner_pad

            ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
            ops.extend(tune_ops)
            y = sy + self._px(16)

            # 3. Gemini Live Voice Cards with Wave Emblems & Active Check
            add_section_hdr("Gemini Live Voice")
            cy = y
            sy = cy + inner_pad
            v_ops = []
            v_cols = 2
            v_gap = self._px(8)
            v_w = (inner_w - v_gap) // v_cols
            v_h = self._px(50)
            v_em = self._px(28)
            for idx, (vname, vdesc) in enumerate(jarvis_config.VOICE_OPTIONS):
                r_i, c_i = divmod(idx, v_cols)
                vx1 = pad + inner_pad + c_i * (v_w + v_gap)
                vy1 = sy + r_i * (v_h + self._px(7))
                selected = (vname.lower() == cur_voice.lower())
                fill = _CG_RGBA["bg_nav_active"] if selected else _CG_RGBA["bg_code"]
                bdr = (242, 242, 246, 225) if selected else _CG_RGBA["border_hair"]
                v_ops.append(("rect", (vx1, vy1, vx1 + v_w, vy1 + v_h), r_pill, fill, bdr, 0))
                v_ops.append(("img", (vx1 + self._px(10), vy1 + (v_h - v_em) // 2), _cg_emblem_icon("wave", v_em, _CG_RGB["blue"] if selected else _CG_RGB["slate"])))
                tx_v = vx1 + self._px(10) + v_em + self._px(10)
                v_ops.append(("text", tx_v, vy1 + self._px(7), vname, self.f_small, _CG_RGB["fg_main"], 700, v_w - v_em - 44))
                v_ops.append(("text", tx_v, vy1 + self._px(26), vdesc, self.f_micro, _CG_RGB["fg_sec"] if selected else _CG_RGB["fg_muted"], 400, v_w - v_em - 44))
                if selected:
                    ck_sz = self._px(18)
                    v_ops.append(("img", (vx1 + v_w - ck_sz - self._px(10), vy1 + (v_h - ck_sz) // 2), _cg_emblem_icon("check", ck_sz, _CG_RGB["fg_main"])))
                hits.append((vx1, vy1, vx1 + v_w, vy1 + v_h, f"set_voice_{vname}", lambda vn=vname: self._action_pick_voice(vn)))
            v_rows = (len(jarvis_config.VOICE_OPTIONS) + 1) // 2
            sy += v_rows * v_h + max(0, v_rows - 1) * self._px(7) + inner_pad
            ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
            ops.extend(v_ops)
            y = sy + self._px(16)

            # 4. Startup Defaults with Category Icons
            add_section_hdr("Startup Defaults")
            cy = y
            sy = cy + inner_pad
            st_ops = []
            st_rows = [
                ("set_st_replies", "speaker", _CG_RGB["emerald"], "Start with Spoken Replies ON", "Unmutes voice audio at launch instead of silent captions", "start_replies"),
                ("set_st_mic", "mic", _CG_RGB["blue"], "Start with Mic Muted", "Launches silently with microphone muted until clicked", "start_mic_muted"),
                ("set_st_live", "live", _CG_RGB["amber"], "Start with Live Screen Vision", "Streams desktop frames continuously while active", "start_live_screen"),
            ]
            sw_w, sw_h = self._px(36), self._px(20)
            st_ic = self._px(30)
            row_h = self._px(46)
            for idx, (bid, ekind, etint, title, desc, cfg_k) in enumerate(st_rows):
                if idx > 0:
                    sy += self._px(7)
                    st_ops.append(("line", (pad + inner_pad, sy, pad + cw - inner_pad, sy), _CG_RGBA["border_hair"]))
                    sy += self._px(7)
                is_on = bool(cfg.get(cfg_k, False))
                st_ops.append(("img", (pad + inner_pad, sy + (row_h - st_ic) // 2), _cg_emblem_icon(ekind, st_ic, etint)))
                tx_s = pad + inner_pad + st_ic + self._px(12)
                st_ops.append(("text", tx_s, sy + self._px(3), title, self.f_small, _CG_RGB["fg_main"], 700, inner_w - st_ic - sw_w - 28))
                st_ops.append(("text", tx_s, sy + self._px(23), desc, self.f_micro, _CG_RGB["fg_muted"], 400, inner_w - st_ic - sw_w - 28))
                sw_im = _cg_switch_img(is_on, sw_w, sw_h)
                sx_pos = pad + cw - inner_pad - sw_w
                sy_pos = sy + (row_h - sw_h) // 2
                st_ops.append(("img", (sx_pos, sy_pos), sw_im))
                hits.append((sx_pos - self._px(8), sy, pad + cw - inner_pad, sy + row_h, bid, lambda k=cfg_k, nv=not is_on: self._action_toggle_startup(k, nv)))
                sy += row_h
            sy += inner_pad - self._px(2)
            ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
            ops.extend(st_ops)
            y = sy + self._px(16)

            # 5. Custom Instructions + Starter Chips
            add_section_hdr("Custom Gemini Live Instructions")
            cy = y
            sy = cy + inner_pad
            pr_ops = []
            hint_p = "Quick templates or custom rules added to every Gemini Live session (Ctrl+S to save):"
            _, hh_p = measure(hint_p, self.f_micro, 400, inner_w)
            pr_ops.append(("text", pad + inner_pad, sy, hint_p, self.f_micro, _CG_RGB["fg_sec"], 400, inner_w))
            sy += hh_p + self._px(8)

            tx_tpl = pad + inner_pad
            tpl_h = self._px(24)
            for ti, (t_lbl, t_val) in enumerate(_PROMPT_TEMPLATES):
                tw_p, th_p = measure(t_lbl, self.f_micro, 600, 180)
                bw_t = tw_p + self._px(16)
                pr_ops.append(("rect", (tx_tpl, sy, tx_tpl + bw_t, sy + tpl_h), self._px(6), _CG_RGBA["bg_pill"], _CG_RGBA["border_card"], 0))
                pr_ops.append(("text", tx_tpl + (bw_t - tw_p) // 2, sy + (tpl_h - th_p) // 2, t_lbl, self.f_micro, _CG_RGB["fg_sec"], 600, bw_t))
                hits.append((tx_tpl, sy, tx_tpl + bw_t, sy + tpl_h, f"set_tpl_{ti}", lambda tv=t_val: self._action_apply_prompt_template(tv)))
                tx_tpl += bw_t + self._px(8)
            sy += tpl_h + self._px(9)

            box_h = self._px(96)
            pbox = (pad + inner_pad, sy, pad + cw - inner_pad, sy + box_h)
            pr_ops.append(("rect", pbox, r_pill, _CG_RGBA["bg_code"], _CG_RGBA["border_strong"], 0))
            self._pending_prompt_box = pbox
            self._pending_prompt_val = self._draft_prompt
            sy += box_h + inner_pad
            ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
            ops.extend(pr_ops)
            y = sy + self._px(12)

            bw1 = add_cta_button(pad, y, "Save & Reconnect", True, "set_save", lambda: self._action_save_prompt(reconnect=None))
            bw2 = add_cta_button(pad + bw1 + self._px(10), y, "Clear Prompt", False, "set_clear", self._action_clear_prompt)
            add_cta_button(pad + bw1 + bw2 + self._px(20), y, "Reset Defaults", False, "set_reset", self._action_reset_defaults)
            y += self._px(44)

        elif tab_id == "about":
            keys_cnt = len(jarvis_config.load_gemini_keys())
            groq_cnt = len(jarvis_config.load_groq_keys()) if hasattr(jarvis_config, "load_groq_keys") else 0
            cfg = jarvis_config.load_ui_settings()

            # Hero Orb Badge Card
            cy = y
            sy = cy + inner_pad
            orb_s = self._px(46)
            h_ab: list = [("img", (pad + inner_pad, sy), _menu_mascot_badge(orb_s))]
            tx = pad + inner_pad + orb_s + self._px(14)
            _, th1 = measure("Jarvis-Beta Desktop", self.f_h2, 700, inner_w - orb_s - 20)
            h_ab.append(("text", tx, sy + self._px(2), "Jarvis-Beta Desktop", self.f_h2, _CG_RGB["fg_main"], 700, inner_w - orb_s - 20))
            h_ab.append(("text", tx, sy + th1 + self._px(4), "Voice, screen vision, automation & OS control", self.f_small, _CG_RGB["fg_sec"], 400, inner_w - orb_s - 20))
            sy_end = max(sy + orb_s, sy + th1 + self._px(22)) + inner_pad
            ops.append(("rect", (pad, cy, pad + cw, sy_end), r_card, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
            ops.extend(h_ab)
            y = sy_end + self._px(14)

            mcfg = jarvis_config.get_model_config() if hasattr(jarvis_config, "get_model_config") else {}
            live_m = getattr(self.overlay.args, "model", None) or mcfg.get("GEMINI_LIVE_MODEL", "gemini-4-live")
            models_summary = (
                f"Live: {live_m}  •  Planner: {mcfg.get('DESKTOP_PLANNER_MODEL', 'gemini-3.5-flash')}\n"
                f"Gemini — Fast: {mcfg.get('GEMINI_FAST_MODEL', 'gemini-3.5-flash-lite')}  •  "
                f"Decision: {mcfg.get('GEMINI_DECISION_MODEL', 'gemini-decision-2')}  •  "
                f"Embed: {mcfg.get('GEMINI_EMBEDDING_MODEL', 'gemini-embedding-001')}\n"
                f"Groq — Search: {mcfg.get('GROQ_SEARCH_MODEL', 'openai/gpt-oss-20b')}  •  "
                f"Vision: {mcfg.get('GROQ_VISION_MODEL', 'qwen/qwen3.8-27b')}  •  "
                f"Fast: {mcfg.get('GROQ_FAST_MODEL', 'llama-3.1-8b-instant')}  •  "
                f"Code: {mcfg.get('GROQ_CODE_MODEL', 'llama-3.3-70b-versatile')}  •  "
                f"Docs Groq: {mcfg.get('DOC_MAKER_GROQ_MODEL', 'openai/gpt-oss-120b,openai/gpt-oss-20b')}\n"
                f"Providers — X-Ray: {mcfg.get('SCREEN_XRAY_PROVIDER', 'auto')}  •  "
                f"Writer: {mcfg.get('SMART_WRITER_PROVIDER', 'auto')}  •  "
                f"Docs: {mcfg.get('DOC_MAKER_PROVIDER', 'auto')}  •  "
                f"Memory: {mcfg.get('MEMORY_GRAPH_PROVIDER', 'auto')}  •  "
                f"Helpers: {mcfg.get('LLM_HELPER_PROVIDER', 'gemini')}  •  "
                f"Offline Voice (Dev): {'On' if str(mcfg.get('OFFLINE_VOICE', '1')).strip() not in ('0', 'false', 'no', 'off') else 'Off'}"
            ) if mcfg else live_m
            rows = [
                ("Live Model", live_m),
                ("Models (.env)", models_summary),
                ("Active Voice & Tempo", f"{cfg['voice']}  •  {float(cfg['spoken_speed']):g}x"),
                ("Screen Vision", f"{'Enabled' if self.overlay.live else 'On demand'}  •  {self.overlay.fps:g} FPS"),
                ("API Keys Configured", f"{keys_cnt} Gemini  •  {groq_cnt} Groq key{'s' if groq_cnt != 1 else ''} ready (stored locally)"),
                ("Config Directory", str(jarvis_config.get_user_config_dir())),
            ]
            cy = y
            sy = cy + inner_pad
            ab_ops = []
            for idx, (lbl, val) in enumerate(rows):
                if idx > 0:
                    sy += self._px(10)
                    ab_ops.append(("line", (pad + inner_pad, sy, pad + cw - inner_pad, sy), _CG_RGBA["border_hair"]))
                    sy += self._px(10)
                _, lh = measure(lbl, self.f_small, 700, inner_w)
                ab_ops.append(("text", pad + inner_pad, sy, lbl, self.f_small, _CG_RGB["fg_main"], 700, inner_w))
                sy += lh + self._px(2)
                _, vh = measure(val, self.f_small, 400, inner_w)
                ab_ops.append(("text", pad + inner_pad, sy, val, self.f_small, _CG_RGB["fg_sec"], 400, inner_w))
                sy += vh
            sy += inner_pad
            ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _CG_RGBA["bg_card"], _CG_RGBA["border_card"], 0))
            ops.extend(ab_ops)
            y = sy + self._px(16)

            bw1 = add_cta_button(pad, y, "Update API Keys...", True, "cta_keys", self.overlay._open_key_setup)
            add_cta_button(pad + bw1 + self._px(10), y, "Reconnect Session", False, "cta_reconn", self.overlay.reconnect_session)
            y += self._px(44)

        total_h = max(self.view_h, y + self._px(18))
        surface = Image.new("RGBA", (w, total_h), _CG_RGBA["bg_main"])
        line_draw = ImageDraw.Draw(surface)
        for op in ops:
            if op[0] == "rect":
                _, box, rad, fill_rgba, bdr_rgba, sheen = op
                _draw_rounded_card(surface, box, rad, fill_rgba, bdr_rgba, top_sheen_a=sheen)
            elif op[0] == "line":
                _, (lx1, ly1, lx2, ly2), lcol = op
                line_draw.line((lx1, ly1, lx2, ly2), fill=lcol, width=1)
            elif op[0] == "dot":
                _, (dcx, dcy), dr, drgb = op
                dot_sz = max(4, round(dr * 2))
                dot_img = _menu_dot_img(drgb, dot_sz)
                surface.alpha_composite(dot_img, (round(dcx - dot_sz / 2), round(dcy - dot_sz / 2)))
            elif op[0] == "img":
                _, (ix, iy), pil_im = op
                surface.alpha_composite(pil_im, (ix, iy))
            else:
                _, tx, ty, txt, fpx, rgb, wt, mw = op
                _draw_ui_text(surface, (tx, ty), txt, fpx, rgb, weight=wt, max_width=mw)

        final_surface = surface.convert("RGB")
        if tab_id not in ("about", "settings"):
            self._tab_cache[tab_id] = (final_surface, hits)
        return final_surface, hits

    def render_tab(self, tab_id: str, preserve_scroll: bool = False) -> None:
        if self._closing or not self.is_alive():
            return
        if not any(t[0] == tab_id for t in self.TABS):
            tab_id = "how_to"
        if self.active_tab == "settings":
            self._sync_draft_from_widget()
        else:
            self._draft_prompt = str(jarvis_config.load_ui_settings().get("custom_live_prompt", "") or "")
        if tab_id != "settings":
            self._settings_status_msg = ""

        if self._view_mode != "desktop":
            self.set_view_mode("desktop", tab_id=tab_id)
            return

        prev_scroll = self._scroll_y if preserve_scroll else 0.0
        self.active_tab = tab_id
        self._hover_view = None
        if self._scroll_after_id is not None:
            try:
                self.win.after_cancel(self._scroll_after_id)
            except Exception:
                pass
            self._scroll_after_id = None
        self._scroll_vel = 0.0
        self._render_sidebar()
        self._render_topbar()
        surface, hits = self._build_tab_surface(tab_id)
        self._view_hits = hits
        self._total_scroll_h = float(surface.height)
        self._max_scroll = float(max(0, surface.height - self.view_h))
        clamped_y = max(0.0, min(self._max_scroll, prev_scroll))
        self._scroll_y = clamped_y
        self._scroll_target = clamped_y
        self._view_pil = surface
        self._view_photo = ImageTk.PhotoImage(surface)
        self._view_canvas.configure(scrollregion=(0, 0, self.view_w, surface.height))
        self._view_canvas.itemconfigure(self._tab_img_id, image=self._view_photo)
        if tab_id == "settings" and getattr(self, "_pending_prompt_box", None) is not None:
            self._mount_prompt_widget(self._pending_prompt_box, self._pending_prompt_val)
        else:
            self._clear_prompt_widget()
        self._view_canvas.yview_moveto((clamped_y / self._total_scroll_h) if self._total_scroll_h > 0 else 0.0)
        self._view_canvas.itemconfigure(self._view_hov_id, image="")
        self._prepare_scrollbar_thumbs()
        self._update_scrollbar(force=True)

    # --- 120Hz Critically Damped Spring Smooth Scrolling ---
    def scroll_by(self, delta_px: float) -> None:
        self.scroll_to(self._scroll_target + delta_px, immediate=False)

    def scroll_to(self, target_px: float, immediate: bool = False) -> None:
        if self._closing or not self.is_alive() or self._view_mode != "desktop":
            return
        clamped = max(0.0, min(self._max_scroll, float(target_px)))
        self._scroll_target = clamped
        if immediate:
            if self._scroll_after_id is not None:
                try:
                    self.win.after_cancel(self._scroll_after_id)
                except Exception:
                    pass
                self._scroll_after_id = None
            self._scroll_vel = 0.0
            self._scroll_y = clamped
            self._apply_scroll_position()
            return
        if self._scroll_after_id is None:
            self._last_scroll_ts = time.monotonic()
            self._scroll_after_id = self.win.after(6, self._scroll_tick)

    def _apply_scroll_position(self) -> None:
        if self._total_scroll_h > 0:
            self._view_canvas.yview_moveto(self._scroll_y / self._total_scroll_h)
        self._update_scrollbar()

    def _scroll_tick(self) -> None:
        self._scroll_after_id = None
        if self._closing or not self.is_alive() or self._view_mode != "desktop":
            return
        now = time.monotonic()
        dt = min(0.032, max(0.004, now - self._last_scroll_ts))
        self._last_scroll_ts = now
        diff = self._scroll_target - self._scroll_y
        if abs(diff) < 0.25 and abs(self._scroll_vel) < 3.0:
            self._scroll_y = self._scroll_target
            self._scroll_vel = 0.0
            self._apply_scroll_position()
            return
        omega = 16.0
        sdt = dt * 0.5
        for _ in range(2):
            acc = omega * omega * (self._scroll_target - self._scroll_y) - 2.0 * omega * self._scroll_vel
            self._scroll_vel += acc * sdt
            self._scroll_y += self._scroll_vel * sdt
        self._scroll_y = max(0.0, min(self._max_scroll, self._scroll_y))
        self._apply_scroll_position()
        self._scroll_after_id = self.win.after(6, self._scroll_tick)

    def _on_mousewheel(self, event) -> None:
        if self._closing or not self.is_alive() or self._view_mode != "desktop" or self._max_scroll <= 0.0:
            return
        try:
            widget = event.widget
            if widget is None or widget.winfo_toplevel() is not self.win:
                return
            if self._prompt_text is not None and widget is self._prompt_text:
                try:
                    if self._prompt_text.yview() != (0.0, 1.0):
                        return
                except Exception:
                    pass
            step = -(float(event.delta) / 120.0) * self._px(58)
            self.scroll_by(step)
        except Exception:
            pass

    # --- Sleek Monochrome Pill Scrollbar ---
    def _scrollbar_metrics(self) -> tuple[int, int] | None:
        if self._max_scroll <= 0.5 or self._view_mode != "desktop":
            return None
        pad_v = self._px(6)
        track_h = max(20, self.view_h - pad_v * 2)
        frac_vis = min(1.0, self.view_h / max(1.0, self._total_scroll_h))
        thumb_h = max(self._px(28), round(track_h * frac_vis))
        pos_frac = self._scroll_y / max(1.0, self._max_scroll)
        ty = pad_v + round((track_h - thumb_h) * pos_frac)
        return ty, thumb_h

    def _prepare_scrollbar_thumbs(self) -> None:
        metrics = self._scrollbar_metrics()
        if metrics is None:
            self._sb_thumb_idle = None
            self._sb_thumb_hover = None
            self._sb_canvas.itemconfigure(self._sb_img_id, image="")
            return
        _, th = metrics
        w = self.sb_w
        pad_x = max(2, self._px(2))
        tw = max(4, w - pad_x * 2)
        r = max(2, tw // 2)
        for attr, col in (("_sb_thumb_idle", _CG_RGBA["sb_idle"]), ("_sb_thumb_hover", _CG_RGBA["sb_hover"])):
            im = Image.new("RGBA", (w, th), _CG_RGBA["bg_main"])
            _draw_rounded_card(im, (pad_x, 0, w - pad_x, th), r, col)
            if attr == "_sb_thumb_idle":
                self._sb_thumb_pil = im
            setattr(self, attr, ImageTk.PhotoImage(im))

    def _update_scrollbar(self, force: bool = False) -> None:
        if self._closing or not self.is_alive():
            return
        metrics = self._scrollbar_metrics()
        if metrics is None:
            if force or self._last_sb_key is not None:
                self._sb_canvas.itemconfigure(self._sb_img_id, image="")
                self._last_sb_key = None
            return
        ty, _ = metrics
        active = self._hover_sb or (self._sb_drag_origin is not None)
        img_obj = self._sb_thumb_hover if active else self._sb_thumb_idle
        if img_obj is not None:
            if force or (self._last_sb_key != ("img", active)):
                self._sb_canvas.itemconfigure(self._sb_img_id, image=img_obj)
                self._last_sb_key = ("img", active)
            self._sb_canvas.coords(self._sb_img_id, 0, ty)

    def _set_sb_hover(self, on: bool) -> None:
        if on != self._hover_sb:
            self._hover_sb = on
            self._update_scrollbar()

    def _on_sb_press(self, event) -> None:
        metrics = self._scrollbar_metrics()
        if metrics is None:
            return
        ty, th = metrics
        if ty <= event.y <= ty + th:
            self._sb_drag_origin = (event.y, self._scroll_y)
        else:
            self._sb_drag_origin = (ty + th * 0.5, self._scroll_y)
            self._on_sb_drag(event)
        self._update_scrollbar()

    def _on_sb_drag(self, event) -> None:
        if self._sb_drag_origin is None or self._max_scroll <= 0.0:
            return
        metrics = self._scrollbar_metrics()
        if metrics is None:
            return
        _, th = metrics
        pad_v = self._px(6)
        usable = max(1.0, (self.view_h - pad_v * 2) - th)
        sy0, start_scroll = self._sb_drag_origin
        dy = event.y - sy0
        target = start_scroll + (dy / usable) * self._max_scroll
        self.scroll_to(target, immediate=True)

    def _on_sb_release(self, _event) -> None:
        self._sb_drag_origin = None
        self._update_scrollbar()

    # --- Viewport Interactive Buttons & Controls ---
    def _set_view_hover(self, bid, box=None) -> None:
        if bid == self._hover_view:
            return
        self._hover_view = bid
        self._view_canvas.configure(cursor="hand2" if bid else "arrow")
        if bid is None or box is None:
            self._view_canvas.itemconfigure(self._view_hov_id, image="")
            return
        x1, y1, x2, y2 = box
        bw, bh = max(1, x2 - x1), max(1, y2 - y1)
        ov = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        is_primary = bid in ("cta_features", "cta_keys", "set_save", "cta_commands")
        fill = (255, 255, 255, 48) if is_primary else (255, 255, 255, 22)
        bdr = _CG_RGBA["btn_primary_bdr"] if is_primary else _CG_RGBA["border_strong"]
        _draw_rounded_card(ov, (0, 0, bw, bh), self._px(7), fill, bdr)
        self._view_hov_photo = ImageTk.PhotoImage(ov)
        self._view_canvas.itemconfigure(self._view_hov_id, image=self._view_hov_photo)
        self._view_canvas.coords(self._view_hov_id, x1, y1)

    def _on_view_motion(self, event) -> None:
        doc_y = self._view_canvas.canvasy(event.y)
        hit = self._hit_in_list(self._view_hits, event.x, doc_y)
        if hit:
            self._set_view_hover(hit[4], hit[:4])
        else:
            self._set_view_hover(None)

    def _on_view_click(self, event) -> None:
        try:
            self._view_canvas.focus_set()
        except Exception:
            pass
        doc_y = self._view_canvas.canvasy(event.y)
        hit = self._hit_in_list(self._view_hits, event.x, doc_y)
        if hit:
            hit[5]()

    def sync_live_state(self, force: bool = False) -> None:
        if self._closing or not self.is_alive():
            return
        self._render_sidebar(force=force)
        if self._view_mode == "desktop":
            self._render_topbar(force=force)


_MascotMenuPanel = _DesktopWorkspacePanel


QUICK_PILL_W = 360
QUICK_PILL_H = 44
QUICK_PAD_X = 6
QUICK_PAD_TOP = 3
QUICK_PAD_BOT = 7
QUICK_WIN_W = QUICK_PILL_W + QUICK_PAD_X * 2
QUICK_WIN_H = QUICK_PILL_H + QUICK_PAD_TOP + QUICK_PAD_BOT
_QUICK_PILL_BG = "#262629"
_QUICK_BTN_CX = QUICK_PAD_X + QUICK_PILL_W - 22  # 6.5px symmetric margin inside right curved cap
_QUICK_BTN_CY = QUICK_PAD_TOP + QUICK_PILL_H // 2
_QUICK_DOTS_X = (QUICK_PAD_X + QUICK_PILL_W - 74, QUICK_PAD_X + QUICK_PILL_W - 68, QUICK_PAD_X + QUICK_PILL_W - 62, QUICK_PAD_X + QUICK_PILL_W - 56)


def _duck_hwnds_ctx_toggle(hwnds: tuple[int, ...] | list[int] | int, duck: bool) -> bool:
    """Temporarily hide or restore HWNDs via Win32 SetWindowPos without altering keyboard focus."""
    if os.name != "nt":
        return False
    hlist = [int(hwnds)] if isinstance(hwnds, int) else [int(h) for h in (hwnds or ()) if h]
    if not hlist:
        return False
    try:
        u32 = ct.WinDLL("user32", use_last_error=True)
        set_pos, _ = _win32_window_anim_apis()
        if not set_pos:
            return False
        flags = 0x0097 if duck else 0x0057  # SWP_(HIDE|SHOW)WINDOW | SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER
        changed = False
        for hw in hlist:
            if layered_window.is_valid(hw):
                set_pos(hw, 0, 0, 0, 0, 0, flags)
                changed = True
        return changed
    except Exception:
        return False


def _duck_hwnd_ctx_toggle(hwnd: int, duck: bool, saved_ex: int | None = None) -> int | None:
    """Compatibility helper wrapping _duck_hwnds_ctx_toggle for a single HWND."""
    _duck_hwnds_ctx_toggle(hwnd, duck)
    return saved_ex


@lru_cache(maxsize=48)
def _quick_pill_1x(focused: bool, hover_zone: str | None, has_txt: bool, active_busy: bool, mic_muted: bool, accent: str = "ultramarine") -> Image.Image:
    """Render 4x-supersampled frosted-charcoal stadium 'Talk or type' pill matching the reference bar."""
    s = SCALE
    w, h = QUICK_WIN_W, QUICK_WIN_H
    hi_w, hi_h = w * s, h * s
    px1, py1 = QUICK_PAD_X, QUICK_PAD_TOP
    px2, py2 = QUICK_PAD_X + QUICK_PILL_W, QUICK_PAD_TOP + QUICK_PILL_H
    rad = QUICK_PILL_H // 2

    layer = Image.new("RGBA", (hi_w, hi_h), (0, 0, 0, 0))
    sh = Image.new("RGBA", (hi_w, hi_h), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle(
        (px1 * s, (py1 + 2) * s, px2 * s, (py2 + 2) * s),
        rad * s,
        fill=(0, 0, 0, 175),
    )
    layer.alpha_composite(sh.filter(ImageFilter.GaussianBlur(radius=2.2 * s)))

    body_rgba = (38, 38, 41, 255)
    if focused:
        ap = _get_accent_preset(accent)
        bdr_rgba = ap["accent_border"]
    elif hover_zone == "pill":
        bdr_rgba = (114, 118, 128, 105)
    else:
        bdr_rgba = (92, 95, 104, 72)

    d = ImageDraw.Draw(layer)
    d.rounded_rectangle((px1 * s, py1 * s, px2 * s, py2 * s), rad * s, fill=body_rgba, outline=bdr_rgba, width=s)

    # Subtle 1px top specular highlight curved inside pill upper lip (keeps flat middle solid #262629)
    sheen = Image.new("RGBA", (hi_w, hi_h), (0, 0, 0, 0))
    ImageDraw.Draw(sheen).rounded_rectangle(
        ((px1 + 1) * s, (py1 + 1) * s, (px2 - 1) * s, (py2 - 1) * s),
        max(s, (rad - 1) * s),
        outline=(255, 255, 255, 28 if focused else 20),
        width=s,
    )
    sh_mask = Image.new("L", (hi_w, hi_h), 0)
    ImageDraw.Draw(sh_mask).rectangle((0, 0, hi_w, (py1 + 8) * s), fill=255)
    sheen.putalpha(ImageChops.darker(sheen.getchannel("A"), sh_mask))
    layer.alpha_composite(sheen)

    # 4 crisp audio/equalizer dots (clickable Mic toggle indicator)
    dot_col = (140, 144, 154, 210) if mic_muted else ((255, 255, 255, 255) if hover_zone == "mic" else (232, 236, 244, 255))
    dw = 1.35 * s
    dh = 1.45 * s
    for dx in _QUICK_DOTS_X:
        d.rounded_rectangle((dx * s - dw, _QUICK_BTN_CY * s - dh, dx * s + dw, _QUICK_BTN_CY * s + dh), round(dw), fill=dot_col)

    # White circular right-end button (↑ Send when text typed, rounded ■ Stop otherwise)
    cx, cy = _QUICK_BTN_CX, _QUICK_BTN_CY
    if hover_zone == "action":
        c_stops = [(0.0, (255, 255, 255, 255)), (1.0, (238, 240, 246, 255))]
        rim_a = 200
    else:
        c_stops = [(0.0, (246, 247, 250, 255)), (1.0, (228, 230, 236, 255))]
        rim_a = 140
    _draw_bevel_disk(layer, cx, cy, 15.0, c_stops, top_rim_alpha=rim_a, rim_rgb=(255, 255, 255))

    fg_icon = (24, 25, 29, 255)
    if has_txt:
        lw = round(2.3 * s)
        d.line((cx * s, (cy + 5.2) * s, cx * s, (cy - 5.2) * s), fill=fg_icon, width=lw)
        d.line(((cx - 4.4) * s, (cy - 0.8) * s, cx * s, (cy - 5.4) * s, (cx + 4.4) * s, (cy - 0.8) * s), fill=fg_icon, width=lw, joint="curve")
    else:
        sq = 4.6 if active_busy else 4.5
        d.rounded_rectangle(((cx - sq) * s, (cy - sq) * s, (cx + sq) * s, (cy + sq) * s), round(2.4 * s), fill=fg_icon)

    return layer.convert("RGBa").resize((w, h), Image.Resampling.LANCZOS).convert("RGBA")


class _QuickPromptPill:
    """Compact one-way 'Talk or type' floating pill bar anchored directly below the mascot."""

    def __init__(self, overlay: "Overlay"):
        self.overlay = overlay
        self._closing = False
        self._visible = False
        self._focused = False
        self._hover_zone: str | None = None
        self._last_draw_key = None
        self._sent_history: list[str] = []
        self._hist_idx: int | None = None
        self._hist_draft: str = ""

        root = overlay.root
        px, py = overlay._quick_pill_pos()

        bg = self.bg_win = tk.Toplevel(root)
        bg.withdraw()
        bg.title("Jarvis-Beta Pill")
        bg.overrideredirect(True)
        bg.attributes("-topmost", True)
        bg.geometry(f"{QUICK_WIN_W}x{QUICK_WIN_H}+{px}+{py}")
        bg.configure(cursor="hand2")
        self.bg_hwnd = layered_window.enable(bg, click_through=False)

        ew = self.entry_win = tk.Toplevel(bg)
        ew.withdraw()
        ew.title("Jarvis-Beta Input")
        ew.overrideredirect(True)
        ew.attributes("-topmost", True)
        ew.configure(bg=_QUICK_PILL_BG)
        ex, ey, ew_w, ew_h = self._entry_rect(px, py)
        ew.geometry(f"{ew_w}x{ew_h}+{ex}+{ey}")
        self.entry_hwnd = self._apply_toolwindow(ew)

        ent = self.entry = tk.Entry(
            ew,
            bg=_QUICK_PILL_BG,
            fg="#f4f6fb",
            insertbackground="#f4f6fb",
            selectbackground="#2563eb",
            selectforeground="#ffffff",
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=("Segoe UI Variable Text", 11),
        )
        ent.pack(fill="both", expand=True)

        ph = self.placeholder = tk.Label(
            ent,
            text="Talk or type",
            bg=_QUICK_PILL_BG,
            fg="#a8acb6",
            font=("Segoe UI Variable Text", 11),
            cursor="xterm",
            anchor="w",
        )
        ph.place(x=1, rely=0.5, anchor="w")
        ph.bind("<Button-1>", self._on_entry_click)
        ph.bind("<Enter>", lambda _e: self.overlay._capture_pre_chat_hwnd())

        bg.bind("<Enter>", lambda _e: self.overlay._capture_pre_chat_hwnd())
        bg.bind("<Motion>", self._on_bg_motion)
        bg.bind("<Leave>", lambda _e: self._set_hover(None))
        bg.bind("<Button-1>", self._on_bg_click)
        ew.bind("<Enter>", lambda _e: self.overlay._capture_pre_chat_hwnd())
        ent.bind("<Enter>", lambda _e: self.overlay._capture_pre_chat_hwnd())
        ent.bind("<Return>", self._on_return)
        ent.bind("<Up>", self._on_hist_up)
        ent.bind("<Down>", self._on_hist_down)
        ent.bind("<Escape>", self._on_escape)
        ent.bind("<KeyRelease>", self._on_text_change)
        ent.bind("<FocusIn>", lambda _e: self._set_focused(True))
        ent.bind("<FocusOut>", lambda _e: self._set_focused(False))
        bg.bind("<Destroy>", self._on_destroy, add="+")

        self.hwnds = (int(self.bg_hwnd or 0), int(self.entry_hwnd or 0))
        self.hwnd = self.bg_hwnd

    def _apply_toolwindow(self, win: tk.Toplevel) -> int:
        try:
            win.update_idletasks()
            if os.name == "nt":
                u32 = ct.WinDLL("user32", use_last_error=True)
                hw = int(u32.GetParent(win.winfo_id()) or win.winfo_id())
                st = u32.GetWindowLongW(hw, -20) | 0x00000080  # WS_EX_TOOLWINDOW
                u32.SetWindowLongW(hw, -20, st)
                return hw
            return int(win.winfo_id())
        except Exception:
            return 0

    def _entry_rect(self, pill_x: int, pill_y: int) -> tuple[int, int, int, int]:
        return (
            pill_x + QUICK_PAD_X + 20,
            pill_y + QUICK_PAD_TOP + (QUICK_PILL_H - 28) // 2,
            246,
            28,
        )

    def is_alive(self) -> bool:
        try:
            return (not self._closing) and bool(self.bg_win and self.bg_win.winfo_exists() and self.entry_win and self.entry_win.winfo_exists())
        except Exception:
            return False

    def is_visible(self) -> bool:
        return bool(self._visible and self.is_alive())

    def current_box(self) -> tuple[int, int, int, int]:
        px, py = self.overlay._quick_pill_pos()
        return px, py, QUICK_WIN_W, QUICK_WIN_H

    def _render_bg(self, force: bool = False) -> None:
        if self._closing or not self.is_alive() or not self._visible:
            return
        sess = self.overlay.session
        raw_state = ("Stopping" if sess.stop.is_set() else (sess.state or "Listening")) if sess else "Standby"
        busy = raw_state in ("Working", "Speaking", "Replying")
        has_txt = bool(self.entry.get().strip())
        px, py = self.overlay._quick_pill_pos()
        key = (self._focused, self._hover_zone, has_txt, busy, self.overlay.mic_muted, self.overlay.accent, px, py)
        if not force and key == self._last_draw_key:
            return
        self._last_draw_key = key
        img = _quick_pill_1x(self._focused, self._hover_zone, has_txt, busy, self.overlay.mic_muted, self.overlay.accent)
        if layered_window.is_valid(self.bg_hwnd):
            layered_window.present(self.bg_hwnd, img, px, py)

    def show(self, focus: bool = False) -> None:
        if self._closing or not self.is_alive():
            return
        px, py = self.overlay._quick_pill_pos()
        ex, ey, ew_w, ew_h = self._entry_rect(px, py)
        try:
            if not self._visible:
                self._visible = True
                if os.name == "nt":
                    set_pos, _ = _win32_window_anim_apis()
                    if not self.bg_win.winfo_viewable():
                        self.bg_win.deiconify()
                    if not self.entry_win.winfo_viewable():
                        self.entry_win.deiconify()
                    if set_pos and self.bg_hwnd and self.entry_hwnd:
                        set_pos(self.bg_hwnd, 0, px, py, QUICK_WIN_W, QUICK_WIN_H, 0x0054)  # SWP_SHOWWINDOW | SWP_NOACTIVATE | SWP_NOZORDER
                        set_pos(self.entry_hwnd, self.bg_hwnd, ex, ey, ew_w, ew_h, 0x0050)
                        _place_hwnd_behind(self.bg_hwnd, self.overlay.hwnd)
                        set_pos(self.entry_hwnd, self.bg_hwnd, ex, ey, ew_w, ew_h, 0x0050)
                        self.entry_win.lift(self.bg_win)
                else:
                    self.bg_win.deiconify()
                    self.entry_win.deiconify()
                    self.entry_win.geometry(f"{ew_w}x{ew_h}+{ex}+{ey}")
            self._render_bg(force=True)
            if focus:
                self.focus_input()
        except Exception:
            pass

    def hide(self) -> None:
        if not self._visible and not self.is_alive():
            return
        self._visible = False
        self._hover_zone = None
        if self._focused:
            self._focused = False
        try:
            if self.entry_win.winfo_exists():
                self.entry_win.withdraw()
            if self.bg_win.winfo_exists():
                self.bg_win.withdraw()
        except Exception:
            pass

    def sync_position(self) -> None:
        if self._closing or not self.is_alive() or not self._visible:
            return
        px, py = self.overlay._quick_pill_pos()
        ex, ey, ew_w, ew_h = self._entry_rect(px, py)
        self._render_bg(force=False)
        try:
            if os.name == "nt" and self.entry_hwnd:
                set_pos, _ = _win32_window_anim_apis()
                if set_pos:
                    set_pos(self.entry_hwnd, 0, ex, ey, ew_w, ew_h, 0x0014)  # SWP_NOACTIVATE | SWP_NOZORDER
                    return
            self.entry_win.geometry(f"{ew_w}x{ew_h}+{ex}+{ey}")
        except Exception:
            pass

    def focus_input(self) -> None:
        if self._closing or not self.is_alive():
            return
        if not self._visible:
            self.show(focus=False)
        self.overlay._capture_pre_chat_hwnd()
        try:
            self.entry_win.lift(self.bg_win)
            self.entry_win.focus_force()
            self.entry.focus_set()
        except Exception:
            pass

    def destroy(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._visible = False
        try:
            if self.entry_win and self.entry_win.winfo_exists():
                self.entry_win.destroy()
        except Exception:
            pass
        try:
            if self.bg_win and self.bg_win.winfo_exists():
                self.bg_win.destroy()
        except Exception:
            pass

    def _on_destroy(self, event) -> None:
        if event.widget is self.bg_win:
            self._closing = True

    def _hit_zone_xy(self, lx: float, ly: float) -> str | None:
        if not (QUICK_PAD_X <= lx <= QUICK_PAD_X + QUICK_PILL_W and QUICK_PAD_TOP <= ly <= QUICK_PAD_TOP + QUICK_PILL_H):
            return None
        if (lx - _QUICK_BTN_CX) ** 2 + (ly - _QUICK_BTN_CY) ** 2 <= 17.5 ** 2:
            return "action"
        if (_QUICK_DOTS_X[0] - 6) <= lx <= (_QUICK_DOTS_X[-1] + 6) and abs(ly - _QUICK_BTN_CY) <= 15:
            return "mic"
        return "pill"

    def _set_hover(self, zone: str | None) -> None:
        if zone != self._hover_zone:
            self._hover_zone = zone
            try:
                self.bg_win.configure(cursor="xterm" if zone == "pill" else "hand2")
            except Exception:
                pass
            self._render_bg()

    def _on_bg_motion(self, event) -> None:
        self._set_hover(self._hit_zone_xy(event.x, event.y))

    def _on_bg_click(self, event) -> None:
        zone = self._hit_zone_xy(event.x, event.y)
        if zone == "action":
            if self.entry.get().strip():
                self._submit()
            else:
                self.overlay.stop_or_interrupt()
            return
        if zone == "mic":
            self.overlay.toggle_mic()
            return
        self.focus_input()

    def _on_entry_click(self, _event=None):
        self.focus_input()
        return "break"

    def _update_placeholder(self) -> None:
        try:
            if self.entry.get():
                self.placeholder.place_forget()
            else:
                self.placeholder.place(x=1, rely=0.5, anchor="w")
        except Exception:
            pass

    def _set_focused(self, val: bool) -> None:
        if val != self._focused:
            self._focused = val
            self._render_bg()

    def _on_text_change(self, _event=None) -> None:
        self._update_placeholder()
        self._render_bg()

    def _submit(self) -> None:
        clean = " ".join(self.entry.get().split())
        if not clean:
            return
        if not self._sent_history or self._sent_history[-1] != clean:
            self._sent_history.append(clean)
            if len(self._sent_history) > 40:
                self._sent_history = self._sent_history[-40:]
        self._hist_idx = None
        self._hist_draft = ""
        self.entry.delete(0, "end")
        self._update_placeholder()
        self._focused = False
        self.overlay.send_chat_message(clean)
        self._render_bg(force=True)
        self.overlay._restore_target_focus_for_ui(force=True)

    def _on_return(self, _event=None) -> str:
        self._submit()
        return "break"

    def _on_escape(self, _event=None) -> str:
        if self.entry.get():
            self.entry.delete(0, "end")
            self._update_placeholder()
            self._render_bg()
        else:
            self._focused = False
            self._render_bg()
            self.overlay._restore_target_focus_for_ui(force=True)
        return "break"

    def _on_hist_up(self, _event=None) -> str | None:
        if not self._sent_history:
            return None
        cur = self.entry.get()
        if self._hist_idx is None:
            if cur.strip():
                return None
            self._hist_draft = cur
            self._hist_idx = len(self._sent_history) - 1
        elif self._hist_idx > 0:
            self._hist_idx -= 1
        self.entry.delete(0, "end")
        self.entry.insert(0, self._sent_history[self._hist_idx])
        self.entry.icursor("end")
        self._on_text_change()
        return "break"

    def _on_hist_down(self, _event=None) -> str | None:
        if self._hist_idx is None:
            return None
        self.entry.delete(0, "end")
        if self._hist_idx + 1 < len(self._sent_history):
            self._hist_idx += 1
            self.entry.insert(0, self._sent_history[self._hist_idx])
            self.entry.icursor("end")
        else:
            self._hist_idx = None
            if self._hist_draft:
                self.entry.insert(0, self._hist_draft)
                self.entry.icursor("end")
        self._on_text_change()
        return "break"

    def refresh_theme(self) -> None:
        self._render_bg(force=True)

    def sync_live_state(self, force: bool = False) -> None:
        self._render_bg(force=force)


def _format_file_size_short(size_bytes: int | float | None) -> str:
    n = max(0, int(size_bytes or 0))
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{max(1, round(n / 1024.0))} KB"
    return f"{n / (1024.0 * 1024.0):.1f} MB"


def _format_file_modified_short(mtime: float | None) -> str:
    if not mtime:
        return ""
    try:
        import datetime as _dt
        dt_m = _dt.datetime.fromtimestamp(float(mtime))
        today = _dt.datetime.now().date()
        if dt_m.date() == today:
            return f"Today {dt_m.strftime('%H:%M')}"
        if (today - dt_m.date()).days == 1:
            return f"Yesterday {dt_m.strftime('%H:%M')}"
        return dt_m.strftime("%b %d, %H:%M")
    except Exception:
        return ""


def _format_folder_short(folder: str) -> str:
    if not folder:
        return ""
    try:
        norm = os.path.normpath(folder)
        home = os.path.normpath(os.path.expanduser("~"))
        rel = os.path.relpath(norm, home) if norm.lower().startswith(home.lower() + os.sep) else ""
        if norm.lower() == home.lower():
            return "Home"
        if rel and not rel.startswith(".."):
            parts = [p for p in rel.split(os.sep) if p]
            if len(parts) >= 2 and parts[0].lower() == "onedrive":
                return "OneDrive · " + "/".join(parts[1:3])
            if len(parts) > 2:
                return parts[0] + "/.../" + parts[-1]
            return "/".join(parts)
        parts = [p for p in norm.replace("\\", "/").split("/") if p]
        return "/".join(parts[-2:]) if len(parts) >= 2 else (parts[0] if parts else norm)
    except Exception:
        return os.path.basename(folder) or folder


def _ext_pill_style(ext: str) -> tuple[str, tuple[int, int, int, int], tuple[int, int, int]]:
    e = str(ext or "").strip().lower()
    lbl = (e.lstrip(".").upper()[:4] or "FILE")
    if e == ".pdf":
        return lbl, (220, 38, 38, 44), (248, 113, 113)
    if e in (".doc", ".docx", ".rtf", ".odt"):
        return lbl, (37, 99, 235, 44), (96, 165, 250)
    if e in (".xls", ".xlsx", ".csv", ".ods"):
        return lbl, (16, 185, 129, 42), (52, 211, 153)
    if e in (".ppt", ".pptx", ".odp"):
        return lbl, (245, 158, 11, 44), (251, 191, 36)
    if e in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".heic", ".svg"):
        return lbl, (139, 92, 246, 44), (167, 139, 250)
    if e in (".mp4", ".mkv", ".avi", ".mov", ".webm", ".mp3", ".wav"):
        return lbl, (236, 72, 153, 42), (244, 114, 182)
    if e in (".zip", ".rar", ".7z", ".tar", ".gz"):
        return lbl, (234, 179, 8, 40), (250, 204, 21)
    return lbl, (100, 116, 139, 42), (168, 178, 192)


def _truncate_ui_text(text: str, height_px: int, weight: int, max_w: int) -> str:
    clean = " ".join(str(text or "").split())
    if not clean:
        return ""
    try:
        if os.path.exists(_SEGUIVAR_PATH) and all(ord(c) <= 0x2FFF for c in clean):
            wght = 675 if weight >= 700 else (610 if weight >= 600 else 435)
            opsz = max(8, min(36, round(height_px * 0.88)))
            f = _seguivar_font(max(8, round(height_px * 1.03)), wght, opsz)
            if f.getlength(clean) <= max_w:
                return clean
            lo, hi = 1, len(clean)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if f.getlength(clean[:mid].rstrip() + "…") <= max_w:
                    lo = mid
                else:
                    hi = mid - 1
            return clean[:lo].rstrip() + "…"
    except Exception:
        pass
    est_chars = max(8, int(max_w / max(5.5, height_px * 0.56)))
    return clean if len(clean) <= est_chars else clean[: max(4, est_chars - 1)].rstrip() + "…"


_CHOOSER_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".heic", ".tif", ".tiff"})


@lru_cache(maxsize=64)
def _chooser_doc_thumb_1x(ext: str, sz: int = 28) -> Image.Image:
    """Render a crisp 4x-supersampled dark mini document badge icon for non-image files on black chooser pills."""
    s = SCALE
    W = sz * s
    lbl, tint_bg, tint_fg = _ext_pill_style(ext)
    im = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    card_bg = (
        round(tint_fg[0] * 0.14 + 18 * 0.86),
        round(tint_fg[1] * 0.14 + 20 * 0.86),
        round(tint_fg[2] * 0.14 + 26 * 0.86),
        255,
    )
    bdr = (*tint_fg, 145)
    d.rounded_rectangle((0, 0, W - 1, W - 1), radius=max(6, round(sz * 0.25)) * s, fill=card_bg, outline=bdr, width=s)
    # Top colored ribbon bar + crisp high-contrast extension label clear of corner badge
    bar_h = max(4, round(sz * 0.18)) * s
    bar_mask = Image.new("L", (W, W), 0)
    ImageDraw.Draw(bar_mask).rounded_rectangle((0, 0, W - 1, W - 1), radius=max(6, round(sz * 0.25)) * s, fill=255)
    bar_layer = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    ImageDraw.Draw(bar_layer).rectangle((0, 0, W, bar_h), fill=(*tint_fg, 235))
    bar_layer.putalpha(ImageChops.darker(bar_layer.getchannel("A"), bar_mask))
    im.alpha_composite(bar_layer)
    small_lbl = (lbl[:3] if len(lbl) > 4 else lbl) or "FILE"
    font_h = 10 if sz >= 34 else 8
    txt_mask = _ui_text_mask(small_lbl, font_h, weight=700, max_width=sz - 2, align="center")
    fg = Image.new("RGBA", txt_mask.size, (*tint_fg, 0))
    fg.putalpha(txt_mask)
    im_1x = im.convert("RGBa").resize((sz, sz), Image.Resampling.LANCZOS).convert("RGBA")
    tx = max(1, (sz - txt_mask.width) // 2)
    ty = max(round(sz * 0.21), (sz - txt_mask.height) // 2 - 2)
    im_1x.alpha_composite(fg, (tx, ty))
    return im_1x


@lru_cache(maxsize=96)
def _load_chooser_image_thumb_1x(path: str, mtime_key: int, sz: int = 28) -> Image.Image | None:
    """Decode and round-crop a crisp image file thumbnail quickly via Pillow draft() + EXIF orientation."""
    try:
        if not path or not os.path.isfile(path):
            return None
        s = SCALE
        hi = sz * s
        with Image.open(path) as raw:
            try:
                raw.draft("RGB", (hi * 2, hi * 2))
            except Exception:
                pass
            im = ImageOps.exif_transpose(raw).convert("RGBA")
        fitted = ImageOps.fit(im, (hi, hi), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        mask = Image.new("L", (hi, hi), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, hi - 1, hi - 1), radius=max(6, round(sz * 0.25)) * s, fill=255)
        fitted.putalpha(ImageChops.darker(fitted.getchannel("A"), mask))
        ImageDraw.Draw(fitted).rounded_rectangle((0, 0, hi - 1, hi - 1), radius=max(6, round(sz * 0.25)) * s, outline=(255, 255, 255, 42), width=s)
        return fitted.convert("RGBa").resize((sz, sz), Image.Resampling.LANCZOS).convert("RGBA")
    except Exception:
        return None


def _measure_ui_text_w(text: str, height_px: int, weight: int = 600) -> int:
    clean = " ".join(str(text or "").split())
    if not clean:
        return 0
    try:
        if os.path.exists(_SEGUIVAR_PATH) and all(ord(c) <= 0x2FFF for c in clean):
            wght = 675 if weight >= 700 else (610 if weight >= 600 else 435)
            opsz = max(8, min(36, round(height_px * 0.88)))
            f = _seguivar_font(max(8, round(height_px * 1.03)), wght, opsz)
            return max(8, round(f.getlength(clean)) + 4)
    except Exception:
        pass
    try:
        m = _ui_text_mask(clean, height_px, weight=weight, max_width=800)
        return m.width
    except Exception:
        return round(len(clean) * height_px * 0.58)


@lru_cache(maxsize=64)
def _chooser_black_pill_1x(pw: int, ph: int, shadow_pad: int = 12) -> Image.Image:
    """Render & cache a single Captions-black 3D bevel pill with soft drop shadow (avoids 4x full-strip blurs)."""
    s = SCALE
    w = pw + 2 * shadow_pad
    h = ph + 2 * shadow_pad
    rad = ph // 2
    sh = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle(
        (shadow_pad * s, (shadow_pad + 3) * s, (shadow_pad + pw) * s, (shadow_pad + ph + 3) * s),
        rad * s,
        fill=(0, 0, 0, 195),
    )
    sh = sh.filter(ImageFilter.GaussianBlur(radius=3.4 * s))
    out = sh.convert("RGBa").resize((w, h), Image.Resampling.LANCZOS).convert("RGBA")

    pill_hi = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    ImageDraw.Draw(pill_hi).rounded_rectangle(
        (shadow_pad * s, shadow_pad * s, (shadow_pad + pw) * s, (shadow_pad + ph) * s),
        rad * s,
        fill=(0, 0, 0, 255),
    )
    _draw_bevel_pill(
        pill_hi,
        ((shadow_pad + 1) * s, (shadow_pad + 1) * s, (shadow_pad + pw - 1) * s, (shadow_pad + ph - 1) * s),
        max(4, (rad - 1) * s),
        stops=[(0.0, (7, 7, 9, 255)), (0.4, (1, 1, 2, 255)), (1.0, (0, 0, 0, 255))],
        top_rim_alpha=42,
        bot_rim_alpha=12,
        rim_rgb=(98, 106, 122),
        scale=s,
    )
    pill_1x = pill_hi.convert("RGBa").resize((w, h), Image.Resampling.LANCZOS).convert("RGBA")
    out.alpha_composite(pill_1x)
    return out


@lru_cache(maxsize=64)
def _chooser_hover_sheen_1x(pw: int, ph: int) -> Image.Image:
    """Subtle borderless calm lift overlay for hovered black pill (zero visual stress, 0.1ms composite)."""
    s = SCALE
    rad = max(4, (ph // 2 - 2)) * s
    hi = Image.new("RGBA", (pw * s, ph * s), (0, 0, 0, 0))
    ImageDraw.Draw(hi).rounded_rectangle(
        (2 * s, 2 * s, (pw - 2) * s, (ph - 2) * s),
        rad,
        fill=(255, 255, 255, 22),
    )
    return hi.convert("RGBa").resize((pw, ph), Image.Resampling.LANCZOS).convert("RGBA")


@lru_cache(maxsize=4)
def _chooser_close_circle_1x(cb_r: int, hovered: bool) -> Image.Image:
    """Render & cache Captions-black floating circular (x) dismiss button."""
    s = SCALE
    pad_c = cb_r + 6
    cw = pad_c * 2
    hi = Image.new("RGBA", (cw * s, cw * s), (0, 0, 0, 0))
    ImageDraw.Draw(hi).ellipse(
        ((pad_c - cb_r) * s, (pad_c - cb_r + 2) * s, (pad_c + cb_r) * s, (pad_c + cb_r + 2) * s),
        fill=(0, 0, 0, 210 if hovered else 185),
    )
    hi = hi.filter(ImageFilter.GaussianBlur(radius=3.0 * s))
    ImageDraw.Draw(hi).ellipse(
        ((pad_c - cb_r) * s, (pad_c - cb_r) * s, (pad_c + cb_r) * s, (pad_c + cb_r) * s),
        fill=(28, 30, 36, 255) if hovered else (4, 5, 8, 255),
        outline=(152, 160, 176, 195) if hovered else (96, 104, 120, 175),
        width=s,
    )
    c_1x = hi.convert("RGBa").resize((cw, cw), Image.Resampling.LANCZOS).convert("RGBA")
    xd = ImageDraw.Draw(c_1x)
    xc = (255, 255, 255, 255) if hovered else (216, 222, 234, 255)
    r_x = max(4, round(cb_r * 0.34))
    xd.line((pad_c - r_x, pad_c - r_x, pad_c + r_x, pad_c + r_x), fill=xc, width=2)
    xd.line((pad_c - r_x, pad_c + r_x, pad_c + r_x, pad_c - r_x), fill=xc, width=2)
    return c_1x


@lru_cache(maxsize=32)
def _chooser_scroll_pill_1x(first_vis: int, last_vis: int, total: int) -> Image.Image:
    """Render & cache compact scroll counter pill cleanly outside main scroll loop."""
    hint_txt = f"{first_vis}–{last_vis} of {total}  •  Scroll  •  Esc"
    hw = min(290, max(170, _measure_ui_text_w(hint_txt, 12, 600) + 28))
    im = Image.new("RGBA", (hw, 28), (0, 0, 0, 0))
    _draw_rounded_card(im, (0, 0, hw, 28), 14, (2, 2, 4, 246), (88, 96, 112, 165))
    _draw_ui_text(im, (0, 6), hint_txt, 12, (226, 230, 238), weight=600, max_width=hw, align="center", fixed_width=hw)
    return im


class _FileChooserPopup:
    """Large Captions-black floating stadium pills with cached 120Hz sub-pixel smooth scroll."""

    PILL_H = 66
    PILL_GAP = 12
    SHADOW_PAD = 12
    THUMB_SZ = 44
    MIN_PILL_W = 220
    MAX_PILL_W = 660
    MAX_VIS_ROWS = 5
    CLOSE_R = 17
    FOOTER_H = 34
    FONT_NAME_PX = 18
    FONT_FLD_PX = 14
    EDGE_FADE_PX = 14

    def __init__(self, overlay: "Overlay"):
        self.overlay = overlay
        self._closing = False
        self._visible = False
        self._shown_native = False
        self._payload: dict | None = None
        self._scroll_y = 0.0
        self._scroll_target = 0.0
        self._max_scroll = 0.0
        self._hover_zone: str | None = None
        self._hits: list[tuple[int, int, int, int, str, object]] = []
        self._last_render_key = None
        self._last_wheel_render_ts = 0.0
        self._strip_key = None
        self._strip_cache: tuple[Image.Image, np.ndarray, list[tuple[int, int, int, int, str, object]], int, int] | None = None
        self._alpha = 0.0
        self._cur_pos = (0, 0)
        self._cur_size = (1, 1)
        self._thumb_dirty = False
        self._thumb_gen = 0
        self._loaded_thumbs: dict[str, Image.Image] = {}

        win = self.win = tk.Toplevel(overlay.root)
        win.withdraw()
        win.title("Jarvis-Beta File Chooser")
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.geometry("1x1+0+0")
        win.configure(cursor="hand2")
        self.hwnd = layered_window.enable(win, click_through=False)

        win.bind("<Motion>", self._on_motion)
        win.bind("<Leave>", lambda _e: self._set_hover(None))
        win.bind("<Button-1>", self._on_click)
        win.bind("<Button-3>", lambda _e: self.overlay.dismiss_file_chooser())
        win.bind("<MouseWheel>", self._on_wheel)
        win.bind("<Escape>", lambda _e: self.overlay.dismiss_file_chooser())
        win.bind("<Destroy>", self._on_destroy, add="+")

    def is_alive(self) -> bool:
        try:
            return (not self._closing) and bool(self.win and self.win.winfo_exists())
        except Exception:
            return False

    def is_visible(self) -> bool:
        return bool(self._visible and self.is_alive())

    def _vis_count(self, total: int) -> int:
        if total <= 0:
            return 0
        sw, sh = self.overlay._screen_size()
        _wal, wa_t, _war, wa_b = _get_work_area(sw, sh)
        max_h = max(280, (wa_b - wa_t) - 160)
        max_fit = max(3, min(self.MAX_VIS_ROWS, (max_h - self.FOOTER_H) // (self.PILL_H + self.PILL_GAP)))
        return min(total, max_fit)

    def _pill_layout_spec(self, matches: list[dict]) -> dict:
        """Compute symmetric viewport metrics and generous per-pill auto widths."""
        total = len(matches)
        vis = self._vis_count(total)
        sw, _sh = self.overlay._screen_size()
        max_cap = min(self.MAX_PILL_W, max(320, sw - 96))
        step_y = self.PILL_H + self.PILL_GAP

        name_counts: dict[str, int] = {}
        for m in matches:
            nl = str(m.get("name") or "").lower()
            name_counts[nl] = name_counts.get(nl, 0) + 1

        row_specs: list[tuple[int, int, str, str]] = []
        for idx, m in enumerate(matches):
            fname = str(m.get("name") or os.path.basename(str(m.get("path") or "")) or "file")
            dup = name_counts.get(fname.lower(), 0) > 1
            fld_tag = f"  ·  {_format_folder_short(str(m.get('folder') or ''))}" if dup else ""
            raw_text_w = _measure_ui_text_w(fname, self.FONT_NAME_PX, 600)
            if fld_tag:
                raw_text_w += _measure_ui_text_w(fld_tag, self.FONT_FLD_PX, 400)
            raw_pw = 14 + self.THUMB_SZ + 14 + raw_text_w + 26
            pw = max(self.MIN_PILL_W, min(max_cap, ((raw_pw + 1) // 2) * 2))
            row_specs.append((idx, pw, fname, fld_tag))

        max_pw = max((r[1] for r in row_specs), default=self.MIN_PILL_W)
        first_pw = row_specs[0][1] if row_specs else self.MIN_PILL_W
        has_more = total > vis
        close_anchor_pw = max_pw if has_more else first_pw
        half_w = max(max_pw // 2, close_anchor_pw // 2 + 14 + self.CLOSE_R * 2 + 6) + self.SHADOW_PAD
        win_w = half_w * 2

        vis_h = vis * self.PILL_H + max(0, vis - 1) * self.PILL_GAP
        content_h = total * self.PILL_H + max(0, total - 1) * self.PILL_GAP
        max_scroll = max(0.0, float(content_h - vis_h))
        foot_h = (self.PILL_GAP + self.FOOTER_H) if has_more else 0
        win_h = max(1, 2 * self.SHADOW_PAD + vis_h + foot_h)

        return {
            "total": total,
            "vis": vis,
            "step_y": step_y,
            "win_w": win_w,
            "win_h": win_h,
            "cx_local": half_w,
            "vis_h": vis_h,
            "content_h": content_h,
            "max_scroll": max_scroll,
            "close_anchor_pw": close_anchor_pw,
            "has_more": has_more,
            "row_specs": row_specs,
        }

    def _compute_pos(self, win_w: int, win_h: int) -> tuple[int, int]:
        sw, sh = self.overlay._screen_size()
        wa_l, wa_t, wa_r, wa_b = _get_work_area(sw, sh)
        center_x = self.overlay.mascot_x + WIDTH // 2
        px = max(wa_l + 4, min(max(wa_l + 4, wa_r - win_w - 4), center_x - win_w // 2))
        anchor_top = self.overlay.top + HEIGHT + 2
        cp = self.overlay._chat_panel
        if self.overlay.chat_open and cp is not None and cp.is_visible():
            _, pill_y = self.overlay._quick_pill_pos()
            if pill_y >= self.overlay.top + HEIGHT - 6:
                anchor_top = pill_y + QUICK_WIN_H + 4
        if anchor_top + (win_h - self.SHADOW_PAD) <= wa_b - 6:
            py = anchor_top - self.SHADOW_PAD + 2
        else:
            above_y = self.overlay.top - win_h + self.SHADOW_PAD - 2
            py = max(wa_t + 2, above_y) if above_y >= wa_t else min(max(wa_t + 2, wa_b - win_h - 4), anchor_top - self.SHADOW_PAD + 2)
        return round(px), round(py)

    def _get_item_thumb(self, item: dict) -> Image.Image:
        fpath = str(item.get("path") or "")
        ext = str(item.get("ext") or os.path.splitext(fpath)[1] or "").lower()
        if ext in _CHOOSER_IMAGE_EXTS and fpath:
            cached = self._loaded_thumbs.get(fpath.lower())
            if cached is not None:
                return cached
        return _chooser_doc_thumb_1x(ext or ".file", sz=self.THUMB_SZ)

    def _warm_thumbs_async(self, matches: list[dict], gen: int) -> None:
        updated = False
        for item in matches[:12]:
            if self._closing or gen != self._thumb_gen:
                return
            fpath = str(item.get("path") or "")
            ext = str(item.get("ext") or os.path.splitext(fpath)[1] or "").lower()
            if ext not in _CHOOSER_IMAGE_EXTS or not fpath:
                continue
            key = fpath.lower()
            if key in self._loaded_thumbs:
                continue
            thumb = _load_chooser_image_thumb_1x(fpath, int(float(item.get("mtime") or 0.0)), sz=self.THUMB_SZ)
            if thumb is not None:
                self._loaded_thumbs[key] = thumb
                updated = True
        if updated and gen == self._thumb_gen and not self._closing:
            self._thumb_dirty = True

    def _get_or_render_strip(self, payload: dict, matches: list[dict], spec: dict) -> tuple[Image.Image, np.ndarray, list[tuple[int, int, int, int, str, object]]]:
        """Render & cache static full stack strip ONCE (hover never rebuilds strip -> 0ms hover lag)."""
        key = (
            id(payload),
            len(matches),
            len(self._loaded_thumbs),
            spec["win_w"],
        )
        if key == self._strip_key and self._strip_cache is not None:
            return self._strip_cache[0], self._strip_cache[1], self._strip_cache[2]

        win_w = spec["win_w"]
        strip_h = spec["content_h"] + 2 * self.SHADOW_PAD
        cx_local = spec["cx_local"]
        row_specs = spec["row_specs"]

        strip_img = Image.new("RGBA", (win_w, strip_h), (0, 0, 0, 0))
        row_rects: list[tuple[int, int, int, int, str, object]] = []
        y = self.SHADOW_PAD
        for idx, pw, fname, fld_tag in row_specs:
            item = matches[idx]
            x1 = cx_local - pw // 2
            x2 = x1 + pw
            zname = f"row:{idx}"

            pill_bg = _chooser_black_pill_1x(pw, self.PILL_H, self.SHADOW_PAD)
            strip_img.alpha_composite(pill_bg, (x1 - self.SHADOW_PAD, y - self.SHADOW_PAD))

            thumb_x = x1 + 14
            thumb_y = y + (self.PILL_H - self.THUMB_SZ) // 2
            strip_img.alpha_composite(self._get_item_thumb(item), (thumb_x, thumb_y))

            # Clean neutral corner index badge [1]
            bx1 = thumb_x + self.THUMB_SZ - 14
            by1 = thumb_y + self.THUMB_SZ - 14
            _draw_rounded_card(strip_img, (bx1, by1, bx1 + 18, by1 + 18), 6, (24, 26, 32, 242), (145, 152, 168, 195))
            _draw_ui_text(strip_img, (bx1, by1 + 2), str(idx + 1), 11, (245, 247, 252), weight=700, max_width=18, align="center", fixed_width=18)

            text_x = thumb_x + self.THUMB_SZ + 14
            avail_text_w = max(56, (x2 - 22) - text_x)
            fld_w = min(avail_text_w // 3, _measure_ui_text_w(fld_tag, self.FONT_FLD_PX, 400)) if fld_tag else 0
            name_max_w = max(44, avail_text_w - fld_w)
            disp_name = _truncate_ui_text(fname, self.FONT_NAME_PX, 600, name_max_w)
            nw, _nh = _draw_ui_text(
                strip_img,
                (text_x, y + (self.PILL_H - 22) // 2),
                disp_name,
                self.FONT_NAME_PX,
                (245, 247, 252),
                weight=600,
                max_width=name_max_w + 6,
            )
            if fld_tag and avail_text_w - nw >= 24:
                disp_fld = _truncate_ui_text(fld_tag, self.FONT_FLD_PX, 400, max(20, avail_text_w - nw))
                _draw_ui_text(
                    strip_img,
                    (text_x + nw + 2, y + (self.PILL_H - 17) // 2 + 1),
                    disp_fld,
                    self.FONT_FLD_PX,
                    (152, 160, 176),
                    weight=400,
                    max_width=max(20, avail_text_w - nw + 6),
                )

            row_rects.append((x1, y, x2, y + self.PILL_H, zname, item))
            y += spec["step_y"]

        strip_arr = np.array(strip_img, dtype=np.uint8)
        self._strip_key = key
        self._strip_cache = (strip_img, strip_arr, row_rects, win_w, strip_h)
        return strip_img, strip_arr, row_rects

    def render_payload_image(
        self,
        payload: dict,
        *,
        hover_zone: str | None = None,
        scroll_y: float = 0.0,
        scroll_idx: int | None = None,
    ) -> tuple[Image.Image, list[tuple[int, int, int, int, str, object]], float]:
        matches = [m for m in (payload.get("matches") or []) if isinstance(m, dict) and m.get("path")]
        spec = self._pill_layout_spec(matches)
        win_w = spec["win_w"]
        win_h = spec["win_h"]
        vis_h = spec["vis_h"]
        cx_local = spec["cx_local"]
        max_sc = spec["max_scroll"]
        if scroll_idx is not None and scroll_y == 0.0:
            scroll_y = float(scroll_idx) * spec["step_y"]
        sy = max(0.0, min(max_sc, float(scroll_y)))
        sy_i = round(sy)

        strip_img, strip_arr, row_rects = self._get_or_render_strip(payload, matches, spec)

        view_h = vis_h + 2 * self.SHADOW_PAD
        if max_sc <= 0.5:
            if win_h == strip_img.height:
                canvas = strip_img.copy()
            else:
                canvas = Image.new("RGBA", (win_w, win_h), (0, 0, 0, 0))
                canvas.paste(strip_img, (0, 0))
        else:
            step_y = float(spec["step_y"])
            mod = sy % step_y
            mid_frac = min(mod, step_y - mod) / max(1.0, step_y * 0.5)
            extra_reach = round(8.0 * min(1.0, max(0.0, mid_frac * 1.4)))
            has_above = sy > 1.5
            has_below = (max_sc - sy) > 1.5
            if has_above or has_below:
                sub = strip_arr[sy_i:sy_i + view_h].copy()
                if has_above:
                    y_end = min(view_h, self.SHADOW_PAD + min(extra_reach, round(sy * 0.8)))
                    ramp = np.linspace(0.0, 1.0, max(1, y_end - 2), dtype=np.float32)[:, None]
                    sub[2:y_end, :, 3] = np.round(sub[2:y_end, :, 3].astype(np.float32) * ramp).astype(np.uint8)
                    sub[:2, :, 3] = 0
                if has_below:
                    bot_edge = self.SHADOW_PAD + vis_h
                    y_start = max(0, bot_edge - min(extra_reach, round((max_sc - sy) * 0.8)))
                    ramp = np.linspace(1.0, 0.0, max(1, view_h - 2 - y_start), dtype=np.float32)[:, None]
                    sub[y_start:view_h - 2, :, 3] = np.round(sub[y_start:view_h - 2, :, 3].astype(np.float32) * ramp).astype(np.uint8)
                    sub[view_h - 2:, :, 3] = 0
                cropped = Image.fromarray(sub, mode="RGBA")
            else:
                cropped = strip_img.crop((0, sy_i, win_w, sy_i + view_h))
            canvas = Image.new("RGBA", (win_w, win_h), (0, 0, 0, 0))
            canvas.paste(cropped, (0, 0))

        hits: list[tuple[int, int, int, int, str, object]] = []
        vp_top = self.SHADOW_PAD - 2
        vp_bot = self.SHADOW_PAD + vis_h + 2
        top_half_w = 0
        hovered_box: tuple[int, int, int] | None = None
        for x1, y1, x2, y2, zname, item in row_rects:
            vy1 = y1 - sy_i
            vy2 = y2 - sy_i
            if vy2 > vp_top and vy1 < self.SHADOW_PAD + self.PILL_H + 6:
                half_cur = (x2 - x1) // 2
                if vy1 <= self.SHADOW_PAD + 4:
                    top_half_w = max(top_half_w, half_cur)
                else:
                    blend = max(0.0, min(1.0, 1.0 - (vy1 - self.SHADOW_PAD - 4) / max(1.0, self.PILL_H)))
                    top_half_w = max(top_half_w, round(half_cur * blend))
            cy1 = max(vp_top, vy1)
            cy2 = min(vp_bot, vy2)
            if cy2 - cy1 >= 10:
                hits.append((x1, cy1, x2, cy2, zname, item))
                if hover_zone == zname and vy1 >= self.SHADOW_PAD - 2 and vy2 <= self.SHADOW_PAD + vis_h + 2:
                    hovered_box = (x1, vy1, x2 - x1)

        # Ultra-light borderless hover sheen (no blue border, no strip rebuild!)
        if hovered_box is not None:
            hx1, hy1, hpw = hovered_box
            canvas.alpha_composite(_chooser_hover_sheen_1x(hpw, self.PILL_H), (hx1, hy1))

        # Cached floating (x) close circle cleanly hugging the top pill
        if top_half_w <= 0 and spec["row_specs"]:
            top_half_w = spec["row_specs"][0][1] // 2
        cb_cx = min(win_w - self.SHADOW_PAD - self.CLOSE_R - 2, cx_local + top_half_w + 14 + self.CLOSE_R)
        cb_cy = self.SHADOW_PAD + self.PILL_H // 2
        cb_r = self.CLOSE_R
        pad_c = cb_r + 6
        canvas.alpha_composite(_chooser_close_circle_1x(cb_r, hover_zone == "close"), (cb_cx - pad_c, cb_cy - pad_c))
        hits.append((cb_cx - cb_r - 4, cb_cy - cb_r - 4, cb_cx + cb_r + 4, cb_cy + cb_r + 4, "close", None))

        if spec["has_more"]:
            first_vis = min(spec["total"], max(1, round(sy / max(1, spec["step_y"])) + 1))
            last_vis = min(spec["total"], first_vis + spec["vis"] - 1)
            foot_im = _chooser_scroll_pill_1x(first_vis, last_vis, spec["total"])
            fx1 = cx_local - foot_im.width // 2
            fy1 = self.SHADOW_PAD + vis_h + self.PILL_GAP
            canvas.alpha_composite(foot_im, (fx1, fy1))

        return canvas, hits, sy

    def show_payload(self, payload: dict) -> None:
        if self._closing or not self.is_alive():
            return
        matches = [m for m in (payload.get("matches") or []) if isinstance(m, dict) and m.get("path")]
        if not matches:
            self.hide()
            return
        spec = self._pill_layout_spec(matches)
        self._payload = dict(payload)
        self._scroll_y = 0.0
        self._scroll_target = 0.0
        self._max_scroll = spec["max_scroll"]
        self._hover_zone = None
        self._last_render_key = None
        self._strip_key = None
        self._strip_cache = None
        self._thumb_dirty = False
        self._thumb_gen += 1
        cur_gen = self._thumb_gen
        self._alpha = 0.72 if not self._visible else max(self._alpha, 0.90)
        self._visible = True
        if any(str(m.get("ext") or os.path.splitext(str(m.get("path") or ""))[1]).lower() in _CHOOSER_IMAGE_EXTS for m in matches):
            threading.Thread(target=self._warm_thumbs_async, args=([dict(x) for x in matches], cur_gen), daemon=True).start()
        self._render_now(force=True)

    def _render_now(self, force: bool = False) -> None:
        if self._closing or not self._visible or not self._payload or not self.is_alive():
            return
        matches = [m for m in (self._payload.get("matches") or []) if isinstance(m, dict) and m.get("path")]
        spec = self._pill_layout_spec(matches)
        self._max_scroll = spec["max_scroll"]
        self._scroll_target = max(0.0, min(self._max_scroll, self._scroll_target))
        self._scroll_y = max(0.0, min(self._max_scroll, self._scroll_y))
        win_w, win_h = spec["win_w"], spec["win_h"]
        px, py = self._compute_pos(win_w, win_h)
        sy_q = round(self._scroll_y)
        is_scrolling = abs(self._scroll_target - self._scroll_y) > 0.8
        eff_hover = None if is_scrolling else self._hover_zone
        key = (id(self._payload), len(matches), eff_hover, sy_q, len(self._loaded_thumbs), px, py)
        if not force and key == self._last_render_key:
            return
        self._last_render_key = key
        img, hits, sy = self.render_payload_image(self._payload, hover_zone=eff_hover, scroll_y=self._scroll_y)
        self._hits = hits
        self._scroll_y = sy
        first_map = not self._shown_native
        pos_changed = first_map or ((px, py) != self._cur_pos) or (img.size != self._cur_size)
        self._cur_pos = (px, py)
        self._cur_size = img.size
        op = max(40, min(255, round(max(0.25, self._alpha) * 255)))
        try:
            if first_map:
                self.win.geometry(f"{win_w}x{win_h}+{px}+{py}")
                self.win.deiconify()
                self.win.update_idletasks()
                if os.name == "nt":
                    self.hwnd = layered_window.enable(self.win, click_through=False)
                self._shown_native = True
            elif pos_changed:
                self.win.geometry(f"{win_w}x{win_h}+{px}+{py}")
            layered_window.present(self.hwnd, img, px, py, opacity=op)
            if os.name == "nt" and pos_changed:
                set_pos, _ = _win32_window_anim_apis()
                if set_pos and self.hwnd:
                    # HWND_TOPMOST (-1), SWP_SHOWWINDOW (0x0040) | SWP_NOACTIVATE (0x0010)
                    set_pos(self.hwnd, -1, px, py, win_w, win_h, 0x0050)
        except Exception:
            pass

    def step_animation(self, dt: float) -> bool:
        if not self._visible or not self.is_alive():
            return False
        if self._thumb_dirty:
            self._thumb_dirty = False
            self._strip_key = None
            self._render_now(force=True)
        changed = False
        dt_c = max(0.004, min(0.05, float(dt)))
        diff_sc = self._scroll_target - self._scroll_y
        if abs(diff_sc) > 0.35:
            prev_i = round(self._scroll_y)
            self._scroll_y += diff_sc * (1.0 - math.exp(-20.0 * dt_c))
            if abs(self._scroll_target - self._scroll_y) <= 0.35:
                self._scroll_y = self._scroll_target
            changed = abs(self._scroll_target - self._scroll_y) > 0.35
            if round(self._scroll_y) != prev_i or not changed:
                if not changed:
                    try:
                        ptr_x = int(self.win.winfo_pointerx()) - self._cur_pos[0]
                        ptr_y = int(self.win.winfo_pointery()) - self._cur_pos[1]
                        if 0 <= ptr_x <= self._cur_size[0] and 0 <= ptr_y <= self._cur_size[1]:
                            hz, _ = self._hit_at(ptr_x, ptr_y)
                            self._hover_zone = hz
                    except Exception:
                        pass
                self._render_now(force=False)
        elif self._scroll_y != self._scroll_target:
            self._scroll_y = self._scroll_target
            self._render_now(force=False)

        if self._alpha < 0.995:
            self._alpha = min(1.0, self._alpha + (1.0 - self._alpha) * (1.0 - math.exp(-32.0 * dt_c)))
            if self._alpha >= 0.985:
                self._alpha = 1.0
            try:
                if layered_window.is_valid(self.hwnd):
                    slide_y = round((1.0 - self._alpha) * 5)
                    layered_window.update_transform(self.hwnd, self._cur_pos[0], self._cur_pos[1] - slide_y, max(40, round(self._alpha * 255)))
            except Exception:
                pass
            changed = changed or (self._alpha < 1.0)
        return changed

    def sync_position(self) -> None:
        if not self._visible or not self._payload or not self.is_alive():
            return
        matches = [m for m in (self._payload.get("matches") or []) if isinstance(m, dict) and m.get("path")]
        spec = self._pill_layout_spec(matches)
        px, py = self._compute_pos(spec["win_w"], spec["win_h"])
        if (px, py) == self._cur_pos:
            return
        self._cur_pos = (px, py)
        try:
            if layered_window.is_valid(self.hwnd):
                layered_window.update_transform(self.hwnd, px, py, max(40, round(self._alpha * 255)))
        except Exception:
            self._render_now(force=True)

    def hide(self) -> None:
        if not self._visible and not self._shown_native:
            return
        self._visible = False
        self._hover_zone = None
        self._payload = None
        self._scroll_y = 0.0
        self._scroll_target = 0.0
        self._max_scroll = 0.0
        self._hits = []
        self._last_render_key = None
        self._strip_key = None
        self._strip_cache = None
        self._thumb_dirty = False
        self._thumb_gen += 1
        self._alpha = 0.0
        if self.is_alive():
            try:
                self.win.withdraw()
            except Exception:
                pass
        self._shown_native = False

    def destroy(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._visible = False
        self._shown_native = False
        self._thumb_gen += 1
        self._strip_cache = None
        try:
            if self.win and self.win.winfo_exists():
                self.win.destroy()
        except Exception:
            pass

    def _on_destroy(self, event) -> None:
        if event.widget is self.win:
            self._closing = True

    def _hit_at(self, lx: int, ly: int) -> tuple[str | None, object]:
        for x1, y1, x2, y2, zname, data in self._hits:
            if x1 <= lx <= x2 and y1 <= ly <= y2:
                return zname, data
        return None, None

    def _set_hover(self, zone: str | None) -> None:
        if zone != self._hover_zone:
            self._hover_zone = zone
            if abs(self._scroll_target - self._scroll_y) <= 0.8:
                self._render_now(force=False)

    def _on_motion(self, event) -> None:
        if abs(self._scroll_target - self._scroll_y) > 0.8:
            return
        zname, _ = self._hit_at(event.x, event.y)
        self._set_hover(zname)

    def _on_click(self, event) -> None:
        zname, data = self._hit_at(event.x, event.y)
        if zname == "close":
            self.overlay.dismiss_file_chooser()
            return
        if zname and zname.startswith("row:") and isinstance(data, dict) and self._payload is not None:
            self.overlay.choose_file_item(data, dict(self._payload))

    def _on_wheel(self, event) -> None:
        if not self._payload or self._max_scroll <= 0.5:
            return
        steps = float(getattr(event, "delta", 0)) / 120.0
        step_px = float(self.PILL_H + self.PILL_GAP) * 0.85
        new_t = max(0.0, min(self._max_scroll, self._scroll_target - steps * step_px))
        if abs(new_t - self._scroll_target) > 0.1 or abs(new_t - self._scroll_y) > 0.1:
            self._scroll_target = new_t
            now_w = time.monotonic()
            if (now_w - self._last_wheel_render_ts) >= 0.010:
                self._last_wheel_render_ts = now_w
                self.step_animation(0.008)


class Overlay:
    def __init__(self, args, session_factory, run_session):
        self.args = args
        self.session_factory = session_factory
        self.run_session = run_session
        self.session = None
        self.worker = None
        self.closing = False
        self._restart_session = False
        self.live = args.live_screen
        self.muted = not getattr(args, "replies", False)
        _cfg_init = jarvis_config.load_ui_settings()
        self.mic_muted = bool(getattr(args, "mic_muted", _cfg_init["start_mic_muted"]))
        self.fps = float(getattr(args, "fps", _cfg_init["fps"]))
        self.voice = str(getattr(args, "voice", _cfg_init["voice"]))
        self.spoken_speed = float(getattr(args, "spoken_speed", _cfg_init["spoken_speed"]))
        self.accent = _apply_menu_accent(str(getattr(args, "accent", _cfg_init["accent"])))
        self.custom_live_prompt = str(getattr(args, "custom_live_prompt", _cfg_init["custom_live_prompt"]))
        self._session_voice = self.voice
        self._session_prompt = self.custom_live_prompt
        self.expanded = False
        self.menu_open = False
        self._menu_panel = None
        self.chat_open = False
        self._chat_panel = None
        self._file_chooser = None
        self._chooser_seq = 0
        self._hologram_view = None
        self._hologram_seq = 0
        self._chat_hwnd = None
        self._chat_hwnds = ()
        self._pre_chat_hwnd = 0
        self._last_fg_poll_t = 0.0
        self._last_mon_poll_t = 0.0
        self.monitor_count = _active_monitor_count()
        self._gestures_busy = False
        self._fullscreen_hidden = False
        self._genie_mode = None
        self._genie_u = 0.0
        self._genie_t0 = 0.0
        self._genie_dur = 0.30
        self._genie_after_id = None
        self._genie_data = None
        self.anim = 0.0
        self._anim_v = 0.0
        self._bounce_y = 0.0
        self._bounce_v = 0.0
        self._in_bar_prev = False
        self._blink_t = None
        self._double_blink = False
        self._next_blink = time.monotonic() + random.uniform(1.6, 3.0)
        self._implode_start = None
        self._implode_dur = 0.45
        self._force_quit_at = 0.0
        self.width = EXPANDED_WIDTH
        self.vis_width = WIDTH
        self.mascot_x = 0
        self.layout = "center"
        self.left = 0
        self.top = 8
        self._drag_origin = None
        self._dragging = False
        self._drag_moved = False
        self._last_frame_img = None
        self._last_cap_card = None
        self.hover_btn = None
        self._leave_until = 0.0
        self._last_tick = time.monotonic()
        self.last_frame = None
        self._cap_seq = 0
        self._cap_text = ""
        self._cap_done = True
        self._cap_persist = False
        self._cap_alpha = 0.0
        self._cap_reveal_px = 0.0
        self._cap_total_px = 0.0
        self._cap_hide_at = 0.0
        self._cap_last_draw = None
        self._blank_1x1 = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
        root = self.root = tk.Tk()
        root.title("Jarvis")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(cursor="hand2")
        self._set_mascot_pos((self._screen_size()[0] - WIDTH) // 2, 8)
        root.geometry(f"{EXPANDED_WIDTH}x{HEIGHT}+{self.left}+{self.top}")
        # Dedicated click-through caption popup right below mascot (flips above near bottom edge)
        self._init_caption_window()
        _mascot_static_1x(0)
        self.hwnd = layered_window.enable(root)
        self.caption_hwnd = layered_window.enable(self.caption_win, click_through=True)
        self._chat_panel = _QuickPromptPill(self)
        self._file_chooser = _FileChooserPopup(self)
        self._hologram_view = HologramFileView(
            self,
            ui_helpers={
                "draw_rounded_card": _draw_rounded_card,
                "draw_ui_text": _draw_ui_text,
                "truncate_ui_text": _truncate_ui_text,
                "measure_ui_text_w": _measure_ui_text_w,
                "ext_pill_style": _ext_pill_style,
                "format_folder_short": _format_folder_short,
                "format_file_size_short": _format_file_size_short,
                "get_work_area": _get_work_area,
                "win32_set_pos": (lambda *a: _win32_window_anim_apis()[0](*a) if _win32_window_anim_apis()[0] else None),
                "mascot_w": WIDTH,
                "mascot_h": HEIGHT,
                "quick_h": QUICK_WIN_H,
            },
        )
        self._chat_hwnd = self._chat_panel.bg_hwnd
        self._chat_hwnds = self._chat_panel.hwnds
        if self.chat_open:
            self._chat_panel.show(focus=False)
        self.draw("")
        cap_bx, cap_by = self._caption_pos(1, 1, alpha=1.0)
        layered_window.present(self.caption_hwnd, self._blank_1x1, cap_bx, cap_by)
        root.bind("<Button-1>", self._on_press)
        root.bind("<B1-Motion>", self._on_drag)
        root.bind("<ButtonRelease-1>", self._on_release)
        root.protocol("WM_DELETE_WINDOW", self.quit)
        threading.Thread(target=self._warm_caches_bg, daemon=True).start()

    def _warm_caches_bg(self) -> None:
        """Pre-warm hover, blink, halo, implode, and caption backdrop caches off the startup critical path."""
        try:
            _pill_backdrop_1x(PILL_WIDTH, 1.0)
            _pill_clip_mask_1x(PILL_WIDTH)
            for st in ("", "Listening"):
                if self.closing:
                    return
                _wings_1x(st, self.live, self.muted, self.mic_muted, None, "center", accent=self.accent)
            for q in range(1, 11):
                if self.closing:
                    return
                _mascot_static_1x(q)
                _mascot_blink_2x_premul(q)
            _mascot_blink_2x_premul(0)
            for fq in range(11):
                if self.closing:
                    return
                _halo_faded_1x("#040406", False, fq)
                _halo_faded_1x("#ffffff", True, fq)
            for hx, act in (("#040406", False), ("#d0d4dc", False), ("#ffffff", True)):
                if self.closing:
                    return
                _halo_premul(hx, act, False)
                _halo_premul(hx, act, True)
            for cw in (160, 224, 288, 352, 416, 480, 544, CAPTION_MAX_W):
                for ch in (60, 94):
                    if self.closing:
                        return
                    _caption_card_bg(cw, ch)
            for _tid, _lbl, _sub in _DesktopWorkspacePanel.TABS:
                if self.closing:
                    return
                _ui_text_mask(_lbl, 22, weight=700, max_width=700)
                _ui_text_mask(_sub, 14, weight=400, max_width=700)
            _menu_mascot_badge(54)
            _menu_mascot_badge(46)
            _implode_grid()
            _mascot_implode_src(0)
            for s in range(_IMPLODE_STEPS + 1):
                if self.closing:
                    return
                _implode_cached_1x(0, s)
        except Exception:
            pass

    def _stop_genie(self, hide_window: bool = True):
        if self._genie_after_id is not None:
            try:
                self.root.after_cancel(self._genie_after_id)
            except Exception:
                pass
            self._genie_after_id = None
        self._genie_mode = None
        self._genie_data = None

    def _menu_anchor_point(self) -> tuple[float, float]:
        cfg = _layout_coords(self.layout)
        return float(self.left + PAD_X + cfg["menu_x"]), float(self.top + MENU_Y + 4)

    def _eval_menu_anim(self, mode: str, u: float, px: int, py: int, slide_dy: float) -> tuple[int, int, int]:
        u = max(0.0, min(1.0, float(u)))
        if mode == "open":
            pos_f = 1.0 - (1.0 - u) ** 3.2
            alpha_f = 1.0 - (1.0 - u) ** 2.2
        else:
            t = 1.0 - u
            pos_f = 1.0 - (t ** 2.2)
            alpha_f = max(0.0, 1.0 - t) ** 1.8
        cur_y = round(py + slide_dy * (1.0 - pos_f))
        cur_a = max(0, min(255, round(alpha_f * 255.0)))
        return px, cur_y, cur_a

    def _start_genie(self, mode: str, panel: "_DesktopWorkspacePanel", start_u: float | None = None):
        _ox, oy = self._menu_anchor_point()
        px, py, _pw, ph = panel.current_box()
        if getattr(panel, "_view_mode", "desktop") == "desktop":
            slide_dy = float(-panel._px(14))
        else:
            anchored_above = (py + ph * 0.5) >= oy
            slide_dy = float(-panel._px(14) if anchored_above else panel._px(14))
        self._genie_data = (px, py, slide_dy)
        dur = 0.22 if mode == "open" else 0.17
        u0 = (0.0 if mode == "open" else 1.0) if start_u is None else max(0.0, min(1.0, float(start_u)))
        self._genie_mode = mode
        self._genie_u = u0
        self._genie_dur = dur
        now = time.monotonic()
        prog = u0 if mode == "open" else (1.0 - u0)
        self._genie_t0 = now - prog * dur
        cx, cy, ca = self._eval_menu_anim(mode, u0, px, py, slide_dy)
        panel.set_transform(cx, cy, ca)
        if getattr(panel, "_view_mode", "menu") == "menu":
            _place_hwnd_behind(panel.hwnd, self.hwnd)
        elif os.name == "nt" and getattr(panel, "hwnd", None):
            try:
                ct.WinDLL("user32", use_last_error=True).SetWindowPos(panel.hwnd, 0, cx, cy, 0, 0, 0x0011)  # HWND_TOP | SWP_NOSIZE | SWP_NOACTIVATE
            except Exception:
                pass
        if self._genie_after_id is None:
            self._genie_after_id = self.root.after(6, self._genie_tick)

    def _genie_tick(self):
        self._genie_after_id = None
        if self._genie_mode is None or self._genie_data is None:
            return
        panel = self._menu_panel
        if panel is None or not panel.is_alive():
            self._stop_genie()
            return
        now = time.monotonic()
        prog = max(0.0, min(1.0, (now - self._genie_t0) / max(0.04, self._genie_dur)))
        u = prog if self._genie_mode == "open" else (1.0 - prog)
        self._genie_u = u
        px, py, slide_dy = self._genie_data

        if prog >= 1.0:
            mode = self._genie_mode
            self._stop_genie()
            if mode == "open" and not self.closing:
                # Same HWND stays live on screen; lock final coords & opacity=255 cleanly (zero swap/blink)
                panel.set_transform(px, py, 255)
                try:
                    panel.win.attributes("-alpha", 1.0)
                    if getattr(panel, "_view_mode", "menu") == "desktop":
                        panel.win.attributes("-topmost", False)
                        panel.win.lift()
                    panel.win.focus_force()
                except Exception:
                    pass
                self.menu_open = True
                self.last_frame = None
            else:
                self._menu_panel = None
                self.menu_open = False
                panel.destroy()
                self.last_frame = None
                if not self.closing:
                    self.draw(self.session.state if self.session else "")
                    self._sync_quick_pill_visibility()
            return

        cx, cy, ca = self._eval_menu_anim(self._genie_mode, u, px, py, slide_dy)
        panel.set_transform(cx, cy, ca)
        self._genie_after_id = self.root.after(6, self._genie_tick)

    def _quick_pill_pos(self) -> tuple[int, int]:
        """Compute screen (x, y) for the compact one-way 'Talk or type' pill right below the mascot."""
        sw, sh = self._screen_size()
        center_x = self.mascot_x + WIDTH // 2
        px = max(4, min(max(4, sw - QUICK_WIN_W - 4), center_x - QUICK_WIN_W // 2))
        below_y = self.top + HEIGHT - 2
        if below_y + QUICK_WIN_H > sh - 52 and (self.top - QUICK_WIN_H + 2) >= 4:
            py = self.top - QUICK_WIN_H + 2
        else:
            py = min(max(4, sh - QUICK_WIN_H - 4), below_y)
        return px, py

    def _is_cloaked_or_shell_hwnd(self, hw: int, *, include_desktop: bool = True) -> bool:
        """Return True if HWND is DWM-cloaked or a Windows shell/overlay class rather than a real app window."""
        if not hw or os.name != "nt":
            return True
        try:
            u32 = ct.WinDLL("user32", use_last_error=True)
            cls_b = ct.create_unicode_buffer(128)
            u32.GetClassNameW(hw, cls_b, 128)
            shell_classes = {
                "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                "Windows.UI.Core.CoreWindow", "Shell_Dimmer", "ForegroundStaging",
                "ApplicationManager_DesktopShellWindow", "TaskListThumbnailWnd",
                "MultitaskingViewFrame", "LockScreenControllerProxyWindow",
            }
            if include_desktop:
                shell_classes.update(("Progman", "WorkerW"))
            if cls_b.value in shell_classes:
                return True
            try:
                dwm = ct.WinDLL("dwmapi", use_last_error=True)
                cloaked = wt.DWORD(0)
                if dwm.DwmGetWindowAttribute(wt.HWND(hw), 14, ct.byref(cloaked), ct.sizeof(cloaked)) == 0 and cloaked.value:
                    return True
            except Exception:
                pass
            return False
        except Exception:
            return False

    def _is_fullscreen_active(self) -> bool:
        """Return True when the Jarvis Desktop App is zoomed/fullscreen or a foreground app is fullscreen."""
        panel = getattr(self, "_menu_panel", None)
        if (
            panel is not None
            and panel.is_alive()
            and getattr(panel, "_view_mode", "menu") == "desktop"
            and hasattr(panel, "is_zoomed")
            and panel.is_zoomed()
            and (not hasattr(panel, "is_minimized") or not panel.is_minimized())
        ):
            return True
        if os.name != "nt":
            return False
        try:
            u32 = ct.WinDLL("user32", use_last_error=True)
            fg = int(u32.GetForegroundWindow() or 0)
            if not fg:
                return False
            own = {
                int(getattr(self, "hwnd", 0) or 0),
                int(getattr(self, "caption_hwnd", 0) or 0),
                int(getattr(panel, "hwnd", 0) or 0),
                int(getattr(getattr(self, "_file_chooser", None), "hwnd", 0) or 0),
                int(getattr(getattr(self, "_hologram_view", None), "hwnd", 0) or 0),
                *(int(h) for h in (getattr(self, "_chat_hwnds", ()) or ()) if h),
            }
            if fg in own or not u32.IsWindowVisible(fg) or u32.IsIconic(fg):
                return False
            if self._is_cloaked_or_shell_hwnd(fg, include_desktop=True):
                return False
            rc_w = wt.RECT()
            if not u32.GetWindowRect(fg, ct.byref(rc_w)):
                return False
            hmon = u32.MonitorFromWindow(fg, 2)  # MONITOR_DEFAULTTONEAREST
            if not hmon:
                return False

            class _MONITORINFO(ct.Structure):
                _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

            mi = _MONITORINFO()
            mi.cbSize = ct.sizeof(_MONITORINFO)
            if not u32.GetMonitorInfoW(hmon, ct.byref(mi)):
                return False
            rm = mi.rcMonitor
            return (
                rc_w.left <= rm.left + 2
                and rc_w.top <= rm.top + 2
                and rc_w.right >= rm.right - 2
                and rc_w.bottom >= rm.bottom - 2
            )
        except Exception:
            return False

    def _update_fullscreen_visibility(self, force: bool = False) -> bool:
        """Hide mascot & quick pill cleanly during fullscreen / zoomed desktop app, restoring afterwards."""
        if self.closing:
            return False
        hide = self._is_fullscreen_active()
        if not force and hide == self._fullscreen_hidden:
            return self._fullscreen_hidden
        self._fullscreen_hidden = hide
        if hide:
            self.hover_btn = None
            self.expanded = False
            self.anim = 0.0
            if self._chat_panel is not None and self._chat_panel.is_alive():
                self._chat_panel.hide()
            if self._file_chooser is not None and self._file_chooser.is_alive():
                self._file_chooser.hide()
            if self._hologram_view is not None and self._hologram_view.is_alive():
                self._hologram_view.hide(instant=True)
            if os.name == "nt":
                try:
                    u32 = ct.WinDLL("user32", use_last_error=True)
                    if layered_window.is_valid(self.hwnd):
                        u32.ShowWindow(self.hwnd, 0)  # SW_HIDE
                    if layered_window.is_valid(self.caption_hwnd):
                        u32.ShowWindow(self.caption_hwnd, 0)
                except Exception:
                    pass
        else:
            if os.name == "nt":
                try:
                    u32 = ct.WinDLL("user32", use_last_error=True)
                    if layered_window.is_valid(self.hwnd):
                        u32.ShowWindow(self.hwnd, 8)  # SW_SHOWNA
                    if layered_window.is_valid(self.caption_hwnd):
                        u32.ShowWindow(self.caption_hwnd, 8)
                except Exception:
                    pass
            self.last_frame = None
            self._cap_last_draw = None
            st = ("Stopping" if self.session.stop.is_set() else self.session.state) if self.session else ""
            self.draw(st)
            self._sync_quick_pill_visibility()
        return self._fullscreen_hidden

    def _sync_quick_pill_visibility(self) -> None:
        cp = self._chat_panel
        if cp is None or not cp.is_alive():
            return
        if self.chat_open and not self.menu_open and not self.closing and not self._fullscreen_hidden:
            cp.show(focus=False)
        else:
            cp.hide()

    def _capture_pre_chat_hwnd(self) -> None:
        if os.name != "nt":
            return
        try:
            u32 = ct.WinDLL("user32", use_last_error=True)
            fg = int(u32.GetForegroundWindow() or 0)
            if not fg:
                return
            own = {
                int(getattr(self, "hwnd", 0) or 0),
                int(getattr(self, "caption_hwnd", 0) or 0),
                int(getattr(getattr(self, "_menu_panel", None), "hwnd", 0) or 0),
                int(getattr(getattr(self, "_file_chooser", None), "hwnd", 0) or 0),
                int(getattr(getattr(self, "_hologram_view", None), "hwnd", 0) or 0),
                *(int(h) for h in (getattr(self, "_chat_hwnds", ()) or ()) if h),
            }
            if fg in own:
                return
            cls_b = ct.create_unicode_buffer(128)
            u32.GetClassNameW(fg, cls_b, 128)
            if cls_b.value in ("Progman", "WorkerW"):
                self._pre_chat_hwnd = fg
                return
            if self._is_cloaked_or_shell_hwnd(fg, include_desktop=False):
                return
            buf = ct.create_unicode_buffer(256)
            u32.GetWindowTextW(fg, buf, 256)
            tl = buf.value.strip().lower()
            if not tl or tl in ("program manager", "task switching", "jarvis", "jarviscaption", "jarvis-beta menu", "jarvis-beta chat", "jarvis-beta pill", "jarvis-beta input"):
                return
            self._pre_chat_hwnd = fg
        except Exception:
            pass

    def _restore_target_focus_for_ui(self, force: bool = False) -> None:
        """Yield OS keyboard focus back to underlying user app if Jarvis Input/Pill/Menu owns foreground."""
        if os.name != "nt":
            return
        try:
            u32 = ct.WinDLL("user32", use_last_error=True)
            fg = int(u32.GetForegroundWindow() or 0)
            own_focus = {
                *(int(h) for h in (getattr(self, "_chat_hwnds", ()) or ()) if h),
                int(getattr(getattr(self, "_menu_panel", None), "hwnd", 0) or 0),
            }
            if not fg:
                return
            buf = ct.create_unicode_buffer(256)
            u32.GetWindowTextW(fg, buf, 256)
            t_low = buf.value.strip().lower()
            if not force and fg not in own_focus and t_low not in ("jarvis-beta chat", "jarvis-beta menu", "jarvis-beta pill", "jarvis-beta input"):
                return
            cand = int(self._pre_chat_hwnd or 0)
            if not (cand and u32.IsWindow(cand) and u32.IsWindowVisible(cand) and not u32.IsIconic(cand)):
                cand = 0
                found: list[int] = []
                all_own = own_focus | {
                    int(getattr(self, "hwnd", 0) or 0),
                    int(getattr(self, "caption_hwnd", 0) or 0),
                }
                WNDENUMPROC = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

                def _cb(h_w, _lp):
                    hw = int(h_w or 0)
                    if hw in all_own or not u32.IsWindowVisible(hw) or u32.IsIconic(hw):
                        return True
                    if self._is_cloaked_or_shell_hwnd(hw, include_desktop=True):
                        return True
                    if u32.GetWindowLongW(hw, -20) & 0x00000080:  # WS_EX_TOOLWINDOW
                        return True
                    b_w = ct.create_unicode_buffer(128)
                    u32.GetWindowTextW(hw, b_w, 128)
                    tl = b_w.value.strip().lower()
                    if not tl or tl in ("program manager", "task switching", "jarvis", "jarviscaption", "jarvis-beta chat", "jarvis-beta menu", "jarvis-beta pill", "jarvis-beta input"):
                        return True
                    found.append(hw)
                    return False

                u32.EnumWindows(WNDENUMPROC(_cb), 0)
                if found:
                    cand = found[0]
            if cand and cand != fg:
                k32 = ct.WinDLL("kernel32", use_last_error=True)
                my_tid = int(k32.GetCurrentThreadId() or 0)
                cur_tid = int(u32.GetWindowThreadProcessId(fg, None) or 0)
                tgt_tid = int(u32.GetWindowThreadProcessId(cand, None) or 0)
                att_fg = bool(my_tid and cur_tid and my_tid != cur_tid and u32.AttachThreadInput(my_tid, cur_tid, True))
                att_pair = bool(cur_tid and tgt_tid and cur_tid != tgt_tid and u32.AttachThreadInput(cur_tid, tgt_tid, True))
                att_tgt = bool(my_tid and tgt_tid and my_tid != tgt_tid and tgt_tid != cur_tid and u32.AttachThreadInput(my_tid, tgt_tid, True))
                try:
                    u32.SetForegroundWindow(cand)
                finally:
                    if att_tgt:
                        u32.AttachThreadInput(my_tid, tgt_tid, False)
                    if att_pair:
                        u32.AttachThreadInput(cur_tid, tgt_tid, False)
                    if att_fg:
                        u32.AttachThreadInput(my_tid, cur_tid, False)
        except Exception:
            pass

    def _get_chat_hwnds(self) -> tuple[int, ...]:
        cp = self._chat_panel
        if not self.chat_open or cp is None or getattr(cp, "_closing", True) or not getattr(cp, "_visible", False):
            return ()
        return tuple(int(h) for h in self._chat_hwnds if h)

    def _get_chat_hwnd(self) -> int:
        hw = self._get_chat_hwnds()
        return hw[0] if hw else 0

    def open_chat(self, animate: bool = True, focus: bool = True):
        if self.closing:
            return
        if self.menu_open or self._menu_panel is not None:
            self.close_menu(animate=False)
        self._capture_pre_chat_hwnd()
        if self._chat_panel is None or not self._chat_panel.is_alive():
            self._chat_panel = _QuickPromptPill(self)
        self._file_chooser = _FileChooserPopup(self)
        self._hologram_view = HologramFileView(
            self,
            ui_helpers={
                "draw_rounded_card": _draw_rounded_card,
                "draw_ui_text": _draw_ui_text,
                "truncate_ui_text": _truncate_ui_text,
                "measure_ui_text_w": _measure_ui_text_w,
                "ext_pill_style": _ext_pill_style,
                "format_folder_short": _format_folder_short,
                "format_file_size_short": _format_file_size_short,
                "get_work_area": _get_work_area,
                "win32_set_pos": (lambda *a: _win32_window_anim_apis()[0](*a) if _win32_window_anim_apis()[0] else None),
                "mascot_w": WIDTH,
                "mascot_h": HEIGHT,
                "quick_h": QUICK_WIN_H,
            },
        )
        self._chat_hwnd = self._chat_panel.bg_hwnd
        self._chat_hwnds = self._chat_panel.hwnds
        self.chat_open = True
        self.last_frame = None
        self._chat_panel.show(focus=focus)
        self.draw(self.session.state if self.session else "")

    def close_chat(self, animate: bool = True):
        self.chat_open = False
        self.last_frame = None
        if self._chat_panel is not None and self._chat_panel.is_alive():
            self._chat_panel.hide()
        if not self.closing:
            self.draw(self.session.state if self.session else "")

    def toggle_chat(self):
        if self.chat_open:
            self.close_chat(animate=True)
        else:
            self.open_chat(animate=True, focus=True)

    def stop_or_interrupt(self) -> None:
        if self.closing:
            return
        if self.session is not None:
            self.session.send_user_text("stop")
            if self._chat_panel is not None and self._chat_panel.is_alive():
                self._chat_panel.sync_live_state(force=True)
        else:
            self.open_chat(animate=False, focus=True)

    def send_chat_message(self, text: str) -> bool:
        clean = "\n".join(ln.rstrip() for ln in str(text or "").strip().splitlines()).strip()
        if not clean or self.closing:
            return False
        if not self.session:
            self.start()
        if not self.session:
            return False
        self.session.send_user_text(clean)
        if self._chat_panel is not None and self._chat_panel.is_alive():
            self._chat_panel.sync_live_state(force=True)
        return True

    def clear_chat(self) -> None:
        if self.session and hasattr(self.session, "clear_chat"):
            self.session.clear_chat()
        if self._chat_panel is not None and self._chat_panel.is_alive():
            self._chat_panel.sync_live_state(force=True)

    def sync_monitor_count(self, force_menu: bool = False) -> int:
        """Refresh active monitor count on the Menu button badge and inside open Mascot Menu."""
        cnt = _active_monitor_count()
        changed = (cnt != self.monitor_count)
        self.monitor_count = cnt
        if changed and not self.closing:
            self.last_frame = None
            st = ("Stopping" if self.session.stop.is_set() else self.session.state) if self.session else ""
            self.draw(st)
        if self._menu_panel is not None and self._menu_panel.is_alive() and (changed or force_menu):
            self._menu_panel.sync_live_state(force=force_menu)
        return cnt

    def _is_file_chooser_visible(self) -> bool:
        fc = getattr(self, "_file_chooser", None)
        return bool(fc is not None and fc.is_visible())

    def is_hologram_visible(self) -> bool:
        hv = getattr(self, "_hologram_view", None)
        return bool(hv is not None and hv.is_visible())

    def _is_hologram_visible(self) -> bool:
        return self.is_hologram_visible()

    def dismiss_hologram(self, *, instant: bool = False) -> None:
        hv = getattr(self, "_hologram_view", None)
        if hv is not None and hv.is_alive():
            hv.hide(instant=instant)
        if self.session is not None and hasattr(self.session, "set_hologram_view"):
            self.session.set_hologram_view(None, advance_seq=False)
        self._cap_last_draw = None
        self.sync_monitor_count(force_menu=True)

    def toggle_hologram(self) -> None:
        if self.closing:
            return
        hv = getattr(self, "_hologram_view", None)
        if hv is None or not hv.is_alive():
            return
        if self.menu_open:
            self.close_menu(animate=False)
        if hv.is_visible():
            self.dismiss_hologram()
        else:
            if self._file_chooser is not None and self._file_chooser.is_alive():
                self._file_chooser.hide()
            hv.open_recent_async()
            self._cap_last_draw = None
            self.sync_monitor_count(force_menu=True)

    def hologram_file_action(self, item: dict, action: str = "open") -> None:
        """Execute Open, Read, or Send on a file selected from Hologram File View."""
        if self.closing or not isinstance(item, dict):
            return
        fpath = str(item.get("path") or "").strip()
        fname = str(item.get("name") or os.path.basename(fpath) or "file").strip()
        if not fpath:
            return
        act = str(action or "open").strip().lower()
        self.dismiss_hologram(instant=True)

        if act == "send":
            self.open_chat(animate=False, focus=True)
            cp = getattr(self, "_chat_panel", None)
            if cp is not None and cp.is_alive():
                try:
                    cp.entry.delete(0, "end")
                    cp.entry.insert(0, f'Send "{fpath}" to ')
                    cp.entry.icursor("end")
                    cp._on_text_change()
                except Exception:
                    pass
            if self.session is not None:
                self.session.set_caption(f"Type or say who to send {fname} to", done=True)
            return

        if act == "read":
            q_bridge = getattr(self.session, "text_in_queue", None) if self.session is not None else None
            if q_bridge is not None and not self.closing:
                if self.session is not None:
                    self.session.set_caption(f"Reading {fname}...", done=False)
                q_bridge.put(f'Read "{fpath}"')
            return

        def _open_worker() -> None:
            try:
                from features import disk_assistant
                res = disk_assistant.open_file_on_disk(fpath)
                msg = f"Opened {fname}" if res.get("ok") else str(res.get("error") or f"Could not open {fname}")
            except Exception as exc:
                try:
                    os.startfile(fpath)
                    msg = f"Opened {fname}"
                except Exception:
                    msg = f"Error opening {fname}: {exc}"
            if self.session is not None and not self.closing:
                self.session.set_caption(msg, done=True)

        threading.Thread(target=_open_worker, daemon=True).start()

    def dismiss_file_chooser(self, chosen_path: str = "", clear_ambiguous: bool = True) -> None:
        fc = getattr(self, "_file_chooser", None)
        if fc is not None and fc.is_alive():
            fc.hide()
        if self.session is not None and hasattr(self.session, "set_file_chooser"):
            self.session.set_file_chooser(None, advance_seq=False)
        dj = _get_desktop_jarvis()
        if dj is not None and hasattr(dj, "dismiss_file_chooser"):
            try:
                dj.dismiss_file_chooser(chosen_path=chosen_path, clear_ambiguous=clear_ambiguous)
            except Exception:
                pass
        self._cap_last_draw = None

    def choose_file_item(self, item: dict, payload: dict | None = None) -> None:
        """Open (or send on WhatsApp) a user-clicked file from the on-screen chooser popup."""
        if self.closing or not isinstance(item, dict):
            return
        fpath = str(item.get("path") or "").strip()
        fname = str(item.get("name") or os.path.basename(fpath) or "file").strip()
        if not fpath:
            return
        p = payload if isinstance(payload, dict) else {}
        mode = str(p.get("mode") or "open").strip().lower()
        contact = str(p.get("contact") or "").strip()
        caption = str(p.get("caption") or "").strip()

        fc = getattr(self, "_file_chooser", None)
        if fc is not None and fc.is_alive():
            fc.hide()
        dj = _get_desktop_jarvis()
        if dj is not None and hasattr(dj, "dismiss_file_chooser"):
            try:
                dj.dismiss_file_chooser(chosen_path=fpath, clear_ambiguous=True)
            except Exception:
                pass
        if self.session is not None and hasattr(self.session, "set_file_chooser"):
            self.session.set_file_chooser(None, advance_seq=False)
        self._cap_last_draw = None

        if mode == "read":
            q_hint = f" and answer: {caption}" if caption else ""
            q_bridge = getattr(self.session, "text_in_queue", None) if self.session is not None else None
            if q_bridge is not None and not self.closing:
                self.session.set_caption(f"Reading {fname}...", done=False)
                q_bridge.put(f'Read "{fpath}"{q_hint}')
                return

        if mode in ("send_whatsapp", "paste_file") and dj is not None and (
            hasattr(dj, "_fast_send_or_paste_file") or hasattr(dj, "_fast_send_file_in_whatsapp")
        ):
            if self.session is not None:
                self.session.set_caption(f"Sending {fname}...", done=False)

            def _send_worker() -> None:
                try:
                    if mode == "send_whatsapp" and hasattr(dj, "_fast_send_file_in_whatsapp"):
                        res = dj._fast_send_file_in_whatsapp(fpath, target_friend=contact, caption=caption)
                    else:
                        res = dj._fast_send_or_paste_file(fpath, target_friend=contact, caption=caption)
                    msg = f"Sent {fname}" if (isinstance(res, dict) and res.get("ok")) else str((res or {}).get("error") or f"Failed to send {fname}")
                except Exception as exc:
                    msg = f"Error: {exc}"
                if self.session is not None:
                    self.session.set_caption(msg, done=True)

            threading.Thread(target=_send_worker, daemon=True).start()
            return

        def _open_worker() -> None:
            try:
                from features import disk_assistant
                res = disk_assistant.open_file_on_disk(fpath)
                msg = f"Opened {fname}" if res.get("ok") else str(res.get("error") or f"Could not open {fname}")
            except Exception as exc:
                try:
                    os.startfile(fpath)
                    msg = f"Opened {fname}"
                except Exception:
                    msg = f"Error opening {fname}: {exc}"
            if self.session is not None and not self.closing:
                self.session.set_caption(msg, done=True)

        threading.Thread(target=_open_worker, daemon=True).start()

    def open_menu(self, initial_tab: str | None = None, animate: bool = True):
        if self.closing:
            return
        if self._chat_panel is not None and self._chat_panel.is_alive():
            self._chat_panel.hide()
        if self._file_chooser is not None and self._file_chooser.is_alive():
            self._file_chooser.hide()
        self.monitor_count = _active_monitor_count()
        if self._genie_mode == "open" and self._menu_panel is not None and self._menu_panel.is_alive():
            if initial_tab is not None:
                self._menu_panel.render_tab(initial_tab)
            self._menu_panel.sync_live_state(force=True)
            return
        if self._menu_panel is not None and self._menu_panel.is_alive() and self._genie_mode != "close":
            if hasattr(self._menu_panel, "is_minimized") and self._menu_panel.is_minimized():
                self._menu_panel.restore_from_taskbar()
            if initial_tab is not None:
                self._menu_panel.render_tab(initial_tab)
            else:
                self._menu_panel.collapse_to_menu()
            self._menu_panel.sync_live_state(force=True)
            px, py = self._menu_panel._compute_position()
            self._menu_panel.set_transform(px, py, 255)
            try:
                self._menu_panel.win.focus_force()
            except Exception:
                pass
            self.menu_open = True
            self._sync_quick_pill_visibility()
            return
        # Clean up any interrupted close animation immediately before reopening
        self._stop_genie(hide_window=False)
        old_panel = self._menu_panel
        self._menu_panel = None
        if old_panel is not None:
            old_panel.destroy()

        self.menu_open = True
        self.expanded = True
        self.last_frame = None
        self._sync_quick_pill_visibility()
        panel = self._menu_panel = _DesktopWorkspacePanel(self, initial_tab=initial_tab, start_hidden=animate)
        if animate:
            self.draw(self.session.state if self.session else "")
            self._start_genie("open", panel)

    def close_menu(self, animate: bool = True):
        panel = self._menu_panel
        if not animate or self.closing or self._drag_moved or panel is None or not panel.is_alive():
            self._stop_genie(hide_window=True)
            self._menu_panel = None
            if panel is not None:
                panel.destroy()
            if self.menu_open:
                self.menu_open = False
                self.last_frame = None
            if not self.closing:
                self._sync_quick_pill_visibility()
            return
        if self._genie_mode == "close":
            return
        cur_u = self._genie_u if self._genie_mode == "open" else 1.0
        self._stop_genie(hide_window=False)
        self._start_genie("close", panel, start_u=cur_u)

    def toggle_menu(self):
        if self._genie_mode == "open":
            self.close_menu(animate=True)
        elif self._genie_mode == "close" and self._menu_panel is not None and self._menu_panel.is_alive():
            cur_u = self._genie_u
            panel = self._menu_panel
            self._stop_genie(hide_window=False)
            self._start_genie("open", panel, start_u=cur_u)
        elif self._menu_panel is not None and self._menu_panel.is_alive():
            if hasattr(self._menu_panel, "is_minimized") and self._menu_panel.is_minimized():
                self._menu_panel.restore_from_taskbar()
            else:
                self.close_menu(animate=True)
        else:
            self.open_menu(None, animate=True)

    def toggle_mic(self):
        self.mic_muted = not self.mic_muted
        if self.session and hasattr(self.session, "set_mic_muted"):
            self.session.set_mic_muted(self.mic_muted)
        self.last_frame = None
        self.draw(self.session.state if self.session else "")
        if self._menu_panel is not None and self._menu_panel.is_alive():
            self._menu_panel.sync_live_state(force=True)
        if self._chat_panel is not None and self._chat_panel.is_alive():
            self._chat_panel.sync_live_state(force=True)

    def toggle_speaker(self):
        self.muted = not self.muted
        if self.session:
            self.session.set_muted(self.muted)
        self.last_frame = None
        self.draw(self.session.state if self.session else "")
        if self._menu_panel is not None and self._menu_panel.is_alive():
            self._menu_panel.sync_live_state(force=True)
        if self._chat_panel is not None and self._chat_panel.is_alive():
            self._chat_panel.sync_live_state(force=True)

    def toggle_live(self):
        self.live = not self.live
        if self.session:
            if self.live:
                self.session.share.set()
            else:
                self.session.share.clear()
        self.last_frame = None
        self.draw(self.session.state if self.session else "")
        if self._menu_panel is not None and self._menu_panel.is_alive():
            self._menu_panel.sync_live_state(force=True)
        if self._chat_panel is not None and self._chat_panel.is_alive():
            self._chat_panel.sync_live_state(force=True)

    def toggle_gestures(self):
        if self._gestures_busy:
            return
        self._gestures_busy = True
        want_enable = not _gestures_active()
        if self.session is not None and want_enable:
            self.session.set_caption("Starting hand gestures...", done=True, persist=False)
        if self._menu_panel is not None and self._menu_panel.is_alive():
            self._menu_panel.sync_live_state(force=True)

        def _worker():
            res: dict = {}
            try:
                from features import hand_gestures as _hg
                dj = _get_desktop_jarvis()
                if want_enable:
                    run_fn = getattr(dj, "run_tool", None) if dj is not None else None
                    st_fn = (getattr(dj, "_report_status", None) if dj is not None else None) or (
                        (lambda msg, persist=False: self.session and self.session.set_caption(msg, done=True, persist=persist))
                    )
                    title_fn = getattr(dj, "_active_window_title", None) if dj is not None else None
                    exit_ev = getattr(dj, "APP_EXIT", None) if dj is not None else None
                    res = _hg.start_watcher(
                        run_tool_fn=run_fn,
                        status_cb=st_fn,
                        active_title_fn=title_fn,
                        toggle_mic_fn=lambda: (self.root.after(0, self.toggle_mic), not bool(self.mic_muted))[1],
                        app_exit_event=exit_ev,
                        persist_env=False,
                    )
                else:
                    res = _hg.stop_watcher(persist_env=False)
            except Exception as exc:
                res = {"ok": False, "error": str(exc) or type(exc).__name__}

            def _finish():
                self._gestures_busy = False
                if self.session is not None:
                    if not res.get("ok"):
                        err = str(res.get("error") or "Hand gestures failed.")
                        self.session.set_caption(err, done=True, persist=False)
                    elif want_enable:
                        self.session.set_caption(
                            "Gestures on: Open palm=Play/Pause, Lips=Mute/Unmute",
                            done=True,
                            persist=False,
                        )
                    else:
                        self.session.set_caption("Hand gestures off.", done=True, persist=False)
                self.last_frame = None
                self.draw(self.session.state if self.session else "")
                if self._menu_panel is not None and self._menu_panel.is_alive():
                    self._menu_panel.sync_live_state(force=True)
                if self._chat_panel is not None and self._chat_panel.is_alive():
                    self._chat_panel.sync_live_state(force=True)

            try:
                self.root.after(0, _finish)
            except Exception:
                self._gestures_busy = False

        threading.Thread(target=_worker, name="ToggleGestures", daemon=True).start()

    def set_accent(self, accent_name: str, save: bool = True) -> None:
        key = _apply_menu_accent(accent_name)
        self.accent = key
        self.args.accent = key
        if save:
            jarvis_config.save_ui_settings({"accent": key})
        self.last_frame = None
        self.draw(self.session.state if self.session else "")
        if self._menu_panel is not None and self._menu_panel.is_alive():
            self._menu_panel.refresh_theme()
        if self._chat_panel is not None and self._chat_panel.is_alive():
            self._chat_panel.refresh_theme()

    def set_fps(self, fps_val: float, save: bool = True) -> None:
        clamped = round(max(0.1, min(2.0, float(fps_val))), 2)
        self.fps = clamped
        self.args.fps = clamped
        dj = _get_desktop_jarvis()
        if dj is not None and hasattr(dj, "set_live_fps"):
            dj.set_live_fps(clamped)
        if save:
            jarvis_config.save_ui_settings({"fps": clamped})
        if self._menu_panel is not None and self._menu_panel.is_alive():
            self._menu_panel.sync_live_state(force=True)

    def set_voice(self, voice_name: str, save: bool = True) -> None:
        saved = jarvis_config.save_ui_settings({"voice": voice_name}) if save else {"voice": voice_name}
        v = str(saved["voice"])
        self.voice = v
        self.args.voice = v
        os.environ["GEMINI_LIVE_VOICE"] = v
        if self._menu_panel is not None and self._menu_panel.is_alive():
            self._menu_panel._settings_status_msg = f"Selected voice '{v}' — click Save & Reconnect to apply."
            self._menu_panel.sync_live_state(force=True)

    def set_spoken_speed(self, speed_val: float, save: bool = True) -> None:
        clamped = round(max(0.75, min(1.50, float(speed_val))), 2)
        self.spoken_speed = clamped
        self.args.spoken_speed = clamped
        dj = _get_desktop_jarvis()
        if dj is not None and hasattr(dj, "set_spoken_speed"):
            dj.set_spoken_speed(clamped)
        if self.session is not None and self.session._player is not None and hasattr(self.session._player, "set_speed"):
            self.session._player.set_speed(clamped)
        if save:
            jarvis_config.save_ui_settings({"spoken_speed": clamped})
        if self._menu_panel is not None and self._menu_panel.is_alive():
            self._menu_panel._settings_status_msg = f"Spoken speed set to {clamped:g}x (live)."
            self._menu_panel.sync_live_state(force=True)

    def set_startup_flag(self, key: str, value: bool) -> None:
        if key not in ("start_replies", "start_mic_muted", "start_live_screen"):
            return
        jarvis_config.save_ui_settings({key: bool(value)})
        if self._menu_panel is not None and self._menu_panel.is_alive():
            self._menu_panel._settings_status_msg = "Startup default saved ✓"

    def apply_saved_settings(self, cfg: dict[str, object], reconnect_if_needed: bool = False) -> None:
        self.set_accent(str(cfg.get("accent", "ultramarine")), save=False)
        self.set_fps(float(cfg.get("fps", 0.5)), save=False)
        self.set_spoken_speed(float(cfg.get("spoken_speed", 1.0)), save=False)
        self.voice = str(cfg.get("voice", "Aoede"))
        self.args.voice = self.voice
        self.custom_live_prompt = str(cfg.get("custom_live_prompt", ""))
        self.args.custom_live_prompt = self.custom_live_prompt
        os.environ["GEMINI_LIVE_VOICE"] = self.voice
        if reconnect_if_needed:
            self.reconnect_session()

    def reconnect_session(self):
        if self.closing:
            return
        self._session_voice = self.voice
        self._session_prompt = self.custom_live_prompt
        if self.worker and self.worker.is_alive() and self.session:
            self._restart_session = True
            self.session.stop.set()
        else:
            self.start()

    def _open_about(self):
        if self.closing:
            return
        self.open_menu("about")

    def _open_key_setup(self):
        if self.closing:
            return
        self.close_menu(animate=False)
        if jarvis_config.show_api_key_setup_dialog(parent=self.root, force=True):
            self.reconnect_session()

    def _screen_size(self) -> tuple[int, int]:
        return max(EXPANDED_WIDTH, int(self.root.winfo_screenwidth())), max(HEIGHT, int(self.root.winfo_screenheight()))

    def _clamp_mascot_pos(self, mascot_x: int, top: int) -> tuple[int, int]:
        """Clamp mascot box inside visible screen bounds while staying clear of the (0, 0) failsafe corner."""
        sw, sh = self._screen_size()
        min_mx = 8
        max_mx = max(min_mx, sw - WIDTH - 8)
        min_top = 8
        max_top = max(min_top, sh - HEIGHT - 8)
        return max(min_mx, min(max_mx, round(mascot_x))), max(min_top, min(max_top, round(top)))

    def _choose_layout(self, mascot_x: int) -> str:
        """Pick inward pill expansion direction near left/right screen edges, centered otherwise."""
        sw, _ = self._screen_size()
        margin = (PILL_WIDTH - WIDTH) // 2 + 4
        if mascot_x < margin:
            return "right"
        if mascot_x > sw - WIDTH - margin:
            return "left"
        return "center"

    def _set_mascot_pos(self, mascot_x: int, top: int) -> None:
        """Update clamped mascot position, adaptive layout, and derived window origin self.left."""
        mx, ty = self._clamp_mascot_pos(mascot_x, top)
        layout = self._choose_layout(mx)
        self.mascot_x = mx
        self.top = ty
        self.layout = layout
        self.left = mx - _layout_coords(layout)["icon_x"]

    def _visible_x_span(self) -> tuple[int, int]:
        """Return screen (left_x, right_x) of the currently visible pill/mascot."""
        if self.layout == "right":
            return self.mascot_x, self.mascot_x + self.vis_width
        if self.layout == "left":
            return self.mascot_x + WIDTH - self.vis_width, self.mascot_x + WIDTH
        cx = self.mascot_x + WIDTH // 2
        return cx - self.vis_width // 2, cx + self.vis_width // 2

    def _caption_pos(self, card_w: int, card_h: int, alpha: float | None = None) -> tuple[int, int]:
        """Compute clamped caption top-left centered below the mascot (and below 'Talk or type' pill when shown)."""
        sw, sh = self._screen_size()
        center_x = self.mascot_x + WIDTH // 2
        cap_left = max(4, min(max(4, sw - card_w - 4), center_x - card_w // 2))
        a = self._cap_alpha if alpha is None else alpha
        slide = round((1.0 - a) * 5)
        pill_vis = bool(self.chat_open and not self.menu_open and self._chat_panel is not None and self._chat_panel.is_visible())
        if pill_vis:
            _, pill_y = self._quick_pill_pos()
            if pill_y >= self.top + HEIGHT - 6:
                below_y = pill_y + QUICK_WIN_H + 1
                if below_y + card_h <= sh - 44:
                    return cap_left, below_y + slide
                if (self.top - card_h + 2) >= 4:
                    return cap_left, self.top - card_h + 2 - slide
                return cap_left, min(max(4, sh - card_h - 4), below_y) + slide
            above_y = pill_y - card_h - 1
            if above_y >= 4:
                return cap_left, above_y - slide
        below_y = self.top + HEIGHT - 2
        if below_y + card_h > sh - 48 and (self.top - card_h + 2) >= 4:
            cap_y = self.top - card_h + 2 - slide
        else:
            cap_y = min(max(4, sh - card_h - 4), below_y) + slide
        return cap_left, cap_y

    def _init_caption_window(self):
        """Create or recreate the click-through caption overlay window and native HWND."""
        old_win = getattr(self, "caption_win", None)
        if old_win is not None:
            try:
                old_win.destroy()
            except Exception:
                pass
        cap_win = self.caption_win = tk.Toplevel(self.root)
        cap_win.title("JarvisCaption")
        cap_win.overrideredirect(True)
        cap_win.attributes("-topmost", True)
        cap_win.protocol("WM_DELETE_WINDOW", lambda: None)
        cap_bx, cap_by = self._caption_pos(1, 1, alpha=1.0)
        cap_win.geometry(f"1x1+{cap_bx}+{cap_by}")
        self.caption_hwnd = layered_window.enable(cap_win, click_through=True)
        self._cap_last_draw = None

    def resize(self, expanded):
        self.expanded = expanded
        self.anim = 1.0 if expanded else 0.0
        self.vis_width = EXPANDED_WIDTH if expanded else WIDTH

    def start(self):
        self._session_voice = self.voice
        self._session_prompt = self.custom_live_prompt
        try:
            session = self.session = self.session_factory(self.live, muted=self.muted, mic_muted=self.mic_muted)
        except TypeError:
            session = self.session = self.session_factory(self.live, muted=self.muted)
            if hasattr(session, "set_mic_muted"):
                session.set_mic_muted(self.mic_muted)
        if hasattr(session, "restore_target_focus_fn"):
            session.restore_target_focus_fn = self._restore_target_focus_for_ui
        if hasattr(session, "get_chat_hwnd_fn"):
            session.get_chat_hwnd_fn = self._get_chat_hwnd
        if hasattr(session, "get_chat_hwnds_fn"):
            session.get_chat_hwnds_fn = self._get_chat_hwnds
        session.toggle_mic_fn = lambda: self.root.after(0, self.toggle_mic)

        def run():
            try:
                asyncio.run(self.run_session(session, self.args))
            except Exception as exc:
                session.error = str(exc) or type(exc).__name__

        self.worker = threading.Thread(target=run, name="Jarvis", daemon=True)
        self.worker.start()

    def quit(self):
        now = time.monotonic()
        self.closing = True
        if self._implode_start is None:
            self._implode_start = now
        if not self._force_quit_at:
            self._force_quit_at = now + max(self._implode_dur + 0.15, 0.60)
        self.close_menu(animate=False)
        if self._chat_panel is not None:
            self._chat_panel.destroy()
            self._chat_panel = None
        if self._file_chooser is not None:
            self._file_chooser.destroy()
            self._file_chooser = None
        if self._hologram_view is not None:
            self._hologram_view.destroy()
            self._hologram_view = None
        self._chat_hwnd = None
        self._chat_hwnds = ()
        self.chat_open = False
        hg = _get_hand_gestures()
        if hg is not None and hasattr(hg, "stop_watcher"):
            try:
                hg.stop_watcher(persist_env=False)
            except Exception:
                pass
        dj = _get_desktop_jarvis()
        if dj is not None and getattr(dj, "APP_EXIT", None) is not None:
            dj.APP_EXIT.set()
        if self.session:
            self.session.stop.set()

    def _hit_zone(self, lx, ly):
        cfg = _layout_coords(self.layout)
        px = lx - PAD_X
        if abs(lx - cfg["icon_cx"]) <= WIDTH // 2 and 0 <= ly <= HEIGHT:
            return "cloud"
        if self.anim < 0.85:
            return None
        if (px - cfg["mic_x"])**2 + (ly - MIC_Y)**2 <= 22**2:
            return "mic"
        if (px - cfg["speaker_x"])**2 + (ly - SPEAKER_Y)**2 <= 22**2:
            return "speaker"
        if (px - cfg["live_x"])**2 + (ly - LIVE_Y)**2 <= 22**2:
            return "live"
        if (px - cfg["chat_x"])**2 + (ly - CHAT_Y)**2 <= 22**2:
            return "chat"
        if (px - cfg["menu_x"])**2 + (ly - MENU_Y)**2 <= 22**2:
            return "menu"
        if (px - cfg["close_x"])**2 + (ly - CLOSE_Y)**2 <= 22**2:
            return "close"
        return None

    def _activate_zone(self, zone):
        if zone == "mic":
            self.toggle_mic()
            return
        if zone == "speaker":
            self.toggle_speaker()
            return
        if zone == "chat":
            self.toggle_chat()
            return
        if zone == "menu":
            self.toggle_menu()
            return
        if zone == "cloud":
            if self.session:
                self.session.stop.set()
            else:
                self.start()
        elif zone == "close":
            self.quit()
        elif zone == "live":
            self.toggle_live()

    def click(self, event):
        if self.closing:
            return
        lx = event.x_root - self.left if getattr(event, "x_root", None) is not None else event.x
        ly = event.y_root - self.top if getattr(event, "y_root", None) is not None else event.y
        zone = self._hit_zone(lx, ly)
        if zone:
            self._activate_zone(zone)

    def _sync_window_pos(self, redraw: bool = False):
        """Sync Tk geometry plus main and caption layered windows to current (mascot_x, top, layout)."""
        try:
            self.root.geometry(f"+{self.left}+{self.top}")
        except Exception:
            pass
        if redraw:
            state = ""
            if self.session:
                state = "Stopping" if self.session.stop.is_set() else self.session.state
            self.draw(state, blink=0.0)
            self.last_frame = None
        elif self._last_frame_img is not None:
            try:
                layered_window.present(self.hwnd, self._last_frame_img, self.left, self.top)
            except Exception:
                pass
        if self._last_cap_card is not None and self._cap_alpha > 0.01 and self._cap_text and layered_window.is_valid(self.caption_hwnd):
            try:
                cap_left, cap_y = self._caption_pos(self._last_cap_card.width, self._last_cap_card.height)
                layered_window.present(self.caption_hwnd, self._last_cap_card, cap_left, cap_y)
            except Exception:
                pass
        if self.chat_open and self._chat_panel is not None and self._chat_panel.is_alive():
            self._chat_panel.sync_position()
        if self._file_chooser is not None and self._file_chooser.is_visible():
            self._file_chooser.sync_position()
        if self._hologram_view is not None and self._hologram_view.is_visible():
            self._hologram_view.sync_position()

    def _on_press(self, event):
        if self.closing:
            return
        lx = event.x_root - self.left
        ly = event.y_root - self.top
        zone = self._hit_zone(lx, ly)
        in_pill = self.anim >= 0.85 and PAD_X <= lx <= PAD_X + PILL_WIDTH and abs(ly - PILL_CY) <= 30
        if zone is None and not in_pill:
            self._drag_origin = None
            self._dragging = False
            self._drag_moved = False
            return
        self._drag_origin = (event.x_root, event.y_root, self.mascot_x, self.top, lx, ly)
        self._dragging = True
        self._drag_moved = False

    def _on_drag(self, event):
        if not self._dragging or self._drag_origin is None or self.closing:
            return
        sx, sy, s_mx, s_top, _, _ = self._drag_origin
        dx = event.x_root - sx
        dy = event.y_root - sy
        if not self._drag_moved:
            if dx * dx + dy * dy < 25:
                return
            self._drag_moved = True
            self.hover_btn = None
            self.expanded = False
            self._in_bar_prev = False
            if self.menu_open and (self._menu_panel is None or getattr(self._menu_panel, "_view_mode", "menu") == "menu"):
                self.close_menu(animate=False)
            try:
                self.root.configure(cursor="fleur")
            except Exception:
                pass
        old_layout = self.layout
        old_mx, old_top = self.mascot_x, self.top
        self._set_mascot_pos(s_mx + dx, s_top + dy)
        if self.mascot_x != old_mx or self.top != old_top or self.layout != old_layout:
            self._sync_window_pos(redraw=(self.layout != old_layout))

    def _on_release(self, event):
        was_moved = self._drag_moved
        origin = self._drag_origin
        self._dragging = False
        self._drag_moved = False
        self._drag_origin = None
        try:
            self.root.configure(cursor="hand2")
        except Exception:
            pass
        if self.closing or was_moved or origin is None:
            return
        lx = event.x_root - self.left
        ly = event.y_root - self.top
        zone = self._hit_zone(lx, ly) or self._hit_zone(origin[4], origin[5])
        if zone:
            self._activate_zone(zone)

    def draw(self, state, blink=0.0, implode=0.0):
        if getattr(self, "_fullscreen_hidden", False) and not implode:
            return
        ease = max(0.0, min(1.08, self.anim))
        self.vis_width = round(WIDTH + (PILL_WIDTH - WIDTH) * min(1.0, ease))
        if self.vis_width % 2:
            self.vis_width += 1
        frame = render_frame(
            EXPANDED_WIDTH, state, self.live, self.muted, self.mic_muted,
            self.hover_btn, progress=ease, bounce_y=self._bounce_y, blink=blink, implode=implode,
            layout=self.layout, menu_open=self.menu_open, accent=self.accent, chat_open=self.chat_open,
            monitor_count=self.monitor_count,
        )
        self._last_frame_img = frame
        layered_window.present(self.hwnd, frame, self.left, self.top)

    def tick(self):
        now = time.monotonic()
        dj = _get_desktop_jarvis()
        if self.session and dj is not None and getattr(dj, "APP_EXIT", None) is not None and dj.APP_EXIT.is_set():
            if self._implode_start is None:
                self._implode_start = now
            if not self.closing:
                self.quit()
        if self.worker and not self.worker.is_alive():
            error = self.session.error
            self.worker = self.session = None
            if self._restart_session and not self.closing:
                self._restart_session = False
                self.start()
            elif error and not self.closing:
                if jarvis_config.is_api_key_error(error):
                    retry = messagebox.askyesno(
                        "Jarvis-Beta — API Key Issue",
                        f"{error}\n\nWould you like to update your Gemini API keys now?",
                        parent=self.root,
                    )
                    if retry and jarvis_config.show_api_key_setup_dialog(
                        parent=self.root, force=True, initial_error=error
                    ):
                        self.start()
                    else:
                        self.quit()
                else:
                    messagebox.showerror("Jarvis", error, parent=self.root)
        imploding = self._implode_start is not None
        implode_u = min(1.0, (now - self._implode_start) / self._implode_dur) if imploding else 0.0
        implode_done = (not imploding) or (implode_u >= 1.0)
        if self._menu_panel is not None and not self._menu_panel.is_alive():
            self._stop_genie(hide_window=True)
            self._menu_panel = None
            if self.menu_open:
                self.menu_open = False
                self.last_frame = None
        if self._chat_panel is not None and not self._chat_panel.is_alive():
            self._chat_panel = None
            self._chat_hwnd = None
            self._chat_hwnds = ()
            if self.chat_open:
                self.chat_open = False
                self.last_frame = None
        worker_done = (not self.worker) or (self._force_quit_at > 0.0 and now >= self._force_quit_at)
        if self.closing and worker_done and implode_done:
            if self.worker and dj is not None and hasattr(dj, "_stop_ocr_worker"):
                try:
                    dj._stop_ocr_worker()
                except Exception:
                    pass
            self.close_menu(animate=False)
            if self._chat_panel is not None:
                self._chat_panel.destroy()
                self._chat_panel = None
            layered_window.present(self.hwnd, self._blank_1x1, self.left, self.top)
            if layered_window.is_valid(self.caption_hwnd):
                cap_bx, cap_by = self._caption_pos(1, 1, alpha=1.0)
                layered_window.present(self.caption_hwnd, self._blank_1x1, cap_bx, cap_by)
            self.root.destroy()
            return

        raw_dt = max(0.004, now - self._last_tick)
        dt = min(0.04, raw_dt)
        dt_cap = min(0.05, raw_dt)
        self._last_tick = now

        x, y = self.root.winfo_pointerxy()
        vis_l, vis_r = self._visible_x_span()
        in_hit = (not self._drag_moved) and (vis_l <= x <= vis_r) and ((self.top - 2) <= y <= (self.top + HEIGHT + 2))
        if in_hit:
            self._leave_until = now + 0.14
            target_expanded = True
        else:
            target_expanded = (not self._drag_moved) and (now < self._leave_until)

        if self.menu_open and not self._drag_moved and not imploding and not self.closing:
            if getattr(self._menu_panel, "_view_mode", "menu") == "menu":
                target_expanded = True
        hv_cur = getattr(self, "_hologram_view", None)
        holo_busy = bool(hv_cur is not None and hv_cur.is_animating())
        if holo_busy and hv_cur._anim_after_id is not None and not self.closing:
            self.root.after(32, self.tick)
            return
        if not holo_busy and (now - self._last_fg_poll_t) >= 0.25 and not self.closing:
            self._last_fg_poll_t = now
            self._capture_pre_chat_hwnd()
            self._update_fullscreen_visibility()
        if not holo_busy and (now - self._last_mon_poll_t) >= 0.15 and not self.closing:
            self._last_mon_poll_t = now
            self.monitor_count = _active_monitor_count()
        if self._fullscreen_hidden and not self.closing and not imploding:
            self.expanded = False
            self.anim = 0.0
            self.hover_btn = None
            if self._menu_panel is not None and self._menu_panel.is_alive():
                self._menu_panel.sync_live_state()
            self.root.after(45, self.tick)
            return

        hover_enter = in_hit and not self._in_bar_prev and not self.expanded
        self._in_bar_prev = in_hit
        self.expanded = target_expanded

        if hover_enter:
            self._bounce_v = -128.0
            if self._blink_t is None:
                self._blink_t = 0.0

        # Substepped plush damped spring for mascot hop + gentle squash/stretch
        if abs(self._bounce_y) >= 0.02 or abs(self._bounce_v) >= 0.4:
            sdt = dt / 4.0
            for _ in range(4):
                acc = -148.0 * self._bounce_y - 9.4 * self._bounce_v
                self._bounce_v += acc * sdt
                self._bounce_y += self._bounce_v * sdt
            if abs(self._bounce_y) < 0.03 and abs(self._bounce_v) < 0.6:
                self._bounce_y = 0.0
                self._bounce_v = 0.0

        # Smooth monotonic capsule open & close (collapses briskly during active drag so mascot sits neatly in corners)
        target = 1.0 if self.expanded else 0.0
        self._anim_v = 0.0
        if self.anim != target:
            rate = 26.0 if self._drag_moved else (15.0 if self.expanded else 13.5)
            self.anim += (target - self.anim) * (1.0 - math.exp(-rate * dt))
            if abs(target - self.anim) < 0.003:
                self.anim = target

        # Natural periodic eye blinking (with occasional double-blink)
        blink_val = 0.0
        if self._blink_t is not None:
            self._blink_t += dt
            dur = 0.17
            if self._blink_t >= dur:
                self._blink_t = None
                if self._double_blink:
                    self._double_blink = False
                    self._next_blink = now + 0.14
                else:
                    self._next_blink = now + random.uniform(2.6, 4.6)
                    self._double_blink = random.random() < 0.22
            else:
                u = self._blink_t / dur
                blink_val = math.sin(math.pi * u) ** 1.35
        elif now >= self._next_blink:
            self._blink_t = 0.0

        if imploding:
            self.expanded = False
            if self.anim > 0.0:
                self.anim += (0.0 - self.anim) * (1.0 - math.exp(-28.0 * dt))
                if self.anim < 0.005:
                    self.anim = 0.0
            step_q = max(0, min(_IMPLODE_STEPS, round(implode_u * _IMPLODE_STEPS)))
            frame_key = ("IMPLODE", step_q, round(self.anim, 2))
            if frame_key != self.last_frame:
                self.draw("", blink=0.0, implode=step_q / float(_IMPLODE_STEPS))
                self.last_frame = frame_key
        else:
            blink_q = max(0, min(10, round(blink_val * 10)))
            raw_hover = None if self._drag_moved else (self._hit_zone(x - self.left, y - self.top) if self.anim >= 0.85 else None)
            self.hover_btn = raw_hover if raw_hover in ("mic", "speaker", "live", "chat", "menu", "close") else None
            state = ""
            if self.session:
                state = "Stopping" if self.session.stop.is_set() else self.session.state

            frame_key = (
                state, self.live, self.layout, round(self.anim, 3), round(self._bounce_y, 2),
                blink_q, self.muted, self.mic_muted, self.hover_btn, self.menu_open,
                self.chat_open, min(10, self.monitor_count),
            )
            if frame_key != self.last_frame:
                self.draw(state, blink=blink_val)
                self.last_frame = frame_key
            if self._menu_panel is not None and self._menu_panel.is_alive():
                self._menu_panel.sync_live_state()
            if self._chat_panel is not None and self._chat_panel.is_alive():
                self._chat_panel.sync_live_state()

        # Interactive floating file chooser when multiple files match
        if self.session and hasattr(self.session, "get_file_chooser"):
            c_seq, c_payload = self.session.get_file_chooser()
            if c_seq != self._chooser_seq:
                self._chooser_seq = c_seq
                if self._file_chooser is not None and self._file_chooser.is_alive():
                    if c_payload and not self.closing and not self.menu_open and not self._fullscreen_hidden:
                        self._file_chooser.show_payload(c_payload)
                        self._cap_last_draw = None
                    else:
                        self._file_chooser.hide()
                        self._cap_last_draw = None
        chooser_anim = self._file_chooser.step_animation(dt) if (self._file_chooser is not None and self._file_chooser.is_visible()) else False

        # Opt-in Hologram File View (orbital recent-files carousel)
        if self.session and hasattr(self.session, "get_hologram_view"):
            h_seq, h_payload = self.session.get_hologram_view()
            if h_seq != self._hologram_seq:
                self._hologram_seq = h_seq
                hv = getattr(self, "_hologram_view", None)
                if hv is not None and hv.is_alive():
                    if h_payload and not self.closing and not self._fullscreen_hidden:
                        if self.menu_open:
                            self.close_menu(animate=False)
                        hv.show_payload(h_payload)
                        self._cap_last_draw = None
                    else:
                        hv.hide()
                        self._cap_last_draw = None
                    self.sync_monitor_count(force_menu=True)
        hv_cur = getattr(self, "_hologram_view", None)
        if hv_cur is not None and hv_cur.is_visible():
            if hv_cur._anim_after_id is None:
                hologram_anim = hv_cur.step_animation(dt)
            else:
                hologram_anim = hv_cur.is_animating()
        else:
            hologram_anim = False

        # Smooth letter-by-letter caption transition below the mascot
        if self.session and hasattr(self.session, "get_caption"):
            cap_state = self.session.get_caption()
            if len(cap_state) >= 4:
                seq, cap_txt, cap_done, cap_persist = cap_state[:4]
            else:
                seq, cap_txt, cap_done = cap_state[:3]
                cap_persist = False
            if seq != self._cap_seq:
                self._cap_seq = seq
                if cap_txt:
                    prev_norm = " ".join(self._cap_text.split()).lower()
                    curr_norm = " ".join(cap_txt.split()).lower()
                    self._cap_persist = bool(cap_persist)
                    if prev_norm and prev_norm == curr_norm:
                        self._cap_done = cap_done
                        if self._cap_persist:
                            self._cap_hide_at = float("inf")
                        else:
                            hold = max(2.2, min(4.8, 1.4 + 0.03 * len(cap_txt))) if cap_done else 8.0
                            self._cap_hide_at = max(self._cap_hide_at, now + hold)
                    else:
                        if self._cap_done and not cap_done:
                            new_turn = not curr_norm.startswith(prev_norm)
                        else:
                            new_turn = not _is_continuing_caption(self._cap_text, cap_txt)
                        old_txt_len = len(self._cap_text)
                        old_total_px = self._cap_total_px
                        new_total_px = _caption_parts(cap_txt)[4]
                        if new_turn:
                            self._cap_reveal_px = 0.0
                        elif old_total_px > 0.0 and new_total_px < old_total_px - 24.0:
                            est_delta_px = max(72.0, min(280.0, max(1, len(cap_txt) - old_txt_len) * 14.0))
                            self._cap_reveal_px = max(0.0, new_total_px - _CAPTION_FEATHER - est_delta_px)
                        else:
                            self._cap_reveal_px = min(self._cap_reveal_px, new_total_px)
                        self._cap_text = cap_txt
                        self._cap_done = cap_done
                        self._cap_total_px = new_total_px
                        if self._cap_persist:
                            self._cap_hide_at = float("inf")
                        else:
                            hold = max(2.2, min(4.8, 1.4 + 0.03 * len(cap_txt))) if cap_done else 8.0
                            self._cap_hide_at = now + hold
                else:
                    self._cap_persist = False
                    self._cap_done = True
                    self._cap_hide_at = 0.0

        if self._cap_text and self._cap_reveal_px < self._cap_total_px:
            rem_px = max(0.0, self._cap_total_px - self._cap_reveal_px)
            reveal_speed = max(480.0, rem_px / 0.42)
            self._cap_reveal_px = min(self._cap_total_px, self._cap_reveal_px + reveal_speed * dt_cap)
            if self._cap_done and not self._cap_persist:
                self._cap_hide_at = max(self._cap_hide_at, now + 2.2)

        cap_target = 1.0 if (self._cap_text and (self._cap_persist or now < self._cap_hide_at) and not self.closing and not self.menu_open and not self._is_file_chooser_visible() and not self._is_hologram_visible()) else 0.0
        if self._cap_alpha != cap_target:
            rate = 30.0 if cap_target > self._cap_alpha else 10.0
            self._cap_alpha += (cap_target - self._cap_alpha) * (1.0 - math.exp(-rate * dt_cap))
            if abs(cap_target - self._cap_alpha) < 0.015:
                self._cap_alpha = cap_target
                if cap_target == 0.0:
                    self._cap_text = ""
                    self._cap_reveal_px = 0.0
                    self._cap_total_px = 0.0

        reveal_key = round(self._cap_reveal_px) if self._cap_reveal_px < self._cap_total_px else -1
        cap_key = (self._cap_text, round(self._cap_alpha, 2), reveal_key, self.left, self.top)
        if cap_key != self._cap_last_draw:
            if not self.closing and not layered_window.is_valid(self.caption_hwnd):
                try:
                    self._init_caption_window()
                except Exception:
                    pass
            try:
                if self._cap_alpha <= 0.01 or not self._cap_text:
                    self._last_cap_card = None
                    cap_bx, cap_by = self._caption_pos(1, 1, alpha=1.0)
                    layered_window.present(self.caption_hwnd, self._blank_1x1, cap_bx, cap_by)
                else:
                    card = render_caption(self._cap_text, reveal_px=self._cap_reveal_px)
                    if self._cap_alpha < 0.99:
                        card = card.copy()
                        card.putalpha(card.getchannel("A").point(_caption_alpha_lut(round(self._cap_alpha * 100))))
                    self._last_cap_card = card
                    cap_left, cap_y = self._caption_pos(card.width, card.height)
                    layered_window.present(self.caption_hwnd, card, cap_left, cap_y)
                self._cap_last_draw = cap_key
            except OSError as exc:
                if getattr(exc, "winerror", None) == 1400 and not self.closing:
                    try:
                        self._init_caption_window()
                    except Exception:
                        pass
                else:
                    print(f"[OVERLAY] caption draw skipped: {exc}", flush=True)
                    self._cap_last_draw = cap_key
            except Exception as exc:
                print(f"[OVERLAY] caption draw skipped: {exc}", flush=True)
                self._cap_last_draw = cap_key

        animating = (
            imploding
            or chooser_anim
            or hologram_anim
            or self.anim not in (0.0, 1.0)
            or self._anim_v != 0.0
            or self._bounce_y != 0.0
            or self._bounce_v != 0.0
            or self._blink_t is not None
            or self._cap_alpha != cap_target
            or (bool(self._cap_text) and self._cap_reveal_px < self._cap_total_px)
        )
        spent_ms = (time.monotonic() - now) * 1000.0
        target_ms = 6.0 if imploding else 8.0
        delay_ms = max(1, round(target_ms - spent_ms)) if animating else 24
        self.root.after(delay_ms, self.tick)

    def run(self):
        winmm = None
        if os.name == "nt":
            try:
                winmm = ct.WinDLL("winmm")
                winmm.timeBeginPeriod.argtypes = [wt.UINT]
                winmm.timeBeginPeriod.restype = wt.UINT
                winmm.timeEndPeriod.argtypes = [wt.UINT]
                winmm.timeEndPeriod.restype = wt.UINT
                winmm.timeBeginPeriod(1)
            except Exception:
                winmm = None
        try:
            self.tick()
            self.root.mainloop()
        finally:
            if winmm:
                try:
                    winmm.timeEndPeriod(1)
                except Exception:
                    pass


class _TextQueueBridge:
    """Thread-safe queue with optional zero-latency asyncio wakeup hook."""

    def __init__(self):
        self._q: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._loop = None
        self._evt = None

    def register_async_wake(self, loop, evt) -> None:
        with self._lock:
            self._loop = loop
            self._evt = evt
            pending = not self._q.empty()
        if pending:
            try:
                loop.call_soon_threadsafe(evt.set)
            except Exception:
                pass

    def put(self, item: str) -> None:
        self._q.put(item)
        with self._lock:
            lp, ev = self._loop, self._evt
        if lp is not None and ev is not None:
            try:
                lp.call_soon_threadsafe(ev.set)
            except Exception:
                pass

    def get_nowait(self) -> str:
        return self._q.get_nowait()

    def empty(self) -> bool:
        return self._q.empty()


class Session:
    """Thread-safe bridge between Overlay controls and desktop_jarvis.main."""

    def __init__(self, live: bool = False, muted: bool = True, mic_muted: bool = False):
        self.stop = threading.Event()
        self.share = threading.Event()
        if live:
            self.share.set()
        self.muted = muted
        self.mic_muted = mic_muted
        self.state = "Listening"
        self.error = None
        self._player = None
        self._cap_lock = threading.Lock()
        self.caption = ""
        self.caption_done = True
        self.caption_persist = False
        self.caption_seq = 0
        self.text_in_queue = _TextQueueBridge()
        self.restore_target_focus_fn = None
        self.get_chat_hwnd_fn = None
        self.get_chat_hwnds_fn = None
        self._chat_lock = threading.Lock()
        self.chat_history: list[dict] = []
        self.chat_seq = 0
        self._chat_next_id = 1
        self._active_voice_user_id: int | None = None
        self._active_reply_id: int | None = None
        self._active_status_id: int | None = None
        self._awaiting_chat_reply = False
        self._chooser_lock = threading.Lock()
        self.chooser_seq = 0
        self.chooser_payload: dict | None = None
        self._hologram_lock = threading.Lock()
        self.hologram_seq = 0
        self.hologram_payload: dict | None = None

    def set_file_chooser(self, payload: dict | None, *, advance_seq: bool = True) -> None:
        with self._chooser_lock:
            self.chooser_payload = dict(payload) if isinstance(payload, dict) else None
            if advance_seq:
                self.chooser_seq += 1

    def get_file_chooser(self) -> tuple[int, dict | None]:
        with self._chooser_lock:
            return self.chooser_seq, (dict(self.chooser_payload) if isinstance(self.chooser_payload, dict) else None)

    def set_hologram_view(self, payload: dict | None, *, advance_seq: bool = True) -> None:
        with self._hologram_lock:
            self.hologram_payload = dict(payload) if isinstance(payload, dict) else None
            if advance_seq:
                self.hologram_seq += 1

    def get_hologram_view(self) -> tuple[int, dict | None]:
        with self._hologram_lock:
            return self.hologram_seq, (dict(self.hologram_payload) if isinstance(self.hologram_payload, dict) else None)

    def set_muted(self, muted: bool):
        self.muted = muted
        if muted and self._player is not None:
            self._player.clear()

    def set_mic_muted(self, muted: bool):
        self.mic_muted = muted

    def set_caption(self, text: str, done: bool = False, persist: bool = False):
        clean = " ".join(text.split())
        if clean and len(clean) <= 600:
            try:
                _caption_parts(clean)
            except Exception:
                pass
        with self._cap_lock:
            self.caption = clean
            self.caption_done = done
            self.caption_persist = bool(persist) if clean else False
            self.caption_seq += 1

    def get_caption(self):
        with self._cap_lock:
            return self.caption_seq, self.caption, self.caption_done, self.caption_persist

    def send_user_text(self, text: str) -> str | None:
        clean = "\n".join(ln.rstrip() for ln in str(text or "").strip().splitlines()).strip()
        if not clean:
            return None
        with self._chat_lock:
            cid = self._chat_next_id
            self._chat_next_id += 1
            self._active_voice_user_id = None
            self._active_reply_id = None
            self._active_status_id = None
            self._awaiting_chat_reply = True
            self.chat_history.append({"id": cid, "role": "user", "text": clean, "done": True})
            if len(self.chat_history) > 120:
                self.chat_history = self.chat_history[-120:]
            self.chat_seq += 1
        self.text_in_queue.put(clean)
        return clean

    def record_user_speech(self, text: str, is_speech: bool = True) -> None:
        clean = " ".join(str(text or "").split())
        if not clean or not is_speech:
            return
        with self._chat_lock:
            if (
                self._active_voice_user_id is not None
                and self.chat_history
                and self.chat_history[-1].get("id") == self._active_voice_user_id
                and self.chat_history[-1].get("role") == "user"
            ):
                if self.chat_history[-1].get("text") == clean:
                    return
                self.chat_history[-1]["text"] = clean
            else:
                cid = self._chat_next_id
                self._chat_next_id += 1
                self._active_voice_user_id = cid
                self._active_reply_id = None
                self.chat_history.append({"id": cid, "role": "user", "text": clean, "done": True})
                if len(self.chat_history) > 120:
                    self.chat_history = self.chat_history[-120:]
            self.chat_seq += 1

    def record_reply(self, text: str, done: bool = False, persist: bool = False, is_status: bool = False) -> None:
        self.set_caption(text, done, persist=persist)
        clean = " ".join(str(text or "").split())
        with self._chat_lock:
            if is_status:
                if not clean:
                    if self._active_status_id is not None:
                        self.chat_history = [m for m in self.chat_history if m.get("id") != self._active_status_id]
                        self._active_status_id = None
                        self.chat_seq += 1
                    return
                if clean.lower() == "stopped.":
                    self._awaiting_chat_reply = False
                if (
                    self._active_status_id is not None
                    and self.chat_history
                    and self.chat_history[-1].get("id") == self._active_status_id
                    and self.chat_history[-1].get("role") == "status"
                ):
                    if self.chat_history[-1].get("text") == clean:
                        return
                    self.chat_history[-1]["text"] = clean
                else:
                    if self.chat_history and self.chat_history[-1].get("role") == "status" and self.chat_history[-1].get("text") == clean:
                        return
                    sid = self._chat_next_id
                    self._chat_next_id += 1
                    self._active_status_id = sid
                    self.chat_history.append({"id": sid, "role": "status", "text": clean, "done": True})
                    if len(self.chat_history) > 120:
                        self.chat_history = self.chat_history[-120:]
                self.chat_seq += 1
                return

            self._awaiting_chat_reply = False
            self._active_voice_user_id = None
            self._active_status_id = None
            if not clean:
                if done:
                    self._active_reply_id = None
                return
            if (
                self._active_reply_id is not None
                and self.chat_history
                and self.chat_history[-1].get("id") == self._active_reply_id
                and self.chat_history[-1].get("role") == "jarvis"
            ):
                self.chat_history[-1]["text"] = clean
                self.chat_history[-1]["done"] = bool(done)
            else:
                rid = self._chat_next_id
                self._chat_next_id += 1
                self._active_reply_id = None if done else rid
                self.chat_history.append({"id": rid, "role": "jarvis", "text": clean, "done": bool(done)})
                if len(self.chat_history) > 120:
                    self.chat_history = self.chat_history[-120:]
            if done:
                self._active_reply_id = None
            self.chat_seq += 1

    def clear_chat(self) -> None:
        with self._chat_lock:
            self.chat_history.clear()
            self._active_voice_user_id = None
            self._active_reply_id = None
            self._active_status_id = None
            self._awaiting_chat_reply = False
            self.chat_seq += 1

    def get_chat_snapshot(self) -> tuple[int, list[dict], bool]:
        with self._chat_lock:
            return self.chat_seq, [dict(m) for m in self.chat_history], bool(self._awaiting_chat_reply)


async def run_session(session: Session, args):
    """Run desktop_jarvis.main with overlay state, captions, speaker/mic mute, and stop hooks."""
    import desktop_jarvis
    desktop_jarvis.APP_EXIT.clear()

    orig_player_cls = desktop_jarvis.AudioPlayer
    orig_run_tool = desktop_jarvis.run_tool
    orig_input_stream = desktop_jarvis.sd.RawInputStream

    class OverlayAudioPlayer(orig_player_cls):
        def __init__(self, *p_args, **p_kwargs):
            super().__init__(*p_args, **p_kwargs)
            session._player = self

        def push(self, pcm: bytes):
            if session.muted:
                return
            session.state = "Speaking"
            super().push(pcm)

    def handle_reply(text: str, done: bool, persist: bool = False, is_status: bool = False):
        session.record_reply(text, done, persist=persist, is_status=is_status)
        if not session.stop.is_set() and session.state != "Working":
            if not is_status and not done:
                session.state = "Replying" if session.muted else "Speaking"
            elif session.muted or is_status:
                session.state = "Listening"

    def handle_user_text(text: str, is_speech: bool = True):
        session.record_user_speech(text, is_speech=is_speech)

    def handle_file_chooser(payload: dict | None):
        session.set_file_chooser(payload)

    def handle_hologram_view(payload: dict | None):
        session.set_hologram_view(payload)

    def handle_toggle_mic() -> bool:
        new_state = not bool(session.mic_muted)
        fn = getattr(session, "toggle_mic_fn", None)
        if callable(fn):
            fn()
        elif hasattr(session, "set_mic_muted"):
            session.set_mic_muted(new_state)
        return new_state

    def muted_raw_input_stream(*s_args, **s_kwargs):
        orig_cb = s_kwargs.get("callback")
        if orig_cb is not None:
            def wrapped_cb(indata, frames, time_info, status):
                if session.mic_muted:
                    orig_cb(b"\x00" * len(indata), frames, time_info, status)
                else:
                    orig_cb(indata, frames, time_info, status)
            s_kwargs["callback"] = wrapped_cb
        return orig_input_stream(*s_args, **s_kwargs)

    _UI_INTERACT_TOOLS = frozenset({
        "click_ui_element", "click_tag", "click_screen", "type_text", "press_hotkey",
        "scroll_screen", "list_ui_elements", "delete_chat_message", "execute_goal", "see_screen",
    })

    def wrapped_run_tool(name, tool_args):
        session.state = "Working"
        restore_fn = getattr(session, "restore_target_focus_fn", None)
        hwnds_fn = getattr(session, "get_chat_hwnds_fn", None) or getattr(session, "get_chat_hwnd_fn", None)
        raw_h = hwnds_fn() if callable(hwnds_fn) else ()
        chat_hwnds = (int(raw_h),) if isinstance(raw_h, int) and raw_h else tuple(int(h) for h in (raw_h or ()) if h)
        primary_chat_hwnd = chat_hwnds[0] if chat_hwnds else 0
        ducked = False
        orig_pg_click = getattr(desktop_jarvis.pyautogui, "click", None)
        try:
            if name in _UI_INTERACT_TOOLS and callable(restore_fn):
                restore_fn()
            if name == "see_screen" and chat_hwnds:
                ducked = _duck_hwnds_ctx_toggle(chat_hwnds, True)
            elif name in ("click_ui_element", "click_tag", "click_screen") and primary_chat_hwnd and callable(orig_pg_click) and os.name == "nt":
                def _shielded_click(*c_args, **c_kwargs):
                    cx = cy = None
                    if len(c_args) >= 2:
                        cx, cy = c_args[0], c_args[1]
                    elif "x" in c_kwargs and "y" in c_kwargs:
                        cx, cy = c_kwargs["x"], c_kwargs["y"]
                    c_ducked = False
                    if cx is not None and cy is not None:
                        try:
                            rc = wt.RECT()
                            u32_r = ct.WinDLL("user32", use_last_error=True)
                            u32_r.GetWindowRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
                            u32_r.GetWindowRect.restype = wt.BOOL
                            if u32_r.GetWindowRect(wt.HWND(primary_chat_hwnd), ct.byref(rc)):
                                if rc.left <= float(cx) <= rc.right and rc.top <= float(cy) <= rc.bottom:
                                    c_ducked = _duck_hwnds_ctx_toggle(chat_hwnds, True)
                                    time.sleep(0.015)
                        except Exception:
                            pass
                    try:
                        return orig_pg_click(*c_args, **c_kwargs)
                    finally:
                        if c_ducked:
                            _duck_hwnds_ctx_toggle(chat_hwnds, False)

                desktop_jarvis.pyautogui.click = _shielded_click
            return orig_run_tool(name, tool_args)
        finally:
            if orig_pg_click is not None and getattr(desktop_jarvis.pyautogui, "click", None) is not orig_pg_click:
                desktop_jarvis.pyautogui.click = orig_pg_click
            if ducked and chat_hwnds:
                _duck_hwnds_ctx_toggle(chat_hwnds, False)
            if not session.stop.is_set():
                session.state = "Listening"

    desktop_jarvis.AudioPlayer = OverlayAudioPlayer
    desktop_jarvis.run_tool = wrapped_run_tool
    desktop_jarvis.sd.RawInputStream = muted_raw_input_stream

    async def watch_stop(main_task: asyncio.Task):
        while not session.stop.is_set() and not desktop_jarvis.APP_EXIT.is_set():
            if session.state == "Speaking" and session._player is not None:
                with session._player._tlock:
                    empty = len(session._player._buf) == 0
                if empty:
                    session.state = "Listening"
            await asyncio.sleep(0.05)
        if desktop_jarvis.APP_EXIT.is_set():
            session.stop.set()
        main_task.cancel()

    async def run_main():
        import inspect
        if hasattr(desktop_jarvis, "set_live_fps"):
            desktop_jarvis.set_live_fps(args.fps)
        if hasattr(desktop_jarvis, "set_spoken_speed"):
            desktop_jarvis.set_spoken_speed(getattr(args, "spoken_speed", 1.0))
        kw = dict(live_screen=session.share.is_set(), fps=args.fps, model=args.model)
        params = inspect.signature(desktop_jarvis.main).parameters.values()
        if any(p.name == "on_reply" or p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
            kw["on_reply"] = handle_reply
        if any(p.name == "text_input_queue" or p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
            kw["text_input_queue"] = session.text_in_queue
        if any(p.name == "on_user_text" or p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
            kw["on_user_text"] = handle_user_text
        if any(p.name == "on_file_chooser" or p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
            kw["on_file_chooser"] = handle_file_chooser
        if any(p.name == "on_hologram_view" or p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
            kw["on_hologram_view"] = handle_hologram_view
        if any(p.name == "on_toggle_mic" or p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
            kw["on_toggle_mic"] = handle_toggle_mic
        await desktop_jarvis.main(**kw)

    try:
        main_task = asyncio.create_task(run_main())
        watcher = asyncio.create_task(watch_stop(main_task))
        try:
            await main_task
        except asyncio.CancelledError:
            pass
        finally:
            watcher.cancel()
            try:
                await watcher
            except asyncio.CancelledError:
                pass
    finally:
        session.set_file_chooser(None)
        session.set_hologram_view(None)
        desktop_jarvis.AudioPlayer = orig_player_cls
        desktop_jarvis.run_tool = orig_run_tool
        desktop_jarvis.sd.RawInputStream = orig_input_stream
        session._player = None
