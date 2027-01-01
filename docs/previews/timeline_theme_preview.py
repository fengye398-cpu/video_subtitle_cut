#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
时间轴底色配色预览渲染（仅设计稿，不改程序）。

按 ui/editor/timeline_view.py 的真实绘制逻辑模拟：
- 字幕块内 / 外底色、每像素波形、
- 激活块金色底 + 红色起点线 + 蓝色终点线、
- 未激活块灰色起止线 + 三角脚、播放头、标尺、底部滚动条。

生成：
- timeline_theme_inkblue.png      推荐方案（墨蓝）完整效果图
- timeline_theme_candidates.png   四种底色方案对比图
"""

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
FONT_REG = r"C:\Windows\Fonts\msyh.ttc"
FONT_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"

SS = 2
W1 = 1908
CANVAS_H = 132
SCROLL_H = 14
RULER_H = 18
WAVE_TOP = RULER_H + 2
WAVE_BOT = CANVAS_H - 4

# 不随方案变化的字幕块 / 标记配色（用户认可的部分）
BLOCK_INACTIVE_BG = "#222a30"
BLOCK_WAVE = "#6fb7d6"
ACTIVE_BG = "#a08a28"
EDGE_OTHER = "#bebebe"
EDGE_START = "#d80000"
EDGE_END = "#0000d8"
PLAYHEAD = "#00e5ff"

# 每个方案只改：画布/标尺底色、字幕外波形底色、字幕外波形色、中线、刻度、滚动条
CANDIDATES = [
    {
        "name": "墨蓝",
        "tag": "推荐",
        "desc": "和未激活块的蓝灰同一色系，把近黑底色抬成深墨蓝，金色激活块成为唯一暖色焦点",
        "BG": "#131b25",
        "OUT_BG": "#1a2532",
        "OUT_WAVE": "#456379",
        "AXIS": "#2e4559",
        "TICK": "#a4b6c9",
        "TICK_MINOR": "#5d748b",
        "THUMB": "#5f7b93",
    },
    {
        "name": "暖炭",
        "tag": "",
        "desc": "深咖炭底，和金色激活块同温，整体偏胶片感，蓝灰未激活块作冷色点缀",
        "BG": "#211d18",
        "OUT_BG": "#191612",
        "OUT_WAVE": "#665c4b",
        "AXIS": "#463d31",
        "TICK": "#c0b39e",
        "TICK_MINOR": "#7d7160",
        "THUMB": "#8a7c69",
    },
    {
        "name": "深青",
        "tag": "",
        "desc": "抬亮的墨绿青底，比现在的近黑更透气，青色播放头/蓝色波形过渡更顺",
        "BG": "#0f1a18",
        "OUT_BG": "#142220",
        "OUT_WAVE": "#3f6a63",
        "AXIS": "#294b46",
        "TICK": "#9cbcb4",
        "TICK_MINOR": "#557a72",
        "THUMB": "#5b837a",
    },
    {
        "name": "靛夜",
        "tag": "",
        "desc": "偏紫的深靛底，与金色互补对比最强，夜间观感更沉静",
        "BG": "#131320",
        "OUT_BG": "#1a1b2d",
        "OUT_WAVE": "#59629a",
        "AXIS": "#34365c",
        "TICK": "#b0b0d0",
        "TICK_MINOR": "#6b6d99",
        "THUMB": "#7b7fb3",
    },
]

# 模拟视口：00:33.8 ~ 00:46.8，每像素约 0.0068s，与截图密度接近
VIEW_A = 33.8
VIEW_B = 46.8
BLOCKS = [(34.15, 35.95), (36.08, 38.10), (38.95, 41.10), (41.30, 45.90)]
ACTIVE_IDX = 1
PLAYHEAD_T = 36.14


def s(v):
    return int(round(v * SS))


def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def make_peaks(w):
    """生成类似真实语音的包络（每列 lo, hi）：不规则音节 + 句内停顿 + 噪声载波。"""
    rng = np.random.RandomState(23)
    fps = 900
    n = int((VIEW_B - VIEW_A) * fps) + 1
    t = np.arange(n) / fps + VIEW_A

    # 语音活动：按短语 -> 音节 -> 短停顿组织，停顿处只留底噪
    env = np.zeros(n)
    segments = [(34.05, 36.02), (36.02, 38.22), (38.82, 41.22), (41.22, 46.5)]
    for a, b in segments:
        tt = a
        while tt < b - 0.05:
            if rng.rand() < 0.06:                 # 短语之间的呼吸停顿
                tt += rng.uniform(0.10, 0.26)
                continue
            dur = rng.uniform(0.07, 0.28)
            amp = rng.uniform(0.62, 1.0)
            if rng.rand() < 0.15:
                amp *= rng.uniform(0.55, 0.8)
            m = (t >= tt) & (t < min(tt + dur, b))
            if m.any():
                ph = (t[m] - tt) / dur
                # 音节包络：饱满，尾部略收
                shape = np.sin(np.pi * ph) ** 0.35
                shape *= 1.0 - 0.25 * ph
                env[m] = np.maximum(env[m], amp * shape)
            tt += dur + rng.uniform(0.004, 0.05 + 0.08 * rng.rand() ** 2)

    env = np.maximum(env, 0.045 * (0.7 + 0.3 * np.sin(2 * np.pi * 2.3 * t)))
    # 噪声载波 + 轻微平滑，避免梳齿感
    carrier = rng.normal(0.0, 1.0, n)
    kernel = np.ones(4) / 4.0
    carrier = np.convolve(carrier, kernel, mode="same")
    carrier = np.abs(carrier) / (np.abs(carrier).max() + 1e-6)
    tremolo = 0.88 + 0.12 * np.sin(2 * np.pi * rng.uniform(6, 10) * t)
    val = env * (0.62 + 0.55 * carrier) * tremolo
    val = np.clip(val / (np.percentile(val, 99.7) + 1e-6), 0.0, 1.0)

    peaks = []
    for x in range(w):
        i0 = int(x * n / w)
        i1 = max(i0 + 1, int((x + 1) * n / w))
        seg = val[i0:i1]
        if len(seg) == 0:
            peaks.append((0.0, 0.0))
            continue
        hi = float(seg.max())
        lo_amp = float(seg.min())
        # 上下半周略不对称，更像真实波形
        lo = -max(lo_amp, hi * rng.uniform(0.55, 0.92)) if hi > 0.02 else 0.0
        peaks.append((lo, hi))
    return peaks


PEAKS = make_peaks(W1)


def render_strip(pal):
    W, H = W1 * SS, (CANVAS_H + SCROLL_H) * SS
    img = Image.new("RGB", (W, H), pal["BG"])
    d = ImageDraw.Draw(img)
    pps = W1 / (VIEW_B - VIEW_A)

    def t2x(t):
        return (t - VIEW_A) * pps

    # 标尺
    minor = 0.1
    i_start = int(np.floor(VIEW_A / minor))
    i_end = int(np.ceil(VIEW_B / minor))
    for i in range(i_start, i_end + 1):
        if i % 10 == 0:
            continue
        x = t2x(i * minor)
        if 0 <= x <= W1:
            d.line([(s(x), s(RULER_H - 3)), (s(x), s(RULER_H))],
                   fill=pal["TICK_MINOR"], width=SS)
    font_ruler = ImageFont.truetype(FONT_REG, 11 * SS)
    for sec in range(int(VIEW_A) + 1, int(VIEW_B) + 1):
        x = t2x(sec)
        if -10 <= x <= W1:
            d.line([(s(x), s(RULER_H - 5)), (s(x), s(RULER_H))],
                   fill=pal["TICK"], width=SS)
            d.text((s(x + 3), s(0)), f"00:{sec:02d}", font=font_ruler, fill=pal["TICK"])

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
    d.rectangle([0, s(y0), W, s(y1)], fill=pal["OUT_BG"])
    for x0, x1 in spans:
        d.rectangle([s(x0), s(y0), s(x1), s(y1)], fill=BLOCK_INACTIVE_BG)
    ax0 = max(0, int(t2x(BLOCKS[ACTIVE_IDX][0])))
    ax1 = min(W1, int(t2x(BLOCKS[ACTIVE_IDX][1])) + 1)
    d.rectangle([s(ax0), s(y0), s(ax1), s(y1)], fill=ACTIVE_BG)

    # 中线
    mid = (WAVE_TOP + WAVE_BOT) / 2
    amp = (WAVE_BOT - WAVE_TOP) / 2
    d.line([(0, s(mid)), (W, s(mid))], fill=pal["AXIS"], width=SS)

    # 波形
    out_wave = hex_rgb(pal["OUT_WAVE"])
    block_wave = hex_rgb(BLOCK_WAVE)
    for x in range(W1):
        lo, hi = PEAKS[x]
        if hi - lo <= 0 and lo == 0:
            continue
        col = block_wave if state[x] else out_wave
        yt = mid - hi * amp
        yb = mid - lo * amp + 1
        yt = max(float(y0), min(float(y1), yt))
        yb = max(float(y0), min(float(y1), yb))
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
        draw_edge(a, EDGE_OTHER, 1)
        draw_edge(b, EDGE_OTHER, -1)
    aa, ab = BLOCKS[ACTIVE_IDX]
    draw_edge(aa, EDGE_START, 1)
    draw_edge(ab, EDGE_END, -1)

    # 播放头
    px = t2x(PLAYHEAD_T)
    d.line([(s(px), 0), (s(px), s(CANVAS_H))], fill=PLAYHEAD, width=2 * SS)

    # 底部细滚动条
    d.rectangle([0, s(CANVAS_H), W, H], fill=pal["BG"])
    tx0, tx1 = 0.10 * W1, 0.15 * W1
    ty0, ty1 = CANVAS_H + 3, CANVAS_H + 3 + 8
    d.rounded_rectangle([s(tx0), s(ty0), s(tx1), s(ty1)], radius=s(4), fill=pal["THUMB"])

    return img.resize((W1, CANVAS_H + SCROLL_H), Image.LANCZOS)


def rounded_chip(d, box, fill, outline, r=5):
    d.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=2)


def render_main(pal):
    f_title = ImageFont.truetype(FONT_BOLD, 23)
    f_sub = ImageFont.truetype(FONT_REG, 13)
    f_chip = ImageFont.truetype(FONT_REG, 11)
    f_chipb = ImageFont.truetype(FONT_BOLD, 12)

    HEADER = 62
    FOOTER = 92
    strip = render_strip(pal)
    W = W1
    H = HEADER + strip.height + FOOTER
    img = Image.new("RGB", (W, H), "#0c1219")
    d = ImageDraw.Draw(img)

    # 顶部标题栏
    d.text((28, 14), "时间轴配色预览 · 墨蓝", font=f_title, fill="#e9f0f7")
    tag = "推荐方案"
    tb = d.textbbox((0, 0), tag, font=f_chipb)
    tw = tb[2] - tb[0]
    x_tag = 28 + d.textlength("时间轴配色预览 · 墨蓝", font=f_title) + 14
    d.rounded_rectangle([x_tag, 18, x_tag + tw + 20, 42], radius=12,
                        fill="#22394d", outline="#4b7899", width=1)
    d.text((x_tag + 10, 22), tag, font=f_chipb, fill="#9fd3f5")
    sub = "保留激活块金色 / 未激活块蓝灰，只重调波形区整体底色"
    sw = d.textlength(sub, font=f_sub)
    d.text((W - 28 - sw, 24), sub, font=f_sub, fill="#8ea3b8")

    img.paste(strip, (0, HEADER))
    d.line([(0, HEADER + strip.height), (W, HEADER + strip.height)], fill="#223040", width=1)

    # 底部色卡
    chips = [
        ("画布 / 标尺底色", pal["BG"]),
        ("字幕外波形底色", pal["OUT_BG"]),
        ("字幕外波形", pal["OUT_WAVE"]),
        ("未激活块底色", BLOCK_INACTIVE_BG),
        ("块内波形", BLOCK_WAVE),
        ("激活块底色", ACTIVE_BG),
        ("播放头", PLAYHEAD),
    ]
    gap = 28
    cw = (W - 56 - gap * (len(chips) - 1)) / len(chips)
    cy = HEADER + strip.height + 18
    for i, (label, col) in enumerate(chips):
        cx = 28 + i * (cw + gap)
        rounded_chip(d, [cx, cy, cx + 34, cy + 34], fill=col, outline="#3a4a5c", r=7)
        d.text((cx + 44, cy - 2), label, font=f_chip, fill="#93a7bc")
        d.text((cx + 44, cy + 15), col.upper(), font=f_chipb, fill="#dce6f0")
    return img


def render_sheet():
    f_title = ImageFont.truetype(FONT_BOLD, 22)
    f_name = ImageFont.truetype(FONT_BOLD, 16)
    f_tag = ImageFont.truetype(FONT_BOLD, 11)
    f_hex = ImageFont.truetype(FONT_REG, 12)

    SW = 1600
    pad = 24
    row_head = 34
    gap_rows = 16
    top = 64
    scale = SW / W1
    strip_h = int(round((CANVAS_H + SCROLL_H) * scale))
    row_h = row_head + strip_h
    W = SW + pad * 2
    H = top + len(CANDIDATES) * row_h + (len(CANDIDATES) - 1) * gap_rows + pad
    img = Image.new("RGB", (W, H), "#0c1219")
    d = ImageDraw.Draw(img)

    d.text((pad, 18), "时间轴底色方案对比", font=f_title, fill="#e9f0f7")
    hint = "字幕块、波形、红蓝边界线与播放头配色保持不变"
    f_hint = ImageFont.truetype(FONT_REG, 12)
    d.text((W - pad - d.textlength(hint, font=f_hint), 26), hint, font=f_hint, fill="#8195aa")

    for i, pal in enumerate(CANDIDATES):
        y = top + i * (row_h + gap_rows)
        # 行头：名称 + 三个关键色值
        d.rounded_rectangle([pad, y + 8, pad + 14, y + 22], radius=3,
                            fill=pal["OUT_BG"], outline=pal["BG"], width=1)
        d.text((pad + 22, y + 2), pal["name"], font=f_name,
               fill="#e9f0f7" if i else "#9fd3f5")
        nx = pad + 22 + d.textlength(pal["name"], font=f_name) + 10
        if pal["tag"]:
            tw = d.textlength(pal["tag"], font=f_tag)
            d.rounded_rectangle([nx, y + 5, nx + tw + 14, y + 23], radius=9,
                                fill="#22394d", outline="#4b7899", width=1)
            d.text((nx + 7, y + 7), pal["tag"], font=f_tag, fill="#9fd3f5")
            nx += tw + 24
        hexline = f"底色 {pal['BG']}   字幕外底色 {pal['OUT_BG']}   字幕外波形 {pal['OUT_WAVE']}"
        d.text((nx, y + 6), hexline, font=f_hex, fill="#8ea3b8")

        strip = render_strip(pal).resize((SW, strip_h), Image.LANCZOS)
        img.paste(strip, (pad, y + row_head))
        d.rectangle([pad, y + row_head, pad + SW - 1, y + row_head + strip_h - 1],
                    outline="#253545", width=1)

    return img


def main():
    ink = CANDIDATES[0]
    main_img = render_main(ink)
    main_img.save(HERE / "timeline_theme_inkblue.png")
    sheet = render_sheet()
    sheet.save(HERE / "timeline_theme_candidates.png")
    print("saved:", HERE / "timeline_theme_inkblue.png", main_img.size)
    print("saved:", HERE / "timeline_theme_candidates.png", sheet.size)


if __name__ == "__main__":
    main()
