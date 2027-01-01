#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""字幕时间重叠列表与导出确认窗口。

列表窗口是非模态的：打开后仍可操作编辑器/波形；定位后窗口保持打开。
确认窗口是模态的，使用程序自定义图标，默认返回修改。
"""
from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk

try:
    from icon_manager import set_window_icon
except Exception:
    def set_window_icon(window, *args, **kwargs):
        pass


def _scale_px(value):
    try:
        from ui.dpi import scale_px
        return scale_px(int(value))
    except Exception:
        return int(value)


def _ui_scale():
    try:
        from ui.dpi import ui_scale
        return float(ui_scale())
    except Exception:
        return 1.0


def _fmt(value):
    try:
        from core import srt_io
        return srt_io.format_time(float(value)).replace(',', '.')
    except Exception:
        try:
            return f"{float(value):.3f}s"
        except (TypeError, ValueError):
            return '--'


def _scale_coord(value):
    try:
        from ui.dpi import scale_coord
        return scale_coord(int(value))
    except Exception:
        return int(value)


def _clamp_geometry(parent, saved, default_w, default_h, min_w=600, min_h=320):
    """返回首次显示/恢复用的几何字符串。

    有记录且窗口仍落在任一显示器内就原样恢复（含负坐标副屏，不再缩小/挪回主屏）；
    首次打开或记录位置已不在屏幕内时，居中于父窗口并限制在当前屏幕内。
    """
    sw, sh = parent.winfo_screenwidth(), parent.winfo_screenheight()
    w, h = _scale_px(default_w), _scale_px(default_h)
    min_w, min_h = _scale_px(min_w), _scale_px(min_h)
    try:
        from ui.dpi import parse_geometry, geometry_visible
        parsed = parse_geometry(saved)
    except Exception:
        parsed = geometry_visible = None
    if parsed:
        try:
            pw_ = max(min_w, _scale_px(parsed[0]))
            ph_ = max(min_h, _scale_px(parsed[1]))
            px_ = _scale_coord(parsed[2])
            py_ = _scale_coord(parsed[3])
            if geometry_visible is not None and geometry_visible(parent, px_, py_, pw_, ph_):
                return f'{pw_}x{ph_}+{px_}+{py_}'
            # 记录的位置失效（例如副屏已拔掉）：保留记住的大小，但居中显示
            w, h = pw_, ph_
        except Exception:
            pass
    w = max(min_w, min(int(w), max(min_w, sw - 40)))
    h = max(min_h, min(int(h), max(min_h, sh - 80)))
    try:
        parent.update_idletasks()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        ppx, ppy = parent.winfo_rootx(), parent.winfo_rooty()
        if pw <= 1 or ph <= 1:
            x = max(0, (sw - w) // 2)
            y = max(0, (sh - h) // 2)
        else:
            x = max(0, ppx + (pw - w) // 2)
            y = max(0, ppy + (ph - h) // 2)
    except tk.TclError:
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
    x = max(0, min(int(x), max(0, sw - w)))
    y = max(0, min(int(y), max(0, sh - h)))
    return f'{w}x{h}+{x}+{y}'


class OverlapDialog:
    """字幕重叠列表，不阻塞主编辑窗口。"""

    def __init__(self, master, items, on_locate, on_refresh=None,
                 on_close=None, geometry='', on_geometry=None, topmost=True):
        self.master = master
        self.on_locate = on_locate
        self.on_refresh = on_refresh
        self.on_close = on_close
        self.on_geometry = on_geometry
        self._items = []
        self._closed = False
        self._geom_job = None
        self._allow_geom_save = False

        self.win = tk.Toplevel(master)
        self.win.withdraw()
        self.win.title('字幕时间重叠')
        try:
            self.win.minsize(_scale_px(600), _scale_px(320))
        except tk.TclError:
            pass
        try:
            set_window_icon(self.win)
        except Exception:
            pass
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self.win.bind('<Escape>', lambda _e: self.close())
        self.win.bind('<Configure>', self._schedule_geometry_save, add='+')

        # 用 grid 固定底部按钮行：窗口再小，表格先收缩，按钮不会被表格盖住。
        outer = ttk.Frame(self.win, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)

        head = ttk.Frame(outer)
        head.grid(row=0, column=0, sticky='ew', pady=(0, 8))
        self.summary_var = tk.StringVar(value='')
        ttk.Label(head, text='字幕时间重叠', font=('Microsoft YaHei UI', 12, 'bold'),
                  foreground='#8a1c1c').pack(side=tk.LEFT)
        ttk.Label(head, textvariable=self.summary_var,
                  foreground='#555555').pack(side=tk.LEFT, padx=(14, 0))

        table = ttk.Frame(outer)
        table.grid(row=1, column=0, sticky='nsew')
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            table,
            columns=('n', 'rows', 'range', 'amount', 'text'),
            show='headings', selectmode='browse', height=7)
        headings = (
            ('n', '序号', 46),
            ('rows', '冲突行', 95),
            ('range', '重叠范围', 215),
            ('amount', '重叠', 70),
            ('text', '原文摘要', 220),
        )
        for cid, title, width in headings:
            self.tree.heading(cid, text=title)
            self.tree.column(cid, width=_scale_px(width), minwidth=_scale_px(40),
                             anchor=tk.W, stretch=(cid == 'text'))
        vsb = ttk.Scrollbar(table, orient=tk.VERTICAL, command=self.tree.yview)
        hsb = ttk.Scrollbar(table, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        vsb.grid(row=0, column=1, sticky='ns')
        hsb.grid(row=1, column=0, sticky='ew')
        self.tree.bind('<<TreeviewSelect>>', lambda _e: self._update_buttons())
        self.tree.bind('<Double-1>', lambda _e: self._locate_selected())
        self.tree.bind('<Return>', lambda _e: self._locate_selected())

        self.hint = ttk.Label(
            outer, foreground='#8a5a00',
            text='重叠需手动修复；列表只定位，不会自动改字幕。')
        self.hint.grid(row=2, column=0, sticky='ew', pady=(8, 2))

        foot = ttk.Frame(outer)
        foot.grid(row=3, column=0, sticky='ew', pady=(6, 0))
        # 右侧排列：定位所选在左，刷新列表在右。
        self.refresh_btn = ttk.Button(foot, text='刷新列表', command=self._refresh)
        self.refresh_btn.pack(side=tk.RIGHT)
        self.locate_btn = ttk.Button(foot, text='定位所选', command=self._locate_selected)
        self.locate_btn.pack(side=tk.RIGHT, padx=(0, 6))

        self.set_items(items)
        self._apply_topmost(bool(topmost))
        self.win.geometry(_clamp_geometry(master, geometry, 780, 390))
        self.win.update_idletasks()
        self.win.deiconify()
        self.win.lift()
        try:
            set_window_icon(self.win)
        except Exception:
            pass
        self._allow_geom_save = True
        try:
            self.tree.focus_set()
        except tk.TclError:
            pass

    # ---------- 数据 ----------
    def set_items(self, items):
        if self._closed:
            return
        self._items = list(items or [])
        old = self.tree.selection()
        old_key = None
        if old:
            try:
                item = self._items[int(old[0])]
                old_key = (item.get('i'), item.get('j'))
            except (IndexError, ValueError, TypeError):
                old_key = None
        self.tree.delete(*self.tree.get_children())
        selected = None
        for n, item in enumerate(self._items):
            i, j = int(item.get('i', -1)), int(item.get('j', -1))
            rows = f"#{i + 1} ↔ #{j + 1}"
            rng = f"{_fmt(item.get('start'))} ~ {_fmt(item.get('end'))}"
            amount = f"{float(item.get('amount', 0.0)):.3f}s"
            text = str(item.get('text') or '').replace('\n', ' ')
            if len(text) > 38:
                text = text[:38] + '…'
            self.tree.insert('', 'end', iid=str(n),
                             values=(n + 1, rows, rng, amount, text))
            if old_key == (i, j):
                selected = str(n)
        if selected is None and self._items:
            selected = '0'
        if selected is not None:
            self.tree.selection_set(selected)
            self.tree.focus(selected)
            self.tree.see(selected)
        count = len(self._items)
        if count:
            self.summary_var.set(f'发现 {count} 处，需要人工修复')
        else:
            self.summary_var.set('当前没有发现重叠')
        self._update_buttons()

    def _update_buttons(self):
        try:
            self.locate_btn.configure(state=tk.NORMAL if self._items else tk.DISABLED)
            self.refresh_btn.configure(state=tk.NORMAL)
        except tk.TclError:
            pass

    def _current_item(self):
        sel = self.tree.selection()
        if not sel:
            return None
        try:
            return self._items[int(sel[0])]
        except (IndexError, ValueError, TypeError):
            return None

    def _locate_selected(self):
        item = self._current_item()
        if item is None or self.on_locate is None:
            return
        try:
            self.on_locate(item)
        except Exception:
            pass

    def _refresh(self):
        if self.on_refresh is not None:
            try:
                self.on_refresh()
            except Exception:
                pass

    # ---------- 置顶（由设置页控制） ----------
    def _apply_topmost(self, value):
        try:
            self.win.attributes('-topmost', bool(value))
        except tk.TclError:
            pass

    def set_topmost(self, value):
        self._apply_topmost(bool(value))

    # ---------- 几何 ----------
    def _schedule_geometry_save(self, event=None):
        if not self._allow_geom_save or self._closed:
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
        if self._closed or not self._allow_geom_save or self.on_geometry is None:
            return
        try:
            if not self.win.winfo_exists() or self.win.state() != 'normal':
                return
            from ui.dpi import parse_geometry, format_geometry
            parsed = parse_geometry(self.win.geometry())
            if not parsed:
                return
            scale = _ui_scale()
            vals = [v / scale for v in parsed]
            geom = format_geometry(*(int(round(v)) for v in vals))
            self.on_geometry(geom)
        except (tk.TclError, TypeError, ValueError):
            pass

    def close(self):
        if self._closed:
            return
        self._save_geometry()
        self._closed = True
        try:
            if self.on_close is not None:
                self.on_close()
        except Exception:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass

    def reveal(self):
        if self._closed:
            return
        try:
            self.win.deiconify()
            self.win.lift()
            self._apply_topmost(bool(self.win.attributes('-topmost')))
        except tk.TclError:
            pass


class OverlapConfirmDialog:
    """导出/保存前的重叠确认，使用程序自定义图标，默认返回修改。"""

    def __init__(self, parent, title, detail, still_label='仍然导出'):
        self.result = None
        self.win = tk.Toplevel(parent)
        self.win.withdraw()
        self.win.title(title)
        try:
            set_window_icon(self.win)
        except Exception:
            pass
        self.win.resizable(True, True)
        try:
            self.win.minsize(_scale_px(520), _scale_px(300))
        except tk.TclError:
            pass
        self.win.protocol('WM_DELETE_WINDOW', self._cancel)
        self.win.bind('<Escape>', lambda _e: self._cancel())

        outer = ttk.Frame(self.win, padding=14)
        outer.pack(fill=tk.BOTH, expand=True)
        ttk.Label(outer, text='发现字幕时间重叠',
                  font=('Microsoft YaHei UI', 12, 'bold'),
                  foreground='#8a1c1c').pack(anchor='w')
        ttk.Label(outer, text='请先确认时间轴；默认返回修改，不会自动改动字幕。',
                  foreground='#555555').pack(anchor='w', pady=(4, 8))
        body = tk.Text(outer, wrap='word', height=8, width=1,
                       relief='flat', bd=0, highlightthickness=1,
                       highlightbackground='#d7dfe8', bg='#fbfcfe',
                       font=('Microsoft YaHei UI', 10), padx=8, pady=8)
        body.insert('1.0', detail)
        body.configure(state='disabled')
        body.pack(fill=tk.BOTH, expand=True)
        foot = ttk.Frame(outer)
        foot.pack(fill=tk.X, pady=(10, 0))
        self.return_btn = ttk.Button(foot, text='返回修改', command=self._return_edit)
        self.return_btn.pack(side=tk.RIGHT)
        self.export_btn = ttk.Button(foot, text=still_label, command=self._still_export)
        self.export_btn.pack(side=tk.RIGHT, padx=(0, 6))
        ttk.Button(foot, text='取消', command=self._cancel).pack(side=tk.RIGHT, padx=(0, 6))

        self.win.geometry(_clamp_geometry(parent, '', 620, 400))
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
            self.win.grab_set()
            self.return_btn.focus_set()
        except tk.TclError:
            pass

    def _return_edit(self):
        self.result = False
        self._close()

    def _still_export(self):
        self.result = True
        self._close()

    def _cancel(self):
        self.result = None
        self._close()

    def _close(self):
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass

    def show(self):
        try:
            self.win.wait_window()
        except tk.TclError:
            return None
        return self.result
