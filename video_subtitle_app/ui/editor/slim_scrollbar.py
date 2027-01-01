#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""极简自绘滚动条：编辑器字幕列表、波形时间轴与文本弹窗共用。

为什么不用 ttk.Scrollbar：Windows 原生滚动条约 17px 宽、带箭头与立体凹槽，
和编辑器界面不搭；这里用 Canvas 画一条细胶囊滑块。

- 支持纵向 / 横向；浅色（字幕列表、文本框）与深色（波形时间轴）两套配色。
- 只做显示与滚动代理：点击轨道、拖动滑块调用 ``command('moveto', 分数)``，
  滚轮调用 ``command('scroll', 步数, 'units')``，内容滚动仍由原控件负责。
- 内容未溢出（可见比例 >= 99.9%）时自动隐藏轨道与滑块，只留与底色一致的空条。
- 滑块悬停、拖动时颜色加深；保持 8px 视觉宽度，符合编辑器扁平风格。
"""

import tkinter as tk

try:
    from ui.dpi import scale_px as _dpi_px
except Exception:
    def _dpi_px(v):
        return int(v)


# 10px 画布 - 左右各 1px 留白 = 8px 视觉宽度的胶囊滑块
CANVAS_THICKNESS = max(9, int(round(_dpi_px(10))))
THUMB_THICKNESS = max(6, int(round(_dpi_px(8))))
MIN_THUMB_LEN = max(18, int(round(_dpi_px(22))))

_PALETTES = {
    'light': {
        'bg': '#ffffff',
        'track': '#eef1f4',
        'thumb': '#b9c5d2',
        'thumb_hover': '#9fb0c1',
        'thumb_active': '#8a9cb0',
    },
    'dark': {
        'bg': '#1e1e1e',
        'track': '#262b2e',
        'thumb': '#768492',
        'thumb_hover': '#8b99a8',
        'thumb_active': '#9aa8b6',
    },
}


class SlimScrollbar(tk.Canvas):
    """细胶囊自绘滚动条（详见模块说明）。"""

    def __init__(self, master, command, orient='vertical', variant='light',
                 auto_hide=True, **kw):
        self._orient = 'horizontal' if str(orient).lower().startswith('h') else 'vertical'
        pal = dict(_PALETTES.get(variant, _PALETTES['light']))
        self._palette = pal
        self._bg = kw.pop('bg', pal['bg'])
        self._track_color = kw.pop('track_color', pal['track'])
        self._thumb_color = kw.pop('thumb_color', pal['thumb'])
        self._thumb_hover = kw.pop('thumb_hover', pal['thumb_hover'])
        self._thumb_active = kw.pop('thumb_active', pal['thumb_active'])
        if self._orient == 'horizontal':
            dims = {'height': CANVAS_THICKNESS, 'width': 1}
        else:
            dims = {'width': CANVAS_THICKNESS, 'height': 1}
        super().__init__(master, bd=0, highlightthickness=0, bg=self._bg,
                         takefocus=0, **dims, **kw)
        self._command = command
        self._auto_hide = bool(auto_hide)
        self._first = 0.0
        self._last = 1.0
        self._drag_offset = None
        self._hover = False
        self._active = False
        self.bind('<Configure>', lambda _e: self._redraw())
        self.bind('<Enter>', self._on_enter)
        self.bind('<Leave>', self._on_leave)
        self.bind('<Button-1>', self._on_press)
        self.bind('<B1-Motion>', self._on_drag)
        self.bind('<ButtonRelease-1>', self._on_release)
        self.bind('<MouseWheel>', self._on_wheel)

    # ---------- 对外接口（与 ttk.Scrollbar 的 set 对齐） ----------
    def set(self, first, last):
        try:
            first = max(0.0, min(1.0, float(first)))
            last = max(0.0, min(1.0, float(last)))
        except (TypeError, ValueError):
            return
        if last < first:
            first, last = last, first
        self._first, self._last = first, last
        self._redraw()

    def get(self):
        return (self._first, self._last)

    @property
    def orient(self):
        return self._orient

    def apply_colors(self, bg=None, track=None, thumb=None,
                     thumb_hover=None, thumb_active=None):
        """主题切换时更新配色并重画（只改颜色，不改滚动逻辑）。"""
        if bg is not None:
            self._bg = bg
            try:
                self.configure(bg=bg)
            except tk.TclError:
                pass
        if track is not None:
            self._track_color = track
        if thumb is not None:
            self._thumb_color = thumb
        if thumb_hover is not None:
            self._thumb_hover = thumb_hover
        if thumb_active is not None:
            self._thumb_active = thumb_active
        self._redraw()

    # ---------- 几何 ----------
    def _length(self):
        if self._orient == 'horizontal':
            return max(1, self.winfo_width())
        return max(1, self.winfo_height())

    def _event_pos(self, event):
        return event.x if self._orient == 'horizontal' else event.y

    def _visible(self):
        if not self._auto_hide:
            return True
        return (self._last - self._first) < 0.9995

    def _geometry(self):
        """返回 (起点, 可用轨道长度, 滑块长度, 滑块起点)，均为沿滚动方向的像素。"""
        length = self._length()
        half = THUMB_THICKNESS / 2.0
        lo = 1.0 + half
        hi = max(lo + 1.0, length - 1.0 - half)
        span = max(1.0, hi - lo)
        ratio = max(0.0, min(1.0, self._last - self._first))
        thumb_len = max(float(MIN_THUMB_LEN), span * ratio)
        thumb_len = min(thumb_len, span)
        travel = max(0.0, span - thumb_len)
        denom = 1.0 - ratio
        frac = (self._first / denom) if denom > 1e-6 else 0.0
        frac = max(0.0, min(1.0, frac))
        return lo, span, thumb_len, lo + travel * frac

    # ---------- 绘制 ----------
    def _redraw(self):
        try:
            self.delete('all')
            if not self._visible():
                return
            lo, span, thumb_len, pos = self._geometry()
            half = THUMB_THICKNESS / 2.0
            if self._orient == 'horizontal':
                cy0 = self.winfo_height() / 2.0
                t0 = (lo + half, cy0)
                t1 = (lo + span - half, cy0)
                h0 = (pos + half, cy0)
                h1 = (pos + thumb_len - half, cy0)
            else:
                cx0 = self.winfo_width() / 2.0
                t0 = (cx0, lo + half)
                t1 = (cx0, lo + span - half)
                h0 = (cx0, pos + half)
                h1 = (cx0, pos + thumb_len - half)
            self.create_line(*t0, *t1, fill=self._track_color,
                             width=THUMB_THICKNESS, capstyle=tk.ROUND)
            color = self._thumb_color
            if self._active:
                color = self._thumb_active
            elif self._hover:
                color = self._thumb_hover
            self.create_line(*h0, *h1, fill=color,
                             width=THUMB_THICKNESS, capstyle=tk.ROUND)
        except tk.TclError:
            pass

    # ---------- 交互 ----------
    def _emit_moveto(self, frac):
        frac = max(0.0, min(1.0, frac))
        try:
            self._command('moveto', frac)
        except Exception:
            pass

    def _frac_from_thumb_pos(self, thumb_pos):
        lo, span, thumb_len, _pos = self._geometry()
        travel = max(0.0, span - thumb_len)
        if travel <= 0.0:
            return 0.0
        ratio = max(0.0, min(1.0, self._last - self._first))
        denom = 1.0 - ratio
        if denom <= 1e-6:
            return 0.0
        return ((thumb_pos - lo) / travel) * denom

    def _on_press(self, event):
        if not self._visible():
            return 'break'
        lo, span, thumb_len, pos = self._geometry()
        p = self._event_pos(event)
        if pos <= p <= pos + thumb_len:
            self._drag_offset = p - pos
        else:
            # 点在轨道上：让滑块以指针为中心，并直接进入拖动
            self._drag_offset = thumb_len / 2.0
            self._active = True
            self._emit_moveto(self._frac_from_thumb_pos(p - self._drag_offset))
            self._redraw()
        return 'break'

    def _on_drag(self, event):
        if self._drag_offset is None:
            return 'break'
        p = self._event_pos(event)
        self._active = True
        self._emit_moveto(self._frac_from_thumb_pos(p - self._drag_offset))
        self._redraw()
        return 'break'

    def _on_release(self, _event):
        self._drag_offset = None
        if self._active:
            self._active = False
            self._redraw()
        return 'break'

    def _on_enter(self, _event):
        self._hover = True
        self._redraw()

    def _on_leave(self, _event):
        self._hover = False
        if not self._active:
            self._redraw()

    def _on_wheel(self, event):
        if not self._visible():
            return 'break'
        try:
            delta = int(getattr(event, 'delta', 0) or 0)
        except (TypeError, ValueError):
            delta = 0
        if delta == 0:
            return 'break'
        step = -1 if delta > 0 else 1
        try:
            self._command('scroll', step, 'units')
        except Exception:
            pass
        return 'break'
