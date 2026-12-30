# -*- coding: utf-8 -*-
"""音标校对窗口：显示自动注音，允许逐词修正并写入 sidecar JSON。"""
from __future__ import annotations

import re
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from core import jp_ruby
from ui.editor import prefs as editor_prefs

try:
    from icon_manager import set_window_icon
except Exception:
    def set_window_icon(window, *a, **k):
        pass


_KANA_RE = re.compile(r'^[ぁ-ゖァ-ヺー・\s]+$')
_KATA = {chr(c): chr(c - 0x60) for c in range(0x30A1, 0x30F7)}

_ROMAJI = {
    'a': 'あ', 'i': 'い', 'u': 'う', 'e': 'え', 'o': 'お',
    'ka': 'か', 'ki': 'き', 'ku': 'く', 'ke': 'け', 'ko': 'こ',
    'sa': 'さ', 'shi': 'し', 'su': 'す', 'se': 'せ', 'so': 'そ',
    'ta': 'た', 'chi': 'ち', 'tsu': 'つ', 'te': 'て', 'to': 'と',
    'na': 'な', 'ni': 'に', 'nu': 'ぬ', 'ne': 'ね', 'no': 'の',
    'ha': 'は', 'hi': 'ひ', 'fu': 'ふ', 'he': 'へ', 'ho': 'ほ',
    'ma': 'ま', 'mi': 'み', 'mu': 'む', 'me': 'め', 'mo': 'も',
    'ya': 'や', 'yu': 'ゆ', 'yo': 'よ',
    'ra': 'ら', 'ri': 'り', 'ru': 'る', 're': 'れ', 'ro': 'ろ',
    'wa': 'わ', 'wo': 'を', 'n': 'ん',
    'ga': 'が', 'gi': 'ぎ', 'gu': 'ぐ', 'ge': 'げ', 'go': 'ご',
    'za': 'ざ', 'ji': 'じ', 'zu': 'ず', 'ze': 'ぜ', 'zo': 'ぞ',
    'da': 'だ', 'di': 'ぢ', 'du': 'づ', 'de': 'で', 'do': 'ど',
    'ba': 'ば', 'bi': 'び', 'bu': 'ぶ', 'be': 'べ', 'bo': 'ぼ',
    'pa': 'ぱ', 'pi': 'ぴ', 'pu': 'ぷ', 'pe': 'ぺ', 'po': 'ぽ',
    'kya': 'きゃ', 'kyu': 'きゅ', 'kyo': 'きょ',
    'sha': 'しゃ', 'shu': 'しゅ', 'sho': 'しょ',
    'cha': 'ちゃ', 'chu': 'ちゅ', 'cho': 'ちょ',
    'nya': 'にゃ', 'nyu': 'にゅ', 'nyo': 'にょ',
    'hya': 'ひゃ', 'hyu': 'ひゅ', 'hyo': 'ひょ',
    'mya': 'みゃ', 'myu': 'みゅ', 'myo': 'みょ',
    'rya': 'りゃ', 'ryu': 'りゅ', 'ryo': 'りょ',
    'gya': 'ぎゃ', 'gyu': 'ぎゅ', 'gyo': 'ぎょ',
    'ja': 'じゃ', 'ju': 'じゅ', 'jo': 'じょ',
    'bya': 'びゃ', 'byu': 'びゅ', 'byo': 'びょ',
    'pya': 'ぴゃ', 'pyu': 'ぴゅ', 'pyo': 'ぴょ',
}
_ROMAJI_KEYS = sorted(_ROMAJI, key=len, reverse=True)


def romaji_to_kana(text):
    """把 Hepburn 罗马字转平假名；已经是假名则原样返回。"""
    raw = str(text or '').strip()
    if not raw:
        return ''
    if _KANA_RE.match(raw):
        return ''.join(_KATA.get(c, c) for c in raw)
    s = raw.lower().replace('’', "'")
    out = []
    i = 0
    while i < len(s):
        c = s[i]
        if c in (' ', '\t'):
            i += 1
            continue
        if c == '-':
            out.append('ー')
            i += 1
            continue
        if c == 'n':
            if i + 1 < len(s) and s[i + 1] == "'":
                out.append('ん')
                i += 2
                continue
            # n 后面是元音/y 时按 na/ni/.../nya 处理
            nxt = s[i + 1] if i + 1 < len(s) else ''
            if nxt in ('a', 'i', 'u', 'e', 'o', 'y'):
                pass
            else:
                out.append('ん')
                i += 1
                continue
        if i + 1 < len(s) and s[i] == s[i + 1] and c not in 'aeioun':
            out.append('っ')
            i += 1
            continue
        if s.startswith('tch', i):
            out.append('っ')
            i += 1
            continue
        hit = None
        for key in _ROMAJI_KEYS:
            if s.startswith(key, i):
                hit = key
                break
        if hit:
            out.append(_ROMAJI[hit])
            i += len(hit)
        else:
            return raw
    return ''.join(out)


