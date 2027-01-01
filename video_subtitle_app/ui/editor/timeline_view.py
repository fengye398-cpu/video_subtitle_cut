#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
整条时间轴：波形 + 字幕块 + 播放头

- 只绘制可见区域（波形按像素列取包络，字幕块只画可见的）
- 点击字幕区域：选中该行并跳到它的开头；点空白处 / 上方标尺：跳到点击的时间点
- 只有激活块（播放头所在的字幕）的 A / B 竖线能拖，拖动只改草稿；按下鼠标时锁定激活块，拖动期间不换
- 点其他字幕块的竖线 = 点它的区域：选中该行并跳到开头，它随即成为激活块，再按一次才能拖
- 在空白处 / 上方标尺上按住左键拖出一段（超过 SEL_DRAG_PX）：画出待建范围，松开时回调 on_select_range(a, b)，
  由编辑器在空隙里新建一条字幕；只点不拖仍然是跳转
- Ctrl+左键 / Ctrl+右键：回调 on_mark('start'|'end', t)，由编辑器把当前行的 A / B 定到该时间（只改草稿）；
  不带 Ctrl 时左键行为不变，右键回调 on_context(e)，弹出和字幕表一样的右键菜单（播放设置项 / 字幕显示项 等）
- 以上调整都只改“草稿”（self.draft），由编辑器按 G 提交；草稿不受相邻字幕约束，仅保证最短 MIN_DUR 秒
- 波形配色：激活块（播放头所在，重叠时取最早开始的）黄色底 + 红色起点线 + 蓝色终点线；
  未激活块白色线；选中行在波形上没有任何标识
