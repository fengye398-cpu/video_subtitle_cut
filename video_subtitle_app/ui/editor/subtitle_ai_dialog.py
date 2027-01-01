# -*- coding: utf-8 -*-
"""非模态 AI 校对窗口：支持校对原文/译文，右键单实例详情。"""
from __future__ import annotations

import difflib
import json
import re
import threading
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont, messagebox, ttk

from core import subtitle_ai
from ui.editor import window_geometry as win_geom
from config.settings import app_config
from config.user_paths import settings_path

GEOM_PATH = settings_path('subtitle_ai_window.json')
LABEL = {'primary': '原文', 'secondary': '译文'}
SCOPE_ALL = '全部行'
SCOPE_SELECTED = '选中行'
SCOPE_PREF_KEY = 'ai.proofread_scope'
SCOPE_PREF_ALL = 'all'
SCOPE_PREF_SELECTED = 'selected'
COLUMNS = ('suggest', 'change', 'confidence', 'reason')
BASE_COL_WIDTHS = {'suggest': 320, 'change': 230, 'confidence': 65, 'reason': 250}


def _scope_label_from_pref(pref, has_selection):
    """偏好值 → 下拉框显示值；选中行偏好在无选中时回退全部行。"""
    p = str(pref or '').strip().lower()
    if p in (SCOPE_PREF_SELECTED, '选中行') and has_selection:
        return SCOPE_SELECTED
    return SCOPE_ALL


def _scope_pref_from_label(label):
    """下拉框显示值 → 稳定偏好值。"""
    return SCOPE_PREF_SELECTED if str(label or '') == SCOPE_SELECTED else SCOPE_PREF_ALL


