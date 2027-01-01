# -*- coding: utf-8 -*-
"""非模态 AI 整篇翻译窗口：只写译文，不改原文和时间轴。"""
from __future__ import annotations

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

GEOM_PATH = settings_path('subtitle_translate_window.json')
COLUMNS = ('primary', 'secondary', 'status')
BASE_COL_WIDTHS = {'primary': 420, 'secondary': 420, 'status': 90}


class SubtitleTranslateDialog:

    @staticmethod
    def _entry_text_pair(editor, entry):
        """Read separate original/translation fields; fall back to old model."""
        text = str(entry.get('text') or '')
        if 'translation' in entry and '\n' not in text:
            return text, str(entry.get('translation') or '')
        return editor._split_text(text)

    def __init__(self, editor, indices, selected_indices=None, on_apply=None, on_locate=None):
        self.editor = editor
        self.indices = list(indices)
        self.selected = list(selected_indices or [])
        self.on_apply = on_apply
        self.on_locate = on_locate
        self.rows = {}
        self._closed = False
        self._busy = False
        self._stop = threading.Event()
        self._suppress_locate = True
        self._geometry_job = None
        self._geometry_ready = False
        self.topmost_var = tk.BooleanVar(
            value=bool(app_config.get('ai.translate_topmost', True)))
        try:
            if app_config.get('ai.translate_quality', None) is None:
                app_config.set('ai.translate_quality', True)
        except Exception:
            pass
        self.quality_var = tk.BooleanVar(value=bool(app_config.get('ai.translate_quality', True)))
        self.number_warnings = set()

        self.win = tk.Toplevel(editor.win)
        self.win.withdraw()
        self.win.title('AI 翻译')
        self.win.minsize(760, 400)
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
        ttk.Label(outer, text='整篇翻译只写入译文列，不改原文和时间轴；应用后可 Ctrl+Z 撤销。',
                  foreground='#666666').pack(anchor='w', pady=(0, 6))

        top = ttk.Frame(outer)
        top.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(top, text='范围：').pack(side=tk.LEFT)
        self.scope_var = tk.StringVar(value='选中行' if self.selected else '全部字幕')
        self.scope_box = ttk.Combobox(top, textvariable=self.scope_var, state='readonly',
                                      width=12, values=('全部字幕', '选中行'))
        self.scope_box.pack(side=tk.LEFT)
        self.scope_box.bind('<<ComboboxSelected>>', lambda _e: self._scope_changed())
        ttk.Label(top, text='目标语言：中文（简体）').pack(side=tk.LEFT, padx=(12, 0))
        self.skip_existing = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text='跳过已有译文', variable=self.skip_existing).pack(side=tk.LEFT, padx=(12, 0))
        ttk.Checkbutton(top, text='置顶', variable=self.topmost_var,
                        command=self._apply_topmost).pack(side=tk.LEFT, padx=(12, 0))
        ttk.Checkbutton(top, text='开启思考', variable=self.quality_var,
                        command=self._save_quality).pack(side=tk.LEFT, padx=(8, 0))

        bar = ttk.Frame(outer)
        bar.pack(fill=tk.X, pady=(0, 6))
        self.btn_start = ttk.Button(bar, text='开始翻译', command=self.start)
        self.btn_start.pack(side=tk.LEFT)
        self.btn_stop = ttk.Button(bar, text='停止', command=self._stop.set, state='disabled')
        self.btn_stop.pack(side=tk.LEFT, padx=(6, 0))
        self.btn_apply = ttk.Button(bar, text='应用译文', command=self.apply)
        self.btn_apply.pack(side=tk.LEFT, padx=(6, 0))
        self.btn_clear = ttk.Button(bar, text='清除缓存', command=self.clear_cache)
        self.btn_clear.pack(side=tk.LEFT, padx=(6, 0))
        self.btn_clear.bind('<Button-3>', lambda _e: self.clear_cache(all_videos=True))

        table = ttk.Frame(outer)
        table.pack(fill=tk.BOTH, expand=True)
        cols = COLUMNS
        self.tree = ttk.Treeview(table, columns=cols, show='headings', selectmode='extended')
        heads = {'primary': '原文', 'secondary': '译文', 'status': '状态'}
        for c in cols:
            self.tree.heading(c, text=heads[c])
            self.tree.column(c, width=BASE_COL_WIDTHS[c], minwidth=BASE_COL_WIDTHS[c],
                             anchor='w', stretch=(c in ('primary', 'secondary')))
        ysb = ttk.Scrollbar(table, orient=tk.VERTICAL, command=self.tree.yview)
        xsb = ttk.Scrollbar(table, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        ysb.grid(row=0, column=1, sticky='ns')
        xsb.grid(row=1, column=0, sticky='ew')
        table.grid_rowconfigure(0, weight=1, minsize=80)
        table.grid_rowconfigure(1, weight=0, minsize=16)
        table.columnconfigure(0, weight=1)
        self.tree.tag_configure('warn', background='#fff4d6')
        self.tree.bind('<<TreeviewSelect>>', self._on_select)
        self.tree.bind('<Control-a>', self._select_all_event)

        footer = ttk.Frame(outer)
        footer.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0), before=table)
        self.selection_var = tk.StringVar(value='')
        ttk.Label(footer, textvariable=self.selection_var, foreground='#666666',
                  anchor='e').pack(side=tk.RIGHT, padx=(8, 0))
        self.status = tk.StringVar(value='')
        ttk.Label(footer, textvariable=self.status, foreground='#555555',
                  anchor='w', justify='left', wraplength=900).pack(side=tk.LEFT, fill=tk.X, expand=True)

        for idx in self.indices:
            if 0 <= idx < len(editor.entries):
                e = editor.entries[idx]
                primary, secondary = self._entry_text_pair(editor, e)
                self.rows[idx] = {
                    'i': idx, 'start': e.get('start'), 'end': e.get('end'),
                    'primary': primary, 'secondary': secondary,
                    'original_secondary': secondary, 'status': '',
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

    def _cache_video_key(self):
        try:
            key, _name = self.editor._learning_target_info()
            return key or 'default'
        except Exception:
            return 'default'

    def clear_cache(self, all_videos=False):
        if self._busy:
            return
        scope = 'translate'
        video_key = None if all_videos else self._cache_video_key()
        label = '全部影片' if all_videos else '当前影片'
        try:
            count, size = subtitle_ai.cache_info(scope, video_key)
        except Exception:
            count, size = 0, 0
        msg = (f'清除{label}的翻译缓存？\n\n'
               f'当前 {count} 条，{size / 1024 / 1024:.1f} MB')
        if not messagebox.askyesno('清除翻译缓存', msg, parent=self.win):
            return
        removed = subtitle_ai.clear_cache(scope, video_key)
        self.status.set(f'{label}翻译缓存已清除：{removed} 条')

    def _save_quality(self):
        try:
            app_config.set('ai.translate_quality', bool(self.quality_var.get()))
        except Exception:
            pass
        self._refresh()

    def _apply_topmost(self):
        try:
            value = bool(self.topmost_var.get())
            self.win.attributes('-topmost', value)
            app_config.set('ai.translate_topmost', value)
        except Exception:
            pass

    def _values(self, idx):
        r = self.rows[idx]
        return (r['primary'], r['secondary'], r['status'])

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
        """按当前显示行扩展列的最小宽度，避免译文/原文被列宽裁掉。"""
        ids = self._scope_ids() if ids is None else list(ids)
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
                    'primary': primary, 'secondary': secondary,
                    'original_secondary': secondary, 'status': '',
                }
                continue
            changed = (row.get('primary') != primary or
                       row.get('secondary') != secondary)
            row.update({'start': e.get('start'), 'end': e.get('end'),
                        'primary': primary, 'secondary': secondary})
            if changed:
                row['original_secondary'] = secondary
                row['status'] = ''
                self.number_warnings.discard(i)

    def _targets(self):
        ids = self._scope_ids()
        if self.skip_existing.get():
            ids = [i for i in ids if not self.rows[i]['secondary'].strip()]
        return ids

    def _refresh(self):
        self._sync_selection()
        self._load_token = getattr(self, '_load_token', 0) + 1
        token = self._load_token
        self._suppress_locate = True
        try:
            self.tree.delete(*self.tree.get_children())
        except tk.TclError:
            return
        all_rows = self._scope_ids()
        self._fit_columns(all_rows)
        scope = self._scope_label()
        done = sum(1 for i in all_rows if self.rows[i]['secondary'].strip())
        scope_n = len(all_rows)
        summary = ''
        if getattr(self, '_last_summary', None):
            summary = (' · 本次：已翻译 {translated}，失败 {failed}，空原文 {empty}'
                       .format(**self._last_summary))
        quality = '开启思考' if self.quality_var.get() else '关闭思考'
        self.status.set(self._model_text() + ' · ' + quality + ' · ' +
                        f'范围：{scope} {scope_n} 行 · 已有译文 {done} / 共 {scope_n} 行'
                        + summary)

        def insert_more(pos):
            if token != getattr(self, '_load_token', 0):
                return
            try:
                if self._closed or not self.win.winfo_exists():
                    return
            except tk.TclError:
                return
            chunk = all_rows[pos:pos + 700]
            for i in chunk:
                tags = ('warn',) if i in self.number_warnings else ()
                self.tree.insert('', 'end', iid=str(i), values=self._values(i), tags=tags)
            end = pos + len(chunk)
            if end < len(all_rows):
                self.win.after(1, lambda p=end: insert_more(p))
            else:
                self.win.after_idle(lambda: setattr(self, '_suppress_locate', False))
            self._update_selection_info()

        insert_more(0)
        if not all_rows:
            self._suppress_locate = False

    def _select_all_event(self, _event=None):
        self.select_all_changes()
        return 'break'

    def _update_selection_info(self):
        try:
            n = len(self.tree.selection())
        except tk.TclError:
            n = 0
        self.selection_var.set(f'已选 {n} 行' if n else '')

    def _changed_ids(self):
        ids = []
        for i in self._scope_ids():
            r = self.rows.get(i)
            if r and r['secondary'] != r.get('original_secondary', ''):
                ids.append(str(i))
        return ids

    def select_all_changes(self):
        if self._busy:
            return
        ids = self._changed_ids()
        if not ids:
            self.status.set('当前没有可应用的译文')
            return
        self._suppress_locate = True
        try:
            self.tree.selection_set(ids)
            self.tree.focus(ids[0])
            self.tree.see(ids[0])
        except tk.TclError:
            pass
        self.win.after_idle(lambda: setattr(self, '_suppress_locate', False))
        self._update_selection_info()

    def _on_select(self, _event=None):
        self._update_selection_info()
        if self._suppress_locate or self._closed or not self.on_locate:
            return
        sel = self.tree.selection()
        if sel:
            try:
                self.on_locate(int(sel[0]))
            except (TypeError, ValueError):
                pass

    def start(self):
        if self._busy:
            return
        if not subtitle_ai.configured():
            messagebox.showwarning('AI 翻译', '请先在 设置 → AI 填写 API Key、Base URL 和模型。', parent=self.win)
            return
        self._sync_selection()
        self._reload_rows()
        ids = self._targets()
        if not ids:
            messagebox.showinfo('AI 翻译', '当前范围没有需要翻译的字幕。', parent=self.win)
            return
        if not messagebox.askyesno('AI 翻译', f'将把 {len(ids)} 条字幕翻译成中文，是否继续？', parent=self.win):
            return
        empty_ids = [i for i in ids if not str(self.rows[i]['primary'] or '').strip()]
        for i in empty_ids:
            self.rows[i]['status'] = '原文为空，跳过'
        rows = [{'i': i, 'text': self.rows[i]['primary']} for i in ids if self.rows[i]['primary'].strip()]
        all_rows = [{'i': i, 'text': self.rows[i]['primary']}
                    for i in sorted(self.rows) if self.rows[i]['primary'].strip()]
        if not rows:
            self.status.set(f'没有可翻译的原文（空原文 {len(empty_ids)} 行）')
            return
        self._stop.clear()
        self.number_warnings = set()
        self._busy = True
        self.btn_start.config(state='disabled')
        self.btn_stop.config(state='normal')
        self.btn_apply.config(state='disabled')
        self.status.set('翻译中…')
        total = len(rows)

        def progress(done, _total):
            self._after(lambda: self.status.set(f'翻译中 {done}/{total}'))

        def worker():
            try:
                result, failed = subtitle_ai.translate_rows(
                    rows, all_rows=all_rows, progress=progress,
                    should_stop=self._stop.is_set,
                    quality=bool(self.quality_var.get()),
                    video_key=self._cache_video_key())
                for i, text in result.items():
                    if i in self.rows:
                        self.rows[i]['secondary'] = str(text)
                        issue = subtitle_ai.translation_number_issue(
                            self.rows[i]['primary'], str(text))
                        if issue:
                            self.rows[i]['status'] = '数字待核对'
                            self.number_warnings.add(i)
                        else:
                            self.rows[i]['status'] = '已翻译'
                failed_set = set(int(i) for i in failed)
                for i in failed_set:
                    if i in self.rows:
                        self.rows[i]['status'] = '翻译失败'
                self._last_summary = {
                    'translated': len(result), 'failed': len(failed_set),
                    'warn': len(self.number_warnings), 'empty': len(empty_ids),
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
        self.btn_start.config(state='normal')
        self.btn_stop.config(state='disabled')
        self.btn_apply.config(state='normal')
        self._refresh()

    def _fail(self, message):
        self._busy = False
        self.btn_start.config(state='normal')
        self.btn_stop.config(state='disabled')
        self.btn_apply.config(state='normal')
        messagebox.showerror('AI 翻译', message, parent=self.win)

    def apply(self):
        if self._busy:
            return
        self._sync_selection()
        sel = [int(x) for x in self.tree.selection() if str(x).isdigit()]
        if not sel:
            self.status.set('请先选择要应用的行（Ctrl+A 可全选）')
            return
        scope_ids = set(self._scope_ids())
        changes = []
        for i in sel:
            if i not in scope_ids:
                continue
            r = self.rows.get(i)
            if r and r['secondary'] != r.get('original_secondary', ''):
                changes.append((i, r.get('start'), r.get('end'), r['primary'], r['secondary']))
        if not changes:
            self.status.set('选中的行没有可应用的译文')
            return
        warn_n = sum(1 for i, *_rest in changes if i in self.number_warnings)
        if warn_n and not messagebox.askyesno(
                '数字待核对',
                f'有 {warn_n} 行数字/时间与原文不一致。\n'
                '译文已保留，应用后仍可手动修改。\n是否继续应用？',
                parent=self.win):
            return
        if self.on_apply:
            self.on_apply(changes)
        for i, *_rest in changes:
            self.rows[i]['original_secondary'] = self.rows[i]['secondary']
            self.rows[i]['status'] = ('已应用·待核对'
                                     if i in self.number_warnings else '已应用')
        self._refresh()
        self.status.set(f'已应用 {len(changes)} 行译文（Ctrl+Z 可撤销）')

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
                w = max(760, int(g['w']))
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
        w = min(1100, max(760, pw - 180))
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

    def close(self):
        if self._closed:
            return
        try:
            app_config.set('ai.translate_quality', bool(self.quality_var.get()))
            app_config.set('ai.translate_topmost', bool(self.topmost_var.get()))
        except Exception:
            pass
        self._stop.set()
        self._save_geometry()
        self._closed = True
        try:
            self.win.destroy()
        except tk.TclError:
            pass