- 滚轮：左右滚动；Ctrl+滚轮：以鼠标处为中心缩放
- 本控件不读写文件和 mpv，只通过回调把事件交给编辑器窗口
"""

import bisect
import time
import tkinter as tk
from tkinter import ttk

import numpy as np

try:
    from PIL import Image, ImageDraw, ImageTk
    _PIL_OK = True
except Exception:
    _PIL_OK = False

from ui.editor import editor_log as elog
from ui.editor.slim_scrollbar import SlimScrollbar

MIN_DUR = 0.2
PLAY_EPS = 0.06           # 判断“播放头在哪条字幕”时起点侧留的容差：mpv seek 会落在目标前的一帧上
try:
    from ui.dpi import scale_px as _dpi_px
except Exception:
    def _dpi_px(v):
        return int(v)


EDGE_PX = _dpi_px(6)
SEL_DRAG_PX = _dpi_px(3)       # 拖出这么多像素才算“选范围”（否则仍是单击跳转）
RULER_H = _dpi_px(18)
MIN_PPS, MAX_PPS = 0.1, 1000.0
LOOKBACK = 120.0          # 向前多看几十秒，兼容个别很长的字幕块

BG = '#000000'
WAVE_AXIS = '#0c3311'
# 波形区按状态着色：0=字幕之外  1=字幕区域（未激活）  2=激活块（播放头所在的字幕）
# 激活块由独立 overlay 矩形盖底色，块内波形与未激活块共用 STATE_WAVE[1]（旧渲染逻辑如此）。
STATE_BG = ('#000000', '#000000', '#0c250c')
# 字幕外 / 未激活块共用暗绿；激活块内单独用亮波（STATE_WAVE[2]）。
# 亮波不重画整图：整幅重绘时预生成每个可见字幕块的亮波切片，切激活行只换图/挪位置。
STATE_WAVE = ('#1f7a26', '#1f7a26', '#55c655')
DRAFT_COLOR = '#f2f2f2'    # 草稿 A / B 线：浅灰虚线 + 星号标记
EDGE_OTHER = '#bebebe'     # 未激活块的起止线：原版白灰线，和真实 Aegisub 一致
EDGE_START = '#ff3b30'     # 激活块的起点线
EDGE_END = '#4d8cff'       # 激活块的终点线
AB_LINE_WIDTH = max(2, _dpi_px(2))          # 激活块 A/B 线宽
EDGE_INACTIVE_WIDTH = max(2, _dpi_px(2))    # 未激活块起止线宽
AB_FOOT_PX = max(4, _dpi_px(4))      # A/B 线上下的三角脚，参照 Aegisub
EDGE_HALO = '#000000'      # 红 / 蓝线的描边：黑底上保持清晰
PLAYHEAD = '#f2f2f2'       # 白色播放头：Aegisub 风格
SEL_FILL = '#1d5e24'       # 拖选新建的范围：暗绿底（灰点网纹，不盖住波形）
SEL_LINE = '#6fe078'       # 拖选范围的边界线 / 时间标签
TICK = '#3fbe46'
TICK_MINOR = '#1a5c20'
_TICKS = (0.1, 0.2, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600)

# 默认使用「暗绿波形」（统一暗绿）；设置页可在 THEME_CHOICES 里切换「纸面浅色」「墨蓝」「绛紫夜」。
# 需要切换时在构造 TimelineView 之前调用 apply_editor_theme(THEME_KEYS 之一)。
# 各主题只提供颜色表，不改渲染机制；亮波切片沿用同一套预生成换图逻辑。
_THEME_COLORS = {
    'aegisub': {
        'BG': '#000000', 'WAVE_AXIS': '#0c3311',
        'STATE_BG': ('#000000', '#000000', '#0c250c'),
        'STATE_WAVE': ('#1f7a26', '#1f7a26', '#55c655'),
        'DRAFT_COLOR': '#f2f2f2', 'EDGE_OTHER': '#bebebe',
        'EDGE_START': '#ff3b30', 'EDGE_END': '#4d8cff',
        'EDGE_HALO': '#000000', 'PLAYHEAD': '#f2f2f2',
        'SEL_FILL': '#1d5e24', 'SEL_LINE': '#6fe078',
        'TICK': '#3fbe46', 'TICK_MINOR': '#1a5c20',
        'SCROLL': {'bg': '#000000', 'track': '#0c1a0d', 'thumb': '#2f9a36',
                   'thumb_hover': '#44b84c', 'thumb_active': '#5fd166'},
    },
    'paper': {
        'BG': '#f4f6f9', 'WAVE_AXIS': '#c7d1dc',
        'STATE_BG': ('#e9edf2', '#ffffff', '#ffe08a'),
        'STATE_WAVE': ('#b4c1cf', '#5d93d6', '#1f5aa3'),
        'DRAFT_COLOR': '#30343b', 'EDGE_OTHER': '#8794a3',
        'EDGE_START': '#cf1f1f', 'EDGE_END': '#1558b0',
        'EDGE_HALO': '#ffffff', 'PLAYHEAD': '#7c3aed',
        'SEL_FILL': '#bcd9f7', 'SEL_LINE': '#2f6fde',
        'TICK': '#3c4756', 'TICK_MINOR': '#98a4b2',
        'SCROLL': {'bg': '#f4f6f9', 'track': '#e4e9ef', 'thumb': '#a2b2c3',
                   'thumb_hover': '#8ea1b5', 'thumb_active': '#7b90a6'},
    },
    'molan': {
        # 对应设计稿 theme_v2_sheet.png 第 1 行「墨蓝」
        'BG': '#131b25', 'WAVE_AXIS': '#2e4559',
        'STATE_BG': ('#1a2532', '#222a30', '#a08a28'),
        'STATE_WAVE': ('#456379', '#6fb7d6', '#6fb7d6'),
        'DRAFT_COLOR': '#f2f2f2', 'EDGE_OTHER': '#bebebe',
        'EDGE_START': '#d80000', 'EDGE_END': '#0000d8',
        'EDGE_HALO': '#0d141d', 'PLAYHEAD': '#00e5ff',
        'SEL_FILL': '#2b5b75', 'SEL_LINE': '#7ec8f0',
        'TICK': '#a4b6c9', 'TICK_MINOR': '#5d748b',
        'SCROLL': {'bg': '#131b25', 'track': '#1b2836', 'thumb': '#5f7b93',
                   'thumb_hover': '#7b9ab3', 'thumb_active': '#96b6cd'},
    },
    'purple_night': {
        # 对应设计稿 theme_v2_sheet.png「绛紫夜」（violet_dusk）
        'BG': '#141322', 'WAVE_AXIS': '#34345e',
        'STATE_BG': ('#0f0e1b', '#1e1c34', '#3c2d63'),
        'STATE_WAVE': ('#4f4f80', '#a6a4ff', '#ffd98f'),
        'DRAFT_COLOR': '#eeeaff', 'EDGE_OTHER': '#c3c0e8',
        'EDGE_START': '#ff5d7a', 'EDGE_END': '#58b8ff',
        'EDGE_HALO': '#0b0a16', 'PLAYHEAD': '#66f2d6',
        'SEL_FILL': '#3c2d63', 'SEL_LINE': '#a6a4ff',
        'TICK': '#b8b6dd', 'TICK_MINOR': '#6d6ba0',
        'SCROLL': {'bg': '#141322', 'track': '#1e1c34', 'thumb': '#7d7bc0',
                   'thumb_hover': '#9a98dc', 'thumb_active': '#b8b6f0'},
    },
    'dark': {
        'BG': '#1e1e1e', 'WAVE_AXIS': '#37474f',
        'STATE_BG': ('#171717', '#222a30', '#a08a28'),
        'STATE_WAVE': ('#41565f', '#6fb7d6', '#1a1400'),
        'DRAFT_COLOR': '#ffffff', 'EDGE_OTHER': '#bebebe',
        'EDGE_START': '#d80000', 'EDGE_END': '#0000d8',
        'EDGE_HALO': '#101010', 'PLAYHEAD': '#00e5ff',
        'SEL_FILL': '#8ecbff', 'SEL_LINE': '#4a90e2',
        'TICK': '#9e9e9e', 'TICK_MINOR': '#6b6b6b',
    },
    'light': {
        'BG': '#f3f4f6', 'WAVE_AXIS': '#b9c2cf',
        'STATE_BG': ('#ffffff', '#eef2f7', '#fff3c4'),
        'STATE_WAVE': ('#a7b4c3', '#4f8fd6', '#7a6a1f'),
        'DRAFT_COLOR': '#30343b', 'EDGE_OTHER': '#6b7280',
        'EDGE_START': '#c62828', 'EDGE_END': '#1d4ed8',
        'EDGE_HALO': '#ffffff', 'PLAYHEAD': '#7c3aed',
        'SEL_FILL': '#bcd9f7', 'SEL_LINE': '#2f6fde',
        'TICK': '#4b5563', 'TICK_MINOR': '#9aa3af',
    },
}
for _pal in _THEME_COLORS.values():
    _pal.setdefault('SCROLL', None)

# 设置页「时间轴配色」里露出的选项（值, 显示名）；dark / light 只作内部备选不露出
# 值沿用 aegisub / paper 兼容旧偏好文件；显示名统一四个汉字且不出现 Aegisub 字样
THEME_CHOICES = (
    ('aegisub', '暗绿波形'),
    ('paper', '纸面浅色'),
    ('molan', '墨蓝夜色'),
    ('purple_night', '绛紫夜色'),
)
THEME_KEYS = tuple(k for k, _label in THEME_CHOICES)
DEFAULT_THEME = 'aegisub'

_CURRENT_THEME = DEFAULT_THEME


def normalize_theme_name(theme_name) -> str:
    """只接受设置页露出的主题；空值 / 未知值一律回退默认的暗绿波形。"""
    name = str(theme_name or '').strip()
    return name if name in THEME_KEYS else DEFAULT_THEME


def _current_scrollbar_variant():
    return 'dark' if _CURRENT_THEME in ('dark', 'aegisub', 'molan', 'purple_night') else 'light'


def apply_editor_theme(theme_name: str = DEFAULT_THEME):
    """Set module colors before TimelineView widgets are constructed."""
    global _CURRENT_THEME
    _CURRENT_THEME = normalize_theme_name(theme_name)
    palette = _THEME_COLORS.get(_CURRENT_THEME, _THEME_COLORS[DEFAULT_THEME])
    globals().update({k: v for k, v in palette.items() if k != 'SCROLL'})



def ruler_steps(pps: float):
    """返回 (主刻度秒数, 最小刻度秒数)，与波形标尺使用同一套计算。"""
    step = next((s for s in _TICKS if s * pps >= 80), _TICKS[-1])
    return step, step / 10.0


def _fmt(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(int(t), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _fmt_sel(t: float) -> str:
    """拖选标签用：带百分秒，避免 6.0 和 6.8 都显示成 00:06"""
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return (f"{int(h)}:{int(m):02d}:{s:05.2f}" if h else f"{int(m):02d}:{s:05.2f}")





class TimelineView(ttk.Frame):
    def __init__(self, master, entries, on_seek, on_select, on_draft, height=190, on_select_range=None,
                 on_mark=None, on_context=None, on_interval=None,
                 on_interval_drag=None, on_interval_done=None,
                 on_bookmark_click=None, on_bookmark_context=None,
                 on_note_context=None, on_note_time_context=None,
                 on_block_click=None):
        super().__init__(master)
        self.entries = entries              # 与编辑器共享同一个列表对象
        self.visible_filter = None          # 编辑器的“只看未掌握”过滤回调
        self.envelope = None
        self.on_seek = on_seek              # (t)
        self.on_select = on_select          # (index)
        self.on_block_click = on_block_click  # (index, t) -> 已处理时返回 True
        self.on_draft = on_draft            # (index, 'start'|'end') 草稿被修改（松开鼠标 / 点击设置后）
        self.on_select_range = on_select_range  # (a, b) 空白处拖出一段后松开：编辑器在空隙里新建字幕
        self.on_mark = on_mark              # (part, t) Ctrl+左键 / Ctrl+右键：把当前行的 A / B 定到 t
        self.on_context = on_context        # (event) 不带 Ctrl 的右键：弹和字幕表一样的右键菜单
        self.on_interval = on_interval      # (index, interval_idx) 点中帧级临时区间
        self.on_interval_drag = on_interval_drag  # (index, 'fi_start'|'fi_end', t) 拖动临时区间边界
        self.on_interval_done = on_interval_done  # (index, 'fi_start'|'fi_end') 临时区间边界拖动结束
        self.interval_pending = None        # 帧级区间正在等 B：{'i','a'}
        self.interval_edit = None           # 激活区间：{'i','start','end'}，用于绘制/拖动
        self.bookmarks = []                 # 书签：[{'time': float,'name': str}]
        self.overlap_regions = []           # 已提交字幕的相邻重叠区：[{'start','end'}]
        self.note_rows = set()              # 有备注的字幕行，在块顶部画标记
        self.note_times = []                # 学习笔记时间戳
        self.note_marker_style = 'flag'     # 固定小旗，不再提供设置项
        self.on_bookmark_click = on_bookmark_click  # 兼容保留；当前左键不跳转
        self.on_bookmark_context = on_bookmark_context  # 右键书签旗标：回调 (time, event)
        self.on_note_context = on_note_context  # 右键备注标记：(row, event)
        self.on_note_time_context = on_note_time_context  # 右键笔记时间戳：(time, event)
        self._note_hits = []
        self._note_time_hits = []
        self._bookmark_hits = []            # 书签旗标点击框
        self._interval_hits = []            # 重绘时生成的点击框
        self._active_rect = None            # 激活块底色：单独一层，A/B 切换时只改它，不整幅重画
        self._active_wave_item = None       # 激活块亮波图项：切换时只换预生成切片，不生成像素
        self._active_wave_photos = {}       # 预生成亮波切片：{行号: (PhotoImage, x0)}
        self._ph_item = None                # 播放头独立 item，轮询时只改坐标
        self._wave_photo = None             # 静态波形层：一张透明 PhotoImage，避免每帧创建上千条 Canvas 线
        self._wave_photo_key = None
        self.draft = None                   # 草稿 {'i': 行号, 'start': 秒, 'end': 秒}；None 表示没有
        self.sel = None                     # 正在拖选的待建范围 (a, b)；松开后清空
        self.view_start = 0.0
        self.pps = 100.0
        self.selected = -1
        self.playhead = None
        self.active = -1                    # 播放位置所在的字幕行
        self._lock_active = None            # 鼠标按下期间锁定的激活块（拖动期间不随播放换）
        self.hold_active = None             # S / D 一遍播放期间（含停在 B 点等待）固定激活的行
        self.hold_playhead = None           # 等待状态下播放头固定画在这个时间（B 点），不跟随上报位置的抖动
        self.min_duration = 0.0             # 编辑器可传入已知的媒体时长
        self._starts = None
        self._drag = None
        self._peaks_key = None              # 波形像素缓存键（视野 / 宽度 / 已解码桶数 / 增益）
        self._peaks_val = None
        self._press_info = None             # 空白 / 标尺按下时记下起点 {'x','t'}，拖动超过阈值才变成拖选
        self._sel_drag = None               # 拖选进行中（True 时 _press_info 生效）
        self._after_redraw = None
        self._wave_log_sig = None
        self._wave_log_at = 0.0
        self._wave_watchdog_at = 0.0
        self.on_view_changed = None         # () 缩放变化时通知编辑器保存偏好
        self.snap_edge = None               # (t, 行号, 'start'|'end') -> 吸附后的 t；拖红蓝线时用编辑器那套规则
        # 暂停落点吸附（仅视觉）：暂停时真实位置落在激活块 A 点后 1 帧内，播放头线画在 A 点。
        # 只改 _draw_playhead 的坐标，self.playhead 始终是 mpv 的真实位置（循环/取点/日志不受影响）。
        self._snap_paused = False           # 由编辑器轮询时通过 set_playhead_snap(paused, frame) 同步
        self._snap_frame = 0.0              # 一帧多少秒（1/fps）；<=0 表示不吸附

        canvas_bg = BG
        self.canvas = tk.Canvas(self, height=height, bg=canvas_bg, highlightthickness=1,
                                highlightbackground=canvas_bg, highlightcolor='#d97706', takefocus=1)
        scroll_kw = {}
        scroll_pal = _THEME_COLORS.get(_CURRENT_THEME, {}).get('SCROLL')
        if scroll_pal:
            scroll_kw = {
                'bg': scroll_pal['bg'],
                'track_color': scroll_pal['track'],
                'thumb_color': scroll_pal['thumb'],
                'thumb_hover': scroll_pal['thumb_hover'],
                'thumb_active': scroll_pal['thumb_active'],
            }
        self.hbar = SlimScrollbar(
            self, command=self._on_scroll, orient=tk.HORIZONTAL,
            variant=_current_scrollbar_variant(), **scroll_kw)
        # 先 pack 滚动条再 pack 画布：时间轴高度受限时保证滚动条不会被挤薄
        self.hbar.pack(side=tk.BOTTOM, fill=tk.X)
        self.canvas.pack(fill=tk.BOTH, expand=True)

        c = self.canvas
        c.bind('<Configure>', lambda e: self.request_redraw())
        c.bind('<ButtonPress-1>', self._press)
        c.bind('<B1-Motion>', self._motion)
        c.bind('<ButtonRelease-1>', self._release)
        c.bind('<ButtonPress-3>', self._press_right)
        c.bind('<Motion>', self._hover)
        c.bind('<MouseWheel>', self._wheel)

    # ---------- 基本换算 ----------
    @property
    def width(self) -> int:
        return max(1, self.canvas.winfo_width())

    @property
    def height(self) -> int:
        return max(1, self.canvas.winfo_height())

    @property
    def view_end(self) -> float:
        return self.view_start + self.width / self.pps

    @property
    def duration(self) -> float:
        d = self.min_duration
        if self.envelope is not None:
            d = max(d, self.envelope.duration)
        if self.entries:
            d = max(d, max(e['end'] for e in self.entries))
        return max(d, 10.0)

    def x2t(self, x: float) -> float:
        return self.view_start + x / self.pps

    def t2x(self, t: float) -> float:
        return (t - self.view_start) * self.pps

    def data_changed(self):
        self._starts = None

    def set_envelope(self, env):
        self.envelope = env
        self.request_redraw()

    # ---------- 视图控制 ----------
    def _clamp_view(self, v: float) -> float:
        return max(0.0, min(v, max(0.0, self.duration - self.width / self.pps)))

    def set_view_start(self, v: float):
        self.view_start = self._clamp_view(v)
        self.request_redraw()

    def zoom(self, factor: float, anchor_x: float = None):
        if anchor_x is None:
            anchor_x = self.width / 2
        anchor_t = self.x2t(anchor_x)
        self.pps = max(MIN_PPS, min(MAX_PPS, self.pps * factor))
        self.view_start = self._clamp_view(anchor_t - anchor_x / self.pps)
        self.request_redraw()
        if self.on_view_changed:
            self.on_view_changed()

    def fit_all(self):
        self.pps = max(MIN_PPS, min(MAX_PPS, self.width / self.duration))
        self.view_start = 0.0
        self.request_redraw()
        if self.on_view_changed:
            self.on_view_changed()

    def ensure_visible(self, t: float, center: bool = False):
        if center or t < self.view_start or t > self.view_end:
            self.view_start = self._clamp_view(t - self.width / self.pps * 0.3)
            self.request_redraw()

    def ensure_range_visible(self, a: float, b: float, margin: float = 0.06):
        """把 [a, b] 整段放进波形可视区；已经完整可见就不动。
        整段比视口还宽时没法完整显示：只要开头可见就不强行滚，避免来回跳。"""
        if self.width <= 1 or self.pps <= 0:
            return
        try:
            a = max(0.0, float(a))
            b = max(a, float(b))
        except (TypeError, ValueError):
            return
        view = self.width / self.pps
        left, right = self.view_start, self.view_start + view
        pad = max(0.02, view * margin)
        if a >= left and b <= right:
            return
        width = b - a
        if width >= view:                                    # 太长，整段放不下
            if left <= a <= right - pad:
                return                                       # 开头已经看得见，不再跳
            self.set_view_start(max(0.0, a - pad))
            return
        pad_eff = min(pad, max(0.0, view - width))            # 让整段 + 余量刚好放得下
        if a < left:
            new_left = a - pad_eff
        else:                                                # b > right
            new_left = b - view + pad_eff
        self.set_view_start(max(0.0, new_left))

    def _on_scroll(self, *args):
        total = self.duration
        if args[0] == 'moveto':
            self.set_view_start(float(args[1]) * total)
        elif args[0] == 'scroll':
            n = int(args[1])
            step = (self.width / self.pps) * (0.9 if args[2] == 'pages' else 0.1)
            self.set_view_start(self.view_start + n * step)

    def _wheel(self, e):
        if e.state & 0x0004:                                  # Ctrl
            self.zoom(1.25 if e.delta > 0 else 0.8, e.x)
        else:
            step = (self.width / self.pps) * 0.15
            self.set_view_start(self.view_start - (step if e.delta > 0 else -step))

    # ---------- 播放头 ----------
    def _wave_debug_state(self, t):
        try:
            inside = []
            for i, e in enumerate(self.entries):
                if e['start'] - PLAY_EPS <= t < e['end']:
                    inside.append(i)
                    if len(inside) >= 4:
                        break
            last = len(self.entries) - 1
            try:
                last_range = (round(float(self.entries[last]['start']), 3),
                              round(float(self.entries[last]['end']), 3)) if last >= 0 else None
            except (KeyError, TypeError, ValueError):
                last_range = None
            return (f"t={float(t):.3f} active={self.active} "
                    f"inside={inside} last={last_range} "
                    f"view={self.view_start:.2f}~{self.view_end:.2f} "
                    f"hold={self.hold_active}/{self.hold_playhead} "
                    f"lock={self._lock_active} filter={bool(self.visible_filter)}")
        except Exception as exc:
            return f"t={t} state_error={exc!r}"

    def _wave_watchdog(self, t):
        """播放头已在字幕内但底色仍为 -1：持续 2 秒记一次异常。"""
        try:
            if t is None or self.active >= 0:
                return
            now = time.time()
            if now - self._wave_watchdog_at < 2.0:
                return
            self._wave_watchdog_at = now
            inside = [i for i, e in enumerate(self.entries)
                      if e['start'] - PLAY_EPS <= t < e['end']]
            if not inside:
                return
            elog.log(f"[波形底色] ANOMALY 持续隐藏 {self._wave_debug_state(t)} "
                     f"inside={inside[:4]}")
        except Exception:
            pass

    def _log_wave_active(self, reason, old, new, t):
        """只记录底色隐藏/恢复和异常，避免每帧刷日志。"""
        try:
            if new >= 0 and old >= 0:
                return
            now = time.time()
            sig = (reason, old, new, round(float(t), 2) if t is not None else None)
            if sig == self._wave_log_sig and now - self._wave_log_at < 0.5:
                return
            self._wave_log_sig = sig
            self._wave_log_at = now
            extra = ''
            if new < 0:
                try:
                    inside = [i for i, e in enumerate(self.entries)
                              if e['start'] - PLAY_EPS <= t < e['end']]
                    if inside:
                        extra = f" ANOMALY=playhead_inside_rows:{inside[:4]}"
                    elif self.entries:
                        a, b = self.entries[-1]['start'], self.entries[-1]['end']
                        if abs(float(t) - float(b)) <= max(PLAY_EPS, 0.02):
                            extra = " last_b=true"
                except Exception:
                    pass
            elog.log(f"[波形底色] {reason} old={old} new={new} "
                     f"{self._wave_debug_state(t)}{extra}")
        except Exception:
            pass

    def set_playhead(self, t):
        if self.hold_playhead is not None:
            t = self.hold_playhead                           # 停在 B 点等待：播放头不动
        prev = self.playhead
        self.playhead = t
        if t is None:
            self.canvas.delete('ph')
            return
        # 播放时越过右边缘：翻页跟随（用户手动滚走后不会被拉回）
        if prev is not None and self.view_start <= prev <= self.view_end and t > self.view_end:
            self.view_start = self._clamp_view(t - self.width / self.pps * 0.1)
            self.request_redraw()
            self._draw_playhead()
            return
        if self._lock_active is None and self._find_active(t) != self.active:
            # 激活块变了：只移动“激活块底色”和改两条边界线颜色。
            # 不能整幅 request_redraw——低性能机器上一次重绘上千条波形线，
            # 播放头经过 A/B 时就会明显卡一下。
            old = self.active
            self.active = self._find_active(t)
            self._log_wave_active('播放位置切换', old, self.active, t)
            self._wave_watchdog(t)
            self._update_active_block()
            self._update_active_wave()
            self._update_active_edge_colors(old, self.active)
            if self._active_rect is None or self.draft is not None:
                self.request_redraw()
        self._draw_playhead()

    def _cached_peaks(self, env, w: int):
        """波形像素数据缓存：激活块变化会触发整幅重绘，但 peaks() 一次约 20ms，没必要重算"""
        key = (id(env), env.loaded_buckets, round(self.view_start, 6), round(self.view_end, 6), w,
               getattr(env, 'gain_percentile', None), getattr(env, '_top', None),
               getattr(env, '_top_n', None), getattr(env, '_top_pct', None))
        if self._peaks_key != key or self._peaks_val is None or len(self._peaks_val) != w:
            self._peaks_val = env.peaks(self.view_start, self.view_end, w)
            self._peaks_key = key
        return self._peaks_val

    def _find_active(self, t):
        """播放位置 t 落在哪一行字幕里；重叠时取开始时间最早的（entries 已按开始时间排序）。
        起点侧留 PLAY_EPS 容差：mpv 上报的是当前帧的时间，seek 到 A 点会落在 A 前面一帧上，
        严格比较会把 A 点判成空隙、底色一闪就没。B 点仍是开区间（`t < b`），相邻句的 B 点照旧归下一句。"""
        if t is None:
            return -1
        h = self.hold_active
        if h is not None and 0 <= h < len(self.entries):
            return h                                         # S / D 一遍播放期间（含停在 B 点等待）：固定为这一行，不看位置
        d = self.draft
        best = -1
        for i in self._visible_indexes():
            a, b = self._current_range(i)                    # 有草稿的那一行按草稿范围判定
            if a - PLAY_EPS <= t < b:
                best = i
                break
        if d is not None and 0 <= d['i'] < len(self.entries) and d['start'] - PLAY_EPS <= t < d['end']:
            # 草稿范围可能不在可见索引里（向前拉长等），与已找到的取开始时间更早的
            if best < 0 or d['start'] < self._current_range(best)[0]:
                best = d['i']
        if best < 0:
            # 最后一句没有下一句；B 是开区间，播放到片尾/停在 B 时保留最后一句底色。
            vis = list(self._visible_indexes())
            if vis:
                last = vis[-1]
                _a, _b = self._current_range(last)
                if abs(float(t) - float(_b)) <= max(PLAY_EPS, 0.02):
                    best = last
        return best

    def set_playhead_snap(self, paused: bool, frame: float):
        """同步“是否暂停”和“一帧秒数”，供播放头视觉吸附使用（状态变化才重画播放头线）。
        播放中、草稿/区间编辑、停在 B 等待时一律不吸附，见 _snap_playhead_time。"""
        paused = bool(paused)
        try:
            frame = max(0.0, float(frame))
        except (TypeError, ValueError):
            frame = 0.0
        if paused == self._snap_paused and abs(frame - self._snap_frame) < 1e-9:
            return
        self._snap_paused = paused
        self._snap_frame = frame
        self._draw_playhead()

    def _snap_playhead_time(self, t):
        """返回播放头线该画的时刻：暂停且真实位置在激活块 A 点之后 1 帧内 → A 点（只用于绘制）。
        只吸 A 点之后（mpv 精确 seek 落在下一帧，偏差 0~1 帧），不吸 A 前，不影响前一行末尾/B 点。"""
        if not self._snap_paused or t is None:
            return t
        if self.hold_playhead is not None or self.draft is not None or self.interval_edit:
            return t
        frame = self._snap_frame
        if not (frame > 0.0):
            return t
        i = self.active if 0 <= self.active < len(self.entries) else self._find_active(t)
        if not (0 <= i < len(self.entries)):
            return t
        a, b = self._current_range(i)
        try:
            d = float(t) - float(a)
            length = float(b) - float(a)
        except (TypeError, ValueError):
            return t
        if length <= 2.0 * frame + 1e-6:                 # 极短块（A-B ≤ 2 帧）不吸，避免 B 点被拉到 A
            return t
        if 0.0 <= d <= frame + 0.005:
            return a
        return t

    def _draw_playhead(self):
        t = self._snap_playhead_time(self.playhead)
        item = getattr(self, '_ph_item', None)
        try:
            if t is None or not (self.view_start <= t <= self.view_end):
                if item is not None:
                    self.canvas.itemconfigure(item, state='hidden')
                return
            x = self.t2x(t)
            if item is None:
                self._ph_item = self.canvas.create_line(
                    x, 0, x, self.height, fill=PLAYHEAD, width=2, tags='ph')
            else:
                self.canvas.coords(item, x, 0, x, self.height)
                self.canvas.itemconfigure(item, state='normal')
        except tk.TclError:
            self._ph_item = None
            if t is not None and self.view_start <= t <= self.view_end:
                x = self.t2x(t)
                self._ph_item = self.canvas.create_line(
                    x, 0, x, self.height, fill=PLAYHEAD, width=2, tags='ph')

    def clear_caches(self):
        """清除内存里的波形峰值 / 波形图片缓存；磁盘缓存由编辑器另外清。"""
        self._peaks_key = None
        self._peaks_val = None
        self._wave_photo = None
        self._wave_photo_key = None
        self._active_wave_photos = {}
        self._active_wave_item = None
        self.request_redraw()

    def refresh_theme(self):
        """主题切换后把新配色套到已有控件并整幅重画（只走旧的重绘逻辑，不改渲染机制）。"""
        try:
            self.canvas.configure(bg=BG, highlightbackground=BG)
        except tk.TclError:
            return
        pal = _THEME_COLORS.get(_CURRENT_THEME, {}).get('SCROLL') or {}
        try:
            self.hbar.apply_colors(
                bg=pal.get('bg'), track=pal.get('track'), thumb=pal.get('thumb'),
                thumb_hover=pal.get('thumb_hover'), thumb_active=pal.get('thumb_active'))
        except Exception as exc:
            elog.log(f"[时间轴配色] 更新滚动条配色异常: {exc!r}")
        self.clear_caches()

    def _draw_waveform_image(self, c, env, state, w, wave_top, wave_bot, mid, amp):
        """把波形画成一张透明图片；静态视图复用，播放头移动时不再创建大量线条。"""
        if not (_PIL_OK and env is not None and env.loaded_buckets):
            return False
        h = max(1, wave_bot - wave_top)
        key = (id(env), env.loaded_buckets, w, h,
               round(self.view_start, 6), round(self.view_end, 6),
               getattr(env, 'gain_percentile', None), state.tobytes())
        if self._wave_photo is None or self._wave_photo_key != key:
            peaks = self._cached_peaks(env, w)
            img = Image.new('RGBA', (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            for x in range(w):
                lo, hi = peaks[x]
                if hi - lo <= 0 and lo == 0:
                    continue
                y0 = int(round(mid - hi * amp - wave_top))
                y1 = int(round(mid - lo * amp + 1 - wave_top))
                y0 = max(0, min(h - 1, y0))
                y1 = max(0, min(h - 1, y1))
                draw.line((x, y0, x, y1), fill=STATE_WAVE[int(state[x])], width=1)
            try:
                self._wave_photo = ImageTk.PhotoImage(img)
            except Exception:
                self._wave_photo = None
                self._wave_photo_key = None
                return False
            self._wave_photo_key = key
        c.create_image(0, wave_top, anchor='nw', image=self._wave_photo, tags='wave_img')
        return True

    def _build_active_wave_slices(self, c, env, paint, w, wave_top, wave_bot, mid, amp):
        """整幅重绘时预生成每个可见字幕块的亮波切片；切激活行只换图不生成像素。"""
        self._active_wave_photos = {}
        self._active_wave_item = None
        if not (_PIL_OK and env is not None and env.loaded_buckets):
            return False
        h = max(1, wave_bot - wave_top)
        peaks = self._cached_peaks(env, w)
        color = STATE_WAVE[2]
        # 先整幅画一张亮波图（只循环 w 列一次，与底图同量级），再按字幕块裁剪成切片
        bright = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(bright)
        for x in range(w):
            lo, hi = peaks[x]
            if hi - lo <= 0 and lo == 0:
                continue
            y0 = int(round(mid - hi * amp - wave_top))
            y1 = int(round(mid - lo * amp + 1 - wave_top))
            y0 = max(0, min(h - 1, y0))
            y1 = max(0, min(h - 1, y1))
            bdraw.line((x, y0, x, y1), fill=color, width=1)
        slices = {}
        for i in sorted(set(paint)):
            try:
                ra, rb = self._current_range(i)
            except (IndexError, KeyError, TypeError):
                continue
            x0 = max(0, int((ra - self.view_start) * self.pps))
            x1 = min(w, int((rb - self.view_start) * self.pps) + 1)
            if x1 <= x0:
                continue
            try:
                slices[i] = (ImageTk.PhotoImage(bright.crop((x0, 0, x1, h))), x0)
            except Exception:
                slices = {}
                break
        self._active_wave_photos = slices
        if slices:
            self._active_wave_item = c.create_image(
                0, wave_top, anchor='nw', tags='wave_active', state='hidden')
            self._update_active_wave()
        return bool(slices)

    def _update_active_wave(self):
        """激活块亮波：切激活行时只显示/移动预生成切片（不生成像素、不重画）。"""
        item = getattr(self, '_active_wave_item', None)
        if item is None:
            return
        try:
            slices = getattr(self, '_active_wave_photos', None) or {}
            hit = slices.get(self.active) if 0 <= self.active < len(self.entries) else None
            if hit is None:
                self.canvas.itemconfigure(item, state='hidden')
                return
            photo, x0 = hit
            self.canvas.itemconfigure(item, image=photo, state='normal')
            self.canvas.coords(item, x0, RULER_H + 2)
        except tk.TclError:
            self._active_wave_item = None
        except Exception as exc:
            elog.log(f"[波形底色] 更新激活块亮波异常 active={self.active} err={exc!r}")

    def _update_active_block(self):
        """只移动激活块底色，不重建波形；A/B 切换时保持播放头流畅。"""
        rid = getattr(self, '_active_rect', None)
        if rid is None:
            return
        try:
            if not (0 <= self.active < len(self.entries)):
                self.canvas.itemconfigure(rid, state='hidden')
                return
            a, b = self._current_range(self.active)
            x0 = max(0, self.t2x(a))
            x1 = min(self.width, self.t2x(b))
            if x1 <= x0:
                self.canvas.itemconfigure(rid, state='hidden')
                elog.log(f"[波形底色] 激活块被隐藏 active={self.active} "
                         f"range={a:.3f}~{b:.3f} x={x0:.1f}~{x1:.1f} "
                         f"view={self.view_start:.2f}~{self.view_end:.2f} "
                         f"{self._wave_debug_state(self.playhead)}")
                return
            self.canvas.coords(rid, x0, RULER_H + 2, x1, self._wave_bottom() + 2)
            self.canvas.itemconfigure(rid, state='normal')
        except (tk.TclError, IndexError, TypeError) as exc:
            elog.log(f"[波形底色] 更新激活块异常 active={self.active} "
                     f"playhead={self.playhead} err={exc!r}")

    def _update_active_edge_colors(self, old, new):
        """激活行切换时只改旧/新两行，重画它们的三角脚，不动其它块。"""
        started = time.perf_counter()
        for i in {old, new}:
            if not (0 <= i < len(self.entries)):
                continue
            for part, active_col in (('start', EDGE_START), ('end', EDGE_END)):
                try:
                    self.canvas.itemconfigure(
                        f'edge_{i}_{part}',
                        fill=(active_col if i == new else EDGE_OTHER),
                        width=(AB_LINE_WIDTH if i == new else EDGE_INACTIVE_WIDTH))
                except tk.TclError:
                    pass
        feet_started = time.perf_counter()
        rows = []
        for i in (old, new):
            if i not in rows and 0 <= i < len(self.entries):
                rows.append(i)
        for i in rows:
            for part in ('start', 'end'):
                try:
                    self.canvas.delete(f'ab_foot_{i}_{part}')
                except tk.TclError:
                    pass
        # 旧激活行先恢复灰色，新激活行最后画彩色并置顶。
        for i in rows:
            if i == new:
                continue
            self._draw_feet_for(i, EDGE_OTHER, EDGE_OTHER)
        if 0 <= new < len(self.entries):
            self._draw_feet_for(new, EDGE_START, EDGE_END)
            for part in ('start', 'end'):
                try:
                    self.canvas.tag_raise(f'ab_foot_{new}_{part}')
                except tk.TclError:
                    pass
        feet_ms = (time.perf_counter() - feet_started) * 1000
        self._raise_active_edges()
        for _tag in ('note_flag', 'bookmark_marker'):
            try:
                self.canvas.tag_raise(_tag)
            except tk.TclError:
                pass
        try:
            self.canvas.tag_raise('ph')
        except tk.TclError:
            pass
        total_ms = (time.perf_counter() - started) * 1000
        try:
            visible = len(list(self._visible_indexes()))
            feet = len(self.canvas.find_withtag('ab_foot'))
            if visible >= 50 or total_ms >= 20.0:
                elog.log(f"[PERF] active_switch old={old} new={new} "
                         f"visible_blocks={visible} feet={feet} "
                         f"feet_ms={feet_ms:.1f} total_ms={total_ms:.1f}")
        except Exception:
            pass

    def _draw_feet_for(self, i, start_color, end_color):
        """给指定字幕块画 A/B 线的上下三角脚。"""
        try:
            e = self.entries[i]
        except (IndexError, TypeError):
            return
        wave_top = RULER_H + 2
        wave_bot = self._wave_bottom()
        y0, y1 = wave_top - 2, wave_bot + 2
        for part, color, direction in (
                ('start', start_color, 1), ('end', end_color, -1)):
            try:
                t_edge = float(e[part])
            except (KeyError, TypeError, ValueError):
                continue
            if not (self.view_start <= t_edge <= self.view_end):
                continue
            x = self.t2x(t_edge)
            foot = AB_FOOT_PX
            # 顶部和底部各一个三角，A 朝右、B 朝左，指向选区内部。
            for yy, dy in ((y0, foot), (y1, -foot)):
                points = (x + direction * foot, yy, x, yy, x, yy + dy)
                self.canvas.create_polygon(
                    points, fill=color, outline='',
                    tags=('ab_foot', f'ab_foot_{i}_{part}'))

    def _draw_ab_feet(self):
        """给所有可见字幕块画 A/B 线三角脚；激活块最后画、颜色更深。

        未激活块先画灰色三角，激活块最后画深红/深蓝，保证重叠处激活块在上。
        """
        try:
            self.canvas.delete('ab_foot')
        except tk.TclError:
            return
        try:
            visible = list(self._visible_indexes())
        except Exception:
            return
        for i in visible:
            if i != self.active:
                self._draw_feet_for(i, EDGE_OTHER, EDGE_OTHER)
        if 0 <= self.active < len(self.entries):
            self._draw_feet_for(self.active, EDGE_START, EDGE_END)

    def _raise_active_edges(self):
        """把激活块 A/B 线提到未激活白线之上，避免同坐标白线盖住蓝/红线。"""
        if not (0 <= self.active < len(self.entries)):
            return
        for part in ('start', 'end'):
            try:
                self.canvas.tag_raise(f'edge_{self.active}_{part}')
            except tk.TclError:
                pass

    # ---------- 绘制 ----------
    def request_redraw(self):
        """合并短时间内的多次重绘请求"""
        if self._after_redraw is None:
            self._after_redraw = self.after(15, self._redraw)

    def _wave_bottom(self) -> int:
        return self.height - 4

    def _visible_indexes(self):
        n = len(self.entries)
        if n == 0:
            return range(0)
        if self._starts is None or len(self._starts) != n:
            self._starts = [e['start'] for e in self.entries]
        i0 = bisect.bisect_left(self._starts, self.view_start - LOOKBACK)
        i1 = bisect.bisect_right(self._starts, self.view_end)
        rows = range(max(0, i0), min(n, i1))
        if self.visible_filter is not None:
            return [i for i in rows if self.visible_filter(i)]
        return rows

    def _redraw(self):
        _t0 = time.time()
        try:
            self._redraw_impl()
        finally:
            _dt = time.time() - _t0
            if _dt > 0.15:
                elog.log(f"波形重绘耗时 {_dt:.2f}s 宽={self.width} pps={self.pps:.3f} 视野={self.view_start:.1f}~{self.view_end:.1f}")

    def _redraw_impl(self):
        self._after_redraw = None
        try:
            if not self.canvas.winfo_exists():     # 窗口关闭时可能还有一次待执行的重绘
                return
        except tk.TclError:
            return
        c = self.canvas
        c.delete('all')
        self._active_rect = None
        self._active_wave_item = None
        self._active_wave_photos = {}
        self._ph_item = None
        w, h = self.width, self.height
        wave_top, wave_bot = RULER_H + 2, self._wave_bottom()
        mid = (wave_top + wave_bot) / 2
        amp = (wave_bot - wave_top) / 2

        # 标尺：主刻度之间再分 10 个小刻度，缩放后便于目测字幕块间隔
        step, minor_step = ruler_steps(self.pps)
        first_minor = int(self.view_start / minor_step)
        last_minor = int(self.view_end / minor_step) + 1
        for idx in range(first_minor, last_minor + 1):
            if idx % 10 == 0:
                continue
            tm = idx * minor_step
            x = self.t2x(tm)
            if 0 <= x <= w:
                c.create_line(x, RULER_H - 3, x, RULER_H, fill=TICK_MINOR)
        t = (int(self.view_start / step)) * step
        while t <= self.view_end + step:
            x = self.t2x(t)
            c.create_line(x, RULER_H - 5, x, RULER_H, fill=TICK)
            c.create_text(x + 3, 1, text=_fmt(t), anchor='nw', fill=TICK,
                          font=('Microsoft YaHei UI', 8))
            t += step

        # 波形区分区着色：字幕之外 / 字幕区域 / 激活块（播放头所在，重叠时取最早开始的那条）
        old_active = self.active
        self.active = self._lock_active if self._lock_active is not None else self._find_active(self.playhead)
        if old_active != self.active:
            self._log_wave_active('重绘切换', old_active, self.active, self.playhead)
        self._wave_watchdog(self.playhead)
        vis = [i for i in self._visible_indexes() if self.entries[i]['end'] >= self.view_start]
        state = np.zeros(w, dtype=np.int8)
        paint = list(vis)
        if self.draft and 0 <= self.draft['i'] < len(self.entries) and self.draft['i'] not in paint:
            paint.append(self.draft['i'])
        for i in paint:
            ra, rb = self._current_range(i)                  # 底色按草稿最新 A / B 渲染，和循环范围一致
            x0 = max(0, int((ra - self.view_start) * self.pps))
            x1 = min(w, int((rb - self.view_start) * self.pps) + 1)
            if x1 <= x0:
                continue
            seg = state[x0:x1]
            np.maximum(seg, 1, out=seg)                  # 激活块底色改为单独 overlay，波形底图不再随 A/B 重画
        # 底色：连续同状态合并成一个矩形，Canvas 对象数量很少
        runs = np.flatnonzero(np.diff(state)) + 1
        bounds = [0, *runs.tolist(), w]
        for k in range(len(bounds) - 1):
            a0, a1 = bounds[k], bounds[k + 1]
            c.create_rectangle(a0, wave_top - 2, a1, wave_bot + 2, fill=STATE_BG[int(state[a0])], width=0)
        # 激活块底色单独一层：放在波形下面，切换激活行时只改 coords，不重建上千条线
        self._active_rect = c.create_rectangle(
            0, wave_top - 2, 0, wave_bot + 2, fill=STATE_BG[2], width=0,
            tags='active_block', state='hidden')
        self._update_active_block()
        c.create_line(0, mid, w, mid, fill=WAVE_AXIS)

        env = self.envelope
        if env is not None and env.loaded_buckets:
            if not self._draw_waveform_image(c, env, state, w, wave_top, wave_bot, mid, amp):
                peaks = self._cached_peaks(env, w)
                for x in range(w):
                    lo, hi = peaks[x]
                    if hi - lo > 0 or lo != 0:
                        c.create_line(x, mid - hi * amp, x, mid - lo * amp + 1, fill=STATE_WAVE[int(state[x])])
            else:
                # 亮波切片叠在暗波底图之上，层序在红蓝线/播放头之下
                self._build_active_wave_slices(
                    c, env, paint, w, wave_top, wave_bot, mid, amp)
        elif env is not None and env.error:
            c.create_text(w / 2, mid, text=env.error, fill='#ef9a9a')
        else:
            placeholder = "打开视频后显示波形" if env is None else "波形加载中…"
            c.create_text(w / 2, mid, text=placeholder, fill=TICK)

        # 激活的帧级区间：整段淡黄底 + 橙色 A/B 边界（可直接拖）
        ie = self.interval_edit
        if ie and 0 <= ie.get('i', -1) < len(self.entries):
            try:
                ia, ib = float(ie['start']), float(ie['end'])
            except (KeyError, TypeError, ValueError):
                ia = ib = None
            if ia is not None and ib is not None and ib > ia:
                ix0 = max(0, self.t2x(ia))
                ix1 = min(w, self.t2x(ib))
                if ix1 > ix0:
                    c.create_rectangle(ix0, wave_top - 2, ix1, wave_bot + 2,
                                       fill='#f6c85f', stipple='gray25', outline='')

        # 相邻字幕时间重叠：只提示，不修改任何字幕；修复由用户手动完成。
        for reg in getattr(self, 'overlap_regions', ()):
            try:
                ra, rb = float(reg.get('start', 0.0)), float(reg.get('end', 0.0))
            except (TypeError, ValueError):
                continue
            if rb <= self.view_start or ra >= self.view_end:
                continue
            rx0 = max(0, self.t2x(ra))
            rx1 = min(w, self.t2x(rb))
            if rx1 > rx0:
                c.create_rectangle(rx0, wave_top - 2, rx1, wave_bot + 2,
                                   fill='#d94b4b', stipple='gray25', outline='')

        # 字幕边界线：未激活块白色实线；激活块 起点红色实线、终点蓝色实线（带深色描边）。选中行没有任何标识
        d = self.draft if (self.draft and self.draft['i'] == self.active) else None
        # 分两遍画：未激活白线先画，激活红蓝线最后画，避免同坐标白线盖住蓝/红线。
        for want_active in (False, True):
            for i in vis:
                e = self.entries[i]
                act = (i == self.active)
                if act != want_active:
                    continue
                for part, colr in (('start', EDGE_START), ('end', EDGE_END)):
                    t_edge = e[part]
                    if not (self.view_start <= t_edge <= self.view_end):
                        continue
                    x = self.t2x(t_edge)
                    if not act:
                        c.create_line(x, wave_top - 2, x, wave_bot + 2, fill=EDGE_OTHER,
                                      width=EDGE_INACTIVE_WIDTH, tags=f'edge_{i}_{part}')
                        continue
                    c.create_line(x, wave_top - 2, x, wave_bot + 2, fill=colr,
                                  width=AB_LINE_WIDTH, tags=f'edge_{i}_{part}')

        # 草稿线：白色虚线 + A* / B*，表示“还没按 G 提交”（已提交的红蓝线保持原样）
        if d is not None:
            for part, label, anchor, dx in (('start', 'A*', 'w', 6), ('end', 'B*', 'e', -6)):
                if self.view_start <= d[part] <= self.view_end:
                    x = self.t2x(d[part])
                    c.create_line(x, wave_top - 2, x, wave_bot + 2, fill=DRAFT_COLOR, dash=(2, 3))
                    c.create_text(x + dx, wave_bot - 8, text=label, anchor=anchor, fill=DRAFT_COLOR,
                                  font=('Microsoft YaHei UI', 9, 'bold'))

        # 激活区间边界：橙色实线，和 SRT 草稿区分；可直接拖（不显示 A区/B区 文字）
        ie = self.interval_edit
        if ie and 0 <= ie.get('i', -1) < len(self.entries):
            for part in ('start', 'end'):
                try:
                    tt = float(ie[part])
                except (KeyError, TypeError, ValueError):
                    continue
                if self.view_start <= tt <= self.view_end:
                    x = self.t2x(tt)
                    c.create_line(x, wave_top - 2, x, wave_bot + 2, fill='#d97706', width=2)

        # 帧级临时区间：只画当前激活行，避免多个块叠在一起；点中某条就激活它
        self._interval_hits = []
        if self.interval_edit:
            row_iv = self.interval_edit.get('i', -1)
        else:
            row_iv = self.active
            if row_iv is None or row_iv < 0:
                row_iv = self.selected
        if 0 <= row_iv < len(self.entries):
            ivs = self.entries[row_iv].get('_frame_intervals') or []
            try:
                act_idx = int(self.entries[row_iv].get('_fi_active', 0))
            except (TypeError, ValueError):
                act_idx = 0
            for k in sorted(range(len(ivs)), key=lambda x: (x == act_idx, x)):
                iv = ivs[k]
                try:
                    a, b = float(iv['a']), float(iv['b'])
                except (KeyError, TypeError, ValueError):
                    continue
                x0 = self.t2x(a)
                x1 = self.t2x(b)
                if x1 < 0 or x0 > w:
                    continue
                x0 = max(0, x0)
                x1 = min(w, x1)
                if x1 - x0 < 2:
                    continue
                y = wave_bot - 7 - (k % 4) * 7
                active_iv = (k == act_idx)
                color = '#c2410c' if active_iv else '#f59e0b'
                c.create_rectangle(x0, y - 3, x1, y + 1,
                                   fill=color, outline=color, width=0)
                c.create_text(x0 + 3, y - 4, text=str(k + 1), anchor='sw',
                              fill=color, font=('Microsoft YaHei UI', 8, 'bold'))
                self._interval_hits.append((x0, x1, y - 6, y + 3, row_iv, k))
        pending = self.interval_pending
        if pending and 0 <= pending.get('i', -1) < len(self.entries):
            x = self.t2x(pending.get('a', 0.0))
            if -2 <= x <= w + 2:
                c.create_line(x, wave_top - 2, x, wave_bot + 2, fill='#f59e0b', dash=(2, 3))
                c.create_text(x + 5, wave_bot - 24, text='A?', anchor='w',
                              fill='#f59e0b', font=('Microsoft YaHei UI', 9, 'bold'))

        # 拖选待建范围：浅蓝网纹 + 两条边界线 + 时间标签（松开就按这段新建一条字幕）
        if self.sel is not None:
            sa, sb = self.sel
            x0, x1 = self.t2x(sa), self.t2x(sb)
            if x1 >= 0 and x0 <= w:
                c.create_rectangle(x0, wave_top - 2, x1, wave_bot + 2, fill=SEL_FILL, stipple='gray25',
                                   outline=SEL_LINE, width=1, dash=(3, 2))
                c.create_line(x0, RULER_H - 1, x0, wave_bot + 2, fill=SEL_LINE)
                c.create_line(x1, RULER_H - 1, x1, wave_bot + 2, fill=SEL_LINE)
                mx = min(max((x0 + x1) / 2, 90), w - 90)       # 靠边时也把标签留在画面里
                txt = c.create_text(mx, RULER_H + 4, text="松开新建  " + _fmt_sel(sa) + " → " + _fmt_sel(sb) + f"（{sb - sa:.2f}s）",
                                    anchor='n', fill='#ffffff', font=('Microsoft YaHei UI', 9, 'bold'))
                bb = c.bbox(txt)
                if bb:                                          # 深色底：波形再亮也看得清
                    bg = c.create_rectangle(bb[0] - 5, bb[1] - 2, bb[2] + 5, bb[3] + 2,
                                            fill='#12324a', outline=SEL_LINE, width=1)
                    c.tag_lower(bg, txt)

        # 有备注的字幕块：上边界中间的蓝色菱形标记，和黄色书签三角区分。
        self._note_hits = []
        for i in vis:
            if i not in getattr(self, 'note_rows', ()):
                continue
            e = self.entries[i]
            start = float(e.get('start', 0.0))
            end = float(e.get('end', start))
            x = self.t2x((start + end) / 2)
            if x < -12 or x > w + 2:
                continue
            c.create_polygon(
                x, wave_top + 1, x + 6, wave_top + 7, x, wave_top + 13,
                x - 6, wave_top + 7,
                fill='#4FC3F7', outline='#0D47A1', width=1,
                tags=f'note_mark_{i}')
            c.create_oval(x - 1, wave_top + 6, x + 1, wave_top + 8,
                          fill='#FFFFFF', outline='',
                          tags=f'note_mark_{i}')
            self._note_hits.append((x - 8, x + 8, wave_top, wave_top + 14, i))

        # 学习笔记时间戳：波形底部绿色小页签，不与书签/备注争位置。
        self._note_time_hits = []
        for nt in getattr(self, 'note_times', ()):
            try:
                t = float(nt)
            except (TypeError, ValueError):
                continue
            if not (self.view_start <= t <= self.view_end):
                continue
            x = self.t2x(t)
            if x < -10 or x > w + 2:
                continue
            x = self._note_flag_x(x)
            if x < -10 or x > w + 2:
                continue
            y = wave_bot - 16
            tag = f'note_time_{t:.3f}'
            style = str(getattr(self, 'note_marker_style', 'pen') or 'pen')
            if style == 'pen':
                # 笔尖：小钢笔尖 + 白色笔缝
                c.create_polygon(
                    x, y + 1, x + 4, y + 7, x + 2, y + 14,
                    x - 2, y + 14, x - 4, y + 7,
                    fill='#2FA36B', outline='#0F5132', width=1, tags=(tag, 'note_flag'))
                c.create_line(x, y + 4, x, y + 11,
                              fill='#FFFFFF', width=1, tags=(tag, 'note_flag'))
                c.create_oval(x - 1, y + 8, x + 1, y + 10,
                              fill='#FFFFFF', outline='', tags=(tag, 'note_flag'))
            elif style == 'dot':
                c.create_oval(x - 4, y + 3, x + 4, y + 11,
                              fill='#2FA36B', outline='#0F5132', width=1,
                              tags=(tag, 'note_flag'))
                c.create_oval(x - 1, y + 6, x + 1, y + 8,
                              fill='#FFFFFF', outline='', tags=(tag, 'note_flag'))
            elif style == 'flag':
                c.create_line(x, y + 2, x, y + 15,
                              fill='#ffd54f', width=2, tags=(tag, 'note_flag'))
                c.create_polygon(x + 1, y + 2, x + 8, y + 5,
                                 x + 1, y + 8,
                                 fill='#ffd54f', outline='#8a6d00',
                                 width=1, tags=(tag, 'note_flag'))
            else:
                # 页签：小纸页 + 两道文字线
                shape = ((x - 4, y + 2), (x - 2, y), (x + 2, y),
                         (x + 5, y + 2), (x + 5, y + 10), (x, y + 15),
                         (x - 5, y + 10), (x - 5, y + 2))
                c.create_polygon(shape, fill='#2FA36B', outline='#0F5132',
                                 width=1, tags=(tag, 'note_flag'))
                c.create_rectangle(x - 2, y + 4, x + 2, y + 11,
                                   fill='#FFFFFF', outline='#A7F3D0',
                                   width=1, tags=(tag, 'note_flag'))
                c.create_line(x - 1, y + 6, x + 1, y + 6,
                              fill='#15803D', width=1, tags=(tag, 'note_flag'))
                c.create_line(x - 1, y + 8, x + 1, y + 8,
                              fill='#34D399', width=1, tags=(tag, 'note_flag'))
            self._note_time_hits.append((x - 6, x + 6, y - 1, y + 17, t))

        self._draw_bookmarks()
        self._draw_ab_feet()
        self._raise_active_edges()
        c.tag_raise('note_flag')
        c.tag_raise('bookmark_marker')
        self._draw_playhead()
        total = self.duration
        self.hbar.set(self.view_start / total, min(1.0, self.view_end / total))

    # ---------- 草稿 ----------
    def set_draft(self, i: int, start: float, end: float):
        """设置草稿（不改字幕数据）；唯一约束：结束至少比开始晚 MIN_DUR 秒"""
        self.draft = {'i': i, 'start': round(max(0.0, start), 3), 'end': round(max(0.0, end), 3)}
        self.request_redraw()

    def clear_draft(self):
        if self.draft is not None:
            self.draft = None
            self.request_redraw()

    def _current_range(self, i: int):
        """选中行当前生效的起止：有草稿用草稿，否则用已提交的"""
        if self.draft and self.draft['i'] == i:
            return self.draft['start'], self.draft['end']
        e = self.entries[i]
        return e['start'], e['end']

    def edit_edge(self, i: int, part: str, t: float):
        """把第 i 行的 A('start') 或 B('end') 设到 t，写入草稿。返回是否有变化"""
        cur_start, cur_end = self._current_range(i)
        t = round(max(0.0, t), 3)
        if part == 'start':
            start, end = round(min(t, cur_end - MIN_DUR), 3), cur_end
        else:
            start, end = cur_start, round(max(t, cur_start + MIN_DUR), 3)
        if (start, end) == (round(cur_start, 3), round(cur_end, 3)):
            return False
        e = self.entries[i]
        if (start, end) == (e['start'], e['end']):         # 又拖回了原位：不算草稿
            self.clear_draft()
            return True
        self.set_draft(i, start, end)
        return True

    # ---------- 鼠标交互 ----------
    def _hit(self, x, y):
        """返回 (index, 'start'|'end') 或 (None, None)：只命中【激活块】的起止竖线
        （有草稿时命中草稿线）。其他字幕块的竖线不能拖"""
        if y < RULER_H:
            return None, None
        if self._lock_active is not None:
            i = self._lock_active
        elif self.interval_edit:
            i = self.interval_edit.get('i', -1)
        else:
            i = self._find_active(self.playhead)
        if not (0 <= i < len(self.entries)):
            return None, None
        e = self.entries[i]
        best, best_d = (None, None), EDGE_PX + 1
        # 激活的帧级区间：A区 / B区 边界优先，拖它们不碰 SRT 草稿
        ie = self.interval_edit
        if ie and ie.get('i') == i:
            for part, key in (('fi_start', 'start'), ('fi_end', 'end')):
                try:
                    tt = float(ie[key])
                except (KeyError, TypeError, ValueError):
                    continue
                d = abs(x - self.t2x(tt))
                if d < best_d:
                    best, best_d = (i, part), d
        if best[0] is None:
            for part in ('start', 'end'):
                tt = self.draft[part] if (self.draft and self.draft['i'] == i) else e[part]
                d = abs(x - self.t2x(tt))
                if d < best_d:
                    best, best_d = (i, part), d
        return best

    def _hover(self, e):
        if self._bookmark_at(e.x, e.y) is not None:
            self.canvas.config(cursor='hand2')
            return
        if self._note_at(e.x, e.y) is not None:
            self.canvas.config(cursor='hand2')
            return
        if self._note_time_at(e.x, e.y) is not None:
            self.canvas.config(cursor='hand2')
            return
        _, part = self._hit(e.x, e.y)
        self.canvas.config(cursor='sb_h_double_arrow'
                           if part in ('start', 'end', 'fi_start', 'fi_end') else '')

    def _block_at(self, t):
        """时间 t 落在哪一行字幕里（重叠时取最早开始的）；没有返回 -1"""
        for i in self._visible_indexes():
            ent = self.entries[i]
            if ent['start'] <= t < ent['end']:
                return i
        return -1

    def _interval_at(self, x, y):
        for x0, x1, y0, y1, i, k in reversed(self._interval_hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return i, k
        return None

    def set_bookmarks(self, items):
        self.bookmarks = list(items or [])
        self.request_redraw()

    def _bookmark_at(self, x, y):
        for x0, x1, y0, y1, t in reversed(self._bookmark_hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return t
        return None

    def _note_at(self, x, y):
        for x0, x1, y0, y1, i in reversed(self._note_hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return i
        return None

    def _avoid_ranges(self):
        """需要避让的 A/B 边界区间：激活块当前生效范围 + 正在编辑的帧级区间。"""
        ranges = []
        try:
            if 0 <= self.active < len(self.entries):
                a, b = self._current_range(self.active)
                ranges.append((self.t2x(a), self.t2x(b)))
        except Exception:
            pass
        ie = self.interval_edit
        if ie and 0 <= ie.get('i', -1) < len(self.entries):
            try:
                ia, ib = float(ie['start']), float(ie['end'])
                if ib > ia:
                    ranges.append((self.t2x(ia), self.t2x(ib)))
            except (KeyError, TypeError, ValueError):
                pass
        return ranges

    def _note_flag_x(self, x):
        """笔记小旗靠近激活块 / 帧级区间的 A/B 边界时，向 A-B 中间方向偏移，避免被边界线挡住。"""
        gap = 12
        near = 12
        for x0, x1 in self._avoid_ranges():
            if x1 - x0 < 2:
                continue
            if x < x0 - near or x > x1 + near:
                continue
            lo = x0 + gap + 1      # 旗杆左沿（x-1）离 A 点至少 gap
            hi = x1 - gap - 9      # 旗面右沿（x+9）离 B 点至少 gap
            x = (x0 + x1) / 2.0 if lo > hi else min(max(x, lo), hi)
        return x

    def _bookmark_label_width(self, label):
        """书签标签像素宽度（用于判断右侧是否放得下，放不下就翻到旗标左边）。"""
        try:
            f = getattr(self, '_bookmark_label_font', None)
            if f is None:
                from tkinter import font as tkfont
                f = tkfont.Font(family='Microsoft YaHei UI', size=8, weight='bold')
                self._bookmark_label_font = f
            return max(1, int(f.measure(label)))
        except Exception:
            return sum(14 if ord(ch) > 127 else 8 for ch in label)

    def _bookmark_marker_layout(self, x, label_w=0):
        """书签旗标靠近 A/B 边界时向区间内部偏移，避免被边界线和三角脚挡住。

        返回 (旗标中心 x, 标签方向)：标签默认在右侧，靠近 B 点放不下时翻到左侧。
        """
        side = 'right'
        gap = 12
        near = 12
        for x0, x1 in self._avoid_ranges():
            if x1 - x0 < 2:
                continue
            if x < x0 - near or x > x1 + near:
                continue
            lo = x0 + gap + 5      # 旗标左沿（x-4）离 A 点至少 gap
            hi = x1 - gap - 5      # 旗标右沿（x+4）离 B 点至少 gap
            x = (x0 + x1) / 2.0 if lo > hi else min(max(x, lo), hi)
            # 右侧放不下标签就翻到左侧，选空间更大的一边，避免文字压住 A/B 线
            if label_w:
                right_room = (x1 - gap) - (x + 6)
                left_room = (x - 6) - (x0 + gap)
                if label_w <= right_room:
                    side = 'right'
                elif label_w <= left_room:
                    side = 'left'
                else:
                    side = 'right' if right_room >= left_room else 'left'
            else:
                side = 'right'
        return x, side

    def _note_time_at(self, x, y):
        for x0, x1, y0, y1, t in reversed(self._note_time_hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return t
        return None

    def _draw_bookmarks(self):
        c = self.canvas
        self._bookmark_hits = []
        y0 = RULER_H
        w = self.width
        font = ('Microsoft YaHei UI', 8, 'bold')
        for b in self.bookmarks:
            try:
                t = float(b.get('time'))
            except (TypeError, ValueError):
                continue
            if not (self.view_start <= t <= self.view_end):
                continue
            label = str(b.get('name') or _fmt(t))
            label = label.replace('\n', ' ')[:16]
            x, side = self._bookmark_marker_layout(
                self.t2x(t), self._bookmark_label_width(label))
            if x < -10 or x > w + 2:
                continue
            c.create_polygon(x - 4, y0, x + 4, y0, x, y0 + 8,
                             fill='#ffd54f', outline='#8a6d00',
                             tags=('bookmark_marker',))
            if side == 'left':
                c.create_text(x - 6, y0 + 1, text=label, anchor='ne',
                              fill='#ffd54f', font=font,
                              tags=('bookmark_marker',))
            else:
                c.create_text(x + 6, y0 + 1, text=label, anchor='nw',
                              fill='#ffd54f', font=font,
                              tags=('bookmark_marker',))
            self._bookmark_hits.append((x - 6, x + 6, y0, y0 + 10, t))

    def _press(self, e):
        self.canvas.focus_set()
        state = getattr(e, 'state', 0)
        if (state & 0x0004) and self.on_mark is not None:   # Ctrl+左键：定当前行的 A 点（草稿）
            self._press_info = None
            self._sel_drag = None
            self.sel = None
            # Ctrl+Shift+左键：即使已有激活区间，也强制开始一个新区间 A
            part = 'new_start' if (state & 0x0001) else 'start'
            self.on_mark(part, round(self.x2t(e.x), 3))
            return
        self._press_info = None
        self._sel_drag = None
        if self.sel is not None:                            # 新的一次按下：先丢掉上一次的选区
            self.sel = None
            self.request_redraw()
        if self._bookmark_at(e.x, e.y) is not None:
            return                                      # 书签旗标只响应右键菜单，不跳转
        if self._note_at(e.x, e.y) is not None:
            return                                      # 备注标记只响应右键菜单
        if self._note_time_at(e.x, e.y) is not None:
            return                                      # 笔记时间戳只响应右键编辑
        hit_iv = self._interval_at(e.x, e.y)
        if hit_iv is not None and self.on_interval is not None:
            i, k = hit_iv
            self.select(i)
            self.on_interval(i, k)
            return
        i, part = self._hit(e.x, e.y)
        if i is not None:                                   # 点中激活块的竖线：开始拖动（草稿），并锁定激活块
            self._lock_active = i
            if i != self.selected:
                self.select(i)
                self.on_select(i)
            self._drag = {'i': i, 'part': part, 'moved': False}
            return
        t = self.x2t(e.x)
        k = -1 if e.y < RULER_H else self._block_at(t)
        if k >= 0:                                          # 点在某条字幕的区域内（含其他块的竖线）：选中，跳到该行开头
            click_time = round(t, 3)
            if self.on_block_click is not None and self.on_block_click(k, click_time):
                return                                      # 编辑器已接管这次块点击
            if k != self.selected:
                self.select(k)
            self.on_select(k)
            # 点字幕块也跳到鼠标实际位置，而不是永远跳句首
            self.on_seek(click_time)
        else:                                               # 空白处 / 标尺：跳到点击的时间点；按住拖则选一段新建字幕
            self.on_seek(round(t, 3))
            self._press_info = {'x': e.x, 't': t}

    def block_at(self, t):
        """时间 t 落在哪一行字幕里；没有返回 -1（右键菜单用来选中光标下的块）"""
        return self._block_at(t)

    def _press_right(self, e):
        """右键：按住 Ctrl 时定当前行的 B 点（草稿）；不带 Ctrl 弹右键菜单（和字幕表同一个）"""
        if (getattr(e, 'state', 0) & 0x0004) and self.on_mark is not None:
            self.canvas.focus_set()
            self.on_mark('end', round(self.x2t(e.x), 3))
            return 'break'
        hit_note = self._note_at(e.x, e.y)
        if hit_note is not None and self.on_note_context is not None:
            self.canvas.focus_set()
            self.on_note_context(hit_note, e)
            return 'break'
        hit_note_time = self._note_time_at(e.x, e.y)
        if hit_note_time is not None and self.on_note_time_context is not None:
            self.canvas.focus_set()
            self.on_note_time_context(hit_note_time, e)
            return 'break'
        hit_bm = self._bookmark_at(e.x, e.y)
        if hit_bm is not None and self.on_bookmark_context is not None:
            self.canvas.focus_set()
            self.on_bookmark_context(hit_bm, e)
            return 'break'
        if self.on_context is not None:
            self.canvas.focus_set()
            self.on_context(e)
            return 'break'

    def _motion(self, e):
        d = self._drag
        if d:
            t = round(self.x2t(e.x), 3)
            is_fi = str(d.get('part', '')).startswith('fi_')
            edge = ('start' if d['part'] == 'fi_start' else 'end') if is_fi else d['part']
            if self.snap_edge is not None:                   # 手动拖 A / B 线：和 Ctrl+点击 共用边界吸附
                t = round(self.snap_edge(t, d['i'], edge), 3)
            if is_fi:
                if self.on_interval_drag is not None:
                    if self.on_interval_drag(d['i'], d['part'], t):
                        d['moved'] = True
            else:
                if self.edit_edge(d['i'], d['part'], t):
                    d['moved'] = True
            return
        p = self._press_info
        if p is None:
            return
        if self._sel_drag is None:
            if abs(e.x - p['x']) < SEL_DRAG_PX:
                return                                      # 手抖：还算单击
            self._sel_drag = True
        a, b = p['t'], self.x2t(e.x)
        if b < a:
            a, b = b, a
        a = max(0.0, a)
        b = min(self.duration, max(0.0, b))
        self.sel = (round(a, 3), round(b, 3))
        self.request_redraw()

    def _release(self, e):
        d, self._drag = self._drag, None
        self._lock_active = None                            # 松开后恢复跟随播放头
        if d and d['moved']:
            if str(d.get('part', '')).startswith('fi_'):
                if self.on_interval_done is not None:
                    self.on_interval_done(d['i'], d['part'])
            else:
                self.on_draft(d['i'], d['part'])
        sel, self.sel = self.sel, None
        self._sel_drag = None
        self._press_info = None
        if (sel is not None and self.on_select_range is not None
                and sel[1] - sel[0] >= MIN_DUR):
            self.on_select_range(sel[0], sel[1])            # 太短的拖动只当单击，不新建
        self.request_redraw()

    def cancel_drag(self):
        """窗口失去焦点、按 Esc 等：放弃正在进行的拖动 / 拖选并解除锁定"""
        self._drag = None
        self._sel_drag = None
        self._press_info = None
        self._lock_active = None
        if self.sel is not None:
            self.sel = None
        self.request_redraw()

    # ---------- 选中 ----------
    def select(self, index: int):
        if index != self.selected:
            self.selected = index
            self.request_redraw()
