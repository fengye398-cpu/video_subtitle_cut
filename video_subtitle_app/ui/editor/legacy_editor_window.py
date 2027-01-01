#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
字幕编辑器（独立于搜索模式，不读写数据库）

- 视频：自己的一个悬浮 mpv（_MpvEngine，独立进程和独立管道，不嵌入、不影响主窗口播放器）
- 字幕：直接读写 SRT 文件；保存前备份为 xxx.backup.srt
- 时间轴：整条波形 + 字幕块，点击跳转、拖边改时间、播放头跟随
"""

import ctypes
import difflib
import glob
import hashlib
import heapq
import html
import json
import math
import zipfile
from xml.sax.saxutils import escape as _xml_escape
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unicodedata
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:
    from tkinterdnd2 import DND_FILES as _DND_FILES
    DND_AVAILABLE = True
except Exception:
    _DND_FILES = None
    DND_AVAILABLE = False

from core import asr
from core import jp_ruby
from core import hardsub_ocr
from core import wordbook
from core import line_notes
from core import font_manager
from core import ass_io
from core import srt_io
from core import ruby_ai_state
from core import diag_log
from core.ffmpeg_guidance import show_ffmpeg_missing
from config.settings import app_config
from config import runtime_paths
from config.user_paths import legacy_root_path, settings_path
from ui.editor.ruby_review_dialog import RubyReviewDialog
from ui.editor.autosave import AutoSaveManager
from core.player_mpv_float import _MpvEngine
from ui.editor import clip_export
from ui.editor import note_format
from ui.editor import editor_log as elog
from ui.editor import prefs
from ui.editor.audio_envelope import AudioEnvelope, CACHE_DIR, find_tool
from ui.editor.keymap import KeyMap, display_spec, validate_spec
from ui.editor.learning_stats import LearningStats, format_duration
from ui.editor.learning_stats_dialog import LearningStatsDialog
from ui.editor.asr_progress_dialog import AsrProgressDialog
from ui.editor.timeline_view import (
    MIN_DUR, PLAY_EPS, THEME_KEYS as TIMELINE_THEME_KEYS, TimelineView,
    apply_editor_theme, ruler_steps,
)
from ui.editor.slim_scrollbar import SlimScrollbar as _SlimScrollbar
from ui.editor.player_progress import PLAYER_BACKDROP, PlayerProgressBar
from ui.editor.video_backdrop import (
    BUILTIN_WALLPAPERS, DEFAULT_BACKDROP_COLOR, DEFAULT_BACKDROP_MODE,
    VideoBackdrop, normalize_builtin, normalize_color, normalize_mode)
from ui.editor.overlap_dialog import OverlapDialog, OverlapConfirmDialog
from ui.editor.replace_dialog import ReplaceDialog
from ui.editor.entry_undo import EntryUndoController
from ui.editor.history_combo import HistoryCombobox
from utils import app_temp

try:
    from icon_manager import set_window_icon       # 与主程序共用，打包后同样生效
except Exception:
    def set_window_icon(window, *a, **k):
        pass

VIDEO_TYPES = [("视频/音频", "*.mp4 *.mkv *.avi *.mov *.flv *.wmv *.webm *.ts *.m4v *.mp3 *.wav *.m4a *.flac"),
               ("所有文件", "*.*")]
DROP_VIDEO_EXTS = {'.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv', '.webm', '.ts', '.m4v',
                   '.mp3', '.wav', '.m4a', '.flac'}
POLL_MS = 33                          # 播放位置轮询间隔：60ms 时播放头是 0.06 秒一跳，看着发僵
SEEK_GUARD_S = 0.30                  # seek 保护窗口：跳转后最多这么久不采信 mpv 的（滞后）旧位置
SEEK_GUARD_REACH = 0.35              # 上报位置离目标小于这个差值就算“追上了”，立刻恢复跟随
SEEK_STEP = 5.0                       # ← / → 后退 / 前进秒数
SPEED_MIN = 0.1                       # 播放速度下限
SPEED_MAX = 3.0                       # 播放速度上限
SPEED_STEP = 0.1                      # X / C 每次增减
FALLBACK_FPS = 25.0                   # mpv 还没报帧率时，按 25fps 估算一帧
FRAME_INTERVAL_KEEP_SCOPES = 20       # 临时区间最多保留 20 个视频/项目
FRAME_INTERVAL_MAX_PER_BLOCK = 50     # 单个字幕块最多 50 个区间
FRAME_INTERVAL_MAX_TOTAL = 2000       # 所有持久化区间总上限，防止偏好无限膨胀
PROGRESS_HIDE_DELAY_MS = 100          # 鼠标离开视频底部热区/滚条后，进度条延迟收起


# 自绘细滚动条见 ui/editor/slim_scrollbar.py（_SlimScrollbar 由该模块导入）。


ANKI_DEFAULT_CONFIG = {
    'anki_connect_url': 'http://127.0.0.1:8765',
    'deck_name': '',
    'model_name': '',
    'extraction_mode': 'audio_snapshot_video',
    'video_crf': 24,
    'video_preset': 'veryfast',
    'audio_bitrate': '128k',
    'snapshot_quality': 3,
    'mask_hard_subs': False,
    'show_window': False,
    'field': {
        'Audio': 'Audio',
        'Video': 'Video',
        'SnapShot': 'Snapshot',
        'Expression': 'Expression',
        'Meaning': 'Meaning',
        'Note': 'Notes',
    },
}

# 固定播放键：不参与“自定义播放类快捷键”，直接绑在窗口上；mpv 窗口焦点时也转发
FIXED_KEY_BINDINGS = (
    ('<z>', 'speed_toggle'), ('<Z>', 'speed_toggle'),
    ('<x>', 'speed_down'), ('<X>', 'speed_down'),
    ('<c>', 'speed_up'), ('<C>', 'speed_up'),
    ('<Key-1>', 'speed_preset_1'), ('<Key-2>', 'speed_preset_2'),
    ('<Key-3>', 'speed_preset_3'), ('<Key-4>', 'speed_preset_4'),
    ('<Key-5>', 'sub_mode_both'), ('<KP_5>', 'sub_mode_both'),
    ('<Key-6>', 'sub_mode_primary'), ('<KP_6>', 'sub_mode_primary'),
    ('<Key-7>', 'sub_mode_secondary'), ('<KP_7>', 'sub_mode_secondary'),
    ('<Key-8>', 'sub_mode_ruby_original'), ('<KP_8>', 'sub_mode_ruby_original'),
    ('<Key-9>', 'sub_mode_ruby'), ('<KP_9>', 'sub_mode_ruby'),
    ('<Key-0>', 'toggle_all_subs'), ('<KP_0>', 'toggle_all_subs'),
    ('<Left>', 'interval_prev'), ('<Right>', 'interval_next'),
    ('<Alt-Left>', 'seek_back'), ('<Alt-Right>', 'seek_forward'),
    ('<bracketleft>', 'b_frame_back'), ('<bracketright>', 'b_frame_forward'),
    ('<semicolon>', 'a_frame_back'), ('<apostrophe>', 'a_frame_forward'),
    ('<f>', 'next_line'), ('<F>', 'next_line'),
    ('<p>', 'toggle_player'), ('<P>', 'toggle_player'),
    ('<o>', 'toggle_osc'), ('<O>', 'toggle_osc'),
    ('<h>', 'toggle_timeline'), ('<H>', 'toggle_timeline'),
    ('<b>', 'toggle_selection_blur'), ('<B>', 'toggle_selection_blur'),
    ('<Alt-m>', 'toggle_subtitle_mask'), ('<Alt-M>', 'toggle_subtitle_mask'),
    ('<v>', 'toggle_all_subs'), ('<V>', 'toggle_all_subs'),
    ('<a>', 'play_full_block'), ('<A>', 'play_full_block'),
    ('<q>', 'play_full_block_audio'), ('<Q>', 'play_full_block_audio'),
)
FIXED_TREE_ACTIONS = {
    'interval_prev', 'interval_next', 'seek_back', 'seek_forward',
    'b_frame_back', 'b_frame_forward', 'a_frame_back', 'a_frame_forward',
    'next_line', 'toggle_player',
    'speed_preset_1', 'speed_preset_2', 'speed_preset_3', 'speed_preset_4',
    'sub_mode_both', 'sub_mode_primary', 'sub_mode_secondary',
    'sub_mode_ruby_original', 'sub_mode_ruby', 'sub_mode_none',
    'toggle_osc', 'toggle_selection_blur', 'toggle_all_subs', 'toggle_timeline',
    'toggle_subtitle_mask',
}
SNAP_PX = 10                         # 定 A / B 时边界吸附的视觉范围（像素，按缩放换算成秒）
SNAP_MIN_SEC = 0.06                  # 吸附范围至少这么多秒，缩放很小时也吸得住
UNDO_LIMIT = 200
DEFAULT_TL_HEIGHT = 100
DEFAULT_WINDOW_GEOMETRY = '1100x640'
DEFAULT_WINDOW_SIZE = (1100, 640)
DEFAULT_WORKSPACE_RATIO = 0.42
MIN_WORKSPACE_RATIO = 0.15
MAX_WORKSPACE_RATIO = 0.85
MIN_TIMELINE_RATIO = 0.05
MAX_TIMELINE_RATIO = 0.55
SUB_REFRESH_MS = 500                 # 字幕改动后合并刷新播放器字幕的延迟
SUB_TMP_PREFIX = "vsa_editor_sub_"
# 字幕显示模式: (值, 菜单文字)。both=原文+译文  primary=只原文  secondary=只译文  none=都隐藏
SUB_MODES = (('both', '全部显示'),
             ('primary', '原文显示'),
             ('secondary', '译文显示'),
             ('ruby_original', '音标原文'),
             ('ruby', '音标显示'),
             ('none', '全部隐藏'))
# 字幕显示模式 -> 字幕表里要隐藏的文本列
MODE_HIDDEN_COLS = {'both': (), 'primary': ('secondary',), 'secondary': ('primary',),
                    'ruby_original': ('secondary',), 'ruby': ('secondary',),
                    'none': ('primary', 'secondary')}
# UI default: only 序号 / 开始时间 / 原文.  Other columns stay available from
# the table header's 显示列 menu; an explicit user preference overrides this.
DEFAULT_HIDDEN_COLS = ('end', 'dur', 'marks', 'secondary')
TRACK_TITLES = {'both': 'VSA-BOTH', 'primary': 'VSA-PRIMARY', 'secondary': 'VSA-SECONDARY',
                'ruby_original': 'VSA-RUBY-ORIGINAL', 'ruby': 'VSA-RUBY'}
_LOOKUP_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’\-]*")
# 查词窗口上方草稿的默认高度比例；0.185 在 433px 高时约 80px。
LOOKUP_PANE_DEFAULT_RATIO = 0.185
# 列: (id, 标题, 宽度, 是否居中, 是否可编辑)
COLUMNS = (('index', '序号', 60, True, False),
           ('start', '开始时间', 115, True, True),
           ('end', '结束时间', 115, True, True),
           ('dur', '时长', 80, True, False),
           ('marks', '标记', 96, False, False),
           ('primary', '原文', 360, False, True),
           ('secondary', '译文', 360, False, True))


def _fmt(t: float) -> str:
    """与主界面一致：HH:MM:SS.mmm"""
    return srt_io.format_time(t).replace(',', '.')


class _EditorEngine(_MpvEngine):
    """编辑器专用 mpv：
    - mpv 窗口在前台时键盘事件不会进入 Tk，所以把快捷键绑成 script-message 转给编辑器
    - 记录“文件已加载”，供重新打开播放器后恢复位置和字幕
    """
    # mpv 按键 -> 动作名。动作在主线程轮询里消费（队列里的是待处理次数）
    FORWARDED = {
        'ctrl+s': 'save', 'ctrl+shift+s': 'save_as', 'ctrl+z': 'undo', 'ctrl+y': 'redo',
        'g': 'commit',
        'ctrl+1': 'right_tab_list', 'ctrl+2': 'right_tab_lookup',
        'ctrl+3': 'right_tab_webai',
        'ctrl+=': 'zoom_in', 'ctrl+-': 'zoom_out', 'ctrl+0': 'zoom_all',
        'ctrl+kp_add': 'zoom_in', 'ctrl+kp_subtract': 'zoom_out',
        's': 'play_a', 'd': 'play_b',                # S：从 A 点播一遍；D：只听句尾（覆盖 mpv 默认的截图等绑定）
        'up': 'prev_line', 'down': 'next_line',      # 覆盖 mpv 配置里的快退 / 快进（只影响编辑器自己的播放器）
        'z': 'speed_toggle', 'x': 'speed_down', 'c': 'speed_up',
        '1': 'speed_preset_1', '2': 'speed_preset_2',
        '3': 'speed_preset_3', '4': 'speed_preset_4',
        'left': 'interval_prev', 'right': 'interval_next',
        'ALT+LEFT': 'seek_back', 'ALT+RIGHT': 'seek_forward',
        '[': 'b_frame_back', ']': 'b_frame_forward',
        'f': 'next_line', 'p': 'toggle_player',
        'F5': 'play_full_block', 'F6': 'play_full_block_audio',
    }
    track_list = ()                 # mpv 的 track-list 属性（字幕轨编号靠它查）
    sid = None                      # 当前字幕轨（False / None 表示没有）
    sub_visible = True
    loops_left = None               # mpv 的 remaining-ab-loops：-1 无限，N 剩余回跳次数，0 已用完
    fps = 0.0                       # container-fps
    vf_fps = 0.0                    # estimated-vf-fps（container-fps 缺失时的后备）
    paused = None                   # mpv pause 属性；False=正在播放，True=暂停
    mute = None                     # 音频诊断：mpv mute 属性
    audio_volume = None             # 音频诊断：mpv 实际 volume
    aid = None                      # 音频诊断：当前音轨
    audio_device = None             # 音频诊断：audio-device
    current_ao = None               # 音频诊断：current-ao
    audio_out_params = None         # 音频诊断：audio-out-params
    audio_params = None             # 音频诊断：audio-params

    def __init__(self, owner_hwnd, volume, forwarded=None, embed_hwnd=None):
        # 读线程在 super().__init__ 里就启动，先放好这些字段，避免第一条 time-pos 早到时报错
        self.pending = {}
        self.stop_at = None             # S / D 一遍播放的 B 点：位置事件线程里到点就暂停并回到 B，不等主线程轮询
        self.stopped_at = None          # 已经在 B 点停住（供主线程收尾）
        self._stop_armed_for = None     # 上一次布置的 B 点（用来判断 stop_at 是否换过）
        self._stop_armed = False        # 是否已经看到“位置回到 B 之前”：seek 没生效前收到的旧位置不算播完
        self._stop_seek_back = True     # 到 B 后是否 seek 回精确位置；帧级区间可只暂停
        self._forwarded_keys = set()
        self.file_loaded = False
        self.sub_pos = 100.0
        self.on_sub_pos_change = None
        self.last_client_args = []
        self.pending_args = {}
        self._audio_diag_log = str(runtime_paths.log_path("mpv_editor_audio.log"))
        super().__init__(owner_hwnd, volume, geometry_owner="editor",
                         log_file=self._audio_diag_log,
                         log_level="all=info,ao=v",
                         embed_hwnd=embed_hwnd)
        self.command("observe_property", 21, "track-list")
        self.command("observe_property", 22, "sid")
        self.command("observe_property", 23, "sub-visibility")
        self.command("observe_property", 24, "remaining-ab-loops")
        self.command("observe_property", 25, "container-fps")
        self.command("observe_property", 26, "estimated-vf-fps")
        self.command("observe_property", 27, "sub-pos")
        self.command("observe_property", 27, "pause")
        self.set_forwarded(forwarded if forwarded is not None else dict(self.FORWARDED))

    def set_forwarded(self, mapping):
        """重设 mpv 侧按键：新键绑定，旧键 ignore（不重启播放器就立即生效）"""
        if not getattr(self, 'alive', False):
            return
        old = getattr(self, '_forwarded_keys', set())
        new = set(mapping)
        for key in old - new:
            self.command("keybind", key, "ignore")
        for key, action in mapping.items():
            self.command("keybind", key, f"script-message vsa-{action}")
        self._forwarded_keys = new

    def take(self, action: str) -> int:
        n = self.pending.get(action, 0)
        if n:
            self.pending[action] = 0
        return n

    def take_args(self, action: str):
        """Return one queued client-message argument list for *action*."""
        queue = self.pending_args.get(action)
        if not queue:
            return []
        args = queue.pop(0)
        if not queue:
            self.pending_args.pop(action, None)
        return args

    def arm_stop_at(self, b, seek_back=True):
        """给读线程装一个新的 B 点：先清掉旧的，再让它在位置回到 B 之前重新“武装”。
        连续两段的 B 点恰好相同也不会误触发。"""
        self.stop_at = None
        self.stopped_at = None
        self._stop_armed = False
        self._stop_armed_for = None
        self._stop_seek_back = bool(seek_back)
        self.stop_at = b

    def _on_message(self, msg):
        ev = msg.get('event')
        if ev == 'client-message':
            args = msg.get('args') or []
            name = args[0] if args else ''
            if name.startswith('vsa-'):
                self.last_client_args = list(args)
                act = name[4:]
                # Lua's mask notifications use hyphens, while the editor
                # action table / keybindings use underscores.
                if act in ('subtitle-mask-on', 'subtitle-mask-off',
                           'subtitle-mask-region'):
                    act = act.replace('-', '_')
                self.pending[act] = self.pending.get(act, 0) + 1
                # Region messages carry data, and later messages in the same
                # batch (mask-on / select-done) overwrite last_client_args.
                # Keep a per-action queue so the editor never reads stale
                # geometry when it processes the queued region action.
                if act in ('subtitle_mask_region', 'ocr-region', 'region-cursor'):
                    self.pending_args.setdefault(act, []).append(list(args))
                return
        if ev == 'file-loaded':
            self.file_loaded = True
        if ev == 'property-change':
            n, d = msg.get('name'), msg.get('data')
            if n == 'track-list':
                self.track_list = d if isinstance(d, list) else ()
            elif n == 'sid':
                self.sid = d
            elif n == 'sub-visibility':
                self.sub_visible = bool(d)
            elif n == 'remaining-ab-loops':
                self.loops_left = d
            elif n == 'pause':
                self.paused = bool(d)
            elif n == 'mute':
                self.mute = bool(d)
                elog.log(f"[音频诊断] mute={self.mute}")
            elif n == 'volume':
                self.audio_volume = d
                elog.log(f"[音频诊断] volume={d!r}")
            elif n == 'aid':
                self.aid = d
                elog.log(f"[音频诊断] aid={d!r}")
            elif n == 'audio-device':
                self.audio_device = d
                elog.log(f"[音频诊断] audio-device={d!r}")
            elif n == 'current-ao':
                self.current_ao = d
                elog.log(f"[音频诊断] current-ao={d!r}")
            elif n == 'audio-out-params':
                self.audio_out_params = d
                elog.log(f"[音频诊断] audio-out-params={d!r}")
            elif n == 'audio-params':
                self.audio_params = d
                elog.log(f"[音频诊断] audio-params={d!r}")
            elif n == 'container-fps':
                try:
                    v = float(d)
                    if v > 0:
                        self.fps = v
                except (TypeError, ValueError):
                    pass
            elif n == 'estimated-vf-fps':
                try:
                    v = float(d)
                    if v > 0:
                        self.vf_fps = v
                except (TypeError, ValueError):
                    pass
            elif n == 'sub-pos':
                try:
                    self.sub_pos = max(0.0, min(100.0, float(d)))
                except (TypeError, ValueError):
                    pass
                if self.on_sub_pos_change:
                    try:
                        self.on_sub_pos_change(self.sub_pos)
                    except Exception:
                        pass
            elif n == 'time-pos':
                b = self.stop_at
                if b != self._stop_armed_for:              # stop_at 换了（新的一次 S/D）：重新等“回到 B 之前”
                    self._stop_armed_for = b
                    self._stop_armed = False
                if b is not None and isinstance(d, (int, float)):
                    if d < b - 0.005:
                        self._stop_armed = True            # 位置已经落回 B 之前（seek 生效了）
                    elif self._stop_armed:
                        # 只有先看到位置在 B 之前，之后越界才算真的播完；
                        # 否则 seek 还没生效时收到的那条旧位置（可能在 B 之后很远）会误触发，
                        # 表现就是按 S/D 时画面闪一下、立刻停在 B。
                        self.stop_at = None
                        self.command("set_property", "pause", True)
                        if self._stop_seek_back:
                            self.command("seek", b, "absolute+exact")
                            self.stopped_at = b
                        else:
                            # 帧级区间：当前帧仍在本字幕内，直接暂停，避免结束 seek 闪字幕。
                            self.stopped_at = d
        super()._on_message(msg)


SUBTITLE_LINE_LIMITS = {
    'en': 70,      # 单行英文上限（半角单位）
    'zh': 40,      # 单行中文上限（20 个全角 = 40 半角）
    'ja': 26,      # 单行日文上限（13 个全角 = 26 半角）
    'mixed': 40,   # 中英混排（半角单位）
}
SUBTITLE_LINE_COMFORT = {'en': 50, 'zh': 30, 'ja': 20, 'mixed': 30}
CUSTOM_MARK_DEFAULTS = (
    {'id': 'fav', 'name': '收藏'},
    {'id': 'important', 'name': '重点'},
)
_ASS_TAG_RE = re.compile(r'\{[^}]*\}')


def _subtitle_limit_metrics(text, limits=None):
    """返回 (count, limit, comfort, kind, display_count)；按单行检查。"""
    limits = dict(SUBTITLE_LINE_LIMITS if limits is None else limits)
    raw = str(text or '')
    # ASS 样式标签不算可见字符；\N 是换行，不把两行长度相加。
    raw = _ASS_TAG_RE.sub('', raw)
    lines = raw.replace('\\N', '\n').replace('\\n', '\n').split('\n')
    kana = sum(1 for ch in raw if '\u3040' <= ch <= '\u30ff')
    han = sum(1 for ch in raw if '\u3400' <= ch <= '\u9fff')
    latin = sum(1 for ch in raw if ('a' <= ch.lower() <= 'z'))
    if kana:
        kind = 'ja'
    elif han and latin and abs(han - latin) <= max(3, (han + latin) // 4):
        kind = 'mixed'
    elif han > latin:
        kind = 'zh'
    else:
        kind = 'en'
    # 所有语言统一换算成半角单位：半角=1，全角/汉字/假名=2。
    counts = [sum(2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1
                  for ch in ln) for ln in lines]
    if kind == 'mixed':
        limit = int(limits.get('mixed', SUBTITLE_LINE_LIMITS['mixed']))
    else:
        limit = int(limits.get(kind, SUBTITLE_LINE_LIMITS[kind]))
    comfort = max(1, int(round(limit * 0.83)))
    count = max(counts) if counts else 0
    return count, limit, comfort, kind, len(raw)


class SubtitleLimitEntry(tk.Entry):
    """带单行字符预警的输入框：黄=接近上限，红=超过上限。"""

    def __init__(self, master, role='primary', on_limit=None, limits=None, **kwargs):
        self.limits = dict(limits or {})
        kwargs.setdefault('bg', '#ffffff')
        kwargs.setdefault('fg', '#111111')
        kwargs.setdefault('relief', 'solid')
        kwargs.setdefault('bd', 1)
        kwargs.setdefault('highlightthickness', 1)
        kwargs.setdefault('highlightbackground', '#c8d4e0')
        kwargs.setdefault('highlightcolor', '#5b8fc9')
        super().__init__(master, **kwargs)
        self.role = role
        self.on_limit = on_limit
        self._last_state = None
        self._last_text = None
        self.bind('<KeyRelease>', lambda _e: self.after_idle(self.refresh_limit), add='+')
        self.bind('<<Paste>>', lambda _e: self.after_idle(self.refresh_limit), add='+')
        self.bind('<<Cut>>', lambda _e: self.after_idle(self.refresh_limit), add='+')
        self.bind('<<Undo>>', lambda _e: self.after_idle(self.refresh_limit), add='+')
        self.after_idle(self.refresh_limit)

    def refresh_limit(self):
        try:
            merged = dict(SUBTITLE_LINE_LIMITS)
            merged.update({k: int(v) for k, v in (self.limits or {}).items()
                           if k in merged and str(v).strip()})
            count, limit, comfort, kind, total = _subtitle_limit_metrics(
                self.get(), limits=merged)
        except Exception:
            return
        if count > limit:
            bg, fg, border, state = '#ffc7c7', '#7a0000', '#c00', 'over'
        elif count > comfort:
            bg, fg, border, state = '#fff3cd', '#7a4b00', '#d39e00', 'warn'
        else:
            bg, fg, border, state = '#ffffff', '#111111', '#c8d4e0', 'ok'
        try:
            self.configure(bg=bg, fg=fg, highlightbackground=border)
        except tk.TclError:
            return
        text = self.get()
        changed = text != self._last_text
        self._last_text = text
        if state != self._last_state or changed:
            self._last_state = state
            if callable(self.on_limit):
                try:
                    self.on_limit(state, count, limit, comfort, kind)
                except Exception:
                    pass
        return state


def _setup_flat_buttons(widget):
    """只为顶部工具栏定义扁平按钮样式 FlatBar.TButton / FlatBar.TCheckbutton。

    其余按钮（查找条、弹窗等）继续使用 vista 默认立体样式。
    Windows vista 主题下 Button.button 是原生视觉元素且无可配置项，单靠
    configure(..., relief='flat') 去不掉立体边框；这里从 clam 克隆
    Button.border 并重排专用样式的布局，悬停时使用 Windows 蓝色高亮 + 白字。
    """
    try:
        style = ttk.Style(widget)
        el = 'VsaFlat.Button.border'
        if el not in style.element_names():
            style.element_create(el, 'from', 'clam', 'Button.border')
        style.layout('FlatBar.TButton', [
            (el, {'sticky': 'nswe', 'border': '1', 'children': [
                ('Button.focus', {'sticky': 'nswe', 'children': [
                    ('Button.padding', {'sticky': 'nswe', 'children': [
                        ('Button.label', {'sticky': 'nswe'})]})]})]})])

        hover = '#0078d7'
        pressed = '#005a9e'
        style.configure('FlatBar.TButton', background='SystemButtonFace',
                        foreground='SystemWindowText', relief='flat',
                        borderwidth=0, focusthickness=0)
        style.map('FlatBar.TButton',
                  background=[('disabled', 'SystemButtonFace'),
                              ('pressed', pressed), ('active', hover)],
                  foreground=[('disabled', 'SystemGrayText'),
                              ('pressed', '#ffffff'), ('active', '#ffffff')],
                  relief=[('active', 'flat'), ('pressed', 'flat'),
                          ('disabled', 'flat')],
                  borderwidth=[('active', 0), ('pressed', 0),
                               ('disabled', 0)])
        style.configure('FlatBar.TCheckbutton', background='SystemButtonFace',
                        foreground='SystemWindowText')
        style.map('FlatBar.TCheckbutton',
                  background=[('disabled', 'SystemButtonFace'),
                              ('pressed', pressed), ('active', hover)],
                  foreground=[('disabled', 'SystemGrayText'),
                              ('pressed', '#ffffff'), ('active', '#ffffff')])
    except (tk.TclError, ValueError):
        pass


class SubtitleEditorWindow:
    def __init__(self, parent, volume: int = 80, project_ctx=None, on_closed=None,
                 on_project_created=None, show_library: bool = True):
        elog.start()
        elog.log(f"编辑器启动 volume={volume}")
        self.parent = parent
        self._on_closed = on_closed
        self._on_project_created = on_project_created
        self._show_library = bool(show_library)
        self.volume = volume
        self.video_path = ''
        self.srt_path = ''
        self.encoding = 'utf-8-sig'
        self.newline = '\n'
        self.entries = []
        self._only_unmastered = False
        self._learned_filter = 'all'       # all / learned / unmastered
        self._mark_filter_ids = set()       # 自定义标记筛选，多选
        self._mark_filter_mode = 'any'      # any / all
        self._mark_filter_dlg = None        # 防止重复打开筛选窗口
        self._mark_manager_dlg = None       # 防止重复打开管理窗口
        self._custom_marks = []             # [{'id','name'}]
        self._learned_store_path = None
        self.dirty = False
        self._unsaved_source = False
        self.project_dirty = False       # 项目模式：有改动尚未同步回主程序
        self.project_id = None
        self.project_name = ''
        self.project_srt_path = ''
        # “存为项目”：后台导入 + 队列回调，不能让 worker 直接碰 Tk
        self._save_project_busy = False
        self._save_project_queue = queue.Queue()
        self._save_project_pump_job = None
        self._save_project_processor = None
        self._save_project_name = ''
        self._project_baseline = {}
        self._project_fp = ''
        self._project_cb = None
        self.envelope = None
        self.engine = None
        self._playback_speed = 1.0          # 当前播放速度
        self._speed_fast = 2.0              # Z 在 1.0× 时要恢复到的“上次加速速度”
        self._closed = False
        self._closing_to_library = False
        self._settings_dlg = None
        self._help_dlg = None
        self._lookup_dlg = None
        self._lookup_text = None
        self._web_ai_window = None
        self._asr_job = None
        self._hardsub_ocr_job = None
        self._hardsub_ocr_selecting = False
        self._hardsub_ocr_tick_after = None
        self._hardsub_ocr_result_dialog = None
        self._subtitle_mask_selecting = False
        self._embedded_mpv_hwnd_cache = None
        self._web_ai_last_text = None
        self._lookup_rows = None           # 查词窗口当前对应的字幕行
        self._last_auto_copy_rows = None
        self._lookup_manual_selection = False  # 暂停后用户是否主动点过行/波形
        self._lookup_last_play_row = -1        # 最近一次淡黄色播放行（暂停在空隙/B点时保留）
        self._lookup_save_job = None       # 查词窗口位置/大小保存防抖
        self._overlap_pairs = []            # 已提交字幕的相邻时间重叠
        self._overlap_rows = set()
        self._overlap_dialog = None
        self._overlap_refresh_job = None
        self._replace_dialog = None
        self._shadowing_dialog = None
        self._shadowing_follow_job = None
        self._shadowing_follow_pending = None
        self._overlap_pair_sig = None
        self._lookup_result_text = None
        self._lookup_result_label = None
        self._lookup_paned = None
        self._lookup_pane_job = None
        self._lookup_pane_jobs = []
        self._lookup_dict = None
        self._lookup_dict_info = {}
        self._lookup_cache = {}
        self._lookup_hover_after = None
        self._lookup_hover_key = None
        self._hover_pause_active = False
        self._hover_pause_was_playing = False
        self._web_lookup_host = None
        self._web_lookup_unavailable = False
        self._embedded_web = None
        self._embedded_dlg = None
        self._embedded_server = None
        self._embedded_frame = None
        self._embedded_loading = None
        self._embedded_geom_job = None
        self._ai_settings_job = None
        self._embedded_fit_job = None
        self._embedded_ready = False
        self._web_lookup_geometry_path = settings_path('lookup_web_window.json')
        self._web_lookup_copy_job = None
        self._web_lookup_prewarm_job = None
        self._prewarm_web = None
        self._prewarm_web_ready = threading.Event()
        self._prewarm_web_started = False
        self._web_loading_dlg = None
        self._web_loading_job = None
        self._web_loading_started = 0.0
        self._anki_proc = None             # 导到 Anki 的后台进程
        self._anki_status_job = None
        self._anki_run_dir = None
        self._anki_batch_path = None
        self._anki_log_path = None
        self._anki_total = 0
        self._anki_last_stage = None
        self._anki_started = 0.0
        self._export_job = None             # 导出片段的后台任务
        self._export_poll_job = None
        self._pending_rule_export = None    # 导出完成后映射人工注音规则
        self._export_queue = queue.Queue()
        self._export_meta = None
        self._export_progress_done = 0
        self._export_progress_total = 0
        self._export_phase = 0
        self._export_phases = 0
        self._export_phase_name = ''
        self._export_started = 0.0
        self._export_tick_job = None
        self._export_cancelling = False
        self._asr_busy = False                 # 语音识别后台任务
        self._asr_queue = queue.Queue()
        self._asr_poll_job = None
        self._asr_batch_cancel = threading.Event()
        self._asr_batch_total = 0
        self._asr_batch_success = 0
        self._asr_batch_fail = 0
        self._asr_batch_mode = False
        self._asr_batch_alerted = False
        self._asr_batch_stop_reason = ''
        self._asr_preview_closed_by_user = False
        self._asr_preview_win = None           # 置顶时复用的识别结果窗口
        self._asr_preview_text = None
        self._asr_preview_row = -1
        self._asr_results = {}                 # F8/F9 用：{(start, end): 识别原值}，随识别窗口重置而清空
        self._asr_marks = {}                   # {(start, end): (开头 mark, 结尾 mark)}：跟着识别窗口里的文字走
        self._asr_snap_job = None
        self._asr_snap_poll_job = None
        self._asr_snap_log_at = 0.0
        self._asr_move_key = None
        self._asr_move_at = 0.0
        self._asr_snap_latch = set()
        self._asr_last_xy = None
        self._asr_hook_hwnd = None
        self._asr_hook_old = None
        self._asr_hook_cb = None
        self._asr_hook_frame = (0, 0, 0, 0)
        self._asr_live_job = None
        self._asr_live_started = 0.0
        self._asr_live_batch = False
        self._task_status_after = None
        self._task_cancel_cb = None
        self._anki_stage = None
        self._poll_id = None
        self._last_row = -1
        self._line_note_overlay_row = None
        self._line_note_overlay_text = ''
        self._last_line_note_text = ''
        self._hl_hold = 0.0                 # 此时刻之前，轮询不用 mpv 的（滞后的）位置更新“播放”高亮
        self._seek_guard = None             # seek 保护窗口：(目标秒, 截止时刻)；窗口内 mpv 报的旧位置不画
        self._jump_land_pending = None      # 跳转后待观察的落点：(起始时刻, 目标秒, 行号, 行 start)；只用于 [跳转落点] 日志
        self._undo = []                 # 快照栈：[(entries 深拷贝, 说明)]
        self._redo = []
        self._ruby_undo = []
        self._ruby_redo = []
        self._undo_kinds = []
        self._redo_kinds = []
        self._prefs = prefs.load()
        # 上次已落盘的快照：保存时只把相对快照有变化的键合并进磁盘，避免
        # 另一个编辑器实例/窗口刚保存的窗口几何被本实例的旧快照整份覆盖。
        self._prefs_saved = dict(self._prefs)
        self._init_custom_marks()
        self._learned_filter = self._pref_learned_filter()
        self._only_unmastered = (self._learned_filter == 'unmastered')
        self._mark_filter_ids = self._pref_mark_filter_ids()
        self._mark_filter_mode = self._pref_mark_filter_mode()
        try:
            # 旧版中文/日文上限是“全角字符数”，这里提前迁移成半角单位，
            # 避免设置页先读到旧值又把旧值写回去。
            self.subtitle_line_limits()
        except Exception:
            pass
        self._video_progress_path = settings_path('editor_video_progress.json')
        self._video_progress = self._read_video_progress()
        self._progress_save_at = 0.0
        self._progress_was_paused = None
        try:
            _stale = app_temp.sweep_inactive()
            if _stale:
                elog.log(f"清理上次中断的导出临时目录 {_stale} 个")
        except Exception:
            pass
        self.interval_mode = bool(self._prefs.get('frame_interval_mode', False))
        self._interval_pending = None      # 帧级区间正在等 B：{'i','a'}
        self._interval_active_row = None   # 当前激活区间所在行
        # 学习笔记已并入右侧标签（书签列表 / 笔记两个子页），不再有独立弹窗。
        self.note_dock_tab = None
        self._bookmark_tree = None
        self._bookmark_refreshing = False
        self._bookmark_note_text = None
        self._bookmark_tab_var = None
        self._bookmark_list_tab = None
        self._bookmark_note_tab = None
        self._bookmark_action_bar = None
        self._bookmark_actions = None
        self._bookmark_note_actions = None
        self._bookmark_note_widgets = []
        self._bookmark_ts_primary_var = None
        self._bookmark_ts_secondary_var = None
        self._bookmark_note_status = None
        self._bookmark_edit_idx = -1
        self._bookmark_note_after = None
        self._bookmark_note_loading = False
        self._bookmark_note_dirty = False
        self._bookmark_note_scope = ''     # 笔记文本框当前对应的视频/项目范围
        try:
            self._timeline_saved_height = max(
                DEFAULT_TL_HEIGHT, int(self._prefs.get('timeline_height', DEFAULT_TL_HEIGHT)))
        except (TypeError, ValueError):
            self._timeline_saved_height = DEFAULT_TL_HEIGHT
        # 空编辑器默认折叠波形；加载媒体后自动展开。这里不写入 timeline_hidden 偏好。
        self._timeline_auto_hidden = False
        self._wave_edit_index = None
        self._wave_edit_base = None
        # 双击/菜单打开当前句文字编辑时，记录进入前的播放状态；
        # 编辑期间暂停，Enter/Esc 后只在原本播放时恢复。
        self._wave_edit_session_active = False
        self._wave_edit_was_playing = False
        self._wave_edit_paused_by_us = False
        self._wave_edit_pause_hold = False
        self.keymap = KeyMap(self._prefs.get('keymap'))     # 播放类快捷键（可自定义）
        # 旧版本默认的 Ctrl+Shift+F 已改成 Ctrl+Shift+L；如果偏好里
        # 还存着旧默认值，这里自动迁移一次，否则 Tk 会继续用旧键。
        if self.keymap.spec('follow_loop') == 'Control-Shift-f':
            self.keymap.set('follow_loop', 'Control-Shift-l')
            try:
                self.set_pref('keymap', self.keymap.to_dict())
            except Exception:
                self._prefs['keymap'] = self.keymap.to_dict()
            elog.log("[快捷键] migrate follow_loop Control-Shift-f -> Control-Shift-l")
        # v2：区间音频默认 Q -> W，整句音频 W -> Q；只迁移旧默认值 q，保留用户自定义键。
        try:
            _km_ver = int(self._prefs.get('keymap_version', 0) or 0)
        except (TypeError, ValueError):
            _km_ver = 0
        if _km_ver < 2:
            if self.keymap.spec('play_interval_audio') == 'q':
                self.keymap.set('play_interval_audio', 'w')
            self._prefs['keymap_version'] = 2
            try:
                self._prefs['keymap'] = self.keymap.to_dict()
            except Exception:
                pass
            elog.log("[快捷键] migrate keymap v2: 区间音频 Q -> W，整句音频 W -> Q")
        self._prefs_after = None
        mode = self._prefs.get('sub_mode', 'both')
        self.sub_mode = mode if mode in dict(SUB_MODES) else 'both'
        _valid_cols = {c[0] for c in COLUMNS}
        if 'table_hidden_cols' in self._prefs:
            _raw_hidden = self._prefs.get('table_hidden_cols', [])
        else:
            _raw_hidden = DEFAULT_HIDDEN_COLS
        if not isinstance(_raw_hidden, (list, tuple, set)):
            _raw_hidden = []
        self._hidden_cols = {str(c) for c in _raw_hidden if str(c) in _valid_cols}
        self._sub_dir = None            # 本次会话的字幕临时目录
        self._sub_after = None
        self._sub_write_seq = 0
        self._sub_sync_log_at = 0.0
        self._sub_mode_set_at = 0.0
        self._f6_audio = None          # F6 音频专用 mpv
        self._f6_a = 0.0
        self._f6_b = 0.0
        self._f6_line = -1
        self._f6_started = False
        self._f6_started_at = 0.0
        self._f6_hold = False
        self._f6_label = 'F6 整句音频'
        self._f6_create_started = 0.0
        self._f6_retire = []             # 已发 quit、仍在后台退出的音频 mpv
        self._sub_loaded_for = None     # 当前 mpv 里加载的是哪个视频的字幕轨
        self._ruby_ass_path = ''
        self._ruby_key = ''
        self._ruby_generating = False
        self._ruby_queue = queue.Queue()
        self._ruby_poll_after = None
        self._ruby_review_pending = False
        self._ruby_ai_explicit = False
        self._ruby_ai_cfg = None
        self._ruby_ai_report = ''
        self._ruby_ai_session_marked = set()
        self._ruby_review_focus = None
        self._ruby_export_pending = False
        self._ruby_save_pending = False
        self._ruby_rows = []
        self._ruby_overrides_snapshot = []
        self._ruby_override_queue = queue.Queue()
        self._ruby_override_poll = None
        self._ruby_dialog = None
        self._autosave = AutoSaveManager()
        self._autosave_after = None
        self._autosave_restoring = False
        self._clean_old_sub_dirs()

        self.win = tk.Toplevel(parent)
        self.win.withdraw()
        set_window_icon(self.win)
        saved_geometry = self._prefs.get("window", DEFAULT_WINDOW_GEOMETRY)
        try:
            from ui.dpi import scale_px
            m = re.match(r'^(\d+)x(\d+)', str(saved_geometry or ''))
            if m:
                saved_geometry = (f"{scale_px(int(m.group(1)))}x"
                                  f"{scale_px(int(m.group(2)))}")
        except Exception:
            pass
        self.win.geometry(saved_geometry)
        try:
            from ui.dpi import scale_px
            self.win.minsize(scale_px(800), scale_px(480))
        except Exception:
            self.win.minsize(800, 480)
        self.win.resizable(True, True)
        self._display_cols = [c[0] for c in COLUMNS]
        self._build_ui()
        self._apply_column_visibility()
        self._update_title()
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        # 固定按键（不参与自定义）：保存 / 撤销 / 提交 / 放弃 / 删除 / 拆分 / 合并
        for seqs, fn in (
                (('<Control-s>', '<Control-S>'), self._on_ctrl_s),
                (('<Control-Shift-s>', '<Control-Shift-S>'), self._on_ctrl_shift_s),
                (('<Control-z>', '<Control-Z>'), self._on_ctrl_z),
                (('<Control-y>', '<Control-Y>', '<Control-Shift-z>', '<Control-Shift-Z>'), self._on_ctrl_y),
                (('<g>', '<G>'), self._on_key_g),
                (('<n>', '<N>'), self._on_key_n),
                (('<Escape>',), self._on_key_esc)):
            for seq in seqs:
                self.win.bind(seq, fn)
        self.win.bind('<Alt-Up>', lambda e: self._on_ass_offset_key(e, 10))
        self.win.bind('<Alt-Down>', lambda e: self._on_ass_offset_key(e, -10))
        self.win.bind('<Alt-minus>', lambda e: self._on_srt_font_key(e, -2))
        self.win.bind('<Alt-equal>', lambda e: self._on_srt_font_key(e, 2))
        try:
            self.win.bind('<Alt-plus>', lambda e: self._on_srt_font_key(e, 2))
        except tk.TclError:
            pass
        self.win.bind('<Delete>', self._on_delete_key)
        self.win.bind('<Shift-Return>', self.split_dialog)
        self.win.bind('<Shift-KP_Enter>', self.split_dialog)
        self.win.bind('<Control-Shift-Up>', lambda e: self.merge_line(-1))
        self.win.bind('<Control-Shift-Down>', lambda e: self.merge_line(1))
        self.win.bind('<F8>', self._on_asr_overwrite)
        self.win.bind('<F9>', self._on_asr_append)
        for _seq in ('<KeyPress-r>', '<KeyPress-R>'):
            self.win.bind(_seq, self._on_region_selection_reset_key, add='+')
        self.win.bind('<Control-Return>', self._send_web_ai_app)
        self.win.bind('<Control-Shift-Return>', lambda e: self._send_web_ai_app(e, True))
        # Right-panel tab shortcuts, matching the newer interface's Ctrl+1/2.
        for _seq, _tab in (('<Control-Key-1>', 'list'), ('<Control-Key-2>', 'lookup'),
                           ('<Control-Key-3>', 'webai')):
            for _widget in (self.win, self.tree, self.timeline.canvas):
                try:
                    _widget.bind(
                        _seq,
                        lambda _e, _t=_tab: self._on_right_tab_shortcut(_t),
                        add='+')
                except tk.TclError:
                    pass
        for _m_widget in (self.win, self.tree, self.timeline.canvas):
            for _l_seq in ('<KeyPress-l>', '<KeyPress-L>'):
                try:
                    _m_widget.bind(_l_seq, self._toggle_frame_loop_key, add='+')
                except tk.TclError:
                    pass
        self.win.bind('<Control-Shift-KP_Enter>', lambda e: self._send_web_ai_app(e, True))
        # 查词助手标签快捷键：页面内快捷键只在 WebView 获得焦点时生效；
        # 这里补充 Tk 绑定，使焦点在字幕编辑器时也能切换词典/AI。
        for _seq in ('<Control-Tab>', '<Control-Key-Tab>'):
            try:
                self.win.bind_all(_seq, self._on_lookup_tab_shortcut, add='+')
            except tk.TclError:
                pass
            # 直接绑到 Toplevel/Treeview/波形 Canvas，避免控件类绑定先消费按键。
            for _widget in (self.win, self.tree, self.timeline.canvas):
                try:
                    _widget.bind(_seq, self._on_lookup_tab_shortcut, add='+')
                except tk.TclError:
                    pass
        self._bind_custom_keys()        # 播放类：按 keymap 绑定（默认值和原来硬编码一致）
        self._dnd_ready = False
        self._setup_file_drop()
        self._cell_edit = None          # 正在编辑的单元格: (控件, 行号, 列id)
        self._last_pos = 0.0
        self._progress_restore_pos = None       # 正在恢复的进度位置
        self._progress_restore_until = 0.0      # 恢复 seek 完成前不覆盖记录
        self._warned_dead = False
        self.loop_on = False
        self._loop_line = -1            # mpv 的 A-B 循环当前设在哪一行（-1 = 没有）
        self._loop_hold_row = None      # 循环 B 点暂时固定高亮的行
        self._loop_range_set = None     # 当前已发给 mpv 的 (a, b, 回跳次数)，避免重复发送
        self._loop_pass = 1             # 当前这一行循环到第几遍（状态栏动态提示）
        self._loop_last_pos = None      # 无限循环时靠位置回跳数遍数
        self._handoff_until = 0.0       # 交接后的短暂冷却，防止同一次越界被重复处理
        self._end_paused = False        # 已在句尾暂停：轮询不再接管，直到按空格 / 切句 / 关闭循环
        self._once = None               # S / D 的“一遍播放”进行中：{'a','b','line'}
        self._once_wait = False         # 一遍播完、循环关着：停在 B 点等待，空格继续，S / D 再播
        self._once_line = -1            # 最近一次一遍播放的行号（停在 B 点等待时 S / D 以它为目标）
        self._loop_suspended = None     # 试听临时挂起循环：{'line','pass','total','a','b'}
        self._loop_suspend_carry = None # 连续试听期间保留的循环计数快照
        self._handback = None           # 播完恢复循环后，等 mpv 上报的位置回到句内再交还激活块：{'line','a','b','deadline'}
        self._preview = None            # 右键“播放选中行”：{'rows','segs','idx','pass','n'}，独立于 S/D 和循环
        self._follow_ab = None          # 跟读且不逐遍停顿时，用 mpv 原生 A-B 循环
        self._follow_retarget_at = 0.0  # 跟读循环点击重定向后，屏蔽随后的程序化选中
        self._preview_sub_hidden = False
        self._preview_sub_until = 0.0   # 预览首帧 seek 期间临时隐藏字幕，等位置到 A 再显示，防止旧字幕闪一下
        self._preview_sub_restore_until = 0.0
        self._gap_after = None          # 行间停顿的定时器
        self._gap_tick = None           # 行间停顿的倒计时刷新
        self._gap_until = 0.0
        self._gap_done = None
        self._gap_prefix = ''
        self._audio_only = False        # “隐藏播放器”：关闭视频轨并隐藏窗口，只听声音（不记住）
        self._wheel_pause_until = 0.0   # 字幕表滚轮暂停自动居中（和主程序一致：5 秒）
        self._columns_manual = bool(self._prefs.get('columns_manual', 'columns' in self._prefs))
        self._text_needs = None         # 原文/译文列显示完整所需最小宽缓存（内容变化时清空）
        self._text_measure_cache = {}   # 文本 -> 估算像素宽，避免重复累加字符宽
        self._text_char_widths = {}     # 单个字符 -> 像素宽（估算用，按字体缓存）
        self._text_measure_font = None
        self._fit_prop = None           # 最近一次自动铺满的比例分配值（不含按文本撑宽的部分）
        self._pending_open = None       # 等 mpv 报告 file-loaded 后再做: {'seek': 秒}
        self._place_window()
        self.win.deiconify()
        if bool(self._prefs.get('window_maximized', False)):
            try:
                self.win.state('zoomed')
            except tk.TclError:
                pass
        self._poll_id = self.win.after(POLL_MS, self._poll)
        self._web_lookup_prewarm_job = None
        try:
            yomitan_dict.prewarm_indexes_async()
        except Exception:
            pass
        # Match the old version: warm WebView2 after the editor window appears
        # so the first Enter into the lookup tab does not block on startup.
        try:
            self._web_lookup_prewarm_job = self.win.after(
                600, self._prewarm_web_lookup)
        except tk.TclError:
            self._web_lookup_prewarm_job = None
        if project_ctx:
            # 先把窗口、工具栏和空表头画出来，再同步加载项目；
            # 1784 行时 load_project_context 会阻塞几秒，不能让首帧也等它。
            self._say("正在载入项目…")
            try:
                self.win.update_idletasks()
            except tk.TclError:
                pass
            self.win.after(
                20, lambda ctx=project_ctx: self._load_project_context_deferred(ctx))

    # ---------- 界面 ----------
    def _place_window(self):
        """第一次居中于主界面；之后用上次关闭时记录的位置（位置已不在屏幕内则回到居中）

        与旧版一致：已经记录过的窗口位置和大小原样恢复，不再按当前屏幕夹取。
        否则窗口只要贴近屏幕边缘或铺得比较大，每次重开都会被挪位置或缩小。
        """
        self.win.update_idletasks()
        # Old default; geometry is stored in logical pixels and scaled once.
        w, h = DEFAULT_WINDOW_SIZE
        saved_size = False
        try:
            g = self._prefs.get("window", "") or DEFAULT_WINDOW_GEOMETRY
            size = str(g).split('+')[0]
            if 'x' in size:
                w, h = (int(v) for v in size.split('x'))
                saved_size = bool(self._prefs.get("window"))
        except Exception:
            w, h = DEFAULT_WINDOW_SIZE
        sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        try:
            from ui.dpi import scale_px
            w, h = scale_px(w), scale_px(h)
            if not saved_size:
                from ui.dpi import fit_window_size
                w, h = fit_window_size(self.win, w, h)
            try:
                self.win.minsize(
                    min(scale_px(800), max(320, sw - 40)),
                    min(scale_px(480), max(240, sh - 100)))
            except tk.TclError:
                pass
        except Exception:
            pass
        pos = self._prefs.get("window_pos")
        x = y = None
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            try:
                from ui.dpi import scale_coord
                px, py = scale_coord(int(pos[0])), scale_coord(int(pos[1]))
            except Exception:
                px, py = int(pos[0]), int(pos[1])
            try:
                from ui.dpi import geometry_visible
                visible = geometry_visible(self.win, px, py, w, h)
            except Exception:
                visible = (px + 120 > 0 and px < sw - 120
                           and py + 40 > 0 and py < sh - 80)
            if visible:     # 只要仍在任一显示器内就原样恢复（含负坐标副屏）
                x, y = px, py
        if x is None:
            try:
                self.parent.update_idletasks()
                if not self.parent.winfo_viewable():
                    raise RuntimeError("parent window hidden")
                pw, ph = self.parent.winfo_width(), self.parent.winfo_height()
                px0, py0 = self.parent.winfo_rootx(), self.parent.winfo_rooty()
                x, y = px0 + (pw - w) // 2, py0 + (ph - h) // 2
            except Exception:
                x, y = (sw - w) // 2, (sh - h) // 2
            x = max(0, min(int(x), max(0, sw - w)))
            y = max(0, min(int(y), max(0, sh - h - 40)))
        self.win.geometry(f"{w}x{h}+{int(x)}+{int(y)}")

    def _build_ui(self):
        _setup_flat_buttons(self.win)
        # 表头统一用 9pt 粗体：默认 TkHeadingFont 是 normal，先显式定死，
        # 避免设置窗口全局改 Treeview.Heading 后，这里看起来“过几秒才变粗”。
        try:
            ttk.Style(self.win).configure(
                'Treeview.Heading', font=('Microsoft YaHei UI', 9, 'bold'))
            from ui.dpi import scale_px
            ttk.Style(self.win).configure('Treeview', rowheight=scale_px(26))
        except tk.TclError:
            pass
        bar = ttk.Frame(self.win)
        bar.pack(fill=tk.X, padx=6, pady=(6, 3))
        self._toolbar = bar
        self.btn_file = ttk.Button(bar, text="文件", style='FlatBar.TButton',
                                   command=self._show_file_menu)
        self.btn_file.pack(side=tk.LEFT, padx=(0, 4))
        if self._show_library:
            self.btn_library = ttk.Button(
                bar, text="项目库", style='FlatBar.TButton',
                command=lambda: self.close(True))
            self.btn_library.pack(side=tk.LEFT, padx=(0, 4))
        self.btn_find = ttk.Button(bar, text="编辑", style='FlatBar.TButton',
                                   command=self._toggle_find_bar)
        self.btn_find.pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(bar, text="设置", style='FlatBar.TButton',
                   command=self.show_settings).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(bar, text="帮助", style='FlatBar.TButton',
                   command=self.show_help).pack(side=tk.LEFT, padx=(0, 4))
        self.learned_filter_var = tk.BooleanVar(
            master=self.win, value=(self._learned_filter == 'unmastered'))
        self.learned_filter_btn = ttk.Checkbutton(
            bar, text="只看未掌握", variable=self.learned_filter_var,
            style='FlatBar.TCheckbutton',
            command=self._toggle_learned_filter)
        self.learned_filter_btn.pack(side=tk.RIGHT, padx=(8, 0))
        self.btn_mark = ttk.Button(bar, text="标记 ▾", style='FlatBar.TButton',
                                   command=lambda: self._show_mark_menu(self.btn_mark))
        self.btn_mark.pack(side=tk.RIGHT, padx=(8, 0))
        self.btn_mark_filter = ttk.Button(bar, text="筛选 ▾", style='FlatBar.TButton',
                                          command=self._open_mark_filter)
        self.btn_mark_filter.pack(side=tk.RIGHT, padx=(8, 0))
        self._toolbar_layout_job = None
        self._toolbar_compact = False
        bar.bind('<Configure>', self._schedule_toolbar_compact, add='+')
        self._update_mark_filter_button()

        self._build_find_bar()

        # 先占住底部状态栏的高度，再让 PanedWindow 扩展；否则窗口/全屏高度紧张时，
        # 后 pack 的状态栏会被上下两块挤掉几像素，中文字底部看起来被裁掉。
        status_bar = ttk.Frame(self.win)
        status_bar.pack(side=tk.BOTTOM, fill=tk.X, padx=8, pady=(2, 6))
        status_bar.columnconfigure(0, weight=1)
        self.status = ttk.Label(
            status_bar,
            text="请打开视频和字幕（可直接拖入）。编辑后：文件 → 保存字幕。",
            anchor='w')
        self.status.grid(row=0, column=0, sticky='ew')
        self.learning_stats = None
        self._stats_language_ready = False
        self._stats_language = ''
        self._learning_stats_label = None
        self._stats_tick_after = None
        self._stats_dialog = None
        try:
            self.learning_stats = LearningStats(
                idle_minutes=self.learning_idle_minutes_pref())
        except Exception:
            self.learning_stats = None
        self._learning_stats_label = ttk.Label(
            status_bar, text='● 今日 0秒 · 本次 00:00', foreground='#1a4d8f',
            cursor='hand2', anchor='e')
        self._learning_stats_label.grid(row=0, column=1, sticky='e', padx=(10, 0))
        self._learning_stats_label.bind('<Button-1>', lambda e: self.open_learning_stats())
        # 导出进度单独放右侧：_say 会被播放/编辑提示覆盖，不能共用左边这一格
        self.overlap_status_label = ttk.Label(
            status_bar, text="", foreground='#b00020', cursor='hand2', anchor='e')
        self.overlap_status_label.grid(row=0, column=2, sticky='e', padx=(10, 0))
        self.overlap_status_label.bind('<Button-1>', lambda _e: self.show_overlap_window())
        self.limit_count_label = ttk.Label(
            status_bar, text="", foreground='#666666', anchor='e')
        self.limit_count_label.grid(row=0, column=3, sticky='e', padx=(10, 0))
        self.ruler_status_label = ttk.Label(
            status_bar, text="", foreground='#666666', anchor='e')
        self.ruler_status_label.grid(row=0, column=4, sticky='e', padx=(10, 0))
        self.task_box = ttk.Frame(status_bar)
        self.task_box.grid(row=0, column=5, sticky='e', padx=(12, 0))
        self.task_status = ttk.Label(self.task_box, text="", anchor='e')
        self.task_status.pack(side=tk.LEFT)
        # 用和状态栏文字同字号的标签代替按钮：不增加状态栏高度，导出时不挤压波形区
        self.task_cancel_label = ttk.Label(self.task_box, text="取消", cursor='hand2',
                                           foreground='#1a4d8f')
        self.task_cancel_label.pack(side=tk.LEFT, padx=(8, 0))
        self.task_cancel_label.bind('<Button-1>', lambda e: self._on_task_cancel())
        self.task_box.grid_remove()
        for _seq in ('<KeyPress>', '<ButtonPress>', '<MouseWheel>'):
            self.win.bind(_seq, self._learning_activity, add='+')
        self._stats_tick_after = self.win.after(1000, self._learning_tick)
        panes = ttk.PanedWindow(self.win, orient=tk.VERTICAL)
        panes.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=6, pady=3)

        # Layout A: embedded video on the left, subtitle table on the right.
        # The embedded mpv child window is attached to self.video_frame.
        workspace = ttk.PanedWindow(panes, orient=tk.HORIZONTAL)
        self.workspace = workspace
        self.video_wrap = tk.Frame(workspace, bg=PLAYER_BACKDROP, highlightthickness=0)
        self.video_stage = tk.Frame(self.video_wrap, bg='#000000', highlightthickness=0)
        self.video_stage.pack(fill=tk.BOTH, expand=True)
        # 视频画面铺满整个视频区；进度条作为透明覆盖层浮在画面底部，
        # 底色用色键透出视频，视觉上只剩滚条和时间文字。
        self.video_frame = tk.Frame(self.video_stage, bg='#000000', highlightthickness=0)
        self.video_frame.pack(fill=tk.BOTH, expand=True)
        self.video_progress = PlayerProgressBar(
            self.video_stage, on_seek=self._on_video_progress_seek)
        self.video_progress.place(relx=0, rely=1.0, anchor='sw', relwidth=1.0)
        try:
            self.video_progress.lift()
        except tk.TclError:
            pass
        # 进度条平时收起（只看到干净的视频画面），鼠标靠近视频底部热区或
        # 在滚条上活动时显示，离开后延迟隐藏。
        self._progress_hide_after_id = None
        self.video_progress.on_activity = self._reveal_progress
        self.video_progress.on_leave_strip = self._schedule_progress_hide
        # Windows mpv is an output-only child when embedded; the Tk host gets
        # the mouse. Forward pointer events only while a region-selection mode
        # is active so the Lua selectors keep working in the embedded player;
        # otherwise a plain left click toggles play/pause. 指针落在底部进度条
        # 条带内（透明区域会穿透到 video_frame）时转交进度条处理。
        self._video_click_press = None
        for _seq, _callback in (
                ('<Motion>', self._on_video_selection_motion),
                ('<Leave>', self._on_video_leave),
                ('<ButtonPress-1>', self._on_video_selection_press),
                ('<ButtonRelease-1>', self._on_video_selection_release)):
            try:
                self.video_frame.bind(_seq, _callback, add='+')
            except tk.TclError:
                pass

        # P 隐藏播放器时露出的背景层（纯色 / 内置壁纸 / 自定义图片）。
        # 只在播放器隐藏时 place 出来；播放器显示时收起，避免盖住嵌入的视频窗口。
        self.video_backdrop = VideoBackdrop(
            self.video_wrap, on_error=self._on_video_backdrop_error,
            max_height=self._video_backdrop_max_height)
        # 背景层常驻并压在 video_stage 下面：播放器显示时被视频层盖住，
        # 按 P 隐藏视频层时直接露出已经画好的背景，不需要先铺层、等绘制，
        # 也就不会在切换瞬间闪黑或底部露底。
        self.video_backdrop.place(relx=0, rely=0, relwidth=1, relheight=1)
        self._lower_video_backdrop()
        try:
            # 窗口首次映射时 Tk 会按创建顺序重排子窗口，映射后再压一次。
            self.video_wrap.bind(
                '<Map>', lambda _e: self._lower_video_backdrop(), add='+')
            self.win.after_idle(self._lower_video_backdrop)
        except tk.TclError:
            pass

        side = ttk.Frame(workspace)
        self.side_pane = side
        # The whole right side is one tabbed panel, like the newer UI:
        # subtitle list / lookup assistant / web AI. Lookup or web AI covers
        # the full right panel instead of squeezing a lower dock.
        self.lookup_dock_tabs = ttk.Notebook(side)
        self.lookup_dock_tabs.pack(fill=tk.BOTH, expand=True)
        self._list_dock_tab = ttk.Frame(self.lookup_dock_tabs)
        self.lookup_dock_tabs.add(self._list_dock_tab, text="字幕列表")
        top = ttk.Frame(self._list_dock_tab)
        top.pack(fill=tk.BOTH, expand=True)
        # 原文/译文列会按最长文本撑宽：不能让它把“请求宽度”传给右侧面板，
        # 否则列一宽，分隔条和右侧面板宽度会被挤动（只剩 1px 请求，实际由 pack 撑满）。
        try:
            top.configure(width=1, height=1)
            top.pack_propagate(False)
        except tk.TclError:
            pass
        self.tree = ttk.Treeview(top, columns=[c[0] for c in COLUMNS], show='headings', selectmode='extended')
        try:
            from ui import subtitle_font
            subtitle_font.apply_to_tree(self.tree)
        except Exception:
            pass
        for cid, title, w, center, _ed in COLUMNS:
            self.tree.heading(cid, text=title)
            w = int(self._prefs.get('columns', {}).get(cid, w))
            try:
                from ui.dpi import scale_px
                w = scale_px(w)
            except Exception:
                pass
            self.tree.column(cid, width=w, anchor=tk.CENTER if center else tk.W, stretch=False)
        # 先 pack 竖向滚动条、再 pack Treeview：Treeview 的请求宽度 = 各列宽之和，
        # 列拉得太宽时它会把后 pack 的滚动条挤出窗口（看起来被挡住 / 消失）。
        vsb = _SlimScrollbar(top, command=self.tree.yview, orient=tk.VERTICAL)
        hsb = _SlimScrollbar(top, command=self.tree.xview, orient=tk.HORIZONTAL)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        hsb.pack(side=tk.BOTTOM, fill=tk.X)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.tree_vsb = vsb
        self.tree_hsb = hsb
        self._tip_win = None                # 单元格文字超宽时的悬浮提示
        self._tip_after = None
        self._tip_cell = None
        self._fit_after = None               # 文字列填充剩余宽度的合并定时器
        self._col_drag_snap = None           # 拖列宽前的宽度快照（松手时用来补齐差额）
        self.tree.tag_configure('playing', background='#fff3b0')
        self.tree.tag_configure('learned', foreground='#8b8b8b')
        self.tree.tag_configure('over_limit', foreground='#7a0000', background='#ffb3b3')
        self.tree.tag_configure('overlap', foreground='#7a1414', background='#ffdede')
        self.tree.tag_configure('find_match', background='#e6f2ff')
        self.tree.tag_configure('find_context', background='#f1f3f5')
        self.tree.bind('<ButtonRelease-1>', self._on_find_tree_click, add='+')
        self._multi_click = False
        self._quiet_select = False
        self.tree.bind('<Button-1>', self._on_tree_press, add='+')
        self.tree.bind('<ButtonRelease-1>', self._on_lookup_tree_click, add='+')
        self.tree.bind('<<TreeviewSelect>>', self._on_tree_select)
        self.tree.bind('<<TreeviewSelect>>', self._refresh_wave_edit_bar, add='+')
        self.tree.bind('<ButtonRelease-1>', self._on_tree_manual_row_click, add='+')
        self.tree.bind('<MouseWheel>', self._on_tree_wheel, add='+')
        self.tree.bind('<Double-1>', self._on_tree_double)
        self.tree.bind('<F2>', self._on_tree_f2)
        self.tree.bind('<Return>', self._on_lookup_enter)
        self.tree.bind('<KP_Enter>', self._on_lookup_enter)
        # 点过波形/标尺后焦点在 Canvas 上，回车也应能查词；子控件自己的 Return 仍优先。
        self.win.bind('<Return>', self._on_window_lookup_enter, add='+')
        self.win.bind('<KP_Enter>', self._on_window_lookup_enter, add='+')
        for seq in ('<Control-a>', '<Control-A>'):
            self.win.bind(seq, self._on_select_all_rows)
            self.tree.bind(seq, self._on_select_all_rows)
        for seq in ('<Control-Shift-A>', '<Control-Shift-a>'):
            self.win.bind(seq, self._on_deselect_all_rows)
            self.tree.bind(seq, self._on_deselect_all_rows)
        for seq in ('<Control-i>', '<Control-I>'):
            self.win.bind(seq, self._on_invert_rows)
            self.tree.bind(seq, self._on_invert_rows)
        self.tree.bind('<Up>', lambda e: self._on_key_updown(-1))
        self.tree.bind('<Down>', lambda e: self._on_key_updown(1))
        self.tree.bind('<Shift-Return>', self.split_dialog)
        self.tree.bind('<Shift-KP_Enter>', self.split_dialog)
        self.tree.bind('<Alt-Up>', lambda e: self._on_ass_offset_key(e, 10))
        self.tree.bind('<Alt-Down>', lambda e: self._on_ass_offset_key(e, -10))
        self.tree.bind('<Control-Shift-Up>', lambda e: self.merge_line(-1))
        self.tree.bind('<Control-Shift-Down>', lambda e: self.merge_line(1))
        self.tree.bind('<Button-3>', self._on_tree_right)
        self.tree.bind('<ButtonPress-1>', self._on_tree_col_press, add='+')
        self.tree.bind('<ButtonRelease-1>', self._on_tree_release, add='+')
        self.tree.bind('<Configure>', lambda e: self._schedule_fit(), add='+')
        # 文字列超出列宽时，鼠标悬停显示全文（和主程序字幕列表一致）
        self.tree.bind('<Motion>', self._tip_on_motion, add='+')
        self.tree.bind('<Leave>', self._tip_hide, add='+')
        self.tree.bind('<ButtonPress>', self._tip_hide, add='+')
        self.tree.bind('<MouseWheel>', self._tip_hide, add='+')
        self.panes = panes
        panes.add(workspace, weight=4)
        self.lookup_dock_tabs.bind(
            '<<NotebookTabChanged>>', self._on_right_tab_changed, add='+')

        # Lookup and web AI are lazy tabs in the right-side Notebook.
        self.lookup_dock_tab = None
        self.webai_dock_tab = None
        self.lookup_web_host = None
        self.webai_panel_host = None
        self._lookup_tab_busy = False
        self._webai_tab_busy = False

        bottom = ttk.Frame(panes)
        _timeline_h = int(self._prefs.get('timeline_height', DEFAULT_TL_HEIGHT))
        try:
            from ui.dpi import scale_px
            _timeline_h = scale_px(_timeline_h)
        except Exception:
            pass
        # 必须在构造 TimelineView 之前应用：按偏好恢复时间轴配色（默认 Aegisub 绿波）
        apply_editor_theme(self.timeline_theme_pref())
        self.timeline = TimelineView(bottom, self.entries, on_seek=self._timeline_seek,
                                     on_select=self._on_timeline_select,
                                     on_block_click=self._on_timeline_block_click,
                                     on_draft=self._on_draft_changed,
                                     on_select_range=self._create_block,
                                     on_mark=self._mark_ab,
                                     on_context=self._on_wave_right,
                                     on_interval=self._on_interval_click,
                                     on_interval_drag=self._on_interval_drag,
                                     on_interval_done=self._on_interval_drag_done,
                                     on_bookmark_click=self._jump_bookmark_time,
                                     on_bookmark_context=self._on_wave_bookmark_context,
                                     on_note_context=self._on_wave_note_context,
                                     on_note_time_context=self._on_wave_note_time_context,
                                     height=_timeline_h)
        self.timeline.on_view_changed = self._on_timeline_view_changed
        self.timeline.visible_filter = self._row_visible_for_filter
        self.timeline.snap_edge = self._snap_time          # 拖红蓝线时也用同一套边界吸附
        self.timeline.pack(fill=tk.BOTH, expand=True)

        # 波形底部浮动编辑条：查词助手挡住字幕表时，仍可在波形区域改当前句原文/译文。
        # 用 place 覆盖，不改变视频、字幕表和波形的宽高比，也不新增布局高度。
        self.wave_edit_bar = tk.Frame(bottom, bg='#f7f9fc',
                                     highlightthickness=1, highlightbackground='#b8c7d8')
        self.wave_edit_bar.place_forget()       # 只在双击波形块/右键菜单时临时浮出
        bar = tk.Frame(self.wave_edit_bar, bg='#f7f9fc')
        bar.pack(fill=tk.BOTH, expand=True, padx=6, pady=3)
        self.wave_edit_label = tk.Label(
            bar, text='当前句 --', bg='#f7f9fc', fg='#34506b',
            font=('Microsoft YaHei UI', 9, 'bold'), width=11, anchor='w')
        self.wave_edit_label.pack(side=tk.LEFT, padx=(0, 6))
        tk.Label(bar, text='原文', bg='#f7f9fc', fg='#34506b',
                 font=('Microsoft YaHei UI', 9)).pack(side=tk.LEFT)
        self.wave_edit_primary = ttk.Entry(bar, font=('Microsoft YaHei UI', 10))
        self.wave_edit_primary.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 10))
        tk.Label(bar, text='译文', bg='#f7f9fc', fg='#34506b',
                 font=('Microsoft YaHei UI', 9)).pack(side=tk.LEFT)
        self.wave_edit_secondary = ttk.Entry(bar, font=('Microsoft YaHei UI', 10))
        self.wave_edit_secondary.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 10))
        self.wave_edit_apply = ttk.Button(bar, text='应用', width=5,
                                          command=self._wave_edit_commit)
        self.wave_edit_apply.pack(side=tk.RIGHT, padx=(4, 0))
        self.wave_edit_cancel = ttk.Button(bar, text='取消', width=5,
                                           command=self._wave_edit_cancel)
        self.wave_edit_cancel.pack(side=tk.RIGHT)

        for ent in (self.wave_edit_primary, self.wave_edit_secondary):
            ent.bind('<Return>', self._wave_edit_commit)
            ent.bind('<KP_Enter>', self._wave_edit_commit)
            ent.bind('<Escape>', self._wave_edit_cancel)
        self._set_wave_edit_enabled(False)

        try:
            self.timeline.pps = max(0.1, min(1000.0, float(self._prefs.get('pps', 100.0))))
        except (TypeError, ValueError):
            pass
        panes.add(bottom, weight=0)
        self.timeline_pane = bottom
        for _pane_widget in (self.panes, self.workspace):
            try:
                _pane_widget.bind(
                    '<ButtonRelease-1>', self._on_pane_sash_release, add='+')
            except tk.TclError:
                pass
        self.tree.bind('<Configure>', lambda e: self._schedule_prefs(), add='+')
        self.timeline.canvas.bind('<Configure>', lambda e: self._schedule_prefs(), add='+')
        self.timeline.canvas.bind('<ButtonPress-1>', self._take_focus_from_timeline, add='+')
        self.timeline.canvas.bind('<Double-1>', self._on_wave_double_click, add='+')
        self.win.bind('<Configure>', lambda e: self._schedule_prefs() if e.widget is self.win else None, add='+')
        self._update_ruler_status()

        self._refresh_wave_edit_bar()
        if self.timeline_hidden_pref():
            self.win.after_idle(lambda: self._apply_timeline_visibility(True, initial=True))
        elif not self.video_path:
            self._timeline_auto_hidden = True
            self.win.after_idle(lambda: self._apply_timeline_visibility(True, initial=True))
        try:
            self.win.after(120, self._set_initial_embedded_sash)
        except tk.TclError:
            pass
        # Keep all tabs visible from startup; their heavy content (WebViews) is
        # still created lazily on first use.
        self._ensure_lookup_tab()
        self._ensure_webai_tab()
        self._ensure_note_tab()
        self._apply_video_backdrop()

    def _workspace_ratio_pref(self):
        try:
            ratio = float(self._prefs.get(
                'workspace_ratio', DEFAULT_WORKSPACE_RATIO))
        except (TypeError, ValueError):
            ratio = DEFAULT_WORKSPACE_RATIO
        return max(MIN_WORKSPACE_RATIO, min(MAX_WORKSPACE_RATIO, ratio))

    def _apply_workspace_ratio(self):
        try:
            panes = {str(name) for name in self.workspace.panes()}
            if (str(self.video_wrap) not in panes
                    or str(self.side_pane) not in panes):
                return
            self.workspace.update_idletasks()
            total = int(self.workspace.winfo_width())
            if total <= 200:
                return
            pos = int(round(total * self._workspace_ratio_pref()))
            self.workspace.sashpos(0, max(1, min(total - 1, pos)))
        except (tk.TclError, AttributeError, ValueError):
            pass

    def _set_initial_embedded_sash(self):
        """Apply the remembered video/right-panel split."""
        self._apply_workspace_ratio()

    def _ensure_video_pane_visible(self):
        """Old editor showed no video pane until a video was opened."""
        try:
            if str(self.video_wrap) in self.workspace.panes():
                self._apply_workspace_ratio()
                return
            if not self.workspace.panes():
                self.workspace.add(self.video_wrap, weight=4)
            else:
                self.workspace.insert(0, self.video_wrap, weight=4)
            self.workspace.update_idletasks()
            self._apply_workspace_ratio()
        except (tk.TclError, AttributeError):
            pass

    def _ensure_editor_side_visible(self):
        """Show the right tabs and subtitle table once media is opened."""
        try:
            if str(self.side_pane) not in self.workspace.panes():
                self.workspace.add(self.side_pane, weight=6)
            self._apply_workspace_ratio()
        except (tk.TclError, AttributeError):
            pass

    def _pane_layout_ratios(self):
        ratios = {}
        try:
            panes = {str(name) for name in self.workspace.panes()}
            if (str(self.video_wrap) in panes
                    and str(self.side_pane) in panes):
                self.workspace.update_idletasks()
                total = int(self.workspace.winfo_width())
                if total > 200:
                    pos = int(self.workspace.sashpos(0))
                    if 0 < pos < total:
                        ratios['workspace_ratio'] = round(max(
                            MIN_WORKSPACE_RATIO, min(
                                MAX_WORKSPACE_RATIO, pos / float(total))), 4)
        except (tk.TclError, AttributeError, ValueError):
            pass
        try:
            visible = (not self.timeline_hidden_pref()
                       and not getattr(self, '_timeline_auto_hidden', False))
            in_panes = str(self.timeline_pane) in {
                str(name) for name in self.panes.panes()}
            if visible and in_panes:
                self.panes.update_idletasks()
                total = int(self.panes.winfo_height())
                if total > 100:
                    sash = int(self.panes.sashpos(0))
                    bottom = total - sash
                    if 0 < bottom < total:
                        ratios['timeline_ratio'] = round(max(
                            MIN_TIMELINE_RATIO, min(
                                MAX_TIMELINE_RATIO, bottom / float(total))), 4)
        except (tk.TclError, AttributeError, ValueError):
            pass
        return ratios

    def _on_pane_sash_release(self, _event=None):
        ratios = self._pane_layout_ratios()
        if ratios:
            self._prefs.update(ratios)
            self._schedule_prefs()

    def _ensure_lookup_tab(self):
        if self.lookup_dock_tab is None:
            tab = ttk.Frame(self.lookup_dock_tabs)
            self.lookup_dock_tab = tab
            self.lookup_dock_tabs.add(tab, text="查词助手")
        if (self.lookup_web_host is None
                or not self.lookup_web_host.winfo_exists()):
            host = tk.Frame(self.lookup_dock_tab, bg='#ffffff',
                            highlightthickness=0, bd=0)
            host.pack(fill=tk.BOTH, expand=True)
            self.lookup_web_host = host
        return self.lookup_dock_tab

    def _ensure_webai_tab(self):
        if self.webai_dock_tab is None:
            tab = ttk.Frame(self.lookup_dock_tabs)
            self.webai_dock_tab = tab
            self.lookup_dock_tabs.add(tab, text="网页 AI")
        if (self.webai_panel_host is None
                or not self.webai_panel_host.winfo_exists()):
            host = tk.Frame(self.webai_dock_tab, bg='#f4f7fb',
                            highlightthickness=0, bd=0)
            host.pack(fill=tk.BOTH, expand=True)
            self.webai_panel_host = host
        return self.webai_dock_tab

    def _ensure_note_tab(self):
        """右侧“学习笔记”一级标签：内部保留书签列表 / 笔记两个子页，默认落在笔记子页。"""
        if self.note_dock_tab is None or not self.note_dock_tab.winfo_exists():
            tab = ttk.Frame(self.lookup_dock_tabs)
            self.note_dock_tab = tab
            self.lookup_dock_tabs.add(tab, text="学习笔记")
            self._build_note_tab_content(tab)
        return self.note_dock_tab

    def _focus_note_subtab(self):
        value = self._bookmark_tab_var.get() if self._bookmark_tab_var is not None else 'note'
        target = self._bookmark_note_text if value == 'note' else self._bookmark_tree
        try:
            if target is not None:
                target.focus_set()
        except tk.TclError:
            pass

    def _show_lookup_dock_tab(self, name: str):
        """Select 字幕列表, 查词助手, 网页 AI or 学习笔记 in the right-side Notebook."""
        if name == 'list':
            tab = self._list_dock_tab
        elif name == 'lookup':
            tab = self._ensure_lookup_tab()
        elif name == 'webai':
            tab = self._ensure_webai_tab()
        elif name == 'note':
            tab = self._ensure_note_tab()
        else:
            return
        try:
            self.lookup_dock_tabs.select(tab)
        except tk.TclError:
            pass
        if name == 'list':
            try:
                self.tree.focus_set()
            except tk.TclError:
                pass

    def _lookup_dock_active_tab(self):
        try:
            selected = self.lookup_dock_tabs.select()
            if not selected:
                return None
            if self._list_dock_tab is not None and str(selected) == str(self._list_dock_tab):
                return 'list'
            if self.lookup_dock_tab is not None and str(selected) == str(self.lookup_dock_tab):
                return 'lookup'
            if self.webai_dock_tab is not None and str(selected) == str(self.webai_dock_tab):
                return 'webai'
            if self.note_dock_tab is not None and str(selected) == str(self.note_dock_tab):
                return 'note'
        except (tk.TclError, AttributeError):
            pass
        return None

    def _on_right_tab_changed(self, event=None):
        tab = self._lookup_dock_active_tab()
        try:
            if tab == 'list':
                self.tree.focus_set()
            elif tab == 'note':
                self._focus_note_subtab()
            elif tab in ('lookup', 'webai'):
                self.win.focus_set()
        except (tk.TclError, AttributeError):
            pass
        if tab == 'lookup':
            if self._lookup_tab_busy or self._embedded_web is not None:
                return
            rows = self._rows_for_right_tab()
            if rows:
                self._show_lookup_window(rows)
                self._focus_editor_after_lookup()
                self._schedule_lookup_focus_restore()
            else:
                self._say('先选中字幕行再打开查词助手')
        elif tab == 'webai':
            if self._webai_tab_busy:
                return
            dlg = getattr(self, '_web_ai_window', None)
            if dlg is None or not getattr(dlg, 'alive', False):
                self.open_web_ai(allow_empty=True)

    def _rows_for_right_tab(self):
        """Selected row, or the current playback row when a tab is clicked."""
        try:
            rows = list(self._lookup_source_rows())
            if rows:
                return rows
        except Exception:
            pass
        try:
            sel = sorted(int(x) for x in self.tree.selection())
            if sel:
                return sel
        except Exception:
            pass
        try:
            row = self._line_at(self._last_pos)
        except Exception:
            row = -1
        if 0 <= row < len(self.entries):
            return [row]
        return []

    def _on_right_tab_shortcut(self, target: str):
        if target == 'list':
            self._show_lookup_dock_tab('list')
        elif target == 'lookup':
            if self._embedded_web is None:
                rows = self._rows_for_right_tab()
                if not rows:
                    self._say('先选中字幕行再打开查词助手')
                    return 'break'
                self._show_lookup_window(rows)
            else:
                self._show_lookup_dock_tab('lookup')
        elif target == 'webai':
            dlg = getattr(self, '_web_ai_window', None)
            if dlg is None or not getattr(dlg, 'alive', False):
                self.open_web_ai(allow_empty=True)
            else:
                self._show_lookup_dock_tab('webai')
        self._focus_editor_after_lookup()
        if self._lookup_dock_active_tab() == 'lookup':
            self._schedule_lookup_focus_restore()
        return 'break'

    def _update_title(self):
        if self.project_id:
            name = self.project_name or f"项目{self.project_id}"
            self.win.title(f"字幕编辑器 - 项目：{name}{' *' if (self.project_dirty or self._unsaved_source) else ''}")
            return
        name = os.path.basename(self.srt_path) or "未命名"
        self.win.title(f"字幕编辑器 - {name}{' *' if (self.dirty or self._unsaved_source) else ''}")

    def _manual_marker_path(self):
        # 标记文件放到应用数据目录，不再污染字幕/视频目录。
        base = str(self.srt_path or self.video_path or '')
        if not base and self.project_id:
            base = f'project:{self.project_id}'
        if not base:
            return ''
        digest = hashlib.sha1(base.encode('utf-8', 'ignore')).hexdigest()[:16]
        return str(Path.home() / '.video_subtitle_app' / 'ruby_manual' /
                   f'{digest}.marker')

    def _mark_manual_change(self):
        self._ruby_manual_changed = True
        path = self._manual_marker_path()
        if not path:
            return
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text('1', encoding='utf-8')
        except Exception:
            pass

    def _has_manual_change(self):
        if getattr(self, '_ruby_manual_changed', False):
            return True
        path = self._manual_marker_path()
        return bool(path and os.path.isfile(path))

    def _set_dirty(self, v: bool = True):
        if v:
            self._mark_manual_change()
            self._unsaved_source = True
            # 原文/译文/时间/增删改都统一走这里：稍后增量刷新音标缓存，
            # 保证紧接着导出时拿到的是当前字幕内容。
            try:
                if (self._ruby_ass_path and not self._ruby_generating
                        and getattr(self, '_ruby_sync_after', None) is None):
                    self._ruby_sync_after = self.win.after(
                        150, self._sync_ruby_after_edit)
            except tk.TclError:
                self._ruby_sync_after = None
        if v and self.project_id:
            self.project_dirty = True
        if v:
            self._schedule_overlap_refresh()
        if v and self._autosave_after is None:
            try:
                self._autosave_after = self.win.after(5000, self._autosave_tick)
            except tk.TclError:
                self._autosave_after = None
        if self.dirty != v:
            self.dirty = v
            self._update_title()
        elif self.project_id:
            self._update_title()        # 项目模式下 * 看 project_dirty（Ctrl+S 后仍需同步）

    def _sync_ruby_after_edit(self):
        self._ruby_sync_after = None
        if self._closed:
            return
        _t0 = time.perf_counter()
        try:
            self._ensure_ruby_ass()
        except Exception as exc:
            elog.log(f'编辑后音标同步失败: {exc!r}')
        elog.log(f"[PERF] RUBY_SYNC_AFTER_EDIT {round((time.perf_counter() - _t0) * 1000, 1)}ms")
        try:
            self._sync_lookup_annotation(getattr(self, '_lookup_rows', ()) or ())
        except Exception:
            pass

    def _autosave_source(self):
        return self.srt_path or self.video_path or ''

    def _autosave_mode(self):
        return 'ass' if str(self.srt_path or '').lower().endswith('.ass') else 'srt'

    def _autosave_tick(self):
        self._autosave_after = None
        if self._closed:
            return
        try:
            if (self.dirty or self.project_dirty) and self.entries:
                self._autosave.save(
                    self._autosave_source(), self.entries,
                    mode=self._autosave_mode(), project_id=self.project_id)
                self._say('已自动保存 ' + time.strftime('%H:%M:%S'))
        except Exception as exc:
            elog.log(f'自动保存失败: {exc}')
        try:
            self._autosave_after = self.win.after(60000, self._autosave_tick)
        except tk.TclError:
            self._autosave_after = None

    def _backup_source(self, path=None) -> bool:
        """保存前复制一份时间戳备份；失败返回 False，调用方必须阻止覆盖。"""
        src = str(path or self.srt_path or '')
        if not src or not os.path.isfile(src):
            return True
        try:
            result = self._autosave.backup(src)
            if not result:
                elog.log(f"保存前备份失败: {src}")
                return False
            return True
        except Exception as exc:
            elog.log(f"保存前备份异常: {src} {exc!r}")
            return False

    def _maybe_offer_autosave(self):
        if self._autosave_restoring:
            return
        source = self._autosave_source()
        if not source:
            return
        data = self._autosave.latest(source, self.project_id)
        if not data:
            return
        try:
            saved = float(data.get('saved_at', 0))
            mtime = os.path.getmtime(source) if os.path.exists(source) else 0
        except Exception:
            return
        if saved <= mtime + 1:
            return
        entries = data.get('entries')
        if not isinstance(entries, list) or not entries:
            return
        if not messagebox.askyesno(
                '恢复自动保存',
                f'检测到该字幕有比源文件更新的自动保存：\n\n'
                f'自动保存时间：{data.get("saved_text", "")}\n'
                f'条数：{len(entries)}\n\n是否恢复？',
                parent=self.win):
            return
        self._autosave_restoring = True
        try:
            extra = data.get('extra') or {}
            ruby_over = extra.get('ruby_overrides')
            if ruby_over is not None and self.srt_path:
                jp_ruby.save_overrides(jp_ruby.overrides_path(self.srt_path), ruby_over)
            self.entries[:] = entries
            self._invalidate_stats_language()
            self._undo.clear()
            self._redo.clear()
            self._update_undo_buttons()
            self.timeline.clear_draft()
            self.timeline.data_changed()
            self.timeline.select(-1)
            self._refill_tree()
            self._attach_frame_intervals()
            self.timeline.request_redraw()
            self._set_dirty(True)
            self._reload_sub_in_mpv()
            if self._ruby_ass_path:
                self._ensure_ruby_ass()
            self._say('已恢复自动保存，确认后按 Ctrl+S 保存')
        finally:
            self._autosave_restoring = False

    def _restore_entries(self, entries, label):
        if not isinstance(entries, list) or not entries:
            return False
        self.entries[:] = entries
        self._invalidate_stats_language()
        self._clear_history()
        self._update_undo_buttons()
        self.timeline.clear_draft()
        self.timeline.data_changed()
        self.timeline.select(-1)
        self._refill_tree()
        self._attach_frame_intervals()
        self.timeline.request_redraw()
        self._set_dirty(True)
        self._reload_sub_in_mpv()
        self._notify_ruby_review_entries()
        self._say(f'已恢复{label}，确认后按 Ctrl+S 保存')
        return True

    def _show_recovery_dialog(self, kind='auto'):
        source = self._autosave_source()
        if kind == 'auto':
            items = self._autosave.list_recent(source, self.project_id, 20)
        else:
            items = self._autosave.list_backups(source, 20)
        if not items:
            messagebox.showinfo('恢复', '没有找到可用的恢复文件。', parent=self.win)
            return
        win = tk.Toplevel(self.win)
        win.withdraw()
        win.title('恢复自动保存' if kind == 'auto' else '恢复自动备份')
        set_window_icon(win)
        win.resizable(True, True)
        try:
            win.attributes('-toolwindow', False)
        except tk.TclError:
            pass
        frame = ttk.Frame(win)
        frame.pack(fill='both', expand=True, padx=12, pady=10)
        lb = tk.Listbox(frame, height=14)
        lb.pack(side='left', fill='both', expand=True)
        sb = ttk.Scrollbar(frame, orient='vertical', command=lb.yview)
        sb.pack(side='right', fill='y')
        lb.config(yscrollcommand=sb.set)
        for item in items:
            if kind == 'auto':
                label = f'{item.get("saved_text", "")}   {len(item.get("entries") or [])} 条'
            else:
                label = f'{os.path.basename(str(item))}'
            lb.insert('end', label)

        def restore():
            sel = lb.curselection()
            if not sel:
                return
            item = items[sel[0]]
            try:
                if kind == 'auto':
                    entries = item.get('entries') or []
                    extra = item.get('extra') or {}
                    ruby_over = extra.get('ruby_overrides')
                    if ruby_over is not None and self.srt_path:
                        jp_ruby.save_overrides(
                            jp_ruby.overrides_path(self.srt_path), ruby_over)
                    label = '自动保存'
                else:
                    path = str(item)
                    if path.lower().endswith('.ass'):
                        entries = ass_io.read_ass(path)
                    else:
                        entries, _enc, _nl = srt_io.read_srt(path)
                    label = '自动备份'
            except Exception as exc:
                messagebox.showerror('恢复失败', str(exc), parent=win)
                return
            if self._restore_entries(entries, label):
                win.destroy()

        bar = ttk.Frame(win)
        bar.pack(fill='x', padx=12, pady=(0, 10))
        ttk.Button(bar, text='恢复', command=restore).pack(side='right')
        self._center_dialog(win, 720, 420)
        win.deiconify()
        win.lift()

    def _center_dialog(self, win, width, height):
        try:
            win.update_idletasks()
            sw = win.winfo_screenwidth()
            sh = win.winfo_screenheight()
            x = max(0, (sw - int(width)) // 2)
            y = max(0, (sh - int(height)) // 2)
            win.geometry(f"{int(width)}x{int(height)}+{x}+{y}")
        except tk.TclError:
            win.geometry(f"{int(width)}x{int(height)}")

    # ---------- 学习统计 ----------
    def _learning_activity(self, _e=None):
        if getattr(self, 'learning_stats', None) is not None:
            try:
                self.learning_stats.set_media_ready(self._learning_media_ready())
                self.learning_stats.touch()
            except Exception:
                pass

    def _learning_media_ready(self):
        """仅编辑器里已成功加载媒体才算；项目模式同样纳入。"""
        if not getattr(self, 'video_path', None):
            return False
        eng = getattr(self, 'engine', None)
        return bool(eng is not None and getattr(eng, 'alive', False)
                    and getattr(eng, 'file_loaded', False))

    def learning_idle_minutes_pref(self):
        try:
            value = int(float(self._prefs.get(
                'learning_idle_minutes', 3) or 3))
        except (TypeError, ValueError):
            value = 3
        return max(1, min(60, value))

    def set_learning_idle_minutes(self, value):
        try:
            value = int(round(float(value)))
        except (TypeError, ValueError):
            value = 3
        value = max(1, min(60, value))
        try:
            self.set_pref('learning_idle_minutes', value)
        except Exception:
            pass
        if getattr(self, 'learning_stats', None) is not None:
            try:
                self.learning_stats.set_idle_minutes(value)
            except Exception:
                pass
        return value

    def _learning_target_info(self):
        """返回 (稳定键, 显示名)；优先项目 id，其次视频路径，最后字幕路径。"""
        project_id = getattr(self, 'project_id', None)
        video_path = getattr(self, 'video_path', None)
        srt_path = getattr(self, 'srt_path', None)
        video_name = ''
        if video_path:
            try:
                video_name = os.path.basename(os.path.abspath(os.fspath(video_path)))
            except Exception:
                video_name = os.path.basename(str(video_path))
        # 按影片统计：视频路径优先，项目模式和普通文件模式可归并到同一部影片。
        if video_path:
            try:
                p = os.path.abspath(os.path.expanduser(os.fspath(video_path)))
                key = 'video:' + os.path.normcase(p)
                return key, video_name or os.path.basename(p)
            except Exception:
                pass
        if project_id:
            name = str(getattr(self, 'project_name', '') or '') or video_name
            if not name:
                name = f'项目 {project_id}'
            return f'project:{project_id}', name
        if srt_path:
            try:
                p = os.path.abspath(os.path.expanduser(os.fspath(srt_path)))
                return ('srt:' + os.path.normcase(p),
                        os.path.basename(p))
            except Exception:
                pass
        return '', ''

    def _sync_learning_target(self):
        stats = getattr(self, 'learning_stats', None)
        if stats is None:
            return
        try:
            key, name = self._learning_target_info()
            stats.set_target(key, name, self._stats_language_hint())
        except Exception:
            pass

    def _invalidate_stats_language(self):
        self._stats_language_ready = False
        self._stats_language = ''

    def _stats_language_hint(self):
        if not getattr(self, '_stats_language_ready', False):
            try:
                value = self._web_language_hint()
            except Exception:
                value = ''
            self._stats_language = str(value or '').strip().lower()
            self._stats_language_ready = True
        return self._stats_language

    def _learning_windows(self):
        wins = [getattr(self, 'win', None)]
        for attr in ('_settings_dlg', '_help_dlg', '_stats_dialog'):
            obj = getattr(self, attr, None)
            if obj is None:
                continue
            wins.append(getattr(obj, 'win', obj))
        return wins

    def _foreground_learning_source(self):
        """返回 editor / mpv / ''；主程序或其它程序在前台时不计时。"""
        try:
            editor_viewable = bool(self.win.winfo_viewable())
        except tk.TclError:
            return ''
        if os.name != 'nt':
            try:
                return 'editor' if editor_viewable and self.win.focus_displayof() is not None else ''
            except tk.TclError:
                return ''
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return ''
            fg_root = user32.GetAncestor(hwnd, 2)
            for w in self._learning_windows():
                try:
                    if w is None or not w.winfo_viewable():
                        continue
                    root = user32.GetAncestor(int(w.winfo_id()), 2)
                    if root and root == fg_root:
                        return 'editor'
                except (tk.TclError, ValueError, TypeError):
                    continue
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            # 编辑器自己的 mpv 窗口也算学习界面；主程序/其它 mpv 仍排除。
            try:
                _eng_proc = getattr(getattr(self, 'engine', None), 'proc', None)
                _eng_pid = getattr(_eng_proc, 'pid', None)
                if _eng_pid and int(pid.value) == int(_eng_pid):
                    return 'editor_mpv'
            except (TypeError, ValueError):
                pass
            proc = kernel32.OpenProcess(0x1000, False, pid.value)  # LIMITED_INFORMATION
            if not proc:
                return ''
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                if kernel32.QueryFullProcessImageNameW(
                        proc, 0, buf, ctypes.byref(size)):
                    name = os.path.basename(buf.value).lower()
                    if name in ('mpv.exe', 'mpv'):
                        return 'mpv'
            finally:
                kernel32.CloseHandle(proc)
        except Exception:
            pass
        return ''

    def _learning_tick(self):
        self._stats_tick_after = None
        if getattr(self, '_closed', False):
            return
        self._update_ruler_status()
        try:
            if self.learning_stats is not None:
                self._sync_learning_target()
                media_ready = self._learning_media_ready()
                self.learning_stats.set_media_ready(media_ready)
                eng = self.engine
                playing = bool(eng is not None and getattr(eng, 'alive', False)
                               and getattr(eng, 'paused', None) is False)
                source = self._foreground_learning_source()
                # 字幕行循环时，如果前台 mpv 的 PID 匹配没成功，也允许当前
                # 编辑器播放器计时；主程序/其它播放器通常不会同时处于循环。
                effective_source = source
                if (source == 'mpv' and self.loop_on
                        and isinstance(getattr(self, '_loop_line', None), int)
                        and self._loop_line >= 0):
                    effective_source = 'editor_mpv_fallback'
                # 只统计编辑器及其自己的 MPV；主程序 mpv / 其它程序不计时。
                allowed = media_ready and effective_source in (
                    'editor', 'editor_mpv', 'editor_mpv_fallback')
                if allowed and playing:
                    # 编辑器最小化、只在前台看自己的 MPV 时，也要能重新启动会话。
                    try:
                        self.learning_stats.touch()
                    except Exception:
                        pass
                try:
                    _viewable = bool(self.win.winfo_viewable())
                except tk.TclError:
                    _viewable = False
                prev_source = getattr(self, '_learning_last_source', '')
                if source != prev_source:
                    elog.log(f"[学习统计] source={source or 'none'} "
                             f"effective={effective_source or 'none'} "
                             f"playing={playing} allowed={allowed} viewable={_viewable}")
                    self._learning_last_source = source
                if self.loop_on and time.time() - getattr(self, '_stats_debug_at', 0) >= 10:
                    self._stats_debug_at = time.time()
                    elog.log(f"[学习统计] 循环中 source={source or 'none'} "
                             f"effective={effective_source or 'none'} playing={playing} "
                             f"allowed={allowed} media={media_ready}")
                self.learning_stats.tick(playing=playing, allowed=allowed)
                self._refresh_learning_label()
        except Exception:
            pass
        try:
            self._stats_tick_after = self.win.after(1000, self._learning_tick)
        except tk.TclError:
            self._stats_tick_after = None

    def _refresh_learning_label(self):
        label = getattr(self, '_learning_stats_label', None)
        if label is None or getattr(self, 'learning_stats', None) is None:
            return
        try:
            label.config(
                text=(f'● 今日 {format_duration(self.learning_stats.today_seconds(), True)}'
                      f' · 本次 {format_duration(self.learning_stats.current_seconds())}'))
        except tk.TclError:
            pass

    def open_learning_stats(self):
        if getattr(self, 'learning_stats', None) is None:
            return
        dlg = getattr(self, '_stats_dialog', None)
        try:
            if dlg is not None and dlg.win.winfo_exists():
                dlg.win.deiconify()
                dlg.win.lift()
                dlg.refresh()
                return
        except tk.TclError:
            self._stats_dialog = None
        try:
            self._stats_dialog = LearningStatsDialog(
                self.win, self.learning_stats,
                geometry=self._prefs.get('learning_stats_geometry'),
                on_geometry=lambda g: self.set_pref('learning_stats_geometry', g))
        except Exception as exc:
            try:
                messagebox.showerror('学习统计', str(exc), parent=self.win)
            except Exception:
                pass

    # ---------- 影子跟读（窗口音频独立；切行同步编辑器普通选中行） ----------
    def shadowing_sentence(self, row=None):
        """给影子跟读窗口返回单句信息；使用当前显示的 A-B（含草稿）。"""
        if not (self.video_path and self.entries):
            return None
        if row is None:
            row = self._primary_row()
            if not (0 <= row < len(self.entries)):
                row = self._line_at(self._last_pos)
        try:
            row = int(row)
        except (TypeError, ValueError):
            return None
        if not (0 <= row < len(self.entries)):
            return None
        try:
            start, end = self._loop_range(row)
            start, end = float(start), float(end)
        except (TypeError, ValueError, IndexError):
            return None
        if end <= start:
            return None
        draft = self.timeline.draft
        entry = self.entries[row]
        return {
            'row': row,
            'count': len(self.entries),
            'start': start,
            'end': end,
            'video_path': str(self.video_path or ''),
            'range_source': 'draft' if (draft and draft.get('i') == row) else 'committed',
            'committed_start': float(entry.get('start', start)),
            'committed_end': float(entry.get('end', end)),
        }

    def _shadowing_open_row(self):
        row = self._primary_row()
        if not (0 <= row < len(self.entries)):
            row = self._line_at(self._last_pos)
        return row if 0 <= row < len(self.entries) else -1

    def shadowing_select_row(self, row):
        """影子跟读切行时，按编辑器普通选中行的行为同步选中并让 MPV 跳画面。

        这里故意不使用 _quiet_select：用户的目的就是对照主 MPV 当前行画面；
        选中事件沿用现有逻辑（是否暂停/循环由主播放器原有状态决定）。
        不调用 focus_set，不抢走跟读窗口的键盘焦点。
        """
        try:
            row = int(row)
        except (TypeError, ValueError):
            return False
        if not (0 <= row < len(self.entries)):
            return False
        iid = str(row)
        try:
            # 已经是唯一的当前选中行：不重复触发 Treeview 的选中事件。
            if (self.tree.selection() == (iid,)
                    and self.tree.focus() == iid):
                self.timeline.select(row)
                self.timeline.request_redraw()
                return True
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
            # 与普通点选一致地切蓝色波形选中块；Treeview 事件会按编辑器
            # 既有逻辑定位主 MPV、更新字幕与循环状态。
            self.timeline.select(row)
            self.timeline.request_redraw()
            # Treeview 的 <<TreeviewSelect>> 是普通事件，update_idletasks 不会让它
            # 立刻执行；这里短暂处理事件，让主 MPV 在加载影子原声前先跳画面。
            self.win.update()
        except tk.TclError:
            return False
        return True

    def open_shadowing(self, row=None):
        """工具菜单 / 字幕右键：打开或切到影子跟读的当前句。"""
        if not (self.video_path and self.entries):
            try:
                messagebox.showinfo(
                    '影子跟读', '请先打开视频并载入字幕。', parent=self.win)
            except Exception:
                pass
            return
        if row is None:
            row = self._shadowing_open_row()
        else:
            try:
                row = int(row)
            except (TypeError, ValueError):
                row = -1
            if not (0 <= row < len(self.entries)):
                row = self._shadowing_open_row()
        if not (0 <= row < len(self.entries)):
            try:
                messagebox.showinfo(
                    '影子跟读', '请先选中一行字幕，或把播放头放到字幕块内。',
                    parent=self.win)
            except Exception:
                pass
            return
        dlg = getattr(self, '_shadowing_dialog', None)
        if dlg is not None:
            try:
                if dlg.win.winfo_exists():
                    dlg.load_row(row)
                    dlg.win.deiconify()
                    dlg.win.lift()
                    return
            except tk.TclError:
                pass
            self._shadowing_dialog = None
        try:
            from ui.editor.shadowing_dialog import ShadowingDialog
            self._shadowing_dialog = ShadowingDialog(
                self.win,
                get_sentence=self.shadowing_sentence,
                get_pref=self.get_pref,
                set_pref=self.set_pref,
                get_volume=lambda: self.volume,
                start_row=row,
                geometry=str(self.get_pref('shadowing_geometry', '') or ''),
                on_geometry=lambda g: self.set_pref('shadowing_geometry', g),
                on_close=self._on_shadowing_closed,
                on_row_selected=self.shadowing_select_row,
            )
        except Exception as exc:
            self._shadowing_dialog = None
            elog.log(f'[影子跟读] 打开失败: {exc!r}')
            try:
                messagebox.showerror(
                    '影子跟读', f'打开影子跟读失败：\n{exc}', parent=self.win)
            except Exception:
                pass

    def _queue_shadowing_editor_row(self, row):
        """编辑器手动选中行后异步通知跟读窗口，避免阻塞选中/播放事件。"""
        if getattr(self, '_quiet_select', False):
            return
        dlg = getattr(self, '_shadowing_dialog', None)
        if dlg is None:
            return
        try:
            row = int(row)
        except (TypeError, ValueError):
            return
        if row < 0:
            return
        try:
            if dlg.is_recording():
                elog.log(f'[SHADOW][AUTO] trigger=editor_row ignored=recording '
                         f'row={row + 1}')
                return
        except Exception:
            return
        self._shadowing_follow_pending = row
        if self._shadowing_follow_job is not None:
            return
        try:
            self._shadowing_follow_job = self.win.after_idle(
                self._apply_shadowing_editor_row)
        except (AttributeError, tk.TclError):
            self._shadowing_follow_job = None
            self._shadowing_follow_pending = None

    def _apply_shadowing_editor_row(self):
        self._shadowing_follow_job = None
        row = self._shadowing_follow_pending
        self._shadowing_follow_pending = None
        if row is None:
            return
        dlg = getattr(self, '_shadowing_dialog', None)
        if dlg is None:
            return
        try:
            sel = self.tree.selection()
            if len(sel) != 1 or int(sel[0]) != int(row):
                return
        except (AttributeError, TypeError, ValueError, tk.TclError):
            return
        try:
            if dlg.is_recording():
                return
            dlg.follow_editor_row(row)
        except Exception as exc:
            elog.log(f'[SHADOW][AUTO] editor_row follow failed '
                     f'row={int(row) + 1}: {exc!r}')

    def _cancel_shadowing_editor_row(self):
        job = self._shadowing_follow_job
        self._shadowing_follow_job = None
        self._shadowing_follow_pending = None
        if job is not None:
            try:
                self.win.after_cancel(job)
            except (AttributeError, tk.TclError):
                pass

    def _on_shadowing_closed(self):
        self._cancel_shadowing_editor_row()
        self._shadowing_dialog = None

    def _say(self, text: str):
        elog.log(f"状态栏: {text}")
        self.status.config(text=text)

    def _ruler_info_text(self) -> str:
        """状态栏常驻：当前标尺最小刻度是多少秒、多少帧。"""
        try:
            _step, minor = ruler_steps(float(self.timeline.pps))
        except (AttributeError, TypeError, ValueError):
            return ''
        minor_text = f"{minor:.3f}".rstrip('0').rstrip('.')
        if not getattr(self, 'video_path', ''):
            return f"标尺小格 {minor_text}s"
        eng = getattr(self, 'engine', None)
        try:
            fps = float(getattr(eng, 'fps', 0) or getattr(eng, 'vf_fps', 0) or 0)
        except (TypeError, ValueError):
            fps = 0.0
        default_fps = fps <= 0
        if default_fps:
            fps = FALLBACK_FPS
        frames_text = f"{minor * fps:.2f}".rstrip('0').rstrip('.')
        suffix = '（默认25fps）' if default_fps else ''
        return f"标尺小格 {minor_text}s = {frames_text}帧{suffix}"

    def _update_ruler_status(self):
        label = getattr(self, 'ruler_status_label', None)
        if label is None:
            return
        text = self._ruler_info_text()
        if text == getattr(self, '_ruler_status_text', None):
            return
        self._ruler_status_text = text
        try:
            label.config(text=text)
        except tk.TclError:
            pass

    def _on_timeline_view_changed(self):
        self._schedule_prefs()
        self._update_ruler_status()

    # ---------- 文件 ----------
    def _confirm_discard(self) -> bool:
        if self._unsaved_source and not self.dirty and not self.project_dirty:
            r = messagebox.askyesnocancel(
                "修改未写回",
                "有修改尚未写回源文件。\n\n"
                "是：保存并关闭\n否：不保存关闭\n取消：不关闭",
                parent=self.win, default=messagebox.CANCEL)
            if r is None:
                return False
            if r:
                return self.save()
            return True
        if self.project_id:
            if not self.project_dirty:
                return True
            r = messagebox.askyesnocancel(
                "项目未同步",
                "有改动尚未同步回主程序。\n\n"
                "是：同步并关闭\n否：只保存 SRT 后关闭（项目数据不会更新）\n取消：不关闭",
                parent=self.win, default=messagebox.CANCEL)
            if r is None:
                return False
            if r:
                return self.sync_to_project()
            return self.save()
        if not (self.dirty or self._unsaved_source):
            return True
        r = messagebox.askyesnocancel("修改未写回", "有修改尚未写回源文件。\n\n是：保存并关闭\n否：不保存关闭\n取消：不关闭", parent=self.win)
        if r is None:
            return False
        if r:
            return self.save()
        return True

    def clear_waveform_cache(self):
        """设置项：清除波形磁盘缓存 + 当前时间轴内存缓存。"""
        try:
            files = [p for p in CACHE_DIR.iterdir() if p.is_file()] if CACHE_DIR.exists() else []
        except OSError:
            files = []
        if not files:
            self.timeline.clear_caches()
            self._say("没有可清除的波形缓存")
            return
        total = 0
        for p in files:
            try:
                total += p.stat().st_size
            except OSError:
                pass
        if not messagebox.askyesno(
                "清除波形缓存",
                f"将删除 {len(files)} 个波形缓存文件（约 {total / 1024 / 1024:.1f} MB）。\n\n"
                "只删除可再生的波形缓存，不会删除字幕、视频、项目或设置。",
                parent=self.win):
            return
        removed = 0
        try:
            if CACHE_DIR.exists():
                for p in CACHE_DIR.iterdir():
                    try:
                        if p.is_dir():
                            shutil.rmtree(p)
                        else:
                            p.unlink()
                        removed += 1
                    except OSError:
                        pass
        except OSError as e:
            self._say(f"清除波形缓存失败：{e}")
            return
        self.timeline.clear_caches()
        self._say(f"已清除波形缓存（{removed} 项，约 {total / 1024 / 1024:.1f} MB）")

    def _build_find_bar(self):
        # 单行紧凑布局：输入框固定窄宽，避免小屏被挤爆。
        self.find_bar = ttk.Frame(self.win)
        self.find_var = tk.StringVar()
        self.find_mode_var = tk.StringVar(value="模糊")
        self.find_scope_var = tk.StringVar(value="原文+译文")
        self.find_filter_var = tk.BooleanVar(value=False)
        self.find_ctx_before_var = tk.IntVar(value=0)
        self.find_ctx_after_var = tk.IntVar(value=0)
        self._find_matches = []
        self._find_visible_rows = []
        self._find_tagged_rows = []
        self._find_index = -1
        self._find_after = None
        self._find_detached_ids = set()

        row = ttk.Frame(self.find_bar)
        row.pack(fill=tk.X)
        self._find_row = row
        self._find_entry_width = 12
        self._find_fit_after = None
        # 右侧关闭键先占位，保证窗口变窄时也看得见。
        ttk.Button(row, text="×", width=2,
                   command=self._hide_find_bar).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Label(row, text="查找:").pack(side=tk.LEFT, padx=(0, 3))
        self.find_entry = HistoryCombobox(
            row, textvariable=self.find_var, width=12,
            editor=self, history_key='find_history')
        self.find_entry.pack(side=tk.LEFT, padx=(0, 4))
        self._find_undo = EntryUndoController(self.find_entry, self.find_var)
        ttk.Button(row, text="上一个", width=6,
                   command=lambda: self._find_nav(-1)).pack(side=tk.LEFT, padx=(0, 2))
        ttk.Button(row, text="下一个", width=6,
                   command=lambda: self._find_nav(1)).pack(side=tk.LEFT, padx=(0, 3))
        self.find_count = ttk.Label(row, text="0/0", width=7)
        self.find_count.pack(side=tk.LEFT, padx=(0, 5))
        self.btn_find_replace = ttk.Button(row, text="替换", width=5,
                                           command=self.show_replace_dialog)
        self.btn_find_replace.pack(side=tk.LEFT, padx=(0, 5))
        ttk.Checkbutton(row, text="仅显示匹配", variable=self.find_filter_var,
                        command=self._on_find_filter_toggle).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Label(row, text="上下文").pack(side=tk.LEFT, padx=(0, 3))
        ttk.Label(row, text="上").pack(side=tk.LEFT, padx=(0, 1))
        self.find_ctx_before_box = tk.Spinbox(
            row, from_=0, to=99, width=3, textvariable=self.find_ctx_before_var,
            command=self._on_find_context_change)
        self.find_ctx_before_box.pack(side=tk.LEFT, padx=(0, 3))
        ttk.Label(row, text="下").pack(side=tk.LEFT, padx=(0, 1))
        self.find_ctx_after_box = tk.Spinbox(
            row, from_=0, to=99, width=3, textvariable=self.find_ctx_after_var,
            command=self._on_find_context_change)
        self.find_ctx_after_box.pack(side=tk.LEFT, padx=(0, 5))
        ttk.Label(row, text="模式").pack(side=tk.LEFT, padx=(0, 2))
        self.find_mode_box = ttk.Combobox(row, textvariable=self.find_mode_var,
                                          values=("模糊", "精确", "正则"),
                                          state="readonly", width=5)
        self.find_mode_box.pack(side=tk.LEFT, padx=(0, 5))
        self.find_mode_box.bind("<<ComboboxSelected>>", lambda e: self._find_refresh())
        ttk.Label(row, text="范围").pack(side=tk.LEFT, padx=(0, 2))
        self.find_scope_box = ttk.Combobox(row, textvariable=self.find_scope_var,
                                           values=("原文+译文", "原文", "译文"),
                                           state="readonly", width=8)
        self.find_scope_box.pack(side=tk.LEFT)
        self.find_scope_box.bind("<<ComboboxSelected>>", lambda e: self._find_refresh())
        try:
            self.find_mode_box.current(list(self.find_mode_box.cget('values')).index(self.find_mode_var.get()))
            self.find_scope_box.current(list(self.find_scope_box.cget('values')).index(self.find_scope_var.get()))
        except (ValueError, tk.TclError):
            pass

        for box in (self.find_ctx_before_box, self.find_ctx_after_box):
            box.bind("<Return>", lambda e: self._on_find_context_change())
            box.bind("<FocusOut>", lambda e: self._on_find_context_change())
        self.find_entry.bind("<KeyRelease>", self._on_find_key)
        self.find_entry.bind("<<ComboboxSelected>>", lambda _e: self._on_find_key(), add="+")
        self.find_entry.bind("<Return>", lambda e: (self._find_nav(1), "break")[1])
        self.find_entry.bind("<KP_Enter>", lambda e: (self._find_nav(1), "break")[1])
        self.find_entry.bind("<Shift-Return>", lambda e: (self._find_nav(-1), "break")[1])
        self.find_entry.bind("<Shift-KP_Enter>", lambda e: (self._find_nav(-1), "break")[1])
        self.find_entry.bind("<Escape>", lambda e: (self._hide_find_bar(), "break")[1])
        for seq in ("<Control-f>", "<Control-F>"):
            self.win.bind(seq, lambda e: (self._show_find_bar(), "break")[1])
        for seq in ("<Control-h>", "<Control-H>"):
            self.win.bind(seq, lambda e: (self.show_replace_dialog(), "break")[1])
        self.win.bind("<F3>", lambda e: self._find_nav(1))
        self.win.bind("<Shift-F3>", lambda e: self._find_nav(-1))
        self.find_bar.bind("<Configure>", self._schedule_find_entry_fit, add="+")
        self._find_update_context_state()
        self._schedule_find_entry_fit()

    def _schedule_find_entry_fit(self, _event=None):
        if getattr(self, "_find_fit_after", None) is not None:
            try:
                self.win.after_cancel(self._find_fit_after)
            except tk.TclError:
                pass
        self._find_fit_after = self.win.after_idle(self._fit_find_entry)

    def _fit_find_entry(self):
        self._find_fit_after = None
        try:
            if not self.find_bar.winfo_ismapped():
                return
            entry = self.find_entry
            row = getattr(self, "_find_row", None)
            if row is None:
                return
            cur_chars = max(1, int(entry.cget("width")))
            cur_px = max(1, entry.winfo_reqwidth())
            px_per_char = cur_px / cur_chars
            fixed_px = max(1, row.winfo_reqwidth() - cur_px)
            avail = max(1, self.find_bar.winfo_width() - 8)
            target = int((avail - fixed_px) / max(5.0, px_per_char))
            target = max(10, min(28, target))
            if target != cur_chars:
                entry.config(width=target)
                self._find_entry_width = target
        except (tk.TclError, ValueError, ZeroDivisionError):
            pass

    def _find_update_context_state(self):
        state = tk.NORMAL if self.find_filter_var.get() else tk.DISABLED
        for box in (self.find_ctx_before_box, self.find_ctx_after_box):
            try:
                box.config(state=state)
            except tk.TclError:
                pass

    def _find_ctx_values(self):
        vals = []
        for var, box in ((self.find_ctx_before_var, self.find_ctx_before_box),
                         (self.find_ctx_after_var, self.find_ctx_after_box)):
            try:
                v = int(box.get())
            except (tk.TclError, ValueError):
                try:
                    v = int(var.get())
                except (tk.TclError, ValueError):
                    v = 0
            v = max(0, min(99, v))
            try:
                var.set(v)
            except tk.TclError:
                pass
            vals.append(v)
        return vals

    def _on_find_context_change(self):
        self._find_update_context_state()
        if self.find_filter_var.get():
            self._find_refresh()

    def _on_find_key(self, event=None):
        if event is not None and getattr(event, "keysym", "") in ("Return", "KP_Enter", "Escape", "F3"):
            return
        if self._find_after is not None:
            try:
                self.win.after_cancel(self._find_after)
            except tk.TclError:
                pass
        self._find_after = self.win.after(140, self._find_refresh)

    def _show_find_bar(self):
        if not self.find_bar.winfo_ismapped():
            self.find_bar.pack(fill=tk.X, padx=6, pady=(0, 3), before=self.panes)
        self._find_update_context_state()
        self._schedule_find_entry_fit()
        self.find_entry.focus_set()
        try:
            self.find_entry.selection_range(0, tk.END)
        except tk.TclError:
            pass
        self._find_refresh()

    def _hide_find_bar(self):
        try:
            self.find_filter_var.set(False)
            self._find_update_context_state()
            self._find_restore_all()
            self.find_bar.pack_forget()
        except tk.TclError:
            pass
        self._find_clear_tags()
        self.find_count.config(text="")
        try:
            self.tree.focus_set()
        except tk.TclError:
            pass

    def _toggle_find_bar(self):
        if self.find_bar.winfo_ismapped():
            self._hide_find_bar()
        else:
            self._show_find_bar()

    def _find_clear_tags(self):
        for i in list(getattr(self, "_find_tagged_rows", ())):
            iid = str(i)
            if not self.tree.exists(iid):
                continue
            tags = [t for t in self.tree.item(iid, "tags")
                    if t not in ("find_match", "find_context")]
            try:
                self.tree.item(iid, tags=tuple(tags))
            except tk.TclError:
                pass
        self._find_tagged_rows = []

    def _find_restore_all(self):
        for iid in list(getattr(self, "_find_detached_ids", ())):
            if self.tree.exists(iid):
                try:
                    self.tree.reattach(iid, "", "end")
                except tk.TclError:
                    pass
        self._find_detached_ids.clear()
        # Reattach 会把行追加到末尾，按原始行号重新排回来。
        for i in range(len(self.entries)):
            iid = str(i)
            if self.tree.exists(iid):
                try:
                    self.tree.move(iid, "", i)
                except tk.TclError:
                    pass

    def _on_find_filter_toggle(self):
        if self.find_filter_var.get() and (self._cell_edit is not None or self.timeline.draft):
            self.find_filter_var.set(False)
            self._say("有未提交的编辑或时间轴草稿，暂不能筛选字幕表")
            self._find_update_context_state()
            self._find_restore_all()
            return
        self._find_update_context_state()
        self._find_refresh()

    def _find_context_visible_rows(self):
        if not self._find_matches:
            return []
        before, after = self._find_ctx_values()
        n = len(self.entries)
        ranges = []
        for i in self._find_matches:
            lo = max(0, i - before)
            hi = min(n - 1, i + after)
            if ranges and lo <= ranges[-1][1] + 1:
                ranges[-1] = (ranges[-1][0], max(ranges[-1][1], hi))
            else:
                ranges.append((lo, hi))
        rows = []
        for lo, hi in ranges:
            rows.extend(range(lo, hi + 1))
        return [i for i in rows if self._row_visible_for_filter(i)]

    def _find_apply_filter(self):
        if not self.find_filter_var.get():
            self._find_restore_all()
            return
        if self._cell_edit is not None or self.timeline.draft:
            self.find_filter_var.set(False)
            self._say("有未提交的编辑或时间轴草稿，已取消筛选")
            self._find_update_context_state()
            self._find_restore_all()
            return
        keep = set(self._find_visible_rows)
        for i in range(len(self.entries)):
            iid = str(i)
            if not self.tree.exists(iid):
                continue
            try:
                if i in keep:
                    self.tree.reattach(iid, "", "end")
                    self._find_detached_ids.discard(iid)
                else:
                    self.tree.detach(iid)
                    self._find_detached_ids.add(iid)
            except tk.TclError:
                pass

    @staticmethod
    def _find_norm_text(value) -> str:
        # NFKC 处理全角/半角，折叠空白，便于跨行和不同输入法匹配。
        text = unicodedata.normalize("NFKC", str(value or ""))
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def _find_punct_norm(value) -> str:
        """普通查找用：标点、引号、连字符等不参与匹配，只比较词。"""
        text = unicodedata.normalize("NFKC", str(value or ""))
        text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
        text = text.replace("_", " ")
        return re.sub(r"\s+", " ", text).strip()

    def _find_refresh(self):
        self._find_after = None
        self._find_clear_tags()
        try:
            query = self.find_entry.get().strip()
        except tk.TclError:
            query = self.find_var.get().strip()
        self._find_matches = []
        self._find_visible_rows = []
        self._find_index = -1
        if not query:
            self.find_filter_var.set(False)
            self._find_update_context_state()
            self._find_restore_all()
            self.find_count.config(text="0/0")
            return
        try:
            mode = self.find_mode_box.get() or self.find_mode_var.get()
            scope = self.find_scope_box.get() or self.find_scope_var.get()
        except tk.TclError:
            mode = self.find_mode_var.get()
            scope = self.find_scope_var.get()
        query_norm = self._find_norm_text(query)
        query_punct = self._find_punct_norm(query)
        regex = None
        regex_norm = None
        if mode == "正则":
            try:
                regex = re.compile(query, re.IGNORECASE | re.UNICODE | re.MULTILINE)
                if query_norm != query:
                    regex_norm = re.compile(query_norm, re.IGNORECASE | re.UNICODE | re.MULTILINE)
            except re.error as exc:
                self.find_filter_var.set(False)
                self._find_update_context_state()
                self._find_restore_all()
                self.find_count.config(text="正则错误")
                self._say(f"查找正则错误：{exc}")
                return
        for i, e in enumerate(self.entries):
            if not self._row_visible_for_filter(i):
                continue
            primary, secondary = self._split_text(e.get("text", ""))
            if scope == "原文":
                target = primary
            elif scope == "译文":
                target = secondary
            else:
                target = primary + "\n" + secondary
            target_norm = self._find_norm_text(target)
            target_punct = self._find_punct_norm(target)
            if not query_punct:
                hit = False
            elif mode == "正则":
                hit = bool(regex.search(target)) or bool(regex.search(target_norm))
                if not hit and regex_norm is not None:
                    hit = bool(regex_norm.search(target_norm))
            elif mode == "精确":
                # 精确词匹配：单词两侧的标点不参与比较。
                if query_punct.isascii():
                    pattern = r"(?<!\w)" + re.escape(query_punct) + r"(?!\w)"
                    hit = bool(re.search(pattern, target_punct, re.IGNORECASE))
                else:
                    hit = query_punct.casefold() in target_punct.casefold()
            else:
                hit = (query_norm.casefold() in target_norm.casefold()
                       or query_punct.casefold() in target_punct.casefold())
            if hit:
                self._find_matches.append(i)

        self._find_visible_rows = (self._find_context_visible_rows()
                                   if self.find_filter_var.get()
                                   else list(self._find_matches))
        match_set = set(self._find_matches)
        for i in self._find_visible_rows:
            iid = str(i)
            if not self.tree.exists(iid):
                continue
            tag = "find_match" if i in match_set else "find_context"
            tags = list(self.tree.item(iid, "tags"))
            if tag not in tags:
                tags.append(tag)
                self.tree.item(iid, tags=tuple(tags))
            self._find_tagged_rows.append(i)
        self._find_apply_filter()
        try:
            ctx_before, ctx_after = self._find_ctx_values()
            elog.log(f"查找刷新: mode={mode} scope={scope} matches={len(self._find_matches)} "
                     f"visible={len(self._find_visible_rows)} filter={self.find_filter_var.get()} "
                     f"ctx=上{ctx_before}/下{ctx_after}")
        except Exception:
            pass
        self.find_count.config(text=f"0/{len(self._find_matches)}")
        if not self._find_matches:
            self._say("查找：没有匹配")
        elif self.find_filter_var.get():
            self._say(f"查找：{len(self._find_matches)} 条匹配，显示 {len(self._find_visible_rows)} 行")
        else:
            self._say(f"查找：找到 {len(self._find_matches)} 条")

    def _sync_find_index_from_selection(self):
        if not (getattr(self, "find_bar", None) is not None
                and self.find_bar.winfo_ismapped()
                and self.find_filter_var.get()):
            return
        sel = self.tree.selection()
        if len(sel) != 1:
            return
        try:
            idx = self._find_matches.index(int(sel[0]))
        except (ValueError, TypeError):
            return
        self._find_index = idx
        self.find_count.config(text=f"{idx + 1}/{len(self._find_matches)}")
        try:
            elog.log(f"查找调试 选中同步: row={sel[0]} index={idx} count={idx + 1}/{len(self._find_matches)}")
        except Exception:
            pass

    def _on_find_tree_click(self, event):
        # 鼠标点选结果行后，同步当前锚点，否则下一次 ↑/↓ 会从旧位置开始。
        if not (getattr(self, "find_bar", None) is not None
                and self.find_bar.winfo_ismapped()
                and self.find_filter_var.get()):
            return None
        iid = self.tree.identify_row(event.y)
        if not iid:
            return None
        try:
            idx = self._find_matches.index(int(iid))
        except (ValueError, TypeError):
            return None
        self._find_index = idx
        self.find_count.config(text=f"{idx + 1}/{len(self._find_matches)}")
        try:
            elog.log(f"查找调试 鼠标点击: row={iid} index={idx} count={idx + 1}/{len(self._find_matches)}")
        except Exception:
            pass
        return None

    def _find_jump_to_row(self, row: int, anchor_idx=None):
        if self._cell_edit is not None:
            self._say("请先完成当前单元格编辑")
            return False
        draft = self.timeline.draft
        if draft is not None and draft.get("i") != row:
            self._say("当前有未提交的时间轴草稿，请先 G 提交或 Esc 放弃")
            return False
        eng = self.engine
        was_playing = bool(eng and eng.alive and getattr(eng, "paused", None) is False)
        was_special = bool(
            self._preview is not None
            or self._f6_audio is not None
            or self._end_paused
            or self._gap_after is not None
        )
        if eng and eng.alive:
            try:
                eng.command("set", "pause", "yes")
            except Exception:
                pass
        if anchor_idx is not None:
            self._find_index = anchor_idx
            self.find_count.config(text=f"{anchor_idx + 1}/{len(self._find_matches)}")
            status_prefix = f"查找 {anchor_idx + 1}/{len(self._find_matches)}"
        else:
            self.find_count.config(text=f"上下文/{len(self._find_matches)}")
            status_prefix = "上下文"
        try:
            elog.log(f"查找调试 跳转: row={row} anchor={anchor_idx} "
                     f"visible={len(self._find_visible_rows)}")
        except Exception:
            pass
        self.tree.selection_set(str(row))
        self.tree.focus(str(row))
        self.tree.see(str(row))
        primary, _secondary = self._split_text(self.entries[row].get("text", ""))
        snippet = " ".join(primary.split())
        if len(snippet) > 80:
            snippet = snippet[:77] + "..."
        self._say(f"{status_prefix}：{snippet}")
        try:
            self.tree.focus_set()
        except tk.TclError:
            pass
        # 跳转前暂停 -> 跳转后仍暂停；跳转前正常播放 -> 恢复播放。
        if was_playing and not was_special and eng and eng.alive:
            try:
                eng.command("set", "pause", "no")
            except Exception:
                pass
        return True

    def _find_nav(self, delta: int):
        if not self.find_bar.winfo_ismapped():
            return
        try:
            query = self.find_entry.get().strip()
            if not query:
                return
            self.find_entry.remember(query)
        except tk.TclError:
            if not self.find_var.get().strip():
                return
        if not self._find_matches:
            self._find_refresh()
        if not self._find_matches:
            return
        if len(self._find_matches) == 1:
            new_idx = 0
        elif self._find_index < 0:
            new_idx = 0 if delta > 0 else len(self._find_matches) - 1
        else:
            new_idx = (self._find_index + delta) % len(self._find_matches)
        self._find_jump_to_row(self._find_matches[new_idx], new_idx)

    def _find_step_visible(self, step: int):
        if not self._find_visible_rows:
            return
        visible = self._find_visible_rows
        sel = self.tree.selection()
        current = None
        if len(sel) == 1:
            try:
                cur = int(sel[0])
                if cur in visible:
                    current = cur
            except (TypeError, ValueError):
                current = None
        if current is None:
            new_idx = 0 if step > 0 else len(visible) - 1
        else:
            idx = visible.index(current)
            new_idx = max(0, min(len(visible) - 1, idx + step))
        row = visible[new_idx]
        anchor_idx = self._find_matches.index(row) if row in self._find_matches else None
        self._find_jump_to_row(row, anchor_idx)

    # ---------- 查找/替换 ----------
    def show_replace_dialog(self):
        dlg = getattr(self, '_replace_dialog', None)
        try:
            if dlg is not None and dlg.win.winfo_exists():
                dlg.reveal()
                return
        except tk.TclError:
            pass
        try:
            dlg = ReplaceDialog(
                self, on_close=self._on_replace_dialog_closed,
                geometry=str(self.get_pref('replace_geometry', '') or ''),
                on_geometry=lambda g: self.set_pref('replace_geometry', g))
            self._replace_dialog = dlg
        except Exception as exc:
            try:
                messagebox.showerror('查找和替换', f'打开替换窗口失败：\n{exc}', parent=self.win)
            except Exception:
                pass

    def _on_replace_dialog_closed(self):
        self._replace_dialog = None

    def replace_locate_row(self, row: int, index: int, total: int) -> bool:
        """替换窗口定位匹配行；只选中并滚动，不跳播放头。"""
        if self._cell_edit is not None:
            self._say('请先完成当前单元格编辑')
            return False
        draft = self.timeline.draft
        if draft is not None and draft.get('i') != row:
            self._say('当前有未提交的时间轴草稿，请先 G 提交或 Esc 放弃')
            return False
        if not self.tree.exists(str(row)):
            self._say('该匹配行当前被筛选隐藏')
            return False
        try:
            self.tree.selection_set(str(row))
            self.tree.focus(str(row))
            self.tree.see(str(row))
            self._center_row(str(row))
        except tk.TclError:
            return False
        self._say(f"替换查找 {index + 1}/{total}：第 {row + 1} 行")
        return True

    def apply_text_replacements(self, updates, label='查找替换') -> int:
        """批量改文字：一个撤销点，不重建表格结构，统一刷新字幕/查词/音标。"""
        updates = [(int(i), str(text)) for i, text in (updates or [])
                   if 0 <= int(i) < len(self.entries)]
        updates = [(i, text) for i, text in updates
                   if text != self.entries[i].get('text', '')]
        if not updates:
            return 0
        if self._cell_edit is not None:
            self._say('请先完成当前单元格编辑')
            return 0
        if self.timeline.draft is not None:
            self._say('当前有未提交的时间轴草稿，请先 G 提交或 Esc 放弃')
            return 0
        self._push_undo(label)
        hold = self._held_entry()
        for i, text in updates:
            self.entries[i]['text'] = text
        self.timeline.data_changed()
        self._set_dirty(True)
        # 批量替换时不要逐行重算“超限行”高亮：那会对全部字幕重复扫描。
        # 先把改动行显示更新完，最后统一计算一次。
        for i, _text in updates:
            self._refresh_row(i, refresh_limits=False)
        self._refresh_subtitle_limit_highlights()
        self.timeline.request_redraw()
        self._sync_loop(keep_hold=bool(hold))
        self._reload_sub_in_mpv()
        if (getattr(self, '_lookup_dlg', None) is not None
                or getattr(self, '_embedded_dlg', None) is not None):
            self._lookup_rows = None
            self._refresh_lookup_from_active()
        if (getattr(self, 'find_bar', None) is not None
                and self.find_bar.winfo_ismapped()):
            self._find_refresh()
        self._say(f'{label}：已更新 {len(updates)} 行（Ctrl+Z 可撤销）')
        return len(updates)

    def _show_file_menu(self):
        m = tk.Menu(self.win, tearoff=0)
        if self.project_id:
            m.add_command(label="从项目重新载入", command=self.reload_project)
            m.add_command(label="同步回主程序项目", command=self.sync_to_project)
            m.add_command(label="打开所在文件夹", command=self.open_current_folder)
            m.add_separator()
        else:
            m.add_command(label="打开视频", command=self.open_video)
            m.add_command(label="打开字幕", command=self.open_srt)
            m.add_command(label="打开所在文件夹", command=self.open_current_folder)
            rec = tk.Menu(m, tearoff=0)
            rec.add_command(label="自动保存", command=lambda: self._show_recovery_dialog('auto'))
            rec.add_command(label="自动备份", command=lambda: self._show_recovery_dialog('backup'))
            m.add_cascade(label="恢复", menu=rec)
            m.add_cascade(label="最近打开", menu=self._build_recent_menu(m))
            m.add_separator()
        tools = tk.Menu(m, tearoff=0)
        tools.add_command(label="提取音频", command=lambda: self._open_editor_tool("audio"))
        tools.add_command(label="语音识别", command=self.transcribe_current_video)
        tools.add_command(label="硬字幕 OCR", command=self.start_hardsub_ocr)
        if self._hardsub_ocr_job is not None:
            tools.add_command(label="停止硬字幕 OCR", command=self.cancel_hardsub_ocr)
        elif self._hardsub_ocr_selecting:
            tools.add_command(label="取消 OCR 框选", command=self.cancel_hardsub_ocr)
        tools.add_command(
            label="影子跟读", command=self.open_shadowing,
            state="normal" if (self.video_path and self.entries) else "disabled")
        tools.add_command(label="AI 校对…", command=self.open_subtitle_ai)
        tools.add_command(label="AI 翻译…", command=self.open_subtitle_translate)
        tools.add_command(label="网页 AI", command=self.open_web_ai)
        tools.add_command(label="文本清理…", command=self.open_cleanup_dialog)
        tools.add_command(label="删除全部译文…", command=self.delete_all_translations)
        tools.add_command(label="原文/译文互换…", command=self.swap_primary_secondary)
        tools.add_command(label="字幕功能", command=lambda: self._open_editor_tool("subtitle"))
        tools.add_separator()
        tools.add_command(label="片段合并", command=lambda: self._open_editor_tool("merge"))
        tools.add_separator()
        tools.add_command(label="学习统计…", command=self.open_learning_stats)
        m.add_cascade(label="工具", menu=tools)
        m.add_separator()
        m.add_command(label="保存字幕", accelerator="Ctrl+S", command=self.save)
        m.add_command(label="其它格式导出", command=self.export_ruby_formats,
                      state="normal" if self.entries else "disabled")
        if not self.project_id:
            m.add_command(label="另存为srt", accelerator="Ctrl+Shift+S", command=self.save_as)
            m.add_command(label="另存为ass", command=self.save_as_ass,
                          state="normal" if (self.entries or self.srt_path) else "disabled")
            m.add_command(label="重新生成全部音标", command=self.regenerate_all_ruby,
                          state="normal" if self.entries else "disabled")
            m.add_command(label="存为项目", command=self.save_as_project)
        self._last_file_menu = m                     # 保留引用，便于测试读取
        b = self.btn_file
        try:
            m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())
        finally:
            m.grab_release()

    # ---------- 主程序项目模式（C1：单项目、显式同步） ----------
    def _load_project_context_deferred(self, ctx):
        """窗口先绘制，再把项目载入放到下一轮事件循环，避免首帧空白几秒。"""
        if self._closed:
            return
        try:
            self.load_project_context(ctx)
        except Exception as e:
            elog.log(f"载入项目失败: {e}")
            messagebox.showerror("打开项目失败", f"无法载入项目：\n{e}", parent=self.win)

    def load_project_context(self, ctx):
        """从主程序项目载入：entries 来自数据库（不是项目 SRT），每条带 seg_id"""
        self._save_frame_intervals()
        self._cancel_preview()
        self._cancel_gap()
        self._cancel_once_clear()
        self.loop_on = False
        self._loop_line = -1
        self._loop_range_set = None
        self._end_paused = False
        project = ctx['project']
        self.project_id = project.id
        self.project_name = project.name
        self.project_srt_path = project.subtitle_path or ''
        self.srt_path = self.project_srt_path
        self._project_baseline = dict(ctx.get('baseline') or {})
        self._project_fp = ctx.get('fingerprint', '')
        self._project_cb = ctx.get('on_synced')
        self.encoding, self.newline = 'utf-8-sig', '\n'
        if self.srt_path and os.path.isfile(self.srt_path):
            try:
                _entries, self.encoding, self.newline = srt_io.read_srt(self.srt_path)
            except Exception:
                pass
        self.timeline.clear_draft()
        self.entries[:] = [dict(e) for e in ctx.get('entries', [])]
        self._invalidate_stats_language()
        self._load_learned_marks()
        self._clear_history()
        self._update_undo_buttons()
        self.timeline.data_changed()
        self.timeline.select(-1)
        self._attach_frame_intervals()
        self.dirty = False
        self.project_dirty = False
        self._unsaved_source = False
        self._last_row = -1
        self._update_title()
        self._refill_tree()
        self.timeline.set_view_start(0)
        self._ruby_ass_path = ''
        self._ruby_key = ''
        self._ruby_rows = []
        self._ruby_overrides_snapshot = []
        if self.srt_path and os.path.isfile(self.srt_path):
            self._init_cached_ruby(self.srt_path)
        self._load_video(project.video_path)
        self.timeline.request_redraw()
        self._reload_sub_in_mpv()
        self._maybe_offer_autosave()
        self._say(f"已绑定项目：{project.name}（{len(self.entries)} 条）　"
                  f"改完用“文件 → 同步回主程序项目”写回；Ctrl+S 只写 SRT")
        focus = ctx.get('focus_segment_id')
        if focus is not None:
            self.win.after(0, lambda: self.focus_segment(focus))

    def focus_segment(self, seg_id):
        """主程序右键“打开编辑器”定位到指定片段：选中、跳句首、整块进波形"""
        try:
            target = int(seg_id)
        except (TypeError, ValueError):
            target = seg_id
        for i, entry in enumerate(self.entries):
            if entry.get('seg_id') != target:
                continue
            self.tree.selection_set(str(i))
            self.tree.focus(str(i))
            self.tree.see(str(i))
            self._center_row(str(i))
            try:
                a, b = self.timeline._current_range(i)
                self.timeline.ensure_range_visible(a, b)
            except (IndexError, TypeError):
                pass
            t = float(entry['start'])
            if self.engine and self.engine.alive and not self.engine.file_loaded:
                # 刚打开项目时文件可能还没加载完：等 file-loaded 后再 seek，避免被 0 点覆盖
                self._pending_open = {'seek': t}
            self._jump_to(t)
            self._highlight_row(t)
            return True
        self._say(f"项目里没有找到片段 id={seg_id}")
        return False

    def reload_project(self):
        if not self.project_id:
            return
        if self.project_dirty and not messagebox.askyesno(
                "重新载入项目", "还有未同步回主程序的改动，重新载入会丢失。继续吗？",
                icon='warning', default=messagebox.NO, parent=self.win):
            return
        from ui.editor.project_bridge import load_project_context
        try:
            ctx = load_project_context(self.project_id, on_synced=self._project_cb)
        except Exception as e:
            messagebox.showerror("重新载入失败", str(e), parent=self.win)
            return
        self.load_project_context(ctx)
        self._say("已从主程序重新载入项目")

    def sync_to_project(self) -> bool:
        """把编辑器内容按 id diff 写回主程序项目（事务 + 备份 + 重写项目 SRT）"""
        if not self._confirm_overlap_export('同步回主程序项目'):
            return False
        if not self.project_id:
            return False
        from ui.editor.project_bridge import (backup_database, current_fingerprint,
                                              make_sync_plan, rebuild_baseline)
        from database.manager import db_manager
        project = db_manager.get_project(self.project_id)
        if project is None:
            messagebox.showerror("同步失败", "这个项目已经在主程序里被删除了，无法同步。", parent=self.win)
            return False
        try:
            same_video = (not project.video_path or not self.video_path or
                          os.path.normcase(os.path.abspath(project.video_path)) ==
                          os.path.normcase(os.path.abspath(self.video_path)))
        except OSError:
            same_video = True
        if not same_video:
            messagebox.showerror(
                "项目已变更",
                "主程序里这个项目的视频路径已经变了，编辑器里的时间轴可能对不上。\n\n"
                "请关闭编辑器，重新从项目打开后再改。", parent=self.win)
            return False
        if self.project_srt_path and project.subtitle_path != self.project_srt_path:
            self.project_srt_path = project.subtitle_path
        try:
            current = current_fingerprint(self.project_id)
        except Exception as e:
            messagebox.showerror("同步失败", f"读取项目失败：\n{e}", parent=self.win)
            return False
        overwrite = current != self._project_fp
        if overwrite:
            if not messagebox.askyesno(
                    "项目已被修改",
                    "编辑器打开期间，主程序里这个项目已经被修改。\n\n"
                    "继续同步会用编辑器里的内容覆盖这些修改（先备份数据库）。是否继续？",
                    icon='warning', default=messagebox.NO, parent=self.win):
                self._say("已取消同步（项目在主程序里被修改过）")
                return False
        effective_baseline = self._project_baseline
        if overwrite:
            # 覆盖时不能拿“打开编辑器时”的旧基线做 diff，否则主程序新增的行
            # 不会被删、没在编辑器里改过的行也覆盖不回去。改用当前 DB 做基线。
            try:
                from ui.editor.project_bridge import baseline_from_segments
                current_segments = db_manager.get_all_segments_by_project(self.project_id)
                effective_baseline = baseline_from_segments(current_segments)
            except Exception as e:
                messagebox.showerror("同步失败", f"读取当前项目失败：\n{e}", parent=self.win)
                return False
            missing = [e.get('seg_id') for e in self.entries
                       if e.get('seg_id') is not None and e.get('seg_id') not in effective_baseline]
            if missing:
                messagebox.showerror(
                    "无法覆盖",
                    "主程序已经删除了编辑器里仍存在的片段（id："
                    + "、".join(str(x) for x in missing[:10])
                    + ("…" if len(missing) > 10 else "")
                    + "）。\n\n请先点“文件 → 从项目重新载入”，再重新修改。",
                    parent=self.win)
                return False
        try:
            plan = make_sync_plan(self.entries, effective_baseline)
        except ValueError as e:
            messagebox.showerror("同步失败", str(e), parent=self.win)
            return False
        c = plan['counts']
        if sum(c.values()) == 0:
            # 没有 DB 改动也要把项目 SRT 按数据库重写一遍：
            # 例如 Ctrl+S 写入了未同步的内容、随后又改回原样，SRT 会和 DB 不一致。
            try:
                from database.manager import db_manager
                from ui.editor.project_bridge import segment_to_entry
                if self.project_srt_path:
                    segs = db_manager.get_all_segments_by_project(self.project_id)
                    srt_io.write_srt(self.project_srt_path,
                                     [segment_to_entry(s) for s in segs],
                                     self.encoding, self.newline, backup=True)
            except Exception as e:
                self._say(f"没有数据库改动，但项目 SRT 重写失败：{e}")
            else:
                self._say("没有需要同步的改动（项目 SRT 已按数据库重写）")
            self.dirty = False
            self.project_dirty = False
            self._update_title()
            return True
        if not messagebox.askyesno(
                "同步回主程序项目",
                f"修改 {c['update']} 条、新增 {c['insert']} 条、删除 {c['delete']} 条。\n\n"
                f"将写回项目并重写字幕文件，写前备份数据库。继续吗？",
                icon='question', default=messagebox.NO, parent=self.win):
            return False
        from database.manager import db_manager
        bak = backup_database(db_manager.db_path)
        if not bak:
            messagebox.showerror(
                "同步取消",
                "数据库备份失败，为安全起见本次没有写入。\n"
                "请检查程序目录的写权限后重试。", parent=self.win)
            return False
        try:
            new_ids = db_manager.apply_segment_sync(
                self.project_id, plan['updates'], plan['inserts'], plan['deletes'])
        except Exception as e:
            messagebox.showerror("同步失败", f"数据库没有改动（事务已回滚）：\n{e}", parent=self.win)
            return False
        pending = [e for e in self.entries if e.get('seg_id') is None]
        if len(pending) != len(new_ids):
            messagebox.showerror(
                "同步异常",
                f"新增行数不一致：编辑器 {len(pending)} 条，数据库返回 {len(new_ids)} 条。\n"
                f"数据库已更新，请点“文件 → 从项目重新载入”核对。", parent=self.win)
            self.project_dirty = True
            return False
        for entry, sid in zip(pending, new_ids):
            entry['seg_id'] = sid
        srt_err = None
        segments = None
        try:
            from ui.editor.project_bridge import segment_to_entry
            _segments, baseline, fp = rebuild_baseline(self.project_id)
            segments = _segments
            self._project_baseline = baseline
            self._project_fp = fp
        except Exception as e:
            self._project_baseline = {}
            self._project_fp = ''
            srt_err = e
        try:
            if self.project_srt_path:
                srt_entries = ([segment_to_entry(s) for s in segments]
                               if segments is not None else self.entries)
                srt_io.write_srt(self.project_srt_path, srt_entries,
                                 self.encoding, self.newline, backup=True)
        except Exception as e:
            srt_err = srt_err or e
        # 数据库已同步；如果项目 SRT 写入失败，必须保留脏标记，提醒用户再用 Ctrl+S 重写。
        self.dirty = bool(srt_err)
        self.project_dirty = False
        self._unsaved_source = False
        if not srt_err:
            self._autosave.clear(self.srt_path, self.project_id)
            self._clear_history()
            self._update_undo_buttons()
        self._update_title()
        msg = f"已同步：修改 {c['update']}、新增 {c['insert']}、删除 {c['delete']}"
        if bak:
            msg += f"（数据库备份：{os.path.basename(bak)}）"
        if srt_err:
            msg += f"；但项目 SRT 写入失败：{srt_err}"
            messagebox.showwarning("字幕文件写入失败",
                                   f"数据库已更新，但项目 SRT 写入失败：\n{srt_err}\n\n"
                                   f"可以稍后按 Ctrl+S 重写该文件。", parent=self.win)
        self._say(msg)
        if self._project_cb:
            try:
                self._project_cb(self.project_id)
            except Exception as e:
                elog.log(f"主程序刷新失败: {e}")
        return True

    # ---------- 最近打开（以字幕文件为单位，附带当时的视频） ----------
    RECENT_KEEP = 20
    RECENT_SHOW = 10

    def _add_recent(self, srt_path: str):
        """成功载入 / 保存字幕后记录；同一字幕去重并移到最前"""
        try:
            if not srt_path:
                return
            srt = os.path.normpath(srt_path)
            items = [it for it in self._prefs.get('recent', [])
                     if isinstance(it, dict) and os.path.normcase(it.get('srt', '')) != os.path.normcase(srt)]
            items.insert(0, {'srt': srt, 'video': os.path.normpath(self.video_path) if self.video_path else ''})
            self.set_pref('recent', items[:self.RECENT_KEEP])
        except Exception as e:
            print(f"[字幕编辑器] 记录最近打开失败: {e}")

    def _build_recent_menu(self, parent_menu):
        sub = tk.Menu(parent_menu, tearoff=0)
        items = [it for it in self._prefs.get('recent', []) if isinstance(it, dict) and it.get('srt')][:self.RECENT_SHOW]
        if not items:
            sub.add_command(label="(无)", state='disabled')
            return sub
        names = [os.path.basename(it['srt']) for it in items]
        paths = []
        for it, name in zip(items, names):
            label = name
            if names.count(name) > 1:                          # 同名不同目录：加上所在文件夹以区分
                label = f"{name}  ({os.path.basename(os.path.dirname(it['srt']))})"
            exists = os.path.isfile(it['srt'])
            sub.add_command(label=label, state='normal' if exists else 'disabled',
                            command=lambda it=it: self.open_recent(it))
            paths.append(it['srt'] + ('' if exists else '  [文件不存在]'))

        def on_select(_e=None):
            try:
                idx = sub.index('active')
                if isinstance(idx, int) and 0 <= idx < len(paths):
                    self._say(paths[idx])
            except tk.TclError:
                pass
        sub.bind('<<MenuSelect>>', on_select)
        sub.add_separator()
        sub.add_command(label="清空历史", command=lambda: self.set_pref('recent', []))
        return sub

    def open_recent(self, item: dict):
        srt, video = item.get('srt', ''), item.get('video', '')
        if not os.path.isfile(srt):
            self._say("字幕文件已不存在")
            return
        if not self._confirm_discard():
            return
        if video and os.path.isfile(video):
            if os.path.normcase(os.path.normpath(video)) != os.path.normcase(os.path.normpath(self.video_path or '')):
                self._load_video(video)
            else:
                self._restore_current_video_progress()
            self._load_srt(srt)
        else:
            self._load_srt(srt)
            self._say(f"已载入 {os.path.basename(srt)}；" + ("配对的视频已不存在" if video else "没有配对的视频"))

    def open_video(self):
        path = filedialog.askopenfilename(parent=self.win, title="选择视频", filetypes=VIDEO_TYPES)
        if not path:
            return
        if not self._confirm_discard():
            return
        elog.log(f"打开视频: {path}; 当前字幕={self.srt_path!r}")
        current_ass = (str(self.srt_path or '').lower().endswith('.ass')
                       and os.path.isfile(self.srt_path))
        self._load_video(path)
        if current_ass:
            elog.log(f"打开视频后保留当前 ASS 字幕: {self.srt_path}")
            self._say(f"已载入视频；保留当前音标字幕：{os.path.basename(self.srt_path)}")
            return
        base = os.path.splitext(path)[0]
        for ext in ('.srt',):
            if os.path.isfile(base + ext):
                elog.log(f"打开视频后自动载入同名 SRT: {base + ext}")
                self._load_srt(base + ext)
                return
        self._load_srt('')
        self._say("没有找到同名 SRT，当前字幕为空；可用“打开字幕”选择文件。")

    def open_srt(self):
        path = filedialog.askopenfilename(parent=self.win, title="选择字幕",
                                          filetypes=[("字幕文件", "*.srt *.ass"), ("SRT 字幕", "*.srt"), ("ASS 字幕", "*.ass"), ("所有文件", "*.*")])
        if not path or not self._confirm_discard():
            return
        self._load_srt(path)

    # ---------- 拖拽导入视频 / 字幕 ----------
    def _setup_file_drop(self):
        """把编辑器窗口、字幕表、波形注册成文件拖放目标。"""
        if not DND_AVAILABLE or not _DND_FILES:
            return
        targets = (self.win, self.tree, self.timeline.canvas, self.status)
        ok = False
        for w in targets:
            if not hasattr(w, 'drop_target_register'):
                continue
            try:
                w.drop_target_register(_DND_FILES)
                w.dnd_bind('<<Drop>>', self._on_file_drop)
                ok = True
            except Exception:
                continue
        self._dnd_ready = ok
        if ok:
            try:
                text = self.status.cget('text').rstrip('。')
                self.status.config(text=text + "；也可把视频或 .srt / .ass 字幕拖进窗口。")
            except tk.TclError:
                pass

    def _parse_drop_paths(self, data):
        """解析 tkinterdnd2 的 Tcl 列表；兼容带空格、中文和 file:// URI。"""
        try:
            values = list(self.win.tk.splitlist(str(data)))
        except Exception:
            values = [str(data)]
        out, seen = [], set()
        for value in values:
            p = str(value).strip().strip('"')
            if p.startswith('file://'):
                try:
                    from urllib.parse import unquote, urlparse
                    u = urlparse(p)
                    p = unquote(u.path)
                    if u.netloc:
                        p = '//' + u.netloc + p
                    if os.name == 'nt' and p.startswith('/') and len(p) > 2 and p[2] == ':':
                        p = p[1:]
                except Exception:
                    pass
            p = os.path.normpath(os.path.expanduser(p))
            if not os.path.isfile(p):
                continue
            key = os.path.normcase(os.path.abspath(p))
            if key not in seen:
                seen.add(key)
                out.append(p)
        return out

    def _on_file_drop(self, event):
        """拖入 1 个视频/音频 + 最多 1 个字幕（SRT/ASS）；项目模式下禁止换文件。"""
        paths = self._parse_drop_paths(getattr(event, 'data', ''))
        if not paths:
            self._say("拖入的文件不存在或无法读取")
            return 'break'
        if self.project_id is not None:
            messagebox.showinfo(
                "项目模式",
                "当前编辑器已绑定项目，拖拽不能替换视频或字幕。\n\n"
                "请先关闭编辑器，再单独打开字幕文件后拖入。",
                parent=self.win)
            self._say("项目模式不支持拖拽导入")
            return 'break'

        videos, subs, bad = [], [], []
        for p in paths:
            ext = os.path.splitext(p)[1].lower()
            if ext in DROP_VIDEO_EXTS:
                videos.append(p)
            elif ext in ('.srt', '.ass'):
                subs.append(p)
            else:
                bad.append(p)
        if bad:
            names = '\n'.join(os.path.basename(p) for p in bad[:5])
            messagebox.showwarning(
                "不支持的格式",
                "只能拖入视频/音频或 .srt / .ass 字幕。\n\n不支持的项：\n" + names,
                parent=self.win)
            self._say("拖拽导入已取消：包含不支持的文件")
            return 'break'
        if len(videos) > 1 or len(subs) > 1:
            messagebox.showwarning(
                "一次一个",
                "一次只允许拖入一个视频/音频和一个 .srt / .ass 字幕。",
                parent=self.win)
            self._say("拖拽导入已取消：一次文件太多")
            return 'break'
        if not videos and not subs:
            self._say("拖入的文件不是可识别的视频或字幕")
            return 'break'

        # 单元格编辑先提交，再统一确认一次旧改动
        if self._cell_edit is not None and not self._end_cell_edit(commit=True):
            return 'break'
        if not self._confirm_discard():
            return 'break'

        try:
            self._cancel_preview()
            self._cancel_gap()
            self._cancel_once_clear()
            if videos:
                video = videos[0]
                current_ass = (not subs
                               and str(self.srt_path or '').lower().endswith('.ass')
                               and os.path.isfile(self.srt_path))
                self._load_video(video)
                if subs:
                    sub = subs[0]
                    self._load_srt(sub)
                    self._say(f"已拖入：{os.path.basename(video)} + {os.path.basename(sub)}")
                elif current_ass:
                    elog.log(f"拖入视频后保留当前 ASS 字幕: {self.srt_path}")
                    self._say(f"已拖入视频；保留当前音标字幕：{os.path.basename(self.srt_path)}")
                else:
                    base = os.path.splitext(video)[0]
                    paired = base + '.srt'
                    if not os.path.isfile(paired):
                        paired = base + '.ass'
                    if os.path.isfile(paired):
                        self._load_srt(paired)
                        self._say(f"已拖入视频，并载入同名字幕：{os.path.basename(paired)}")
                    else:
                        self._load_srt('')
                        self._say("已拖入视频；没有找到同名字幕，可用“打开字幕”选择")
            else:
                sub = subs[0]
                self._load_srt(sub)
                suffix = "" if self.video_path else "（尚未打开视频）"
                self._say(f"已拖入字幕：{os.path.basename(sub)}{suffix}")
        except Exception as e:
            elog.log(f"拖拽导入失败: {e!r}")
            messagebox.showerror("拖拽导入失败", str(e), parent=self.win)
            self._say("拖拽导入失败")
        return 'break'

    def _load_srt(self, path: str):
        elog.log(f"载入字幕开始: path={path!r} 当前={self.srt_path!r}")
        self._ass_offset_applied = None
        self._ruby_ass_path = ''
        self._last_ruby_ass_path = ''
        self._ruby_manual_changed = False
        self._ruby_key = ''
        self._ruby_rows = []
        self._ruby_overrides_snapshot = []
        self._unsaved_source = False
        # 不要在这里保存：此时 video_path 可能已经是新视频，而 entries 还是旧/空表，
        # 会把新视频 scope 的区间数据覆盖成空，导致重启后帧级区间丢失。
        entries = []
        if path:
            try:
                if str(path).lower().endswith('.ass'):
                    entries = ass_io.read_ass(path)
                    self.encoding, self.newline = 'utf-8-sig', '\n'
                else:
                    entries, self.encoding, self.newline = srt_io.read_srt(path)
            except Exception as e:
                messagebox.showerror("读取字幕失败", str(e), parent=self.win)
                return
        else:
            self.encoding, self.newline = 'utf-8-sig', '\n'
        self.srt_path = path
        self._add_recent(path)
        self.timeline.clear_draft()
        self.entries[:] = entries
        if path or entries or self.video_path:
            self._ensure_editor_side_visible()
        self._invalidate_stats_language()
        self._load_learned_marks()
        self._clear_history()
        self._update_undo_buttons()
        self.timeline.data_changed()
        self.timeline.select(-1)
        self.dirty = False
        self._update_title()
        self._refill_tree()
        self._attach_frame_intervals()
        self._attach_bookmarks()
        self.timeline.request_redraw()
        if path:
            self._say(f"已载入{os.path.basename(path)}({len(self.entries)}条)")
        if path and str(path).lower().endswith('.ass'):
            self._init_imported_ass_ruby(path)
        elif path:
            self._init_cached_ruby(path)
        self._reload_sub_in_mpv()
        self.win.after(500, self._prewarm_ruby_worker)
        elog.log(f"载入字幕完成: path={self.srt_path!r} entries={len(self.entries)} encoding={self.encoding!r}")
        self._maybe_offer_autosave()

    @staticmethod
    def _video_progress_key(path: str) -> str:
        return os.path.normcase(os.path.abspath(os.path.expanduser(str(path or ''))))

    def _read_video_progress(self) -> dict:
        try:
            data = json.loads(self._video_progress_path.read_text(encoding='utf-8'))
            videos = data.get('videos') if isinstance(data, dict) else None
            if isinstance(videos, dict):
                return {str(k): v for k, v in videos.items() if isinstance(v, dict)}
        except Exception:
            pass
        return {}

    def _write_video_progress(self, changed_key: str = ''):
        """只更新当前视频 key，避免多个编辑器窗口整份覆盖彼此的进度。"""
        try:
            self._video_progress_path.parent.mkdir(parents=True, exist_ok=True)
            merged = self._read_video_progress()
            if changed_key:
                record = self._video_progress.get(changed_key)
                if isinstance(record, dict):
                    merged[changed_key] = record
                else:
                    merged.pop(changed_key, None)
            else:
                merged.update(self._video_progress)
            # 只保留最近 200 个视频，避免文件无限增长。
            items = sorted(merged.items(),
                           key=lambda item: float(item[1].get('updated') or 0),
                           reverse=True)[:200]
            self._video_progress = dict(items)
            payload = {'version': 1, 'videos': self._video_progress}
            tmp = self._video_progress_path.with_suffix('.json.tmp')
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                           encoding='utf-8')
            tmp.replace(self._video_progress_path)
        except Exception as e:
            elog.log(f"保存视频进度失败: {e!r}")

    def _video_resume_seconds(self, path: str) -> float:
        key = self._video_progress_key(path)
        record = self._video_progress.get(key)
        if not isinstance(record, dict):
            elog.log(f"[进度恢复] 无记录 key={key}")
            return 0.0
        try:
            pos = float(record.get('position') or 0)
            duration = float(record.get('duration') or 0)
        except (TypeError, ValueError):
            elog.log(f"[进度恢复] 记录无效 key={key} rec={record!r}")
            return 0.0
        if pos < 2.0:
            elog.log(f"[进度恢复] 跳过：片头不足2秒 key={key} pos={pos:.3f}")
            return 0.0
        if duration > 0 and pos >= duration - 3.0:
            elog.log(f"[进度恢复] 跳过：距片尾不足3秒 key={key} "
                     f"pos={pos:.3f} duration={duration:.3f}")
            return 0.0
        if duration > 0:
            pos = min(pos, max(0.0, duration - 1.0))
        elog.log(f"[进度恢复] 命中 key={key} pos={pos:.3f} duration={duration:.3f}")
        return pos

    def _refresh_last_pos_from_engine(self):
        """关闭/暂停保存前尽量取 mpv 的真实位置，避免刚 seek 完保存旧值。"""
        eng = self.engine
        if not (eng and getattr(eng, 'alive', False)):
            return
        guard = getattr(self, '_seek_guard', None)
        if guard is not None and time.time() < float(guard[1]):
            elog.log(f"[进度保存] seek_guard 内跳过真实位置读取 "
                     f"guard_until={float(guard[1]):.3f} last_pos={self._last_pos}")
            return
        try:
            raw = eng.get_position()
            pos = raw[0] if isinstance(raw, (tuple, list)) and raw else raw
            if pos is None:
                return
            pos = float(pos)
        except Exception:
            return
        old = float(self._last_pos or 0.0)
        # 刚打开视频时 mpv 可能还报 0；此时保留已恢复的位置，不能把进度清掉。
        if pos >= 1.0 or old < 1.0:
            self._last_pos = pos
            elog.log(f"视频实际位置: {pos:.3f}（保存用）")

    def _arm_progress_restore_guard(self, pos):
        try:
            pos = float(pos)
        except (TypeError, ValueError):
            return
        if pos > 0:
            self._progress_restore_pos = pos
            self._progress_restore_until = time.time() + 3.0
            self._progress_restore_logged = False

    def _save_video_progress(self, force: bool = False):
        path = str(self.video_path or '')
        if not path:
            return
        now = time.time()
        restore_pos = getattr(self, '_progress_restore_pos', None)
        if restore_pos is not None:
            if now < getattr(self, '_progress_restore_until', 0.0):
                if not getattr(self, '_progress_restore_logged', False):
                    elog.log(f"[进度保存] 恢复保护中，暂不覆盖 "
                             f"target={float(restore_pos):.3f} last={self._last_pos}")
                    self._progress_restore_logged = True
                # 恢复期间不要每轮轮询都触发 10 秒定时日志。
                self._progress_save_at = now
                return
            self._progress_restore_pos = None
            self._progress_restore_logged = False
        if not force and now - self._progress_save_at < 10.0:
            elog.log(f"[进度保存] 节流跳过 last={self._progress_save_at:.3f}")
            return
        if force:
            self._refresh_last_pos_from_engine()
        pos = float(self._last_pos or 0.0)
        if pos < 1.0:
            elog.log(f"[进度保存] 跳过：位置不足1秒 pos={pos:.3f} force={force}")
            return
        duration = float(getattr(self.timeline, 'duration', 0.0) or 0.0)
        key = self._video_progress_key(path)
        if duration > 0 and pos >= duration - 3.0:
            elog.log(f"[进度保存] 删除：距片尾不足3秒 key={key} "
                     f"pos={pos:.3f} duration={duration:.3f}")
            if key in self._video_progress:
                self._video_progress.pop(key, None)
                self._write_video_progress(key)
            self._progress_save_at = now
            return
        self._video_progress[key] = {
            'position': round(pos, 3),
            'duration': round(duration, 3),
            'updated': now,
        }
        self._progress_save_at = now
        self._write_video_progress(key)
        elog.log(f"[进度保存] 写入 key={key} pos={pos:.3f} "
                 f"duration={duration:.3f} force={force}")

    def _restore_current_video_progress(self):
        pos = self._video_resume_seconds(str(self.video_path or ''))
        if pos <= 0:
            return
        self._arm_progress_restore_guard(pos)
        self._last_pos = pos
        eng = self.engine
        if eng is not None and eng.alive and eng.file_loaded:
            try:
                eng.command("seek", pos, "absolute+exact")
                eng.command("set_property", "pause", True)
            except Exception:
                return
        else:
            self._pending_open = {'seek': pos}

    def _maybe_save_video_progress(self, pos, eng):
        if pos is None:
            return
        paused = getattr(eng, 'paused', None)
        if paused is True and self._progress_was_paused is not True:
            elog.log(f"[进度触发] 暂停 pos={float(pos):.3f}")
            self._save_video_progress(force=True)
        elif time.time() - self._progress_save_at >= 10.0:
            self._save_video_progress(force=True)
        self._progress_was_paused = paused

    def _load_video(self, path: str):
        self._save_video_progress(force=True)
        resume = self._video_resume_seconds(path)
        self._save_frame_intervals()
        elog.log(f"载入视频: {path}")
        elog.heartbeat('load_video')
        self.video_path = path
        self._ensure_video_pane_visible()
        self._ensure_editor_side_visible()
        self._refresh_settings_video_volume()
        self._attach_frame_intervals()
        self._attach_bookmarks()
        if self.envelope is not None:
            self.envelope.stop()
        self.envelope = None
        self.timeline.set_envelope(None)
        self.timeline.view_start = 0.0
        if find_tool('ffmpeg') is None:
            show_ffmpeg_missing(self.win)
        else:
            self.envelope = AudioEnvelope(path)
            self.envelope.gain_percentile = self.wave_gain_pref()
            self.envelope.start()
            elog.log("波形解码线程已启动")
            self.timeline.set_envelope(self.envelope)
            self.win.after(300, self._watch_envelope)
        self._auto_show_timeline_for_media()
        self._warned_dead = False
        self._pending_open = None
        self._last_pos = resume
        self._update_video_progress(resume, 0.0)
        self._progress_restore_pos = None
        self._progress_restore_until = 0.0
        if resume > 0:
            self._arm_progress_restore_guard(resume)
            if self.loop_on:
                # 加载后的早期 0/片头位置不能触发 _handoff 把循环目标
                # 从恢复行改到第 1 行。
                self._handoff_until = max(
                    getattr(self, '_handoff_until', 0.0), time.time() + 3.0)
                elog.log(f"[进度恢复] 行循环恢复保护 target={resume:.3f}")
        self._seek_guard = None
        self._preview = None
        self._preview_sub_hidden = False
        self._preview_sub_until = 0.0
        self._preview_sub_restore_until = 0.0
        self._loop_suspended = None
        self._once_wait = False
        self._once_line = -1
        self._end_paused = False
        self._lookup_last_play_row = -1
        self._lookup_manual_selection = False
        self.timeline.hold_active = None
        self.timeline.hold_playhead = None
        self._playback_speed = 1.0
        self._speed_fast = 2.0
        self._clear_gap_state()
        self._audio_only = False
        self._show_video_stage_layer()
        self._ensure_engine()
        if self.engine:
            self.engine.file_loaded = False
            self._sub_loaded_for = None
            self._clear_loop()
            self.engine.command("set_property", "sub-auto", "no")
            self.engine.command("set_property", "speed", 1.0)
            # 按视频路径记住的音量：加载前先写入，避免用全局默认音量播一下再跳
            self.engine.command("set_property", "volume", float(self.video_volume_pref()))
            loaded_at = self._load_video_at(self.engine, path, resume if resume > 0 else 0.0)
            no_auto = bool(self._prefs.get('no_autoplay', False))
            if resume > 0:
                self._pending_open = {'seek': resume, 'loaded_at': loaded_at}
                self.engine.command("set_property", "pause", True)
                self._progress_was_paused = True
            else:
                self.engine.command("set_property", "pause", no_auto)
        if resume > 0:
            self._say(f"已打开 {os.path.basename(path)}，已恢复到 {_fmt(resume)}（暂停）")
        else:
            self._say(f"已打开 {os.path.basename(path)}")

    def _watch_envelope(self):
        """波形解码期间定时刷新；解码结束后再刷新一次并适配整体视图"""
        env = self.envelope
        if self._closed or env is None:
            return
        self.timeline.request_redraw()
        elog.log(f"波形进度 模式={env.mode or '-'} 已就绪={int(env._ready.sum())}/{len(env._ready)} done={env.done}")
        if env.done:
            elog.log(f"波形解码结束 模式={env.mode} 桶数={env.loaded_buckets} 来自缓存={env.from_cache} 错误={env.error!r}")
            if not env.error and 'pps' not in self._prefs:      # 首次使用才自动适配全长
                self.timeline.fit_all() if env.duration > 120 else None
            return
        self.win.after(500, self._watch_envelope)

    def _can_write(self) -> bool:
        """保存前的公共检查：先提交正在编辑的单元格；有未提交的草稿时拒绝"""
        if not self._end_cell_edit(commit=True):
            return False
        d = self.timeline.draft
        if d:
            self._say(f"#{d['i'] + 1} 有未提交的修改：按 G 提交或按 Esc 放弃后再保存")
            return False
        return True

    def _open_path_in_folder(self, path):
        target = os.path.normpath(str(path or ''))
        if not target or not os.path.exists(target):
            self._say("文件不存在，无法打开所在目录")
            return
        try:
            if os.name == 'nt':
                subprocess.Popen(['explorer', '/select,', target])
            else:
                folder = os.path.dirname(target) or '.'
                subprocess.Popen(['xdg-open', folder],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        except Exception as exc:
            self._say(f"打开输出目录失败：{exc}")

    def open_current_folder(self):
        target = self.video_path if self.video_path and os.path.isfile(self.video_path) else self.srt_path
        if not target or not os.path.exists(target):
            self._say("没有可打开的当前视频或字幕文件")
            return
        target = os.path.normpath(target)
        try:
            if os.name == 'nt':
                subprocess.Popen(['explorer', '/select,', target])
            else:
                folder = os.path.dirname(target) or '.'
                subprocess.Popen(['xdg-open', folder],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        except Exception as exc:
            self._say(f"打开所在文件夹失败：{exc}")

    def _save_ass_to_source(self):
        src = str(self.srt_path or '')
        if not src.lower().endswith('.ass') or not os.path.isfile(src):
            return False
        if not self._ruby_ass_path or not os.path.isfile(self._ruby_ass_path):
            self._say("音标缓存不存在，无法保存 ASS")
            return False
        self._backup_source()
        try:
            jp_ruby.retime_ass(self._ruby_ass_path, self._ruby_entries())
            jp_ruby.sync_translations(self._ruby_ass_path, self._ruby_entries())
            jp_ruby.canonicalize_events(self._ruby_ass_path)
            shutil.copyfile(self._ruby_ass_path, src)
        except Exception as exc:
            messagebox.showerror("保存 ASS", f"保存失败：{exc}", parent=self.win)
            return False
        self._set_dirty(False)
        self._unsaved_source = False
        self._autosave.clear(src)
        self._update_title()
        self._say(f"已保存 ASS：{os.path.basename(src)}")
        return True

    def save_as_ass(self):
        elog.log(f"另存为ASS: 当前={self.srt_path!r} entries={len(self.entries)}")
        """统一 ASS 出口：ASS 源复制；SRT/项目生成音标后另存。"""
        if not self._confirm_overlap_export('另存为 ASS'):
            return
        src = str(self.srt_path or "")
        if src.lower().endswith(".ass") and os.path.isfile(src):
            # 有当前音标缓存时，导出的是校对后的成品，不是旧源文件。
            key = self._ruby_current_key()
            if (self._ruby_ass_path and self._ruby_key == key
                    and os.path.isfile(self._ruby_ass_path)):
                self._save_ruby_ass_as()
                return
            # 没有可用缓存时，校对好的 ASS 默认原样复制。
            if getattr(self, "dirty", False):
                answer = messagebox.askyesnocancel(
                    "另存为ass",
                    "当前加载的是 ASS 音标文件。\n\n"
                    "是：复制原 ASS（保留现有音标，不包含表格里的修改）\n"
                    "否：按当前表格文字重新生成音标 ASS（可能改变注音）\n"
                    "取消：不保存",
                    parent=self.win)
                if answer is None:
                    return
                if answer:
                    self._copy_loaded_ass(src)
                    return
                self.export_ruby_ass()
                return
            self._copy_loaded_ass(src)
            return
        # SRT / 项目：生成音标后另存。
        self.export_ruby_ass()

    def _copy_loaded_ass(self, src):
        base = os.path.splitext(os.path.basename(src))[0]
        path = filedialog.asksaveasfilename(
            parent=self.win, title="另存为ass", defaultextension=".ass",
            initialfile=base + "_副本.ass",
            filetypes=[("ASS 字幕", "*.ass"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            shutil.copyfile(src, path)
        except Exception as exc:
            messagebox.showerror("另存为ass", f"保存失败：{exc}", parent=self.win)
            return
        self._say(f"ASS 已另存：{path}")

    def save_as(self) -> bool:
        """另存为：保留编码和换行；覆盖已有文件时备份；成功后当前文件切换为新文件"""
        if not self._confirm_overlap_export('另存为字幕'):
            return False
        if self.project_id:
            messagebox.showinfo("项目模式", "项目模式下请用“保存字幕”或“同步回主程序项目”。", parent=self.win)
            return False
        if not self._can_write():
            return False
        if self.srt_path:
            init_dir, init_name = os.path.dirname(self.srt_path), os.path.basename(self.srt_path)
        else:
            init_dir = os.path.dirname(self.video_path) if self.video_path else None
            init_name = (os.path.splitext(os.path.basename(self.video_path))[0] if self.video_path else 'subtitle') + '.srt'
        path = filedialog.asksaveasfilename(parent=self.win, title="另存为srt", defaultextension='.srt',
                                            initialdir=init_dir, initialfile=init_name,
                                            filetypes=[("SRT 字幕", "*.srt")])
        if not path:
            return False
        path = os.path.normpath(path)
        self._backup_source()
        try:
            bak = srt_io.write_srt(path, self.entries, self.encoding, self.newline)
        except Exception as e:
            messagebox.showerror("另存为失败", f"字幕未写入：\n{e}", parent=self.win)
            return False
        self.srt_path = path
        self._add_recent(path)
        self._set_dirty(False)
        self._unsaved_source = False
        self._autosave.clear(path)
        self._update_title()
        self._say(f"已另存为 {os.path.basename(path)}" + (f"，原有文件已备份：{os.path.basename(bak)}" if bak else ""))
        return True

    def _on_ctrl_shift_s(self, _e=None):
        self.save_as()
        return 'break'

    # ---------- 存为主程序新项目 ----------
    def _save_project_ui(self, fn):
        """worker 只入队，主线程泵执行 Tk 操作。"""
        self._save_project_queue.put(fn)

    def _start_save_project_pump(self):
        if self._save_project_pump_job is not None:
            return
        try:
            self._save_project_pump_job = self.win.after(50, self._pump_save_project)
        except tk.TclError:
            pass

    def _pump_save_project(self):
        self._save_project_pump_job = None
        try:
            while True:
                fn = self._save_project_queue.get_nowait()
                fn()
        except queue.Empty:
            pass
        except tk.TclError:
            return
        if self._save_project_busy:
            self._start_save_project_pump()

    def save_as_project(self):
        """独立模式：把当前字幕写成 SRT，再在主程序新建一个项目。"""
        if self.project_id:
            messagebox.showinfo(
                "存为项目",
                "当前已经在主程序项目模式。\n"
                "修改已有项目请用“文件 → 同步回主程序项目”。",
                parent=self.win)
            return
        if self._save_project_busy:
            self._say("正在存为项目，请稍候")
            return
        if not self.video_path or not os.path.exists(self.video_path):
            messagebox.showerror("存为项目", "请先打开一个视频文件。", parent=self.win)
            return
        if not self.entries:
            messagebox.showwarning("存为项目", "当前没有字幕，无法新建项目。", parent=self.win)
            return
        if not self._can_write():
            return

        try:
            from core.enhanced_video_processor import EnhancedVideoProcessor
            from database.manager import db_manager
            processor = EnhancedVideoProcessor()
            project_name = processor._clean_project_name(Path(self.video_path).stem)
            existing = next(
                (p for p in db_manager.get_all_projects() if p.name == project_name),
                None,
            )
        except Exception as e:
            messagebox.showerror("存为项目", f"读取主程序项目失败：\n{e}", parent=self.win)
            return

        if existing is not None:
            messagebox.showinfo(
                "存为项目",
                f"主程序里已经有同名项目：\n{project_name}\n\n"
                "为避免重复，不会新建。\n"
                "点“项目库”后，在主程序项目列表打开这个项目继续修改。",
                parent=self.win)
            return

        srt_hint = self.srt_path or "保存时再选择 SRT 路径"
        if not messagebox.askyesno(
                "存为项目",
                f"将当前字幕保存为 SRT，并在主程序新建项目。\n\n"
                f"项目名：{project_name}\n"
                f"字幕文件：{srt_hint}\n\n"
                "只写入项目/字幕元数据，不会切割音视频。\n继续？",
                parent=self.win):
            return

        # 必须先落盘：主程序导入读取的是 SRT 文件，不是编辑器内存。
        if not self.save():
            return
        if not self.srt_path or not os.path.exists(self.srt_path):
            messagebox.showerror("存为项目", "字幕文件保存失败，项目没有创建。", parent=self.win)
            return

        self._start_save_project(processor, project_name)

    def _start_save_project(self, processor, project_name: str):
        self._save_project_busy = True
        self._save_project_processor = processor
        self._save_project_name = project_name
        self._start_save_project_pump()
        self._say(f"存为项目：正在创建 {project_name}…")

        def progress(cur, total, message):
            msg = message or f"{cur}/{total}"
            self._save_project_ui(lambda m=msg: self._say(f"存为项目：{m}"))

        def short_segments(info, total_count):
            event = threading.Event()
            choice = ['cancel']

            def ask():
                try:
                    answer = messagebox.askyesnocancel(
                        "检测到过短片段",
                        f"检测到 {info.get('count', 0)} 个短于 200ms 的字幕片段。\n\n"
                        "是：过滤过短片段后导入\n"
                        "否：全部保留\n"
                        "取消：不创建项目",
                        parent=self.win)
                    if answer is True:
                        choice[0] = 'filter'
                    elif answer is False:
                        choice[0] = 'keep_all'
                    else:
                        choice[0] = 'cancel'
                finally:
                    event.set()

            self._save_project_ui(ask)
            event.wait(300)
            return choice[0]

        def worker():
            try:
                processor.set_callbacks(progress_callback=progress)
                processor.set_short_segments_callback(short_segments)
                result = processor.import_video_subtitle(self.video_path, self.srt_path)
            except Exception as e:
                self._save_project_ui(lambda err=str(e): self._save_project_failed(err))
                return
            self._save_project_ui(lambda r=result: self._save_project_done(r))

        threading.Thread(target=worker, daemon=True).start()

    def _save_project_failed(self, error: str):
        self._save_project_busy = False
        self._save_project_processor = None
        self._save_project_name = ''
        self._say("存为项目失败")
        messagebox.showerror("存为项目", f"创建项目失败：\n{error}", parent=self.win)

    def _save_project_done(self, result):
        self._save_project_busy = False
        self._save_project_processor = None
        project_name = self._save_project_name
        self._save_project_name = ''
        if getattr(result, 'skipped', False):
            self._say("存为项目：主程序已有同名项目，未新建")
            messagebox.showinfo(
                "存为项目",
                f"主程序已有同名项目，未新建：\n{project_name}\n\n"
                "点“项目库”后，在主程序项目列表打开它继续修改。",
                parent=self.win)
            return
        if not getattr(result, 'success', False):
            self._save_project_failed(getattr(result, 'error_message', '未知错误'))
            return

        name = project_name or getattr(result, 'project_name', '') or '新项目'
        total = getattr(result, 'total_segments', 0)
        self._say(f"已存为项目：{name}（{total} 条字幕）")
        try:
            if self._on_project_created:
                self._on_project_created(result.project_id)
        except Exception:
            pass
        messagebox.showinfo(
            "存为项目",
            f"已新建主程序项目：\n{name}\n\n"
            f"字幕 {total} 条。\n"
            "点“项目库”即可在主窗口看到；如果列表没刷新，按 F5。",
            parent=self.win)

    def save(self) -> bool:
        if not self._confirm_overlap_export('保存字幕'):
            return False
        elog.log(f"保存字幕开始: path={self.srt_path!r} entries={len(self.entries)}")
        if str(self.srt_path or '').lower().endswith('.ass'):
            key = self._ruby_current_key()
            if (self._ruby_ass_path and self._ruby_key == key
                    and os.path.isfile(self._ruby_ass_path)):
                return self._save_ass_to_source()
            self._ruby_save_pending = True
            self._say("正在生成音标，完成后保存 ASS…")
            self._ensure_ruby_ass()
            return True
        elog.log("保存")
        if not self._can_write():
            return False
        target = self.srt_path
        if not target:
            path = filedialog.asksaveasfilename(parent=self.win, title="保存字幕", defaultextension='.srt',
                                                initialfile=(os.path.splitext(os.path.basename(self.video_path))[0]
                                                             if self.video_path else 'subtitle') + '.srt',
                                                initialdir=os.path.dirname(self.video_path) if self.video_path else None,
                                                filetypes=[("SRT 字幕", "*.srt")])
            if not path:
                return False
            target = os.path.normpath(path)
        if not self._backup_source(target):
            messagebox.showerror(
                "保存已取消",
                "保存前备份失败，为避免覆盖原文件，本次没有写入。\n\n"
                "请检查磁盘空间/权限，或先手动复制一份文件。",
                parent=self.win)
            return False
        try:
            # 正常保存不再生成/覆盖 xxx.backup.srt；时间戳备份由 _backup_source 保留。
            bak = srt_io.write_srt(target, self.entries, self.encoding,
                                   self.newline, backup=False)
        except Exception as e:
            messagebox.showerror("保存失败", f"字幕未写入，原文件保持不变：\n{e}", parent=self.win)
            return False
        if not self.srt_path:
            self.srt_path = target
            self._add_recent(target)
        self._set_dirty(False)
        self._unsaved_source = False
        self._autosave.clear(self.srt_path, self.project_id)
        self._update_title()
        msg = (f"已保存 {os.path.basename(self.srt_path)}"
               + (f"，备份：{os.path.basename(bak)}" if bak else ""))
        if self.project_id:
            msg += "；项目数据未同步（文件 → 同步回主程序项目）"
        self._say(msg)
        return True

    # ---------- 字幕表 ----------
    def _apply_column_visibility(self):
        """字幕模式隐藏 + 用户手动隐藏列；列宽保留，重新显示时恢复。"""
        hidden = set(MODE_HIDDEN_COLS.get(self.sub_mode, ())) | set(self._hidden_cols)
        display = [c[0] for c in COLUMNS if c[0] not in hidden]
        if not display:                                    # 防止模式 + 手动隐藏把表格清空
            display = [COLUMNS[0][0]]
        self._display_cols = display
        self.tree.configure(displaycolumns=self._display_cols)
        self._schedule_fit()

    def _set_table_column_visible(self, cid: str, visible: bool):
        """用户手动显示/隐藏整列；不影响 sub_mode、字幕轨道和 MPV 字幕。"""
        ids = [c[0] for c in COLUMNS]
        if cid not in ids:
            return
        if visible:
            self._hidden_cols.discard(cid)
        else:
            hidden = set(MODE_HIDDEN_COLS.get(self.sub_mode, ())) | set(self._hidden_cols)
            hidden.add(cid)
            if len([c for c in ids if c not in hidden]) < 1:
                self._say('至少保留一列显示')
                return
            self._hidden_cols.add(cid)
        self._prefs['table_hidden_cols'] = sorted(self._hidden_cols)
        self._apply_column_visibility()
        self._schedule_prefs()
        self._say(f"表格列：{dict((c[0], c[1]) for c in COLUMNS).get(cid, cid)}"
                  f"{'显示' if visible else '隐藏'}")

    # ---------- 文字列填充表格剩余宽度 ----------
    def _schedule_fit(self, _e=None):
        if self._fit_after is not None:
            return
        try:
            self._fit_after = self.win.after(40, self._fit_columns)
        except tk.TclError:
            self._fit_after = None

    def _fit_columns(self):
        """固定列（序号/时间/时长）不动，原文/译文按当前比例吃满剩余宽度：
        这样表格右边不会留空白条。文字列放不下最长文本时再把该列撑宽，
        超出视口的部分由列表底部横向滚动条拖动查看（列宽仍按比例基准，不会越撑越偏）。"""
        self._fit_after = None
        if self._closed:
            return
        if self._columns_manual:
            self._ensure_text_columns_fit()
            return
        try:
            avail = self.tree.winfo_width()
        except tk.TclError:
            return
        if avail <= 1:
            return
        cols = [c[0] for c in COLUMNS if c[0] in self._display_cols]
        texts = [c for c in cols if c in ('primary', 'secondary')]
        if not texts:
            return
        fixed = sum(int(self.tree.column(c, 'width')) for c in cols if c not in ('primary', 'secondary'))
        remain = max(120, avail - fixed - 2)                  # 留 2px 给边框
        basis = getattr(self, '_fit_prop', None)
        if not isinstance(basis, dict) or set(basis) != set(texts):
            # 首次 / 列显示变化：以当前列宽为分配比例
            basis = {c: max(1, int(self.tree.column(c, 'width'))) for c in texts}
        else:
            basis = {c: max(1, int(basis[c])) for c in texts}
        total = sum(basis.values())
        alloc = {c: max(60, int(remain * basis[c] / total)) for c in texts}
        alloc[texts[-1]] += remain - sum(alloc.values())      # 零头给最后一个文字列
        self._fit_prop = dict(alloc)
        needs = self._text_column_needs()
        final = {c: max(alloc[c], int(needs.get(c, 0))) for c in texts}
        for c, w in final.items():
            if int(self.tree.column(c, 'width')) != w:
                self.tree.column(c, width=w)

    def _text_column_needs(self):
        """原文/译文列不被裁字所需的最小列宽（px）。
        逐行 tree.item 是 Tcl 往返、逐条 font.measure 更慢（3825 行约 0.5 秒），
        所以先用“单字宽度表”在纯 Python 里估算全部文本宽度，挑出最宽的几条，
        再用真实字体精确测量兜底（字距可能差 1~2px）。结果缓存到 self._text_needs，
        内容变化（_refill_tree / _refresh_row）时清空；估算表跨次复用。"""
        cache = getattr(self, '_text_needs', None)
        if isinstance(cache, dict):
            return cache
        needs = {'primary': 0, 'secondary': 0}
        try:
            spec = ttk.Style(self.win).lookup('Subtitle.Treeview', 'font')
            if spec != getattr(self, '_text_measure_font', None):
                self._text_measure_cache = {}
                self._text_char_widths = {}
                self._text_measure_font = spec
            mcache = self._text_measure_cache
            cwidths = self._text_char_widths
            if len(mcache) > 60000:                       # 防止长时间编辑后无限增长
                mcache.clear()
            try:
                font = tkfont.nametofont(spec) if spec else tkfont.nametofont('TkDefaultFont')
            except tk.TclError:
                font = tkfont.Font(font=spec) if spec else tkfont.Font()
            filtered = (self._learned_filter not in (None, '', 'all')
                        or bool(self._mark_filter_ids))
            cands = {'primary': [], 'secondary': []}
            for i, e in enumerate(self.entries or ()):
                if filtered and not self._row_visible_for_filter(i):
                    continue
                p, _, rest = str(e.get('text') or '').partition('\n')
                for cid, txt in (('primary', p), ('secondary', rest.replace('\n', ' '))):
                    if not txt:
                        continue
                    est = mcache.get(txt)
                    if est is None:
                        try:
                            est = sum(map(cwidths.__getitem__, txt))
                        except KeyError:
                            for ch in txt:
                                if ch not in cwidths:
                                    cwidths[ch] = font.measure(ch)
                            est = sum(map(cwidths.__getitem__, txt))
                        mcache[txt] = est
                    cands[cid].append((est, txt))
            for cid in needs:
                if not cands[cid]:
                    continue
                top = heapq.nlargest(16, cands[cid], key=lambda pair: pair[0])
                widest = max(int(font.measure(txt)) for _est, txt in top)
                needs[cid] = widest + 14                  # 单元格左右留白 + 余量
        except (tk.TclError, AttributeError):
            pass
        self._text_needs = needs
        return needs

    def _ensure_text_columns_fit(self):
        """文字列宽度不得小于最长文本宽度；撑宽后总宽超出视口时，
        列表底部横向滚动条（SlimScrollbar）会自动出现，可拖动查看整句。"""
        if self._closed:
            return
        needs = self._text_column_needs()
        for cid in ('primary', 'secondary'):
            if cid not in getattr(self, '_display_cols', ()):
                continue
            need = int(needs.get(cid, 0))
            if need <= 0:
                continue
            try:
                if int(self.tree.column(cid, 'width')) < need:
                    self.tree.column(cid, width=need)
            except tk.TclError:
                pass

    # ---------- 手动拖列宽：拖到哪就是哪，差额由另一个文字列吸收 ----------
    def _on_tree_col_press(self, event):
        """按下时如果落在列分隔线上，记下当前各列宽（ttk 拖列宽只改分隔线左边那一列）"""
        try:
            if self.tree.identify_region(event.x, event.y) == 'separator':
                self._col_drag_snap = {c[0]: int(self.tree.column(c[0], 'width'))
                                       for c in COLUMNS if c[0] in self._display_cols}
            else:
                self._col_drag_snap = None
        except tk.TclError:
            self._col_drag_snap = None

    def _on_tree_release(self, _e=None):
        self._schedule_prefs()
        self._finish_col_drag()

    def _finish_col_drag(self):
        """拖完列宽：用户拖的那一列保持新宽度，差额从另一个文字列里扣/补。
        否则按比例重算会把分隔线拉回去——表现就是"拖到 B 点，松手又跳回 A 点，再拖一次才到"。"""
        snap, self._col_drag_snap = self._col_drag_snap, None
        if not snap:
            return
        try:
            cols = [c[0] for c in COLUMNS if c[0] in self._display_cols]
            cur = {c: int(self.tree.column(c, 'width')) for c in cols}
            changed = [c for c in cols if c in snap and cur[c] != snap[c]]
            if not changed:                                   # 只是点了一下，没拖动
                return
            self._columns_manual = True
            elog.log(f"手动列宽: changed={changed} widths={cur}")
            self._schedule_prefs()
            target = max(240, self.tree.winfo_width() - 2)
            texts = [c for c in cols if c in ('primary', 'secondary') and c not in changed]
            fixed = sum(cur[c] for c in cols if c not in ('primary', 'secondary'))
            for c in changed:                                 # 拖太宽时给别的文字列留够最小宽度
                if c in ('primary', 'secondary') and texts:
                    cap = target - fixed - 60 * len(texts)
                    if cap > 60 and cur[c] > cap:
                        cur[c] = cap
            diff = sum(cur.values()) - target
            if diff and texts:
                wsum = sum(max(1, cur[c]) for c in texts)
                for c in texts:
                    cur[c] = max(60, cur[c] - int(round(diff * max(1, cur[c]) / wsum)))
                diff2 = sum(cur.values()) - target
                if diff2:
                    c = texts[-1]
                    cur[c] = max(60, cur[c] - diff2)
            for c, w in cur.items():
                if int(self.tree.column(c, 'width')) != w:
                    self.tree.column(c, width=w)
            # 拖完仍要保证文字列能显示完整：不够宽就撑回最长文本宽度，
            # 总宽超出视口时由底部横向滚动条拖动查看。
            self._ensure_text_columns_fit()
        except tk.TclError:
            pass

    def _visible_text_cols(self):
        return [c for c in ('primary', 'secondary') if c in self._display_cols]

    def _col_at(self, x):
        """点击位置对应的列 id（按“当前显示的列”换算，不是 COLUMNS 的下标）"""
        col = self.tree.identify_column(x)
        try:
            return self._display_cols[int(col[1:]) - 1]
        except (ValueError, IndexError):
            return None

    # ---------- 文字列超出列宽时，悬浮显示全文（照主程序字幕列表的做法） ----------
    def _tip_on_motion(self, event):
        try:
            row = self.tree.identify_row(event.y)
            cid = self._col_at(event.x)
            cell = (row, cid) if (row and cid in ('primary', 'secondary')) else None
            if cell == self._tip_cell:                       # 还在同一个格子：别反复重排
                return
            self._tip_hide()
            self._tip_cell = cell
            if cell:
                self._tip_after = self.win.after(500, lambda: self._tip_show(cell))
        except tk.TclError:
            pass

    def _tip_hide(self, _e=None):
        if self._tip_after is not None:
            try:
                self.win.after_cancel(self._tip_after)
            except Exception:
                pass
            self._tip_after = None
        if self._tip_win is not None:
            try:
                self._tip_win.destroy()
            except Exception:
                pass
            self._tip_win = None
        if _e is not None:                                   # 点了 / 滚了 / 移出去了：格子作废
            self._tip_cell = None

    def _tip_show(self, cell):
        """只有文字真的超出该列宽度才弹（用 Treeview 当前字体量）"""
        self._tip_after = None
        if cell != self._tip_cell:
            return
        row, cid = cell
        try:
            full = self.tree.set(row, cid)
            if not full:
                return
            spec = ttk.Style(self.win).lookup('Subtitle.Treeview', 'font')
            try:
                font = tkfont.nametofont(spec) if spec else tkfont.nametofont('TkDefaultFont')
            except tk.TclError:
                font = tkfont.Font(font=spec) if spec else tkfont.Font()
            if font.measure(full) <= int(self.tree.column(cid, 'width')) - 8:
                return                                       # 放得下：不弹
            win = tk.Toplevel(self.win)
            win.withdraw()
            win.overrideredirect(True)
            win.attributes('-topmost', True)
            tk.Label(win, text=full, justify=tk.LEFT, wraplength=600, bg='#ffffe0',
                     relief=tk.SOLID, borderwidth=1, padx=6, pady=3).pack()
            x = self.win.winfo_pointerx() + 12
            y = self.win.winfo_pointery() + 18
            win.geometry(f'+{x}+{y}')
            win.deiconify()
            self._tip_win = win
        except tk.TclError:
            pass

    @staticmethod
    def _split_text(text: str):
        """与主界面一致：第一行是原文，其余行合并为译文"""
        primary, _, rest = text.partition('\n')
        return primary, rest

    @staticmethod
    def _row_values(i, e):
        primary, secondary = SubtitleEditorWindow._split_text(e['text'])
        return (i + 1, _fmt(e['start']), _fmt(e['end']), f"{e['end'] - e['start']:.3f}",
                primary, secondary.replace('\n', ' '))

    def _row_ui_values(self, i, e):
        """Treeview 列顺序：序号/开始/结束/时长/标记/原文/译文。"""
        vals = list(self._row_values(i, e))
        mark = self._mark_label(e)
        if i in getattr(self, '_overlap_rows', set()):
            mark = (mark + ' ' if mark else '') + '⚠重叠'
        vals.insert(4, mark)
        return tuple(vals)

    def _learned_sidecar_path(self):
        """已掌握标记的 sidecar；不写 SRT、不写项目数据库。"""
        if self.project_id is not None:
            return (Path.home() / '.video_subtitle_app' / 'learned'
                    / f'project_{self.project_id}.json')
        if self.srt_path:
            return Path(str(self.srt_path) + '.learned.json')
        return None

    @staticmethod
    def _learned_entry_key(e) -> str:
        sid = e.get('seg_id')
        if sid is not None:
            return f'id:{sid}'
        raw = (f"{float(e.get('start', 0)):.3f}|"
               f"{float(e.get('end', 0)):.3f}|{e.get('text', '')}")
        return 'h:' + hashlib.sha1(raw.encode('utf-8')).hexdigest()[:20]

    def _init_custom_marks(self):
        raw = self._prefs.get('custom_marks')
        if raw is None:
            marks = [dict(m) for m in CUSTOM_MARK_DEFAULTS]
        else:
            marks = []
            seen_ids, seen_names = set(), set()
            if isinstance(raw, (list, tuple)):
                for item in raw:
                    if not isinstance(item, dict):
                        continue
                    mid = str(item.get('id') or '').strip()
                    name = str(item.get('name') or '').strip()
                    if not mid or not name or mid in seen_ids or name in seen_names:
                        continue
                    seen_ids.add(mid)
                    seen_names.add(name)
                    marks.append({'id': mid, 'name': name})
                    if len(marks) >= 40:
                        break
        self._custom_marks = marks
        self._prefs['custom_marks'] = [dict(m) for m in marks]

    def _custom_mark_ids(self):
        return [m['id'] for m in self._custom_marks]

    def _custom_mark_name(self, mid):
        for m in self._custom_marks:
            if m['id'] == mid:
                return m['name']
        return ''

    def _pref_learned_filter(self):
        value = str(self._prefs.get('learned_filter', '') or '')
        if value not in ('all', 'learned', 'unmastered'):
            value = 'unmastered' if self._prefs.get('only_unmastered') else 'all'
        return value

    def _pref_mark_filter_ids(self):
        raw = self._prefs.get('mark_filter_ids', [])
        valid = set(self._custom_mark_ids())
        if not isinstance(raw, (list, tuple, set)):
            return set()
        return {str(x) for x in raw if str(x) in valid}

    def _pref_mark_filter_mode(self):
        return 'all' if str(self._prefs.get('mark_filter_mode', 'any')) == 'all' else 'any'

    def _entry_mark_names(self, e):
        names = []
        if e.get('learned'):
            names.append('已掌握')
        for mid in e.get('marks') or []:
            name = self._custom_mark_name(mid)
            if name:
                names.append(name)
        return names

    def _mark_label(self, e):
        return ' · '.join(self._entry_mark_names(e))

    def _load_learned_marks(self):
        for e in self.entries:
            e['learned'] = False
            e['marks'] = []
        path = self._learned_sidecar_path()
        self._learned_store_path = path
        if path is None or not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            items = data.get('items') if isinstance(data, dict) else {}
            if not isinstance(items, dict):
                items = {}
            marked = 0
            for e in self.entries:
                rec = items.get(self._learned_entry_key(e))
                if not isinstance(rec, dict):
                    continue
                if rec.get('learned'):
                    e['learned'] = True
                    marked += 1
                valid = set(self._custom_mark_ids())
                marks = [str(mid) for mid in (rec.get('marks') or [])
                         if str(mid) in valid]
                if marks:
                    e['marks'] = list(dict.fromkeys(marks))
            elog.log(f"已掌握标记: loaded={marked}/{len(self.entries)} path={path}")
        except Exception as exc:
            elog.log(f"读取已掌握标记失败: {exc!r} path={path}")

    def _save_learned_marks(self):
        path = self._learned_sidecar_path()
        self._learned_store_path = path
        if path is None:
            return
        try:
            items = {}
            for e in self.entries:
                marks = [mid for mid in (e.get('marks') or [])
                         if self._custom_mark_name(mid)]
                if not e.get('learned') and not marks:
                    continue
                items[self._learned_entry_key(e)] = {
                    'learned': bool(e.get('learned')),
                    'marks': marks,
                    'updated': round(time.time(), 3),
                }
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {'version': 2, 'items': items,
                       'updated': round(time.time(), 3)}
            tmp = path.with_suffix(path.suffix + '.tmp')
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                           encoding='utf-8')
            tmp.replace(path)
            elog.log(f"已掌握标记: saved={len(items)} path={path}")
        except Exception as exc:
            elog.log(f"保存已掌握标记失败: {exc!r} path={path}")

    def _row_visible_for_filter(self, i: int) -> bool:
        if not (0 <= i < len(self.entries)):
            return False
        e = self.entries[i]
        if self._learned_filter == 'learned' and not e.get('learned'):
            return False
        if self._learned_filter == 'unmastered' and e.get('learned'):
            return False
        wanted = set(self._mark_filter_ids)
        if wanted:
            have = set(e.get('marks') or [])
            if self._mark_filter_mode == 'all':
                if not wanted.issubset(have):
                    return False
            elif not (wanted & have):
                return False
        return True

    def _visible_rows(self):
        return [i for i in range(len(self.entries)) if self._row_visible_for_filter(i)]

    def _nearest_visible_row(self, i: int) -> int:
        rows = self._visible_rows()
        if not rows:
            return -1
        if i in rows:
            return i
        for r in rows:
            if r >= i:
                return r
        return rows[-1]

    def _apply_learned_tag(self, i: int):
        iid = str(i)
        if not self.tree.exists(iid):
            return
        try:
            tags = [t for t in self.tree.item(iid, 'tags') if t != 'learned']
            if self.entries[i].get('learned'):
                tags.append('learned')
            self.tree.item(iid, tags=tuple(tags))
        except (IndexError, tk.TclError):
            pass

    def _filter_active(self):
        return self._learned_filter != 'all' or bool(self._mark_filter_ids)

    def _set_learned_rows(self, rows, learned: bool):
        rows = [int(i) for i in rows if 0 <= int(i) < len(self.entries)]
        if not rows:
            return
        for i in rows:
            self.entries[i]['learned'] = bool(learned)
        self._save_learned_marks()
        if self._filter_active():
            cur = self._primary_row()
            if cur < 0:
                cur = self._line_at(self._last_pos)
            self._refill_tree()
            target = self._nearest_visible_row(cur)
            self._quiet_select = True
            try:
                if target >= 0:
                    self.tree.selection_set(str(target))
                    self.tree.focus(str(target))
                    self.tree.see(str(target))
                    self.timeline.select(target)
                else:
                    self.timeline.select(-1)
            finally:
                self.win.after(80, self._clear_quiet_select)
        else:
            for i in rows:
                self._refresh_row(i)
        self.timeline.data_changed()
        self.timeline.request_redraw()
        n = len(rows)
        unmastered = sum(1 for e in self.entries if not e.get('learned'))
        self._say(("已标记已掌握" if learned else "已取消已掌握")
                  + f" {n} 行；未掌握 {unmastered} / {len(self.entries)}")

    def _mark_targets(self):
        rows = sorted(int(x) for x in self.tree.selection())
        if rows:
            return rows
        i = self._target_line()
        if not (0 <= i < len(self.entries)):
            i = self._line_at(self._last_pos)
        return [i] if 0 <= i < len(self.entries) else []

    def _set_mark_rows(self, rows, mid: str, on: bool):
        if mid not in self._custom_mark_ids():
            return
        rows = [int(i) for i in rows if 0 <= int(i) < len(self.entries)]
        if not rows:
            return
        for i in rows:
            e = self.entries[i]
            marks = [m for m in (e.get('marks') or []) if m != mid]
            if on:
                marks.append(mid)
            e['marks'] = list(dict.fromkeys(marks))
        self._save_learned_marks()
        if self._filter_active():
            self._refill_tree()
        else:
            for i in rows:
                self._refresh_row(i)
        self.timeline.data_changed()
        self.timeline.request_redraw()
        name = self._custom_mark_name(mid)
        self._say(f"{'添加' if on else '移除'}标记“{name}”：{len(rows)} 行")

    def _toggle_mark_rows(self, rows, mid: str):
        rows = [int(i) for i in rows if 0 <= int(i) < len(self.entries)]
        if not rows:
            return
        all_have = all(mid in (self.entries[i].get('marks') or []) for i in rows)
        self._set_mark_rows(rows, mid, not all_have)

    def _build_mark_menu(self, parent, targets):
        menu = tk.Menu(parent, tearoff=0)
        vars_ = []
        learned_all = bool(targets) and all(self.entries[i].get('learned') for i in targets)
        v = tk.BooleanVar(master=self.win, value=learned_all)
        vars_.append(v)
        menu.add_checkbutton(label='已掌握', variable=v,
                             command=lambda: self._set_learned_rows(targets, bool(v.get())))
        menu.add_separator()
        if not self._custom_marks:
            menu.add_command(label='（还没有自定义标记）', state='disabled')
        for m in self._custom_marks:
            mid, name = m['id'], m['name']
            has_all = bool(targets) and all(mid in (self.entries[i].get('marks') or [])
                                            for i in targets)
            mv = tk.BooleanVar(master=self.win, value=has_all)
            vars_.append(mv)
            menu.add_checkbutton(label=name, variable=mv,
                                 command=lambda mid=mid, mv=mv:
                                 self._set_mark_rows(targets, mid, bool(mv.get())))
        menu.add_separator()
        menu.add_command(label='管理标记…', command=self._open_mark_manager)
        menu.add_command(label='筛选标记…', command=self._open_mark_filter)
        self._mark_menu_vars = vars_
        return menu

    def _show_mark_menu(self, button=None):
        targets = self._mark_targets()
        if not targets:
            self._say('请先选中字幕行，或把播放头放到字幕块内')
            return
        menu = self._build_mark_menu(self.win, targets)
        try:
            if button is not None:
                x = button.winfo_rootx()
                y = button.winfo_rooty() + button.winfo_height()
            else:
                x, y = self.win.winfo_pointerxy()
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def _refresh_after_mark_defs(self):
        for i in range(len(self.entries)):
            if self.tree.exists(str(i)):
                self._refresh_row(i)
        if self._filter_active():
            self._refill_tree()
        self._update_mark_filter_button()

    def add_custom_mark(self, name: str) -> str:
        name = str(name or '').strip()
        if not name:
            return ''
        name = name[:20]
        if any(m['name'] == name for m in self._custom_marks):
            return ''
        if len(self._custom_marks) >= 40:
            return ''
        base = 'm' + hashlib.sha1(name.encode('utf-8')).hexdigest()[:8]
        mid, n = base, 1
        used = set(self._custom_mark_ids())
        while mid in used:
            n += 1
            mid = f'{base}{n}'
        self._custom_marks.append({'id': mid, 'name': name})
        self.set_pref('custom_marks', [dict(m) for m in self._custom_marks])
        self._refresh_after_mark_defs()
        return mid

    def rename_custom_mark(self, mid: str, name: str) -> bool:
        name = str(name or '').strip()[:20]
        if not name:
            return False
        for m in self._custom_marks:
            if m['id'] == mid:
                if any(x['id'] != mid and x['name'] == name for x in self._custom_marks):
                    return False
                m['name'] = name
                self.set_pref('custom_marks', [dict(x) for x in self._custom_marks])
                self._refresh_after_mark_defs()
                return True
        return False

    def delete_custom_mark(self, mid: str) -> bool:
        before = len(self._custom_marks)
        self._custom_marks = [m for m in self._custom_marks if m['id'] != mid]
        if len(self._custom_marks) == before:
            return False
        for e in self.entries:
            e['marks'] = [x for x in (e.get('marks') or []) if x != mid]
        if mid in self._mark_filter_ids:
            self._mark_filter_ids.discard(mid)
            self.set_pref('mark_filter_ids', sorted(self._mark_filter_ids))
        self.set_pref('custom_marks', [dict(m) for m in self._custom_marks])
        self._save_learned_marks()
        self._refresh_after_mark_defs()
        if self._filter_active():
            self._refill_tree()
        return True

    def move_custom_mark(self, mid: str, delta: int) -> bool:
        ids = self._custom_mark_ids()
        if mid not in ids:
            return False
        old = ids.index(mid)
        new = max(0, min(len(self._custom_marks) - 1, old + int(delta)))
        if new == old:
            return False
        item = self._custom_marks.pop(old)
        self._custom_marks.insert(new, item)
        self.set_pref('custom_marks', [dict(m) for m in self._custom_marks])
        self._refresh_after_mark_defs()
        return True

    def _open_mark_manager(self):
        dlg = getattr(self, '_mark_manager_dlg', None)
        if dlg is not None and getattr(dlg, 'winfo_exists', lambda: 0)():
            try:
                dlg.deiconify()
                dlg.lift()
                dlg.focus_force()
            except tk.TclError:
                pass
            return
        try:
            from ui.editor.mark_dialog import MarkManagerDialog
            self._mark_manager_dlg = MarkManagerDialog(self)
        except Exception as exc:
            elog.log(f'打开标记管理失败: {exc!r}')
            messagebox.showerror('标记管理', str(exc), parent=self.win)

    def _open_mark_filter(self):
        dlg = getattr(self, '_mark_filter_dlg', None)
        if dlg is not None and getattr(dlg, 'winfo_exists', lambda: 0)():
            try:
                dlg.deiconify()
                dlg.lift()
                dlg.focus_force()
            except tk.TclError:
                pass
            return
        try:
            from ui.editor.mark_dialog import MarkFilterDialog
            self._mark_filter_dlg = MarkFilterDialog(self)
        except Exception as exc:
            elog.log(f'打开标记筛选失败: {exc!r}')
            messagebox.showerror('标记筛选', str(exc), parent=self.win)

    def mark_selected_learned(self, _e=None):
        sel = sorted(int(x) for x in self.tree.selection())
        if not sel:
            self._say("请先选中要标记的字幕行")
            return 'break'
        self._set_learned_rows(sel, True)
        return 'break'

    def unmark_selected_learned(self, _e=None):
        sel = sorted(int(x) for x in self.tree.selection())
        if not sel:
            self._say("请先选中要取消标记的字幕行")
            return 'break'
        self._set_learned_rows(sel, False)
        return 'break'

    def _toggle_learned_filter(self):
        mode = 'unmastered' if bool(self.learned_filter_var.get()) else 'all'
        self.apply_mark_filter(mode, self._mark_filter_ids, self._mark_filter_mode)

    def _update_mark_filter_button(self):
        if not hasattr(self, 'btn_mark_filter'):
            return
        n = (1 if self._learned_filter != 'all' else 0) + len(self._mark_filter_ids)
        compact = bool(getattr(self, '_toolbar_compact', False))
        if compact:
            text = f"筛选({n})" if n else "筛选"
        else:
            text = f"筛选 ({n}) ▾" if n else "筛选 ▾"
        try:
            self.btn_mark_filter.config(text=text)
        except tk.TclError:
            pass

    def _schedule_toolbar_compact(self, _e=None):
        if self._toolbar_layout_job is not None:
            return
        try:
            self._toolbar_layout_job = self.win.after_idle(self._apply_toolbar_compact)
        except tk.TclError:
            self._toolbar_layout_job = None

    def _apply_toolbar_compact(self):
        self._toolbar_layout_job = None
        try:
            width = int(self._toolbar.winfo_width())
        except tk.TclError:
            return
        compact = width < 1150
        if compact == self._toolbar_compact:
            return
        self._toolbar_compact = compact
        try:
            self.btn_mark.config(text=('标记▾' if compact else '标记 ▾'))
            self.learned_filter_btn.config(text=('未掌握' if compact else '只看未掌握'))
        except tk.TclError:
            pass
        self._update_mark_filter_button()

    def apply_mark_filter(self, learned_mode, mark_ids, match_mode):
        if learned_mode not in ('all', 'learned', 'unmastered'):
            learned_mode = 'all'
        match_mode = 'all' if match_mode == 'all' else 'any'
        valid = set(self._custom_mark_ids())
        mark_ids = {str(mid) for mid in (mark_ids or ()) if str(mid) in valid}
        cur = self._primary_row()
        if cur < 0:
            cur = self._line_at(self._last_pos)
        self._learned_filter = learned_mode
        self._only_unmastered = (learned_mode == 'unmastered')
        self._mark_filter_ids = mark_ids
        self._mark_filter_mode = match_mode
        self.learned_filter_var.set(self._only_unmastered)
        self.set_pref('learned_filter', learned_mode)
        self.set_pref('only_unmastered', self._only_unmastered)
        self.set_pref('mark_filter_ids', sorted(mark_ids))
        self.set_pref('mark_filter_mode', match_mode)
        self._update_mark_filter_button()
        self._refill_tree()
        if self.entries:
            target = self._nearest_visible_row(cur)
            self._quiet_select = True
            try:
                if target >= 0:
                    self.tree.selection_set(str(target))
                    self.tree.focus(str(target))
                    self.tree.see(str(target))
                    self.timeline.select(target)
                else:
                    self.timeline.select(-1)
            finally:
                self.win.after(80, self._clear_quiet_select)
        self.timeline.data_changed()
        self.timeline.request_redraw()
        visible = len(self._visible_rows())
        self._say(f"筛选：显示 {visible} / {len(self.entries)} 行")
        elog.log(f"标记筛选: learned={learned_mode} marks={sorted(mark_ids)} "
                 f"mode={match_mode} visible={visible}/{len(self.entries)}")

    def _refill_tree(self):
        _t0 = time.perf_counter()
        self._tip_hide()
        if self.entries:
            self._ensure_editor_side_visible()
        if hasattr(self, "find_bar"):
            self._find_restore_all()
        self.tree.delete(*self.tree.get_children())
        for i, e in enumerate(self.entries):
            if not self._row_visible_for_filter(i):
                continue
            tags = []
            if e.get('learned'):
                tags.append('learned')
            self.tree.insert('', 'end', iid=str(i),
                             values=self._row_ui_values(i, e),
                             tags=tuple(tags))
        self._last_row = -1
        self._sync_note_markers()
        self._refresh_subtitle_limit_highlights()
        self._refresh_overlap_state()
        if hasattr(self, 'wave_edit_primary'):
            self._refresh_wave_edit_bar()
        if hasattr(self, "find_bar") and self.find_bar.winfo_ismapped():
            self.win.after_idle(self._find_refresh)
        self._text_needs = None
        self._schedule_fit()
        elog.log(f"[PERF] REFILL_TREE_TOTAL {round((time.perf_counter() - _t0) * 1000, 1)}ms rows={len(self.entries)}")

    # ---------- 字幕时间重叠 ----------
    @staticmethod
    def _find_overlap_pairs(entries, eps: float = 0.001):
        """返回所有相邻时间重叠对，按重叠开始时间排序。

        比较使用毫秒容差；首尾刚好相接（前句 end == 后句 start）不算重叠。
        """
        rows = []
        for i, e in enumerate(entries or []):
            try:
                st, en = float(e['start']), float(e['end'])
            except (KeyError, TypeError, ValueError):
                continue
            if en <= st:
                continue
            rows.append((st, en, i))
        rows.sort(key=lambda x: (x[0], x[1], x[2]))
        pairs = []
        active = []
        for st, en, i in rows:
            active = [(j, aj, aj_en) for (j, aj, aj_en) in active
                      if aj_en > st + eps]
            for j, aj, aj_en in active:
                overlap_start = max(st, aj)
                overlap_end = min(en, aj_en)
                amount = overlap_end - overlap_start
                if amount > eps:
                    pairs.append({
                        'i': min(i, j), 'j': max(i, j),
                        'start': round(overlap_start, 6),
                        'end': round(overlap_end, 6),
                        'amount': round(amount, 6),
                    })
            active.append((i, st, en))
        pairs.sort(key=lambda p: (p['start'], p['i'], p['j']))
        return pairs

    def _overlap_dialog_items(self):
        entries = self.entries
        out = []
        for p in self._overlap_pairs:
            i, j = int(p.get('i', -1)), int(p.get('j', -1))
            if not (0 <= i < len(entries) and 0 <= j < len(entries)):
                continue
            left, _ = self._split_text(entries[i].get('text') or '')
            right, _ = self._split_text(entries[j].get('text') or '')
            text = (left.strip() + '  ↔  ' + right.strip()).strip()
            item = dict(p)
            item['text'] = text
            out.append(item)
        return out

    def _schedule_overlap_refresh(self):
        if getattr(self, '_closed', False) or not hasattr(self, 'tree'):
            return
        if self._overlap_refresh_job is not None:
            return
        try:
            self._overlap_refresh_job = self.win.after_idle(self._run_overlap_refresh)
        except tk.TclError:
            self._overlap_refresh_job = None

    def _run_overlap_refresh(self):
        self._overlap_refresh_job = None
        if getattr(self, '_closed', False):
            return
        self._refresh_overlap_state()

    def _refresh_overlap_state(self):
        if not hasattr(self, 'tree'):
            return
        old_rows = set(getattr(self, '_overlap_rows', set()) or set())
        pairs = self._find_overlap_pairs(self.entries)
        new_rows = set()
        for p in pairs:
            new_rows.add(int(p['i']))
            new_rows.add(int(p['j']))
        self._overlap_pairs = pairs
        self._overlap_rows = new_rows
        affected = old_rows | new_rows
        for i in sorted(affected):
            iid = str(i)
            if not self.tree.exists(iid):
                continue
            try:
                tags = [t for t in self.tree.item(iid, 'tags') if t != 'overlap']
                if i in new_rows:
                    tags.append('overlap')
                self.tree.item(iid, values=self._row_ui_values(i, self.entries[i]),
                               tags=tuple(tags))
            except (IndexError, tk.TclError):
                pass
        if hasattr(self, 'overlap_status_label'):
            try:
                self.overlap_status_label.config(
                    text=(f"⚠ 重叠 {len(pairs)} 处" if pairs else ''))
            except tk.TclError:
                pass
        regions = []
        seen = set()
        for p in pairs:
            key = (p['start'], p['end'])
            if key in seen:
                continue
            seen.add(key)
            regions.append({'start': p['start'], 'end': p['end']})
        try:
            self.timeline.overlap_regions = regions
            self.timeline.request_redraw()
        except (AttributeError, tk.TclError):
            pass
        dlg = getattr(self, '_overlap_dialog', None)
        if dlg is not None:
            try:
                if dlg.win.winfo_exists():
                    dlg.set_items(self._overlap_dialog_items())
            except tk.TclError:
                self._overlap_dialog = None
        sig = len(pairs)
        if sig != getattr(self, '_overlap_pair_sig', None):
            self._overlap_pair_sig = sig
            elog.log(f"字幕时间重叠: {sig} 处 rows={sorted(new_rows)}")

    def show_overlap_window(self):
        """打开/唤醒非模态重叠列表；窗口保持打开，可继续操作波形。"""
        self._refresh_overlap_state()
        dlg = getattr(self, '_overlap_dialog', None)
        try:
            if dlg is not None and dlg.win.winfo_exists():
                dlg.set_items(self._overlap_dialog_items())
                dlg.reveal()
                return
        except tk.TclError:
            pass
        try:
            dlg = OverlapDialog(
                self.win, self._overlap_dialog_items(),
                on_locate=self._locate_overlap,
                on_refresh=self._refresh_overlap_state,
                on_close=self._on_overlap_dialog_closed,
                geometry=str(self.get_pref('overlap_geometry', '') or ''),
                on_geometry=lambda g: self.set_pref('overlap_geometry', g),
                topmost=bool(self.get_pref('overlap_topmost', True)),
            )
            self._overlap_dialog = dlg
        except Exception as exc:
            try:
                messagebox.showerror('字幕时间重叠', f'打开重叠列表失败：\n{exc}', parent=self.win)
            except Exception:
                pass

    def _on_overlap_dialog_closed(self):
        self._overlap_dialog = None

    def _locate_overlap(self, item):
        try:
            i, j = int(item.get('i', -1)), int(item.get('j', -1))
        except (TypeError, ValueError):
            return
        if not (0 <= i < len(self.entries) and 0 <= j < len(self.entries)):
            return
        try:
            self._end_cell_edit(commit=True)
        except Exception:
            pass
        self._quiet_select = True
        try:
            self.tree.selection_set((str(i), str(j)))
            self.tree.focus(str(i))
            self.tree.see(str(i))
            self.timeline.select(i)
            self.win.after(80, self._clear_quiet_select)
        except tk.TclError:
            pass
        start = float(item.get('start', self.entries[i]['start']))
        end = float(item.get('end', self.entries[j]['end']))
        try:
            self.timeline.ensure_range_visible(start, end)
        except tk.TclError:
            pass
        self._jump_to(start)
        self._say(f"已定位重叠：第 {i + 1} 行与第 {j + 1} 行，{_fmt(start)} ~ {_fmt(end)}")
        try:
            self.win.after(60, self.timeline.canvas.focus_set)
        except tk.TclError:
            pass

    def _overlap_parent(self):
        dlg = getattr(self, '_overlap_dialog', None)
        try:
            if dlg is not None and dlg.win.winfo_exists():
                return dlg.win
        except tk.TclError:
            pass
        return self.win

    def _confirm_overlap_export(self, action: str) -> bool:
        """导出/保存前的重叠检查；默认返回修改，用户可明确仍然导出。"""
        pairs = self._find_overlap_pairs(self.entries)
        if not pairs:
            return True
        self._refresh_overlap_state()
        lines = [f"检测到 {len(pairs)} 处相邻字幕时间重叠。", '']
        for p in pairs[:6]:
            i, j = p['i'], p['j']
            lines.append(f"#{i + 1} ↔ #{j + 1}："
                         f"{_fmt(p['start'])} ~ {_fmt(p['end'])}，"
                         f"重叠 {p['amount']:.3f}s")
        if len(pairs) > 6:
            lines.append(f"……另有 {len(pairs) - 6} 处")
        lines += ['', '默认返回修改；需要强制继续时才选“仍然保存/仍然导出”。']
        still = '仍然导出' if ('导出' in action or 'Anki' in action) else '仍然保存'
        try:
            answer = OverlapConfirmDialog(
                self._overlap_parent(), action, '\n'.join(lines),
                still_label=still).show()
        except Exception:
            answer = None
        if answer is True:
            return True
        if answer is False:
            self.show_overlap_window()
        return False

    def subtitle_limit_highlight_sides(self):
        """返回 (原文超限高亮, 译文超限高亮)；兼容旧版单一开关。"""
        has_p = 'subtitle_limit_highlight_primary' in self._prefs
        has_s = 'subtitle_limit_highlight_secondary' in self._prefs
        if not has_p and not has_s:
            old = bool(self._prefs.get('subtitle_limit_highlight', False))
            self.set_pref('subtitle_limit_highlight_primary', old)
            self.set_pref('subtitle_limit_highlight_secondary', old)
            return old, old
        return (bool(self._prefs.get('subtitle_limit_highlight_primary', False)),
                bool(self._prefs.get('subtitle_limit_highlight_secondary', False)))

    def refresh_subtitle_limit_highlights(self):
        """编辑设置切换后立即刷新表格里的超限行标记。"""
        self._refresh_subtitle_limit_highlights()

    def _refresh_subtitle_limit_highlights(self):
        if not hasattr(self, 'tree') or not hasattr(self, 'limit_count_label'):
            return
        enabled_p, enabled_s = self.subtitle_limit_highlight_sides()
        enabled = enabled_p or enabled_s
        limits = self.subtitle_line_limits()
        over = set()
        over_p = set()
        over_s = set()
        row_kinds = {}
        if enabled:
            for i, e in enumerate(self.entries):
                primary, secondary = self._split_text(e.get('text', ''))
                for part, side in ((primary, 'p'), (secondary, 's')):
                    if side == 'p' and not enabled_p:
                        continue
                    if side == 's' and not enabled_s:
                        continue
                    if not str(part).strip():
                        continue
                    try:
                        count, limit, _comfort, kind, _total = _subtitle_limit_metrics(
                            part, limits=limits)
                    except Exception:
                        continue
                    if count > limit:
                        over.add(i)
                        if side == 'p':
                            over_p.add(i)
                        else:
                            over_s.add(i)
                        row_kinds.setdefault(i, set()).add(kind)
        self._limit_over_rows = over
        self._limit_over_primary = over_p
        self._limit_over_secondary = over_s
        breakdown = {'en': 0, 'zh': 0, 'ja': 0, 'mixed': 0}
        for kinds in row_kinds.values():
            for kind in kinds:
                if kind in breakdown:
                    breakdown[kind] += 1
        for iid in self.tree.get_children():
            try:
                i = int(iid)
                tags = [t for t in self.tree.item(iid, 'tags') if t != 'over_limit']
                if enabled and i in over:
                    tags.append('over_limit')
                self.tree.item(iid, tags=tuple(tags))
            except (TypeError, ValueError, tk.TclError):
                pass
        try:
            if enabled and over:
                parts = []
                if enabled_p and over_p:
                    parts.append(f"原文{len(over_p)}")
                if enabled_s and over_s:
                    parts.append(f"译文{len(over_s)}")
                text = f"超限 {len(over)} 行" + (f"（{' / '.join(parts)}）" if parts else "")
                color = '#b00020'
            elif enabled:
                text = "无超限行"
                color = '#666666'
            else:
                text = ""
                color = '#666666'
            self.limit_count_label.config(text=text, foreground=color)
        except tk.TclError:
            pass
        try:
            sig = (enabled, len(over))
            if sig != getattr(self, '_limit_highlight_sig', None):
                self._limit_highlight_sig = sig
                elog.log(f"字幕超限行高亮: primary={enabled_p} secondary={enabled_s} "
                         f"rows={len(over)} limits={limits} breakdown={breakdown}")
        except Exception:
            pass

    def _refresh_row(self, i: int, refresh_limits=True):
        if self.tree.exists(str(i)):
            self.tree.item(str(i), values=self._row_ui_values(i, self.entries[i]))
            self._apply_learned_tag(i)
            if refresh_limits:
                self._refresh_subtitle_limit_highlights()
            self._text_needs = None
            self._schedule_fit()

    def _drop_draft_if_other_row(self, i: int):
        d = self.timeline.draft
        if d and d['i'] != i:
            old = d['i']
            self.timeline.clear_draft()
            self._say(f"已放弃 #{old + 1} 的未提交修改")

    def _on_tree_press(self, e):
        """记录这一次点击是否带 Ctrl / Shift（多选操作）；<<TreeviewSelect>> 在 Button-1 之后触发"""
        self._multi_click = bool(e.state & 0x0005)         # 0x1 = Shift，0x4 = Control
        elog.log(f"字幕表点击 x={e.x} y={e.y} 多选={self._multi_click}")
        self.win.after(50, self._clear_multi_click)

    def _clear_multi_click(self):
        self._multi_click = False

    def _on_tree_manual_row_click(self, event):
        """点同一行不会触发 <<TreeviewSelect>>；这里补一次手动选中后的跟读跟随。"""
        if getattr(self, '_quiet_select', False) or getattr(self, '_col_drag_snap', None):
            return
        try:
            if int(getattr(event, 'state', 0)) & 0x0005:
                return
            if self.tree.identify_region(event.x, event.y) not in ('cell', 'tree'):
                return
            row = self.tree.identify_row(event.y)
        except (AttributeError, TypeError, ValueError, tk.TclError):
            return
        if not row:
            return
        try:
            self._queue_shadowing_editor_row(int(row))
        except (TypeError, ValueError):
            return

    def _primary_row(self) -> int:
        """多选时的“主选中行”：最后点击的行（focus）；没有就取选中的第一行；都没有返回 -1"""
        sel = self.tree.selection()
        if not sel:
            return -1
        f = self.tree.focus()
        if f in sel:
            return int(f)
        return int(sel[0])

    def _on_tree_select(self, _e=None):
        sel = self.tree.selection()
        elog.log(f"选中变化 selection={sel[:5]}{'…' if len(sel) > 5 else ''}")
        if sel:
            self._sync_find_index_from_selection()
        if not sel:
            return
        # 暂停时用户主动选中行，蓝色才接管查词；程序化选中不算。
        if not self._quiet_select and not self._lookup_is_playing():
            self._lookup_manual_selection = True
        # 波形点击已经完成跟读循环重定向；随后 set selection 不能再次跳转。
        if (self._follow_active() and not self._follow_auto_exit()
                and time.time() - getattr(self, '_follow_retarget_at', 0.0) < 0.8):
            if not self._quiet_select:
                self._refresh_lookup_from_selection(sel)
            return
        if len(sel) > 1 and self._multi_click:
            if not self._quiet_select:
                self._refresh_lookup_from_selection(sel)
            return                                        # Ctrl / Shift 点击：只做选择，不跳转、不改播放
        if self._quiet_select:
            return                                        # 删除 / 合并 / 拆分后的程序化选中：不跳转，播放位置不动
        i = self._primary_row()
        if self._follow_active() and not self._follow_auto_exit():
            # 跟读循环：点击其他行时切换跟读序列并继续，而不是退出。
            self._retarget_follow_loop(i)
            self._refresh_lookup_from_selection(sel)
            self._queue_shadowing_editor_row(i)
            return
        self._drop_draft_if_other_row(i)
        self._maybe_clear_interval_edit_for_row(i)
        self._end_paused = False
        self._cancel_once_clear()
        self.timeline.select(i)
        t = self.entries[i]['start']
        a, b = self.timeline._current_range(i)
        self.timeline.ensure_range_visible(a, b)          # 整块都放进波形区，不要只露一半
        self._jump_to(t)                        # seek + 立刻定位 + 保护窗口：第一次重绘就是新位置
        self._highlight_row(t)                  # 立即把“播放”标签移到目标行，旧行不会闪淡黄
        self._sync_loop()
        self._refresh_lookup_from_selection(sel)
        self._queue_shadowing_editor_row(i)

    def _row_selection_shortcut_blocked(self):
        if self._cell_edit is not None:
            return True
        f = self.win.focus_get()
        return isinstance(f, (tk.Entry, tk.Text, ttk.Entry, ttk.Combobox, tk.Spinbox))

    def _apply_row_selection(self, items, message):
        old_quiet = self._quiet_select
        self._quiet_select = True
        try:
            if items:
                self.tree.selection_set(items)
            else:
                self.tree.selection_remove(*self.tree.get_children())
            self.win.update_idletasks()             # 让 <<TreeviewSelect>> 在 quiet 状态下走完
        finally:
            self._quiet_select = old_quiet
        self.tree.focus_set()
        self._say(message)

    def _on_select_all_rows(self, _e=None):
        if self._row_selection_shortcut_blocked():
            return None
        items = self.tree.get_children()
        if not items:
            return 'break'
        self._apply_row_selection(items, f"已全选 {len(items)} 行")
        return 'break'

    def _on_deselect_all_rows(self, _e=None):
        if self._row_selection_shortcut_blocked():
            return None
        if not self.tree.get_children():
            return 'break'
        self._apply_row_selection((), "已取消全选")
        return 'break'

    def _on_invert_rows(self, _e=None):
        if self._row_selection_shortcut_blocked():
            return None
        children = self.tree.get_children()
        if not children:
            return 'break'
        selected = set(self.tree.selection())
        new_items = [x for x in children if x not in selected]
        self._apply_row_selection(new_items, f"已反选 {len(new_items)} 行")
        return 'break'

    def _navigation_anchor_row(self):
        """方向键锚点：行内用当前播放行；空隙返回 -1；仅暂停后主动选行用蓝色行。"""
        if (not self._lookup_is_playing()
                and self._lookup_manual_selection):
            return self._primary_row()
        row = self._line_at(self._last_pos)
        if 0 <= row < len(self.entries):
            return row
        return -1

    def goto_line(self, step: int):
        elog.log(f"切换字幕行 step={step}")
        """切到上一句（-1）/ 下一句（+1）：选中、波形滚动、视频跳到句首；有草稿时丢弃并提示"""
        if not self.entries:
            return
        visible = self._visible_rows()
        if not visible:
            self._say("没有未掌握的字幕行")
            return
        cur = self._navigation_anchor_row()
        gap = cur < 0 or cur not in visible
        elog.log(f"导航锚点: cur={cur} gap={gap} step={step} "
                 f"playing={self._lookup_is_playing()} "
                 f"manual={self._lookup_manual_selection} "
                 f"selected={self._primary_row()} pos={self._last_pos}")
        if gap:
            # 空隙没有“当前行”，不能对最后播放行做 ±1；按时间取前后句。
            if step > 0:
                cur = next((i for i in visible
                            if self.entries[i]['start'] > self._last_pos), -1)
                if cur < 0:
                    cur = visible[0]
                idx = visible.index(cur)
            else:
                cur = next((i for i in reversed(visible)
                            if self.entries[i]['start'] < self._last_pos), -1)
                if cur < 0:
                    cur = visible[-1]
                idx = visible.index(cur)
        else:
            idx = visible.index(cur) + step
        j = visible[max(0, min(len(visible) - 1, idx))]
        self._end_paused = False
        if self.timeline.draft:
            self._drop_draft_if_other_row(-1)
        self._end_cell_edit(commit=True)
        self.tree.selection_set(str(j))                      # 触发 _on_tree_select：选中 + 跳转 + 同步循环
        self.tree.see(str(j))
        self._center_row(str(j))
        a, b = self.timeline._current_range(j)
        self.timeline.ensure_range_visible(a, b)

    def _on_key_updown(self, step: int):
        try:
            f = self.win.focus_get()
            elog.log(
                f"查找调试 UpDown: step={step} focus={f.winfo_class() if f is not None else None} "
                f"filter={getattr(self, 'find_filter_var', None).get() if hasattr(self, 'find_filter_var') else None} "
                f"matches={len(getattr(self, '_find_matches', []))} index={getattr(self, '_find_index', None)}")
        except Exception:
            pass
        if self._cell_edit:
            return None                                       # 单元格编辑中保持“提交并编辑上一行 / 下一行”
        if isinstance(self.win.focus_get(), (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox, tk.Spinbox)):
            return None
        if (getattr(self, "find_bar", None) is not None
                and self.find_bar.winfo_ismapped()
                and self.find_filter_var.get()):
            self._find_step_visible(step)
            return 'break'
        self.goto_line(step)
        return 'break'

    def _on_tree_double(self, e):
        row = self.tree.identify_row(e.y)
        col = self.tree.identify_column(e.x)
        cid = self._col_at(e.x)
        if row and col and cid:
            self._begin_cell_edit(int(row), cid)
            return 'break'

    def _on_tree_f2(self, _e):
        i = self._primary_row()
        cols = self._visible_text_cols()
        if i >= 0 and cols:                               # 两列都隐藏时 F2 无效
            self._begin_cell_edit(i, cols[0])

    # ---------- Enter 临时查词窗口 ----------
    def lookup_auto_copy_pref(self) -> bool:
        return bool(self._prefs.get('lookup_auto_copy', False))

    def lookup_copy_word_pref(self) -> bool:
        return bool(self._prefs.get('lookup_copy_word', False))

    def _copy_lookup_word(self, word: str, source: str = 'unknown'):
        """查词窗口高亮单词时复制；默认关闭，供外部程序读取剪贴板。"""
        word = str(word or '').strip()
        pref = self.lookup_copy_word_pref()
        elog.log(f"[查词复制] source={source} pref={pref} len={len(word)} "
                 f"word={word[:80]!r}")
        if not pref:
            return
        if not word:
            elog.log("[查词复制] 空单词，跳过")
            return
        self._set_lookup_clipboard(word)
        elog.log(f"[查词复制] 已写入剪贴板 len={len(word)}")
        try:
            self._auto_log(f"copy-word source={source} len={len(word)} text={word[:80]}")
        except Exception:
            pass

    def lookup_keep_window_pref(self) -> bool:
        """关闭查词窗口时保留 WebView2 页面（默认保留）。"""
        return bool(self.get_pref('lookup_keep_window', True))

    def _wordbook_settings(self):
        try:
            paths = wordbook.merge_paths(self.get_pref('wordbook_paths', {}))
        except Exception:
            paths = wordbook.default_paths()
        auto = bool(self.get_pref('wordbook_auto', False))
        return paths, auto

    def _sync_web_wordbook(self, server=None):
        server = server or getattr(self, '_embedded_server', None)
        if server is None or not hasattr(server, 'set_wordbook'):
            return
        try:
            paths, auto = self._wordbook_settings()
            server.set_wordbook(paths, auto)
            server.set_nhk_first_only(
                bool(self.get_pref('lookup_nhk_first_only', False)))
            if hasattr(server, 'set_example_break'):
                server.set_example_break(
                    bool(self.get_pref('lookup_example_break', False)))
        except Exception as exc:
            elog.log(f'wordbook settings sync failed: {exc!r}')

    def lookup_topmost_pref(self) -> bool:
        return bool(self._prefs.get('lookup_topmost', True))

    def set_lookup_topmost(self, on: bool):
        self.set_pref('lookup_topmost', bool(on))
        # The fixed lookup tab has no window; only the emergency Tk fallback
        # window still understands the old topmost flag.
        dlg = self._lookup_dlg
        if dlg is not None:
            try:
                dlg.attributes('-topmost', bool(on))
            except tk.TclError:
                pass

    def ruby_review_topmost_pref(self) -> bool:
        return bool(self._prefs.get('ruby_review_topmost', True))

    def set_ruby_review_topmost(self, on: bool):
        self.set_pref('ruby_review_topmost', bool(on))
        dlg = getattr(self, '_ruby_dialog', None)
        if dlg is not None:
            try:
                dlg.topmost = bool(on)
                dlg.win.attributes('-topmost', bool(on))
            except tk.TclError:
                pass

    def _save_lookup_pane_ratio(self):
        paned = getattr(self, '_lookup_paned', None)
        dlg = self._lookup_dlg
        if paned is None or dlg is None:
            return
        try:
            if not dlg.winfo_exists():
                return
            dlg.update_idletasks()
            h = paned.winfo_height()
            if h < 100:
                return
            ratio = paned.sashpos(0) / float(h)
            if 0.10 <= ratio <= 0.85:
                self.set_pref('lookup_pane_ratio_v2', round(float(ratio), 4))
        except (tk.TclError, ValueError, ZeroDivisionError):
            pass

    def _apply_lookup_pane_ratio(self, ratio):
        paned = getattr(self, '_lookup_paned', None)
        if paned is None:
            return
        try:
            h = paned.winfo_height()
            if h > 100:
                paned.sashpos(0, max(60, int(h * ratio)))
        except tk.TclError:
            pass

    def _restore_lookup_pane_ratio(self):
        paned = getattr(self, '_lookup_paned', None)
        if paned is None:
            return
        try:
            ratio = float(self._prefs.get('lookup_pane_ratio_v2', LOOKUP_PANE_DEFAULT_RATIO))
        except (TypeError, ValueError):
            ratio = LOOKUP_PANE_DEFAULT_RATIO
        ratio = min(0.85, max(0.10, ratio))
        self._apply_lookup_pane_ratio(ratio)
        # ttk.PanedWindow 在窗口 map、最大化时可能多次重排。
        # 这里在几个时间点重试，直到布局稳定；用户拖动后不会再被覆盖。
        dlg = self._lookup_dlg
        if dlg is None:
            return
        for job in list(getattr(self, '_lookup_pane_jobs', [])):
            try:
                dlg.after_cancel(job)
            except tk.TclError:
                pass
        self._lookup_pane_jobs = []
        for delay in (0, 80, 250, 600):
            try:
                job = dlg.after(
                    delay, lambda r=ratio: self._apply_lookup_pane_ratio(r))
                self._lookup_pane_jobs.append(job)
            except tk.TclError:
                break

    def _save_lookup_geometry(self):
        self._lookup_save_job = None
        dlg = self._lookup_dlg
        if dlg is None:
            return
        try:
            if not dlg.winfo_exists():
                return
            state = dlg.state()
            if state == 'normal':
                geom = dlg.geometry()
                try:
                    from ui.dpi import ui_scale, parse_geometry, format_geometry
                    scale = ui_scale()
                    parsed = parse_geometry(geom)
                    if parsed:
                        vals = [int(round(v / scale)) for v in parsed]
                        geom = format_geometry(*vals)
                except Exception:
                    pass
                self.set_pref('lookup_window', geom)
                self.set_pref('lookup_window_maximized', False)
            elif state == 'zoomed':
                self.set_pref('lookup_window_maximized', True)
        except tk.TclError:
            pass

    def _schedule_lookup_geometry_save(self, e=None):
        if e is not None and getattr(e, 'widget', None) is not self._lookup_dlg:
            return
        if self._lookup_save_job is not None:
            try:
                self.win.after_cancel(self._lookup_save_job)
            except tk.TclError:
                pass
        self._lookup_save_job = self.win.after(400, self._save_lookup_geometry)

    def _restore_lookup_geometry(self, dlg):
        """恢复查词窗口位置/大小；记录位置仍在屏幕内就原样恢复，否则居中于编辑器。"""
        sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
        try:
            from ui.dpi import scale_px, scale_coord
            w, h = scale_px(560), scale_px(420)
        except Exception:
            scale_coord = None
            w, h = 560, 420
        saved = str(self._prefs.get('lookup_window', '') or '').strip()
        try:
            from ui.dpi import parse_geometry, format_geometry, geometry_visible
            parsed = parse_geometry(saved)
        except Exception:
            parsed = format_geometry = geometry_visible = None
        if parsed:
            try:
                if scale_coord is not None:
                    w, h = scale_px(parsed[0]), scale_px(parsed[1])
                    x, y = scale_coord(parsed[2]), scale_coord(parsed[3])
                else:
                    w, h, x, y = parsed
            except Exception:
                w, h, x, y = parsed
            visible = False
            if geometry_visible is not None:
                try:
                    visible = geometry_visible(dlg, x, y, w, h)
                except Exception:
                    visible = False
            if visible:
                geom = (format_geometry(w, h, x, y) if format_geometry
                        else f"{w}x{h}+{x}+{y}")
                dlg.geometry(geom)
                return
        x = self.win.winfo_rootx() + max(0, (self.win.winfo_width() - w) // 2)
        y = self.win.winfo_rooty() + max(0, (self.win.winfo_height() - h) // 2)
        w = max(320, min(w, max(320, sw - 20)))
        h = max(220, min(h, max(220, sh - 80)))
        x = max(0, min(x, max(0, sw - w)))
        y = max(0, min(y, max(0, sh - h - 40)))
        dlg.geometry(f"{w}x{h}+{x}+{y}")

    def _on_window_lookup_enter(self, e=None):
        """波形/标尺点过之后焦点不在字幕表时，回车仍然打开查词助手。"""
        if self._region_selection_active():
            self._forward_region_selection_key(
                'KP_ENTER' if getattr(e, 'keysym', '') == 'KP_Enter'
                else 'ENTER')
            return 'break'
        if self._cell_edit is not None:
            return 'break'          # 单元格编辑中 Enter 只提交，不触发查词
        try:
            focus = self.win.focus_get()
        except tk.TclError:
            focus = None
        if focus not in (self.tree, self.win, self.timeline,
                         getattr(self.timeline, 'canvas', None)):
            return None
        return self._on_lookup_enter(e)

    def _on_lookup_enter(self, e=None):
        if self._region_selection_active():
            self._forward_region_selection_key(
                'KP_ENTER' if getattr(e, 'keysym', '') == 'KP_Enter'
                else 'ENTER')
            return 'break'
        _state = int(getattr(e, 'state', 0) or 0) if e is not None else 0
        if (_state & 0x0004) and not (_state & 0x0001):
            # Ctrl+Enter：字幕表的 <Return> 绑定也会命中它并 break，
            # 导致窗口级 <Control-Return> 收不到，这里直接转给发送逻辑。
            return self._send_web_ai_app(e)
        if _state & 0x0001:
            return None                                   # Shift+Enter 留给拆分
        if self._cell_edit is not None:
            return None                                   # 单元格编辑中，Enter 只提交编辑
        f = self.win.focus_get()
        if isinstance(f, (tk.Entry, tk.Text, ttk.Entry, ttk.Combobox, tk.Spinbox)):
            return None
        sel = sorted(int(x) for x in self.tree.selection())
        if not sel:
            self._say("先选中字幕行再按 Enter 查词")
            return 'break'
        dlg = getattr(self, '_web_ai_window', None)
        webai_open = bool(dlg is not None and getattr(dlg, 'alive', False))
        active_tab = self._lookup_dock_active_tab()
        if active_tab == 'webai':
            # Web AI -> lookup: refresh the lookup content for the current row.
            self._show_lookup_window(sel)
        elif active_tab == 'lookup':
            self._refresh_lookup_from_active(sel)
            if webai_open:
                # lookup -> Web AI without sending.  Ctrl+Enter still sends.
                self._show_lookup_dock_tab('webai')
            else:
                # Open the Web AI tab on the first Enter as well; previously
                # this needed a manual click on the tab before Enter worked.
                self.open_web_ai()
        else:
            self._show_lookup_window(sel)
        self._focus_editor_after_lookup()
        if self._lookup_dock_active_tab() == 'lookup':
            self._schedule_lookup_focus_restore()
        return 'break'

    def _focus_editor_after_lookup(self):
        """Keep the keyboard in the editor so Enter can keep switching tabs."""
        self._lookup_focus_job = None
        self._lookup_focus_guard_until = 0.0
        self._lookup_web_restoring = False
        if self._closed:
            return
        try:
            self.win.deiconify()
            self.win.lift()
            self.win.focus_force()
            if self._lookup_dock_active_tab() == 'list':
                self.tree.focus_set()
            else:
                # The table is covered by a right-side tab.  Keep focus on the
                # top-level window so its Enter binding can keep switching tabs.
                self.win.focus_set()
        except tk.TclError:
            pass

    def _schedule_lookup_focus_restore(self):
        """Return focus to the editor once the embedded lookup page is ready."""
        job = getattr(self, '_lookup_focus_job', None)
        if job is not None:
            try:
                self.win.after_cancel(job)
            except tk.TclError:
                pass
        self._lookup_focus_restore_until = time.monotonic() + 3.0
        self._lookup_focus_restore_phase = 0
        try:
            self._lookup_focus_job = self.win.after(
                150, self._poll_lookup_focus_restore)
        except tk.TclError:
            self._lookup_focus_job = None

    def _poll_lookup_focus_restore(self):
        self._lookup_focus_job = None
        if self._closed or self._lookup_dock_active_tab() != 'lookup':
            return
        server = getattr(self, '_embedded_server', None)
        ready = bool(server is not None and getattr(server, 'page_ready', False))
        phase = int(getattr(self, '_lookup_focus_restore_phase', 0) or 0)
        deadline = float(getattr(self, '_lookup_focus_restore_until', 0.0) or 0.0)
        if not ready and phase == 0 and time.monotonic() < deadline:
            try:
                self._lookup_focus_job = self.win.after(
                    150, self._poll_lookup_focus_restore)
            except tk.TclError:
                self._lookup_focus_job = None
            return
        self._focus_editor_after_lookup()
        phase += 1
        self._lookup_focus_restore_phase = phase
        if phase < 2:
            try:
                self._lookup_focus_job = self.win.after(
                    450, self._poll_lookup_focus_restore)
            except tk.TclError:
                self._lookup_focus_job = None

    def _fill_lookup_text(self, txt, content):
        # 临时查词草稿板：可以编辑/删除，但不会写回字幕。
        txt.delete('1.0', tk.END)
        txt.insert('1.0', content)
        txt.see('1.0')
        self._clear_lookup_result()

    def _clear_lookup_result(self):
        t = getattr(self, '_lookup_result_text', None)
        if t is not None:
            try:
                t.config(state='normal')
                t.delete('1.0', tk.END)
                t.config(state='disabled')
            except tk.TclError:
                pass
        self._lookup_hover_key = None
        self._cancel_lookup_hover()

    def _set_lookup_result(self, content: str):
        t = getattr(self, '_lookup_result_text', None)
        if t is None:
            return
        try:
            t.config(state='normal')
            t.delete('1.0', tk.END)
            t.insert('1.0', content or '')
            t.config(state='disabled')
            t.see('1.0')
        except tk.TclError:
            pass

    def _lookup_result_copy(self, _e=None):
        t = getattr(self, '_lookup_result_text', None)
        if t is None:
            return 'break'
        try:
            s = t.get('sel.first', 'sel.last')
        except tk.TclError:
            s = ''
        if s:
            self._set_lookup_clipboard(s)
            self._say(f"已复制 {len(s)} 个字符")
        return 'break'

    def _cancel_lookup_hover(self):
        if self._lookup_hover_after is not None:
            try:
                if self._lookup_text is not None:
                    self._lookup_text.after_cancel(self._lookup_hover_after)
                else:
                    self.win.after_cancel(self._lookup_hover_after)
            except tk.TclError:
                pass
            self._lookup_hover_after = None

    def _lookup_token_at(self, x, y):
        t = self._lookup_text
        if t is None:
            return None
        try:
            # 标题栏/边框附近有时会收到 (0,0) 或越界坐标；先丢掉。
            if x < 0 or y < 0 or x >= t.winfo_width() or y >= t.winfo_height():
                return None
            idx = t.index(f"@{int(x)},{int(y)}")
            line, col = (int(v) for v in idx.split('.'))
            line_text = t.get(f"{line}.0", f"{line}.end")
        except (tk.TclError, ValueError):
            return None
        tokens = list(_LOOKUP_WORD_RE.finditer(line_text))
        for n, m in enumerate(tokens):
            # 严格用 < end：鼠标停在句子末尾空白处 / 文字右边时，
            # Tk 会返回 line.end，不能因此把最后一个单词（如 George）当成悬停目标。
            if not (m.start() <= col < m.end()):
                continue
            # 再用字符像素框确认指针确实落在单词上，而不是左上角空白/标题栏边缘。
            try:
                bb = t.bbox(f"{line}.{m.start()}")
            except tk.TclError:
                bb = None
            if not bb:
                return None
            bx, by, bw, bh = bb
            if y < by or y >= by + bh or x < bx:
                return None
            return line, line_text, tokens, n, m
        return None

    @staticmethod
    def _lookup_phrase_candidates(line_text, tokens, n, max_words=6):
        """从悬停单词开始，返回 [(最长词组, start, end), ..., (单词, start, end)]。"""
        if not (0 <= n < len(tokens)):
            return []
        parts = [tokens[n].group()]
        spans = [(tokens[n].start(), tokens[n].end())]
        prev_end = tokens[n].end()
        for m in tokens[n + 1:]:
            sep = line_text[prev_end:m.start()]
            # 只允许空格/连字符/撇号；逗号、句号等就停止，避免跨句拼词组
            if re.search(r"[^\s'’\-]", sep):
                break
            parts.append(m.group())
            spans.append((m.start(), m.end()))
            prev_end = m.end()
            if len(parts) >= max_words:
                break
        return [
            (' '.join(parts[:k]), spans[0][0], spans[k - 1][1])
            for k in range(len(parts), 0, -1)
        ]

    def _on_lookup_hover(self, event):
        tok = self._lookup_token_at(event.x, event.y)
        t = self._lookup_text
        if tok is None or t is None:
            self._cancel_lookup_hover()
            self._lookup_hover_key = None
            try:
                t.tag_remove('lookup_hover', '1.0', 'end')
            except (tk.TclError, AttributeError):
                pass
            return
        line, line_text, tokens, n, m = tok
        candidates = self._lookup_phrase_candidates(line_text, tokens, n)
        if not candidates:
            return
        key = (line, candidates[0][0])
        if key == self._lookup_hover_key:
            # 关键：同一单词内继续移动鼠标时，不要取消已经安排好的查询，
            # 否则指针一抖就会把 35ms 后那次查询取消，表现为“悬停没反应”。
            return
        self._cancel_lookup_hover()
        self._lookup_hover_key = key
        try:
            t.tag_remove('lookup_hover', '1.0', 'end')
            t.tag_add('lookup_hover', f"{line}.{m.start()}", f"{line}.{m.end()}")
        except tk.TclError:
            pass
        self._lookup_hover_after = t.after(
            35, lambda: self._lookup_do_hover(line, candidates))

    def _on_lookup_leave(self, _e=None):
        self._cancel_lookup_hover()
        self._lookup_hover_key = None
        try:
            if self._lookup_text is not None:
                self._lookup_text.tag_remove('lookup_hover', '1.0', 'end')
        except tk.TclError:
            pass

    def _lookup_query_current(self, _e=None):
        """兜底：选中词/词组，或把光标放在词上，点“查词”/Ctrl+D。"""
        t = self._lookup_text
        if t is None:
            return 'break'
        try:
            selected = t.get('sel.first', 'sel.last').strip()
        except tk.TclError:
            selected = ''
        if selected:
            try:
                start_idx = t.index('sel.first')
                line, col = (int(x) for x in start_idx.split('.'))
                t.tag_remove('lookup_hover', '1.0', 'end')
                t.tag_add('lookup_hover', f"{line}.{col}",
                          f"{line}.{col + len(selected)}")
                self._lookup_do_hover(
                    line, [(selected, col, col + len(selected))])
            except (tk.TclError, ValueError):
                pass
            return 'break'
        try:
            idx = t.index('insert')
            line, col = (int(x) for x in idx.split('.'))
            line_text = t.get(f"{line}.0", f"{line}.end")
        except (tk.TclError, ValueError):
            return 'break'
        tokens = list(_LOOKUP_WORD_RE.finditer(line_text))
        for n, m in enumerate(tokens):
            if m.start() <= col <= m.end():
                try:
                    t.tag_remove('lookup_hover', '1.0', 'end')
                    t.tag_add('lookup_hover', f"{line}.{m.start()}", f"{line}.{m.end()}")
                except tk.TclError:
                    pass
                candidates = self._lookup_phrase_candidates(line_text, tokens, n)
                if candidates:
                    self._lookup_do_hover(line, candidates)
                break
        return 'break'

    def _lookup_do_hover(self, line, candidates):
        self._lookup_hover_after = None
        try:
            if self._lookup_result_text is None or self._lookup_text is None:
                return
            if self.lookup_copy_word_pref():
                t = self._lookup_text
                try:
                    ranges = t.tag_ranges('lookup_hover')
                    word = t.get(ranges[0], ranges[-1]) if ranges else ''
                except (tk.TclError, IndexError):
                    word = ''
                if not word and candidates:
                    word = str(candidates[0][0])
                self._copy_lookup_word(word, source='tk')
            # 鼠标可能已经移到别的词/窗口；内容变了就放弃这次旧查询。
            if int(self._lookup_text.index('end-1c').split('.')[0]) < line:
                return
        except (tk.TclError, ValueError):
            return

        try:
            from core import yomitan_dict
            active = yomitan_dict.enabled_dictionaries()
            if not active:
                self._lookup_hover_key = None
                self._set_lookup_result(
                    "还没有启用的 Yomitan 词典。\n\n"
                    "打开 设置 → 查词，导入并启用词典后，"
                    "鼠标悬停单词即可查询。")
                return
            if len(active) == 1:
                title = active[0][0].get('title') or 'Yomitan 词典'
                label = f"词典：{title}"
            else:
                label = f"词典：{len(active)} 本启用"
            if self._lookup_result_label is not None:
                self._lookup_result_label.config(text=label)
            sig = tuple((e.get('id'), e.get('db_size'), e.get('enabled')) for e, _d in active)
            tag_filter = str(self._prefs.get('lookup_tag_filter', '') or '').strip()
            key = (tuple(c[0] for c in candidates), sig, tag_filter)
            entries = self._lookup_cache.get(key)
            if entries is None:
                entries = yomitan_dict.lookup_all(list(key[0]), tag_filter=tag_filter)
                if len(self._lookup_cache) > 120:
                    self._lookup_cache.clear()
                self._lookup_cache[key] = entries
            if not entries:
                extra = f"\n\n当前标签过滤：{tag_filter}" if tag_filter else ""
                self._set_lookup_result(
                    f"未找到：{candidates[0][0]}{extra}\n\n可以试试查原形，或换一个词。")
                return
            match = entries[0].get('match') or candidates[-1][0]
            prefix = bool(entries[0].get('prefix'))
            # 命中词组时把高亮扩大到整个词组
            if not prefix:
                for text, start, end in candidates:
                    if text.lower() == match.lower():
                        try:
                            self._lookup_text.tag_remove('lookup_hover', '1.0', 'end')
                            self._lookup_text.tag_add(
                                'lookup_hover', f"{line}.{start}", f"{line}.{end}")
                        except tk.TclError:
                            pass
                        break
            self._render_lookup_result(match, entries, prefix)
        except Exception as e:
            self._set_lookup_result(f"查词失败：\n{e}")

    def _lookup_phonetic(self, entry) -> str:
        raw = str(entry.get('markup') or entry.get('gloss') or '')
        m = re.search(r"(?<![\w/])/[^/\n]{1,80}/", raw[:600])
        return m.group(0) if m else ''

    def _insert_lookup_chip(self, t, text: str, tag: str):
        text = re.sub(r"\s+", " ", str(text or "")).strip()
        if not text:
            return
        if len(text) > 30:
            text = text[:30] + "…"
        t.insert(tk.END, " ")
        t.insert(tk.END, f" {text} ", (tag,))

    def _style_lookup_lines(self, t, start_index: str):
        try:
            end = t.index('end-1c')
            line = t.index(f"{start_index} linestart")
        except tk.TclError:
            return
        while t.compare(line, '<', end):
            try:
                line_end = t.index(f"{line} lineend")
                raw = t.get(line, line_end)
            except tk.TclError:
                return
            clean = re.sub(r"\[\[[^\]]*\]\]", "", raw).strip()
            if clean:
                tag = ''
                if re.match(r"^[•●]\s*\d+", clean):
                    tag = 'render_sense'
                elif re.match(r"^[•●]\s*[–—\-]", clean):
                    tag = 'render_example'
                elif re.match(r"^(Related topics|Corpus examples|Word family|Word origin|Synonyms|Thesaurus|Register|Grammar|Collocations|Phrases)\b", clean, re.I):
                    tag = 'render_label'
                elif re.match(r"^[►→]", clean):
                    tag = 'render_link'
                elif re.match(r"^[•●]", clean):
                    tag = 'render_bullet'
                else:
                    cjk = sum(1 for c in clean if '\u4e00' <= c <= '\u9fff')
                    letters = sum(1 for c in clean if c.isalpha() and not ('\u4e00' <= c <= '\u9fff'))
                    if cjk >= 2 and cjk >= letters:
                        tag = 'render_cn'
                if tag:
                    t.tag_add(tag, line, line_end)
            try:
                line = t.index(f"{line}+1line")
            except tk.TclError:
                break

    def _insert_lookup_markup(self, t, markup: str, base_tag: str = 'lookup_body'):
        if not markup:
            return
        token_re = re.compile(r"\[\[(/?)(b|i|u|s|c)(?:=([^\]]+))?\]\]")
        active = []
        pos = 0
        for m in token_re.finditer(markup):
            text = markup[pos:m.start()]
            if text:
                tags = tuple(dict.fromkeys([base_tag] + active))
                t.insert(tk.END, text, tags)
            closing, kind, color = m.group(1), m.group(2), m.group(3)
            if not closing:
                if kind == 'c':
                    color = str(color or '').strip()
                    if not re.match(r"^#[0-9a-fA-F]{3,8}$", color):
                        pos = m.end()
                        continue
                    tag = 'md_color_' + color.lstrip('#').lower()
                    try:
                        t.tag_configure(tag, foreground=color)
                    except tk.TclError:
                        pos = m.end()
                        continue
                else:
                    tag = 'md_' + kind
                active.append(tag)
            else:
                prefix = 'md_color_' if kind == 'c' else 'md_' + kind
                for i in range(len(active) - 1, -1, -1):
                    if active[i].startswith(prefix):
                        del active[i:]
                        break
            pos = m.end()
        tail = markup[pos:]
        if tail:
            t.insert(tk.END, tail, tuple(dict.fromkeys([base_tag] + active)))

    def _render_lookup_result(self, match: str, entries, prefix: bool):
        t = self._lookup_result_text
        if t is None:
            return
        try:
            t.config(state='normal')
            t.delete('1.0', tk.END)
            kind = "词组" if " " in match else "单词"
            dict_count = len({str(e.get('dict_title') or '') for e in entries})
            if prefix:
                title = f"没有精确词条，以下是以“{match}”开头的建议"
            else:
                title = f"匹配{kind}：{match}"
            if dict_count > 1:
                title += f"    {dict_count} 本词典 / {len(entries)} 条"
            t.insert(tk.END, title + "\n", ('render_title',))

            last_dict = None
            shown = 0
            for idx, e in enumerate(entries[:8], 1):
                term = str(e.get('term') or match)
                pos = str(e.get('pos') or '').strip()
                dict_title = str(e.get('dict_title') or '').strip()
                freq_label = str(e.get('freq_label') or e.get('freq') or '').strip()
                phon = self._lookup_phonetic(e)

                if dict_title and dict_title != last_dict:
                    if shown:
                        t.insert(tk.END, "\n")
                    t.insert(tk.END, f"词典：{dict_title}\n", ('render_group',))
                    last_dict = dict_title

                t.insert(tk.END, f"{idx}. {term}", ('render_entry',))
                if phon:
                    t.insert(tk.END, f"  {phon}", ('render_phon',))
                if e.get('match') and str(e.get('match')).lower() != match.lower():
                    t.insert(tk.END, f"  （匹配：{e.get('match')}）", ('render_muted',))
                t.insert(tk.END, "\n")

                # 标签 chip：用 Text 背景色模拟 Yomitan 的圆角标签。
                chips = []
                for p in re.split(r"[\s,]+", pos):
                    if p:
                        chips.append(('render_chip_pos', p))
                if freq_label:
                    chips.append(('render_chip_freq', "频次 " + freq_label))
                lemma = str(e.get('lemmatized_from') or '').strip()
                if lemma:
                    chips.append(('render_chip_lemma', "原形 " + lemma))
                seen_chips = set()
                for chip_tag, chip_text in chips:
                    key = (chip_tag, chip_text.lower())
                    if key in seen_chips:
                        continue
                    seen_chips.add(key)
                    self._insert_lookup_chip(t, chip_text, chip_tag)
                if chips:
                    t.insert(tk.END, "\n")

                body_start = t.index('end')
                markup = str(e.get('markup') or '')
                gloss = str(e.get('gloss') or '').strip()
                if markup:
                    self._insert_lookup_markup(t, markup[:6000], 'lookup_body')
                elif gloss:
                    t.insert(tk.END, gloss[:3500] + ("\n…（内容较长，已截断）" if len(gloss) > 3500 else ""),
                             ('lookup_body',))
                self._style_lookup_lines(t, body_start)
                t.insert(tk.END, "\n\n")
                shown += 1

            if len(entries) > 8:
                t.insert(tk.END, f"还有 {len(entries) - 8} 条结果未显示。\n", ('render_muted',))
            t.config(state='disabled')
            t.see('1.0')
        except tk.TclError:
            pass

    def _line_notes_file(self):
        return line_notes.notes_path(self.srt_path, self.project_id)

    def _line_notes_data(self):
        path = self._line_notes_file()
        key = str(path)
        if getattr(self, '_line_notes_path', '') != key:
            self._line_notes_path = key
            self._line_notes_data_cache = line_notes.load(path)
        return getattr(self, '_line_notes_data_cache', {})

    def _note_text_for_row(self, row):
        try:
            if not (0 <= int(row) < len(self.entries)):
                return ''
            entry = self.entries[int(row)]
            item = self._line_notes_data().get(line_notes.entry_key(entry)) or {}
            return str(item.get('text') or '').strip()
        except Exception:
            return ''

    def _sync_note_markers(self):
        try:
            rows = {i for i in range(len(self.entries))
                    if self._note_text_for_row(i)}
            self.timeline.note_rows = rows
            self.timeline.request_redraw()
        except Exception:
            pass

    def delete_line_note(self, row):
        try:
            row = int(row)
            if not (0 <= row < len(self.entries)):
                return
            entry = self.entries[row]
            key = line_notes.entry_key(entry)
            data = dict(self._line_notes_data())
            if key not in data:
                return
            data.pop(key, None)
            if line_notes.save(self._line_notes_file(), data):
                self._line_notes_data_cache = data
                self._sync_note_markers()
                if row == getattr(self, '_last_row', -1):
                    self._line_note_overlay_row = None
                    self._update_line_note_overlay(row, force=True)
        except Exception:
            pass

    def _open_note_at_time(self, t):
        self._show_note_subtab('note')
        text = getattr(self, '_bookmark_note_text', None)
        if text is None:
            return
        try:
            raw = text.get('1.0', 'end-1c')
            best = None
            best_dt = None
            for m in self._BOOKMARK_TS_RE.finditer(raw):
                mt = self._bookmark_ts_seconds(m.group(1))
                if mt is None:
                    continue
                dt = abs(float(mt) - float(t))
                if best_dt is None or dt < best_dt:
                    best_dt = dt
                    best = m
            if best is not None:
                pos = f'1.0+{best.start()}c'
                end = f'1.0+{best.end()}c'
                text.tag_remove('sel', '1.0', 'end')
                text.tag_add('sel', pos, end)
                text.mark_set('insert', pos)
                text.see(pos)
                text.see(end)
                text.focus_set()
        except (tk.TclError, TypeError, ValueError):
            pass

    def _on_wave_note_time_context(self, t, event):
        menu = tk.Menu(self.win, tearoff=0)
        menu.add_command(label='编辑', command=lambda v=t: self._open_note_at_time(v))
        self._last_note_time_menu = menu
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass

    def _on_wave_note_context(self, row, event):
        if not (0 <= int(row) < len(self.entries)):
            return
        menu = tk.Menu(self.win, tearoff=0)
        menu.add_command(label='编辑', command=lambda r=row: self.edit_line_note(r))
        menu.add_command(label='删除',
                         command=lambda r=row: self.delete_line_note(r))
        self._last_note_menu = menu
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass

    def _clear_line_note_overlay(self, keep_last=True):
        eng = self.engine
        if not (eng and eng.alive):
            return
        try:
            eng.command('osd-overlay', 1, 'none', '')
        except Exception:
            pass
        current = str(getattr(self, '_line_note_overlay_text', '') or '')
        if keep_last and current:
            self._last_line_note_text = current
        self._line_note_overlay_text = ''
        self._note_debug('clear')

    def _note_debug(self, message):
        # 统一写入编辑器总日志：帮助 → 关于 → 打开日志。
        try:
            elog.log(f'[备注] {message}')
        except Exception:
            pass

    def _send_line_note_overlay(self, text):
        if not bool(self.get_pref('line_note_visible', True)):
            self._clear_line_note_overlay()
            return
        eng = self.engine
        if not (eng and eng.alive):
            return
        text = str(text or '').strip()
        if not text:
            self._clear_line_note_overlay()
            return

        pos = str(self.get_pref('line_note_pos', 'top-left') or 'top-left')
        dims = getattr(eng, 'osd_dimensions', None)
        try:
            width = int((dims or {}).get('w') or 1280)
            height = int((dims or {}).get('h') or 720)
        except (TypeError, ValueError, AttributeError):
            width, height = 1280, 720
        width, height = max(320, width), max(240, height)
        mx, my = 36, 48
        try:
            style_font_size = max(6, min(120, int(self.get_pref('line_note_font_size', 40) or 40)))
        except (TypeError, ValueError):
            style_font_size = 40
        font_family = str(self.get_pref('line_note_font_family', 'Microsoft YaHei UI') or
                          'Microsoft YaHei UI').strip() or 'Microsoft YaHei UI'
        font_family = (font_family.replace('\\', '').replace('{', '')
                       .replace('}', '').replace(';', ''))
        bold = 1 if self.get_pref('line_note_bold', True) else 0
        try:
            border_style = max(0.0, min(10.0, float(self.get_pref('line_note_border', 1.0) or 1.0)))
            shadow_style = max(0.0, min(10.0, float(self.get_pref('line_note_shadow', 0.5) or 0.5)))
        except (TypeError, ValueError):
            border_style, shadow_style = 1.0, 0.5
        # 字幕 ASS 的 PlayResY=1080；备注字号/描边/阴影按同一比例换算成 OSD 像素。
        font_size = max(6.0, style_font_size * height / 1080.0)
        border = border_style * height / 1080.0
        shadow = shadow_style * height / 1080.0

        # 按 OSD 实际宽高换行：中文按 1 个字宽，英文/数字约 0.55 字宽。
        def char_units(ch):
            if ch in ' \t':
                return 0.5
            return 0.55 if ord(ch) < 128 else 1.0

        def line_units(value):
            return sum(char_units(ch) for ch in value)

        avail = max(120, width - 2 * mx)
        max_units = max(6.0, avail / max(1.0, font_size * 0.98))
        lines = []
        for para in text.replace('\r', '').split('\n'):
            para = para.strip()
            if not para:
                # 保留用户手动插入的空行，MPV 里也要显示为空白间隔。
                lines.append('')
                continue
            buf = ''
            units = 0.0
            for ch in para:
                w = char_units(ch)
                if buf and units + w > max_units:
                    cut = buf.rfind(' ')
                    if cut >= max(2, len(buf) // 2):
                        lines.append(buf[:cut])
                        buf = buf[cut + 1:].lstrip()
                    else:
                        lines.append(buf)
                        buf = ''
                    units = line_units(buf)
                buf += ch
                units += w
            if buf:
                lines.append(buf)
        if not lines:
            return
        max_lines = max(1, int((height - 2 * my) / max(1.0, font_size * 1.45)))
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] = (lines[-1][:max(1, len(lines[-1]) - 1)] + '…')
        # 用 Tk 字体实际宽度/行高测量，避免字号变化后估算偏小导致右侧/底部溢出。
        try:
            import tkinter.font as tkfont
            measured = tkfont.Font(root=self.win, family=font_family,
                                    size=-int(font_size),
                                    weight=('bold' if bold else 'normal'))
            block_w = max(8.0, max(measured.measure(line) for line in lines)) + 8
            block_h = max(8.0, measured.metrics('linespace') * len(lines) + 4)
        except Exception:
            block_w = max(8.0, max(line_units(line) for line in lines) * font_size) + 8
            block_h = len(lines) * font_size * 1.45
        block_w += border * 2 + shadow
        block_h += border * 2 + shadow

        # 统一使用左上锚点，按文字块宽高计算绝对左上角。
        # 非左上位置不再依赖 ASS 的 \an 对齐，避免部分 MPV/OSD 把文字按左上展开导致跑出画面。
        if pos in ('top-left', 'middle-left', 'bottom-left'):
            base_x = mx
        elif pos in ('top-center', 'center', 'bottom-center'):
            base_x = (width - block_w) / 2
        else:
            base_x = width - mx - block_w
        if pos in ('top-left', 'top-center', 'top-right'):
            base_y = my
        elif pos in ('middle-left', 'center', 'middle-right'):
            base_y = (height - block_h) / 2
        else:
            base_y = height - my - block_h
        try:
            off_x = max(-500, min(500, int(self.get_pref('line_note_offset_x', 0) or 0)))
            off_y = max(-500, min(500, int(self.get_pref('line_note_offset_y', 0) or 0)))
        except (TypeError, ValueError):
            off_x = off_y = 0
        x = max(mx, min(width - mx - block_w, base_x + off_x))
        y = max(my, min(height - my - block_h, base_y + off_y))
        x, y = int(round(x)), int(round(y))
        align = 7
        try:
            import ctypes
            from ctypes import wintypes
            hwnd = getattr(eng, 'hwnd', None)
            rect = wintypes.RECT()
            if hwnd and ctypes.windll.user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
                win_info = f'{rect.right - rect.left}x{rect.bottom - rect.top}@{rect.left},{rect.top}'
            else:
                win_info = 'unknown'
        except Exception:
            win_info = 'err'
        self._note_debug(
            f'send pos={pos} dims={dims!r} size={width}x{height} '
            f'font={style_font_size}->{font_size:.1f}px '
            f'family={font_family!r} bold={bold} '
            f'bord={border_style:g}->{border:.1f}px shad={shadow_style:g}->{shadow:.1f}px '
            f'off=({off_x},{off_y}) anchor=({align}) block={block_w:.1f}x{block_h:.1f} '
            f'xy=({x},{y}) win={win_info} text={str(text)[:80]!r}')

        escaped = []
        for line in lines:
            escaped.append(line.replace('\\', '\\\\')
                               .replace('{', '\\{').replace('}', '\\}'))
        body = '\\N'.join(escaped)
        # 兼容旧的中文颜色偏好，新值统一保存为 #RRGGBB。
        legacy_colors = {
            '白色': '#FFFFFF', '黄色': '#FFFF00', '青色': '#00FFFF',
            '绿色': '#00FF00', '橙色': '#FFA500', '粉色': '#FFC0CB',
            '黑色': '#000000',
        }
        raw_color = str(self.get_pref('line_note_color', '#FFFFFF') or '#FFFFFF').strip()
        raw_color = legacy_colors.get(raw_color, raw_color)
        color = '&HFFFFFF&'
        m = re.fullmatch(r'#?([0-9a-fA-F]{6})', raw_color)
        if m:
            rr = m.group(1)[0:2]
            gg = m.group(1)[2:4]
            bb = m.group(1)[4:6]
            color = f'&H{bb}{gg}{rr}&'.upper()
        elif re.fullmatch(r'&H[0-9A-Fa-f]{6}&', raw_color):
            color = raw_color.upper()
        # 必须是 raw f-string：ASS 标签里的 \an/\fs/\1c 等不能被 Python 当成转义字符。
        ass = (rf'{{\an{align}\pos({x},{y})\fn{font_family}'
               rf'\fs{font_size:g}\b{bold}'
               rf'\bord{border:g}\shad{shadow:g}'
               rf'\1c{color}\c{color}\1a&H00&\3c&H202020&\4c&H80000000&\q2}}' + body)
        try:
            eng.command('osd-overlay', 1, 'ass-events', ass)
            self._line_note_overlay_text = text
            self._last_line_note_text = text
        except Exception:
            pass

    def _note_current_row(self) -> int:
        """当前备注应该跟随的行：播放行 → 字幕表选中行 → 播放头所在行。"""
        row = getattr(self, '_last_row', -1)
        try:
            valid = isinstance(row, int) and 0 <= row < len(self.entries)
        except TypeError:
            valid = False
        if not valid:
            try:
                focus = self.tree.focus()
                if focus:
                    row = int(focus)
            except (AttributeError, TypeError, ValueError, tk.TclError):
                row = -1
        try:
            valid = isinstance(row, int) and 0 <= row < len(self.entries)
        except TypeError:
            valid = False
        if not valid:
            try:
                row = self._line_at(self._last_pos)
            except Exception:
                row = -1
        try:
            row = int(row)
        except (TypeError, ValueError):
            row = -1
        return row if 0 <= row < len(self.entries) else -1

    def _update_line_note_overlay(self, row=None, force=False):
        if not bool(self.get_pref('line_note_visible', True)):
            self._line_note_overlay_row = None
            if getattr(self, '_line_note_overlay_text', ''):
                self._clear_line_note_overlay()
            return
        if row is None:
            row = self._note_current_row()
        try:
            row = int(row)
        except (TypeError, ValueError):
            row = -1
        text = self._note_text_for_row(row)
        if not force and row == getattr(self, '_line_note_overlay_row', None):
            if text == getattr(self, '_line_note_overlay_text', ''):
                return
        self._line_note_overlay_row = row
        if text:
            self._send_line_note_overlay(text)
        elif not force and bool(self.get_pref('line_note_always', False)):
            # 一直显示模式：离开当前句时保留上一条备注。
            return
        else:
            self._clear_line_note_overlay()

    def refresh_line_note_overlay(self):
        """字体/颜色/位置等样式改动后，按当前行或当前已显示的备注重发一次。

        当前句没有备注时保留已经显示的浮层，不要发 none 把它擦掉。
        """
        if not bool(self.get_pref('line_note_visible', True)):
            self._clear_line_note_overlay()
            return
        row = self._note_current_row()
        text = self._note_text_for_row(row) if row >= 0 else ''
        if not text:
            text = str(getattr(self, '_line_note_overlay_text', '') or '')
        if not text:
            return
        self._line_note_overlay_row = None
        self._send_line_note_overlay(text)

    def apply_note_checkbox_prefs(self, values: dict, changed: str = '') -> bool:
        """设置 → 备注 四个复选框的统一入口：一次落盘，并立即更新 MPV 浮层。

        关键：当前句没有备注时不要给 MPV 发 osd-overlay none，否则会把
        上一条还显示着的备注擦掉，用户就会觉得“勾选了反而没反应”。
        """
        defaults = {'line_note_visible': True, 'line_note_insert_original': True,
                    'line_note_always': False, 'line_note_bold': True}
        values = {k: bool((values or {}).get(k, self.get_pref(k, defaults[k])))
                  for k in defaults}
        ok = self.set_prefs(values)
        if not values['line_note_visible']:
            self._clear_line_note_overlay()
            self._line_note_overlay_row = None
            self._say('备注浮层已关闭')
            return bool(ok)

        row = self._note_current_row()
        row_text = self._note_text_for_row(row) if row >= 0 else ''
        shown = str(getattr(self, '_line_note_overlay_text', '') or '')
        last = str(getattr(self, '_last_line_note_text', '') or '')

        if row_text:
            self._line_note_overlay_row = None
            self._send_line_note_overlay(row_text)
            self._say('已显示当前句备注' if changed in ('line_note_visible', 'line_note_bold')
                      else '备注设置已保存')
            return bool(ok)

        if changed == 'line_note_visible':
            # 打开总开关：优先接回刚才隐藏的备注；没有就明确提示当前句无备注。
            if shown:
                self._send_line_note_overlay(shown)
                self._say('已恢复上一条备注')
            elif last:
                self._send_line_note_overlay(last)
                self._say('已恢复上一条备注')
            else:
                self._say('备注已开启：当前句没有备注')
            return bool(ok)

        if changed == 'line_note_bold':
            if shown:
                self._send_line_note_overlay(shown)
                self._say('备注已加粗' if values['line_note_bold'] else '备注已取消加粗')
            else:
                self._say('当前没有正在显示的备注')
            return bool(ok)

        if changed == 'line_note_always':
            if values['line_note_always']:
                if shown:
                    self._send_line_note_overlay(shown)
                self._say('离开当前句后将继续显示上一条备注')
            else:
                if shown:
                    self._clear_line_note_overlay()
                self._line_note_overlay_row = None
                self._say('离开当前句后不再保留备注')
            return bool(ok)

        # 自动插入原文只影响下次新建备注，不碰当前浮层。
        if changed == 'line_note_insert_original':
            self._say('新建备注时将自动插入原文' if values['line_note_insert_original']
                      else '新建备注时不再自动插入原文')
        else:
            self._say('备注设置已保存')
        return bool(ok)

    def edit_line_note(self, row=None):
        if not self.entries:
            return
        if row is None:
            focus = ''
            try:
                focus = self.tree.focus()
            except tk.TclError:
                focus = ''
            if focus:
                try:
                    row = int(focus)
                except ValueError:
                    row = None
            if row is None:
                row = self._line_at(self._last_pos)
        try:
            row = int(row)
        except (TypeError, ValueError):
            return
        if not (0 <= row < len(self.entries)):
            return
        entry = self.entries[row]
        primary, _secondary = self._split_text(entry.get('text', ''))
        key = line_notes.entry_key(entry)
        notes = self._line_notes_data()
        current = str((notes.get(key) or {}).get('text') or '')

        top = tk.Toplevel(self.win)
        top.withdraw()
        top.title('备注')
        top.resizable(True, True)
        top.configure(bg='#ffffff')
        try:
            top.attributes('-topmost', True)
        except tk.TclError:
            pass
        try:
            from icon_manager import set_window_icon
            set_window_icon(top)
        except Exception:
            pass

        top.columnconfigure(0, weight=1)
        top.rowconfigure(0, weight=1)
        top.columnconfigure(1, minsize=8)
        txt = tk.Text(
            top, wrap='word', undo=True, font=('Microsoft YaHei UI', 11),
            relief='flat', bd=0, highlightthickness=0, bg='#ffffff',
            padx=12, pady=10, width=1, height=1)
        scroll = _SlimScrollbar(top, command=txt.yview)
        txt.configure(yscrollcommand=scroll.set)
        txt.grid(row=0, column=0, sticky='nsew', padx=(10, 0), pady=8)
        scroll.grid(row=0, column=1, sticky='ns', padx=(0, 6), pady=8)
        txt.insert('1.0', current)
        if not current and bool(self.get_pref('line_note_insert_original', True)) and primary:
            txt.insert('1.0', primary)
        txt.edit_modified(False)
        txt.focus_set()

        geom_job = {'id': None}
        save_job = {'id': None}

        def save_geometry():
            geom_job['id'] = None
            try:
                if top.winfo_exists() and top.state() == 'normal':
                    geom = top.geometry()
                    try:
                        from ui.dpi import parse_geometry, format_geometry
                        parsed = parse_geometry(geom)
                    except Exception:
                        parsed = None
                    if parsed:
                        self.set_pref('line_note_geometry', format_geometry(*parsed))
            except (AttributeError, tk.TclError):
                pass

        def schedule_geometry(_event=None):
            if _event is not None and getattr(_event, 'widget', None) is not top:
                return
            if geom_job['id'] is not None:
                try:
                    top.after_cancel(geom_job['id'])
                except tk.TclError:
                    pass
            try:
                geom_job['id'] = top.after(350, save_geometry)
            except tk.TclError:
                geom_job['id'] = None

        def persist_note():
            save_job['id'] = None
            text = txt.get('1.0', 'end-1c').strip()
            data = dict(self._line_notes_data())
            if text:
                data[key] = {'text': text,
                             'start': float(entry.get('start', 0.0)),
                             'end': float(entry.get('end', 0.0))}
            else:
                data.pop(key, None)
            if line_notes.save(self._line_notes_file(), data):
                self._line_notes_data_cache = data
                self._line_note_overlay_row = None
                self._update_line_note_overlay(row, force=True)
                self._sync_note_markers()

        def schedule_save():
            if save_job['id'] is not None:
                try:
                    top.after_cancel(save_job['id'])
                except tk.TclError:
                    pass
            try:
                save_job['id'] = top.after(400, persist_note)
            except tk.TclError:
                save_job['id'] = None

        def on_text_modified(_event=None):
            if not txt.edit_modified():
                return
            txt.edit_modified(False)
            schedule_save()

        def close_window():
            if save_job['id'] is not None:
                try:
                    top.after_cancel(save_job['id'])
                except tk.TclError:
                    pass
                save_job['id'] = None
            persist_note()
            save_geometry()
            try:
                top.destroy()
            except tk.TclError:
                pass

        def first_geometry():
            saved = str(self.get_pref('line_note_geometry', '') or '').strip()
            try:
                from ui.dpi import parse_geometry, format_geometry, geometry_visible
                parsed = parse_geometry(saved)
            except Exception:
                parsed = format_geometry = geometry_visible = None
            if parsed:
                saved_geom = (format_geometry(*parsed) if format_geometry
                              else f'{parsed[0]}x{parsed[1]}+{parsed[2]}+{parsed[3]}')
                try:
                    if geometry_visible(top, parsed[2], parsed[3], parsed[0], parsed[1]):
                        return saved_geom
                except Exception:
                    return saved_geom
            width, height = 500, 290
            try:
                x = self.win.winfo_rootx() + max(0, (self.win.winfo_width() - width) // 2)
                y = self.win.winfo_rooty() + max(0, (self.win.winfo_height() - height) // 2)
            except tk.TclError:
                x, y = 200, 160
            return f'{width}x{height}+{x}+{y}'

        top.geometry(first_geometry())
        top.protocol('WM_DELETE_WINDOW', close_window)
        top.bind('<Configure>', schedule_geometry, add='+')
        top.bind('<Escape>', lambda _e: close_window())
        txt.bind('<<Modified>>', on_text_modified)
        try:
            top.deiconify()
            top.lift()
            top.focus_force()
        except tk.TclError:
            pass

    def _lookup_content(self, rows):
        parts = []
        for i in rows:
            if not (0 <= i < len(self.entries)):
                continue
            p, _s = self._split_text(self.entries[i]['text'])
            p = p.strip()
            if p:
                parts.append(p)
        return "\n\n".join(parts)

    def _lookup_annotation_readings(self, rows):
        """当前查词行的最终注音：人工校准优先，其次最新 AI/注音 ASS。"""
        items = []
        seen = set()
        manual_n = 0
        ass_n = 0
        try:
            overrides = self._ruby_overrides()
        except Exception:
            overrides = []
        for i in rows or ():
            if not (0 <= i < len(self.entries)):
                continue
            entry = self.entries[i]
            try:
                line_start = float(entry.get('start', 0.0))
                line_end = float(entry.get('end', 0.0))
            except (TypeError, ValueError):
                continue
            for op in overrides:
                if not isinstance(op, dict):
                    continue
                surface = str(op.get('surface') or '').strip()
                reading = str(op.get('reading') or '').strip()
                if not surface or not reading or surface in seen:
                    continue
                try:
                    op_start = float(op.get('start', 0.0) or 0.0)
                    op_end = float(op.get('end', 0.0) or 0.0)
                except (TypeError, ValueError):
                    continue
                if (abs(op_start - line_start) > 0.021
                        or abs(op_end - line_end) > 0.021):
                    continue
                seen.add(surface)
                items.append({'surface': surface, 'reading': reading})
                manual_n += 1

        # AI/规则/人工最终结果已经写进当前 ASS；解析它，按行绑定。
        # 只有缓存 key 仍是当前版本时才使用，避免拿旧注音。
        path = self._ruby_ass_path or getattr(self, '_last_ruby_ass_path', '')
        if not path or not os.path.isfile(path):
            self._annotation_debug(
                f'read rows={rows!r} manual={manual_n} ass=0 no_path')
            return items
        try:
            if self._ruby_key != self._ruby_current_key():
                self._annotation_debug(
                    f'read rows={rows!r} manual={manual_n} ass=0 stale_key')
                return items
            stat = os.stat(path)
            cache_key = (path, stat.st_mtime_ns, stat.st_size, self._ruby_key)
            cache = getattr(self, '_lookup_ann_ass_cache', None)
            if cache and cache[0] == cache_key:
                annotations = cache[1]
            else:
                annotations = jp_ruby.parse_annotations(path)
                self._lookup_ann_ass_cache = (cache_key, annotations)
        except Exception:
            return items
        for i in rows or ():
            if not (0 <= i < len(self.entries)):
                continue
            entry = self.entries[i]
            try:
                line_start = float(entry.get('start', 0.0))
                line_end = float(entry.get('end', 0.0))
            except (TypeError, ValueError):
                continue
            for ann in annotations:
                surface = str(ann.get('surface') or '').strip()
                reading = str(ann.get('reading') or '').strip()
                if not surface or not reading or surface in seen:
                    continue
                try:
                    ann_start = float(ann.get('start', 0.0) or 0.0)
                    ann_end = float(ann.get('end', 0.0) or 0.0)
                except (TypeError, ValueError):
                    continue
                if (abs(ann_start - line_start) > 0.021
                        or abs(ann_end - line_end) > 0.021):
                    continue
                seen.add(surface)
                items.append({'surface': surface, 'reading': reading})
                ass_n += 1
        self._annotation_debug(
            f'read rows={rows!r} manual={manual_n} ass={ass_n} '
            f'items={len(items)} path={os.path.basename(path)}')
        return items

    def _annotation_debug(self, message):
        try:
            path = Path(tempfile.gettempdir()) / 'vsa_lookup_annotation.log'
            with open(path, 'a', encoding='utf-8') as f:
                f.write(time.strftime('%H:%M:%S') + ' ' + str(message) + '\n')
        except Exception:
            pass

    def _sync_lookup_annotation(self, rows):
        host = getattr(self, '_embedded_server', None)
        if host is None or not hasattr(host, 'set_annotation_readings'):
            self._annotation_debug(f'sync skipped rows={rows!r} host={host is not None}')
            return
        try:
            items = self._lookup_annotation_readings(rows or ())
            raw = json.dumps(items, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'))
            revision = hashlib.sha1(raw.encode('utf-8')).hexdigest()[:12]
            prev = str(getattr(host, 'annotation_revision', '') or '')
            host.set_annotation_readings(items, revision)
            self._annotation_debug(
                f'sync rows={rows!r} items={len(items)} rev={revision} '
                f'prev={prev} content={len(getattr(host, "content", "") or "")}')
        except Exception as exc:
            self._annotation_debug(f'sync error rows={rows!r} {exc!r}')
            elog.log(f'lookup annotation sync failed: {exc!r}')

    def _lookup_is_playing(self) -> bool:
        """查词跟随规则：引擎明确处于播放状态时，淡黄色播放行优先。"""
        eng = self.engine
        return bool(self.video_path and eng and eng.alive
                    and getattr(eng, 'paused', None) is False)

    def _lookup_source_rows(self, selected=None):
        """播放中取淡黄色行；暂停时优先保持当前/最后播放行，只有用户主动选中才取蓝色行。"""
        if self._lookup_is_playing():
            row = self._last_row
            if not (0 <= row < len(self.entries)):
                row = self._line_at(self._last_pos)
            if 0 <= row < len(self.entries):
                return (row,)
            # 播放到两句之间的空隙：保持上一行黄色内容，不要短暂切回蓝色选中行。
            if self._lookup_rows:
                return self._lookup_rows
        if not self._lookup_manual_selection:
            row = self._line_at(self._last_pos)
            if not (0 <= row < len(self.entries)):
                row = self.timeline.hold_active
            if row is None:
                row = self._lookup_last_play_row
            if row is None:
                row = -1
            if 0 <= row < len(self.entries):
                return (row,)
            if self._lookup_rows:
                return self._lookup_rows
        if selected is None:
            try:
                selected = self.tree.selection()
            except tk.TclError:
                selected = ()
        return tuple(sorted(int(x) for x in selected))

    def _refresh_lookup_from_active(self, sel=None):
        """播放行或选中行变化时同步查词窗口；自动复制不依赖窗口。"""
        rows = self._lookup_source_rows(sel)
        if not rows:
            return
        content = self._lookup_content(rows)
        if content:
            self._sync_web_ai_text(content)
        self._auto_log(
            f"refresh rows={rows} last={self._last_auto_copy_rows} "
            f"pref={self.lookup_auto_copy_pref()} content={len(content or '')}")
        if (self.lookup_auto_copy_pref() and content
                and rows != self._last_auto_copy_rows):
            self._last_auto_copy_rows = rows
            self._auto_copy_lookup(content)

        embedded = self._embedded_server is not None and self._embedded_dlg is not None
        if self._lookup_dlg is None and not embedded:
            return
        if embedded:
            self._sync_lookup_annotation(rows)
        if rows == self._lookup_rows:
            return
        self._lookup_rows = rows
        if embedded:
            self._embedded_server.set_language_hint(self._web_language_hint())
            self._embedded_server.set_sticky_headers(
                bool(self.get_pref('lookup_dict_sticky', False)))
            self._embedded_server.set_content(content)
            self._embedded_server.set_tag_filter(str(self._prefs.get('lookup_tag_filter', '') or ''))
            self._schedule_web_auto_copy(content)
            return
        self._fill_lookup_text(self._lookup_text, content)
        self._auto_copy_lookup(content)

    def _set_lookup_clipboard(self, text: str):
        if not text:
            return
        try:
            import traceback
            caller = traceback.extract_stack(limit=3)[-2].name
            self._auto_log(f"clipboard caller={caller} len={len(text)}")
        except Exception:
            pass
        try:
            self.win.clipboard_clear()
            self.win.clipboard_append(text)
            self.win.update_idletasks()
        except tk.TclError:
            pass

    def _auto_copy_lookup(self, content: str):
        try:
            self._auto_log(
                f"copy pref={self.lookup_auto_copy_pref()} len={len(content or '')} "
                f"rows={self._last_auto_copy_rows}")
        except Exception:
            pass
        if self.lookup_auto_copy_pref() and content:
            self._set_lookup_clipboard(content)

    def _auto_log(self, message: str):
        try:
            path = runtime_paths.log_path('vsa_autocopy.log')
            with open(path, 'a', encoding='utf-8') as f:
                f.write(time.strftime('%H:%M:%S') + ' ' + message + '\n')
        except Exception:
            pass

    def _lookup_select_all(self, _e=None):
        try:
            t = self._lookup_text
            if t is not None:
                t.tag_add('sel', '1.0', 'end-1c')
                t.mark_set('insert', '1.0')
        except tk.TclError:
            pass
        return 'break'

    def _lookup_copy(self, _e=None):
        try:
            t = self._lookup_text
            s = t.get('sel.first', 'sel.last') if t is not None else ''
        except tk.TclError:
            s = ''
        if s:
            self._set_lookup_clipboard(s)
            self._say(f"已复制 {len(s)} 个字符")
        return 'break'

    def _lookup_hover_changed(self, active):
        """WebView2 线程的鼠标进入/离开通知，切回 Tk 主线程处理。"""
        if self._closed:
            return
        try:
            self.win.after(0, lambda: self._apply_lookup_hover_pause(bool(active)))
        except tk.TclError:
            pass

    def _can_pause_for_lookup_hover(self) -> bool:
        if not bool(self.get_pref('lookup_pause_on_hover', False)):
            return False
        eng = self.engine
        if eng is None or not eng.alive or not self.video_path:
            return False
        if self.loop_on or self._once is not None or self._once_wait:
            return False
        if self._preview is not None or self._gap_after is not None:
            return False
        if self._export_job is not None:
            return False
        return True

    def _apply_lookup_hover_pause(self, active):
        if active:
            if self._hover_pause_active or not self._can_pause_for_lookup_hover():
                return
            eng = self.engine
            if getattr(eng, 'paused', None) is not False:
                return
            try:
                eng.command("set_property", "pause", True)
            except Exception:
                return
            self._hover_pause_active = True
            self._hover_pause_was_playing = True
            return
        self._release_lookup_hover_pause()

    def _release_lookup_hover_pause(self, resume=True):
        active = bool(self._hover_pause_active)
        was_playing = bool(self._hover_pause_was_playing)
        self._hover_pause_active = False
        self._hover_pause_was_playing = False
        if not active or not resume or not was_playing:
            return
        eng = self.engine
        if eng is None or not eng.alive:
            return
        if getattr(eng, 'paused', None) is not True:
            return
        try:
            eng.command("set_property", "pause", False)
        except Exception:
            pass

    def _cancel_lookup_hover_pause(self):
        self._hover_pause_active = False
        self._hover_pause_was_playing = False

    def _close_lookup_window(self):
        dlg = self._lookup_dlg
        self._close_web_lookup()
        self._cancel_lookup_hover()
        if self._lookup_save_job is not None:
            try:
                self.win.after_cancel(self._lookup_save_job)
            except tk.TclError:
                pass
            self._lookup_save_job = None
        self._save_lookup_pane_ratio()
        self._save_lookup_geometry()
        self._lookup_dlg = None
        self._lookup_text = None
        self._lookup_result_text = None
        self._lookup_result_label = None
        self._lookup_paned = None
        if self._lookup_pane_job is not None:
            try:
                self.win.after_cancel(self._lookup_pane_job)
            except tk.TclError:
                pass
            self._lookup_pane_job = None
        for job in list(getattr(self, '_lookup_pane_jobs', [])):
            try:
                self.win.after_cancel(job)
            except tk.TclError:
                pass
        self._lookup_pane_jobs = []
        self._lookup_hover_key = None
        self._lookup_rows = None
        if dlg is not None:
            try:
                dlg.destroy()
            except tk.TclError:
                pass
        try:
            self.tree.focus_set()
        except tk.TclError:
            pass

    def _refresh_lookup_from_selection(self, sel=None):
        """选中行变化时同步；播放中仍以淡黄色播放行为准。"""
        self._refresh_lookup_from_active(sel)

    def _refresh_lookup_dictionary_signature(self):
        server = getattr(self, '_embedded_server', None)
        if server is not None:
            try:
                server.refresh_dictionary_signature()
            except Exception:
                pass

    def _web_language_hint(self):
        """按字幕全文判断语言；这才是决定使用哪套词典/查询规则的依据。"""
        text = "\n".join(str(e.get('text') or '') for e in self.entries)
        if not text.strip():
            text = "\n".join(str(e.get('secondary') or '') for e in self.entries)
        kana = len(re.findall(r'[\u3040-\u30FF]', text))
        hangul = len(re.findall(r'[\uAC00-\uD7AF]', text))
        han = len(re.findall(r'[\u3400-\u4DBF\u4E00-\u9FFF]', text))
        latin = len(re.findall(r'[A-Za-z]', text))
        if hangul > max(kana, han, latin):
            return 'ko'
        if kana > 0:
            return 'ja'
        if han > latin:
            try:
                langs = {str(e.get('source_language') or '').lower()
                         for e in yomitan_dict.load_dictionaries()
                         if e.get('enabled')}
            except Exception:
                langs = set()
            has_ja = any(x == 'ja' or x == 'jpn' for x in langs)
            has_zh = any(x.startswith('zh') for x in langs)
            if has_zh and not has_ja:
                return 'zh'
            return 'ja'
        if latin > 0:
            return 'en'
        # 没有可判断文本时才看文件名。
        path = self.srt_path or self.project_srt_path or ''
        name = os.path.basename(path)
        m = re.search(r'(?i)(?:^|[._\-\s])(ja|jp|jpn|en|eng|zh|chs|cht)(?:[._\-\s]|$)', name)
        if m:
            token = m.group(1).lower()
            if token in ('ja', 'jp', 'jpn'):
                return 'ja'
            if token in ('en', 'eng'):
                return 'en'
            return 'zh'
        return ''

    def _web_lookup_enabled(self):
        return not self._web_lookup_unavailable

    def _web_lookup_geometry(self):
        try:
            from ui.dpi import scale_px
            w, h, x, y = scale_px(480), scale_px(480), None, None
        except Exception:
            w, h, x, y = 480, 480, None, None
        maximized = False
        placed = False
        try:
            data = json.loads(self._web_lookup_geometry_path.read_text(encoding='utf-8'))
            try:
                from ui.dpi import scale_px
                w = max(scale_px(250), min(scale_px(2000),
                        scale_px(int(data.get('width') or 480))))
                h = max(scale_px(200), min(scale_px(1600),
                        scale_px(int(data.get('height') or 480))))
            except Exception:
                w = max(250, min(2000, int(data.get('width') or w)))
                h = max(200, min(1600, int(data.get('height') or h)))
            x, y = int(data.get('x')), int(data.get('y'))
            try:
                from ui.dpi import scale_coord
                x, y = scale_coord(x), scale_coord(y)
            except Exception:
                pass
            placed = True
            maximized = bool(data.get('maximized'))
        except Exception:
            pass
        if not placed or x is None or y is None:
            placed = False
            try:
                x = self.win.winfo_rootx() + max(0, (self.win.winfo_width() - w) // 2)
                y = self.win.winfo_rooty() + max(0, (self.win.winfo_height() - h) // 2)
            except tk.TclError:
                x, y = 100, 100
        if not placed:
            try:
                sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
                x = max(0, min(int(x), max(0, sw - w)))
                y = max(0, min(int(y), max(0, sh - h)))
            except tk.TclError:
                pass
        else:
            # 记录位置仍在任一显示器内就原样恢复（含负坐标副屏）；否则回到编辑器居中
            try:
                from ui.dpi import geometry_visible
                visible = geometry_visible(self.win, int(x), int(y), int(w), int(h))
            except Exception:
                visible = False
            if not visible:
                try:
                    sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
                except tk.TclError:
                    sw, sh = 1920, 1080
                try:
                    x = self.win.winfo_rootx() + max(0, (self.win.winfo_width() - w) // 2)
                    y = self.win.winfo_rooty() + max(0, (self.win.winfo_height() - h) // 2)
                except tk.TclError:
                    x, y = 100, 100
                x = max(0, min(int(x), max(0, sw - w)))
                y = max(0, min(int(y), max(0, sh - h)))
        return w, h, x, y, maximized

    def _prewarm_web_lookup(self):
        # 只预热 WinForms WebView2 本身（屏幕外可见 Form），不预热 Tk 查词窗；
        # 这样不会出现“隐藏窗口唤不醒”，第一次查词直接复用已初始化的 WebView2。
        self._web_lookup_prewarm_job = None
        if self._prewarm_web_started or self._web_lookup_unavailable:
            return
        if not self._web_lookup_enabled():
            return
        self._prewarm_web_started = True

        def worker():
            try:
                from ui.editor.winforms_webview import WinFormsWebView
                web = WinFormsWebView('about:blank', 480, 480)
            except Exception:
                self._prewarm_web_ready.set()
                return
            if self._embedded_web is not None or self._closed:
                try:
                    web.close()
                except Exception:
                    pass
            else:
                self._prewarm_web = web
            self._prewarm_web_ready.set()

        threading.Thread(target=worker, daemon=True,
                         name="webview2-prewarm").start()

    def _take_prewarmed_web(self):
        web = self._prewarm_web
        self._prewarm_web = None
        return web

    def _schedule_web_auto_copy(self, content: str):
        if self._web_lookup_copy_job is not None:
            try:
                self.win.after_cancel(self._web_lookup_copy_job)
            except tk.TclError:
                pass
            self._web_lookup_copy_job = None
        if not self.lookup_auto_copy_pref() or not content:
            return

        def poll():
            self._web_lookup_copy_job = None
            host = self._embedded_server
            if host is None or self._embedded_dlg is None:
                return
            if host.page_ready:
                self._auto_copy_lookup(content)
            else:
                try:
                    self._web_lookup_copy_job = self.win.after(180, poll)
                except tk.TclError:
                    self._web_lookup_copy_job = None
        poll()

    def _show_web_loading(self):
        if self._web_loading_dlg is not None:
            return
        try:
            top = tk.Toplevel(self.win)
            top.overrideredirect(True)
            top.attributes('-topmost', True)
            frame = tk.Frame(top, bg='#ffffff', highlightthickness=1,
                             highlightbackground='#b9c6d3')
            frame.pack(fill=tk.BOTH, expand=True)
            tk.Label(frame, text="正在打开查词窗口…", bg='#ffffff',
                     fg='#1d2733', font=('Microsoft YaHei UI', 10),
                     padx=18, pady=14).pack()
            top.update_idletasks()
            w, h = 240, 58
            x = self.win.winfo_rootx() + max(0, (self.win.winfo_width() - w) // 2)
            y = self.win.winfo_rooty() + max(0, (self.win.winfo_height() - h) // 2)
            top.geometry(f"{w}x{h}+{x}+{y}")
            top.deiconify()
            self._web_loading_dlg = top
            self._web_loading_started = time.time()
            self._poll_web_loading()
        except tk.TclError:
            self._web_loading_dlg = None

    def _close_web_loading(self):
        if self._web_loading_job is not None:
            try:
                self.win.after_cancel(self._web_loading_job)
            except tk.TclError:
                pass
            self._web_loading_job = None
        dlg = self._web_loading_dlg
        self._web_loading_dlg = None
        if dlg is not None:
            try:
                dlg.destroy()
            except tk.TclError:
                pass

    def _schedule_ai_settings_poll(self):
        """AI 页签的“设置”来自 HTTP 线程，用主线程定时器转交。"""
        if self._ai_settings_job is not None:
            try:
                self.win.after_cancel(self._ai_settings_job)
            except Exception:
                pass
        self._ai_settings_job = self.win.after(250, self._poll_ai_settings_request)

    def _poll_ai_settings_request(self):
        self._ai_settings_job = None
        host = self._embedded_server
        if host is None or getattr(self, '_closed', False):
            return
        if getattr(host, 'ai_settings_requested', False):
            host.ai_settings_requested = False
            try:
                self.show_settings('AI')
            except Exception:
                pass
        self._ai_settings_job = self.win.after(300, self._poll_ai_settings_request)

    def _poll_web_loading(self):
        self._web_loading_job = None
        host = self._embedded_server
        if self._web_loading_dlg is None:
            return
        if host is None or self._embedded_dlg is None:
            self._close_web_loading()
            return
        if host.page_ready or (time.time() - self._web_loading_started > 12):
            self._close_web_loading()
            return
        try:
            self._web_loading_job = self.win.after(250, self._poll_web_loading)
        except tk.TclError:
            self._web_loading_job = None

    def _schedule_embedded_fit(self, _e=None):
        if self._embedded_fit_job is not None:
            try:
                self.win.after_cancel(self._embedded_fit_job)
            except tk.TclError:
                pass
        try:
            self._embedded_fit_job = self.win.after(60, self._fit_embedded_web)
        except tk.TclError:
            self._embedded_fit_job = None

    def _fit_embedded_web(self):
        self._embedded_fit_job = None
        web = self._embedded_web
        frame = self._embedded_frame
        if web is None or frame is None:
            return
        try:
            frame.update_idletasks()
            w = max(1, int(frame.winfo_width()))
            h = max(1, int(frame.winfo_height()))
            web.resize(0, 0, w, h)
        except Exception:
            pass

    def _schedule_embedded_geometry_save(self, _e=None):
        if not self._embedded_ready:
            return
        if self._embedded_geom_job is not None:
            try:
                self.win.after_cancel(self._embedded_geom_job)
            except tk.TclError:
                pass
        try:
            self._embedded_geom_job = self.win.after(350, self._save_embedded_geometry)
        except tk.TclError:
            self._embedded_geom_job = None

    def _save_embedded_geometry(self, _e=None):
        self._embedded_geom_job = None
        dlg = self._embedded_dlg
        if dlg is None or not self._embedded_ready:
            return
        try:
            if not dlg.winfo_exists():
                return
            state = dlg.state()
            if state == 'normal':
                try:
                    from ui.dpi import parse_geometry
                    parsed = parse_geometry(dlg.geometry())
                except Exception:
                    parsed = None
                if not parsed:
                    return
                w, h = parsed[0], parsed[1]
                wx, wy = parsed[2], parsed[3]
                if w < 250 or h < 200:
                    return
                try:
                    from ui.dpi import ui_scale
                    scale = ui_scale()
                    w, h = int(round(w / scale)), int(round(h / scale))
                    wx, wy = int(round(wx / scale)), int(round(wy / scale))
                except Exception:
                    pass
                data = {
                    'width': w, 'height': h,
                    'x': wx, 'y': wy,
                    'maximized': False,
                }
            elif state == 'zoomed':
                # 最大化时保留上次普通窗口的几何，仅记录 maximized。
                try:
                    data = json.loads(self._web_lookup_geometry_path.read_text(encoding='utf-8'))
                except Exception:
                    data = {'width': 560, 'height': 420, 'x': 100, 'y': 100}
                data['maximized'] = True
            else:
                return
            self._web_lookup_geometry_path.write_text(
                json.dumps(data, ensure_ascii=False), encoding='utf-8')
        except Exception:
            pass

    def _apply_lookup_font_size(self, size):
        try:
            size = max(12, min(24, int(size)))
        except (TypeError, ValueError):
            size = 14
        server = getattr(self, '_embedded_server', None)
        if server is not None:
            try:
                server.set_dict_font_size(size)
            except Exception:
                pass
        web = getattr(self, '_embedded_web', None)
        if web is not None:
            try:
                web.execute_script(
                    "document.documentElement.style.setProperty("
                    "'--dict-font-size','%dpx');" % size)
            except Exception:
                pass
        return size

    def _open_web_lookup(self, content: str) -> bool:
        try:
            from ui.editor.lookup_web import WebLookupHost
            from ui.editor.winforms_webview import WinFormsWebView
        except Exception:
            self._web_lookup_unavailable = True
            return False
        if self._embedded_dlg is not None and self._embedded_server is not None:
            try:
                if self._embedded_dlg.winfo_exists() and self._embedded_web is not None:
                    server = self._embedded_server
                    server.set_language_hint(self._web_language_hint())
                    server.set_sticky_headers(
                        bool(self.get_pref('lookup_dict_sticky', False)))
                    server.set_content(content)
                    server.set_tag_filter(
                        str(self._prefs.get('lookup_tag_filter', '') or ''))
                    self._sync_web_wordbook(server)
                    try:
                        _fs = max(12, min(24, int(self._prefs.get('lookup_font_size', 14) or 14)))
                    except (TypeError, ValueError):
                        _fs = 14
                    server.set_dict_font_size(_fs)
                    self._apply_lookup_font_size(_fs)
                    self._show_lookup_dock_tab('lookup')
                    self._schedule_web_auto_copy(content)
                    return True
            except tk.TclError:
                pass
            self._stop_web_lookup()

        self._ensure_lookup_tab()
        self._show_lookup_dock_tab('lookup')
        host = self.lookup_web_host
        try:
            host.update_idletasks()
            w = max(240, int(host.winfo_width() or 480))
            h = max(180, int(host.winfo_height() or 420))
        except Exception:
            w, h = 480, 420

        server = WebLookupHost(
            content, str(self._prefs.get('lookup_tag_filter', '') or ''),
            width=w, height=h, x=0, y=0,
            on_top=False,
            geometry_file=self._web_lookup_geometry_path,
            visible=True,
            audio_enabled=bool(self.get_pref('lookup_audio_autoplay', False)),
            audio_repeat=int(self.get_pref('lookup_audio_repeat', 1) or 1),
            audio_accent=str(self.get_pref('lookup_audio_accent', 'us') or 'us'),
            audio_phrase=bool(self.get_pref('lookup_audio_phrase', False)),
            audio_loop_gap=float(self.get_pref('lookup_audio_loop_gap', 0.0) or 0.0),
            monolingual=bool(self.get_pref('lookup_monolingual', False)),
            ldoce_dark_fix=bool(self.get_pref('lookup_ldoce_dark_fix', False)),
            audio_dict='LDOCE5++',
            dict_font_size=int(self._prefs.get('lookup_font_size', 14) or 14),
            on_hover_change=lambda active: self._lookup_hover_changed(active),
            on_copy_word=lambda word: self.win.after(
                0, lambda w=word: self._copy_lookup_word(w, source='web')),
            open_ai_settings=lambda: self.win.after(
                0, lambda: self.show_settings('AI')),
            on_web_ai=lambda text: self.win.after(
                0, lambda t=text: self.open_web_ai(t)),
            on_send_web_ai=lambda: self.win.after(
                0, self._send_web_ai_app))
        try:
            server.set_language_hint(self._web_language_hint())
            server.set_sticky_headers(
                bool(self.get_pref('lookup_dict_sticky', False)))
            self._sync_web_wordbook(server)
            server.start(server_only=True)
        except Exception:
            try:
                server.stop()
            except Exception:
                pass
            self._web_lookup_unavailable = True
            return False

        self._embedded_server = server
        self._embedded_dlg = host
        self._embedded_frame = host
        try:
            web = self._take_prewarmed_web()
            if web is not None:
                try:
                    web.navigate(server.url)
                except Exception:
                    try:
                        web.close()
                    except Exception:
                        pass
                    web = None
            if web is None:
                web = WinFormsWebView(server.url, w, h)
            web.embed(host.winfo_id(), 0, 0, w, h)
        except Exception:
            try:
                server.stop()
            except Exception:
                pass
            try:
                host.destroy()
            except tk.TclError:
                pass
            self._embedded_server = None
            self._embedded_dlg = None
            self._embedded_frame = None
            self.lookup_web_host = None
            self._close_web_loading()
            self._web_lookup_unavailable = True
            return False
        self._embedded_web = web
        # The lookup assistant used to be a Toplevel. It now lives in the
        # lower-right dock; only frame resizing is needed, no window geometry.
        def on_frame_config(event=None):
            if self._embedded_web is None or self._embedded_frame is None:
                return
            try:
                self._embedded_web.resize(
                    0, 0, self._embedded_frame.winfo_width(),
                    self._embedded_frame.winfo_height())
            except Exception:
                pass

        host.bind('<Configure>', on_frame_config, add='+')
        host.bind('<Destroy>', lambda _e: self._release_lookup_hover_pause(), add='+')
        host.update_idletasks()
        on_frame_config()
        self._embedded_ready = True
        self._schedule_ai_settings_poll()
        self._schedule_web_auto_copy(content)
        if self._lookup_dlg is not None:
            try:
                self._lookup_dlg.destroy()
            except tk.TclError:
                pass
            self._lookup_dlg = None
            self._lookup_text = None
            self._lookup_result_text = None
            self._lookup_result_label = None
            self._lookup_paned = None
        return True

    def _hide_web_lookup(self):
        """Reserved hook: in tab mode visibility is controlled by the Notebook."""
        self._release_lookup_hover_pause()
        if self._embedded_dlg is None or self._embedded_web is None:
            self._stop_web_lookup()
            return
        self._close_web_loading()

    def _close_web_lookup(self):
        self._stop_web_lookup()

    def _stop_web_lookup(self):
        self._release_lookup_hover_pause()
        self._close_web_loading()
        prewarm = self._prewarm_web
        self._prewarm_web = None
        if prewarm is not None and prewarm is not self._embedded_web:
            try:
                prewarm.close()
            except Exception:
                pass
        if self._embedded_geom_job is not None:
            try:
                self.win.after_cancel(self._embedded_geom_job)
            except tk.TclError:
                pass
            self._embedded_geom_job = None
        if self._embedded_fit_job is not None:
            try:
                self.win.after_cancel(self._embedded_fit_job)
            except tk.TclError:
                pass
            self._embedded_fit_job = None
        if self._web_lookup_copy_job is not None:
            try:
                self.win.after_cancel(self._web_lookup_copy_job)
            except tk.TclError:
                pass
            self._web_lookup_copy_job = None
        self._save_embedded_geometry()
        web = self._embedded_web
        server = self._embedded_server
        dlg = self._embedded_dlg
        self._embedded_web = None
        self._embedded_server = None
        self._embedded_dlg = None
        self._embedded_frame = None
        self.lookup_web_host = None
        self._embedded_ready = False
        self._web_lookup_host = None
        if web is not None:
            try:
                web.close()
            except Exception:
                pass
        if server is not None:
            try:
                server.stop()
            except Exception:
                pass
        if dlg is not None:
            try:
                dlg.destroy()
            except tk.TclError:
                pass

    def _show_lookup_window(self, rows):
        selected = tuple(sorted(rows))
        active_rows = self._lookup_source_rows(selected)
        content = self._lookup_content(active_rows)
        if self._web_lookup_enabled():
            self._lookup_rows = active_rows
            self._lookup_tab_busy = True
            try:
                if self._open_web_lookup(content):
                    self._sync_lookup_annotation(active_rows)
                    self._schedule_web_auto_copy(content)
                    return
            finally:
                self._lookup_tab_busy = False
        dlg = self._lookup_dlg
        if dlg is not None:
            try:
                if dlg.winfo_exists():
                    changed = active_rows != self._lookup_rows
                    if changed:
                        self._fill_lookup_text(self._lookup_text, content)
                        self._lookup_rows = active_rows
                    try:
                        dlg.attributes('-topmost', self.lookup_topmost_pref())
                    except tk.TclError:
                        pass
                    dlg.deiconify()
                    dlg.lift()
                    self._lookup_text.focus_set()
                    if changed:
                        self._auto_copy_lookup(content)
                    return
            except tk.TclError:
                pass
            self._lookup_dlg = None
            self._lookup_text = None
            self._lookup_rows = None

        dlg = tk.Toplevel(self.win)
        self._lookup_dlg = dlg
        dlg.withdraw()
        dlg.title("查词助手")
        dlg.resizable(True, True)
        try:
            from ui.dpi import scale_px
            dlg.minsize(scale_px(250), scale_px(200))
        except Exception:
            dlg.minsize(250, 200)
        dlg.attributes('-topmost', self.lookup_topmost_pref())
        try:
            set_window_icon(dlg)
        except Exception:
            pass

        paned = ttk.PanedWindow(dlg, orient=tk.VERTICAL)
        paned.pack(fill=tk.BOTH, expand=True)
        self._lookup_paned = paned
        paned.bind('<ButtonRelease-1>', lambda _e: self._save_lookup_pane_ratio(), add='+')
        top = ttk.Frame(paned)
        txt = tk.Text(top, wrap='word', font=('Microsoft YaHei UI', 11),
                      bg='#ffffff', relief='flat', bd=0, highlightthickness=0,
                      padx=6, pady=4, takefocus=True, undo=True)
        txt.tag_configure('lookup_hover', background='#b8dcff')
        vsb = ttk.Scrollbar(top, orient=tk.VERTICAL, command=txt.yview)
        txt.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        paned.add(top, weight=3)

        bottom = ttk.Frame(paned)
        head = ttk.Frame(bottom)
        head.pack(fill=tk.X, padx=6, pady=(3, 1))
        self._lookup_result_label = ttk.Label(
            head, text="词典：加载中…", style='Set.TLabel')
        self._lookup_result_label.pack(side=tk.LEFT)
        ttk.Label(head, text="悬停单词查词，选中后按 Ctrl 键", style='Set.TLabel',
                  foreground='#7b8794').pack(side=tk.RIGHT)
        res = tk.Text(bottom, wrap='word', font=('Microsoft YaHei UI', 10),
                      bg='#f7fbff', fg='#24323f', relief='flat', bd=0,
                      highlightthickness=0, padx=6, pady=4, takefocus=True,
                      state='disabled')
        res.tag_configure('lookup_head', font=('Microsoft YaHei UI', 10, 'bold'),
                          foreground='#14324f', spacing3=4)
        res.tag_configure('lookup_body', font=('Microsoft YaHei UI', 10),
                          foreground='#2f3b48', spacing1=1, spacing3=2)
        res.tag_configure('md_b', font=('Microsoft YaHei UI', 10, 'bold'))
        res.tag_configure('md_i', font=('Microsoft YaHei UI', 10, 'italic'))
        res.tag_configure('md_u', underline=True)
        res.tag_configure('md_s', overstrike=True)
        res.tag_configure('render_title', font=('Microsoft YaHei UI', 12, 'bold'),
                          foreground='#14324f', spacing3=6)
        res.tag_configure('render_group', font=('Microsoft YaHei UI', 9, 'bold'),
                          foreground='#6b7782', spacing1=8, spacing3=2)
        res.tag_configure('render_entry', font=('Microsoft YaHei UI', 12, 'bold'),
                          foreground='#173b5c', spacing1=5)
        res.tag_configure('render_phon', font=('Microsoft YaHei UI', 10),
                          foreground='#6f7b86')
        res.tag_configure('render_muted', font=('Microsoft YaHei UI', 9),
                          foreground='#7b8794')
        res.tag_configure('render_chip_pos', font=('Microsoft YaHei UI', 8, 'bold'),
                          foreground='#174b7a', background='#dcecff')
        res.tag_configure('render_chip_freq', font=('Microsoft YaHei UI', 8, 'bold'),
                          foreground='#256b2e', background='#e2f5e4')
        res.tag_configure('render_chip_lemma', font=('Microsoft YaHei UI', 8, 'bold'),
                          foreground='#5b3f91', background='#f0e9ff')
        res.tag_configure('render_sense', font=('Microsoft YaHei UI', 10, 'bold'),
                          foreground='#1f5f99', spacing1=6)
        res.tag_configure('render_example', font=('Microsoft YaHei UI', 10),
                          foreground='#59636d', lmargin1=18, lmargin2=34, spacing1=1)
        res.tag_configure('render_cn', font=('Microsoft YaHei UI', 10),
                          foreground='#6a3fa0', lmargin1=12, lmargin2=26)
        res.tag_configure('render_bullet', font=('Microsoft YaHei UI', 10),
                          lmargin1=10, lmargin2=24)
        res.tag_configure('render_label', font=('Microsoft YaHei UI', 9, 'bold'),
                          foreground='#68737d', spacing1=4)
        res.tag_configure('render_link', font=('Microsoft YaHei UI', 10),
                          foreground='#4169a8', underline=True)
        rsb = ttk.Scrollbar(bottom, orient=tk.VERTICAL, command=res.yview)
        res.configure(yscrollcommand=rsb.set)
        rsb.pack(side=tk.RIGHT, fill=tk.Y)
        res.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        paned.add(bottom, weight=2)
        self._lookup_text = txt
        self._lookup_result_text = res
        self._lookup_rows = active_rows
        self._lookup_cache = {}
        try:
            from core import yomitan_dict
            active = yomitan_dict.enabled_dictionaries()
            if len(active) == 1:
                title = active[0][0].get('title') or 'Yomitan 词典'
                self._lookup_result_label.config(text=f"词典：{title}")
            elif len(active) > 1:
                self._lookup_result_label.config(text=f"词典：{len(active)} 本启用")
            else:
                self._lookup_result_label.config(text="词典：未启用（设置 → 查词）")
        except Exception:
            self._lookup_result_label.config(text="词典：加载失败")

        self._fill_lookup_text(txt, content)
        txt.bind('<Control-a>', self._lookup_select_all)
        txt.bind('<Control-A>', self._lookup_select_all)
        txt.bind('<Control-c>', self._lookup_copy)
        txt.bind('<Control-C>', self._lookup_copy)
        txt.bind('<Escape>', lambda _e: (self._close_lookup_window(), 'break')[1])
        txt.bind('<Motion>', self._on_lookup_hover, add='+')
        txt.bind('<ButtonRelease-1>', self._on_lookup_hover, add='+')
        txt.bind('<Leave>', self._on_lookup_leave, add='+')
        for seq in ('<Control_L>', '<Control_R>'):
            txt.bind(seq, self._lookup_query_current)
            res.bind(seq, self._lookup_query_current)
        res.bind('<Control-c>', self._lookup_result_copy)
        res.bind('<Control-C>', self._lookup_result_copy)
        res.bind('<Escape>', lambda _e: (self._close_lookup_window(), 'break')[1])
        dlg.protocol('WM_DELETE_WINDOW', self._close_lookup_window)
        dlg.bind('<Configure>', self._schedule_lookup_geometry_save, add='+')
        # 拖动分栏后松手就保存；也兜底处理某些 Tk 版本不把 sash 事件发给 PanedWindow 的情况。
        dlg.bind('<ButtonRelease-1>', lambda _e: self._save_lookup_pane_ratio(), add='+')

        self.win.update_idletasks()
        self._restore_lookup_geometry(dlg)
        dlg.deiconify()
        if bool(self._prefs.get('lookup_window_maximized', False)):
            try:
                dlg.state('zoomed')
            except tk.TclError:
                pass
        dlg.update_idletasks()
        self._restore_lookup_pane_ratio()
        dlg.lift()
        txt.focus_set()
        self._auto_copy_lookup(content)

    # ---------- 单元格原地编辑 ----------
    def subtitle_line_limits(self):
        """用户自定义的单行字符上限（全部按半角单位）；不同字体/视频宽度可自行收紧或放宽。"""
        if str(self.get_pref('subtitle_limit_unit', 'full')) != 'half':
            # 旧版中文/日文保存的是全角字符数，迁移成半角单位。
            try:
                z = int(self.get_pref('subtitle_limit_zh', 20))
                j = int(self.get_pref('subtitle_limit_ja', 13))
                self.set_pref('subtitle_limit_zh', max(10, min(120, z * 2)))
                self.set_pref('subtitle_limit_ja', max(6, min(80, j * 2)))
                self.set_pref('subtitle_limit_unit', 'half')
            except (TypeError, ValueError):
                pass
        def value(key, default, lo, hi):
            try:
                return max(lo, min(hi, int(self.get_pref(key, default))))
            except (TypeError, ValueError):
                return default
        return {
            'en': value('subtitle_limit_en', 70, 20, 160),
            'zh': value('subtitle_limit_zh', 40, 10, 120),
            'ja': value('subtitle_limit_ja', 26, 6, 80),
            'mixed': value('subtitle_limit_mixed', 40, 10, 100),
        }

    def _begin_cell_edit(self, i: int, cid: str):
        elog.log(f"进入单元格编辑 行={i} 列={cid}")
        self._tip_hide()
        if not any(c[0] == cid and c[4] for c in COLUMNS) or cid not in self._display_cols:
            return                                           # 序号、时长、被隐藏的列都不可编辑
        self._end_cell_edit(commit=True)
        bbox = self.tree.bbox(str(i), cid)
        if not bbox:
            self.tree.see(str(i))
            self.win.update_idletasks()
            bbox = self.tree.bbox(str(i), cid)
            if not bbox:
                return
        x, y, w, h = bbox
        e = self.entries[i]
        if cid in ('start', 'end'):
            init = _fmt(e[cid])
        else:
            p, s = self._split_text(e['text'])
            init = p if cid == 'primary' else s.replace('\n', ' ')
        if cid in ('primary', 'secondary'):
            try:
                _initial_count = _subtitle_limit_metrics(
                    init, limits=self.subtitle_line_limits())[0]
            except Exception:
                _initial_count = 0
            ent = SubtitleLimitEntry(
                self.tree, role=cid, limits=self.subtitle_line_limits(),
                on_limit=lambda state, count, limit, comfort, kind,
                    _i=i, _cid=cid, _initial=_initial_count:
                    self._on_cell_limit(_i, _cid, state, count, limit, comfort,
                                       kind, _initial))
        else:
            ent = ttk.Entry(self.tree)
        try:
            from ui import subtitle_font
            ent.configure(font=subtitle_font.font_tuple())
        except Exception:
            pass
        ent.insert(0, init)
        ent.select_range(0, tk.END)
        ent.place(x=x, y=y, width=w, height=h)
        ent.focus_set()
        ent.bind('<Return>', lambda _e: (self._end_cell_edit(True), 'break')[1])
        ent.bind('<KP_Enter>', lambda _e: (self._end_cell_edit(True), 'break')[1])
        # 编辑中按 Shift+Enter 只当回车用（提交并结束），'break' 挡住窗口级的拆分快捷键
        ent.bind('<Shift-Return>', lambda _e: (self._end_cell_edit(True), 'break')[1])
        ent.bind('<Shift-KP_Enter>', lambda _e: (self._end_cell_edit(True), 'break')[1])
        ent.bind('<Escape>', lambda _e: (self._end_cell_edit(False), 'break')[1])    # break：不再传给窗口级 Esc（会放弃草稿）
        for seq in ('<Control-z>', '<Control-Z>'):
            ent.bind(seq, self._on_ctrl_z)
        for seq in ('<Control-y>', '<Control-Y>'):
            ent.bind(seq, self._on_ctrl_y)
        ent.bind('<FocusOut>', lambda _e: self._end_cell_edit(True))
        ent.bind('<Tab>', lambda _e: self._tab_next(+1))
        self._bind_cell_play_keys(ent)
        ent.bind('<Shift-Tab>', lambda _e: self._tab_next(-1))
        ent.bind('<Up>', lambda _e: self._move_edit(-1))
        ent.bind('<Down>', lambda _e: self._move_edit(+1))
        self._cell_edit = (ent, i, cid)

    def _on_cell_limit(self, i, cid, state, count, limit, comfort, kind,
                       initial_count=0):
        label = {'en': '英文', 'zh': '中文', 'ja': '日文', 'mixed': '混排'}.get(kind, kind)
        side = '原文' if cid == 'primary' else '译文'
        delta = int(count) - int(initial_count or 0)
        delta_text = f"，{delta:+d}" if delta else "，±0"
        msg = f"#{i + 1} {side} {label} {count}/{limit} 半字符{delta_text}"
        if state == 'over':
            msg += "，超过单行上限；压制后可能超出画面"
        elif state == 'warn':
            msg += f"，接近单行上限（建议≤{comfort}）"
        self._say(msg)
        elog.log(f"CELL_LIMIT live row={i + 1} col={cid} state={state} "
                 f"count={count} delta={delta} limit={limit} kind={kind}")

    def _end_cell_edit(self, commit: bool) -> bool:
        """结束编辑；时间格式不对时保留输入框并返回 False"""
        if not self._cell_edit:
            return True
        ent, i, cid = self._cell_edit
        value = ent.get()
        if commit and not self._apply_cell(i, cid, value):
            ent.focus_set()
            return False
        self._cell_edit = None
        ent.unbind('<FocusOut>')
        ent.destroy()
        self.tree.focus_set()
        return True

    def _wave_edit_capture_playback(self):
        """打开当前句编辑条时暂停；记录原本是否正在播放。"""
        if getattr(self, '_wave_edit_session_active', False):
            return
        eng = self.engine
        was_playing = bool(
            eng is not None and getattr(eng, 'alive', False)
            and getattr(eng, 'paused', None) is False)
        self._wave_edit_session_active = True
        self._wave_edit_was_playing = was_playing
        self._wave_edit_paused_by_us = False
        self._wave_edit_pause_hold = False
        if was_playing:
            try:
                eng.command('set_property', 'pause', True)
                self._wave_edit_paused_by_us = True
                elog.log('[wave-edit] pause before text edit')
            except Exception as exc:
                elog.log(f'[wave-edit] pause failed: {exc!r}')
                self._wave_edit_was_playing = False

    def _wave_edit_restore_playback(self):
        """编辑结束：原本在播放则恢复播放；原本暂停则保持暂停。"""
        if not getattr(self, '_wave_edit_session_active', False):
            return
        was_playing = bool(getattr(self, '_wave_edit_was_playing', False))
        paused_by_us = bool(getattr(self, '_wave_edit_paused_by_us', False))
        self._wave_edit_session_active = False
        self._wave_edit_was_playing = False
        self._wave_edit_paused_by_us = False
        eng = self.engine
        if (was_playing and paused_by_us and eng is not None
                and getattr(eng, 'alive', False)):
            try:
                eng.command('set_property', 'pause', False)
                elog.log('[wave-edit] resume after text edit')
            except Exception as exc:
                elog.log(f'[wave-edit] resume failed: {exc!r}')
        elif getattr(self, 'loop_on', False):
            # 字幕行循环的 ab-loop/轮询边界太复杂：编辑结束后统一恢复
            # 播放，避免暂停锁被 poll 再次拉起或长时间卡在暂停。
            self._wave_edit_pause_hold = False
            if eng is not None and getattr(eng, 'alive', False):
                try:
                    eng.command('set_property', 'pause', False)
                    elog.log('[wave-edit] resume loop by policy')
                except Exception as exc:
                    elog.log(f'[wave-edit] loop resume failed: {exc!r}')
        else:
            self._wave_edit_pause_hold = False

    def _show_wave_edit_bar(self, _e=None):
        self._refresh_wave_edit_bar(force=True)
        if getattr(self, '_wave_edit_index', None) is None:
            return 'break'
        self._wave_edit_capture_playback()
        self.wave_edit_bar.place(relx=0, rely=1.0, anchor='sw',
                                 relwidth=1.0, height=38)
        self.wave_edit_bar.lift()
        self.wave_edit_primary.focus_set()
        try:
            self.wave_edit_primary.select_range(0, tk.END)
        except tk.TclError:
            pass
        self._say('当前句文字编辑：Enter 应用 · Esc 取消')
        return 'break'

    def _hide_wave_edit_bar(self):
        try:
            self.wave_edit_bar.place_forget()
        except tk.TclError:
            pass
        self._wave_edit_restore_playback()

    def _on_wave_double_click(self, event):
        """双击波形字幕块：选中该行并浮出当前句编辑条。"""
        if not self.entries:
            return 'break'
        try:
            i = self.timeline.block_at(self.timeline.x2t(event.x))
        except Exception:
            i = -1
        if not (0 <= i < len(self.entries)):
            return 'break'
        # 必须在点击选中/通知表格前记录播放状态：循环模式下，选中行或
        # 下一轮 poll 可能立刻把 mpv 重新起播，晚一拍就会误判成“原本在播放”。
        self._wave_edit_capture_playback()
        self._quiet_select = True
        try:
            self.tree.selection_set(str(i))
            self.tree.focus(str(i))
            self.tree.see(str(i))
            self.timeline.select(i)
        finally:
            self.win.after(80, self._clear_quiet_select)
        self._show_wave_edit_bar()
        return 'break'

    def _set_wave_edit_enabled(self, enabled: bool):
        state = tk.NORMAL if enabled else tk.DISABLED
        for widget in (getattr(self, 'wave_edit_primary', None),
                       getattr(self, 'wave_edit_secondary', None),
                       getattr(self, 'wave_edit_apply', None),
                       getattr(self, 'wave_edit_cancel', None)):
            if widget is not None:
                try:
                    widget.configure(state=state)
                except tk.TclError:
                    pass

    def _refresh_wave_edit_bar(self, _e=None, force=False):
        """把当前选中句带入波形底部编辑条；输入条有焦点时不覆盖用户正在输入的内容。"""
        if not hasattr(self, 'wave_edit_primary'):
            return
        focus = None
        try:
            focus = self.win.focus_get()
        except tk.TclError:
            pass
        if not force and focus in (self.wave_edit_primary, self.wave_edit_secondary):
            return
        i = self._primary_row()
        if not (0 <= i < len(self.entries)):
            i = self.timeline.selected
        if not (0 <= i < len(self.entries)):
            self._wave_edit_index = None
            self._wave_edit_base = None
            self.wave_edit_label.config(text='当前句 --')
            for ent in (self.wave_edit_primary, self.wave_edit_secondary):
                ent.delete(0, tk.END)
            self._set_wave_edit_enabled(False)
            self._hide_wave_edit_bar()
            return
        p, sec = self._split_text(self.entries[i].get('text') or '')
        self._wave_edit_index = i
        self._wave_edit_base = (p, sec)
        self.wave_edit_label.config(text=f'当前句 #{i + 1}')
        self.wave_edit_primary.delete(0, tk.END)
        self.wave_edit_primary.insert(0, p)
        self.wave_edit_secondary.delete(0, tk.END)
        self.wave_edit_secondary.insert(0, sec.replace('\n', ' '))
        self._set_wave_edit_enabled(True)

    def _wave_edit_commit(self, _e=None):
        i = getattr(self, '_wave_edit_index', None)
        if i is None or not (0 <= i < len(self.entries)):
            self._hide_wave_edit_bar()
            return 'break'
        try:
            p = self.wave_edit_primary.get().strip()
            sec_display = self.wave_edit_secondary.get().strip()
        except tk.TclError:
            self._hide_wave_edit_bar()
            return 'break'
        _base_p, base_sec = self._wave_edit_base or ('', '')
        # 译文没动时保留原来的内部换行；只有用户改了译文才用输入框里的单行文本
        sec = base_sec if sec_display == base_sec.replace('\n', ' ').strip() else sec_display
        new_text = p + ('\n' + sec if sec else '')
        e = self.entries[i]
        if new_text == e.get('text'):
            self._say(f'当前句 #{i + 1} 未修改')
            self._hide_wave_edit_bar()
            try:
                self.timeline.canvas.focus_set()
            except tk.TclError:
                pass
            return 'break'
        was_inside = (e['start'] - PLAY_EPS <= self._last_pos < e['end'])
        self._push_undo(f'修改#{i + 1}文字')
        e['text'] = new_text
        self.timeline.data_changed()
        self._set_dirty(True)
        self._refresh_row(i)
        self._pin_active_if_moved_away(i, was_inside=was_inside)
        self.timeline.request_redraw()
        self._sync_loop(keep_hold=(self.timeline.hold_active == i))
        self._reload_sub_in_mpv()
        # 查词窗口开着且正好显示这一行时，强制刷新顶部原文/译文。
        if (getattr(self, '_lookup_dlg', None) is not None
                or getattr(self, '_embedded_dlg', None) is not None):
            self._lookup_rows = None
            self._refresh_lookup_from_active()
        self._wave_edit_base = (p, sec)
        self._notify_ruby_review_entries()
        self._say(f'已更新当前句 #{i + 1}')
        self._hide_wave_edit_bar()
        try:
            self.timeline.canvas.focus_set()
        except tk.TclError:
            pass
        return 'break'

    def _wave_edit_cancel(self, _e=None):
        if getattr(self, '_wave_edit_base', None) is not None:
            p, sec = self._wave_edit_base
            try:
                self.wave_edit_primary.delete(0, tk.END)
                self.wave_edit_primary.insert(0, p)
                self.wave_edit_secondary.delete(0, tk.END)
                self.wave_edit_secondary.insert(0, sec.replace('\n', ' '))
            except tk.TclError:
                pass
        try:
            self.timeline.canvas.focus_set()
        except tk.TclError:
            pass
        self._say('已取消当前句文字编辑')
        self._hide_wave_edit_bar()
        try:
            self.timeline.canvas.focus_set()
        except tk.TclError:
            pass
        return 'break'

    def _apply_cell(self, i: int, cid: str, value: str) -> bool:
        e = self.entries[i]
        was_inside = (e['start'] - PLAY_EPS <= self._last_pos < e['end'])
        if cid in ('start', 'end'):
            try:
                t = srt_io.parse_time(value)
            except ValueError:
                self._say("时间格式如 00:01:02.345 或秒数 62.345")
                return False
            s, en = (t, e['end']) if cid == 'start' else (e['start'], t)
            if en - s < MIN_DUR:
                self._say(f"结束需比开始晚至少 {MIN_DUR} 秒")
                return False
            if (s, en) == (e['start'], e['end']):
                return True
            self._push_undo(f"修改#{i + 1}时间")
            e['start'], e['end'] = s, en
        else:
            p, sec = self._split_text(e['text'])
            if cid == 'primary':
                p = value.strip()
            elif value.strip() != sec.replace('\n', ' '):      # 译文没改就保留原有换行
                sec = value.strip()
            new = p + ('\n' + sec if sec else '')
            if new == e['text']:
                return True
            self._push_undo(f"修改#{i + 1}文字")
            e['text'] = new
        self.timeline.data_changed()
        self._set_dirty(True)
        self._refresh_row(i)
        self._pin_active_if_moved_away(i, was_inside=was_inside)
        self.timeline.request_redraw()
        self._sync_loop(keep_hold=(self.timeline.hold_active == i))
        self._reload_sub_in_mpv()
        if hasattr(self, 'wave_edit_primary'):
            self._refresh_wave_edit_bar()
        self._notify_ruby_review_entries()
        return True

    def _on_cell_play_full(self, _e=None):
        """编辑原文/译文时按 F5：试听整句视频，不提交单元格。"""
        try:
            self._play_once(False, full_block=True)
        except Exception as exc:
            elog.log(f'编辑单元格 F5 试听失败: {exc!r}')
        return 'break'

    def _on_cell_play_full_audio(self, _e=None):
        """编辑原文/译文时按 F6：整句音频，画面暂停，不提交单元格。"""
        try:
            self._play_full_block_audio()
        except Exception as exc:
            elog.log(f'编辑单元格 F6 音频试听失败: {exc!r}')
        return 'break'

    def _bind_cell_play_keys(self, entry):
        try:
            # 只把 F 功能键绑定到编辑框，避免自定义成字母时抢输入。
            if self.keymap.spec('play_full_block') == 'F5':
                entry.bind('<F5>', self._on_cell_play_full)
            entry.bind('<F6>', self._on_cell_play_full_audio)
        except Exception:
            pass

    def _tab_next(self, step: int):
        if not self._cell_edit:
            return 'break'
        _ent, i, cid = self._cell_edit
        ids = [c[0] for c in COLUMNS if c[4] and c[0] in self._display_cols]      # Tab 跳过隐藏列
        if cid not in ids:
            return 'break'
        k = ids.index(cid) + step
        if self._end_cell_edit(True):
            if 0 <= k < len(ids):
                self._begin_cell_edit(i, ids[k])
            elif k >= len(ids) and i + 1 < len(self.entries):
                self.tree.selection_set(str(i + 1))
                self._begin_cell_edit(i + 1, ids[0])
            elif k < 0 and i > 0:
                self.tree.selection_set(str(i - 1))
                self._begin_cell_edit(i - 1, ids[-1])
        return 'break'

    def _move_edit(self, step: int):
        if not self._cell_edit:
            return 'break'
        _ent, i, cid = self._cell_edit
        j = i + step
        if 0 <= j < len(self.entries) and self._end_cell_edit(True):
            self.tree.selection_set(str(j))
            self.tree.see(str(j))
            self.win.update_idletasks()
            self._begin_cell_edit(j, cid)
        return 'break'

    # ---------- 删除 / 合并 / 拆分（都走撤销栈；只改内存，Ctrl+S 才写文件） ----------
    def _guard_edit(self, what: str) -> bool:
        """有未提交的草稿时拒绝修改字幕行数；返回 True 表示可以继续"""
        if self.timeline.draft:
            self._say(f"有未提交的草稿，请先按 G 提交或 Esc 放弃，再{what}")
            return False
        return True

    def _clear_quiet_select(self):
        self._quiet_select = False

    def _held_entry(self):
        """当前停在 B 点时固定高亮的那一条（没有 hold 返回 None）"""
        ha = self.timeline.hold_active
        if ha is not None and 0 <= ha < len(self.entries):
            return self.entries[ha]
        return None

    def _find_hold_index(self, held, hold_playhead):
        """撤销 / 重做后按播放头、id、原内容重新找回应该高亮的那一行"""
        if hold_playhead is not None:
            for k, e in enumerate(self.entries):
                if e['start'] - PLAY_EPS <= hold_playhead <= e['end'] + 1e-6:
                    return k
        if held is not None:
            sid = held.get('seg_id')
            if sid is not None:
                for k, e in enumerate(self.entries):
                    if e.get('seg_id') == sid:
                        return k
            key = (held.get('start'), held.get('end'), held.get('text'))
            for k, e in enumerate(self.entries):
                if (e.get('start'), e.get('end'), e.get('text')) == key:
                    return k
        return None

    def _pin_active_if_moved_away(self, i: int, was_inside: bool = None):
        """编辑 A 点把它拉到播放头之后时，草稿范围已不含播放头；
        暂时把这一行钉成激活行，避免黄色底色立刻消失。播放 / 跳转时解除。"""
        if self.timeline.hold_active is not None or not (0 <= i < len(self.entries)):
            return
        e = self.entries[i]
        ph = self._last_pos
        if was_inside is None:
            was_inside = (e['start'] - PLAY_EPS <= ph < e['end'])
        if not was_inside:
            return
        a, b = self.timeline._current_range(i)
        if a - PLAY_EPS <= ph < b:
            return
        self.timeline.hold_active = i
        self.timeline.hold_playhead = None
        self.timeline.request_redraw()

    def _after_structure_change(self, select_idx: int, hold_ent=None, hold_fallback: int = None):
        """增 / 删 / 并 / 拆之后统一刷新：表格、波形、选中、循环、播放器字幕、计数"""
        # 停在 B 点时 hold_active 是行号；结构变化后如果这一行还在，重新按对象身份找回行号。
        # hold_ent 必须由调用方在修改 entries **之前**取好（修改后行号可能已指向别的对象）。
        # hold_fallback：合并 / 拆分把原行替换成新对象时，指定“结果里应该继续高亮的那一行”。
        if self._follow_active():
            if self._follow_ab is not None:
                self._stop_follow_ab()
            else:
                self._cancel_preview()
            self._say("字幕结构已修改，跟读循环已退出")
        hold_playhead = self.timeline.hold_playhead
        had_hold = hold_ent is not None
        self._cancel_preview()                                 # 行号变了：按段预览作废
        self._cancel_gap()                                     # 行间停顿作废
        self.timeline.clear_draft()
        self._cancel_once_clear()
        self.timeline.data_changed()
        self._set_dirty(True)
        self._refill_tree()
        if self.entries:
            select_idx = max(0, min(select_idx, len(self.entries) - 1))
            select_idx = self._nearest_visible_row(select_idx)
            if select_idx >= 0:
                self._quiet_select = True                      # <<TreeviewSelect>> 在主循环里才触发，所以延后清除标志
                self.tree.selection_set(str(select_idx))
                self.tree.focus(str(select_idx))
                self.win.after(80, self._clear_quiet_select)
                self.tree.see(str(select_idx))
                self.timeline.select(select_idx)
            else:
                self.timeline.select(-1)
        else:
            self.timeline.select(-1)
        if had_hold:
            try:
                new_hold = next(k for k, e in enumerate(self.entries) if e is hold_ent)
            except StopIteration:
                new_hold = None
            if new_hold is None and hold_fallback is not None and 0 <= hold_fallback < len(self.entries):
                new_hold = hold_fallback
            if new_hold is not None:
                self.timeline.hold_active = new_hold
                self.timeline.hold_playhead = hold_playhead
                if hold_playhead is not None:
                    self._once_wait = True
                    self._once_line = new_hold
                    self.timeline.set_playhead(hold_playhead)
        self.timeline.request_redraw()
        self._last_row = -1
        self._loop_range_set = None
        self._sync_loop(keep_hold=had_hold)
        self._reload_sub_in_mpv()
        self._notify_ruby_review_entries()

    def _create_block(self, a: float, b: float):
        """波形空隙里拖出一段后松开：在这段范围新建一条空字幕，并直接进入原文单元格。
        只允许真正落在两条字幕之间的空隙里（碰到任何已有字幕都拒绝），最短 MIN_DUR 秒。"""
        elog.log(f"拖选新建字幕 {a:.3f} → {b:.3f}")
        a, b = round(max(0.0, float(a)), 3), round(max(0.0, float(b)), 3)
        if b < a:
            a, b = b, a
        if b - a < MIN_DUR:
            self._say(f"选中范围不足 {MIN_DUR} 秒，没有新建")
            return
        hit = next((i for i, e in enumerate(self.entries) if e['start'] < b and e['end'] > a), -1)
        if hit >= 0:
            self._say(f"选中范围与 #{hit + 1} 重叠，只能在两条字幕之间的空隙里新建")
            return
        if self.timeline.draft:
            old = self.timeline.draft['i']
            self.timeline.clear_draft()
            self._say(f"已放弃 #{old + 1} 的未提交修改")
        self._end_cell_edit(commit=True)
        self._end_paused = False
        hold_ent = self._held_entry()
        self._push_undo("新建字幕")
        idx = len(self.entries)
        for i, e in enumerate(self.entries):
            if e['start'] > a:                                  # 插在第一条“开始得更晚”的字幕前面
                idx = i
                break
        self.entries.insert(idx, {'start': a, 'end': b, 'text': '', 'seg_id': None})
        self._after_structure_change(idx, hold_ent=hold_ent)    # 表格 / 波形 / 循环 / 播放器字幕一起刷新
        self._say(f"已在 {_fmt(a)} → {_fmt(b)} 新建 #{idx + 1}（未保存，Ctrl+S 保存；Ctrl+Z 可撤销）")
        cols = self._visible_text_cols()
        if cols:                                                # 直接进入可编辑的文字列（原文列被隐藏时退到译文列）
            def _open_edit():
                if 0 <= idx < len(self.entries) and self.timeline.selected == idx:
                    self._begin_cell_edit(idx, cols[0])         # 80ms 内用户已经选了别的行就不抢焦点
            self.win.after(80, _open_edit)

    def _on_delete_key(self, _e=None):
        """Delete 共用：帧级间循环开启且已有激活区间时，先删该临时区间；否则删字幕行。"""
        if self._typing():
            return None
        if self.interval_mode:
            iv = self._active_interval()
            if iv is not None:
                self._delete_active_interval()
                return 'break'
        return self.delete_selected(_e)

    def copy_selected_text(self, _e=None):
        """右键复制：多选/单选均复制“原文”列，每行一条。"""
        sel = sorted(int(x) for x in self.tree.selection())
        if not sel:
            self._say("请先选中要复制原文的行")
            return 'break'
        rows = []
        for i in sel:
            if 0 <= i < len(self.entries):
                primary, _secondary = self._split_text(
                    str(self.entries[i].get('text') or ''))
                txt = primary.strip()
                if txt:
                    rows.append(txt)
        if not rows:
            self._say("选中的行没有原文可复制")
            return 'break'
        text = "\n".join(rows)
        self._set_lookup_clipboard(text)
        self._say(f"已复制 {len(rows)} 行原文")
        elog.log(f"复制选中行原文 rows={len(rows)} chars={len(text)}")
        return 'break'

    # ---------- 文本清理：标点 / 空行 ----------
    @staticmethod
    def _cleanup_edge(text):
        out = []
        for line in str(text or '').splitlines():
            s = line.strip()
            while s and unicodedata.category(s[0]).startswith('P'):
                s = s[1:]
            while s and unicodedata.category(s[-1]).startswith('P'):
                s = s[:-1]
            out.append(s)
        return '\n'.join(out)

    @staticmethod
    def _cleanup_all_punct(text):
        raw = str(text or '')
        protected = []
        def protect(m):
            protected.append(m.group(0))
            return f'\x00{len(protected) - 1}\x00'
        raw = re.sub(r'https?://\S+|www\.\S+|[\w.+-]+@[\w.-]+\.\w+', protect, raw)
        # 英文缩写和首字母缩写的点不能删：Mr. / Dr. / U.S. / e.g. / i.e.
        raw = re.sub(r'\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|Mt|vs|etc|e\.g|i\.e)\.',
                     protect, raw, flags=re.I)
        raw = re.sub(r'(?:\b[A-Za-z]\.){2,}', protect, raw)
        out = []
        for i, ch in enumerate(raw):
            if ch == '\x00':
                out.append(ch)
                continue
            if ch == '・':
                out.append(ch)
                continue
            if not unicodedata.category(ch).startswith('P'):
                out.append(ch)
                continue
            prev = raw[i - 1] if i > 0 else ''
            nxt = raw[i + 1] if i + 1 < len(raw) else ''
            if ch in '.,:/' and prev.isdigit() and nxt.isdigit():
                out.append(ch)
            elif ch == "'" and prev.isalpha() and nxt.isalpha():
                out.append(ch)
            elif ch == '-' and prev.isalnum() and nxt.isalnum():
                out.append(ch)
            # 其它标点删除
        text = ''.join(out)
        text = re.sub(r'\x00(\d+)\x00', lambda m: protected[int(m.group(1))], text)
        return '\n'.join(line.strip() for line in text.splitlines())

    @staticmethod
    def _cleanup_blank_lines(text):
        raw = str(text or '').replace('\r\n', '\n').replace('\r', '\n')
        if not raw.strip():
            return ''
        cjk_count = len(re.findall(r'[\u3400-\u9fff\u3040-\u30ff]', raw))
        latin_count = len(re.findall(r'[A-Za-z]', raw))
        is_cjk = cjk_count > 0 and cjk_count >= latin_count
        protected = []

        def protect(m):
            protected.append(m.group(0))
            return f'\x00{len(protected) - 1}\x00'

        if is_cjk:
            raw = re.sub(r'[ \t\u3000]+', ' ', raw)
            raw = re.sub(r'(?<=[\u3400-\u9fff\u3040-\u30ff])[ \t\u3000]+(?=[\u3400-\u9fff\u3040-\u30ff])', '', raw)
            raw = re.sub(r'[ \t\u3000]+(?=[，。！？、；：）」』】》・…])', '', raw)
            raw = re.sub(r'(?<=[（「『【《・…])[ \t\u3000]+', '', raw)
            raw = re.sub(r'(?<=[，。！？、；：・…])[ \t\u3000]+', '', raw)
            lines = [line.strip() for line in raw.split('\n') if line.strip()]
            return '\n'.join(lines)

        # English: protect tokens that contain dots/spaces we must not rewrite.
        raw = re.sub(r'https?://\S+|www\.\S+|[\w.+-]+@[\w.-]+\.\w+', protect, raw)
        raw = re.sub(r'\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|Mt|vs|etc|e\.g|i\.e)\.',
                     protect, raw, flags=re.I)
        raw = re.sub(r'(?:\b[A-Za-z]\.){2,}', protect, raw)
        raw = re.sub(r'\d+(?:[.,:]\d+)+', protect, raw)
        raw = re.sub(r'[ \t\u3000]+', ' ', raw)
        raw = re.sub(r'\s+([,.;:!?…])', r'\1', raw)
        raw = re.sub(r'([,;:!?])(?=[A-Za-z0-9])', r'\1 ', raw)
        raw = re.sub(r'\.(?=[A-Za-z])', '. ', raw)
        raw = re.sub(r'\x00(\d+)\x00', lambda m: protected[int(m.group(1))], raw)
        lines = [line.strip() for line in raw.split('\n')]
        while lines and not lines[0]:
            lines.pop(0)
        while lines and not lines[-1]:
            lines.pop()
        out = []
        blank = False
        for line in lines:
            if line:
                out.append(line)
                blank = False
            elif not blank:
                out.append('')
                blank = True
        return '\n'.join(out)

    def _cleanup_scope(self, require_selection=False):
        sel = sorted(int(x) for x in self.tree.selection() if str(x).isdigit())
        if require_selection and not sel:
            messagebox.showwarning('文本清理', '删除全部标点必须先选中要处理的行。', parent=self.win)
            return None
        if sel:
            return sel
        return list(range(len(self.entries)))

    def cleanup_text(self, field, mode):
        if not self.entries:
            return
        if self._cell_edit and not self._end_cell_edit(commit=True):
            return
        if mode == 'all' and not self.tree.selection():
            messagebox.showwarning('文本清理', '删除全部标点必须先选中要处理的行。', parent=self.win)
            return
        idxs = self._cleanup_scope(require_selection=(mode == 'all'))
        if not idxs:
            return
        if mode == 'all':
            label = '删除原文全部标点' if field == 'primary' else '删除译文全部标点'
            if not messagebox.askyesno(
                    '确认清理',
                    f'将删除选中 {len(idxs)} 行的{"原文" if field == "primary" else "译文"}全部标点。\n'
                    '数字中的小数点、时间中的冒号、URL 会保留；日文人名中点“・”默认保留。是否继续？',
                    parent=self.win):
                return
        else:
            label = '删除两端标点' if mode == 'edge' else '清理文本内空白'
        updates = []
        for i in idxs:
            if not (0 <= i < len(self.entries)):
                continue
            ent = self.entries[i]
            primary, secondary = self._split_text(str(ent.get('text') or ''))
            np, ns = primary, secondary
            for name in (('primary', 'secondary') if field == 'both' else (field,)):
                value = primary if name == 'primary' else secondary
                if mode == 'edge':
                    value = self._cleanup_edge(value)
                elif mode == 'all':
                    value = self._cleanup_all_punct(value)
                else:
                    value = self._cleanup_blank_lines(value)
                if name == 'primary':
                    np = value
                else:
                    ns = value
            new_text = np if not ns else np + '\n' + ns
            if new_text != str(ent.get('text') or ''):
                updates.append((i, new_text))
        if not updates:
            self._say('文本清理：没有可修改的内容')
            return
        self._push_undo(label)
        for i, text in updates:
            self.entries[i]['text'] = text
        self._after_structure_change(updates[0][0])
        self._say(f'{label}：已处理 {len(updates)} 行（Ctrl+Z 可撤销）')

    def delete_all_translations(self):
        if not self.entries or not self._guard_edit('删除全部译文'):
            return
        if self._cell_edit and not self._end_cell_edit(commit=True):
            return
        rows = []
        for i, ent in enumerate(self.entries):
            primary, secondary = self._split_text(str(ent.get('text') or ''))
            if secondary.strip():
                rows.append((i, primary))
        if not rows:
            self._say('删除全部译文：没有可删除的译文')
            return
        if not messagebox.askyesno(
                '删除全部译文',
                f'将删除全部 {len(rows)} 行译文，只保留原文。\n'
                '不会修改时间轴，Ctrl+Z 可撤销。是否继续？',
                parent=self.win):
            return
        self._push_undo(f'删除全部译文 {len(rows)} 行')
        for i, primary in rows:
            self.entries[i]['text'] = primary
        self._after_structure_change(rows[0][0])
        self._say(f'已删除全部 {len(rows)} 行译文（Ctrl+Z 可撤销）')

    def swap_primary_secondary(self):
        if not self.entries or not self._guard_edit('原文/译文互换'):
            return
        if self._cell_edit and not self._end_cell_edit(commit=True):
            return
        sel = sorted(int(x) for x in self.tree.selection() if str(x).isdigit())
        scope = sel or list(range(len(self.entries)))
        rows = []
        for i in scope:
            if not (0 <= i < len(self.entries)):
                continue
            primary, secondary = self._split_text(str(self.entries[i].get('text') or ''))
            if secondary.strip():
                new_text = secondary + ('\n' + primary if primary.strip() else '')
                rows.append((i, new_text))
        if not rows:
            self._say('原文/译文互换：没有可互换的译文')
            return
        scope_label = f'选中的 {len(rows)} 行' if sel else f'全部 {len(rows)} 行'
        ruby_warn = ('\n\n当前项目有日文注音，交换后可能需要重新生成音标。'
                     if getattr(self, '_ruby_ass_path', '') else '')
        if not messagebox.askyesno(
                '原文/译文互换',
                f'将互换{scope_label}的原文和译文。\n'
                '时间轴不变，空译文行会跳过，Ctrl+Z 可撤销。'
                + ruby_warn + '\n\n是否继续？',
                parent=self.win):
            return
        self._push_undo(f'原文/译文互换 {len(rows)} 行')
        for i, text in rows:
            self.entries[i]['text'] = text
        self._after_structure_change(rows[0][0])
        self._say(f'已互换 {len(rows)} 行原文/译文（Ctrl+Z 可撤销）')

    def cleanup_blank_rows(self):
        if not self.entries or not self._guard_edit('删除空白字幕行'):
            return
        sel = sorted(int(x) for x in self.tree.selection() if str(x).isdigit())
        idxs = sel or list(range(len(self.entries)))
        blanks = []
        for i in idxs:
            if not (0 <= i < len(self.entries)):
                continue
            primary, secondary = self._split_text(str(self.entries[i].get('text') or ''))
            if not primary.strip() and not secondary.strip():
                blanks.append(i)
        if not blanks:
            self._say('文本清理：没有空白字幕行')
            return
        if not messagebox.askyesno(
                '确认清理',
                f'将删除 {len(blanks)} 条原文和译文都为空的字幕行。\n'
                '这会改变字幕行数，可 Ctrl+Z 撤销。是否继续？',
                parent=self.win):
            return
        self._push_undo(f'删除空白字幕行 {len(blanks)} 行')
        hold_ent = self._held_entry()
        gone = set(blanks)
        self.entries[:] = [e for k, e in enumerate(self.entries) if k not in gone]
        nxt = blanks[-1] + 1 - len(blanks)
        self._after_structure_change(nxt, hold_ent=hold_ent)
        self._say(f'已删除 {len(blanks)} 条空白字幕行（Ctrl+Z 可撤销）')

    def open_cleanup_dialog(self):
        if not self.entries:
            messagebox.showwarning('文本清理', '当前字幕表为空。', parent=self.win)
            return
        dlg = getattr(self, '_cleanup_dialog', None)
        try:
            if dlg is not None and dlg.winfo_exists():
                dlg.deiconify()
                dlg.lift()
                return
        except tk.TclError:
            pass
        win = tk.Toplevel(self.win)
        win.withdraw()
        win.title('文本清理')
        win.transient(self.win)
        try:
            from icon_manager import set_window_icon
            set_window_icon(win)
        except Exception:
            pass
        self._cleanup_dialog = win
        win.protocol('WM_DELETE_WINDOW', win.destroy)
        outer = ttk.Frame(win, padding=14)
        outer.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            outer,
            text='有选中行时只处理选中行；没有选中时，两端标点和空行处理全部行。\n'
                 '删除全部标点必须先选中行，并会二次确认。',
            foreground='#666666', justify='left').pack(anchor='w', pady=(0, 10))

        grid = ttk.Frame(outer)
        grid.pack(fill=tk.X)
        ttk.Button(grid, text='删除原文两端标点',
                   command=lambda: self.cleanup_text('primary', 'edge')).grid(row=0, column=0, sticky='ew', padx=3, pady=3)
        ttk.Button(grid, text='删除译文两端标点',
                   command=lambda: self.cleanup_text('secondary', 'edge')).grid(row=0, column=1, sticky='ew', padx=3, pady=3)
        ttk.Button(grid, text='删除原文全部标点…',
                   command=lambda: self.cleanup_text('primary', 'all')).grid(row=1, column=0, sticky='ew', padx=3, pady=3)
        ttk.Button(grid, text='删除译文全部标点…',
                   command=lambda: self.cleanup_text('secondary', 'all')).grid(row=1, column=1, sticky='ew', padx=3, pady=3)
        ttk.Button(grid, text='清理文本内空白',
                   command=lambda: self.cleanup_text('both', 'blank_lines')).grid(row=2, column=0, columnspan=2, sticky='ew', padx=3, pady=3)
        ttk.Button(grid, text='删除空白字幕行…',
                   command=self.cleanup_blank_rows).grid(row=3, column=0, columnspan=2, sticky='ew', padx=3, pady=3)
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)
        ttk.Button(outer, text='关闭', command=win.destroy).pack(anchor='e', pady=(12, 0))
        win.update_idletasks()
        w, h = max(460, win.winfo_reqwidth()), max(260, win.winfo_reqheight())
        x = self.win.winfo_rootx() + max(0, (self.win.winfo_width() - w) // 2)
        y = self.win.winfo_rooty() + max(0, (self.win.winfo_height() - h) // 2)
        win.geometry(f'{w}x{h}+{x}+{y}')
        win.deiconify()
        win.lift()

    def delete_selected(self, _e=None):
        elog.log("删除字幕行")
        """删除选中的字幕行（支持 Ctrl / Shift 多选）：弹确认，可 Ctrl+Z 撤销；照搬主程序的提示文案"""
        if self._cell_edit or isinstance(self.win.focus_get(), (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox, tk.Spinbox)):
            return None                                       # 输入框里的 Delete 是删字符，不删行
        sel = sorted(int(x) for x in self.tree.selection())
        if not sel:
            messagebox.showwarning("警告", "请先选择要删除的片段", parent=self.win)
            return 'break'
        if not self._guard_edit("删除"):
            return 'break'
        if not messagebox.askyesno("确认删除", f"确定要删除选中的 {len(sel)} 个片段吗？", parent=self.win):
            return 'break'
        self._push_undo(f"删除 {len(sel)} 行")
        hold_ent = self._held_entry()
        gone = set(sel)
        self.entries[:] = [e for k, e in enumerate(self.entries) if k not in gone]
        nxt = sel[-1] + 1 - len(sel)                          # 原来最后一个被删行的下一行；越界由刷新函数收敛到最后一行
        self._after_structure_change(nxt, hold_ent=hold_ent)
        self._say(f"已删除 {len(sel)} 个片段（未保存，Ctrl+S 保存；Ctrl+Z 可撤销）")
        return 'break'

    def merge_line(self, step: int):
        elog.log(f"合并字幕行 step={step}")
        """与上一行（-1）/ 下一行（+1）合并：开始取较早、结束取较晚，原文接原文、译文接译文"""
        if self._cell_edit or isinstance(self.win.focus_get(), (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox, tk.Spinbox)):
            return None
        sel = self.tree.selection()
        if len(sel) != 1:
            self._say("请只选中一行再合并" if sel else "请先选择一行")
            return 'break'
        if not self._guard_edit("合并"):
            return 'break'
        i = int(sel[0])
        j = i + step
        if not (0 <= j < len(self.entries)):
            self._say("没有上一行" if step < 0 else "没有下一行")
            return 'break'
        lo, hi = min(i, j), max(i, j)
        a, b = self.entries[lo], self.entries[hi]
        pa, sa = self._split_text(a['text'])
        pb, sb = self._split_text(b['text'])
        prim = ' '.join(x.strip() for x in (pa, pb) if x.strip())
        sec = ' '.join(x.strip() for x in (sa.replace('\n', ' '), sb.replace('\n', ' ')) if x.strip())
        self._push_undo(f"合并 #{lo + 1} 与 #{hi + 1}")
        merged = dict(a)
        merged['start'] = min(a['start'], b['start'])
        merged['end'] = max(a['end'], b['end'])
        merged['text'] = prim + ('\n' + sec if sec else '')
        # 合并保留“开始最早”的那条 id；如果它没有 id（新建块），退到另一条有 id 的
        cands = [a, b]
        with_id = [e for e in cands if e.get('seg_id') is not None]
        id_ent = min(with_id or cands, key=lambda e: e['start'])
        merged['seg_id'] = id_ent.get('seg_id')
        hold_ent = self._held_entry()
        self.entries[lo:hi + 1] = [merged]
        self._after_structure_change(lo, hold_ent=hold_ent, hold_fallback=lo)
        self._say(f"已合并 #{lo + 1} 与 #{hi + 1}（未保存，Ctrl+S 保存；Ctrl+Z 可撤销）")
        return 'break'

    def merge_selected(self, _e=None):
        """把表格里选中的多行合并成一条：开始取最早、结束取最晚，原文接原文、译文接译文。
        只支持连续选中的行（中间断开就提示，不会把没选中的行一起吞掉）。"""
        elog.log("合并选中行")
        if self._cell_edit or isinstance(self.win.focus_get(), (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox, tk.Spinbox)):
            return None
        sel = sorted(int(x) for x in self.tree.selection())
        if len(sel) < 2:
            self._say("请用 Ctrl / Shift 选中至少两行再合并")
            return 'break'
        if sel != list(range(sel[0], sel[-1] + 1)):
            self._say("只能合并连续选中的行（中间不能断开）")
            return 'break'
        if not self._guard_edit("合并"):
            return 'break'
        rows = [self.entries[k] for k in sel]
        prim_parts, sec_parts = [], []
        for r in rows:
            p, s = self._split_text(r['text'])
            if p.strip():
                prim_parts.append(p.strip())
            if s.strip():
                sec_parts.append(s.replace('\n', ' ').strip())
        prim = ' '.join(prim_parts)
        sec = ' '.join(sec_parts)
        self._push_undo(f"合并 {len(sel)} 行")
        merged = dict(rows[0])
        merged['start'] = min(r['start'] for r in rows)
        merged['end'] = max(r['end'] for r in rows)
        merged['text'] = prim + ('\n' + sec if sec else '')
        with_id = [r for r in rows if r.get('seg_id') is not None]
        id_ent = min(with_id or rows, key=lambda r: r['start'])
        merged['seg_id'] = id_ent.get('seg_id')
        hold_ent = self._held_entry()
        self.entries[sel[0]:sel[-1] + 1] = [merged]
        self._after_structure_change(sel[0], hold_ent=hold_ent, hold_fallback=sel[0])
        self._say(f"已合并 #{sel[0] + 1} ~ #{sel[-1] + 1} 共 {len(sel)} 行（未保存，Ctrl+S 保存；Ctrl+Z 可撤销）")
        return 'break'

    def split_dialog(self, _e=None):
        elog.log("拆分字幕（弹窗）")
        """Shift+Enter：在播放头处拆分播放头所在的字幕块；弹窗里原文、译文各一行，回车处就是切点"""
        if self._cell_edit:
            return None
        if isinstance(self.win.focus_get(), (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox, tk.Spinbox)):
            return None
        if not self._guard_edit("拆分"):
            return 'break'
        i = self._line_at(self._last_pos)
        if i < 0:
            self._say("播放头不在字幕块内")
            return 'break'
        e = self.entries[i]
        s0, e0 = e['start'], e['end']
        ph = round(self._last_pos, 3)
        if not (s0 + MIN_DUR <= ph <= e0 - MIN_DUR):
            self._say(f"播放头离这一行的两端不足 {MIN_DUR} 秒")
            return 'break'
        from ui.editor.split_dialog import SplitDialog
        p, sec = self._split_text(e['text'])
        entry = e                                              # 弹窗期间字幕不会变（模态）；用对象身份找回行号
        SplitDialog(self.win, i, _fmt(ph), p, sec.replace('\n', ' '),
                    lambda a, b, c, d: self._apply_split(entry, ph, a, b, c, d),
                    geometry=str(self.get_pref('split_geometry', '') or ''),
                    on_geometry=lambda g: self.set_pref('split_geometry', g))
        return 'break'

    def _apply_split(self, entry, cut, p1, p2, s1, s2):
        i = next((k for k, x in enumerate(self.entries) if x is entry), -1)
        if i < 0:
            return
        self._push_undo(f"拆分 #{i + 1}")
        a = dict(entry)
        a['end'] = cut
        a['text'] = p1 + ('\n' + s1 if s1 else '')
        b = dict(entry)
        b['start'] = cut
        b['text'] = p2 + ('\n' + s2 if s2 else '')
        b['seg_id'] = None                                   # 拆分后半是新片段
        hold_ent = self._held_entry()
        hold_playhead = self.timeline.hold_playhead
        # 高亮/选中跟到包含播放头的那一半：A 点留在前半，B 点（或正好切点）跟到后半
        ref = hold_playhead if hold_playhead is not None else self._last_pos
        hold_fallback = i if ref < cut - 1e-9 else i + 1
        self.entries[i:i + 1] = [a, b]
        self._after_structure_change(hold_fallback, hold_ent=hold_ent, hold_fallback=hold_fallback)
        self._say(f"已在 {_fmt(cut)} 处拆分 #{i + 1}（未保存，Ctrl+S 保存；Ctrl+Z 可撤销）")

    # ---------- 撤销 / 重做（整表快照，字幕量小，简单可靠） ----------
    def _snapshot(self):
        return [dict(e) for e in self.entries]

    def _push_undo(self, label: str, snap=None):
        self._undo.append((snap if snap is not None else self._snapshot(), label))
        self._undo_kinds.append('entries')
        if len(self._undo) > UNDO_LIMIT:
            del self._undo[0]
        self._redo.clear()
        self._ruby_redo.clear()
        self._redo_kinds.clear()
        self._update_undo_buttons()

    def _update_undo_buttons(self):
        """撤销 / 重做没有工具栏按钮了，仅在标题栏保持脏标记；保留此方法让调用处不用改"""

    def _restore(self, snap):
        self._end_cell_edit(commit=False)
        self._cancel_preview()                                 # 行号会变化：按段预览作废
        self._cancel_gap()
        held = self._held_entry()
        hold_playhead = self.timeline.hold_playhead
        self._cancel_once_clear()                              # 行号会变化：先清旧 hold，恢复后再按内容找回
        self.timeline.clear_draft()
        sel = self.timeline.selected
        self.entries[:] = [dict(e) for e in snap]
        self.timeline.data_changed()
        self._refill_tree()
        if 0 <= sel < len(self.entries):
            self._quiet_select = True
            self.tree.selection_set(str(sel))
            self.win.after(80, self._clear_quiet_select)
            self.timeline.select(sel)
        else:
            self.timeline.select(-1)
        new_hold = self._find_hold_index(held, hold_playhead) if held is not None else None
        if new_hold is not None:
            self.timeline.hold_active = new_hold
            self.timeline.hold_playhead = hold_playhead
            if hold_playhead is not None:
                self._once_wait = True
                self._once_line = new_hold
                self.timeline.set_playhead(hold_playhead)
        self.timeline.request_redraw()
        self._set_dirty(True)
        self._sync_loop(keep_hold=(new_hold is not None))
        self._reload_sub_in_mpv()
        self._notify_ruby_review_entries()

    def _clear_history(self):
        self._undo.clear()
        self._redo.clear()
        self._ruby_undo.clear()
        self._ruby_redo.clear()
        self._undo_kinds.clear()
        self._redo_kinds.clear()

    def _read_ruby_items(self):
        try:
            return jp_ruby.load_overrides(
                jp_ruby.overrides_path(self.srt_path))
        except Exception:
            return []

    def _push_ruby_undo(self, before, label='音标校对'):
        self._ruby_undo.append((before, label))
        self._undo_kinds.append('ruby')
        self._ruby_redo.clear()
        self._redo.clear()
        self._redo_kinds.clear()

    def undo(self):
        elog.log("撤销")
        if self._cell_edit:
            self._end_cell_edit(commit=True)
        if not self._undo_kinds:
            self._say("没有可撤销的操作")
            return
        kind = self._undo_kinds.pop()
        if kind == 'ruby':
            if not self._ruby_undo:
                return
            before, label = self._ruby_undo.pop()
            current = self._read_ruby_items()
            self._ruby_redo.append((current, label))
            self._redo_kinds.append('ruby')
            try:
                jp_ruby.save_overrides(jp_ruby.overrides_path(self.srt_path), before)
            except Exception as exc:
                self._say(f"撤销音标失败：{exc}")
                return
            self._ensure_ruby_ass()
            try:
                self._autosave.save(self._autosave_source(), self.entries,
                                    mode=self._autosave_mode(), project_id=self.project_id,
                                    extra={'ruby_overrides': before})
            except Exception:
                pass
            self._unsaved_source = True
            self._update_title()
            self._say(f"已撤销：{label}")
            return
        if not self._undo:
            return
        snap, label = self._undo.pop()
        self._redo.append((self._snapshot(), label))
        self._redo_kinds.append('entries')
        self._restore(snap)
        self._update_undo_buttons()
        self._say(f"已撤销：{label}")

    def redo(self):
        elog.log("重做")
        if self._cell_edit:
            self._end_cell_edit(commit=True)
        if not self._redo_kinds:
            self._say("没有可重做的操作")
            return
        kind = self._redo_kinds.pop()
        if kind == 'ruby':
            if not self._ruby_redo:
                return
            after, label = self._ruby_redo.pop()
            current = self._read_ruby_items()
            self._ruby_undo.append((current, label))
            self._undo_kinds.append('ruby')
            try:
                jp_ruby.save_overrides(jp_ruby.overrides_path(self.srt_path), after)
            except Exception as exc:
                self._say(f"重做音标失败：{exc}")
                return
            self._ensure_ruby_ass()
            try:
                self._autosave.save(self._autosave_source(), self.entries,
                                    mode=self._autosave_mode(), project_id=self.project_id,
                                    extra={'ruby_overrides': after})
            except Exception:
                pass
            self._unsaved_source = True
            self._update_title()
            self._say(f"已重做：{label}")
            return
        if not self._redo:
            return
        snap, label = self._redo.pop()
        self._undo.append((self._snapshot(), label))
        self._undo_kinds.append('entries')
        self._restore(snap)
        self._update_undo_buttons()
        self._say(f"已重做：{label}")

    def _on_ctrl_z(self, _e=None):
        if isinstance(self.win.focus_get(), tk.Text):
            return                                  # 多行文本框用它自己的撤销
        self.undo()
        return 'break'

    def _on_ctrl_y(self, _e=None):
        if isinstance(self.win.focus_get(), tk.Text):
            return
        self.redo()
        return 'break'

    # ---------- 界面偏好（列宽 / 时间轴高度 / 缩放 / 窗口大小） ----------
    def _schedule_prefs(self):
        if self._closed or self._prefs_after is not None:
            return
        self._prefs_after = self.win.after(600, self._save_prefs)

    def _collect_prefs(self) -> dict:
        d = dict(self._prefs)
        d['keymap'] = self.keymap.to_dict()
        widths = {c[0]: int(self.tree.column(c[0], 'width')) for c in COLUMNS}
        if not self._columns_manual and isinstance(getattr(self, '_fit_prop', None), dict):
            # 自动铺满模式下保存比例分配值：被长文本撑宽的部分不落盘，
            # 避免下次启动把撑宽后的宽度当成新的分配比例。
            for cid, w in self._fit_prop.items():
                if cid in widths:
                    widths[cid] = max(60, int(w))
        d['columns'] = widths
        d['columns_manual'] = bool(self._columns_manual)
        try:
            from ui.dpi import ui_scale
            scale = ui_scale()
            d['columns'] = {k: int(v / scale) for k, v in d['columns'].items()}
        except Exception:
            pass
        if not self.timeline_hidden_pref():
            h = self.timeline.canvas.winfo_height()
            # Canvas 的 highlightthickness 会额外占上下各 1px；配置里记录“逻辑高度”，
            # 这样默认 100 不会每次关闭后变成 102 并自我放大。
            try:
                h -= max(0, int(self.timeline.canvas.cget('highlightthickness')) * 2)
            except (TypeError, ValueError, tk.TclError):
                pass
            if h > 40:
                try:
                    from ui.dpi import ui_scale
                    h = h / ui_scale()
                except Exception:
                    pass
                d['timeline_height'] = int(h)
        d['pps'] = round(float(self.timeline.pps), 4)
        state = self.win.state()
        if state == 'normal':
            w, h = int(self.win.winfo_width()), int(self.win.winfo_height())
            px, py = int(self.win.winfo_x()), int(self.win.winfo_y())
            try:
                from ui.dpi import ui_scale
                scale = ui_scale()
                w, h = int(round(w / scale)), int(round(h / scale))
                px, py = int(round(px / scale)), int(round(py / scale))
            except Exception:
                pass
            d['window'] = f"{w}x{h}"
            d['window_pos'] = [px, py]
            d['window_maximized'] = False
        elif state == 'zoomed':
            # 最大化时 winfo_width/height 是屏幕尺寸，不能覆盖普通窗口几何；
            # 只记“下次最大化”，保留上次普通状态的 window/window_pos。
            d['window_maximized'] = True
        d.update(self._pane_layout_ratios())
        return d

    def timeline_hidden_pref(self) -> bool:
        return bool(self._prefs.get('timeline_hidden', False))

    def p_toggle_timeline_pref(self) -> bool:
        """P 是否同时隐藏/显示播放器画面和波形图。"""
        return bool(self._prefs.get('p_toggle_timeline', False))

    def _sync_timeline_hidden_dialog(self):
        """把设置窗口的“隐藏波形图区域”与实际状态同步。"""
        try:
            dlg = getattr(self, '_settings_dlg', None)
            var = getattr(dlg, 'hide_timeline_var', None) if dlg is not None else None
            if var is not None:
                var.set(self.timeline_hidden_pref())
        except Exception:
            pass

    def _auto_show_timeline_for_media(self):
        """空编辑器折叠的波形，在载入媒体后自动展开；用户明确隐藏时不展开。"""
        if self.timeline_hidden_pref() or not self._timeline_auto_hidden:
            return
        self._timeline_auto_hidden = False
        self._apply_timeline_visibility(False, initial=True)

    def set_timeline_hidden(self, hidden: bool):
        hidden = bool(hidden)
        self._prefs['timeline_hidden'] = hidden
        self._timeline_auto_hidden = False
        self._persist_prefs({'timeline_hidden': hidden})
        self._apply_timeline_visibility(hidden)
        self._sync_timeline_hidden_dialog()

    def toggle_timeline_visibility(self):
        """隐藏/显示波形图区域；与设置里的复选框双向同步。"""
        hidden = not self.timeline_hidden_pref()
        self.set_timeline_hidden(hidden)
        try:
            dlg = getattr(self, '_settings_dlg', None)
            var = getattr(dlg, 'hide_timeline_var', None) if dlg is not None else None
            if var is not None:
                var.set(hidden)
        except Exception:
            pass
        elog.log(f"波形图切换: hidden={hidden}")

    def _apply_timeline_visibility(self, hidden: bool, initial: bool = False):
        """折叠/恢复整个底部时间轴 pane（波形、标尺、区间条、横向滚动条）。"""
        pane = getattr(self, 'timeline_pane', None)
        if pane is None:
            return
        hidden = bool(hidden)
        names = {str(x) for x in self.panes.panes()}
        if hidden:
            try:
                h = int(self.timeline.canvas.winfo_height())
                if h >= 40:
                    # winfo_height 含 Canvas 的 highlight 边框；必须先减掉，
                    # 否则隐藏/显示一次就会 100 -> 102 -> 104 递增。
                    try:
                        border = max(0, int(self.timeline.canvas.cget('highlightthickness')))
                        h -= border * 2
                    except (TypeError, ValueError, tk.TclError):
                        pass
                    # _timeline_saved_height 存逻辑像素，和 timeline_height 偏好一致。
                    try:
                        from ui.dpi import ui_scale
                        h = int(round(h / ui_scale()))
                    except Exception:
                        pass
                    self._timeline_saved_height = max(DEFAULT_TL_HEIGHT, h)
            except (tk.TclError, ValueError):
                pass
            try:
                move_focus = self.win.focus_get() is self.timeline.canvas
            except tk.TclError:
                move_focus = False
            if str(pane) in names:
                try:
                    self.panes.forget(pane)
                except tk.TclError:
                    pass
            if not initial:
                if move_focus:
                    try:
                        self.tree.focus_set()
                    except tk.TclError:
                        pass
                self._say("波形图区域已隐藏；按 H 或设置 → 播放 → “隐藏波形图区域” 可恢复")
        else:
            if str(pane) not in names:
                try:
                    self.panes.add(pane, weight=0)
                except tk.TclError:
                    pass
            try:
                saved = max(DEFAULT_TL_HEIGHT, int(self._timeline_saved_height))
                try:
                    from ui.dpi import scale_px
                    saved = scale_px(saved)
                except Exception:
                    pass
                self.timeline.canvas.configure(height=saved)
            except (tk.TclError, ValueError):
                pass
            self.win.after_idle(self._restore_timeline_pane_geometry)
            if not initial:
                self._say("波形图区域已显示")

    def _restore_timeline_pane_geometry(self):
        if self.timeline_hidden_pref():
            return
        try:
            self.panes.update_idletasks()
            total = int(self.panes.winfo_height())
            try:
                from ui.dpi import scale_px
                min_req = scale_px(DEFAULT_TL_HEIGHT)
                min_top = scale_px(80)
            except Exception:
                min_req = DEFAULT_TL_HEIGHT
                min_top = 80
            saved_ratio = self._prefs.get('timeline_ratio')
            if saved_ratio is not None and total > min_req + min_top:
                try:
                    ratio = max(MIN_TIMELINE_RATIO, min(
                        MAX_TIMELINE_RATIO, float(saved_ratio)))
                except (TypeError, ValueError):
                    ratio = None
                if ratio is not None:
                    bottom = int(round(total * ratio))
                    bottom = max(min_req, min(total - min_top, bottom))
                    self.panes.sashpos(0, max(1, total - bottom))
                    self.timeline.request_redraw()
                    return
            req = max(min_req, int(self.timeline.winfo_reqheight()))
            if total > req + 40:
                self.panes.sashpos(0, max(40, total - req))
            self.timeline.request_redraw()
        except (tk.TclError, ValueError):
            pass

    def _save_prefs(self):
        self._prefs_after = None
        if self._closed:
            return
        data = self._collect_prefs()
        if data != self._prefs:
            self._persist_prefs(data)

    def _on_lookup_tree_click(self, event=None):
        """暂停时点同一行不会触发 <<TreeviewSelect>>，这里仍要切到蓝色。"""
        if ((self._lookup_dlg is None and self._embedded_dlg is None)
                or self._lookup_is_playing()):
            return
        try:
            row = self.tree.identify_row(event.y) if event is not None else ''
        except (AttributeError, tk.TclError):
            row = ''
        if not row:
            return
        self._lookup_manual_selection = True
        self._refresh_lookup_from_active()

    def _on_timeline_select(self, i: int):
        self._drop_draft_if_other_row(i)
        self._maybe_clear_interval_edit_for_row(i)
        if not self._lookup_is_playing():
            self._lookup_manual_selection = True
        keep = ((self.timeline.draft and self.timeline.draft['i'] == i)
                or (self.timeline.hold_active == i
                    and self.timeline.hold_playhead is None
                    and self._preview is None and self._gap_after is None))
        if keep:
            # 点的是当前正在编辑的草稿块：程序化选中不要触发 _on_tree_select 把 hold 清掉
            self._quiet_select = True
            self.win.after(80, self._clear_quiet_select)
        self.tree.selection_set(str(i))
        self.tree.see(str(i))
        try:
            if not self._lookup_is_playing():
                self._update_line_note_overlay(i, force=True)
        except Exception:
            pass
        try:
            a, b = self.timeline._current_range(i)
            self.timeline.ensure_range_visible(a, b)       # 点波形块：整块露出来
        except (IndexError, TypeError):
            pass
        if not self._lookup_is_playing():
            self._refresh_lookup_from_active()

    def _on_timeline_block_click(self, row: int, click_time: float) -> bool:
        """波形块点击：循环暂停落在当前块内时，从暂停点继续，不跳到 A。"""
        if not self._loop_pause_click_can_resume(row):
            return False
        elog.log(f"[循环暂停点击] resume line={row + 1} pos={self._last_pos} "
                 f"click={click_time}")
        was_quiet = bool(getattr(self, '_quiet_select', False))
        self._quiet_select = True
        try:
            self.timeline.select(row)
            self._on_timeline_select(row)
        finally:
            if not was_quiet:
                try:
                    self.win.after(80, self._clear_quiet_select)
                except tk.TclError:
                    self._quiet_select = False
        eng = self.engine
        if eng and eng.alive:
            eng.command("set_property", "pause", False)
        self._say("循环暂停：从当前位置继续播放")
        return True

    # ---------- mpv ----------
    def _owner_hwnd(self):
        self.win.update_idletasks()
        return ctypes.windll.user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()

    def _ensure_engine(self):
        if self.engine is not None and self.engine.alive and self.engine.proc.poll() is None:
            return
        if self.engine is not None:
            self.engine.shutdown()
            self.engine = None
        try:
            embed_hwnd = None
            try:
                self.video_frame.update_idletasks()
                embed_hwnd = self.video_frame.winfo_id()
            except (tk.TclError, AttributeError):
                embed_hwnd = None
            self.engine = _EditorEngine(
                self._owner_hwnd(), self.volume, self._mpv_forwarded(),
                embed_hwnd=embed_hwnd)
            self.engine.on_sub_pos_change = self._record_srt_sub_pos
            self._sync_sub_pos_for_mode()
            self._apply_srt_font_size()
            self._apply_osc_visibility()
            self._subtitle_mask_config_sent = False
            try:
                self.win.after(250, self._restore_subtitle_mask)
            except tk.TclError:
                pass
            self.engine.on_osc_change = self._on_mpv_osc_changed
            self.engine.on_osc_mode_change = self._on_mpv_osc_mode_changed
        except Exception as e:
            self.engine = None
            messagebox.showerror("无法启动 mpv", str(e), parent=self.win)


    # ---- mpv 窗口的显示 / 隐藏（只碰窗口，不影响 mpv 播放） ----
    def osc_hidden_pref(self) -> bool:
        """隐藏进度条；旧版 osc_visible 自动迁移。"""
        try:
            if 'osc_hidden' in self._prefs:
                return bool(self._prefs.get('osc_hidden'))
            if 'osc_visible' in self._prefs:
                return not bool(self._prefs.get('osc_visible'))
        except Exception:
            pass
        return False

    def osc_visible_pref(self) -> bool:
        return not self.osc_hidden_pref()

    def _record_osc_visible(self, visible: bool):
        """只记录内置 osc 属性；modernz 自己管理可见模式，不能据此写偏好。"""
        visible = bool(visible)
        pref_visible = self.osc_visible_pref()
        try:
            note = '' if visible == pref_visible else ' (actual/pref 不一致)'
            elog.log(f"OSC监控(builtin): actual_visible={visible} pref_visible={pref_visible}{note}")
        except Exception:
            pass

    def _on_mpv_osc_mode_changed(self, mode):
        """Engine 读线程回调：切回 Tk 主线程再改偏好/控件。"""
        try:
            if not self._closed:
                self.win.after(0, lambda m=mode: self._apply_mpv_osc_mode(m))
        except Exception:
            pass

    def _apply_mpv_osc_mode(self, mode):
        """同步 modernz 的 user-data/osc/visibility（auto/always/never）。"""
        mode = str(mode or '').strip().lower()
        if not mode:
            return
        visible = mode != 'never'
        pref_visible = self.osc_visible_pref()
        try:
            note = '' if visible == pref_visible else ' (actual/pref 不一致)'
            elog.log(f"OSC监控(mode): mode={mode} visible={visible} "
                     f"pref_visible={pref_visible}{note}")
        except Exception:
            pass
        if visible == pref_visible:
            return
        try:
            self.set_pref('osc_hidden', not visible)
        except Exception:
            pass
        try:
            elog.log(f"OSC监控(mode): 已同步 osc_hidden={not visible}")
        except Exception:
            pass

    def _on_mpv_osc_changed(self, visible):
        try:
            if not self._closed:
                self.win.after(0, lambda v=bool(visible): self._record_osc_visible(v))
        except Exception:
            pass

    def _apply_osc_visibility(self):
        eng = self.engine
        if eng is None or not getattr(eng, 'alive', False):
            return
        if getattr(eng, 'audio_only', False):
            return
        yes = self.osc_visible_pref()
        mode = 'auto' if yes else 'never'
        try:
            ok = eng.command('script-message', 'osc-visibility', mode)
            elog.log(f"OSC应用: visible={yes} mode={mode} msg_ok={bool(ok)}")
        except Exception as exc:
            elog.log(f"OSC应用失败: visible={yes} {exc}")
            try:
                eng.command('set', 'osc', 'yes' if yes else 'no')
            except Exception:
                pass

    def toggle_osc_visibility(self):
        """保留原有 O/o 行为：直接 toggle，同时记住新状态。"""
        old_visible = self.osc_visible_pref()
        new_visible = not old_visible
        self.set_pref('osc_hidden', not new_visible)
        eng = self.engine
        if eng is not None and getattr(eng, 'alive', False) and not getattr(eng, 'audio_only', False):
            try:
                # 用明确目标而不是 toggle：MPV 实际 OSC 可能因自动隐藏/旧状态
                # 与偏好不一致，toggle 会让复选框和画面越走越偏。
                mode = 'auto' if new_visible else 'never'
                ok = eng.command('script-message', 'osc-visibility', mode)
                elog.log(f"OSC切换: {old_visible}->{new_visible} mode={mode} msg_ok={bool(ok)}")
            except Exception as exc:
                elog.log(f"OSC切换失败: {old_visible}->{new_visible} {exc}")
        else:
            elog.log(f"OSC切换(仅偏好): {old_visible}->{new_visible}")

    def set_osc_visible(self, value):
        visible = bool(value)
        self.set_pref('osc_hidden', not visible)
        elog.log(f"OSC设置: visible={visible} hide_progress={not visible}")
        self._apply_osc_visibility()

    @staticmethod
    def _win_ok(hwnd) -> bool:
        try:
            u = ctypes.windll.user32
            u.IsWindow.argtypes = [ctypes.c_void_p]
            return bool(hwnd) and bool(u.IsWindow(ctypes.c_void_p(int(hwnd))))
        except Exception:
            return False

    @staticmethod
    def _win_visible(hwnd) -> bool:
        try:
            u = ctypes.windll.user32
            u.IsWindowVisible.argtypes = [ctypes.c_void_p]
            return bool(hwnd) and bool(u.IsWindowVisible(ctypes.c_void_p(int(hwnd))))
        except Exception:
            return False

    def _hide_mpv_window(self, hwnd) -> bool:
        """把 mpv 顶层窗口藏起来；返回藏完之后是否确实不可见"""
        if not self._win_ok(hwnd):
            return False
        try:
            u = ctypes.windll.user32
            u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            u.ShowWindow(ctypes.c_void_p(int(hwnd)), 0)              # SW_HIDE
        except Exception:
            return False
        return not self._win_visible(hwnd)

    def _restore_mpv_window(self, hwnd):
        if not self._win_ok(hwnd):
            return
        try:
            u = ctypes.windll.user32
            u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
            u.ShowWindow(ctypes.c_void_p(int(hwnd)), 9)              # SW_RESTORE
            u.SetForegroundWindow(ctypes.c_void_p(int(hwnd)))
        except Exception:
            pass

    def _keep_player_hidden(self, hwnd, tries: int):
        """兜底：隐藏后一小段时间内如果窗口又被显示（mpv 换文件 / 重建等）就再藏一次。
        注意不要再动 vid：切视频轨会让 mpv 重建视频输出，重建时窗口会闪一下、尺寸位置也会被重置。"""
        if self._closed or not self._audio_only:
            return
        if self._win_visible(hwnd):
            self._hide_mpv_window(hwnd)
        if tries > 0:
            self.win.after(120, lambda: self._keep_player_hidden(hwnd, tries - 1))

    def _engine_hwnd(self):
        eng = self.engine
        if eng is None:
            return None
        hwnd = getattr(eng, 'hwnd', None)
        if not self._win_ok(hwnd):                               # 缓存失效（mpv 重建过窗口）就重新找
            try:
                from core.player_mpv_float import _find_window_of_pid
                hwnd = _find_window_of_pid(eng.proc.pid, timeout=1.5)
                eng.hwnd = hwnd
            except Exception:
                hwnd = None
        return hwnd

    def _focus_editor_for_toggle(self):
        """P 切换后把真实 Windows 前台焦点收回编辑器，保证下一次 P 还能收到。"""
        try:
            self.win.lift()
            self.win.focus_force()
        except tk.TclError:
            pass
        try:
            u = ctypes.windll.user32
            hwnd = self._owner_hwnd()
            u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
            u.SetFocus.argtypes = [ctypes.c_void_p]
            u.SetForegroundWindow(ctypes.c_void_p(int(hwnd)))
            u.SetFocus(ctypes.c_void_p(int(hwnd)))
        except Exception:
            pass

    def toggle_player_visible(self):
        """P：在显示播放器画面和只听音频之间切换；可选同时切换波形图。"""
        if not self.video_path:
            self._say("请先打开视频")
            return
        link = self.p_toggle_timeline_pref()
        if self._audio_only:
            if link:
                self.set_timeline_hidden(False)
            self.show_player()
            # 显示画面时 _restore_mpv_window 会把前台抢到 mpv；这里再收回编辑器，
            # 否则下一次 P 会留在 mpv 上，无法连续切换。
            self._focus_editor_for_toggle()
            return
        eng = self.engine
        if eng is not None and eng.alive and eng.proc.poll() is None:
            if link:
                self.set_timeline_hidden(True)
            self.hide_player()
        else:
            if link:
                self.set_timeline_hidden(False)
            self.show_player()
            self._focus_editor_for_toggle()

    def hide_player(self):
        elog.log("隐藏播放器")
        """只听音频：把 mpv 窗口整个藏起来（含外框）；声音、播放位置、循环、字幕表和波形都照常。不记住。
        只隐藏窗口、不改 video 轨：切轨会让 mpv 重建视频输出，窗口会闪一下、恢复时位置尺寸也变了。"""
        eng = self.engine
        if not (eng and eng.alive and self.video_path):
            return
        if getattr(eng, 'embedded', False):
            self._audio_only = True
            try:
                self._cancel_progress_hide()
                self.video_progress.clear_hover()
            except (AttributeError, tk.TclError):
                pass
            # 只把背景层提到最上面盖住播放器，不隐藏 video_stage：
            # 视频窗口和进度条都保持映射，恢复时不用重新映射，也就不会闪黑。
            self._show_video_backdrop_layer()
            self._focus_editor_for_toggle()
            self._say("播放器已隐藏（只听音频）；按 P 或右键 → 播放设置项 → 显示播放器 可恢复")
            return
        hwnd = self._engine_hwnd()
        self._audio_only = True
        self._hide_mpv_window(hwnd)
        self._keep_player_hidden(hwnd, 8)                        # 约 1 秒内被显示就补藏（正常不会触发）
        # 隐藏后把真实前台焦点收回编辑器，否则焦点可能跟着被隐藏的 mpv 窗口走，
        # 再按 P 收不到，无法恢复画面。
        self._focus_editor_for_toggle()
        self._say("播放器已隐藏（只听音频）；按 P 或右键 → 播放设置项 → 显示播放器 可恢复")

    def show_player(self):
        elog.log("显示播放器")
        """显示播放器：把窗口原样恢复（位置 / 尺寸不变）并带到前台；窗口被关掉了就重新打开，回到上次位置"""
        if not self.video_path:
            self._say("请先打开视频")
            return
        if self.engine is not None and self.engine.alive and self.engine.proc.poll() is None:
            if getattr(self.engine, 'embedded', False):
                self._audio_only = False
                self._show_video_stage_layer()
                self._say("播放器已显示")
                return
            hwnd = self._engine_hwnd()
            self._audio_only = False
            if hwnd:
                self._restore_mpv_window(hwnd)
                self._say("播放器已显示（窗口回到原来的位置和大小）")
            else:
                self._say("没找到播放器窗口，请稍后再点一次“显示播放器”")
            return
        self._audio_only = False                               # 重新启动后一律是显示状态
        self._show_video_stage_layer()
        self._ensure_engine()
        if not self.engine:
            return
        self._warned_dead = False
        self.engine.file_loaded = False
        self._sub_loaded_for = None
        self.engine.command("set_property", "sub-auto", "no")
        self.engine.command("set_property", "volume", float(self.video_volume_pref()))
        loaded_at = self._load_video_at(self.engine, self.video_path, self._last_pos)
        self._pending_open = {'seek': self._last_pos, 'loaded_at': loaded_at}
        self._say("播放器已重新打开")

    def _load_video_at(self, eng, path, start=None):
        """载入视频时直接用 loadfile 的 start 选项定位，省掉长视频「先 0 点打开再二次大 seek」。

        mpv 的 start 是 loadfile 的局部选项，随加载一并精确 seek（hr-seek=yes），
        可与主线程的字幕解析重叠进行；若落点有偏差，_finish_pending_open 仍会
        补一次 absolute+exact seek，保证精听的帧级定位精度。
        """
        try:
            pos = float(start or 0.0)
        except (TypeError, ValueError):
            pos = 0.0
        if pos > 0:
            eng.command("loadfile", path, "replace", "-1",
                        f"start={pos:.3f},hr-seek=yes")
        else:
            eng.command("loadfile", path, "replace")
        return pos

    def _finish_pending_open(self):
        """重开播放器后：等 mpv 加载完成再恢复位置、字幕，并保持暂停"""
        eng = self.engine
        if not (self._pending_open and eng and eng.alive and eng.file_loaded):
            return
        pending = self._pending_open
        seek = pending['seek']
        loaded_at = pending.get('loaded_at', -1.0)
        self._pending_open = None
        if seek > 0:
            self._arm_progress_restore_guard(seek)
            if self.loop_on:
                self._handoff_until = max(
                    getattr(self, '_handoff_until', 0.0), time.time() + 3.0)
                elog.log(f"[进度恢复] 行循环恢复保护 target={seek:.3f}")
            need_seek = True
            if loaded_at >= 0 and abs(seek - loaded_at) <= 0.05:
                try:
                    cur, _gen = eng.get_position()
                    if cur is not None and abs(float(cur) - seek) <= 0.25:
                        need_seek = False
                except (TypeError, ValueError):
                    pass
            if need_seek:
                eng.command("seek", seek, "absolute+exact")
            else:
                elog.log(f"[进度恢复] loadfile 已精确定位，跳过二次 seek pos={seek:.3f}")
        eng.command("set_property", "speed", self._playback_speed)
        # 重开播放器 / ASR 恢复后，沿用该视频记住的音量
        eng.command("set_property", "volume", float(self.video_volume_pref()))
        eng.command("set_property", "pause", True)
        self._reload_sub_in_mpv()
        if self.loop_on:
            self._sync_loop()

    # ---------- 设置 / 帮助 / 偏好读写 ----------
    def get_pref(self, key, default=None):
        return self._prefs.get(key, default)

    def _persist_prefs(self, data=None) -> bool:
        """把本实例改动过的偏好键合并写入磁盘最新内容，不覆盖其它实例写入的键。"""
        try:
            if data is None:
                data = self._collect_prefs()
            base = getattr(self, '_prefs_saved', None)
            if not isinstance(base, dict):
                base = {}
            # 以“内存里的全部偏好 + 本次传入的派生键”与上次落盘快照做差集：
            # 只写本实例真正改过的键，磁盘上其它实例/窗口写入的几何等原样保留。
            target = dict(self._prefs)
            target.update(data or {})
            changes = {}
            for k, v in target.items():
                if k not in base or base.get(k) != v:
                    changes[k] = v
            if not changes:
                return True
            disk = prefs.load()
            if not isinstance(disk, dict):
                disk = {}
            disk.update(changes)
            ok = bool(prefs.save(disk))
            if ok:
                # merged 里既有本实例的改动，也有磁盘上其它实例的最新值
                self._prefs.update(target)
                self._prefs.update(disk)
                self._prefs_saved = dict(disk)
            return ok
        except Exception as e:
            elog.log(f'[偏好] 保存异常: {e!r}')
            return False

    def set_prefs(self, values: dict) -> bool:
        """一次写入多个偏好键，只落盘一次；返回是否成功写入磁盘。"""
        values = dict(values or {})
        try:
            self._prefs.update(values)
            ok = self._persist_prefs(values)
            if not ok:
                elog.log('[偏好] 保存失败: ' + ', '.join(sorted(values)))
            return ok
        except Exception as e:
            elog.log(f'[偏好] 保存异常: {e!r}')
            return False

    def set_pref(self, key, value):
        return self.set_prefs({key: value})

    # ---------- P 隐藏播放器时的视频区域背景 ----------
    def player_backdrop_prefs(self):
        return {
            'mode': normalize_mode(self.get_pref(
                'player_bg_mode', DEFAULT_BACKDROP_MODE)),
            'color': normalize_color(self.get_pref(
                'player_bg_color', DEFAULT_BACKDROP_COLOR)),
            'builtin': normalize_builtin(self.get_pref(
                'player_bg_builtin', BUILTIN_WALLPAPERS[0][0])),
            'custom': str(self.get_pref('player_bg_custom', '') or '').strip(),
        }

    def set_player_backdrop(self, mode=None, color=None, builtin=None, custom=None):
        """保存隐藏播放器背景设置并立即刷新（设置页调用）。"""
        cur = self.player_backdrop_prefs()
        if mode is not None:
            cur['mode'] = normalize_mode(mode)
        if color is not None:
            cur['color'] = normalize_color(color)
        if builtin is not None:
            cur['builtin'] = normalize_builtin(builtin)
        if custom is not None:
            cur['custom'] = str(custom or '').strip()
        self.set_prefs({
            'player_bg_mode': cur['mode'],
            'player_bg_color': cur['color'],
            'player_bg_builtin': cur['builtin'],
            'player_bg_custom': cur['custom'],
        })
        self._apply_video_backdrop()
        return cur

    # ---------- 时间轴配色（设置 → 编辑 → 界面）：默认 Aegisub 绿波，可选纸面浅色 ----------
    def timeline_theme_pref(self):
        """读偏好的时间轴配色；没存过 / 值无效都回退默认的 aegisub。"""
        value = str(self.get_pref('timeline_theme', '') or '').strip()
        return value if value in TIMELINE_THEME_KEYS else 'aegisub'

    def set_timeline_theme(self, name):
        """保存时间轴配色偏好并立即应用到当前时间轴（设置页调用）；只换颜色，不重启。"""
        value = str(name or '').strip()
        if value not in TIMELINE_THEME_KEYS:
            value = 'aegisub'
        apply_editor_theme(value)
        ok = self.set_pref('timeline_theme', value)
        tlv = getattr(self, 'timeline', None)
        if tlv is not None:
            try:
                tlv.refresh_theme()
            except Exception as exc:
                elog.log(f'[时间轴配色] 刷新失败: {exc!r}')
        return ok

    def _apply_video_backdrop(self):
        canvas = getattr(self, 'video_backdrop', None)
        if canvas is None:
            return
        try:
            cfg = self.player_backdrop_prefs()
            # 容器底色同步成用户选的纯色，任何瞬时露底都和被隐藏的背景一致。
            try:
                self.video_wrap.configure(bg=cfg['color'])
            except (tk.TclError, AttributeError):
                pass
            canvas.apply(cfg['mode'], cfg['color'], cfg['builtin'], cfg['custom'])
        except Exception as exc:
            elog.log(f'[背景] 应用失败: {exc!r}')

    def _lower_video_backdrop(self):
        """把背景层压到 video_stage 下面（Canvas.lower 是画布图元方法，不能直接用）。"""
        canvas = getattr(self, 'video_backdrop', None)
        if canvas is None:
            return
        try:
            canvas.tk.call('lower', canvas._w, None)
        except (tk.TclError, AttributeError):
            pass

    def _video_backdrop_max_height(self):
        """视频区最大可能高度（隐藏波形图、只剩视频区时的高度上界）。"""
        panes = getattr(self, 'panes', None)
        if panes is not None:
            try:
                h = int(panes.winfo_height())
                if h > 1:
                    return h
            except (tk.TclError, AttributeError):
                pass
        return 0

    def _show_video_stage_layer(self):
        """显示播放器画面：把 video_stage 提到背景层上面，播放器画面原样露出。"""
        try:
            if not self.video_stage.winfo_manager():
                self.video_stage.pack(fill=tk.BOTH, expand=True)
            # 先让布局落定并把视频层（尤其自绘的进度条）重画好，
            # 此时背景层还盖在上面；最后再一次性把视频层提到最上层，
            # 这样恢复瞬间不会露出“视频已出现但底部还残留一条背景图”的中间态。
            self.video_stage.update_idletasks()
            try:
                self.video_progress._redraw()
            except Exception:
                pass
            self._force_repaint_widget(self.video_stage)
            self._force_repaint_widget(
                getattr(self.video_progress, 'canvas', self.video_progress))
            self.video_stage.update_idletasks()
            self.video_stage.tk.call('raise', self.video_stage._w, None)
            try:
                self.video_progress.lift()      # 进度条覆盖层保持在视频画面之上
            except (tk.TclError, AttributeError):
                pass
            self._force_repaint_widget(self.video_stage)
            self.video_stage.update_idletasks()
        except (tk.TclError, AttributeError):
            pass

    def _force_repaint_widget(self, widget):
        """同步触发窗口 WM_PAINT（RedrawWindow + RDW_UPDATENOW）。"""
        try:
            hwnd = int(widget.winfo_id())
        except Exception:
            return
        try:
            u = ctypes.windll.user32
            u.RedrawWindow.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
            # RDW_INVALIDATE | RDW_ERASE | RDW_UPDATENOW | RDW_ALLCHILDREN
            u.RedrawWindow(
                ctypes.c_void_p(hwnd), None, None,
                0x0001 | 0x0004 | 0x0100 | 0x0080)
        except Exception:
            pass

    def _show_video_backdrop_layer(self):
        """隐藏播放器：背景层提到最上面盖住播放器（视频层不卸载，恢复时无需重映射）。"""
        canvas = getattr(self, 'video_backdrop', None)
        if canvas is None:
            return
        try:
            if not canvas.winfo_manager():
                canvas.place(relx=0, rely=0, relwidth=1, relheight=1)
            # 图片按“宽度 × 视频区最大高度”渲染：隐藏波形图时视频区变高，
            # 画布只是多露出下半部分，立刻就是完整的背景图，不会露出底色。
            canvas.refresh()
            canvas.tk.call('raise', canvas._w, None)
        except tk.TclError:
            pass

    def _on_video_backdrop_error(self, message):
        elog.log(f'[背景] {message}')
        try:
            self._say(message)
        except Exception:
            pass

    # ---------- 播放类快捷键（第一期：可自定义，固定键不动） ----------
    def _mpv_forwarded(self):
        """编辑器窗口和 mpv 窗口共用的动作表：mpv 键名 -> 动作名"""
        m = {'ctrl+s': 'save', 'ctrl+shift+s': 'save_as', 'ctrl+z': 'undo',
             'ctrl+y': 'redo', 'g': 'commit',
             'ctrl+1': 'right_tab_list', 'ctrl+2': 'right_tab_lookup',
             'ctrl+3': 'right_tab_webai',
             'z': 'speed_toggle', 'x': 'speed_down', 'c': 'speed_up',
             '1': 'speed_preset_1', '2': 'speed_preset_2',
             '3': 'speed_preset_3', '4': 'speed_preset_4',
             '5': 'sub_mode_both', 'KP5': 'sub_mode_both',
             '6': 'sub_mode_primary', 'KP6': 'sub_mode_primary',
             '7': 'sub_mode_secondary', 'KP7': 'sub_mode_secondary',
             '8': 'sub_mode_ruby_original', 'KP8': 'sub_mode_ruby_original',
             '9': 'sub_mode_ruby', 'KP9': 'sub_mode_ruby',
             '0': 'toggle_all_subs', 'KP0': 'toggle_all_subs',
             'left': 'interval_prev', 'right': 'interval_next',
             'ALT+LEFT': 'seek_back', 'ALT+RIGHT': 'seek_forward',
             '[': 'b_frame_back', ']': 'b_frame_forward',
             ';': 'a_frame_back', "'": 'a_frame_forward',
             'f': 'next_line', 'p': 'toggle_player', 'h': 'toggle_timeline',
             'a': 'play_full_block', 'A': 'play_full_block',
             'q': 'play_full_block_audio', 'Q': 'play_full_block_audio',
             'ALT+M': 'toggle_subtitle_mask'}
        m.update({k: v for k, v in self.keymap.mpv_map().items()
                  if not self.keymap.is_canvas_only(v)})
        return m

    def _bind_custom_keys(self):
        """按当前 keymap 重新绑定播放类快捷键（窗口 + 表格；↑/↓ 还要压过 Treeview 默认）"""
        for seq in getattr(self, '_key_win_seqs', ()):
            try:
                self.win.unbind(seq)
            except tk.TclError:
                pass
        for seq in getattr(self, '_key_tree_seqs', ()):
            try:
                self.tree.unbind(seq)
            except tk.TclError:
                pass
        for seq in getattr(self, '_key_canvas_seqs', ()):
            try:
                self.timeline.canvas.unbind(seq)
            except tk.TclError:
                pass
        for seq in getattr(self, '_fixed_win_seqs', ()):
            try:
                self.win.unbind(seq)
            except tk.TclError:
                pass
        for seq in getattr(self, '_fixed_tree_seqs', ()):
            try:
                self.tree.unbind(seq)
            except tk.TclError:
                pass
        self._key_win_seqs = set()
        self._key_tree_seqs = set()
        self._key_canvas_seqs = set()
        self._fixed_win_seqs = set()
        self._fixed_tree_seqs = set()
        for aid in self.keymap.action_ids():
            fn = lambda e, a=aid: self._key_action(a)
            if self.keymap.is_canvas_only(aid):
                for seq in self.keymap.tk_sequences(aid):
                    try:
                        self.timeline.canvas.bind(seq, fn)
                        self._key_canvas_seqs.add(seq)
                    except tk.TclError:
                        pass
                continue
            for seq in self.keymap.tk_sequences(aid):
                try:
                    self.win.bind(seq, fn)
                    self._key_win_seqs.add(seq)
                except tk.TclError:
                    continue
            if aid in ('prev_line', 'next_line'):
                step = -1 if aid == 'prev_line' else 1
                for seq in self.keymap.tk_sequences(aid):
                    try:
                        self.tree.bind(seq, lambda e, s=step: self._on_key_updown(s))
                        self._key_tree_seqs.add(seq)
                    except tk.TclError:
                        pass
        # Z / X / C / ← / → / [ / ]：固定播放键
        for seq, aid in FIXED_KEY_BINDINGS:
            if aid == 'next_line':
                fn = lambda e: self._on_key_updown(1)
            else:
                fn = lambda e, a=aid: self._key_action(a)
            try:
                self.win.bind(seq, fn)
                self._fixed_win_seqs.add(seq)
            except tk.TclError:
                continue
            if aid in FIXED_TREE_ACTIONS:
                try:
                    self.tree.bind(seq, fn)
                    self._fixed_tree_seqs.add(seq)
                except tk.TclError:
                    pass

    def _key_action(self, aid):
        """所有播放类快捷键的统一入口：正在输入文字时不抢键"""
        f = self.win.focus_get()
        if aid == 'follow_loop':
            elog.log(f"[快捷键] follow_loop focus={type(f).__name__} "
                     f"cell_edit={self._cell_edit is not None}")
        if self._cell_edit is not None:
            return None
        if (getattr(self, '_wave_edit_session_active', False)
                and aid in ('play_pause', 'play_a', 'play_b',
                            'play_tail_audio', 'play_full_block',
                            'play_full_block_audio', 'play_interval_audio',
                            'loop', 'follow_loop')):
            # 当前句文字编辑期间保持暂停，不允许快捷键重新起播。
            return None
        if self.keymap.is_canvas_only(aid):
            try:
                if self.win.focus_get() is not self.timeline.canvas:
                    return None
            except tk.TclError:
                return None
        # 跟读循环是双修饰键，不应被查找框/表格输入框吞掉；
        # 其他播放键仍保持“输入文字时不抢键”。
        if (aid != 'follow_loop'
                and isinstance(f, (tk.Entry, tk.Text, ttk.Entry, ttk.Combobox, tk.Spinbox))):
            return None
        if aid == 'play_pause':
            self._on_space()
        elif aid == 'play_a':
            self._on_key_s()
        elif aid == 'play_b':
            self._on_key_d()
        elif aid == 'play_tail_audio':
            self._play_tail_audio()
        elif aid == 'play_full_block':
            self._play_once(False, full_block=True)
        elif aid == 'play_full_block_audio':
            self._play_full_block_audio()
        elif aid == 'play_interval_audio':
            self._play_interval_audio()
        elif aid == 'toggle_player':
            self.toggle_player_visible()
        elif aid == 'toggle_osc':
            self.toggle_osc_visibility()
        elif aid == 'toggle_timeline':
            self.toggle_timeline_visibility()
        elif aid == 'toggle_selection_blur':
            eng = self.engine
            if eng and eng.alive:
                eng.command('script-message', 'vsa-toggle-selection-blur')
                elog.log('快捷键: 选择模糊 b')
        elif aid == 'toggle_subtitle_mask':
            self.toggle_subtitle_mask()
        elif aid == 'toggle_all_subs':
            self.toggle_all_subtitles()
        elif aid == 'loop':
            self.set_loop(not self.loop_on)
        elif aid == 'follow_loop':
            self._toggle_follow_loop()
        elif aid == 'prev_line':
            self.goto_line(-1)
        elif aid == 'next_line':
            self.goto_line(1)
        elif aid == 'zoom_in':
            self._zoom(1.5)
        elif aid == 'zoom_out':
            self._zoom(1 / 1.5)
        elif aid == 'zoom_all':
            self._zoom(0)
        elif aid == 'speed_toggle':
            self._speed_toggle()
        elif aid == 'speed_down':
            self._speed_step(-1)
        elif aid == 'speed_up':
            self._speed_step(1)
        elif aid in ('speed_preset_1', 'speed_preset_2', 'speed_preset_3', 'speed_preset_4'):
            self._speed_preset(int(aid[-1]))
        elif aid == 'sub_mode_both':
            self.set_sub_mode('both')
        elif aid == 'sub_mode_primary':
            self.set_sub_mode('primary')
        elif aid == 'sub_mode_secondary':
            self.set_sub_mode('secondary')
        elif aid == 'sub_mode_ruby_original':
            self.set_sub_mode('ruby_original')
        elif aid == 'sub_mode_ruby':
            self.set_sub_mode('ruby')
        elif aid == 'sub_mode_none':
            self.set_sub_mode('none')
        elif aid == 'seek_back':
            self._seek_relative(-SEEK_STEP)
        elif aid == 'seek_forward':
            self._seek_relative(SEEK_STEP)
        elif aid == 'interval_prev':
            self._switch_interval(-1)
        elif aid == 'interval_next':
            self._switch_interval(1)
        elif aid == 'b_frame_back':
            self._nudge_b(-1)
        elif aid == 'b_frame_forward':
            self._nudge_b(1)
        elif aid == 'a_frame_back':
            self._nudge_a(-1)
        elif aid == 'a_frame_forward':
            self._nudge_a(1)
        return 'break'

    def _current_speed(self) -> float:
        try:
            v = float(self._playback_speed)
        except (TypeError, ValueError):
            v = 1.0
        return max(SPEED_MIN, min(SPEED_MAX, v))

    def _apply_speed(self, value: float, announce: bool = True):
        """设置 mpv speed；Z 的“恢复目标”跟着上一次 >1.0× 的速度走。"""
        eng = self.engine
        if not (eng and eng.alive and self.video_path):
            self._say("请先打开视频再调播放速度")
            return False
        try:
            v = round(max(SPEED_MIN, min(SPEED_MAX, float(value))), 1)
        except (TypeError, ValueError):
            return False
        self._playback_speed = v
        if v > 1.0 + 1e-9:
            self._speed_fast = v
        eng.command("set_property", "speed", v)
        # F6 是独立的音频 mpv；调整速度时同步过去，避免试听仍按 1.0× 播放。
        if self._f6_audio is not None and self._f6_audio.alive:
            try:
                self._f6_audio.command("set_property", "speed", v)
            except Exception:
                pass
        if announce:
            self._say(f"播放速度 {v:.1f}×")
        return True

    def _speed_toggle(self):
        """Z：非 1.0× → 1.0×；当前 1.0× → 上次加速速度（默认 2.0×）。"""
        cur = self._current_speed()
        if abs(cur - 1.0) < 1e-6:
            target = self._speed_fast if self._speed_fast > 1.0 else 2.0
        else:
            target = 1.0
        self._apply_speed(target)

    def _speed_step(self, direction: int):
        self._apply_speed(self._current_speed() + direction * SPEED_STEP)

    def speed_presets_pref(self):
        """数字键 1~4 的速度预设（0.1~3.0，默认 0.5/1.0/1.5/2.0）。"""
        defaults = [0.5, 1.0, 1.5, 2.0]
        raw = self._prefs.get('speed_presets')
        if not isinstance(raw, (list, tuple)) or len(raw) != 4:
            return list(defaults)
        out = []
        for i, v in enumerate(raw):
            try:
                f = round(float(v), 1)
            except (TypeError, ValueError):
                f = defaults[i]
            out.append(max(SPEED_MIN, min(SPEED_MAX, f)))
        return out

    def _speed_preset(self, index: int):
        presets = self.speed_presets_pref()
        if not (1 <= index <= len(presets)):
            return
        v = presets[index - 1]
        if self._apply_speed(v, announce=False):
            self._say(f"播放速度 {v:.1f}×（预设 {index}）")

    def _seek_relative(self, delta: float):
        """← / →：以当前播放头为基准前进/后退固定秒数。"""
        eng = self.engine
        if not (eng and eng.alive and self.video_path):
            self._say("请先打开视频再跳转")
            return
        try:
            base = float(self._last_pos)
        except (TypeError, ValueError):
            base = 0.0
        duration = float(getattr(self.timeline, 'duration', 0.0) or 0.0)
        target = base + float(delta)
        target = max(0.0, target)
        if duration > 0:
            target = min(duration, target)
        if abs(target - base) < 1e-6:
            self._say("已经到视频开头/结尾")
            return
        self._jump_to(target)
        direction = '后退' if delta < 0 else '前进'
        self._say(f"{direction} {abs(delta):.0f} 秒")

    def _frame_seconds(self):
        eng = self.engine
        try:
            fps = float(getattr(eng, 'fps', 0) or getattr(eng, 'vf_fps', 0) or 0)
        except (TypeError, ValueError):
            fps = 0.0
        if fps <= 0:
            fps = FALLBACK_FPS
        return 1.0 / fps, fps

    def _time_edit_row(self):
        """返回 [ / ]、; / ' 微调 SRT 时间时应编辑的行。

        当前看起来正在播放/循环的那一行优先于表格选中行，避免播放自动跨行后
        快捷键仍落到旧的蓝色选中行。帧级临时区间不经过本函数。
        """
        d = self.timeline.draft
        if d is not None:
            try:
                i = int(d.get('i', -1))
            except (TypeError, ValueError):
                i = -1
            if 0 <= i < len(self.entries):
                return i
        ha = getattr(self.timeline, 'hold_active', None)
        if isinstance(ha, int) and 0 <= ha < len(self.entries):
            return ha
        if self.loop_on:
            i = getattr(self, '_loop_line', -1)
            if isinstance(i, int) and 0 <= i < len(self.entries):
                return i
        active = getattr(self.timeline, 'active', -1)
        if isinstance(active, int) and 0 <= active < len(self.entries):
            return active
        try:
            sel = sorted(int(x) for x in self.tree.selection())
        except (TypeError, ValueError, tk.TclError):
            sel = []
        if len(sel) == 1 and 0 <= sel[0] < len(self.entries):
            return sel[0]
        return None

    def _nudge_a(self, direction: int):
        """; / '：帧级区间激活时调区间 A；否则调普通 SRT 草稿 A。"""
        eng = self.engine
        if not (eng and eng.alive and self.video_path):
            self._say("请先打开视频再调 A 点")
            return False
        if self.interval_mode:
            iv = self._active_interval()
            if iv is None:
                self._say("先建或在波形上点一个激活区间")
                return False
            i, idx, a, b = iv
            e = self.entries[i]
            frame, _fps = self._frame_seconds()
            new_a = a + direction * frame
            new_a = max(float(e['start']), min(b - frame, new_a))
            if abs(new_a - a) < 1e-4:
                self._say("区间 A 点已到边界")
                return False
            self._entry_intervals(i)[idx]['a'] = round(new_a, 3)
            self._interval_active_row = i
            self._sync_interval_edit()
            self._save_frame_intervals()
            self._say(f"区间 {idx + 1} A：{_fmt(new_a)}（{'后退' if direction < 0 else '前进'} 1 帧）")
            return True

        d = self.timeline.draft
        i = self._time_edit_row()
        if i is None or not (0 <= i < len(self.entries)):
            self._say("没有可编辑的字幕行")
            return False
        if str(i) not in self.tree.selection():
            self._quiet_select = True
            self.tree.selection_set(str(i))
            self.tree.focus(str(i))
            self.win.after(80, self._clear_quiet_select)
        self.timeline.select(i)

        cur_start = d['start'] if (d is not None and d['i'] == i) else self.entries[i]['start']
        frame, fps = self._frame_seconds()
        new_start = cur_start + direction * frame
        if not self.timeline.edit_edge(i, 'start', new_start):
            self._say("A 点已到边界，不能再移动")
            return False
        self._on_draft_changed(i, 'start')
        d2 = self.timeline.draft
        actual = d2['start'] if (d2 is not None and d2['i'] == i) else new_start
        self._say(f"A 草稿 {_fmt(actual)}（{'后退' if direction < 0 else '前进'} 1 帧 / {fps:.2f}fps）")
        return True

    def _nudge_b(self, direction: int):
        """[ / ]：B 草稿点按视频帧率往 A（退）或往 B（进）移动一帧。"""
        eng = self.engine
        if not (eng and eng.alive and self.video_path):
            self._say("请先打开视频再调 B 点")
            return
        if self.interval_mode:
            self._nudge_active_interval(direction)
            return
        d = self.timeline.draft
        i = self._time_edit_row()
        if i is None or not (0 <= i < len(self.entries)):
            self._say("没有可编辑的字幕行")
            return
        if str(i) not in self.tree.selection():
            self._quiet_select = True
            self.tree.selection_set(str(i))
            self.tree.focus(str(i))
            self.win.after(80, self._clear_quiet_select)
        self.timeline.select(i)

        e = self.entries[i]
        cur_end = d['end'] if (d is not None and d['i'] == i) else e['end']
        frame, fps = self._frame_seconds()
        new_end = cur_end + direction * frame
        duration = float(getattr(self.timeline, 'duration', 0.0) or 0.0)
        if duration > 0:
            new_end = min(duration, max(0.0, new_end))
        if not self.timeline.edit_edge(i, 'end', new_end):
            self._say("B 点已到边界，不能再移动")
            return
        self._on_draft_changed(i, 'end')
        d2 = self.timeline.draft
        actual = d2['end'] if (d2 is not None and d2['i'] == i) else new_end
        self._say(f"B 草稿 {_fmt(actual)}（{'后退' if direction < 0 else '前进'} 1 帧 / {fps:.2f}fps）")

    def check_key(self, aid, spec):
        """检查一个新键能不能给这个动作用；返回 (ok, 说明)"""
        err = validate_spec(spec)
        if err:
            return False, err
        msg = self.keymap.conflict(aid, spec)
        if msg:
            return False, msg
        return True, ''

    def set_key(self, aid, spec):
        ok, msg = self.check_key(aid, spec)
        if not ok:
            return False, msg
        self.keymap.set(aid, spec)
        self._prefs['keymap'] = self.keymap.to_dict()
        self._persist_prefs({'keymap': self._prefs['keymap']})
        self._bind_custom_keys()
        if self.engine is not None and getattr(self.engine, 'alive', False):
            self.engine.set_forwarded(self._mpv_forwarded())
        elog.log(f"快捷键: {aid} -> {spec}")
        if self.keymap.is_canvas_only(aid):
            self._say(f"快捷键已改为 {display_spec(spec)}（仅波形画布有焦点时生效）")
        else:
            self._say(f"快捷键已改为 {display_spec(spec)}")
        return True, ''

    def reset_key(self, aid):
        self.keymap.reset(aid)
        self._prefs['keymap'] = self.keymap.to_dict()
        self._persist_prefs({'keymap': self._prefs['keymap']})
        self._bind_custom_keys()
        if self.engine is not None and getattr(self.engine, 'alive', False):
            self.engine.set_forwarded(self._mpv_forwarded())
        elog.log(f"快捷键: {aid} 恢复默认")
        self._say(f"「{self.keymap.label(aid)}」已恢复默认键 {self.keymap.display(aid)}")

    def reset_all_keys(self):
        self.keymap.reset_all()
        self._prefs['keymap'] = self.keymap.to_dict()
        self._persist_prefs({'keymap': self._prefs['keymap']})
        self._bind_custom_keys()
        if self.engine is not None and getattr(self.engine, 'alive', False):
            self.engine.set_forwarded(self._mpv_forwarded())
        elog.log("快捷键: 全部恢复默认")
        self._say("播放类快捷键已全部恢复默认")

    def _dialog_alive(self, dlg) -> bool:
        try:
            return dlg is not None and dlg.win.winfo_exists()
        except (AttributeError, tk.TclError):
            return False

    def _restore_dialog(self, dlg):
        """设置 / 帮助最小化后再次打开：还原同一个窗口，不再新开一个"""
        try:
            dlg.win.deiconify()
            dlg.win.lift()
            dlg.win.grab_set()
            dlg.win.focus_set()
        except tk.TclError:
            pass

    def _clear_dialog_ref(self, event, dlg, attr):
        if event.widget is dlg.win and getattr(self, attr, None) is dlg:
            setattr(self, attr, None)

    def show_settings(self, page: str = ''):
        elog.log("打开设置")
        if self._dialog_alive(getattr(self, '_settings_dlg', None)):
            self._restore_dialog(self._settings_dlg)
            if page:
                try:
                    self._settings_dlg.show_page(page)
                except Exception:
                    pass
            return
        from ui.editor.settings_dialog import SettingsDialog
        try:
            dlg = SettingsDialog(self)
        except Exception:
            elog.log("打开设置失败: " + traceback.format_exc())
            raise
        self._settings_dlg = dlg
        try:
            dlg.win.update_idletasks()
            elog.log(
                "设置窗口已创建 visible={} geometry={}".format(
                    dlg.win.winfo_viewable(), dlg.win.geometry()))
        except Exception:
            pass
        if page:
            try:
                dlg.show_page(page)
            except Exception:
                pass
        dlg.win.bind('<Destroy>', lambda e, d=dlg: self._clear_dialog_ref(e, d, '_settings_dlg'), add='+')

    def _web_ai_text_for_current(self):
        rows = sorted(int(x) for x in self.tree.selection())
        if not rows:
            row = self._primary_row()
            if row < 0:
                row = self._line_at(self._last_pos)
            if 0 <= row < len(self.entries):
                rows = [row]
        return self._lookup_content(rows)

    def _sync_web_ai_text(self, text=None):
        """字幕播放/选择换行时，已打开的网页 AI 窗口跟着更新原文。"""
        dlg = getattr(self, '_web_ai_window', None)
        if dlg is None or not getattr(dlg, 'alive', False):
            return
        text = str(text if text is not None else self._web_ai_text_for_current() or '').strip()
        if not text or text == getattr(self, '_web_ai_last_text', None):
            return
        self._web_ai_last_text = text
        elog.log(f'[WebAI] 当前字幕变化，更新原文 len={len(text)}')
        try:
            dlg.set_text(text, focus=False)
        except Exception as exc:
            elog.log(f'[WebAI] 更新原文失败: {exc!r}')

    def open_web_ai(self, text=None, provider=None, allow_empty=False):
        if getattr(self, '_webai_tab_busy', False):
            return
        self._webai_tab_busy = True
        try:
            return self._open_web_ai_impl(text, provider, allow_empty)
        finally:
            self._webai_tab_busy = False

    def _open_web_ai_impl(self, text=None, provider=None, allow_empty=False):
        """Open/fill the 网页 AI tab: manual login, fill only, never auto-send."""
        text = str(text if text is not None else self._web_ai_text_for_current() or '').strip()
        if not text and not allow_empty:
            self._say('没有可填入网页 AI 的字幕原文')
            return
        self._ensure_webai_tab()
        self._show_lookup_dock_tab('webai')
        dlg = getattr(self, '_web_ai_window', None)
        self._web_ai_last_text = text
        if dlg is not None and getattr(dlg, 'alive', False):
            if provider:
                try:
                    dlg.switch_provider(provider)
                except Exception:
                    pass
            dlg.show(text)
            self._focus_editor_after_lookup()
            return
        # A previous embedded page was cleared/closed; rebuild only its host.
        if dlg is not None:
            if (self.webai_panel_host is not None
                    and self.webai_panel_host.winfo_exists()):
                try:
                    self.webai_panel_host.destroy()
                except tk.TclError:
                    pass
            self.webai_panel_host = None
            self._ensure_webai_tab()
            self._show_lookup_dock_tab('webai')
        try:
            from ui.editor.deepseek_web import WebAIWindow
            self._web_ai_window = WebAIWindow(
                self.win, text, provider=provider,
                settings_callback=lambda: self.show_settings('AI'),
                container=self.webai_panel_host,
                focus_callback=self._focus_editor_after_lookup)
            elog.log(f'[WebAI] 打开标签 provider={provider or "last"} text_len={len(text)}')
            self._focus_editor_after_lookup()
        except Exception as exc:
            elog.log(f'[WebAI] 打开失败: {exc!r}')
            messagebox.showerror('网页 AI', f'打开失败：\n{exc}', parent=self.win)

    def _on_lookup_window_activated(self, event=None):
        """查词窗口从标题栏/系统激活时，把键盘焦点交给 WebView 页面。"""
        if event is not None and getattr(event, 'widget', None) is not self._embedded_dlg:
            return
        # 波形点击后不允许查词助手立刻把键盘抢回去。
        if time.time() < getattr(self, '_lookup_focus_guard_until', 0.0):
            elog.log('[查词焦点] 波形点击保护中，跳过自动恢复 WebView 焦点')
            return
        # focus_web() 会再次触发 Activate/FocusIn，必须防自激重入。
        if getattr(self, '_lookup_web_restoring', False):
            return
        # 已有排队任务时不重复取消/重建，避免同一激活事件反复排队。
        if getattr(self, '_lookup_web_focus_job', None) is not None:
            return
        try:
            elog.log('[查词焦点] 查词窗口激活，准备恢复 WebView 键盘焦点')
        except Exception:
            pass
        job = getattr(self, '_lookup_web_focus_job', None)
        if job is not None:
            try:
                self.win.after_cancel(job)
            except tk.TclError:
                pass
        try:
            self._lookup_web_focus_job = self.win.after(
                30, self._restore_lookup_web_focus)
        except tk.TclError:
            self._lookup_web_focus_job = None

    def _restore_lookup_web_focus(self):
        self._lookup_web_focus_job = None
        if time.time() < getattr(self, '_lookup_focus_guard_until', 0.0):
            elog.log('[查词焦点] 波形点击保护中，跳过待执行的 WebView 焦点恢复')
            return
        if getattr(self, '_lookup_web_restoring', False):
            return
        web = getattr(self, '_embedded_web', None)
        dlg = getattr(self, '_embedded_dlg', None)
        if web is None or dlg is None:
            try:
                elog.log('[查词焦点] 恢复失败：WebView/窗口不存在')
            except Exception:
                pass
            return
        try:
            if not dlg.winfo_exists():
                return
            self._lookup_web_restoring = True
            ok = bool(web.focus_web())
            try:
                focus = repr(dlg.focus_get())
            except Exception:
                focus = '?'
            elog.log(f'[查词焦点] focus_web={ok} tk_focus={focus}')
        except Exception as exc:
            try:
                elog.log(f'[查词焦点] focus_web 异常: {exc!r}')
            except Exception:
                pass
        finally:
            # focus_web() 可能延迟触发窗口 Activate；冷却 3 秒再允许下一次自动恢复。
            self._lookup_focus_guard_until = max(
                getattr(self, '_lookup_focus_guard_until', 0.0),
                time.time() + 3.0)
            try:
                self.win.after(800, lambda: setattr(self, '_lookup_web_restoring', False))
            except tk.TclError:
                self._lookup_web_restoring = False

    def _take_focus_from_timeline(self, event=None):
        """点击波形后把键盘焦点交还编辑器；必要时才强抢，避免每次点击卡顿。"""
        job = getattr(self, '_lookup_web_focus_job', None)
        if job is not None:
            try:
                self.win.after_cancel(job)
            except tk.TclError:
                pass
            self._lookup_web_focus_job = None
            try:
                elog.log('[焦点交接] 已取消待执行的查词 WebView 焦点恢复')
            except Exception:
                pass
        # 点击波形后短时间内由编辑器接收键盘；避免查词助手立刻把焦点抢回去。
        self._lookup_focus_guard_until = time.time() + 5.0
        try:
            before_widget = self.win.focus_get()
            before = repr(before_widget)
        except Exception:
            before_widget = None
            before = '?'
        need_force = before_widget is None
        try:
            if before_widget is not None:
                need_force = before_widget.winfo_toplevel() is not self.win
        except Exception:
            need_force = True
        try:
            if need_force:
                self.win.focus_force()
            self.timeline.canvas.focus_set()
            # Tk focus_set() 只改 Tk 内部焦点；WebView2 是原生子窗口，
            # 必须同时把 Win32 焦点移到波形 Canvas，否则按键仍可能送到 WebView。
            native_before = native_after = 0
            try:
                user32 = ctypes.windll.user32
                native_before = int(user32.GetFocus() or 0)
                user32.SetFocus(int(self.timeline.canvas.winfo_id()))
                native_after = int(user32.GetFocus() or 0)
            except Exception as exc:
                try:
                    elog.log(f'[焦点交接] Win32 SetFocus 失败: {exc!r}')
                except Exception:
                    pass
            try:
                after = repr(self.win.focus_get())
            except Exception:
                after = '?'
            try:
                elog.log(f"[焦点交接] 波形点击 before={before} "
                         f"force={need_force} native={native_before}->{native_after} "
                         f"after={after}")
            except Exception:
                pass
        except tk.TclError as exc:
            try:
                elog.log(f"[焦点交接] 波形点击失败: {exc!r}")
            except Exception:
                pass

    def _on_lookup_tab_shortcut(self, event=None):
        """焦点在编辑器时也能切换查词页面的词典/AI 标签。"""
        web = getattr(self, '_embedded_web', None)
        dlg = getattr(self, '_embedded_dlg', None)
        host = getattr(self, '_embedded_server', None)
        try:
            focus = repr(self.win.focus_displayof())
        except Exception:
            focus = '?'
        try:
            widget = repr(getattr(event, 'widget', None))
            keysym = str(getattr(event, 'keysym', '') or '')
            elog.log(f"[查词标签] Tk收到 keysym={keysym!r} widget={widget} "
                     f"focus={focus} web={web is not None} dlg={dlg is not None} "
                     f"page_ready={getattr(host, 'page_ready', None)}")
        except Exception:
            pass
        if web is None:
            try:
                elog.log('[查词标签] Tk收到但 _embedded_web 为空，跳过')
            except Exception:
                pass
            return None
        try:
            web.execute_script(
                "(function(){if(typeof aiSetTab!=='function')return false;"
                "aiSetTab(aiActive?'dict':'ai');return true;})()")
            try:
                elog.log('[查词标签] 已发送 aiSetTab 切换脚本')
            except Exception:
                pass
        except Exception as exc:
            try:
                elog.log(f'[查词标签] execute_script 失败: {exc!r}')
            except Exception:
                pass
            return None
        return 'break'

    def _release_mpv_for_asr(self):
        """GPU 整片识别前关闭 MPV，释放视频解码显存。"""
        eng = self.engine
        if not (eng is not None and getattr(eng, 'alive', False)):
            return None
        try:
            raw = eng.get_position()
            pos = raw[0] if isinstance(raw, (tuple, list)) and raw else raw
            pos = float(pos)
        except Exception:
            pos = float(getattr(self, '_last_pos', 0.0) or 0.0)
        self._stop_f6_audio()
        self._cancel_preview()
        self._cancel_gap()
        try:
            eng.shutdown()
        except Exception:
            pass
        self.engine = None
        self._sub_loaded_for = None
        self._pending_open = None
        self._audio_only = False
        return pos

    def _restore_mpv_after_asr(self, pos):
        """GPU 识别结束后重新打开 MPV，并恢复到原位置。"""
        if not self.video_path:
            return
        self._ensure_engine()
        eng = self.engine
        if not (eng is not None and getattr(eng, 'alive', False)):
            return
        self.engine.file_loaded = False
        self._sub_loaded_for = None
        try:
            eng.command("set_property", "sub-auto", "no")
            start_at = float(pos or 0.0)
            loaded_at = self._load_video_at(eng, self.video_path, start_at)
            self._pending_open = {'seek': start_at, 'loaded_at': loaded_at}
            elog.log(f'[ASR] 恢复播放器 seek={start_at:.3f}')
        except Exception as exc:
            elog.log(f'[ASR] 恢复播放器失败: {exc!r}')

    @staticmethod
    def _asr_backend_label(backend):
        value = str(backend or '').strip()
        low = value.lower()
        if 'vulkan' in low:
            return 'GPU（Vulkan）'
        if 'cuda' in low:
            return 'GPU（CUDA）'
        if low in ('cpu', 'cpu0') or 'cpu' in low:
            return 'CPU'
        return value or '未知后端'

    @staticmethod
    def _asr_has_gpu():
        try:
            from core import cohere_asr
            devices = cohere_asr.backend_devices()
            if any(str(getattr(d, 'device_type', '') or '').lower() == 'gpu'
                   for d in devices):
                return True
        except Exception:
            pass
        # 某些 AMD/Intel Vulkan 设备在模型创建前不会出现在 backends() 里，
        # 再用 Windows 显示适配器判断，避免把可用核显误判成无 GPU。
        try:
            proc = subprocess.run(
                ['wmic', 'path', 'win32_VideoController', 'get', 'name'],
                capture_output=True, text=True, encoding='utf-8',
                errors='replace', timeout=4,
                creationflags=0x08000000)
            for line in (proc.stdout or '').splitlines():
                name = line.strip().lower()
                if not name or name == 'name':
                    continue
                if 'microsoft basic' in name or 'remote display' in name:
                    continue
                if 'virtual' in name or 'vmware' in name or 'hyper-v' in name:
                    continue
                return True
        except Exception:
            pass
        return False

    @staticmethod
    def _asr_vram_warning(model_path, backend):
        """按 transcribe.cpp 可见设备动态提示显存/CPU 回退风险。"""
        if str(backend or '').lower() == 'cpu':
            return ''
        try:
            size_gb = Path(str(model_path)).stat().st_size / (1024 ** 3)
        except Exception:
            return ''
        need_gb = size_gb + 0.6
        if size_gb >= 2.0:
            advice = '建议换 Q6_K / Q5_K_M / Q4_K_M'
        elif size_gb >= 1.6:
            advice = '建议换 Q5_K_M / Q4_K_M'
        else:
            advice = '建议换更小的量化模型'
        devices = []
        try:
            from core import cohere_asr
            devices = cohere_asr.backend_devices()
        except Exception:
            devices = []
        gpus = [d for d in devices
                if str(getattr(d, 'device_type', '') or '').lower() in ('gpu', 'igpu')]
        if devices and not gpus:
            return (f'未检测到可用 GPU，模型约 {size_gb:.1f} GB，'
                    f'将使用 CPU 识别，速度会明显变慢。'
                    f'{advice} 或使用 GPU 机器。')
        total_mb = 0
        free_mb = 0
        for dev in gpus:
            try:
                total_mb = max(total_mb, float(getattr(dev, 'memory_total', 0) or 0) / (1024 ** 2))
                free_mb = max(free_mb, float(getattr(dev, 'memory_free', 0) or 0) / (1024 ** 2))
            except (TypeError, ValueError):
                pass
        if total_mb <= 0:
            # 设备枚举失败时保留 nvidia-smi 兜底。
            try:
                proc = subprocess.run(
                    ['nvidia-smi', '--query-gpu=memory.total',
                     '--format=csv,noheader,nounits'],
                    capture_output=True, text=True, timeout=3,
                    creationflags=0x08000000)
                if proc.returncode == 0 and proc.stdout.strip():
                    total_mb = float(proc.stdout.splitlines()[0].strip())
            except Exception:
                total_mb = 0
        if total_mb > 0 and need_gb * 1024 > total_mb:
            return (f'模型约 {size_gb:.1f} GB，GPU 显存约 '
                    f'{total_mb / 1024:.1f} GB，可能回退 CPU。'
                    f'{advice}。')
        if free_mb > 0 and need_gb * 1024 > free_mb:
            return (f'模型约 {size_gb:.1f} GB，当前空闲显存约 '
                    f'{free_mb / 1024:.1f} GB；识别前会关闭播放器释放显存，'
                    f'仍不足时自动回退 CPU。')
        if total_mb <= 0 and size_gb > 3.5:
            return (f'模型约 {size_gb:.1f} GB，未识别到明确 GPU 显存，'
                    f'可能回退 CPU；建议换更小的量化模型。')
        return ''

    @staticmethod
    def _asr_elapsed_text(seconds):
        try:
            value = max(0.0, float(seconds))
        except (TypeError, ValueError):
            value = 0.0
        if value < 60:
            return f'{value:.1f} 秒'
        return f'{value / 60:.1f} 分钟'

    def open_subtitle_ai(self):
        """打开非模态 AI 校对窗口；不阻塞编辑器。"""
        if not self.entries:
            messagebox.showwarning('AI 校对', '当前字幕表为空。', parent=self.win)
            return
        dlg = getattr(self, '_subtitle_ai_dialog', None)
        try:
            if dlg is not None and dlg.win.winfo_exists():
                dlg.win.deiconify()
                dlg.win.lift()
                dlg.win.focus_force()
                return
        except tk.TclError:
            pass
        selected = [int(x) for x in self.tree.selection() if str(x).isdigit()]
        indices = list(range(len(self.entries)))
        from ui.editor.subtitle_ai_dialog import SubtitleAiDialog
        self._subtitle_ai_dialog = SubtitleAiDialog(
            self, indices, selected_indices=selected,
            on_apply=self._apply_subtitle_ai_changes,
            on_locate=self._locate_subtitle_ai_row,
            on_translate=lambda: self.open_subtitle_translate(selected_only=False))

    def open_subtitle_translate(self, selected_only=True):
        """打开非模态 AI 整篇翻译窗口。"""
        if not self.entries:
            messagebox.showwarning('AI 翻译', '当前字幕表为空。', parent=self.win)
            return
        dlg = getattr(self, '_subtitle_translate_dialog', None)
        try:
            if dlg is not None and dlg.win.winfo_exists():
                dlg.win.deiconify()
                dlg.win.lift()
                dlg.win.focus_force()
                return
        except tk.TclError:
            pass
        all_indices = list(range(len(self.entries)))
        selected = ([int(x) for x in self.tree.selection() if str(x).isdigit()]
                    if selected_only else [])
        from ui.editor.subtitle_translate_dialog import SubtitleTranslateDialog
        self._subtitle_translate_dialog = SubtitleTranslateDialog(
            self, all_indices, selected, on_apply=self._apply_subtitle_translate_changes,
            on_locate=self._locate_subtitle_ai_row)

    def _apply_subtitle_translate_changes(self, changes):
        if not changes:
            return
        self._end_cell_edit(commit=True)
        snap = self._snapshot()
        applied = []
        for idx, start, end, primary, secondary in changes:
            if not (0 <= idx < len(self.entries)):
                continue
            cur = self.entries[idx]
            try:
                if abs(float(cur.get('start', 0)) - float(start)) > 0.001 or \
                        abs(float(cur.get('end', 0)) - float(end)) > 0.001:
                    continue
            except (TypeError, ValueError):
                continue
            cur['text'] = primary if not secondary else primary + '\n' + secondary
            applied.append(idx)
        if not applied:
            self._say('AI 翻译：字幕行已变化，未应用；请重新打开窗口')
            return
        self._push_undo('AI 整篇翻译', snap=snap)
        self._after_structure_change(applied[0])
        self._say(f'AI 翻译：已应用 {len(applied)} 行译文（Ctrl+Z 可撤销）')

    def _locate_subtitle_ai_row(self, idx):
        """从 AI 校对/翻译窗口定位到实际字幕行并跳到句首。"""
        try:
            idx = int(idx)
        except (TypeError, ValueError):
            return
        if not (0 <= idx < len(self.entries)):
            return
        try:
            self._end_cell_edit(commit=True)
        except Exception:
            pass
        self._quiet_select = True
        try:
            self.tree.selection_set(str(idx))
            self.tree.focus(str(idx))
            self.tree.see(str(idx))
            self.timeline.select(idx)
            self.win.after(80, self._clear_quiet_select)
        except tk.TclError:
            pass
        start = float(self.entries[idx]['start'])
        end = float(self.entries[idx]['end'])
        try:
            self.timeline.ensure_range_visible(start, end)
        except tk.TclError:
            pass
        self._jump_to(start)
        self._say(f'AI 校对：已定位第 {idx + 1} 行，{_fmt(start)}')

    def _apply_subtitle_ai_changes(self, changes):
        if not changes:
            return
        self._end_cell_edit(commit=True)
        snap = self._snapshot()
        applied = []
        for idx, start, end, primary, secondary in changes:
            if not (0 <= idx < len(self.entries)):
                continue
            cur = self.entries[idx]
            try:
                if abs(float(cur.get('start', 0)) - float(start)) > 0.001 or \
                        abs(float(cur.get('end', 0)) - float(end)) > 0.001:
                    continue
            except (TypeError, ValueError):
                continue
            applied.append(idx)
            cur['text'] = primary if not secondary else primary + '\n' + secondary
        if not applied:
            self._say('AI 校对：字幕行已变化，未应用；请重新打开窗口')
            return
        self._push_undo('AI 校对', snap=snap)
        self._after_structure_change(applied[0])
        self._say(f'AI 校对：已应用 {len(applied)} 行（Ctrl+Z 可撤销）')
        if len(applied) != len(changes):
            self._say(f'AI 校对：{len(changes) - len(applied)} 行因字幕变化被跳过')

    # ---------- 硬字幕 OCR（可选外部组件） ----------
    @staticmethod
    def _hardsub_ocr_region_valid(values):
        try:
            x, y, w, h = (float(v) for v in list(values)[:4])
        except (TypeError, ValueError):
            return None
        if not all(math.isfinite(v) for v in (x, y, w, h)):
            return None
        x = max(0.0, min(95.0, x))
        y = max(0.0, min(95.0, y))
        w = max(1.0, min(100.0 - x, w))
        h = max(1.0, min(100.0 - y, h))
        return (x, y, w, h)

    def _hardsub_ocr_video_key(self):
        if not self.video_path:
            return '__default__'
        try:
            return str(Path(self.video_path).resolve())
        except OSError:
            return str(self.video_path)

    def _hardsub_ocr_saved_regions(self):
        raw = self.get_pref('hardsub_ocr_regions', {})
        return dict(raw) if isinstance(raw, dict) else {}

    def _hardsub_ocr_initial_region(self):
        regions = self._hardsub_ocr_saved_regions()
        saved = self._hardsub_ocr_region_valid(regions.get(self._hardsub_ocr_video_key()))
        if saved:
            return saved
        try:
            x, y, w, h, _blur = self._subtitle_mask_geometry()
            return self._hardsub_ocr_region_valid((x, y, w, h))
        except Exception:
            return None

    def _save_hardsub_ocr_region(self, region):
        region = self._hardsub_ocr_region_valid(region)
        if not region:
            return
        regions = self._hardsub_ocr_saved_regions()
        regions[self._hardsub_ocr_video_key()] = [round(v, 2) for v in region]
        self.set_prefs({'hardsub_ocr_regions': regions})

    def _say_hardsub_unavailable(self, status):
        self._say(
            f'硬字幕 OCR 不可用：缺少 {status.missing_text()}'
            '；请在 设置 → 硬字幕 OCR 中检查组件和模型')
        elog.log(f'[硬字幕OCR] component_missing={status.missing_text()} dir={status.directory}')

    def _focus_mpv_for_hardsub_ocr(self):
        """把 mpv 窗口带到前台，确保框选时 Enter/点击先送到 mpv。"""
        if os.name != 'nt':
            return False
        if getattr(self.engine, 'embedded', False):
            # Embedded mpv owns an output-only child window; host-side mouse
            # forwarding and key forwarding handle the selection instead.
            return False
        hwnd = self._engine_hwnd()
        if not self._win_ok(hwnd):
            return False
        try:
            u = ctypes.windll.user32
            u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            u.BringWindowToTop.argtypes = [ctypes.c_void_p]
            u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
            u.SetFocus.argtypes = [ctypes.c_void_p]
            u.ShowWindow(ctypes.c_void_p(int(hwnd)), 9)
            u.BringWindowToTop(ctypes.c_void_p(int(hwnd)))
            u.SetForegroundWindow(ctypes.c_void_p(int(hwnd)))
            u.SetFocus(ctypes.c_void_p(int(hwnd)))
            u.GetForegroundWindow.restype = ctypes.c_void_p
            foreground = u.GetForegroundWindow()
            return bool(foreground) and int(foreground) == int(hwnd)
        except Exception as exc:
            elog.log(f'[硬字幕OCR] focus_error={exc!r}')
            return False

    def start_hardsub_ocr(self):
        """工具 → 硬字幕 OCR：在 MPV 中框选区域，不经过对话框。"""
        if self._hardsub_ocr_job is not None:
            self._say('硬字幕 OCR 正在进行')
            return
        if self._hardsub_ocr_selecting:
            self._say('请在 MPV 画面完成 OCR 区域框选')
            return
        if self._asr_job is not None:
            self._say('语音识别正在进行')
            return
        if not self.video_path:
            self._say('请先打开视频文件')
            return
        if self.entries:
            self._say('当前字幕表已有内容；硬字幕 OCR 只支持空字幕表')
            return
        if getattr(self, '_audio_only', False):
            self._say('硬字幕 OCR 需要先显示播放器画面（按 P 显示播放器）')
            return
        eng = self.engine
        if not (eng is not None and getattr(eng, 'alive', False)):
            self._say('播放器未启动，无法框选 OCR 区域')
            return
        status = hardsub_ocr.component_status()
        if not status.ready:
            self._say_hardsub_unavailable(status)
            return
        region = self._hardsub_ocr_initial_region()
        if not region:
            self._say('无法取得 OCR 区域，请检查遮挡区域设置')
            return
        # 遮挡框选与 OCR 框选互斥：先结束遮挡框选并清掉它的 OSD 框，
        # 否则画面上会同时出现两个选区框，且指针只转发给其中一个导致另一个卡住。
        if getattr(self, '_subtitle_mask_selecting', False):
            self._cancel_subtitle_mask_selection()
        self._hardsub_ocr_selecting = True
        self._reset_region_cursor()

        def begin_selection():
            if self._closed or not self._hardsub_ocr_selecting:
                return
            current = self.engine
            if not (current is not None and getattr(current, 'alive', False)):
                self._hardsub_ocr_selecting = False
                self._say('播放器未启动，无法框选 OCR 区域')
                return
            # 菜单关闭后 Tk 往往仍占着焦点；等菜单收完再把 mpv 带到前台，
            # 这样首次按 Enter 就会送到 Lua 选区脚本，而不是被编辑器吃掉。
            focused = self._focus_mpv_for_hardsub_ocr()
            try:
                current.command(
                    'script-message', 'vsa-ocr-region-start',
                    f'{region[0]:.2f}', f'{region[1]:.2f}',
                    f'{region[2]:.2f}', f'{region[3]:.2f}')
            except Exception as exc:
                self._hardsub_ocr_selecting = False
                self._say(f'无法进入 OCR 框选模式：{exc}')
                return
            if not focused:
                self._say('硬字幕 OCR：拖动边缘/角调整，Enter 开始识别，Esc 取消')
            else:
                # 个别菜单实现会在命令返回后再把焦点还给编辑器，补一次聚焦。
                try:
                    self.win.after(180, self._focus_mpv_for_hardsub_ocr)
                except tk.TclError:
                    pass
            elog.log(
                f'[硬字幕OCR] select_start region={region} focused={focused}')

        try:
            self.win.after(120, begin_selection)
        except tk.TclError:
            begin_selection()

    def _on_hardsub_ocr_region_cancelled(self):
        if not self._hardsub_ocr_selecting:
            return
        self._hardsub_ocr_selecting = False
        self._reset_region_cursor()
        elog.log('[硬字幕OCR] select_cancel')

    def _store_hardsub_ocr_region(self, args):
        if not self._hardsub_ocr_selecting:
            return
        try:
            values = [float(x) for x in list(args)[1:5]]
        except (TypeError, ValueError, IndexError):
            self._hardsub_ocr_selecting = False
            self._say('硬字幕 OCR 区域数据无效')
            return
        region = self._hardsub_ocr_region_valid(values)
        if not region:
            self._hardsub_ocr_selecting = False
            self._say('硬字幕 OCR 区域无效')
            return
        self._hardsub_ocr_selecting = False
        self._reset_region_cursor()
        self._save_hardsub_ocr_region(region)
        elog.log(f'[硬字幕OCR] select_done region={region}')
        self._begin_hardsub_ocr(region)

    def _begin_hardsub_ocr(self, region):
        if self._hardsub_ocr_job is not None:
            self._say('硬字幕 OCR 正在进行')
            return
        if self._asr_job is not None:
            self._say('语音识别正在进行')
            return
        if self.entries:
            self._say('字幕表已有内容，已取消硬字幕 OCR')
            return
        status = hardsub_ocr.component_status()
        if not status.ready:
            self._say_hardsub_unavailable(status)
            return
        try:
            crop = hardsub_ocr.crop_from_region(region)
            video = str(Path(self.video_path).resolve())
            cmd = hardsub_ocr.build_command(video, crop, status.directory)
            retry_cmd = hardsub_ocr.build_command(
                video, crop, status.directory, no_overlap=True)
        except Exception as exc:
            self._say(f'硬字幕 OCR 启动失败：{exc}')
            elog.log(f'[硬字幕OCR] prepare_error={exc!r}')
            return
        resume_pos = self._release_mpv_for_asr()
        stop_event = threading.Event()
        job = {
            'event': stop_event,
            'proc': None,
            'resume_pos': resume_pos,
            'video': video,
            'crop': crop,
            'component_dir': status.directory,
            'cmd': cmd,
            'retry_cmd': retry_cmd,
            'opened_at': time.monotonic(),
            'cancel_requested': False,
            'retrying': False,
            'progress': self._new_hardsub_ocr_progress(),
        }
        self._hardsub_ocr_job = job
        self._hardsub_ocr_status(job, '硬字幕 OCR：准备中 · 00:00:00')
        elog.log(
            f'[硬字幕OCR] crop 上={crop[0]} 下={crop[1]} '
            f'左={crop[2]} 右={crop[3]}')
        elog.log(f'[硬字幕OCR] start crop={crop} component={status.directory} '
                 f'cmd={cmd}')
        try:
            self._hardsub_ocr_tick_after = self.win.after(
                300, lambda j=job: self._hardsub_ocr_tick(j))
        except tk.TclError:
            self._hardsub_ocr_tick_after = None
        threading.Thread(
            target=self._run_hardsub_ocr, args=(job,),
            name='vsa-hardsub-ocr', daemon=True).start()

    @staticmethod
    def _new_hardsub_ocr_progress(phase='preflight'):
        return {
            'phase': phase,
            'extract_pct': 0,
            'ocr_count': 0,
            'frames': 0,
            'extract_done': False,
            'ocr_started': False,
            'finalizing': False,
        }

    def _hardsub_ocr_phase_text(self, line):
        text = (line or '').strip()
        if '[预检]' in text:
            return '硬字幕 OCR：正在预检 OCR 模型…'
        if '[兼容]' in text:
            return '硬字幕 OCR：正在转换不兼容的视频编码…'
        if '[裁剪]' in text:
            return ''
        if '[1/2]' in text:
            return '硬字幕 OCR：提取字幕帧并识别中…'
        if '[2/2]' in text:
            return '硬字幕 OCR：OCR 识别中…'
        if '[开始]' in text:
            return '硬字幕 OCR：OCR 识别中…'
        if '[完成] OCR 字幕已生成' in text:
            return '硬字幕 OCR：正在整理字幕…'
        if text.startswith('[错误]'):
            return text[:160]
        return ''

    def _hardsub_ocr_status(self, job, text):
        """只写右侧任务区；左侧状态栏不重复 OCR 进度。"""
        if self._closed or self._hardsub_ocr_job is not job:
            return
        try:
            self._set_task_status(text, self.cancel_hardsub_ocr)
        except Exception:
            pass

    @staticmethod
    def _should_retry_hardsub_ocr(attempt, error, retry_cmd):
        return (
            int(attempt or 0) == 1
            and 'VideoSubFinder 执行失败' in (error or '')
            and bool(retry_cmd)
        )

    @staticmethod
    def _hardsub_ocr_clock(seconds):
        try:
            value = max(0, int(float(seconds)))
        except (TypeError, ValueError):
            value = 0
        hours, remainder = divmod(value, 3600)
        minutes, secs = divmod(remainder, 60)
        return f'{hours:02d}:{minutes:02d}:{secs:02d}'

    def _hardsub_ocr_progress_text(self, job):
        try:
            elapsed = max(
                0.0, time.monotonic() - float(job.get('opened_at') or time.monotonic()))
        except (TypeError, ValueError):
            elapsed = 0.0
        clock = self._hardsub_ocr_clock(elapsed)
        prog = job.get('progress') or {}
        if prog.get('finalizing'):
            return f'硬字幕 OCR：正在整理字幕 · {clock}'
        if prog.get('extract_done'):
            if prog.get('frames'):
                ocr_part = f"{prog.get('ocr_count', 0)}/{prog['frames']} 帧"
            else:
                ocr_part = f"已识别 {prog.get('ocr_count', 0)} 条"
            # 并行模式下 OCR 在抽帧结束前就已经启动，不能因为还没看到 [2/2]
            # 就显示“提取完成”；只要已有 OCR 进度，就明确显示识别仍在进行。
            ocr_running = bool(
                prog.get('ocr_started') or prog.get('ocr_count', 0))
            label = 'OCR 识别中' if ocr_running else '提取完成'
            return f'硬字幕 OCR：{label} · {ocr_part} · {clock}'
        phase = str(prog.get('phase') or 'preflight')
        if phase == 'retry':
            return f'硬字幕 OCR：提取崩溃，改用串行重试 · {clock}'
        if phase == 'compat':
            return f'硬字幕 OCR：AV1 转码中 · {clock}'
        if phase == 'compat_done':
            return f'硬字幕 OCR：AV1 转码完成 · {clock}'
        if phase == 'extract':
            return (f"硬字幕 OCR：提取 {prog.get('extract_pct', 0)}% · "
                    f"已识别 {prog.get('ocr_count', 0)} 条 · {clock}")
        return f'硬字幕 OCR：预检模型 · {clock}'

    def _hardsub_ocr_tick(self, job):
        if self._closed or self._hardsub_ocr_job is not job:
            self._hardsub_ocr_tick_after = None
            return
        self._hardsub_ocr_status(
            job, self._hardsub_ocr_progress_text(job))
        try:
            self._hardsub_ocr_tick_after = self.win.after(
                500, lambda j=job: self._hardsub_ocr_tick(j))
        except tk.TclError:
            self._hardsub_ocr_tick_after = None

    def _cancel_hardsub_ocr_tick(self):
        after_id = self._hardsub_ocr_tick_after
        self._hardsub_ocr_tick_after = None
        if after_id is not None:
            try:
                self.win.after_cancel(after_id)
            except tk.TclError:
                pass

    def _run_hardsub_ocr(self, job):
        import datetime as _datetime

        error = ''
        cancelled = False
        final_srt = None
        cues = []
        rc = None
        attempts = 0
        started = job.get('opened_at') or time.monotonic()
        log_path = runtime_paths.log_path('hardsub_ocr.log')
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            logf = log_path.open('a', encoding='utf-8', errors='replace')
        except OSError:
            logf = None

        def write_log(text):
            if logf is None:
                return
            try:
                logf.write(text)
                logf.flush()
            except OSError:
                pass

        def parse_line(textline, prog):
            if not isinstance(prog, dict):
                return
            stripped = textline.strip()
            if '[预检]' in stripped:
                prog['phase'] = 'preflight'
            if '[1/2]' in stripped:
                prog['phase'] = 'extract'
            m = re.search(r'Progress:\s*(\d+)%', textline)
            if m:
                prog['phase'] = 'extract'
                prog['extract_pct'] = int(m.group(1))
            if stripped.startswith('Frame:'):
                prog['frames'] += 1
            if stripped == 'FINISH':
                prog['extract_done'] = True
            if (stripped.startswith('[2/2]')
                    or stripped.startswith('[并行]')
                    or stripped.startswith('[开始]')):
                prog['ocr_started'] = True
            if '[兼容]' in stripped:
                if '完成' in stripped:
                    prog['phase'] = 'compat_done'
                else:
                    prog['phase'] = 'compat'
            if (stripped.startswith('[并行]')
                    and not stripped.startswith('[并行] 等待')
                    and re.match(r'^\[并行\]\s+\d', stripped)):
                prog['ocr_count'] += 1
            m_serial = re.match(
                r'^\[(\d+)/(\d+)\]\s+\d{2}:\d{2}:\d{2},\d{3}', stripped)
            if m_serial:
                index = int(m_serial.group(1))
                total = int(m_serial.group(2))
                prog['ocr_count'] = index
                prog['frames'] = max(prog.get('frames', 0), total)
            m_done = re.match(r'^\[完成\]\s+(\d+)\s+条字幕', stripped)
            if m_done:
                prog['ocr_count'] = int(m_done.group(1))
            if (stripped.startswith('[命名]')
                    or stripped.startswith('[清理]')
                    or stripped.startswith('[近似重复]')
                    or stripped.startswith('[制作信息]')):
                prog['finalizing'] = True

        try:
            if logf:
                write_log(
                    f'\n===== {_datetime.datetime.now().isoformat(timespec="seconds")} '
                    f'start =====\n')
                write_log(' '.join(str(x) for x in job.get('cmd') or []) + '\n')
            if job['event'].is_set():
                cancelled = True
                raise RuntimeError('已取消')

            while True:
                attempts += 1
                if attempts == 1:
                    cmd = list(job.get('cmd') or [])
                    prog = job.get('progress')
                else:
                    cmd = list(job.get('retry_cmd') or job.get('cmd') or [])
                    job['retrying'] = True
                    job['progress'] = self._new_hardsub_ocr_progress('retry')
                    prog = job['progress']
                    write_log(
                        '\n----- VideoSubFinder 崩溃，自动切换串行模式重试 -----\n')
                    write_log(' '.join(str(x) for x in cmd) + '\n')
                    if job['event'].is_set():
                        cancelled = True
                        break
                    # 等一下，确保上一次崩溃的 VSF/OCR 子进程和显卡资源已经回收。
                    time.sleep(1.0)
                    if job['event'].is_set():
                        cancelled = True
                        break
                if not cmd:
                    error = '外部 OCR 命令为空'
                    break

                proc = subprocess.Popen(
                    cmd, cwd=str(job['component_dir']),
                    env=hardsub_ocr.launch_env(),
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding='utf-8', errors='replace', bufsize=1,
                    creationflags=(0x08000000 if os.name == 'nt' else 0))
                job['proc'] = proc
                attempt_lines = []
                for line in proc.stdout:
                    textline = line.rstrip('\r\n')
                    attempt_lines.append(textline)
                    if logf:
                        write_log(line)
                    if job['event'].is_set():
                        hardsub_ocr.terminate_process_tree(proc)
                        break
                    parse_line(textline, prog)
                rc = proc.wait()
                job['proc'] = None
                if job['event'].is_set():
                    cancelled = True
                    break

                if rc != 0:
                    err_lines = [
                        x.strip() for x in attempt_lines
                        if x.strip().startswith('[错误]')
                    ]
                    attempt_error = (
                        err_lines[-1] if err_lines
                        else f'外部 OCR 进程退出码 {rc}')
                    if '没有检测到字幕帧' in attempt_error:
                        attempt_error = (
                            '未检测到硬字幕；请确认画面和区域，'
                            '或改用 工具 → 语音识别')
                    if self._should_retry_hardsub_ocr(
                            attempts, attempt_error, job.get('retry_cmd')):
                        write_log(
                            '[硬字幕OCR] 并行提取崩溃，准备改为串行重试\n')
                        error = ''
                        continue
                    error = (
                        f'串行重试仍失败：{attempt_error}'
                        if attempts > 1 else attempt_error)
                    break

                final_srt = hardsub_ocr.final_srt_from_log(
                    '\n'.join(attempt_lines))
                if final_srt is None or not final_srt.is_file():
                    try:
                        candidates = [
                            p for p in Path(job['video']).parent.glob(
                                Path(job['video']).stem + '*.srt')
                            if p.is_file()
                            and p.stat().st_mtime >= started - 2
                        ]
                        if candidates:
                            final_srt = max(
                                candidates, key=lambda p: p.stat().st_mtime)
                    except OSError:
                        pass
                if final_srt is None or not final_srt.is_file():
                    error = 'OCR 完成但没有生成 SRT'
                    break
                cues, _enc, _nl = srt_io.read_srt(str(final_srt))
                if not cues:
                    error = 'OCR 生成的 SRT 没有字幕条目'
                    break
                error = ''
                break
        except Exception as exc:
            error = f'{type(exc).__name__}: {exc}'
        finally:
            job['proc'] = None
            if logf:
                try:
                    if error:
                        logf.write(f'[硬字幕OCR错误] {error}\n')
                    logf.write(
                        f'===== {_datetime.datetime.now().isoformat(timespec="seconds")} '
                        f'end rc={rc} cancelled={cancelled} attempts={attempts} =====\n')
                    logf.close()
                except OSError:
                    pass
            result = {
                'ok': bool(not cancelled and not error and cues),
                'cancelled': cancelled,
                'error': error,
                'cues': cues,
                'srt_path': str(final_srt) if final_srt else '',
                'returncode': rc,
                'attempts': attempts,
                'elapsed': time.monotonic() - started,
            }
            if not self._closed:
                try:
                    self.win.after(
                        0, lambda j=job, r=result: self._finish_hardsub_ocr(j, r))
                except tk.TclError:
                    pass

    def _show_hardsub_ocr_result_dialog(self, result, cue_count):
        """OCR 完成后常驻弹窗；用户主动关闭，避免用时在状态栏里自动消失。"""
        if self._closed:
            return
        hms = self._hardsub_ocr_clock(float(result.get('elapsed') or 0.0))
        attempts = int(result.get('attempts') or 1)
        srt_path = str(result.get('srt_path') or '')
        srt_name = Path(srt_path).name if srt_path else ''
        try:
            existing = self._hardsub_ocr_result_dialog
            if existing is not None:
                try:
                    if existing.winfo_exists():
                        existing.deiconify()
                        existing.lift()
                        existing.focus_force()
                        return
                except tk.TclError:
                    pass
                self._hardsub_ocr_result_dialog = None

            dlg = tk.Toplevel(self.win)
            dlg.title('硬字幕 OCR 完成')
            dlg.withdraw()
            dlg.resizable(False, False)
            set_window_icon(dlg)

            bg = '#FFFFFF'
            outer = tk.Frame(dlg, bg=bg, padx=22, pady=18)
            outer.pack(fill=tk.BOTH, expand=True)

            if attempts > 1:
                tk.Label(
                    outer, text='并行提取发生崩溃，已自动改用串行模式重试成功',
                    bg=bg, anchor='w', fg='#666666', wraplength=420,
                    justify='left', font=('Microsoft YaHei UI', 10)).pack(
                        anchor='w', pady=(0, 10))

            body = tk.Frame(outer, bg=bg)
            body.pack(fill=tk.X)
            tk.Label(
                body, text=f'已导入 {int(cue_count)} 条字幕', bg=bg,
                anchor='w', font=('Microsoft YaHei UI', 10)).pack(anchor='w')
            tk.Label(
                body, text=f'总用时：{hms}', bg=bg, anchor='w',
                font=('Microsoft YaHei UI', 10)).pack(
                    anchor='w', pady=(6, 0))
            if srt_name:
                tk.Label(
                    body, text=f'字幕文件：{srt_name}（视频同目录）', bg=bg,
                    anchor='w', fg='#555555', wraplength=420,
                    justify='left', font=('Microsoft YaHei UI', 9)).pack(
                        anchor='w', pady=(8, 0))

            def close_dialog():
                try:
                    dlg.grab_release()
                except Exception:
                    pass
                try:
                    dlg.destroy()
                except Exception:
                    pass
                self._hardsub_ocr_result_dialog = None
                try:
                    if not self._closed:
                        self.win.lift()
                        self.win.focus_force()
                except Exception:
                    pass

            dlg.protocol('WM_DELETE_WINDOW', close_dialog)
            dlg.bind('<Return>', lambda _event: close_dialog())
            dlg.bind('<Escape>', lambda _event: close_dialog())

            dlg.update_idletasks()
            w = max(440, dlg.winfo_reqwidth())
            h = dlg.winfo_reqheight()
            parent_w = max(1, self.win.winfo_width())
            parent_h = max(1, self.win.winfo_height())
            x = self.win.winfo_rootx() + max(0, (parent_w - w) // 2)
            y = self.win.winfo_rooty() + max(0, (parent_h - h) // 2)
            try:
                sw = self.win.winfo_screenwidth()
                sh = self.win.winfo_screenheight()
                x = max(0, min(x, sw - w))
                y = max(0, min(y, sh - h))
            except Exception:
                pass
            dlg.geometry(f'{w}x{h}+{x}+{y}')
            dlg.transient(self.win)
            dlg.deiconify()
            dlg.lift()
            dlg.focus_force()
            try:
                dlg.grab_set()
            except Exception:
                pass
            self._hardsub_ocr_result_dialog = dlg
        except Exception as exc:
            elog.log(f'[硬字幕OCR] result_dialog_error={exc!r}')
            try:
                messagebox.showinfo(
                    '硬字幕 OCR 完成',
                    f'已导入 {int(cue_count)} 条字幕\n总用时：{hms}',
                    parent=self.win)
            except Exception:
                pass

    def _finish_hardsub_ocr(self, job, result):
        if self._hardsub_ocr_job is not job:
            return
        self._cancel_hardsub_ocr_tick()
        self._hardsub_ocr_job = None
        if self._closed:
            return
        if job.get('resume_pos') is not None:
            try:
                self._restore_mpv_after_asr(job.get('resume_pos'))
            except Exception:
                pass
        if not result.get('ok'):
            if result.get('cancelled'):
                try:
                    self._set_task_status('硬字幕 OCR 已取消', None)
                    self._schedule_task_status_clear(6000)
                except Exception:
                    pass
                elog.log('[硬字幕OCR] cancelled')
            else:
                err = str(result.get('error') or '未知错误')
                self._say(f'硬字幕 OCR 失败：{err}（详情见 hardsub_ocr.log）')
                try:
                    self._set_task_status('硬字幕 OCR 失败', None)
                    self._schedule_task_status_clear(10000)
                except Exception:
                    pass
                elog.log(f'[硬字幕OCR] failed error={err!r} '
                         f'rc={result.get("returncode")} '
                         f'attempts={result.get("attempts")}')
            return
        if self.entries:
            self._say('OCR 已完成，但字幕表已有内容，未导入')
            try:
                self._set_task_status('硬字幕 OCR 完成（未导入）', None)
                self._schedule_task_status_clear(10000)
            except Exception:
                pass
            elog.log('[硬字幕OCR] skipped import: subtitle table non-empty')
            return
        cues = result.get('cues') or []
        if not self._apply_transcribed_cues(cues):
            try:
                self._set_task_status('硬字幕 OCR 完成但未导入', None)
                self._schedule_task_status_clear(8000)
            except Exception:
                pass
            return
        srt_path = str(result.get('srt_path') or '')
        elapsed = float(result.get('elapsed') or 0.0)
        hms = self._hardsub_ocr_clock(elapsed)
        attempts = int(result.get('attempts') or 1)
        try:
            self._clear_task_status()
        except Exception:
            pass
        self._show_hardsub_ocr_result_dialog(result, len(self.entries))
        elog.log(f'[硬字幕OCR] done cues={len(cues)} '
                 f'srt={srt_path} elapsed={elapsed:.1f} '
                 f'hms={hms} attempts={attempts}')

    def cancel_hardsub_ocr(self):
        job = self._hardsub_ocr_job
        if job is not None:
            job['cancel_requested'] = True
            job['event'].set()
            self._cancel_hardsub_ocr_tick()
            hardsub_ocr.terminate_process_tree(job.get('proc'))
            try:
                self._set_task_status('硬字幕 OCR：正在取消…', None)
            except Exception:
                pass
            return
        if self._hardsub_ocr_selecting:
            self._cancel_hardsub_ocr_selection()

    def _cancel_hardsub_ocr_selection(self):
        """结束 OCR 框选并清掉 OSD 框（进入遮挡框选等场景时调用）。"""
        if not getattr(self, '_hardsub_ocr_selecting', False):
            return
        eng = self.engine
        if eng is not None and getattr(eng, 'alive', False):
            try:
                eng.command('script-message', 'vsa-ocr-region-cancel')
            except Exception:
                pass
        self._on_hardsub_ocr_region_cancelled()

    def transcribe_current_video(self):
        """工具 → 语音识别：仅对空字幕表，用当前视频生成字幕。"""
        opened_at = time.monotonic()
        if self._asr_job is not None:
            self._say('语音识别正在进行')
            return
        if self._hardsub_ocr_job is not None:
            self._say('硬字幕 OCR 正在进行')
            return
        if self._hardsub_ocr_selecting:
            self._say('请先完成或取消硬字幕 OCR 框选')
            return
        if not self.video_path:
            messagebox.showwarning('语音识别', '请先打开视频或音频文件。',
                                   parent=self.win)
            return
        if self.entries:
            messagebox.showwarning(
                '语音识别',
                '当前字幕表已有内容。\n'
                '整片识别目前只支持空字幕表，请先新建或清空字幕表。',
                parent=self.win)
            return
        try:
            from core import cohere_asr
            model = cohere_asr.configured_model()
            if not model or not cohere_asr.is_gguf_model(model):
                messagebox.showwarning(
                    '语音识别',
                    '整片识别需要 Cohere 的 *.gguf 模型。\n'
                    '请到 设置 → AI → 语音识别 → 本地模型 选择 GGUF 模型。',
                    parent=self.win)
                return
            path, error = cohere_asr.resolve_model()
            if path is None:
                messagebox.showwarning('语音识别', error or '本地模型不可用。',
                                       parent=self.win)
                return
        except Exception as exc:
            messagebox.showerror('语音识别', f'本地引擎不可用：\n{exc}',
                                 parent=self.win)
            return
        try:
            language = str(asr._config().get('language', '') or '')
        except Exception:
            language = ''
        try:
            backend = cohere_asr.backend_preference()
        except Exception:
            backend = 'cpu'
        gpu_available = self._asr_has_gpu()
        gpu_mode = str(backend).lower() != 'cpu'
        run_backend = backend
        duration = float(getattr(self.timeline, 'duration', 0.0) or 0.0)
        stop_event = threading.Event()
        video_path = str(self.video_path)
        warning = self._asr_vram_warning(path, backend)
        try:
            import platform
            import psutil
            mem = psutil.virtual_memory()
            elog.log(
                f'[ASR] 环境平台={platform.platform()} cpu={psutil.cpu_count()} '
                f'ram={mem.total / (1024 ** 3):.1f}GB/{mem.available / (1024 ** 3):.1f}GB可用 '
                f'backend_pref={backend!r} gpu_available={gpu_available} '
                f'run_backend={run_backend!r} model={path} '
                f'model_mb={Path(path).stat().st_size / (1024 ** 2):.1f}')
        except Exception as exc:
            elog.log(f'[ASR] 环境记录失败: {exc!r}')
        if warning:
            elog.log(f'[ASR] 显存提示: {warning}')
        dlg = AsrProgressDialog(
            self.win, duration=duration, language=language,
            gpu_mode=gpu_mode, warning=warning, close_player=True)
        elog.log(f'[ASR] 打开合并确认/进度窗口 duration={duration:.1f} language={language!r}')

        def progress(done, total, phase):
            try:
                self.win.after(0, lambda: dlg.update_progress(done, total, phase))
            except tk.TclError:
                pass

        def work():
            from core import cohere_srt
            result = cohere_srt.transcribe_to_cues(
                video_path, language=language,
                progress=progress, should_stop=stop_event.is_set,
                backend=run_backend)
            try:
                self.win.after(0, lambda: self._finish_transcribe_current(result))
            except tk.TclError:
                pass

        def start_work():
            run_started_at = time.monotonic()
            resume_pos = self._release_mpv_for_asr()
            elog.log(f'[ASR] 识别前统一释放播放器 resume={resume_pos}')
            elog.log(f'[ASR] 开始识别 backend_pref={backend} run_backend={run_backend} '
                     f'gpu={gpu_mode} target={video_path}')
            self._asr_job = {'event': stop_event, 'dialog': dlg,
                             'resume_pos': resume_pos,
                             'opened_at': opened_at,
                             'run_started_at': run_started_at,
                             'backend_pref': backend}
            threading.Thread(target=work, name='vsa-cohere-srt',
                             daemon=True).start()

        dlg.set_cancel_callback(stop_event.set)
        dlg.set_start_callback(start_work)

    def _finish_transcribe_current(self, result):
        job = self._asr_job
        self._asr_job = None
        dialog = job.get('dialog') if job else None
        if getattr(self, '_closed', False):
            if dialog:
                try:
                    dialog.close()
                except Exception:
                    pass
            return
        restore_started = time.monotonic()
        if job and job.get('resume_pos') is not None:
            self._restore_mpv_after_asr(job.get('resume_pos'))
        restore_s = time.monotonic() - restore_started
        now = time.monotonic()
        try:
            total_elapsed = now - float((job or {}).get('opened_at', now))
            run_elapsed = now - float((job or {}).get('run_started_at', now))
        except (TypeError, ValueError):
            total_elapsed = run_elapsed = 0.0
        backend_value = (result or {}).get('backend') if isinstance(result, dict) else ''
        backend_label = self._asr_backend_label(backend_value)
        timing = (result or {}).get('timing') if isinstance(result, dict) else {}
        if not isinstance(timing, dict):
            timing = {}
        load_s = float(timing.get('load_s', 0.0) or 0.0)
        extract_s = float(timing.get('extract_s', 0.0) or 0.0)
        infer_s = float(timing.get('infer_s', 0.0) or 0.0)
        segment_s = float(timing.get('segment_s', 0.0) or 0.0)
        whisper_s = float(timing.get('whisper_s', 0.0) or 0.0)
        whisper_part = (f' / 补漏 {self._asr_elapsed_text(whisper_s)}'
                        if whisper_s > 0.05 else '')
        elapsed_text = (f'总用时 {self._asr_elapsed_text(total_elapsed)}'
                        f'（模型 {self._asr_elapsed_text(load_s)}'
                        f' / 提取 {self._asr_elapsed_text(extract_s)}'
                        f' / 识别 {self._asr_elapsed_text(infer_s)}'
                        f' / 整理 {self._asr_elapsed_text(segment_s)}'
                        f'{whisper_part}'
                        f' / 恢复 {self._asr_elapsed_text(restore_s)}）')
        if not result:
            if dialog:
                dialog.close()
            messagebox.showerror('语音识别', '识别没有返回结果。', parent=self.win)
            return
        if result.get('cancelled'):
            if dialog:
                dialog.close()
            self._say(f'语音识别已取消 · {elapsed_text}')
            return
        if not result.get('ok'):
            if dialog:
                dialog.close()
            messagebox.showerror('语音识别',
                                 result.get('error') or '识别失败。',
                                 parent=self.win)
            self._say(f'语音识别失败 · {elapsed_text}')
            return
        cues = result.get('cues') or []
        if not cues:
            if dialog:
                dialog.close()
            messagebox.showwarning('语音识别', '没有识别到可用字幕。',
                                   parent=self.win)
            return
        self._apply_transcribed_cues(cues)
        if dialog:
            dialog.show_result(
                f'识别完成：{len(cues)} 条 · {backend_label}',
                elapsed_text)
        elog.log(f'[ASR] 完成 backend={backend_value or "?"} '
                 f'total={total_elapsed:.1f}s run={run_elapsed:.1f}s '
                 f'model={load_s:.1f}s extract={extract_s:.1f}s '
                 f'infer={infer_s:.1f}s segment={segment_s:.1f}s '
                 f'whisper={whisper_s:.1f}s restore={restore_s:.1f}s '
                 f'refined={int((result or {}).get("whisper_refined", 0) or 0)} '
                 f'removed={int((result or {}).get("whisper_removed", 0) or 0)} '
                 f'cues={len(cues)}')
        self._say(f'语音识别完成：{len(cues)} 条 · {backend_label} · {elapsed_text}')

    def _apply_transcribed_cues(self, cues, replace=False):
        """把 cues 写入空字幕表。

        replace 参数预留给以后“覆盖已有字幕表”；当前入口固定传 False。
        不做撤销，但必须清空旧撤销栈，避免 Ctrl+Z 回到旧状态。
        """
        if self.entries and not replace:
            messagebox.showwarning('语音识别', '字幕表已有内容，已取消导入。',
                                   parent=self.win)
            return False
        entries = []
        for cue in cues:
            try:
                start = float(cue['start'])
                end = float(cue['end'])
                text = str(cue.get('text', '') or '').strip()
            except (KeyError, TypeError, ValueError):
                continue
            if text and end > start:
                entries.append({'start': round(start, 3),
                                'end': round(end, 3), 'text': text})
        if not entries:
            messagebox.showwarning('语音识别', '没有可导入的字幕条目。',
                                   parent=self.win)
            return False
        self._stop_f6_audio()
        self._cancel_preview()
        self._cancel_gap()
        self._cancel_once_clear()
        self._clear_loop()
        self.timeline.clear_draft()
        self.entries[:] = entries
        self._invalidate_stats_language()
        self._clear_history()
        self._update_undo_buttons()
        self.timeline.data_changed()
        self.timeline.select(-1)
        self.timeline.hold_active = None
        self.timeline.hold_playhead = None
        self.timeline.request_redraw()
        self.dirty = True
        self._update_title()
        self._refill_tree()
        self._attach_frame_intervals()
        self._attach_bookmarks()
        self._reload_sub_in_mpv()
        return True

    def _send_web_ai_app(self, _event=None, force_web=False):
        """Ctrl+Enter：AI 标签激活且有内容时发 API AI，否则发网页 AI。"""
        # 同一次按键可能经 Tk 绑定和页面 JS 转发两条路径到达，300ms 内只处理一次。
        _now = time.monotonic()
        if _now - getattr(self, '_web_ai_last_send_ts', 0.0) < 0.3:
            return 'break'
        self._web_ai_last_send_ts = _now
        # 回车打开查词助手后 200ms 的“焦点还给编辑器”定时器若尚未触发，
        # 会在 Ctrl+Enter 之后把刚抬起的网页 AI 压下去，这里先取消。
        _job = getattr(self, '_lookup_focus_job', None)
        if _job is not None:
            try:
                self.win.after_cancel(_job)
            except tk.TclError:
                pass
            self._lookup_focus_job = None
        _wjob = getattr(self, '_lookup_web_focus_job', None)
        if _wjob is not None:
            try:
                self.win.after_cancel(_wjob)
            except tk.TclError:
                pass
            self._lookup_web_focus_job = None
        # 本次按键期间也不要让查词助手抢焦点。
        self._lookup_focus_guard_until = time.time() + 5.0
        if not force_web:
            web = getattr(self, '_embedded_web', None)
            dlg = getattr(self, '_embedded_dlg', None)
            visible = False
            try:
                visible = bool(
                    dlg is not None and dlg.winfo_exists()
                    and self._lookup_dock_active_tab() == 'lookup'
                )
            except tk.TclError:
                visible = False
            elog.log(f'[WebAI] Ctrl+Enter 路由: lookup_active={visible} web={web is not None}')
            if web is not None and visible:
                def work():
                    claimed = False
                    try:
                        raw = web.execute_script(
                            'window.__vsaSendApiIfReady ? '
                            'window.__vsaSendApiIfReady() : false',
                            timeout=3.0)
                        value = raw
                        for _ in range(3):
                            if isinstance(value, str):
                                value = json.loads(value)
                            else:
                                break
                        claimed = bool(value)
                    except Exception as exc:
                        elog.log(f'[WebAI] API AI 路由失败: {exc!r}')
                    if claimed:
                        elog.log('[WebAI] Ctrl+Enter -> API AI')
                    else:
                        self.win.after(0, self._send_web_ai_now)
                threading.Thread(target=work, daemon=True).start()
                return 'break'
        self._send_web_ai_now()
        return 'break'

    def _send_web_ai_now(self):
        dlg = getattr(self, '_web_ai_window', None)
        if dlg is None or not getattr(dlg, 'alive', False):
            self._say('请先打开网页 AI 标签')
            return
        try:
            self._show_lookup_dock_tab('webai')
            dlg.send_external()
            elog.log('[WebAI] Ctrl+Enter -> 网页 AI')
        except Exception as exc:
            elog.log(f'[WebAI] 网页 AI 发送失败: {exc!r}')

    # 兼容旧调用名    # 兼容旧调用名
    def open_deepseek_web(self, text=None):
        self.open_web_ai(text, provider='deepseek')

    def open_kimi_web(self, text=None):
        self.open_web_ai(text, provider='kimi')

    def _open_editor_tool(self, kind: str):
        """编辑器工具入口：复用主程序独立窗口，不嵌入编辑器。"""
        attr = {'audio': '_tool_audio', 'subtitle': '_tool_subtitle',
                'merge': '_tool_merge'}.get(kind)
        if not attr:
            return
        wrapper = getattr(self, attr, None)
        if wrapper is not None:
            win = getattr(wrapper, 'dialog', None)
            try:
                if win is not None and win.winfo_exists():
                    win.deiconify()
                    win.lift()
                    win.focus_force()
                    return
            except tk.TclError:
                pass
            setattr(self, attr, None)
        try:
            if kind == 'audio':
                from ui.dialogs.video_to_audio_dialog import VideoToAudioDialog
                wrapper = VideoToAudioDialog(self.win)
            elif kind == 'subtitle':
                from ui.dialogs.subtitle_tools_dialog import SubtitleToolsDialog
                wrapper = SubtitleToolsDialog(self.win)
            else:
                from ui.dialogs.integrated_merge_dialog import IntegratedMergeDialog
                wrapper = IntegratedMergeDialog(self.win)
            setattr(self, attr, wrapper)
            win = wrapper.dialog
            win.bind('<Destroy>', lambda e, k=kind, w=win: self._clear_editor_tool(k) if e.widget is w else None, add='+')
            elog.log(f"打开编辑器工具: {kind}")
        except Exception as exc:
            import traceback
            messagebox.showerror("工具", f"打开工具失败：\n{exc}\n\n{traceback.format_exc()}",
                                 parent=self.win)

    def _clear_editor_tool(self, kind: str):
        attr = {'audio': '_tool_audio', 'subtitle': '_tool_subtitle',
                'merge': '_tool_merge'}.get(kind)
        if attr:
            setattr(self, attr, None)

    def _close_editor_tools(self):
        for attr in ('_tool_audio', '_tool_subtitle', '_tool_merge'):
            wrapper = getattr(self, attr, None)
            win = getattr(wrapper, 'dialog', None) if wrapper is not None else None
            if win is not None:
                try:
                    if win.winfo_exists():
                        win.destroy()
                except tk.TclError:
                    pass
            setattr(self, attr, None)

    def show_help(self):
        elog.log("打开帮助")
        if self._dialog_alive(getattr(self, '_help_dlg', None)):
            self._restore_dialog(self._help_dlg)
            return
        from ui.editor.settings_dialog import HelpDialog
        dlg = HelpDialog(self)
        self._help_dlg = dlg
        dlg.win.bind('<Destroy>', lambda e, d=dlg: self._clear_dialog_ref(e, d, '_help_dlg'), add='+')

    # ---------- 草稿：波形上拖动 / Ctrl+左键设 A、Ctrl+右键设 B，只改草稿，按 G 才提交 ----------
    def _draft_text(self, i: int) -> str:
        d = self.timeline.draft
        return f"#{i + 1} 草稿 {_fmt(d['start'])} → {_fmt(d['end'])}（按 G 提交，Esc 放弃）"

    def snap_edges_pref(self) -> bool:
        """定 A / B 时是否吸附相邻字幕的边界（设置 → 编辑，默认开）"""
        return bool(self._prefs.get('snap_edges', True))

    def _mark_row(self) -> int:
        """定 A / B 的目标行：表格选中的行优先；没选中就用播放头所在行；都没有返回 -1"""
        sel = self._primary_row()
        if 0 <= sel < len(self.entries):
            return sel
        return self._line_at(self._last_pos)

    def _snap_edge(self, t: float, row: int, part: str):
        """边界吸附：A('start') 吸到别的字幕的结尾，B('end') 吸到别的字幕的开头，取阈值内最近的一条。
        阈值按像素换算（SNAP_PX / pps，最少 SNAP_MIN_SEC 秒）。返回 (时间, 吸附到的行号或 None)"""
        if not self.snap_edges_pref():
            return t, None
        a, b = self.timeline._current_range(row)
        thr = max(SNAP_MIN_SEC, SNAP_PX / max(1e-6, self.timeline.pps))
        best, best_d = None, thr
        for i, e in enumerate(self.entries):
            if i == row:
                continue
            edge = e['end'] if part == 'start' else e['start']
            if part == 'start' and edge >= b:
                continue                                     # A 必须留在 B 之前
            if part == 'end' and edge <= a:
                continue                                     # B 必须留在 A 之后
            d = abs(edge - t)
            if d <= best_d:
                best, best_d = (i, edge), d
        if best is None:
            return t, None
        return best[1], best[0]

    def _snap_time(self, t: float, row: int, part: str) -> float:
        """TimelineView 手动拖 A / B 线时调用：和 Ctrl+点击 用同一套吸附规则"""
        return self._snap_edge(t, row, part)[0]

    def set_interval_mode(self, on: bool):
        self.interval_mode = bool(on)
        self.set_pref('frame_interval_mode', self.interval_mode)
        try:
            if getattr(self, '_interval_var', None) is not None:
                self._interval_var.set(self.interval_mode)
        except tk.TclError:
            pass
        self._interval_pending = None
        self.timeline.interval_pending = None
        self._sync_interval_edit()
        if self.interval_mode:
            self._say("帧级循环：Ctrl+左/右键定 A/B；激活区间时 Ctrl+左/右键直接重定 A/B；Ctrl+Shift+左键新建区间；不写 SRT")
        else:
            self._say("帧级循环已关闭；Ctrl+左右键恢复为 SRT 草稿 A/B")

    def _toggle_frame_loop_key(self, event=None):
        """L：只开关帧级循环，不影响字幕行循环和播放头。"""
        if self._row_selection_shortcut_blocked():
            return None
        try:
            state = int(getattr(event, 'state', 0) or 0)
        except (TypeError, ValueError):
            state = 0
        if state & 0x0004:                    # 只排除 Ctrl；Windows 下 M 可能带 Alt 位
            return None
        self.set_interval_mode(not self.interval_mode)
        return 'break'

    def _snap_frame(self, t: float):
        frame, _fps = self._frame_seconds()
        return round(float(t) / frame) * frame, frame

    def _mark_interval(self, i: int, part: str, t: float):
        """帧级临时区间模式：Ctrl+左=A、Ctrl+右=B 并立即加入；完全不碰 SRT 草稿。"""
        if not (0 <= i < len(self.entries)):
            return
        e = self.entries[i]
        block_a, block_b = float(e['start']), float(e['end'])
        snapped, frame = self._snap_frame(t)
        if part == 'start':
            a = min(max(snapped, block_a), max(block_a, block_b - frame))
            self._interval_pending = {'i': i, 'a': round(a, 3)}
            self.timeline.interval_pending = {'i': i, 'a': round(a, 3)}
            self.timeline.select(i)
            self.timeline.request_redraw()
            self._say(f"区间 A={_fmt(a)}；Ctrl+右键定 B（块内 {block_a:.3f}~{block_b:.3f}）")
            return
        pend = self._interval_pending
        if not pend or pend.get('i') != i:
            self._say("先 Ctrl+左键定这个区间的 A")
            return
        a = float(pend['a'])
        b = max(snapped, a + frame)
        b = min(b, block_b)
        if b <= a + 1e-6:
            self._say("B 必须比 A 晚至少 1 帧")
            return
        ivs = self.entries[i].setdefault('_frame_intervals', [])
        if len(ivs) >= FRAME_INTERVAL_MAX_PER_BLOCK:
            self._say(f"这个字幕块最多保存 {FRAME_INTERVAL_MAX_PER_BLOCK} 个区间")
            return
        ivs.append({'a': round(a, 3), 'b': round(b, 3)})
        self.entries[i]['_fi_active'] = len(ivs) - 1
        self._interval_active_row = i
        self._interval_pending = None
        self.timeline.interval_pending = None
        self.timeline.select(i)
        self._sync_interval_edit()
        self._save_frame_intervals()
        self._say(f"已加区间 {len(ivs)}：{_fmt(a)} → {_fmt(b)}（S/D 播它，F5 播整句视频，F6 播整句音频）")

    def _mark_ab(self, part: str, t: float):
        """Ctrl+左键 / Ctrl+右键：把当前行的 A / B 定到点击处（只改草稿，G 提交 / Esc 放弃）"""
        elog.log(f"定 {'A' if part == 'start' else 'B'} 点 t={t:.3f}")
        i = self._mark_row()
        if i < 0:
            self._say("定 A / B 需要先选一行：在字幕表里选中，或让播放头停在字幕块内")
            return
        if not self._end_cell_edit(commit=True):
            return                                           # 单元格里时间写错了：先处理输入框
        if self.interval_mode:
            if part == 'new_start':
                # Ctrl+Shift+左键：强制开始一个新区间（即使当前已有激活区间）
                self._mark_interval(i, 'start', t)
                return
            if part == 'start':
                iv = self._active_interval(i)
                if iv is not None:
                    # 已有激活区间：Ctrl+左键和 Ctrl+右键一样，直接重定 A，不用先管 B
                    if not self._on_interval_drag(i, 'fi_start', t):
                        self._say("A 点已到边界，不能再移动")
                    else:
                        self._on_interval_drag_done(i, 'fi_start')
                    return
                self._mark_interval(i, 'start', t)
                return
            # Ctrl+右键：有 pending A 时给新区间定 B；没有 pending A 时直接重定激活区间的 B
            pend = self._interval_pending
            iv = self._active_interval(i)
            if (pend is None or pend.get('i') != i) and iv is not None:
                if not self._on_interval_drag(i, 'fi_end', t):
                    self._say("B 点已到边界，不能再移动")
                else:
                    self._on_interval_drag_done(i, 'fi_end')
                return
            self._mark_interval(i, part, t)
            return
        self._drop_draft_if_other_row(i)
        # 不要 _cancel_once_clear()：S/D 停在 B 点时的 hold_active / hold_playhead 是黄色底色的来源。
        # 清掉它之后播放头停在 B（开区间）上，底色就会消失；改草稿不改播放位置，保持 hold 即可。
        self._end_paused = False
        snapped, sn_row = self._snap_edge(t, i, part)
        self.timeline.edit_edge(i, part, snapped)
        if not self.timeline.draft:
            self._say(f"#{i + 1} 的 {'A' if part == 'start' else 'B'} 已经是 {_fmt(snapped)}，没有变化")
            return
        a, b = self.timeline._current_range(i)
        actual = a if part == 'start' else b
        # 不移动播放位置：草稿只改时间数据。以前这里 seek 到新 A/B，取消草稿后播放头会停在
        # 已提交范围之外，按位置判断的激活块（黄色底）就丢了。
        self._on_draft_changed(i, part)                      # 状态栏 + 循环跟着草稿
        tag = ""
        if sn_row is not None:
            tag = f"，已吸附到 #{sn_row + 1} 的{'结尾' if part == 'start' else '开头'}"
        self._say(f"#{i + 1} 的 {'A' if part == 'start' else 'B'} = {_fmt(actual)}{tag}　"
                  f"当前 {_fmt(a)} → {_fmt(b)}（G 提交，Esc 放弃）")

    def _on_draft_changed(self, i: int, part: str):
        """草稿变化（松开鼠标 / 点击设置后）：更新循环范围，让用户直接听新范围"""
        self._cancel_preview()                       # 改时间了：右键预览先结束，避免 A-B 打架
        self._cancel_gap()
        self._pin_active_if_moved_away(i)
        if self.timeline.draft:
            self._say(self._draft_text(i))
        else:
            self._say(f"#{i + 1} 已回到原时间，没有草稿")
        self._sync_loop(keep_hold=(self.timeline.hold_active == i))

    def commit_draft(self):
        elog.log("提交草稿 G")
        _perf_g0 = time.perf_counter()
        _perf_t = _perf_g0
        self._perf_g_mark = _perf_g0
        """G：把选中行的草稿写进字幕数据（可撤销），并按开始时间重新排序，选中行跟着移动"""
        self._cancel_preview()                                 # 时间变了：按段预览作废
        self._cancel_gap()
        d = self.timeline.draft
        if not d:
            self._say("没有待提交的修改")
            return
        elog.log(f"[PERF] G_START row={d.get('i')} {_fmt(float(d.get('start', 0)))}->{_fmt(float(d.get('end', 0)))}")
        i = d['i']
        if not (0 <= i < len(self.entries)):
            self.timeline.clear_draft()
            return
        # 停在 B 点时 hold_active 是行号；提交后可能按开始时间重排，先记下对象再重新定位
        held_ent = None
        ha = self.timeline.hold_active
        if ha is not None and 0 <= ha < len(self.entries):
            held_ent = self.entries[ha]
        self._end_cell_edit(commit=True)
        self._push_undo(f"提交 #{i + 1} 的 A/B 点")
        e = self.entries[i]
        e['start'], e['end'] = float(d['start']), float(d['end'])
        self.timeline.clear_draft()
        # 按开始时间稳定排序；选中行用对象身份找到新位置
        order = sorted(range(len(self.entries)), key=lambda k: (self.entries[k]['start'], k))
        moved = order != list(range(len(self.entries)))
        if moved:
            self.entries[:] = [self.entries[k] for k in order]
        new_i = next(k for k, ent in enumerate(self.entries) if ent is e)
        elog.log(f"[PERF] G_EDIT+UNDO+SORT {round((time.perf_counter() - _perf_t) * 1000, 1)}ms moved={moved}")
        _perf_t = time.perf_counter()
        self.timeline.data_changed()
        self._set_dirty(True)
        elog.log(f"[PERF] G_DIRTY {round((time.perf_counter() - _perf_t) * 1000, 1)}ms")
        _perf_t = time.perf_counter()
        if moved:
            self._refill_tree()
            elog.log(f"[PERF] G_REFILL_TREE {round((time.perf_counter() - _perf_t) * 1000, 1)}ms rows={len(self.entries)}")
        else:
            self._refresh_row(new_i)
            self._refresh_subtitle_limit_highlights()
            self._refresh_overlap_state()
            elog.log(f"[PERF] G_REFRESH_ROW {round((time.perf_counter() - _perf_t) * 1000, 1)}ms row={new_i + 1}")
        _perf_t = time.perf_counter()
        self.timeline.select(new_i)
        self._quiet_select = True
        self.tree.selection_set(str(new_i))
        self.win.after(80, self._clear_quiet_select)
        self.tree.see(str(new_i))
        if held_ent is not None:
            try:
                self.timeline.hold_active = next(k for k, ent in enumerate(self.entries) if ent is held_ent)
            except StopIteration:
                self.timeline.hold_active = None
            if self.timeline.hold_active is not None:
                self._once_line = self.timeline.hold_active
                if self.timeline.hold_playhead is not None:
                    self._once_wait = True
        self.timeline.request_redraw()
        self._sync_loop(keep_hold=(self.timeline.hold_active is not None))
        elog.log(f"[PERF] G_SELECT+LOOP {round((time.perf_counter() - _perf_t) * 1000, 1)}ms")
        _perf_t = time.perf_counter()
        self._reload_sub_in_mpv()
        elog.log(f"[PERF] G_SCHEDULE_SUB_REFRESH {round((time.perf_counter() - _perf_t) * 1000, 1)}ms")
        extra = f"，已按开始时间重排，序号 {i + 1} → {new_i + 1}" if moved else ""
        self._say(f"已提交 #{new_i + 1} {_fmt(e['start'])} → {_fmt(e['end'])}{extra}（未保存，Ctrl+S 保存）")
        elog.log(f"[PERF] G_COMMIT_TOTAL {round((time.perf_counter() - _perf_g0) * 1000, 1)}ms")

    def discard_draft(self, silent: bool = False):
        d = self.timeline.draft
        if not d:
            return False
        i = d['i']
        self.timeline.clear_draft()
        if not silent:
            self._say(f"已放弃 #{i + 1} 的未提交修改")
        self._sync_loop(keep_hold=(self.timeline.hold_active == i))
        return True

    def _on_key_g(self, _e=None):
        if isinstance(self.win.focus_get(), (tk.Text, tk.Entry, ttk.Entry)):
            return                                   # 正在输入文字时，G 是普通字符
        self.commit_draft()
        return 'break'

    def _on_key_n(self, _e=None):
        """N：给当前句/选中行打开“添加备注”窗口。"""
        elog.log("按键: N")
        if self._typing():
            return None                              # 输入框/单元格编辑中按 N 是普通字符
        self.edit_line_note()
        return 'break'

    def _on_ass_offset_key(self, _e=None, delta=0):
        """Alt+↑/↓：整体上下移动 ASS 注音三行。"""
        if self._typing():
            return None
        try:
            _f = self.win.focus_get()
            elog.log(f"ASS offset key: delta={delta} focus={type(_f).__name__ if _f else None}")
        except Exception:
            pass
        dlg = getattr(self, '_ass_style_dlg', None)
        try:
            if dlg is not None and dlg.win.winfo_exists():
                dlg.nudge_offset(delta)
                return 'break'
        except tk.TclError:
            pass
        if (self.sub_mode not in ('ruby', 'ruby_original')
                or not self._ruby_ass_active()):
            return self._nudge_srt_sub_pos(delta)
        _path = getattr(self, '_ruby_ass_path', '')
        _applied = getattr(self, '_ass_offset_applied', None)
        if _applied is None:
            _applied = jp_ruby.style_offset_y()
        lo, hi = (jp_ruby.ass_safe_offset_limits(_path, _applied)
                  if _path else (-3000, 3000))
        if getattr(self, '_ass_offset_job', None) is None:
            self._ass_offset_target = jp_ruby.style_offset_y()
        self._ass_offset_target = max(
            lo, min(hi, int(getattr(self, '_ass_offset_target', 0)) + int(delta)))
        # 连续按键时只保留最终目标，停顿后再统一平移，避免反复读写大 ASS。
        # 执行时会取最新的 _ass_offset_target。
        job = getattr(self, '_ass_offset_job', None)
        if job is not None:
            try:
                self.win.after_cancel(job)
            except tk.TclError:
                pass
        self._ass_offset_job = self.win.after(180, self._apply_ass_offset)
        return 'break'

    def _ruby_ass_active(self) -> bool:
        p = Path(str(getattr(self, '_ruby_ass_path', '') or ''))
        try:
            return bool(p and p.is_file())
        except OSError:
            return False

    def _sync_sub_pos_for_mode(self):
        eng = self.engine
        if not (eng is not None and getattr(eng, 'alive', False)):
            return
        if self.sub_mode in ('ruby', 'ruby_original'):
            value = 100.0
        else:
            try:
                value = float(self.get_pref('srt_sub_pos', 100) or 100)
            except (TypeError, ValueError):
                value = 100.0
        value = max(0.0, min(100.0, value))
        try:
            eng.sub_pos = value
            eng.command('set_property', 'sub-pos', value)
        except Exception:
            pass

    def _record_srt_sub_pos(self, value):
        # ASS 模式会临时把 sub-pos 归位到 100；不要覆盖 SRT 保存的位置。
        if self.sub_mode in ('ruby', 'ruby_original'):
            return
        try:
            value = max(0.0, min(100.0, round(float(value), 2)))
        except (TypeError, ValueError):
            return
        try:
            old = float(self.get_pref('srt_sub_pos', 100) or 100)
            if abs(old - value) > 0.001:
                self.set_pref('srt_sub_pos', value)
        except Exception:
            pass

    def _srt_font_size(self) -> int:
        try:
            value = int(round(float(self.get_pref('srt_font_size', 40) or 40)))
        except (TypeError, ValueError):
            value = 40
        return max(20, min(100, value))

    def _apply_srt_font_size(self, value=None):
        if value is None:
            value = self._srt_font_size()
        value = max(20, min(100, int(value)))
        eng = self.engine
        if eng is not None and getattr(eng, 'alive', False):
            try:
                eng.command('set_property', 'sub-font-size', value)
            except Exception:
                pass
        return value

    def _on_srt_font_key(self, _e=None, delta=0):
        if self._typing():
            return None
        if self.sub_mode in ('ruby', 'ruby_original'):
            self._show_offset_osc('ASS 字号请在 ASS 样式里调整')
            return 'break'
        value = max(20, min(100, self._srt_font_size() + int(delta)))
        self.set_pref('srt_font_size', value)
        self._apply_srt_font_size(value)
        self._say(f'SRT 字号：{value}')
        self._show_offset_osc(f'SRT 字号 {value}')
        return 'break'

    def _show_offset_osc(self, text):
        eng = self.engine
        if not (eng is not None and getattr(eng, 'alive', False)):
            return
        try:
            eng.command('show-text', str(text), 1200)
        except Exception:
            pass

    def _nudge_srt_sub_pos(self, delta):
        eng = self.engine
        if not (eng is not None and getattr(eng, 'alive', False)):
            return 'break'
        try:
            # MPV sub-pos 是 0~100 的百分比；每步 1% 约等于 1080p 的 10px。
            current = float(getattr(eng, 'sub_pos', 100) or 100)
            value = max(0.0, min(100.0, current + (-1 if delta > 0 else 1)))
            eng.sub_pos = value          # 先更新本地值，连续按键不必等 property-change
            eng.command('set_property', 'sub-pos', value)
            self._say('字幕整体上移' if delta > 0 else '字幕整体下移')
            self._show_offset_osc(f'字幕位置 {value:.0f}%')
        except Exception:
            pass
        return 'break'

    def _clamp_ruby_offset_to_safe(self):
        path = str(getattr(self, '_ruby_ass_path', '') or '')
        if not path or not os.path.isfile(path):
            return False
        applied = getattr(self, '_ass_offset_applied', None)
        if applied is None:
            applied = jp_ruby.style_offset_y()
        try:
            lo, hi, feasible = jp_ruby.ass_safe_offset_info(path, int(applied))
        except Exception as exc:
            elog.log(f'ASS safe offset calc failed: {exc!r}')
            return False
        if not feasible:
            target = 0
            reason = '字幕块过高，已退回默认位置'
        else:
            target = max(lo, min(hi, int(applied)))
            reason = f'偏移超出安全范围，已限制为 {target:+d}px'
        if target == int(applied):
            return False
        try:
            jp_ruby._shift_ass_y(path, target - int(applied))
            data = jp_ruby.merged_style_dict()
            data['offset_y'] = target
            jp_ruby.save_user_style(data)
        except Exception as exc:
            elog.log(f'ASS safe offset apply failed: {exc!r}')
            return False
        self._ass_offset_applied = target
        self._ass_offset_target = target
        self._ruby_track_offsets = {}
        try:
            self._show_offset_osc(reason)
            self._say(reason)
        except Exception:
            pass
        elog.log(reason)
        return True

    def _apply_ass_offset(self):
        self._ass_offset_job = None
        _path = getattr(self, '_ruby_ass_path', '')
        _applied = getattr(self, '_ass_offset_applied', None)
        if _applied is None:
            _applied = jp_ruby.style_offset_y()
        if _path and os.path.isfile(_path):
            lo, hi, feasible = jp_ruby.ass_safe_offset_info(_path, _applied)
            if not feasible:
                lo, hi = 0, 0
        else:
            lo, hi = -3000, 3000
        target = max(lo, min(hi, int(getattr(self, '_ass_offset_target', 0))))
        path = str(getattr(self, '_ruby_ass_path', '') or '')
        if not path or not os.path.isfile(path):
            # 还没生成 ASS：保存后走正常生成流程。
            try:
                data = jp_ruby.merged_style_dict()
            except Exception:
                data = {}
            data['offset_y'] = target
            try:
                jp_ruby.save_user_style(data)
            except Exception as exc:
                elog.log(f'ASS offset save failed: {exc!r}')
                return
            self._ruby_ass_path = ''
            self._ruby_key = ''
            self._ruby_rows = []
            self._ruby_overrides_snapshot = []
            if self.entries:
                self._ensure_ruby_ass()
            self._show_offset_osc(f'ASS 整体偏移 {target:+d}px')
            try:
                self._say(f'ASS 整体偏移：{target:+d}px')
            except Exception:
                pass
            return
        if self._ruby_key != self._ruby_current_key():
            # 当前 ASS 已经不是最新样式：保存目标后正常重新生成一次。
            try:
                data = jp_ruby.merged_style_dict()
            except Exception:
                data = {}
            data['offset_y'] = target
            try:
                jp_ruby.save_user_style(data)
            except Exception as exc:
                elog.log(f'ASS offset save failed: {exc!r}')
                return
            self._ass_offset_applied = target
            self._ruby_ass_path = ''
            self._ruby_key = ''
            self._ruby_rows = []
            self._ruby_overrides_snapshot = []
            if self.entries:
                self._ensure_ruby_ass()
            self._show_offset_osc(f'ASS 整体偏移 {target:+d}px')
            try:
                self._say(f'ASS 整体偏移：{target:+d}px')
            except Exception:
                pass
            return

        applied = getattr(self, '_ass_offset_applied', None)
        if applied is None:
            applied = jp_ruby.style_offset_y()
        delta = target - int(applied)
        if delta:
            try:
                # 只平移现有 ASS，不重新注音；原文、注音、译文的 pos 一起改。
                jp_ruby._shift_ass_y(path, delta)
            except Exception as exc:
                elog.log(f'ASS offset shift failed: {exc!r}')
                return
            self._ass_offset_applied = target

        try:
            data = jp_ruby.merged_style_dict()
        except Exception:
            data = {}
        data['offset_y'] = target
        try:
            jp_ruby.save_user_style(data)
        except Exception as exc:
            elog.log(f'ASS offset save failed: {exc!r}')
            return

        # 文件内容已经平移；把当前 key 对齐，避免后续判断为旧缓存。
        self._ruby_key = self._ruby_current_key()
        _mode = self.sub_mode
        self._ruby_track_offsets = dict(getattr(self, '_ruby_track_offsets', {}))
        self._ruby_track_offsets[_mode] = target
        for _other in ('ruby', 'ruby_original'):
            if _other != _mode:
                self._ruby_track_offsets.pop(_other, None)
        try:
            self._reload_active_ruby_track()
        except Exception as exc:
            elog.log(f'ASS offset refresh failed: {exc!r}')
        self._show_offset_osc(f'ASS 整体偏移 {target:+d}px')
        try:
            self._say(f'ASS 整体偏移：{target:+d}px')
        except Exception:
            pass

    def toggle_all_subtitles(self):
        """编辑器 b/B 旁边的 v/V：在“全部隐藏 / 上次显示模式”之间切换。"""
        if self.sub_mode == 'none':
            prev = getattr(self, '_sub_mode_before_hide', None)
            if prev not in dict(SUB_MODES) or prev == 'none':
                prev = 'both'
            self.set_sub_mode(prev)
            self._say('字幕显示：' + dict(SUB_MODES)[prev])
            elog.log(f'快捷键: 恢复字幕 {prev}')
            return
        self._sub_mode_before_hide = self.sub_mode
        self.set_sub_mode('none')
        self._say('字幕显示：全部隐藏')
        elog.log(f'快捷键: 隐藏全部字幕（原 {self._sub_mode_before_hide}）')

    def _on_key_esc(self, _e=None):
        if self._region_selection_active():
            self._forward_region_selection_key('ESC')
            return 'break'
        if self._cell_edit:
            return                                   # 单元格里的 Esc 只取消输入
        if self._follow_active():
            elog.log("[跟读] Esc ignored; use Ctrl+Shift+L or menu to exit")
            return 'break'
        active_f6 = self._f6_audio is not None
        self._interval_pending = None
        self.timeline.interval_pending = None
        self.timeline.request_redraw()
        self.timeline.cancel_drag()                  # 放弃正在拖的草稿线 / 拖选待建范围
        self._cancel_preview()                       # 结束右键“播放选中行”
        self._cancel_gap()                           # 结束行间停顿
        self.discard_draft()
        if active_f6:
            # 先丢弃草稿，再停正在播放的 F6/E 音频；否则会在停音频时清掉
            # hold / loop_suspended，discard_draft 会把当前句 B 点误判成下一句。
            self._stop_f6_audio()
        return 'break'

    def _zoom(self, factor: float):
        if factor == 0:
            self.timeline.fit_all()
        else:
            self.timeline.zoom(factor)
        return 'break'

    # ---------- 字幕表右键菜单（含“播放器”子菜单） ----------
    def _on_tree_right(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            if row not in self.tree.selection():              # 右键点在已选中的行里：保留多选，方便批量删除
                self.tree.selection_set(row)
            self.tree.focus(row)
            self.win.update_idletasks()
        self._player_menu(event)
        return 'break'

    def _on_wave_right(self, event):
        """波形图上右键：弹和字幕表一样的菜单；点在字幕块上时先选中该行（只选中，播放头不动）"""
        if self.entries:
            try:
                i = self.timeline.block_at(self.timeline.x2t(event.x))
            except Exception:
                i = -1
            if 0 <= i < len(self.entries):
                if str(i) not in self.tree.selection():
                    self._quiet_select = True                   # 程序化选中：不跳播放位置
                    self.tree.selection_set(str(i))
                    self.win.after(80, self._clear_quiet_select)
                # 即使该块已在多选里，也必须把表格焦点移到右键的这一块。
                # 语音识别等“当前行”操作优先读 tree.focus()，否则会识别到旧行。
                self.tree.focus(str(i))
                self.timeline.select(i)
                self.timeline.request_redraw()
                try:
                    self.tree.see(str(i))
                except tk.TclError:
                    pass
        self._player_menu(event)
        return 'break'

    def _player_menu(self, event):
        has_eng = bool(self.engine and self.engine.alive)
        root = tk.Menu(self.win, tearoff=0)
        _has_scope = bool(self._bookmark_scope())
        _note_menu = tk.Menu(root, tearoff=0)
        _note_menu.add_command(label='编辑当前句文字…', command=self._show_wave_edit_bar,
                               state='normal' if self.entries else 'disabled')
        _note_menu.add_command(label='添加备注…', command=self.edit_line_note,
                               state='normal' if self.entries else 'disabled')
        _note_menu.add_separator()
        _note_menu.add_command(label="添加书签…", command=self.add_bookmark_at_current,
                               state='normal' if _has_scope else 'disabled')
        _note_menu.add_command(label="添加笔记…", command=self.add_note_at_current,
                               state='normal' if _has_scope else 'disabled')
        _note_menu.add_separator()
        _note_menu.add_command(label="打开学习笔记", command=self.open_bookmark_window,
                               state='normal' if _has_scope else 'disabled')
        root.add_cascade(label="学习工具", menu=_note_menu)
        _clean_menu = tk.Menu(root, tearoff=0)
        _clean_menu.add_command(
            label="删除原文两端标点",
            command=lambda: self.cleanup_text("primary", "edge"),
            state='normal' if self.entries else 'disabled')
        _clean_menu.add_command(
            label="删除译文两端标点",
            command=lambda: self.cleanup_text("secondary", "edge"),
            state='normal' if self.entries else 'disabled')
        _clean_menu.add_separator()
        _clean_menu.add_command(
            label="删除原文全部标点…",
            command=lambda: self.cleanup_text("primary", "all"),
            state='normal' if self.tree.selection() else 'disabled')
        _clean_menu.add_command(
            label="删除译文全部标点…",
            command=lambda: self.cleanup_text("secondary", "all"),
            state='normal' if self.tree.selection() else 'disabled')
        _clean_menu.add_separator()
        _clean_menu.add_command(
            label="清理文本内空白",
            command=lambda: self.cleanup_text("both", "blank_lines"),
            state='normal' if self.entries else 'disabled')
        _clean_menu.add_command(
            label="删除空白字幕行…",
            command=self.cleanup_blank_rows,
            state='normal' if self.entries else 'disabled')
        _clean_menu.add_separator()
        _clean_menu.add_command(
            label="删除全部译文…",
            command=self.delete_all_translations,
            state='normal' if self.entries else 'disabled')
        _clean_menu.add_command(
            label="原文/译文互换…",
            command=self.swap_primary_secondary,
            state='normal' if self.entries else 'disabled')
        root.add_cascade(label="文本清理", menu=_clean_menu,
                         state='normal' if self.entries else 'disabled')
        _ai_menu = tk.Menu(root, tearoff=0)
        _ai_menu.add_command(label="AI 校对…", command=self.open_subtitle_ai,
                             state='normal' if self.entries else 'disabled')
        _ai_menu.add_command(label="AI 翻译…", command=self.open_subtitle_translate,
                             state='normal' if self.entries else 'disabled')
        root.add_cascade(label="AI 处理", menu=_ai_menu,
                         state='normal' if self.entries else 'disabled')
        root.add_separator()
        m = tk.Menu(root, tearoff=0)
        root.add_cascade(label="播放设置项", menu=m)
        m.add_command(label="显示播放器", command=self.show_player)
        m.add_command(label="隐藏播放器", state='normal' if (has_eng and self.video_path and not self._audio_only) else 'disabled',
                      command=self.hide_player)
        self._sync_subtitle_mask_state()
        self._subtitle_mask_var = tk.BooleanVar(
            master=self.win, value=bool(getattr(self, '_subtitle_mask_active', False)))
        m.add_checkbutton(
            label="遮挡硬字幕", variable=self._subtitle_mask_var,
            state='normal' if has_eng else 'disabled',
            command=self.toggle_subtitle_mask)
        m.add_command(label="遮挡范围", command=self.open_subtitle_mask_dialog)
        follow_active = self._follow_active()
        self._loop_var = tk.BooleanVar(master=self.win, value=self.loop_on)
        m.add_checkbutton(label="字幕行循环", variable=self._loop_var,
                          state='disabled' if follow_active else ('normal' if has_eng else 'disabled'),
                          command=lambda: self.set_loop(self._loop_var.get()))
        self._pause_end_var = tk.BooleanVar(master=self.win, value=self.pause_at_end_pref())
        m.add_checkbutton(label="句尾处暂停", variable=self._pause_end_var,
                          state='disabled' if follow_active else
                          ('normal' if self.loop_count_pref() is not None else 'disabled'),     # 无限循环时没有“播完”的时刻
                          command=lambda: self.set_pref('pause_at_end', bool(self._pause_end_var.get())))
        # 跟读循环和字幕行循环一样用固定的勾选项：跟读期间保持
        # “跟读循环”字样并显示勾选，不动态改成“退出跟读循环”。
        self._follow_menu_var = tk.BooleanVar(master=self.win, value=follow_active)
        m.add_checkbutton(
            label="跟读循环", variable=self._follow_menu_var,
            state='normal' if (follow_active or (has_eng and self.video_path and self.entries)) else 'disabled',
            command=self._toggle_follow_from_menu)
        self._interval_var = tk.BooleanVar(master=self.win, value=self.interval_mode)
        m.add_checkbutton(label="帧级循环", variable=self._interval_var,
                          state='disabled' if follow_active else 'normal',
                          command=lambda: self.set_interval_mode(bool(self._interval_var.get())))
        sm = tk.Menu(root, tearoff=0)
        root.add_cascade(label="字幕设置项", menu=sm, state='normal' if has_eng else 'disabled')
        self._sub_mode_var = tk.StringVar(master=self.win, value=self.sub_mode)
        try:
            eng0 = self.engine
            elog.log(f"字幕菜单: 当前={self.sub_mode} var={self._sub_mode_var.get()} "
                     f"sid={getattr(eng0, 'sid', None)} ids={self._sub_track_ids()}")
        except Exception:
            pass
        for val, text in SUB_MODES:
            sm.add_radiobutton(label=text, value=val, variable=self._sub_mode_var,
                               command=lambda v=val: self.set_sub_mode(v))
        sm.add_separator()
        sm.add_command(label="校对音标", command=self.open_ruby_review,
                       state='normal' if self.entries else 'disabled')
        cm = tk.Menu(root, tearoff=0)
        self._col_menu_vars = []
        mode_hidden = set(MODE_HIDDEN_COLS.get(self.sub_mode, ()))
        for cid, title, _w, _center, _ed in COLUMNS:
            if cid in mode_hidden:
                cm.add_command(label=f"{title}（字幕模式隐藏）", state='disabled')
                continue
            var = tk.BooleanVar(master=self.win, value=(cid in self._display_cols))
            self._col_menu_vars.append(var)
            def _toggle_col(c=cid, v=var):
                self._set_table_column_visible(c, bool(v.get()))
                try:
                    v.set(c in self._display_cols)
                except tk.TclError:
                    pass
            cm.add_checkbutton(label=title, variable=var, command=_toggle_col)
        root.add_cascade(label="显示列", menu=cm)
        sel = sorted(int(x) for x in self.tree.selection())
        n = len(sel)
        # 循环选中行：只播选中的行，按行号顺序；连续/跨行都允许
        root.add_command(label="循环选中行", command=self.play_selected_rows,
                         state='normal' if (sel and has_eng and self.video_path) else 'disabled')
        root.add_command(label="跟读选中行", command=self.follow_selected_rows,
                         state='normal' if (sel and has_eng and self.video_path) else 'disabled')
        root.add_command(label="影子跟读", command=self.open_shadowing,
                         state='normal' if (sel and self.video_path and self.entries) else 'disabled')
        root.add_command(label="语音识别", command=self.transcribe_current_row,
                         state='normal' if (self.video_path and self.entries
                                            and not self._asr_busy) else 'disabled')
        root.add_command(label="导出片段", command=self.export_clip,
                         state='normal' if (self.video_path and self.entries and self._export_job is None
                                            and self._anki_proc is None) else 'disabled')
        root.add_command(label="导到Anki", command=self.export_to_anki,
                         state='normal' if (self.video_path and self.entries and self._anki_proc is None
                                            and self._export_job is None) else 'disabled')
        # 合并：把表格里选中的多行并成一条（先多选，再右键）
        root.add_command(label="合并选中行", command=self.merge_selected,
                         state='normal' if n >= 2 else 'disabled')
        _mark_targets = sorted(int(x) for x in sel)
        root.add_cascade(label="标记", menu=self._build_mark_menu(root, _mark_targets))
        root.add_command(label="复制", command=self.copy_selected_text,
                         state='normal' if sel else 'disabled')
        root.add_command(label="删除", command=self.delete_selected)   # 固定放在最后
        self._last_menu = root                      # 保留引用，便于测试读取
        try:
            root.tk_popup(event.x_root, event.y_root)
        finally:
            root.grab_release()

    # ---------- 导出片段（复用主程序 complete_exporter 后端） ----------
    def _export_int_pref(self, key, default, lo, hi):
        try:
            v = int(self.get_pref(key, default))
        except (TypeError, ValueError):
            v = default
        return max(lo, min(hi, v))

    def _export_mode_pref(self) -> str:
        mode = str(self.get_pref('export_mode', 'segment'))
        return mode if mode in ('segment', 'continuous', 'shadowing') else 'segment'

    def _export_mask_config(self):
        if not bool(self.get_pref('export_mask_hard_subs', False)):
            return None
        try:
            return self._subtitle_mask_config()
        except Exception:
            return None

    def _export_naming_pref(self) -> str:
        naming = str(self.get_pref('export_naming', 'index'))
        return naming if naming in ('index', 'index_text') else 'index'

    def _export_dir_pref(self) -> str:
        out = str(self.get_pref('export_dir', '') or '').strip()
        if out:
            return out
        try:
            return str(Path(self.video_path).resolve().parent)
        except OSError:
            return ''

    @staticmethod
    def _fmt_export_duration(seconds) -> str:
        try:
            sec = max(0, int(round(float(seconds))))
        except (TypeError, ValueError):
            sec = 0
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        if h:
            return f"{h}小时{m}分"
        if m:
            return f"{m}分{s}秒"
        return f"{s}秒"

    @staticmethod
    def _fmt_export_elapsed(seconds) -> str:
        """导出耗时：短时保留一位小数，超过一分钟显示分秒"""
        try:
            sec = max(0.0, float(seconds))
        except (TypeError, ValueError):
            return '—'
        if sec < 60:
            return f"{sec:.1f} 秒"
        m, s = divmod(sec, 60)
        if m < 60:
            return f"{int(m)}分{s:.1f}秒"
        h, m = divmod(int(m), 60)
        return f"{h}小时{m}分{s:.0f}秒"

    def _export_summary_text(self, meta: dict, out: str, elapsed) -> str:
        """导出完成后的摘要（对齐 Anki 完成弹窗的信息量）"""
        mode = str(meta.get('mode') or 'segment')
        count = int(meta.get('count') or 0)
        skipped = int(meta.get('skipped') or 0)
        media_sec = float(meta.get('duration') or 0)
        crf = meta.get('crf', '')
        preset = str(meta.get('preset') or '')
        lines = ["导出片段完成", ""]
        if mode == 'shadowing':
            naming = "按序号" if meta.get('naming') == 'index' else "按序号+字幕"
            lines.append(f"模式：跟读模式 / {naming}")
            lines.append(f"成功：{count} 条" + (f"（跳过 {skipped} 条 ≤200ms）" if skipped else ""))
            lines.append(f"重复：{meta.get('repeat', '?')} 次")
            if meta.get('pause_mode') == 'fixed':
                lines.append(f"停顿：固定 {meta.get('pause_seconds', '?')} 秒")
            else:
                lines.append(f"停顿：句长 × {meta.get('pause_multiplier', '?')}")
        elif mode == 'continuous':
            lines.append("模式：连续切割（固定 01）")
            rng = meta.get('range')
            if isinstance(rng, (tuple, list)) and len(rng) == 2:
                lines.append(f"区间：{_fmt(float(rng[0]))} → {_fmt(float(rng[1]))}")
            lines.append(f"收集：{count} 条" + (f"（跳过 {skipped} 条 ≤200ms）" if skipped else ""))
        else:
            naming = "按序号" if meta.get('naming') == 'index' else "按序号+字幕"
            lines.append(f"模式：片段切割 / {naming}")
            lines.append(f"成功：{count} 段" + (f"（跳过 {skipped} 条 ≤200ms）" if skipped else ""))
        try:
            sec = max(0.0, float(elapsed))
            avg = f"，平均 {sec / count:.1f} 秒/段" if count else ""
            lines.append(f"用时：{self._fmt_export_elapsed(sec)}{avg}")
        except (TypeError, ValueError):
            lines.append("用时：—")
        lines.append(f"素材时长：{self._fmt_export_duration(media_sec)}")
        if crf != '' or preset:
            lines.append(f"参数：CRF {crf or '?'} / {preset or '?'}")
        if out:
            lines.append(f"输出：{Path(out).name}")
        return "\n".join(lines)

    @staticmethod
    def _fmt_export_clock(seconds) -> str:
        try:
            sec = max(0, int(float(seconds)))
        except (TypeError, ValueError):
            sec = 0
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"

    @staticmethod
    def _phase_name_from_line(text: str, phase: int = 0) -> str:
        raw = str(text or '')
        if '】' in raw:
            raw = raw.split('】', 1)[1]
        raw = raw.replace('…', '').replace('...', '').strip().strip('。. ')
        aliases = (
            ('切割视频片段', '切割视频'),
            ('提取音频片段', '提取音频'),
            ('生成片段字幕', '生成片段字幕'),
            ('合并视频和音频', '合并音视频'),
            ('生成完整字幕', '生成完整字幕'),
            ('切割音频片段', '切割音频'),
            ('合并音频并生成完整字幕', '合并音频'),
            ('切割连续视频片段', '连续切割'),
            ('切割连续音频片段', '连续切割'),
            ('生成跟读练习视频', '跟读视频'),
            ('生成跟读练习音频', '跟读音频'),
            ('生成跟读练习字幕', '跟读字幕'),
        )
        for prefix, label in aliases:
            if raw.startswith(prefix):
                return label
        return raw or f"阶段 {phase}"

    def _stop_export_tick(self):
        if self._export_tick_job is not None:
            try:
                self.win.after_cancel(self._export_tick_job)
            except tk.TclError:
                pass
            self._export_tick_job = None

    def _start_export_tick(self):
        self._stop_export_tick()
        self._export_started = time.time()
        self._render_export_status()
        try:
            self._export_tick_job = self.win.after(1000, self._export_tick)
        except tk.TclError:
            self._export_tick_job = None

    def _export_tick(self):
        self._export_tick_job = None
        if self._export_job is None:
            return
        self._render_export_status()
        try:
            self._export_tick_job = self.win.after(1000, self._export_tick)
        except tk.TclError:
            self._export_tick_job = None

    def _render_export_status(self):
        if self._export_job is None or self._export_cancelling:
            return
        elapsed = max(0.0, time.time() - self._export_started)
        if self._export_phase:
            text = f"{self._export_phase}/{self._export_phases} {self._export_phase_name or '处理中'}"
            if (self._export_meta or {}).get('mode') == 'shadowing':
                text += f" {getattr(self, '_export_shadow_pct', 0):.0f}%"
            if self._export_phase == 5 and self._export_progress_total:
                text += f" {self._export_progress_done}/{self._export_progress_total}"
        else:
            text = "准备中"
        text += f" · {self._fmt_export_clock(elapsed)}"
        self._set_task_status(text, self.cancel_clip_export)

    def _schedule_export_poll(self, delay: int = 200):
        if self._export_poll_job is not None:
            try:
                self.win.after_cancel(self._export_poll_job)
            except tk.TclError:
                pass
        self._export_poll_job = self.win.after(delay, self._export_poll)

    def _set_task_status(self, text: str, cancel_cb=None):
        """状态栏右侧的任务进度；左侧 _say 仍归播放/编辑提示用"""
        if self._task_status_after is not None:
            try:
                self.win.after_cancel(self._task_status_after)
            except tk.TclError:
                pass
            self._task_status_after = None
        self._task_cancel_cb = cancel_cb
        try:
            self.task_status.config(text=text)
            if not self.task_box.winfo_ismapped():
                self.task_box.grid()
            if cancel_cb is not None:
                if not self.task_cancel_label.winfo_ismapped():
                    self.task_cancel_label.pack(side=tk.LEFT, padx=(8, 0))
            else:
                self.task_cancel_label.pack_forget()
        except tk.TclError:
            pass

    def _on_task_cancel(self):
        cb = self._task_cancel_cb
        if cb is None:
            return
        try:
            cb()
        except Exception as e:
            elog.log(f"取消失败: {e}")

    def _schedule_task_status_clear(self, delay: int = 8000):
        if self._task_status_after is not None:
            try:
                self.win.after_cancel(self._task_status_after)
            except tk.TclError:
                pass
        self._task_status_after = self.win.after(delay, self._clear_task_status)

    def _clear_task_status(self):
        self._task_status_after = None
        self._task_cancel_cb = None
        if (self._export_job is not None or self._anki_proc is not None
                or self._asr_busy or self._hardsub_ocr_job is not None):
            return
        try:
            self.task_box.grid_remove()
            self.task_status.config(text="")
        except tk.TclError:
            pass

    # ---------- 语音识别（第一版：当前行 + DeepSeek ASR） ----------
    def _asr_row(self) -> int:
        try:
            focused = self.tree.focus()
            if focused:
                row = int(focused)
                if 0 <= row < len(self.entries):
                    return row
        except (TypeError, ValueError, tk.TclError):
            pass
        try:
            return int(self._primary_row())
        except (TypeError, ValueError):
            return -1

    def transcribe_current_row(self):
        if self._asr_busy:
            self._say("语音识别正在进行，请稍候")
            return
        if not self.video_path or not Path(self.video_path).is_file():
            messagebox.showwarning("语音识别", "请先打开视频或音频文件。", parent=self.win)
            return
        if not asr.has_api_key():
            messagebox.showerror(
                "语音识别",
                "尚未配置 API Key。\n请先到 设置 → 查词 → AI 填写 API Key。",
                parent=self.win)
            return
        selected = sorted(int(x) for x in self.tree.selection())
        if len(selected) > 1:
            if not self._end_cell_edit(commit=True) or not self._guard_edit("语音识别"):
                return
            self._start_asr_batch(selected)
            return
        row = self._asr_row()
        try:
            elog.log(f"ASR target selection={self.tree.selection()} focus={self.tree.focus()} "
                     f"timeline_selected={self.timeline.selected} row={row + 1}")
        except Exception:
            pass
        if not (0 <= row < len(self.entries)):
            messagebox.showwarning("语音识别", "请先在字幕表里选中一行。", parent=self.win)
            return
        if not self._end_cell_edit(commit=True) or not self._guard_edit("语音识别"):
            return
        entry = self.entries[row]
        try:
            start, end = float(entry['start']), float(entry['end'])
        except (KeyError, TypeError, ValueError):
            messagebox.showwarning("语音识别", "该行的时间范围无效。", parent=self.win)
            return
        if end <= start:
            messagebox.showwarning("语音识别", "该行没有有效的音频时间段。", parent=self.win)
            return
        if not clip_export.has_audio_stream(self.video_path):
            messagebox.showwarning("语音识别", "当前媒体没有音轨，无法识别。", parent=self.win)
            return
        if clip_export.find_tool('ffmpeg') is None:
            show_ffmpeg_missing(self.win)
            return

        self._asr_busy = True
        self._asr_queue = queue.Queue()
        self._asr_debug(
            f"single_start row={row + 1} start={start:.3f} end={end:.3f} media={self.video_path} provider={asr.provider_id()}")
        self._set_task_status(
            f"语音识别中… · {asr.provider_label()}", None)
        self._start_asr_live(False)
        threading.Thread(
            target=self._asr_worker,
            args=(row, self.video_path, start, end),
            daemon=True, name='editor-asr').start()
        self._asr_poll_job = self.win.after(150, self._asr_poll)

    @staticmethod
    def _asr_failure_text(result):
        error = str(result.get('error') or '识别失败').replace('\n', ' ')[:300]
        kind = str(result.get('kind') or '')
        tips = {
            'auth': '请检查 设置 → 查词 → AI 中的 API Key',
            'rate_limit': '请求过多或并发超限，请稍后重试',
            'busy': 'DeepSeek ASR 服务繁忙，请稍后重试',
            'timeout': '识别超时，可缩短片段或稍后重试',
            'network': '网络连接失败，请检查网络/Base URL',
            'payload': '音频不符合 DeepSeek 限制（WAV/Ogg，≤8MiB，≤120秒）',
            'file': '音频文件不可用',
            'empty': '未识别到语音（短句、静音或噪声）',
        }
        tip = tips.get(kind)
        return error + ('（' + tip + '）' if tip and tip not in error else '')

    def _asr_log_path(self):
        return Path(tempfile.gettempdir()) / 'subtitlelearn_asr_debug.log'

    def _open_asr_log(self):
        path = self._asr_log_path()
        if not path.is_file():
            messagebox.showinfo("语音识别", "调试日志还没有生成。", parent=self.win)
            return
        try:
            if os.name == 'nt':
                os.startfile(str(path))          # noqa: S606
            else:
                subprocess.Popen(['xdg-open', str(path)],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        except Exception as exc:
            messagebox.showerror("语音识别", f"打开调试日志失败：{exc}",
                                 parent=self.win)

    def _ruby_debug(self, message):
        try:
            path = runtime_paths.log_path('subtitlelearn_ruby_debug.log')
            with path.open('a', encoding='utf-8') as f:
                f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + str(message) + '\n')
        except OSError:
            pass

    def _asr_debug(self, message):
        try:
            path = self._asr_log_path()
            with path.open('a', encoding='utf-8') as f:
                f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + str(message) + '\n')
        except OSError:
            pass

    @staticmethod
    def _asr_token_spans(text):
        return [(m.start(), m.end(), m.group(0).casefold())
                for m in re.finditer(r"[A-Za-z]+(?:['’][A-Za-z]+)?", text or "")]

    def _asr_trim_context(self, text, row):
        """用前后字幕文本从上下文 ASR 结果中裁掉相邻行。"""
        value = str(text or '').strip()
        if not value or not (0 <= row < len(self.entries)):
            return value
        try:
            prev_text = self._split_text(self.entries[row - 1]['text'])[0] if row > 0 else ''
            next_text = self._split_text(self.entries[row + 1]['text'])[0] \
                if row + 1 < len(self.entries) else ''
        except (IndexError, KeyError, TypeError):
            prev_text = next_text = ''

        def strip_prefix(src, anchor):
            ct = self._asr_token_spans(src)
            at = self._asr_token_spans(anchor)
            if not ct or not at:
                return src
            n = 0
            for a, c in zip(at, ct):
                if a[2] != c[2]:
                    break
                n += 1
            if n >= max(1, len(at) // 2):
                return src[ct[n - 1][1]:]
            return src

        def strip_suffix(src, anchor):
            ct = self._asr_token_spans(src)
            at = self._asr_token_spans(anchor)
            if not ct or not at:
                return src
            n = 0
            for a, c in zip(reversed(at), reversed(ct)):
                if a[2] != c[2]:
                    break
                n += 1
            if n >= max(1, len(at) // 2):
                return src[:ct[len(ct) - n][0]]
            return src

        value = strip_prefix(value, prev_text)
        value = strip_suffix(value, next_text)
        return value.strip(" \t\r\n,.;:!?，。！？；：")

    def _asr_transcribe_sync(self, media: str, start: float, end: float, row: int = -1):
        tmp = None
        try:
            start_ms = int(round(float(start) * 1000))
            end_ms = int(round(float(end) * 1000))
            if end_ms <= start_ms:
                raise ValueError("时间段无效")
            ffmpeg = clip_export.find_tool('ffmpeg')
            if not ffmpeg:
                raise RuntimeError("找不到 ffmpeg")
            tmp = tempfile.mkdtemp(prefix='vsa_asr_')
            wav_path = os.path.join(tmp, 'clip.wav')
            cmd = [
                ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
                '-ss', f"{start_ms / 1000:.3f}",
                '-i', media,
                '-t', f"{(end_ms - start_ms) / 1000:.3f}",
                '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le',
                wav_path,
            ]
            self._asr_debug(
                f"row={row + 1} cut start={start:.3f} end={end:.3f} media={media} ffmpeg={ffmpeg}")
            proc = subprocess.run(
                cmd, capture_output=True, text=True, encoding='utf-8',
                errors='replace', timeout=120,
                creationflags=(getattr(clip_export, 'CREATE_NO_WINDOW', 0)
                               if os.name == 'nt' else 0))
            if proc.returncode != 0 or not os.path.isfile(wav_path):
                detail = (proc.stderr or '').strip()[:1000]
                self._asr_debug(
                    f"row={row + 1} ffmpeg_failed rc={proc.returncode} stderr={detail}")
                raise RuntimeError("音频切片失败" + (("：" + detail[:200]) if detail else ""))
            size = os.path.getsize(wav_path)
            self._asr_debug(f"row={row + 1} wav_ready bytes={size}")
            result = asr.transcribe_file(wav_path)
            self._asr_debug(
                f"row={row + 1} asr ok={bool(result.get('ok'))} provider={result.get('provider') or asr.provider_id()} mode={result.get('request_mode')} error={str(result.get('error') or '')[:500]} text_len={len(str(result.get('text') or ''))}")
            return result

        except Exception as exc:
            self._asr_debug(f"row={row + 1} exception={exc!r}")
            return {'ok': False, 'error': str(exc)[:300]}
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)

    def _asr_worker(self, row: int, media: str, start: float, end: float):
        item_started = time.time()
        result = self._asr_transcribe_sync(media, start, end, row)
        elapsed = time.time() - item_started
        try:
            self._asr_queue.put(('single', row, result, elapsed))
        except Exception:
            pass

    def _start_asr_batch(self, rows):
        if self._asr_busy:
            self._say("语音识别正在进行，请稍候")
            return
        if not asr.has_api_key():
            messagebox.showerror(
                "语音识别",
                "尚未配置 API Key。\n请先到 设置 → 查词 → AI 填写 API Key。",
                parent=self.win)
            return
        if not clip_export.has_audio_stream(self.video_path):
            messagebox.showwarning("语音识别", "当前媒体没有音轨，无法识别。", parent=self.win)
            return
        if clip_export.find_tool('ffmpeg') is None:
            show_ffmpeg_missing(self.win)
            return
        tasks = []
        failed = 0
        for row in rows:
            if not (0 <= row < len(self.entries)):
                failed += 1
                continue
            entry = self.entries[row]
            try:
                start, end = float(entry['start']), float(entry['end'])
            except (KeyError, TypeError, ValueError):
                failed += 1
                continue
            if end <= start:
                failed += 1
                continue
            tasks.append((row, start, end))
        if not tasks:
            messagebox.showwarning("语音识别", "选中的行没有有效音频。", parent=self.win)
            return
        self._asr_batch_mode = True
        self._asr_preview_closed_by_user = False
        self._asr_batch_alerted = False
        self._asr_batch_stop_reason = ''
        self._asr_debug(
            f"batch_start rows={len(tasks)} failed_before_start={failed} media={self.video_path} provider={asr.provider_id()}")
        self._asr_batch_cancel.clear()
        self._asr_batch_total = len(tasks)
        self._asr_batch_success = 0
        self._asr_batch_fail = failed
        self._asr_busy = True
        self._asr_queue = queue.Queue()
        self._asr_preview_reset()
        self._set_task_status(
            f"语音识别 0/{len(tasks)} · {asr.provider_label()}",
            self._cancel_asr_batch)
        self._start_asr_live(True)
        threading.Thread(
            target=self._asr_batch_worker,
            args=(list(tasks), self.video_path),
            daemon=True, name='editor-asr-batch').start()
        self._asr_poll_job = self.win.after(80, self._asr_poll)

    def _cancel_asr_batch(self):
        if self._asr_busy and self._asr_batch_mode:
            self._asr_batch_cancel.set()
            self._set_task_status("正在停止语音识别…", None)

    def _asr_batch_worker(self, tasks, media):
        for idx, (row, start, end) in enumerate(tasks, 1):
            if self._asr_batch_cancel.is_set():
                break
            item_started = time.time()
            result = self._asr_transcribe_sync(media, start, end, row)
            elapsed = time.time() - item_started
            try:
                self._asr_queue.put(('item', idx, row, result, elapsed))
            except Exception:
                pass
            if self._asr_batch_cancel.is_set():
                break
        try:
            self._asr_queue.put(('batch_done', len(tasks)))
            self._asr_debug("batch_worker_done")
        except Exception as exc:
            self._asr_debug(f"batch_worker_done_put_failed {exc!r}")

    def _start_asr_live(self, batch: bool):
        self._stop_asr_live()
        self._asr_live_started = time.time()
        self._asr_live_batch = bool(batch)
        self._asr_live_tick()

    def _asr_live_tick(self):
        self._asr_live_job = None
        if not self._asr_busy or self._closed:
            return
        elapsed = int(max(0, time.time() - self._asr_live_started))
        callback = self._cancel_asr_batch if self._asr_live_batch else None
        try:
            self._set_task_status(
                f"语音识别中… {elapsed} 秒 · {asr.provider_label()}", callback)
            self._asr_live_job = self.win.after(500, self._asr_live_tick)
        except tk.TclError:
            pass

    def _stop_asr_live(self):
        if self._asr_live_job is not None:
            try:
                self.win.after_cancel(self._asr_live_job)
            except tk.TclError:
                pass
            self._asr_live_job = None

    def _asr_poll(self):
        self._asr_poll_job = None
        try:
            self._asr_poll_impl()
        except Exception:
            self._asr_debug("poll_exception:\n" + traceback.format_exc())
            self._stop_asr_live()
            self._asr_busy = False
            self._asr_batch_mode = False
            self._set_task_status("语音识别异常，已写入调试日志")
            self._schedule_task_status_clear(8000)
            if messagebox.askyesno(
                    "语音识别异常",
                    "识别任务发生异常，已写入调试日志。\n\n"
                    "是否打开调试日志？",
                    icon='error', parent=self.win):
                self._open_asr_log()
        finally:
            if (self._asr_busy and not self._closed
                    and self._asr_poll_job is None):
                try:
                    self._asr_poll_job = self.win.after(80, self._asr_poll)
                except tk.TclError:
                    pass

    def _asr_poll_impl(self):
        if self._closed:
            return
        try:
            item = self._asr_queue.get_nowait()
        except queue.Empty:
            if self._asr_busy:
                self._asr_poll_job = self.win.after(80, self._asr_poll)
            return

        kind = item[0] if isinstance(item, tuple) else ''
        if kind in ('single', 'item', 'batch_done'):
            self._stop_asr_live()
        if kind in ('single', 'item'):
            if kind == 'single':
                _kind, row, result, elapsed = item
                elapsed = float(elapsed or 0.0)
            else:
                _kind, idx, row, result, elapsed = item
                elapsed = float(elapsed or 0.0)
                self._asr_batch_total = max(self._asr_batch_total, int(idx))
            elapsed_text = f" · 用时 {elapsed:.1f} 秒" if elapsed > 0 else ""
            self._asr_busy = False
            if result.get('ok'):
                if kind == 'item':
                    self._asr_batch_success += 1
                    self._asr_remember(int(row), result)
                    self._set_task_status(
                        f"语音识别 {idx}/{self._asr_batch_total}{elapsed_text} · "
                        f"{asr.provider_label()}", None)
                    if not self._asr_preview_closed_by_user:
                        self._show_asr_preview(
                            int(row), str(result.get('text') or ''),
                            append=(self._asr_preview_row >= 0),
                            elapsed=elapsed, key=self._asr_key(int(row)))
                else:
                    self._asr_results = {}
                    self._asr_marks = {}
                    self._asr_remember(int(row), result)
                    self._set_task_status(
                        f"语音识别完成{elapsed_text} · {asr.provider_label()}", None)
                    self._schedule_task_status_clear(10000)
                    self._show_asr_preview(
                        int(row), str(result.get('text') or ''), elapsed=elapsed,
                        key=self._asr_key(int(row)))
            else:
                if kind == 'item':
                    self._asr_batch_fail += 1
                    self._set_task_status(
                        f"语音识别 {idx}/{self._asr_batch_total}{elapsed_text} · "
                        f"{asr.provider_label()}", None)
                    failure_text = self._asr_failure_text(result)
                    self._asr_debug(
                        f"row={int(row) + 1} batch_failed idx={idx} kind={result.get('kind')} error={str(result.get('error') or '')[:500]} detail={failure_text}")
                    fail_kind = str(result.get('kind') or '')
                    if fail_kind in ('auth', 'rate_limit', 'busy') and not self._asr_batch_alerted:
                        self._asr_batch_alerted = True
                        self._asr_batch_stop_reason = fail_kind
                        self._asr_batch_cancel.set()
                        if fail_kind == 'auth':
                            messagebox.showerror(
                                "语音识别",
                                "API Key 无效或未配置，批量识别已停止。\n"
                                "请检查 设置 → 查词 → AI。",
                                parent=self.win)
                        elif fail_kind == 'rate_limit':
                            messagebox.showwarning(
                                "语音识别",
                                "DeepSeek ASR 请求过多或并发超限，批量识别已停止。\n"
                                "请稍后重试。",
                                parent=self.win)
                        else:
                            messagebox.showwarning(
                                "语音识别",
                                "DeepSeek ASR 服务繁忙，批量识别已停止。\n"
                                "请稍后重试。",
                                parent=self.win)
                    if not self._asr_preview_closed_by_user:
                        try:
                            entry = self.entries[int(row)]
                            t1 = _fmt(float(entry['start']))
                            t2 = _fmt(float(entry['end']))
                        except (IndexError, KeyError, TypeError, ValueError):
                            t1, t2 = '?', '?'
                        failure = f"#{int(row) + 1} {t1} → {t2} [失败]"
                        self._show_asr_preview(
                            int(row), failure,
                            append=(self._asr_preview_row >= 0))
                else:
                    self._set_task_status(f"语音识别失败{elapsed_text}", None)
                    self._schedule_task_status_clear(6000)
                    self._asr_debug(
                        f"row={int(row) + 1} single_failed kind={result.get('kind')} error={str(result.get('error') or '')[:500]}")
                    try:
                        entry = self.entries[int(row)]
                        t1 = _fmt(float(entry['start']))
                        t2 = _fmt(float(entry['end']))
                    except (IndexError, KeyError, TypeError, ValueError):
                        t1, t2 = '?', '?'
                    if messagebox.askyesno(
                            "语音识别失败",
                            f"#{int(row) + 1} {t1} → {t2}\n\n"
                            f"[失败] {self._asr_failure_text(result)}\n\n"
                            "是否打开调试日志？",
                            icon='error', parent=self.win):
                        self._open_asr_log()
            self._asr_busy = bool(kind == 'item')
            if self._asr_busy:
                self._asr_poll_job = self.win.after(80, self._asr_poll)
            return

        if kind == 'batch_done':
            self._asr_busy = False
            self._asr_batch_mode = False
            total = self._asr_batch_success + self._asr_batch_fail
            self._asr_debug(
                f"batch_done success={self._asr_batch_success} fail={self._asr_batch_fail} cancelled={self._asr_batch_cancel.is_set()}")
            text = (f"语音识别完成：成功 {self._asr_batch_success}，"
                    f"失败 {self._asr_batch_fail} · {asr.provider_label()}")
            if self._asr_batch_cancel.is_set():
                text += "（已停止）"
            self._set_task_status(text, None)
            self._schedule_task_status_clear(6000)
            if self._asr_batch_fail and not self._asr_batch_cancel.is_set():
                if messagebox.askyesno(
                        "语音识别",
                        f"批量识别完成：成功 {self._asr_batch_success} 行，"
                        f"失败 {self._asr_batch_fail} 行。\n"
                        "失败行已在识别窗口中标记。\n\n"
                        "是否打开调试日志？",
                        icon='warning', parent=self.win):
                    self._open_asr_log()
            self._asr_batch_cancel.clear()
            self._asr_preview_closed_by_user = False
            return

    def _asr_hwnd(self, win):
        try:
            if not win.winfo_exists():
                return 0
            user32 = ctypes.windll.user32
            return user32.GetParent(win.winfo_id()) or win.winfo_id()
        except Exception:
            return 0

    def _asr_monitor_rect(self, win):
        """当前窗口所在显示器的物理边界；多显示器时允许负坐标。"""
        try:
            user32 = ctypes.windll.user32
            hwnd = self._asr_hwnd(win)
            hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
            if hmon:
                class RECT(ctypes.Structure):
                    _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                                ('right', ctypes.c_long), ('bottom', ctypes.c_long)]
                class MONITORINFO(ctypes.Structure):
                    _fields_ = [('cbSize', ctypes.c_ulong), ('rcMonitor', RECT),
                                ('rcWork', RECT), ('dwFlags', ctypes.c_ulong)]
                mi = MONITORINFO()
                mi.cbSize = ctypes.sizeof(MONITORINFO)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    r = mi.rcMonitor
                    return int(r.left), int(r.top), int(r.right), int(r.bottom)
        except Exception:
            pass
        return 0, 0, win.winfo_screenwidth(), win.winfo_screenheight()

    def _asr_virtual_rect(self):
        try:
            user32 = ctypes.windll.user32
            left = int(user32.GetSystemMetrics(76))    # SM_XVIRTUALSCREEN
            top = int(user32.GetSystemMetrics(77))     # SM_YVIRTUALSCREEN
            width = int(user32.GetSystemMetrics(78))   # SM_CXVIRTUALSCREEN
            height = int(user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
            if width > 0 and height > 0:
                return left, top, left + width, top + height
        except Exception:
            pass
        return 0, 0, self.win.winfo_screenwidth(), self.win.winfo_screenheight()

    def _asr_geometry_string(self, w, h, x, y):
        return f"{int(w)}x{int(h)}+{int(x)}+{int(y)}"

    def _asr_set_outer_pos(self, win, x, y):
        """用 Win32 设置窗口外框位置；左侧副屏的负坐标不能用 Tk geometry 表示。"""
        try:
            user32 = ctypes.windll.user32
            hwnd = self._asr_hwnd(win)
            if hwnd:
                SWP_NOSIZE = 0x0001
                SWP_NOZORDER = 0x0004
                SWP_NOACTIVATE = 0x0010
                if user32.SetWindowPos(hwnd, 0, int(x), int(y), 0, 0,
                                       SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE):
                    return True
        except Exception:
            pass
        try:
            win.geometry(f"{win.winfo_width()}x{win.winfo_height()}+{int(x)}+{int(y)}")
        except tk.TclError:
            pass
        return False

    def _asr_preview_geometry(self):
        """返回语音识别预览窗口的 (宽, 高, x, y)：小窗居中于字幕编辑器，并恢复上次位置。"""
        try:
            from ui.dpi import scale_px, scale_coord
        except Exception:
            scale_px = lambda v: v
            scale_coord = lambda v: int(v)
        w, h = scale_px(520), scale_px(250)
        vleft, vtop, vright, vbottom = self._asr_virtual_rect()
        placed = False
        x = y = None
        saved = self.get_pref('asr_preview_geometry', None)
        if isinstance(saved, dict):
            try:
                w = scale_px(int(saved.get('w') or 520))
                h = scale_px(int(saved.get('h') or 250))
                x = scale_coord(int(saved.get('x') or 0))
                y = scale_coord(int(saved.get('y') or 0))
                placed = (x + 80 > vleft and x < vright - 20
                          and y + 40 > vtop and y < vbottom - 20)
            except (TypeError, ValueError):
                placed = False
        w = max(120, min(int(w), max(120, vright - vleft - 40)))
        h = max(60, min(int(h), max(60, vbottom - vtop - 80)))
        if not placed:
            self.win.update_idletasks()
            try:
                ex, ey = self.win.winfo_rootx(), self.win.winfo_rooty()
                ew, eh = self.win.winfo_width(), self.win.winfo_height()
                x = ex + (ew - w) // 2
                y = ey + (eh - h) // 2
            except Exception:
                x = vleft + (vright - vleft - w) // 2
                y = vtop + (vbottom - vtop - h) // 2
        x = max(vleft, min(int(x), vright - w))
        y = max(vtop, min(int(y), vbottom - h))
        return int(w), int(h), int(x), int(y)

    def _save_asr_preview_geometry(self, win):
        try:
            if not win.winfo_exists():
                return
            w, h = win.winfo_width(), win.winfo_height()
            x, y = win.winfo_x(), win.winfo_y()
            try:
                from ui.dpi import ui_scale
                scale = ui_scale()
            except Exception:
                scale = 1.0
            self.set_pref('asr_preview_geometry', {
                'w': int(round(w / scale)), 'h': int(round(h / scale)),
                'x': int(round(x / scale)), 'y': int(round(y / scale)),
            })
        except (tk.TclError, OSError):
            pass

    def _schedule_asr_snap(self, win):
        if not win.winfo_exists():
            return
        if self._asr_snap_job is not None:
            try:
                win.after_cancel(self._asr_snap_job)
            except tk.TclError:
                pass
        self._asr_snap_job = win.after(
            120, lambda: self._snap_asr_window(win))

    def _asr_outer_size(self, win):
        """返回 Windows 外层窗口宽高（包含标题栏/边框）；Tk 的 geometry 宽度是客户区。"""
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
            buf = ctypes.create_string_buffer(16)
            if user32.GetWindowRect(hwnd, buf):
                rect = ctypes.cast(buf, ctypes.POINTER(ctypes.c_int * 4)).contents
                return max(1, int(rect[2] - rect[0])), max(1, int(rect[3] - rect[1]))
        except Exception:
            pass
        return max(1, win.winfo_width()), max(1, win.winfo_height())

    def _asr_frame_margins(self, win):
        """(左, 上, 右, 下) 外框到客户区的边距。"""
        try:
            user32 = ctypes.windll.user32
            hwnd = self._asr_hwnd(win)
            buf = ctypes.create_string_buffer(16)
            if not user32.GetWindowRect(hwnd, buf):
                return 0, 0, 0, 0
            rect = ctypes.cast(buf, ctypes.POINTER(ctypes.c_int * 4)).contents
            left, top, right, bottom = (int(rect[0]), int(rect[1]),
                                        int(rect[2]), int(rect[3]))
            cx, cy = win.winfo_rootx(), win.winfo_rooty()
            cw, ch = win.winfo_width(), win.winfo_height()
            return (max(0, cx - left), max(0, cy - top),
                    max(0, right - (cx + cw)), max(0, bottom - (cy + ch)))
        except Exception:
            return 0, 0, 0, 0

    def _asr_snap_log(self, message):
        try:
            path = Path(tempfile.gettempdir()) / 'subtitlelearn_asr_snap.log'
            with path.open('a', encoding='utf-8') as f:
                f.write(time.strftime('%H:%M:%S ') + str(message) + '\n')
        except OSError:
            pass

    def _asr_left_button_down(self):
        try:
            user32 = ctypes.windll.user32
            if user32.GetAsyncKeyState(0x01) & 0x8000:
                return True
            # 拖动标题栏时 Windows 会设置鼠标捕获；即使按键状态读取失败，
            # 也用捕获状态避免在拖动中抢窗口位置。
            return bool(user32.GetCapture())
        except Exception:
            return False

    def _start_asr_snap_poll(self, win):
        if self._asr_snap_poll_job is not None:
            try:
                win.after_cancel(self._asr_snap_poll_job)
            except tk.TclError:
                pass
        self._asr_move_key = None
        self._asr_move_at = 0.0
        self._asr_snap_latch.clear()
        self._asr_last_xy = None
        self._asr_snap_poll_job = win.after(
            40, lambda: self._poll_asr_snap(win))

    def _poll_asr_snap(self, win):
        self._asr_snap_poll_job = None
        try:
            if not win.winfo_exists():
                return
            # 回到“超出边缘就回弹”的行为：客户区贴边，外框可超出 8px。
            self._snap_asr_window(win)
            if win.winfo_exists():
                self._asr_snap_poll_job = win.after(
                    40, lambda: self._poll_asr_snap(win))
        except tk.TclError:
            pass

    def _asr_snap_drag_rect(self, rect):
        """在 Windows 拖动消息里直接修改窗口外框，实现实时吸附。"""
        try:
            user32 = ctypes.windll.user32
            class RECT(ctypes.Structure):
                _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                            ('right', ctypes.c_long), ('bottom', ctypes.c_long)]
            class MONITORINFO(ctypes.Structure):
                _fields_ = [('cbSize', ctypes.c_ulong), ('rcMonitor', RECT),
                            ('rcWork', RECT), ('dwFlags', ctypes.c_ulong)]
            hmon = user32.MonitorFromRect(ctypes.byref(rect), 2)
            if not hmon:
                return
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                return
            ml, mt = int(mi.rcMonitor.left), int(mi.rcMonitor.top)
            mr, mb = int(mi.rcMonitor.right), int(mi.rcMonitor.bottom)
            frame_l, frame_t, _frame_r, frame_b = getattr(
                self, '_asr_hook_frame', (0, 0, 0, 0))
            width = max(1, rect.right - rect.left)
            height = max(1, rect.bottom - rect.top)
            margin = 20
            if rect.left <= ml + margin:
                rect.left = ml - frame_l
                rect.right = rect.left + width
            elif rect.right >= mr - margin:
                rect.right = mr
                rect.left = rect.right - width
            if rect.top <= mt + margin:
                rect.top = mt
                rect.bottom = rect.top + height
            elif rect.bottom >= mb - margin:
                rect.bottom = mb + frame_b
                rect.top = rect.bottom - height
        except Exception:
            pass

    def _restore_asr_snap_hook(self):
        hwnd = getattr(self, '_asr_hook_hwnd', None)
        old = getattr(self, '_asr_hook_old', None)
        if hwnd and old:
            try:
                user32 = ctypes.windll.user32
                if hasattr(user32, 'SetWindowLongPtrW'):
                    user32.SetWindowLongPtrW(hwnd, -4, old)
                else:
                    user32.SetWindowLongW(hwnd, -4, old)
            except Exception:
                pass
        self._asr_hook_hwnd = None
        self._asr_hook_old = None
        self._asr_hook_cb = None

    def _install_asr_snap_hook(self, win):
        """用 WM_MOVING 子类化实现拖动过程中的边缘吸附（MPV 式跟手）。"""
        if os.name != 'nt':
            return
        try:
            hwnd = self._asr_hwnd(win)
            if not hwnd:
                return
            if getattr(self, '_asr_hook_hwnd', None) == hwnd:
                return
            self._restore_asr_snap_hook()
            self._asr_hook_frame = self._asr_frame_margins(win)
            user32 = ctypes.windll.user32
            old_raw = (user32.GetWindowLongPtrW(hwnd, -4)
                       if hasattr(user32, 'GetWindowLongPtrW')
                       else user32.GetWindowLongW(hwnd, -4))
            if not old_raw:
                return
            old_proc = ctypes.c_void_p(old_raw)
            LRESULT = ctypes.c_ssize_t
            WNDPROC = ctypes.WINFUNCTYPE(
                LRESULT, ctypes.c_void_p, ctypes.c_uint,
                ctypes.c_size_t, ctypes.c_ssize_t)

            @WNDPROC
            def proc(hwnd_, msg, wparam, lparam):
                try:
                    if msg == 0x0216:      # WM_MOVING
                        class RECT(ctypes.Structure):
                            _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long),
                                        ('right', ctypes.c_long), ('bottom', ctypes.c_long)]
                        rect = ctypes.cast(
                            lparam, ctypes.POINTER(RECT)).contents
                        self._asr_snap_drag_rect(rect)
                        return 1
                except Exception:
                    pass
                try:
                    return user32.CallWindowProcW(
                        old_proc, hwnd_, msg, wparam, lparam)
                except Exception:
                    return 0

            if hasattr(user32, 'SetWindowLongPtrW'):
                ok = user32.SetWindowLongPtrW(
                    hwnd, -4, ctypes.cast(proc, ctypes.c_void_p))
            else:
                ok = user32.SetWindowLongW(
                    hwnd, -4, ctypes.cast(proc, ctypes.c_void_p))
            if ok:
                self._asr_hook_hwnd = hwnd
                self._asr_hook_old = old_proc
                self._asr_hook_cb = proc
        except Exception:
            self._restore_asr_snap_hook()

    def _asr_drag_snap(self, win):
        """拖动中单向吸附：靠近时吸一次，越过边缘后允许继续出屏。"""
        try:
            if not win.winfo_exists() or win.state() == 'iconic':
                return
            w, h = win.winfo_width(), win.winfo_height()
            out_w, out_h = self._asr_outer_size(win)
            frame_l, frame_t, _frame_r, frame_b = self._asr_frame_margins(win)
            ml, mt, mr, mb = self._asr_monitor_rect(win)
            x, y = win.winfo_x(), win.winfo_y()
            px, py = self._asr_last_xy or (x, y)
            dx, dy = x - px, y - py
            self._asr_last_xy = (x, y)
            latch = self._asr_snap_latch
            margin = 40

            # 拖离边缘超过 40px 后重新布防，允许下一次靠近再吸。
            if 'left' in latch and x > ml + 40:
                latch.discard('left')
            if 'right' in latch and x + out_w < mr - 40:
                latch.discard('right')
            if 'top' in latch and y > mt + 40:
                latch.discard('top')
            if 'bottom' in latch and y + out_h < mb - 40:
                latch.discard('bottom')

            nx, ny = x, y
            if ('left' not in latch and px >= ml
                    and x <= ml + margin and dx < 0):
                nx = ml - frame_l
                latch.add('left')
            elif ('right' not in latch and px + out_w <= mr
                    and x + out_w >= mr - margin and dx > 0):
                nx = mr - out_w
                latch.add('right')
            if ('top' not in latch and py >= mt
                    and y <= mt + margin and dy < 0):
                ny = mt
                latch.add('top')
            elif ('bottom' not in latch and py + out_h <= mb
                    and y + out_h >= mb - margin and dy > 0):
                ny = mb - (h + frame_t)
                latch.add('bottom')

            if nx != x or ny != y:
                self._asr_snap_log(
                    f'drag-snap {x},{y} -> {nx},{ny}; latch={sorted(latch)} monitor={ml},{mt},{mr},{mb}')
                self._asr_set_outer_pos(win, nx, ny)
        except tk.TclError:
            pass

    def _snap_asr_window(self, win):
        """拖动/缩放后靠近屏幕边缘时吸到屏幕边缘。"""
        self._asr_snap_job = None
        try:
            if not win.winfo_exists() or win.state() == 'iconic':
                return
            w, h = win.winfo_width(), win.winfo_height()
            out_w, out_h = self._asr_outer_size(win)
            frame_l, frame_t, frame_r, frame_b = self._asr_frame_margins(win)
            x, y = win.winfo_x(), win.winfo_y()
            mleft, mtop, mright, mbottom = self._asr_monitor_rect(win)
            # 靠近或超出边缘时回弹：客户区贴边，外框可超出 8px。
            margin = 20
            near = (x <= mleft + margin or x + out_w >= mright - margin
                    or y <= mtop + margin or y + out_h >= mbottom - margin)
            nx, ny = x, y
            if x <= mleft + margin:
                nx = mleft - frame_l
            elif x + out_w >= mright - margin:
                # 右边保留完整标题栏按钮；客户区右侧仍留系统边框。
                nx = mright - out_w
            if y <= mtop + margin:
                ny = mtop
            elif y + out_h >= mbottom - margin:
                ny = mbottom - (h + frame_t)
            if nx != x or ny != y:
                self._asr_snap_log(
                    f'snap {x},{y} -> {nx},{ny}; client={w}x{h} outer={out_w}x{out_h} frame={frame_l},{frame_t},{frame_r},{frame_b} monitor={mleft},{mtop},{mright},{mbottom}')
                self._asr_set_outer_pos(win, nx, ny)
            elif near and time.time() - self._asr_snap_log_at > 2.0:
                self._asr_snap_log_at = time.time()
                self._asr_snap_log(
                    f'near-no-change {x},{y}; client={w}x{h} outer={out_w}x{out_h} monitor={mleft},{mtop},{mright},{mbottom}')
        except tk.TclError:
            pass

    @staticmethod
    def _asr_one_line(text) -> str:
        """识别结果只占一行：模型返回的多行用空格连起来。"""
        return ' '.join(str(text or '').split())

    def _asr_pin_marks(self, gravity: str):
        """追加新一段之前把已有的结尾 mark 临时设成靠左：
        新文字正好插在它的位置，靠右的 mark 会被顶到新文字后面，把新一段吞进旧段。
        追加完再设回靠右。"""
        editor = getattr(self, '_asr_preview_text', None)
        if editor is None:
            return
        for _s, m2 in self._asr_marks.values():
            try:
                editor.mark_gravity(m2, gravity)
            except tk.TclError:
                pass

    def _asr_mark_range(self, key, start_index, end_index):
        """给识别窗口里刚写入的一段文字放一对 mark，之后你在窗口里改字，mark 会跟着走。
        开头 mark 靠左、结尾 mark 靠右：在段首/段尾新增、选中整段重打，都算这一段。
        段与段之间隔着换行，彼此不会吞并；追加新段时的特殊处理见 _asr_pin_marks。"""
        editor = getattr(self, '_asr_preview_text', None)
        if editor is None or key is None:
            return
        try:
            self._asr_mark_seq = getattr(self, '_asr_mark_seq', 0) + 1     # 只增不减，名字不会撞
            n = self._asr_mark_seq
            m1, m2 = f'asr_s{n}', f'asr_e{n}'
            editor.mark_set(m1, start_index)
            editor.mark_gravity(m1, 'left')
            editor.mark_set(m2, end_index)
            editor.mark_gravity(m2, 'right')
            old = self._asr_marks.pop(key, None)
            if old:
                for m in old:
                    try:
                        editor.mark_unset(m)
                    except tk.TclError:
                        pass
            self._asr_marks[key] = (m1, m2)
        except tk.TclError:
            pass

    def _asr_spans(self):
        """所有段当前的 (开头, 结尾) 位置，转成 (行, 列) 元组，方便在 Python 里比较。"""
        editor = getattr(self, '_asr_preview_text', None)
        spans = {}
        if editor is None:
            return spans
        try:
            if not editor.winfo_exists():
                return spans
            for key, (m1, m2) in self._asr_marks.items():
                a = tuple(int(x) for x in editor.index(m1).split('.'))
                b = tuple(int(x) for x in editor.index(m2).split('.'))
                spans[key] = (a, b)
        except (tk.TclError, ValueError):
            return {}
        return spans

    def _asr_current_text(self, key, spans=None):
        """取这一行在识别窗口里的当前文字（可能被你改过）。
        返回 None = 窗口里没有这一段或位置异常，回退用识别原值；
        返回 '' = 你把它删光了，跳过这一行。
        位置异常：在窗口里按 Ctrl+Z 后各段的 mark 会收拢，一段的范围里会包进别的段，
        这时读出来的是别的行的文字，不能用。"""
        editor = getattr(self, '_asr_preview_text', None)
        marks = self._asr_marks.get(key)
        if editor is None or not marks:
            return None
        if spans is None:
            spans = self._asr_spans()
        span = spans.get(key)
        if span is None:
            return None
        start, end = span
        if end < start:
            return None
        # 所有段的开头都挤在同一个位置：文本框被整体清空/替换/撤销过，
        # 这时的 '' 不是你删光了某一段，不能当作“跳过”，回退用识别原值。
        if len(spans) > 1 and len({v[0] for v in spans.values()}) == 1:
            return None
        for other, (s2, e2) in spans.items():
            if other != key and e2 > s2 and start <= s2 < end:
                return None
        try:
            return self._asr_one_line(editor.get(marks[0], marks[1]))
        except tk.TclError:
            return None

    def _asr_key(self, row: int):
        """行的对应键 (start, end)：拆分/合并/插入后行号会变，时间不会。"""
        try:
            e = self.entries[row]
            return (float(e['start']), float(e['end']))
        except (IndexError, KeyError, TypeError, ValueError):
            return None

    def _asr_remember(self, row: int, result):
        """记下识别原值（窗口里没有这一段时的兜底）。"""
        key = self._asr_key(row)
        text = str((result or {}).get('text') or '').strip()
        if key is not None and text:
            self._asr_results[key] = text

    def _apply_asr_to_rows(self, append: bool):
        """F8 覆盖 / F9 追加：把识别原值写入选中行的原文（第一行），译文保持不变。
        一次操作只产生一个撤销点；没有识别结果的行跳过，不会写到别的行。"""
        if self._cell_edit is not None:
            return None                       # 单元格编辑中不处理，避免和编辑框内容冲突
        if not self._asr_results and not self._asr_marks:
            self._say("还没有可用的识别结果：先用语音识别")
            return 'break'
        rows = sorted(int(x) for x in self.tree.selection())
        rows = [i for i in rows if 0 <= i < len(self.entries)]
        if not rows:
            self._say("请先在字幕表里选中一行")
            return 'break'
        plan = []
        skipped = 0
        spans = self._asr_spans()
        for i in rows:
            e = self.entries[i]
            try:
                key = (float(e['start']), float(e['end']))
            except (KeyError, TypeError, ValueError):
                skipped += 1
                continue
            # 优先用识别窗口里当前的文字（你可能改过）；窗口里没有这一段才用识别原值。
            asr_text = self._asr_current_text(key, spans)
            if asr_text is None:
                asr_text = self._asr_results.get(key)
            if not asr_text:                               # None 或 ''（你把它删光了）都跳过
                skipped += 1
                continue
            p, sec = self._split_text(e['text'])
            asr_one = self._asr_one_line(asr_text)         # 原文只占第一行：多行折成空格
            new_p = (p.rstrip() + ' ' + asr_one).strip() if (append and p.strip()) else asr_one
            new = new_p + ('\n' + sec if sec else '')
            if new != e['text']:
                plan.append((i, new))
        if not plan:
            self._say("选中的行没有可应用的识别结果" if skipped else "原文已经是识别结果，无需修改")
            return 'break'
        label = '追加' if append else '覆盖'
        self._push_undo(f"识别结果{label}原文 {len(plan)} 行")
        for i, new in plan:
            self.entries[i]['text'] = new
        self.timeline.data_changed()
        self._set_dirty(True)
        for i, _new in plan:
            self._refresh_row(i)
        self.timeline.request_redraw()
        self._sync_loop(keep_hold=(self.timeline.hold_active is not None))
        self._reload_sub_in_mpv()
        tail = f"，{skipped} 行没有识别结果已跳过" if skipped else ""
        self._say(f"已用识别结果{label}原文 {len(plan)} 行{tail}（Ctrl+Z 撤销）")
        self._focus_main_after_asr()                       # 在识别窗口里按的 F8/F9：焦点交还字幕表
        return 'break'

    def _on_asr_overwrite(self, _e=None):
        return self._apply_asr_to_rows(False)

    def _on_asr_append(self, _e=None):
        return self._apply_asr_to_rows(True)

    def _asr_preview_reset(self):
        self._asr_results = {}
        self._asr_marks = {}
        win = getattr(self, '_asr_preview_win', None)
        editor = getattr(self, '_asr_preview_text', None)
        if win is not None and editor is not None:
            try:
                if win.winfo_exists():
                    editor.delete('1.0', 'end')
                    self._asr_preview_row = -1
            except tk.TclError:
                self._asr_preview_win = None
                self._asr_preview_text = None
                self._asr_preview_row = -1

    def _show_asr_preview(self, row: int, text: str, append: bool = False,
                          elapsed: float = 0.0, key=None):
        """key=(start, end) 仅识别成功时传入：给这一段放 mark，并按一行显示。
        失败提示不传 key，所以不会被当成识别结果写进字幕。"""
        if not (0 <= row < len(self.entries)):
            return
        topmost = bool(self.get_pref('asr_preview_topmost', False))
        existing = getattr(self, '_asr_preview_win', None)
        if existing is not None and existing.winfo_exists():
            # 识别窗口只保留一个；单行覆盖，批量按换行追加。
            try:
                self._asr_preview_row = row
                editor = self._asr_preview_text
                value = str(text or '').strip()
                if key is not None:
                    value = self._asr_one_line(value)
                if append:
                    current = editor.get('1.0', 'end-1c')
                    if value:
                        sep = '' if not current else (
                            '' if current.endswith('\n') else '\n')
                        self._asr_pin_marks('left')
                        editor.insert('end', sep + value)
                        if key is not None:
                            self._asr_mark_range(
                                key, f'end-1c-{len(value)}c', 'end-1c')
                        self._asr_pin_marks('right')
                    editor.see('end')
                else:
                    editor.delete('1.0', 'end')
                    editor.insert('1.0', value)
                    if key is not None and value:
                        self._asr_mark_range(key, '1.0', 'end-1c')
                    editor.see('1.0')
                existing.deiconify()
                if elapsed > 0:
                    existing.title(
                        f"语音识别结果 · 用时 {elapsed:.1f} 秒")
                existing.lift()
                existing.attributes('-topmost', topmost)
                self._start_asr_snap_poll(existing)
                if not append:
                    self._focus_main_after_asr()
                return
            except tk.TclError:
                self._asr_preview_win = None
                self._asr_preview_text = None
                self._asr_preview_row = -1
        if existing is not None and not existing.winfo_exists():
            self._asr_preview_win = None
            self._asr_preview_text = None
            self._asr_preview_row = -1

        win = tk.Toplevel(self.win)
        win.title("语音识别结果" + (f" · 用时 {elapsed:.1f} 秒" if elapsed > 0 else ""))
        # 不设 transient，保留系统标题栏的最小化 / 最大化 / 关闭按钮。
        win.resizable(True, True)
        win.configure(bg='#ffffff')
        w, h, x, y = self._asr_preview_geometry()
        win.geometry(f"{w}x{h}")
        win.update_idletasks()
        self._asr_set_outer_pos(win, x, y)
        if topmost:
            try:
                win.attributes('-topmost', True)
            except tk.TclError:
                pass
        try:
            set_window_icon(win)
        except Exception:
            pass
        win.columnconfigure(0, weight=1)
        win.rowconfigure(0, weight=1)

        editor = tk.Text(
            win, wrap='word', undo=True, font=('Microsoft YaHei UI', 11),
            relief='flat', bd=0, highlightthickness=0,
            bg='#ffffff', padx=12, pady=10, width=1, height=1)
        scroll = _SlimScrollbar(win, command=editor.yview)
        editor.configure(yscrollcommand=scroll.set)
        editor.grid(row=0, column=0, sticky='nsew', padx=(10, 0), pady=(8, 8))
        scroll.grid(row=0, column=1, sticky='ns', padx=(0, 6), pady=(8, 8))
        win.columnconfigure(1, minsize=8)
        if key is not None:
            text = self._asr_one_line(text)
        editor.insert('1.0', text)
        self._asr_preview_text = editor
        if key is not None and text:
            self._asr_mark_range(key, '1.0', 'end-1c')
        try:
            win.lift()
        except tk.TclError:
            pass

        def close_preview():
            self._save_asr_preview_geometry(win)
            if self._asr_busy and self._asr_batch_mode:
                self._asr_batch_cancel.set()
                self._asr_preview_closed_by_user = True
                self._set_task_status("正在停止语音识别…", None)
            if self._asr_snap_job is not None:
                try:
                    win.after_cancel(self._asr_snap_job)
                except tk.TclError:
                    pass
                self._asr_snap_job = None
            if self._asr_snap_poll_job is not None:
                try:
                    win.after_cancel(self._asr_snap_poll_job)
                except tk.TclError:
                    pass
                self._asr_snap_poll_job = None
            if getattr(self, '_asr_preview_win', None) is win:
                self._asr_preview_win = None
                self._asr_preview_text = None
                self._asr_preview_row = -1
                self._asr_results = {}
                self._asr_marks = {}
            try:
                win.grab_release()
            except tk.TclError:
                pass
            try:
                win.destroy()
            except tk.TclError:
                pass

        win.protocol('WM_DELETE_WINDOW', close_preview)
        win.bind('<Escape>', lambda _e: close_preview())
        win.bind('<F8>', lambda _e: self._on_asr_overwrite() or 'break')
        win.bind('<F9>', lambda _e: self._on_asr_append() or 'break')
        self._asr_preview_win = win
        self._asr_preview_text = editor
        self._asr_preview_row = row
        self._start_asr_snap_poll(win)
        self._focus_main_after_asr()

    def _focus_main_after_asr(self):
        """识别结果只用于查看；焦点回到字幕表，方便马上试听/操作。"""
        def apply():
            try:
                self.win.focus_force()
                self.tree.focus_set()
            except tk.TclError:
                pass
        try:
            self.win.after_idle(apply)
        except tk.TclError:
            pass

    def export_clip(self):
        """右键“导出片段”：按 设置 → 导出 里的模式/命名/参数直接导出"""
        if not self._confirm_overlap_export('导出片段'):
            return False
        if self._export_job is not None and self._export_job.running:
            self._say("导出片段正在进行，请稍候")
            return
        if self._anki_proc is not None:
            self._say("Anki 导出正在进行，请稍候")
            return
        if not self.video_path or not Path(self.video_path).is_file():
            messagebox.showwarning("导出片段", "请先打开存在的视频或音频文件。", parent=self.win)
            return
        if not self.entries:
            messagebox.showwarning("导出片段", "当前没有字幕可以导出。", parent=self.win)
            return
        sel = sorted(int(x) for x in self.tree.selection())
        if not sel:
            row = self._line_at(self._last_pos)
            if row < 0:
                row = self._primary_row()
            if row >= 0:
                sel = [row]
        sel = [i for i in sel if 0 <= i < len(self.entries)]
        if not sel:
            messagebox.showwarning("导出片段", "没有可导出的字幕行。", parent=self.win)
            return

        mode = self._export_mode_pref()
        naming = self._export_naming_pref()
        crf = self._export_int_pref('export_crf', clip_export.DEFAULT_CRF, 16, 31)
        preset = str(self.get_pref('export_preset', clip_export.DEFAULT_PRESET) or '')
        if preset not in clip_export.PRESET_CHOICES:
            preset = clip_export.DEFAULT_PRESET
        out_root = self._export_dir_pref()
        if not out_root:
            messagebox.showerror("导出片段", "请先在 设置 → 导出 里选择输出目录。", parent=self.win)
            return
        if clip_export.find_tool('ffmpeg') is None or clip_export.find_tool('ffprobe') is None:
            show_ffmpeg_missing(self.win)
            return
        mask_cfg = self._export_mask_config()
        if mode == 'shadowing':
            self._start_shadowing_editor_export(sel, out_root, naming, crf, preset,
                                                mask=mask_cfg)
            return
        # 片段模式会额外合并音频；没有音轨的视频在这一步会失败，提示改用连续切割
        if mode == 'segment' and not clip_export.has_audio_stream(self.video_path):
            self._say("该视频没有音轨，片段切割无法合并音频")
            if not messagebox.askyesno(
                    "导出片段",
                    "这个视频没有音轨，片段切割会在“合并音频”这一步失败。\n\n"
                    "改用连续切割继续导出吗？\n"
                    "（只导一行时结果一样；多行会保留中间内容）",
                    parent=self.win):
                return
            mode = 'continuous'
        try:
            config, meta = clip_export.build_config(
                self.entries, sel, self.video_path, mode=mode, naming=naming,
                crf=crf, preset=preset, output_dir=out_root, mask=mask_cfg)
        except clip_export.ClipExportError as e:
            messagebox.showwarning("导出片段", str(e), parent=self.win)
            return

        try:
            overrides = self._ruby_overrides() if mode in ('segment', 'continuous') else []
        except Exception:
            overrides = []
        self._pending_rule_export = None
        self._pending_rule_export = {
            'mode': mode,
            'entries': [dict(e) for e in self.entries],
            'segments': list(config.get('segments') or []),
            'overrides': overrides,
            'source_srt': self.srt_path,
            'preferred_stem': Path(self.video_path).stem if self.video_path else '',
        } if overrides and mode in ('segment', 'continuous') else None

        mode_text = "片段切割" if mode == 'segment' else "连续切割"
        naming_text = "按序号" if naming == 'index' else "序号+字幕"
        if mode == 'continuous':
            naming_text = "固定 01"
        if meta['count'] > 200 and bool(self.get_pref('export_confirm', True)):
            detail = (
                f"即将导出 {meta['count']} 条（模式：{mode_text}，命名：{naming_text}）。\n"
                f"总时长约 {self._fmt_export_duration(meta['duration'])}，"
                f"编码 CRF {crf} / {preset}。\n"
                f"输出到：{meta['output_dir']}\n\n"
                "数量较多，导出可能需要较长时间，确定开始吗？"
            )
            if not messagebox.askyesno("导出片段", detail, parent=self.win):
                return

        if bool(self.get_pref('export_pause', True)) and self.engine and self.engine.alive:
            try:
                self.engine.command("set_property", "pause", True)
            except Exception:
                pass

        self._export_meta = meta
        self._export_progress_done = 0
        self._export_progress_total = 0
        self._export_phase = 0
        self._export_phases = 0
        self._export_phase_name = ''
        self._export_cancelling = False
        self._export_queue = queue.Queue()
        self._export_job = clip_export.ClipExportJob(config, on_event=self._export_queue.put)
        self._export_job.start()
        if app_temp.fallback_used():
            elog.log("_temp 不可写，导出临时目录已回退到系统临时目录")
        self._say(f"开始导出：{mode_text} / {naming_text} / {meta['count']} 条 / CRF {crf} / {preset}")
        self._set_task_status("准备中 · 00:00", self.cancel_clip_export)
        self._start_export_tick()
        self._schedule_export_poll()

    def _start_shadowing_editor_export(self, sel, out_root, naming, crf, preset,
                                       mask=None):
        from core.shadowing_export import ShadowingParams, EditorShadowingJob
        try:
            repeat = max(1, min(10, int(self.get_pref('export_shadow_repeat', 3))))
            mult = max(0.1, min(10.0, float(self.get_pref('export_shadow_multiplier', 1.5))))
            secs = max(0.1, min(30.0, float(self.get_pref('export_shadow_seconds', 2.5))))
        except (TypeError, ValueError):
            messagebox.showwarning("跟读模式导出", "跟读参数格式不正确，请到 设置 → 导出 检查。",
                                   parent=self.win)
            return
        params = ShadowingParams(
            repeat_count=repeat,
            pause_between_repeats=bool(self.get_pref('export_shadow_pause_between', True)),
            pause_mode=str(self.get_pref('export_shadow_pause_mode', 'multiplier')),
            pause_multiplier=mult,
            pause_seconds=secs,
            show_pause_subtitles=bool(self.get_pref('export_shadow_show_subtitles', True)),
            crf=crf,
            preset=preset,
        )
        err = params.validate()
        if err:
            messagebox.showwarning("跟读模式导出", err, parent=self.win)
            return
        try:
            Path(out_root).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            messagebox.showerror("跟读模式导出", f"无法创建输出目录：{e}", parent=self.win)
            return
        selected_entries = [self.entries[i] for i in sel]
        duration = 0.0
        for e in selected_entries:
            try:
                duration += max(0.0, float(e['end']) - float(e['start']))
            except (KeyError, TypeError, ValueError):
                pass
        if len(sel) > 200 and bool(self.get_pref('export_confirm', True)):
            detail = (f"即将以跟读模式导出 {len(sel)} 条字幕。\n"
                      f"总时长约 {self._fmt_export_duration(duration)}。\n"
                      f"播放 {repeat} 次，停顿：{'句长 × ' + f'{mult:g}' if params.pause_mode == 'multiplier' else f'{secs:g} 秒'}。\n"
                      f"CRF {crf} / {preset}。\n输出到：{out_root}\n\n"
                      "跟读导出耗时较长，确定开始吗？")
            if not messagebox.askyesno("跟读模式导出", detail, parent=self.win):
                return
        if bool(self.get_pref('export_pause', True)) and self.engine and self.engine.alive:
            try:
                self.engine.command("set_property", "pause", True)
            except Exception:
                pass

        self._export_meta = {
            'mode': 'shadowing', 'naming': naming, 'crf': crf, 'preset': preset,
            'count': len(sel), 'total': len(sel), 'duration': duration,
            'output_dir': out_root, 'repeat': repeat, 'pause_mode': params.pause_mode,
            'pause_multiplier': mult, 'pause_seconds': secs,
        }
        self._export_progress_done = 0
        self._export_progress_total = 0
        self._export_phase = 0
        self._export_phases = 0
        self._export_phase_name = ''
        self._export_cancelling = False
        self._export_shadow_pct = 0.0
        self._export_queue = queue.Queue()
        self._export_job = EditorShadowingJob(
            self.entries, sel, self.video_path, params, out_root,
            naming=naming, on_event=self._export_queue.put, mask=mask)
        self._export_job.start()
        self._say(f"开始跟读导出：{len(sel)} 条 / 播放 {repeat} 次 / CRF {crf} / {preset}")
        self._set_task_status("准备中 · 00:00", self.cancel_clip_export)
        self._start_export_tick()
        self._schedule_export_poll()

    def cancel_clip_export(self):
        job = self._export_job
        if job is None:
            return
        self._export_cancelling = True
        self._stop_export_tick()
        self._set_task_status("正在取消…")
        job.cancel()

    def _export_poll(self):
        self._export_poll_job = None
        job = self._export_job
        if job is None:
            return
        done_ev = None
        while True:
            try:
                ev = self._export_queue.get_nowait()
            except queue.Empty:
                break
            typ = ev.get('type')
            if typ == 'done':
                done_ev = ev
            elif typ == 'output':
                if ev.get('output_dir'):
                    job.output_dir = ev['output_dir']
            elif typ == 'progress':
                if ev.get('pct') is not None:
                    self._export_shadow_pct = float(ev.get('pct') or 0)
                    self._render_export_status()
                # 第 5 阶段每 100 条打印“处理进度: i/N”，是真实完成数；
                # 其他 [i/N] 是 worker 开始日志，不能当进度用。
                if ev.get('kind') == 'subtitle':
                    n, total = int(ev.get('done') or 0), int(ev.get('total') or 0)
                    if total:
                        self._export_progress_done = n
                        self._export_progress_total = total
                        self._render_export_status()
            elif typ == 'phase':
                phase, phases = ev.get('phase'), ev.get('phases')
                if phase and phases:
                    self._export_phase = int(phase)
                    self._export_phases = int(phases)
                    self._export_phase_name = self._phase_name_from_line(ev.get('text'), phase)
                    self._export_progress_done = 0
                    self._export_progress_total = 0
                    self._render_export_status()
        if done_ev is not None:
            self._export_finish(done_ev)
        elif job.running:
            self._schedule_export_poll()
        else:
            self._export_finish({'type': 'done', 'rc': -1, 'output_dir': job.output_dir,
                                 'cancelled': False, 'tail': [], 'error': None})

    def _export_result_path(self, out: str) -> str:
        """后端在时间戳目录一级放的成品：视频源是 视频名_video.mp4，音频源是 _audio.mp3"""
        if not out:
            return ''
        try:
            name = Path(self.video_path).stem
            for cand in (Path(out) / f"{name}_video.mp4", Path(out) / f"{name}_audio.mp3",
                         Path(out) / f"{name}_shadowing_video.mp4",
                         Path(out) / f"{name}_shadowing_audio.mp3"):
                if cand.is_file():
                    return str(cand)
        except OSError:
            pass
        return out

    def _apply_pending_rule_export(self, out_dir):
        data = self._pending_rule_export
        self._pending_rule_export = None
        if not data:
            return
        try:
            from ui.editor import export_rules
            res = export_rules.write_remapped_ruby_sidecar(
                data.get('entries') or [],
                data.get('segments') or [],
                data.get('overrides') or [],
                out_dir,
                data.get('source_srt') or '',
                data.get('preferred_stem') or '')
            if res.get('ok'):
                elog.log(f"[片段规则] 已生成 {res.get('path')} "
                         f"mapped={res.get('mapped')} skipped={res.get('skipped')}")
                self._say(f"已生成片段注音规则：{res.get('mapped')} 条")
            else:
                elog.log(f"[片段规则] 未生成：{res.get('reason')} "
                         f"mapped={res.get('mapped')} skipped={res.get('skipped')}")
        except Exception as exc:
            elog.log(f"[片段规则] 映射异常，不影响导出：{exc!r}")

    def _export_finish(self, ev):
        job = self._export_job
        self._export_job = None
        self._export_cancelling = False
        self._stop_export_tick()
        if self._export_poll_job is not None:
            try:
                self.win.after_cancel(self._export_poll_job)
            except tk.TclError:
                pass
            self._export_poll_job = None
        meta = self._export_meta or {}
        if ev.get('count') is not None:
            meta['count'] = int(ev.get('count') or 0)
        if ev.get('skipped') is not None:
            meta['skipped'] = int(ev.get('skipped') or 0)
        count = int(meta.get('count') or 0)
        out = str(ev.get('output_dir') or (job.output_dir if job else '') or '')
        tail = [str(x) for x in (ev.get('tail') or [])]
        cancelled = bool(ev.get('cancelled'))
        rc = ev.get('rc')
        err = ev.get('error')
        self._export_meta = None
        if cancelled:
            self._pending_rule_export = None
            self._set_task_status("已取消")
            self._say("导出已取消，已生成的文件保留在原处")
        elif err:
            self._pending_rule_export = None
            self._set_task_status("失败")
            self._say(f"导出失败：{err}")
            messagebox.showerror("导出片段", f"导出失败：\n{err}\n\n" + "\n".join(tail[-10:]),
                                 parent=self.win)
        elif rc == 0:
            self._apply_pending_rule_export(out)
            elapsed = ev.get('elapsed')
            try:
                elapsed_text = self._fmt_export_elapsed(elapsed)
            except Exception:
                elapsed_text = '—'
            self._set_task_status(f"完成 {count} 段 · {elapsed_text}")
            self._say(f"导出完成：{count} 段 → {self._export_result_path(out)}")
            summary = self._export_summary_text(meta, out, elapsed)
            if out:
                if messagebox.askyesno(
                        "导出片段完成",
                        summary + "\n\n是否打开输出目录？",
                        parent=self.win):
                    self._open_export_dir(out)
            else:
                messagebox.showinfo("导出片段完成", summary, parent=self.win)
        else:
            self._pending_rule_export = None
            self._set_task_status("失败")
            body = "\n".join(tail[-15:]) or f"后端返回码 {rc}"
            self._say("导出失败，详见提示")
            messagebox.showerror("导出片段", "导出失败：\n\n" + body, parent=self.win)
        self._schedule_task_status_clear()

    def _open_export_dir(self, path: str):
        if not path:
            return
        try:
            if os.name == 'nt':
                os.startfile(path)          # noqa: S606  Windows 专用
            else:
                subprocess.Popen(['xdg-open', path], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        except Exception as e:
            self._say(f"打开输出目录失败：{e}")

    # ---------- 导到 Anki ----------
    def _anki_config_path(self):
        # 仅用于第一次从旧的 config.json 迁移；之后全部用设置里的 anki_config
        base = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[3]
        return base / 'config.json'

    @staticmethod
    def _strip_json_comments(text):
        lines = []
        for line in text.split('\n'):
            in_string = False
            cut = -1
            for i, ch in enumerate(line):
                if ch == '"' and (i == 0 or line[i - 1] != '\\'):
                    in_string = not in_string
                elif not in_string:
                    if line[i:i + 2] == '//':
                        cut = i
                        break
                    if ch == '#':
                        cut = i
                        break
            lines.append(line[:cut].rstrip() if cut >= 0 else line)
        return '\n'.join(lines)

    def _read_legacy_anki_config(self):
        p = self._anki_config_path()
        try:
            text = p.read_text(encoding='utf-8-sig')
            data = json.loads(self._strip_json_comments(text))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _normalize_anki_config(self, cfg):
        cfg = cfg if isinstance(cfg, dict) else {}
        out = dict(ANKI_DEFAULT_CONFIG)
        out['field'] = dict(ANKI_DEFAULT_CONFIG['field'])
        for key in ('anki_connect_url', 'deck_name', 'model_name', 'extraction_mode', 'video_preset', 'audio_bitrate'):
            val = cfg.get(key)
            if val not in (None, ''):
                out[key] = str(val)
        out['anki_connect_url'] = (out['anki_connect_url'] or ANKI_DEFAULT_CONFIG['anki_connect_url']).rstrip('/')
        for key, lo, hi in (('video_crf', 0, 51), ('snapshot_quality', 1, 31)):
            try:
                out[key] = max(lo, min(hi, int(cfg.get(key, out[key]))))
            except (TypeError, ValueError):
                pass
        if isinstance(cfg.get('field'), dict):
            for k in list(out['field'].keys()):
                if k in cfg['field']:
                    out['field'][str(k)] = str(cfg['field'].get(k) or '').strip()
        out['mask_hard_subs'] = bool(cfg.get('mask_hard_subs', False))
        out['show_window'] = False
        return out

    def anki_config(self):
        cfg = self._prefs.get('anki_config')
        if not isinstance(cfg, dict):
            cfg = self._normalize_anki_config(self._read_legacy_anki_config())
            self.set_pref('anki_config', cfg)          # 旧 config.json 只迁移一次
        return self._normalize_anki_config(cfg)

    def save_anki_config(self, cfg):
        cfg = self._normalize_anki_config(cfg)
        self.set_pref('anki_config', cfg)
        return cfg

    def _anki_command(self, batch_path, log_path):
        if getattr(sys, 'frozen', False):
            return [sys.executable, '--anki-batch', str(batch_path), '--anki-log', str(log_path)]
        main_py = Path(__file__).resolve().parents[2] / 'main.py'
        return [sys.executable, str(main_py), '--anki-batch', str(batch_path),
                '--anki-log', str(log_path)]

    @staticmethod
    def _anki_ass_seconds(value):
        try:
            h, m, rest = str(value).split(':')
            return int(h) * 3600 + int(m) * 60 + float(rest)
        except Exception:
            return 0.0

    @staticmethod
    def _anki_k1_to_html(text):
        """把 ASS karaoke 的 word|<reading 转成 Anki 可显示的 <ruby>。"""
        raw = str(text or '')
        out, last = [], 0
        for m in re.finditer(r'(?:\{\\k1\})?([^|{\s]+)\|<([^{}]+)\{\\k1\}', raw):
            plain = re.sub(r'\{[^}]*\}', '', raw[last:m.start()])
            out.append(html.escape(plain, quote=False))
            word = html.escape(m.group(1), quote=False)
            reading = html.escape(m.group(2), quote=False)
            out.append(f'<ruby>{word}<rt>{reading}</rt></ruby>')
            last = m.end()
        tail = re.sub(r'\{[^}]*\}', '', raw[last:])
        out.append(html.escape(tail, quote=False))
        return ''.join(out).replace('\\N', '<br>')

    def _anki_parse_calibrated_ass(self, path):
        rows, trans = [], []
        try:
            text = Path(path).read_text(encoding='utf-8-sig', errors='replace')
        except Exception as exc:
            raise RuntimeError(f'无法读取校对版音标缓存：{exc}')
        for raw in text.splitlines():
            if not raw.startswith(('Comment:', 'Dialogue:')):
                continue
            parts = raw.split(',', 9)
            if len(parts) < 10:
                continue
            style, body = parts[3].strip(), parts[9]
            start = round(self._anki_ass_seconds(parts[1]), 2)
            end = round(self._anki_ass_seconds(parts[2]), 2)
            if raw.startswith('Comment:') and parts[8].strip().lower() == 'karaoke':
                if 'template' in body or '{$' in body or (start == 0 and end == 0):
                    continue
                rows.append({'start': start, 'end': end, 'text': body})
            elif 'ZH' in style.upper() and body.strip():
                # 校对版 ASS 的译文可能带 {\an2\pos(...)} 布局标签；
                # 导到 Anki 只保留正文，ruby 行保持原样。
                _tr_text = re.sub(r'\{[^}]*\}', '', body.replace('\\N', ' ')).strip()
                trans.append({'start': start, 'end': end, 'text': _tr_text})
        rows.sort(key=lambda r: (r['start'], r['end']))
        return rows, trans

    def _anki_prepare_ruby(self):
        """按最新校对缓存生成每行 Ruby；失败时抛异常，不静默退回普通文本。"""
        if not self.entries:
            raise RuntimeError('没有可导出的字幕')
        self._ensure_ruby_ass()
        deadline = time.time() + 30.0
        while self._ruby_generating and time.time() < deadline and not self._closed:
            try:
                self.win.update()
            except tk.TclError:
                break
            time.sleep(0.03)
        if self._ruby_generating:
            raise RuntimeError('音标缓存仍在更新，请稍后再试')
        path = self._current_export_ass_source()
        if not path:
            raise RuntimeError('当前没有校对版音标缓存，请先生成音标')
        rows, trans = self._anki_parse_calibrated_ass(path)
        if not rows:
            raise RuntimeError('校对版音标缓存里没有 karaoke 行')
        return rows, trans

    @staticmethod
    def _anki_find_row(rows, start, end):
        target_start, target_end = round(float(start), 2), round(float(end), 2)
        for row in rows:
            if row['start'] == target_start and row['end'] == target_end:
                return row
        for row in rows:
            if row['start'] < target_end - 0.001 and row['end'] > target_start + 0.001:
                return row
        return None

    @staticmethod
    def _anki_translation(trans, start, end):
        target_start, target_end = round(float(start), 2), round(float(end), 2)
        exact = [tr for tr in trans
                 if tr['start'] == target_start and tr['end'] == target_end]
        picked = exact or [tr for tr in trans
                           if tr['start'] < target_end - 0.001
                           and tr['end'] > target_start + 0.001]
        picked.sort(key=lambda tr: (tr['start'], tr['end']))
        return ' '.join(tr['text'] for tr in picked if tr['text'])

    def export_to_anki(self):
        """右键“导到Anki”：选中行（没选中用播放头所在行）→ 音频/截图/WebM → Anki。"""
        if not self._confirm_overlap_export('导到Anki'):
            return False
        if self._anki_proc is not None:
            self._say("Anki 导出正在进行，请稍候")
            return
        if self._export_job is not None:
            self._say("导出片段正在进行，请稍候")
            return
        if not self.video_path or not Path(self.video_path).exists():
            messagebox.showwarning("导到Anki", "请先打开存在的视频文件。", parent=self.win)
            return
        sel = sorted(int(x) for x in self.tree.selection())
        if not sel:
            row = self._line_at(self._last_pos)
            if row < 0:
                row = self._primary_row()
            if row >= 0:
                sel = [row]
        sel = [i for i in sel if 0 <= i < len(self.entries)]
        if not sel:
            messagebox.showwarning("导到Anki", "没有可导出的字幕行。", parent=self.win)
            return
        cfg = self.anki_config()
        if not str(cfg.get('deck_name', '')).strip() or not str(cfg.get('model_name', '')).strip():
            messagebox.showerror("导到Anki", "请先在 设置 → Anki 里填写牌组名称和模板名称。", parent=self.win)
            return
        if not find_tool('ffmpeg'):
            show_ffmpeg_missing(self.win)
            return

        send_ruby = bool(self.get_pref('anki_send_ruby', False))
        mask_cfg = None
        if bool(cfg.get('mask_hard_subs', False)):
            try:
                mask_cfg = self._subtitle_mask_config()
            except Exception as exc:
                elog.log(f'Anki 遮挡参数读取失败: {exc!r}')
        ruby_rows, ruby_trans = ([], [])
        if send_ruby:
            try:
                ruby_rows, ruby_trans = self._anki_prepare_ruby()
            except Exception as ex:
                messagebox.showerror('导到Anki', f'生成注音 Ruby 失败：\n{ex}',
                                     parent=self.win)
                return

        tasks = []
        run_dir = None
        try:
            # 上次异常退出/崩溃留下的 vsa_anki_* 直接清掉，不必等 24 小时
            try:
                app_temp.sweep_inactive()
            except Exception:
                pass
            run_dir = app_temp.new_dir('vsa_anki_')
            if app_temp.fallback_used():
                elog.log("_temp 不可写，Anki 临时目录已回退到系统临时目录")
            video_name = Path(self.video_path).stem
            for n, i in enumerate(sel, 1):
                e = self.entries[i]
                start_ms = int(round(float(e['start']) * 1000))
                end_ms = int(round(float(e['end']) * 1000))
                if end_ms <= start_ms:
                    continue
                p, s = self._split_text(e['text'])
                if send_ruby:
                    row = self._anki_find_row(ruby_rows, e['start'], e['end'])
                    if row is None:
                        raise RuntimeError(f'第 {i + 1} 行在最新校对缓存中找不到对应音标')
                    start_ms = int(round(row['start'] * 1000))
                    end_ms = int(round(row['end'] * 1000))
                    ruby_text = self._anki_k1_to_html(row['text']).strip()
                    translation = self._anki_translation(
                        ruby_trans, row['start'], row['end']).strip()
                    meaning = (ruby_text + '\\N' + translation
                               if translation else ruby_text)
                else:
                    meaning = p.strip()
                    if s.strip():
                        meaning = meaning + '\\N' + s.strip() if meaning else s.strip()
                tasks.append({
                    'video_name': video_name,
                    'start_time': start_ms,
                    'end_time': end_ms,
                    'meaning': meaning,
                    'audio': str(run_dir / f'aegisub_audio_temp_{n}.mp3'),
                    'snapshot': str(run_dir / f'aegisub_snapshot_temp_{n}.jpg'),
                    'video': str(run_dir / f'aegisub_video_temp_{n}.webm'),
                    'input_file': str(Path(self.video_path).resolve()),
                    'mask': mask_cfg,
                })
            if not tasks:
                raise RuntimeError("选中的字幕行没有有效时间范围")
            batch_path = run_dir / 'anki_batch.json'
            batch_path.write_text(json.dumps({'config': cfg, 'tasks': tasks},
                                             ensure_ascii=False, indent=2), encoding='utf-8')
            log_path = run_dir / 'anki.log'
            proc = subprocess.Popen(
                self._anki_command(batch_path, log_path),
                cwd=str(run_dir),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
            )
        except Exception as ex:
            try:
                shutil.rmtree(str(run_dir), ignore_errors=True)
            except Exception:
                pass
            messagebox.showerror("导到Anki", f"启动失败：\n{ex}", parent=self.win)
            return

        self._anki_proc = proc
        self._anki_run_dir = run_dir
        self._anki_batch_path = batch_path
        self._anki_log_path = log_path
        self._anki_total = len(tasks)
        self._anki_last_stage = None
        self._anki_stage = None
        self._anki_started = time.time()
        self._say(f"正在导到 Anki：{len(tasks)} 行…")
        self._set_task_status("Anki 准备中 · 00:00", self.cancel_anki_export)
        self._anki_status_job = self.win.after(250, self._anki_poll)

    def _anki_read_progress(self):
        if not self._anki_batch_path:
            return {}
        p = self._anki_batch_path.with_name(self._anki_batch_path.stem + '.progress.json')
        try:
            return json.loads(p.read_text(encoding='utf-8'))
        except Exception:
            return {}

    def _anki_clock(self) -> str:
        try:
            started = float(self._anki_started or 0)
        except (TypeError, ValueError):
            started = 0.0
        return self._fmt_export_clock(time.time() - started if started else 0.0)

    def _anki_poll(self):
        self._anki_status_job = None
        proc = self._anki_proc
        if proc is None:
            return
        info = self._anki_read_progress()
        stage = info.get('stage')
        if stage:
            self._anki_stage = stage
        clock = self._anki_clock()
        if stage == 'validate':
            if self._anki_last_stage != 'validate':
                self._anki_last_stage = 'validate'
                self._say('正在验证 Anki 牌组、模板和字段…')
            self._set_task_status(f"Anki 验证中 · {clock}", self.cancel_anki_export)
        elif stage == 'extract':
            msg = info.get('message') or f"正在提取媒体 {info.get('index', 0)}/{info.get('total', self._anki_total)}"
            try:
                idx = int(info.get('index', 0) or 0)
            except (TypeError, ValueError):
                idx = 0
            try:
                total = int(info.get('total', self._anki_total) or self._anki_total)
            except (TypeError, ValueError):
                total = self._anki_total
            self._set_task_status(f"Anki 提取 {idx}/{total} · {clock}", self.cancel_anki_export)
            if msg != self._anki_last_stage:
                self._anki_last_stage = msg
                self._say(msg)
        elif stage == 'anki':
            if self._anki_last_stage != 'anki':
                self._anki_last_stage = 'anki'
                self._say('媒体提取完成，正在上传并建卡…')
            self._set_task_status(f"Anki 建卡中 · {clock}", self.cancel_anki_export)
        elif stage == 'done':
            self._set_task_status(f"Anki 收尾中 · {clock}", self.cancel_anki_export)
        elif stage == 'error':
            self._set_task_status(f"Anki 失败 · {clock}", self.cancel_anki_export)
        else:
            self._set_task_status(f"Anki 准备中 · {clock}", self.cancel_anki_export)
        if proc.poll() is not None:
            self._anki_finish(proc.returncode)
        else:
            self._anki_status_job = self.win.after(300, self._anki_poll)

    @staticmethod
    def _anki_duration(seconds):
        try:
            sec = max(0, int(float(seconds or 0)))
        except Exception:
            sec = 0
        if sec <= 0:
            return "0秒"
        h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
        if h:
            return f"{h}小时{m}分{s}秒"
        if m:
            return f"{m}分{s}秒"
        return f"{s}秒"

    def _anki_duplicate_text(self, info):
        d = info.get('duplicates') or {}
        count = int(d.get('count') or 0)
        if count <= 0:
            return ""
        lines = [f"发现 {count} 张重复卡片:"]
        for it in (d.get('items') or []):
            try:
                lines.append(f"  #{int(it.get('index'))}: {it.get('range')}")
            except Exception:
                continue
        more = int(d.get('more') or 0)
        if more:
            lines.append(f"  ... 还有 {more} 张")
        return "\n".join(lines)

    def _anki_params_text(self, info):
        parts = []
        deck = info.get('deck') or ''
        model = info.get('model') or ''
        if deck:
            parts.append(f"牌组: {deck}")
        if model:
            parts.append(f"模板: {model}")
        mode = info.get('mode') or info.get('extraction_mode') or ''
        if mode:
            parts.append(f"提取模式: {mode}")
        url = info.get('anki_url') or ''
        if url:
            parts.append(f"AnkiConnect: {url}")
        crf = info.get('video_crf')
        preset = info.get('video_preset') or ''
        if crf not in (None, '') or preset:
            parts.append(f"视频: CRF {crf} / {preset}")
        bitrate = info.get('audio_bitrate') or ''
        quality = info.get('snapshot_quality')
        if bitrate or quality not in (None, ''):
            parts.append(f"音频码率: {bitrate} / 截图质量: {quality}")
        return "\n".join(parts)

    def _anki_result_text(self, info):
        success = int(info.get('success', 0) or 0)
        total = int(info.get('total', self._anki_total) or self._anki_total)
        fail = max(0, total - success)
        lines = ["批量处理完成", "",
                 f"成功: {success} 张卡片",
                 f"失败: {fail} 张卡片",
                 f"总计: {total} 张卡片"]
        if info.get('elapsed') is not None:
            lines.append(f"制卡用时: {self._anki_duration(info.get('elapsed'))}")
        if info.get('total_elapsed') is not None:
            lines.append(f"总用时: {self._anki_duration(info.get('total_elapsed'))}（含媒体提取）")
        params = self._anki_params_text(info)
        if params:
            lines += ["", "参数:", params]
        dup = self._anki_duplicate_text(info)
        if dup:
            lines += ["", dup]
        if fail > 0:
            lines += ["", "部分卡片创建失败，请检查:",
                      "1. Anki是否正在运行",
                      "2. AnkiConnect是否已安装并启用",
                      "3. 设置 → Anki 的牌组/模板/字段是否正确",
                      "4. 是否有部分卡片重复制卡"]
        return "\n".join(lines)

    def _anki_error_text(self, info):
        msg = info.get('message') or '制卡失败，请检查 Anki / AnkiConnect / config.json。'
        lines = ["制卡失败", "", msg]
        if info.get('ffmpeg_missing'):
            lines += ["", "错误：未找到 FFmpeg", "",
                      "请按照以下步骤安装 FFmpeg:", "",
                      "方法1: 使用包管理器",
                      "  Windows (Chocolatey): choco install ffmpeg", "",
                      "方法2: 手动下载（推荐）",
                      "  1. 访问 https://ffmpeg.org/download.html",
                      "  2. 下载适合本系统的 FFmpeg",
                      "  3. 解压并把 ffmpeg.exe 所在目录加入系统 PATH", "",
                      "方法3: 便携版",
                      "  把 ffmpeg.exe 所在目录加入系统 PATH 后重启本程序"]
        lines += ["", "请检查:",
                  "1. Anki是否正在运行",
                  "2. AnkiConnect插件是否已安装并启用",
                  f"3. 牌组名称是否正确: {info.get('deck') or '(未知)'}",
                  f"4. 模板名称是否正确: {info.get('model') or '(未知)'}"]
        url = info.get('anki_url') or ''
        if url:
            lines.append(f"5. AnkiConnect 地址: {url}")
        dup = self._anki_duplicate_text(info)
        if dup:
            lines += ["", dup]
        return "\n".join(lines)

    def cancel_anki_export(self):
        """状态栏“取消”：建卡阶段先警告，其余阶段直接中止"""
        if self._anki_proc is None:
            return
        if self._anki_stage == 'anki':
            if not messagebox.askyesno(
                    "取消 Anki 导出",
                    "卡片已经提交给 Anki 建卡，取消可能导致部分卡片已创建且不会自动删除。\n\n"
                    "已经复制的媒体也可能留在 Anki 媒体库，之后可在 Anki 里用 "
                    "“工具 → 检查媒体 → 删除未使用”处理。\n\n"
                    "确定取消吗？",
                    parent=self.win):
                return
        clock = self._anki_clock()
        self._cancel_anki_job()
        self._say("Anki 导出已取消")
        self._set_task_status(f"Anki 已取消 · {clock}")
        self._schedule_task_status_clear()

    def _anki_finish(self, code):
        if self._anki_status_job is not None:
            try:
                self.win.after_cancel(self._anki_status_job)
            except tk.TclError:
                pass
            self._anki_status_job = None
        info = self._anki_read_progress()
        clock = self._anki_clock()
        run_dir = self._anki_run_dir
        log_path = self._anki_log_path
        self._anki_proc = None
        self._anki_run_dir = None
        self._anki_batch_path = None
        self._anki_log_path = None
        self._anki_stage = None
        self._anki_started = 0.0
        if info.get('stage') == 'done':
            success = int(info.get('success', 0) or 0)
            total = int(info.get('total', self._anki_total) or self._anki_total)
            self._say(f"Anki 完成：成功 {success}/{total}")
            self._set_task_status(f"Anki 完成 · {clock}")
            messagebox.showinfo("批量处理完成", self._anki_result_text(info), parent=self.win)
        else:
            self._say('Anki 导出失败，详见提示')
            self._set_task_status(f"Anki 失败 · {clock}")
            messagebox.showerror("制卡失败", self._anki_error_text(info), parent=self.win)
        self._schedule_task_status_clear()
        if run_dir is not None:
            app_temp.cleanup(run_dir)

    def _cancel_anki_job(self):
        if self._anki_status_job is not None:
            try:
                self.win.after_cancel(self._anki_status_job)
            except tk.TclError:
                pass
            self._anki_status_job = None
        proc = self._anki_proc
        if proc is not None and proc.poll() is None:
            try:
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    proc.terminate()
            except Exception:
                pass
        run_dir = self._anki_run_dir
        self._anki_proc = None
        self._anki_run_dir = None
        self._anki_batch_path = None
        self._anki_log_path = None
        self._anki_stage = None
        self._anki_last_stage = None
        self._anki_started = 0.0
        if run_dir is not None:
            app_temp.cleanup(run_dir)

    # ---------- 字幕行循环 ----------
    # mpv 的 A-B 循环负责每一句里的反复回跳（回跳点由 mpv 内部保证精确）；
    # 编辑器只在“一句播完”的那一刻出手：跳到下一句开头并给它重设 A-B（顺便跳过两句之间的空隙）。
    def loop_count_pref(self):
        """设置里的“循环次数”：None = 无限（填 0），否则 1~999（播放几遍）"""
        v = self._prefs.get('loop_count')
        if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 999:
            return v
        return None

    def pause_at_end_pref(self) -> bool:
        return bool(self._prefs.get('pause_at_end', False))

    def pause_subtitle_visible_pref(self) -> bool:
        """句尾暂停固定显示字幕。旧 pause_subtitle_visible 已废弃（隐藏不稳定）。"""
        return True

    # ---------- 跟读循环参数（与导出跟读分开保存） ----------
    def follow_repeat_pref(self) -> int:
        """右键跟读循环：每句播放几次（1~999，默认 3）。"""
        try:
            n = int(self._prefs.get('follow_repeat', 3))
        except (TypeError, ValueError):
            n = 3
        return max(1, min(999, n))

    def follow_loop_pref(self) -> bool:
        """跟读完整一轮后是否从头循环；默认关闭。"""
        return bool(self._prefs.get('follow_loop', False))

    def follow_pause_between_pref(self) -> bool:
        return bool(self._prefs.get('follow_pause_between', True))

    def follow_pause_mode_pref(self) -> str:
        mode = str(self._prefs.get('follow_pause_mode', 'multiplier') or '')
        return mode if mode in ('multiplier', 'fixed') else 'multiplier'

    def follow_pause_multiplier_pref(self) -> float:
        try:
            v = float(self._prefs.get('follow_pause_multiplier', 1.5))
        except (TypeError, ValueError):
            v = 1.5
        return max(0.1, min(10.0, v))

    def follow_pause_seconds_pref(self) -> float:
        try:
            v = float(self._prefs.get('follow_pause_seconds', 2.5))
        except (TypeError, ValueError):
            v = 2.5
        return max(0.1, min(30.0, v))

    def follow_show_pause_subtitles_pref(self) -> bool:
        return bool(self._prefs.get('follow_show_pause_subtitles', True))

    def _follow_gap_seconds(self, a: float, b: float) -> float:
        # 与导出跟读保持一致：关闭“每次播放后停顿”时，句尾（最后一遍）
        # 仍然保留一次停顿，再进入下一句；开启时每遍后都停顿。
        p = self._preview
        if p is not None and p.get('follow'):
            repeat = max(1, int(p.get('follow_repeat') or 1))
            idx = max(0, int(p.get('idx') or 0))
            is_last_repeat = (idx % repeat) == (repeat - 1)
            if not self.follow_pause_between_pref() and not is_last_repeat:
                return 0.0
        if self.follow_pause_mode_pref() == 'fixed':
            return self.follow_pause_seconds_pref()
        return max(0.0, (float(b) - float(a)) * self.follow_pause_multiplier_pref())

    def _follow_gap_how(self) -> str:
        if self.follow_pause_mode_pref() == 'fixed':
            return f"{self.follow_pause_seconds_pref():g} 秒"
        return f"{self.follow_pause_multiplier_pref():g}× 本句时长"

    def _follow_gap_desc(self) -> str:
        if not self.follow_pause_between_pref():
            return f"仅句尾 {self._follow_gap_how()}"
        return self._follow_gap_how()

    def _follow_active(self) -> bool:
        return bool((self._preview is not None and self._preview.get('follow'))
                    or self._follow_ab is not None)

    def _follow_progress_text(self, p=None) -> str:
        if p is None:
            p = self._preview if self._preview is not None else self._follow_ab
        if p is not None and p is self._follow_ab:
            repeat = max(1, int(p.get('follow_repeat') or 1))
            total = max(1, len(p.get('rows') or []))
            row_idx = min(total - 1, int(p.get('idx') or 0))
            pass_idx = max(1, min(repeat, int(p.get('ab_pass') or 1)))
            prefix = "跟读选中行" if p.get('auto_exit') else "跟读循环"
            return f"{prefix} {row_idx + 1}/{total} · 第 {pass_idx}/{repeat} 遍"
        if not p or not p.get('follow'):
            return ''
        repeat = max(1, int(p.get('follow_repeat') or 1))
        total = max(1, int(p.get('follow_total') or 1))
        expanded_idx = int(p.get('idx') or 0)
        row_idx = min(total - 1, expanded_idx // repeat)
        pass_idx = expanded_idx % repeat + 1
        prefix = "跟读选中行" if p.get('follow_auto_exit') else "跟读循环"
        return f"{prefix} {row_idx + 1}/{total} · 第 {pass_idx}/{repeat} 遍"

    def _follow_gap_prefix(self, p=None) -> str:
        p = p or self._preview
        if not p or not p.get('follow'):
            return ''
        repeat = max(1, int(p.get('follow_repeat') or 1))
        total = max(1, int(p.get('follow_total') or 1))
        idx = min(total * repeat - 1, max(0, int(p.get('idx') or 0)))
        row_idx = idx // repeat
        pass_idx = idx % repeat + 1
        return f"{self._follow_progress_text(p)} · {row_idx + 1} 条中的第 {pass_idx} 遍"

    def follow_selected_rows(self, _e=None):
        """右键/菜单：只跟读选中行，顺序和“循环选中行”一致。"""
        sel = sorted(int(x) for x in self.tree.selection())
        if not sel:
            self._say("请先选中要跟读的行")
            return 'break'
        sel = [i for i in sel if 0 <= i < len(self.entries)
               and self._row_visible_for_filter(i)]
        if not sel:
            return 'break'
        elog.log(f"跟读选中行 rows={sel[:8]}{'…' if len(sel) > 8 else ''}")
        return self._start_follow_loop(rows_override=sel, auto_exit=True)

    def _follow_auto_exit(self) -> bool:
        if self._follow_ab is not None:
            return bool(self._follow_ab.get('auto_exit'))
        if self._preview is not None and self._preview.get('follow'):
            return bool(self._preview.get('follow_auto_exit'))
        return False

    def _preview_exit_label(self) -> str:
        """当前播放模式的退出状态文案；没有按段模式时返回空串。"""
        if self._follow_ab is not None:
            return "跟读选中行" if self._follow_ab.get('auto_exit') else "跟读循环"
        if self._preview is not None:
            if self._preview.get('follow'):
                return "跟读选中行" if self._preview.get('follow_auto_exit') else "跟读循环"
            return "循环选中行"
        return ""

    def _follow_loop_rows(self, start: int):
        """跟读循环的范围：从当前行走表尾；勾选循环时再回到第一行。"""
        rows = self._visible_rows()
        if not rows:
            return []
        if start not in rows:
            start = self._nearest_visible_row(start)
            if start < 0:
                return []
        idx = rows.index(start)
        if self.follow_loop_pref():
            return rows[idx:] + rows[:idx]
        return rows[idx:]

    def _follow_start_row(self) -> int:
        n = len(self.entries)
        if n <= 0:
            return -1
        i = self._primary_row()
        if 0 <= i < n and self._row_visible_for_filter(i):
            return i
        i = self._line_at(self._last_pos)
        if 0 <= i < n:
            return i
        i = self._next_line_after(self._last_pos)
        if 0 <= i < n:
            return i
        rows = self._visible_rows()
        return rows[-1] if rows else -1

    def _start_follow_loop(self, rows_override=None, auto_exit=False):
        """在字幕列表里开始跟读循环：播放→停顿→下一遍/下一句，不导出任何文件。"""
        if self._follow_active():
            self._stop_follow_loop()
            return 'break'
        eng = self.engine
        if not (eng and eng.alive and self.video_path):
            self._say("请先打开视频再开始跟读")
            return 'break'
        if rows_override is not None:
            rows = [int(x) for x in rows_override]
        elif auto_exit:
            sel = sorted(int(x) for x in self.tree.selection())
            if not sel:
                rows = self._visible_rows()
            else:
                rows = sel
        else:
            rows = self._follow_loop_rows(self._follow_start_row())
        rows = [i for i in rows if 0 <= i < len(self.entries)
                and self._row_visible_for_filter(i)]
        if not rows:
            self._say("没有未掌握的字幕行可跟读")
            return 'break'
        try:
            segs = [(float(self.entries[i]['start']), float(self.entries[i]['end'])) for i in rows]
        except (KeyError, TypeError, ValueError):
            self._say("字幕时间格式不正确，无法跟读")
            return 'break'
        if any(b <= a for a, b in segs):
            self._say("存在无效的字幕时间，无法跟读")
            return 'break'

        # 跟读使用自己的状态机，暂停普通字幕行循环；退出时恢复原设置。
        restore_loop = bool(self.loop_on)
        self._stop_f6_audio()
        self._cancel_preview()
        self._cancel_gap()
        self._cancel_once_clear()
        self._clear_loop()
        self._end_paused = False
        self._once_wait = False
        self.loop_on = False
        try:
            if getattr(self, '_loop_var', None) is not None:
                self._loop_var.set(False)
        except tk.TclError:
            pass

        repeat = self.follow_repeat_pref()
        follow_loop = self.follow_loop_pref()
        if not self.follow_pause_between_pref():
            self._start_follow_ab(rows, segs, repeat, follow_loop, restore_loop,
                                  auto_exit=auto_exit)
            return 'break'
        expanded_rows = [row for row in rows for _ in range(repeat)]
        expanded_segs = [seg for seg in segs for _ in range(repeat)]
        self._preview = {
            'rows': expanded_rows,
            'segs': expanded_segs,
            'idx': 0,
            'pass': 1,
            'n': None if follow_loop else 1,
            'native': False,
            'follow': True,
            'follow_loop': follow_loop,
            'follow_rows': list(rows),
            'follow_total': len(rows),
            'follow_repeat': repeat,
            'follow_restore_loop': restore_loop,
            'follow_auto_exit': bool(auto_exit),
        }
        elog.log(f"[跟读] start rows={rows} repeat={repeat} "
                 f"auto_exit={bool(auto_exit)} "
                 f"pause_between={self.follow_pause_between_pref()} "
                 f"mode={self.follow_pause_mode_pref()} "
                 f"mult={self.follow_pause_multiplier_pref():g} "
                 f"secs={self.follow_pause_seconds_pref():g} "
                 f"show_sub={self.follow_show_pause_subtitles_pref()} "
                 f"loop={follow_loop} restore_loop={restore_loop}")
        self._preview_enter(0)
        mode_text = "循环" if follow_loop else "单次"
        self._say(f"{self._follow_progress_text()} · 播放 {repeat} 次/句 · "
                  f"{mode_text} · 停顿 {self._follow_gap_desc()}；Ctrl+Shift+L 退出")
        return 'break'

    def _retarget_follow_loop(self, row: int):
        """跟读循环中点其他行：重建从该行开始的序列并继续跟读。"""
        rows = self._follow_loop_rows(row)
        if not rows:
            return False
        self._stop_follow_loop()
        self._drop_draft_if_other_row(row)
        self._maybe_clear_interval_edit_for_row(row)
        self.timeline.select(row)
        try:
            a, b = self.timeline._current_range(row)
            self.timeline.ensure_range_visible(a, b)
        except Exception:
            pass
        self._follow_retarget_at = time.time()
        elog.log(f"[跟读] retarget loop row={row + 1} rows={rows[:8]}"
                 f"{'…' if len(rows) > 8 else ''}")
        self._start_follow_loop(rows_override=rows, auto_exit=False)
        return True

    def _stop_follow_loop(self):
        if not self._follow_active():
            return 'break'
        if self._follow_ab is not None:
            return self._stop_follow_ab()
        label = "跟读选中行" if self._follow_auto_exit() else "跟读循环"
        elog.log("[跟读] stop by user")
        self._cancel_preview()
        self._say(f"{label}已退出")
        return 'break'

    # ---------- 跟读：不逐遍停顿，用 mpv 原生 A-B 循环避免重复 seek 闪烁 ----------
    def _start_follow_ab(self, rows, segs, repeat, loop, restore_loop, auto_exit=False):
        self._follow_ab = {
            'rows': list(rows),
            'segs': list(segs),
            'idx': 0,
            'follow_repeat': repeat,
            'follow_loop': bool(loop),
            'follow_restore_loop': bool(restore_loop),
            'auto_exit': bool(auto_exit),
            'ab_pass': 1,
            'seen': False,
            'waiting': False,
            'finished': False,
        }
        elog.log(f"[跟读] start-ab rows={rows} repeat={repeat} "
                 f"loop={bool(loop)} auto_exit={bool(auto_exit)} "
                 f"restore_loop={bool(restore_loop)}")
        mode_text = "循环" if loop else "单次"
        self._follow_ab_enter(0)
        self._say(f"{self._follow_progress_text()} · 播放 {repeat} 次/句 · "
                  f"{mode_text} · 停顿 {self._follow_gap_desc()}；Ctrl+Shift+L 退出")

    def _follow_ab_enter(self, idx):
        p = self._follow_ab
        if not p:
            return
        eng = self.engine
        if not (eng and eng.alive):
            self._follow_ab = None
            return
        p['idx'] = idx
        p['ab_pass'] = 1
        p['seen'] = False
        p['waiting'] = False
        p['finished'] = False
        row = p['rows'][idx]
        a, b = p['segs'][idx]
        repeat = max(1, int(p.get('follow_repeat') or 1))
        count = "inf" if repeat <= 0 else max(0, repeat - 1)
        eng.stop_at = None
        eng.stopped_at = None
        eng.loops_left = None
        eng.command("set_property", "ab-loop-count", count)
        eng.command("set_property", "ab-loop-a", a)
        eng.command("set_property", "ab-loop-b", b)
        eng.command("set_property", "pause", True)
        eng.command("seek", a, "absolute+exact")
        self._seek_guard = (a, time.time() + SEEK_GUARD_S)
        self._last_pos = a
        self._hl_hold = time.time() + 0.3
        self.timeline.hold_active = row
        self.timeline.hold_playhead = None
        self.timeline.set_playhead(a)
        self.timeline.request_redraw()
        eng.command("set_property", "pause", False)
        self._handoff_until = time.time() + 0.3
        elog.log(f"[跟读] ab-enter row={row + 1} idx={idx + 1}/{len(p['rows'])} "
                 f"a={a:.3f} b={b:.3f} repeat={repeat} count={count}")
        self._say(f"{self._follow_progress_text()} · 播放 {repeat} 次/句 · "
                  f"停顿 {self._follow_gap_desc()}；Ctrl+Shift+L 退出")

    def _advance_follow_ab(self, pos):
        p = self._follow_ab
        if not p or p.get('finished') or p.get('waiting'):
            return
        if self._seek_blocked(pos):
            return
        eng = self.engine
        if not (eng and eng.alive):
            self._stop_follow_ab()
            return
        idx = p['idx']
        a, b = p['segs'][idx]
        if pos is not None and a - 0.3 <= pos <= a + 1.0:
            p['seen'] = True
        repeat = max(1, int(p.get('follow_repeat') or 1))
        left = getattr(eng, 'loops_left', None)
        if isinstance(left, int) and left >= 0:
            new_pass = max(1, min(repeat, repeat - left))
            if new_pass != p.get('ab_pass'):
                p['ab_pass'] = new_pass
                self._say(f"{self._follow_progress_text(p)} · 播放 {repeat} 次/句 · "
                          f"停顿 {self._follow_gap_desc()}；Ctrl+Shift+L 退出")
        if not p.get('seen'):
            return
        if (repeat == 1 or left == 0) and pos is not None and float(pos) >= b - 0.06:
            self._follow_ab_end_row()

    def _follow_ab_end_row(self):
        p = self._follow_ab
        if not p:
            return
        p['waiting'] = True
        eng = self.engine
        idx = p['idx']
        row = p['rows'][idx]
        a, b = p['segs'][idx]
        display_pos = b
        actual_pos = self._pause_display_pos(a, b)
        if eng and eng.alive:
            eng.command("set_property", "ab-loop-a", "no")
            eng.command("set_property", "ab-loop-b", "no")
            eng.command("set_property", "ab-loop-count", 0)
            eng.command("set_property", "pause", True)
            eng.stop_at = None
            eng.stopped_at = None
            eng.command("seek", actual_pos, "absolute+exact")
            self._seek_guard = (actual_pos, time.time() + SEEK_GUARD_S)
            self._ensure_pause_subtitles_visible()
        self._last_pos = display_pos
        self.timeline.hold_active = row
        self.timeline.hold_playhead = display_pos
        self.timeline.set_playhead(display_pos)
        self.timeline.request_redraw()
        gap = self._follow_gap_seconds(a, b)
        elog.log(f"[跟读] ab-row-end row={row + 1} actual={actual_pos:.3f} "
                 f"display={display_pos:.3f} gap={gap:.3f}")
        if gap <= 0.01:
            self._follow_ab_after_gap()
            return
        self._cancel_gap()
        self._gap_done = self._follow_ab_after_gap
        self._gap_until = time.time() + gap
        self._gap_prefix = self._follow_progress_text(p)
        self._gap_after = self.win.after(int(gap * 1000), self._finish_gap)
        self._gap_tick = self.win.after(200, self._tick_gap)
        self._say(f"{self._gap_prefix}  跟读停顿 {gap:.1f} 秒（{self._gap_how()}）…")

    def _follow_ab_after_gap(self):
        p = self._follow_ab
        if not p:
            return
        p['waiting'] = False
        nxt = p['idx'] + 1
        if nxt < len(p['rows']):
            self._follow_ab_enter(nxt)
        elif p.get('follow_loop'):
            self._follow_ab_enter(0)
        else:
            self._finish_follow_ab_once()

    def _finish_follow_ab_once(self):
        p = self._follow_ab
        if not p:
            return
        if p.get('auto_exit'):
            self._stop_follow_ab()
            self._say("跟读完成，已退出跟读模式")
            return
        p['finished'] = True
        p['waiting'] = False
        row = p['rows'][-1]
        b = p['segs'][-1][1]
        self._last_pos = b
        self.timeline.hold_active = row
        self.timeline.hold_playhead = b
        self.timeline.set_playhead(b)
        self.timeline.request_redraw()
        elog.log(f"[跟读] finish-ab row={row + 1} b={b:.3f} keep_mode=True")
        self._say("跟读完成：已暂停；空格从当前序列开头重新开始，Ctrl+Shift+L 退出")

    def _restart_follow_ab_after_finish(self):
        p = self._follow_ab
        if not p:
            return
        p['idx'] = 0
        p['finished'] = False
        p['waiting'] = False
        self._follow_ab_enter(0)
        elog.log("[跟读] restart-ab after finish")

    def _stop_follow_ab(self):
        p = self._follow_ab
        if not p:
            return 'break'
        eng = self.engine
        was_finished = bool(p.get('finished'))
        cur = None
        if eng and eng.alive:
            try:
                raw = eng.get_position()
                cur = raw[0] if isinstance(raw, (tuple, list)) and raw else raw
            except Exception:
                cur = None
            try:
                eng.command("set_property", "ab-loop-a", "no")
                eng.command("set_property", "ab-loop-b", "no")
                eng.command("set_property", "pause", True)
            except Exception:
                pass
        self._cancel_gap()
        self._follow_ab = None
        self.loop_on = bool(p.get('follow_restore_loop'))
        try:
            if getattr(self, '_loop_var', None) is not None:
                self._loop_var.set(self.loop_on)
        except tk.TclError:
            pass
        row = p['rows'][p['idx']] if p['rows'] else -1
        a, b = p['segs'][p['idx']] if p['segs'] else (0.0, 0.0)
        if 0 <= row < len(self.entries):
            inside = cur is not None and float(a) <= float(cur) < float(b)
            pos = float(cur) if inside else self._block_inside_pos(a, b)
            if not inside and eng and eng.alive:
                try:
                    eng.command("seek", pos, "absolute+exact")
                    self._seek_guard = (pos, time.time() + SEEK_GUARD_S)
                except Exception:
                    pass
            self._last_pos = pos
            self.timeline.hold_active = row
            self.timeline.hold_playhead = pos
            self.timeline.set_playhead(pos)
            self.timeline.request_redraw()
        label = "跟读选中行" if p.get('auto_exit') else "跟读循环"
        elog.log(f"[跟读] stop-ab finished={was_finished} current={cur} row={row + 1}")
        self._say(f"{label}已退出")
        return 'break'

    def _toggle_follow_loop(self):
        elog.log(f"[快捷键] follow_loop toggle active={self._follow_active()}")
        if self._follow_active():
            return self._stop_follow_loop()
        return self._start_follow_loop()

    def _toggle_follow_from_menu(self):
        # 菜单项始终显示“跟读循环”，勾选状态表示是否正在跟读。
        if self._follow_active():
            return self._stop_follow_loop()
        return self._start_follow_loop()

    def _loop_enable_continues_from_current(self, held_ent=None, was_end_paused=False) -> bool:
        """从播放中开启循环时，是否保留当前位置并先播完当前字幕块。

        仅在“正在播放、播放头位于某个字幕块内部”时返回 True。
        暂停、B 点/句尾停顿、句间空隙、S/D 挂起、编辑保护等状态保持原行为。
        """
        if held_ent is not None or was_end_paused:
            return False
        eng = self.engine
        if not (eng and eng.alive):
            return False
        if getattr(eng, 'paused', None) is not False:
            return False
        if getattr(self, '_wave_edit_session_active', False) or getattr(self, '_wave_edit_pause_hold', False):
            return False
        if self._loop_suspended is not None or self._once_wait:
            return False
        if self._gap_after is not None:
            return False
        try:
            line = self._line_at(self._last_pos)
            if line < 0:
                return False
            _a, line_b = self._loop_range(line)
            # 句尾留出约一帧余量，避免当前点已经越过 mpv 的 loop_b 后设置 A-B
            # 被 mpv 当成“已到 B”而立刻回跳。
            return float(self._last_pos) <= float(line_b) - 0.05
        except (TypeError, ValueError):
            return False

    def _loop_pause_click_can_resume(self, row: int) -> bool:
        """循环暂停时点击当前波形块：是否保留暂停位置并继续播放。"""
        if not self.loop_on:
            return False
        eng = self.engine
        if not (eng and eng.alive):
            return False
        if getattr(eng, 'paused', None) is not True:
            return False
        if getattr(self, '_wave_edit_session_active', False) or getattr(self, '_wave_edit_pause_hold', False):
            return False
        if self._loop_suspended is not None or self._once_wait:
            return False
        if getattr(self, '_preview', None) is not None or self._gap_after is not None or self._end_paused:
            return False
        if getattr(self, '_f6_hold', False) or getattr(self, '_follow_active', lambda: False)():
            return False
        if getattr(eng, 'stop_at', None) is not None or getattr(eng, 'stopped_at', None) is not None:
            return False
        if self.timeline.hold_active is not None or self.timeline.hold_playhead is not None:
            return False
        if not (0 <= row < len(self.entries)) or row != self._loop_line:
            return False
        try:
            pos = float(self._last_pos)
            a, b = self._loop_range(row)
        except (TypeError, ValueError):
            return False
        return float(a) - PLAY_EPS <= pos <= float(b)

    def set_loop(self, on: bool):
        elog.log(f"字幕行循环 {'开' if on else '关'}")
        eng = self.engine
        was_looping = bool(self.loop_on)
        was_paused = bool(eng is not None and getattr(eng, 'alive', False)
                          and getattr(eng, 'paused', None) is True)
        held_ent = self._held_entry()
        hold_playhead = self.timeline.hold_playhead
        was_end_paused = self._end_paused
        self._cancel_preview()                       # 右键预览和循环互斥
        had_gap = self._gap_after is not None
        self._cancel_gap()
        self.loop_on = bool(on)
        self._loop_line = -1
        self._loop_range_set = None
        self._end_paused = False
        self._cancel_once_clear()
        if not self.loop_on:
            self._clear_loop()
            if was_end_paused and held_ent is not None and hold_playhead is not None:
                # 句尾暂停时关循环：播放头还在 B 点，保留固定激活块，不然黄色底会消失
                try:
                    i = next(k for k, e in enumerate(self.entries) if e is held_ent)
                except StopIteration:
                    i = -1
                if i >= 0:
                    self.timeline.hold_active = i
                    self.timeline.hold_playhead = hold_playhead
                    self._once_wait = True
                    self._once_line = i
                    self.timeline.set_playhead(hold_playhead)
                    self.timeline.request_redraw()
            if had_gap and self.engine and self.engine.alive:
                self.engine.command("set_property", "pause", False)   # 停顿中被关掉：继续播
            if was_looping and was_paused and not had_gap:
                # 停在循环 B 点时 MPV 的音频会先进入 EOF；此时只关 ab-loop
                # 再恢复播放，视频会继续但音频输出不再启动。暂停状态下原地
                # seek 一次可以重新初始化音频，恢复播放时就不会再失声。
                self._reset_audio_after_loop_exit()
            self._say("字幕行循环已关闭")
            return
        if self.loop_on and held_ent is not None:
            # 从 B 点/句尾暂停开启循环：先把播放头放进上一句内部（B 是开区间），
            # 让 _sync_loop 选回这一句；不要恢复 hold_playhead，否则 _arm_loop 会保持暂停。
            try:
                target = float(hold_playhead if hold_playhead is not None
                               else held_ent.get('end', self._last_pos))
            except (TypeError, ValueError):
                target = float(self._last_pos or 0.0)
            self._last_pos = max(0.0, target - 0.001)
            elog.log(f"开启循环沿用固定行: target_pos={self._last_pos:.3f}")
        seek_in = not self._loop_enable_continues_from_current(held_ent, was_end_paused)
        self._sync_loop(seek_in=seek_in)

    def wave_gain_pref(self) -> float:
        """波形增益（满幅所取的百分位，90~100，默认 99.5）"""
        try:
            v = float(self._prefs.get('wave_gain', 99.5))
        except (TypeError, ValueError):
            v = 99.5
        return min(100.0, max(90.0, v))

    def on_wave_gain_changed(self):
        """设置里改了波形增益：已解码的数据不动，只重算满幅并重绘"""
        if self.envelope is not None:
            self.envelope.gain_percentile = self.wave_gain_pref()
        self.timeline.request_redraw()

    def on_loop_count_changed(self):
        """设置里改了循环次数：立即生效，当前这一句重新计数"""
        self._loop_range_set = None
        if self.loop_on:
            self._sync_loop(seek_in=True)

    # ---------- 按视频路径记住的播放音量（百分比） ----------
    def _volume_scope(self) -> str:
        """当前视频/音频的偏好键：与帧级区间一样按文件路径区分。"""
        return self._interval_scope()

    def video_volume_pref(self):
        """当前视频的音量百分比（50~200，默认 100 来自 self.volume）。"""
        scope = self._volume_scope()
        raw = self._prefs.get('video_volume')
        if scope and isinstance(raw, dict):
            try:
                v = raw.get(scope)
                if v is not None:
                    return max(50, min(200, int(v)))
            except (TypeError, ValueError):
                pass
        try:
            base = int(self.volume)
        except (TypeError, ValueError):
            base = 100
        return max(50, min(200, base))

    def _refresh_settings_video_volume(self):
        """设置窗口开着时换了视频：让音量输入框显示新视频记住的音量。"""
        dlg = getattr(self, '_settings_dlg', None)
        if dlg is None:
            return
        try:
            dlg.sync_video_volume()
        except Exception:
            pass

    def set_video_volume_pref(self, percent: int):
        """把当前视频的播放音量写到 editor_prefs.json（按路径）。"""
        scope = self._volume_scope()
        if not scope:
            return False
        try:
            pct = max(50, min(200, int(percent)))
        except (TypeError, ValueError):
            return False
        raw = self._prefs.get('video_volume')
        data = dict(raw) if isinstance(raw, dict) else {}
        data[scope] = pct
        return self.set_pref('video_volume', data)

    def on_video_volume_changed(self, percent: int = None):
        """设置里改了当前视频的音量：立即作用到正在播放的 mpv 上。"""
        try:
            pct = int(percent if percent is not None else self.video_volume_pref())
        except (TypeError, ValueError):
            return
        pct = max(50, min(200, pct))
        self._apply_volume_to_engines(pct)

    def _apply_volume_to_engines(self, percent: int):
        """把音量百分比送到主 mpv / F6 音频 mpv（只改播放器，不碰系统音量）。"""
        eng = self.engine
        if eng is not None and getattr(eng, 'alive', False):
            try:
                eng.command("set_property", "volume", float(percent))
            except Exception:
                pass
        f6 = getattr(self, '_f6_audio', None)
        if f6 is not None and getattr(f6, 'alive', False):
            try:
                f6.command("set_property", "volume", float(percent))
            except Exception:
                pass

    def _on_ctrl_l(self, _e=None):
        self.set_loop(not self.loop_on)
        return 'break'

    def _clear_loop(self):
        eng = self.engine
        if eng and eng.alive:
            eng.command("set_property", "ab-loop-a", "no")
            eng.command("set_property", "ab-loop-b", "no")
            eng.command("set_property", "ab-loop-count", "inf")
            eng.stop_at = None                       # 撤掉“最后一遍在 B 点暂停”的保险
            eng.stopped_at = None
        self._loop_range_set = None
        # 只清“循环固定行”，不要碰 S/D/句尾暂停固定播放头的 hold。
        if (self._loop_hold_row is not None
                and self.timeline.hold_active == self._loop_hold_row
                and self.timeline.hold_playhead is None):
            self.timeline.hold_active = None
        self._loop_hold_row = None

    def _reset_audio_after_loop_exit(self):
        """离开循环且仍暂停时，原地 seek 一次，清掉 MPV 的音频 EOF 状态。"""
        eng = self.engine
        if not (eng is not None and getattr(eng, 'alive', False)):
            return False
        pos = getattr(eng, '_time_pos', None)
        if not isinstance(pos, (int, float)):
            pos = getattr(self, '_last_pos', None)
        try:
            pos = float(pos)
        except (TypeError, ValueError):
            return False
        elog.log(f"[循环退出音频复位] pos={pos:.3f}")
        try:
            eng.command("seek", pos, "absolute+exact")
            # seek 期间保持原来的暂停状态；用户按空格再恢复播放
            eng.command("set_property", "pause", True)
            return True
        except Exception:
            return False

    def _loop_range(self, i: int):
        """循环范围：有草稿用草稿，否则用已提交的起止"""
        d = self.timeline.draft
        if d and d['i'] == i:
            return float(d['start']), float(d['end'])
        e = self.entries[i]
        return float(e['start']), float(e['end'])

    def _line_at(self, pos):
        """播放位置落在哪一行（重叠时取开始时间最早的）；不在任何行内返回 -1。
        起点侧留 PLAY_EPS 容差：mpv 上报的是当前帧时间，seek 到 A 点会落在 A 前一帧上"""
        if pos is None:
            return -1
        for i, e in enumerate(self.entries):
            if e['start'] > pos + PLAY_EPS:
                break
            if pos < e['end'] and self._row_visible_for_filter(i):
                return i
        return -1

    def _next_line_after(self, pos):
        """开始时间晚于 pos 的第一行；开启筛选时跳过已掌握行。"""
        for i, e in enumerate(self.entries):
            if e['start'] > pos and self._row_visible_for_filter(i):
                return i
        return -1

    def _next_visible_after_row(self, row):
        """按行号取下一行，处理句尾与下一句开始时间重叠的情况。"""
        try:
            row = int(row)
        except (TypeError, ValueError):
            return -1
        for j in range(row + 1, len(self.entries)):
            if self._row_visible_for_filter(j):
                return j
        return -1

    # ---------- 帧级临时区间 ----------
    def _interval_scope(self) -> str:
        if self.project_id is not None:
            return f"project:{self.project_id}"
        if self.video_path:
            return "file:" + os.path.abspath(self.video_path)
        return ""

    # ---------- 书签 ----------
    def _bookmark_scope(self) -> str:
        return self._interval_scope()

    @staticmethod
    def _clean_bookmark_note(note):
        """书签笔记：纯文本 + 样式区间（粗体/斜体/下划线/删除线/字号/字色/底色）；兼容旧版。"""
        return note_format.clean_note(note)

    def _bookmark_items(self):
        scope = self._bookmark_scope()
        if not scope:
            return []
        raw_all = self._prefs.get('bookmarks')
        if not isinstance(raw_all, dict):
            return []
        raw = raw_all.get(scope)
        if not isinstance(raw, list):
            return []
        out = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            try:
                t = round(float(item.get('time')), 3)
            except (TypeError, ValueError):
                continue
            if t < 0:
                continue
            out.append({'time': t, 'name': str(item.get('name') or '')[:80]})
        out.sort(key=lambda x: x['time'])
        return out[:200]

    def _save_bookmarks(self, items, refresh=True):
        scope = self._bookmark_scope()
        if not scope:
            return
        items = sorted(items, key=lambda x: float(x.get('time') or 0))[:200]
        allb = self._prefs.get('bookmarks')
        allb = dict(allb) if isinstance(allb, dict) else {}
        allb[scope] = items
        if len(allb) > 20:
            keys = [scope] + [k for k in allb if k != scope]
            allb = {k: allb[k] for k in keys[:20]}
        self._prefs['bookmarks'] = allb
        try:
            self.set_pref('bookmarks', allb)
        except Exception:
            pass
        if getattr(self, 'timeline', None) is not None:
            self.timeline.set_bookmarks(items)
        if refresh:
            self._refresh_bookmark_window()

    def _attach_bookmarks(self):
        if getattr(self, 'timeline', None) is None:
            return
        # 切换视频/项目/字幕前，先把旧范围里还没落盘的笔记写完（写到旧范围），
        # 再加载新范围的笔记；否则 400ms 延迟保存会把旧笔记写进新范围或直接丢失。
        try:
            self._flush_bookmark_note()
        except Exception:
            pass
        self.timeline.set_bookmarks(self._bookmark_items())
        self._sync_bookmark_note_markers()
        self._refresh_bookmark_window()
        if getattr(self, '_bookmark_note_text', None) is not None:
            self._set_bookmark_note_value(self._load_bookmark_note_value())

    def _bookmark_text(self, item):
        return str(item.get('name') or _fmt(float(item.get('time') or 0)))

    def _ask_bookmark_name(self, title, initial=''):
        """带应用图标的轻量输入框，替代默认 simpledialog。"""
        parent = self.win
        top = tk.Toplevel(parent)
        top.withdraw()
        try:
            set_window_icon(top)
        except Exception:
            pass
        top.title(title)
        try:
            top.transient(parent)
        except tk.TclError:
            pass
        top.resizable(False, False)
        result = {'value': None}
        var = tk.StringVar(master=top, value=initial)
        body = ttk.Frame(top, padding=12)
        body.pack(fill=tk.BOTH, expand=True)
        ttk.Label(body, text='书签名称（可留空）：').pack(anchor='w')
        entry = ttk.Entry(body, textvariable=var, width=36)
        entry.pack(fill=tk.X, pady=(6, 10))
        entry.focus_set()
        entry.select_range(0, 'end')

        def ok(_e=None):
            result['value'] = var.get()
            top.destroy()

        def cancel(_e=None):
            top.destroy()

        btns = ttk.Frame(body)
        btns.pack(fill=tk.X)
        ttk.Button(btns, text='确定', command=ok).pack(side=tk.RIGHT)
        ttk.Button(btns, text='取消', command=cancel).pack(side=tk.RIGHT, padx=(0, 6))
        top.bind('<Return>', ok)
        top.bind('<KP_Enter>', ok)
        top.bind('<Escape>', cancel)
        top.protocol('WM_DELETE_WINDOW', cancel)
        top.update_idletasks()
        try:
            parent.update_idletasks()
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            w, h = top.winfo_reqwidth(), top.winfo_reqheight()
            if pw <= 1 or ph <= 1:
                x = max(0, (top.winfo_screenwidth() - w) // 2)
                y = max(0, (top.winfo_screenheight() - h) // 3)
            else:
                x = px + max(0, (pw - w) // 2)
                y = py + max(0, (ph - h) // 3)
            top.geometry(f'+{x}+{y}')
        except tk.TclError:
            pass
        top.deiconify()
        top.lift()
        try:
            top.grab_set()
        except tk.TclError:
            pass
        try:
            entry.focus_set()
        except tk.TclError:
            pass
        try:
            parent.wait_window(top)
        except tk.TclError:
            pass
        return result['value']

    def add_bookmark_at_current(self):
        scope = self._bookmark_scope()
        if not scope:
            self._say('请先打开视频或项目，再添加书签')
            return
        try:
            t = float(self._last_pos if self._last_pos is not None else
                      (self.timeline.playhead or 0.0))
        except (TypeError, ValueError):
            t = 0.0
        self._flush_bookmark_note()
        name = self._ask_bookmark_name('添加书签')
        if name is None:
            return
        items = self._bookmark_items()
        items.append({'time': round(max(0.0, t), 3), 'name': str(name).strip()[:80]})
        self._save_bookmarks(items, refresh=False)
        self._show_note_subtab('list')
        self._say(f"已添加书签：{_fmt(max(0.0, t))} {str(name).strip()}")

    def add_note_at_current(self):
        """右键“添加笔记”：切到“学习笔记”标签的笔记子页，在末尾插入当前时间戳（及可选的原文/译文）。"""
        if not self._bookmark_scope():
            self._say('请先打开视频或项目，再添加笔记')
            return
        self._show_note_subtab('note')
        if self._bookmark_tab_var is None or self._bookmark_note_text is None:
            return
        text = self._bookmark_note_text
        try:
            content = text.get('1.0', 'end-1c')
            if content.strip():
                # 新条目与旧内容之间空一行；已经是规范格式时插入后无需整篇重排。
                if content.endswith('\n\n'):
                    pass
                elif content.endswith('\n'):
                    text.insert('end-1c', '\n')
                else:
                    text.insert('end-1c', '\n\n')
            text.mark_set('insert', 'end-1c')
            text.see('insert')
            self._insert_bookmark_note_timestamp()
            text.see('insert')
        except tk.TclError:
            pass

    def _notify_exported(self, path):
        parent = self.win
        if not messagebox.askyesno(
                '导出完成',
                f'已导出：\n{path}\n\n是否打开所在文件夹并选中该文件？',
                parent=parent):
            return
        try:
            if os.name == 'nt':
                subprocess.Popen(['explorer', '/select,', os.path.normpath(path)])
            else:
                os.startfile(os.path.dirname(path))
        except Exception as exc:
            try:
                messagebox.showwarning('打开文件夹失败', str(exc), parent=parent)
            except Exception:
                pass

    def _build_note_tab_content(self, parent):
        """在右侧“学习笔记”标签内构建内容：书签列表 / 笔记子页 + 笔记工具栏。

        原来是独立 Toplevel；嵌入主窗口后不再有置顶、窗口几何和最小尺寸。
        子页默认落在“笔记”，书签入口会显式切到“书签列表”。
        """
        self._bookmark_note_widgets = []
        outer = ttk.Frame(parent, padding=6)
        outer.pack(fill=tk.BOTH, expand=True)

        # 顶部：书签列表 / 笔记 + 笔记工具条（同一行）
        header = ttk.Frame(outer)
        header.pack(fill=tk.X, pady=(0, 4))
        self._bookmark_tab_var = tk.StringVar(master=parent, value='note')
        ttk.Radiobutton(header, text='书签列表', value='list',
                        variable=self._bookmark_tab_var, style='Toolbutton',
                        command=self._switch_bookmark_tab).pack(side=tk.LEFT)
        ttk.Radiobutton(header, text='笔记', value='note',
                        variable=self._bookmark_tab_var, style='Toolbutton',
                        command=self._switch_bookmark_tab).pack(side=tk.LEFT, padx=(4, 0))

        # 笔记工具条和标签页并排；始终保留位置，切到书签列表时只禁用，避免布局跳动。
        # 右侧栏默认约 630px，这里的内边距比独立窗口时收紧一点，窄栏下少挤压。
        ttk.Separator(header, orient='vertical').pack(side=tk.LEFT, fill=tk.Y, padx=4)
        _b = ttk.Button(header, text='B', width=3,
                        command=lambda: self._toggle_bookmark_note_tag('bold'))
        _b.pack(side=tk.LEFT)
        self._bookmark_note_widgets.append(_b)
        _u = ttk.Button(header, text='U', width=3,
                        command=lambda: self._toggle_bookmark_note_tag('underline'))
        _u.pack(side=tk.LEFT, padx=(2, 0))
        self._bookmark_note_widgets.append(_u)
        _ts = ttk.Button(header, text='插入时间戳',
                         command=self._insert_bookmark_note_timestamp)
        _ts.pack(side=tk.LEFT, padx=(4, 0))
        self._bookmark_note_widgets.append(_ts)
        self._bookmark_ts_primary_var = tk.BooleanVar(
            master=parent, value=bool(self._prefs.get('bookmark_ts_primary', True)))
        self._bookmark_ts_secondary_var = tk.BooleanVar(
            master=parent, value=bool(self._prefs.get('bookmark_ts_secondary', False)))
        _p = ttk.Checkbutton(header, text='同时插入原文',
                             variable=self._bookmark_ts_primary_var,
                             command=self._save_bookmark_ts_prefs)
        _p.pack(side=tk.LEFT, padx=(4, 0))
        self._bookmark_note_widgets.append(_p)
        _s = ttk.Checkbutton(header, text='同时插入译文',
                             variable=self._bookmark_ts_secondary_var,
                             command=self._save_bookmark_ts_prefs)
        _s.pack(side=tk.LEFT, padx=(4, 0))
        self._bookmark_note_widgets.append(_s)
        self._bookmark_note_status = ttk.Label(header, text='', style='Set.TLabel')
        self._bookmark_note_status.pack(side=tk.RIGHT)

        # 第二行：字号 / 字色 / 底色 / I / S / 清除格式。和第一行一样始终占位，
        # 切到“书签列表”只禁用不隐藏，两页的布局和写作区大小保持一致。
        fmt = ttk.Frame(outer)
        fmt.pack(fill=tk.X, pady=(0, 4))
        self._build_note_format_bar(fmt)

        # 固定按钮栏放在底部，区域再矮也不会被内容挤掉
        self._bookmark_action_bar = ttk.Frame(outer)
        self._bookmark_action_bar.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))
        self._bookmark_action_bar.columnconfigure(0, weight=1)
        # 两组按钮叠在同一格，切换子页只 raise，不 pack/unpack，避免窗口布局抖动。
        self._bookmark_actions = ttk.Frame(self._bookmark_action_bar)
        self._bookmark_actions.grid(row=0, column=0, sticky='ew')
        ttk.Button(self._bookmark_actions, text='添加当前', command=self.add_bookmark_at_current).pack(side=tk.LEFT)
        ttk.Button(self._bookmark_actions, text='重命名', command=self._rename_selected_bookmark).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(self._bookmark_actions, text='删除', command=self._delete_selected_bookmark).pack(side=tk.LEFT, padx=(6, 0))

        self._bookmark_note_actions = ttk.Frame(self._bookmark_action_bar)
        self._bookmark_note_actions.grid(row=0, column=0, sticky='ew')
        ttk.Button(self._bookmark_note_actions, text='导入 Word…',
                   command=self._import_bookmark_note_word).pack(side=tk.LEFT)
        ttk.Button(self._bookmark_note_actions, text='导出 Word…',
                   command=self._export_bookmark_note_word).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(self._bookmark_note_actions, text='导入 JSON…',
                   command=self._import_bookmark_note_json).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(self._bookmark_note_actions, text='导出 JSON…',
                   command=self._export_bookmark_note_json).pack(side=tk.LEFT, padx=(6, 0))

        body = ttk.Frame(outer)
        body.pack(fill=tk.BOTH, expand=True)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)

        # 书签列表页
        self._bookmark_list_tab = ttk.Frame(body)
        self._bookmark_list_tab.grid(row=0, column=0, sticky='nsew')
        tree_box = ttk.Frame(self._bookmark_list_tab)
        tree_box.pack(fill=tk.BOTH, expand=True)
        self._bookmark_tree = ttk.Treeview(
            tree_box, columns=('time', 'name'), show='headings',
            selectmode='browse', height=10, style='Bookmark.Treeview')
        try:
            from ui.dpi import scale_px
            # 书签行之间留出更明显的间距，看起来像每行之间空了一行。
            ttk.Style(self.win).configure(
                'Bookmark.Treeview', rowheight=scale_px(38))
        except Exception:
            pass
        self._bookmark_tree.heading('time', text='时间')
        self._bookmark_tree.heading('name', text='名称')
        self._bookmark_tree.column('time', width=130, anchor='w', stretch=False)
        self._bookmark_tree.column('name', width=200, anchor='w', stretch=True)
        sb = ttk.Scrollbar(tree_box, orient='vertical', command=self._bookmark_tree.yview)
        self._bookmark_tree.configure(yscrollcommand=sb.set)
        self._bookmark_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._bookmark_tree.bind('<<TreeviewSelect>>', self._on_bookmark_select)
        self._bookmark_tree.bind('<Double-1>', self._rename_selected_bookmark)
        self._bookmark_tree.bind('<Button-3>', self._bookmark_context_menu)

        # 笔记页
        self._bookmark_note_tab = ttk.Frame(body)
        self._bookmark_note_tab.grid(row=0, column=0, sticky='nsew')
        note_body = ttk.Frame(self._bookmark_note_tab)
        note_body.pack(fill=tk.BOTH, expand=True)
        self._bookmark_note_text = tk.Text(
            note_body, wrap='word', undo=True,
            font=('Microsoft YaHei UI', 10), spacing1=2, spacing3=2,
            relief='solid', bd=1)
        note_body.columnconfigure(0, weight=1)
        note_body.rowconfigure(0, weight=1)
        nsb = ttk.Scrollbar(note_body, orient='vertical', command=self._bookmark_note_text.yview)
        self._bookmark_note_text.configure(yscrollcommand=nsb.set)
        self._bookmark_note_text.grid(row=0, column=0, sticky='nsew')
        nsb.grid(row=0, column=1, sticky='ns')
        self._bookmark_note_text.tag_configure(
            'timestamp', foreground='#1565c0', underline=True)
        self._bookmark_note_text.bind('<<Modified>>', self._on_bookmark_note_modified)
        self._bookmark_note_text.bind('<Button-1>', self._on_bookmark_note_click)
        self._bookmark_note_text.bind('<Motion>', self._on_bookmark_note_motion)
        self._bookmark_note_text.bind('<Control-b>',
                                      lambda e: self._toggle_bookmark_note_tag('bold'))
        self._bookmark_note_text.bind('<Control-B>',
                                      lambda e: self._toggle_bookmark_note_tag('bold'))
        self._bookmark_note_text.bind('<Control-u>',
                                      lambda e: self._toggle_bookmark_note_tag('underline'))
        self._bookmark_note_text.bind('<Control-U>',
                                      lambda e: self._toggle_bookmark_note_tag('underline'))
        self._bookmark_note_text.bind('<Control-i>',
                                      lambda e: self._toggle_bookmark_note_tag('italic'))
        self._bookmark_note_text.bind('<Control-I>',
                                      lambda e: self._toggle_bookmark_note_tag('italic'))
        self._bookmark_note_text.bind('<Control-bracketright>',
                                      lambda e: self._note_step_size(+1))
        self._bookmark_note_text.bind('<Control-bracketleft>',
                                      lambda e: self._note_step_size(-1))
        self._bookmark_note_text.bind('<Control-backslash>',
                                      lambda e: self._note_clear_format())
        # 笔记框嵌进主窗口后，主窗口的窗口级绑定也会收到笔记框里的按键；
        # 这些组合在笔记框内必须只作用于笔记，不能误存字幕、误发网页 AI、误切标签。
        for _seq in ('<Control-s>', '<Control-S>'):
            self._bookmark_note_text.bind(_seq, self._on_note_ctrl_s)
        for _seq in ('<Control-Shift-s>', '<Control-Shift-S>',
                     '<Control-Return>', '<Control-KP_Enter>',
                     '<Control-Shift-Return>', '<Control-Shift-KP_Enter>',
                     '<Control-Key-1>', '<Control-Key-2>', '<Control-Key-3>',
                     '<Control-Tab>', '<Control-Key-Tab>',
                     '<F8>', '<F9>', '<Escape>'):
            self._bookmark_note_text.bind(_seq, lambda _e: 'break')
        self._bookmark_note_text.edit_modified(False)
        self._bookmark_shown_tab = None
        self._switch_bookmark_tab(focus=False)
        self._refresh_bookmark_window()
        self._set_bookmark_note_value(self._load_bookmark_note_value())

    def open_bookmark_window(self):
        """兼容旧入口名：切到右侧“学习笔记”标签；无视频/项目时只提示。"""
        if not self._bookmark_scope():
            self._say('请先打开视频或项目，再管理书签')
            return None
        self._sync_bookmark_note_scope()
        tab = self._ensure_note_tab()
        try:
            self.lookup_dock_tabs.select(tab)
        except tk.TclError:
            pass
        self._refresh_bookmark_window()
        return tab

    def _sync_bookmark_note_scope(self):
        """范围变化时先把旧范围的笔记落盘，再加载新范围的笔记，避免串写或丢字。"""
        scope = self._bookmark_scope()
        if not scope or self._bookmark_note_text is None:
            return
        if self._bookmark_note_scope == scope:
            return
        self._flush_bookmark_note()
        self._set_bookmark_note_value(self._load_bookmark_note_value())

    def _show_note_subtab(self, value='note', focus=True):
        """切到“学习笔记”标签并落到指定子页（list / note）。"""
        if not self._bookmark_scope():
            self._say('请先打开视频或项目，再管理书签')
            return None
        value = 'note' if value == 'note' else 'list'
        self._sync_bookmark_note_scope()
        tab = self._ensure_note_tab()
        if self._bookmark_tab_var is not None:
            self._bookmark_tab_var.set(value)
        if self._lookup_dock_active_tab() != 'note':
            try:
                self.lookup_dock_tabs.select(tab)
            except tk.TclError:
                pass
        if value == 'list':
            self._refresh_bookmark_window()
        self._switch_bookmark_tab(focus=focus)
        return tab

    def _on_note_ctrl_s(self, _e=None):
        """笔记框内 Ctrl+S：只保存笔记，不触发字幕保存。"""
        self._flush_bookmark_note()
        try:
            if self._bookmark_note_status is not None:
                self._bookmark_note_status.config(text='已保存')
        except tk.TclError:
            pass
        return 'break'

    def _switch_bookmark_tab(self, focus=True):
        value = self._bookmark_tab_var.get() if self._bookmark_tab_var is not None else 'note'
        value = 'note' if value == 'note' else 'list'
        if value == getattr(self, '_bookmark_shown_tab', None):
            if focus:
                target = self._bookmark_note_text if value == 'note' else self._bookmark_tree
                try:
                    if target is not None:
                        target.focus_set()
                except tk.TclError:
                    pass
            return
        self._bookmark_shown_tab = value
        _note_state = 'normal' if value == 'note' else 'disabled'
        for widget in (getattr(self, '_bookmark_note_widgets', None) or []):
            try:
                widget.config(state=_note_state)
            except tk.TclError:
                pass
        # 两页用 grid 叠在同一格，只切换层级（tkraise），不改变请求尺寸，
        # 避免添加书签/笔记时整个窗口布局抖动或闪烁。
        if value == 'note':
            try:
                if self._bookmark_note_tab is not None:
                    self._bookmark_note_tab.tkraise()
                if self._bookmark_note_actions is not None:
                    self._bookmark_note_actions.tkraise()
            except tk.TclError:
                pass
            if focus and self._bookmark_note_text is not None:
                try:
                    self._bookmark_note_text.focus_set()
                except tk.TclError:
                    pass
        else:
            try:
                if self._bookmark_list_tab is not None:
                    self._bookmark_list_tab.tkraise()
                if self._bookmark_actions is not None:
                    self._bookmark_actions.tkraise()
            except tk.TclError:
                pass
            if focus and self._bookmark_tree is not None:
                try:
                    self._bookmark_tree.focus_set()
                except tk.TclError:
                    pass

    def _save_bookmark_ts_prefs(self):
        try:
            if self._bookmark_ts_primary_var is not None:
                self.set_pref('bookmark_ts_primary', bool(self._bookmark_ts_primary_var.get()))
            if self._bookmark_ts_secondary_var is not None:
                self.set_pref('bookmark_ts_secondary', bool(self._bookmark_ts_secondary_var.get()))
        except Exception:
            pass

    def _load_bookmark_note_value(self):
        scope = self._bookmark_scope()
        self._bookmark_note_scope = scope or ''
        raw_all = self._prefs.get('bookmark_notes')
        if not scope or not isinstance(raw_all, dict):
            return {'text': '', 'spans': []}
        return self._clean_bookmark_note(raw_all.get(scope))

    def _save_bookmark_note_value(self, note, scope=None):
        scope = scope or self._bookmark_scope() or self._bookmark_note_scope
        if not scope:
            return
        alln = self._prefs.get('bookmark_notes')
        alln = dict(alln) if isinstance(alln, dict) else {}
        alln[scope] = self._clean_bookmark_note(note)
        if len(alln) > 20:
            keys = [scope] + [k for k in alln if k != scope]
            alln = {k: alln[k] for k in keys[:20]}
        self._prefs['bookmark_notes'] = alln
        try:
            self.set_pref('bookmark_notes', alln)
        except Exception:
            pass

    def _bookmark_note_value(self):
        text = self._bookmark_note_text
        if text is None:
            return {'text': '', 'spans': []}
        try:
            raw = text.get('1.0', 'end-1c')[:note_format.MAX_TEXT]
            return {'text': raw, 'spans': self._note_collect_spans(text, len(raw))}
        except tk.TclError:
            return {'text': '', 'spans': []}

    # ---- 笔记样式引擎：文本框里的标签 <-> 数据里的样式区间 ----
    # 标签命名：f_<粗><斜>_<字号> 管字体；fg_#rrggbb 字色；bg_#rrggbb 底色；
    # n_u 下划线；n_s 删除线。同一类标签在同一段文字上只保留一个（互斥）。
    _NOTE_FONT = 'Microsoft YaHei UI'
    _NOTE_STYLE_PREFIXES = ('f_', 'fg_', 'bg_', 'n_u', 'n_s')

    def _note_base_size(self):
        return note_format.DEFAULT_SIZE

    def _note_style_tags(self, text):
        return [t for t in text.tag_names() if t.startswith(self._NOTE_STYLE_PREFIXES)]

    def _note_ensure_tag(self, text, name):
        """标签用到时才创建；创建后再把 timestamp 抬到最高优先级，时间戳链接始终看得出来。
        是否已配置直接问这个文本框：标签属于每一个文本框，笔记窗口关闭重开后是全新的，
        不能用挂在编辑器对象上的记录判断，否则标签只被加上、却没有任何显示属性。"""
        try:
            if name in text.tag_names() and any(
                    text.tag_cget(name, k) for k in ('font', 'foreground', 'background',
                                                     'underline', 'overstrike')):
                return
        except tk.TclError:
            pass
        if name.startswith('f_'):
            _p, flags, size = name.split('_')
            text.tag_configure(name, font=tkfont.Font(
                root=text, family=self._NOTE_FONT, size=int(size),
                weight='bold' if flags[0] == '1' else 'normal',
                slant='italic' if flags[1] == '1' else 'roman'))
        elif name.startswith('fg_'):
            text.tag_configure(name, foreground=name[3:])
        elif name.startswith('bg_'):
            text.tag_configure(name, background=name[3:])
        elif name == 'n_u':
            text.tag_configure(name, underline=True)
        elif name == 'n_s':
            text.tag_configure(name, overstrike=True)
        try:
            text.tag_raise('timestamp')
            text.tag_raise('sel')
        except tk.TclError:
            pass

    def _note_collect_spans(self, text, length):
        """读出每个位置的有效样式，合并成区间。只在标签边界处取样，不逐字符扫描。"""
        base = self._note_base_size()
        cuts = {0, length}
        for tag in self._note_style_tags(text):
            ranges = text.tag_ranges(tag)
            for k in range(len(ranges)):
                try:
                    cuts.add(max(0, min(length, len(text.get('1.0', str(ranges[k]))))))
                except tk.TclError:
                    continue
        pts = sorted(cuts)
        spans = []
        for a, b in zip(pts, pts[1:]):
            if b <= a:
                continue
            st = {}
            for tag in text.tag_names(f'1.0+{a}c'):
                if tag.startswith('f_'):
                    try:
                        _p, flags, size = tag.split('_')
                        size = int(size)
                    except ValueError:
                        continue
                    if flags[0] == '1':
                        st['bold'] = True
                    if flags[1] == '1':
                        st['italic'] = True
                    if size != base:
                        st['size'] = size
                elif tag.startswith('fg_'):
                    st['color'] = tag[3:]
                elif tag.startswith('bg_'):
                    st['bg'] = tag[3:]
                elif tag == 'n_u':
                    st['underline'] = True
                elif tag == 'n_s':
                    st['strike'] = True
            if not st:
                continue
            last = spans[-1] if spans else None
            if last and last['end'] == a and {k: v for k, v in last.items()
                                              if k not in ('start', 'end')} == st:
                last['end'] = b
            else:
                item = {'start': a, 'end': b}
                item.update(st)
                spans.append(item)
        return spans[:note_format.MAX_SPANS]

    def _note_apply_runs(self, text, note):
        """把清洗后的笔记画进文本框：先清掉旧样式标签，再按 run 一次性加。"""
        base = self._note_base_size()
        for tag in self._note_style_tags(text):
            text.tag_remove(tag, '1.0', 'end')
        pos = 0
        for seg, st in note_format.style_runs(note.get('text') or '', note.get('spans') or []):
            a, b = f'1.0+{pos}c', f'1.0+{pos + len(seg)}c'
            pos += len(seg)
            if not st:
                continue
            if st.get('bold') or st.get('italic') or st.get('size'):
                name = (f"f_{int(bool(st.get('bold')))}{int(bool(st.get('italic')))}"
                        f"_{int(st.get('size') or base)}")
                self._note_ensure_tag(text, name)
                text.tag_add(name, a, b)
            if st.get('color'):
                self._note_ensure_tag(text, 'fg_' + st['color'])
                text.tag_add('fg_' + st['color'], a, b)
            if st.get('bg'):
                self._note_ensure_tag(text, 'bg_' + st['bg'])
                text.tag_add('bg_' + st['bg'], a, b)
            if st.get('underline'):
                self._note_ensure_tag(text, 'n_u')
                text.tag_add('n_u', a, b)
            if st.get('strike'):
                self._note_ensure_tag(text, 'n_s')
                text.tag_add('n_s', a, b)

    def _set_bookmark_note_value(self, note):
        text = self._bookmark_note_text
        if text is None:
            return
        note = self._clean_bookmark_note(note)
        # 笔记条目按时间升序排列、条目之间空一行；加载已有笔记/导入时也会自动整理。
        note = note_format.sort_note_by_timestamp(note)
        if self._bookmark_note_after is not None:
            try:
                self.win.after_cancel(self._bookmark_note_after)
            except (tk.TclError, AttributeError):
                pass
            self._bookmark_note_after = None
        self._bookmark_note_dirty = False
        self._bookmark_note_loading = True
        try:
            text.delete('1.0', 'end')
            text.insert('1.0', note.get('text') or '')
            self._note_apply_runs(text, note)
            text.edit_modified(False)
            self._refresh_bookmark_note_timestamps()
        finally:
            self._bookmark_note_loading = False

    def _on_bookmark_note_modified(self, _e=None):
        text = self._bookmark_note_text
        if text is None or self._bookmark_note_loading:
            return
        try:
            text.edit_modified(False)
        except tk.TclError:
            return
        self._schedule_bookmark_note_save()

    def _schedule_bookmark_note_save(self):
        self._bookmark_note_dirty = True
        if getattr(self, 'win', None) is None:
            return
        if self._bookmark_note_after is not None:
            try:
                self.win.after_cancel(self._bookmark_note_after)
            except tk.TclError:
                pass
        try:
            self._bookmark_note_after = self.win.after(400, self._save_bookmark_note_now)
        except tk.TclError:
            self._bookmark_note_after = None

    def _save_bookmark_note_now(self):
        self._bookmark_note_after = None
        if self._bookmark_note_text is None:
            return
        # 写到文本框加载时的范围，而不是此刻的当前范围：切换视频/项目时
        # 延迟保存即使晚到，也不会把旧笔记写进新范围。
        scope = self._bookmark_note_scope
        if scope:
            self._save_bookmark_note_value(self._bookmark_note_value(), scope=scope)
        self._bookmark_note_dirty = False
        self._refresh_bookmark_note_timestamps()
        try:
            if self._bookmark_note_status is not None:
                self._bookmark_note_status.config(text='已保存')
        except tk.TclError:
            pass

    def _flush_bookmark_note(self):
        if self._bookmark_note_after is not None:
            try:
                self.win.after_cancel(self._bookmark_note_after)
            except (tk.TclError, AttributeError):
                pass
            self._bookmark_note_after = None
        # 不依赖 dirty 标志：<<Modified>> 是异步虚拟事件，刚插入还没轮到事件循环时
        # dirty 可能仍是旧值；这里直接按文本框当前内容保存到它加载时的范围。
        if self._bookmark_note_text is not None and self._bookmark_note_scope:
            self._save_bookmark_note_now()

    def _note_selection(self):
        """选区 (起, 止)；没有选区返回 None。"""
        text = self._bookmark_note_text
        if text is None:
            return None
        try:
            ranges = text.tag_ranges('sel')
            if not ranges:
                return None
            return str(ranges[0]), str(ranges[1])
        except tk.TclError:
            return None

    def _note_set_style(self, **change):
        """对选中文字改样式。change 里值为 None 表示去掉这一项，其余表示设成该值。
        做法：读出选区内每段的现有样式 -> 合并改动 -> 清掉选区内旧标签 -> 按新样式重画。
        同一类样式（字体/字色/底色）因此天然互斥，不会叠出两个字号。"""
        text = self._bookmark_note_text
        sel = self._note_selection()
        if text is None or sel is None:
            self._say('请先选中要设置格式的文字')
            return 'break'
        try:
            base = self._note_base_size()
            total = len(text.get('1.0', 'end-1c'))
            lo = len(text.get('1.0', sel[0]))
            hi = len(text.get('1.0', sel[1]))
            lo, hi = max(0, min(total, lo)), max(0, min(total, hi))
            if hi <= lo:
                return 'break'
            cur = self._note_collect_spans(text, total)
            pieces = note_format.style_runs(text.get('1.0', 'end-1c'), cur)
            # 选区里每个 run 单独合并改动
            pos = 0
            todo = []
            for seg, st in pieces:
                a, b = pos, pos + len(seg)
                pos = b
                x, y = max(a, lo), min(b, hi)
                if y <= x:
                    continue
                new = dict(st)
                for k, v in change.items():
                    if v is None:
                        new.pop(k, None)
                    else:
                        new[k] = v
                todo.append((x, y, new))
            for tag in self._note_style_tags(text):
                text.tag_remove(tag, f'1.0+{lo}c', f'1.0+{hi}c')
            for x, y, st in todo:
                self._note_tag_range(text, f'1.0+{x}c', f'1.0+{y}c', st, base)
            self._schedule_bookmark_note_save()
        except tk.TclError:
            pass
        return 'break'

    def _note_tag_range(self, text, a, b, st, base):
        if st.get('bold') or st.get('italic') or st.get('size'):
            name = (f"f_{int(bool(st.get('bold')))}{int(bool(st.get('italic')))}"
                    f"_{int(st.get('size') or base)}")
            self._note_ensure_tag(text, name)
            text.tag_add(name, a, b)
        for key, prefix in (('color', 'fg_'), ('bg', 'bg_')):
            if st.get(key):
                self._note_ensure_tag(text, prefix + st[key])
                text.tag_add(prefix + st[key], a, b)
        for key, name in (('underline', 'n_u'), ('strike', 'n_s')):
            if st.get(key):
                self._note_ensure_tag(text, name)
                text.tag_add(name, a, b)

    # ---------- 笔记格式工具条（第二行） ----------
    _NOTE_SIZES = (('小 9', 9), ('正常 10', 10), ('大 12', 12), ('特大 14', 14),
                   ('标题 18', 18), ('超大 24', 24))
    _NOTE_COLORS = ('#000000', '#c62828', '#e65100', '#f9a825', '#2e7d32', '#00838f',
                    '#1565c0', '#6a1b9a', '#ad1457', '#4e342e', '#616161', '#9e9e9e')
    _NOTE_BGS = ('#fff59d', '#ffe0b2', '#ffcdd2', '#f8bbd0', '#e1bee7', '#c5cae9',
                 '#bbdefb', '#b2ebf2', '#c8e6c9', '#dcedc8', '#d7ccc8', '#eeeeee')

    def _build_note_format_bar(self, bar):
        w = self._bookmark_note_widgets
        _i = ttk.Button(bar, text='I', width=3,
                        command=lambda: self._toggle_bookmark_note_tag('italic'))
        _i.pack(side=tk.LEFT)
        _s = ttk.Button(bar, text='S', width=3,
                        command=lambda: self._toggle_bookmark_note_tag('strike'))
        _s.pack(side=tk.LEFT, padx=(3, 0))
        ttk.Separator(bar, orient='vertical').pack(side=tk.LEFT, fill=tk.Y, padx=6)
        lab = ttk.Label(bar, text='字号')
        lab.pack(side=tk.LEFT)
        self._note_size_var = tk.StringVar(master=bar, value='正常 10')
        cb = ttk.Combobox(bar, textvariable=self._note_size_var, state='readonly',
                          width=7, values=[n for n, _v in self._NOTE_SIZES])
        cb.pack(side=tk.LEFT, padx=(4, 0))
        cb.bind('<<ComboboxSelected>>', self._on_note_size_selected)
        _fg = ttk.Button(bar, text='字色 ▾', width=7,
                         command=lambda: self._note_palette('color'))
        _fg.pack(side=tk.LEFT, padx=(8, 0))
        _bg = ttk.Button(bar, text='底色 ▾', width=7,
                         command=lambda: self._note_palette('bg'))
        _bg.pack(side=tk.LEFT, padx=(4, 0))
        _clr = ttk.Button(bar, text='清除格式', command=self._note_clear_format)
        _clr.pack(side=tk.LEFT, padx=(8, 0))
        for wd in (_i, _s, lab, cb, _fg, _bg, _clr):
            w.append(wd)

    def _on_note_size_selected(self, _e=None):
        label = self._note_size_var.get()
        size = dict(self._NOTE_SIZES).get(label)
        if size is None:
            return
        self._note_set_style(size=None if size == self._note_base_size() else size)
        try:
            self._bookmark_note_text.focus_set()
        except (tk.TclError, AttributeError):
            pass

    def _note_step_size(self, step):
        """Ctrl+] / Ctrl+[：选区字号升/降一档。"""
        text = self._bookmark_note_text
        sel = self._note_selection()
        if text is None or sel is None:
            return 'break'
        sizes = [v for _n, v in self._NOTE_SIZES]
        try:
            total = len(text.get('1.0', 'end-1c'))
            lo = len(text.get('1.0', sel[0]))
            spans = self._note_collect_spans(text, total)
            cur = note_format.style_at(spans, lo).get('size') or self._note_base_size()
        except tk.TclError:
            return 'break'
        k = min(range(len(sizes)), key=lambda i: abs(sizes[i] - cur))
        k = max(0, min(len(sizes) - 1, k + step))
        new = sizes[k]
        return self._note_set_style(size=None if new == self._note_base_size() else new)

    def _note_clear_format(self):
        """清除选区的字号/字色/底色/斜体/删除线；粗体和下划线保留（它们有各自的按钮）。"""
        return self._note_set_style(size=None, color=None, bg=None, italic=None, strike=None)

    def _note_palette(self, key):
        """弹出调色板：12 个预设色 + 默认 + 更多颜色。点其他地方自动关闭。"""
        win = self.win
        text = self._bookmark_note_text
        if win is None or text is None:
            return
        if self._note_selection() is None:
            self._say('请先选中要设置格式的文字')
            return
        old = getattr(self, '_note_palette_win', None)
        if old is not None:
            try:
                old.destroy()
            except tk.TclError:
                pass
        pop = tk.Toplevel(win)
        self._note_palette_win = pop
        pop.wm_overrideredirect(True)
        try:
            pop.attributes('-topmost', True)
        except tk.TclError:
            pass
        pop.configure(bg='#888888')
        inner = tk.Frame(pop, bg='#ffffff')
        inner.pack(padx=1, pady=1)
        colors = self._NOTE_COLORS if key == 'color' else self._NOTE_BGS

        def close(_e=None):
            try:
                pop.destroy()
            except tk.TclError:
                pass
            self._note_palette_win = None

        def pick(c):
            close()
            self._note_set_style(**{key: c})
            try:
                text.focus_set()
            except tk.TclError:
                pass

        for idx, c in enumerate(colors):
            b = tk.Label(inner, bg=c, width=3, height=1, relief='flat', bd=0, cursor='hand2')
            b.grid(row=idx // 6, column=idx % 6, padx=2, pady=2)
            b.bind('<Button-1>', lambda _e, c=c: pick(c))
        tk.Button(inner, text='默认', relief='flat', bd=0, bg='#ffffff',
                  command=lambda: pick(None)).grid(row=2, column=0, columnspan=3,
                                                   sticky='ew', padx=2, pady=(2, 4))

        def more():
            from tkinter import colorchooser
            close()
            rgb = colorchooser.askcolor(parent=win, title='选择颜色')
            if rgb and rgb[1]:
                self._note_set_style(**{key: str(rgb[1]).lower()})

        tk.Button(inner, text='更多…', relief='flat', bd=0, bg='#ffffff',
                  command=more).grid(row=2, column=3, columnspan=3,
                                     sticky='ew', padx=2, pady=(2, 4))
        pop.update_idletasks()
        btn = win.focus_get() or win
        try:
            x = win.winfo_pointerx()
            y = win.winfo_pointery() + 14
        except tk.TclError:
            x, y = win.winfo_rootx() + 80, win.winfo_rooty() + 80
        pop.geometry(f'+{x}+{y}')
        pop.bind('<Escape>', close)
        pop.bind('<FocusOut>', lambda _e: pop.after(150, close))
        pop.focus_force()

    def _toggle_bookmark_note_tag(self, tag):
        """B / U / I / S 按钮：选区内全部已有该样式 -> 去掉；否则 -> 全部加上。"""
        key = {'bold': 'bold', 'italic': 'italic', 'underline': 'underline',
               'strike': 'strike'}.get(tag)
        text = self._bookmark_note_text
        sel = self._note_selection()
        if key is None or text is None or sel is None:
            if text is not None and sel is None:
                self._say('请先选中要设置格式的文字')
            return 'break'
        try:
            total = len(text.get('1.0', 'end-1c'))
            lo = len(text.get('1.0', sel[0]))
            hi = len(text.get('1.0', sel[1]))
            spans = self._note_collect_spans(text, total)
            all_on = all(note_format.style_at(spans, i).get(key) for i in range(lo, hi)) if hi > lo else False
        except tk.TclError:
            return 'break'
        return self._note_set_style(**{key: None if all_on else True})

    _BOOKMARK_TS_RE = re.compile(
        r'\[\s*(\d{1,3}:\d{2}(?::\d{2})?\.\d{3})'
        r'(?:\s*-\s*(\d{1,3}:\d{2}(?::\d{2})?\.\d{3}))?\s*\]')

    @classmethod
    def _bookmark_ts_seconds(cls, text):
        parts = str(text or '').split(':')
        try:
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
            if len(parts) == 2:
                return int(parts[0]) * 60 + float(parts[1])
        except (TypeError, ValueError):
            pass
        return None

    def _bookmark_note_raw_text(self):
        text = getattr(self, '_bookmark_note_text', None)
        if text is not None:
            try:
                return text.get('1.0', 'end-1c')
            except tk.TclError:
                pass
        return str((self._load_bookmark_note_value() or {}).get('text') or '')

    def _sync_bookmark_note_markers(self):
        try:
            raw = self._bookmark_note_raw_text()
            times = []
            seen = set()
            for m in self._BOOKMARK_TS_RE.finditer(raw):
                t = self._bookmark_ts_seconds(m.group(1))
                if t is None:
                    continue
                key = round(float(t), 3)
                if key in seen:
                    continue
                seen.add(key)
                times.append(key)
            self.timeline.note_times = sorted(times)
            self.timeline.note_marker_style = 'flag'
            self.timeline.request_redraw()
        except Exception:
            pass

    def _refresh_bookmark_note_timestamps(self):
        text = getattr(self, '_bookmark_note_text', None)
        if text is None:
            return
        try:
            raw = text.get('1.0', 'end-1c')
            text.tag_remove('timestamp', '1.0', 'end')
            for m in self._BOOKMARK_TS_RE.finditer(raw):
                text.tag_add('timestamp', f'1.0+{m.start()}c', f'1.0+{m.end()}c')
        except tk.TclError:
            pass
        self._sync_bookmark_note_markers()

    def _bookmark_timestamp_at(self, x, y):
        text = getattr(self, '_bookmark_note_text', None)
        if text is None:
            return None
        try:
            idx = text.index(f'@{int(x)},{int(y)}')
            ranges = text.tag_ranges('timestamp')
            for k in range(0, len(ranges), 2):
                a, b = str(ranges[k]), str(ranges[k + 1])
                if text.compare(idx, '>=', a) and text.compare(idx, '<', b):
                    m = self._BOOKMARK_TS_RE.search(text.get(a, b))
                    if m:
                        return self._bookmark_ts_seconds(m.group(1))
        except (tk.TclError, ValueError):
            pass
        return None

    def _on_bookmark_note_motion(self, e):
        try:
            self._bookmark_note_text.config(
                cursor='hand2' if self._bookmark_timestamp_at(e.x, e.y) is not None else 'xterm')
        except tk.TclError:
            pass

    def _on_bookmark_note_click(self, e):
        t = self._bookmark_timestamp_at(e.x, e.y)
        if t is not None:
            self._jump_bookmark_time(t)
            return 'break'
        return None

    def _insert_bookmark_note_timestamp(self):
        text = self._bookmark_note_text
        if text is None:
            return
        try:
            d = self.timeline.draft
            i = -1
            if d and 0 <= d.get('i', -1) < len(self.entries):
                i = d['i']
                start, end = float(d['start']), float(d['end'])
                stamp = f'[{_fmt(start)}-{_fmt(end)}]'
            else:
                try:
                    pos = float(self._last_pos if self._last_pos is not None else
                                (self.timeline.playhead or 0.0))
                except (TypeError, ValueError):
                    pos = 0.0
                pos = max(0.0, pos)
                stamp = f'[{_fmt(pos)}]'
                i = self._line_at(pos)
                if not (0 <= i < len(self.entries)):
                    i = self._primary_row()
            primary = ''
            secondary = ''
            if 0 <= i < len(self.entries):
                try:
                    primary, secondary = self._split_text(self.entries[i]['text'])
                except Exception:
                    primary, secondary = '', ''
            parts = []
            if self._bookmark_ts_primary_var is not None and self._bookmark_ts_primary_var.get() and primary.strip():
                parts.append(str(primary).replace('\n', ' ').strip())
            if self._bookmark_ts_secondary_var is not None and self._bookmark_ts_secondary_var.get() and secondary.strip():
                parts.append(str(secondary).replace('\n', ' ').strip())
            head = stamp
            if parts:
                stamp += ' ' + ' / '.join(parts) + '\n'
            else:
                stamp += ' '
            text.insert('insert', stamp)
            # 插入后统一按时间排序并整理空行；已是有序格式时不动整篇文本，避免闪动。
            self._normalize_bookmark_note_widget()
            self._focus_bookmark_note_stamp(head)
            self._schedule_bookmark_note_save()
        except tk.TclError:
            pass

    def _normalize_bookmark_note_widget(self):
        """把当前笔记整理为按时间升序 + 空行分隔；内容没变时不重写文本框。"""
        text = getattr(self, '_bookmark_note_text', None)
        if text is None:
            return False
        try:
            cur = self._bookmark_note_value()
            fixed = note_format.sort_note_by_timestamp(cur)
            if fixed['text'] == cur['text'] and fixed['spans'] == cur['spans']:
                self._refresh_bookmark_note_timestamps()
                return False
            self._set_bookmark_note_value(fixed)
            return True
        except tk.TclError:
            return False

    def _focus_bookmark_note_stamp(self, head):
        """把光标定位到以 head（如 [00:16:08.360]）开头的那一行末尾。"""
        text = getattr(self, '_bookmark_note_text', None)
        if text is None or not head:
            return
        try:
            raw = text.get('1.0', 'end-1c')
            offset = 0
            for ln in raw.split('\n'):
                if ln.lstrip().startswith(head):
                    idx = f'1.0+{offset + len(ln)}c'
                    text.mark_set('insert', idx)
                    text.see(idx)
                    text.focus_set()
                    return
                offset += len(ln) + 1
        except tk.TclError:
            pass

    # ---------- 笔记导出 / JSON 导入 ----------
    def _write_bookmark_note_docx(self, path):
        note_format.write_docx(path, self._bookmark_note_value())

    def _export_bookmark_note_word(self):
        parent = self.win
        base = os.path.splitext(os.path.basename(self.video_path or '笔记'))[0] or '笔记'
        path = filedialog.asksaveasfilename(
            parent=parent, title='导出笔记为 Word',
            defaultextension='.docx', initialfile=f'{base}-笔记.docx',
            filetypes=[('Word 文档', '*.docx')])
        if not path:
            return
        try:
            self._write_bookmark_note_docx(path)
        except Exception as exc:
            messagebox.showerror('导出 Word 失败', str(exc), parent=parent)
            return
        self._say(f'笔记已导出 Word：{os.path.basename(path)}')
        self._notify_exported(path)

    def _import_bookmark_note_word(self):
        parent = self.win
        path = filedialog.askopenfilename(
            parent=parent, title='导入笔记 Word',
            filetypes=[('Word 文档', '*.docx'), ('所有文件', '*.*')])
        if not path:
            return
        if path.lower().endswith('.doc'):
            messagebox.showerror('导入 Word 失败',
                                 '不支持旧版 .doc 格式。请在 Word 里另存为 .docx 后再导入。',
                                 parent=parent)
            return
        try:
            imported, notes = note_format.read_docx(path)
        except note_format.DocxImportError as exc:
            messagebox.showerror('导入 Word 失败', str(exc), parent=parent)
            return
        except Exception as exc:
            messagebox.showerror('导入 Word 失败', f'读取出错：{exc}', parent=parent)
            return
        if not imported.get('text'):
            messagebox.showinfo('导入 Word', '文档里没有可导入的文字。', parent=parent)
            return
        current = self._bookmark_note_value()
        has_current = bool((current.get('text') or '').strip())
        tip = ''
        if notes:
            tip = '\n\n注意：\n· ' + '\n· '.join(notes)
        if has_current:
            ans = messagebox.askyesnocancel(
                '导入 Word',
                f'文档共 {len(imported["text"])} 字。\n\n'
                '是：追加到当前笔记末尾\n否：覆盖当前笔记\n取消：不导入' + tip,
                parent=parent)
            if ans is None:
                return
            append = bool(ans)
        else:
            if notes and not messagebox.askokcancel(
                    '导入 Word', f'文档共 {len(imported["text"])} 字。' + tip + '\n\n继续导入？',
                    parent=parent):
                return
            append = False
        if append:
            base = current.get('text') or ''
            sep = '' if (not base or base.endswith('\n')) else '\n'
            shift = len(base) + len(sep)
            merged_spans = list(current.get('spans') or [])
            for sp in imported.get('spans') or []:
                item = dict(sp)
                item['start'] = int(sp['start']) + shift
                item['end'] = int(sp['end']) + shift
                merged_spans.append(item)
            result = {'text': base + sep + imported['text'], 'spans': merged_spans}
        else:
            result = imported
        result = self._clean_bookmark_note(result)
        if len(result['text']) >= note_format.MAX_TEXT:
            self._say(f'笔记已达 {note_format.MAX_TEXT} 字上限，超出部分被截断')
        self._flush_bookmark_note()
        self._save_bookmark_note_value(result)
        self._set_bookmark_note_value(result)
        self._refresh_bookmark_note_timestamps()
        self._say(f'已导入 Word：{os.path.basename(path)}（{"追加" if append else "覆盖"}）')

    def _export_bookmark_note_json(self):
        parent = self.win
        base = os.path.splitext(os.path.basename(self.video_path or '笔记'))[0] or '笔记'
        path = filedialog.asksaveasfilename(
            parent=parent, title='导出笔记 JSON',
            defaultextension='.json', initialfile=f'{base}-笔记.json',
            filetypes=[('JSON 文件', '*.json')])
        if not path:
            return
        payload = {
            'app': 'SubtitleLearn',
            'kind': 'bookmark_notes',
            'version': 1,
            'scope': self._bookmark_scope(),
            'video_path': self.video_path or '',
            'bookmarks': self._bookmark_items(),
            'note': self._bookmark_note_value(),
        }
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            messagebox.showerror('导出 JSON 失败', str(exc), parent=parent)
            return
        self._say(f'笔记已导出 JSON：{os.path.basename(path)}')
        self._notify_exported(path)

    def _import_bookmark_note_json(self):
        parent = self.win
        path = filedialog.askopenfilename(
            parent=parent, title='导入笔记 JSON',
            filetypes=[('JSON 文件', '*.json'), ('所有文件', '*.*')])
        if not path:
            return
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception as exc:
            messagebox.showerror('导入 JSON 失败', str(exc), parent=parent)
            return
        if not isinstance(data, dict):
            messagebox.showerror('导入 JSON 失败', '文件内容不是 JSON 对象。', parent=parent)
            return
        raw_bookmarks = data.get('bookmarks')
        if raw_bookmarks is None:
            raw_bookmarks = []
        if not isinstance(raw_bookmarks, list):
            messagebox.showerror('导入 JSON 失败', 'bookmarks 字段格式错误。', parent=parent)
            return
        note = data.get('note')
        if note is None and isinstance(data.get('text'), str):
            note = {'text': data.get('text'), 'spans': data.get('spans') or []}
        note = self._clean_bookmark_note(note)
        items = []
        for item in raw_bookmarks[:200]:
            if not isinstance(item, dict):
                continue
            try:
                t = round(float(item.get('time')), 3)
            except (TypeError, ValueError):
                continue
            if t < 0:
                continue
            items.append({'time': t, 'name': str(item.get('name') or '')[:80]})
        items.sort(key=lambda x: x['time'])
        scope = str(data.get('scope') or '')
        warning = ''
        if scope and scope != self._bookmark_scope():
            warning = '\n\n注意：文件记录的来源与当前视频不同，仍会导入到当前视频。'
        if not messagebox.askyesno(
                '导入 JSON',
                f'将覆盖当前视频的书签和笔记。{warning}\n\n继续？',
                parent=parent):
            return
        self._flush_bookmark_note()
        self._save_bookmarks(items)
        self._save_bookmark_note_value(note)
        self._set_bookmark_note_value(note)
        self._refresh_bookmark_note_timestamps()
        self._say(f'已导入笔记 JSON：{os.path.basename(path)}')
        messagebox.showinfo('导入完成', '书签和笔记已导入。', parent=parent)

    def _refresh_bookmark_window(self):
        tree = getattr(self, '_bookmark_tree', None)
        if tree is None:
            return
        try:
            if not tree.winfo_exists():
                return
        except tk.TclError:
            return
        self._bookmark_refreshing = True
        try:
            for iid in tree.get_children(''):
                tree.delete(iid)
            for idx, item in enumerate(self._bookmark_items()):
                t = float(item.get('time') or 0)
                tree.insert('', 'end', iid=str(idx),
                            values=(_fmt(t), item.get('name') or _fmt(t)))
        finally:
            self._bookmark_refreshing = False

    def _selected_bookmark_index(self):
        tree = getattr(self, '_bookmark_tree', None)
        if tree is None:
            return -1
        sel = tree.selection()
        if not sel:
            return -1
        try:
            return int(sel[0])
        except (TypeError, ValueError):
            return -1

    def _on_bookmark_select(self, _e=None):
        if self._bookmark_refreshing:
            return
        idx = self._selected_bookmark_index()
        items = self._bookmark_items()
        if 0 <= idx < len(items):
            self._jump_bookmark_time(items[idx].get('time'))

    def _jump_bookmark_time(self, t):
        try:
            t = max(0.0, float(t))
        except (TypeError, ValueError):
            return
        self._last_pos = t
        eng = self.engine
        if eng is not None and getattr(eng, 'alive', False):
            try:
                eng.command('set_property', 'pause', True)
                eng.command('seek', t, 'absolute+exact')
            except Exception:
                pass
        try:
            self.timeline.set_playhead(t)
            self.timeline.ensure_visible(t)
        except Exception:
            pass
        i = self._line_at(t)
        if 0 <= i < len(self.entries):
            self.timeline.select(i)
            try:
                self._quiet_select = True
                self.tree.selection_set(str(i))
                self.tree.focus(str(i))
                self.tree.see(str(i))
                self.win.after(80, self._clear_quiet_select)
            except tk.TclError:
                pass
        self._say(f"书签跳转：{_fmt(t)}")
        try:
            self.win.focus_set()
        except tk.TclError:
            pass

    def _bookmark_index_at_time(self, t):
        items = self._bookmark_items()
        best = -1
        best_d = 0.05
        for idx, item in enumerate(items):
            try:
                d = abs(float(item.get('time') or 0) - float(t))
            except (TypeError, ValueError):
                continue
            if d <= best_d:
                best_d = d
                best = idx
        return best

    def _on_wave_bookmark_context(self, t, event):
        idx = self._bookmark_index_at_time(t)
        if idx < 0:
            return
        menu = tk.Menu(self.win, tearoff=0)
        menu.add_command(label='编辑', command=lambda: self._edit_bookmark_index(idx))
        menu.add_command(label='重命名', command=lambda: self._rename_bookmark_index(idx))
        menu.add_command(label='删除', command=lambda: self._delete_bookmark_index(idx))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _edit_bookmark_index(self, idx):
        self._show_note_subtab('list')
        tree = getattr(self, '_bookmark_tree', None)
        if tree is not None and tree.exists(str(idx)):
            try:
                tree.selection_set(str(idx))
                tree.focus(str(idx))
                tree.see(str(idx))
            except tk.TclError:
                pass

    def _rename_bookmark_index(self, idx):
        items = self._bookmark_items()
        if not (0 <= idx < len(items)):
            return
        self._flush_bookmark_note()
        name = self._ask_bookmark_name('重命名书签', items[idx].get('name') or '')
        if name is None:
            return
        items[idx]['name'] = str(name).strip()[:80]
        self._save_bookmarks(items)

    def _delete_bookmark_index(self, idx):
        items = self._bookmark_items()
        if not (0 <= idx < len(items)):
            return
        self._flush_bookmark_note()
        del items[idx]
        self._save_bookmarks(items)
        self._say('已删除书签')

    def _rename_selected_bookmark(self, _e=None):
        idx = self._selected_bookmark_index()
        items = self._bookmark_items()
        if not (0 <= idx < len(items)):
            return 'break'
        self._flush_bookmark_note()
        name = self._ask_bookmark_name('重命名书签', items[idx].get('name') or '')
        if name is None:
            return 'break'
        items[idx]['name'] = str(name).strip()[:80]
        self._save_bookmarks(items)
        return 'break'

    def _delete_selected_bookmark(self):
        idx = self._selected_bookmark_index()
        if idx >= 0:
            self._delete_bookmark_index(idx)

    def _bookmark_context_menu(self, event):
        tree = self._bookmark_tree
        if tree is None:
            return 'break'
        iid = tree.identify_row(event.y)
        if iid:
            tree.selection_set(iid)
            tree.focus(iid)
        menu = tk.Menu(tree, tearoff=0)
        menu.add_command(label='跳转', command=lambda: self._on_bookmark_select())
        menu.add_command(label='重命名…', command=self._rename_selected_bookmark)
        menu.add_command(label='删除', command=self._delete_selected_bookmark)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return 'break'

    def _apply_bookmark_topmost(self):
        """兼容旧引用：学习笔记已并入右侧标签，不再有置顶开关。"""
        return

    def _close_bookmark_window(self):
        """兼容旧入口：学习笔记不再有独立窗口，关闭编辑器时只把未保存的笔记落盘。"""
        try:
            self._flush_bookmark_note()
        except Exception:
            pass
        self._bookmark_edit_idx = -1

    def _entry_interval_key(self, e) -> str:
        sid = e.get('seg_id')
        if sid is not None:
            return f"id:{sid}"
        raw = f"{e.get('start', 0):.3f}|{e.get('end', 0):.3f}|{e.get('text', '')}|{e.get('secondary', '')}"
        return "h:" + hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]

    @staticmethod
    def _normalize_intervals(raw):
        out = []
        if not isinstance(raw, (list, tuple)):
            return out
        for item in raw:
            try:
                if isinstance(item, dict):
                    a, b = float(item.get('a')), float(item.get('b'))
                else:
                    a, b = float(item[0]), float(item[1])
            except (TypeError, ValueError, IndexError):
                continue
            if b <= a:
                continue
            out.append({'a': round(max(0.0, a), 3), 'b': round(max(0.0, b), 3)})
            if len(out) >= FRAME_INTERVAL_MAX_PER_BLOCK:
                break
        return out

    def _entry_intervals(self, i):
        if not (0 <= i < len(self.entries)):
            return []
        return self.entries[i].get('_frame_intervals') or []

    def _active_interval(self, i=None):
        """返回 (row, idx, a, b)；没有激活区间返回 None。"""
        if i is None:
            i = self._interval_active_row
        if i is None or not (0 <= i < len(self.entries)):
            return None
        ivs = self._entry_intervals(i)
        if not ivs:
            return None
        try:
            idx = int(self.entries[i].get('_fi_active', 0))
        except (TypeError, ValueError):
            idx = 0
        idx = max(0, min(idx, len(ivs) - 1))
        iv = ivs[idx]
        return i, idx, float(iv['a']), float(iv['b'])

    def _attach_frame_intervals(self):
        """载入视频/项目后，把偏好里属于当前 scope 的区间挂到 entries 上。"""
        for e in self.entries:
            e.pop('_frame_intervals', None)
            e.pop('_fi_active', None)
        self._interval_active_row = None
        scope = self._interval_scope()
        raw_all = self._prefs.get('frame_intervals')
        if not scope or not isinstance(raw_all, dict):
            self.timeline.request_redraw()
            return
        data = raw_all.get(scope)
        if not isinstance(data, dict):
            self.timeline.request_redraw()
            return
        stored = []
        for key, rec in data.items():
            if not isinstance(rec, dict):
                continue
            ivs = self._normalize_intervals(rec.get('intervals'))
            if not ivs:
                continue
            try:
                start = float(rec.get('start', 0.0))
            except (TypeError, ValueError):
                start = 0.0
            stored.append((key, start, rec, ivs))
        used = set()
        for i, e in enumerate(self.entries):
            key = self._entry_interval_key(e)
            rec = data.get(key)
            picked = None
            if isinstance(rec, dict):
                ivs = self._normalize_intervals(rec.get('intervals'))
                if ivs:
                    picked = (rec, ivs)
            if picked is None:
                for skey, sstart, srec, sivs in stored:
                    if skey in used:
                        continue
                    if abs(float(e.get('start', 0.0)) - sstart) <= 0.05:
                        picked = (srec, sivs)
                        used.add(skey)
                        break
            if picked is None:
                continue
            rec, ivs = picked
            e['_frame_intervals'] = ivs
            try:
                idx = int(rec.get('active', 0))
            except (TypeError, ValueError):
                idx = 0
            e['_fi_active'] = max(0, min(idx, len(ivs) - 1))
            if self._interval_active_row is None:
                self._interval_active_row = i
        loaded = sum(1 for e in self.entries if e.get('_frame_intervals'))
        elog.log(f"[帧级区间] scope={scope} entries={len(self.entries)} loaded_blocks={loaded}")
        self._sync_interval_edit()
        self.timeline.request_redraw()

    def _save_frame_intervals(self):
        """把当前 entries 的临时区间写回偏好，并做数量/scope 上限清理。"""
        scope = self._interval_scope()
        if not scope:
            return
        data = {}
        total = 0
        for e in self.entries:
            ivs = self._normalize_intervals(e.get('_frame_intervals'))
            if not ivs:
                continue
            try:
                active = int(e.get('_fi_active', 0))
            except (TypeError, ValueError):
                active = 0
            active = max(0, min(active, len(ivs) - 1))
            data[self._entry_interval_key(e)] = {
                'start': round(float(e.get('start', 0.0)), 3),
                'intervals': [[iv['a'], iv['b']] for iv in ivs],
                'active': active,
            }
            total += len(ivs)
        if total > FRAME_INTERVAL_MAX_TOTAL:
            # 单个项目也超上限时，保留靠后的区间，丢掉最早的部分，避免偏好无限大
            kept = {}
            n = 0
            for key, rec in reversed(list(data.items())):
                ivs = rec.get('intervals') or []
                room = FRAME_INTERVAL_MAX_TOTAL - n
                if room <= 0:
                    break
                if len(ivs) > room:
                    rec = dict(rec)
                    rec['intervals'] = ivs[-room:]
                    ivs = rec['intervals']
                if ivs:
                    kept[key] = rec
                    n += len(ivs)
            data = {k: kept[k] for k in data if k in kept}
        raw_all = self._prefs.get('frame_intervals')
        all_map = dict(raw_all) if isinstance(raw_all, dict) else {}
        order = self._prefs.get('frame_intervals_order')
        order = list(order) if isinstance(order, (list, tuple)) else []
        if data:
            all_map[scope] = data
            order = [scope] + [s for s in order if s != scope]
        else:
            all_map.pop(scope, None)
            order = [s for s in order if s != scope]
        order = [s for s in order if s in all_map][:FRAME_INTERVAL_KEEP_SCOPES]
        # 总量上限：保留当前 scope，从最旧的 scope 开始丢，防止偏好文件无限变大
        while len(order) > 1:
            total = sum(
                len(rec.get('intervals', []))
                for s in order
                for rec in all_map.get(s, {}).values()
                if isinstance(rec, dict)
            )
            if total <= FRAME_INTERVAL_MAX_TOTAL:
                break
            old = order.pop()
            all_map.pop(old, None)
        self._prefs['frame_intervals'] = {s: all_map[s] for s in order}
        self._prefs['frame_intervals_order'] = order
        self._persist_prefs({'frame_intervals': self._prefs['frame_intervals'],
                             'frame_intervals_order': order})

    def _maybe_clear_interval_edit_for_row(self, i):
        """用户切到别的字幕块：取消原来的橙色区间编辑，避免在旧行上拖 A/B。"""
        if (self.interval_mode and self._interval_active_row is not None
                and self._interval_active_row != i):
            self._interval_active_row = None
            self._sync_interval_edit()

    def _switch_interval(self, step: int):
        """←/→：在当前字幕块内切换激活区间，只激活，不跳播放头、不自动播放。"""
        if not self.interval_mode:
            self._say("帧级间循环未开启；←/→ 不再快退/快进，快退/快进已改为 Alt+←/→")
            return
        i = self._interval_active_row
        if not (i is not None and 0 <= i < len(self.entries) and self._entry_intervals(i)):
            cand = self._mark_row()
            if 0 <= cand < len(self.entries) and self._entry_intervals(cand):
                i = cand
            else:
                alt = self._line_at(self._last_pos)
                i = alt if (0 <= alt < len(self.entries) and self._entry_intervals(alt)) else cand
        if not (0 <= i < len(self.entries)):
            self._say("当前没有字幕块")
            return
        ivs = self._entry_intervals(i)
        if not ivs:
            self._say("本块没有临时区间")
            return
        try:
            idx = int(self.entries[i].get('_fi_active', 0))
        except (TypeError, ValueError):
            idx = 0
        has_active = (self._interval_active_row == i and 0 <= idx < len(ivs))
        if has_active:
            new = (idx + step) % len(ivs)
        else:
            new = 0 if step > 0 else len(ivs) - 1
        self._set_active_interval(i, new)

    def _set_active_interval(self, i, idx):
        if not (0 <= i < len(self.entries)):
            return
        ivs = self._entry_intervals(i)
        if not ivs:
            return
        idx = max(0, min(int(idx), len(ivs) - 1))
        self.entries[i]['_fi_active'] = idx
        self._interval_active_row = i
        self.timeline.select(i)
        self._sync_interval_edit()
        self._save_frame_intervals()
        iv = ivs[idx]
        self._say(f"激活区间 {idx + 1}/{len(ivs)}：{_fmt(iv['a'])} → {_fmt(iv['b'])}")

    def _on_interval_click(self, i, idx):
        """点波形上的临时区间：只激活，不跳播放头；S/D 随它走。"""
        if str(i) not in self.tree.selection():
            self._quiet_select = True
            self.tree.selection_set(str(i))
            self.tree.focus(str(i))
            self.win.after(80, self._clear_quiet_select)
        self._set_active_interval(i, idx)

    def _clear_intervals_current(self):
        i = self._interval_active_row
        if i is None:
            i = self._mark_row()
        if not (0 <= i < len(self.entries)):
            return
        self.entries[i].pop('_frame_intervals', None)
        self.entries[i].pop('_fi_active', None)
        self._interval_active_row = None
        self._interval_pending = None
        self.timeline.interval_pending = None
        self.timeline.request_redraw()
        self._sync_interval_edit()
        self._save_frame_intervals()
        self._say(f"已清除 #{i + 1} 的临时区间")

    def _sync_interval_edit(self):
        """把激活区间交给波形：淡黄底 + 可拖的橙色 A区/B区 线。"""
        iv = self._active_interval() if self.interval_mode else None
        if iv is None:
            self.timeline.interval_edit = None
        else:
            i, _idx, a, b = iv
            self.timeline.interval_edit = {'i': i, 'start': a, 'end': b}
        self.timeline.request_redraw()

    def _on_interval_drag(self, i, part, t):
        """拖动橙色 A区 / B区 线：只改临时区间，不碰 SRT。"""
        iv = self._active_interval(i)
        if iv is None:
            return False
        e = self.entries[i]
        _, idx, a, b = iv
        snapped, frame = self._snap_frame(t)
        snapped = max(float(e['start']), min(float(e['end']), snapped))
        if part == 'fi_start':
            new_a = min(snapped, b - frame)
            new_a = max(float(e['start']), new_a)
            if abs(new_a - a) < 1e-4:
                return False
            self._entry_intervals(i)[idx]['a'] = round(new_a, 3)
            self.timeline.interval_edit = {'i': i, 'start': new_a, 'end': b}
        else:
            new_b = max(snapped, a + frame)
            new_b = min(float(e['end']), new_b)
            if abs(new_b - b) < 1e-4:
                return False
            self._entry_intervals(i)[idx]['b'] = round(new_b, 3)
            self.timeline.interval_edit = {'i': i, 'start': a, 'end': new_b}
        self._interval_active_row = i
        self.timeline.request_redraw()
        return True

    def _on_interval_drag_done(self, i, part):
        self._save_frame_intervals()
        iv = self._active_interval(i)
        if iv is not None:
            self._say(f"区间 {iv[1] + 1} 已调整：{_fmt(iv[2])} → {_fmt(iv[3])}")

    def _nudge_active_interval(self, direction: int):
        iv = self._active_interval()
        if iv is None:
            self._say("先建或在波形上点一个激活区间")
            return False
        i, idx, a, b = iv
        e = self.entries[i]
        frame, _fps = self._frame_seconds()
        new_b = b + direction * frame
        new_b = max(a + frame, min(float(e['end']), new_b))
        if abs(new_b - b) < 1e-4:
            self._say("区间 B 点已到边界")
            return False
        self._entry_intervals(i)[idx]['b'] = round(new_b, 3)
        self._interval_active_row = i
        self._sync_interval_edit()
        self._save_frame_intervals()
        self._say(f"区间 {idx + 1} B：{_fmt(new_b)}（{'后退' if direction < 0 else '前进'} 1 帧）")
        return True

    def _delete_active_interval(self):
        iv = self._active_interval()
        if iv is None:
            self._say("当前没有可删除的区间")
            return
        i, idx, _a, _b = iv
        ivs = self._entry_intervals(i)
        if not (0 <= idx < len(ivs)):
            return
        ivs.pop(idx)
        if ivs:
            self.entries[i]['_fi_active'] = max(0, min(idx, len(ivs) - 1))
        else:
            self.entries[i].pop('_frame_intervals', None)
            self.entries[i].pop('_fi_active', None)
            self._interval_active_row = None
        self._interval_pending = None
        self.timeline.interval_pending = None
        self.timeline.request_redraw()
        self._sync_interval_edit()
        self._save_frame_intervals()
        self._say(f"已删除区间 {idx + 1}")

    def _arm_loop(self, i: int, seek_in: bool = False, keep_hold: bool = False,
                  start_pass=None):
        """给第 i 行设置 mpv 的 A-B 循环（次数：播放 n 遍 = 回跳 n-1 次；无限 = inf）"""
        eng = self.engine
        a, b = self._loop_range(i)
        n = self.loop_count_pref()
        try:
            pass_no = int(start_pass) if start_pass is not None else 1
        except (TypeError, ValueError):
            pass_no = 1
        if n is None:
            pass_no = max(1, pass_no)
            count = "inf"
        else:
            pass_no = max(1, min(int(n), pass_no))
            count = int(n) - pass_no
        if start_pass is None:
            self._loop_suspend_carry = None
        loop_b = (self._pause_display_pos(a, b)
                  if self.pause_subtitle_visible_pref() else b)
        eng.stop_at = None                           # 换句：撤掉上一句“最后一遍”的 B 点暂停
        if not keep_hold:
            self.timeline.hold_active = None             # 换句：清掉 B 点暂停时固定住的底色 / 播放头
            self.timeline.hold_playhead = None
            self._loop_hold_row = None
        key = (a, loop_b, count)
        if key != self._loop_range_set:
            eng.command("set_property", "ab-loop-count", count)
            eng.command("set_property", "ab-loop-a", a)
            eng.command("set_property", "ab-loop-b", loop_b)
            self._loop_range_set = key
        elog.log(f"[正常循环] arm line={i + 1} a={a:.3f} b={b:.3f} "
                 f"loop_b={loop_b:.3f} pass={pass_no} jumps={count} "
                 f"show_pause_sub={self.pause_subtitle_visible_pref()}")
        self._loop_line = i
        self._loop_pass = pass_no                    # 这一行的第几遍（状态栏实时提示用）
        self._loop_last_pos = None
        try:
            _nxt = self.entries[i + 1] if i + 1 < len(self.entries) else None
            elog.log(f"循环范围: line={i} A={a:.3f} B={b:.3f} "
                     f"next_start={_nxt['start'] if _nxt else None} "
                     f"next_end={_nxt['end'] if _nxt else None} "
                     f"overlap={bool(_nxt and float(_nxt['start']) < b)}")
        except Exception:
            pass
        if seek_in or not (a - 0.05 <= self._last_pos <= b):
            eng.command("seek", a, "absolute+exact")          # 播放位置在这一句之外时，先回到句首
            self._last_pos = a
            # 恢复/重开无限循环时，mpv 在 seek 生效前仍可能上报旧位置 B。
            # 若不屏蔽这段旧位置，B→A 的 seek 会被 _update_loop_status 误判成
            # 完成一圈，刚恢复的 3/∞ 会瞬间变成 4/∞。
            self._seek_guard = (a, time.time() + SEEK_GUARD_S)
        # 停在 B 点 / 固定高亮时编辑 A/B、文字、拆分：明确保持暂停，不能因为同步循环又播起来
        if keep_hold and (self.timeline.hold_playhead is not None
                          or self.timeline.hold_active is not None):
            eng.command("set_property", "pause", True)
        else:
            if (self.timeline.hold_active is not None
                    and self.timeline.hold_playhead is None):
                self.timeline.hold_active = None          # 编辑时临时钉住的激活行：开始播放就解除
                self.timeline.request_redraw()
            eng.command("set_property", "pause", False)
        self._sync_loop_selection(i)

    def _sync_loop_selection(self, i: int):
        """字幕行循环自动推进时，保持单行选中与当前循环行一致。

        普通播放、只播放不循环、多选、单元格编辑和跟读模式不走这里；同步选中
        只更新序列，不跳播放头，也不触发 _on_tree_select 的跳转/查词逻辑。
        """
        if not (self.loop_on and 0 <= i < len(self.entries)):
            return
        if getattr(self, '_cell_edit', None) is not None:
            return
        if getattr(self, '_f6_hold', False) or getattr(self, '_follow_active', lambda: False)():
            return
        if (getattr(self, '_wave_edit_session_active', False)
                or getattr(self, '_wave_edit_pause_hold', False)):
            return
        tree = getattr(self, 'tree', None)
        if tree is None or not hasattr(tree, 'selection'):
            return
        try:
            sel = tree.selection()
        except tk.TclError:
            return
        if len(sel) != 1:
            return
        if sel[0] == str(i) and getattr(self.timeline, 'selected', -1) == i:
            return
        old_quiet = bool(getattr(self, '_quiet_select', False))
        self._quiet_select = True
        try:
            tree.selection_set(str(i))
            tree.focus(str(i))
            self.timeline.select(i)
        except tk.TclError:
            self._quiet_select = old_quiet
            return
        if not old_quiet:
            try:
                self.win.after(80, self._clear_quiet_select)
            except tk.TclError:
                self._quiet_select = False
        elog.log(f"[循环选中同步] line={i + 1}")

    def _sync_loop(self, seek_in: bool = False, keep_hold: bool = False):
        """循环开着时，让 mpv 的 A-B 循环对准“该循环的那一行”：
        播放头所在行；播放头在空隙里就取下一行，并跳过空隙。有草稿时被拖动的那一行循环草稿范围"""
        eng = self.engine
        if not (eng and eng.alive):
            return
        if (getattr(self, '_wave_edit_session_active', False)
                or getattr(self, '_wave_edit_pause_hold', False)):
            return
        if self._loop_suspended is not None:
            return                                                # S/D 试听挂起期间不要偷偷恢复循环
        if not self.loop_on or not self.entries:
            if not self.loop_on:
                self._clear_loop()
            return
        d = self.timeline.draft
        pos = self._last_pos
        ha = self.timeline.hold_active
        sel = getattr(self.timeline, 'selected', -1)
        # 两句开始时间完全相同时，_line_at 永远返回最早的那一行；用户刚点选
        # 另一行并跳到它的 A 点时，必须优先使用显式选中的行，否则循环会
        # 立刻把目标抢回上一行并在旧句尾暂停。
        selected_at_start = (
            0 <= sel < len(self.entries)
            and pos is not None
            and abs(float(pos) - float(self.entries[sel]['start'])) <= 0.08)
        if selected_at_start:
            i = sel
            elog.log(f"[循环目标] 显式选中 line={i + 1} pos={float(pos):.3f}")
        elif ha is not None and 0 <= ha < len(self.entries):
            # 停在 B 点等待 / A 点固定高亮时，循环目标仍是这一行；编辑别的行不能把黄色带走
            i = ha
        elif d and 0 <= d['i'] < len(self.entries):
            i = d['i']
        else:
            i = self._line_at(pos)
        if i < 0:
            i = self._next_line_after(pos)
            seek_in = True                                    # 空隙里：跳到下一句开头
        if i < 0:
            self._clear_loop()                                # 最后一句之后：不再循环，正常播到结尾
            self._loop_line = -1
            return
        keep_hold = keep_hold or (ha is not None and i == ha)
        self._arm_loop(i, seek_in=seek_in, keep_hold=keep_hold)
        self._say(self._loop_status_text(i))

    def _loop_status_text(self, i: int) -> str:
        """字幕行循环的状态栏文案：带“第几遍 / 共几遍”，随实际循环动态更新"""
        a, b = self._loop_range(i)
        n = self.loop_count_pref()
        total = "∞" if n is None else str(n)
        d = self.timeline.draft
        tag = "（草稿，按 G 提交）" if (d and d['i'] == i) else ""
        tail = "，播完停在句尾" if (n is not None and self.pause_at_end_pref()) else ""
        return (f"字幕行循环 #{i + 1}  第 {self._loop_pass}/{total} 遍  "
                f"{_fmt(a)} → {_fmt(b)}{tail}{tag} · {self._loop_exit_key()} 退出")

    def _loop_exit_key(self) -> str:
        try:
            return self.keymap.display('loop')
        except Exception:
            return 'Ctrl+L'

    def _loop_current_pass(self, i: int, total) -> int:
        """当前实际进行到第几遍；有限循环以 mpv 剩余回跳数为准。"""
        try:
            pass_no = max(1, int(self._loop_pass or 1))
        except (TypeError, ValueError):
            pass_no = 1
        if total is None:
            return pass_no
        try:
            total = int(total)
        except (TypeError, ValueError):
            return 1
        if self._loop_line == i:
            left = getattr(self.engine, 'loops_left', None) if self.engine else None
            if isinstance(left, int) and left >= 0:
                pass_no = total - int(left)
        return max(1, min(total, pass_no))

    def _loop_suspend_snapshot(self, i: int):
        """在 S/D/F5/F6 试听挂起循环前，记录当前遍数和范围。"""
        if not self.loop_on or not (0 <= i < len(self.entries)):
            return None
        n = self.loop_count_pref()
        try:
            a, b = self._loop_range(i)
            a, b = float(a), float(b)
        except (IndexError, TypeError, ValueError):
            a = b = None
        pass_no = None
        for source in (self._loop_suspended,
                       getattr(self, '_loop_suspend_carry', None)):
            if not isinstance(source, dict):
                continue
            try:
                if int(source.get('line', -1)) != i:
                    continue
                if source.get('total') != n:
                    continue
                if (source.get('a') is None or source.get('b') is None
                        or a is None or b is None):
                    continue
                if (abs(float(source['a']) - a) > 1e-6
                        or abs(float(source['b']) - b) > 1e-6):
                    continue
                pass_no = int(source.get('pass') or 1)
                break
            except (TypeError, ValueError):
                continue
        if pass_no is None:
            suspended = bool(
                self._loop_suspended is not None
                or getattr(self, '_loop_suspend_carry', None) is not None
                or self._once_wait)
            if self._loop_line == i and not suspended:
                pass_no = self._loop_current_pass(i, n)
            else:
                pass_no = 1
        if n is None:
            pass_no = max(1, int(pass_no or 1))
        else:
            pass_no = max(1, min(int(n), int(pass_no or 1)))
        snap = {'line': int(i), 'pass': pass_no, 'total': n, 'a': a, 'b': b}
        self._loop_suspend_carry = dict(snap)
        return snap

    def _suspended_loop_pass(self, i: int) -> int:
        info = self._loop_suspended
        if not isinstance(info, dict) or info.get('line') != i:
            info = getattr(self, '_loop_suspend_carry', None)
        pass_no = 1
        if isinstance(info, dict) and info.get('line') == i:
            try:
                pass_no = max(1, int(info.get('pass') or 1))
            except (TypeError, ValueError):
                pass_no = 1
        n = self.loop_count_pref()
        if n is not None:
            pass_no = max(1, min(int(n), pass_no))
        return pass_no

    def _update_loop_status(self, pos):
        """轮询里调用：遍数变了才刷新状态栏，不每帧刷。
        有限次数：mpv 的 remaining-ab-loops 直接能算出当前第几遍；
        无限次数：靠位置回跳（从 B 跳回 A）自己数。"""
        i = self._loop_line
        if not self.loop_on or not (0 <= i < len(self.entries)):
            self._loop_last_pos = None
            return
        n = self.loop_count_pref()
        eng = self.engine
        changed = False
        if n is not None:
            left = getattr(eng, 'loops_left', None) if eng else None
            if isinstance(left, int) and left >= 0:
                p = max(1, min(n, n - left))
                if p != self._loop_pass:
                    self._loop_pass = p
                    changed = True
                # 最后一遍（没有回跳了）：让读线程在 B 点就暂停，别冲过 B 再被 _handoff 拉回来——
                # 那一瞬间播放头在 B 右边，激活块会闪一下没底色。
                if left == 0 and i >= 0 and self._gap_after is None and self._once is None:
                    try:
                        a, b = self._loop_range(i)
                    except (IndexError, TypeError):
                        b = None
                    if b is not None and eng and eng.alive:
                        # 最后一遍不要读线程 seek 回 B：seek 会清空字幕 overlay，
                        # 表现为句尾暂停时闪一下，偶尔停下后没有字幕。
                        # 停在 B 前一帧、只暂停不 seek，主线程再决定是否保留当前帧。
                        stop_b = self._loop_pause_safe_pos(a, b)
                        if eng.stop_at != stop_b:
                            eng.arm_stop_at(stop_b, seek_back=False)
                elif left > 0 and eng is not None and eng.stop_at is not None:
                    # 刚换到新的一句时 mpv 可能还来不及上报新的剩余次数：先把上一句的暂停保险撤掉
                    eng.stop_at = None
                    eng.stopped_at = None
        else:
            if pos is not None:
                try:
                    a, b = self._loop_range(i)
                    drop = max(0.15, (b - a) * 0.5)
                except (IndexError, TypeError):
                    drop = 0.3
                if self._loop_last_pos is not None and pos < self._loop_last_pos - drop:
                    self._loop_pass += 1
                    changed = True
                self._loop_last_pos = pos
        if changed:
            self._say(self._loop_status_text(i))

    def _handoff(self, pos):
        """轮询里调用：一句的次数播完、位置越过句尾后，跳到下一句（或在句尾暂停）。
        无限循环不会触发；空隙里的位置也会被带到下一句开头"""
        if not (self.loop_on and pos is not None):
            return
        if self._loop_suspended is not None or self._once_wait:
            return                                                # S/D 试听停 B：等空格决定是否恢复循环
        if self._gap_after is not None:                           # 正在行间停顿：别接管
            return
        eng = self.engine
        if eng is None or not eng.alive or time.time() < self._handoff_until:
            return
        stopped = eng.stopped_at is not None                # 读线程已经在 B 点暂停（最后一遍）
        if stopped:
            eng.stopped_at = None
        if self._drag_in_progress() or self.timeline.draft or self._end_paused:
            return
        i = self._loop_line
        if not (0 <= i < len(self.entries)):
            # 没有设置循环（例如刚开启时在空隙里、或上次处理到末尾）：播放头进了某一句就接管它
            if self._line_at(pos) >= 0 or self._next_line_after(pos) >= 0:
                self._sync_loop()
            return
        a, b = self._loop_range(i)
        n = self.loop_count_pref()
        if b - 0.40 <= float(pos) <= b + 0.40:
            elog.log(f"循环B交接: line={i} pos={float(pos):.3f} B={b:.3f} "
                     f"loops_left={getattr(eng, 'loops_left', None)} stopped={stopped}")
        # mpv 在 25fps 下可能从 B 前 0.04 秒直接回跳到 A，不保证上报精确 B；
        # 最后一圈用一帧的容差收尾，否则会停在循环里永远不结束。
        at_b = bool(pos is not None and b - 0.04 <= float(pos) <= b + 0.04)
        paused_at_b = bool(at_b and getattr(eng, 'paused', None) is True)
        if n is not None and eng.loops_left == 0 and (
                pos > b + 0.005 or stopped or at_b):
            # 有限次数：这一句播完了、已越过句尾（或读线程已在 B 点暂停）
            elog.log(f"循环B收尾: line={i} pos={float(pos):.3f} B={b:.3f} "
                     f"loops_left={getattr(eng, 'loops_left', None)} "
                     f"paused={getattr(eng, 'paused', None)} paused_at_b={paused_at_b}")
            if self.pause_at_end_pref():
                eng.command("set_property", "pause", True)    # 先暂停
                self._clear_loop()
                pause_pos = self._loop_pause_safe_pos(a, b)
                # 已经停在 B 前、且当前帧仍在本句内：不要为回退一帧再 seek。
                # 这次 seek 会清空字幕约 1–2 帧，正是每换一句都闪一下的来源。
                try:
                    _pos = float(pos) if pos is not None else None
                except (TypeError, ValueError):
                    _pos = None
                keep_frame = bool(_pos is not None
                                  and b - 0.20 <= _pos < b)
                if not keep_frame:
                    eng.command("seek", pause_pos, "absolute+exact")
                self._ensure_pause_subtitles_visible()
                elog.log(f"[正常循环] 句尾暂停 line={i + 1} a={a:.3f} b={b:.3f} "
                         f"pause_pos={pause_pos:.3f} keep_frame={keep_frame} "
                         f"pos={pos} sub_mode={self.sub_mode} "
                         f"show_sub={self.pause_subtitle_visible_pref()}")
                self._last_pos = b
                # B 是开区间：不固定激活块的话，停在这里会没有黄色底
                self.timeline.hold_active = i
                self.timeline.hold_playhead = b
                self.timeline.set_playhead(b)
                self.timeline.request_redraw()
                self._loop_line = -1
                self._end_paused = True
                self._once_line = i
                self._say(f"#{i + 1} 循环 {n} 遍完成，已在句尾暂停；"
                          f"按空格继续进入下一句，S 从 A 重播，D 再听句尾；"
                          f"{self._loop_exit_key()} 退出字幕行循环")
                self._handoff_until = time.time() + 0.3
                return
            self._handoff_to_next(i, pos)
        elif not (a - 0.3 <= pos <= b + 0.3):
            # 播放头被带到了这一句之外（点了波形 / 标尺 / 字幕表其他行）：让循环跟过去
            self._handoff_until = time.time() + 0.15
            self._sync_loop()

    def _handoff_to_next(self, i: int, pos):
        nxt = self._next_line_after(self.entries[i]['start'])
        self._handoff_until = time.time() + 0.15
        if nxt < 0:                                            # 最后一句：不再循环，正常播到结束
            # 必须先退出 loop_on。否则 hold_active 会让下一次 _sync_loop()
            # 又把同一行重新 arm 一遍，造成“播放头卡在 B、状态栏来回闪”。
            self.loop_on = False
            try:
                if getattr(self, '_loop_var', None) is not None:
                    self._loop_var.set(False)
            except tk.TclError:
                pass
            self._clear_loop()
            self._loop_line = -1
            self._loop_hold_row = None
            self.timeline.hold_active = i
            self.timeline.hold_playhead = None
            self.timeline.request_redraw()
            elog.log(f"[循环最后一行] stop loop row={i + 1} filter={self._only_unmastered} "
                     f"entries={len(self.entries)}")
            self._say("已循环到最后一句，继续正常播放")
            return
        a, b = self._loop_range(i)

        def go():
            if not self.loop_on or self._preview is not None:
                return
            self._arm_loop(nxt, seek_in=True)
            self._say(self._loop_status_text(nxt))

        self._loop_line = -1                                  # 停顿期间不让 _handoff 接管
        self._loop_range_set = None
        self._clear_loop()
        if not self._begin_line_gap(
                a, b, i, go,
                prefix=f"字幕行循环 #{i + 1} · {self._loop_exit_key()} 退出"):
            go()

    # ---------- 行间停顿（字幕行循环 / 右键播放选中行 共用） ----------
    def gap_mode_pref(self) -> str:
        """行间停顿方式：none=不停顿（默认）/ ratio=按本行时长倍数 / sec=固定秒数"""
        m = self._prefs.get('line_gap_mode', 'none')
        return m if m in ('none', 'ratio', 'sec') else 'none'

    def gap_ratio_pref(self) -> float:
        try:
            v = float(self._prefs.get('line_gap_ratio', 1.5))
        except (TypeError, ValueError):
            v = 1.5
        return max(0.1, min(10.0, v))

    def gap_sec_pref(self) -> float:
        try:
            v = float(self._prefs.get('line_gap_sec', 2.5))
        except (TypeError, ValueError):
            v = 2.5
        return max(0.0, min(30.0, v))

    def _line_gap_seconds(self, a: float, b: float) -> float:
        """要停顿多少秒；0 表示不停顿（默认）"""
        if self._follow_active():
            return self._follow_gap_seconds(a, b)
        m = self.gap_mode_pref()
        if m == 'ratio':
            return max(0.0, (float(b) - float(a)) * self.gap_ratio_pref())
        if m == 'sec':
            return self.gap_sec_pref()
        return 0.0

    def _gap_how(self) -> str:
        if self._follow_active():
            return self._follow_gap_how()
        m = self.gap_mode_pref()
        if m == 'ratio':
            return f"{self.gap_ratio_pref():g}× 本行时长"
        return f"{self.gap_sec_pref():g} 秒"

    def _follow_pause_subtitles(self) -> bool:
        return (self.follow_show_pause_subtitles_pref()
                if self._follow_active() else self.pause_subtitle_visible_pref())

    def _pause_display_pos(self, a, b) -> float:
        """暂停时的显示位置。

        非跟读模式默认停在 B；句尾暂停且字幕可见时，最多退 1 帧，
        既保留最后一句字幕，又不吞掉多帧音频/视频。
        """
        try:
            a, b = float(a), float(b)
            if not self._follow_pause_subtitles():
                return b
            frame = 0.04
            try:
                frame, _fps = self._frame_seconds()
            except Exception:
                pass
            margin = min(max(0.001, float(frame)), max(0.001, (b - a) * 0.25))
            return max(a + 0.001, b - margin)
        except (TypeError, ValueError):
            return float(b)

    def _block_inside_pos(self, a, b) -> float:
        """返回 B 点内侧最多 1 帧的位置，保证播放头仍落在字幕块内。"""
        try:
            a, b = float(a), float(b)
            frame = 0.04
            try:
                frame, _fps = self._frame_seconds()
            except Exception:
                pass
            margin = min(max(0.001, float(frame)), max(0.001, (b - a) * 0.25))
            return max(a + 0.001, b - margin)
        except (TypeError, ValueError):
            return float(b)

    def _ensure_pause_subtitles_visible(self):
        if not self._follow_pause_subtitles():
            elog.log(f"[字幕暂停] hidden follow={self._follow_active()} "
                     f"pref={self.pause_subtitle_visible_pref()}")
            return
        elog.log(f"[字幕暂停] show follow={self._follow_active()} "
                 f"mode={self.sub_mode} pref={self.pause_subtitle_visible_pref()}")
        self._restore_preview_subtitles()
        try:
            if self.sub_mode != 'none':
                eng = self.engine
                ids = self._sub_track_ids()
                tid = ids.get(self.sub_mode)
                # 已显示在正确轨道上时不要再 set sid；重置轨道会重建字幕 overlay，
                # 每次句尾暂停都会闪一下。只在轨道缺失/不可见时 apply。
                if (tid is not None and eng is not None
                        and getattr(eng, 'sid', None) == tid
                        and getattr(eng, 'sub_visible', False)):
                    elog.log(f"[字幕暂停] 保持现有字幕轨 sid={tid}")
                else:
                    self.apply_sub_mode()
        except Exception:
            pass

    def _once_start_pos(self, i, a, b, start) -> float:
        """S/D 从 A 开始时，若上一句 B 与当前 A 相接，后移一个多帧再 seek。

        mpv 在 B=A 的同一时间点可能先绘出上一句字幕；后移一帧可避开这个
        边界，同时不改变当前句的结束位置。
        """
        try:
            if not (0 < i < len(self.entries)):
                return start
            prev_end = float(self.entries[i - 1]['end'])
            frame, _fps = self._frame_seconds()
            if abs(prev_end - float(a)) <= max(0.025, float(frame) * 1.1):
                shifted = min(float(b) - 0.001,
                              float(a) + max(0.001, float(frame) * 1.1))
                elog.log(f"[单次播放] 相邻边界起点后移 row={i + 1} "
                         f"a={float(a):.3f} start={shifted:.3f} prev_b={prev_end:.3f}")
                return max(float(a), shifted)
        except (IndexError, KeyError, TypeError, ValueError):
            pass
        return start

    def _loop_pause_safe_pos(self, a, b) -> float:
        """字幕行循环的句尾停靠点：离 B 最多 1 帧，避免落在下一句边界。"""
        try:
            a, b = float(a), float(b)
            frame = 0.04
            try:
                frame, _fps = self._frame_seconds()
            except Exception:
                pass
            margin = min(max(0.001, float(frame)), max(0.001, (b - a) * 0.25))
            return max(a + 0.001, b - margin)
        except (TypeError, ValueError):
            return float(b)

    def _once_pause_pos(self, a, b) -> float:
        """S/D 关闭停顿字幕时，停在 B 前一帧，避免进入下一句 cue。"""
        if not self.pause_subtitle_visible_pref():
            return self._block_inside_pos(a, b)
        return self._pause_display_pos(a, b)

    def _follow_pause_safe_pos(self, a, b) -> float:
        """逐遍停顿关闭字幕时，实际停在 B 前一帧，避免进入下一句 cue。"""
        if self._follow_active() and not self._follow_pause_subtitles():
            return self._block_inside_pos(a, b)
        return self._pause_display_pos(a, b)

    def _begin_line_gap(self, a, b, row, on_done, prefix='') -> bool:
        """行间停顿：暂停并把播放头停在 B（激活块固定在这一行），等 gap 秒后执行 on_done。
        返回 False 表示设置里是“不停顿”，调用方应立即继续。"""
        gap = self._line_gap_seconds(a, b)
        if gap <= 0.01:
            return False
        eng = self.engine
        pause_pos = self._follow_pause_safe_pos(a, b)
        show_pause_sub = self._follow_pause_subtitles()
        if eng and eng.alive:
            eng.command("set_property", "pause", True)
            eng.command("seek", pause_pos, "absolute+exact")
            self._ensure_pause_subtitles_visible()
        self._last_pos = float(b)
        elog.log(
            f"[跟读/停顿] follow={self._follow_active()} row={row + 1} "
            f"a={float(a):.3f} b={float(b):.3f} pause_pos={pause_pos:.3f} "
            f"gap={gap:.3f} how={self._gap_how()} sub_mode={self.sub_mode} "
            f"show_sub={show_pause_sub} pref_pause_sub={self.pause_subtitle_visible_pref()}")
        self._cancel_gap()
        self._gap_done = on_done
        self._gap_until = time.time() + gap
        self._gap_prefix = prefix
        self.timeline.hold_active = row
        self.timeline.hold_playhead = float(b)
        self.timeline.set_playhead(float(b))
        self.timeline.request_redraw()
        if self._follow_active() and not self.follow_show_pause_subtitles_pref():
            self._hide_preview_subtitles()
        self._gap_after = self.win.after(int(gap * 1000), self._finish_gap)
        self._gap_tick = self.win.after(200, self._tick_gap)
        label = "跟读停顿" if self._follow_active() else "行间停顿"
        self._say(f"{prefix}  {label} {gap:.1f} 秒（{self._gap_how()}）…")
        return True

    def _tick_gap(self):
        self._gap_tick = None
        if self._gap_after is None:
            return
        left = max(0.0, self._gap_until - time.time())
        label = "跟读停顿" if self._follow_active() else "行间停顿"
        seconds = max(0, int(left + 0.999))
        text = f"{self._gap_prefix}  {label}，剩余 {seconds} 秒（{self._gap_how()}）"
        # 只在整秒变化时刷新，避免状态栏每 200ms 抖一次。
        if text != getattr(self, '_gap_last_text', None):
            self._gap_last_text = text
            self._say(text)
        if left > 0:
            self._gap_tick = self.win.after(250, self._tick_gap)

    def _finish_gap(self):
        cb = self._gap_done
        elog.log(f"[跟读/停顿] finish follow={self._follow_active()} "
                 f"prefix={getattr(self, '_gap_prefix', '')!r}")
        self._clear_gap_state()
        self._clear_hold()
        if cb is not None:
            cb()

    def _cancel_gap(self):
        """取消行间停顿（不动暂停状态；调用方自己决定继续/暂停）"""
        self._clear_gap_state()

    def _clear_gap_state(self):
        for attr in ('_gap_after', '_gap_tick'):
            aid = getattr(self, attr)
            if aid is not None:
                try:
                    self.win.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        self._gap_done = None
        self._gap_prefix = ''
        self._gap_until = 0.0
        self._gap_last_text = None

    # ---------- 右键“播放选中行”：按设置里的循环次数播几遍（行与行之间的空隙跳过） ----------
    def _cancel_preview(self):
        """结束“播放选中行”：清掉按段推进的状态、mpv 的 stop_at 和固定住的激活块"""
        self._restore_preview_subtitles()
        self._cancel_preview_resume()
        if self._follow_ab is not None:
            self._stop_follow_ab()
            return True
        if self._preview is None:
            return False
        p = self._preview
        was_follow = bool(p.get('follow'))
        restore_loop = bool(p.get('follow_restore_loop'))
        was_gap = self._gap_after is not None
        follow_row = p['rows'][p['idx']] if (was_follow and p.get('rows')) else -1
        follow_a = p['segs'][p['idx']][0] if (was_follow and p.get('segs')) else 0.0
        follow_b = p['segs'][p['idx']][1] if (was_follow and p.get('segs')) else 0.0
        if was_follow:
            elog.log(f"[跟读] cancel active idx={p.get('idx')} "
                     f"restore_loop={restore_loop} gap={was_gap}")
        self._cancel_gap()
        self._preview = None
        eng = self.engine
        if eng and eng.alive:
            eng.stop_at = None
            eng.stopped_at = None
            if was_follow:
                try:
                    eng.command("set_property", "pause", True)
                except Exception:
                    pass
        self._loop_line = -1
        self._loop_range_set = None
        self._clear_loop()
        self._clear_hold()
        if was_follow:
            self.loop_on = restore_loop
            try:
                if getattr(self, '_loop_var', None) is not None:
                    self._loop_var.set(restore_loop)
            except tk.TclError:
                pass
            # 退出跟读时：当前帧在块内就保留；停在 B 或块外才退回句尾内侧。
            if eng and eng.alive and 0 <= follow_row < len(self.entries):
                try:
                    raw_pos = eng.get_position()
                    cur_pos = raw_pos[0] if isinstance(raw_pos, (tuple, list)) and raw_pos else raw_pos
                    inside = (cur_pos is not None
                              and float(follow_a) <= float(cur_pos) < float(follow_b))
                    stop_pos = float(cur_pos) if inside else self._block_inside_pos(follow_a, follow_b)
                    if not inside:
                        eng.command("seek", stop_pos, "absolute+exact")
                        self._seek_guard = (stop_pos, time.time() + SEEK_GUARD_S)
                    self._last_pos = stop_pos
                    self.timeline.hold_active = follow_row
                    self.timeline.hold_playhead = stop_pos
                    self.timeline.set_playhead(stop_pos)
                    self.timeline.request_redraw()
                    elog.log(f"[跟读] stop playhead row={follow_row + 1} "
                             f"a={follow_a:.3f} b={follow_b:.3f} current={cur_pos} "
                             f"keep_inside={inside} pos={stop_pos:.3f}")
                except Exception as exc:
                    elog.log(f"[跟读] stop restore playhead failed: {exc!r}")
        return True

    def play_selected_rows(self, _e=None):
        """右键菜单：播放选中的行（连续或跨行都行），遍数 = 设置 → 播放 → 循环次数（0 = 无限）。
        单行复读用 mpv 原生 A-B 循环（和字幕行循环同一套回跳）；多行逐段播放、跳过行间空隙。"""
        elog.log("右键循环选中行")
        eng = self.engine
        if not (eng and eng.alive and self.video_path):
            self._say("请先打开视频再播放")
            return 'break'
        sel = sorted(int(x) for x in self.tree.selection())
        sel = [i for i in sel if 0 <= i < len(self.entries)
               and self._row_visible_for_filter(i)]
        if not sel:
            self._say("请先选中要播放的未掌握行")
            return 'break'
        if self.loop_on:
            self.set_loop(False)                        # 字幕行循环和“按段预览”互斥
        self._end_paused = False
        self._cancel_once_clear()
        self._cancel_preview()
        self._cancel_gap()
        self._clear_loop()
        segs = [(float(a), float(b)) for a, b in (self._loop_range(i) for i in sel)]
        n = self.loop_count_pref()
        self._preview = {'rows': list(sel), 'segs': segs, 'idx': 0, 'pass': 1, 'n': n,
                         'native': len(sel) == 1}
        # 从别的行开始预览时，seek 生效前视频会先显示旧位置的字幕，看起来像“旧句→选中句”依次闪一次。
        # 首帧 seek 期间先藏字幕，位置到 A 附近再恢复。
        a0, b0 = segs[0]
        if not (a0 - 0.35 <= self._last_pos <= b0):
            self._hide_preview_subtitles()
        if len(sel) == 1:
            self._start_native_preview_loop()
        else:
            self._preview_enter(0)
        return 'break'

    def _start_native_preview_loop(self):
        """单行复读改用 mpv 原生 A-B 循环：和“字幕行循环”同一套回跳，
        不再每遍先停在 B 再由主线程 seek A，避免字幕在循环边界闪。"""
        p = self._preview
        if p is None:
            return
        eng = self.engine
        if not (eng and eng.alive):
            self._cancel_preview()
            return
        a, b = p['segs'][0]
        n = p['n']
        count = "inf" if n is None else max(0, n - 1)
        loop_b = (self._pause_display_pos(a, b)
                  if self.pause_subtitle_visible_pref() else b)
        eng.stop_at = None
        eng.stopped_at = None
        eng.command("set_property", "ab-loop-count", count)
        eng.command("set_property", "ab-loop-a", a)
        eng.command("set_property", "ab-loop-b", loop_b)
        self._loop_range_set = (a, loop_b, count)
        elog.log(f"[预览] native loop row={p['rows'][0] + 1} a={a:.3f} "
                 f"b={b:.3f} loop_b={loop_b:.3f} "
                 f"show_pause_sub={self.pause_subtitle_visible_pref()}")
        self._loop_line = p['rows'][0]
        self._loop_pass = 1
        self._loop_last_pos = None
        p['seen'] = False
        try:
            eng.loops_left = -1 if n is None else max(0, n - 1)
        except Exception:
            pass
        eng.command("seek", a, "absolute+exact")
        self._last_pos = a
        self._hl_hold = time.time() + 0.3
        self._seek_guard = (a, time.time() + SEEK_GUARD_S)
        self.timeline.hold_active = p['rows'][0]
        self.timeline.hold_playhead = None
        self.timeline.set_playhead(a)
        self.timeline.request_redraw()
        eng.command("set_property", "pause", False)
        self._handoff_until = time.time() + 0.3
        self._preview_status()

    def _hide_preview_subtitles(self):
        eng = self.engine
        if not (eng and eng.alive):
            return
        self._preview_sub_hidden = True
        self._preview_sub_until = time.time() + 1.2
        elog.log(f"[字幕] hide preview subtitles follow={self._follow_active()} "
                 f"gap={self._gap_after is not None}")
        try:
            eng.command("set_property", "sub-visibility", False)
        except Exception:
            self._preview_sub_hidden = False

    def _restore_preview_subtitles(self):
        if not self._preview_sub_hidden:
            return
        self._preview_sub_hidden = False
        self._preview_sub_restore_until = time.time() + 0.6   # 等 mpv 真正处理完 sub-visibility=true，再同步模式
        elog.log(f"[字幕] restore preview subtitles follow={self._follow_active()}")
        try:
            self.apply_sub_mode()
        except Exception:
            pass

    def _maybe_restore_preview_subtitles(self, pos):
        if not self._preview_sub_hidden:
            return
        if self._once_wait and not self.pause_subtitle_visible_pref():
            return
        if (self._follow_active() and self._gap_after is not None
                and not self.follow_show_pause_subtitles_pref()):
            return
        p = self._preview
        if p is not None:
            try:
                a = p['segs'][p['idx']][0]
            except (IndexError, TypeError):
                a = None
            if pos is not None and a is not None and abs(pos - a) <= 0.35:
                self._restore_preview_subtitles()
                return
        if time.time() >= self._preview_sub_until:
            self._restore_preview_subtitles()

    def _preview_enter(self, idx: int):
        """进入第 idx 段：定位到段首、装好 stop_at=段尾，并把激活块固定在这一行（段间不闪）"""
        p = self._preview
        if p is None:
            return
        eng = self.engine
        if not (eng and eng.alive):
            self._cancel_preview()
            return
        self._cancel_preview_resume()
        p['idx'] = idx
        p['seen'] = False                                # 这一段的 seek 还没生效前，旧位置不能算“播完”
        p['deadline'] = time.time() + 1.0
        a, b = p['segs'][idx]
        row = p['rows'][idx]
        stop_b = self._follow_pause_safe_pos(a, b)
        if p.get('follow'):
            elog.log(f"[跟读] enter expanded={idx + 1}/{len(p['segs'])} row={row + 1} "
                     f"a={a:.3f} b={b:.3f} stop_b={stop_b:.3f} "
                     f"progress={self._follow_progress_text(p)}")
        eng.arm_stop_at(stop_b)                         # 先清 stop_at 再装新的：读线程会重新等“位置回到 B 之前”
        if p.get('follow'):
            # 重复播放不要在 seek A 的同时立刻恢复播放：先暂停 seek，
            # 等一帧字幕/画面就位后再 unpause，减少字幕在循环边界闪一下。
            eng.command("set_property", "pause", True)
        eng.command("seek", a, "absolute+exact")
        self._last_pos = a
        self._hl_hold = time.time() + 0.3
        self._seek_guard = (a, time.time() + SEEK_GUARD_S)
        self.timeline.hold_active = row                 # 段与段之间保持黄色
        self.timeline.hold_playhead = None
        self.timeline.set_playhead(a)
        self.timeline.request_redraw()
        if p.get('follow'):
            self._preview_resume_job = self.win.after(
                65, lambda: self._resume_preview_after_preroll(p))
        else:
            eng.command("set_property", "pause", False)
        self._handoff_until = time.time() + 0.3
        self._preview_status()

    def _cancel_preview_resume(self):
        job = getattr(self, '_preview_resume_job', None)
        if job is not None:
            try:
                self.win.after_cancel(job)
            except Exception:
                pass
            self._preview_resume_job = None

    def _resume_preview_after_preroll(self, p):
        self._preview_resume_job = None
        if self._closed or self._preview is not p or p.get('finished'):
            return
        eng = self.engine
        if not (eng and eng.alive):
            self._cancel_preview()
            return
        eng.command("set_property", "pause", False)
        self._handoff_until = time.time() + 0.3
        elog.log(f"[跟读] pre-roll unpause idx={p.get('idx')}")

    def _preview_label(self, p):
        """状态栏统一用段数，不写 #起~#止，连续/跨行都能兼容。"""
        n = len(p['rows'])
        return "循环选中行" if n == 1 else f"循环选中行（{n} 段）"

    def _preview_status(self):
        """底部状态栏：动态显示当前是第几遍 / 共几遍（无限显示 ∞）、第几段"""
        p = self._preview
        if p is None:
            return
        if p.get('follow'):
            self._say(f"{self._follow_progress_text(p)} · 播放 "
                      f"{int(p.get('follow_repeat') or 1)} 次/句 · "
                      f"停顿 {self._follow_gap_desc()}；Ctrl+Shift+L 退出")
            return
        n = p['n']
        total = f"{p['pass']}/{n}" if n is not None else f"{p['pass']}/∞"
        seg_txt = f" · 第 {p['idx'] + 1}/{len(p['segs'])} 段" if len(p['segs']) > 1 else ""
        tip = "（Esc 结束）" if n is None else "（播完停在最后一段句尾）"
        self._say(f"{self._preview_label(p)}  第 {total} 遍{seg_txt}{tip}")

    def _advance_preview(self, pos):
        """轮询里调用：某一段到 B 点了（读线程已暂停并回到 B），换下一段 / 下一遍 / 收尾"""
        p = self._preview
        if p is None or p.get('native'):
            return
        if p.get('waiting') or p.get('finished'):           # 停顿/单次跟读完成：不再推进
            return
        if self._seek_blocked(pos):
            # 刚进入下一遍/下一句时，mpv 还报着上一段的 B 点。
            # 不能把这个旧位置当成“本遍已经播完”，否则第二遍会一闪而过。
            if p.get('follow') and p.get('idx') is not None:
                elog.log(f"[跟读] advance ignored (seek pending) idx={p.get('idx')} pos={pos}")
            return
        eng = self.engine
        if not (eng and eng.alive):
            self._cancel_preview()
            return
        a, b = p['segs'][p['idx']]
        if pos is not None and a - 0.3 <= pos <= a + 1.0:
            p['seen'] = True                            # 位置已经从本段开头附近进入
        stopped = eng.stopped_at is not None
        # 兜底：stop_at 没生效时按位置判断；但 seek 之前的旧位置（可能远远超过 B）不能直接算播完
        paused_at_b = bool(pos is not None and b - 0.04 <= float(pos) <= b + 0.005
                           and getattr(eng, 'paused', None) is True)
        over = (pos is not None and pos > b + 0.5 and
                (p.get('seen') or time.time() > p.get('deadline', 0)))
        if not (stopped or over or paused_at_b):
            return
        eng.stopped_at = None
        eng.stop_at = None
        if p['idx'] + 1 < len(p['segs']):
            nxt_idx = p['idx'] + 1
        elif p['n'] is not None and p['pass'] >= p['n']:
            if p.get('follow'):
                self._finish_follow_once()
            else:
                self._preview_finish()
            return
        else:
            p['pass'] += 1
            nxt_idx = 0
        if p.get('follow'):
            prefix = self._follow_progress_text(p)
            elog.log(f"[跟读] advance from idx={p['idx']} to idx={nxt_idx} "
                     f"pass={p['pass']} gap_seconds={self._line_gap_seconds(a, b):.3f} "
                     f"pause_between={self.follow_pause_between_pref()}")
        else:
            prefix = f"{self._preview_label(p)}  第 {p['pass']}/{p['n'] if p['n'] is not None else '∞'} 遍"

        def go():
            p['waiting'] = False
            if self._preview is p:
                if p.get('follow'):
                    elog.log(f"[跟读] gap done -> enter idx={nxt_idx}")
                self._preview_enter(nxt_idx)

        p['waiting'] = True
        if not self._begin_line_gap(a, b, p['rows'][p['idx']], go, prefix=prefix):
            go()

    def _advance_native_preview(self, pos):
        """单行原生 A-B 循环：按 remaining-ab-loops 更新遍数，有限次数播完停在 B。"""
        p = self._preview
        if p is None or not p.get('native'):
            return
        if self._seek_blocked(pos):
            return
        eng = self.engine
        if not (eng and eng.alive):
            self._cancel_preview()
            return
        a, b = p['segs'][0]
        n = p['n']
        if pos is not None and a - 0.3 <= pos <= a + 1.0:
            if not p.get('seen'):
                p['seen'] = True
                p['_last_pos'] = pos          # seek 生效后的第一个点：不能拿旧位置算“从 B 回到 A”
        left = getattr(eng, 'loops_left', None)
        if n is not None and isinstance(left, int) and left >= 0:
            p['pass'] = max(1, min(n, n - left))
            if p.get('_status_pass') != p['pass']:
                p['_status_pass'] = p['pass']
                self._preview_status()
            if p.get('seen') and left == 0 and pos is not None and pos >= b - 0.05:
                self._finish_native_preview()
                return
            if p.get('seen') and pos is not None and pos > b + 0.5:
                # remaining-ab-loops 没上报/上报滞后时的兜底
                self._finish_native_preview()
            return
        # 无限循环：位置从 B 回到 A 时把遍数 +1（mpv 的 remaining 是 -1，拿不到次数）
        if not p.get('seen'):
            return
        last = p.get('_last_pos')
        if last is not None and last > b - 0.3 and pos is not None and pos <= a + 0.3:
            p['pass'] += 1
            self._preview_status()
        p['_last_pos'] = pos

    def _finish_native_preview(self):
        p = self._preview
        if p is None:
            return
        eng = self.engine
        if eng and eng.alive:
            eng.command("set_property", "ab-loop-a", "no")
            eng.command("set_property", "ab-loop-b", "no")
            eng.command("set_property", "ab-loop-count", "inf")
        self._preview_finish()

    def _finish_follow_once(self):
        """单次跟读完成：暂停在最后一句块内；普通跟读保持模式，菜单“跟读选中行”自动退出。"""
        p = self._preview
        if not p or not p.get('follow'):
            return
        self._cancel_preview_resume()
        if p.get('follow_auto_exit'):
            self._cancel_preview()
            self._say("跟读完成，已退出跟读模式")
            return
        eng = self.engine
        last_row = p['rows'][-1]
        a, b = p['segs'][-1]
        # 与字幕行循环的“句尾停靠”一致：
        # 真实位置显示字幕时退一帧，时间轴播放头仍钉在 B，hold 保住底色。
        pause_pos = self._follow_pause_safe_pos(a, b)
        display_pos = b
        if eng and eng.alive:
            eng.command("set_property", "pause", True)
            eng.stop_at = None
            eng.stopped_at = None
            eng.command("seek", pause_pos, "absolute+exact")
            self._seek_guard = (pause_pos, time.time() + SEEK_GUARD_S)
            self._ensure_pause_subtitles_visible()
        p['finished'] = True
        p['waiting'] = False
        p['seen'] = True
        self._last_pos = display_pos
        self.timeline.hold_active = last_row
        self.timeline.hold_playhead = display_pos
        self.timeline.set_playhead(display_pos)
        self.timeline.request_redraw()
        self._handoff_until = time.time() + 0.3
        elog.log(f"[跟读] finish once row={last_row + 1} actual={pause_pos:.3f} "
                 f"display={display_pos:.3f} repeat={p.get('follow_repeat')} "
                 f"loop={p.get('follow_loop')}")
        self._say("跟读完成：已暂停；空格从当前序列开头重新开始，Ctrl+Shift+L 退出")

    def _restart_follow_after_finish(self):
        p = self._preview
        if not p or not p.get('follow'):
            return False
        p['idx'] = 0
        p['pass'] = 1
        p['finished'] = False
        p['waiting'] = False
        p['seen'] = False
        p['_last_pos'] = None
        self._preview_enter(0)
        elog.log("[跟读] restart after single finish")
        return True

    def _preview_finish(self):
        """有限次数播完：暂停、精确回到最后一句的 B，并固定激活块 / 播放头（B 点是开区间，否则没底色）"""
        p = self._preview
        if p is None:
            return
        self._cancel_preview_resume()
        eng = self.engine
        was_follow = bool(p.get('follow'))
        restore_loop = bool(p.get('follow_restore_loop'))
        last_row = p['rows'][-1]
        last_a = p['segs'][-1][0]
        b = p['segs'][-1][1]
        label = self._preview_label(p)
        pause_pos = self._block_inside_pos(last_a, b) if was_follow else self._pause_display_pos(last_a, b)
        if eng and eng.alive:
            eng.command("set_property", "pause", True)
            eng.stop_at = None
            eng.stopped_at = None
            eng.command("seek", pause_pos, "absolute+exact")
            self._seek_guard = (pause_pos, time.time() + SEEK_GUARD_S)
            self._ensure_pause_subtitles_visible()
            elog.log(f"[预览] 结束暂停 follow={was_follow} row={last_row + 1} "
                     f"b={b:.3f} pause_pos={pause_pos:.3f} sub_mode={self.sub_mode} "
                     f"show_sub={self.pause_subtitle_visible_pref()}")
        self._preview = None
        self._loop_line = -1
        self._loop_range_set = None
        self._clear_loop()
        self._restore_preview_subtitles()
        self._last_pos = pause_pos
        self.timeline.hold_active = last_row
        self.timeline.hold_playhead = pause_pos
        self.timeline.set_playhead(pause_pos)
        self.timeline.request_redraw()
        self._once_wait = True                          # 空格从这里继续；S/D 再播以最后一行为目标
        self._once_line = last_row
        self._handoff_until = time.time() + 0.3
        if was_follow:
            # 跟读“单次”完成：暂停并退出跟读模式，播放头留在块内。
            self.loop_on = restore_loop
            try:
                if getattr(self, '_loop_var', None) is not None:
                    self._loop_var.set(restore_loop)
            except tk.TclError:
                pass
            elog.log(f"[跟读] finish pause row={last_row + 1} pos={pause_pos:.3f} "
                     f"restore_loop={restore_loop}")
            self._say(f"跟读完成：已暂停在第 {last_row + 1} 行句尾；空格继续普通播放")
            return
        n = p['n']
        self._say(f"播放完成：{label} 已播 {n} 遍，停在最后一段句尾；空格继续")

    # ---------- S / D：一遍播放（试听 A→B / 句尾） ----------
    def tail_preview_pref(self) -> float:
        """D 键从 B 点前多少秒开始（0.1~5.0，默认 0.3）"""
        try:
            v = float(self._prefs.get('tail_preview', 0.3))
        except (TypeError, ValueError):
            v = 0.3
        return min(5.0, max(0.1, v))

    def _target_line(self):
        """S / D 的目标：有草稿用草稿所在行，否则播放头所在字幕块；没有返回 -1"""
        d = self.timeline.draft
        if d and 0 <= d['i'] < len(self.entries):
            return d['i']
        if self._once_wait and 0 <= self._once_line < len(self.entries):
            return self._once_line                               # 停在 B 点时位置已不在本句内（B 点是开区间），沿用刚播的那一句
        ha = self.timeline.hold_active
        hp = self.timeline.hold_playhead
        if (ha is not None and 0 <= ha < len(self.entries)
                and hp is not None and self._last_pos is not None
                and abs(float(self._last_pos) - float(hp)) <= 0.05):
            # 停在 B 点（B 是开区间）：即使收尾标志还没落下，也沿用固定激活行
            return ha
        if self._end_paused:
            # 循环次数播完、停在 B（B 是开区间）：仍以固定激活块为目标，S/D 才能继续
            ha = self.timeline.hold_active
            if ha is not None and 0 <= ha < len(self.entries):
                return ha
        return self._line_at(self._last_pos)

    def _clear_hold(self):
        """结束“固定激活块 / 固定播放头”：之后激活块重新按播放位置判断"""
        self._handback = None
        self._loop_hold_row = None
        self.timeline.hold_active = None
        self.timeline.hold_playhead = None
        self.timeline.request_redraw()

    def _cancel_once_clear(self):
        """取消一遍播放（切行 / 开关循环 / 点击跳转时）：撤掉临时的 A-B 范围，由后续逻辑重新接管"""
        self._clear_hold()
        self._loop_suspended = None
        self._loop_suspend_carry = None
        if self._once is not None:
            self._once = None
            if self.engine:
                self.engine.stop_at = None
                self.engine.stopped_at = None
            self._clear_loop()
        self._once_wait = False

    def _play_full_block_audio(self):
        """F6：主 mpv 保持当前暂停帧，第二个 mpv 只播放 A-B 音频。"""
        eng = self.engine
        if not (eng and eng.alive and self.video_path):
            return
        if self._drag_in_progress():
            return
        _f6_hold_line = (self._f6_line if (self._f6_hold
                         and 0 <= self._f6_line < len(self.entries)) else -1)
        _tail_hold_line = (self.timeline.hold_active
                           if (self._end_paused
                               and self.timeline.hold_active is not None
                               and 0 <= self.timeline.hold_active < len(self.entries))
                           else -1)
        self._f6_hold = False
        self._loop_suspended = None
        if self._f6_audio is not None:
            # F6 再次按下：重新从 A 完整播放，不在当前进度停住。
            self._stop_f6_audio()
        self.timeline.hold_active = None
        self.timeline.hold_playhead = None
        # F6/Q 不再使用草稿 A-B；草稿只用来确定当前目标行，
        # 播放范围始终取这一行已提交的整句 A/B。
        draft = self.timeline.draft
        use_draft = bool(draft and 0 <= draft.get('i', -1) < len(self.entries))
        i = draft['i'] if use_draft else self._primary_row()
        if not (0 <= i < len(self.entries)):
            i = self._line_at(self._last_pos)
        if not (0 <= i < len(self.entries)) and self._once_wait:
            i = self._once_line
        if not (0 <= i < len(self.entries)):
            i = self._target_line()
        if not (0 <= i < len(self.entries)) and _f6_hold_line >= 0:
            i = _f6_hold_line
            elog.log(f"[目标回退] use F6 hold line={i + 1}")
        if not (0 <= i < len(self.entries)) and _tail_hold_line >= 0:
            i = _tail_hold_line
            elog.log(f"[目标回退] use loop-end line={i + 1}")
        if not (0 <= i < len(self.entries)):
            self._say('没有可试听的字幕行')
            return
        self._once_wait = False
        try:
            e = self.entries[i]
            a, b = float(e['start']), float(e['end'])
        except (TypeError, ValueError):
            self._say('当前字幕时间无效')
            return
        if b <= a:
            self._say('当前字幕时间范围无效')
            return
        self._start_f6_audio(i, a, b, 'F6 整句音频')

    def _play_tail_audio(self):
        """E：和 D 相同目标/秒数，但用独立音频 mpv 播放，主画面保持不动。"""
        eng = self.engine
        if not (eng and eng.alive and self.video_path):
            return
        if self._drag_in_progress():
            return
        _f6_hold_line = (self._f6_line if (self._f6_hold
                         and 0 <= self._f6_line < len(self.entries)) else -1)
        # 先确定目标：刚播完 E/F6 时 _target_line 仍能看到 hold，
        # 不能先 stop（stop 会清掉 hold），否则下一次 E 会跳到下一句。
        self._cancel_preview()
        self._cancel_gap()
        iv = self._active_interval() if self.interval_mode else None
        if iv is not None:
            i = iv[0]
        else:
            i = self._target_line()
        if not (0 <= i < len(self.entries)) and _f6_hold_line >= 0:
            i = _f6_hold_line
            elog.log(f"[目标回退] use E hold line={i + 1}")
        if not (0 <= i < len(self.entries)):
            self._say("播放头不在字幕块内")
            return
        self._stop_f6_audio()
        try:
            if iv is not None:
                _row, _idx, a, b = iv
            else:
                a, b = self._loop_range(i)       # 有草稿时自动取草稿 A-B
            a, b = float(a), float(b)
        except (TypeError, ValueError):
            self._say("当前字幕时间无效")
            return
        if b <= a:
            self._say("当前字幕时间范围无效")
            return
        secs = self.tail_preview_pref()
        start = max(a, b - secs)
        if start >= b:
            start = a
        self._once_wait = False
        self._end_paused = False
        self.timeline.hold_active = None
        self.timeline.hold_playhead = None
        self._start_f6_audio(i, start, b, f'E 句尾 {secs:g} 秒音频')

    def _start_f6_audio(self, i, a, b, label='F6 整句音频'):
        """F6/Q 共用：主画面冻结，第二个 mpv 只播放指定 A-B 音频。"""
        eng = self.engine
        if not (eng and eng.alive and self.video_path):
            self._say('请先打开视频')
            return
        self._f6_label = label
        elog.log(f"{label} 启动: line={i} a={a:.3f} b={b:.3f} "
                 f"last={self._last_pos:.3f} hold={self._f6_hold} loop={self.loop_on}")
        if self.loop_on:
            self._loop_suspended = self._loop_suspend_snapshot(i)
            self._clear_loop()
        try:
            self._join_f6_retire()
            _t_f6_start = time.time()
            self._f6_create_started = _t_f6_start
            eng.command('set_property', 'pause', True)
            audio = _MpvEngine(None, self.video_volume_pref(), audio_only=True)
            pid = getattr(getattr(audio, 'proc', None), 'pid', None)
            elog.log(f"F6 音频引擎启动: {int((time.time()-_t_f6_start)*1000)}ms pid={pid}")
        except Exception as exc:
            elog.log(f'F6 音频 mpv 启动失败: {exc!r}')
            self._say('F6 音频播放器启动失败')
            return
        self._f6_audio = audio
        self._f6_a, self._f6_b, self._f6_line = a, b, i
        self.timeline.hold_active = i
        self.timeline.hold_playhead = None
        self.timeline.request_redraw()
        self._highlight_row(a + 0.001)
        try:
            audio.command('set_property', 'pause', True)
            audio.command('loadfile', self.video_path, 'replace')
            self._f6_started = False
            self._f6_started_at = time.time()
            self._f6_last_log_q = -1
            elog.log(f"F6 音频引擎: a={a:.3f} b={b:.3f} file={self.video_path}")
        except Exception as exc:
            elog.log(f'F6 音频加载失败: {exc!r}')
            self._stop_f6_audio()
            self._say('F6 音频加载失败')
            return
        self._say(f'{label}：{_fmt(a)} → {_fmt(b)}')
    def _play_interval_audio(self):
        """W：有未提交草稿时只听草稿 A-B 音频；否则保持帧级区间音频逻辑。"""
        # 草稿 A-B 优先。主画面保持当前帧，由独立音频 mpv 播放。
        draft = self.timeline.draft
        if draft and 0 <= draft.get('i', -1) < len(self.entries):
            i = int(draft['i'])
            try:
                a, b = float(draft['start']), float(draft['end'])
            except (TypeError, ValueError):
                self._say('草稿 A-B 时间无效')
                return
            if b <= a:
                self._say('草稿 A-B 范围无效')
                return
            eng = self.engine
            if not (eng and eng.alive and self.video_path):
                self._say('请先打开视频')
                return
            if self._drag_in_progress():
                return
            self._stop_f6_audio()
            self._cancel_preview()
            self._cancel_gap()
            self._once_wait = False
            self._end_paused = False
            self._f6_hold = False
            self._loop_suspended = None
            self.timeline.hold_active = None
            self.timeline.hold_playhead = None
            self.timeline.select(i)
            self._start_f6_audio(i, a, b, 'W 草稿 A-B 音频')
            return
        if not self.interval_mode:
            self._say('请先开启帧级循环并激活一个区间')
            return
        iv = self._active_interval()
        if iv is None:
            self._say('先激活一个区间：点底部彩色区间条，或按 ← / → 切换')
            return
        i, idx, a, b = iv
        try:
            a, b = float(a), float(b)
        except (TypeError, ValueError):
            self._say('区间时间无效')
            return
        if b <= a:
            self._say('区间时间范围无效')
            return
        eng = self.engine
        if not (eng and eng.alive and self.video_path):
            self._say('请先打开视频')
            return
        if self._drag_in_progress():
            return
        self._stop_f6_audio()
        self._cancel_preview()
        self._cancel_gap()
        self._once_wait = False
        self._end_paused = False
        self._f6_hold = False
        self._loop_suspended = None
        self.timeline.hold_active = None
        self.timeline.hold_playhead = None
        self.timeline.select(i)
        self._start_f6_audio(i, a, b, f'区间 {idx + 1} 音频')

    def _poll_f6_audio(self):
        audio = self._f6_audio
        if audio is None:
            return
        try:
            if audio.proc.poll() is not None:
                self._finish_f6_audio()
                return
            if not self._f6_started:
                if time.time() - self._f6_started_at > 5.0:
                    elog.log('F6 音频加载超时')
                    self._say('F6 音频加载超时')
                    self._finish_f6_audio()
                    return
                if not audio.file_loaded:
                    return
                elog.log(f"F6 file_loaded: seek={self._f6_a:.3f} b={self._f6_b:.3f} "
                         f"load={int((time.time()-self._f6_create_started)*1000)}ms")
                audio.command('set_property', 'speed', self._current_speed())
                audio.command('seek', self._f6_a, 'absolute+exact')
                audio.command('set_property', 'pause', False)
                self._f6_started = True
                return
            pos, _gen = audio.get_position()
            if pos is None:
                return
            pos = max(self._f6_a, min(self._f6_b, float(pos)))
            if int(pos * 4) != getattr(self, '_f6_last_log_q', -1):
                self._f6_last_log_q = int(pos * 4)
                elog.log(f"F6 播放: pos={pos:.3f} a={self._f6_a:.3f} b={self._f6_b:.3f}")
            self._last_pos = pos
            self.timeline.set_playhead(pos)
            # B 是开区间：先判断结束，绝不能用 B 调 _highlight_row，
            # 否则会把当前行的 playing 底色清成 -1，表现为结束时闪一下。
            if pos >= self._f6_b - 0.025:
                self._finish_f6_audio(pos)
                return
            if time.time() >= self._hl_hold:
                self._highlight_row(pos)
        except Exception as exc:
            elog.log(f'F6 音频轮询失败: {exc!r}')
            self._finish_f6_audio()

    def _join_f6_retire(self, timeout: float = 0.35):
        """F6 重新开始时等旧音频 mpv 退出，避免极端快速连按出现两个在播的音频进程。"""
        alive = []
        for t, _ts in list(self._f6_retire):
            if t.is_alive():
                t.join(timeout=timeout)
            if t.is_alive():
                alive.append((t, _ts))
        self._f6_retire = alive
        if alive:
            elog.log(f"F6 音频旧进程仍在退出: {len(alive)}")

    def _shutdown_audio_async(self, audio):
        if audio is None:
            return
        # 先让音频立刻停，再后台等待 mpv 退出，避免 B 点阻塞 Tk 主线程。
        pid = getattr(getattr(audio, 'proc', None), 'pid', None)
        elog.log(f"F6 音频关闭: pid={pid}")
        try:
            audio.command('quit')
        except Exception:
            pass
        t = threading.Thread(target=audio.shutdown, daemon=True)
        t.start()
        self._f6_retire.append((t, time.time()))

    def _finish_f6_audio(self, final_pos=None):
        label = getattr(self, '_f6_label', 'F6 整句音频')
        try:
            _pos = final_pos if final_pos is not None else getattr(self, '_last_pos', None)
            if _pos is not None:
                _delta = float(self._f6_b) - float(_pos)
                elog.log(f"{label} 最终停点: pos={float(_pos):.3f} "
                         f"b={self._f6_b:.3f} delta_ms={_delta * 1000:.1f}")
        except (TypeError, ValueError):
            pass
        audio, self._f6_audio = self._f6_audio, None
        self._shutdown_audio_async(audio)
        self._last_pos = self._f6_b
        self.timeline.hold_active = self._f6_line
        self.timeline.hold_playhead = self._f6_b
        self.timeline.set_playhead(self._f6_b)
        self.timeline.request_redraw()
        self._f6_hold = True
        elog.log(f"{label} 结束: a={self._f6_a:.3f} b={self._f6_b:.3f} "
                 f"hold=True loop={self.loop_on}")
        if self.loop_on and 0 <= self._f6_line < len(self.entries):
            i = self._f6_line
            snap = self._loop_suspended
            if not (isinstance(snap, dict) and snap.get('line') == i):
                snap = self._loop_suspend_snapshot(i)
            if not isinstance(snap, dict):
                n0 = self.loop_count_pref()
                try:
                    a0, b0 = self._loop_range(i)
                except (IndexError, TypeError, ValueError):
                    a0 = b0 = None
                snap = {'line': i, 'pass': 1, 'total': n0, 'a': a0, 'b': b0}
            self._clear_loop()
            self._once_wait = True
            self._once_line = i
            self._loop_suspended = snap
            self._end_paused = False
            n = self.loop_count_pref()
            total = '∞' if n is None else str(n)
            p = self._suspended_loop_pass(i)
            self._say(f"#{i + 1} {label}完成，循环已挂起并停在 B；"
                      f"空格从第 {p}/{total} 遍继续，Ctrl+L 关闭循环")
        else:
            self._say(f'{label}结束，画面保持暂停')

    def _stop_f6_audio(self):
        if self._f6_hold:
            self.timeline.hold_active = None
            self.timeline.hold_playhead = None
            self.timeline.request_redraw()
        self._f6_hold = False
        if self._loop_suspended is not None:
            self._loop_suspended = None
            self._once_wait = False
        audio, self._f6_audio = self._f6_audio, None
        self._shutdown_audio_async(audio)

    def _play_once(self, tail: bool, full_block: bool = False):
        eng = self.engine
        if not (eng and eng.alive and self.video_path):
            return
        if getattr(self, '_wave_edit_pause_hold', False):
            self._wave_edit_pause_hold = False
        if self._drag_in_progress():
            return
        # F6 结束停在 B 时，_last_pos 正处于开区间，_line_at 会返回 -1。
        # 先记住 F6 的行，再 stop_f6（它会清 hold），供后面的目标回退。
        _f6_hold_line = (self._f6_line if (self._f6_hold
                         and 0 <= self._f6_line < len(self.entries)) else -1)
        self._cancel_preview()                                 # S/D 与右键预览互斥
        self._cancel_gap()
        if full_block:
            # F5/A 不再使用草稿 A-B；草稿只用来确定目标行，
            # 播放范围始终取这一行已提交的整句 A/B。
            _draft = self.timeline.draft
            if _draft and 0 <= _draft.get('i', -1) < len(self.entries):
                i = _draft['i']
            else:
                i = self._primary_row()
            if not (0 <= i < len(self.entries)):
                i = self._line_at(self._last_pos)
            if not (0 <= i < len(self.entries)) and self._interval_active_row is not None:
                i = self._interval_active_row
            if not (0 <= i < len(self.entries)) and self._once_wait:
                i = self._once_line
            if not (0 <= i < len(self.entries)):
                i = self._target_line()
        else:
            iv = self._active_interval() if self.interval_mode else None
            if iv is not None:
                i = iv[0]
            else:
                i = self._target_line()
        if not (0 <= i < len(self.entries)) and _f6_hold_line >= 0:
            i = _f6_hold_line
            elog.log(f"[目标回退] use F6 hold line={i + 1}")
        if i < 0:
            self._stop_f6_audio()
            self._say("播放头不在字幕块内")
            return
        # 先确定目标行/范围，再停止旧 F6；否则 E/F6 停在 B 时 hold 已清，
        # _target_line 会把 B 点开区间解释成下一句，S/D 就直接跳到下一句。
        self._stop_f6_audio()
        iv = self._active_interval(i) if (self.interval_mode and not full_block) else None
        if full_block:
            e = self.entries[i]
            # F5/A 忽略草稿 A-B，始终播放已提交的整句视频。
            a, b = float(e['start']), float(e['end'])
            kind = 'F5 整句视频'
            if b <= a:
                self._say('当前字幕时间范围无效')
                return
        elif iv is not None:
            _row, _idx, a, b = iv
            kind = f'区间 {_idx + 1}'
        else:
            a, b = self._loop_range(i)
            kind = '从 A 点' if not tail else '句尾试听'
        start = max(a, b - self.tail_preview_pref()) if tail else a
        # 普通 S/D 和帧级区间都适用：只有区间/句子起点恰好等于上一句字幕 B 时，
        # 才后移一帧，避开边界上先露出上一句字幕。
        if not tail and not full_block:
            start = self._once_start_pos(i, a, b, start)
        # S/D/F5 都是临时试听：循环先挂起，播完停在 B，不自动恢复循环。
        self._loop_suspended = (self._loop_suspend_snapshot(i)
                                if self.loop_on else None)
        self._end_paused = False
        self._once_wait = False
        self.timeline.hold_playhead = None
        self.timeline.hold_active = i                          # 从按下起就固定这一行的激活底色，直到播完恢复循环 / 按空格继续
        self._once = {'a': a, 'b': b, 'start': start, 'line': i, 'seen': False,
                      'deadline': time.time() + 0.8, 'label': kind,
                      'no_end_seek': bool(iv is not None)}  # 帧级区间结束不 seek 回 B
        self._once_line = i
        self._loop_line = -1                                   # 暂时不让 _handoff 接管，播完后由 _finish_once 恢复
        self._handoff_until = time.time() + 0.3
        eng.command("set_property", "ab-loop-count", 0)        # 只播一遍：到 B 点不回跳
        eng.command("set_property", "ab-loop-a", a)
        eng.command("set_property", "ab-loop-b", b)
        self._loop_range_set = None
        # S/D 从 B 附近重播时，seek 之前 mpv 还会上报旧 B；必须保留 seek 保护，
        # 否则 _finish_once 会把旧 B 当成“这一次已经播完”，只闪一下就结束。
        self._seek_guard = (start, time.time() + SEEK_GUARD_S)
        stop_b = self._once_pause_pos(a, b)
        elog.log(f"[单次播放] 准备停顿 line={i + 1} a={a:.3f} b={b:.3f} "
                 f"start={start:.3f} stop_b={stop_b:.3f} "
                 f"show_sub={self.pause_subtitle_visible_pref()} seek_guard=on")
        eng.arm_stop_at(stop_b, seek_back=not (iv is not None))  # 帧级区间结束只暂停，不 seek 回去
        eng.command("seek", start, "absolute+exact")
        self._last_pos = start
        self._hl_hold = time.time() + 0.3
        eng.command("set_property", "pause", False)
        self._say(f"{kind} #{i + 1}  {_fmt(start)} → {_fmt(b)}")

    def _finish_once(self, pos):
        """轮询里调用：一遍播完（位置越过 B）后，暂停并精确回到 B；循环开着就恢复原循环，关着就停在 B 等待"""
        o = self._once
        if o is None or pos is None:
            return
        eng = self.engine
        start = float(o.get('start', o['a']))
        if not o.get('seen') and time.time() < o.get('deadline', 0):
            # S/D 的起点可能离旧 B 只有 0.3 秒（D 尤其明显），不能只靠
            # _seek_guard 的距离容差；在位置真正回到本次 start 附近前，
            # 旧 B 的 paused/stopped 一律不算本次播放完成。
            if not (start - 0.15 <= float(pos) <= start + 0.25):
                return
        inside = o['a'] - 0.3 <= pos <= o['b'] + 0.005
        paused_at_b = bool(inside and abs(float(pos) - float(o['b'])) <= 0.04
                           and getattr(eng, 'paused', None) is True)
        if start - 0.15 <= float(pos) <= start + 0.25:
            o['seen'] = True                                   # 位置已经回到本次起点附近
        if eng.stopped_at is None and not paused_at_b:
            if inside:
                return
            if not o.get('seen') and time.time() < o.get('deadline', 0):
                # seek 刚发出、mpv 还在报 seek 之前的旧位置（可能离这一句很远）：不作数，
                # 否则按 S/D 会立刻“播完”，看起来就是闪一下不播
                return
        stopped_pos = eng.stopped_at
        eng.stopped_at = None
        eng.stop_at = None
        self._seek_guard = None                                # 接下来由 hold / _handback 接管，别和保护窗口抢播放头
        b, i = o['b'], o['line']
        elog.log(f"一次播放到B: line={i + 1} a={o['a']:.3f} b={b:.3f} "
                 f"pos={pos if pos is None else round(float(pos), 3)} mode={self.sub_mode} "
                 f"ruby={'yes' if self._ruby_ass_path else 'no'}")
        self._once = None
        self._handoff_until = time.time() + 0.3
        if self._loop_suspended is not None and self.loop_on and 0 <= i < len(self.entries):
            # S/D/F5 试听完成：循环保持“开”，但先挂起；停在 B，等空格从当前遍继续。
            eng.command("set_property", "pause", True)
            self._clear_loop()
            pause_pos = self._once_pause_pos(o['a'], b)
            if o.get('no_end_seek'):
                elog.log(f"[单次播放] 帧级区间结束保留当前帧 row={i + 1} pos={pause_pos:.3f}")
            elif not (stopped_pos is not None
                      and abs(float(stopped_pos) - float(pause_pos)) <= 0.02):
                eng.command("seek", pause_pos, "absolute+exact")
            else:
                elog.log(f"[单次播放] 跳过结束重复 seek row={i + 1} pos={pause_pos:.3f}")
            self._ensure_pause_subtitles_visible()
            if not self.pause_subtitle_visible_pref():
                self._hide_preview_subtitles()
            elog.log(f"[单次播放] 循环挂起暂停 row={i + 1} b={b:.3f} "
                     f"pause_pos={pause_pos:.3f} sub_mode={self.sub_mode} "
                     f"show_sub={self.pause_subtitle_visible_pref()}")
            self._last_pos = b
            self._once_wait = True
            self._once_line = i
            self._end_paused = False
            self.timeline.hold_active = i
            self.timeline.hold_playhead = b
            self.timeline.set_playhead(b)
            self.timeline.request_redraw()
            n = self.loop_count_pref()
            total = '∞' if n is None else str(n)
            p = self._suspended_loop_pass(i)
            label = o.get('label') or '试听'
            self._say(f"#{i + 1} {label}完成，循环已挂起并停在 B；"
                      f"空格从第 {p}/{total} 遍继续，Ctrl+L 关闭循环")
            return
        if self.loop_on and 0 <= i < len(self.entries):
            # 恢复这一句原来的循环（次数从头计）：直接对准这一行，不能靠 B 点位置反推（B 点已不在本句内）
            # 先不交还：mpv 上报的位置还停在 B 点（B 点按开区间不属于本行），现在清除固定会闪一帧无底色。
            # 保持这一行固定激活、播放头固定在 A，等上报的位置回到句内再交还。
            # 注意：_arm_loop() 默认会清掉 hold（keep_hold=False），所以先 arm，再把 hold 放回去；
            # 不能在 arm 前设置，否则会在 B 点回到循环时闪一帧无底色。
            self._arm_loop(i, seek_in=True)
            self.timeline.hold_active = i
            self.timeline.hold_playhead = o['a']
            self.timeline.set_playhead(o['a'])
            self._handback = {'line': i, 'a': o['a'], 'b': o['b'], 'deadline': time.time() + 1.0}
            self._say(f"#{i + 1} 试听完成，已恢复字幕行循环")
            return
        eng.command("set_property", "pause", True)
        self._clear_loop()
        pause_pos = self._once_pause_pos(o['a'], b)
        if o.get('no_end_seek'):
            elog.log(f"[单次播放] 帧级区间结束保留当前帧 row={i + 1} pos={pause_pos:.3f}")
        elif not (stopped_pos is not None
                  and abs(float(stopped_pos) - float(pause_pos)) <= 0.02):
            eng.command("seek", pause_pos, "absolute+exact")
        else:
            elog.log(f"[单次播放] 跳过结束重复 seek row={i + 1} pos={pause_pos:.3f}")
        self._ensure_pause_subtitles_visible()
        if not self.pause_subtitle_visible_pref():
            self._hide_preview_subtitles()
        elog.log(f"[单次播放] 结束暂停 row={i + 1} b={b:.3f} "
                 f"pause_pos={pause_pos:.3f} sub_mode={self.sub_mode} "
                 f"show_sub={self.pause_subtitle_visible_pref()}")
        self._last_pos = b
        self._once_wait = True
        self.timeline.hold_active = i
        self.timeline.hold_playhead = b                        # 播放头固定画在 B 点
        self.timeline.set_playhead(b)
        self.timeline.request_redraw()
        self._say(f"#{i + 1} 已播完，停在 B 点；按空格继续播放，S 从 A 点重播，D 再听句尾")

    def _check_handback(self, pos):
        """播完恢复循环后的交还：mpv 上报的位置已经回到这一句里（或等太久）才清除固定激活"""
        h = self._handback
        if h is None:
            return
        i = h['line']
        if not (0 <= i < len(self.entries)):
            self._handback = None
            self._clear_hold()
            return
        a, b = self._loop_range(i)
        if (pos is not None and a - 0.05 <= pos < b) or time.time() >= h['deadline']:
            self._handback = None
            self._clear_hold()

    def _typing(self) -> bool:
        return bool(self._cell_edit) or isinstance(
            self.win.focus_get(), (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox, tk.Spinbox))

    def _on_key_s(self, _e=None):
        elog.log("按键: S")
        if self._typing():
            return None
        if getattr(self, '_wave_edit_session_active', False):
            return 'break'
        self._play_once(tail=False)
        return 'break'

    def _on_key_d(self, _e=None):
        elog.log("按键: D")
        if self._typing():
            return None
        if getattr(self, '_wave_edit_session_active', False):
            return 'break'
        self._play_once(tail=True)
        return 'break'

    def _drag_in_progress(self) -> bool:
        return self.timeline._drag is not None

    def _resume_after_end_pause(self):
        """句尾暂停后按空格：进入下一句并重新开始循环"""
        if self.loop_on and self._end_paused:
            self._end_paused = False
            row = self._once_line
            nxt = self._next_visible_after_row(row)
            elog.log(f"[空格续行] row={row + 1} next={nxt + 1 if nxt >= 0 else -1}")
            if nxt >= 0:
                self._clear_hold()
                self._arm_loop(nxt, seek_in=True)             # 内部已取消暂停
                # 旧轮的 _handoff/轮询可能在这几十毫秒内仍拿着上一行，
                # 会把刚 arm 的下一行又抢回去；短暂禁止交接。
                self._handoff_until = time.time() + 0.35
                self._say(self._loop_status_text(nxt))
            else:
                self._clear_loop()
                self._handoff_until = time.time() + 0.35
                self._clear_hold()
                self.engine.command("set_property", "pause", False)

    # ---------- 字幕显示模式（原文 / 译文 分轨） ----------
    @staticmethod
    def _clean_old_sub_dirs():
        """启动时清理上次崩溃遗留的临时目录"""
        for d in glob.glob(os.path.join(tempfile.gettempdir(), SUB_TMP_PREFIX + "*")):
            try:
                for f in glob.glob(os.path.join(d, "*")):
                    os.remove(f)
                os.rmdir(d)
            except OSError:
                pass

    def _ensure_sub_dir(self) -> str:
        if not (self._sub_dir and os.path.isdir(self._sub_dir)):
            self._sub_dir = tempfile.mkdtemp(prefix=SUB_TMP_PREFIX)
        return self._sub_dir

    def _ruby_entries(self):
        out = []
        for e in self.entries:
            p, sec = self._split_text(e['text'])
            if str(p).strip():
                out.append({'start': e['start'], 'end': e['end'],
                            'primary': p, 'secondary': sec})
        return out

    def _ruby_overrides(self):
        try:
            return jp_ruby.load_overrides(
                jp_ruby.overrides_path(self.srt_path))
        except Exception:
            return []

    def _current_export_ass_source(self):
        try:
            path = self._ruby_ass_path or getattr(self, '_last_ruby_ass_path', '')
            if not path or not os.path.isfile(path):
                return ''
            # 时间/译文可能在导出前刚改过，但缓存还没重排；
            # 导出前先按当前 entries 对齐，保证所有格式用同一份最新时间轴。
            entries = self._ruby_entries()
            jp_ruby.retime_ass(path, entries)
            jp_ruby.sync_translations(path, entries)
            jp_ruby.canonicalize_events(path)
            return path
        except Exception as exc:
            elog.log(f'导出前同步缓存时间轴失败: {exc!r}')
            try:
                path = self._ruby_ass_path or getattr(self, '_last_ruby_ass_path', '')
                return path if path and os.path.isfile(path) else ''
            except Exception:
                return ''

    def export_ruby_formats(self):
        if not self._confirm_overlap_export('导出注音格式'):
            return
        if not self.entries:
            self._say('没有可导出的字幕')
            return
        from ui.editor.export_dialog import ExportDialog
        preferred = ''
        try:
            # 播放器当前显示的就是这个缓存；即使 key 因自动恢复等状态暂时不一致，
            # 也必须优先使用它，不能悄悄回退到自动注音。
            preferred = self._ruby_ass_path or getattr(self, '_last_ruby_ass_path', '')
            if not (preferred and os.path.isfile(preferred)):
                preferred = ''
            elog.log(f'导出入口: preferred={preferred!r} ruby_path={self._ruby_ass_path!r}')
        except Exception:
            preferred = ''
        ExportDialog(self.win, self.entries, self.srt_path,
                     language=self._ruby_language(), preferred_ass=preferred,
                     source_provider=self._current_export_ass_source,
                     font_check=self._ruby_fonts_ready)

    def _focus_mask_editor(self, reason):
        if reason in ('done', 'cancel'):
            self._subtitle_mask_selecting = False
            self._reset_region_cursor()
        elog.log(f'字幕遮挡: 焦点回到字幕列表 reason={reason}')
        def _do_focus():
            try:
                self.win.deiconify()
                self.win.lift()
                self.win.focus_force()
                self.tree.focus_set()
            except tk.TclError:
                pass
        try:
            self.win.after(20, _do_focus)
        except tk.TclError:
            _do_focus()

    def _region_selection_active(self):
        return bool(
            getattr(self, '_hardsub_ocr_selecting', False)
            or getattr(self, '_subtitle_mask_selecting', False))

    def _embedded_mpv_hwnd(self):
        """Return the mpv child HWND embedded in video_frame, if any."""
        if os.name != 'nt':
            return None
        try:
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.IsWindow.argtypes = [ctypes.c_void_p]
            u.IsWindow.restype = wintypes.BOOL
            cached = getattr(self, '_embedded_mpv_hwnd_cache', None)
            if cached and u.IsWindow(ctypes.c_void_p(int(cached))):
                return int(cached)
            u.FindWindowExW.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p,
                ctypes.c_wchar_p, ctypes.c_wchar_p]
            u.FindWindowExW.restype = ctypes.c_void_p
            hwnd = u.FindWindowExW(
                ctypes.c_void_p(int(self.video_frame.winfo_id())),
                None, 'mpv', None)
            if hwnd:
                self._embedded_mpv_hwnd_cache = int(hwnd)
                return int(hwnd)
        except Exception:
            pass
        return None

    def _set_region_cursor(self, args):
        if not self._region_selection_active():
            return
        token = str(args[1]).strip().lower() if len(args) >= 2 else ''
        cursor = {
            'nwse': 'size_nw_se',
            'nesw': 'size_ne_sw',
            'ns': 'size_ns',
            'ew': 'size_we',
            'move': 'fleur',
            'cross': 'crosshair',
            'default': '',
        }.get(token, '')
        try:
            if str(self.video_frame.cget('cursor')) != cursor:
                self.video_frame.configure(cursor=cursor)
        except (tk.TclError, AttributeError):
            pass

    def _reset_region_cursor(self):
        try:
            self.video_frame.configure(cursor='')
        except (tk.TclError, AttributeError):
            pass

    def _send_region_pointer(self, event, action):
        """Forward host pointer press/move/release to the active Lua selector.

        Windows mpv is an output-only child when embedded; the Tk host gets the
        pointer, and Lua draws the OSD box/handles.  Explicit pointer messages
        let the scripts support real press-drag-release editing instead of
        relying on mpv's click-oriented mouse bindings.
        """
        if not self._region_selection_active():
            return False
        hwnd = self._embedded_mpv_hwnd()
        eng = self.engine
        if not hwnd or not (eng is not None and getattr(eng, 'alive', False)):
            return False
        target = ('vsa-ocr-pointer'
                  if getattr(self, '_hardsub_ocr_selecting', False)
                  else 'vsa-mask-pointer')
        try:
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.ScreenToClient.argtypes = [
                ctypes.c_void_p, ctypes.POINTER(wintypes.POINT)]
            u.ScreenToClient.restype = wintypes.BOOL
            x_root = getattr(event, 'x_root', None)
            y_root = getattr(event, 'y_root', None)
            if x_root is None or y_root is None:
                x_root = self.video_frame.winfo_rootx() + int(event.x)
                y_root = self.video_frame.winfo_rooty() + int(event.y)
            pt = wintypes.POINT(int(x_root), int(y_root))
            if not u.ScreenToClient(ctypes.c_void_p(hwnd), ctypes.byref(pt)):
                return False
            eng.command('script-message', target, action,
                        str(int(pt.x)), str(int(pt.y)))
            return True
        except Exception:
            return False

    def _progress_hot_zone_height(self, vf_h):
        """视频底部进度条热区高度（逻辑像素按 DPI 缩放）。"""
        try:
            from ui.dpi import scale_px
        except Exception:
            def scale_px(v):
                return int(round(v))
        zone = min(int(scale_px(40)), max(int(scale_px(24)), int(vf_h * 0.10)))
        return max(1, min(int(vf_h), zone))

    def _progress_hot_zone(self, event):
        """指针是否在视频画面底部热区（含进度条条带本身）内。"""
        try:
            x, y = int(event.x), int(event.y)
            vf_w = int(self.video_frame.winfo_width())
            vf_h = int(self.video_frame.winfo_height())
        except (AttributeError, TypeError, ValueError, tk.TclError):
            return False
        if vf_w <= 1 or vf_h <= 1 or x < 0 or x >= vf_w:
            return False
        return y >= vf_h - self._progress_hot_zone_height(vf_h)

    def _progress_pointer_inside(self):
        """全局鼠标位置是否仍在视频底部热区（延迟收起前复核用）。"""
        try:
            px, py = self.win.winfo_pointerxy()
            vf = self.video_frame
            vx, vy = int(vf.winfo_rootx()), int(vf.winfo_rooty())
            vw, vh = int(vf.winfo_width()), int(vf.winfo_height())
        except (AttributeError, TypeError, ValueError, tk.TclError):
            return False
        if vw <= 1 or vh <= 1 or not (vx <= px < vx + vw):
            return False
        zone = self._progress_hot_zone_height(vh)
        return (vy + vh - zone) <= py < (vy + vh)

    def _cancel_progress_hide(self):
        aid = getattr(self, '_progress_hide_after_id', None)
        if aid:
            try:
                self.win.after_cancel(aid)
            except (tk.TclError, AttributeError):
                pass
        self._progress_hide_after_id = None

    def _reveal_progress(self):
        """显示进度条：鼠标靠近视频底部热区或在滚条/时间文字上活动。"""
        bar = getattr(self, 'video_progress', None)
        if bar is None or getattr(self, '_audio_only', False):
            return
        self._cancel_progress_hide()
        try:
            bar.reveal()
        except (AttributeError, tk.TclError):
            pass

    def _schedule_progress_hide(self):
        """离开热区/滚条后延迟收起进度条（拖动中、仍在热区时不收）。"""
        bar = getattr(self, 'video_progress', None)
        if bar is None:
            return
        self._cancel_progress_hide()
        if (getattr(self, '_audio_only', False)
                or not getattr(bar, 'revealed', False)):
            try:
                bar.hide_now()
            except (AttributeError, tk.TclError):
                pass
            return
        try:
            self._progress_hide_after_id = self.win.after(
                PROGRESS_HIDE_DELAY_MS, self._hide_progress_if_idle)
        except (tk.TclError, AttributeError):
            self._progress_hide_after_id = None

    def _hide_progress_if_idle(self):
        self._progress_hide_after_id = None
        bar = getattr(self, 'video_progress', None)
        if bar is None:
            return
        if (getattr(bar, '_dragging', False)
                or getattr(bar, '_hover_x', None) is not None):
            self._schedule_progress_hide()
            return
        if getattr(self, '_audio_only', False):
            try:
                bar.hide_now()
            except (AttributeError, tk.TclError):
                pass
            return
        if self._progress_pointer_inside():
            self._schedule_progress_hide()
            return
        try:
            bar.hide_now()
        except (AttributeError, tk.TclError):
            pass

    def _progress_strip_x(self, event):
        """指针在视频底部悬浮进度条条带内时返回条内 x，否则 None。"""
        bar = getattr(self, 'video_progress', None)
        if bar is None or not getattr(bar, 'revealed', False):
            return None
        try:
            x, y = int(event.x), int(event.y)
            vf_w = int(self.video_frame.winfo_width())
            vf_h = int(self.video_frame.winfo_height())
            bar_h = int(bar.winfo_height())
        except (AttributeError, TypeError, ValueError, tk.TclError):
            return None
        if vf_w <= 1 or vf_h <= 1 or bar_h <= 1:
            return None
        if y < vf_h - bar_h or y >= vf_h:
            return None
        if x < 0 or x >= vf_w:
            return None
        return x

    def _on_video_selection_motion(self, event):
        # 进度条（底部透明浮层）优先于选区：选区模式下鼠标靠近底部仍可显示进度条、
        # 拖条 seek，用来在按 Enter 前确认硬字幕是否都在选区范围内；条带内/拖动中
        # 的指针事件不转发给 Lua，避免拖进度条时误移动选区框。
        bar = getattr(self, 'video_progress', None)
        strip_x = None
        if bar is not None:
            if self._progress_hot_zone(event):
                self._reveal_progress()
            strip_x = self._progress_strip_x(event)
            if getattr(bar, '_dragging', False):
                bar.pointer_drag(getattr(event, 'x', 0))
            elif strip_x is not None:
                bar.pointer_motion(strip_x)
            else:
                bar.pointer_leave()
        if self._region_selection_active():
            if (strip_x is not None
                    or (bar is not None and getattr(bar, '_dragging', False))):
                return 'break'
            self._send_region_pointer(event, 'move')
            return 'break'
        return None

    def _on_video_leave(self, event=None):
        bar = getattr(self, 'video_progress', None)
        if bar is None or getattr(bar, '_dragging', False):
            return None
        # 移到进度条画布上可见的滚条/文字像素时由画布接管，不算离开条带。
        try:
            xr = int(getattr(event, 'x_root', -1))
            yr = int(getattr(event, 'y_root', -1))
            bx, by = int(bar.winfo_rootx()), int(bar.winfo_rooty())
            bw, bh = int(bar.winfo_width()), int(bar.winfo_height())
            if bx <= xr < bx + bw and by <= yr < by + bh:
                return None
        except (AttributeError, TypeError, ValueError, tk.TclError):
            pass
        bar.pointer_leave()
        self._schedule_progress_hide()
        return None

    def _on_video_selection_press(self, event):
        bar = getattr(self, 'video_progress', None)
        if bar is not None:
            strip_x = self._progress_strip_x(event)
            if strip_x is not None:
                self._video_click_press = None
                bar.pointer_press(strip_x)
                return 'break'
        if self._region_selection_active():
            self._video_click_press = None
            self._send_region_pointer(event, 'press')
            return 'break'
        try:
            self._video_click_press = (int(event.x), int(event.y))
        except (AttributeError, TypeError, ValueError):
            self._video_click_press = None
        return None

    def _on_video_selection_release(self, event):
        bar = getattr(self, 'video_progress', None)
        if bar is not None:
            strip_x = self._progress_strip_x(event)
            if strip_x is not None or getattr(bar, '_dragging', False):
                self._video_click_press = None
                bar.pointer_release(getattr(event, 'x', 0))
                return 'break'
        if self._region_selection_active():
            self._video_click_press = None
            self._send_region_pointer(event, 'release')
            return 'break'
        origin = getattr(self, '_video_click_press', None)
        self._video_click_press = None
        if origin is None:
            return None
        try:
            x, y = int(event.x), int(event.y)
        except (AttributeError, TypeError, ValueError):
            return None
        try:
            from ui.dpi import scale_px
            limit = max(4, int(scale_px(6)))
        except Exception:
            limit = 6
        dx, dy = x - origin[0], y - origin[1]
        if dx * dx + dy * dy > limit * limit:
            return None                      # 按下后移动过：视为拖拽，不算单击
        try:
            if not (0 <= x < self.video_frame.winfo_width()
                    and 0 <= y < self.video_frame.winfo_height()):
                return None                  # 松手时已移出视频区
        except tk.TclError:
            return None
        self._toggle_play_pause_from_video_click()
        return 'break'

    def _toggle_play_pause_from_video_click(self):
        """视频区单击左键：播放/暂停切换（字幕编辑中不抢）。"""
        if getattr(self, '_cell_edit', None) is not None:
            return
        elog.log('视频区单击: 切换播放/暂停')
        self._handle_play_pause(ignore_focus=True)

    def _forward_region_selection_key(self, key):
        if not self._region_selection_active():
            return False
        eng = self.engine
        if not (eng is not None and getattr(eng, 'alive', False)):
            return False
        try:
            eng.command('keypress', key)
            return True
        except Exception:
            return False

    def _on_region_selection_reset_key(self, _event=None):
        if not getattr(self, '_hardsub_ocr_selecting', False):
            return None
        if self._forward_region_selection_key('r'):
            return 'break'
        return None

    def _restore_subtitle_mask(self):
        self._sync_subtitle_mask_state()
        if bool(getattr(self, '_subtitle_mask_active', False)):
            self._send_subtitle_mask(True)

    def _sync_subtitle_mask_state(self):
        try:
            import json as _json
            p = settings_path('subtitle_mask_state.json')
            if not p.is_file():
                # 极端情况（迁移失败/旧版 exe 仍写根目录）回退读旧位置
                _legacy = legacy_root_path('subtitle_mask_state.json')
                if _legacy.is_file():
                    p = _legacy
            data = _json.loads(p.read_text(encoding='utf-8'))
        except Exception:
            return
        try:
            for key, target, lo, hi in (
                    ('x', 'subtitle_mask_x', 0, 95),
                    ('y', 'subtitle_mask_y', 0, 95),
                    ('w', 'subtitle_mask_w', 1, 100),
                    ('h', 'subtitle_mask_h', 1, 100),
                    ('blur', 'subtitle_mask_blur', 1, 20)):
                if key in data:
                    value = max(lo, min(hi, round(float(data[key]), 2)))
                    self.set_pref(target, value)
            if 'style' in data:
                self.set_pref('subtitle_mask_style',
                              'blur' if str(data.get('style')).lower() == 'blur' else 'frost')
            if 'color' in data:
                color = self._normalize_subtitle_mask_color(data.get('color'))
                if color:
                    # Sync only mirrors the persisted state into preferences.
                    # Do not call set_subtitle_mask_color here: while the mask
                    # is active it re-sends the config, and subtitle-mask.lua
                    # answers every set/toggle with an OSD "遮挡硬字幕：开".
                    self.set_pref('subtitle_mask_color', color)
            self._subtitle_mask_active = bool(data.get('enabled'))
            var = getattr(self, '_subtitle_mask_var', None)
            if var is not None:
                try:
                    var.set(bool(self._subtitle_mask_active))
                except tk.TclError:
                    pass
        except (TypeError, ValueError):
            pass

    def _subtitle_mask_geometry(self):
        def val(key, default, lo, hi):
            try:
                v = int(round(float(self.get_pref(key, default) or default)))
            except (TypeError, ValueError):
                v = default
            return max(lo, min(hi, v))
        x = val('subtitle_mask_x', 0, 0, 95)
        y = val('subtitle_mask_y', 72, 0, 95)
        w = val('subtitle_mask_w', 100 - x, 1, 100 - x)
        h = val('subtitle_mask_h', 24, 1, 100 - y)
        blur = val('subtitle_mask_blur', 20, 1, 20)
        return x, y, w, h, blur

    def _subtitle_mask_config(self):
        x, y, w, h, blur = self._subtitle_mask_geometry()
        style = str(self.get_pref('subtitle_mask_style', 'blur') or 'blur').lower()
        if style not in ('frost', 'blur'):
            style = 'blur'
        color = str(self.get_pref('subtitle_mask_color', '#2B2D31') or '#2B2D31')
        color = color.strip()
        if not color.startswith('#'):
            color = '#' + color.lstrip('0x').lstrip('#')
        if len(color) != 7:
            color = '#2B2D31'
        return {'x': x, 'y': y, 'w': w, 'h': h, 'blur': blur,
                'style': style, 'color': color.lower()}

    def set_subtitle_mask_style(self, style):
        style = 'blur' if str(style).lower() == 'blur' else 'frost'
        self.set_pref('subtitle_mask_style', style)
        if getattr(self, '_subtitle_mask_active', False):
            self._send_subtitle_mask(True)

    @staticmethod
    def _normalize_subtitle_mask_color(color):
        c = str(color or '').strip()
        if not c.startswith('#'):
            c = '#' + c.lstrip('0x').lstrip('#')
        if len(c) != 7 or any(ch not in '0123456789abcdefABCDEF' for ch in c[1:]):
            return ''
        return c.lower()

    def set_subtitle_mask_color(self, color):
        c = self._normalize_subtitle_mask_color(color)
        if not c:
            return
        self.set_pref('subtitle_mask_color', c)
        if getattr(self, '_subtitle_mask_active', False):
            self._send_subtitle_mask(True)

    def set_subtitle_mask_blur(self, value):
        """Persist mask blur (1-20) and update MPV if the mask is active."""
        try:
            blur = max(1, min(20, int(round(float(value)))))
        except (TypeError, ValueError):
            return
        self.set_pref('subtitle_mask_blur', blur)
        if getattr(self, '_subtitle_mask_active', False):
            self._send_subtitle_mask(True)

    def _send_subtitle_mask(self, enabled):
        self._subtitle_mask_request_at = time.time()
        elog.log(f'字幕遮挡: 发送 set enabled={enabled} geometry={self._subtitle_mask_geometry()}')
        eng = self.engine
        if not (eng is not None and getattr(eng, 'alive', False)):
            return
        cfg = self._subtitle_mask_config()
        try:
            eng.command('script-message', 'vsa-subtitle-mask-set',
                        '1' if enabled else '0',
                        str(cfg['x']), str(cfg['y']), str(cfg['w']),
                        str(cfg['h']), str(cfg['blur']),
                        str(cfg['style']), str(cfg['color']))
            self._subtitle_mask_config_sent = True
        except Exception:
            pass

    def _set_subtitle_mask_state(self, enabled):
        started = getattr(self, '_subtitle_mask_request_at', None)
        if started:
            elog.log(f'字幕遮挡: 状态回传 enabled={enabled} '
                     f'elapsed_ms={(time.time() - started) * 1000:.1f}')
            self._subtitle_mask_request_at = None
        previous = bool(getattr(self, '_subtitle_mask_active', False))
        self._subtitle_mask_active = bool(enabled)
        var = getattr(self, '_subtitle_mask_var', None)
        if var is not None:
            try:
                var.set(bool(enabled))
            except tk.TclError:
                pass
        if previous != bool(enabled):
            # Lua 实际应用结果与界面预期不同（例如滤镜应用失败/被回退）时，
            # 同步覆盖状态栏提示，避免显示“已开启”但画面实际没有遮挡。
            if enabled:
                style = self._subtitle_mask_config().get('style', 'blur')
                style_name = '磨砂板' if style == 'frost' else '模糊'
                self._say(f'遮挡硬字幕：开（{style_name}）')
            else:
                self._say('遮挡硬字幕：关')

    def _store_subtitle_mask_region(self, args):
        self._subtitle_mask_selecting = False
        try:
            values = [float(x) for x in list(args)[1:5]]
        except (TypeError, ValueError, IndexError):
            return
        if len(values) != 4:
            return
        x, y, w, h = values
        x = max(0, min(95, x))
        y = max(0, min(95, y))
        w = max(1, min(100 - x, w))
        h = max(1, min(100 - y, h))
        for key, value in (('subtitle_mask_x', x), ('subtitle_mask_y', y),
                           ('subtitle_mask_w', w), ('subtitle_mask_h', h)):
            self.set_pref(key, round(value, 2))
        self._subtitle_mask_active = True
        var = getattr(self, '_subtitle_mask_var', None)
        if var is not None:
            try:
                var.set(True)
            except tk.TclError:
                pass
        self._say(f'遮挡区域已保存：{w:.1f}% × {h:.1f}%')

    def toggle_subtitle_mask(self):
        self._sync_subtitle_mask_state()
        if not (self.engine and getattr(self.engine, 'alive', False)):
            self._say('播放器未启动，无法切换字幕遮挡')
            return
        enabled = not bool(getattr(self, '_subtitle_mask_active', False))
        self._subtitle_mask_request_at = time.time()
        elog.log(f'字幕遮挡: 快捷键/菜单切换 enabled={enabled}')
        self._subtitle_mask_active = enabled
        var = getattr(self, '_subtitle_mask_var', None)
        if var is not None:
            try:
                var.set(enabled)
            except tk.TclError:
                pass
        # 始终按目标状态发送 set，而不是依赖 Lua 端内部状态做 toggle：
        # 切换视频后滤镜可能失效/被禁用而 Lua 的开关状态仍为开，此时 toggle
        # 会翻到相反方向，造成状态栏提示“开”但画面没有遮挡。
        self._send_subtitle_mask(enabled)
        style = self._subtitle_mask_config().get('style', 'blur')
        style_name = '磨砂板' if style == 'frost' else '模糊'
        self._say(f'遮挡硬字幕：开（{style_name}）' if enabled else '遮挡硬字幕：关')

    def open_subtitle_mask_dialog(self):
        """框选遮挡区域；不再要求输入坐标。"""
        self._subtitle_mask_active = False
        var = getattr(self, '_subtitle_mask_var', None)
        if var is not None:
            try:
                var.set(False)
            except tk.TclError:
                pass
        eng = self.engine
        if not (eng is not None and getattr(eng, 'alive', False)):
            self._say('播放器未启动，无法框选遮挡区域')
            return
        # 与 OCR 框选互斥：先结束 OCR 框选并清掉它的 OSD 框，避免两个选区框叠加。
        if getattr(self, '_hardsub_ocr_selecting', False):
            self._cancel_hardsub_ocr_selection()
        try:
            self._subtitle_mask_selecting = True
            self._reset_region_cursor()
            x, y, w, h, _blur = self._subtitle_mask_geometry()
            elog.log('字幕遮挡: 开始框选')
            eng.command('script-message', 'vsa-subtitle-mask-select',
                        f'{x:.2f}', f'{y:.2f}', f'{w:.2f}', f'{h:.2f}')
            self._say('拖动框内移动，拖四边/四角缩放；点击空白处重新框选；Enter 应用，Esc 取消')
        except Exception:
            self._subtitle_mask_selecting = False
            self._say('无法进入遮挡框选模式')

    def _cancel_subtitle_mask_selection(self):
        """结束遮挡框选并清掉它的 OSD 框（进入 OCR 框选等场景时调用）。"""
        was = bool(getattr(self, '_subtitle_mask_selecting', False))
        self._subtitle_mask_selecting = False
        self._reset_region_cursor()
        eng = self.engine
        if eng is not None and getattr(eng, 'alive', False):
            try:
                eng.command('script-message', 'vsa-subtitle-mask-select-cancel')
            except Exception:
                pass
        if was:
            elog.log('[字幕遮挡] 框选被其他选区取消')

    def open_ass_style_dialog(self, parent=None):
        parent = parent or self.win
        dlg = getattr(self, '_ass_style_dlg', None)
        try:
            if dlg is not None and dlg.win.winfo_exists():
                dlg.win.deiconify()
                dlg.win.lift()
                dlg.win.focus_force()
                return
        except tk.TclError:
            pass
        from ui.editor.ass_style_dialog import AssStyleDialog
        _path = getattr(self, '_ruby_ass_path', '')
        _applied = getattr(self, '_ass_offset_applied', None)
        if _applied is None:
            _applied = jp_ruby.style_offset_y()
        limits = (jp_ruby.ass_safe_offset_limits(_path, _applied)
                  if _path else (-3000, 3000))
        self._ass_style_dlg = AssStyleDialog(
            parent, on_saved=self.set_ruby_style,
            on_preview=self.preview_ruby_style,
            on_cancel=self.cancel_ruby_style_preview,
            offset_limits=limits)

    def preview_ruby_style(self, data):
        path = jp_ruby.save_preview_style(data)
        jp_ruby.set_style_override(str(path))
        self._ruby_style_preview_active = True
        self._ass_offset_applied = None
        self._ruby_ass_path = ''
        self._ruby_key = ''
        self._ruby_rows = []
        self._ruby_overrides_snapshot = []
        if self.entries:
            self._ensure_ruby_ass()

    def cancel_ruby_style_preview(self):
        if not getattr(self, '_ruby_style_preview_active', False):
            return
        jp_ruby.clear_style_override()
        self._ruby_style_preview_active = False
        try:
            jp_ruby.preview_style_path().unlink()
        except OSError:
            pass
        self._ruby_ass_path = ''
        self._ruby_key = ''
        self._ruby_rows = []
        self._ruby_overrides_snapshot = []
        if self.entries:
            self._ensure_ruby_ass()

    def set_ruby_style(self):
        jp_ruby.clear_style_override()
        self._ruby_style_preview_active = False
        self._ass_offset_applied = None
        try:
            jp_ruby.preview_style_path().unlink()
        except OSError:
            pass
        self._ruby_ass_path = ''
        self._ruby_key = ''
        self._ruby_rows = []
        self._ruby_overrides_snapshot = []
        if self.entries:
            self._ensure_ruby_ass()

    def _ruby_fonts_ready(self):
        if self.get_pref('ruby_font_fallback', False):
            jp_ruby.set_font_fallback(True)
        ok, detail = jp_ruby.validate_fonts()
        if ok:
            return True
        win = tk.Toplevel(self.win)
        win.withdraw()
        win.title('缺少注音字体')
        set_window_icon(win)
        win.transient(self.win)
        body = ttk.Frame(win)
        body.pack(fill='both', expand=True, padx=16, pady=14)
        ttk.Label(body, text='生成注音需要字体：思源黑体 CN Heavy、Liberation Sans',
                  font=('Microsoft YaHei UI', 11, 'bold')).pack(anchor='w')
        ttk.Label(body, text=detail, style='Set.TLabel',
                  wraplength=560, justify='left').pack(anchor='w', pady=(8, 12))
        result = {'value': False}

        def install():
            ok2, msg = font_manager.install_default_fonts()
            if ok2:
                messagebox.showinfo('字体安装', msg, parent=win)
                result['value'] = True
                win.destroy()
            else:
                messagebox.showerror('字体安装失败', msg, parent=win)

        def fallback():
            jp_ruby.set_font_fallback(True)
            self.set_pref('ruby_font_fallback', True)
            messagebox.showwarning(
                '使用回退字体',
                '将使用系统字体继续。\n\n回退字体字宽不同，注音位置和换行可能略有偏差。',
                parent=win)
            result['value'] = True
            win.destroy()

        bar = ttk.Frame(body)
        bar.pack(fill='x', pady=(4, 0))
        ttk.Button(bar, text='安装字体', command=install).pack(side='left')
        ttk.Button(bar, text='打开字体目录',
                   command=font_manager.open_font_dir).pack(side='left', padx=(6, 0))
        ttk.Button(bar, text='使用回退字体继续', command=fallback).pack(side='left', padx=(6, 0))
        ttk.Button(bar, text='取消', command=lambda: (result.__setitem__('value', False), win.destroy())).pack(side='right')
        win.protocol('WM_DELETE_WINDOW', lambda: (result.__setitem__('value', False), win.destroy()))
        win.update_idletasks()
        w, h = max(win.winfo_reqwidth(), 620), max(win.winfo_reqheight(), 260)
        px, py = self.win.winfo_rootx(), self.win.winfo_rooty()
        pw, ph = self.win.winfo_width(), self.win.winfo_height()
        win.geometry(f'{w}x{h}+{max(0, px + (pw-w)//2)}+{max(0, py + (ph-h)//2)}')
        win.deiconify()
        win.grab_set()
        self.win.wait_window(win)
        return bool(result['value'])

    def _ruby_language(self):
        value = str(self.get_pref('ruby_language', 'auto') or 'auto').lower()
        return value if value in ('auto', 'ja', 'zh', 'en') else 'auto'

    def set_ruby_language(self, value):
        value = str(value or 'auto').lower()
        if value not in ('auto', 'ja', 'zh', 'en'):
            value = 'auto'
        self.set_pref('ruby_language', value)
        self._ruby_ass_path = ''
        self._ruby_key = ''
        self._ruby_rows = []
        self._ruby_overrides_snapshot = []
        if self.entries:
            self._ensure_ruby_ass()

    def _ruby_current_key(self):
        try:
            return jp_ruby.make_key(self._ruby_entries(), self._ruby_overrides(),
                                             self._ruby_language(),
                                             res_x=self._ass_res_x_for_video())
        except Exception:
            return ''

    def _ruby_overrides_need_apply(self, source, overrides):
        if not overrides:
            return False
        try:
            sidecar = jp_ruby.overrides_path(source)
            if not os.path.isfile(sidecar) or not os.path.isfile(source):
                return False
            # sidecar 比 ASS 新，说明还有未写回源文件的校对。
            return os.path.getmtime(sidecar) > os.path.getmtime(source) + 0.5
        except OSError:
            return False

    def _apply_imported_overrides(self, target, entries, overrides):
        """导入 ASS/SRT 缓存时只做排版修正，不重新查词典。"""
        if not overrides:
            return
        try:
            jp_ruby.retime_ass(target, entries)
            aligned = jp_ruby.align_overrides(entries, overrides,
                                              self._ruby_language())
            jp_ruby.apply_overrides(target, aligned, jp_ruby.tool_dir(),
                                    self._ruby_language())
            jp_ruby.retime_ass(target, entries)
            jp_ruby.sync_translations(target, entries)
            jp_ruby.canonicalize_events(target)
        except Exception as exc:
            elog.log(f"导入字幕应用音标修正失败: {exc}")

    def _start_ruby_override_apply(self, target, entries, overrides, label):
        if not overrides:
            return
        self._ruby_generating = True
        self._say(f"正在应用{label}音标修正…")

        def worker():
            try:
                self._apply_imported_overrides(target, entries, overrides)
                self._ruby_override_queue.put(True)
            except Exception as exc:
                elog.log(f"应用导入音标修正失败: {exc}")
                self._ruby_override_queue.put(False)

        threading.Thread(target=worker, daemon=True).start()
        if self._ruby_override_poll is None:
            self._ruby_override_poll = self.win.after(100, self._poll_ruby_override_apply)

    def _poll_ruby_override_apply(self):
        self._ruby_override_poll = None
        try:
            ok = self._ruby_override_queue.get_nowait()
        except queue.Empty:
            self._ruby_override_poll = self.win.after(100, self._poll_ruby_override_apply)
            return
        if ok:
            self._finish_ruby_override_apply()
        else:
            self._ruby_generating = False
            self._say("音标修正应用失败，保留当前缓存")

    def _finish_ruby_override_apply(self):
        self._ruby_generating = False
        try:
            self._ruby_key = self._ruby_current_key()
            self._remember_ruby_state(self._ruby_entries(), self._ruby_overrides())
            self._reload_sub_in_mpv()
            if self.sub_mode in ('ruby', 'ruby_original'):
                self._refresh_subs()
                self.win.after(700, self.apply_sub_mode)
            self._say("音标修正已应用")
            self._sync_lookup_annotation(getattr(self, '_lookup_rows', ()) or ())
        except Exception as exc:
            elog.log(f"应用音标修正后刷新失败: {exc}")

    def _init_imported_ass_ruby(self, path):
        """导入 ASS 时把原文件当基线复制为工作缓存，不重新注音。"""
        try:
            source = Path(str(path))
            if not source.is_file():
                return
            entries = self._ruby_entries()
            overrides = self._ruby_overrides()
            key = jp_ruby.make_key(entries, overrides, self._ruby_language(), res_x=self._ass_res_x_for_video())
            root = runtime_paths.ruby_dir()
            root.mkdir(parents=True, exist_ok=True)
            target = root / f'import-{key}.ass'
            shutil.copyfile(source, target)
            self._ruby_ass_path = str(target)
            self._last_ruby_ass_path = str(target)
            self._ruby_key = key
            self._remember_ruby_state(entries, overrides)
            if self._ruby_overrides_need_apply(str(source), overrides):
                self._start_ruby_override_apply(str(target), entries, overrides, '导入')
            elog.log(f"导入 ASS 作为工作缓存: {target}")
        except Exception as exc:
            elog.log(f"导入 ASS 工作缓存失败: {exc}")

    def _init_cached_ruby(self, path):
        """SRT 重启后复用已有音标缓存；时间/译文只增量同步。"""
        try:
            entries = self._ruby_entries()
            overrides = self._ruby_overrides()
            target = jp_ruby.cache_path(entries, overrides, self._ruby_language(), res_x=self._ass_res_x_for_video())
            if not target.is_file():
                return
            expected_res_x = self._ass_res_x_for_video()
            if not jp_ruby.ensure_ass_res_x(str(target), expected_res_x,
                                            log=lambda msg: elog.log(msg)):
                elog.log(f"音标缓存画布比例无法修正，忽略: {target}")
                return
            jp_ruby.retime_ass(str(target), entries)
            jp_ruby.sync_translations(str(target), entries)
            jp_ruby.canonicalize_events(str(target))
            self._ruby_ass_path = str(target)
            self._last_ruby_ass_path = str(target)
            self._ruby_key = jp_ruby.make_key(entries, overrides, self._ruby_language(), res_x=self._ass_res_x_for_video())
            self._remember_ruby_state(entries, overrides)
            if self._ruby_overrides_need_apply(str(target), overrides):
                self._start_ruby_override_apply(str(target), entries, overrides, '缓存')
            elog.log(f"复用音标缓存: {target}")
        except Exception as exc:
            elog.log(f"复用音标缓存失败: {exc}")

    def _ruby_snapshot(self, entries):
        out = []
        for e in entries or ():
            try:
                out.append({'start': round(float(e.get('start', 0)), 3),
                            'end': round(float(e.get('end', 0)), 3),
                            'primary': str(e.get('primary', '') or ''),
                            'secondary': str(e.get('secondary', '') or '')})
            except (TypeError, ValueError):
                out.append({'start': 0.0, 'end': 0.0,
                            'primary': str(e.get('primary', '') or ''),
                            'secondary': str(e.get('secondary', '') or '')})
        return out

    def _remember_ruby_state(self, entries, overrides):
        self._ruby_rows = self._ruby_snapshot(entries)
        try:
            self._ruby_overrides_snapshot = json.loads(json.dumps(overrides or []))
        except Exception:
            self._ruby_overrides_snapshot = list(overrides or [])

    def _ruby_plan(self, entries, overrides):
        """按原文匹配旧/新行，返回只处理改动行的计划；无法安全匹配时返回 None。"""
        old_rows = list(self._ruby_rows)
        if not old_rows:
            return None
        old_by_key = {}
        for old in old_rows:
            key = (old.get('primary', ''),)
            old_by_key.setdefault(key, []).append(old)
        plan = {'updates': [], 'removes': [], 'adds': [], 'annotate': False,
                'time_changes': [], 'translation_changed': False}
        matched = []
        used = set()
        for e in entries:
            primary = str(e.get('primary', '') or '')
            candidates = old_by_key.get((primary,), [])
            old = None
            for cand in candidates:
                if id(cand) not in used:
                    old = cand
                    used.add(id(cand))
                    break
            if old is None:
                plan['adds'].append(e)
            else:
                matched.append((old, e))
        plan['removes'] = [old for old in old_rows if id(old) not in used]

        # 纯时间/译文改动不需要重新注音：记录成可增量应用的映射。
        for old, e in matched:
            old_t = (round(float(old.get('start', 0)), 3),
                     round(float(old.get('end', 0)), 3))
            new_t = (round(float(e.get('start', 0)), 3),
                     round(float(e.get('end', 0)), 3))
            if old_t != new_t:
                plan['time_changes'].append((old_t, new_t))
            old_sec = str(old.get('secondary', '') or '')
            new_sec = str(e.get('secondary', '') or '')
            if old_sec != new_sec:
                plan['translation_changed'] = True

        if overrides != self._ruby_overrides_snapshot:
            def _sig(v):
                out = set()
                for op in v or []:
                    if not isinstance(op, dict):
                        continue
                    try:
                        out.add((round(float(op.get('start', 0)), 3),
                                 round(float(op.get('end', 0)), 3),
                                 str(op.get('surface', '') or '')))
                    except (TypeError, ValueError):
                        pass
                return out
            if _sig(self._ruby_overrides_snapshot) - _sig(overrides):
                plan['annotate'] = True
            times = set()
            for op in list(overrides or []) + list(self._ruby_overrides_snapshot or []):
                if not isinstance(op, dict):
                    continue
                try:
                    times.add((round(float(op.get('start', 0)), 3),
                               round(float(op.get('end', 0)), 3)))
                except (TypeError, ValueError):
                    pass
            surfaces = set()
            for op in list(overrides or []) + list(self._ruby_overrides_snapshot or []):
                if isinstance(op, dict):
                    v = str(op.get('surface', '') or '').strip()
                    if v:
                        surfaces.add(jp_ruby.normalize_japanese(v))
            for old, e in matched:
                cur = (round(float(e.get('start', 0)), 3),
                       round(float(e.get('end', 0)), 3))
                primary = jp_ruby.normalize_japanese(
                    str(e.get('primary', '') or ''))
                hit = any(v and v in primary for v in surfaces)
                if ((old.get('start'), old.get('end')) in times
                        or cur in times or hit):
                    if (old, e) not in plan['updates']:
                        plan['updates'].append((old, e))
        return plan

    def _after_ruby_update(self):
        _t0 = time.perf_counter()
        try:
            self._sync_lookup_annotation(getattr(self, '_lookup_rows', ()) or ())
        except Exception:
            pass
        if self._ruby_save_pending:
            self._ruby_save_pending = False
            self.win.after(100, self._save_ass_to_source)
        if self._ruby_export_pending:
            self._ruby_export_pending = False
            self.win.after(100, self._save_ruby_ass_as)
        if self._ruby_review_pending:
            self._ruby_review_pending = False
            self.win.after(100, self._show_ruby_review)
        if self.sub_mode in ('ruby', 'ruby_original'):
            self._refresh_subs()
            self.win.after(700, self.apply_sub_mode)
        elog.log(f"[PERF] AFTER_RUBY_UPDATE {round((time.perf_counter() - _t0) * 1000, 1)}ms")

    def _start_ruby_layout(self, entries, overrides, plan):
        """人工读音/拆分/合并只重排，不启动 JP 词典注音。"""
        if self._ruby_generating:
            return False
        src = self._ruby_ass_path
        if not src or not os.path.isfile(src):
            return False
        self._ruby_generating = True
        key = jp_ruby.make_key(entries, overrides, self._ruby_language(), res_x=self._ass_res_x_for_video())
        self._say("正在更新音标（排版）…")
        self._ruby_debug(f'layout_start key={key} updates={len(plan["updates"])} '
                         f'removes={len(plan["removes"])}')
        snapshot_entries = list(entries)
        snapshot_overrides = json.loads(json.dumps(overrides or []))
        tmp = src + '.layout.tmp'

        def worker():
            try:
                shutil.copyfile(src, tmp)
                # 先按当前时间轴对齐，避免 Aegisub 的帧取整导致修正表对不上。
                jp_ruby.retime_ass(tmp, snapshot_entries)
                for old in plan.get('removes', []):
                    if not jp_ruby.replace_row(
                            tmp, old.get('start'), old.get('end'), None,
                            old.get('primary'), require_old=True):
                        raise RuntimeError("未找到要删除的旧行")
                if snapshot_overrides:
                    aligned = jp_ruby.align_overrides(snapshot_entries, snapshot_overrides,
                                                      self._ruby_language())
                    jp_ruby.apply_overrides(tmp, aligned, jp_ruby.tool_dir(),
                                            self._ruby_language())
                jp_ruby.retime_ass(tmp, snapshot_entries)
                jp_ruby.sync_translations(tmp, snapshot_entries)
                jp_ruby.canonicalize_events(tmp)
                self._ruby_queue.put((key, {
                    'ok': True, 'layout': True, 'path': tmp,
                    'entries': snapshot_entries,
                    'overrides': snapshot_overrides}))
            except Exception as exc:
                try:
                    if os.path.exists(tmp):
                        os.remove(tmp)
                except OSError:
                    pass
                self._ruby_queue.put((key, {
                    'ok': False, 'layout': True, 'error': str(exc)}))

        threading.Thread(target=worker, daemon=True).start()
        if self._ruby_poll_after is None:
            self._ruby_poll_after = self.win.after(200, self._ruby_poll)
        return True

    def _start_ruby_incremental(self, entries, overrides, plan):
        if self._ruby_generating:
            return False
        if not self._ruby_ass_path or not os.path.isfile(self._ruby_ass_path):
            return False
        if not plan.get('adds') and not plan.get('annotate'):
            return self._start_ruby_layout(entries, overrides, plan)
        self._ruby_generating = True
        key = jp_ruby.make_key(entries, overrides, self._ruby_language(), res_x=self._ass_res_x_for_video())
        self._say("正在更新音标（仅改动行）…")
        self._ruby_debug(f'incremental_start key={key} updates={len(plan["updates"])} '
                         f'adds={len(plan["adds"])} removes={len(plan["removes"])}')
        snapshot_entries = list(entries)
        snapshot_overrides = json.loads(json.dumps(overrides or []))

        def worker():
            try:
                generated = []
                for old, entry in plan.get('updates', []):
                    one = jp_ruby.generate_one(entry, snapshot_overrides, log=self._ruby_debug,
                                           language=self._ruby_language(),
                                           ai_base_dir=self._ruby_ai_base_dir())
                    if not one.get('ok'):
                        self._ruby_queue.put((key, {
                            'ok': False, 'incremental': True,
                            'error': one.get('error') or '单行音标生成失败'}))
                        return
                    generated.append((old, one.get('path')))
                for entry in plan.get('adds', []):
                    one = jp_ruby.generate_one(entry, snapshot_overrides, log=self._ruby_debug,
                                           language=self._ruby_language(),
                                           ai_base_dir=self._ruby_ai_base_dir())
                    if not one.get('ok'):
                        self._ruby_queue.put((key, {
                            'ok': False, 'incremental': True,
                            'error': one.get('error') or '新增行音标生成失败'}))
                        return
                    generated.append((None, one.get('path')))
                self._ruby_queue.put((key, {
                    'ok': True, 'incremental': True,
                    'generated': generated,
                    'removes': list(plan.get('removes', [])),
                    'entries': snapshot_entries,
                    'overrides': snapshot_overrides}))
            except Exception as exc:
                self._ruby_queue.put((key, {
                    'ok': False, 'incremental': True,
                    'error': str(exc)}))

        threading.Thread(target=worker, daemon=True).start()
        if self._ruby_poll_after is None:
            self._ruby_poll_after = self.win.after(200, self._ruby_poll)
        return True

    def _apply_ruby_layout(self, key, result):
        tmp = str(result.get('path') or '')
        entries = result.get('entries') or []
        overrides = result.get('overrides') or []
        if not tmp or not os.path.isfile(tmp):
            self._ruby_generating = False
            self._say("音标排版失败：临时文件不存在")
            return False
        target = jp_ruby.cache_path(entries, overrides, self._ruby_language(), res_x=self._ass_res_x_for_video())
        try:
            if os.path.abspath(str(target)) != os.path.abspath(tmp):
                shutil.copyfile(tmp, target)
                os.remove(tmp)
            else:
                os.replace(tmp, target)
            self._ruby_ass_path = str(target)
            self._last_ruby_ass_path = str(target)
        except Exception as exc:
            self._ruby_generating = False
            self._say(f"音标缓存写入失败：{exc}")
            return False
        self._ruby_key = key
        self._remember_ruby_state(entries, overrides)
        self._ruby_generating = False
        self._ruby_debug(f'layout_done key={key}')
        if self._ruby_current_key() != key:
            self._ensure_ruby_ass()
            return True
        self._say("音标已更新（仅排版）")
        self._after_ruby_update()
        return True

    def _apply_ruby_incremental(self, key, result):
        entries = result.get('entries') or []
        overrides = result.get('overrides') or []
        path = self._ruby_ass_path
        tmp = path + '.inc.tmp'
        try:
            shutil.copyfile(path, tmp)
            for old in result.get('removes', []):
                if not jp_ruby.replace_row(tmp, old.get('start'), old.get('end'),
                                           None, old.get('primary'),
                                           require_old=True):
                    raise RuntimeError("未找到要删除的旧行")
            for old, one_path in result.get('generated', []):
                old_start = old.get('start') if old else None
                old_end = old.get('end') if old else None
                if old is None:
                    ok = jp_ruby.replace_row(tmp, None, None, one_path)
                else:
                    ok = jp_ruby.replace_row(
                        tmp, old_start, old_end, one_path, old.get('primary'),
                        require_old=True, text_fallback=True)
                if not ok:
                    raise RuntimeError("未找到要替换的旧行")
            jp_ruby.retime_ass(tmp, entries)
            jp_ruby.sync_translations(tmp, entries)
            jp_ruby.canonicalize_events(tmp)
            target = jp_ruby.cache_path(entries, overrides, self._ruby_language(), res_x=self._ass_res_x_for_video())
            if os.path.abspath(str(target)) != os.path.abspath(path):
                shutil.copyfile(tmp, target)
                self._ruby_ass_path = str(target)
            else:
                os.replace(tmp, path)
                self._ruby_ass_path = path
            self._last_ruby_ass_path = str(self._ruby_ass_path)
        except Exception as exc:
            self._ruby_debug(f'incremental_apply_failed {exc}')
            self._ruby_generating = False
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            # 缓存 ASS 与内存快照不一致时，继续按同一增量计划重试只会每秒循环。
            # 丢弃旧快照并强制完整重建一次；重建期间不再自动套用旧计划。
            self._ruby_ass_path = ''
            self._last_ruby_ass_path = ''
            self._ruby_key = ''
            self._ruby_rows = []
            self._ruby_overrides_snapshot = []
            self._ruby_debug('incremental_fallback_rebuild')
            self._say(f"音标未更新：{exc}；正在重新生成音标…")
            if self.sub_mode in ('ruby', 'ruby_original'):
                try:
                    self.win.after(100, self._ensure_ruby_ass)
                except tk.TclError:
                    pass
            return False
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        self._ruby_key = key
        self._remember_ruby_state(entries, overrides)
        self._ruby_generating = False
        self._ruby_debug(f'incremental_done key={key}')
        if self._ruby_current_key() != key:
            self._ensure_ruby_ass()
            return True
        self._say("音标已更新（仅改动行）")
        self._after_ruby_update()
        return True

    def _prewarm_ruby_worker(self):
        try:
            threading.Thread(target=jp_ruby.prewarm_worker, daemon=True).start()
        except Exception:
            pass

    def _ruby_ai_enabled(self) -> bool:
        return bool(app_config.get('ruby.ai_enabled', False))

    def _ruby_ai_config(self):
        if not self._ruby_ai_enabled():
            return None
        key = str(app_config.get('ai.api_key', '') or '').strip()
        if not key:
            return None
        base = str(app_config.get('ai.base_url', '') or 'https://api.deepseek.com/v1').strip()
        model = str(app_config.get('ai.model', '') or 'deepseek-flash').strip()
        return {
            'base_url': base,
            'api_key': key,
            'model': model,
            'thinking_off': bool(app_config.get('ai.no_thinking', True)),
        }

    def _ruby_ai_base_dir(self) -> str:
        try:
            return str(ruby_ai_state.ai_dir())
        except Exception:
            return ''

    def _ruby_ai_report_path(self) -> str:
        try:
            ruby_ai_state.state_path().parent.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        source = self.video_path or self.srt_path or ''
        stem = os.path.splitext(os.path.basename(source))[0] or '字幕'
        candidates = []
        for base in (os.path.dirname(self.video_path or ''), os.path.dirname(self.srt_path or '')):
            if base and base not in candidates:
                candidates.append(base)
        candidates.append(str(ruby_ai_state.state_path().parent))
        for base in candidates:
            try:
                if not os.path.isdir(base):
                    continue
                test = os.path.join(base, '.vsa_ai_write_test')
                with open(test, 'w', encoding='utf-8') as f:
                    f.write('')
                os.remove(test)
                return os.path.join(base, stem + '_AI改动清单.txt')
            except Exception:
                continue
        return ''

    def _ruby_ai_debug_path(self) -> str:
        # 调试明细统一写入用户日志目录，不再在视频/字幕源文件旁生成。
        try:
            return str(runtime_paths.log_path('ai_ruby_debug.log'))
        except Exception:
            return ''

    def _ruby_ai_state_mark(self, key: str, ai_used: bool = False):
        ident = ruby_ai_state.identity(self.srt_path, self.video_path)
        if ident:
            self._ruby_ai_session_marked.add(ident)
        try:
            ruby_ai_state.mark(self.srt_path, self.video_path, key, ai_used=ai_used)
        except Exception:
            pass

    def _ruby_ai_should_try(self, entries, overrides, key, target, explicit: bool) -> bool:
        if not self._ruby_ai_enabled():
            return False
        if jp_ruby.detect_phonetic_mode(entries, self._ruby_language()) != 'japanese':
            return False
        if not self._ruby_ai_config():
            return False
        if target.is_file() and target.stat().st_size > 0:
            return False
        if explicit:
            return True
        ident = ruby_ai_state.identity(self.srt_path, self.video_path)
        if ident and ident in self._ruby_ai_session_marked:
            return False
        return not ruby_ai_state.initialized(self.srt_path, self.video_path)

    def _ass_res_x_for_video(self):
        """ASS PlayRes 宽度：保持高度 1080，按视频显示宽高比计算。"""
        path = str(self.video_path or '')
        if not path or not os.path.isfile(path):
            return 1920
        cached = getattr(self, '_ass_res_x_cache', None)
        if cached and cached[0] == path:
            return cached[1]
        try:
            ffprobe = clip_export.find_tool('ffprobe')
            if not ffprobe:
                return 1920
            proc = subprocess.run(
                [ffprobe, '-v', 'error', '-select_streams', 'v:0',
                 '-show_entries', 'stream=width,height,display_aspect_ratio',
                 '-of', 'json', path],
                capture_output=True, text=True, encoding='utf-8',
                errors='replace', timeout=8)
            data = json.loads(proc.stdout or '{}')
            st = (data.get('streams') or [{}])[0]
            w = float(st.get('width') or 0)
            h = float(st.get('height') or 0)
            aspect = (w / h) if w > 0 and h > 0 else 0.0
            dar = str(st.get('display_aspect_ratio') or '').strip()
            if ':' in dar:
                try:
                    a, b = dar.split(':', 1)
                    if float(a) > 0 and float(b) > 0:
                        aspect = float(a) / float(b)
                except (TypeError, ValueError):
                    pass
            if aspect > 0:
                value = max(480, min(4096, int(round(1080 * aspect))))
                self._ass_res_x_cache = (path, value)
                return value
        except Exception:
            pass
        self._ass_res_x_cache = (path, 1920)
        return 1920

    def _start_ruby_generate(self, entries, overrides, key, ai_cfg=None,
                             ai_report_path='', ai_explicit=False, ai_source_name='',
                             ai_debug_path='', ai_global_debug_path='', res_x=None):
        self._ruby_generating = True
        self._ruby_ai_explicit = bool(ai_explicit)
        self._ruby_debug(f'generate_start key={key} ai={bool(ai_cfg)} explicit={ai_explicit}')
        snapshot = list(entries)
        snap_overrides = json.loads(json.dumps(overrides or []))

        def worker():
            try:
                result = jp_ruby.generate(
                    snapshot, snap_overrides, language=self._ruby_language(),
                    ai_cfg=ai_cfg, ai_report_path=ai_report_path,
                    ai_base_dir=self._ruby_ai_base_dir(),
                    ai_source_name=ai_source_name, ai_debug_path=ai_debug_path,
                    ai_global_debug_path=ai_global_debug_path or str(diag_log.LOG_PATH),
                    res_x=(self._ass_res_x_for_video() if res_x is None else res_x))
            except Exception as exc:
                # worker 抛异常时也必须回一条结果，否则 _ruby_generating 永远
                # 不会复位，状态栏会一直停在“正在生成音标…”。
                result = {'ok': False, 'path': '', 'cached': False,
                          'error': f'音标生成异常：{exc}'}
            self._ruby_queue.put((key, result))

        threading.Thread(target=worker, daemon=True).start()
        if self._ruby_poll_after is None:
            self._ruby_poll_after = self.win.after(200, self._ruby_poll)

    def _start_ruby_ai_preflight(self, entries, overrides, key, explicit: bool):
        self._ruby_generating = True
        self._ruby_ai_explicit = bool(explicit)
        cfg = self._ruby_ai_config()
        self._say('正在检查 AI 请求数和模型…')
        snapshot = list(entries)
        snap_overrides = json.loads(json.dumps(overrides or []))
        report = self._ruby_ai_report_path()

        def worker():
            try:
                result = jp_ruby.estimate_ai(
                    snapshot, cfg, language=self._ruby_language(),
                    ai_base_dir=self._ruby_ai_base_dir(), log=self._ruby_debug)
            except Exception as exc:
                result = {'ok': False, 'count': 0, 'model': '',
                          'error': f'AI 预检异常：{exc}'}
            result.update({'ai_preflight': True, 'entries': snapshot,
                           'overrides': snap_overrides, 'cfg': cfg,
                           'explicit': bool(explicit), 'report': report})
            self._ruby_queue.put((key, result))

        threading.Thread(target=worker, daemon=True).start()
        if self._ruby_poll_after is None:
            self._ruby_poll_after = self.win.after(200, self._ruby_poll)

    def _ensure_ruby_ass(self, ai_explicit: bool = False):
        if self._ruby_generating:
            self._say('音标正在生成中，请等当前任务完成')
            return
        entries = self._ruby_entries()
        if not entries:
            self._say("没有日文字幕，无法生成音标")
            return
        overrides = self._ruby_overrides()
        res_x = self._ass_res_x_for_video()
        key = jp_ruby.make_key(entries, overrides, self._ruby_language(), res_x=res_x)
        target = jp_ruby.cache_path(entries, overrides, self._ruby_language(), res_x=res_x)
        if target.is_file() and target.stat().st_size > 0:
            self._ruby_ai_state_mark(key)
        # 即使已有缓存也要先确认字体：绿色版用户可能从未安装字体，
        # 直接复用缓存会导致 MPV 看不到注音、导出也用不了正确字体。
        if not self._ruby_fonts_ready():
            return
        if self._ruby_ass_path and os.path.isfile(self._ruby_ass_path):
            if not self._ruby_rows:
                self._remember_ruby_state(entries, overrides)
            plan = self._ruby_plan(entries, overrides)
            if plan is not None:
                elog.log(f"[PERF] RUBY_PLAN updates={len(plan['updates'])} "
                         f"adds={len(plan['adds'])} removes={len(plan['removes'])} "
                         f"time={len(plan.get('time_changes') or [])} "
                         f"trans={bool(plan.get('translation_changed'))}")
                if not (plan['updates'] or plan['removes'] or plan['adds']):
                    time_changes = plan.get('time_changes') or []
                    translation_changed = bool(plan.get('translation_changed'))
                    _perf_t = time.perf_counter()
                    try:
                        if time_changes:
                            # 只应用改动行的时间映射，不重排/重写整份 ASS。
                            jp_ruby.retime_ass(self._ruby_ass_path, entries,
                                               changes=time_changes)
                        if translation_changed:
                            jp_ruby.sync_translations(self._ruby_ass_path, entries)
                    except Exception:
                        pass
                    elog.log(f"[PERF] RUBY_APPLY time={round((time.perf_counter() - _perf_t) * 1000, 1)}ms "
                             f"changes={len(time_changes)} trans={translation_changed}")
                    self._ruby_key = key
                    self._ruby_ai_state_mark(key)
                    self._remember_ruby_state(entries, overrides)
                    if time_changes and translation_changed:
                        self._say("音标时间轴和译文已更新")
                    elif time_changes:
                        self._say("音标时间轴已更新")
                    elif translation_changed:
                        self._say("音标译文已更新")
                    else:
                        self._say("音标已就绪")
                    self._after_ruby_update()
                    return
                if not self._ruby_fonts_ready():
                    return
                if self._start_ruby_incremental(entries, overrides, plan):
                    return
        if not self._ruby_fonts_ready():
            return
        if self._ruby_ai_enabled() and not self._ruby_ai_config():
            self._say('AI 注音已开启，但 设置 → AI 未填写 API Key；本次使用离线音标')
        if self._ruby_ai_should_try(entries, overrides, key, target, ai_explicit):
            self._start_ruby_ai_preflight(entries, overrides, key, ai_explicit)
            return
        self._start_ruby_generate(entries, overrides, key, res_x=res_x)

    def _handle_ruby_ai_preflight(self, key, result):
        # 保持 _ruby_generating=True，直到用户确认/取消并真正启动后续生成。
        # 否则确认框的嵌套事件循环里 apply_sub_mode 定时器会再次调用
        # _ensure_ruby_ass，弹出第二个“AI 注音确认”。
        entries = list(result.get('entries') or [])
        overrides = result.get('overrides') or []
        cfg = result.get('cfg') or {}
        report = str(result.get('report') or '')
        explicit = bool(result.get('explicit'))
        if not result.get('ok'):
            err = str(result.get('error') or 'AI 预检失败')
            self._say('AI 预检失败，已使用离线注音：' + err[:120])
            self._start_ruby_generate(entries, overrides, key, ai_explicit=explicit)
            return
        count = int(result.get('count') or 0)
        model = str(result.get('model') or cfg.get('model') or '')
        if count <= 0:
            self._start_ruby_generate(entries, overrides, key, ai_cfg=cfg,
                                      ai_report_path=report, ai_explicit=explicit,
                                      ai_source_name=os.path.basename(self.srt_path or self.video_path or ''),
                                      ai_debug_path=self._ruby_ai_debug_path())
            return
        msg = (f"AI 注音\n\n模型：{model or '未填写'}\n"
               f"预计请求：{count} 次\n\n"
               "将把日文字幕原文发送到 设置 → AI 的接口。\n"
               "取消则继续使用完整离线注音。")
        try:
            ok = messagebox.askyesno('AI 注音确认', msg, parent=self.win)
        except tk.TclError:
            ok = False
        if not ok:
            # 用户已经明确选择“否”：立刻记下这个文件不再询问。
            # 否则离线生成还没跑完就关软件，下次打开（尤其换新分发包）又会弹。
            self._ruby_ai_state_mark(key)
            self._say('已取消 AI 注音，继续离线生成')
            self._start_ruby_generate(entries, overrides, key, ai_explicit=explicit)
            return
        # 选“是”也记一次确认；如果生成中途关闭，下次不再重复弹窗。
        # AI 成功后会再次 mark(ai_used=True)；失败仍保留“已询问”状态。
        self._ruby_ai_state_mark(key)
        self._say(f'AI 注音：{model}，预计请求 {count} 次，开始生成…')
        self._start_ruby_generate(entries, overrides, key, ai_cfg=cfg,
                                  ai_report_path=report, ai_explicit=explicit,
                                  ai_source_name=os.path.basename(self.srt_path or self.video_path or ''),
                                      ai_debug_path=self._ruby_ai_debug_path())

    def _ruby_poll(self):
        self._ruby_poll_after = None
        try:
            key, result = self._ruby_queue.get_nowait()
        except queue.Empty:
            self._ruby_poll_after = self.win.after(200, self._ruby_poll)
            return
        if result.get('ai_preflight'):
            self._handle_ruby_ai_preflight(key, result)
            return
        self._ruby_generating = False
        self._ruby_debug(f'generate_done ok={result.get("ok")} cached={result.get("cached")} key={key} path={result.get("path")} error={result.get("error")} incremental={result.get("incremental")} ai={result.get("ai")}')
        if result.get('layout'):
            if result.get('ok'):
                self._apply_ruby_layout(key, result)
            else:
                self._ruby_generating = False
                self._say(f"音标排版失败：{str(result.get('error') or '')[:120]}；旧缓存保持不变")
            return
        if result.get('incremental'):
            if result.get('ok'):
                self._apply_ruby_incremental(key, result)
            else:
                self._ruby_debug(f'incremental_failed {result.get("error")}')
                self._say(f"音标更新失败：{str(result.get('error') or '')[:120]}")
                if self._ruby_current_key() != key:
                    self._ensure_ruby_ass()
            return
        if result.get('ok'):
            _ai = result.get('ai') if isinstance(result.get('ai'), dict) else {}
            self._ruby_ai_state_mark(key, ai_used=bool(_ai.get('ok')))
            if _ai:
                if _ai.get('ok'):
                    self._ruby_debug(f"AI 注音成功 report={_ai.get('report')} changes={_ai.get('changes')}")
                    self._say(f"AI 注音完成：改动 {int(_ai.get('changes') or 0)} 处")
                elif _ai.get('error'):
                    self._say("AI 注音失败，已使用完整离线音标：" + str(_ai.get('error'))[:100])
                else:
                    self._say("AI 注音未返回结果，已使用完整离线音标")
            self._ruby_ass_path = str(result.get('path') or '')
            self._last_ruby_ass_path = self._ruby_ass_path
            self._ruby_key = key
            self._remember_ruby_state(self._ruby_entries(), self._ruby_overrides())
            if self._ruby_save_pending:
                self._ruby_save_pending = False
                self._save_ass_to_source()
                return
            if self._ruby_export_pending:
                self._ruby_export_pending = False
                self._save_ruby_ass_as()
                return
            if self._ruby_review_pending:
                self._ruby_review_pending = False
                self._show_ruby_review()
                return
            if self._ruby_current_key() != key:
                if self.sub_mode in ('ruby', 'ruby_original'):
                    self._ensure_ruby_ass()
                return
            if not _ai:
                if result.get('cached'):
                    self._say("音标已就绪（缓存命中，未重新生成）")
                else:
                    self._say("音标已生成")
            if self.sub_mode in ('ruby', 'ruby_original'):
                self._refresh_subs()
                self.win.after(700, self.apply_sub_mode)
        else:
            error = str(result.get('error') or '生成失败')
            self._ruby_review_pending = False
            self._ruby_export_pending = False
            self._ruby_save_pending = False
            self._asr_debug('ruby_failed ' + error[:500])
            if self.sub_mode in ('ruby', 'ruby_original'):
                self.set_sub_mode('primary')
                self._say("音标生成失败，已退回原文显示：" + error[:120])
            else:
                self._say("音标生成失败：" + error[:120])

    def open_ruby_review(self):
        if not self.entries:
            self._say("没有字幕，无法校对音标")
            return
        selected = sorted(int(x) for x in self.tree.selection())
        self._ruby_review_focus = None
        if selected and 0 <= selected[0] < len(self.entries):
            e = self.entries[selected[0]]
            self._ruby_review_focus = (e['start'], e['end'])
        if not self._ruby_fonts_ready():
            self._ruby_review_pending = False
            self._say("音标校对已取消：未确认注音字体")
            return
        key = self._ruby_current_key()
        if (not self._ruby_ass_path or self._ruby_key != key
                or not os.path.isfile(self._ruby_ass_path)):
            self._ruby_review_pending = True
            self._say("正在生成音标，生成后打开校对…")
            self._ensure_ruby_ass()
            return
        self._show_ruby_review()

    def _show_ruby_review(self):
        if self._ruby_dialog is not None:
            try:
                self._ruby_dialog._save_review_geometry()
            except Exception:
                pass
            try:
                self._ruby_dialog.win.destroy()
            except Exception:
                pass
            self._ruby_dialog = None
        sidecar = jp_ruby.overrides_path(self.srt_path)
        self._ruby_dialog = RubyReviewDialog(
            self.win, self._ruby_entries(), self._ruby_ass_path,
            sidecar, on_save=self._ruby_review_saved,
            focus_time=self._ruby_review_focus,
            on_change=self._ruby_review_changed,
            on_pref=self.set_pref,
            topmost=self.ruby_review_topmost_pref(),
            ass_path_getter=lambda: self._ruby_ass_path,
            entries_getter=self._ruby_entries)

    def _notify_ruby_review_entries(self):
        """原文 / 时间轴 / 行结构变化后，把最新字幕同步给打开中的校对窗口。"""
        dlg = getattr(self, '_ruby_dialog', None)
        if dlg is None:
            return
        try:
            if not dlg.win.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            dlg.refresh_entries(self._ruby_entries())
        except Exception as exc:
            elog.log(f"校对窗口同步字幕失败: {exc}")

    def regenerate_all_ruby(self):
        if self._ruby_generating:
            # 不能在生成中删缓存：旧逻辑删完缓存才 return，会把当前任务打断，
            # 状态栏也会一直停在“正在重新生成全部音标…”。
            self._say("音标正在生成中，请等当前任务完成后再重新生成")
            return
        if not self._ruby_fonts_ready():
            return
        # 明确全量重建：先删掉当前 key 的缓存，否则 generate 会直接命中旧文件。
        try:
            entries = self._ruby_entries()
            overrides = self._ruby_overrides()
            target = jp_ruby.cache_path(entries, overrides, self._ruby_language(), res_x=self._ass_res_x_for_video())
            if target.is_file():
                target.unlink()
                elog.log(f"全量重建，已删除旧缓存: {target}")
        except Exception as exc:
            elog.log(f"删除全量音标缓存失败: {exc}")
        self._ruby_ass_path = ''
        self._ruby_key = ''
        self._ruby_rows = []
        self._ruby_overrides_snapshot = []
        self._say("正在重新生成全部音标…")
        self._ensure_ruby_ass(ai_explicit=True)

    def export_ruby_ass(self):
        if not self.entries:
            self._say("没有字幕，无法另存为 ASS")
            return
        key = self._ruby_current_key()
        if (not self._ruby_ass_path or self._ruby_key != key
                or not os.path.isfile(self._ruby_ass_path)):
            self._ruby_export_pending = True
            self._say("正在生成音标，生成后选择保存位置…")
            self._ensure_ruby_ass()
            return
        self._save_ruby_ass_as()

    def _save_ruby_ass_as(self):
        if not self._ruby_ass_path or not os.path.isfile(self._ruby_ass_path):
            self._say("音标 ASS 不存在")
            return
        base = os.path.splitext(os.path.basename(
            self.video_path or self.srt_path or 'subtitle'))[0] or 'subtitle'
        try:
            has_review = bool(self._ruby_overrides()) or self._has_manual_change()
        except Exception:
            has_review = False
        # sidecar 被清理后，缓存 key 仍能证明这份缓存包含过人工校对。
        try:
            if not has_review and self._ruby_key:
                auto_key = jp_ruby.make_key(
                    self._ruby_entries(), [], self._ruby_language(),
                    res_x=self._ass_res_x_for_video())
                has_review = self._ruby_key != auto_key
        except Exception:
            pass
        suffix = '_校对版.ass' if has_review else '.ass'
        title = '另存为 ASS（校对版）' if has_review else '另存为 ASS'
        elog.log(f'另存为ASS 动态名称: has_review={has_review} '
                 f'initialfile={base + suffix} marker={self._manual_marker_path()}')
        path = filedialog.asksaveasfilename(
            parent=self.win, title=title,
            defaultextension='.ass',
            initialfile=base + suffix,
            filetypes=[('ASS 字幕', '*.ass'), ('所有文件', '*.*')])
        if not path:
            return
        try:
            jp_ruby.retime_ass(self._ruby_ass_path, self._ruby_entries())
            jp_ruby.sync_translations(self._ruby_ass_path, self._ruby_entries())
            jp_ruby.canonicalize_events(self._ruby_ass_path)
            shutil.copyfile(self._ruby_ass_path, path)
        except Exception as exc:
            messagebox.showerror("另存为ass", f"保存失败：{exc}", parent=self.win)
            return
        self._say(f"ASS 已保存：{path}")
        review_note = ("当前文件包含人工校对结果。" if has_review
                       else "当前文件没有人工校对记录，为自动注音版。")
        if messagebox.askyesno(
                "另存为ass",
                "已保存：\n" + path +
                "\n\n" + review_note +
                "\n\n是否打开输出目录并选中该文件？",
                parent=self.win):
            self._open_path_in_folder(path)

    def _ruby_review_changed(self, items):
        """校对窗口每次合并/拆分/改读音都立即落 sidecar 和自动保存。"""
        try:
            sidecar = jp_ruby.overrides_path(self.srt_path)
            before = self._read_ruby_items()
            if before != items:
                self._push_ruby_undo(before)
            elog.log(f"校对改动自动保存: items={len(items)} sidecar={sidecar}")
            jp_ruby.save_overrides(sidecar, items)
            if self.srt_path:
                self._autosave.save(
                    self._autosave_source(), self.entries,
                    mode=self._autosave_mode(), project_id=self.project_id,
                    extra={'ruby_overrides': items})
        except Exception as exc:
            elog.log(f"校对自动保存失败: {exc}")
        self._unsaved_source = True
        self._update_title()
        self._annotation_debug(f'review_changed items={len(items)}')
        self._ensure_ruby_ass()
        self._sync_lookup_annotation(getattr(self, '_lookup_rows', ()) or ())

    def _ruby_review_saved(self):
        self._ruby_dialog = None
        try:
            _side = jp_ruby.overrides_path(self.srt_path)
            self._ruby_debug(f'review_saved sidecar={_side} data={jp_ruby.load_overrides(_side)}')
        except Exception:
            pass
        self._say("校对已保存，正在更新音标…")
        self._ensure_ruby_ass()
        self._sync_lookup_annotation(getattr(self, '_lookup_rows', ()) or ())

    @staticmethod
    def _avoid_adjacent_subtitle_overlap(items):
        """播放用临时字幕：相邻/重叠句的下一句起点后移 1ms。

        源 SRT 不动；只处理交给 mpv 的临时副本。否则上一句在 B 点结束时，
        恰好从 B 点开始的下一句会立刻显示，看起来像上一句串到下一句。
        """
        shifted = []
        prev_end = None
        for item in items:
            try:
                start = float(item['start'])
                end = float(item['end'])
            except (KeyError, TypeError, ValueError):
                continue
            if prev_end is not None and start <= prev_end + 1e-9:
                new_start = round(prev_end + 0.001, 3)
                if new_start < end:
                    item['start'] = new_start
                    shifted.append((start, new_start, end))
            prev_end = float(item.get('end', prev_end if prev_end is not None else 0.0))
        return shifted

    def _write_mode_files(self):
        """把已提交的字幕写成三个临时文件（草稿不会进去）；返回 {模式: 路径}"""
        d = self._ensure_sub_dir()
        blank = [{'start': 0.0, 'end': 0.1, 'text': ' '}]        # 空轨用一条不可见的占位，保证 mpv 能加载
        rows = {'both': [], 'primary': [], 'secondary': []}
        for e in self.entries:
            p, sec = self._split_text(e['text'])
            rows['both'].append({'start': e['start'], 'end': e['end'], 'text': e['text']})
            rows['primary'].append({'start': e['start'], 'end': e['end'], 'text': p})
            if sec.strip():
                rows['secondary'].append({'start': e['start'], 'end': e['end'], 'text': sec})
        shifted_total = []
        for items in rows.values():
            shifted_total.extend(self._avoid_adjacent_subtitle_overlap(items))
        sig = (len(shifted_total), shifted_total[:3])
        if shifted_total and sig != getattr(self, '_sub_overlap_sig', None):
            self._sub_overlap_sig = sig
            elog.log('字幕边界防重叠: %d 条起点后移 1ms，样例=%s' %
                     (len(shifted_total), shifted_total[:5]))
        out = {}
        self._sub_write_seq += 1
        seq = self._sub_write_seq
        for k, items in rows.items():
            path = os.path.join(d, f"{k}-{seq}.srt")
            srt_io.write_srt(path, items or blank, 'utf-8', '\n', backup=False)
            out[k] = path
        elog.log(f"字幕临时文件 seq={seq} shift={len(shifted_total)} both={out['both']} ruby_source={self._ruby_ass_path}")
        return out

    def _sub_track_debug_state(self) -> str:
        eng = self.engine
        if not (eng and eng.alive):
            return "engine=dead"
        try:
            tracks = [(t.get('id'), t.get('title'), bool(t.get('selected')))
                      for t in getattr(eng, 'track_list', [])
                      if t.get('type') == 'sub']
        except Exception:
            tracks = []
        sub_text = str(getattr(eng, 'sub_text', '') or '').replace('\n', '\\n')
        return (f"sid={getattr(eng, 'sid', None)} "
                f"secondary_sid={getattr(eng, 'secondary_sid', None)} "
                f"sub_visible={getattr(eng, 'sub_visible', None)} "
                f"sub_text={sub_text[:180]!r} tracks={tracks}")

    def _sub_track_ids(self) -> dict:
        eng = self.engine
        ids = {}
        for t in (eng.track_list if eng else ()):
            if t.get('type') == 'sub':
                for k, title in TRACK_TITLES.items():
                    if t.get('title') == title:
                        ids[k] = t.get('id')
        return ids

    def _reload_sub_in_mpv(self):
        """安排一次字幕刷新（0.5 秒内的多次改动合并成一次）"""
        if self._closed:
            return
        if self._sub_after is not None:
            try:
                self.win.after_cancel(self._sub_after)
            except Exception:
                pass
        self._sub_after = self.win.after(SUB_REFRESH_MS, self._refresh_subs)

    @staticmethod
    def _ass_time_seconds(value):
        try:
            h, m, rest = str(value).strip().split(':')
            return int(h) * 3600 + int(m) * 60 + float(rest)
        except (TypeError, ValueError):
            return None

    def _align_playback_event_ends(self, lines):
        """只对齐交给 mpv 的播放副本：同一句原文/译文/音标统一结束时间。

        不改源 ASS、不改缓存 key、不改字幕匹配。ASS 只有厘秒精度，
        SRT 的 .925 可能被不同生成路径写成 .92/.93；这里取组内最大结束时间，
        并限制不超过下一句开始，避免暂停在句尾 B 点时只剩译文。
        """
        groups = {}
        for idx, raw in enumerate(lines):
            if not raw.startswith('Dialogue:'):
                continue
            parts = raw.split(',', 9)
            if len(parts) < 10:
                continue
            style = parts[3].strip()
            upper = style.upper()
            lower = style.lower()
            if 'ZH' in upper:
                category = 'zh'
            elif 'furigana' in lower:
                category = 'furi'
            elif lower == 'default':
                category = 'base'
            else:
                continue
            start = self._ass_time_seconds(parts[1])
            end = self._ass_time_seconds(parts[2])
            if start is None or end is None:
                continue
            key = round(start, 2)
            item = groups.setdefault(key, {'items': [], 'ends': set(),
                                           'zh_texts': set()})
            item['items'].append((idx, parts, round(end, 2)))
            item['ends'].add(round(end, 2))
            if category == 'zh':
                item['zh_texts'].add(parts[9].strip())
        starts = sorted(groups)
        aligned = 0
        for pos, start in enumerate(starts):
            item = groups[start]
            if len(item['items']) < 2 or len(item['ends']) < 2:
                continue
            # 同一起点出现多条不同译文时，可能是两条字幕，跳过以免误改。
            if len(item['zh_texts']) > 1:
                continue
            target = max(item['ends'])
            if pos + 1 < len(starts):
                nxt = starts[pos + 1]
                if nxt > start and target > nxt:
                    target = nxt
            if target < min(item['ends']):
                continue
            for idx, parts, old_end in item['items']:
                if old_end == target:
                    continue
                parts[2] = jp_ruby._fmt_ass_time(target)
                lines[idx] = ','.join(parts)
                aligned += 1
        return aligned

    def _write_playback_ass(self, source, label):
        """生成音标轨的播放副本：相邻字幕块的下一块起点后移 0.01 秒。

        ASS 缓存本身不能改，否则导出/保存的 ASS 会被悄悄改时间；这里只复制给 mpv。
        """
        try:
            src = Path(str(source or ''))
            if not src.is_file():
                return ''
            text = jp_ruby.read_ass_text(src)
            lines = text.splitlines()
            records = []
            converted_tags = 0
            for idx, line in enumerate(lines):
                if not line.startswith('Dialogue:'):
                    continue
                parts = line.split(',', 3)
                if len(parts) < 4:
                    continue
                a = self._ass_time_seconds(parts[1])
                b = self._ass_time_seconds(parts[2])
                if a is None or b is None:
                    continue
                # 仅播放副本把 <i>/<b>/<u>/<br> 转成 ASS 覆盖标签；
                # 源 SRT 和导出文件保持原样。
                _before_text = parts[3]
                parts[3] = jp_ruby.srt_markup_to_ass(parts[3])
                if parts[3] != _before_text:
                    converted_tags += 1
                lines[idx] = ','.join(parts)
                records.append((idx, parts, a, b))
            # 同一句的原文/注音/译文可能因进位差 0.01 秒，暂停在句首时
            # 只显示其中一行。按相同结束时间聚类，把块首统一到较早时间。
            clusters = []
            for rec in sorted(records, key=lambda x: x[2]):
                if clusters and rec[2] - clusters[-1][0] <= 0.03:
                    clusters[-1][1].append(rec)
                else:
                    clusters.append([rec[2], [rec]])
            synced = 0
            for _start, items in clusters:
                if len(items) < 2:
                    continue
                target_start = min(x[2] for x in items)
                target_end = max(x[3] for x in items)
                for idx, parts, _a, _b in items:
                    parts[1] = jp_ruby._fmt_ass_time(target_start)
                    parts[2] = jp_ruby._fmt_ass_time(target_end)
                    lines[idx] = ','.join(parts)
                    synced += 1
            if synced:
                elog.log(f'播放副本对齐同句时间: {label} {synced} 行')
            if converted_tags:
                elog.log(f'播放副本标签转换: {label} {converted_tags} 行')
            groups = {}
            order = []
            for idx, parts, a, b in records:
                # 使用已对齐后的 lines 时间重新分组
                a2 = self._ass_time_seconds(lines[idx].split(',', 3)[1])
                b2 = self._ass_time_seconds(lines[idx].split(',', 3)[2])
                if a2 is None or b2 is None:
                    continue
                key = (round(a2, 2), round(b2, 2))
                if key not in groups:
                    groups[key] = []
                    order.append(key)
                groups[key].append((idx, lines[idx], lines[idx].split(',', 3)))
            order.sort()
            prev_end = None
            shifted = 0
            for key in order:
                start, end = key
                new_start = start
                if prev_end is not None and start <= prev_end + 1e-9:
                    new_start = round(prev_end + 0.01, 2)
                    if new_start < end:
                        shifted += 1
                    else:
                        new_start = start
                if new_start != start:
                    for idx, line, parts in groups[key]:
                        parts[1] = jp_ruby._fmt_ass_time(new_start)
                        lines[idx] = ','.join(parts)
                prev_end = end
            aligned = self._align_playback_event_ends(lines)
            if aligned:
                elog.log(f'播放副本对齐句尾: {label} {aligned} 条')
            self._sub_write_seq += 1
            out = Path(self._ensure_sub_dir()) / f'{label}-play-{self._sub_write_seq}.ass'
            out.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            if shifted:
                elog.log(f'音标字幕防重叠: {label} 移 {shifted} 块 +0.01s -> {out.name}')
            return str(out)
        except Exception as exc:
            elog.log(f'生成音标播放副本失败: {label} {exc!r}')
            return ''

    def _write_ruby_original_ass(self):
        """复制当前校对版 ASS，删掉 Default_ZH 译文行，供“音标原文”轨使用。"""
        try:
            if not (self._ruby_ass_path and os.path.isfile(self._ruby_ass_path)):
                return ''
            if self._ruby_key != self._ruby_current_key():
                return ''
            text = jp_ruby.read_ass_text(self._ruby_ass_path)
            out = []
            for line in text.splitlines():
                if line.startswith('Dialogue:'):
                    parts = line.split(',', 9)
                    if len(parts) >= 4 and 'ZH' in parts[3].upper():
                        continue
                out.append(line)
            self._sub_write_seq += 1
            path = os.path.join(self._ensure_sub_dir(),
                                f"ruby_original-{self._sub_write_seq}.ass")
            Path(path).write_text('\n'.join(out) + '\n', encoding='utf-8')
            return path
        except Exception as exc:
            elog.log(f"生成音标原文轨失败: {exc!r}")
            return ''

    def _reload_active_ruby_track(self):
        """只替换当前 ruby/ruby_original 轨，不拆除全部字幕轨。"""
        eng = self.engine
        if not (eng is not None and getattr(eng, 'alive', False)
                and getattr(eng, 'file_loaded', False)):
            return
        mode = self.sub_mode
        if mode not in ('ruby', 'ruby_original'):
            return
        if mode == 'ruby':
            path = self._write_playback_ass(self._ruby_ass_path, 'ruby')
            title = TRACK_TITLES['ruby']
        else:
            src = self._write_ruby_original_ass()
            path = self._write_playback_ass(src, 'ruby_original') if src else ''
            title = TRACK_TITLES['ruby_original']
        if not path or not os.path.isfile(path):
            return
        ids = self._sub_track_ids()
        old_id = ids.get(mode)
        before = {t.get('id') for t in (eng.track_list or ())
                  if t.get('type') == 'sub'}
        try:
            eng.command('sub-add', path, 'auto', title, '')
        except Exception:
            return
        self._ruby_reload_pending = {
            'title': title,
            'path': path,
            'old_id': old_id,
            'before': before,
            'tries': 0,
        }
        self.win.after(35, self._finish_reload_ruby_track)

    def _finish_reload_ruby_track(self):
        pending = getattr(self, '_ruby_reload_pending', None)
        if not pending:
            return
        eng = self.engine
        if not (eng is not None and getattr(eng, 'alive', False)
                and getattr(eng, 'file_loaded', False)):
            self._ruby_reload_pending = None
            return
        target = None
        for t in (eng.track_list or ()):
            if t.get('type') != 'sub' or t.get('id') in pending['before']:
                continue
            if t.get('title') == pending['title'] or t.get('external-filename') == pending['path']:
                target = t
                break
        if target is None:
            pending['tries'] += 1
            if pending['tries'] < 5:
                self.win.after(35, self._finish_reload_ruby_track)
                return
            self._ruby_reload_pending = None
            return
        try:
            eng.command('set_property', 'sid', target.get('id'))
            eng.command('set_property', 'sub-visibility', True)
            # 清掉同标题旧轨，避免快速切换时越积越多。
            for t in list(eng.track_list or ()):
                if (t.get('id') != target.get('id') and t.get('type') == 'sub'
                        and t.get('title') == pending.get('title')):
                    eng.command('sub-remove', t.get('id'))
            self._sync_sub_pos_for_mode()
            self._ruby_track_offsets = dict(getattr(self, '_ruby_track_offsets', {}))
            if pending.get('title') == TRACK_TITLES['ruby']:
                self._ruby_track_offsets['ruby'] = self._ruby_current_track_offset()
            else:
                self._ruby_track_offsets['ruby_original'] = self._ruby_current_track_offset()
        except Exception:
            pass
        self._ruby_reload_pending = None

    def _refresh_subs(self):
        _pending = self._sub_after
        self._sub_after = None
        if _pending is not None:
            try:
                self.win.after_cancel(_pending)
            except Exception:
                pass
        _t0 = time.perf_counter()
        eng = self.engine
        if self._closed or not (eng and eng.alive and self.video_path):
            return
        if not eng.file_loaded:                              # 视频还没加载完：稍后再试
            self._sub_after = self.win.after(SUB_REFRESH_MS, self._refresh_subs)
            return
        self._clamp_ruby_offset_to_safe()
        _t = time.perf_counter()
        try:
            files = self._write_mode_files()
        except Exception as ex:
            self._say(f"字幕临时文件写入失败：{ex}")
            return
        elog.log(f"[PERF] SUB_WRITE_SRT {round((time.perf_counter() - _t) * 1000, 1)}ms")
        # mpv 的 sub-reload 会把轨道换成一条标题变成文件名的新轨道，之后就找不到了；
        # 所以统一用“删掉旧轨 + 重新加入同名新轨”，再重新选中当前模式对应的轨道（A-B 循环和播放状态不受影响）
        ruby_ok = (self._ruby_ass_path and os.path.isfile(self._ruby_ass_path)
                   and self._ruby_key == self._ruby_current_key())
        _t = time.perf_counter()
        # 只生成当前显示模式需要的播放副本；另一条在切换模式时懒生成。
        ruby_play = (self._write_playback_ass(self._ruby_ass_path, 'ruby')
                     if ruby_ok and self.sub_mode == 'ruby' else '')
        elog.log(f"[PERF] SUB_WRITE_ASS_RUBY {round((time.perf_counter() - _t) * 1000, 1)}ms")
        _t = time.perf_counter()
        ruby_original = (self._write_ruby_original_ass()
                         if ruby_ok and self.sub_mode == 'ruby_original' else '')
        elog.log(f"[PERF] SUB_WRITE_ASS_ORIG {round((time.perf_counter() - _t) * 1000, 1)}ms")
        _t = time.perf_counter()
        ruby_original_play = (self._write_playback_ass(ruby_original, 'ruby_original')
                              if ruby_original and self.sub_mode == 'ruby_original' else '')
        elog.log(f"[PERF] SUB_WRITE_ASS_ORIG_PLAY {round((time.perf_counter() - _t) * 1000, 1)}ms")
        elog.log(f"字幕刷新模式={self.sub_mode} ruby_ok={bool(ruby_ok)} "
                 f"ruby_src={self._ruby_ass_path} ruby_play={ruby_play} "
                 f"ruby_original_play={ruby_original_play}")
        # 重建字幕轨前先断开次字幕：否则 mpv 可能保留/恢复旧 secondary-sid，
        # 与主轨同时显示，看起来像同一句译文出现了两条。
        _t = time.perf_counter()
        eng.command("set_property", "secondary-sid", "no")
        for k in TRACK_TITLES:
            for t in list(eng.track_list):
                if t.get('type') == 'sub' and t.get('title') == TRACK_TITLES[k]:
                    eng.command("sub-remove", t.get('id'))
            if k in files:
                eng.command("sub-add", files[k], "auto", TRACK_TITLES[k], "")
            elif k == 'ruby' and ruby_play:
                eng.command("sub-add", ruby_play, "auto",
                            TRACK_TITLES[k], "")
            elif k == 'ruby_original' and ruby_original_play:
                eng.command("sub-add", ruby_original_play, "auto",
                            TRACK_TITLES[k], "")
        elog.log(f"[PERF] SUB_TRACK_RELOAD {round((time.perf_counter() - _t) * 1000, 1)}ms")
        self._sub_loaded_for = self.video_path
        _off = self._ruby_current_track_offset()
        self._ruby_track_offsets = {'ruby': _off, 'ruby_original': _off}
        elog.log(f"[字幕轨诊断] rebuild {self._sub_track_debug_state()}")
        if (self.sub_mode in ('ruby', 'ruby_original') and not self._ruby_generating
                and self._ruby_key != self._ruby_current_key()):
            self._ensure_ruby_ass()
        self.win.after(700, self.apply_sub_mode)             # 等 mpv 报告新轨道后再选轨
        self._check_secondary_hint()
        elog.log(f"[PERF] SUB_REFRESH_TOTAL {round((time.perf_counter() - _t0) * 1000, 1)}ms")

    def _check_secondary_hint(self):
        if self.sub_mode == 'secondary' and self.entries and not any(
                self._split_text(e['text'])[1].strip() for e in self.entries):
            self._say("这份字幕没有译文（SRT 里只有一行），所以“仅译文”模式下没有内容")

    def apply_sub_mode(self):
        """把当前显示模式应用到 mpv：选对应的轨道，或关闭字幕显示"""
        eng = self.engine
        if not (eng and eng.alive):
            return
        mode = self.sub_mode
        # 编辑器只使用一条字幕轨；次字幕必须关闭，避免主/次轨译文叠在一起。
        before_subs = self._sub_track_debug_state()
        eng.command("set_property", "secondary-sid", "no")
        if mode == 'none':
            eng.command("set_property", "sub-visibility", False)
            return
        ids = self._sub_track_ids()
        if mode in ('ruby', 'ruby_original'):
            self._ruby_debug(f'apply {mode} ids={ids} sid={getattr(eng, "sid", None)}')
        tid = ids.get(mode)
        if tid is None:                                       # 轨道还没出现，稍后重试一次
            if mode in ('ruby', 'ruby_original'):
                if self._ruby_generating:
                    self.win.after(500, self.apply_sub_mode)
                elif self._ruby_ass_path and os.path.isfile(self._ruby_ass_path):
                    self._refresh_subs()
                else:
                    self._ensure_ruby_ass()
                return
            self.win.after(500, self.apply_sub_mode)
            return
        eng.command("set_property", "sid", tid)
        eng.command("set_property", "sub-visibility", True)
        elog.log(f"应用字幕模式: {mode} tid={tid} ids={ids}")
        elog.log(f"[字幕轨诊断] apply-before {before_subs}")
        self._sync_sub_pos_for_mode()
        self.win.after(60, lambda: elog.log(
            f"[字幕轨诊断] apply-after {self._sub_track_debug_state()}"))
        # MPV 的 track-list/sid 更新有延迟；再确认几次，避免状态栏已切换
        # 但画面还停在旧轨（旧轨可能仍含字面 <i>）。
        self.win.after(180, lambda m=mode, t=tid: self._reassert_sub_mode_sid(m, t, 4))

    def _reassert_sub_mode_sid(self, mode, tid, tries):
        if self._closed or self.sub_mode != mode:
            return
        eng = self.engine
        if not (eng is not None and getattr(eng, 'alive', False)):
            return
        ids = self._sub_track_ids()
        current_tid = ids.get(mode, tid)
        try:
            if getattr(eng, 'sid', None) != current_tid:
                eng.command('set_property', 'sid', current_tid)
                eng.command('set_property', 'sub-visibility', True)
                elog.log(f'字幕轨 sid 重试: {mode} tid={current_tid} '
                         f'actual={getattr(eng, "sid", None)} tries={tries}')
        except Exception:
            pass
        if tries > 0:
            self.win.after(180, lambda: self._reassert_sub_mode_sid(
                mode, current_tid, tries - 1))

    def _ruby_current_track_offset(self):
        try:
            return int(getattr(self, '_ass_offset_applied', None)
                       if getattr(self, '_ass_offset_applied', None) is not None
                       else jp_ruby.style_offset_y())
        except Exception:
            return 0

    def set_sub_mode(self, mode: str):
        if mode not in dict(SUB_MODES):
            return
        if mode in ('ruby', 'ruby_original') and not self._ruby_fonts_ready():
            return
        self.sub_mode = mode
        self._sub_mode_set_at = time.time()
        self.set_pref('sub_mode', mode)
        elog.log(f"字幕模式切换请求: {mode}")
        try:
            self._sub_mode_var.set(mode)
        except Exception:
            pass
        if mode in ('ruby', 'ruby_original'):
            self._ruby_debug(f'set_mode {mode} path={self._ruby_ass_path} key={self._ruby_key} current={self._ruby_current_key()}')
        self._end_cell_edit(commit=True)
        self._apply_column_visibility()
        if mode in ('ruby', 'ruby_original'):
            ids = self._sub_track_ids()
            cache_ready = (self._ruby_ass_path
                           and os.path.isfile(self._ruby_ass_path)
                           and self._ruby_key == self._ruby_current_key())
            if cache_ready and ids.get(mode) is None:
                # 播放副本按当前模式懒生成；切到尚未生成的音标轨时补建。
                elog.log(f"[PERF] RUBY_LAZY_TRACK_BUILD mode={mode}")
                self._reload_active_ruby_track()
            track_offsets = getattr(self, '_ruby_track_offsets', {})
            current_offset = self._ruby_current_track_offset()
            if (cache_ready and ids.get(mode) is not None
                    and track_offsets.get(mode) != current_offset):
                # 这条轨仍是整体偏移前的旧文件；只在这种情况下重建。
                self._reload_active_ruby_track()
                if getattr(self, '_ruby_reload_pending', None):
                    self._say("字幕显示：" + dict(SUB_MODES)[mode])
                    self._check_secondary_hint()
                    return
            elif not cache_ready:
                self._ensure_ruby_ass()
        self.apply_sub_mode()
        self._say("字幕显示：" + dict(SUB_MODES)[mode])
        self._check_secondary_hint()                 # 放在最后，提示不会被上一句覆盖

    def _sync_sub_mode_from_mpv(self):
        """让菜单勾选跟随 mpv 实际 sid；刚切音标时给短暂稳定窗口。"""
        if self._preview_sub_hidden:
            return
        if time.time() < self._preview_sub_restore_until:
            return
        eng = self.engine
        if not (eng and eng.alive and eng.file_loaded) or self._sub_after is not None:
            return
        ids = self._sub_track_ids()
        if len(ids) < 3:
            now = time.time()
            if now - self._sub_sync_log_at > 2:
                self._sub_sync_log_at = now
                elog.log(f"字幕模式同步等待轨道: ids={ids} sid={getattr(eng, 'sid', None)}")
            return
        if not eng.sub_visible:
            actual = 'none'
        else:
            actual = next((k for k, tid in ids.items() if tid == eng.sid), None)
        if not actual or actual == self.sub_mode:
            return
        if self._ruby_generating:
            now = time.time()
            if now - self._sub_sync_log_at > 1:
                self._sub_sync_log_at = now
                elog.log(f"字幕模式同步跳过: ruby生成中 actual={actual} "
                         f"sid={getattr(eng, 'sid', None)} ids={ids}")
            return
        grace = 1.5 if self.sub_mode in ('ruby', 'ruby_original') else 0.8
        if time.time() - self._sub_mode_set_at < grace:
            now = time.time()
            if now - self._sub_sync_log_at > 0.8:
                self._sub_sync_log_at = now
                elog.log(f"字幕模式同步等待稳定: 当前={self.sub_mode} "
                         f"actual={actual} sid={getattr(eng, 'sid', None)} ids={ids}")
            return
        elog.log(f"字幕模式从 mpv 同步: 旧={self.sub_mode} 新={actual} "
                 f"ids={ids} sid={getattr(eng, 'sid', None)}")
        self.sub_mode = actual
        self.set_pref('sub_mode', actual)
        try:
            self._sub_mode_var.set(actual)
        except Exception:
            pass
        self._end_cell_edit(commit=True)
        self._apply_column_visibility()

    def seek(self, t: float):
        if self.engine and self.engine.alive:
            self.engine.command("seek", max(0.0, float(t)), "absolute+exact")

    def _on_video_progress_seek(self, t: float):
        if not self.video_path:
            return
        self._timeline_seek(t)

    def _update_video_progress(self, pos=None, duration=None):
        bar = getattr(self, 'video_progress', None)
        if bar is None:
            return
        if pos is None:
            pos = getattr(self, '_last_pos', 0.0)
        if duration is None:
            eng = self.engine
            try:
                duration = float(eng.get_duration() or 0.0) if eng is not None else 0.0
            except Exception:
                duration = 0.0
        try:
            bar.set_state(float(pos or 0.0), float(duration or 0.0))
        except Exception:
            pass

    def _timeline_seek(self, t: float):
        """点波形跳转：点在当前编辑块（草稿或正式 A/B 范围）内时保留黄色高亮。"""
        keep = False
        ha = self.timeline.hold_active
        if ha is not None and 0 <= ha < len(self.entries):
            e = self.entries[ha]
            a, b = self.timeline._current_range(ha)
            try:
                inside = ((a - PLAY_EPS <= t < b)
                          or (e['start'] - PLAY_EPS <= t < e['end']))
            except TypeError:
                inside = False
            if inside and (self.timeline.hold_playhead is None or self.timeline.draft):
                # 预览/行间停顿也用 hold_active（hold_playhead=None），但点击应该结束它们，不能保留
                if (self.timeline.hold_playhead is None
                        and (self._preview is not None or self._gap_after is not None)):
                    keep = False
                else:
                    keep = True
        if self._follow_active() and not self._follow_auto_exit() and not keep:
            row = self._line_at(t)
            if row >= 0:
                self._retarget_follow_loop(row)
                return
            self._stop_follow_loop()
        self._jump_to(t, keep_hold=keep)

    def _jump_to(self, t: float, keep_hold: bool = False):
        """所有跳转的统一入口（↑↓、点字幕表、点波形字幕块、点波形空白/标尺）：
        发 seek 的同时立刻把播放头画到目标，并开一个 seek 保护窗口挡住 mpv 滞后上报的旧位置。
        不然切换瞬间的第一次重绘还是旧位置（旧底色/无底色），下一帧才变 —— 就是闪一下。"""
        try:
            t = max(0.0, float(t))
        except (TypeError, ValueError):
            return
        auto_play_after_exit = bool(
            not keep_hold
            and self._follow_auto_exit()
            and self._line_at(t) >= 0)
        exit_label = "" if keep_hold else self._preview_exit_label()
        if not keep_hold:
            self._stop_f6_audio()
            self._f6_hold = False
            # 用户主动跳转 = 离开句尾暂停状态：必须解开 hold / end_paused，
            # 否则 set_playhead() 会被 hold_playhead 固定在 B 点，点击标尺也不动。
            self._end_paused = False
            self._clear_hold()
            if self._once is not None or self._once_wait:
                # 跳转 = 离开当前这一句：S/D 的试听和“停在 B 等待”都作废。
                # 不然停 B 后点了别处再按 S/D，目标还是旧行、位置却在远处，会立刻“播完”闪一下。
                self._cancel_once_clear()
            self._cancel_preview()                  # 跳转 = 离开预览范围：结束右键“播放选中行”
            self._cancel_gap()                      # 行间停顿也作废
        eng = self.engine
        if eng and eng.alive:
            eng.stop_at = None                  # 撤掉“最后一遍在 B 点暂停”的保险，别在旧 B 点停住
            eng.stopped_at = None
        self.seek(t)
        self._last_pos = t                      # 编辑器已经知道目标位置：循环同步等逻辑按目标算，不等 mpv 上报
        self._update_video_progress(t)
        self._hl_hold = time.time() + SEEK_GUARD_S   # 这段时间不用 mpv 的旧位置重新打“播放”标签
        self._seek_guard = (t, time.time() + SEEK_GUARD_S)
        self._arm_jump_land_log(t)
        self.timeline.set_playhead(t)
        self.timeline.request_redraw()
        if exit_label:
            self._say(f"{exit_label}已退出")
        if auto_play_after_exit and eng and eng.alive:
            # “跟读选中行”是单次模式：用户点击跳到新行并退出后，
            # 直接开始播放新行，而不是停在点击位置。
            eng.command("set_property", "pause", False)
            self._handoff_until = time.time() + 0.3
            elog.log(f"[跟读] exit follow-selected then play target t={t:.3f}")

    def _seek_blocked(self, pos) -> bool:
        """seek 保护窗口内、mpv 报的还是 seek 之前的旧位置：这一次轮询不用它更新播放头/高亮/循环交接。
        位置追上目标（差 < SEEK_GUARD_REACH）或窗口超时后自动解除；新的跳转会直接覆盖旧窗口。"""
        g = self._seek_guard
        if g is None:
            return False
        target, deadline = g
        if time.time() >= deadline:
            self._seek_guard = None             # 超时保险：位置迟迟不来也要放开
            return False
        if pos is None:
            return True                         # 还没有位置：保持画在目标上，别把播放头删掉
        if abs(pos - target) <= SEEK_GUARD_REACH:
            self._seek_guard = None             # 追上了：恢复正常跟随
            return False
        return True

    # ---------- [跳转落点] 日志（只观察，不参与任何判断） ----------
    def _arm_jump_land_log(self, target: float):
        """跳转时记下待观察目标；mpv 报出真实帧位置后由 _take_jump_land 写一条日志，排查
        暂停时点击字幕行“播放头有时压在 A 点、有时偏开”的落点误差。"""
        try:
            tgt = float(target)
            row = self._line_at(tgt)
            if 0 <= row < len(self.entries):
                start = float(self.entries[row]['start'])
            else:
                start = tgt
        except Exception:
            tgt, row, start = 0.0, -1, 0.0
        self._jump_land_pending = (time.time(), tgt, int(row), start)

    def _take_jump_land(self, pos):
        """落点已到目标附近（或等待超过 1.2 秒）时记一次 [跳转落点] 并清掉待观察。"""
        p = getattr(self, '_jump_land_pending', None)
        if p is None or pos is None:
            return False
        try:
            if abs(float(pos) - p[1]) <= SEEK_GUARD_REACH or time.time() - p[0] >= 1.2:
                self._log_jump_land(pos)
                return True
        except Exception:
            pass
        return False

    def _log_jump_land(self, pos):
        p = getattr(self, '_jump_land_pending', None)
        if p is None or pos is None:
            return
        self._jump_land_pending = None
        try:
            t0, target, row, start = p
            a = start
            if 0 <= row < len(self.entries):
                try:
                    a = float(self.timeline._current_range(row)[0])
                except Exception:
                    a = start
            eng = getattr(self, 'engine', None)
            paused = getattr(eng, 'paused', None)
            tl = getattr(self, 'timeline', None)
            hold = getattr(tl, 'hold_active', None)
            hold_ph = getattr(tl, 'hold_playhead', None)
            elog.log(
                f"[跳转落点] row={row} start={start:.3f} a={a:.3f} target={target:.3f} "
                f"pos={float(pos):.3f} d_start={float(pos) - start:+.3f} "
                f"d_a={float(pos) - a:+.3f} d_target={float(pos) - target:+.3f} "
                f"dt={time.time() - t0:.2f}s paused={paused} hold={hold}/{hold_ph}")
        except Exception:
            pass

    def toggle_pause(self):
        self._cancel_lookup_hover_pause()
        if getattr(self, '_wave_edit_pause_hold', False):
            self._wave_edit_pause_hold = False
        # 编辑时为了不丢底色临时钉住的激活行：真正开始播放前解除，之后按播放头位置算
        if (self.timeline.hold_active is not None
                and self.timeline.hold_playhead is None):
            self.timeline.hold_active = None
            self.timeline.request_redraw()
        if self.engine and self.engine.alive:
            self.engine.command("cycle", "pause")

    def _resume_suspended_loop(self):
        """S/D/F5/F6 试听停在 B 后按空格：从挂起时的当前遍继续本行循环。"""
        self._restore_preview_subtitles()
        info = self._loop_suspended
        self._loop_suspended = None
        self._once_wait = False
        i = info.get('line') if info else -1
        if self.loop_on and 0 <= i < len(self.entries):
            a, b = self._loop_range(i)
            n = self.loop_count_pref()
            pass_no = 1
            if isinstance(info, dict):
                try:
                    if (info.get('total') == n
                            and info.get('a') is not None
                            and info.get('b') is not None
                            and abs(float(info['a']) - float(a)) <= 1e-6
                            and abs(float(info['b']) - float(b)) <= 1e-6):
                        pass_no = int(info.get('pass') or 1)
                except (TypeError, ValueError):
                    pass_no = 1
            if n is None:
                pass_no = max(1, pass_no)
            else:
                pass_no = max(1, min(int(n), pass_no))
            # 不能先 _clear_hold() 再 _arm_loop()：中间只要发生一次 Canvas 重绘，
            # B 点按开区间不属于本行，就会出现一帧无底色。_arm_loop 本身会清 hold，
            # 这里在同一次回调里立刻把激活块钉回去，并把播放头画到 A。
            self._arm_loop(i, seek_in=True, start_pass=pass_no)
            self._loop_suspend_carry = None
            self.timeline.hold_active = i
            self.timeline.hold_playhead = None
            self.timeline.set_playhead(a)
            self._say(self._loop_status_text(i))
        elif self.engine and self.engine.alive:
            self._loop_suspend_carry = None
            self._clear_hold()
            self.engine.command("set_property", "pause", False)

    def _on_space(self, e=None):
        elog.log("按键: 空格")
        return self._handle_play_pause(ignore_focus=False)

    def _handle_play_pause(self, ignore_focus=False):
        """空格键与视频区单击共用的播放/暂停切换逻辑。"""
        if (not ignore_focus
                and isinstance(self.win.focus_get(), (tk.Text, tk.Entry, ttk.Entry))):
            return
        if getattr(self, '_wave_edit_session_active', False):
            # 当前句文字编辑期间保持暂停。
            return 'break'
        if getattr(self, '_wave_edit_pause_hold', False):
            self._wave_edit_pause_hold = False
        if self._follow_active():
            if self._follow_ab is not None:
                p_ab = self._follow_ab
                if p_ab.get('finished'):
                    self._restart_follow_ab_after_finish()
                    return 'break'
                if self._gap_after is not None:
                    self._say("跟读停顿中，按 Ctrl+Shift+L 可退出")
                    return 'break'
                self.toggle_pause()
                return 'break'
            if self._preview is not None and self._preview.get('finished'):
                self._restart_follow_after_finish()
                return 'break'
            if self._gap_after is not None:
                self._say("跟读停顿中，按 Ctrl+Shift+L 可退出")
                return 'break'
            self.toggle_pause()
            return 'break'
        if self._f6_hold:
            self._f6_hold = False
            self.timeline.hold_active = None
            self.timeline.hold_playhead = None
            self.timeline.request_redraw()
            elog.log('F6 保持解除: 空格')
        if self._f6_audio is not None:
            self._stop_f6_audio()
            self._say('F6 音频已停止，画面保持暂停')
            return 'break'
        if self._loop_suspended is not None and self._once_wait:
            self._resume_suspended_loop()                    # 试听挂起后：空格从当前遍继续
        elif self._once_wait:
            self._once_wait = False                          # S / D 播完停在 B 点后，空格 = 从 B 点继续正常播放
            self._clear_hold()
            self._restore_preview_subtitles()
            self.engine.command("set_property", "pause", False)
        elif self.loop_on and self._end_paused:
            self._resume_after_end_pause()                  # 句尾暂停后按空格 = 继续，不要再切换暂停
        else:
            self.toggle_pause()
        return 'break'

    def _on_ctrl_s(self, _e=None):
        self.save()
        return 'break'

    def _poll(self):
        """主线程定时读 mpv 播放位置，移动播放头并高亮当前字幕行"""
        if self._closed:
            return
        _t_poll = time.time()
        elog.heartbeat('poll')
        try:
            eng = self.engine
            if eng and eng.alive:
                for action, fn in (('save', self.save), ('undo', self.undo), ('redo', self.redo),
                                   ('commit', self.commit_draft), ('discard', self.discard_draft),
                                   ('zoom_in', lambda: self._zoom(1.5)), ('zoom_out', lambda: self._zoom(1 / 1.5)),
                                   ('zoom_all', lambda: self._zoom(0)), ('play_a', self._on_key_s), ('play_b', self._on_key_d),
                                   ('play_full_block', lambda: self._play_once(False, full_block=True)),
                                   ('play_full_block_audio', self._play_full_block_audio),
                                   ('play_interval_audio', self._play_interval_audio),
                                   ('right_tab_list',
                                    lambda: self._on_right_tab_shortcut('list')),
                                   ('right_tab_lookup',
                                    lambda: self._on_right_tab_shortcut('lookup')),
                                   ('right_tab_webai',
                                    lambda: self._on_right_tab_shortcut('webai')),
                                   ('toggle_all_subs', self.toggle_all_subtitles),
                                   ('toggle_subtitle_mask', self.toggle_subtitle_mask),
                                   ('subtitle_mask_on', lambda: self._set_subtitle_mask_state(True)),
                                   ('subtitle_mask_off', lambda: self._set_subtitle_mask_state(False)),
                                   ('subtitle_mask_region',
                                    lambda: self._store_subtitle_mask_region(
                                        eng.take_args('subtitle_mask_region'))),
                                   ('subtitle-mask-select-reset',
                                    lambda: self._focus_mask_editor('reset')),
                                   ('subtitle-mask-select-done',
                                    lambda: self._focus_mask_editor('done')),
                                   ('subtitle-mask-select-cancel',
                                    lambda: self._focus_mask_editor('cancel')),
                                   ('ocr-region',
                                    lambda: self._store_hardsub_ocr_region(
                                        eng.take_args('ocr-region'))),
                                   ('ocr-region-cancel',
                                    self._on_hardsub_ocr_region_cancelled),
                                   ('region-cursor',
                                    lambda: self._set_region_cursor(
                                        eng.take_args('region-cursor'))),
                                   ('play_pause', self._on_space), ('loop', lambda: self.set_loop(not self.loop_on)),
                                   ('follow_loop', self._toggle_follow_loop),
                                   ('prev_line', lambda: self.goto_line(-1)), ('next_line', lambda: self.goto_line(1)),
                                   ('toggle_player', self.toggle_player_visible),
                                   ('speed_toggle', self._speed_toggle), ('speed_down', lambda: self._speed_step(-1)),
                                   ('speed_up', lambda: self._speed_step(1)),
                                   ('speed_preset_1', lambda: self._speed_preset(1)),
                                   ('speed_preset_2', lambda: self._speed_preset(2)),
                                   ('speed_preset_3', lambda: self._speed_preset(3)),
                                   ('speed_preset_4', lambda: self._speed_preset(4)),
                                   ('seek_back', lambda: self._seek_relative(-SEEK_STEP)),
                                   ('seek_forward', lambda: self._seek_relative(SEEK_STEP)),
                                   ('interval_prev', lambda: self._switch_interval(-1)),
                                   ('interval_next', lambda: self._switch_interval(1)),
                                   ('b_frame_back', lambda: self._nudge_b(-1)),
                                   ('b_frame_forward', lambda: self._nudge_b(1))):
                    for _ in range(eng.take(action)):
                        fn()
                if self._f6_audio is not None:
                    self._poll_f6_audio()
                    return
                if self._f6_hold:
                    self._finish_pending_open()
                    self._sync_sub_mode_from_mpv()
                    return
                self._finish_pending_open()
                self._sync_sub_mode_from_mpv()
                pos, _gen = eng.get_position()
                if self._follow_ab is not None:
                    self._advance_follow_ab(pos)
                elif self._preview is not None:
                    if self._preview.get('native'):
                        self._advance_native_preview(pos)
                    else:
                        self._advance_preview(pos)
                finished_follow = bool(self._preview is not None
                                       and self._preview.get('follow')
                                       and self._preview.get('finished'))
                if not finished_follow and not self._seek_blocked(pos):
                    # 最后一遍到 B：读线程已经把播放暂停在 B 点。先在画之前把激活块固定住，
                    # 否则这一帧按“位置在 B（开区间）”算出无底色，下一帧 _handoff 设了固定才有——闪一下。
                    if (self.loop_on and 0 <= self._loop_line < len(self.entries)
                            and eng.stopped_at is not None and self._gap_after is None
                            and self._once is None and self._preview is None):
                        try:
                            _a, _b = self._loop_range(self._loop_line)
                        except (IndexError, TypeError):
                            _b = None
                        if _b is not None:
                            self.timeline.hold_active = self._loop_line
                            self.timeline.hold_playhead = _b
                    if (self.timeline.hold_playhead is not None
                            and self._preview is None
                            and self._follow_ab is None
                            and self._once is None
                            and not self._once_wait
                            and not self._end_paused
                            and not self.loop_on
                            and self._gap_after is None
                            and getattr(eng, 'paused', None) is False):
                        # 跟读退出时留下的“句尾内侧播放头”只用于暂停展示；
                        # 一旦恢复正常播放，必须释放 hold，否则时间轴播放头会被钉住。
                        elog.log(f"[播放] release pause hold before normal playback pos={pos}")
                        self.timeline.hold_active = None
                        self.timeline.hold_playhead = None
                        self.timeline.request_redraw()
                    self._take_jump_land(pos)
                    # 暂停落点吸附：同步暂停/帧长给时间轴（只影响播放头线的绘制坐标，不改 pos）
                    paused_now = getattr(eng, 'paused', None) is True
                    if paused_now:
                        self.timeline.set_playhead_snap(True, self._frame_seconds()[0])
                    else:
                        self.timeline.set_playhead_snap(False, 0.0)
                    self.timeline.set_playhead(pos)
                    if pos is not None:
                        self._last_pos = pos
                        self._update_video_progress(pos)
                        self._maybe_save_video_progress(pos, eng)
                        self._maybe_restore_preview_subtitles(pos)
                        if time.time() >= self._hl_hold:
                            self._highlight_row(pos)
                        if self._handback is not None:
                            self._check_handback(pos)
                        if self._once is not None:
                            self._finish_once(pos)
                        elif self._preview is None and self._follow_ab is None:
                            self._handoff(pos)
                        if self.loop_on:
                            self._update_loop_status(pos)   # 第几遍变了才刷状态栏
            elif eng is not None and self.video_path and not self._warned_dead:
                self._warned_dead = True
                self._say("播放器窗口已关闭，在字幕表上右键 → 播放设置项 → 显示播放器")
            # 播放中用查词跟随黄色；暂停后不自动切回蓝色，等用户主动点行/波形。
            if self._lookup_is_playing():
                self._lookup_manual_selection = False
                if self._lookup_dlg is not None or self._embedded_dlg is not None:
                    self._refresh_lookup_from_active()
        finally:
            _dt = time.time() - _t_poll
            if _dt > 0.25:
                elog.log(f"轮询一次耗时 {_dt:.2f}s（位置 {self._last_pos:.2f}）")
            self._poll_id = self.win.after(POLL_MS, self._poll)

    def _on_tree_wheel(self, _e=None):
        """用户滚动过字幕表：5 秒内不自动居中（和主程序一致）"""
        self._wheel_pause_until = time.time() + 5.0

    def _center_row(self, item: str):
        """把 item 滚到可视区域中间；开头、末尾的行不够居中时停在顶部 / 底部（照搬主程序的做法）"""
        if time.time() < self._wheel_pause_until:
            return
        try:
            children = self.tree.get_children()
            n = len(children)
            if n == 0:
                return
            idx = children.index(item)
            first, last = self.tree.yview()
            visible = last - first
            if visible >= 1.0:
                return                                       # 全部可见，无需滚动
            # 这一行已经完整可见时不要再强行居中：两段选中行来回播时会把列表上下拽，
            # 滚动条一直动，很晃眼。只有看不到 / 被裁掉一半时才滚。
            bb = self.tree.bbox(item)
            if bb and bb[1] >= 0 and bb[1] + bb[3] <= self.tree.winfo_height():
                return
            top = (idx + 0.5) / n - visible / 2
            self.tree.yview_moveto(max(0.0, min(top, 1.0 - visible)))
        except (tk.TclError, ValueError):
            pass

    def _highlight_row(self, pos: float):
        """播放走到的那一行打上 playing 标签（淡黄）；选中行由 Treeview 自带的蓝色显示，
        选中和播放是同一行时显示蓝色。自动交接时选中不变，只把播放行居中"""
        row = self._line_at(pos)
        # B 点是开区间：上一句在 B 结束、下一句也在 B 开始时，_line_at 会命中下一句。
        # 停在 B 等待/句尾暂停/行间停顿时，必须保持刚播完那一行的淡黄，而不是下一句。
        # 循环在最后一句的 B 点会落在区间外（B 是开区间），位置查行会得到 -1；
        # 这里先把循环行固定住，避免播到最后一行时波形/表格底色闪一下或永久丢掉。
        if self.loop_on and 0 <= self._loop_line < len(self.entries):
            try:
                _la, _lb = self._loop_range(self._loop_line)
                if _lb - 0.06 <= float(pos) <= _lb + 0.06:
                    row = self._loop_line
                    self.timeline.hold_active = self._loop_line
                    self._loop_hold_row = self._loop_line
            except (IndexError, TypeError, ValueError):
                pass
        if row < 0 and self._loop_hold_row is not None:
            row = self._loop_hold_row
            self.timeline.hold_active = row
        if (row < 0 and self.timeline.hold_active is not None
                and self.timeline.hold_playhead is None):
            row = self.timeline.hold_active
        held = getattr(self.timeline, 'hold_active', None)
        if 0 <= (held if isinstance(held, int) else -1) < len(self.entries):
            hold_pos = getattr(self.timeline, 'hold_playhead', None)
            if (self._once is not None or self._once_wait or self._end_paused
                    or self._f6_hold
                    or (hold_pos is not None and abs(float(pos) - float(hold_pos)) <= 0.05)):
                if row != held:
                    try:
                        elog.log(f"B点高亮保持: pos={float(pos):.3f} next_row={row + 1} hold_row={held + 1}")
                    except Exception:
                        pass
                row = held
        if row == self._last_row:
            # 播放行没变时也要补一次备注浮层：设置页刚打开/恢复过的备注
            # 不能因为 _last_row 没变化就一直空着。
            try:
                if (bool(self.get_pref('line_note_visible', True))
                        and not getattr(self, '_line_note_overlay_text', '')
                        and self._note_text_for_row(row)):
                    self._update_line_note_overlay(row, force=True)
            except Exception:
                pass
            return
        if self._f6_audio is not None or self._f6_hold:
            elog.log(f"F6 高亮变化: {self._last_row} -> {row} pos={pos:.3f}")
        def _tags_for(idx, playing=False):
            tags = [t for t in self.tree.item(str(idx), 'tags') if t != 'playing']
            if getattr(self, '_limit_over_rows', None) and idx in self._limit_over_rows:
                if 'over_limit' not in tags:
                    tags.append('over_limit')
            else:
                tags = [t for t in tags if t != 'over_limit']
            if playing:
                tags.append('playing')
            return tuple(tags)
        if self._last_row >= 0 and self.tree.exists(str(self._last_row)):
            self.tree.item(str(self._last_row), tags=_tags_for(self._last_row, False))
        if row >= 0 and self.tree.exists(str(row)):
            self.tree.item(str(row), tags=_tags_for(row, True))
            self._lookup_last_play_row = row
            self._center_row(str(row))
            try:
                # 自动播放换句时只保证“播放头”可见，不把整块强行塞进视口。
                # 整块保证可见会在块半露在波形边缘时反复滚动/重画，低性能机器上
                # 每经过 A/B 点都像停一下；用户手动点选行时仍由 _on_timeline_select
                # 调用 ensure_range_visible() 保证整块可见。
                self.timeline.ensure_visible(pos)
            except (IndexError, TypeError):
                pass
        self._last_row = row
        # 播放到新的一行：备注贴纸和查词窗口跟随。
        try:
            self._update_line_note_overlay(row)
        except Exception:
            pass
        self._refresh_lookup_from_active()

    # ---------- 关闭 ----------
    def close(self, to_library: bool = False):
        if self._closed:
            return
        self._closing_to_library = bool(to_library)
        elog.log("关闭编辑器（请求）")
        if not self._confirm_discard():
            return
        if self._hardsub_ocr_job is not None or self._hardsub_ocr_selecting:
            try:
                self.cancel_hardsub_ocr()
            except Exception:
                pass
        self._cancel_hardsub_ocr_tick()
        self._stop_f6_audio()
        if self._follow_ab is not None:
            self._stop_follow_ab()
        if getattr(self, "_find_after", None) is not None:
            try:
                self.win.after_cancel(self._find_after)
            except tk.TclError:
                pass
            self._find_after = None
        if self._anki_proc is not None:
            if not messagebox.askyesno(
                    "导到Anki",
                    "Anki 导出仍在进行，关闭编辑器会中止本次导出。\n继续关闭吗？",
                    parent=self.win):
                return
            self._cancel_anki_job()
        if self._export_job is not None and self._export_job.running:
            if not messagebox.askyesno(
                    "导出片段",
                    "导出仍在进行，关闭编辑器会中止本次导出。\n已生成的文件会保留，继续关闭吗？",
                    parent=self.win):
                return
            self.cancel_clip_export()
        try:
            self._close_lookup_window()
        except Exception:
            pass
        try:
            # 音标校对窗口还开着时直接关编辑器：先保存它的位置大小，避免丢失记忆
            _rdlg = getattr(self, '_ruby_dialog', None)
            if _rdlg is not None:
                try:
                    _rdlg._save_review_geometry()
                except Exception:
                    pass
                try:
                    if _rdlg.win.winfo_exists():
                        _rdlg.win.destroy()
                except Exception:
                    pass
                self._ruby_dialog = None
        except Exception:
            pass
        try:
            if self._shadowing_dialog is not None:
                self._shadowing_dialog.close(confirm=False)
                self._shadowing_dialog = None
        except Exception:
            pass
        try:
            if self._overlap_dialog is not None:
                self._overlap_dialog.close()
                self._overlap_dialog = None
        except Exception:
            pass
        try:
            if self._replace_dialog is not None:
                self._replace_dialog.close()
                self._replace_dialog = None
        except Exception:
            pass
        try:
            self._close_bookmark_window()
        except Exception:
            pass
        try:
            if self._stats_tick_after is not None:
                self.win.after_cancel(self._stats_tick_after)
                self._stats_tick_after = None
        except Exception:
            pass
        try:
            if self.learning_stats is not None:
                self.learning_stats.close()
                self.learning_stats = None
        except Exception:
            pass
        try:
            if self._stats_dialog is not None:
                self._stats_dialog.close()
                self._stats_dialog = None
        except Exception:
            pass
        try:
            self._stop_web_lookup()
        except Exception:
            pass
        # 工具窗口随编辑器收掉；设置 / 帮助也主动收掉
        self._close_editor_tools()
        for attr in ('_settings_dlg', '_help_dlg'):
            dlg = getattr(self, attr, None)
            if dlg is not None:
                try:
                    if dlg.win.winfo_exists():
                        dlg.win.destroy()
                except tk.TclError:
                    pass
                setattr(self, attr, None)
        try:
            self._prefs_after and self.win.after_cancel(self._prefs_after)
            self._prefs_after = None
            self._fit_after and self.win.after_cancel(self._fit_after)
            self._fit_after = None
            self._save_video_progress(force=True)
            self._save_frame_intervals()
            data = self._collect_prefs()
            self._persist_prefs(data)
        except Exception:
            pass
        for _attr in ('_export_poll_job', '_export_tick_job', '_task_status_after'):
            _job = getattr(self, _attr, None)
            if _job is not None:
                try:
                    self.win.after_cancel(_job)
                except Exception:
                    pass
                setattr(self, _attr, None)
        self._closed = True
        if self._poll_id:
            try:
                self.win.after_cancel(self._poll_id)
            except Exception:
                pass
        if self._sub_after is not None:
            try:
                self.win.after_cancel(self._sub_after)
            except Exception:
                pass
        if self.envelope is not None:
            elog.log("停止波形解码")
            self.envelope.stop()
        if self.engine is not None:
            elog.log("关闭 mpv 引擎")
            try:
                self.engine.shutdown()
            except Exception:
                pass
            self.engine = None
        if self._sub_dir:
            try:
                for f in glob.glob(os.path.join(self._sub_dir, "*")):
                    os.remove(f)
                os.rmdir(self._sub_dir)
            except OSError:
                pass
        elog.log("编辑器已关闭")
        elog.stop()
        self.win.destroy()
        if self._on_closed:
            try:
                self._on_closed(bool(getattr(self, '_closing_to_library', False)))
            except TypeError:
                self._on_closed()
            except Exception:
                pass


def open_subtitle_editor(parent, volume: int = 80, project_ctx=None, on_closed=None,
                         on_project_created=None, show_library: bool = True):
    """入口：打开字幕编辑器窗口。project_ctx 为空 = 独立模式"""
    return SubtitleEditorWindow(parent, volume, project_ctx, on_closed,
                                on_project_created=on_project_created,
                                show_library=show_library)
