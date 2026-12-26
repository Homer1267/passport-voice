#!/usr/bin/env python3
"""生成 Passport Voice 原创 64x64 抗锯齿 RGB565 图标与轻量开机提示音。

仅使用 Python 标准库，可复现生成：
- firmware/main/passport_icon_asset.h
- firmware/assets/passport-icon.svg
- firmware/assets/music/passport-boot-16k.pcm
"""

from __future__ import annotations

import math
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICON_HEADER = ROOT / "main" / "passport_icon_asset.h"
ICON_SVG = ROOT / "assets" / "passport-icon.svg"
BOOT_PCM = ROOT / "assets" / "music" / "passport-boot-16k.pcm"

SIZE = 64
SSAA = 4
BG_RGB = (0x0B, 0x10, 0x18)  # 精确匹配 ui_status.c 中的 UI_BG = 0x0B1018


def rgb_to_rgb565_le(r: float, g: float, b: float) -> tuple[int, int]:
    ri = max(0, min(31, int(round(r * 31.0 / 255.0))))
    gi = max(0, min(63, int(round(g * 63.0 / 255.0))))
    bi = max(0, min(31, int(round(b * 31.0 / 255.0))))
    val = (ri << 11) | (gi << 5) | bi
    return (val & 0xFF, (val >> 8) & 0xFF)


def dist_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    denom = vx * vx + vy * vy
    t = 0.0 if denom == 0.0 else max(0.0, min(1.0, (wx * vx + wy * vy) / denom))
    cx, cy = ax + t * vx, ay + t * vy
    return math.hypot(px - cx, py - cy)


def dist_arc(
    px: float,
    py: float,
    cx: float,
    cy: float,
    radius: float,
    start_deg: float,
    end_deg: float,
) -> float:
    """点到圆弧的距离（角度以数学直角坐标系逆时针为正，y 向下时使用 atan2）。"""
    dx, dy = px - cx, py - cy
    ang = math.degrees(math.atan2(dy, dx))
    if ang < 0:
        ang += 360.0
    # 归一化范围判定
    s = start_deg % 360.0
    e = end_deg % 360.0
    if s <= e:
        inside = s <= ang <= e
    else:
        inside = ang >= s or ang <= e
    if inside:
        return abs(math.hypot(dx, dy) - radius)
    p1x = cx + radius * math.cos(math.radians(s))
    p1y = cy + radius * math.sin(math.radians(s))
    p2x = cx + radius * math.cos(math.radians(e))
    p2y = cy + radius * math.sin(math.radians(e))
    return min(math.hypot(px - p1x, py - p1y), math.hypot(px - p2x, py - p2y))


def clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def blend(dst: tuple[float, float, float], src: tuple[float, float, float], alpha: float) -> tuple[float, float, float]:
    a = clamp01(alpha)
    return (
        lerp(dst[0], src[0], a),
        lerp(dst[1], src[1], a),
        lerp(dst[2], src[2], a),
    )


