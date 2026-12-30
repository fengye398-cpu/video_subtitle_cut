#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""字幕表查找/替换窗口（第一版：普通文本、原文/译文、所有行/所选行）。"""
from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk

from ui.editor.overlap_dialog import _clamp_geometry
from ui.editor.entry_undo import EntryUndoController
from ui.editor.history_combo import HistoryCombobox

try:
    from icon_manager import set_window_icon
except Exception:
    def set_window_icon(window, *args, **kwargs):
        pass


SCOPE_BOTH = '原文+译文'
SCOPE_PRIMARY = '原文'
SCOPE_SECONDARY = '译文'
LIMIT_ALL = '所有行'
LIMIT_SELECTED = '所选行'


class ReplaceDialog:
    """非模态替换窗口；不阻塞字幕表，可与查找栏并存。"""

    def __init__(self, editor, on_close=None, geometry='', on_geometry=None):
        self.editor = editor
        self.on_close = on_close
        self.on_geometry = on_geometry
        self.matches = []
        self.index = -1
        self._unique_rows = 0
        self._match_sig = None
        self._closed = False
        self._geom_job = None
        self._pending_all = None
        self._pending_all_job = None

        self.win = tk.Toplevel(editor.win)
        self.win.withdraw()
        self.win.title('查找和替换')
        try:
            self.win.minsize(560, 240)
        except tk.TclError:
            pass
        try:
            set_window_icon(self.win)
        except Exception:
            pass
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self.win.bind('<Escape>', lambda _e: self.close())
        self.win.bind('<Configure>', self._schedule_geometry_save, add='+')

        outer = ttk.Frame(self.win, padding=12)
        outer.pack(fill=tk.BOTH, expand=True)
        outer.columnconfigure(1, weight=1)

        ttk.Label(outer, text='查找目标:').grid(row=0, column=0, sticky='e', padx=(0, 6), pady=4)
        self.find_var = tk.StringVar(value=self._initial_query())
        self.find_entry = HistoryCombobox(
            outer, textvariable=self.find_var,
            editor=editor, history_key='replace_find_history')
        self.find_entry.grid(row=0, column=1, sticky='ew', pady=4)
        self.find_btn = ttk.Button(outer, text='查找下一个', command=self.find_next)
        self.find_btn.grid(row=0, column=2, padx=(6, 0), pady=4)

        ttk.Label(outer, text='替换为:').grid(row=1, column=0, sticky='e', padx=(0, 6), pady=4)
        self.replace_var = tk.StringVar()
        self.replace_entry = HistoryCombobox(
            outer, textvariable=self.replace_var,
            editor=editor, history_key='replace_with_history')
        self.replace_entry.grid(row=1, column=1, sticky='ew', pady=4)
        self._undo_controllers = [
            EntryUndoController(self.find_entry, self.find_var),
            EntryUndoController(self.replace_entry, self.replace_var),
        ]
        self.replace_btn = ttk.Button(outer, text='替换当前', command=self.replace_current)
        self.replace_btn.grid(row=1, column=2, padx=(6, 0), pady=4)

        self.case_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(outer, text='区分大小写', variable=self.case_var,
                        style='Set.TCheckbutton',
                        command=self._invalidate).grid(
                            row=2, column=1, sticky='w', pady=(2, 2))

        opts = ttk.Frame(outer)
        opts.grid(row=3, column=0, columnspan=3, sticky='ew', pady=(4, 2))
        ttk.Label(opts, text='范围:').pack(side=tk.LEFT)
        self.scope_var = tk.StringVar(value=SCOPE_BOTH)
        self.scope_box = ttk.Combobox(opts, textvariable=self.scope_var,
                                      values=(SCOPE_BOTH, SCOPE_PRIMARY, SCOPE_SECONDARY),
                                      state='readonly', width=10)
        self.scope_box.pack(side=tk.LEFT, padx=(4, 14))
        ttk.Label(opts, text='限制:').pack(side=tk.LEFT)
        self.limit_var = tk.StringVar(value=LIMIT_ALL)
        self.limit_box = ttk.Combobox(opts, textvariable=self.limit_var,
                                      values=(LIMIT_ALL, LIMIT_SELECTED),
                                      state='readonly', width=9)
        self.limit_box.pack(side=tk.LEFT, padx=(4, 0))
        self.scope_box.bind('<<ComboboxSelected>>', lambda _e: self._invalidate())
        self.limit_box.bind('<<ComboboxSelected>>', lambda _e: self._invalidate())
        self.scope_var.trace_add('write', lambda *_a: self._invalidate())
        self.limit_var.trace_add('write', lambda *_a: self._invalidate())

        self.status_var = tk.StringVar(value='普通文本替换；替换后可 Ctrl+Z 撤销。')
        ttk.Label(outer, textvariable=self.status_var, foreground='#34506b',
                  anchor='w').grid(row=4, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        foot = ttk.Frame(outer)
        foot.grid(row=4, column=2, sticky='e', pady=(8, 0))
        self.all_btn = ttk.Button(foot, text='全部替换', command=self.replace_all)
        self.all_btn.pack(side=tk.LEFT)
        ttk.Button(foot, text='关闭', command=self.close).pack(side=tk.LEFT, padx=(6, 0))

        self.find_var.trace_add('write', lambda *_a: self._invalidate())
        self.replace_var.trace_add('write', lambda *_a: self._invalidate())
        self.find_entry.bind('<Return>', lambda _e: (self.find_next(), 'break')[1])
        self.find_entry.bind('<KP_Enter>', lambda _e: (self.find_next(), 'break')[1])
        self.replace_entry.bind('<Return>', lambda _e: (self.replace_current(), 'break')[1])
        self.replace_entry.bind('<KP_Enter>', lambda _e: (self.replace_current(), 'break')[1])

        self.win.geometry(_clamp_geometry(editor.win, geometry, 680, 290,
                                             min_w=560, min_h=240))
        self.win.update_idletasks()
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
        try:
            self.find_entry.focus_set()
            self.find_entry.select_range(0, tk.END)
        except tk.TclError:
            pass

    def _initial_query(self):
        try:
            q = self.editor.find_var.get().strip()
        except Exception:
            q = ''
        return q

    # ---------- 匹配 ----------
    def _invalidate(self, *_args):
        self.matches = []
        self.index = -1
        self._match_sig = None
        self._clear_pending_all()
        self.all_btn.configure(text='全部替换')
        self.status_var.set('普通文本替换；替换后可 Ctrl+Z 撤销。')

    def _row_ids(self):
        if self.limit_var.get() == LIMIT_SELECTED:
            try:
                return sorted(int(x) for x in self.editor.tree.selection())
            except (TypeError, ValueError, tk.TclError):
                return []
        return list(range(len(self.editor.entries)))

    def _signature(self):
        limit = self.limit_var.get()
        # 只有“所选行”模式才把表格选择算进签名；普通“所有行”定位后
        # 表格选中行会变化，不能因此把 match/index 重置回第一处。
        selected = (tuple(self.editor.tree.selection())
                    if limit == LIMIT_SELECTED else ())
        return (self.find_var.get(), self.scope_var.get(),
                limit, bool(self.case_var.get()), selected)

    def _build_matches(self):
        query = self.find_var.get()
        if not query:
            self.matches = []
            self._match_sig = self._signature()
            return self.matches
        flags = 0 if self.case_var.get() else re.IGNORECASE
        try:
            pattern = re.compile(re.escape(query), flags)
        except re.error:
            self.matches = []
            return self.matches
        scope = str(self.scope_var.get() or '').strip()
        if scope not in (SCOPE_BOTH, SCOPE_PRIMARY, SCOPE_SECONDARY):
            scope = SCOPE_BOTH
        rows = self._row_ids()
        matches = []
        for i in rows:
            if not (0 <= i < len(self.editor.entries)):
                continue
            primary, secondary = self.editor._split_text(
                self.editor.entries[i].get('text', ''))
            fields = []
            if scope in (SCOPE_BOTH, SCOPE_PRIMARY):
                fields.append(('primary', primary))
            if scope in (SCOPE_BOTH, SCOPE_SECONDARY):
                fields.append(('secondary', secondary))
            for field, text in fields:
                for m in pattern.finditer(text):
                    matches.append({
                        'row': i, 'field': field,
                        'start': m.start(), 'end': m.end(),
                    })
        matches.sort(key=lambda x: (x['row'], 0 if x['field'] == 'primary' else 1,
                                    x['start']))
        self.matches = matches
        self._unique_rows = len({m['row'] for m in matches})
        self._match_sig = self._signature()
        return matches

    def _ensure_matches(self):
        if self._match_sig != self._signature():
            self._build_matches()
            self.index = -1
        return self.matches

    def _status(self, text):
        self.status_var.set(text)

    # ---------- 查找 ----------
    def find_next(self):
        try:
            self.find_entry.remember(self.find_var.get())
        except Exception:
            pass
        matches = self._ensure_matches()
        if not matches:
            self._status('没有匹配。')
            return
        self.index = 0 if self.index < 0 else (self.index + 1) % len(matches)
        m = matches[self.index]
        self._locate(m, self.index, len(matches))

    def _locate(self, match, index, total):
        ok = self.editor.replace_locate_row(match['row'], index, total)
        if ok:
            field = '原文' if match['field'] == 'primary' else '译文'
            unique = len({m['row'] for m in self.matches}) or self._unique_rows
            self._status(
                f"第 {index + 1}/{total} 处 · 第 {match['row'] + 1} 行"
                f"（共 {unique} 行） · {field}\n{self._context_for(match)}")

    def _context_for(self, match):
        """给同一行内多处匹配提供可见上下文，避免看起来“只跳了 3 行”。"""
        try:
            primary, secondary = self.editor._split_text(
                self.editor.entries[match['row']].get('text', ''))
            text = primary if match['field'] == 'primary' else secondary
            start, end = int(match['start']), int(match['end'])
            left = max(0, start - 20)
            right = min(len(text), end + 20)
            raw = text[left:start] + '【' + text[start:end] + '】' + text[end:right]
            raw = raw.replace('\n', ' ')
            if len(raw) > 90:
                raw = raw[:87] + '…'
            return ('…' if left else '') + raw + ('…' if right < len(text) else '')
        except (IndexError, KeyError, TypeError, ValueError):
            return ''

    def _current_match(self):
        matches = self._ensure_matches()
        if not matches:
            self._status('没有匹配。')
            return None
        if not (0 <= self.index < len(matches)):
            self.index = 0
        return matches[self.index]

    # ---------- 替换 ----------
    def _updates_for(self, matches):
        by_row = {}
        for m in matches:
            by_row.setdefault(m['row'], []).append(m)
        updates = []
        for row, ms in sorted(by_row.items()):
            if not (0 <= row < len(self.editor.entries)):
                continue
            primary, secondary = self.editor._split_text(
                self.editor.entries[row].get('text', ''))
            for field, text in (('primary', primary), ('secondary', secondary)):
                field_ms = sorted((m for m in ms if m['field'] == field),
                                  key=lambda m: m['start'], reverse=True)
                if not field_ms:
                    continue
                new_text = text
                for m in field_ms:
                    new_text = new_text[:m['start']] + self.replace_var.get() + new_text[m['end']:]
                if field == 'primary':
                    primary = new_text
                else:
                    secondary = new_text
            text = primary + ('\n' + secondary if secondary else '')
            if text != self.editor.entries[row].get('text', ''):
                updates.append((row, text))
        return updates

    def replace_current(self):
        m = self._current_match()
        if m is None:
            return
        updates = self._updates_for([m])
        if not updates:
            self._status('当前匹配没有可替换的内容。')
            return
        try:
            self.find_entry.remember(self.find_var.get())
            self.replace_entry.remember(self.replace_var.get())
        except Exception:
            pass
        changed = self.editor.apply_text_replacements(updates, '查找替换')
        self.matches = []
        self._match_sig = None
        self._ensure_matches()
        if self.matches:
            self.index = min(self.index, len(self.matches) - 1)
            self._locate(self.matches[self.index], self.index, len(self.matches))
            self._status(f'已替换 {changed} 处；已定位下一处')
        else:
            self.index = -1
            self._status(f'已替换 {changed} 处；没有更多匹配。')

    def _clear_pending_all(self):
        self._pending_all = None
        if self._pending_all_job is not None:
            try:
                self.win.after_cancel(self._pending_all_job)
            except tk.TclError:
                pass
            self._pending_all_job = None

    def replace_all(self):
        matches = self._ensure_matches()
        if not matches:
            self._status('没有匹配。')
            return
        sig = (self._signature(), len(matches))
        if len(matches) > 20 and self._pending_all != sig:
            self._pending_all = sig
            self.all_btn.configure(text=f'确认全部替换 ({len(matches)})')
            self._status(f'将替换 {len(matches)} 处，再次点击确认。')
            try:
                self._pending_all_job = self.win.after(5000, self._reset_pending_all)
            except tk.TclError:
                self._pending_all_job = None
            return
        self._clear_pending_all()
        self.all_btn.configure(text='全部替换')
        updates = self._updates_for(matches)
        if not updates:
            self._status('没有可替换的内容。')
            return
        try:
            self.find_entry.remember(self.find_var.get())
            self.replace_entry.remember(self.replace_var.get())
        except Exception:
            pass
        changed = self.editor.apply_text_replacements(updates, '全部替换')
        self.matches = []
        self._match_sig = None
        self.index = -1
        self._status(f'已全部替换：{changed} 行，{len(matches)} 处。')
        self._ensure_matches()
        if self.matches:
            self._locate(self.matches[0], 0, len(self.matches))

    def _reset_pending_all(self):
        self._pending_all = None
        self._pending_all_job = None
        try:
            self.all_btn.configure(text='全部替换')
        except tk.TclError:
            pass

    # ---------- 几何/关闭 ----------
    def _schedule_geometry_save(self, event=None):
        if self._closed or self.on_geometry is None:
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
        if self._closed or self.on_geometry is None:
            return
        try:
            if not self.win.winfo_exists() or self.win.state() != 'normal':
                return
            m = re.match(r'^(\d+)x(\d+)([+-]\d+)([+-]\d+)$', self.win.geometry())
            if not m:
                return
            try:
                from ui.dpi import ui_scale
                scale = float(ui_scale())
            except Exception:
                scale = 1.0
            vals = [int(m.group(k)) / scale for k in range(1, 5)]
            self.on_geometry(
                f"{int(round(vals[0]))}x{int(round(vals[1]))}"
                f"{int(round(vals[2])):+d}{int(round(vals[3])):+d}")
        except (tk.TclError, TypeError, ValueError):
            pass

    def reveal(self):
        if self._closed:
            return
        try:
            self.win.deiconify()
            self.win.lift()
            self.find_entry.focus_set()
        except tk.TclError:
            pass

    def close(self):
        if self._closed:
            return
        self._save_geometry()
        self._closed = True
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if self.on_close is not None:
            try:
                self.on_close()
            except Exception:
                pass