class SubtitleAiDialog:

    @staticmethod
    def _entry_text_pair(editor, entry):
        """Read separate original/translation fields; fall back to old model."""
        text = str(entry.get('text') or '')
        if 'translation' in entry and '\n' not in text:
            return text, str(entry.get('translation') or '')
        return editor._split_text(text)

    def __init__(self, editor, indices, selected_indices=None, on_apply=None, on_locate=None,
                 on_translate=None):
        self.editor = editor
        self.indices = list(indices)
        self.selected = list(selected_indices or [])
        self.on_apply = on_apply
        self.on_locate = on_locate
        self.on_translate = on_translate
        self.rows = {}
        self._closed = False
        self._busy = False
        self._stop = threading.Event()
        self._suppress_locate = True
        self._geometry_job = None
        self._geometry_ready = False
        self._detail_win = None
        self._detail_text = None
        self.target_var = tk.StringVar(value='primary')
        saved_scope = app_config.get(SCOPE_PREF_KEY, SCOPE_PREF_ALL)
        self.scope_var = tk.StringVar(
            value=_scope_label_from_pref(saved_scope, bool(self.selected)))
        self.topmost_var = tk.BooleanVar(
            value=bool(app_config.get('ai.proofread_topmost', True)))
        try:
            if app_config.get('ai.proofread_quality', None) is None:
                app_config.set('ai.proofread_quality', True)
        except Exception:
            pass
        self.quality_var = tk.BooleanVar(value=bool(app_config.get('ai.proofread_quality', True)))

        self.win = tk.Toplevel(editor.win)
        self.win.withdraw()
        self.win.title('AI 校对')
        self.win.minsize(840, 400)
        self.win.resizable(True, True)
        try:
            self.win.attributes('-toolwindow', False)
        except tk.TclError:
            pass
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self.win.bind('<Configure>', self._on_configure, add='+')
        self.win.bind('<Escape>', lambda _e: self.close())
        try:
            from icon_manager import set_window_icon
            set_window_icon(self.win)
        except Exception:
            pass

        outer = ttk.Frame(self.win, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)
        ttk.Label(outer, text='表格只显示当前校对目标的 AI 改动建议；双击 AI 建议可临时编辑/复制，采用仍用原始建议；左键单击行跳转视频，右键查看详情。',
                  foreground='#666666').pack(anchor='w', pady=(0, 6))

        toolbar = ttk.Frame(outer)
        toolbar.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(toolbar, text='校对目标：').pack(side=tk.LEFT)
        for val, text in (('primary', '原文'), ('secondary', '译文')):
            ttk.Radiobutton(toolbar, text=text, value=val, variable=self.target_var,
                            style='Toolbutton', command=self._switch_target).pack(side=tk.LEFT)
        ttk.Label(toolbar, text='范围：').pack(side=tk.LEFT, padx=(10, 0))
        scope_box = ttk.Combobox(toolbar, textvariable=self.scope_var, state='readonly', width=8,
                                 values=(SCOPE_ALL, SCOPE_SELECTED))
        scope_box.pack(side=tk.LEFT)
        scope_box.bind('<<ComboboxSelected>>', lambda _e: self._scope_changed())
        self.btn_proof = ttk.Button(toolbar, text='AI 校对', command=self.ai_proofread)
        self.btn_proof.pack(side=tk.LEFT, padx=(10, 0))
        self.btn_apply = ttk.Button(toolbar, text='采用并应用', command=self.apply_suggestions)
        self.btn_apply.pack(side=tk.LEFT, padx=(6, 0))

        self.btn_clear = ttk.Button(toolbar, text='清除缓存', command=self.clear_cache)
        self.btn_clear.pack(side=tk.LEFT, padx=(6, 0))
        self.btn_clear.bind('<Button-3>', lambda _e: self.clear_cache(all_videos=True))
        ttk.Checkbutton(toolbar, text='置顶', variable=self.topmost_var,
                        command=self._apply_topmost).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Checkbutton(toolbar, text='开启思考', variable=self.quality_var,
                        command=self._save_quality).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Label(toolbar, text='AI置信度≥').pack(side=tk.LEFT, padx=(10, 0))
        self.min_conf = tk.DoubleVar(value=0.80)
        self.conf_box = ttk.Spinbox(toolbar, from_=0.0, to=1.0, increment=0.05,
                                    textvariable=self.min_conf, width=5,
                                    command=self._apply_min_conf)
        self.conf_box.pack(side=tk.LEFT, padx=(2, 0))
        self.conf_box.bind('<Return>', lambda _e: (self._apply_min_conf(), 'break')[1])
        self.conf_box.bind('<FocusOut>', lambda _e: self._apply_min_conf())

        table = ttk.Frame(outer)
        table.pack(fill=tk.BOTH, expand=True)
        cols = COLUMNS
        self.tree = ttk.Treeview(table, columns=cols, show='headings', selectmode='extended')
        heads = {'suggest': 'AI 建议', 'change': '改动',
                 'confidence': '置信度', 'reason': '改动原因'}
        for c in cols:
            self.tree.heading(c, text=heads[c])
            self.tree.column(c, width=BASE_COL_WIDTHS[c], minwidth=BASE_COL_WIDTHS[c],
                             anchor='w', stretch=(c in ('suggest', 'reason')))
        ysb = ttk.Scrollbar(table, orient=tk.VERTICAL, command=self.tree.yview)
        xsb = ttk.Scrollbar(table, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        ysb.grid(row=0, column=1, sticky='ns')
        xsb.grid(row=1, column=0, sticky='ew')
        table.grid_rowconfigure(0, weight=1, minsize=80)
        table.grid_rowconfigure(1, weight=0, minsize=16)
        table.columnconfigure(0, weight=1)
        self.tree.bind('<<TreeviewSelect>>', self._on_tree_select)
        self.tree.bind('<Button-3>', self._on_right_click)
        self.tree.bind('<Control-a>', self._select_all_event)
        self.tree.bind('<Double-1>', self._begin_edit_suggest)

        footer = ttk.Frame(outer)
        footer.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0), before=table)
        self.selection_var = tk.StringVar(value='')
        ttk.Label(footer, textvariable=self.selection_var, foreground='#666666',
                  anchor='e').pack(side=tk.RIGHT, padx=(8, 0))
        self.status = tk.StringVar(value='')
        ttk.Label(footer, textvariable=self.status, foreground='#555555',
                  anchor='w', justify='left', wraplength=820).pack(side=tk.LEFT, fill=tk.X, expand=True)

        for idx in self.indices:
            if 0 <= idx < len(editor.entries):
                e = editor.entries[idx]
                primary, secondary = self._entry_text_pair(editor, e)
                self.rows[idx] = {
                    'i': idx, 'start': e.get('start'), 'end': e.get('end'),
                    'primary': primary, 'original_primary': primary,
                    'secondary': secondary, 'original_secondary': secondary,
                    'suggestions': {'primary': {}, 'secondary': {}},
                    'display_suggest': {'primary': None, 'secondary': None},
                }
        self._refresh()
        self._restore_geometry()
        self.win.deiconify()
        self._apply_topmost()
        self.win.lift()
        self.win.after(60, self._reapply_geometry)
        self.win.after(260, self._reapply_geometry)
        self.win.after(400, self._mark_geometry_ready)

    @staticmethod
    def _norm(text):
        return re.sub(r'\s+', '', str(text or ''))

    def _sync_selection(self):
        try:
            self.selected = [int(x) for x in self.editor.tree.selection()
                             if str(x).isdigit()]
        except Exception:
            self.selected = []
        return self.selected

    def _scope_ids(self):
        mode = self.scope_var.get()
        if mode == '选中行':
            return [i for i in self.selected if i in self.rows]
        return sorted(self.rows)

    def _scope_label(self):
        return self.scope_var.get()

    def _scope_changed(self):
        try:
            app_config.set(SCOPE_PREF_KEY, _scope_pref_from_label(self.scope_var.get()))
        except Exception:
            pass
        self._sync_selection()
        self._refresh()

    def _reload_rows(self, ids=None):
        for i in (sorted(self.rows) if ids is None else ids):
            if not (0 <= i < len(self.editor.entries)):
                continue
            e = self.editor.entries[i]
            primary, secondary = self._entry_text_pair(self.editor, e)
            row = self.rows.get(i)
            if row is None:
                self.rows[i] = {
                    'i': i, 'start': e.get('start'), 'end': e.get('end'),
                    'primary': primary, 'original_primary': primary,
                    'secondary': secondary, 'original_secondary': secondary,
                    'suggestions': {'primary': {}, 'secondary': {}},
                }
                continue
            changed = (row.get('primary') != primary or
                       row.get('secondary') != secondary)
            row.update({'start': e.get('start'), 'end': e.get('end'),
                        'primary': primary, 'secondary': secondary})
            if changed:
                row['original_primary'] = primary
                row['original_secondary'] = secondary
                row['suggestions'] = {'primary': {}, 'secondary': {}}

    def _target(self):
        return self.target_var.get() if self.target_var.get() in ('primary', 'secondary') else 'primary'

    def _suggest(self, idx):
        return self.rows[idx]['suggestions'].get(self._target()) or {}

    def _has_change(self, idx):
        r = self.rows[idx]
        return (r['primary'] != r.get('original_primary', '') or
                r['secondary'] != r.get('original_secondary', '') or
                bool(self._suggest(idx)))

    @staticmethod
    def _diff_tokens(text):
        text = str(text or '')
        if re.search(r'[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]', text):
            return list(text)
        return re.findall(r'\S+|\s+', text)

    @staticmethod
    def _visible(text):
        return (str(text or '').replace('\n', '↵')
                .replace('\t', '⇥').replace(' ', '␠'))

    def _diff_data(self, old, new):
        old = str(old or '')
        new = str(new or '')
        a = self._diff_tokens(old)
        b = self._diff_tokens(new)
        sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
        old_parts, new_parts, changes = [], [], []
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == 'equal':
                chunk = ''.join(a[i1:i2])
                old_parts.append((chunk, ()))
                new_parts.append((chunk, ()))
                continue
            old_chunk = ''.join(a[i1:i2])
            new_chunk = ''.join(b[j1:j2])
            if not old_chunk and not new_chunk:
                continue
            n = len(changes)
            otag, ntag = f'chg_old_{n}', f'chg_new_{n}'
            if old_chunk:
                old_parts.append((old_chunk, (otag, 'del')))
            if new_chunk:
                new_parts.append((new_chunk, (ntag, 'ins')))
            changes.append({'old': old_chunk, 'new': new_chunk,
                            'old_tag': otag, 'new_tag': ntag})
        return {'old_parts': old_parts, 'new_parts': new_parts,
                'changes': changes}

    def _diff_text(self, old, new):
        data = self._diff_data(old, new)
        parts = []
        for n, ch in enumerate(data['changes'], 1):
            old = self._visible(ch['old'])
            new = self._visible(ch['new'])
            if not old:
                text = f'+{new}'
            elif not new:
                text = f'-{old}'
            else:
                text = f'{old}→{new}'
            parts.append(f'{n}. {text}')
        text = '；'.join(parts)
        return text[:500] + ('…' if len(text) > 500 else '')

    def _change_text(self, idx):
        s = self._suggest(idx)
        if not s:
            return ''
        target = self._target()
        old = self.rows[idx]['secondary'] if target == 'secondary' else self.rows[idx]['primary']
        data = self._diff_data(old, s.get('text', ''))
        changes = data['changes']
        if not changes:
            return ''
        parts = []
        for n, ch in enumerate(changes[:3], 1):
            old_v = self._visible(ch['old'])
            new_v = self._visible(ch['new'])
            if not old_v:
                text = f'+{new_v}'
            elif not new_v:
                text = f'-{old_v}'
            else:
                text = f'{old_v}→{new_v}'
            parts.append(f'{n}. {text}')
        if len(changes) > 3:
            parts.append(f'…另 {len(changes) - 3} 处')
        return '；'.join(parts)

    def _display_text(self, idx):
        r = self.rows.get(idx) or {}
        target = self._target()
        scratch = (r.get('display_suggest') or {}).get(target)
        if scratch is not None:
            return scratch
        return (self._suggest(idx) or {}).get('text', '')

    def _values(self, idx):
        s = self._suggest(idx)
        conf = f"{float(s.get('confidence', 0.0)):.0%}" if s else ''
        return (self._display_text(idx), self._change_text(idx), conf, s.get('reason', ''))

    def _tree_font(self):
        """取得 Treeview 实际使用的字体，供列宽测量使用。"""
        try:
            spec = ttk.Style(self.win).lookup('Treeview', 'font') or 'TkDefaultFont'
        except Exception:
            spec = 'TkDefaultFont'
        try:
            return tkfont.nametofont(spec, root=self.win)
        except Exception:
            pass
        try:
            return tkfont.Font(root=self.win, font=spec)
        except Exception:
            try:
                return tkfont.nametofont('TkDefaultFont', root=self.win)
            except Exception:
                return None

    def _fit_columns(self, ids=None):
        """按当前显示行扩展列的最小宽度，避免单元格文字被列宽裁掉。

        横向滚动条只滚动整列，不会滚动单元格内部的文字；因此列宽必须能
        容纳当前显示内容，总列宽超过可视区域后滚动条才有意义。
        """
        ids = self._filtered() if ids is None else list(ids)
        values = [(i, self._values(i)) for i in ids]
        font = self._tree_font()
        for pos, col in enumerate(COLUMNS):
            need = BASE_COL_WIDTHS[col]
            if font is not None:
                try:
                    widest = max(
                        (font.measure(str(vals[pos] or '')) for _, vals in values),
                        default=0)
                    need = max(need, int(widest) + 28)
                except Exception:
                    pass
            try:
                self.tree.column(col, width=need, minwidth=need)
            except tk.TclError:
                return

    def _copy_suggest(self, idx):
        text = self._display_text(idx)
        try:
            self.win.clipboard_clear()
            self.win.clipboard_append(text)
            self.status.set('已复制 AI 建议文本')
        except tk.TclError:
            pass

    def _begin_edit_suggest(self, event):
        row = self.tree.identify_row(event.y)
        col = self.tree.identify_column(event.x)
        if not row or col != '#1':
            return
        try:
            idx = int(row)
        except (TypeError, ValueError):
            return
        s = self._suggest(idx)
        if not s:
            return
        bbox = self.tree.bbox(row, col)
        if not bbox:
            return
        entry = tk.Entry(self.tree, font=('Microsoft YaHei UI', 10))
        entry.insert(0, self._display_text(idx))
        entry.select_range(0, 'end')
        entry.place(x=bbox[0], y=bbox[1], width=bbox[2], height=bbox[3])
        entry.focus_set()
        self._edit_entry = entry
        self._edit_row = idx

        def finish(save):
            if getattr(self, '_edit_entry', None) is not entry:
                return
            text = entry.get()
            try:
                entry.destroy()
            except tk.TclError:
                pass
            self._edit_entry = None
            if save and idx in self.rows:
                original = str(s.get('text') or '')
                scratch = None if text == original else text
                self.rows[idx].setdefault(
                    'display_suggest', {'primary': None, 'secondary': None}
                )[self._target()] = scratch
                try:
                    self.tree.item(row, values=self._values(idx))
                except tk.TclError:
                    pass
                self._fit_columns()
                self.status.set('已临时修改 AI 建议显示；采用仍使用原始 AI 建议')

        entry.bind('<Return>', lambda _e: (finish(True), 'break')[1])
        entry.bind('<Escape>', lambda _e: (finish(False), 'break')[1])
        entry.bind('<FocusOut>', lambda _e: finish(True))
        return 'break'

    def _apply_min_conf(self):
        try:
            value = max(0.0, min(1.0, float(self.min_conf.get())))
        except (TypeError, ValueError):
            value = 0.80
        self.min_conf.set(value)
        self._refresh()

    def _filtered(self):
        out = []
        scope_ids = set(self._scope_ids())
        for i in sorted(self.rows):
            if i not in scope_ids:
                continue
            s = self._suggest(i)
            if not s:
                continue
            if float(s.get('confidence', 0.0)) < float(self.min_conf.get()):
                continue
            out.append(i)
        return out

    @staticmethod
    def _model_text():
        try:
            cfg = subtitle_ai.config()
            return f'模型 {cfg.get("model", "") or "未设置"}'
        except Exception:
            return '模型 未设置'

    def jump_selected(self):
        sel = self.tree.selection()
        if not sel:
            self.status.set('请先选择一行')
            return
        if self.on_locate:
            try:
                self.on_locate(int(sel[0]))
            except (TypeError, ValueError):
                pass

    def open_translate(self):
        if self._busy:
            return
        if self.on_translate:
            self.on_translate()

    def _cache_video_key(self):
        try:
            key, _name = self.editor._learning_target_info()
            return key or 'default'
        except Exception:
            return 'default'

    def clear_cache(self, all_videos=False):
        if self._busy:
            return
        scope = 'proof'
        video_key = None if all_videos else self._cache_video_key()
        label = '全部影片' if all_videos else '当前影片'
        try:
            count, size = subtitle_ai.cache_info(scope, video_key)
        except Exception:
            count, size = 0, 0
        msg = (f'清除{label}的校对缓存？\n\n'
               f'当前 {count} 条，{size / 1024 / 1024:.1f} MB')
        if not messagebox.askyesno('清除校对缓存', msg, parent=self.win):
            return
        removed = subtitle_ai.clear_cache(scope, video_key)
        self.status.set(f'{label}校对缓存已清除：{removed} 条')

    def _save_quality(self):
        try:
            app_config.set('ai.proofread_quality', bool(self.quality_var.get()))
        except Exception:
            pass
        self._refresh()

    def _apply_topmost(self):
        try:
            value = bool(self.topmost_var.get())
            self.win.attributes('-topmost', value)
            if self._detail_win is not None and self._detail_win.winfo_exists():
                self._detail_win.attributes('-topmost', value)
            app_config.set('ai.proofread_topmost', value)
        except Exception:
            pass

    def _switch_target(self):
        self._refresh()

    def _refresh(self):
        target = self._target()
        self._sync_selection()
        filtered = self._filtered()
        self._fit_columns(filtered)
        scope_ids = self._scope_ids()
        scope = self._scope_label()
        changed = sum(1 for i in scope_ids if self._suggest(i))
        scope_n = len(scope_ids)
        quality = '开启思考' if self.quality_var.get() else '关闭思考'
        self.status.set(self._model_text() + ' · ' + quality + ' · ' + (
            f'校对{LABEL[target]} · {scope} {scope_n} 行：改动 {changed}，显示 {len(filtered)}'
            f'（置信度≥{float(self.min_conf.get()):.2f}）/ 共 {len(self.rows)} 行'
            if changed else
            f'校对{LABEL[target]} · {scope} {scope_n} 行：没有改动，共 {len(self.rows)} 行'))
        self._load_token = getattr(self, '_load_token', 0) + 1
        token = self._load_token
        self._suppress_locate = True
        try:
            self.tree.delete(*self.tree.get_children())
        except tk.TclError:
            return
        batch = 700

        def insert_more(pos):
            if token != getattr(self, '_load_token', 0):
                return
            try:
                if self._closed or not self.win.winfo_exists():
                    return
            except tk.TclError:
                return
            chunk = filtered[pos:pos + batch]
            for i in chunk:
                self.tree.insert('', 'end', iid=str(i), values=self._values(i))
            end = pos + len(chunk)
            if end < len(filtered):
                self.win.after(1, lambda p=end: insert_more(p))
            else:
                self.win.after_idle(lambda: setattr(self, '_suppress_locate', False))
        self._update_selection_info()

        insert_more(0)
        if not filtered:
            self._suppress_locate = False

    def _select_all_event(self, _event=None):
        self.select_all_candidates()
        return 'break'

    def select_all_candidates(self):
        if self._busy:
            return
        ids = [str(i) for i in self._filtered()]
        if not ids:
            self.status.set('当前没有可选的候选')
            return
        self._suppress_locate = True
        try:
            self.tree.selection_set(ids)
            self.tree.focus(ids[0])
            self.tree.see(ids[0])
        except tk.TclError:
            pass
        self.win.after_idle(lambda: setattr(self, '_suppress_locate', False))

    def _update_selection_info(self):
        try:
            n = len(self.tree.selection())
        except tk.TclError:
            n = 0
        self.selection_var.set(f'已选 {n} 行' if n else '')

    def _on_tree_select(self, _event=None):
        self._update_selection_info()
        if self._suppress_locate or self._closed:
            return
        sel = self.tree.selection()
        if sel and self.on_locate:
            try:
                self.on_locate(int(sel[0]))
            except (TypeError, ValueError):
                pass

    def _on_right_click(self, event):
        row = self.tree.identify_row(event.y)
        if not row:
            return
        self._suppress_locate = True
        selection = list(self.tree.selection())
        clicked_selected = row in selection
        try:
            if not clicked_selected:
                self.tree.selection_set(row)
            self.tree.focus(row)
        except tk.TclError:
            pass
        self.win.after_idle(lambda: setattr(self, '_suppress_locate', False))
        sel_ids = [int(x) for x in self.tree.selection() if str(x).isdigit()]
        multi = clicked_selected and len(sel_ids) > 1
        menu = tk.Menu(self.win, tearoff=0)
        menu.add_command(label='全选候选', command=self.select_all_candidates)
        menu.add_separator()
        menu.add_command(label='复制 AI 建议',
                         command=lambda r=row: self._copy_suggest(int(r)))
        menu.add_command(label='查看详情…', command=lambda r=row: self.show_detail(int(r)))
        menu.add_command(label='翻译整篇…', command=self.open_translate)
        menu.add_separator()
        if multi:
            menu.add_command(label=f'拒绝选中的 {len(sel_ids)} 条建议',
                             command=lambda ids=sel_ids: self.reject_suggestions(ids))
        else:
            menu.add_command(label='采用建议', command=lambda r=row: self.use_suggestion(int(r)))
            menu.add_command(label='拒绝建议', command=lambda r=row: self.reject_suggestion(int(r)))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def show_detail(self, idx):
        r = self.rows.get(idx)
        if not r:
            return
        active = self._target()
        s = self._suggest(idx)
        old = r['secondary'] if active == 'secondary' else r['primary']
        data = self._diff_data(old, s.get('text', '')) if s else {
            'old_parts': [(str(old), ())], 'new_parts': [(str(old), ())], 'changes': []
        }

        if self._detail_win is None or not self._detail_win.winfo_exists():
            win = tk.Toplevel(self.win)
            win.withdraw()
            win.title('校对详情')
            win.transient(self.win)
            try:
                from icon_manager import set_window_icon
                set_window_icon(win)
            except Exception:
                pass
            text = tk.Text(win, wrap='word', width=78, height=22, padx=14, pady=12,
                           spacing1=2, spacing3=2, relief='flat', borderwidth=0,
                           font=('Microsoft YaHei UI', 10))
            text.pack(fill=tk.BOTH, expand=True)
            text.tag_configure('del', foreground='#b00020', overstrike=True)
            text.tag_configure('ins', foreground='#0a7a0a', underline=True)
            text.tag_configure('cur', background='#fff1a8')
            bar = ttk.Frame(win)
            bar.pack(fill=tk.X, padx=10, pady=(0, 10))
            prev_btn = ttk.Button(bar, text='上一处', command=lambda: self._move_detail(-1))
            prev_btn.pack(side=tk.LEFT)
            next_btn = ttk.Button(bar, text='下一处', command=lambda: self._move_detail(1))
            next_btn.pack(side=tk.LEFT, padx=(6, 0))
            nav_var = tk.StringVar(value='')
            ttk.Label(bar, textvariable=nav_var, foreground='#555555').pack(
                side=tk.LEFT, padx=(12, 0))
            win.update_idletasks()
            w, h = max(680, win.winfo_reqwidth()), max(420, win.winfo_reqheight())
            try:
                px, py = self.win.winfo_rootx(), self.win.winfo_rooty()
                pw, ph = self.win.winfo_width(), self.win.winfo_height()
                x, y = px + max(0, (pw - w) // 2), py + max(0, (ph - h) // 2)
            except tk.TclError:
                x = y = 100
            win.geometry(f'{w}x{h}+{x}+{y}')
            win.deiconify()
            try:
                win.attributes('-topmost', bool(self.topmost_var.get()))
            except tk.TclError:
                pass
            self._detail_win, self._detail_text = win, text
            self._detail_prev, self._detail_next = prev_btn, next_btn
            self._detail_nav_var = nav_var
        else:
            win = self._detail_win
            text = self._detail_text

        self._detail_idx = idx
        self._detail_changes = data['changes']
        self._detail_change_index = 0
        text.config(state='normal')
        text.delete('1.0', 'end')
        text.insert('end', f'第 {idx + 1} 行（校对{LABEL[active]}）\n')
        if s:
            text.insert('end', f'置信度：{float(s.get("confidence", 0.0)):.0%}\n')
            text.insert('end', f'原因：{s.get("reason") or "无"}\n')
        text.insert('end', '\n原文：\n')
        for chunk, tags in data['old_parts']:
            if chunk:
                text.insert('end', chunk, tags)
        text.insert('end', '\n\n建议：\n')
        for chunk, tags in data['new_parts']:
            if chunk:
                text.insert('end', chunk, tags)
        text.insert('end', '\n\n改动：\n')
        if data['changes']:
            for n, ch in enumerate(data['changes'], 1):
                old_v = self._visible(ch['old']) or '∅'
                new_v = self._visible(ch['new']) or '∅'
                text.insert('end', f'{n}. {old_v} → {new_v}\n')
        else:
            text.insert('end', '无差异（或没有建议）\n')
        text.config(state='disabled')
        self._update_detail_nav()
        try:
            win.deiconify()
            win.lift()
            win.focus_force()
        except tk.TclError:
            pass

    def _update_detail_nav(self):
        changes = getattr(self, '_detail_changes', [])
        for tag in [t for ch in changes for t in (ch['old_tag'], ch['new_tag'])]:
            try:
                self._detail_text.tag_remove('cur', f'{tag}.first', f'{tag}.last')
            except tk.TclError:
                pass
        if not changes:
            self._detail_nav_var.set('无改动')
            self._detail_prev.config(state='disabled')
            self._detail_next.config(state='disabled')
            return
        index = max(0, min(getattr(self, '_detail_change_index', 0), len(changes) - 1))
        self._detail_change_index = index
        ch = changes[index]
        for tag in (ch['old_tag'], ch['new_tag']):
            try:
                self._detail_text.tag_add('cur', f'{tag}.first', f'{tag}.last')
            except tk.TclError:
                pass
        self._detail_nav_var.set(f'第 {index + 1}/{len(changes)} 处')
        state = 'normal' if len(changes) > 1 else 'disabled'
        self._detail_prev.config(state=state)
        self._detail_next.config(state=state)
        try:
            self._detail_text.see(f'{ch["old_tag"]}.first')
        except tk.TclError:
            try:
                self._detail_text.see(f'{ch["new_tag"]}.first')
            except tk.TclError:
                pass

    def _move_detail(self, delta):
        changes = getattr(self, '_detail_changes', [])
        if not changes:
            return
        self._detail_change_index = (getattr(self, '_detail_change_index', 0) + delta) % len(changes)
        self._update_detail_nav()

    def use_suggestion(self, idx):
        s = self._suggest(idx)
        if not s:
            return
        target = self._target()
        self.rows[idx][target] = s['text']
        self.rows[idx].setdefault('display_suggest', {})[target] = None
        self.rows[idx]['suggestions'][target] = {}
        self._refresh()

    def reject_suggestion(self, idx):
        target = self._target()
        self.rows[idx].setdefault('display_suggest', {})[target] = None
        self.rows[idx]['suggestions'][target] = {}
        self._refresh()

    def reject_suggestions(self, ids):
        target = self._target()
        n = 0
        for idx in ids:
            if idx in self.rows and self.rows[idx]['suggestions'].get(target):
                self.rows[idx].setdefault('display_suggest', {})[target] = None
                self.rows[idx]['suggestions'][target] = {}
                n += 1
        if n:
            self._refresh()
            self.status.set(f'已拒绝 {n} 条建议')
        else:
            self.status.set('选中的行没有可拒绝的建议')

    def _run(self):
        if self._busy:
            return
        if not subtitle_ai.configured():
            messagebox.showwarning('AI 校对', '请先在 设置 → AI 填写 API Key、Base URL 和模型。', parent=self.win)
            return
        target = self._target()
        self._sync_selection()
        self._reload_rows()
        ids = self._scope_ids()
        rows = [{'i': i, 'text': str(self.rows[i][target] or '')}
                for i in ids if str(self.rows[i][target] or '').strip()]
        all_rows = [{'i': i, 'text': str(self.rows[i][target] or '')}
                    for i in sorted(self.rows) if str(self.rows[i][target] or '').strip()]
        if not rows:
            self.status.set(f'没有可校对的{LABEL[target]}')
            return
        self._stop.clear()
        self._busy = True
        self.btn_proof.config(state='disabled')
        self.btn_apply.config(state='disabled')
        self.status.set(f'校对{LABEL[target]}中…')
        total = len(rows)

        def progress(done, _total):
            self._after(lambda: self.status.set(f'校对{LABEL[target]}中 {done}/{total}'))

        try:
            language = str(self.editor._web_language_hint() or '')
        except Exception:
            language = ''

        def worker():
            try:
                result = subtitle_ai.proofread_rows(rows, target=target, all_rows=all_rows,
                                                    progress=progress,
                                                    should_stop=self._stop.is_set,
                                                    quality=bool(self.quality_var.get()),
                                                    language=language,
                                                    video_key=self._cache_video_key())
                for item_row in rows:
                    i = int(item_row['i'])
                    if i in self.rows:
                        self.rows[i]['suggestions'][target] = {}
                for i, item in result.items():
                    if i in self.rows:
                        self.rows[i].setdefault('display_suggest', {})[target] = None
                        self.rows[i]['suggestions'][target] = {
                            'text': str(item.get('text') or ''),
                            'confidence': float(item.get('confidence', 0.5)),
                            'reason': str(item.get('reason') or ''),
                        }
                self._after(self._finish)
            except Exception as exc:
                msg = str(exc)[:300]
                self._after(lambda: self._fail(msg))
        threading.Thread(target=worker, daemon=True).start()

    def _after(self, fn):
        if not self._closed:
            try:
                self.win.after(0, fn)
            except tk.TclError:
                pass

    def _finish(self):
        self._busy = False
        self.btn_proof.config(state='normal')
        self.btn_apply.config(state='normal')
        self._refresh()

    def _fail(self, message):
        self._busy = False
        self.btn_proof.config(state='normal')
        self.btn_apply.config(state='normal')
        messagebox.showerror('AI 校对', message, parent=self.win)

    def apply_suggestions(self):
        if self._busy:
            return
        target = self._target()
        sel = [int(x) for x in self.tree.selection() if str(x).isdigit()]
        filtered = self._filtered()
        if self.scope_var.get() == '选中行':
            filtered = [i for i in filtered if i in self.selected]
        idxs = sel or filtered
        targets = [i for i in idxs if self._suggest(i) and
                   float(self._suggest(i).get('confidence', 0.0)) >= float(self.min_conf.get())]
        if not targets:
            self.status.set('没有可应用的建议')
            return
        if not messagebox.askyesno('AI 校对', f'将采用并应用 {len(targets)} 行{LABEL[target]}建议，是否继续？', parent=self.win):
            return
        changes = []
        for i in targets:
            r = self.rows[i]
            r[target] = self._suggest(i)['text']
            r.setdefault('display_suggest', {})[target] = None
            r['suggestions'][target] = {}
            changes.append((i, r.get('start'), r.get('end'), r['primary'], r['secondary']))
        if self.on_apply and changes:
            self.on_apply(changes)
        self._refresh()
        self.status.set(f'已应用 {len(changes)} 行{LABEL[target]}（Ctrl+Z 可撤销）')

    def _mark_geometry_ready(self):
        self._geometry_ready = True

    def _on_configure(self, _event=None):
        if not getattr(self, '_geometry_ready', False) or self._closed:
            return
        try:
            if self._geometry_job is not None:
                self.win.after_cancel(self._geometry_job)
            self._geometry_job = self.win.after(450, self._save_geometry)
        except tk.TclError:
            pass

    def _restore_geometry(self):
        try:
            g = json.loads(GEOM_PATH.read_text(encoding='utf-8'))
            if all(k in g for k in ('x', 'y', 'w', 'h')):
                w = max(840, int(g['w']))
                h = max(400, int(g['h']))
                x = int(g['x'])
                y = int(g['y'])
                if g.get('outer'):
                    self._geom_target = (x, y, w, h)
                else:
                    # 旧文件保存的是客户区大小；显示后按当前外框补上边框。
                    self._geom_target = ('legacy', x, y, w, h)
                self.win.geometry(f'{w}x{h}+{x}+{y}')
                return
        except Exception:
            pass
        p = self.editor.win
        pw, ph = max(1, p.winfo_width()), max(1, p.winfo_height())
        w = min(1100, max(840, pw - 180))
        h = min(680, max(400, ph - 140))
        x = p.winfo_rootx() + max(0, (pw - w) // 2)
        y = p.winfo_rooty() + max(0, (ph - h) // 2)
        self._geom_target = (x, y, w, h)
        self.win.geometry(f'{w}x{h}+{x}+{y}')

    def _reapply_geometry(self):
        try:
            target = getattr(self, '_geom_target', None)
            if not target or not self.win.winfo_exists():
                return
            if target[0] == 'legacy':
                _, x, y, w, h = target
                self.win.geometry(f'{w}x{h}+{x}+{y}')
                self.win.update_idletasks()
                _, _, ow, oh = win_geom.outer_rect(self.win)
                win_geom.set_outer_rect(self.win, x, y, ow, oh)
                self._geom_target = (x, y, ow, oh)
            else:
                win_geom.set_outer_rect(self.win, *target)
        except Exception:
            pass

    def _save_geometry(self):
        self._geometry_job = None
        try:
            if self.win.state() != 'normal':
                return
            self.win.update_idletasks()
            x, y, w, h = win_geom.outer_rect(self.win)
            GEOM_PATH.parent.mkdir(parents=True, exist_ok=True)
            GEOM_PATH.write_text(json.dumps({
                'x': x, 'y': y, 'w': w, 'h': h, 'outer': True}), encoding='utf-8')
        except Exception:
            pass

    def ai_proofread(self):
        self._run()

    def close(self):
        if self._closed:
            return
        try:
            app_config.set('ai.proofread_quality', bool(self.quality_var.get()))
            app_config.set('ai.proofread_topmost', bool(self.topmost_var.get()))
        except Exception:
            pass
        self._stop.set()
        self._save_geometry()
        self._closed = True
        try:
            self.win.destroy()
        except tk.TclError:
            pass