def sample_pixel(x: float, y: float) -> tuple[float, float, float]:
    cx, cy = 32.0, 32.0
    color = (float(BG_RGB[0]), float(BG_RGB[1]), float(BG_RGB[2]))

    # 1. 中心极柔和青蓝径向光晕（边缘归零，保证四角严格为 BG_RGB）
    d_center = math.hypot(x - cx, y - (cy - 2.0))
    if d_center < 28.0:
        glow = ((1.0 - d_center / 28.0) ** 2.6) * 0.24
        color = blend(color, (34.0, 211.0, 238.0), glow)

    # 2. 青绿 -> 冰青垂直渐变主色
    t_grad = clamp01((y - 12.0) / 38.0)
    fg_main = (
        lerp(103.0, 20.0, t_grad),   # #67E8F9 -> #14B8A6
        lerp(232.0, 184.0, t_grad),
        lerp(249.0, 166.0, t_grad),
    )
    fg_soft = (
        lerp(125.0, 45.0, t_grad),
        lerp(211.0, 212.0, t_grad),
        lerp(252.0, 191.0, t_grad),
    )

    # 3. 麦克风胶囊本体（圆角竖直胶囊）
    d_capsule = dist_segment(x, y, cx, 19.0, cx, 32.5) - 6.6
    if d_capsule < 1.2:
        alpha = clamp01(1.0 - d_capsule)
        # 内部左上高光细节，立体感更强
        highlight = clamp01((cx - x + 2.0) / 10.0) * 0.16 * clamp01((30.0 - y) / 16.0)
        cap_color = blend(fg_main, (240.0, 253.0, 250.0), highlight)
        color = blend(color, cap_color, alpha)

    # 胶囊内部三条细腻横向声栅刻线（增加精致度）
    if -4.0 <= (x - cx) <= 4.0:
        for slot_y in (20.5, 24.5, 28.5):
            d_slot = dist_segment(x, y, cx - 2.6, slot_y, cx + 2.6, slot_y) - 0.65
            if d_slot < 0.8:
                color = blend(color, (11.0, 16.0, 24.0), clamp01(1.0 - d_slot) * 0.42)

    # 4. 弧形拾音支架 (下半圆，半径 11.8，线宽 3.1)
    d_cradle = dist_arc(x, y, cx, 31.0, 11.6, 0.0, 180.0) - 1.55
    # 支架立柱与底座
    d_stem = dist_segment(x, y, cx, 42.6, cx, 49.5) - 1.55
    d_base = dist_segment(x, y, cx - 7.0, 49.5, cx + 7.0, 49.5) - 1.55
    d_stand = min(d_cradle, d_stem, d_base)
    if d_stand < 1.2:
        color = blend(color, fg_main, clamp01(1.0 - d_stand))

    # 5. 左右对称双层声波弧
    d_wave_l1 = dist_arc(x, y, cx, 26.5, 17.0, 150.0, 210.0) - 1.25
    d_wave_r1 = dist_arc(x, y, cx, 26.5, 17.0, 330.0, 30.0) - 1.25
    d_wave_inner = min(d_wave_l1, d_wave_r1)
    if d_wave_inner < 1.2:
        color = blend(color, fg_soft, clamp01(1.0 - d_wave_inner) * 0.92)

    d_wave_l2 = dist_arc(x, y, cx, 26.5, 22.8, 154.0, 206.0) - 1.15
    d_wave_r2 = dist_arc(x, y, cx, 26.5, 22.8, 334.0, 26.0) - 1.15
    d_wave_outer = min(d_wave_l2, d_wave_r2)
    if d_wave_outer < 1.2:
        color = blend(color, fg_soft, clamp01(1.0 - d_wave_outer) * 0.58)

    return color


