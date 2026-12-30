#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
波形面板：显示片段前后一段音频的波形，并可拖动 A（入点）/ B（出点）竖线调整时间轴。

- 波形在后台线程用 ffmpeg 解码（8kHz 单声道 PCM），在内存里按像素列取峰值，Canvas 绘制
- 显示范围可在下拉框中选择（±3/5/10/20 秒）；A/B 拖到边缘或输入框改到范围外时，范围自动向外延伸并重新加载
- 拖动过程中只移动竖线并实时回调 on_drag；松开鼠标时回调 on_release（由对话框写入输入框）
- 相邻片段用灰色区域标出，本句字幕画在 A/B 之间，竖线旁实时显示时间
- 后台线程不直接调用 Tk：只把结果存起来，由主线程轮询取走
- 波形加载失败不影响对话框其他功能，面板只显示提示文字
"""

import subprocess
import threading
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from typing import Callable, Optional, Tuple

import numpy as np

from utils.format_utils import FormatUtils

SAMPLE_RATE = 8000
GRAB_PIXELS = 8          # 鼠标离竖线多少像素内算抓住
EDGE_GUARD = 0.3         # 竖线离显示范围边缘小于这么多秒时，自动向外延伸
RANGE_CHOICES = ("3", "5", "10", "20")
MIN_GAP = 0.1            # 入点与出点至少相隔（与对话框一致）


class WaveformPanel(ttk.LabelFrame):
    """显示窗口 = [view_start, view_end] 秒；A/B 为入点/出点（秒）"""

    def __init__(self, parent, media_path: Optional[str], seg_start: float, seg_end: float,
                 on_drag: Callable[[str, float], None],
                 on_release: Callable[[str, float], None],
                 margin: float = 5.0, height: int = 120):
        super().__init__(parent, text="波形（拖动 A / B 竖线调整入点 / 出点）", padding="6")
        self.media_path = media_path
        self.on_drag = on_drag
        self.on_release = on_release
        self.height = height
        self.a = seg_start
        self.b = seg_end
        self.margin = float(margin)
        self.view_start = max(0.0, seg_start - self.margin)
        self.view_end = seg_end + self.margin

        self.prev_range: Optional[Tuple[float, float]] = None
        self.next_range: Optional[Tuple[float, float]] = None
        self.text = ""

        self._samples = None        # 已解码的样本
        self._s_start = 0.0         # 第一个样本对应的时间（秒）
        self._peaks = None          # 峰值缓存
        self._peaks_key = None
        self._gen = 0               # 加载代号，旧结果丢弃
        self._results = {}          # 后台线程按加载代号写入 {gen: (samples, start)}；主线程只取当前代号
        self._pending = False
        self._dragging = None       # 'a' / 'b' / None
        self._drag_x = 0
        self._closed = False
        self._message = "正在加载波形..."
        self._font = tkfont.Font(size=9)

        # 顶部：显示范围选择
        top = ttk.Frame(self)
        top.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(top, text="显示范围：前后各").pack(side=tk.LEFT)
        self.range_var = tk.StringVar(value=self._fmt_choice(self.margin))
        self.range_box = ttk.Combobox(top, textvariable=self.range_var, values=RANGE_CHOICES,
                                      width=4, state="readonly")
        self.range_box.pack(side=tk.LEFT, padx=(4, 4))
        ttk.Label(top, text="秒（拖到边缘会自动延伸）").pack(side=tk.LEFT)
        self.range_box.bind("<<ComboboxSelected>>", self._on_range_selected)

        self.canvas = tk.Canvas(self, height=height, bg="#1e1e1e", highlightthickness=0, cursor="arrow")
        self.canvas.pack(fill=tk.X, expand=True)
        self.canvas.bind("<Configure>", lambda e: self._redraw())
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Motion>", self._on_hover)
        self.bind("<Destroy>", self._on_destroy)

        if media_path:
            self._request_load()
        else:
            self._message = "波形不可用：找不到媒体文件"

    # ---------- 对外接口 ----------
    @staticmethod
    def _fmt_choice(v: float) -> str:
        s = f"{v:g}"
        return s if s in RANGE_CHOICES else RANGE_CHOICES[1]

    def set_context(self, prev_range, next_range, text: str):
        """相邻片段范围 (start, end) 或 None；本句字幕"""
        self.prev_range, self.next_range = prev_range, next_range
        self.text = (text or "").strip().split("\n")[0]
        self._redraw()

    def set_times(self, a: float, b: float):
        """输入框 / 微调 / 重置改动后同步竖线；超出显示范围时自动延伸"""
        self.a, self.b = a, b
        self._ensure_view(a)
        self._ensure_view(b)
        self._redraw()

    # ---------- 显示范围 ----------
    def _on_range_selected(self, _e=None):
        try:
            self.margin = float(self.range_var.get())
        except ValueError:
            return
        self.view_start = max(0.0, min(self.a, self.b) - self.margin)
        self.view_end = max(self.a, self.b) + self.margin
        self._request_load()
        self._redraw()

    def _ensure_view(self, t: float):
        """t 靠近或超出显示范围边缘时，向外延伸并重新加载"""
        changed = False
        if t > self.view_end - EDGE_GUARD:
            self.view_end = t + self.margin
            changed = True
        if t < self.view_start + EDGE_GUARD and self.view_start > 0:
            self.view_start = max(0.0, t - self.margin)
            changed = True
        if changed and self.media_path:
            self._request_load()

    # ---------- 波形加载 ----------
    def _request_load(self):
        if not self.media_path or self._closed:
            return
        self._gen += 1
        self._pending = True
        threading.Thread(target=self._load, args=(self._gen, self.view_start, self.view_end),
                         daemon=True).start()
        self.after(100, self._poll_result)

    def _load(self, gen: int, vs: float, ve: float):
        samples = None
        try:
            cmd = ['ffmpeg', '-v', 'error', '-ss', f"{vs:.3f}", '-t', f"{ve - vs:.3f}",
                   '-i', self.media_path, '-vn', '-ac', '1', '-ar', str(SAMPLE_RATE),
                   '-f', 's16le', '-']
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            r = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=flags)
            if r.returncode == 0 and r.stdout:
                samples = np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        except Exception:
            samples = None
        self._results[gen] = (samples, vs)

    def _poll_result(self):
        """主线程轮询后台加载结果（后台线程不直接碰 Tk 控件）"""
        if self._closed or not self._pending:
            return
        r = self._results.pop(self._gen, None)
        if r is None:
            self.after(100, self._poll_result)     # 当前代号还在加载
            return
        self._results.clear()                       # 过期结果直接丢弃
        self._pending = False
        samples, vs = r
        if samples is None or len(samples) == 0:
            if self._samples is None:
                self._message = "波形不可用（无音频或读取失败）"
        else:
            self._samples, self._s_start, self._peaks_key = samples, vs, None
        self._redraw()

    def _compute_peaks(self, w: int):
        s = self._samples
        n = len(s)
        span = self.view_end - self.view_start
        times = self.view_start + np.arange(w + 1) / w * span
        idx = np.round((times - self._s_start) * SAMPLE_RATE).astype(int)
        peaks = np.zeros((w, 2), dtype=np.float32)
        for i in range(w):
            i0, i1 = max(idx[i], 0), min(max(idx[i + 1], idx[i] + 1), n)
            if i1 > i0:
                seg = s[i0:i1]
                peaks[i] = (seg.min(), seg.max())
        top = float(np.abs(peaks).max())
        if top > 0:
            peaks /= top
        return peaks

    # ---------- 坐标换算 ----------
    def _t2x(self, t: float) -> float:
        w = max(self.canvas.winfo_width(), 1)
        return (t - self.view_start) / (self.view_end - self.view_start) * w

    def _x2t(self, x: float) -> float:
        w = max(self.canvas.winfo_width(), 1)
        return self.view_start + x / w * (self.view_end - self.view_start)

    # ---------- 绘制 ----------
    def _fit_text(self, text: str, max_px: int) -> str:
        if self._font.measure(text) <= max_px:
            return text
        while text and self._font.measure(text + "…") > max_px:
            text = text[:-1]
        return text + "…" if text else ""

    def _redraw(self):
        if self._closed:
            return
        c = self.canvas
        c.delete("all")
        w = max(c.winfo_width(), 2)
        h = self.height
        mid = h / 2

        # 相邻片段（灰色）
        for rng, label in ((self.prev_range, "上一句"), (self.next_range, "下一句")):
            if rng:
                x0, x1 = max(self._t2x(rng[0]), 0), min(self._t2x(rng[1]), w)
                if x1 > x0:
                    c.create_rectangle(x0, 0, x1, h, fill="#3a3a3a", outline="")
                    if x1 - x0 > 40:
                        c.create_text(x0 + 3, h - 24, text=label, fill="#888888", anchor="w", font=("Microsoft YaHei UI", 8))

        xa, xb = self._t2x(self.a), self._t2x(self.b)
        if self._samples is None:
            c.create_text(w / 2, mid, text=self._message, fill="#aaaaaa")
        else:
            c.create_rectangle(max(xa, 0), 0, min(xb, w), h, fill="#2a3a2a", outline="")
            key = (w, round(self.view_start, 3), round(self.view_end, 3), round(self._s_start, 3), len(self._samples))
            if self._peaks is None or self._peaks_key != key:
                self._peaks, self._peaks_key = self._compute_peaks(w), key
            for x in range(w):
                lo, hi = self._peaks[x]
                if hi != 0 or lo != 0:
                    c.create_line(x, mid - hi * (mid - 14), x, mid - lo * (mid - 14) + 1, fill="#3B82F6")
        if self._pending and self._samples is not None:
            c.create_text(w - 6, 10, text="加载中...", fill="#aaaaaa", anchor="e", font=("Microsoft YaHei UI", 8))

        # 本句字幕（A、B 之间）
        if self.text:
            x0, x1 = max(xa, 0), min(xb, w)
            if x1 - x0 > 60:
                c.create_text((x0 + x1) / 2, h - 24, text=self._fit_text(self.text, int(x1 - x0) - 10),
                              fill="#f5f5f5", font=("Microsoft YaHei UI", 9))

        # 时间刻度
        span = self.view_end - self.view_start
        step = next((s for s in (0.5, 1, 2, 5, 10, 30, 60) if span / s <= 12), 120)
        t = int(self.view_start / step) * step
        while t <= self.view_end:
            if t >= self.view_start:
                x = self._t2x(t)
                c.create_line(x, h - 6, x, h, fill="#777777")
                c.create_text(x + 2, h - 10, text=f"{t:g}s", fill="#777777", anchor="w", font=("Microsoft YaHei UI", 7))
            t += step

        # A / B 竖线与实时时间
        bold = tkfont.Font(size=9, weight="bold")
        for name, t, color, left in (("A", self.a, "#22c55e", True), ("B", self.b, "#ef4444", False)):
            x = self._t2x(t)
            if -2 <= x <= w + 2:
                c.create_line(x, 0, x, h, fill=color, width=2)
                label = f"{name} {FormatUtils.format_time_with_ms(t)}"
                tw = bold.measure(label) + 6
                if left and x - tw < 0:
                    left = False                      # 左边放不下，翻到右侧
                elif not left and x + tw > w:
                    left = True
                c.create_text(x + (-4 if left else 4), 10, text=label, fill=color,
                              anchor="e" if left else "w", font=("Microsoft YaHei UI", 9, "bold"))

    # ---------- 鼠标 ----------
    def _pick(self, x: float) -> Optional[str]:
        da, db = abs(x - self._t2x(self.a)), abs(x - self._t2x(self.b))
        if min(da, db) > GRAB_PIXELS:
            return None
        return 'a' if da <= db else 'b'

    def _on_hover(self, e):
        if self._dragging:
            return
        self.canvas.config(cursor="sb_h_double_arrow" if self._pick(e.x) else "arrow")

    def _on_press(self, e):
        self._dragging = self._pick(e.x)
        self._drag_x = e.x
        if self._dragging:
            self.after(50, self._autoscroll)

    def _clamp(self, which: str, t: float) -> float:
        t = max(t, 0.0)
        if which == 'a':
            return max(0.0, min(t, self.b - MIN_GAP))
        return max(t, self.a + MIN_GAP)

    def _apply_drag(self, t: float):
        which = self._dragging
        t = self._clamp(which, t)
        if which == 'a':
            self.a = t
        else:
            self.b = t
        self._ensure_view(t)
        self._redraw()
        self.on_drag(which, t)

    def _on_motion(self, e):
        if not self._dragging:
            return
        self._drag_x = e.x
        w = max(self.canvas.winfo_width(), 1)
        if 0 <= e.x <= w:
            self._apply_drag(self._x2t(e.x))

    def _autoscroll(self):
        """鼠标拖出波形框时，竖线按超出的距离持续向外移动，范围随之延伸"""
        if self._closed or not self._dragging:
            return
        w = max(self.canvas.winfo_width(), 1)
        x = self._drag_x
        if x < 0 or x > w:
            over = (x - w) if x > w else x                # 超出的像素（带符号）
            over = max(-w, min(w, over))
            span = self.view_end - self.view_start
            cur = self.a if self._dragging == 'a' else self.b
            self._apply_drag(cur + over / w * span * 0.15)
        self.after(50, self._autoscroll)

    def _on_release(self, e):
        which, self._dragging = self._dragging, None
        if which:
            self.on_release(which, self.a if which == 'a' else self.b)

    def _on_destroy(self, e):
        if e.widget is self:
            self._closed = True