_SUBDIALOG_POS_KEYS = {
    'reading': 'ruby_reading_pos',
    'split': 'ruby_split_pos',
}


def _subdialog_geometry(win, parent, key, width=None, height=None):
    """只恢复子弹窗位置；尺寸默认取内容请求尺寸，避免小屏/高 DPI 下按钮被固定高度裁掉。"""
    try:
        width = max(1, int(width or win.winfo_reqwidth()))
        height = max(1, int(height or win.winfo_reqheight()))
        data = editor_prefs.load()
        pos = data.get(_SUBDIALOG_POS_KEYS[key])
        x = int(pos[0])
        y = int(pos[1])
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        x = max(0, min(x, max(0, sw - width)))
        y = max(0, min(y, max(0, sh - height)))
    except (TypeError, ValueError, IndexError, KeyError, OSError, tk.TclError):
        try:
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - width) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - height) // 2)
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            x = max(0, min(x, max(0, sw - width)))
            y = max(0, min(y, max(0, sh - height)))
        except tk.TclError:
            x = y = 0
    win.geometry(f"{width}x{height}{x:+d}{y:+d}")


def _remember_subdialog_pos(win, key, on_pref=None):
    """保存子弹窗左上角；尺寸固定，不写入大小。"""
    try:
        pos = [int(win.winfo_x()), int(win.winfo_y())]
        if callable(on_pref):
            on_pref(_SUBDIALOG_POS_KEYS[key], pos)
            return
        data = editor_prefs.load()
        data[_SUBDIALOG_POS_KEYS[key]] = pos
        editor_prefs.save(data)
    except (tk.TclError, OSError, KeyError):
        pass


class RubyReadingDialog:
    def __init__(self, parent, title, surface, initial='', mode='japanese', on_pref=None):
        self.result = None
        self.mode = mode
        self.on_pref = on_pref
        self.win = tk.Toplevel(parent)
        self.win.withdraw()
        self.win.title(title)
        set_window_icon(self.win)
        self.win.transient(parent)
        self.win.protocol('WM_DELETE_WINDOW', self._close)
        self.win.grab_set()
        self.win.resizable(False, False)
        ttk.Label(self.win, text=f"原文：{surface}", font=('Microsoft YaHei UI', 11, 'bold'),
                  wraplength=420, justify='left').pack(
            anchor='w', padx=14, pady=(12, 6))
        ttk.Label(self.win, text=("音标（可输入假名或罗马字）：" if mode == "japanese"
                                      else "音标（直接输入 IPA / 拼音）：")).pack(
            anchor='w', padx=14)
        self.var = tk.StringVar(value=initial)
        ent = ttk.Entry(self.win, textvariable=self.var, width=36)
        ent.pack(anchor='w', padx=14, pady=(4, 2))
        ent.focus_set()
        self.preview = ttk.Label(self.win, text="", foreground='#666666')
        self.preview.pack(anchor='w', padx=14)
        self.var.trace_add('write', lambda *a: self._preview())
        self._preview()
        bar = ttk.Frame(self.win)
        bar.pack(anchor='e', padx=14, pady=(10, 12))
        ttk.Button(bar, text='确定', command=self._ok).pack(side='left')
        self.win.bind('<Return>', lambda e: self._ok())
        self.win.bind('<Escape>', lambda e: self._close())
        self.win.update_idletasks()
        _subdialog_geometry(self.win, parent, 'reading')
        self.win.deiconify()
        self.win.wait_window()

    def _preview(self):
        value = self.var.get().strip()
        shown = romaji_to_kana(value) if self.mode == 'japanese' else value
        self.preview.config(text=('→ ' + shown) if shown else '')

    def _close(self):
        _remember_subdialog_pos(self.win, 'reading', self.on_pref)
        self.win.destroy()

    def _ok(self):
        _remember_subdialog_pos(self.win, 'reading', self.on_pref)
        raw = self.var.get().strip()
        kana = romaji_to_kana(raw) if self.mode == 'japanese' else raw
        if not kana or (self.mode == 'japanese' and not _KANA_RE.match(kana)):
            messagebox.showinfo("音标", "请输入正确音标", parent=self.win)
            return
        self.result = kana
        self.win.destroy()


