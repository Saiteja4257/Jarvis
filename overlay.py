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
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageTk

import jarvis_config
import layered_window

WIDTH = 120
HEIGHT = 132
PILL_WIDTH = 660
EXPANDED_WIDTH = 692
PAD_X = (EXPANDED_WIDTH - PILL_WIDTH) // 2
PILL_CY = HEIGHT // 2
CAPTION_TOP = 8 + HEIGHT - 2
CAPTION_MAX_W = 580
SCALE = 4
MIC_X, MIC_Y = 40, PILL_CY
SPEAKER_X, SPEAKER_Y = 88, PILL_CY
LIVE_RECT = (392, PILL_CY - 20, 538, PILL_CY + 20)
MENU_X, MENU_Y = 576, PILL_CY
CLOSE_X, CLOSE_Y = 621, PILL_CY
MASCOT_SIZE = 115
MASCOT_PATH = jarvis_config.resource_path("Curled Ultramarine Ribbon Mascot.png")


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


def _get_accent_preset(accent: str | None = None) -> dict:
    key = (accent or _ACTIVE_ACCENT or "ultramarine").strip().lower()
    return jarvis_config.ACCENT_PRESETS.get(key, jarvis_config.ACCENT_PRESETS["ultramarine"])


def _draw_menu_vector(canvas, draw, x, y, menu_open, hovered, accent: str = "ultramarine"):
    s = SCALE
    if menu_open:
        ap = _get_accent_preset(accent)
        stops = [
            (0.0, ap["wing_top"] if hovered else ap["wing_top_idle"]),
            (1.0, ap["wing_bot"] if hovered else ap["wing_bot_idle"]),
        ]
        rim_rgb, rim_a = ap["wing_rim"], 185 if hovered else 145
        fg = (255, 255, 255, 255)
    elif hovered:
        stops = [(0.0, (47, 47, 50, 255)), (1.0, (30, 30, 32, 255))]
        rim_rgb, rim_a = (240, 240, 245), 135
        fg = (255, 255, 255, 255)
    else:
        stops = [(0.0, (38, 38, 40, 255)), (1.0, (24, 24, 26, 255))]
        rim_rgb, rim_a = (128, 128, 134), 72
        fg = (245, 247, 252, 255)
    _draw_bevel_disk(canvas, x, y, 19.0, stops, top_rim_alpha=rim_a, rim_rgb=rim_rgb)

    half_w = 7.6
    half_h = 1.25
    rad = round(1.25 * s)
    for dy_sh, col in ((1.1, (14, 14, 16, 220)), (0.0, fg)):
        for bar_y in (-5.0, 0.0, 5.0):
            cy_b = y + bar_y + dy_sh
            draw.rounded_rectangle(
                ((x - half_w) * s, (cy_b - half_h) * s, (x + half_w) * s, (cy_b + half_h) * s),
                rad,
                fill=col,
            )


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
        "menu_x": MENU_X + rw_shift,
        "close_x": CLOSE_X + rw_shift,
    }


@lru_cache(maxsize=96)
def _wings_1x(state: str, live: bool, muted: bool, mic_muted: bool, hover_btn, layout: str = "center", menu_open: bool = False, accent: str = "ultramarine"):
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

    # Right wing: matte charcoal toggled Live chip + Menu + Close 3D caps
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
    div_x = lx2 + 12.0
    draw.line((div_x * SCALE, (PILL_CY - 16) * SCALE, div_x * SCALE, (PILL_CY + 16) * SCALE), fill=(18, 18, 20, 235), width=round(1.2*SCALE))
    draw.line(((div_x + 1.5) * SCALE, (PILL_CY - 16) * SCALE, (div_x + 1.5) * SCALE, (PILL_CY + 16) * SCALE), fill=(72, 72, 78, 125), width=SCALE)
    _draw_menu_vector(canvas, draw, cfg["menu_x"], MENU_Y, menu_open, hover_btn == "menu", accent=accent)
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


def render_frame(width, state, live, muted=True, mic_muted=False, hover_btn=None, progress=None, bounce_y=0.0, blink=0.0, implode=0.0, layout: str = "center", menu_open: bool = False, accent: str = "ultramarine"):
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
            wing_hover = hover_btn if hover_btn in ("mic", "speaker", "live", "menu", "close") else None
            part_a, part_b = _wings_1x(state, live, muted, mic_muted, wing_hover, layout, menu_open, accent)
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
    ("Hover", "Expand floating bar"),
    ("Drag", "Move to any edge"),
    ("Mic", "Mute / unmute voice"),
    ("Speaker", "TTS vs Captions only"),
    ("Live", "0.5 FPS vs On demand"),
    ("Mascot", "Pause / resume session"),
    ("Menu ≡", "Options & feature guide"),
    ("Close ✕", "Exit or (0,0) failsafe"),
]

_GUIDE_STEPS = [
    ("1", "Speak Commands Naturally", "English, Telugu & Tenglish supported. Jarvis acts first with brief captions.", '"Open YouTube"  •  "What is on my screen?"'),
    ("2", "Chain Steps in One Sentence", "Jarvis queues multi-app requests sequentially and waits cleanly while apps load.", '"Open Spotify, play Shape of You, then open Notepad"'),
    ("3", "Set Monitors (If X -> Do Y)", "Watch chats, Skip Ad buttons, app windows, or OCR text in the background.", '"Reply when a friend texts"  •  "Auto-click Skip Ad"'),
    ("4", "Stop or Cancel Anytime", 'Say "Stop" to clear the queue, "Quit Jarvis" to exit, or cursor to top-left (0,0).', '"Stop doing that"  •  "Stop monitors"  •  "Quit Jarvis"'),
]

_FEATURES_CATALOG = [
    (
        "VOICE & VISION",
        "Gemini Live Voice, Captions & Failover",
        [
            "Real-time 16 kHz voice + letter-by-letter floating captions (spoken Aoede TTS optional).",
            "Live Screen (0.5 FPS) or On-Demand capture, 2-key failover & slow-network auto-reconnect.",
        ],
    ),
    (
        "UI CONTROL",
        "UIA Automation, Windows OCR & Visual Tags",
        [
            "Clicks native controls & offscreen elements with 1st/2nd index and row anchoring (near).",
            "Built-in Windows OCR + numbered [1][2] icon tags (click_tag) & coordinate fallback.",
        ],
    ),
    (
        "APPS & TABS",
        "Fast App Launcher & Multi-Browser Control",
        [
            "Opens installed Windows apps (cached Start/PWA) or URLs in Chrome, Cốc Cốc, Edge, Brave, Firefox.",
            "Waits while heavy apps open; lists, switches, closes, or clears inactive browser tabs.",
        ],
    ),
    (
        "SHORTCUTS & INPUT",
        "Keyboard-First Hotkeys & Smart Typing",
        [
            "Prefers native hotkeys first (Ctrl+M, Ctrl+S, F2, Alt+Left) with automatic menu fallback.",
            "Multi-line notes/poems, single-shot OTP/form guard & Indian English / Tenglish dictation.",
        ],
    ),
    (
        "MEDIA & VIDEO",
        "Spotify, Streaming & Video Player Controls",
        [
            "Exact search & verified playback on Spotify, YouTube, Hotstar, Netflix, Prime & Reels.",
            "Reliable Pause/Play, verified fullscreen, 10s skips, Mute/Unmute & volume sliders.",
        ],
    ),
    (
        "CHAT & FILES",
        "WhatsApp, Messaging & Direct File Sending",
        [
            "Navigates WhatsApp, LinkedIn, Instagram DMs, Gmail, Slack, Teams, Discord & Telegram.",
            "Finds files in Downloads/Documents/Desktop by name directly inside File Open dialogs.",
        ],
    ),
    (
        "MONITORS",
        "Autonomous Background Rules (If X -> Do Y)",
        [
            "Auto-replies in WhatsApp chats (filtering call notices & quotes) or clicks Skip Ad.",
            "Triggers actions on window/video open/close, OCR screen text, or AI visual events.",
        ],
    ),
    (
        "QUEUE & SAFETY",
        "Sequential Task Queue, Agent Fallback & Failsafes",
        [
            "Runs compound multi-app sentences one step at a time, plus goal-planner fallback.",
            'Instant "Stop" queue abort, "Quit Jarvis" exit & (0, 0) mouse-corner failsafe.',
        ],
    ),
]

_VOICE_EXAMPLES = [
    ("Apps & Tabs", '"Open Spotify"   •   "Open Amazon in Chrome"   •   "Close inactive tabs"   •   "Go back"'),
    ("Music & Video", '"Play Shape of You"   •   "Pause"   •   "Go fullscreen"   •   "Skip 30s ahead"   •   "Mute"'),
    ("WhatsApp & Files", '"Open a chat and say hi"   •   "Roast in Tenglish"   •   "Send main.java"'),
    ("Multi-Step & Apps", '"Open Notepad and write two poems"   •   "New slide"   •   "Book 8 PM near Prasad"'),
    ("Monitors & Safety", '"Monitor a contact chat"   •   "Auto-click Skip Ad"   •   "Stop"   •   "Quit Jarvis"'),
]

_SHORTCUT_GROUPS = [
    ("PowerPoint", "Ctrl+M (New Slide)  •  Ctrl+D (Duplicate)  •  F5 / Shift+F5 (Slideshow)  •  Del (Delete)"),
    ("Notes / Paint", "Ctrl+N (New)  •  Ctrl+O (Open)  •  Ctrl+S (Save)  •  Ctrl+Z/Y (Undo/Redo)  •  Ctrl+F (Find)"),
    ("Explorer & Web", "Ctrl+Shift+N (Folder)  •  F2 (Rename)  •  Alt+Left (Back)  •  Ctrl+L / Ctrl+T / Ctrl+W"),
    ("YouTube & OS", "YouTube: /  k  m  j  l   •   Windows: Win+D (Desktop)  •  Win+E (Explorer)  •  Win+I (Settings)"),
]

