"""Top-center Windows voice control with 4x-supersampled Ultramarine Mascot UI, smooth bounce, and blinking eyes."""
import asyncio
import ctypes as ct
from ctypes import wintypes as wt
import math
import os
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
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

import layered_window

WIDTH = 120
HEIGHT = 132
PILL_WIDTH = 588
EXPANDED_WIDTH = 620
PAD_X = (EXPANDED_WIDTH - PILL_WIDTH) // 2
PILL_CY = HEIGHT // 2
CAPTION_TOP = 8 + HEIGHT - 2
CAPTION_MAX_W = 580
SCALE = 4
MIC_X, MIC_Y = 40, PILL_CY
SPEAKER_X, SPEAKER_Y = 88, PILL_CY
CLOSE_X, CLOSE_Y = 552, PILL_CY
LIVE_RECT = (358, PILL_CY - 20, 508, PILL_CY + 20)
MASCOT_SIZE = 115
MASCOT_PATH = Path(__file__).with_name("Curled Ultramarine Ribbon Mascot.png")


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


def _draw_bevel_pill(target: Image.Image, box, radius: int, stops, top_rim_alpha=125, bot_rim_alpha=18, rim_rgb=(220, 236, 255)):
    """Composite a solid 3D vertically shaded & rim-lit rounded pill onto target."""
    x1, y1, x2, y2 = (round(v) for v in box)
    bw, bh = max(1, x2 - x1), max(1, y2 - y1)
    fill_img = _vgrad(bw, bh, stops)
    mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, bw - 1, bh - 1), radius, fill=255)
    body = Image.new("RGBA", (bw, bh))
    body.paste(fill_img, (0, 0), mask)

    # Top-bright -> bottom-subtle 3D specular rim highlight
    rim = Image.new("RGBA", (bw, bh))
    ImageDraw.Draw(rim).rounded_rectangle((0, 0, bw - 1, bh - 1), radius, outline=(*rim_rgb, 255), width=max(1, round(1.25 * SCALE)))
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


@lru_cache(maxsize=128)
def _pill_backdrop_1x(width: int, alpha_scale: float = 1.0):
    """4x-supersampled matte dark charcoal (#1c1c1c) 3D bar matching the reference theme."""
    hi_w, hi_h = width * SCALE, HEIGHT * SCALE
    layer = Image.new("RGBA", (hi_w, hi_h))

    shadow = Image.new("RGBA", (hi_w, hi_h))
    ImageDraw.Draw(shadow).rounded_rectangle(
        (4*SCALE, (PILL_CY - 28)*SCALE, hi_w - 4*SCALE, (PILL_CY + 32)*SCALE), 30*SCALE,
        fill=(0, 0, 0, round(150 * alpha_scale)),
    )
    layer.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(radius=2.5*SCALE)))

    ImageDraw.Draw(layer).rounded_rectangle(
        (4*SCALE, (PILL_CY - 30)*SCALE, hi_w - 4*SCALE, (PILL_CY + 30)*SCALE), 30*SCALE,
        fill=(24, 24, 24, 255),
    )
    _draw_bevel_pill(
        layer,
        (5*SCALE, (PILL_CY - 29)*SCALE, hi_w - 5*SCALE, (PILL_CY + 29)*SCALE),
        29 * SCALE,
        stops=[
            (0.0, (32, 32, 34, 255)),
            (0.35, (28, 28, 28, 255)),
            (1.0, (24, 24, 24, 255)),
        ],
        top_rim_alpha=64,
        bot_rim_alpha=18,
        rim_rgb=(82, 82, 88),
    )
    out = layer.convert("RGBa").resize((width, HEIGHT), Image.Resampling.LANCZOS).convert("RGBA")
    if alpha_scale < 0.99:
        out.putalpha(out.getchannel("A").point(lambda p: round(p * alpha_scale)))
    return out