class RubySplitDialog:
    def __init__(self, parent, surface, initial='', existing_parts=None, mode='japanese', on_pref=None):
        self.result = None
        self.on_pref = on_pref
        self.surface = str(surface or '')
        self.initial = str(initial or '')
        self.existing_parts = dict(existing_parts or {})
        self.mode = mode
        self.splits = [True] * max(0, len(self.surface) - 1)
        self._values = {}
        self.win = tk.Toplevel(parent)
        self.win.withdraw()
        self.win.title('拆分音标')
        set_window_icon(self.win)
        self.win.transient(parent)
        # 拆分音标允许手动拖拽改变窗口大小；底部按钮固定可见。
        self.win.resizable(True, True)
        self.win.minsize(480, 320)

        ttk.Label(self.win, text=f'原文：{self.surface}',
                  font=('Microsoft YaHei UI', 11, 'bold')).pack(
                      anchor='w', padx=14, pady=(12, 4))
        hint = ('点击字或字间的“｜”切换拆分位置；每段填假名，可输入罗马字。'
                if mode == 'japanese' else
                '点击字或字间的“｜”切换拆分位置；每段直接填 IPA / 拼音。')
        ttk.Label(self.win, text=hint,
                  foreground='#666666').pack(anchor='w', padx=14, pady=(0, 8))

        self.split_summary = ttk.Label(self.win, text='', foreground='#1E88E5')
        self.split_summary.pack(anchor='w', padx=14, pady=(0, 2))
        self.split_frame = ttk.Frame(self.win)
        self.split_frame.pack(anchor='w', fill='x', padx=14)
        self.parts_frame = ttk.Frame(self.win)
        self.parts_frame.pack(anchor='w', fill='x', padx=14, pady=(8, 0))
        self._build_split()

        bar = ttk.Frame(self.win)
        bar.pack(side='bottom', fill='x', padx=14, pady=(10, 12))
        ttk.Button(bar, text='确认', command=self._ok).pack(side='right')
        ttk.Button(bar, text='全部拆分', command=self._split_all).pack(side='right', padx=(0, 8))
        self.win.bind('<Escape>', lambda e: self._close())
        self.win.protocol('WM_DELETE_WINDOW', self._close)
        self.win.update_idletasks()
        _subdialog_geometry(self.win, parent, 'split', 620, 420)
        self.win.deiconify()
        self.win.grab_set()

    def _close(self):
        _remember_subdialog_pos(self.win, 'split', self.on_pref)
        self.win.destroy()

    def _build_split(self):
        for w in self.split_frame.winfo_children():
            w.destroy()
        # 保存已输入的音标，按当前分段文本做 key
        for var, text in self._current_entries():
            self._values[text] = var.get()
        for i, ch in enumerate(self.surface):
            ttk.Label(self.split_frame, text=ch, width=2,
                      anchor='center').pack(side='left')
            if i < len(self.surface) - 1:
                mark = '｜' if self.splits[i] else '·'
                ttk.Button(self.split_frame, text=mark, width=2,
                           command=lambda k=i: self._toggle_split(k)).pack(
                               side='left', padx=1)
        self.split_summary.config(text='当前分段：' + '   ｜   '.join(self._parts()))
        self._build_parts()

    def _current_entries(self):
        return getattr(self, '_entries', [])

    def _toggle_char(self, i):
        if i < len(self.splits):
            self.splits[i] = not self.splits[i]
            self._build_split()

    def _toggle_split(self, i):
        if 0 <= i < len(self.splits):
            self.splits[i] = not self.splits[i]
            self._build_split()

    def _split_all(self):
        self.splits = [True] * max(0, len(self.surface) - 1)
        self._build_split()

    def _parts(self):
        if not self.surface:
            return []
        parts, cur = [], self.surface[0]
        for i, ch in enumerate(self.surface[1:]):
            if self.splits[i]:
                parts.append(cur)
                cur = ch
            else:
                cur += ch
        parts.append(cur)
        return parts

    def _build_parts(self):
        for w in self.parts_frame.winfo_children():
            w.destroy()
        self._entries = []
        parts = self._parts()
        for i, part in enumerate(parts):
            row = ttk.Frame(self.parts_frame)
            row.pack(anchor='w', fill='x', pady=3)
            ttk.Label(row, text=part, width=10).pack(side='left')
            prefill = self._values.get(part, '')
            if not prefill:
                prefill = self.existing_parts.get(part, '')
            if not prefill and i == 0:
                prefill = self.initial
            var = tk.StringVar(value=prefill)
            ent = ttk.Entry(row, textvariable=var, width=26)
            ent.pack(side='left', padx=(6, 0))
            prev = ttk.Label(row, text='', foreground='#666666', width=20)
            prev.pack(side='left', padx=(8, 0))
            def _preview(*a, v=var, p=prev):
                value = v.get().strip()
                shown = romaji_to_kana(value) if self.mode == 'japanese' else value
                p.config(text=('→ ' + shown) if shown else '')
            var.trace_add('write', _preview)
            self._entries.append((var, part))

    def _ok(self):
        parts = self._parts()
        if len(parts) < 2:
            messagebox.showinfo('拆分音标', '至少需要拆成两段；请点击字间分隔符。',
                                parent=self.win)
            return
        values = [var.get().strip() for var, _ in self._entries]
        if any(not v for v in values):
            messagebox.showinfo('拆分音标', '每一段都要填写音标。', parent=self.win)
            return
        readings = []
        for v in values:
            kana = romaji_to_kana(v) if self.mode == 'japanese' else v
            if not kana or (self.mode == 'japanese' and not _KANA_RE.match(kana)):
                messagebox.showinfo('拆分音标', f'音标无效：{v}', parent=self.win)
                return
            readings.append(kana)
        self.result = [{'surface': p, 'reading': r}
                       for p, r in zip(parts, readings)]
        _remember_subdialog_pos(self.win, 'split', self.on_pref)
        self.win.destroy()


