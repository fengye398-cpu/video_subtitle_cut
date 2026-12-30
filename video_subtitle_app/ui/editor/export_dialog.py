# -*- coding: utf-8 -*-
"""其它格式导出：ASS / HTML / DOCX / 纯文本 / 时间轴 / 全部格式。"""
from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

from core import jp_ruby
from ui.editor import editor_log as elog
from icon_manager import set_window_icon

FORMATS = (
    ('ASS', '注音 ASS'),
    ('HTML', '注音 HTML'),
    ('DOCX', '注音 DOCX'),
    ('第一语言SRT', '第一语言 SRT（原文）'),
    ('第二语言SRT', '第二语言 SRT（译文）'),
    ('第一语言纯文本', '第一语言纯文本'),
    ('第二语言纯文本', '第二语言纯文本'),
    ('纯时间轴', '纯时间轴'),
    ('全部格式', '全部格式'),
)


class ExportDialog:
    def __init__(self, parent, entries, srt_path='', language='auto',
                 preferred_ass='', source_provider=None, font_check=None):
        self.parent = parent
        self.language = language
        self.preferred_ass = str(preferred_ass or '')
        self.source_provider = source_provider
        self.font_check = font_check
        self.entries = [dict(e) for e in (entries or [])]
        self.srt_path = str(srt_path or '')
        self.export_stem = os.path.splitext(os.path.basename(self.srt_path))[0] if self.srt_path else 'subtitle'
        self.queue = queue.Queue()
        self.busy = False
        self.result_files = []

        self.win = tk.Toplevel(parent)
        self.win.withdraw()
        self.win.title('其它格式导出')
        set_window_icon(self.win)
        self.win.transient(parent)
        self.win.resizable(True, True)
        self.win.minsize(560, 300)

        body = ttk.Frame(self.win)
        body.pack(fill='both', expand=True, padx=14, pady=10)
        row = ttk.Frame(body)
        row.pack(fill='x', pady=(0, 8))
        ttk.Label(row, text='导出格式', style='Set.TLabel').pack(side='left')
        self.format_var = tk.StringVar(value='注音 ASS')
        self.format_box = ttk.Combobox(
            row, textvariable=self.format_var, state='readonly', width=22,
            values=[label for _key, label in FORMATS])
        self.format_box.pack(side='left', padx=(10, 0))

        out_row = ttk.Frame(body)
        out_row.pack(fill='x', pady=(0, 8))
        ttk.Label(out_row, text='输出目录', style='Set.TLabel').pack(side='left')
        default_dir = str(Path(self.srt_path).parent) if self.srt_path else str(Path.home())
        self.dir_var = tk.StringVar(value=default_dir)
        ttk.Entry(out_row, textvariable=self.dir_var).pack(
            side='left', fill='x', expand=True, padx=(8, 6))
        ttk.Button(out_row, text='浏览…', command=self._browse).pack(side='left')

        self.status_var = tk.StringVar(value='')
        ttk.Label(body, textvariable=self.status_var, style='Set.TLabel').pack(
            anchor='w', pady=(0, 6))

        self.listbox = tk.Listbox(body, height=8)
        self.listbox.pack(fill='both', expand=True)
        self.listbox.bind('<Double-1>', lambda _e: self._open_selected())
        self.listbox.bind('<Return>', lambda _e: self._open_selected())

        bar = ttk.Frame(self.win)
        bar.pack(fill='x', padx=14, pady=(4, 10))
        self.export_btn = ttk.Button(bar, text='导出', command=self.start)
        self.export_btn.pack(side='right')
        ttk.Button(bar, text='打开目录', command=self._open_dir).pack(
            side='right', padx=(0, 6))

        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self._show_centered(parent)

    def _show_centered(self, parent):
        try:
            self.win.update_idletasks()
            parent.update_idletasks()
            pw = parent.winfo_width()
            ph = parent.winfo_height()
            if pw <= 1 or ph <= 1:
                pw, ph = parent.winfo_screenwidth(), parent.winfo_screenheight()
            w = max(self.win.winfo_reqwidth(), 560)
            h = max(self.win.winfo_reqheight(), 300)
            x = parent.winfo_rootx() + (pw - w) // 2
            y = parent.winfo_rooty() + (ph - h) // 2
            sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
            x = max(0, min(x, sw - w))
            y = max(0, min(y, sh - h))
            self.win.geometry(f'{w}x{h}+{x}+{y}')
            self.win.deiconify()
            self.win.lift()
        except tk.TclError:
            pass

    def _browse(self):
        path = filedialog.askdirectory(
            parent=self.win, title='选择导出目录',
            initialdir=self.dir_var.get().strip() or str(Path.home()))
        if path:
            self.dir_var.set(path)

    def start(self):
        if self.busy:
            return
        out_dir = self.dir_var.get().strip()
        if not out_dir:
            messagebox.showwarning('导出', '请选择输出目录', parent=self.win)
            return
        if not self.entries:
            messagebox.showwarning('导出', '当前没有可导出的字幕', parent=self.win)
            return
        label = self.format_var.get()
        fmt = next((k for k, v in FORMATS if v == label), 'HTML')
        if fmt in ('ASS', 'HTML', 'DOCX', '全部格式') and self.font_check is not None:
            try:
                if not self.font_check():
                    self.status_var.set('已取消导出：未确认注音字体')
                    return
            except Exception as exc:
                elog.log(f'导出字体检查失败: {exc!r}')
                messagebox.showerror('导出', f'注音字体检查失败：\n{exc}',
                                     parent=self.win)
                return
        preferred = self.preferred_ass
        try:
            if self.source_provider is not None:
                preferred = str(self.source_provider() or '')
        except Exception as exc:
            elog.log(f'导出源解析失败: {exc!r}')
        self.preferred_ass = preferred
        self.status_var.set('导出源：当前校对版缓存' if preferred else '导出源：自动生成')
        self.busy = True
        self.export_btn.config(state='disabled')
        self.listbox.delete(0, tk.END)
        self.status_var.set('正在导出，请稍候…')
        elog.log(f'导出窗口: format={fmt} entries={len(self.entries)} out={out_dir} language={self.language} preferred={preferred!r}')

        def worker():
            try:
                files = jp_ruby.export_files(
                    self.entries, fmt, out_dir, language=self.language,
                    stem=self.export_stem, log=elog.log,
                    preferred_ass=preferred)
                self.queue.put(('ok', files))
            except Exception as exc:
                elog.log(f'导出失败: {exc!r}')
                self.queue.put(('error', str(exc)))

        threading.Thread(target=worker, daemon=True).start()
        self.win.after(100, self._poll)

    def _poll(self):
        try:
            kind, value = self.queue.get_nowait()
        except queue.Empty:
            if not self.busy:
                return
            self.win.after(100, self._poll)
            return
        self.busy = False
        self.export_btn.config(state='normal')
        if kind == 'error':
            self.status_var.set('导出失败')
            messagebox.showerror('导出失败', value, parent=self.win)
            return
        self.result_files = list(value or [])
        self.listbox.delete(0, tk.END)
        for path in self.result_files:
            self.listbox.insert(tk.END, os.path.basename(path))
        self.status_var.set(f'已导出 {len(self.result_files)} 个文件到 {self.dir_var.get().strip()}')

    def _open_selected(self):
        sel = self.listbox.curselection()
        if not sel:
            return
        path = self.result_files[sel[0]]
        try:
            os.startfile(path)
        except Exception as exc:
            messagebox.showerror('打开文件', str(exc), parent=self.win)

    def _open_dir(self):
        path = self.dir_var.get().strip()
        if not path:
            return
        try:
            os.startfile(path)
        except Exception as exc:
            messagebox.showerror('打开目录', str(exc), parent=self.win)

    def close(self):
        if self.busy:
            if not messagebox.askyesno('导出', '正在导出，确定关闭？', parent=self.win):
                return
        try:
            self.win.destroy()
        except tk.TclError:
            pass