@lru_cache(maxsize=4)
def _pill_clip_mask_1x(width: int):
    """4x-supersampled interior alpha mask matching the solid 3D pill body."""
    hi_w, hi_h = width * SCALE, HEIGHT * SCALE
    mask = Image.new("L", (hi_w, hi_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (5 * SCALE, (PILL_CY - 29) * SCALE, hi_w - 5 * SCALE, (PILL_CY + 29) * SCALE),
        29 * SCALE,
        fill=255,
    )
    return mask.resize((width, HEIGHT), Image.Resampling.LANCZOS)


def _draw_mic_vector(canvas, draw, x, y, muted, hovered):
    s = SCALE
    if muted:
        stops = [(0.0, (32, 32, 34, 255)), (1.0, (20, 20, 22, 255))]
        rim_rgb, rim_a = (210, 210, 216), 115 if hovered else 75
        fg = (148, 148, 154, 255)
    elif hovered:
        stops = [(0.0, (47, 47, 50, 255)), (1.0, (30, 30, 32, 255))]
        rim_rgb, rim_a = (240, 240, 245), 135
        fg = (255, 255, 255, 255)
    else:
        stops = [(0.0, (38, 38, 40, 255)), (1.0, (24, 24, 26, 255))]
        rim_rgb, rim_a = (128, 128, 134), 72
        fg = (255, 255, 255, 255)
    _draw_bevel_disk(canvas, x, y, 20.5, stops, top_rim_alpha=rim_a, rim_rgb=rim_rgb)

    for dy, col in ((1.2, (14, 14, 16, 220)), (0.0, fg)):
        yy = y + dy
        draw.rounded_rectangle(((x - 4.3)*s, (yy - 12.2)*s, (x + 4.3)*s, (yy + 1.8)*s), round(4.3*s), fill=col)
        draw.arc(((x - 8.6)*s, (yy - 5.2)*s, (x + 8.6)*s, (yy + 6.8)*s), 0, 180, fill=col, width=round(2.5*s))
        draw.line((x*s, (yy + 6.8)*s, x*s, (yy + 11.4)*s), fill=col, width=round(2.5*s))
        draw.line(((x - 5.0)*s, (yy + 11.4)*s, (x + 5.0)*s, (yy + 11.4)*s), fill=col, width=round(2.5*s))
    if muted:
        draw.line(((x - 10.2)*s, (y + 11.2)*s, (x + 10.2)*s, (y - 9.0)*s), fill=(14, 14, 16, 220), width=round(2.8*s))
        draw.line(((x - 10.2)*s, (y + 10.0)*s, (x + 10.2)*s, (y - 10.2)*s), fill=(255, 255, 255, 255), width=round(2.8*s))


def _draw_speaker_vector(canvas, draw, x, y, muted, hovered):
    s = SCALE
    if muted:
        stops = [(0.0, (32, 32, 34, 255)), (1.0, (20, 20, 22, 255))]
        rim_rgb, rim_a = (190, 190, 196), 95 if hovered else 65
        fg = (152, 152, 158, 255)
    elif hovered:
        stops = [(0.0, (47, 47, 50, 255)), (1.0, (30, 30, 32, 255))]
        rim_rgb, rim_a = (240, 240, 245), 135
        fg = (255, 255, 255, 255)
    else:
        stops = [(0.0, (38, 38, 40, 255)), (1.0, (24, 24, 26, 255))]
        rim_rgb, rim_a = (128, 128, 134), 72
        fg = (255, 255, 255, 255)
    _draw_bevel_disk(canvas, x, y, 20.5, stops, top_rim_alpha=rim_a, rim_rgb=rim_rgb)

    for dy, col in ((1.2, (14, 14, 16, 220)), (0.0, fg)):
        yy = y + dy
        cone = [(x - 10.8, yy - 4.2), (x - 6.0, yy - 4.2), (x - 0.8, yy - 9.2), (x - 0.8, yy + 9.2), (x - 6.0, yy + 4.2), (x - 10.8, yy + 4.2)]
        draw.polygon([(px*s, py*s) for px, py in cone], fill=col)
        if not muted:
            draw.arc(((x - 4.8)*s, (yy - 6.6)*s, (x + 6.6)*s, (yy + 6.6)*s), -45, 45, fill=col, width=round(2.4*s))
            draw.arc(((x - 8.0)*s, (yy - 11.2)*s, (x + 11.4)*s, (yy + 11.2)*s), -45, 45, fill=col, width=round(2.4*s))
    if muted:
        for dy, col in ((1.2, (14, 14, 16, 220)), (0.0, (255, 255, 255, 255))):
            yy = y + dy
            draw.line(((x + 3.2)*s, (yy - 4.0)*s, (x + 10.4)*s, (yy + 4.0)*s), fill=col, width=round(2.6*s))
            draw.line(((x + 3.2)*s, (yy + 4.0)*s, (x + 10.4)*s, (yy - 4.0)*s), fill=col, width=round(2.6*s))


def _draw_close_vector(canvas, draw, x, y, hovered):
    s = SCALE
    if hovered:
        stops = [(0.0, (47, 47, 50, 255)), (1.0, (30, 30, 32, 255))]
        rim_rgb, rim_a = (240, 240, 245), 135
        fg = (255, 255, 255, 255)
    else:
        stops = [(0.0, (38, 38, 40, 255)), (1.0, (24, 24, 26, 255))]
        rim_rgb, rim_a = (128, 128, 134), 72
        fg = (248, 248, 252, 255)
    _draw_bevel_disk(canvas, x, y, 19.0, stops, top_rim_alpha=rim_a, rim_rgb=rim_rgb)

    r = 7.8
    for dy, col in ((1.2, (14, 14, 16, 220)), (0.0, fg)):
        yy = y + dy
        draw.line(((x - r)*s, (yy - r)*s, (x + r)*s, (yy + r)*s), fill=col, width=round(2.6*s))
        draw.line(((x - r)*s, (yy + r)*s, (x + r)*s, (yy - r)*s), fill=col, width=round(2.6*s))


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
        "live_rect": (LIVE_RECT[0] + rw_shift, LIVE_RECT[1], LIVE_RECT[2] + rw_shift, LIVE_RECT[3]),
        "close_x": CLOSE_X + rw_shift,
    }