@lru_cache(maxsize=512)
def _ui_text_mask(
    text: str,
    height_px: int,
    weight: int = 400,
    max_width: int = 600,
    align: str = "left",
    font_name: str = "Segoe UI",
) -> Image.Image:
    """Render silky-smooth, zero-fringe text mask via 4x-supersampled GDI DrawTextW + LANCZOS downsample."""
    if not text:
        return Image.new("L", (1, max(1, height_px)), 0)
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
    hfont = gdi32.CreateFontW(-(height_px * ss), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 4, 0, font_name)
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



class _MascotMenuPanel:
    """4x-AA rendered, rounded-corner Mascot Menu & Guide panel with 120Hz eased smooth scrolling."""

    TABS = (
        ("how_to", "How to Use"),
        ("features", "Features"),
        ("commands", "Voice & Keys"),
        ("settings", "Settings"),
        ("about", "About"),
    )

    def __init__(self, overlay: "Overlay", initial_tab: str = "how_to", start_hidden: bool = False):
        self.overlay = overlay
        self.active_tab = initial_tab if any(t[0] == initial_tab for t in self.TABS) else "how_to"
        self._closing = False
        self._drag_origin = None
        self._hover_hdr = None
        self._hover_side = None
        self._hover_tab = None
        self._hover_view = None
        self._hover_sb = False
        self._last_hdr_key = None
        self._last_side_key = None
        self._last_tabs_key = None
        self._last_sb_key = None
        self._hdr_hits: list[tuple[int, int, int, int, str, object]] = []
        self._side_hits: list[tuple[int, int, int, int, str, object]] = []
        self._tab_hits: list[tuple[int, int, int, int, str]] = []
        self._view_hits: list[tuple[int, int, int, int, str, object]] = []
        self._tab_cache: dict[str, tuple[Image.Image, list[tuple[int, int, int, int, str, object]]]] = {}

        # 120Hz smooth scroll state
        self._scroll_y = 0.0
        self._scroll_target = 0.0
        self._max_scroll = 0.0
        self._scroll_after_id = None
        self._last_scroll_ts = time.monotonic()
        self._sb_drag_origin = None

        # Tk PhotoImage references (kept alive while shown)
        self._hdr_photo = None
        self._side_photo = None
        self._tabs_photo = None
        self._view_photo = None
        self._sb_photo = None
        self._view_hov_photo = None
        self._hdr_pil = None
        self._side_pil = None
        self._tabs_pil = None
        self._view_pil = None
        self._sb_thumb_pil = None
        self._start_hidden = start_hidden

        root = overlay.root
        try:
            dpi = float(root.winfo_fpixels("1i"))
        except Exception:
            dpi = 96.0
        self.scale = max(1.0, min(2.0, dpi / 96.0))
        sw, sh = overlay._screen_size()

        self.panel_w = max(min(sw - 16, 480), min(sw - self._px(24), self._px(600)))
        self.sidebar_w = self._px(190)
        self.hdr_h = self._px(58)
        self.tabs_h = self._px(44)
        self.sb_w = self._px(12)

        # Compute exact sidebar height required so all 3 live switches + 4 options + safety footer fit unclipped
        side_need = self._measure_sidebar_height()
        max_h = max(360, sh - (overlay.top + HEIGHT + self._px(44)))
        self.panel_h = min(max_h, max(self._px(498), self.hdr_h + side_need + 2))
        self.body_h = self.panel_h - self.hdr_h - 3
        self.right_w = self.panel_w - self.sidebar_w - 3
        self.view_w = self.right_w - self.sb_w - self._px(4)
        self.view_h = self.body_h - self.tabs_h - 1
        self.content_pad = self._px(14)
        self.card_w = self.view_w - self.content_pad * 2

        # Scaled font heights in physical px
        self.f_h1 = self._px(14.5)
        self.f_h2 = self._px(13.0)
        self.f_title = self._px(11.5)
        self.f_body = self._px(10.5)
        self.f_small = self._px(9.5)

        win = self.win = tk.Toplevel(root)
        win.withdraw()
        win.title("Jarvis-Beta Menu")
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.attributes("-alpha", 0.0 if start_hidden else 1.0)
        win.configure(bg="#2d313c")

        px_x, px_y = self._compute_position()
        win.geometry(f"{self.panel_w}x{self.panel_h}+{px_x}+{px_y}")

        shell = tk.Frame(win, bg="#111216")
        shell.pack(fill="both", expand=True, padx=1, pady=1)

        # 1. Header Canvas
        self._hdr_canvas = tk.Canvas(
            shell, width=self.panel_w - 2, height=self.hdr_h,
            bg="#15171c", highlightthickness=0, bd=0,
        )
        self._hdr_canvas.pack(fill="x")
        self._hdr_img_id = self._hdr_canvas.create_image(0, 0, anchor="nw")
        self._hdr_canvas.bind("<Motion>", self._on_hdr_motion)
        self._hdr_canvas.bind("<Leave>", lambda _e: self._set_hdr_hover(None))
        self._hdr_canvas.bind("<Button-1>", self._on_hdr_press)
        self._hdr_canvas.bind("<B1-Motion>", self._on_drag)
        self._hdr_canvas.bind("<ButtonRelease-1>", self._on_hdr_release)

        tk.Frame(shell, bg="#2b2f3a", height=1).pack(fill="x")

        body = tk.Frame(shell, bg="#111216")
        body.pack(fill="both", expand=True)

        # 2. Sidebar Canvas
        self._side_canvas = tk.Canvas(
            body, width=self.sidebar_w, height=self.body_h,
            bg="#14161b", highlightthickness=0, bd=0, cursor="hand2",
        )
        self._side_canvas.pack(side="left", fill="y")
        self._side_img_id = self._side_canvas.create_image(0, 0, anchor="nw")
        self._side_canvas.bind("<Motion>", self._on_side_motion)
        self._side_canvas.bind("<Leave>", lambda _e: self._set_side_hover(None))
        self._side_canvas.bind("<Button-1>", self._on_side_click)

        tk.Frame(body, bg="#2b2f3a", width=1).pack(side="left", fill="y")

        # 3. Right Content Area: Tabs Canvas + Viewport Canvas + Rounded Pill Scrollbar Canvas
        right = tk.Frame(body, bg="#181a20")
        right.pack(side="left", fill="both", expand=True)

        self._tabs_canvas = tk.Canvas(
            right, width=self.right_w, height=self.tabs_h,
            bg="#181a20", highlightthickness=0, bd=0, cursor="hand2",
        )
        self._tabs_canvas.pack(fill="x")
        self._tabs_img_id = self._tabs_canvas.create_image(0, 0, anchor="nw")
        self._tabs_canvas.bind("<Motion>", self._on_tabs_motion)
        self._tabs_canvas.bind("<Leave>", lambda _e: self._set_tabs_hover(None))
        self._tabs_canvas.bind("<Button-1>", self._on_tabs_click)

        tk.Frame(right, bg="#2b2f3a", height=1).pack(fill="x")

        scroll_wrap = tk.Frame(right, bg="#181a20")
        scroll_wrap.pack(fill="both", expand=True)

        self._sb_canvas = tk.Canvas(
            scroll_wrap, width=self.sb_w, height=self.view_h,
            bg="#181a20", highlightthickness=0, bd=0, cursor="hand2",
        )
        self._sb_canvas.pack(side="right", fill="y", padx=(0, self._px(4)))
        self._sb_img_id = self._sb_canvas.create_image(0, 0, anchor="nw")
        self._sb_canvas.bind("<Enter>", lambda _e: self._set_sb_hover(True))
        self._sb_canvas.bind("<Leave>", lambda _e: self._set_sb_hover(False))
        self._sb_canvas.bind("<Button-1>", self._on_sb_press)
        self._sb_canvas.bind("<B1-Motion>", self._on_sb_drag)
        self._sb_canvas.bind("<ButtonRelease-1>", self._on_sb_release)

        self._view_canvas = tk.Canvas(
            scroll_wrap, width=self.view_w, height=self.view_h,
            bg="#181a20", highlightthickness=0, bd=0, yscrollincrement=1,
        )
        self._view_canvas.pack(side="left", fill="both", expand=True)
        self._tab_img_id = self._view_canvas.create_image(0, 0, anchor="nw")
        self._view_hov_id = self._view_canvas.create_image(0, 0, anchor="nw")
        self._prompt_text: tk.Text | None = None
        self._prompt_win_id: int | None = None
        self._draft_prompt: str = str(getattr(overlay, "custom_live_prompt", "") or "")
        self._settings_status_msg: str = ""
        self._view_canvas.bind("<Motion>", self._on_view_motion)
        self._view_canvas.bind("<Leave>", lambda _e: self._set_view_hover(None))
        self._view_canvas.bind("<Button-1>", self._on_view_click)

        def _nav_scroll(action):
            try:
                if self._prompt_text is not None and self.win.focus_get() is self._prompt_text:
                    return
            except Exception:
                pass
            action()

        win.bind("<Escape>", lambda _e: self.overlay.close_menu())
        win.bind("<Up>", lambda _e: _nav_scroll(lambda: self.scroll_by(-self._px(52))))
        win.bind("<Down>", lambda _e: _nav_scroll(lambda: self.scroll_by(self._px(52))))
        win.bind("<Prior>", lambda _e: _nav_scroll(lambda: self.scroll_by(-self.view_h * 0.80)))
        win.bind("<Next>", lambda _e: _nav_scroll(lambda: self.scroll_by(self.view_h * 0.80)))
        win.bind("<Home>", lambda _e: _nav_scroll(lambda: self.scroll_to(0.0)))
        win.bind("<End>", lambda _e: _nav_scroll(lambda: self.scroll_to(self._max_scroll)))
        win.protocol("WM_DELETE_WINDOW", self.overlay.close_menu)

        self._wheel_bind_id = win.bind_all("<MouseWheel>", self._on_mousewheel, add="+")
        win.bind("<Destroy>", self._on_destroy, add="+")

        self._sb_thumb_idle = None
        self._sb_thumb_hover = None
        self._total_scroll_h = float(self.view_h)
        self._scroll_vel = 0.0

        self._render_header(force=True)
        self._render_sidebar(force=True)
        self._render_tabs(force=True)
        self.render_tab(self.active_tab)
        self.hwnd = _apply_dwm_rounded_style(win, disable_os_anim=True)
        # Deiconify and pre-paint child canvases cleanly while alpha=0 so zero blank-background flash occurs
        if not start_hidden:
            self.reveal(alpha=1.0, focus=True)
        else:
            try:
                win.deiconify()
                _place_hwnd_behind(self.hwnd, self.overlay.hwnd)
                win.update()
            except Exception:
                pass

    def _px(self, logical_px: float) -> int:
        return max(1, round(logical_px * self.scale))

    def _measure_sidebar_height(self) -> int:
        return (
            self._px(10)
            + self._px(14) + self._px(6)
            + 3 * (self._px(44) + self._px(6))
            + self._px(10)
            + self._px(14) + self._px(6)
            + 4 * (self._px(42) + self._px(6))
            + self._px(8)
            + self._px(44)
            + self._px(12)
        )

    def _compute_position(self) -> tuple[int, int]:
        sw, sh = self.overlay._screen_size()
        center_x = self.overlay.mascot_x + WIDTH // 2
        x = max(12, min(max(12, sw - self.panel_w - 12), center_x - self.panel_w // 2))
        below_y = self.overlay.top + HEIGHT + 4
        if below_y + self.panel_h > sh - 48 and (self.overlay.top - self.panel_h - 6) >= 8:
            y = self.overlay.top - self.panel_h - 6
        else:
            y = min(max(8, sh - self.panel_h - 44), below_y)
        return x, y


    def reveal(self, alpha: float = 1.0, focus: bool = True) -> None:
        if self._closing or not self.is_alive():
            return
        try:
            px, py = self._compute_position()
            self.set_transform(px, py, round(max(0.0, min(1.0, alpha)) * 255))
            if not self.win.winfo_viewable():
                self.win.deiconify()
            self.win.attributes("-topmost", True)
            self.win.lift()
            if focus:
                self.win.focus_force()
            self.win.update()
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
                set_lwa(hwnd, 0, op, 2)  # LWA_ALPHA = 2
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
                return self.win.winfo_x(), self.win.winfo_y(), self.panel_w, self.panel_h
        except Exception:
            pass
        px, py = self._compute_position()
        return px, py, self.panel_w, self.panel_h

    def capture_composite(self) -> Image.Image:
        """Assemble full crisp rounded RGBA composite of the Menu panel for Genie transitions."""
        comp = Image.new("RGBA", (self.panel_w, self.panel_h), (17, 18, 22, 255))
        d = ImageDraw.Draw(comp)
        d.rectangle((0, 0, self.panel_w - 1, self.panel_h - 1), outline=(45, 49, 60, 255), width=1)
        if self._hdr_pil is not None:
            comp.alpha_composite(self._hdr_pil, (1, 1))
        div_y = 1 + self.hdr_h
        d.line((1, div_y, self.panel_w - 2, div_y), fill=(43, 47, 58, 255), width=1)
        body_y = div_y + 1
        if self._side_pil is not None:
            comp.alpha_composite(self._side_pil, (1, body_y))
        div_x = 1 + self.sidebar_w
        d.line((div_x, body_y, div_x, self.panel_h - 2), fill=(43, 47, 58, 255), width=1)
        rx = div_x + 1
        if self._tabs_pil is not None:
            comp.alpha_composite(self._tabs_pil, (rx, body_y))
        tdiv_y = body_y + self.tabs_h
        d.line((rx, tdiv_y, self.panel_w - 2, tdiv_y), fill=(43, 47, 58, 255), width=1)
        vy = tdiv_y + 1
        if self._view_pil is not None:
            sy0 = max(0, min(max(0, self._view_pil.height - self.view_h), round(self._scroll_y)))
            vis = self._view_pil.crop((0, sy0, self.view_w, min(self._view_pil.height, sy0 + self.view_h))).convert("RGBA")
            comp.alpha_composite(vis, (rx, vy))
        metrics = self._scrollbar_metrics()
        if metrics is not None and self._sb_thumb_pil is not None:
            ty, _ = metrics
            sx = self.panel_w - 1 - self._px(4) - self.sb_w
            comp.alpha_composite(self._sb_thumb_pil, (sx, vy + ty))

        # Apply subtle rounded outer mask matching Windows 11 card corners
        mask = Image.new("L", (self.panel_w, self.panel_h), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, self.panel_w - 1, self.panel_h - 1), self._px(7), fill=255)
        comp.putalpha(mask)
        return comp

    def sync_position(self) -> None:
        if self._closing or not self.is_alive() or self._drag_origin is not None:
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
        if self._scroll_after_id is not None:
            try:
                self.win.after_cancel(self._scroll_after_id)
            except Exception:
                pass
            self._scroll_after_id = None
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

    def _on_destroy(self, event) -> None:
        if event.widget is self.win:
            self._closing = True
            self._tab_cache.clear()
            try:
                self.win.unbind_all("<MouseWheel>")
            except Exception:
                pass

    # --- Header Render & Events ---
    def _render_header(self, force: bool = False) -> None:
        if self._closing or not self.is_alive():
            return
        sess = self.overlay.session
        raw_state = ("Stopping" if sess.stop.is_set() else (sess.state or "Standby")) if sess else "Standby"
        st_display = "Mic muted" if (self.overlay.mic_muted and raw_state in ("Listening", "Standby")) else raw_state
        net_warn = self.overlay._cap_text if (self.overlay._cap_persist and self.overlay._cap_text) else ""
        keys_cnt = len(jarvis_config.load_gemini_keys())
        key = (st_display, raw_state, self.overlay.live, self.overlay.mic_muted, net_warn, keys_cnt, self._hover_hdr)
        if not force and key == self._last_hdr_key:
            return
        self._last_hdr_key = key

        w, h = self.panel_w - 2, self.hdr_h
        img = Image.new("RGBA", (w, h), _MENU_RGBA["bg_header"])
        ImageDraw.Draw(img).line((0, 0, w, 0), fill=(70, 76, 92, 255), width=1)

        pad_x = self._px(14)
        badge_sz = self._px(30)
        badge_y = (h - badge_sz) // 2
        img.alpha_composite(_menu_mascot_badge(badge_sz), (pad_x, badge_y))

        tx = pad_x + badge_sz + self._px(10)
        ty = self._px(8)
        tw, _ = _draw_ui_text(img, (tx, ty), "JARVIS-BETA", self._px(12.5), _MENU_RGB["fg_main"], weight=700, max_width=240)

        model_name = getattr(self.overlay.args, "model", None) or "gemini-4-live"
        m_pad_x, m_pad_y = self._px(7), self._px(2)
        m_mask = _ui_text_mask(model_name, self._px(9.5), weight=600, max_width=180)
        mx = tx + tw + self._px(8)
        mw = m_mask.width + m_pad_x * 2
        mh = m_mask.height + m_pad_y * 2
        my = ty + max(0, (self._px(15) - mh) // 2)
        _draw_rounded_card(img, (mx, my, mx + mw, my + mh), self._px(6), _MENU_RGBA["accent_soft"], _MENU_RGBA["accent_border"], top_sheen_a=28)
        _draw_ui_text(img, (mx + m_pad_x, my + m_pad_y), model_name, self._px(9.5), _MENU_RGB["accent_bright"], weight=600, max_width=180)

        sub_y = ty + self._px(20)
        dot_sz = self._px(8)
        if net_warn or self.overlay.mic_muted:
            dot_col = (251, 191, 36)
        elif raw_state in ("Standby", "Stopping"):
            dot_col = (136, 142, 156)
        else:
            dot_col = (255, 255, 255)
        img.alpha_composite(_menu_dot_img(dot_col, dot_sz), (tx, sub_y + self._px(4)))
        sub_txt = f"{st_display}  •  {net_warn}" if net_warn else f"{st_display}  •  {'Live screen' if self.overlay.live else 'On demand'}"
        _draw_ui_text(img, (tx + dot_sz + self._px(6), sub_y), sub_txt, self._px(10.0), _MENU_RGB["fg_sec"], weight=400, max_width=360)

        self._hdr_hits = []
        close_sz = self._px(28)
        cx1 = w - pad_x - close_sz
        cy1 = (h - close_sz) // 2
        c_fill = _MENU_RGBA["bg_pill_hover"] if self._hover_hdr == "close" else _MENU_RGBA["bg_pill"]
        _draw_rounded_card(img, (cx1, cy1, cx1 + close_sz, cy1 + close_sz), self._px(8), c_fill, _MENU_RGBA["border_strong"], top_sheen_a=36)
        c_mask = _ui_text_mask("✕", self._px(11.0), weight=700, max_width=40)
        _draw_ui_text(
            img,
            (cx1 + (close_sz - c_mask.width) // 2, cy1 + (close_sz - c_mask.height) // 2),
            "✕", self._px(11.0), _MENU_RGB["fg_main"], weight=700, max_width=40,
        )
        self._hdr_hits.append((cx1, cy1, cx1 + close_sz, cy1 + close_sz, "close", self.overlay.close_menu))

        keys_txt = f"{keys_cnt} Key{'s' if keys_cnt != 1 else ''} Ready" if keys_cnt else "Set API Keys"
        k_mask = _ui_text_mask(keys_txt, self._px(9.5), weight=600, max_width=180)
        kw = k_mask.width + self._px(18)
        kh = self._px(26)
        kx1 = cx1 - self._px(8) - kw
        ky1 = (h - kh) // 2
        k_fill = _MENU_RGBA["bg_pill_hover"] if self._hover_hdr == "keys" else _MENU_RGBA["bg_pill"]
        _draw_rounded_card(img, (kx1, ky1, kx1 + kw, ky1 + kh), self._px(8), k_fill, _MENU_RGBA["border_strong"], top_sheen_a=28)
        _draw_ui_text(
            img,
            (kx1 + (kw - k_mask.width) // 2, ky1 + (kh - k_mask.height) // 2),
            keys_txt, self._px(9.5), _MENU_RGB["fg_sec"], weight=600, max_width=180,
        )
        self._hdr_hits.append((kx1, ky1, kx1 + kw, ky1 + kh, "keys", self.overlay._open_key_setup))

        self._hdr_pil = img
        self._hdr_photo = ImageTk.PhotoImage(img)
        self._hdr_canvas.itemconfigure(self._hdr_img_id, image=self._hdr_photo)

    def _hit_in_list(self, hits, x: float, y: float):
        for item in hits:
            if item[0] <= x <= item[2] and item[1] <= y <= item[3]:
                return item
        return None

    def _set_hdr_hover(self, hid) -> None:
        if hid != self._hover_hdr:
            self._hover_hdr = hid
            self._hdr_canvas.configure(cursor="hand2" if hid else "fleur")
            self._render_header()

    def _on_hdr_motion(self, event) -> None:
        hit = self._hit_in_list(self._hdr_hits, event.x, event.y)
        self._set_hdr_hover(hit[4] if hit else None)

    def _on_hdr_press(self, event) -> None:
        hit = self._hit_in_list(self._hdr_hits, event.x, event.y)
        if hit:
            self._drag_origin = None
            return
        self._drag_origin = (event.x_root, event.y_root, self.win.winfo_x(), self.win.winfo_y())

    def _on_drag(self, event) -> None:
        if not self._drag_origin or not self.is_alive():
            return
        sx, sy, wx, wy = self._drag_origin
        sw, sh = self.overlay._screen_size()
        nx = max(4, min(max(4, sw - self.panel_w - 4), wx + (event.x_root - sx)))
        ny = max(4, min(max(4, sh - self.panel_h - 36), wy + (event.y_root - sy)))
        self.win.geometry(f"+{nx}+{ny}")

    def _on_hdr_release(self, event) -> None:
        was_drag = self._drag_origin is not None
        self._drag_origin = None
        if not was_drag:
            hit = self._hit_in_list(self._hdr_hits, event.x, event.y)
            if hit:
                hit[5]()

    # --- Sidebar Render & Events ---
    def _render_sidebar(self, force: bool = False) -> None:
        if self._closing or not self.is_alive():
            return
        key = (self.overlay.mic_muted, self.overlay.muted, self.overlay.live, self._hover_side, self.body_h)
        if not force and key == self._last_side_key:
            return
        self._last_side_key = key

        w, h = self.sidebar_w, self.body_h
        img = Image.new("RGBA", (w, h), _MENU_RGBA["bg_sidebar"])
        pad = self._px(10)
        cw = w - pad * 2
        y = self._px(10)
        self._side_hits = []

        _draw_ui_text(img, (pad + self._px(2), y), "LIVE CONTROLS", self._px(9.0), _MENU_RGB["fg_muted"], weight=700, max_width=cw)
        y += self._px(18)

        sw_w, sw_h = self._px(30), self._px(17)
        sw_on = _menu_switch_img(True, sw_w, sw_h, accent=self.overlay.accent)
        sw_off = _menu_switch_img(False, sw_w, sw_h, accent=self.overlay.accent)

        toggles = [
            ("mic", "Microphone", "Listening" if not self.overlay.mic_muted else "Muted", not self.overlay.mic_muted, self.overlay.toggle_mic),
            ("speaker", "Spoken Replies", "Voice + Captions" if not self.overlay.muted else "Captions only", not self.overlay.muted, self.overlay.toggle_speaker),
            ("live", "Live Screen", f"{self.overlay.fps:g} FPS stream" if self.overlay.live else "On demand", bool(self.overlay.live), self.overlay.toggle_live),
        ]
        card_h = self._px(44)
        for tid, title_t, sub_t, is_on, cb in toggles:
            hov = self._hover_side == tid
            fill = _MENU_RGBA["bg_card_hover"] if hov else _MENU_RGBA["bg_card"]
            bdr = _MENU_RGBA["border_strong"] if hov else _MENU_RGBA["border"]
            _draw_rounded_card(img, (pad, y, pad + cw, y + card_h), self._px(9), fill, bdr, top_sheen_a=24)
            _draw_ui_text(img, (pad + self._px(10), y + self._px(6)), title_t, self._px(10.5), _MENU_RGB["fg_main"], weight=600, max_width=cw - sw_w - self._px(20))
            _draw_ui_text(img, (pad + self._px(10), y + self._px(23)), sub_t, self._px(9.0), _MENU_RGB["fg_muted"], weight=400, max_width=cw - sw_w - self._px(20))
            img.alpha_composite(sw_on if is_on else sw_off, (pad + cw - sw_w - self._px(10), y + (card_h - sw_h) // 2))
            self._side_hits.append((pad, y, pad + cw, y + card_h, tid, cb))
            y += card_h + self._px(6)

        y += self._px(2)
        ImageDraw.Draw(img).line((pad, y, pad + cw, y), fill=(42, 46, 56, 255), width=1)
        y += self._px(8)

        _draw_ui_text(img, (pad + self._px(2), y), "MENU OPTIONS", self._px(9.0), _MENU_RGB["fg_muted"], weight=700, max_width=cw)
        y += self._px(18)

        actions = [
            ("keys", "Update API Keys...", "Primary & Backup keys", self.overlay._open_key_setup, False),
            ("settings", "Settings...", "Voice, FPS, accent, prompt", lambda: self.render_tab("settings"), False),
            ("reconnect", "Reconnect Session", "Restart voice & vision", self.overlay.reconnect_session, False),
            ("quit", "Quit Jarvis", "Close cleanly now", self.overlay.quit, True),
        ]
        act_h = self._px(42)
        for aid, title_t, sub_t, cb, danger in actions:
            hov = self._hover_side == aid
            if danger:
                fill = _MENU_RGBA["danger_bg"] if hov else _MENU_RGBA["bg_pill"]
                bdr = _MENU_RGBA["danger_border"]
                fg_t = _MENU_RGB["danger_fg"]
            else:
                fill = _MENU_RGBA["bg_pill_hover"] if hov else _MENU_RGBA["bg_pill"]
                bdr = _MENU_RGBA["border_strong"] if hov else _MENU_RGBA["border"]
                fg_t = _MENU_RGB["fg_main"]
            _draw_rounded_card(img, (pad, y, pad + cw, y + act_h), self._px(9), fill, bdr, top_sheen_a=22)
            _draw_ui_text(img, (pad + self._px(10), y + self._px(5)), title_t, self._px(10.5), fg_t, weight=600, max_width=cw - self._px(18))
            _draw_ui_text(img, (pad + self._px(10), y + self._px(22)), sub_t, self._px(9.0), _MENU_RGB["fg_muted"], weight=400, max_width=cw - self._px(18))
            self._side_hits.append((pad, y, pad + cw, y + act_h, aid, cb))
            y += act_h + self._px(6)

        foot_h = self._px(42)
        foot_y = max(y + self._px(2), h - foot_h - self._px(10))
        if foot_y + foot_h <= h - 2:
            _draw_rounded_card(img, (pad, foot_y, pad + cw, foot_y + foot_h), self._px(9), _MENU_RGBA["bg_code"], _MENU_RGBA["border"], top_sheen_a=12)
            _draw_ui_text(img, (pad + self._px(9), foot_y + self._px(5)), "Failsafe: Cursor -> top-left (0,0)", self._px(9.0), _MENU_RGB["fg_muted"], weight=400, max_width=cw - self._px(16))
            _draw_ui_text(img, (pad + self._px(9), foot_y + self._px(21)), 'Interrupt: Say "Stop" anytime', self._px(9.0), _MENU_RGB["fg_muted"], weight=400, max_width=cw - self._px(16))

        self._side_pil = img
        self._side_photo = ImageTk.PhotoImage(img)
        self._side_canvas.itemconfigure(self._side_img_id, image=self._side_photo)

    def _set_side_hover(self, sid) -> None:
        if sid != self._hover_side:
            self._hover_side = sid
            self._render_sidebar()

    def _on_side_motion(self, event) -> None:
        hit = self._hit_in_list(self._side_hits, event.x, event.y)
        self._set_side_hover(hit[4] if hit else None)

    def _on_side_click(self, event) -> None:
        hit = self._hit_in_list(self._side_hits, event.x, event.y)
        if hit:
            hit[5]()

    # --- Tabs Render & Events ---
    def _render_tabs(self, force: bool = False) -> None:
        if self._closing or not self.is_alive():
            return
        key = (self.active_tab, self._hover_tab, self.right_w)
        if not force and key == self._last_tabs_key:
            return
        self._last_tabs_key = key

        w, h = self.right_w, self.tabs_h
        img = Image.new("RGBA", (w, h), _MENU_RGBA["bg_content"])
        x = self._px(12)
        gap = self._px(5)
        th = self._px(27)
        ty = (h - th) // 2
        self._tab_hits = []

        for tid, label in self.TABS:
            t_mask = _ui_text_mask(label, self._px(9.5), weight=600, max_width=150)
            tw = t_mask.width + self._px(14)
            is_act = tid == self.active_tab
            is_hov = tid == self._hover_tab
            if is_act:
                fill = _MENU_RGBA["accent_soft"]
                bdr = _MENU_RGBA["accent_border"]
                fg = _MENU_RGB["fg_main"]
            elif is_hov:
                fill = _MENU_RGBA["bg_pill_hover"]
                bdr = _MENU_RGBA["border_strong"]
                fg = _MENU_RGB["fg_main"]
            else:
                fill = _MENU_RGBA["bg_pill"]
                bdr = _MENU_RGBA["border"]
                fg = _MENU_RGB["fg_sec"]
            _draw_rounded_card(img, (x, ty, x + tw, ty + th), self._px(8), fill, bdr, top_sheen_a=28)
            _draw_ui_text(
                img,
                (x + (tw - t_mask.width) // 2, ty + (th - t_mask.height) // 2),
                label, self._px(9.5), fg, weight=600, max_width=150,
            )
            self._tab_hits.append((x, ty, x + tw, ty + th, tid))
            x += tw + gap

        self._tabs_pil = img
        self._tabs_photo = ImageTk.PhotoImage(img)
        self._tabs_canvas.itemconfigure(self._tabs_img_id, image=self._tabs_photo)

    def _set_tabs_hover(self, tid) -> None:
        if tid != self._hover_tab:
            self._hover_tab = tid
            self._render_tabs()

    def _on_tabs_motion(self, event) -> None:
        hit = self._hit_in_list(self._tab_hits, event.x, event.y)
        self._set_tabs_hover(hit[4] if hit else None)

    def _on_tabs_click(self, event) -> None:
        hit = self._hit_in_list(self._tab_hits, event.x, event.y)
        if hit and hit[4] != self.active_tab:
            self.render_tab(hit[4])

    def _sync_draft_from_widget(self) -> str:
        if self._prompt_text is not None:
            try:
                if self._prompt_text.winfo_exists():
                    val = self._prompt_text.get("1.0", "end-1c").replace("\r\n", "\n")
                    self._draft_prompt = val
                    return val
            except Exception:
                pass
        return getattr(self, "_draft_prompt", "")

    def _clear_prompt_widget(self) -> None:
        if self._prompt_win_id is not None:
            try:
                self._view_canvas.delete(self._prompt_win_id)
            except Exception:
                pass
            self._prompt_win_id = None
        if self._prompt_text is not None:
            try:
                if self._prompt_text.winfo_exists():
                    self._prompt_text.destroy()
            except Exception:
                pass
            self._prompt_text = None

    def _mount_prompt_widget(self, box: tuple[int, int, int, int], text_val: str) -> None:
        self._clear_prompt_widget()
        bx1, by1, bx2, by2 = box
        pad_in = self._px(8)
        tw = max(40, (bx2 - bx1) - pad_in * 2)
        th = max(36, (by2 - by1) - pad_in * 2)
        txt = tk.Text(
            self._view_canvas,
            bg="#111318",
            fg="#f5f8ff",
            insertbackground="#f5f8ff",
            selectbackground="#2563eb",
            selectforeground="#ffffff",
            relief="flat",
            bd=0,
            highlightthickness=0,
            wrap="word",
            font=("Segoe UI", 9),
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
        self._settings_status_msg = "Custom prompt cleared (reconnect to apply to active call)."
        self.render_tab("settings", preserve_scroll=True)

    def _action_reset_defaults(self) -> None:
        saved = jarvis_config.reset_ui_settings()
        self._draft_prompt = str(saved["custom_live_prompt"])
        self.overlay.apply_saved_settings(saved, reconnect_if_needed=False)
        self._settings_status_msg = "Restored defaults ✓ (click Save & Reconnect if active)"
        self.render_tab("settings", preserve_scroll=True)

    def refresh_theme(self) -> None:
        if self._closing or not self.is_alive():
            return
        self._tab_cache.clear()
        self._render_header(force=True)
        self._render_sidebar(force=True)
        self._render_tabs(force=True)
        if self.active_tab in ("settings", "about"):
            self.render_tab(self.active_tab, preserve_scroll=True)
        else:
            self._prepare_scrollbar_thumbs()
            self._update_scrollbar(force=True)

    # --- Concise, Airy Tab Surfaces (4x-AA Rounded Cards + 4x-GDI Smooth Text) ---
    def _build_tab_surface(self, tab_id: str) -> tuple[Image.Image, list[tuple[int, int, int, int, str, object]]]:
        if tab_id in self._tab_cache and tab_id not in ("about", "settings"):
            return self._tab_cache[tab_id]

        w = self.view_w
        pad = self.content_pad
        cw = self.card_w
        r_card = self._px(10)
        r_pill = self._px(7)
        r_tag = self._px(6)
        inner_pad = self._px(11)
        inner_w = cw - inner_pad * 2
        ops: list = []
        hits: list[tuple[int, int, int, int, str, object]] = []
        y = self._px(12)
        self._pending_prompt_box = None
        self._pending_prompt_val = ""

        def measure(txt: str, px: int, wt: int, mw: int) -> tuple[int, int]:
            m = _ui_text_mask(txt, px, weight=wt, max_width=mw)
            return m.width, m.height

        def add_section_hdr(title: str) -> None:
            nonlocal y
            _, th = measure(title, self.f_h2, 700, cw)
            ops.append(("text", pad, y, title, self.f_h2, _MENU_RGB["fg_main"], 700, cw))
            y += th + self._px(7)

        def add_cta_button(bx: int, by: int, label: str, primary: bool, bid: str, cb) -> int:
            tw, th = measure(label, self.f_small, 700, 320)
            bw = tw + self._px(22)
            bh = th + self._px(11)
            fill = _MENU_RGBA["accent"] if primary else _MENU_RGBA["bg_pill"]
            bdr = _MENU_RGBA["accent_border"] if primary else _MENU_RGBA["border_strong"]
            fg = (255, 255, 255) if primary else _MENU_RGB["fg_main"]
            ops.append(("rect", (bx, by, bx + bw, by + bh), r_pill, fill, bdr, 30))
            ops.append(("text", bx + (bw - tw) // 2, by + (bh - th) // 2, label, self.f_small, fg, 700, 320))
            hits.append((bx, by, bx + bw, by + bh, bid, cb))
            return bw

        if tab_id == "how_to":
            cy = y
            sy = cy + inner_pad
            hero_t = "Speak naturally — Jarvis acts directly on your PC and shows short captions under the mascot."
            _, h1 = measure(hero_t, self.f_body, 400, inner_w)
            cues = "White glow = Active   •   Dim = Standby   •   Slow network = Auto-reconnecting"
            _, h2 = measure(cues, self.f_small, 400, inner_w)
            h_end = sy + h1 + self._px(5) + h2 + inner_pad
            ops.append(("rect", (pad, cy, pad + cw, h_end), r_card, _MENU_RGBA["accent_soft"], _MENU_RGBA["accent_border"], 34))
            ops.append(("text", pad + inner_pad, sy, hero_t, self.f_body, _MENU_RGB["fg_main"], 400, inner_w))
            ops.append(("text", pad + inner_pad, sy + h1 + self._px(5), cues, self.f_small, _MENU_RGB["accent_bright"], 600, inner_w))
            y = h_end + self._px(12)

            add_section_hdr("Quick Start")
            for num, title, desc, example in _GUIDE_STEPS:
                cy = y
                sy = cy + inner_pad
                c_ops = []
                bw, bh = self._px(20), self._px(19)
                nw, nh = measure(num, self.f_small, 700, bw)
                c_ops.append(("rect", (pad + inner_pad, sy, pad + inner_pad + bw, sy + bh), r_tag, _MENU_RGBA["accent"], _MENU_RGBA["accent_border"], 26))
                c_ops.append(("text", pad + inner_pad + (bw - nw) // 2, sy + (bh - nh) // 2, num, self.f_small, (255, 255, 255), 700, bw))

                tx = pad + inner_pad + bw + self._px(8)
                _, t_h = measure(title, self.f_title, 700, inner_w - bw - self._px(10))
                c_ops.append(("text", tx, sy + max(0, (bh - t_h) // 2), title, self.f_title, _MENU_RGB["fg_main"], 700, inner_w - bw - self._px(10)))
                sy += max(bh, t_h) + self._px(4)

                _, d_h = measure(desc, self.f_small, 400, inner_w)
                c_ops.append(("text", pad + inner_pad, sy, desc, self.f_small, _MENU_RGB["fg_sec"], 400, inner_w))
                sy += d_h + self._px(3)

                _, ex_h = measure(example, self.f_small, 600, inner_w)
                c_ops.append(("text", pad + inner_pad, sy, example, self.f_small, _MENU_RGB["accent_bright"], 600, inner_w))
                sy += ex_h + inner_pad

                ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _MENU_RGBA["bg_card"], _MENU_RGBA["border"], 22))
                ops.extend(c_ops)
                y = sy + self._px(7)

            y += self._px(4)
            add_section_hdr("Mascot Bar Controls")
            cy = y
            sy = cy + inner_pad
            grid_ops = []
            col_gap = self._px(10)
            col_w = (inner_w - col_gap) // 2
            badge_w = self._px(58)
            badge_h = self._px(21)
            for idx in range(0, len(_GUIDE_CONTROLS), 2):
                if idx > 0:
                    sy += badge_h + self._px(7)
                for col_i in range(2):
                    if idx + col_i >= len(_GUIDE_CONTROLS):
                        break
                    badge, desc = _GUIDE_CONTROLS[idx + col_i]
                    bx = pad + inner_pad + col_i * (col_w + col_gap)
                    bt_w, bt_h = measure(badge, self.f_small, 700, badge_w)
                    grid_ops.append(("rect", (bx, sy, bx + badge_w, sy + badge_h), r_tag, _MENU_RGBA["bg_pill"], _MENU_RGBA["border_strong"], 20))
                    grid_ops.append(("text", bx + (badge_w - bt_w) // 2, sy + (badge_h - bt_h) // 2, badge, self.f_small, _MENU_RGB["accent_bright"], 700, badge_w))
                    dx = bx + badge_w + self._px(7)
                    dw = col_w - badge_w - self._px(7)
                    _, dh = measure(desc, self.f_small, 400, dw)
                    grid_ops.append(("text", dx, sy + max(0, (badge_h - dh) // 2), desc, self.f_small, _MENU_RGB["fg_sec"], 400, dw))
            sy += badge_h + inner_pad
            ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _MENU_RGBA["bg_card"], _MENU_RGBA["border"], 22))
            ops.extend(grid_ops)
            y = sy + self._px(11)

            bw1 = add_cta_button(pad, y, "View All Features ->", True, "cta_features", lambda: self.render_tab("features"))
            add_cta_button(pad + bw1 + self._px(8), y, "Voice & Shortcuts ->", False, "cta_commands", lambda: self.render_tab("commands"))
            y += self._px(34)

        elif tab_id == "features":
            add_section_hdr("All Jarvis-Beta Features")
            for tag, title, bullets in _FEATURES_CATALOG:
                cy = y
                sy = cy + inner_pad
                f_ops = []

                tw, th = measure(tag, self.f_small, 700, 160)
                t_pw, t_ph = tw + self._px(12), th + self._px(5)
                f_ops.append(("rect", (pad + inner_pad, sy, pad + inner_pad + t_pw, sy + t_ph), r_tag, _MENU_RGBA["accent_soft"], _MENU_RGBA["accent_border"], 22))
                f_ops.append(("text", pad + inner_pad + (t_pw - tw) // 2, sy + (t_ph - th) // 2, tag, self.f_small, _MENU_RGB["accent_bright"], 700, 160))

                ttl_x = pad + inner_pad + t_pw + self._px(9)
                ttl_w = inner_w - t_pw - self._px(9)
                _, ttl_h = measure(title, self.f_title, 700, ttl_w)
                f_ops.append(("text", ttl_x, sy + max(0, (t_ph - ttl_h) // 2), title, self.f_title, _MENU_RGB["fg_main"], 700, ttl_w))
                sy += max(t_ph, ttl_h) + self._px(7)

                bullet_x = pad + inner_pad + self._px(2)
                txt_x = pad + inner_pad + self._px(15)
                txt_w = inner_w - self._px(15)
                for item in bullets:
                    _, bh = measure(item, self.f_small, 400, txt_w)
                    f_ops.append(("text", bullet_x, sy, "•", self.f_small, _MENU_RGB["accent_bright"], 700, 18))
                    f_ops.append(("text", txt_x, sy, item, self.f_small, _MENU_RGB["fg_sec"], 400, txt_w))
                    sy += bh + self._px(4)

                sy += inner_pad - self._px(3)
                ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _MENU_RGBA["bg_card"], _MENU_RGBA["border"], 22))
                ops.extend(f_ops)
                y = sy + self._px(8)

        elif tab_id == "commands":
            add_section_hdr("Try Saying")
            for cat, line in _VOICE_EXAMPLES:
                cy = y
                sy = cy + inner_pad
                c_ops = []
                _, ch = measure(cat, self.f_small, 700, inner_w)
                c_ops.append(("text", pad + inner_pad, sy, cat, self.f_small, _MENU_RGB["accent_bright"], 700, inner_w))
                sy += ch + self._px(4)
                px_in, py_in = self._px(9), self._px(5)
                _, lh = measure(line, self.f_small, 400, inner_w - px_in * 2)
                box_h = lh + py_in * 2
                c_ops.append(("rect", (pad + inner_pad, sy, pad + cw - inner_pad, sy + box_h), r_pill, _MENU_RGBA["bg_code"], _MENU_RGBA["border"], 10))
                c_ops.append(("text", pad + inner_pad + px_in, sy + py_in, line, self.f_small, _MENU_RGB["fg_main"], 400, inner_w - px_in * 2))
                sy += box_h + inner_pad
                ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _MENU_RGBA["bg_card"], _MENU_RGBA["border"], 22))
                ops.extend(c_ops)
                y = sy + self._px(7)

            y += self._px(4)
            add_section_hdr("Shortcuts Jarvis Uses First")
            cy = y
            sy = cy + inner_pad
            sc_ops = []
            for idx, (app_lbl, keys_txt) in enumerate(_SHORTCUT_GROUPS):
                if idx > 0:
                    sy += self._px(7)
                _, ah = measure(app_lbl, self.f_small, 700, inner_w)
                sc_ops.append(("text", pad + inner_pad, sy, app_lbl, self.f_small, _MENU_RGB["fg_main"], 700, inner_w))
                sy += ah + self._px(1)
                _, kh = measure(keys_txt, self.f_small, 400, inner_w)
                sc_ops.append(("text", pad + inner_pad, sy, keys_txt, self.f_small, _MENU_RGB["fg_sec"], 400, inner_w))
                sy += kh
            sy += inner_pad
            ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _MENU_RGBA["bg_card"], _MENU_RGBA["border"], 22))
            ops.extend(sc_ops)
            y = sy + self._px(12)

        elif tab_id == "settings":
            cfg = jarvis_config.load_ui_settings()
            cur_accent = str(cfg["accent"])
            cur_fps = float(cfg["fps"])
            cur_voice = str(cfg["voice"])
            cur_speed = float(cfg["spoken_speed"])
            reconn_needed = self._needs_session_reconnect(cfg)

            status_txt = (
                self._settings_status_msg
                or (
                    "Voice or Custom Prompt changed — click Save & Reconnect to apply to current call."
                    if reconn_needed
                    else f"Active: {cur_voice} • {cur_fps:g} FPS • {cur_speed:g}x speed • {jarvis_config.ACCENT_PRESETS[cur_accent]['label']}"
                )
            )
            cy = y
            sy = cy + inner_pad
            _, sth = measure(status_txt, self.f_small, 600, inner_w)
            h_end = sy + sth + inner_pad
            ops.append((
                "rect", (pad, cy, pad + cw, h_end), r_card,
                _MENU_RGBA["accent_soft"], _MENU_RGBA["accent_border"], 28,
            ))
            ops.append(("text", pad + inner_pad, sy, status_txt, self.f_small, _MENU_RGB["accent_bright"], 600, inner_w))
            y = h_end + self._px(11)

            def draw_chip_grid(chips: list[tuple[str, str, bool, tuple[int, int, int] | None, object]], cols: int, row_h: int) -> None:
                nonlocal y
                gap_x = self._px(6)
                gap_y = self._px(6)
                chip_w = (inner_w - gap_x * (cols - 1)) // cols
                rows_cnt = (len(chips) + cols - 1) // cols
                cy_c = y
                sy_c = cy_c + inner_pad
                for idx, (cid, lbl, active_c, dot_rgb, cb) in enumerate(chips):
                    r_idx = idx // cols
                    c_idx = idx % cols
                    bx = pad + inner_pad + c_idx * (chip_w + gap_x)
                    by = sy_c + r_idx * (row_h + gap_y)
                    fill = _MENU_RGBA["accent_soft"] if active_c else _MENU_RGBA["bg_pill"]
                    bdr = _MENU_RGBA["accent_border"] if active_c else _MENU_RGBA["border"]
                    fg = _MENU_RGB["fg_main"] if active_c else _MENU_RGB["fg_sec"]
                    wt = 700 if active_c else 600
                    ops.append(("rect", (bx, by, bx + chip_w, by + row_h), r_pill, fill, bdr, 22))
                    if dot_rgb is not None:
                        dot_r = max(4, self._px(4.5))
                        dcx = bx + self._px(10) + dot_r
                        dcy = by + row_h // 2
                        ops.append(("dot", (dcx, dcy), dot_r, dot_rgb))
                        tw, th = measure(lbl, self.f_small, wt, chip_w - self._px(26))
                        tx = dcx + dot_r + self._px(7)
                    else:
                        tw, th = measure(lbl, self.f_small, wt, chip_w - self._px(8))
                        tx = bx + (chip_w - tw) // 2
                    ops.append(("text", tx, by + (row_h - th) // 2, lbl, self.f_small, fg, wt, chip_w - self._px(10)))
                    hits.append((bx, by, bx + chip_w, by + row_h, cid, cb))
                end_c = sy_c + rows_cnt * row_h + max(0, rows_cnt - 1) * gap_y + inner_pad
                # Insert background card behind chips
                ops.insert(len(ops) - sum(2 if c[3] is None else 3 for c in chips), ("rect", (pad, cy_c, pad + cw, end_c), r_card, _MENU_RGBA["bg_card"], _MENU_RGBA["border"], 22))
                y = end_c + self._px(11)

            # 1. Theme Accent
            add_section_hdr("Theme Accent (Instant)")
            accent_chips = [
                (
                    f"set_acc_{k}",
                    meta["label"],
                    cur_accent == k,
                    meta["swatch"],
                    (lambda ak=k: (self.overlay.set_accent(ak), self.render_tab("settings", preserve_scroll=True))),
                )
                for k, meta in jarvis_config.ACCENT_PRESETS.items()
            ]
            draw_chip_grid(accent_chips, cols=3, row_h=self._px(29))

            # 2. Live Screen Vision FPS (0.1 - 2.0)
            add_section_hdr(f"Live Screen Vision FPS  ({cur_fps:g} FPS • every {1.0 / cur_fps:.1f}s)")
            fps_vals: list[tuple[str, str, bool, None, object]] = [
                (
                    "set_fps_dec",
                    "- 0.1",
                    False,
                    None,
                    (lambda: (self.overlay.set_fps(round(max(0.1, cur_fps - 0.1), 1)), self.render_tab("settings", preserve_scroll=True))),
                )
            ]
            for fv in (0.25, 0.5, 1.0, 1.5, 2.0):
                fps_vals.append((
                    f"set_fps_{fv}",
                    f"{fv:g}",
                    abs(cur_fps - fv) < 0.03,
                    None,
                    (lambda val=fv: (self.overlay.set_fps(val), self.render_tab("settings", preserve_scroll=True))),
                ))
            fps_vals.append((
                "set_fps_inc",
                "+ 0.1",
                False,
                None,
                (lambda: (self.overlay.set_fps(round(min(2.0, cur_fps + 0.1), 1)), self.render_tab("settings", preserve_scroll=True))),
            ))
            draw_chip_grid(fps_vals, cols=7, row_h=self._px(29))

            # 3. Gemini Live Voice
            voice_desc = dict(jarvis_config.VOICE_OPTIONS).get(cur_voice, "Custom voice")
            add_section_hdr(f"Gemini Live Voice  ({cur_voice} — {voice_desc})")
            voice_chips = [
                (
                    f"set_voice_{vname}",
                    vname,
                    cur_voice.lower() == vname.lower(),
                    None,
                    (lambda vn=vname: (self.overlay.set_voice(vn), self.render_tab("settings", preserve_scroll=True))),
                )
                for vname, _ in jarvis_config.VOICE_OPTIONS
            ]
            draw_chip_grid(voice_chips, cols=4, row_h=self._px(29))

            # 4. Spoken Speed
            add_section_hdr(f"Spoken Reply Speed  ({cur_speed:g}x pitch-preserved)")
            speed_chips = [
                (
                    f"set_spd_{sv}",
                    f"{sv:g}x",
                    abs(cur_speed - sv) < 0.03,
                    None,
                    (lambda val=sv: (self.overlay.set_spoken_speed(val), self.render_tab("settings", preserve_scroll=True))),
                )
                for sv in (0.8, 0.9, 1.0, 1.15, 1.3, 1.5)
            ]
            draw_chip_grid(speed_chips, cols=6, row_h=self._px(29))

            # 5. Startup Defaults
            add_section_hdr("Startup Defaults (Saved for Next Launch)")
            startup_rows = [
                ("start_replies", "Start with Spoken Replies", "Speak replies aloud on launch (off = captions only)"),
                ("start_mic_muted", "Start with Mic Muted", "Keep microphone muted until clicked"),
                ("start_live_screen", "Start with Live Screen", "Stream desktop vision automatically at startup"),
            ]
            cy_s = y
            sy_s = cy_s + inner_pad
            row_h_s = self._px(40)
            gap_r = self._px(6)
            sw_w_s, sw_h_s = self._px(30), self._px(17)
            sw_on_s = _menu_switch_img(True, sw_w_s, sw_h_s, accent=cur_accent)
            sw_off_s = _menu_switch_img(False, sw_w_s, sw_h_s, accent=cur_accent)
            row_ops: list = []
            for idx, (skey, stitle, ssub) in enumerate(startup_rows):
                ry = sy_s + idx * (row_h_s + gap_r)
                is_on_s = bool(cfg.get(skey, False))
                row_ops.append(("rect", (pad + inner_pad, ry, pad + cw - inner_pad, ry + row_h_s), r_pill, _MENU_RGBA["bg_pill"], _MENU_RGBA["border"], 18))
                row_ops.append(("text", pad + inner_pad * 2, ry + self._px(5), stitle, self.f_small, _MENU_RGB["fg_main"], 600, inner_w - sw_w_s - self._px(28)))
                row_ops.append(("text", pad + inner_pad * 2, ry + self._px(20), ssub, self.f_small, _MENU_RGB["fg_muted"], 400, inner_w - sw_w_s - self._px(28)))
                row_ops.append(("img", (pad + cw - inner_pad * 2 - sw_w_s, ry + (row_h_s - sw_h_s) // 2), sw_on_s if is_on_s else sw_off_s))
                hits.append((
                    pad + inner_pad, ry, pad + cw - inner_pad, ry + row_h_s,
                    f"set_tog_{skey}",
                    (lambda k=skey, v=not is_on_s: (self.overlay.set_startup_flag(k, v), self.render_tab("settings", preserve_scroll=True))),
                ))
            end_s = sy_s + len(startup_rows) * row_h_s + (len(startup_rows) - 1) * gap_r + inner_pad
            ops.append(("rect", (pad, cy_s, pad + cw, end_s), r_card, _MENU_RGBA["bg_card"], _MENU_RGBA["border"], 22))
            ops.extend(row_ops)
            y = end_s + self._px(11)

            # 6. Modify Gemini Live (Custom Instructions)
            add_section_hdr("Modify Gemini Live (Custom Instructions)")
            cy_p = y
            sy_p = cy_p + inner_pad
            p_hint = "Type how Gemini Live should behave, reply, speak (e.g. concise Tenglish, coding assistant tone, extra safety rules):"
            _, phh = measure(p_hint, self.f_small, 400, inner_w)
            box_y1 = sy_p + phh + self._px(7)
            box_h = self._px(92)
            box_y2 = box_y1 + box_h
            box_rect = (pad + inner_pad, box_y1, pad + cw - inner_pad, box_y2)
            end_p = box_y2 + inner_pad
            ops.append(("rect", (pad, cy_p, pad + cw, end_p), r_card, _MENU_RGBA["bg_card"], _MENU_RGBA["border"], 22))
            ops.append(("text", pad + inner_pad, sy_p, p_hint, self.f_small, _MENU_RGB["fg_sec"], 400, inner_w))
            ops.append(("rect", box_rect, r_pill, _MENU_RGBA["bg_code"], _MENU_RGBA["border_strong"], 10))
            draft_val = self._draft_prompt
            preview_txt = draft_val if draft_val.strip() else "(No custom Gemini Live instructions set)"
            preview_col = _MENU_RGB["fg_main"] if draft_val.strip() else _MENU_RGB["fg_muted"]
            ops.append(("text", box_rect[0] + self._px(8), box_rect[1] + self._px(8), preview_txt, self.f_small, preview_col, 400, inner_w - self._px(16)))
            self._pending_prompt_box = box_rect
            self._pending_prompt_val = draft_val
            y = end_p + self._px(10)

            save_lbl = "Save & Reconnect" if reconn_needed else "Save Prompt"
            bx = pad
            bw1 = add_cta_button(bx, y, save_lbl, True, "set_save", lambda: self._action_save_prompt(reconnect=None))
            bx += bw1 + self._px(8)
            bw2 = add_cta_button(bx, y, "Clear Prompt", False, "set_clear_prompt", self._action_clear_prompt)
            bx += bw2 + self._px(8)
            add_cta_button(bx, y, "Reset Defaults", False, "set_reset", self._action_reset_defaults)
            y += self._px(34)

        else:  # about
            cfg = jarvis_config.load_ui_settings()
            keys = jarvis_config.load_gemini_keys()
            dj = sys.modules.get("desktop_jarvis")
            model_name = getattr(self.overlay.args, "model", None) or (getattr(dj, "MODEL", None) if dj else None) or "gemini-4-live"
            voice_name = str(cfg.get("voice") or os.getenv("GEMINI_LIVE_VOICE", "Aoede"))
            fps_val = float(cfg.get("fps", 0.5))
            speed_val = float(cfg.get("spoken_speed", 1.0))
            acc_lbl = jarvis_config.ACCENT_PRESETS[str(cfg.get("accent", "ultramarine"))]["label"]

            cy = y
            sy = cy + inner_pad
            _, t1h = measure(jarvis_config.APP_NAME, self.f_h1, 700, inner_w)
            _, t2h = measure("Desktop Gemini Live Voice & Vision Assistant", self.f_body, 400, inner_w)
            h_end = sy + t1h + self._px(3) + t2h + inner_pad
            ops.append(("rect", (pad, cy, pad + cw, h_end), r_card, _MENU_RGBA["accent_soft"], _MENU_RGBA["accent_border"], 34))
            ops.append(("text", pad + inner_pad, sy, jarvis_config.APP_NAME, self.f_h1, _MENU_RGB["fg_main"], 700, inner_w))
            ops.append(("text", pad + inner_pad, sy + t1h + self._px(3), "Desktop Gemini Live Voice & Vision Assistant", self.f_body, _MENU_RGB["fg_sec"], 400, inner_w))
            y = h_end + self._px(9)

            rows = [
                ("Model & Voice", f"{model_name}  •  Voice: {voice_name}  •  {fps_val:g} FPS  •  {speed_val:g}x speed"),
                ("Theme & Prompt", f"Accent: {acc_lbl}  •  Custom prompt: {'Active' if cfg.get('custom_live_prompt') else 'Default'}"),
                ("API Keys", f"{len(keys)} key{'s' if len(keys) != 1 else ''} active ({'Primary + Backup failover' if len(keys) > 1 else 'Primary only'})"),
                ("Settings & Env", f"{jarvis_config.get_settings_path()}\n{jarvis_config.get_save_env_path()}"),
                ("Safety", 'Say "Stop" to abort queue, "Quit Jarvis" to exit, or cursor to top-left (0, 0).'),
            ]
            cy = y
            sy = cy + inner_pad
            ab_ops = []
            for idx, (lbl, val) in enumerate(rows):
                if idx > 0:
                    sy += self._px(7)
                _, lh = measure(lbl, self.f_small, 700, inner_w)
                ab_ops.append(("text", pad + inner_pad, sy, lbl, self.f_small, _MENU_RGB["fg_main"], 700, inner_w))
                sy += lh + self._px(1)
                _, vh = measure(val, self.f_small, 400, inner_w)
                ab_ops.append(("text", pad + inner_pad, sy, val, self.f_small, _MENU_RGB["fg_sec"], 400, inner_w))
                sy += vh
            sy += inner_pad
            ops.append(("rect", (pad, cy, pad + cw, sy), r_card, _MENU_RGBA["bg_card"], _MENU_RGBA["border"], 22))
            ops.extend(ab_ops)
            y = sy + self._px(11)

            add_cta_button(pad, y, "Update API Keys...", True, "cta_keys", self.overlay._open_key_setup)
            y += self._px(34)

        total_h = max(self.view_h, y + self._px(10))
        surface = Image.new("RGBA", (w, total_h), _MENU_RGBA["bg_content"])
        for op in ops:
            if op[0] == "rect":
                _, box, rad, fill_rgba, bdr_rgba, sheen = op
                _draw_rounded_card(surface, box, rad, fill_rgba, bdr_rgba, top_sheen_a=sheen)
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
        self._render_tabs()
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

    # --- Critically Damped Spring Smooth Scrolling (yview + zero-alloc thumb coords) ---
    def scroll_by(self, delta_px: float) -> None:
        self.scroll_to(self._scroll_target + delta_px, immediate=False)

    def scroll_to(self, target_px: float, immediate: bool = False) -> None:
        if self._closing or not self.is_alive():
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
        if self._closing or not self.is_alive():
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
        omega = 15.0
        sdt = dt * 0.5
        for _ in range(2):
            acc = omega * omega * (self._scroll_target - self._scroll_y) - 2.0 * omega * self._scroll_vel
            self._scroll_vel += acc * sdt
            self._scroll_y += self._scroll_vel * sdt
        self._scroll_y = max(0.0, min(self._max_scroll, self._scroll_y))
        self._apply_scroll_position()
        self._scroll_after_id = self.win.after(6, self._scroll_tick)

    def _on_mousewheel(self, event) -> None:
        if self._closing or not self.is_alive() or self._max_scroll <= 0.0:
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

    # --- Zero-Allocation 4x-AA Rounded Pill Scrollbar ---
    def _scrollbar_metrics(self) -> tuple[int, int] | None:
        if self._max_scroll <= 0.5:
            return None
        pad_v = self._px(6)
        track_h = max(20, self.view_h - pad_v * 2)
        frac_vis = min(1.0, self.view_h / max(1.0, self._total_scroll_h))
        thumb_h = max(self._px(26), round(track_h * frac_vis))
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
        sb_hover_col = _get_accent_preset(self.overlay.accent)["sb_hover"]
        for attr, col in (("_sb_thumb_idle", (66, 74, 92, 255)), ("_sb_thumb_hover", sb_hover_col)):
            im = Image.new("RGBA", (w, th), _MENU_RGBA["bg_content"])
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

    # --- Viewport Interactive CTA Buttons ---
    def _set_view_hover(self, bid, box=None) -> None:
        if bid == self._hover_view:
            return
        self._hover_view = bid
        self._view_canvas.configure(cursor="hand2" if bid else "arrow")
        if bid is None or box is None:
            self._view_canvas.itemconfigure(self._view_hov_id, image="")
            return
        x1, y1, x2, y2 = box
        bw, bh = x2 - x1, y2 - y1
        ov = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        is_primary = bid in ("cta_features", "cta_keys", "set_save")
        fill = _MENU_RGBA["accent_hover"] if is_primary else _MENU_RGBA["bg_pill_hover"]
        bdr = _MENU_RGBA["accent_border"] if is_primary else _MENU_RGBA["border_strong"]
        _draw_rounded_card(ov, (0, 0, bw, bh), self._px(7), (*fill[:3], 115), bdr)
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
        self._render_header(force=force)
        self._render_sidebar(force=force)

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
            _wings_1x(st, self.live, self.muted, self.mic_muted, None, "center", accent=self.accent)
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
        root.protocol("WM_DELETE_WINDOW", self.quit)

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

    def _start_genie(self, mode: str, panel: "_MascotMenuPanel", start_u: float | None = None):
        _ox, oy = self._menu_anchor_point()
        px, py, _pw, ph = panel.current_box()
        anchored_above = (py + ph * 0.5) >= oy
        slide_dy = float(-panel._px(16) if anchored_above else panel._px(16))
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
        _place_hwnd_behind(panel.hwnd, self.hwnd)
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
            return

        cx, cy, ca = self._eval_menu_anim(self._genie_mode, u, px, py, slide_dy)
        panel.set_transform(cx, cy, ca)
        self._genie_after_id = self.root.after(6, self._genie_tick)

    def open_menu(self, initial_tab: str = "how_to", animate: bool = True):
        if self.closing:
            return
        if self._genie_mode == "open" and self._menu_panel is not None and self._menu_panel.is_alive():
            self._menu_panel.render_tab(initial_tab)
            self._menu_panel.sync_live_state(force=True)
            return
        if self._menu_panel is not None and self._menu_panel.is_alive() and self._genie_mode != "close":
            self._menu_panel.render_tab(initial_tab)
            self._menu_panel.sync_live_state(force=True)
            self._menu_panel.set_transform(*self._menu_panel._compute_position(), 255)
            try:
                self._menu_panel.win.focus_force()
            except Exception:
                pass
            self.menu_open = True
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
        panel = self._menu_panel = _MascotMenuPanel(self, initial_tab=initial_tab, start_hidden=animate)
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
            self.close_menu(animate=True)
        else:
            self.open_menu("how_to", animate=True)

    def toggle_mic(self):
        self.mic_muted = not self.mic_muted
        if self.session and hasattr(self.session, "set_mic_muted"):
            self.session.set_mic_muted(self.mic_muted)
        self.last_frame = None
        self.draw(self.session.state if self.session else "")
        if self._menu_panel is not None and self._menu_panel.is_alive():
            self._menu_panel.sync_live_state(force=True)

    def toggle_speaker(self):
        self.muted = not self.muted
        if self.session:
            self.session.set_muted(self.muted)
        self.last_frame = None
        self.draw(self.session.state if self.session else "")
        if self._menu_panel is not None and self._menu_panel.is_alive():
            self._menu_panel.sync_live_state(force=True)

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

    def set_fps(self, fps_val: float, save: bool = True) -> None:
        clamped = round(max(0.1, min(2.0, float(fps_val))), 2)
        self.fps = clamped
        self.args.fps = clamped
        dj = sys.modules.get("desktop_jarvis")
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
        dj = sys.modules.get("desktop_jarvis")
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
        self._session_voice = self.voice
        self._session_prompt = self.custom_live_prompt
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
        self.close_menu(animate=False)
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
        if (px - cfg["menu_x"])**2 + (ly - MENU_Y)**2 <= 21**2:
            return "menu"
        if (px - cfg["close_x"])**2 + (ly - CLOSE_Y)**2 <= 21**2:
            return "close"
        lx1, ly1, lx2, ly2 = cfg["live_rect"]
        if (lx1 - 2) <= px <= (lx2 + 2) and (ly1 - 3) <= ly <= (ly2 + 3):
            return "live"
        return None

    def _activate_zone(self, zone):
        if zone == "mic":
            self.toggle_mic()
            return
        if zone == "speaker":
            self.toggle_speaker()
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
            if self.menu_open:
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
        ease = max(0.0, min(1.08, self.anim))
        self.vis_width = round(WIDTH + (PILL_WIDTH - WIDTH) * min(1.0, ease))
        if self.vis_width % 2:
            self.vis_width += 1
        frame = render_frame(
            EXPANDED_WIDTH, state, self.live, self.muted, self.mic_muted,
            self.hover_btn, progress=ease, bounce_y=self._bounce_y, blink=blink, implode=implode,
            layout=self.layout, menu_open=self.menu_open, accent=self.accent,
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
        if self.closing and not self.worker and implode_done:
            self.close_menu(animate=False)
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

        if self.menu_open and not self._drag_moved and not imploding and not self.closing:
            target_expanded = True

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
            self.hover_btn = raw_hover if raw_hover in ("mic", "speaker", "live", "menu", "close") else None
            state = ""
            if self.session:
                state = "Stopping" if self.session.stop.is_set() else self.session.state

            frame_key = (state, self.live, self.layout, round(self.anim, 3), round(self._bounce_y, 2), blink_q, self.muted, self.mic_muted, self.hover_btn, self.menu_open)
            if frame_key != self.last_frame:
                self.draw(state, blink=blink_val)
                self.last_frame = frame_key
            if self._menu_panel is not None and self._menu_panel.is_alive():
                self._menu_panel.sync_live_state()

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
                        if self._cap_persist:
                            self._cap_hide_at = float("inf")
                        else:
                            hold = max(5.0, min(10.0, 2.8 + 0.055 * len(cap_txt))) if cap_done else 12.0
                            self._cap_hide_at = now + hold
                else:
                    self._cap_persist = False
                    self._cap_done = True
                    self._cap_hide_at = 0.0

        if self._cap_text and self._cap_reveal_px < self._cap_total_px:
            reveal_speed = max(540.0, self._cap_total_px / 1.35)
            self._cap_reveal_px = min(self._cap_total_px, self._cap_reveal_px + reveal_speed * dt)
            if self._cap_done and not self._cap_persist:
                self._cap_hide_at = max(self._cap_hide_at, now + 4.5)

        cap_target = 1.0 if (self._cap_text and (self._cap_persist or now < self._cap_hide_at) and not self.closing and not self.menu_open) else 0.0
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
        self.caption_persist = False
        self.caption_seq = 0

    def set_muted(self, muted: bool):
        self.muted = muted
        if muted and self._player is not None:
            self._player.clear()

    def set_mic_muted(self, muted: bool):
        self.mic_muted = muted

    def set_caption(self, text: str, done: bool = False, persist: bool = False):
        clean = " ".join(text.split())
        with self._cap_lock:
            self.caption = clean
            self.caption_done = done
            self.caption_persist = bool(persist) if clean else False
            self.caption_seq += 1

    def get_caption(self):
        with self._cap_lock:
            return self.caption_seq, self.caption, self.caption_done, self.caption_persist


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

    def handle_reply(text: str, done: bool, persist: bool = False):
        session.set_caption(text, done, persist=persist)
        if not session.stop.is_set() and session.state != "Working":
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
        if hasattr(desktop_jarvis, "set_live_fps"):
            desktop_jarvis.set_live_fps(args.fps)
        if hasattr(desktop_jarvis, "set_spoken_speed"):
            desktop_jarvis.set_spoken_speed(getattr(args, "spoken_speed", 1.0))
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
