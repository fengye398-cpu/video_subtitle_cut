# -*- coding: utf-8 -*-
"""整片语音识别：确认 + 进度共用一个窗口。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk


class AsrProgressDialog:
    def __init__(self, parent, title='语音识别', duration=0.0,
                 language='', gpu_mode=False, warning='', close_player=None):
        self.win = tk.Toplevel(parent)
        # 先隐藏，等布局和居中完成后再显示，避免左上角闪一下再跳到中间。
        self.win.withdraw()
        self.win.title(title)
        self.win.resizable(False, False)
        self.win.minsize(460, 1)
        self.win.transient(parent)
        try:
            from icon_manager import set_window_icon
            set_window_icon(self.win)
        except Exception:
            pass
        try:
            self.win.grab_set()
        except tk.TclError:
            pass
        self._on_start = None
        self._on_cancel = None
        self._running = False
        self._cancelled = False
        self._closed = False
        self._finished = False

        body = ttk.Frame(self.win, padding=16)
        body.pack(fill=tk.BOTH, expand=True)

        hint = f'{duration / 60:.1f} 分钟' if duration > 0 else '未知时长'
        if close_player is None:
            close_player = bool(gpu_mode)
        close_note = ('\n识别期间会暂时关闭播放器，识别完成后自动恢复。'
                      if close_player else '')
        warn_note = f'\n⚠ {warning}' if warning else ''
        self.info = tk.StringVar(
            value=(f'将识别当前文件并填入空字幕表。\n'
                   f'时长：{hint}\n'
                   f'语言：{language or "自动"}\n'
                   f'{close_note}{warn_note}\n'
                   f'识别期间请尽量不要播放视频。'))
        self.info_label = ttk.Label(body, textvariable=self.info,
                                    anchor='w', justify='left',
                                    wraplength=420)
        self.info_label.pack(fill=tk.X)

        self.status = tk.StringVar(value='准备中…')
        self.status_label = ttk.Label(body, textvariable=self.status,
                                      anchor='w', wraplength=420)
        self.bar = ttk.Progressbar(body, length=420, mode='indeterminate')
        self.detail = tk.StringVar(value='')
        self.detail_label = ttk.Label(body, textvariable=self.detail,
                                      anchor='w', justify='left',
                                      wraplength=420,
                                      foreground='#666666')

        btns = ttk.Frame(body)
        btns.pack(fill=tk.X, pady=(14, 0))
        self.start_btn = ttk.Button(btns, text='开始识别',
                                    command=self._start)
        self.start_btn.pack(side=tk.RIGHT)
        self.cancel_btn = ttk.Button(btns, text='取消',
                                     command=self._cancel)
        self.cancel_btn.pack(side=tk.RIGHT, padx=(0, 8))

        self.win.protocol('WM_DELETE_WINDOW', self._close_request)
        self._center_on_parent(parent)
        self.win.deiconify()
        try:
            self.win.lift()
        except tk.TclError:
            pass

    def _center_on_parent(self, parent):
        try:
            self.win.update_idletasks()
            pw = parent.winfo_width()
            ph = parent.winfo_height()
            w = max(self.win.winfo_reqwidth(), 460)
            h = self.win.winfo_reqheight()
            x = parent.winfo_rootx() + max(0, (pw - w) // 2)
            y = parent.winfo_rooty() + max(0, (ph - h) // 2)
            self.win.geometry(f'+{x}+{y}')
        except tk.TclError:
            pass

    def set_start_callback(self, callback):
        self._on_start = callback

    def set_cancel_callback(self, callback):
        self._on_cancel = callback

    def _start(self):
        if self._running or self._closed:
            return
        self._running = True
        self.start_btn.pack_forget()
        self.info_label.pack_forget()
        self.status_label.pack(fill=tk.X)
        self.bar.pack(fill=tk.X, pady=(10, 4))
        self.detail_label.pack(fill=tk.X)
        self.bar.start(12)
        if self._on_start is not None:
            try:
                self._on_start()
            except Exception:
                self.close()

    def _cancel(self):
        if self._closed:
            return
        if self._finished:
            self.close()
            return
        if not self._running:
            self.close()
            return
        if self._cancelled:
            return
        self._cancelled = True
        self.cancel_btn.config(state='disabled')
        self.status.set('正在取消，请等待当前片段结束…')
        if self._on_cancel is not None:
            try:
                self._on_cancel()
            except Exception:
                pass

    def _close_request(self):
        if self._running:
            self._cancel()
        else:
            self.close()

    def show_result(self, title, detail=''):
        """识别完成后保留窗口，显示摘要，等用户关闭。"""
        if self._closed or not self.win.winfo_exists():
            return
        self._finished = True
        self._running = False
        try:
            self.bar.stop()
            self.bar.pack_forget()
        except tk.TclError:
            pass
        self.status_label.pack(fill=tk.X)
        self.detail_label.pack(fill=tk.X)
        self.status.set(str(title or '识别完成'))
        self.detail.set(str(detail or ''))
        self.win.title('语音识别完成')
        # 完成状态只保留右上角 X；摘要窗口置顶，避免被恢复的 MPV 盖住。
        self.cancel_btn.pack_forget()
        self._raise_result()
        self.win.after(120, self._raise_result)
        self.win.after(400, self._raise_result)

    def _raise_result(self):
        if self._closed or not self.win.winfo_exists():
            return
        try:
            self.win.attributes('-topmost', True)
            self.win.lift()
            self.win.focus_force()
        except tk.TclError:
            pass

    def update_progress(self, done, total, phase=''):
        if self._closed or self._finished or not self.win.winfo_exists():
            return
        labels = {
            'load': '加载模型',
            'extract': '提取音频',
            'chunk': '切分音频',
            'asr': '识别中',
            'segment': '整理字幕',
            'whisper': 'Whisper 补漏',
        }
        text = labels.get(str(phase), str(phase) or '处理中')
        total = float(total or 0)
        done = float(done or 0)
        if str(phase) == 'whisper':
            if str(self.bar.cget('mode')) != 'determinate':
                self.bar.stop()
                self.bar.config(mode='determinate')
            if total > 0:
                self.bar.config(maximum=total)
                self.bar['value'] = min(max(0.0, done), total)
                self.detail.set(f'补漏片段 {int(done)} / {int(total)}')
            else:
                self.detail.set('正在准备 Whisper…')
        elif total > 0:
            if str(self.bar.cget('mode')) != 'determinate':
                self.bar.stop()
                self.bar.config(mode='determinate')
            self.bar.config(maximum=total)
            self.bar['value'] = min(max(0.0, done), total)
            self.detail.set(f'已处理 {done:.1f} / {total:.1f} 秒')
        else:
            self.detail.set('正在加载模型或音频…')
        self.status.set(text)

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.win.attributes('-topmost', False)
        except tk.TclError:
            pass
        try:
            self.bar.stop()
        except tk.TclError:
            pass
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
