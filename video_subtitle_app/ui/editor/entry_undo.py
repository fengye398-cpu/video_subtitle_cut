# -*- coding: utf-8 -*-
"""查找 / 替换输入框的轻量撤销与恢复。

ttk.Entry 本身没有 undo；这里用 StringVar trace 记录文本变化。
连续输入按 600ms 合并为一步，Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z 控制。
"""
from __future__ import annotations

import tkinter as tk


class EntryUndoController:
    def __init__(self, entry, var, delay_ms=600, max_steps=50):
        self.entry = entry
        self.var = var
        self.delay_ms = max(100, int(delay_ms))
        self.max_steps = max(1, int(max_steps))
        self._undo = []
        self._redo = []
        self._last = str(var.get() or "")
        self._suppress = False
        self._group_open = False
        self._timer = None
        self._trace = var.trace_add('write', self._on_change)
        self._bind_keys()

    def _bind_keys(self):
        seqs = {
            '<Control-z>': self.undo,
            '<Control-Z>': self.undo,
            '<Control-y>': self.redo,
            '<Control-Y>': self.redo,
            '<Control-Shift-z>': self.redo,
            '<Control-Shift-Z>': self.redo,
        }
        for seq, fn in seqs.items():
            try:
                self.entry.bind(seq, fn, add='+')
            except tk.TclError:
                pass
        try:
            self.entry.bind('<FocusOut>', lambda _e: self._close_group(), add='+')
        except tk.TclError:
            pass

    def _cancel_timer(self):
        if self._timer is None:
            return
        try:
            self.entry.after_cancel(self._timer)
        except tk.TclError:
            pass
        self._timer = None

    def _close_group(self):
        self._cancel_timer()
        self._group_open = False

    def _on_change(self, *_args):
        if self._suppress:
            return
        value = str(self.var.get() or "")
        if value == self._last:
            return
        if not self._group_open:
            self._undo.append(self._last)
            if len(self._undo) > self.max_steps:
                del self._undo[:len(self._undo) - self.max_steps]
            self._group_open = True
        self._redo.clear()
        self._last = value
        self._cancel_timer()
        try:
            self._timer = self.entry.after(self.delay_ms, self._close_group)
        except tk.TclError:
            self._timer = None

    def _apply(self, value):
        self._suppress = True
        try:
            self.var.set(value)
            self.entry.icursor(tk.END)
            try:
                self.entry.selection_clear()
            except tk.TclError:
                pass
            self.entry.focus_set()
        finally:
            self._suppress = False
        self._last = str(value)

    def undo(self, _event=None):
        self._close_group()
        if not self._undo:
            return 'break'
        current = str(self.var.get() or "")
        value = self._undo.pop()
        self._redo.append(current)
        self._apply(value)
        return 'break'

    def redo(self, _event=None):
        self._close_group()
        if not self._redo:
            return 'break'
        current = str(self.var.get() or "")
        value = self._redo.pop()
        self._undo.append(current)
        self._apply(value)
        return 'break'

    def reset(self):
        """程序自动填入文字后调用，避免把自动填入当成用户撤销步骤。"""
        self._close_group()
        self._undo.clear()
        self._redo.clear()
        self._last = str(self.var.get() or "")
