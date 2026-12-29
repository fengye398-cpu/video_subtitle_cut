# -*- coding: utf-8 -*-
"""可编辑组合框：保存本地输入历史，并支持右键清空历史。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

HISTORY_LIMIT = 10


def normalize_history(values):
    """清洗历史列表：只保留字符串，去重，去掉空白项，限制数量。"""
    out = []
    seen = set()
    if not isinstance(values, (list, tuple)):
        return out
    for item in values:
        if not isinstance(item, str) or not item.strip():
            continue
        if item in seen:
            continue
        seen.add(item)
        out.append(item)
        if len(out) >= HISTORY_LIMIT:
            break
    return out


def add_history_value(values, value):
    """把最近使用的值放到最前；空字符串不记录。"""
    value = str(value)
    if not value.strip():
        return normalize_history(values)
    items = [value]
    items.extend(v for v in normalize_history(values) if v != value)
    return items[:HISTORY_LIMIT]



class HistoryCombobox(ttk.Combobox):
    """带独立本地历史的可编辑下拉输入框。"""

    def __init__(self, master, *, editor, history_key, **kwargs):
        self._history_editor = editor
        self._history_key = history_key
        self._history_menu = None
        self._history = self._load_history()
        kwargs.setdefault('state', 'normal')
        super().__init__(master, values=self._history, **kwargs)
        self._build_history_menu()

    def _load_history(self):
        try:
            raw = self._history_editor.get_pref(self._history_key, [])
        except Exception:
            raw = []
        return normalize_history(raw)

    def _save_history(self):
        try:
            self._history_editor.set_pref(self._history_key, list(self._history))
        except Exception:
            pass

    def remember(self, value):
        try:
            history = add_history_value(self._history, value)
        except Exception:
            return
        if history == self._history:
            return
        self._history = history
        try:
            self.configure(values=self._history)
        except tk.TclError:
            pass
        self._save_history()

    def clear_history(self):
        """清空这一栏的历史；当前输入框文字保持不变。"""
        if not self._history:
            return
        self._history = []
        try:
            self.configure(values=[])
        except tk.TclError:
            pass
        self._save_history()

    def _build_history_menu(self):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label='清空历史', command=self.clear_history)
        self._history_menu = menu
        self.bind('<Button-3>', self._show_history_menu, add='+')

    def _show_history_menu(self, event):
        try:
            self._history_menu.entryconfigure(
                0, state='normal' if self._history else 'disabled')
            self._history_menu.tk_popup(event.x_root, event.y_root)
        except (AttributeError, tk.TclError):
            pass
        return 'break'