def generate_icon() -> None:
    data = bytearray()
    for py in range(SIZE):
        for px in range(SIZE):
            r_sum = g_sum = b_sum = 0.0
            for sy in range(SSAA):
                for sx in range(SSAA):
                    fx = px + (sx + 0.5) / SSAA
                    fy = py + (sy + 0.5) / SSAA
                    r, g, b = sample_pixel(fx, fy)
                    r_sum += r
                    g_sum += g
                    b_sum += b
            inv = 1.0 / (SSAA * SSAA)
            lo, hi = rgb_to_rgb565_le(r_sum * inv, g_sum * inv, b_sum * inv)
            data.append(lo)
            data.append(hi)

    assert len(data) == SIZE * SIZE * 2 == 8192
    bg_lo, bg_hi = rgb_to_rgb565_le(*BG_RGB)
    # 强制核验四角与背景无缝融合
    assert (data[0], data[1]) == (bg_lo, bg_hi), f"Corner mismatch: {(data[0], data[1])} != {(bg_lo, bg_hi)}"
    assert (data[-2], data[-1]) == (bg_lo, bg_hi)

    lines = [
        "#pragma once",
        "",
        '#include "lvgl.h"',
        "",
        "/*",
        " * Original 64x64 RGB565 icon for Passport Voice (MIT License).",
        " * Generated by firmware/tools/generate_assets.py with 4x4 SSAA.",
        f" * Background matches UI_BG (#0B1018 -> RGB565 LE 0x{bg_lo:02X}, 0x{bg_hi:02X}).",
        " */",
        f"static const uint8_t s_passport_icon_data[{len(data)}] = {{",
    ]
    for offset in range(0, len(data), 16):
        chunk = ", ".join(f"0x{b:02X}" for b in data[offset : offset + 16])
        lines.append(f"    {chunk},")
    lines.append("};")
    lines.append("")
    ICON_HEADER.write_text("\n".join(lines), encoding="utf-8")

    # 同步导出 SVG 矢量版本
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
  <defs>
    <linearGradient id="pvGrad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#67E8F9"/>
      <stop offset="100%" stop-color="#14B8A6"/>
    </linearGradient>
    <radialGradient id="pvGlow" cx="50%" cy="46%" r="44%">
      <stop offset="0%" stop-color="#22D3EE" stop-opacity="0.28"/>
      <stop offset="100%" stop-color="#0B1018" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="64" height="64" rx="12" fill="#0B1018"/>
  <circle cx="32" cy="30" r="28" fill="url(#pvGlow)"/>
  <rect x="25.4" y="12.4" width="13.2" height="26.7" rx="6.6" fill="url(#pvGrad)"/>
  <line x1="29.4" y1="20.5" x2="34.6" y2="20.5" stroke="#0B1018" stroke-opacity="0.42" stroke-width="1.3" stroke-linecap="round"/>
  <line x1="29.4" y1="24.5" x2="34.6" y2="24.5" stroke="#0B1018" stroke-opacity="0.42" stroke-width="1.3" stroke-linecap="round"/>
  <line x1="29.4" y1="28.5" x2="34.6" y2="28.5" stroke="#0B1018" stroke-opacity="0.42" stroke-width="1.3" stroke-linecap="round"/>
  <path d="M20.4 31 A11.6 11.6 0 0 0 43.6 31" fill="none" stroke="url(#pvGrad)" stroke-width="3.1" stroke-linecap="round"/>
  <line x1="32" y1="42.6" x2="32" y2="49.5" stroke="url(#pvGrad)" stroke-width="3.1" stroke-linecap="round"/>
  <line x1="25" y1="49.5" x2="39" y2="49.5" stroke="url(#pvGrad)" stroke-width="3.1" stroke-linecap="round"/>
  <path d="M17.3 18 A17 17 0 0 0 17.3 35" fill="none" stroke="#67E8F9" stroke-opacity="0.9" stroke-width="2.5" stroke-linecap="round"/>
  <path d="M46.7 18 A17 17 0 0 1 46.7 35" fill="none" stroke="#67E8F9" stroke-opacity="0.9" stroke-width="2.5" stroke-linecap="round"/>
  <path d="M11.5 16.5 A22.8 22.8 0 0 0 11.5 36.5" fill="none" stroke="#2DD4BF" stroke-opacity="0.58" stroke-width="2.3" stroke-linecap="round"/>
  <path d="M52.5 16.5 A22.8 22.8 0 0 1 52.5 36.5" fill="none" stroke="#2DD4BF" stroke-opacity="0.58" stroke-width="2.3" stroke-linecap="round"/>
</svg>
"""
    ICON_SVG.parent.mkdir(parents=True, exist_ok=True)
    ICON_SVG.write_text(svg, encoding="utf-8")
    print(f"Generated {ICON_HEADER} ({len(data)} bytes, corner=0x{bg_lo:02X},0x{bg_hi:02X})")


def generate_boot_pcm() -> None:
    """生成 0.55 秒清新双音阶开机提示音（16 kHz / 16-bit / mono PCM）。"""
    sr = 16000
    dur = 0.55
    n = int(sr * dur)
    samples = bytearray()
    for i in range(n):
        t = i / sr
        if t < 0.18:
            # 第一音：E5 (659.25 Hz)
            local = t
            env = min(1.0, local / 0.012) * math.exp(-local * 7.5)
            val = math.sin(2.0 * math.pi * 659.25 * local) * 0.75 + math.sin(2.0 * math.pi * 1318.5 * local) * 0.25
        else:
            # 第二音：B5 (987.77 Hz)
            local = t - 0.18
            env = min(1.0, local / 0.012) * math.exp(-local * 6.2)
            val = math.sin(2.0 * math.pi * 987.77 * local) * 0.8 + math.sin(2.0 * math.pi * 1975.5 * local) * 0.2
        pcm = max(-32767, min(32767, int(val * env * 9500)))
        samples.extend(struct.pack("<h", pcm))
    BOOT_PCM.parent.mkdir(parents=True, exist_ok=True)
    BOOT_PCM.write_bytes(bytes(samples))
    print(f"Generated {BOOT_PCM} ({len(samples)} bytes, {dur:.2f}s)")


if __name__ == "__main__":
    generate_icon()
    generate_boot_pcm()