@lru_cache(maxsize=64)
def _wings_1x(state: str, live: bool, muted: bool, mic_muted: bool, hover_btn, layout: str = "center"):
    """Render monochrome pure-black 3D wing controls + larger high-definition 1x typography for the given layout."""
    cfg = _layout_coords(layout)
    lw_s, rw_s = cfg["lw_shift"], cfg["rw_shift"]
    hi = (PILL_WIDTH * SCALE, HEIGHT * SCALE)
    canvas = Image.new("RGBA", hi)
    draw = ImageDraw.Draw(canvas)
    active = bool(state)

    _draw_mic_vector(canvas, draw, cfg["mic_x"], MIC_Y, mic_muted, hover_btn == "mic")
    _draw_speaker_vector(canvas, draw, cfg["speaker_x"], SPEAKER_Y, muted, hover_btn == "speaker")

    if mic_muted and (not active or state == "Listening"):
        st_text = "Mic muted"
        dot_rgb = (180, 180, 186)
        st_rgb = (232, 232, 236)
    else:
        st_text = state or "Standby"
        dot_rgb = (255, 255, 255) if active else (130, 130, 136)
        st_rgb = (255, 255, 255) if active else (215, 215, 220)

    # Monochrome 3D LED indicator dot
    draw.ellipse(((119 + lw_s) * SCALE, (PILL_CY + 6.5) * SCALE, (128 + lw_s) * SCALE, (PILL_CY + 15.5) * SCALE), fill=(14, 14, 16, 225))
    draw.ellipse(((119.5 + lw_s) * SCALE, (PILL_CY + 6) * SCALE, (127.5 + lw_s) * SCALE, (PILL_CY + 14) * SCALE), fill=(*dot_rgb, 255))
    draw.ellipse(((121.3 + lw_s) * SCALE, (PILL_CY + 7.4) * SCALE, (123.7 + lw_s) * SCALE, (PILL_CY + 9.8) * SCALE), fill=(255, 255, 255, 215))

    # Right wing: matte charcoal toggled Live chip + Close 3D cap
    lx1, ly1, lx2, ly2 = cfg["live_rect"]
    if live:
        chip_stops = [
            (0.0, (47, 47, 50, 255) if hover_btn == "live" else (38, 38, 40, 255)),
            (1.0, (30, 30, 32, 255) if hover_btn == "live" else (24, 24, 26, 255)),
        ]
        chip_rim, chip_rim_a = (242, 242, 248), 165 if hover_btn == "live" else 130
        chip_bot_a = 55
        chip_dot = (255, 255, 255)
        txt_rgb = (255, 255, 255)
        txt = "Live screen"
    else:
        chip_stops = [
            (0.0, (34, 34, 36, 255) if hover_btn == "live" else (28, 28, 30, 255)),
            (1.0, (22, 22, 24, 255) if hover_btn == "live" else (19, 19, 21, 255)),
        ]
        chip_rim, chip_rim_a = (135, 135, 142), 95 if hover_btn == "live" else 60
        chip_bot_a = 16
        chip_dot = (142, 142, 148)
        txt_rgb = (212, 212, 218)
        txt = "On demand"

    draw.rounded_rectangle(((lx1 - 1)*SCALE, (ly1 - 1)*SCALE, (lx2 + 1)*SCALE, (ly2 + 1)*SCALE), 21*SCALE, fill=(16, 16, 18, 225))
    _draw_bevel_pill(canvas, (lx1*SCALE, ly1*SCALE, lx2*SCALE, ly2*SCALE), 20*SCALE, chip_stops, top_rim_alpha=chip_rim_a, bot_rim_alpha=chip_bot_a, rim_rgb=chip_rim)
    draw.ellipse(((lx1 + 15) * SCALE, (PILL_CY - 4.8) * SCALE, (lx1 + 24.6) * SCALE, (PILL_CY + 4.8) * SCALE), fill=(*chip_dot, 255))
    draw.ellipse(((lx1 + 17) * SCALE, (PILL_CY - 3.2) * SCALE, (lx1 + 19.8) * SCALE, (PILL_CY - 0.4) * SCALE), fill=(255, 255, 255, 215))

    # Engraved vertical divider
    div_x = lx2 + 14.5
    draw.line((div_x * SCALE, (PILL_CY - 16) * SCALE, div_x * SCALE, (PILL_CY + 16) * SCALE), fill=(18, 18, 20, 235), width=round(1.2*SCALE))
    draw.line(((div_x + 1.5) * SCALE, (PILL_CY - 16) * SCALE, (div_x + 1.5) * SCALE, (PILL_CY + 16) * SCALE), fill=(72, 72, 78, 125), width=SCALE)
    _draw_close_vector(canvas, draw, cfg["close_x"], CLOSE_Y, hover_btn == "close")

    # Downsample vectors cleanly with premultiplied RGBa, THEN draw crisp 1x HD typography
    full = canvas.convert("RGBa").resize((PILL_WIDTH, HEIGHT), Image.Resampling.LANCZOS).convert("RGBA")
    _draw_hd_text(full, (119 + lw_s, PILL_CY - 13), "JARVIS", (13.5, True), (205, 205, 212), anchor="lm")
    _draw_hd_text(full, (134 + lw_s, PILL_CY + 10), st_text, (18.0, False), st_rgb, anchor="lm")
    _draw_hd_text(full, (lx1 + 32, PILL_CY), txt, (17.5, False), txt_rgb, anchor="lm")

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


