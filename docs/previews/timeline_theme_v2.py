#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
时间轴配色 v2：完整重构方案预览（仅设计稿，不改程序）。

与 v1 不同：不再保留现有字幕块颜色，每个方案是一套完整的
画布 / 字幕外 / 未激活块 / 激活块 / 波形 / 边界线 / 播放头配色。

输出：
- theme_v2_sheet.png            6 套方案对比总表（含暂定墨蓝基线）
- theme_v2_<id>.png             每套方案完整效果图
"""

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from timeline_theme_preview import PEAKS  # noqa: E402  复用同一份仿真波形

FONT_REG = r"C:\Windows\Fonts\msyh.ttc"
FONT_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"

SS = 2
W1 = 1908
CANVAS_H = 132
SCROLL_H = 14
RULER_H = 18
WAVE_TOP = RULER_H + 2
WAVE_BOT = CANVAS_H - 4

VIEW_A = 33.8
VIEW_B = 46.8
BLOCKS = [(34.15, 35.95), (36.08, 38.10), (38.95, 41.10), (41.30, 45.90)]
ACTIVE_IDX = 1
PLAYHEAD_T = 36.14

# 墨蓝基线沿用 v1 的块配色（作为对照）
SCHEMES = [
    {
        "id": "aegisub_final",
        "name": "Aegisub 绿波 · 统一波形",
        "tag": "拟实装",
        "concept": "字幕外与非激活块波形同色，非激活块仅靠白灰 A/B 边界线标识；激活块保持深绿底 + 同色绿波 + 亮红蓝线",
        "BG": "#000000", "OUT_BG": "#000000", "OUT_WAVE": "#3dbb44",
        "AXIS": "#0c3311", "TICK": "#3fbe46", "TICK_MINOR": "#1a5c20",
        "THUMB": "#2f9a36",
        "BLOCK_BG": "#000000", "BLOCK_WAVE": "#3dbb44",
        "ACTIVE_BG": "#123c14", "ACTIVE_WAVE": "#3dbb44",
        "EDGE_OTHER": "#bebebe", "EDGE_START": "#ff3b30", "EDGE_END": "#4d8cff",
        "PLAYHEAD": "#f2f2f2",
    },
    {
        "id": "inkblue",
        "name": "墨蓝",
        "tag": "当前暂定",
        "concept": "保留金色激活块与蓝灰未激活块，仅把全局底色抬成深墨蓝",
        "BG": "#131b25", "OUT_BG": "#1a2532", "OUT_WAVE": "#456379",
        "AXIS": "#2e4559", "TICK": "#a4b6c9", "TICK_MINOR": "#5d748b",
        "THUMB": "#5f7b93",
        "BLOCK_BG": "#222a30", "BLOCK_WAVE": "#6fb7d6",
        "ACTIVE_BG": "#a08a28", "ACTIVE_WAVE": "#6fb7d6",
        "EDGE_OTHER": "#bebebe", "EDGE_START": "#d80000", "EDGE_END": "#0000d8",
        "PLAYHEAD": "#00e5ff",
    },
    {
        "id": "cold_blue",
        "name": "冰蓝工作室",
        "tag": "专业向",
        "concept": "中性炭底 + 冰蓝波形，激活块用深蓝面板配近白冰蓝波光，琥珀色播放头（非 Aegisub 默认色）",
        "BG": "#1e2329", "OUT_BG": "#171b20", "OUT_WAVE": "#4b6075",
        "AXIS": "#30404f", "TICK": "#a9b8c7", "TICK_MINOR": "#5e6f80",
        "THUMB": "#617f9b",
        "BLOCK_BG": "#242e3a", "BLOCK_WAVE": "#8fc6e8",
        "ACTIVE_BG": "#2b4f70", "ACTIVE_WAVE": "#d4f1ff",
        "EDGE_OTHER": "#c2ced9", "EDGE_START": "#ff5648", "EDGE_END": "#4da3ff",
        "PLAYHEAD": "#ffd24a",
    },
    {
        "id": "aegisub_green",
        "name": "Aegisub 绿波",
        "tag": "层次修正",
        "concept": "保留纯黑底与绿波：非激活块压暗波形、弱化白灰边界，激活块用更亮的绿波和红蓝线抓焦点",
        "BG": "#000000", "OUT_BG": "#000000", "OUT_WAVE": "#1f7a26",
        "AXIS": "#0c3311", "TICK": "#3fbe46", "TICK_MINOR": "#1a5c20",
        "THUMB": "#2f9a36",
        "BLOCK_BG": "#000000", "BLOCK_WAVE": "#2b8f32",
        "ACTIVE_BG": "#123c14", "ACTIVE_WAVE": "#8ff29a",
        "EDGE_OTHER": "#7f8c82", "EDGE_START": "#ff3b30", "EDGE_END": "#4d8cff",
        "PLAYHEAD": "#f2f2f2",
    },
    {
        "id": "light_paper",
        "name": "纸面浅色",
        "tag": "浅色界面",
        "concept": "白纸底 + 柔和蓝波，激活句用暖沙金底配琥珀细描边和深蓝波，层次清楚又不刺眼",
        "light": True,
        "BG": "#f4f6f9", "OUT_BG": "#e9edf2", "OUT_WAVE": "#b4c1cf",
        "AXIS": "#c7d1dc", "TICK": "#3c4756", "TICK_MINOR": "#98a4b2",
        "THUMB": "#a2b2c3",
        "BLOCK_BG": "#ffffff", "BLOCK_WAVE": "#5d93d6",
        "ACTIVE_BG": "#ffe08a", "ACTIVE_WAVE": "#1f5aa3",
        "ACTIVE_OUTLINE": "#d99a00", "ACTIVE_OUTLINE_W": 2,
        "EDGE_OTHER": "#8794a3", "EDGE_START": "#cf1f1f", "EDGE_END": "#1558b0",
        "PLAYHEAD": "#7c3aed",
    },
    {
        "id": "mint_graphite",
        "name": "石墨薄荷",
        "tag": "低饱和",
        "concept": "深石墨绿底 + 薄荷波形，激活块用更亮的青绿面板与近白波光，珊瑚色起点线",
        "BG": "#111a19", "OUT_BG": "#0d1615", "OUT_WAVE": "#3c5e58",
        "AXIS": "#28443f", "TICK": "#a3c9c0", "TICK_MINOR": "#587c74",
        "THUMB": "#5d8a80",
        "BLOCK_BG": "#192825", "BLOCK_WAVE": "#74d9c0",
        "ACTIVE_BG": "#2c4f45", "ACTIVE_WAVE": "#d5fff1",
        "EDGE_OTHER": "#b9d6cf", "EDGE_START": "#ff6f61", "EDGE_END": "#58b6ff",
        "PLAYHEAD": "#ffd166",
    },
    {
        "id": "warm_amber",
        "name": "暖纸琥珀",
        "tag": "音频工具风",
        "concept": "深咖啡底 + 沙金波形，像传统音频软件；激活块为古铜色面板配奶油波光，亮青播放头",
        "BG": "#1d1a15", "OUT_BG": "#161310", "OUT_WAVE": "#5a5042",
        "AXIS": "#3a332a", "TICK": "#c8b9a3", "TICK_MINOR": "#7d6f5d",
        "THUMB": "#8b7a63",
        "BLOCK_BG": "#28231c", "BLOCK_WAVE": "#e3c58d",
        "ACTIVE_BG": "#4d3c1d", "ACTIVE_WAVE": "#ffe1a3",
        "EDGE_OTHER": "#d9cdb9", "EDGE_START": "#ff6a4b", "EDGE_END": "#5da8e0",
        "PLAYHEAD": "#7fe4ff",
    },
    {
        "id": "violet_dusk",
        "name": "绛紫夜",
        "tag": "DAW 风",
        "concept": "深靛紫底 + 薰衣草紫波形，激活块为紫罗兰面板配暖金波光，薄荷青播放头",
        "BG": "#141322", "OUT_BG": "#0f0e1b", "OUT_WAVE": "#4f4f80",
        "AXIS": "#34345e", "TICK": "#b8b6dd", "TICK_MINOR": "#6d6ba0",
        "THUMB": "#7d7bc0",
        "BLOCK_BG": "#1e1c34", "BLOCK_WAVE": "#a6a4ff",
        "ACTIVE_BG": "#3c2d63", "ACTIVE_WAVE": "#ffd98f",
        "EDGE_OTHER": "#c3c0e8", "EDGE_START": "#ff5d7a", "EDGE_END": "#58b8ff",
        "PLAYHEAD": "#66f2d6",
    },
]


PAPER_BLUE_VARIANT = {
    "id": "light_blue",
    "name": "纸面浅色 · 蓝选",
    "tag": "变体",
    "concept": "非激活块底色 #B4C1CF 配白波，激活块底色 #5D93D6 配白波，同一蓝色系拉开层级",
    "light": True,
    "BG": "#f4f6f9", "OUT_BG": "#e9edf2", "OUT_WAVE": "#b4c1cf",
    "AXIS": "#bcc8d5", "TICK": "#3c4756", "TICK_MINOR": "#98a4b2",
    "THUMB": "#a2b2c3",
    "BLOCK_BG": "#b4c1cf", "BLOCK_WAVE": "#ffffff",
    "ACTIVE_BG": "#5d93d6", "ACTIVE_WAVE": "#f2f8ff",
    "EDGE_OTHER": "#6b7a8a", "EDGE_START": "#c62828", "EDGE_END": "#0d3b75",
    "PLAYHEAD": "#1f2937",
}


def s(v):
    return int(round(v * SS))


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def render_strip(sc):
    W, H = W1 * SS, (CANVAS_H + SCROLL_H) * SS
    img = Image.new("RGB", (W, H), sc["BG"])
    d = ImageDraw.Draw(img)
    pps = W1 / (VIEW_B - VIEW_A)

    def t2x(t):
        return (t - VIEW_A) * pps

    # 标尺
    minor = 0.1
    for i in range(int(np.floor(VIEW_A / minor)), int(np.ceil(VIEW_B / minor)) + 1):
        if i % 10 == 0:
            continue
        x = t2x(i * minor)
        if 0 <= x <= W1:
            d.line([(s(x), s(RULER_H - 3)), (s(x), s(RULER_H))],
                   fill=sc["TICK_MINOR"], width=SS)
    font_ruler = ImageFont.truetype(FONT_REG, 11 * SS)
    for sec in range(int(VIEW_A) + 1, int(VIEW_B) + 1):
        x = t2x(sec)
        if -10 <= x <= W1:
            d.line([(s(x), s(RULER_H - 5)), (s(x), s(RULER_H))],
                   fill=sc["TICK"], width=SS)
            d.text((s(x + 3), s(0)), f"00:{sec:02d}", font=font_ruler, fill=sc["TICK"])

    # 波形区分区底色
    state = np.zeros(W1, dtype=np.int8)
    spans = []
    for a, b in BLOCKS:
        x0 = max(0, int(t2x(a)))
        x1 = min(W1, int(t2x(b)) + 1)
        if x1 > x0:
            state[x0:x1] = 1
            spans.append((x0, x1))
    y0, y1 = WAVE_TOP - 2, WAVE_BOT + 2
    d.rectangle([0, s(y0), W, s(y1)], fill=sc["OUT_BG"])
    for x0, x1 in spans:
        d.rectangle([s(x0), s(y0), s(x1), s(y1)], fill=sc["BLOCK_BG"])
    active_x0 = max(0, int(t2x(BLOCKS[ACTIVE_IDX][0])))
    active_x1 = min(W1, int(t2x(BLOCKS[ACTIVE_IDX][1])) + 1)
    d.rectangle([s(active_x0), s(y0), s(active_x1), s(y1)], fill=sc["ACTIVE_BG"])
    if sc.get("ACTIVE_OUTLINE"):
        ow = max(1, int(sc.get("ACTIVE_OUTLINE_W", 2))) * SS
        d.rectangle([s(active_x0), s(y0), s(active_x1) - 1, s(y1) - 1],
                    outline=sc["ACTIVE_OUTLINE"], width=ow)

    # 中线
    mid = (WAVE_TOP + WAVE_BOT) / 2
    amp = (WAVE_BOT - WAVE_TOP) / 2
    d.line([(0, s(mid)), (W, s(mid))], fill=sc["AXIS"], width=SS)

    # 波形：按状态取三套颜色
    out_wave = hex_rgb(sc["OUT_WAVE"])
    block_wave = hex_rgb(sc["BLOCK_WAVE"])
    active_wave = hex_rgb(sc["ACTIVE_WAVE"])
    for x in range(W1):
        lo, hi = PEAKS[x]
        if hi - lo <= 0 and lo == 0:
            continue
        if active_x0 <= x < active_x1:
            col = active_wave
        elif state[x]:
            col = block_wave
        else:
            col = out_wave
        yt = max(float(y0), min(float(y1), mid - hi * amp))
        yb = max(float(y0), min(float(y1), mid - lo * amp + 1))
        d.rectangle([x * SS, int(round(yt * SS)), x * SS + SS - 1, int(round(yb * SS))],
                    fill=col)

    # 起止线与三角脚
    def draw_edge(t, color, direction):
        x = t2x(t)
        if not (0 <= x <= W1):
            return
        d.line([(s(x), s(y0)), (s(x), s(y1))], fill=color, width=2 * SS)
        foot = 4
        ty = WAVE_TOP - 2
        by = WAVE_BOT + 2
        d.polygon([(s(x + direction * foot), s(ty)), (s(x), s(ty)),
                   (s(x), s(ty + foot))], fill=color)
        d.polygon([(s(x + direction * foot), s(by)), (s(x), s(by)),
                   (s(x), s(by - foot))], fill=color)

    for idx, (a, b) in enumerate(BLOCKS):
        if idx == ACTIVE_IDX:
            continue
        draw_edge(a, sc["EDGE_OTHER"], 1)
        draw_edge(b, sc["EDGE_OTHER"], -1)
    aa, ab = BLOCKS[ACTIVE_IDX]
    draw_edge(aa, sc["EDGE_START"], 1)
    draw_edge(ab, sc["EDGE_END"], -1)

    # 播放头
    px = t2x(PLAYHEAD_T)
    d.line([(s(px), 0), (s(px), s(CANVAS_H))], fill=sc["PLAYHEAD"], width=2 * SS)

    # 底部细滚动条
    d.rectangle([0, s(CANVAS_H), W, H], fill=sc["BG"])
    tx0, tx1 = 0.10 * W1, 0.15 * W1
    ty0, ty1 = CANVAS_H + 3, CANVAS_H + 3 + 8
    d.rounded_rectangle([s(tx0), s(ty0), s(tx1), s(ty1)], radius=s(4), fill=sc["THUMB"])

    return img.resize((W1, CANVAS_H + SCROLL_H), Image.LANCZOS)


def render_main(sc):
    f_title = ImageFont.truetype(FONT_BOLD, 23)
    f_sub = ImageFont.truetype(FONT_REG, 13)
    f_chip = ImageFont.truetype(FONT_REG, 11)
    f_chipb = ImageFont.truetype(FONT_BOLD, 12)

    light = bool(sc.get("light"))
    card_bg = "#eef1f5" if light else "#0c1219"
    title_col = "#1f2937" if light else "#e9f0f7"
    sub_col = "#5b6b7f" if light else "#8ea3b8"
    line_col = "#cbd5e1" if light else "#223040"
    chip_label = "#64748b" if light else "#93a7bc"
    chip_hex = "#111827" if light else "#dce6f0"
    chip_border = "#b8c4d3" if light else "#3a4a5c"
    tag_bg = "#dbeafe" if light else "#22394d"
    tag_outline = "#7aa7d4" if light else "#4b7899"
    tag_col = "#1d4f80" if light else "#9fd3f5"

    HEADER = 62
    FOOTER = 92
    strip = render_strip(sc)
    W = W1
    H = HEADER + strip.height + FOOTER
    img = Image.new("RGB", (W, H), card_bg)
    d = ImageDraw.Draw(img)

    title = f"时间轴配色预览 · {sc['name']}"
    d.text((28, 14), title, font=f_title, fill=title_col)
    if sc["tag"]:
        tw = d.textlength(sc["tag"], font=f_chipb)
        x_tag = 28 + d.textlength(title, font=f_title) + 14
        d.rounded_rectangle([x_tag, 18, x_tag + tw + 20, 42], radius=12,
                            fill=tag_bg, outline=tag_outline, width=1)
        d.text((x_tag + 10, 22), sc["tag"], font=f_chipb, fill=tag_col)
    sw = d.textlength(sc["concept"], font=f_sub)
    d.text((W - 28 - sw, 24), sc["concept"], font=f_sub, fill=sub_col)

    img.paste(strip, (0, HEADER))
    d.line([(0, HEADER + strip.height), (W, HEADER + strip.height)], fill=line_col, width=1)

    chips = [
        ("画布 / 标尺底色", sc["BG"]),
        ("字幕外波形底色", sc["OUT_BG"]),
        ("字幕外波形", sc["OUT_WAVE"]),
        ("未激活块底色", sc["BLOCK_BG"]),
        ("未激活块波形", sc["BLOCK_WAVE"]),
        ("激活块底色", sc["ACTIVE_BG"]),
        ("激活块波形", sc["ACTIVE_WAVE"]),
        ("播放头", sc["PLAYHEAD"]),
    ]
    gap = 24
    cw = (W - 56 - gap * (len(chips) - 1)) / len(chips)
    cy = HEADER + strip.height + 18
    for i, (label, col) in enumerate(chips):
        cx = 28 + i * (cw + gap)
        d.rounded_rectangle([cx, cy, cx + 34, cy + 34], radius=7,
                            fill=col, outline=chip_border, width=1)
        d.text((cx + 44, cy - 2), label, font=f_chip, fill=chip_label)
        d.text((cx + 44, cy + 15), col.upper(), font=f_chipb, fill=chip_hex)
    return img


def render_sheet():
    f_title = ImageFont.truetype(FONT_BOLD, 22)
    f_name = ImageFont.truetype(FONT_BOLD, 16)
    f_tag = ImageFont.truetype(FONT_BOLD, 11)
    f_hex = ImageFont.truetype(FONT_REG, 12)
    f_hint = ImageFont.truetype(FONT_REG, 12)

    SW = 1600
    pad = 24
    row_head = 34
    gap_rows = 16
    top = 64
    scale = SW / W1
    strip_h = int(round((CANVAS_H + SCROLL_H) * scale))
    row_h = row_head + strip_h
    W = SW + pad * 2
    H = top + len(SCHEMES) * row_h + (len(SCHEMES) - 1) * gap_rows + pad
    img = Image.new("RGB", (W, H), "#0c1219")
    d = ImageDraw.Draw(img)

    d.text((pad, 18), "时间轴配色方案 v2 · 完整重构对比", font=f_title, fill="#e9f0f7")
    hint = "每套方案独立设计字幕块 / 波形 / 边界线 / 播放头；首行为当前暂定墨蓝"
    d.text((W - pad - d.textlength(hint, font=f_hint), 26), hint, font=f_hint, fill="#8195aa")

    for i, sc in enumerate(SCHEMES):
        y = top + i * (row_h + gap_rows)
        # 名称色块：激活块 + 波形双色示意
        d.rounded_rectangle([pad, y + 7, pad + 16, y + 23], radius=3,
                            fill=sc["ACTIVE_BG"], outline=sc["ACTIVE_WAVE"], width=2)
        d.text((pad + 24, y + 2), sc["name"], font=f_name,
               fill="#9fd3f5" if i == 0 else "#e9f0f7")
        nx = pad + 24 + d.textlength(sc["name"], font=f_name) + 10
        if sc["tag"]:
            tw = d.textlength(sc["tag"], font=f_tag)
            d.rounded_rectangle([nx, y + 5, nx + tw + 14, y + 23], radius=9,
                                fill="#22394d", outline="#4b7899", width=1)
            d.text((nx + 7, y + 7), sc["tag"], font=f_tag, fill="#9fd3f5")
            nx += tw + 22
        hexline = (f"底 {sc['BG']}  字幕外 {sc['OUT_BG']}/{sc['OUT_WAVE']}  "
                   f"非激活 {sc['BLOCK_BG']}/{sc['BLOCK_WAVE']}  "
                   f"激活 {sc['ACTIVE_BG']}/{sc['ACTIVE_WAVE']}")
        d.text((nx, y + 6), hexline, font=f_hex, fill="#8ea3b8")

        strip = render_strip(sc).resize((SW, strip_h), Image.LANCZOS)
        img.paste(strip, (pad, y + row_head))
        d.rectangle([pad, y + row_head, pad + SW - 1, y + row_head + strip_h - 1],
                    outline="#253545", width=1)
    return img


def main():
    for sc in SCHEMES:
        out = render_main(sc)
        out.save(HERE / f"theme_v2_{sc['id']}.png")
        print("saved:", HERE / f"theme_v2_{sc['id']}.png", out.size)
    sheet = render_sheet()
    sheet.save(HERE / "theme_v2_sheet.png")
    print("saved:", HERE / "theme_v2_sheet.png", sheet.size)
    variant = render_main(PAPER_BLUE_VARIANT)
    variant.save(HERE / "theme_v2_light_blue.png")
    print("saved:", HERE / "theme_v2_light_blue.png", variant.size)


if __name__ == "__main__":
    main()
