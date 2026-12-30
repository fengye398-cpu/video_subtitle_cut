#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
影子跟读窗口。

这是个独立窗口：
- 原声参考音频由 FFmpeg 按当前句 A-B 提取成临时 WAV；
- 窗口内用独立的 audio-only mpv 播放原声/自己的录音；
- 麦克风录音用 sounddevice，不经过主 MPV；
- 上/下句通过编辑器普通选中行同步，主 MPV 按编辑器原有选中逻辑切换画面；
- 窗口自身不额外驱动主 MPV 播放/循环；录音手动停止，不按句长自动停止；
- 录音存储、自动清理、历史/收藏/未来主 MPV 联动都留在独立模块边界内。
"""
from __future__ import annotations

import os
import re
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from core.player_mpv_float import _MpvEngine
from ui.editor import editor_log as elog
from ui.editor.overlap_dialog import _clamp_geometry
from ui.editor.shadowing_audio import (
    PLAYBACK_TAIL_PAD_SECONDS,
    ShadowingAudioError,
    ShadowingRecorder,
    append_wav_silence,
    copy_wav_with_silence,
    extract_reference_wav,
    read_wav_peaks,
)
from ui.editor.shadowing_store import (
    DEFAULT_MAX_AGE_DAYS,
    DEFAULT_MAX_TOTAL_MB,
    DEFAULT_PLAYER_MODE,
    ShadowingPolicy,
    ShadowingStore,
    default_root,
    sentence_key_for,
    video_key_for,
)
from ui.editor.window_geometry import outer_rect, set_outer_rect
from utils import app_temp

try:
    from icon_manager import set_window_icon
except Exception:
    def set_window_icon(_window, *_args, **_kwargs):
        pass

SAVE_MODE_AUTO = 'auto'
SAVE_MODE_SESSION = 'session'
PREF_TOPMOST = 'shadowing_topmost'
PREF_DIR = 'shadowing_dir'
PREF_SAVE_MODE = 'shadowing_save_mode'
PREF_MB_ENABLED = 'shadowing_cleanup_max_mb_enabled'
PREF_MB = 'shadowing_cleanup_max_mb'
PREF_DAYS_ENABLED = 'shadowing_cleanup_max_days_enabled'
PREF_DAYS = 'shadowing_cleanup_max_days'
PREF_KEEP = 'shadowing_keep_per_sentence'
COMPACT_BELOW_LOGICAL = 140
MIN_HEIGHT_LOGICAL = 40
EDITOR_SYNC_POLL_MS = 200
EDITOR_SYNC_SETTLE_SECONDS = 0.2
_OUTER_GEOM_RE = re.compile(r'^outer:(-?\d+),(-?\d+),(\d+),(\d+)$')


def _parse_outer_geometry(text):
    """解析新格式 outer:x,y,w,h（真实外框物理像素）。旧格式返回 None。"""
    m = _OUTER_GEOM_RE.match(str(text or '').strip())
    if not m:
        return None
    x, y, w, h = (int(m.group(i)) for i in range(1, 5))
    if w <= 0 or h <= 0:
        return None
    return x, y, w, h


def _log_float(value) -> str:
    try:
        return f'{float(value):.3f}'
    except (TypeError, ValueError):
        return '?'


def _fmt_clock(seconds) -> str:
    try:
        s = max(0.0, float(seconds))
    except (TypeError, ValueError):
        s = 0.0
    minutes = int(s // 60)
    sec = int(s % 60)
    return f'{minutes:02d}:{sec:02d}'


def _format_usage(count: int, size_bytes: int) -> str:
    mb = max(0.0, float(size_bytes or 0)) / (1024.0 * 1024.0)
    return f'{mb:.1f} MB / {int(count or 0)} 条'


def _as_bool(value, default=False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ('1', 'true', 'yes', 'on'):
            return True
        if s in ('0', 'false', 'no', 'off', ''):
            return False
    return bool(default)


def _as_float(value, default: float) -> float:
    try:
        v = float(value)
        if v == v and abs(v) != float('inf'):
            return v
    except (TypeError, ValueError):
        pass
    return float(default)


class _HoverTip:
    """简洁按钮提示：鼠标悬停后显示，不抢焦点、不阻塞点击。"""

    def __init__(self, parent, widget, text, delay=400):
        self._parent = parent
        self._widget = widget
        self._text = text
        self._delay = int(delay)
        self._job = None
        self._tip = None
        widget.bind('<Enter>', self._schedule, add='+')
        widget.bind('<Leave>', self._hide, add='+')
        widget.bind('<ButtonPress>', self._hide, add='+')

    def _cancel(self):
        if self._job is not None:
            try:
                self._widget.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None

    def _schedule(self, _event=None):
        self._cancel()
        try:
            self._job = self._widget.after(self._delay, self._show)
        except tk.TclError:
            self._job = None

    def _show(self):
        self._job = None
        if self._tip is not None:
            return
        tip = None
        try:
            tip = tk.Toplevel(self._parent)
            tip.withdraw()
            tip.overrideredirect(True)
            tip.attributes('-topmost', True)
            tk.Label(
                tip, text=self._text,
                background='#fffbe6', foreground='#222222',
                relief='solid', borderwidth=1,
                padx=7, pady=3,
                font=('Microsoft YaHei UI', 9),
            ).pack()
            tip.update_idletasks()
            px = int(self._widget.winfo_pointerx())
            py = int(self._widget.winfo_pointery())
            x = px + 12
            y = py + 18
            sw = int(self._widget.winfo_screenwidth())
            sh = int(self._widget.winfo_screenheight())
            tw = int(tip.winfo_reqwidth())
            th = int(tip.winfo_reqheight())
            if x + tw > sw - 4:
                x = max(0, sw - tw - 4)
            if y + th > sh - 4:
                y = max(0, py - th - 8)
            tip.geometry(f'{x:+d}{y:+d}')
            tip.deiconify()
            self._tip = tip
        except tk.TclError:
            if tip is not None:
                try:
                    tip.destroy()
                except tk.TclError:
                    pass

    def _hide(self, _event=None):
        self._cancel()
        tip = self._tip
        self._tip = None
        if tip is not None:
            try:
                tip.destroy()
            except tk.TclError:
                pass

    def shutdown(self):
        self._hide()


class WindowAudioPlayer:
    """窗口内独立音频播放器（默认实现）。

    后续主 MPV 联动可以是另一个实现，只要提供：
        play_original(audio_path, video_path, start, end, duration)
        play_recording(audio_path, duration)
        poll() -> 'idle' | 'loading' | 'playing' | 'finished' | 'error'
        stop()
        shutdown()
    以及 kind / error 属性。当前实现只播放 WAV，不碰主播放器。
    """

    def __init__(self, volume: int = 100):
        self.volume = int(volume or 100)
        self.kind = ''
        self.error = ''
        self._engine = None
        self._duration = 0.0
        self._started = False
        self._load_started = 0.0
        self._play_started = 0.0
        self._last_pos = None
        self._last_pos_at = 0.0
        self._log_name = ''
        self._last_log_at = 0.0
        self._finish_logged = False
        self._temp_path = ''

    @property
    def playing(self) -> bool:
        return self._engine is not None

    @property
    def position(self):
        return self._last_pos

    def play_original(self, audio_path, video_path, start, end, duration):
        return self._play(audio_path, duration, 'original')

    def play_recording(self, audio_path, duration):
        return self._play(audio_path, duration, 'recording')

    @staticmethod
    def _remove_temp_file(path):
        if not path:
            return
        try:
            os.unlink(str(path))
        except OSError:
            pass

    def _prepare_recording_playback(self, path):
        """生成带尾垫的临时回放副本；原录音文件保持不变。"""
        fd, temp_path = tempfile.mkstemp(prefix='shadow_rec_play_', suffix='.wav')
        os.close(fd)
        try:
            copy_wav_with_silence(
                path, temp_path, PLAYBACK_TAIL_PAD_SECONDS,
                trim_leading_zeros=True)
        except Exception:
            self._remove_temp_file(temp_path)
            raise
        return temp_path

    def _play(self, path, duration, kind):
        self.stop()
        self.kind = kind
        self.error = ''
        self._log_name = os.path.basename(str(path or ''))
        self._last_log_at = 0.0
        self._finish_logged = False
        if not path or not os.path.isfile(path):
            self.error = '录音/原声文件不存在。'
            return False
        try:
            self._duration = max(0.001, float(duration or 0.0))
        except (TypeError, ValueError):
            self._duration = 0.001
        playback_path = path
        if kind == 'recording':
            try:
                playback_path = self._prepare_recording_playback(path)
                self._temp_path = playback_path
                elog.log(f'[SHADOW][PLAY_PAD] kind=recording '
                         f'file={self._log_name} '
                         f'pad_s={PLAYBACK_TAIL_PAD_SECONDS:.3f}')
            except Exception as exc:
                elog.log(f'[SHADOW][PLAY_PAD_FAIL] kind=recording '
                         f'file={self._log_name} err={exc!r}')
                playback_path = path
        try:
            engine = _MpvEngine(None, self.volume, audio_only=True)
            engine.command('set_property', 'pause', True)
            engine.command('loadfile', str(playback_path), 'replace')
        except Exception as exc:
            self.error = f'无法启动音频播放：{exc}'
            self.kind = ''
            self._remove_temp_file(self._temp_path)
            self._temp_path = ''
            return False
        self._engine = engine
        self._started = False
        self._load_started = time.monotonic()
        self._play_started = 0.0
        self._last_pos = None
        self._last_pos_at = 0.0
        return True

    def poll(self):
        engine = self._engine
        if engine is None:
            return 'idle'
        if not self._started:
            if not engine.alive:
                self.error = '音频播放器已退出。'
                elog.log(f'[SHADOW][AUDIO_ERR] reason=dead_before_start '
                         f'kind={self.kind} file={self._log_name}')
                self._retire()
                return 'error'
            if not engine.file_loaded:
                if time.monotonic() - self._load_started > 5.0:
                    self.error = '音频加载超时。'
                    elog.log(f'[SHADOW][AUDIO_ERR] reason=load_timeout '
                             f'kind={self.kind} file={self._log_name}')
                    self._retire()
                    return 'error'
                return 'loading'
            engine.command('seek', 0, 'absolute+exact')
            engine.command('set_property', 'pause', False)
            self._started = True
            now = time.monotonic()
            self._play_started = now
            self._last_pos = 0.0
            self._last_pos_at = now
            self._last_log_at = now
            self._finish_logged = False
            elog.log(f'[SHADOW][AUDIO_START] kind={self.kind} file={self._log_name} '
                     f'duration={self._duration:.3f} '
                     f'threshold={max(0.0, self._duration - 0.025):.3f}')
            return 'playing'
        if not engine.alive:
            self._log_finish('engine_dead')
            self._retire()
            return 'finished'
        now = time.monotonic()
        pos, _gen = engine.get_position()
        if pos is not None:
            self._last_pos = float(pos)
            self._last_pos_at = now
            if now - self._last_log_at >= 0.25:
                elog.log(f'[SHADOW][AUDIO_POS] kind={self.kind} file={self._log_name} '
                         f'pos={self._last_pos:.3f} duration={self._duration:.3f}')
                self._last_log_at = now
            if self._last_pos >= self._duration - 0.025:
                self._log_finish('threshold')
                self._retire()
                return 'finished'
        elif self._last_pos is not None and now - self._last_pos_at > 0.35:
            # WAV 播完后 mpv 回到 idle，time-pos 会变成 None；
            # 不依赖主播放器的 _once/eof 状态，直接据此结束。
            self._log_finish('eof_timeout')
            self._retire()
            return 'finished'
        if now - self._play_started > self._duration + 2.0:
            self._log_finish('wall_timeout')
            self._retire()
            return 'finished'
        return 'playing'

    def _log_finish(self, reason):
        if self._finish_logged:
            return
        self._finish_logged = True
        pos = self._last_pos
        remaining = None
        if pos is not None:
            try:
                remaining = (self._duration - float(pos)) * 1000.0
            except (TypeError, ValueError):
                remaining = None
        elog.log(f'[SHADOW][AUDIO_END] reason={reason} kind={self.kind} '
                 f'file={self._log_name} final={_log_float(pos)} '
                 f'duration={self._duration:.3f} '
                 f'remaining_ms={_log_float(remaining)}')

    def _retire(self):
        engine, self._engine = self._engine, None
        temp_path, self._temp_path = self._temp_path, ''
        self._started = False
        if engine is None:
            self._remove_temp_file(temp_path)
            return
        try:
            engine.command('set_property', 'pause', True)
        except Exception:
            pass

        def _close():
            try:
                engine.shutdown()
            except Exception:
                pass
            finally:
                self._remove_temp_file(temp_path)

        threading.Thread(target=_close, name='shadowing-audio-close', daemon=True).start()

    def stop(self):
        if self._engine is not None:
            self._log_finish('manual_stop')
        self.kind = ''
        self._retire()

    def shutdown(self):
        self.stop()


class ShadowingDialog:
    """独立影子跟读窗口。"""

    def __init__(self, parent, *, get_sentence, get_pref, set_pref, get_volume,
                 start_row=None, geometry='', on_geometry=None, on_close=None,
                 on_row_selected=None, reference_player_factory=None):
        self._parent = parent
        self._get_sentence = get_sentence
        self._get_pref_cb = get_pref
        self._set_pref_cb = set_pref
        self._get_volume = get_volume
        self._on_geometry = on_geometry
        self._on_close = on_close
        self._on_row_selected = on_row_selected
        self._player_factory = reference_player_factory

        self._closed = False
        self._allow_geom_save = False
        self._geom_job = None
        self._redraw_job = None
        self._record_tick_job = None
        self._audio_poll_job = None
        self._settings_dlg = None
        self._initial_job = None
        self._layout_job = None
        self._layout_ready = False
        self._layout_busy = False
        self._compact = None
        self._shortcut_down = set()
        self._sync_job = None
        self._sync_candidate = None
        self._sync_candidate_since = 0.0
        self._sync_retry_after = 0.0

        self._session_dir = self._new_session_dir()
        self._session_takes = {}
        self._row = -1
        self._count = 0
        self._start = 0.0
        self._end = 0.0
        self._video_path = ''
        self._video_key = ''
        self._sentence_key = ''
        self._range_source = ''

        self._ref_path = ''
        self._ref_peaks = None
        self._ref_duration = 0.0
        self._ref_error = ''
        self._rec_path = ''
        self._rec_peaks = None
        self._current_take = None

        self._recording = False
        self._rec_press_at = 0.0
        self._rec_press_source = ''
        self._rec_first_callback_logged = False
        self._audio_kind = ''
        self._audio_player = None
        self._recorder = ShadowingRecorder()
        self._player_mode = DEFAULT_PLAYER_MODE

        self.win = tk.Toplevel(parent)
        self.win.withdraw()
        self.win.title('影子跟读')
        try:
            from ui.dpi import scale_px
            self.win.minsize(int(scale_px(680)),
                             int(scale_px(MIN_HEIGHT_LOGICAL)))
        except Exception:
            try:
                self.win.minsize(680, MIN_HEIGHT_LOGICAL)
            except tk.TclError:
                pass
        try:
            set_window_icon(self.win)
        except Exception:
            pass
        self.win.protocol('WM_DELETE_WINDOW', self._on_close_request)
        self.win.bind('<Configure>', self._schedule_geometry_save, add='+')
        self.win.bind('<Configure>', self._schedule_layout_mode, add='+')
        self._build_ui()
        self._bind_shortcuts()
        self._show_window(geometry)
        self._redraw_waveforms()
        self._update_buttons()

        # 延迟一下，让窗口先画出来；加载原声是同步的，通常只有很短一次 FFmpeg。
        self._initial_job = self.win.after(
            30, lambda r=start_row: self._initial_load(r))
        try:
            self._sync_job = self.win.after(
                EDITOR_SYNC_POLL_MS, self._sync_editor_range_tick)
        except tk.TclError:
            self._sync_job = None

    # ---------- 偏好 / 路径 / 清理策略 ----------
    def _pref(self, key, default=None):
        try:
            value = self._get_pref_cb(key, default)
            return default if value is None else value
        except Exception:
            return default

    def _set_pref(self, key, value):
        try:
            return bool(self._set_pref_cb(key, value))
        except Exception:
            return False

    def _save_mode(self) -> str:
        mode = str(self._pref(PREF_SAVE_MODE, SAVE_MODE_AUTO) or SAVE_MODE_AUTO)
        return mode if mode in (SAVE_MODE_AUTO, SAVE_MODE_SESSION) else SAVE_MODE_AUTO

    def effective_root(self) -> Path:
        raw = str(self._pref(PREF_DIR, '') or '').strip()
        return Path(raw).expanduser() if raw else default_root()

    def _store(self) -> ShadowingStore:
        return ShadowingStore(self.effective_root())

    def _keep_per_sentence(self):
        value = _as_float(self._pref(PREF_KEEP, 1), 1)
        return max(0, int(value))

    def _cleanup_max_mb(self):
        if not _as_bool(self._pref(PREF_MB_ENABLED, True), True):
            return None
        value = _as_float(self._pref(PREF_MB, DEFAULT_MAX_TOTAL_MB), DEFAULT_MAX_TOTAL_MB)
        return value if value > 0 else None

    def _cleanup_max_days(self):
        if not _as_bool(self._pref(PREF_DAYS_ENABLED, True), True):
            return None
        value = _as_float(self._pref(PREF_DAYS, DEFAULT_MAX_AGE_DAYS), DEFAULT_MAX_AGE_DAYS)
        return value if value > 0 else None

    def _policy(self) -> ShadowingPolicy:
        return ShadowingPolicy(
            keep_per_sentence=self._keep_per_sentence(),
            max_total_mb=self._cleanup_max_mb(),
            max_age_days=self._cleanup_max_days(),
        )

    def _protected_paths(self):
        out = []
        if self._current_take and self._current_take.get('path'):
            out.append(self._current_take['path'])
        return out

    def _new_session_dir(self) -> Path:
        try:
            return app_temp.new_dir('vsa_shadow_')
        except Exception:
            return Path(tempfile.mkdtemp(prefix='vsa_shadow_'))

    # ---------- 窗口 ----------
    def _build_ui(self):
        # 展开：波形/状态区域 + 底部工具栏；收起：只保留工具栏。
        outer = ttk.Frame(self.win, padding=(10, 6, 10, 6))
        outer.pack(fill=tk.BOTH, expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)
        outer.rowconfigure(1, weight=0)
        self._outer = outer

        self.detail = ttk.Frame(outer)
        self.detail.grid(row=0, column=0, sticky='nsew')
        self.detail.columnconfigure(0, weight=1)
        self.detail.rowconfigure(0, weight=1)
        self.detail.rowconfigure(1, weight=1)

        self.ref_canvas = self._wave_row(self.detail, 0, '原声波形')
        self.rec_canvas = self._wave_row(self.detail, 1, '录音波形')
        self.status_var = tk.StringVar(value='状态：等待操作')
        self.status_label = ttk.Label(
            self.detail, textvariable=self.status_var,
            foreground='#34506b', anchor='w')
        self.status_label.grid(row=2, column=0, sticky='ew', pady=(6, 0))

        controls = ttk.Frame(outer)
        controls.grid(row=1, column=0, sticky='ew', pady=(6, 0))
        self._toolbar = controls
        for c in range(6):
            controls.columnconfigure(c, weight=1)
        self.btn_prev = ttk.Button(
            controls, text='上一句', command=self._prev_row)
        self.btn_next = ttk.Button(
            controls, text='下一句', command=self._next_row)
        self.btn_original = ttk.Button(
            controls, text='听原声', command=self._toggle_original)
        self.btn_record = ttk.Button(
            controls, text='录音', command=self._toggle_record)
        self.btn_recording = ttk.Button(
            controls, text='听录音', command=self._toggle_recording)
        self.btn_settings = ttk.Button(
            controls, text='设置', command=self.open_settings)
        buttons = (self.btn_prev, self.btn_next, self.btn_original,
                   self.btn_record, self.btn_recording, self.btn_settings)
        for col, button in enumerate(buttons):
            button.grid(row=0, column=col, sticky='ew',
                        padx=(0 if col == 0 else 3,
                              0 if col == len(buttons) - 1 else 3),
                        pady=2)
        self._tips = [
            _HoverTip(self.win, self.btn_prev, '快捷键 (←)'),
            _HoverTip(self.win, self.btn_next, '快捷键 (→)'),
            _HoverTip(self.win, self.btn_original, '快捷键 (Space)'),
            _HoverTip(self.win, self.btn_record, '快捷键 (R)'),
            _HoverTip(self.win, self.btn_recording, '快捷键 (P)'),
        ]

    def _wave_row(self, outer, row_idx, label_text):
        row = ttk.Frame(outer)
        row.grid(row=row_idx, column=0, sticky='nsew', pady=(6, 0))
        row.columnconfigure(1, weight=1)
        row.rowconfigure(0, weight=1)
        ttk.Label(row, text=label_text, width=8, anchor='nw').grid(
            row=0, column=0, sticky='nw', padx=(0, 8))
        canvas = tk.Canvas(
            row,
            height=84,
            bg='#f7f9fc',
            highlightthickness=1,
            highlightbackground='#c8d3e0',
            borderwidth=0,
        )
        canvas.grid(row=0, column=1, sticky='nsew')
        canvas.bind('<Configure>', self._schedule_redraw, add='+')
        return canvas

    def _show_window(self, geometry=''):
        parent = self._parent
        # 旧格式（逻辑像素）仍走原来的安全缩放/居中逻辑；新格式保存
        # Win32 真实外框，显示后按外层矩形精确恢复，避免 1–2px 缩放取整误差。
        outer_target = _parse_outer_geometry(geometry)
        target = _clamp_geometry(parent, geometry, 840, 420,
                                 min_w=680, min_h=MIN_HEIGHT_LOGICAL)
        if outer_target is not None:
            ox, oy, ow, oh = outer_target
            self.win.geometry(f'{ow}x{oh}{ox:+d}{oy:+d}')
        else:
            self.win.geometry(target)
        alpha_hidden = False
        try:
            self.win.attributes('-alpha', 0.0)
            alpha_hidden = True
        except tk.TclError:
            pass
        topmost = _as_bool(self._pref(PREF_TOPMOST, True), True)
        try:
            self.win.attributes('-topmost', bool(topmost))
        except tk.TclError:
            pass
        self.win.update_idletasks()
        self.win.deiconify()
        self.win.update_idletasks()
        if outer_target is not None:
            try:
                set_outer_rect(self.win, *outer_target)
            except Exception:
                self.win.geometry(target)
        else:
            self.win.geometry(target)
        self.win.update_idletasks()
        self._layout_ready = True
        self._update_compact_mode(force=True)
        self.win.update_idletasks()
        if alpha_hidden:
            try:
                self.win.attributes('-alpha', 1.0)
            except tk.TclError:
                pass
        try:
            set_window_icon(self.win)
        except Exception:
            pass
        self._allow_geom_save = True
        self._disable_ime_for_window()
        try:
            self.btn_original.focus_set()
        except tk.TclError:
            pass

    def _disable_ime_for_window(self):
        """跟读窗口没有文字输入，禁用它自身的 IME，避免中文输入法吞掉 R/P 等单键。

        只作用于当前窗口及其子窗口；设置窗口是后续新建的 Toplevel，不受影响。
        """
        try:
            import ctypes
            user32 = ctypes.windll.user32
            imm32 = ctypes.windll.imm32
            hwnd = int(self.win.winfo_id())
            parent = int(user32.GetParent(hwnd) or 0)
            imm32.ImmAssociateContextEx(parent or hwnd, 0, 1)   # IACE_CHILDREN
        except Exception:
            pass

    # ---------- 展开 / 收起 ----------
    def _compact_threshold_px(self):
        try:
            from ui.dpi import scale_px
            return int(scale_px(COMPACT_BELOW_LOGICAL))
        except Exception:
            return int(COMPACT_BELOW_LOGICAL)

    def _apply_compact_layout(self, compact):
        compact = bool(compact)
        if self._compact == compact:
            return
        self._layout_busy = True
        try:
            self._compact = compact
            if compact:
                self.detail.grid_remove()
                self._outer.rowconfigure(0, weight=0)
            else:
                self.detail.grid()
                self._outer.rowconfigure(0, weight=1)
            self._redraw_waveforms()
        except tk.TclError:
            pass
        finally:
            self._layout_busy = False

    def _update_compact_mode(self, force=False):
        if self._closed or not self._layout_ready:
            return
        try:
            # 最大化时 Windows 返回 'zoomed'，也必须正常展开波形；
            # 只有最小化/隐藏时窗口高度不可信。
            if str(self.win.state()) in ('withdrawn', 'iconic'):
                return
            height = int(self.win.winfo_height())
        except (tk.TclError, ValueError):
            return
        if height <= 1:
            return
        compact = height < self._compact_threshold_px()
        if force or compact != bool(self._compact):
            self._apply_compact_layout(compact)

    def _schedule_layout_mode(self, event=None):
        if self._closed or not self._layout_ready or self._layout_busy:
            return
        if event is not None and getattr(event, 'widget', None) is not self.win:
            return
        if self._layout_job is not None:
            try:
                self.win.after_cancel(self._layout_job)
            except tk.TclError:
                pass
        self._layout_job = self.win.after(50, self._on_layout_check)

    def _on_layout_check(self):
        self._layout_job = None
        self._update_compact_mode()

    def _schedule_geometry_save(self, event=None):
        if self._closed or not self._allow_geom_save or self._on_geometry is None:
            return
        if event is not None and getattr(event, 'widget', None) is not self.win:
            return
        if self._geom_job is not None:
            try:
                self.win.after_cancel(self._geom_job)
            except tk.TclError:
                pass
        try:
            self._geom_job = self.win.after(350, self._save_geometry)
        except tk.TclError:
            self._geom_job = None

    def _save_geometry(self):
        self._geom_job = None
        if self._closed or not self._allow_geom_save or self._on_geometry is None:
            return
        try:
            if not self.win.winfo_exists():
                return
            if str(self.win.state()) != 'normal':
                return
            self.win.update_idletasks()
            # 与 AI 校对/翻译窗口一致：保存真实外框物理像素，不经过逻辑像素取整。
            pos_x, pos_y, w, h = outer_rect(self.win)
            if w <= 0 or h <= 0:
                return
            self._on_geometry(f'outer:{pos_x},{pos_y},{w},{h}')
        except (tk.TclError, OSError, TypeError, ValueError):
            pass

    # ---------- 快捷键（仅本窗口有焦点时生效） ----------
    def _bind_shortcuts(self):
        """绑定窗口内快捷键；同时绑到所有子控件，避免按钮默认键抢先响应。

        Windows 上按住键只会重复 KeyPress，不重复 KeyRelease；用 _shortcut_down
        记录按下状态，按住时只动作一次。
        """
        self._shortcut_down = set()

        def bind_tree(widget):
            widget.bind('<KeyPress>', self._on_shortcut_press, add='+')
            widget.bind('<KeyRelease>', self._on_shortcut_release, add='+')
            widget.bind('<FocusOut>', self._on_shortcut_focus_out, add='+')
            for child in widget.winfo_children():
                bind_tree(child)

        bind_tree(self.win)

    def _shortcut_key(self, event):
        if self._closed:
            return ''
        try:
            state = int(getattr(event, 'state', 0) or 0)
        except (TypeError, ValueError):
            state = 0
        # Tk/Windows 对普通按键也可能带 0x8，不能把它当 Alt；Ctrl 用 state，
        # Alt 用 Win32 物理状态判断。
        if state & 0x4:
            return ''
        if self._alt_down():
            return ''
        key = str(getattr(event, 'keysym', '') or '').lower()
        return key if key in ('space', 'r', 'p', 'left', 'right') else ''

    def _alt_down(self):
        try:
            import ctypes
            return bool(ctypes.windll.user32.GetAsyncKeyState(0x12) & 0x8000)
        except Exception:
            return False

    def _on_shortcut_press(self, event):
        key = self._shortcut_key(event)
        if not key:
            return None
        if key in self._shortcut_down:
            return 'break'
        self._shortcut_down.add(key)
        try:
            if key == 'space':
                self._toggle_original()
            elif key == 'r':
                self._toggle_record('hotkey')
            elif key == 'p':
                self._toggle_recording()
            elif key == 'left':
                self._prev_row()
            elif key == 'right':
                self._next_row()
        except Exception as exc:
            elog.log(f'[影子跟读] 快捷键执行失败 key={key}: {exc!r}')
        # 拦截按钮的 Space/方向键类绑定，防止同一次按键触发两个动作。
        return 'break'

    def _on_shortcut_release(self, event):
        # 释放时不再检查修饰键：按下后若又按了 Ctrl/Shift，仍能正确清掉按压状态。
        key = str(getattr(event, 'keysym', '') or '').lower()
        if key not in ('space', 'r', 'p', 'left', 'right'):
            return None
        self._shortcut_down.discard(key)
        return 'break'

    def _on_shortcut_focus_out(self, _event=None):
        # 按住键时切走焦点，KeyRelease 可能不再送到本窗口；清掉按压状态。
        if self._shortcut_down:
            self._shortcut_down.clear()

    # ---------- 状态 / 按钮 ----------
    def _set_status(self, text: str):
        if self._closed:
            return
        try:
            self.status_var.set(f'状态：{text}')
        except tk.TclError:
            pass

    def _set_button(self, button, text, enabled):
        if self._closed:
            return
        try:
            button.configure(text=text, state=tk.NORMAL if enabled else tk.DISABLED)
        except tk.TclError:
            pass

    def _update_buttons(self):
        if self._closed:
            return
        ref_ready = bool(self._ref_path and self._ref_peaks is not None)
        has_rec = bool(self._current_take and self._current_take.get('path')
                       and os.path.isfile(str(self._current_take.get('path'))))
        recording = bool(self._recording)
        playing = bool(
            self._audio_player is not None
            and getattr(self._audio_player, 'playing', True))
        kind = self._audio_kind

        self._set_button(
            self.btn_original,
            '停止原声' if playing and kind == 'original' else '听原声',
            ref_ready and not recording,
        )
        self._set_button(
            self.btn_record,
            '停止录音' if recording else '录音',
            ref_ready,
        )
        self._set_button(
            self.btn_recording,
            '停止回放' if playing and kind == 'recording' else '听录音',
            has_rec and not recording,
        )
        self._set_button(self.btn_settings, '设置', not recording)
        self._set_button(
            self.btn_prev, '上一句',
            (not recording) and self._row > 0,
        )
        self._set_button(
            self.btn_next, '下一句',
            (not recording) and self._row >= 0 and self._row + 1 < self._count,
        )

    def _update_title(self):
        if self._row < 0 or self._count <= 0:
            text = '影子跟读'
        else:
            text = f'影子跟读 - 第 {self._row + 1} 句 / 共 {self._count} 句'
        try:
            self.win.title(text)
        except tk.TclError:
            pass

    # ---------- 波形 ----------
    def _schedule_redraw(self, _event=None):
        if self._closed:
            return
        if self._redraw_job is not None:
            try:
                self.win.after_cancel(self._redraw_job)
            except tk.TclError:
                pass
        try:
            self._redraw_job = self.win.after(80, self._redraw_waveforms)
        except tk.TclError:
            self._redraw_job = None

    def _redraw_waveforms(self):
        self._redraw_job = None
        if self._closed:
            return
        total = max(
            float(self._ref_duration or 0.0),
            float(self._rec_peaks.duration) if self._rec_peaks is not None else 0.0,
            0.001,
        )
        self._draw_peaks(self.ref_canvas, self._ref_peaks, '#2d7ff9', total)
        self._draw_peaks(self.rec_canvas, self._rec_peaks, '#f08a24', total)
        self._update_playhead()

    def _clear_playhead(self):
        for canvas in (self.ref_canvas, self.rec_canvas):
            try:
                canvas.delete('playhead')
            except tk.TclError:
                pass

    def _update_playhead(self):
        """方案 A：直接使用当前音频轮询位置，在正在播放的波形上画一条竖线。"""
        if self._closed:
            return
        player = self._audio_player
        if player is None:
            self._clear_playhead()
            return
        kind = str(getattr(player, 'kind', '') or self._audio_kind or '')
        if kind not in ('original', 'recording'):
            self._clear_playhead()
            return
        pos = getattr(player, 'position', None)
        if pos is None:
            self._clear_playhead()
            return
        try:
            pos = float(pos)
        except (TypeError, ValueError):
            self._clear_playhead()
            return
        canvas = self.ref_canvas if kind == 'original' else self.rec_canvas
        other = self.rec_canvas if kind == 'original' else self.ref_canvas
        try:
            other.delete('playhead')
            total = max(
                float(self._ref_duration or 0.0),
                float(self._rec_peaks.duration) if self._rec_peaks is not None else 0.0,
                0.001,
            )
            clip = float(self._ref_duration if kind == 'original' else
                         (self._rec_peaks.duration if self._rec_peaks is not None else 0.0))
            if clip <= 0:
                self._clear_playhead()
                return
            pos = max(0.0, min(float(pos), clip))
            w = max(1, int(canvas.winfo_width()))
            h = max(1, int(canvas.winfo_height()))
            x = int(round(pos / total * max(1, w - 1)))
            items = canvas.find_withtag('playhead')
            if items:
                canvas.coords(items[0], x, 0, x, h)
                canvas.tag_raise(items[0])
            else:
                item = canvas.create_line(
                    x, 0, x, h, fill='#e5484d', width=2, tags=('playhead',))
                canvas.tag_raise(item)
        except tk.TclError:
            pass

    def _draw_peaks(self, canvas, peaks, color, total_duration=None):
        try:
            canvas.delete('all')
            w = max(1, int(canvas.winfo_width()))
            h = max(1, int(canvas.winfo_height()))
            mid = h / 2.0
            canvas.create_line(0, mid, w, mid, fill='#cbd5e1')
            if peaks is None or len(peaks.mins) <= 0:
                return
            mins, maxs = peaks.mins, peaks.maxs
            n = int(len(mins))
            clip_duration = max(0.001, float(peaks.duration or 0.0))
            total = max(clip_duration, float(total_duration or clip_duration))
            half = max(1.0, h / 2.0 - 5.0)
            # 上下两条波形使用同一时间比例：较短的一条按实际长度停在
            # 左侧，不会为了铺满画布被拉长，方便比较时长和节奏。
            for x in range(w):
                t0 = x * total / max(1, w)
                if t0 >= clip_duration:
                    break
                t1 = (x + 1) * total / max(1, w)
                i0 = int(t0 / clip_duration * n)
                i1 = int(t1 / clip_duration * n)
                if i1 <= i0:
                    i1 = min(n, i0 + 1)
                if i0 >= n:
                    break
                mn = float(mins[i0:i1].min())
                mx = float(maxs[i0:i1].max())
                y_top = mid - max(0.0, mx) * half
                y_bottom = mid - min(0.0, mn) * half
                if y_bottom - y_top < 1.0:
                    y_top = mid - 0.5
                    y_bottom = mid + 0.5
                canvas.create_line(x, y_top, x, y_bottom, fill=color)
        except (tk.TclError, ValueError, TypeError):
            pass

        # 包络固定 1600 个桶，足够覆盖窗口宽度；窗口拉伸时重绘即可。

    # ---------- 带时间信息的目标 ----------
    def _load_existing_take(self):
        self._rec_peaks = None
        self._rec_path = ''
        self._current_take = None
        if not (self._video_key and self._sentence_key):
            return
        cache = self._session_takes.get((self._video_key, self._sentence_key))
        if cache and os.path.isfile(str(cache.get('path') or '')):
            self._apply_recording_info(cache)
            return
        if self._save_mode() != SAVE_MODE_AUTO:
            return
        try:
            store = self._store()
            take = store.latest_take(self._video_key, self._sentence_key)
            if take is None:
                return
            path = store.audio_path(take)
            if path is None or not path.is_file():
                return
            peaks = read_wav_peaks(str(path), trim_leading_zeros=True)
            self._rec_peaks = peaks
            self._rec_path = str(path)
            self._current_take = {
                'path': str(path),
                'duration': peaks.duration or take.duration,
                'sample_rate': peaks.sample_rate,
                'favorite': bool(take.favorite),
                'take_id': take.take_id,
                'stored': True,
                'player_mode': take.player_mode,
            }
        except Exception as exc:
            elog.log(f'[影子跟读] 读取上次录音失败: {exc!r}')

    def _apply_recording_info(self, info):
        try:
            peaks = read_wav_peaks(str(info['path']), trim_leading_zeros=True)
        except Exception as exc:
            elog.log(f'[影子跟读] 读取当前会话录音失败: {exc!r}')
            return
        self._rec_peaks = peaks
        self._rec_path = str(info['path'])
        self._current_take = dict(info)
        self._current_take['duration'] = (
            peaks.duration or self._current_take.get('duration'))
        self._current_take['sample_rate'] = (
            self._current_take.get('sample_rate') or peaks.sample_rate)

    # ---------- 句子加载 ----------
    def _initial_load(self, row=None):
        self._initial_job = None
        if self._closed:
            return
        self.load_row(row)
        self._startup_cleanup()

    def load_row(self, row=None, notify_editor=True):
        if self._closed:
            return False
        if self._recording:
            self._set_status('正在录音，请先停止录音')
            return False
        self._sync_candidate = None
        self._sync_candidate_since = 0.0
        self._stop_audio()
        try:
            data = self._get_sentence(row)
        except Exception as exc:
            elog.log(f'[影子跟读] 读取当前句失败: {exc!r}')
            data = None
        if not data:
            elog.log(f'[SHADOW][LOAD] no-data row={row!r}')
            self._row = -1
            self._count = 0
            self._ref_peaks = None
            self._ref_path = ''
            self._ref_error = '没有可跟读的字幕行'
            self._rec_peaks = None
            self._current_take = None
            self._update_title()
            self._set_status('没有可跟读的字幕行')
            self._redraw_waveforms()
            self._update_buttons()
            return False
        try:
            row_no = int(data.get('row', -1))
            count = int(data.get('count', 0))
            start = float(data.get('start', 0.0))
            end = float(data.get('end', 0.0))
            video_path = str(data.get('video_path') or '')
        except (TypeError, ValueError):
            self._set_status('当前字幕时间信息无效')
            return False
        if not (0 <= row_no and video_path and os.path.isfile(video_path)) or end <= start:
            self._set_status('当前字幕缺少有效的视频或时间范围')
            return False

        self._row = row_no
        self._count = count
        self._start = start
        self._end = end
        self._video_path = video_path
        self._video_key = video_key_for(video_path)
        self._sentence_key = sentence_key_for(row_no, start, end)
        self._range_source = str(data.get('range_source') or '')
        try:
            _load_msg = (
                f'[SHADOW][LOAD] row={row_no + 1} count={count} '
                f'a={start:.3f} b={end:.3f} dur_ms={int(round((end - start) * 1000))} '
                f'source={self._range_source or "?"} '
                f'committed_a={_log_float(data.get("committed_start"))} '
                f'committed_b={_log_float(data.get("committed_end"))}')
            elog.log(_load_msg)
        except Exception:
            pass
        self._update_title()
        if notify_editor:
            self._notify_row_selected(row_no)

        old_ref = self._ref_path
        self._ref_path = ''
        self._ref_peaks = None
        self._ref_duration = 0.0
        self._ref_error = ''
        self._rec_peaks = None
        self._rec_path = ''
        self._current_take = None
        self._audio_kind = ''
        if old_ref:
            try:
                if os.path.isfile(old_ref):
                    os.remove(old_ref)
            except OSError:
                pass
        self._redraw_waveforms()
        self._set_status('正在加载当前句原声…')
        # 这里不要刷新按钮：新句原声刚清空，如果先把“听原声/录音/听录音”
        # 禁用，FFmpeg 同步加载结束又会恢复，切换句子时会看到“禁用→启用”一闪。
        # 加载期间主线程被占用，无法点击；等新句就绪后统一刷新即可。
        try:
            self.win.update_idletasks()
        except tk.TclError:
            pass
        pad_added = 0.0
        try:
            out = Path(self._session_dir) / (
                f'ref_{row_no + 1:05d}_{int(round(start * 1000)):010d}_'
                f'{int(round(end * 1000)):010d}.wav')
            extract_reference_wav(video_path, start, end, str(out))
            peaks = read_wav_peaks(str(out))
            if peaks.duration <= 0:
                raise ShadowingAudioError('提取到的原声为空。')
            try:
                # 波形和 A-B 长度仍按真实片段；尾垫只给回放位置时钟用。
                pad_added = append_wav_silence(str(out))
            except Exception as exc:
                elog.log(f'[SHADOW][REF] pad-fail file={out.name} err={exc!r}')
        except Exception as exc:
            self._ref_error = str(exc)
            self._ref_peaks = None
            self._ref_path = ''
            elog.log(f'[SHADOW][REF_FAIL] row={row_no + 1} a={start:.3f} '
                     f'b={end:.3f} err={exc!r}')
            self._set_status(f'无法加载当前句原声：{exc}')
            self._redraw_waveforms()
            self._update_buttons()
            return False

        elog.log(
            f'[SHADOW][REF] row={row_no + 1} a={start:.3f} b={end:.3f} '
            f'raw_ms={int(round(peaks.duration * 1000))} '
            f'pad_ms={int(round(pad_added * 1000))} '
            f'file_ms={int(round((peaks.duration + pad_added) * 1000))} '
            f'file={out.name} source={self._range_source or "?"}')
        self._ref_path = str(out)
        self._ref_peaks = peaks
        self._ref_duration = peaks.duration or (end - start)
        self._load_existing_take()
        self._redraw_waveforms()
        self._set_status('等待操作')
        self._update_buttons()
        return True

    def _notify_row_selected(self, row_no):
        """让编辑器按普通选中行的方式切换；主 MPV 会按编辑器原有逻辑跳画面。"""
        callback = self._on_row_selected
        if callback is None:
            return
        try:
            callback(int(row_no))
            # 让编辑器处理 <<TreeviewSelect>>，再继续同步加载参考音。
            self.win.update_idletasks()
        except Exception as exc:
            elog.log(f'[影子跟读] 同步编辑器选中行失败: {exc!r}')

    # ---------- 编辑器时间轴自动刷新 ----------
    def _fetch_current_sentence(self):
        if self._closed or self._row < 0:
            return None
        try:
            data = self._get_sentence(self._row)
        except Exception:
            return None
        if not data:
            return None
        try:
            if int(data.get('row', self._row)) != self._row:
                return None
            start = float(data.get('start'))
            end = float(data.get('end'))
        except (TypeError, ValueError):
            return None
        if end <= start:
            return None
        return data

    def _range_key(self, data):
        try:
            return (round(float(data.get('start')), 6),
                    round(float(data.get('end')), 6),
                    str(data.get('video_path') or ''))
        except (TypeError, ValueError):
            return None

    def _cached_range_key(self):
        return (round(float(self._start), 6),
                round(float(self._end), 6),
                str(self._video_path or ''))

    def _range_is_changed(self, data):
        key = self._range_key(data)
        return key is not None and key != self._cached_range_key()

    def _refresh_if_range_changed(self, reason):
        if self._closed or self._row < 0 or self._recording:
            return False
        data = self._fetch_current_sentence()
        if data is None or not self._range_is_changed(data):
            return False
        elog.log(
            f'[SHADOW][AUTO] trigger={reason} row={self._row + 1} '
            f'old_a={self._start:.3f} old_b={self._end:.3f} '
            f'new_a={float(data["start"]):.3f} new_b={float(data["end"]):.3f} '
            f'new_src={data.get("range_source") or "?"}')
        ok = self.load_row(self._row, notify_editor=False)
        if not ok:
            self._sync_retry_after = time.monotonic() + 2.0
            self._sync_candidate = None
        return ok

    def _sync_editor_range_tick(self):
        self._sync_job = None
        if self._closed:
            return
        try:
            now = time.monotonic()
            idle = (not self._recording and self._audio_player is None)
            if idle and self._row >= 0 and now >= self._sync_retry_after:
                data = self._fetch_current_sentence()
                if data is not None and self._range_is_changed(data):
                    key = self._range_key(data)
                    if self._sync_candidate == key:
                        if now - self._sync_candidate_since >= EDITOR_SYNC_SETTLE_SECONDS:
                            self._sync_candidate = None
                            elog.log(
                                f'[SHADOW][AUTO] trigger=poll row={self._row + 1} '
                                f'old_a={self._start:.3f} old_b={self._end:.3f} '
                                f'new_a={float(data["start"]):.3f} '
                                f'new_b={float(data["end"]):.3f}')
                            if not self.load_row(self._row, notify_editor=False):
                                self._sync_retry_after = time.monotonic() + 2.0
                    else:
                        self._sync_candidate = key
                        self._sync_candidate_since = now
                else:
                    self._sync_candidate = None
            else:
                self._sync_candidate = None
        except Exception as exc:
            elog.log(f'[SHADOW][AUTO] poll failed: {exc!r}')
        finally:
            if not self._closed:
                try:
                    self._sync_job = self.win.after(
                        EDITOR_SYNC_POLL_MS, self._sync_editor_range_tick)
                except tk.TclError:
                    self._sync_job = None

    # ---------- 清理 ----------
    def _startup_cleanup(self):
        if self._closed:
            return
        try:
            protected = self._protected_paths()
            stats = self._store().cleanup(self._policy(), protected_paths=protected)
            if stats.deleted:
                elog.log(f'[影子跟读] 启动清理: deleted={stats.deleted} '
                         f'freed={stats.freed_bytes}')
        except Exception as exc:
            elog.log(f'[影子跟读] 启动清理失败: {exc!r}')
        self._refresh_settings_usage()

    def cleanup_now(self):
        if self._closed:
            return None
        try:
            stats = self._store().cleanup(
                self._policy(), protected_paths=self._protected_paths())
        except Exception as exc:
            elog.log(f'[影子跟读] 清理失败: {exc!r}')
            self._set_status(f'清理失败：{exc}')
            return None
        if stats.deleted:
            self._set_status(f'已清理 {stats.deleted} 条旧录音')
        else:
            self._set_status('没有可清理的旧录音')
        self._refresh_settings_usage()
        return stats

    def _refresh_settings_usage(self):
        dlg = self._settings_dlg
        if dlg is not None:
            try:
                if dlg.win.winfo_exists():
                    dlg.refresh_usage()
            except tk.TclError:
                pass

    def usage_text(self) -> str:
        try:
            count, size = self._store().usage()
            return _format_usage(count, size)
        except Exception:
            return _format_usage(0, 0)

    # ---------- 原声 / 录音回放 ----------
    def _new_player(self):
        factory = self._player_factory
        if factory is not None:
            try:
                return factory()
            except Exception as exc:
                elog.log(f'[影子跟读] 自定义参考播放器创建失败: {exc!r}')
                # 回退到独立窗口播放器；不代表会碰主播放器。
        try:
            volume = int(self._get_volume() or 100)
        except Exception:
            volume = 100
        return WindowAudioPlayer(volume)

    def _stop_audio(self):
        if self._audio_poll_job is not None:
            try:
                self.win.after_cancel(self._audio_poll_job)
            except tk.TclError:
                pass
            self._audio_poll_job = None
        self._clear_playhead()
        player = self._audio_player
        self._audio_player = None
        self._audio_kind = ''
        if player is not None:
            try:
                player.stop()
            except Exception:
                pass
        if not self._closed:
            self._update_buttons()

    def _log_audio_request(self, kind):
        try:
            if kind != 'original':
                elog.log(
                    f'[SHADOW][PLAY_REQ] kind={kind} row={self._row + 1} '
                    f'file={os.path.basename(self._rec_path or "")} '
                    f'dur={_log_float((self._current_take or {}).get("duration"))}')
                return
            current = None
            try:
                current = self._get_sentence(self._row)
            except Exception as exc:
                elog.log(f'[SHADOW][CHECK] row={self._row + 1} '
                         f'current_error={exc!r}')
            cached = (
                f'[SHADOW][CHECK] row={self._row + 1} '
                f'cached_a={_log_float(self._start)} '
                f'cached_b={_log_float(self._end)} '
                f'cached_src={self._range_source or "?"} '
                f'ref_file={os.path.basename(self._ref_path or "")}')
            if current:
                try:
                    cur_a = float(current.get('start'))
                    cur_b = float(current.get('end'))
                    stale = (
                        abs(cur_a - self._start) > 0.0005
                        or abs(cur_b - self._end) > 0.0005
                        or str(current.get('video_path') or '') != self._video_path
                    )
                    elog.log(
                        cached
                        + f' current_a={cur_a:.3f} current_b={cur_b:.3f}'
                        + f' current_src={current.get("range_source") or "?"}'
                        + f' committed_a={_log_float(current.get("committed_start"))}'
                        + f' committed_b={_log_float(current.get("committed_end"))}'
                        + f' stale={bool(stale)}'
                        + f' delta_b_ms={(cur_b - self._end) * 1000.0:.1f}')
                except (TypeError, ValueError):
                    elog.log(cached + ' current_range=?')
            else:
                elog.log(cached + ' current=null')
        except Exception as exc:
            elog.log(f'[SHADOW][CHECK] failed: {exc!r}')

    def _start_audio(self, kind, start_player):
        self._log_audio_request(kind)
        self._stop_audio()
        player = self._new_player()
        try:
            ok = bool(start_player(player))
        except Exception as exc:
            elog.log(f'[影子跟读] 播放失败: {exc!r}')
            self._set_status(f'播放失败：{exc}')
            try:
                player.shutdown()
            except Exception:
                pass
            self._update_buttons()
            return False
        if not ok:
            err = str(getattr(player, 'error', '') or '无法播放音频。')
            self._set_status(f'播放失败：{err}')
            try:
                player.shutdown()
            except Exception:
                pass
            self._update_buttons()
            return False
        self._audio_player = player
        self._audio_kind = kind
        self._set_status('正在播放原声…' if kind == 'original' else '正在播放我的录音…')
        self._update_buttons()
        self._schedule_audio_poll()
        return True

    def _toggle_original(self):
        if self._closed or self._recording:
            return
        if self._audio_player is not None and self._audio_kind == 'original':
            self._stop_audio()
            self._set_status('等待操作')
            return
        self._refresh_if_range_changed('play_original')
        if not self._ref_path or self._ref_peaks is None:
            self._set_status('当前句原声尚未加载完成')
            return
        self._start_audio('original', lambda p: p.play_original(
            self._ref_path, self._video_path, self._start, self._end,
            self._ref_duration))

    def _toggle_recording(self):
        if self._closed or self._recording:
            return
        if self._audio_player is not None and self._audio_kind == 'recording':
            self._stop_audio()
            self._set_status('等待操作')
            return
        self._refresh_if_range_changed('play_recording')
        if not self._current_take or not self._current_take.get('path'):
            self._set_status('还没有可播放的录音')
            return
        self._start_audio('recording', lambda p: p.play_recording(
            self._current_take['path'], self._current_take.get('duration', 0.0)))

    def _schedule_audio_poll(self):
        if self._closed:
            return
        try:
            self._audio_poll_job = self.win.after(60, self._poll_audio)
        except tk.TclError:
            self._audio_poll_job = None

    def _poll_audio(self):
        self._audio_poll_job = None
        if self._closed:
            return
        player = self._audio_player
        if player is None:
            return
        try:
            state = player.poll()
        except Exception as exc:
            elog.log(f'[影子跟读] 轮询播放失败: {exc!r}')
            state = 'error'
        if state in ('loading', 'playing'):
            if state == 'playing':
                self._update_playhead()
            else:
                self._clear_playhead()
            self._schedule_audio_poll()
            return
        kind = self._audio_kind
        if state == 'error':
            err = str(getattr(player, 'error', '') or '音频播放失败。')
            self._stop_audio()
            self._set_status(f'播放失败：{err}')
            return
        self._stop_audio()
        self._set_status('原声播放完成' if kind == 'original' else '录音播放完成')

    # ---------- 录音 ----------
    def _toggle_record(self, source='button'):
        if self._closed:
            return
        if self._recording:
            elog.log(f'[REC][PRESS] source={source} action=stop')
            self._stop_recording()
            return
        press_at = time.monotonic()
        self._rec_press_at = press_at
        self._rec_press_source = str(source)
        self._rec_first_callback_logged = False
        try:
            focus = self.win.focus_get()
            focus_name = focus.winfo_class() if focus is not None else 'none'
        except Exception:
            focus_name = '?'
        elog.log(f'[REC][PRESS] source={source} row={self._row + 1} '
                 f'focus={focus_name}')
        refresh_started = time.monotonic()
        self._refresh_if_range_changed('record')
        elog.log(f'[REC][RANGE] row={self._row + 1} '
                 f'ms={(time.monotonic() - refresh_started) * 1000.0:.1f}')
        self._start_recording()

    def _start_recording(self):
        if self._closed or self._recording:
            return
        if not self._ref_path or self._ref_peaks is None:
            self._set_status('当前句原声尚未加载完成')
            return
        if not self._rec_press_at:
            self._rec_press_at = time.monotonic()
        stop_started = time.monotonic()
        self._stop_audio()
        stop_audio_ms = (time.monotonic() - stop_started) * 1000.0
        device_started = time.monotonic()
        try:
            self._recorder.start()
        except Exception as exc:
            elog.log(f'[影子跟读] 录音启动失败: {exc!r}')
            elog.log(f'[REC][FAIL] row={self._row + 1} '
                     f'stop_audio_ms={stop_audio_ms:.1f} '
                     f'device_ms={(time.monotonic() - device_started) * 1000.0:.1f} '
                     f'total_ms={(time.monotonic() - self._rec_press_at) * 1000.0:.1f}')
            self._set_status(f'录音失败：{exc}')
            try:
                messagebox.showerror('影子跟读', f'无法开始录音：\n{exc}', parent=self.win)
            except tk.TclError:
                pass
            self._update_buttons()
            return
        device_ms = (time.monotonic() - device_started) * 1000.0
        total_ms = (time.monotonic() - self._rec_press_at) * 1000.0
        elog.log(f'[REC][START] row={self._row + 1} '
                 f'stop_audio_ms={stop_audio_ms:.1f} '
                 f'device_ms={device_ms:.1f} total_ms={total_ms:.1f}')
        self._recording = True
        self._rec_first_callback_logged = False
        self._set_status('● 录音中')
        self._update_buttons()
        self._schedule_record_tick()

    def _schedule_record_tick(self):
        if self._closed:
            return
        try:
            self._record_tick_job = self.win.after(50, self._record_tick)
        except tk.TclError:
            self._record_tick_job = None

    def _record_tick(self):
        self._record_tick_job = None
        if self._closed or not self._recording:
            return
        self._log_rec_first_callback()
        elapsed = self._recorder.elapsed()
        self._set_status(f'● 录音中 {_fmt_clock(elapsed)}')
        self._schedule_record_tick()

    def _log_rec_first_callback(self):
        if getattr(self, '_rec_first_callback_logged', False):
            return
        try:
            callback_at = float(self._recorder.first_callback_at)
        except Exception:
            return
        if not callback_at:
            return
        self._rec_first_callback_logged = True
        base = self._rec_press_at or callback_at
        elog.log(f'[REC][FIRST] row={self._row + 1} '
                 f'ms={(callback_at - base) * 1000.0:.1f}')

    def _stop_recording(self):
        if self._recording:
            self._log_rec_first_callback()
        if self._closed or not self._recording:
            return
        if self._record_tick_job is not None:
            try:
                self.win.after_cancel(self._record_tick_job)
            except tk.TclError:
                pass
            self._record_tick_job = None
        self._recording = False
        stamp = time.strftime('%Y%m%d_%H%M%S')
        out = Path(self._session_dir) / f'rec_{stamp}_{int(time.time()*1000)%1000:03d}.wav'
        try:
            result = self._recorder.stop(str(out))
        except Exception as exc:
            elog.log(f'[影子跟读] 录音停止失败: {exc!r}')
            self._set_status(f'录音失败：{exc}')
            self._update_buttons()
            return
        zero_ms = float(getattr(self._recorder, 'last_lead_zero_seconds', 0.0) or 0.0) * 1000.0
        elog.log(f'[REC][STOP] row={self._row + 1} '
                 f'duration={float(result.duration):.3f} '
                 f'zero_ms={zero_ms:.1f} file={out.name}')
        try:
            peaks = read_wav_peaks(result.path, trim_leading_zeros=True)
        except Exception as exc:
            elog.log(f'[影子跟读] 读取录音波形失败: {exc!r}')
            self._set_status(f'录音波形读取失败：{exc}')
            self._update_buttons()
            return
        info = {
            'path': result.path,
            'duration': peaks.duration or result.duration,
            'sample_rate': peaks.sample_rate or result.sample_rate,
            'favorite': False,
            'take_id': '',
            'stored': False,
            'player_mode': self._player_mode,
        }
        if self._video_key and self._sentence_key:
            self._session_takes[(self._video_key, self._sentence_key)] = info
        self._rec_path = result.path
        self._rec_peaks = peaks
        self._current_take = info
        saved = False
        if self._save_mode() == SAVE_MODE_AUTO and self._video_key and self._sentence_key:
            try:
                store = self._store()
                take = store.save_take(
                    result.path,
                    video_path=self._video_path,
                    row_index=self._row,
                    start=self._start,
                    end=self._end,
                    duration=info['duration'],
                    sample_rate=info['sample_rate'],
                    player_mode=self._player_mode,
                )
                info['take_id'] = take.take_id
                info['stored'] = True
                saved = True
                try:
                    store.cleanup(
                        self._policy(),
                        protected_paths=(store.audio_path(take),),
                    )
                except Exception as exc:
                    elog.log(f'[影子跟读] 保存后清理失败: {exc!r}')
            except Exception as exc:
                elog.log(f'[影子跟读] 自动保存录音失败: {exc!r}')
                self._set_status(f'录音完成，但自动保存失败：{exc}')
        self._redraw_waveforms()
        self._update_buttons()
        self._refresh_settings_usage()
        dur_text = f'{float(info["duration"]):.1f} 秒'
        if not saved and self._save_mode() == SAVE_MODE_AUTO:
            self._set_status(f'录音完成 {dur_text}，自动保存失败')
        elif saved:
            self._set_status(f'录音完成 {dur_text}，已保存')
        else:
            self._set_status(f'录音完成 {dur_text}，可听录音或再次录音')

    # ---------- 编辑器手动选中行反向跟随 ----------
    def is_recording(self) -> bool:
        return bool(self._recording)

    def follow_editor_row(self, row):
        """编辑器手动选中某行时跟随；录音中禁止切换。"""
        if self._closed:
            return False
        try:
            row = int(row)
        except (TypeError, ValueError):
            return False
        if self._recording:
            elog.log(f'[SHADOW][AUTO] trigger=editor_row ignored=recording '
                     f'row={row + 1}')
            return False
        if row == self._row:
            return False
        elog.log(f'[SHADOW][AUTO] trigger=editor_row row={row + 1}')
        return self.load_row(row, notify_editor=False)

    # ---------- 上一句 / 下一句 ----------
    def _prev_row(self):
        if self._closed or self._recording or self._row <= 0:
            return
        self.load_row(self._row - 1)

    def _next_row(self):
        if self._closed or self._recording or self._row + 1 >= self._count:
            return
        self.load_row(self._row + 1)

    # ---------- 设置 / 置顶 ----------
    def get_topmost(self) -> bool:
        return _as_bool(self._pref(PREF_TOPMOST, True), True)

    def _apply_topmost(self, value: bool):
        try:
            self.win.attributes('-topmost', bool(value))
        except tk.TclError:
            pass

    def set_topmost(self, value: bool):
        value = bool(value)
        self._set_pref(PREF_TOPMOST, value)
        self._apply_topmost(value)

    def open_settings(self):
        if self._closed:
            return
        dlg = self._settings_dlg
        if dlg is not None:
            try:
                if dlg.win.winfo_exists():
                    dlg.win.lift()
                    return
            except tk.TclError:
                pass
            self._settings_dlg = None
        self._settings_dlg = ShadowingSettingsDialog(self)

    def _on_settings_closed(self, dlg):
        if self._settings_dlg is dlg:
            self._settings_dlg = None

    # ---------- 关闭 ----------
    def _on_close_request(self):
        self.close(confirm=True)

    def close(self, confirm=True):
        if self._closed:
            return
        if self._recording:
            if confirm:
                try:
                    ok = messagebox.askyesno(
                        '影子跟读', '正在录音，关闭将放弃当前录音，继续吗？',
                        parent=self.win)
                except tk.TclError:
                    ok = True
                if not ok:
                    return
            self._recording = False
            try:
                self._recorder.cancel()
            except Exception:
                pass
            if self._record_tick_job is not None:
                try:
                    self.win.after_cancel(self._record_tick_job)
                except tk.TclError:
                    pass
                self._record_tick_job = None
        self._save_geometry()
        self._stop_audio()
        if self._settings_dlg is not None:
            try:
                if self._settings_dlg.win.winfo_exists():
                    self._settings_dlg.close()
            except Exception:
                pass
            self._settings_dlg = None
        for attr in ('_initial_job', '_redraw_job', '_geom_job', '_layout_job',
                     '_sync_job'):
            job = getattr(self, attr, None)
            if job is not None:
                try:
                    self.win.after_cancel(job)
                except tk.TclError:
                    pass
                setattr(self, attr, None)
        try:
            self._recorder.close()
        except Exception:
            pass
        for tip in getattr(self, '_tips', ()):
            try:
                tip.shutdown()
            except Exception:
                pass
        self._closed = True
        try:
            app_temp.cleanup(self._session_dir)
        except Exception:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if self._on_close is not None:
            try:
                self._on_close()
            except Exception:
                pass


class ShadowingSettingsDialog:
    """影子跟读设置。所有控件即时生效，底部没有关闭按钮，用标题栏 X 关闭。"""

    def __init__(self, main_dialog: ShadowingDialog):
        self._main = main_dialog
        self._closed = False
        self._loading = True

        self.win = tk.Toplevel(main_dialog.win)
        self.win.withdraw()
        self.win.title('影子跟读设置')
        try:
            self.win.transient(main_dialog.win)
        except tk.TclError:
            pass
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        try:
            set_window_icon(self.win)
        except Exception:
            pass
        self._build_ui()
        self._loading = False
        self._show()

    def _build_ui(self):
        outer = ttk.Frame(self.win, padding=(14, 12, 14, 12))
        outer.pack(fill=tk.BOTH, expand=True)
        outer.columnconfigure(0, weight=1)

        ttk.Label(outer, text='窗口',
                  font=('Microsoft YaHei UI', 10, 'bold')).grid(
            row=0, column=0, sticky='w')
        self.topmost_var = tk.BooleanVar(value=self._main.get_topmost())
        ttk.Checkbutton(outer, text='窗口置顶', variable=self.topmost_var,
                        command=self._on_topmost).grid(
            row=1, column=0, sticky='w', pady=(2, 10))

        ttk.Label(outer, text='录音目录',
                  font=('Microsoft YaHei UI', 10, 'bold')).grid(
            row=2, column=0, sticky='w')
        dir_row = ttk.Frame(outer)
        dir_row.grid(row=3, column=0, sticky='ew', pady=(2, 4))
        dir_row.columnconfigure(0, weight=1)
        self.dir_var = tk.StringVar(value=str(self._main.effective_root()))
        self.dir_entry = ttk.Entry(dir_row, textvariable=self.dir_var)
        self.dir_entry.grid(row=0, column=0, sticky='ew')
        ttk.Button(dir_row, text='浏览', command=self._browse_dir).grid(
            row=0, column=1, padx=(6, 0))
        self.dir_entry.bind('<Return>', lambda _e: self._apply_dir())
        self.dir_entry.bind('<FocusOut>', lambda _e: self._apply_dir(silent=True))
        ttk.Button(outer, text='打开录音目录', command=self._open_dir).grid(
            row=4, column=0, sticky='w', pady=(0, 12))

        ttk.Label(outer, text='保存方式',
                  font=('Microsoft YaHei UI', 10, 'bold')).grid(
            row=5, column=0, sticky='w')
        self.save_mode_var = tk.StringVar(value=self._main._save_mode())
        ttk.Radiobutton(outer, text='仅当前会话，关闭后清理',
                        variable=self.save_mode_var, value=SAVE_MODE_SESSION,
                        command=self._on_save_mode).grid(
            row=6, column=0, sticky='w', pady=(2, 0))
        ttk.Radiobutton(outer, text='自动保存（每个句子覆盖上一版）',
                        variable=self.save_mode_var, value=SAVE_MODE_AUTO,
                        command=self._on_save_mode).grid(
            row=7, column=0, sticky='w', pady=(2, 10))

        ttk.Label(outer, text='自动清理',
                  font=('Microsoft YaHei UI', 10, 'bold')).grid(
            row=8, column=0, sticky='w')
        self.mb_enabled_var = tk.BooleanVar(
            value=_as_bool(self._main._pref(PREF_MB_ENABLED, True), True))
        self.days_enabled_var = tk.BooleanVar(
            value=_as_bool(self._main._pref(PREF_DAYS_ENABLED, True), True))
        self.mb_var = tk.StringVar(
            value=f'{_as_float(self._main._pref(PREF_MB, DEFAULT_MAX_TOTAL_MB), DEFAULT_MAX_TOTAL_MB):g}')
        self.days_var = tk.StringVar(
            value=f'{_as_float(self._main._pref(PREF_DAYS, DEFAULT_MAX_AGE_DAYS), DEFAULT_MAX_AGE_DAYS):g}')

        mb_row = ttk.Frame(outer)
        mb_row.grid(row=9, column=0, sticky='w', pady=(2, 2))
        ttk.Checkbutton(mb_row, text='总容量超过', variable=self.mb_enabled_var,
                        command=self._on_cleanup_toggle).pack(side=tk.LEFT)
        self.mb_entry = ttk.Entry(mb_row, textvariable=self.mb_var, width=7)
        self.mb_entry.pack(side=tk.LEFT, padx=(6, 4))
        self.mb_entry.bind('<Return>', lambda _e: self._apply_cleanup())
        self.mb_entry.bind('<FocusOut>', lambda _e: self._apply_cleanup(silent=True))
        ttk.Label(mb_row, text='MB 时删除最旧录音').pack(side=tk.LEFT)

        days_row = ttk.Frame(outer)
        days_row.grid(row=10, column=0, sticky='w', pady=(2, 10))
        ttk.Checkbutton(days_row, text='录音超过', variable=self.days_enabled_var,
                        command=self._on_cleanup_toggle).pack(side=tk.LEFT)
        self.days_entry = ttk.Entry(days_row, textvariable=self.days_var, width=7)
        self.days_entry.pack(side=tk.LEFT, padx=(6, 4))
        self.days_entry.bind('<Return>', lambda _e: self._apply_cleanup())
        self.days_entry.bind('<FocusOut>', lambda _e: self._apply_cleanup(silent=True))
        ttk.Label(days_row, text='天时删除').pack(side=tk.LEFT)

        self.usage_var = tk.StringVar(value='当前占用：' + self._main.usage_text())
        ttk.Label(outer, textvariable=self.usage_var, anchor='w',
                  foreground='#34506b').grid(row=11, column=0, sticky='ew')
        ttk.Button(outer, text='立即清理', command=self._cleanup_now).grid(
            row=12, column=0, sticky='w', pady=(6, 0))
        self._sync_entries()

    def _show(self):
        try:
            self.win.update_idletasks()
            scale = 1.0
            try:
                from ui.dpi import ui_scale
                scale = float(ui_scale())
            except Exception:
                pass
            w = max(1, int(round(self.win.winfo_reqwidth() / scale)))
            h = max(1, int(round(self.win.winfo_reqheight() / scale)))
            self.win.geometry(_clamp_geometry(self._main.win, '', w, h,
                                              min_w=520, min_h=380))
            self.win.resizable(False, False)
            try:
                self.win.attributes('-topmost', True)
            except tk.TclError:
                pass
            self.win.deiconify()
            self.win.lift()
            try:
                set_window_icon(self.win)
            except Exception:
                pass
            self.dir_entry.focus_set()
        except tk.TclError:
            pass

    # ---------- 状态 ----------
    def _sync_entries(self):
        for entry, var in ((self.mb_entry, self.mb_enabled_var),
                           (self.days_entry, self.days_enabled_var)):
            try:
                entry.configure(state=tk.NORMAL if var.get() else tk.DISABLED)
            except tk.TclError:
                pass

    def refresh_usage(self):
        if self._closed:
            return
        try:
            self.usage_var.set('当前占用：' + self._main.usage_text())
        except (tk.TclError, AttributeError):
            pass

    def _on_topmost(self):
        if self._closed:
            return
        self._main.set_topmost(bool(self.topmost_var.get()))

    def _on_save_mode(self):
        if self._closed or self._loading:
            return
        mode = str(self.save_mode_var.get() or '')
        if mode not in (SAVE_MODE_AUTO, SAVE_MODE_SESSION):
            mode = SAVE_MODE_AUTO
        self._main._set_pref(PREF_SAVE_MODE, mode)
        self._main._set_status(
            '保存方式已切换为：仅当前会话' if self.save_mode_var.get() == SAVE_MODE_SESSION
            else '保存方式已切换为：自动保存')

    def _on_cleanup_toggle(self):
        self._sync_entries()
        if self._closed or self._loading:
            return
        self._apply_cleanup(silent=True)

    def _apply_cleanup(self, silent=False):
        if self._closed or self._loading:
            return True
        main = self._main
        try:
            mb_enabled = bool(self.mb_enabled_var.get())
            days_enabled = bool(self.days_enabled_var.get())
        except tk.TclError:
            return False
        values = {}
        if mb_enabled:
            try:
                mb = float(str(self.mb_var.get()).strip())
                if not (mb > 0):
                    raise ValueError
            except (TypeError, ValueError):
                if not silent:
                    messagebox.showerror('影子跟读设置', '总容量上限必须是大于 0 的数字。',
                                         parent=self.win)
                self.mb_var.set(f'{_as_float(main._pref(PREF_MB, DEFAULT_MAX_TOTAL_MB), DEFAULT_MAX_TOTAL_MB):g}')
                return False
            values[PREF_MB] = mb
        if days_enabled:
            try:
                days = float(str(self.days_var.get()).strip())
                if not (days > 0):
                    raise ValueError
            except (TypeError, ValueError):
                if not silent:
                    messagebox.showerror('影子跟读设置', '保留天数必须是大于 0 的数字。',
                                         parent=self.win)
                self.days_var.set(f'{_as_float(main._pref(PREF_DAYS, DEFAULT_MAX_AGE_DAYS), DEFAULT_MAX_AGE_DAYS):g}')
                return False
            values[PREF_DAYS] = days
        main._set_pref(PREF_MB_ENABLED, mb_enabled)
        main._set_pref(PREF_DAYS_ENABLED, days_enabled)
        for key, value in values.items():
            main._set_pref(key, value)
        return True

    def _browse_dir(self):
        try:
            initial = str(self._main.effective_root())
            chosen = filedialog.askdirectory(
                parent=self.win, initialdir=initial, title='选择录音目录')
        except Exception:
            chosen = ''
        if chosen:
            self.dir_var.set(chosen)
            self._apply_dir()

    def _validate_dir_text(self, text: str):
        raw = str(text or '').strip()
        path = Path(raw).expanduser() if raw else default_root()
        try:
            path = path.resolve()
            path.mkdir(parents=True, exist_ok=True)
            if not path.is_dir():
                raise OSError('不是目录')
            probe = path / f'.shadowing_write_{os.getpid()}.tmp'
            probe.write_bytes(b'')
            try:
                probe.unlink()
            except OSError:
                pass
        except OSError as exc:
            raise ShadowingAudioError(f'录音目录不可写：{exc}')
        return path

    def _apply_dir(self, silent=False):
        if self._closed or self._loading:
            return True
        current = self._main.effective_root()
        text = str(self.dir_var.get() or '').strip()
        if not text:
            candidate = default_root()
        else:
            candidate = Path(text).expanduser()
        try:
            if candidate.exists() and not candidate.is_dir():
                raise ShadowingAudioError('选择的路径不是目录。')
            if candidate.exists() and str(candidate.resolve()) == str(current.resolve()):
                self.dir_var.set(str(current))
                return True
        except OSError:
            pass
        try:
            path = self._validate_dir_text(text)
        except Exception as exc:
            if not silent:
                messagebox.showerror('影子跟读设置', str(exc), parent=self.win)
            self.dir_var.set(str(current))
            return False
        self._main._set_pref(PREF_DIR, str(path))
        self.dir_var.set(str(path))
        self.refresh_usage()
        self._main._set_status(f'录音目录已切换到：{path}')
        return True

    def _open_dir(self):
        try:
            path = self._validate_dir_text(self.dir_var.get())
        except Exception as exc:
            messagebox.showerror('影子跟读设置', str(exc), parent=self.win)
            return
        try:
            os.startfile(str(path))
        except Exception:
            try:
                import subprocess
                subprocess.Popen(['explorer', str(path)])
            except Exception as exc:
                messagebox.showerror('影子跟读设置', f'无法打开录音目录：{exc}',
                                     parent=self.win)

    def _cleanup_now(self):
        if self._apply_cleanup(silent=True):
            self._main.cleanup_now()
            self.refresh_usage()

    def close(self):
        if self._closed:
            return
        # 输入框焦点离开时可能还没触发保存；关闭前再收一次，失败则保留旧值。
        try:
            self._apply_dir(silent=True)
            self._apply_cleanup(silent=True)
        except Exception:
            pass
        self._closed = True
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        self._main._on_settings_closed(self)