def render_frame(width, state, live, muted=True, mic_muted=False, hover_btn=None, progress=None, bounce_y=0.0, blink=0.0, implode=0.0, layout: str = "center"):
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
            wing_hover = hover_btn if hover_btn in ("mic", "speaker", "live", "close") else None
            part_a, part_b = _wings_1x(state, live, muted, mic_muted, wing_hover, layout)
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


def _gdi_caption_mask(text: str, font_name: str = "Nirmala UI", height_px: int = 26, weight: int = 500, max_width: int = 532, ss: int = 4) -> Image.Image:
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
    while mask.height > 152 and len(words) > 6:
        words = words[max(2, len(words) // 4):]
        mask = _gdi_caption_mask("… " + " ".join(words), max_width=max_text_w)

    pad_x, pad_y = 22, 12
    card_w = max(120, mask.width + pad_x * 2)
    card_h = max(48, mask.height + pad_y * 2)
    margin_x, margin_top, margin_bot = 6, 4, 8
    w, h = card_w + margin_x * 2, card_h + margin_top + margin_bot

    hi_w, hi_h = w * SCALE, h * SCALE
    layer = Image.new("RGBA", (hi_w, hi_h))
    shadow = Image.new("RGBA", (hi_w, hi_h))
    radius = min(24, card_h // 2) * SCALE
    ImageDraw.Draw(shadow).rounded_rectangle(
        (margin_x*SCALE, (margin_top + 2)*SCALE, (w - margin_x)*SCALE, (h - margin_bot + 2)*SCALE),
        radius, fill=(0, 0, 0, 200),
    )
    layer.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(radius=2.5*SCALE)))
    ImageDraw.Draw(layer).rounded_rectangle(
        (margin_x*SCALE, margin_top*SCALE, (w - margin_x)*SCALE, (h - margin_bot)*SCALE),
        radius, fill=(0, 0, 0, 255),
    )
    _draw_bevel_pill(
        layer,
        ((margin_x + 1)*SCALE, (margin_top + 1)*SCALE, (w - margin_x - 1)*SCALE, (h - margin_bot - 1)*SCALE),
        max(4, radius - SCALE),
        stops=[(0.0, (5, 5, 6, 255)), (0.4, (1, 1, 2, 255)), (1.0, (0, 0, 0, 255))],
        top_rim_alpha=38, bot_rim_alpha=10, rim_rgb=(96, 104, 120),
    )
    card_bg = layer.convert("RGBa").resize((w, h), Image.Resampling.LANCZOS).convert("RGBA")

    tx = margin_x + (card_w - mask.width) // 2
    ty = margin_top + (card_h - mask.height) // 2
    full_card = card_bg.copy()
    sh_img = Image.new("RGBA", mask.size, (0, 0, 0, 0))
    sh_img.putalpha(mask.point(lambda p: round(p * 0.85)))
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
    sh_img.putalpha(vis_mask.point(lambda p: round(p * 0.85)))
    out.alpha_composite(sh_img, (tx, ty + 1))
    fg_img = Image.new("RGBA", vis_mask.size, (245, 248, 255, 0))
    fg_img.putalpha(vis_mask)
    out.alpha_composite(fg_img, (tx, ty))
    return out


class Overlay:
    def __init__(self, args, session_factory, run_session):
        self.args = args
        self.session_factory = session_factory
        self.run_session = run_session
        self.session = None
        self.worker = None
        self.closing = False
        self.live = args.live_screen
        self.muted = not getattr(args, "replies", False)
        self.mic_muted = False
        self.expanded = False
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
        # Pre-warm caches before first hover so initial open, bounce & blinks have zero stutter
        _pill_backdrop_1x(PILL_WIDTH, 1.0)
        _pill_clip_mask_1x(PILL_WIDTH)
        for q in range(11):
            _mascot_static_1x(q)
            _mascot_blink_2x_premul(q)
        _implode_grid()
        _mascot_implode_src(0)
        for s in range(_IMPLODE_STEPS + 1):
            _implode_cached_1x(0, s)
        for fq in range(11):
            _halo_faded_1x("#040406", False, fq)
            _halo_faded_1x("#ffffff", True, fq)
        for st in ("", "Listening"):
            _wings_1x(st, self.live, self.muted, self.mic_muted, None, "center")
        for hx, act in (("#040406", False), ("#d0d4dc", False), ("#ffffff", True)):
            _halo_premul(hx, act, False)
            _halo_premul(hx, act, True)
        self.hwnd = layered_window.enable(root)
        self.caption_hwnd = layered_window.enable(self.caption_win, click_through=True)
        self.draw("")
        cap_bx, cap_by = self._caption_pos(1, 1, alpha=1.0)
        layered_window.present(self.caption_hwnd, self._blank_1x1, cap_bx, cap_by)
        root.bind("<Button-1>", self._on_press)
        root.bind("<B1-Motion>", self._on_drag)
        root.bind("<ButtonRelease-1>", self._on_release)
        root.bind("<Button-3>", lambda _: self.quit())
        root.protocol("WM_DELETE_WINDOW", self.quit)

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
        """Compute clamped caption top-left centered on the mascot, flipping above near the bottom taskbar."""
        sw, sh = self._screen_size()
        center_x = self.mascot_x + WIDTH // 2
        cap_left = max(4, min(max(4, sw - card_w - 4), center_x - card_w // 2))
        a = self._cap_alpha if alpha is None else alpha
        slide = round((1.0 - a) * 5)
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
        try:
            session = self.session = self.session_factory(self.live, muted=self.muted, mic_muted=self.mic_muted)
        except TypeError:
            session = self.session = self.session_factory(self.live, muted=self.muted)
            if hasattr(session, "set_mic_muted"):
                session.set_mic_muted(self.mic_muted)

        def run():
            try:
                asyncio.run(self.run_session(session, self.args))
            except Exception as exc:
                session.error = str(exc) or type(exc).__name__

        self.worker = threading.Thread(target=run, name="Jarvis", daemon=True)
        self.worker.start()

    def quit(self):
        self.closing = True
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
        if (px - cfg["close_x"])**2 + (ly - CLOSE_Y)**2 <= 22**2:
            return "close"
        lx1, ly1, lx2, ly2 = cfg["live_rect"]
        if (lx1 - 2) <= px <= (lx2 + 2) and (ly1 - 3) <= ly <= (ly2 + 3):
            return "live"
        return None

    def _activate_zone(self, zone):
        if zone == "mic":
            self.mic_muted = not self.mic_muted
            if self.session and hasattr(self.session, "set_mic_muted"):
                self.session.set_mic_muted(self.mic_muted)
            self.draw(self.session.state if self.session else "")
            return
        if zone == "speaker":
            self.muted = not self.muted
            if self.session:
                self.session.set_muted(self.muted)
            self.draw(self.session.state if self.session else "")
            return
        if zone == "cloud":
            if self.session:
                self.session.stop.set()
            else:
                self.start()
        elif zone == "close":
            self.quit()
        elif zone == "live":
            self.live = not self.live
            if self.session:
                if self.live:
                    self.session.share.set()
                else:
                    self.session.share.clear()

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

    def _on_press(self, event):
        if self.closing:
            return
        lx = event.x_root - self.left
        ly = event.y_root - self.top
        zone = self._hit_zone(lx, ly)
        in_pill = self.anim >= 0.85 and PAD_X <= lx <= PAD_X + PILL_WIDTH and abs(ly - PILL_CY) <= 28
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
        ease = max(0.0, min(1.08, self.anim))
        self.vis_width = round(WIDTH + (PILL_WIDTH - WIDTH) * min(1.0, ease))
        if self.vis_width % 2:
            self.vis_width += 1
        frame = render_frame(
            EXPANDED_WIDTH, state, self.live, self.muted, self.mic_muted,
            self.hover_btn, progress=ease, bounce_y=self._bounce_y, blink=blink, implode=implode, layout=self.layout,
        )
        self._last_frame_img = frame
        layered_window.present(self.hwnd, frame, self.left, self.top)

    def tick(self):
        now = time.monotonic()
        dj = sys.modules.get("desktop_jarvis")
        if self.session and dj is not None and getattr(dj, "APP_EXIT", None) is not None and dj.APP_EXIT.is_set():
            if self._implode_start is None:
                self._implode_start = now
            self.quit()
        if self.worker and not self.worker.is_alive():
            error = self.session.error
            self.worker = self.session = None
            if error and not self.closing:
                messagebox.showerror("Jarvis", error, parent=self.root)
        imploding = self._implode_start is not None
        implode_u = min(1.0, (now - self._implode_start) / self._implode_dur) if imploding else 0.0
        implode_done = (not imploding) or (implode_u >= 1.0)
        if self.closing and not self.worker and implode_done:
            layered_window.present(self.hwnd, self._blank_1x1, self.left, self.top)
            if layered_window.is_valid(self.caption_hwnd):
                cap_bx, cap_by = self._caption_pos(1, 1, alpha=1.0)
                layered_window.present(self.caption_hwnd, self._blank_1x1, cap_bx, cap_by)
            self.root.destroy()
            return

        dt = min(0.04, max(0.004, now - self._last_tick))
        self._last_tick = now

        x, y = self.root.winfo_pointerxy()
        vis_l, vis_r = self._visible_x_span()
        in_hit = (not self._drag_moved) and (vis_l <= x <= vis_r) and ((self.top - 2) <= y <= (self.top + HEIGHT + 2))
        if in_hit:
            self._leave_until = now + 0.14
            target_expanded = True
        else:
            target_expanded = (not self._drag_moved) and (now < self._leave_until)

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
            self.hover_btn = raw_hover if raw_hover in ("mic", "speaker", "live", "close") else None
            state = ""
            if self.session:
                state = "Stopping" if self.session.stop.is_set() else self.session.state

            frame_key = (state, self.live, self.layout, round(self.anim, 3), round(self._bounce_y, 2), blink_q, self.muted, self.mic_muted, self.hover_btn)
            if frame_key != self.last_frame:
                self.draw(state, blink=blink_val)
                self.last_frame = frame_key

        # Smooth letter-by-letter caption transition below the mascot
        if self.session and hasattr(self.session, "get_caption"):
            seq, cap_txt, cap_done = self.session.get_caption()
            if seq != self._cap_seq:
                self._cap_seq = seq
                if cap_txt:
                    prev_norm = " ".join(self._cap_text.split()).lower()
                    curr_norm = " ".join(cap_txt.split()).lower()
                    if prev_norm and prev_norm == curr_norm:
                        self._cap_done = cap_done
                        hold = max(5.0, min(10.0, 2.8 + 0.055 * len(cap_txt))) if cap_done else 12.0
                        self._cap_hide_at = max(self._cap_hide_at, now + hold)
                    else:
                        new_turn = (not self._cap_text) or (self._cap_done and not cap_done) or (
                            not cap_txt.startswith(self._cap_text[:max(1, min(len(self._cap_text), 12))])
                        )
                        if new_turn:
                            self._cap_reveal_px = 0.0
                        self._cap_text = cap_txt
                        self._cap_done = cap_done
                        self._cap_total_px = _caption_parts(cap_txt)[4]
                        hold = max(5.0, min(10.0, 2.8 + 0.055 * len(cap_txt))) if cap_done else 12.0
                        self._cap_hide_at = now + hold
                else:
                    self._cap_done = True
                    self._cap_hide_at = 0.0

        if self._cap_text and self._cap_reveal_px < self._cap_total_px:
            reveal_speed = max(540.0, self._cap_total_px / 1.35)
            self._cap_reveal_px = min(self._cap_total_px, self._cap_reveal_px + reveal_speed * dt)
            if self._cap_done:
                self._cap_hide_at = max(self._cap_hide_at, now + 4.5)

        cap_target = 1.0 if (self._cap_text and now < self._cap_hide_at and not self.closing) else 0.0
        if self._cap_alpha != cap_target:
            rate = 20.0 if cap_target > self._cap_alpha else 10.0
            self._cap_alpha += (cap_target - self._cap_alpha) * (1.0 - math.exp(-rate * dt))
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
                        card.putalpha(card.getchannel("A").point(lambda p: round(p * self._cap_alpha)))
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
        self.caption_seq = 0

    def set_muted(self, muted: bool):
        self.muted = muted
        if muted and self._player is not None:
            self._player.clear()

    def set_mic_muted(self, muted: bool):
        self.mic_muted = muted

    def set_caption(self, text: str, done: bool = False):
        clean = " ".join(text.split())
        with self._cap_lock:
            self.caption = clean
            self.caption_done = done
            self.caption_seq += 1

    def get_caption(self):
        with self._cap_lock:
            return self.caption_seq, self.caption, self.caption_done


async def run_session(session: Session, args):
    """Run desktop_jarvis.main with overlay state, captions, speaker/mic mute, and stop hooks."""
    import desktop_jarvis
    desktop_jarvis.APP_EXIT.clear()

    orig_player_cls = desktop_jarvis.AudioPlayer
    orig_run_tool = desktop_jarvis.run_tool
    orig_input_stream = desktop_jarvis.sd.RawInputStream

    class OverlayAudioPlayer(orig_player_cls):
        def __init__(self):
            super().__init__()
            session._player = self

        def push(self, pcm: bytes):
            if session.muted:
                return
            session.state = "Speaking"
            super().push(pcm)

    def handle_reply(text: str, done: bool):
        session.set_caption(text, done)
        if not session.stop.is_set():
            if not done:
                session.state = "Replying" if session.muted else "Speaking"
            elif session.muted:
                session.state = "Listening"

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

    def wrapped_run_tool(name, tool_args):
        session.state = "Working"
        try:
            return orig_run_tool(name, tool_args)
        finally:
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
        kw = dict(live_screen=session.share.is_set(), fps=args.fps, model=args.model)
        params = inspect.signature(desktop_jarvis.main).parameters.values()
        if any(p.name == "on_reply" or p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
            kw["on_reply"] = handle_reply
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
        desktop_jarvis.AudioPlayer = orig_player_cls
        desktop_jarvis.run_tool = orig_run_tool
        desktop_jarvis.sd.RawInputStream = orig_input_stream
        session._player = None
