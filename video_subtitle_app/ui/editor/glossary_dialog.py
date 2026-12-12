# -*- coding: utf-8 -*-
"""AI 术语库：设置 → AI 的小入口。"""
from __future__ import annotations

import csv
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from config.settings import app_config


class GlossaryDialog:
    def __init__(self, parent, on_saved=None):
        self.parent = parent
        self.on_saved = on_saved
        self.rows = []
        self.win = tk.Toplevel(parent)
        self.win.withdraw()
        self.win.title('AI 术语库')
        self.win.transient(parent)
        self.win.minsize(680, 420)
        try:
            from icon_manager import set_window_icon
            set_window_icon(self.win)
        except Exception:
            pass
        self.win.bind('<Escape>', lambda _e: self.close())
        self.win.bind('<Control-s>', lambda _e: (self.save(), 'break')[1])
        self.win.protocol('WM_DELETE_WINDOW', self.close)

        outer = ttk.Frame(self.win, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)
        ttk.Label(outer, text='翻译时优先使用目标术语；目标术语留空时该条不参与翻译。',
                  foreground='#666666').pack(anchor='w', pady=(0, 8))

        table = ttk.Frame(outer)
        table.pack(fill=tk.BOTH, expand=True)
        cols = ('source', 'target')
        self.tree = ttk.Treeview(table, columns=cols, show='headings', selectmode='extended')
        self.tree.heading('source', text='源术语')
        self.tree.heading('target', text='目标术语')
        self.tree.column('source', width=260, anchor='w', stretch=True)
        self.tree.column('target', width=340, anchor='w', stretch=True)
        ysb = ttk.Scrollbar(table, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ysb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind('<Delete>', lambda _e: self.delete_selected())
        self.tree.bind('<Double-1>', self._fill_from_selected)

        edit = ttk.Frame(outer)
        edit.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(edit, text='源术语：').pack(side=tk.LEFT)
        self.source_var = tk.StringVar()
        self.source_entry = ttk.Entry(edit, textvariable=self.source_var, width=24)
        self.source_entry.pack(side=tk.LEFT)
        ttk.Label(edit, text='目标术语：').pack(side=tk.LEFT, padx=(10, 0))
        self.target_var = tk.StringVar()
        self.target_entry = ttk.Entry(edit, textvariable=self.target_var, width=30)
        self.target_entry.pack(side=tk.LEFT)
        ttk.Button(edit, text='添加/更新', command=self.add).pack(side=tk.LEFT, padx=(10, 0))

        bar = ttk.Frame(outer)
        bar.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(bar, text='删除选中', command=self.delete_selected).pack(side=tk.LEFT)
        ttk.Button(bar, text='导入…', command=self.import_file).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(bar, text='导出…', command=self.export_file).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(bar, text='保存', command=self.save).pack(side=tk.LEFT, padx=(18, 0))
        self.status = tk.StringVar(value='')
        ttk.Label(bar, textvariable=self.status, foreground='#555555').pack(side=tk.LEFT, padx=(10, 0))

        self._load()
        self._center()
        self.win.deiconify()
        self.win.lift()

    @staticmethod
    def _is_header(source, target):
        src = str(source or '').strip().lower()
        dst = str(target or '').strip().lower()
        return ((src in ('source', '源术语') and dst in ('target', '目标术语'))
                or (src == 'source' and dst == 'target'))

    def _fill_from_selected(self, event=None):
        row = self.tree.identify_row(event.y) if event is not None else ''
        if not row:
            sel = self.tree.selection()
            row = sel[0] if sel else ''
        if not row or not str(row).isdigit():
            return
        idx = int(row)
        if not (0 <= idx < len(self.rows)):
            return
        item = self.rows[idx]
        self.source_var.set(item['source'])
        self.target_var.set(item['target'])
        try:
            self.source_entry.focus_set()
            self.source_entry.selection_range(0, 'end')
        except tk.TclError:
            pass
        self.status.set('已填入下方输入框，修改后点“添加/更新”')

    def _load(self):
        raw = app_config.get('ai.glossary', []) or []
        self.rows = []
        for item in raw:
            if isinstance(item, dict):
                source = str(item.get('source', '') or '').strip()
                target = str(item.get('target', '') or '').strip()
            else:
                continue
            if source and not self._is_header(source, target):
                self.rows.append({'source': source, 'target': target})
        self._refresh()

    def _refresh(self):
        self.tree.delete(*self.tree.get_children())
        for n, item in enumerate(self.rows):
            self.tree.insert('', 'end', iid=str(n), values=(item['source'], item['target']))
        self.status.set(f'共 {len(self.rows)} 条')

    def add(self):
        source = self.source_var.get().strip()
        target = self.target_var.get().strip()
        if not source:
            messagebox.showwarning('AI 术语库', '源术语不能为空。', parent=self.win)
            return
        for item in self.rows:
            if item['source'] == source:
                item['target'] = target
                break
        else:
            self.rows.append({'source': source, 'target': target})
        self.source_var.set('')
        self.target_var.set('')
        self._refresh()

    def delete_selected(self):
        sel = sorted((int(x) for x in self.tree.selection() if str(x).isdigit()), reverse=True)
        for i in sel:
            if 0 <= i < len(self.rows):
                self.rows.pop(i)
        self._refresh()

    def import_file(self):
        path = filedialog.askopenfilename(
            parent=self.win, title='导入术语库',
            filetypes=[('文本/CSV', '*.txt *.tsv *.csv'), ('所有文件', '*.*')])
        if not path:
            return
        added = 0
        try:
            with open(path, 'r', encoding='utf-8-sig', errors='replace') as f:
                for line in f:
                    line = line.rstrip('\n\r')
                    if not line or line.startswith('#'):
                        continue
                    if '\t' in line:
                        source, target = line.split('\t', 1)
                    elif '=' in line:
                        source, target = line.split('=', 1)
                    elif ',' in line:
                        source, target = line.split(',', 1)
                    else:
                        continue
                    source, target = source.strip(), target.strip()
                    if not source or self._is_header(source, target):
                        continue
                    for item in self.rows:
                        if item['source'] == source:
                            item['target'] = target
                            break
                    else:
                        self.rows.append({'source': source, 'target': target})
                    added += 1
        except OSError as exc:
            messagebox.showerror('AI 术语库', f'导入失败：{exc}', parent=self.win)
            return
        self._refresh()
        self.status.set(f'已导入 {added} 条，点“保存”生效')

    def export_file(self):
        path = filedialog.asksaveasfilename(
            parent=self.win, title='导出术语库', defaultextension='.tsv',
            filetypes=[('TSV', '*.tsv'), ('CSV', '*.csv'), ('所有文件', '*.*')])
        if not path:
            return
        try:
            with open(path, 'w', encoding='utf-8-sig', newline='') as f:
                w = csv.writer(f, delimiter='\t' if path.lower().endswith('.tsv') else ',')
                w.writerow(['source', 'target'])
                for item in self.rows:
                    w.writerow([item['source'], item['target']])
        except OSError as exc:
            messagebox.showerror('AI 术语库', f'导出失败：{exc}', parent=self.win)
            return
        self.status.set(f'已导出 {len(self.rows)} 条')

    def save(self):
        app_config.set('ai.glossary', [dict(x) for x in self.rows])
        if self.on_saved:
            self.on_saved()
        self.status.set('已保存')
        self.win.after(700, self.close)

    def _center(self):
        self.win.update_idletasks()
        try:
            px, py = self.parent.winfo_rootx(), self.parent.winfo_rooty()
            pw, ph = self.parent.winfo_width(), self.parent.winfo_height()
            w, h = max(680, self.win.winfo_reqwidth()), max(420, self.win.winfo_reqheight())
            x = px + max(0, (pw - w) // 2)
            y = py + max(0, (ph - h) // 2)
        except tk.TclError:
            w, h, x, y = 760, 500, 120, 120
        self.win.geometry(f'{w}x{h}+{x}+{y}')

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