class RubyReviewDialog:
    def __init__(self, parent, entries, ass_path, sidecar_path, on_save=None,
                 focus_time=None, on_change=None, on_pref=None, topmost=True):
        self.parent = parent
        self.topmost = bool(topmost)
        self.on_pref = on_pref
        self.entries = list(entries or [])
        self._entry_time_map = {}
        self._entry_time_map2 = {}
        for _i, _e in enumerate(self.entries):
            try:
                _k3 = (round(float(_e.get('start', 0)), 3),
                       round(float(_e.get('end', 0)), 3))
                _k2 = (round(float(_e.get('start', 0)), 2),
                       round(float(_e.get('end', 0)), 2))
            except (TypeError, ValueError):
                continue
            self._entry_time_map.setdefault(_k3, _i)
            self._entry_time_map2.setdefault(_k2, _i)
        self.focus_time = focus_time
        self.mode = jp_ruby.detect_phonetic_mode(self.entries)
        self.ass_path = str(ass_path or '')
        self.sidecar_path = str(sidecar_path or '')
        self.on_save = on_save
        self.on_change = on_change

        self.win = tk.Toplevel(parent)
        self.win.withdraw()
        self.win.title("音标校对")
        try:
            from ui.dpi import fit_window_size
            _rw, _rh = fit_window_size(self.win, 1080, 680)
        except Exception:
            _rw, _rh = 1080, 680
        self.win.geometry(f"{_rw}x{_rh}")
        set_window_icon(self.win)
        # 不设 minsize：允许用户按自己的屏幕/习惯缩小，但底部栏始终先于表格布局，
        # 校对窗口不设底部按钮；右上角 X / Esc 关闭，改动即时应用。
        self.win.resizable(True, True)
        self._geometry_job = None
        self._geometry_restoring = True
        self.win.protocol('WM_DELETE_WINDOW', self._close)
        try:
            self.win.attributes('-toolwindow', False)
        except tk.TclError:
            pass

        body = ttk.Frame(self.win)
        body.pack(fill='both', expand=True, padx=12, pady=(0, 6))
        cols = ('index', 'time', 'line', 'surface', 'auto', 'correction')
        self.tree = ttk.Treeview(body, columns=cols, show='headings',
                                 selectmode='extended')
        widths = {'index': 52, 'time': 150, 'line': 300, 'surface': 120,
                  'auto': 130, 'correction': 150}
        heads = {'index': '行', 'time': '时间', 'line': '日文',
                 'surface': '词/字', 'auto': '自动音标',
                 'correction': '修正音标'}
        for c in cols:
            self.tree.heading(c, text=heads[c])
            self.tree.column(c, width=widths[c], anchor='w',
                             stretch=(c in ('line', 'correction')))
        ysb = ttk.Scrollbar(body, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side='left', fill='both', expand=True)
        ysb.pack(side='right', fill='y')
        self.tree.bind('<Double-1>', self._edit_selected)
        self.tree.bind('<Button-3>', self._popup_menu)
        self.win.bind('<Control-s>', lambda e: (self._save(), 'break')[1])
        self.win.bind('<Control-S>', lambda e: (self._save(), 'break')[1])
        self.win.bind('<Control-m>', lambda e: (self._merge_selected(), 'break')[1])
        self.win.bind('<Control-M>', lambda e: (self._merge_selected(), 'break')[1])
        self.win.bind('<Control-Shift-M>', lambda e: (self._split_selected(), 'break')[1])
        self.win.bind('<Escape>', lambda e: self._close())

        self._active_col = 'surface'
        self._annotations = jp_ruby.parse_annotations(self.ass_path)
        self._corrections = {}
        self._operations = []
        self._dirty = False
        self._load_existing()
        self._prune_covered_corrections()
        self._iid_meta = {}
        self._reload_tree(progressive=True)
        self._restore_review_geometry()
        self.win.update_idletasks()
        self._geometry_restoring = False
        self.win.deiconify()
        try:
            self.win.attributes('-topmost', bool(self.topmost))
        except tk.TclError:
            pass
        if getattr(self, '_geometry_zoomed', False):
            try:
                self.win.state('zoomed')
            except tk.TclError:
                pass
        self.win.bind('<Configure>', self._on_review_configure, add='+')

    def _restore_review_geometry(self):
        """恢复上次音标校对窗口的位置和大小；屏幕变化时夹回可见区域。"""
        try:
            data = editor_prefs.load()
            geom = str(data.get('ruby_review_geometry', '') or '')
            self._geometry_zoomed = bool(data.get('ruby_review_zoomed', False))
            m = re.match(r'^(\d+)x(\d+)([+-]\d+)([+-]\d+)$', geom)
            if not m:
                return
            w, h = int(m.group(1)), int(m.group(2))
            x, y = int(m.group(3)), int(m.group(4))
            sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
            try:
                from ui.dpi import fit_window_size
                w, h = fit_window_size(self.win, w, h)
            except Exception:
                w = max(1, min(w, sw - 40))
                h = max(1, min(h, sh - 100))
            x = max(-w + 80, min(x, sw - 80))
            y = max(0, min(y, sh - 60))
            self.win.geometry(f"{w}x{h}{x:+d}{y:+d}")
        except (tk.TclError, ValueError, OSError):
            pass

    def _on_review_configure(self, _event=None):
        if getattr(self, '_geometry_restoring', True):
            return
        try:
            if self._geometry_job is not None:
                self.win.after_cancel(self._geometry_job)
        except tk.TclError:
            pass
        try:
            self._geometry_job = self.win.after(350, self._save_review_geometry)
        except tk.TclError:
            self._geometry_job = None

    def _save_review_geometry(self):
        self._geometry_job = None
        try:
            zoomed = self.win.state() == 'zoomed'
            geom = self.win.geometry()
            if callable(self.on_pref):
                self.on_pref('ruby_review_geometry', str(geom))
                self.on_pref('ruby_review_zoomed', bool(zoomed))
                return
            data = editor_prefs.load()
            data['ruby_review_geometry'] = str(geom)
            data['ruby_review_zoomed'] = bool(zoomed)
            editor_prefs.save(data)
        except (tk.TclError, OSError):
            pass

    def _entry_for(self, start, end):
        try:
            key3 = (round(float(start), 3), round(float(end), 3))
        except (TypeError, ValueError):
            return -1, None
        i = self._entry_time_map.get(key3)
        if i is None:
            key2 = (round(float(start), 2), round(float(end), 2))
            i = self._entry_time_map2.get(key2)
        if i is not None:
            return i, self.entries[i]
        for i, e in enumerate(self.entries):
            try:
                if (abs(float(e.get('start', 0)) - start) < 0.02
                        and abs(float(e.get('end', 0)) - end) < 0.02):
                    return i, e
            except (TypeError, ValueError):
                continue
        return -1, None

    def _key(self, start, end, surface, occurrence):
        return (round(float(start), 3), round(float(end), 3),
                str(surface), int(occurrence or 1))

    def _prune_covered_corrections(self):
        """拆分/合并已经覆盖的字，不再显示旧的逐词修正行。"""
        for op in self._operations:
            if op.get('op') not in ('split', 'merge'):
                continue
            try:
                start = round(float(op.get('start', 0)), 3)
                end = round(float(op.get('end', 0)), 3)
            except (TypeError, ValueError):
                continue
            covered = set()
            for s in [op.get('surface', '')] + list(op.get('parts') or []):
                if isinstance(s, dict):
                    s = s.get('surface', '')
                s = str(s or '')
                if not s:
                    continue
                covered.add(s)
                for n in range(1, len(s)):
                    covered.add(s[:n])
                    covered.add(s[n:])
            for key in list(self._corrections):
                if key[0] == start and key[1] == end and key[2] in covered:
                    self._corrections.pop(key, None)

    def _load_existing(self):
        for item in jp_ruby.load_overrides(self.sidecar_path):
            op = str(item.get('op', '') or '')
            if op in ('merge', 'split'):
                self._operations.append(dict(item))
                continue
            try:
                key = self._key(item.get('start', 0), item.get('end', 0),
                                item.get('surface', ''),
                                item.get('occurrence', 1))
            except (TypeError, ValueError):
                continue
            reading = str(item.get('reading', '') or '').strip()
            if reading:
                self._corrections[key] = reading

    def _reload_tree(self, progressive=False):
        self.tree.delete(*self.tree.get_children())
        self._iid_meta = {}
        rows = []
        for a in self._annotations:
            start, end = a['start'], a['end']
            surface = a['surface']
            occ = a.get('occurrence', 1)
            x = float(a.get('x', 0) or 0)
            key = self._key(start, end, surface, occ)
            rows.append((start, end, x, surface, occ,
                         a.get('reading', ''), key))
        # 人工添加但自动结果里没有的项也列出来；放在该行最后。
        known = {r[6] for r in rows}
        for key, reading in self._corrections.items():
            if key in known:
                continue
            rows.append((key[0], key[1], 1e9, key[2], key[3], '', key))
        # 行 -> 原句从左到右的 x -> 词/字
        rows.sort(key=lambda r: (r[0], r[1], r[2], r[3]))
        focus_rows = []
        prepared = []
        try:
            focus_start = float(self.focus_time[0]) if self.focus_time else None
            focus_end = float(self.focus_time[1]) if self.focus_time else None
        except (TypeError, ValueError, IndexError):
            focus_start = focus_end = None
        for n, (start, end, _x, surface, occ, auto, key) in enumerate(rows):
            idx, entry = self._entry_for(start, end)
            line = ''
            if entry is not None:
                line = str(entry.get('primary', '') or entry.get('text', '') or '')
            time_text = f"{start:.3f} → {end:.3f}"
            correction = self._corrections.get(key, '')
            iid = f"r{n}"
            self._iid_meta[iid] = (key, line)
            prepared.append((iid, (
                idx + 1 if idx >= 0 else '', time_text, line,
                surface, auto, correction)))
            if focus_start is not None:
                dist = abs(start - focus_start) + abs(end - focus_end)
                focus_rows.append((dist, iid, round(start, 2), round(end, 2)))
        focus_iids = []
        best_iid = ''
        if focus_rows:
            focus_rows.sort(key=lambda x: x[0])
            best_dist, best_iid, best_start, best_end = focus_rows[0]
            focus_iids = [iid for dist, iid, st, en in focus_rows
                          if (st, en) == (best_start, best_end)]
            if not focus_iids:
                focus_iids = [best_iid]
        focus_max = 0
        for iid in focus_iids:
            try:
                focus_max = max(focus_max, int(iid[1:]))
            except (TypeError, ValueError):
                pass

        def select_focus():
            if not focus_iids:
                return
            self.tree.selection_set(tuple(focus_iids))
            self.tree.focus(best_iid or focus_iids[0])
            self.tree.see(best_iid or focus_iids[0])

        if not progressive:
            for iid, values in prepared:
                self.tree.insert('', 'end', iid=iid, values=values)
            select_focus()
            return

        # 初始先显示一屏，再按批填充；避免 1780 条时窗口先空白几秒。
        self._load_token = getattr(self, '_load_token', 0) + 1
        token = self._load_token
        batch = 700

        def insert_more(pos):
            if token != getattr(self, '_load_token', 0):
                return
            try:
                if not self.win.winfo_exists():
                    return
            except tk.TclError:
                return
            chunk = prepared[pos:pos + batch]
            for iid, values in chunk:
                self.tree.insert('', 'end', iid=iid, values=values)
            end_pos = pos + len(chunk)
            if focus_iids and end_pos > focus_max:
                select_focus()
            if end_pos < len(prepared):
                self.win.after(1, lambda p=end_pos: insert_more(p))
            elif focus_iids:
                select_focus()

        first = prepared[:batch]
        for iid, values in first:
            self.tree.insert('', 'end', iid=iid, values=values)
        if focus_iids and len(first) > focus_max:
            select_focus()
        if len(prepared) > batch:
            self.win.after(1, lambda p=batch: insert_more(p))

    def _remember_cell(self, event):
        try:
            self._active_col = self._column_name(event.x)
        except Exception:
            pass

    def _column_name(self, x):
        col = self.tree.identify_column(x)
        try:
            return ('index', 'time', 'line', 'surface', 'auto',
                    'correction')[int(col.replace('#', '')) - 1]
        except (ValueError, IndexError):
            return 'surface'

    def _row_values(self, iid):
        return self.tree.item(iid, 'values')

    def _copy(self, text):
        self.win.clipboard_clear()
        self.win.clipboard_append(text)
        try:
            self.win.title('音标校对 - 已复制')
            self.win.after(900, lambda: self.win.title('音标校对'))
        except Exception:
            pass

    def _copy_word(self):
        sels = self.tree.selection()
        if sels:
            self._copy('\n'.join(str(self._row_values(i)[3]) for i in sels))

    def _copy_reading(self):
        sels = self.tree.selection()
        if not sels:
            return
        lines = []
        for iid in sels:
            values = self._row_values(iid)
            reading = (values[5] if len(values) > 5 else '') or \
                (values[4] if len(values) > 4 else '')
            if reading:
                lines.append(str(reading))
        if lines:
            self._copy('\n'.join(lines))

    def _copy_both(self):
        sels = self.tree.selection()
        if not sels:
            return
        lines = []
        for iid in sels:
            values = self._row_values(iid)
            word = str(values[3]) if len(values) > 3 else ''
            reading = (values[5] if len(values) > 5 else '') or \
                (values[4] if len(values) > 4 else '')
            if word or reading:
                lines.append(word + '\t' + str(reading))
        if lines:
            self._copy('\n'.join(lines))

    def _copy_active(self, _event=None):
        if self._active_col in ('auto', 'correction'):
            self._copy_reading()
        else:
            self._copy_word()
        return 'break'

    def _popup_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if iid and iid not in self.tree.selection():
            self.tree.selection_set(iid)
            self.tree.focus(iid)
        self._active_col = self._column_name(event.x)
        count = len(self.tree.selection())
        menu = tk.Menu(self.win, tearoff=0)
        menu.add_command(label="合并选中", command=self._merge_selected,
                         state='normal' if count >= 2 else 'disabled')
        menu.add_command(label="拆分当前", command=self._split_selected,
                         state='normal' if count == 1 else 'disabled')
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _edit_selected(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        iid = sel[0]
        values = self.tree.item(iid, 'values')
        current = values[5] if len(values) > 5 else ''
        auto = values[4] if len(values) > 4 else ''
        # 优先带出人工修正；没有修正时带出自动音标，方便直接改。
        initial = current or auto
        surface = values[3] if len(values) > 3 else ''
        dlg = RubyReadingDialog(
            self.win, '修正音标', surface, initial=initial, mode=self.mode,
            on_pref=self.on_pref)
        reading = dlg.result
        if reading is None:
            return
        key, _line = self._iid_meta.get(iid, (None, ''))
        if key is None:
            return
        reading = reading.strip()
        if reading:
            self._corrections[key] = reading
        else:
            self._corrections.pop(key, None)
        self._mark_dirty()
        self.tree.set(iid, 'correction', reading)

    def _add_manual(self):
        try:
            idx = int(self.row_var.get()) - 1
            entry = self.entries[idx]
        except (ValueError, IndexError):
            messagebox.showinfo("音标校对", "请选择行号", parent=self.win)
            return
        surface = self.surface_var.get().strip()
        reading = self.reading_var.get().strip()
        if not surface or not reading:
            messagebox.showinfo("音标校对", "原词和音标都要填写", parent=self.win)
            return
        key = self._key(entry.get('start', 0), entry.get('end', 0), surface, 1)
        self._corrections[key] = reading
        # 补一条自动结果中没有的显示行
        if not any(self._key(a['start'], a['end'], a['surface'],
                             a.get('occurrence', 1)) == key
                   for a in self._annotations):
            self._annotations.append({
                'start': float(entry.get('start', 0)),
                'end': float(entry.get('end', 0)),
                'surface': surface, 'reading': '', 'occurrence': 1})
        self.surface_var.set('')
        self.reading_var.set('')
        self._mark_dirty()
        self._reload_tree()

    def _drop_corrections(self, start, end, surfaces):
        """结构操作覆盖这些字后，旧的逐词修正不再单独显示。"""
        drop = set()
        for s in surfaces:
            s = str(s or '')
            if s:
                drop.add(s)
                for n in range(1, len(s)):
                    drop.add(s[:n])
                    drop.add(s[n:])
        for key in list(self._corrections):
            if key[0] == start and key[1] == end and key[2] in drop:
                self._corrections.pop(key, None)

    def _merge_selected(self):
        # 按表格顺序（即原句从左到右）取选中项，不能按 Ctrl 点击顺序。
        sels = sorted(self.tree.selection(), key=self.tree.index)
        if len(sels) < 2:
            messagebox.showinfo("音标校对", "请先选中同一行的两个以上注音段",
                                parent=self.win)
            return
        keys = [self._iid_meta.get(iid, (None, ''))[0] for iid in sels]
        if any(k is None for k in keys) or len({(k[0], k[1]) for k in keys}) != 1:
            messagebox.showinfo("音标校对", "只能合并同一时间范围内的注音段",
                                parent=self.win)
            return
        surfaces = []
        readings = []
        for iid in sels:
            vals = self.tree.item(iid, 'values')
            surfaces.append(str(vals[3]))
            readings.append(str((vals[5] if len(vals) > 5 else '') or
                                (vals[4] if len(vals) > 4 else '') or ''))
        surface = ''.join(surfaces)
        dlg = RubyReadingDialog(self.win, '合并音标', surface,
                                initial=''.join(readings), mode=self.mode,
                                on_pref=self.on_pref)
        reading = dlg.result
        if not reading:
            return
        start, end = keys[0][0], keys[0][1]
        self._drop_corrections(start, end, surfaces + [surface])
        # 同一行只保留最后一次结构操作，避免旧的拆分和新的合并同时存在。
        self._operations = [op for op in self._operations
                            if not (round(float(op.get('start', 0)), 3) == start
                                    and round(float(op.get('end', 0)), 3) == end)]
        self._operations.append({
            'op': 'merge', 'start': start, 'end': end,
            'surface': surface.strip(), 'parts': surfaces,
            'reading': reading.strip(),
        })
        self._mark_dirty()

    def _split_selected(self):
        sel = self.tree.selection()
        if len(sel) != 1:
            messagebox.showinfo("音标校对", "请先选中一个要拆分的注音段",
                                parent=self.win)
            return
        iid = sel[0]
        key, _line = self._iid_meta.get(iid, (None, ''))
        values = self.tree.item(iid, 'values')
        if key is None:
            return
        surface = str(values[3])
        existing = {}
        for a in self._annotations:
            try:
                if (abs(float(a.get('start', 0)) - key[0]) < 0.002
                        and abs(float(a.get('end', 0)) - key[1]) < 0.002):
                    existing[str(a.get('surface', ''))] = str(
                        a.get('reading', '') or '')
            except (TypeError, ValueError):
                pass
        for op in self._operations:
            if (op.get('op') == 'split'
                    and round(float(op.get('start', 0)), 3) == key[0]
                    and round(float(op.get('end', 0)), 3) == key[1]
                    and str(op.get('surface', '')) == surface):
                for part in op.get('parts') or []:
                    if isinstance(part, dict):
                        existing[str(part.get('surface', ''))] = str(
                            part.get('reading', '') or '')
                break
        dlg = RubySplitDialog(self.win, surface,
                              initial=str(values[4] or ''),
                              existing_parts=existing, mode=self.mode,
                              on_pref=self.on_pref)
        self.win.wait_window(dlg.win)
        parts = dlg.result
        if not parts:
            return
        self._drop_corrections(key[0], key[1], [surface] + [p['surface'] for p in parts])
        self._operations = [op for op in self._operations
                            if not (round(float(op.get('start', 0)), 3) == key[0]
                                    and round(float(op.get('end', 0)), 3) == key[1])]
        self._operations.append({
            'op': 'split', 'start': key[0], 'end': key[1],
            'surface': surface, 'parts': parts,
        })
        self._mark_dirty()

    def _snapshot_items(self):
        items = []
        for key, reading in sorted(self._corrections.items()):
            start, end, surface, occurrence = key
            items.append({'start': start, 'end': end, 'surface': surface,
                          'occurrence': occurrence, 'reading': reading})
        items.extend(self._operations)
        return items

    def _mark_dirty(self):
        self._dirty = True
        if not self.on_change:
            return
        try:
            self.on_change(self._snapshot_items())
            self._dirty = False
        except Exception:
            pass

    def _close(self):
        self._save_review_geometry()
        if self._dirty:
            answer = messagebox.askyesnocancel(
                '音标校对', '有未保存的注音修改，是否保存并应用？',
                parent=self.win)
            if answer is None:
                return
            if answer:
                self._save()
                return
        self.win.destroy()

    def _save(self):
        items = self._snapshot_items()
        try:
            jp_ruby.save_overrides(self.sidecar_path, items)
        except Exception as exc:
            messagebox.showerror("音标校对", f"保存失败：{exc}", parent=self.win)
            return
        self._dirty = False
        if self.on_save:
            try:
                self.on_save()
            except Exception:
                pass
        self._save_review_geometry()
        self.win.destroy()
