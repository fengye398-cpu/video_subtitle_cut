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


_READING_LABELS = {'japanese': '假名', 'chinese': '拼音', 'english': 'IPA'}


def reading_field_label(mode):
    return _READING_LABELS.get(mode, '注音')


def resolve_reading(raw, mode='japanese', literal=False):
    """校验手动注音并转换成最终文本。

    返回 (reading, error, hint, converted)：
    - error 非空时 reading 为空；
    - 日文模式默认把能完整转换的罗马字转成假名，其余按原样使用；
    - literal=True 或非日文模式不转罗马字；
    - 任意可打印文本均可，只禁止会破坏 ASS 结构/回读的字符。
    """
    text = str(raw or '').strip()
    problem = jp_ruby.reading_problem(text)
    if problem:
        return '', problem, '', False
    converted = False
    value = text
    if mode == 'japanese' and not literal:
        kana = romaji_to_kana(text)
        if kana and _KANA_RE.match(kana):
            converted = kana != text
            value = kana
    hint = ''
    if len(value) > jp_ruby.READING_WARN_LEN:
        hint = f'注音较长（超过 {jp_ruby.READING_WARN_LEN} 字符），可能显示较宽'
    return value, '', hint, converted


def reading_preview(raw, mode='japanese', literal=False):
    """输入框下的预览文字；未输入时返回空串。"""
    text = str(raw or '').strip()
    if not text:
        return ''
    value, error, hint, _converted = resolve_reading(text, mode, literal)
    if error:
        return '⚠ ' + error
    if mode == 'japanese' and not literal and _KANA_RE.match(value):
        out = '→ ' + value
    elif mode == 'japanese':
        out = '→ 按原样显示：' + value
    else:
        out = '→ ' + value
    if hint:
        out += '（' + hint + '）'
    return out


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
        try:
            from ui.dpi import geometry_visible
            visible = geometry_visible(win, x, y, width, height)
        except Exception:
            visible = False
        if not visible:
            raise ValueError('saved position is off-screen')
    except (TypeError, ValueError, IndexError, KeyError, OSError, tk.TclError):
        try:
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - width) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - height) // 2)
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            x = max(0, min(x, max(0, sw - width)))
            y = max(0, min(y, max(0, sh - height)))
        except tk.TclError:
            x = y = 0
    win.geometry(f"{width}x{height}+{x}+{y}")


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
        ttk.Label(self.win, text=("音标（可输入假名、罗马字，或任意文本）："
                                      if mode == "japanese"
                                      else "音标（可输入 IPA / 拼音，或任意文本）：")).pack(
            anchor='w', padx=14)
        self.var = tk.StringVar(value=initial)
        ent = ttk.Entry(self.win, textvariable=self.var, width=36)
        ent.pack(anchor='w', padx=14, pady=(4, 2))
        ent.focus_set()
        self.literal_var = tk.BooleanVar(value=False)
        if mode == 'japanese':
            ttk.Checkbutton(self.win, text='原样显示（不转假名）',
                            variable=self.literal_var,
                            command=self._preview).pack(
                                anchor='w', padx=14, pady=(2, 0))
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
        self.preview.config(text=reading_preview(
            self.var.get(), self.mode, bool(self.literal_var.get())))

    def _close(self):
        _remember_subdialog_pos(self.win, 'reading', self.on_pref)
        self.win.destroy()

    def _ok(self):
        _remember_subdialog_pos(self.win, 'reading', self.on_pref)
        raw = self.var.get().strip()
        value, error, _hint, _conv = resolve_reading(
            raw, self.mode, bool(self.literal_var.get()))
        if error:
            messagebox.showinfo("音标", error, parent=self.win)
            return
        self.result = value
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
        self.literal_var = tk.BooleanVar(value=False)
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
        hint = ('点击字或字间的“｜”切换拆分位置；每段填假名（可输入罗马字或任意文本）。'
                if mode == 'japanese' else
                '点击字或字间的“｜”切换拆分位置；每段填 IPA / 拼音或任意文本。')
        ttk.Label(self.win, text=hint,
                  foreground='#666666').pack(anchor='w', padx=14, pady=(0, 8))
        if mode == 'japanese':
            ttk.Checkbutton(self.win, text='原样显示（不转假名，全部分段）',
                            variable=self.literal_var,
                            command=self._refresh_previews).pack(
                                anchor='w', padx=14, pady=(0, 4))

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
        self._preview_labels = []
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
            var.trace_add('write', lambda *a, v=var, p=prev: self._set_part_preview(v, p))
            self._entries.append((var, part))
            self._preview_labels.append((var, prev))
            self._set_part_preview(var, prev)

    def _set_part_preview(self, var, label):
        label.config(text=reading_preview(
            var.get(), self.mode, bool(self.literal_var.get())))

    def _refresh_previews(self):
        for var, label in getattr(self, '_preview_labels', ()):
            self._set_part_preview(var, label)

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
        literal = bool(self.literal_var.get())
        readings = []
        for v in values:
            value, error, _hint, _conv = resolve_reading(v, self.mode, literal)
            if error:
                messagebox.showinfo('拆分音标', f'音标无效：{v}（{error}）',
                                    parent=self.win)
                return
            readings.append(value)
        self.result = [{'surface': p, 'reading': r}
                       for p, r in zip(parts, readings)]
        _remember_subdialog_pos(self.win, 'split', self.on_pref)
        self.win.destroy()


class RubyReviewDialog:
    def __init__(self, parent, entries, ass_path, sidecar_path, on_save=None,
                 focus_time=None, on_change=None, on_pref=None, topmost=True,
                 ass_path_getter=None, entries_getter=None):
        self.parent = parent
        self.topmost = bool(topmost)
        self.on_pref = on_pref
        self.entries = list(entries or [])
        self.entries_getter = entries_getter
        self._entries_sig = None
        self._rebuild_entry_maps()
        self.focus_time = focus_time
        self.mode = jp_ruby.detect_phonetic_mode(self.entries)
        self.ass_path = str(ass_path or '')
        self.ass_path_getter = ass_path_getter
        self.sidecar_path = str(sidecar_path or '')
        self.on_save = on_save
        self.on_change = on_change
        self._segments_cache = {}
        self._ann_refresh_job = None
        self._ann_refresh_tries = 0
        self._ann_ass_path = self.ass_path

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

        # 底部常驻手动注音面板：必须先于表格 pack，窗口变矮时先压缩表格。
        self._panel = ttk.Frame(self.win)
        self._panel.pack(side='bottom', fill='x', padx=12, pady=(0, 10))
        body = ttk.Frame(self.win)
        body.pack(fill='both', expand=True, padx=12, pady=(0, 6))
        cols = ('index', 'time', 'line', 'surface', 'auto', 'correction')
        self.tree = ttk.Treeview(body, columns=cols, show='headings',
                                 selectmode='extended')
        widths = {'index': 52, 'time': 150, 'line': 300, 'surface': 120,
                  'auto': 130, 'correction': 150}
        heads = {'index': '行', 'time': '时间', 'line': '原文',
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
        self.tree.bind('<<TreeviewSelect>>', self._on_tree_select_for_manual, add='+')
        # 兜底：窗口获得焦点时同步一次最新字幕（内容没变时不做任何事）。
        self.win.bind('<FocusIn>', self._on_dialog_focus_in, add='+')
        self._build_manual_panel()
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
        # 打开时先清理 sidecar 里已不再命中原文的悬空注音（含旧版残留）。
        if self._reconcile_ops_with_entries(None, self._entries_sig):
            self._mark_dirty()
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

    # ---------- 底部常驻手动注音面板 ----------

    def _build_manual_panel(self):
        row = ttk.Frame(self._panel)
        row.pack(fill='x')
        ttk.Label(row, text='行号').pack(side='left')
        self.row_var = tk.StringVar()
        self._row_entry = ttk.Entry(row, textvariable=self.row_var, width=6)
        self._row_entry.pack(side='left', padx=(4, 10))
        ttk.Label(row, text='目标').pack(side='left')
        self.target_var = tk.StringVar()
        self._target_entry = ttk.Entry(row, textvariable=self.target_var, width=12)
        self._target_entry.pack(side='left', padx=(4, 10))
        ttk.Label(row, text=reading_field_label(self.mode)).pack(side='left')
        self.reading_var = tk.StringVar()
        self._reading_entry = ttk.Entry(row, textvariable=self.reading_var, width=20)
        self._reading_entry.pack(side='left', padx=(4, 10))
        self.literal_var = tk.BooleanVar(value=False)
        if self.mode == 'japanese':
            ttk.Checkbutton(row, text='原样显示（不转假名）',
                            variable=self.literal_var,
                            command=self._update_manual_preview).pack(
                                side='left', padx=(0, 8))
        ttk.Button(row, text='添加', command=self._add_manual).pack(side='left')
        self.manual_preview = ttk.Label(self._panel, text='', foreground='#555555',
                                        justify='left', anchor='w')
        self.manual_preview.pack(fill='x', pady=(4, 0))
        for var in (self.row_var, self.target_var, self.reading_var):
            var.trace_add('write', lambda *a: self._update_manual_preview())
        self._update_manual_preview()

    def _on_tree_select_for_manual(self, _event=None):
        sels = self.tree.selection()
        if not sels:
            return
        try:
            values = self.tree.item(sels[0], 'values')
            idx = str(values[0] or '').strip()
        except Exception:
            idx = ''
        if idx and self.row_var.get().strip() != idx:
            self.row_var.set(idx)
        self._update_manual_preview()

    @staticmethod
    def _manual_line_text(entry):
        return str(entry.get('primary', '') or entry.get('text', '') or '')

    def _entry_segments(self, idx):
        """当前第 idx 行（0 起）已套用全部人工操作后的分段。"""
        if idx < 0 or idx >= len(self.entries):
            return []
        entry = self.entries[idx]
        try:
            start = round(float(entry.get('start', 0)), 3)
            end = round(float(entry.get('end', 0)), 3)
        except (TypeError, ValueError):
            return []
        base = self._segments_cache.get((start, end))
        if base is None:
            try:
                base = jp_ruby.line_segments(self.ass_path, start, end)
            except Exception:
                base = []
            self._segments_cache[(start, end)] = base
        segs = [dict(s) for s in base]
        if not segs:
            return []
        ops = self._line_ops(start, end)
        if ops:
            try:
                jp_ruby.apply_row_ops(segs, ops)
            except Exception:
                return [dict(s) for s in base]
        return segs

    def _line_ops(self, start, end):
        out = []
        for key, reading in self._corrections.items():
            if key[0] == start and key[1] == end and reading:
                out.append({'op': 'replace', 'start': start, 'end': end,
                            'surface': key[2], 'occurrence': key[3],
                            'reading': reading})
        for op in self._operations:
            key = self._op_key(op)
            if key is not None and key[0] == start and key[1] == end:
                out.append(op)
        return out

    @staticmethod
    def _find_manual_hit(segs, target):
        target = str(target or '').strip()
        if not target:
            return None
        for i, seg in enumerate(segs):
            if seg.get('reading'):
                continue
            pos, hit = jp_ruby._find_target(seg.get('text', ''), target)
            if pos >= 0:
                return {'seg_index': i, 'pos': pos, 'text': hit}
        return None

    def _resolve_manual_fields(self):
        """解析面板输入，返回 (info, message)。info 含 hit 时才能添加。"""
        row_text = self.row_var.get().strip()
        target = self.target_var.get().strip()
        raw_reading = self.reading_var.get().strip()
        if not row_text and not target and not raw_reading:
            return None, '点表格行可自动填行号；填“目标”和注音后在这里预览命中位置。'
        try:
            idx = int(row_text) - 1
        except (TypeError, ValueError):
            return None, f'行号格式不对（填 1 到 {len(self.entries)} 的整数）'
        if idx < 0 or idx >= len(self.entries):
            return None, f'行号超出范围（共 {len(self.entries)} 行）'
        entry = self.entries[idx]
        try:
            start = round(float(entry.get('start', 0)), 3)
            end = round(float(entry.get('end', 0)), 3)
        except (TypeError, ValueError):
            return None, '该行没有有效时间'
        line = self._manual_line_text(entry)
        info = {'idx': idx, 'start': start, 'end': end, 'line': line,
                'target': target, 'segments': self._entry_segments(idx)}
        head = f'第 {idx + 1} 行：{line}'
        if not target:
            return info, head + '\n请填写“目标”（要加注音的字或子串）。'
        reading, error, hint, _conv = resolve_reading(
            raw_reading, self.mode, bool(self.literal_var.get()))
        info['reading'] = reading
        if error:
            return info, head + '\n注音无效：' + error
        segs = info['segments']
        if not segs:
            return info, head + '\n该行没有可用的分段信息（请先生成音标）'
        hit = self._find_manual_hit(segs, target)
        if hit is None:
            joined = ''.join(str(s.get('text', '') or '') for s in segs)
            if target in joined or target.lower() in joined.lower():
                detail = ('目标位于已有注音的段，或跨了分段边界；已有注音请双击修改，'
                          '或用右键“拆分当前”')
            else:
                detail = f'该行没有找到「{target}」'
            return info, head + '\n' + detail
        info['hit'] = hit
        plain = ''.join(str(s.get('text', '') or '') for s in segs)
        abs_pos = sum(len(str(s.get('text', '') or '')) for s in segs[:hit['seg_index']]) + hit['pos']
        hit_text = hit['text']
        marked = plain[:abs_pos] + '【' + hit_text + '】' + plain[abs_pos + len(hit_text):]
        tail = f'目标「{hit_text}」命中 → 注音：{reading}'
        if hint:
            tail += '（' + hint + '）'
        return info, f'第 {idx + 1} 行：{marked}\n{tail}'

    def _update_manual_preview(self):
        try:
            _info, message = self._resolve_manual_fields()
        except Exception as exc:
            message = f'预览失败：{exc}'
        try:
            self.manual_preview.config(text=message)
        except tk.TclError:
            pass

    def _add_manual(self):
        try:
            info, message = self._resolve_manual_fields()
        except Exception as exc:
            messagebox.showinfo('音标校对', f'手动注音失败：{exc}', parent=self.win)
            return
        if info is None or 'hit' not in info:
            detail = (message or '请检查输入').split('\n')[-1]
            messagebox.showinfo('音标校对', detail, parent=self.win)
            return
        hit = info['hit']
        key = self._key(info['start'], info['end'], hit['text'], 1)
        # 同一行、同一目标重复添加：覆盖原手动注音；同名的不注音/旧修正一并清掉。
        self._subtract_ops(key, ('sub', 'mute'))
        self._corrections.pop(key, None)
        self._operations.append({
            'op': 'sub', 'start': key[0], 'end': key[1],
            'surface': key[2], 'occurrence': 1,
            'reading': info['reading']})
        self._invalidate_segments()
        self.target_var.set('')
        self.reading_var.set('')
        self._mark_dirty()
        self._reload_tree()

    # ---------- 行内操作辅助 ----------

    @staticmethod
    def _clean_reading(text):
        s = str(text or '').strip()
        if s == '（不注音）':
            return ''
        if s.endswith('（手动）'):
            return s[:-4].strip()
        return s

    @staticmethod
    def _op_key(op, default_occ=1):
        try:
            start = round(float(op.get('start', 0)), 3)
            end = round(float(op.get('end', 0)), 3)
        except (TypeError, ValueError):
            return None
        surface = str(op.get('surface', '') or '').strip()
        try:
            occ = int(op.get('occurrence', default_occ) or default_occ)
        except (TypeError, ValueError):
            occ = default_occ
        return (start, end, surface, occ)

    def _ops_for(self, key, *names):
        out = []
        for op in self._operations:
            kind = str(op.get('op', '') or '').lower()
            if names and kind not in names:
                continue
            if self._op_key(op) == key:
                out.append(op)
        return out

    def _subtract_ops(self, key, names):
        before = len(self._operations)
        self._operations = [
            op for op in self._operations
            if not (str(op.get('op', '') or '').lower() in names
                    and self._op_key(op) == key)]
        return len(self._operations) != before

    def _row_status(self, key):
        """行状态：(kind, reading)；kind 为 manual / muted / corrected / auto。"""
        subs = self._ops_for(key, 'sub')
        if subs:
            return 'manual', str(subs[-1].get('reading', '') or '')
        if self._ops_for(key, 'mute'):
            return 'muted', ''
        corr = self._corrections.get(key, '')
        if corr:
            return 'corrected', corr
        return 'auto', ''

    def _correction_display(self, key):
        kind, reading = self._row_status(key)
        if kind == 'manual':
            return f'{reading}（手动）'
        if kind == 'muted':
            return '（不注音）'
        return reading

    def _is_annotation_key(self, key):
        if key is None:
            return False
        for a in self._annotations:
            if self._key(a.get('start', 0), a.get('end', 0), a.get('surface', ''),
                         a.get('occurrence', 1)) == key:
                return True
        return False

    def _invalidate_segments(self):
        try:
            self._segments_cache.clear()
        except AttributeError:
            self._segments_cache = {}

    def _schedule_annotation_refresh(self):
        try:
            if self._ann_refresh_job is not None:
                self.win.after_cancel(self._ann_refresh_job)
        except Exception:
            pass
        self._ann_refresh_tries = 0
        try:
            self._ann_refresh_job = self.win.after(1200, self._refresh_annotations)
        except tk.TclError:
            self._ann_refresh_job = None

    def _refresh_annotations(self):
        """人工操作应用到新的音标缓存后，重新读取 ASS 刷新表格（保留合成行）。"""
        self._ann_refresh_job = None
        try:
            if not self.win.winfo_exists():
                return
        except tk.TclError:
            return
        path = self.ass_path
        if callable(self.ass_path_getter):
            try:
                latest = str(self.ass_path_getter() or '')
            except Exception:
                latest = ''
            if latest and latest != self._ann_ass_path:
                path = latest
        changed = path != self._ann_ass_path or self._ann_refresh_tries == 0
        if path != self._ann_ass_path:
            self._ann_ass_path = path
            self.ass_path = path
            self._invalidate_segments()
        if changed or self._ann_refresh_tries == 0:
            try:
                self._annotations = jp_ruby.parse_annotations(self.ass_path)
            except Exception:
                pass
            self._invalidate_segments()
            self._reload_tree()
        # 编辑器异步应用可能需要一两秒；路径未变时再等一会重试几次。
        if callable(self.ass_path_getter) and self._ann_refresh_tries < 4:
            self._ann_refresh_tries += 1
            try:
                self._ann_refresh_job = self.win.after(
                    900, self._refresh_annotations)
            except tk.TclError:
                self._ann_refresh_job = None

    def _restore_review_geometry(self):
        """恢复上次音标校对窗口的位置和大小；位置已不在任何屏幕内时夹回可见区域。"""
        try:
            data = editor_prefs.load()
            geom = str(data.get('ruby_review_geometry', '') or '')
            self._geometry_zoomed = bool(data.get('ruby_review_zoomed', False))
            try:
                from ui.dpi import parse_geometry, format_geometry, geometry_visible
                parsed = parse_geometry(geom)
            except Exception:
                parsed = None
                format_geometry = geometry_visible = None
            if not parsed:
                return
            w, h, x, y = parsed
            w, h, x, y = max(1, int(w)), max(1, int(h)), int(x), int(y)
            # 与主窗口一致：记录过的位置和大小原样恢复（含负坐标副屏/贴边），
            # 只有整个窗口已不在任何显示器内时才夹回可见区域。
            visible = True
            if geometry_visible is not None:
                try:
                    visible = geometry_visible(self.win, x, y, w, h)
                except Exception:
                    visible = True
            if not visible:
                sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
                w = max(1, min(w, sw))
                h = max(1, min(h, sh))
                x = max(-w + 80, min(x, sw - 80))
                y = max(-h + 40, min(y, sh - 60))
            if format_geometry is not None:
                self.win.geometry(format_geometry(w, h, x, y))
            else:
                self.win.geometry(f"{w}x{h}+{x}+{y}")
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
            # 最大化时 winfo/geometry 是整屏尺寸，不能覆盖普通状态的位置大小；
            # 只记“下次最大化”，保留上次普通几何（与主窗口、旧版主程序一致）。
            geom = None if zoomed else str(self.win.geometry())
            if callable(self.on_pref):
                if geom is not None:
                    self.on_pref('ruby_review_geometry', geom)
                self.on_pref('ruby_review_zoomed', bool(zoomed))
                return
            data = editor_prefs.load()
            if geom is not None:
                data['ruby_review_geometry'] = geom
            data['ruby_review_zoomed'] = bool(zoomed)
            editor_prefs.save(data)
        except (tk.TclError, OSError):
            pass

    def _rebuild_entry_maps(self):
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
        self._entries_sig = self._entries_signature(self.entries)

    @staticmethod
    def _entries_signature(entries):
        sig = []
        for e in entries or ():
            try:
                st = round(float(e.get('start', 0)), 3)
                en = round(float(e.get('end', 0)), 3)
            except (TypeError, ValueError):
                st = en = 0.0
            sig.append((st, en,
                        str(e.get('primary', '') or e.get('text', '') or '')))
        return tuple(sig)

    @staticmethod
    def _build_time_remap(old_sig, new_sig):
        """旧 (start, end) -> 新 (start, end)，用于时间轴微调后仍对齐注音。"""
        remap = {}
        if not old_sig:
            return remap
        new_times = {(round(s, 3), round(e, 3)) for s, e, _t in new_sig}
        for s, e, _t in old_sig:
            k = (round(s, 3), round(e, 3))
            if k in new_times:
                remap[k] = k
        # 行数相同且原文未变：按索引映射整体时间平移/微调。
        if len(old_sig) == len(new_sig):
            for (os_, oe, ot), (ns, ne, nt) in zip(old_sig, new_sig):
                if ot == nt:
                    remap[(round(os_, 3), round(oe, 3))] = (
                        round(ns, 3), round(ne, 3))
        # 原文完全相同且唯一：按文本映射（行被移动/改时间时也能对齐）。
        by_text = {}
        for ns, ne, nt in new_sig:
            by_text.setdefault(nt, []).append((round(ns, 3), round(ne, 3)))
        for os_, oe, ot in old_sig:
            k = (round(os_, 3), round(oe, 3))
            if k not in remap and len(by_text.get(ot, ())) == 1:
                remap[k] = by_text[ot][0]
        return remap

    def _reconcile_ops_with_entries(self, old_sig, new_sig):
        """原文删改后永久移除不再命中的人工注音；时间轴微调时同步时间。

        split / merge 属结构操作，不在此处按原文子串校验。
        返回是否清理或调整过注音操作。
        """
        remap = self._build_time_remap(old_sig, new_sig)
        line_texts = [str(e.get('primary', '') or e.get('text', '') or '')
                      for e in self.entries]

        def locate(start, end):
            try:
                key = (round(float(start), 3), round(float(end), 3))
            except (TypeError, ValueError):
                return None
            key = remap.get(key, key)
            idx, entry = self._entry_for(key[0], key[1])
            if entry is None:
                return None
            try:
                ns = round(float(entry.get('start', 0)), 3)
                ne = round(float(entry.get('end', 0)), 3)
            except (TypeError, ValueError):
                return None
            return ns, ne, line_texts[idx] if 0 <= idx < len(line_texts) else ''

        def hit(line, surface, occurrence):
            s = str(surface or '').strip()
            if not s or not line:
                return False
            try:
                n = max(1, int(occurrence or 1))
            except (TypeError, ValueError):
                n = 1
            pos = -1
            for _ in range(n):
                pos = line.find(s, pos + 1)
                if pos < 0:
                    return False
            return True

        corr_changed = False
        new_corr = {}
        for (st, en, surface, occ), reading in self._corrections.items():
            found = locate(st, en)
            if found is None or not hit(found[2], surface, occ):
                corr_changed = True
                continue
            nk = (found[0], found[1], surface, occ)
            if nk != (st, en, surface, occ):
                corr_changed = True
            new_corr[nk] = reading
        if corr_changed:
            self._corrections = new_corr

        ops_changed = False
        kept = []
        for op in self._operations:
            kind = str(op.get('op', '') or '').lower()
            if kind in ('sub', 'mute', 'replace'):
                key = self._op_key(op)
                found = locate(key[0], key[1]) if key is not None else None
                if found is None or not hit(found[2], key[2], key[3]):
                    ops_changed = True
                    continue
                if (found[0], found[1]) != (key[0], key[1]):
                    op = dict(op)
                    op['start'] = found[0]
                    op['end'] = found[1]
                    ops_changed = True
            kept.append(op)
        if ops_changed:
            self._operations = kept
        return corr_changed or ops_changed

    def refresh_entries(self, entries=None):
        """编辑器改了原文 / 时间轴 / 增删行后同步到打开中的校对窗口。

        刷新行号 / 时间 / 原文列及自动音标，并永久清理不再命中原文的
        人工注音；内容没变化时直接返回，不重载表格。
        """
        if entries is None:
            getter = getattr(self, 'entries_getter', None)
            if not callable(getter):
                return
            try:
                entries = getter()
            except Exception:
                return
        try:
            entries = [dict(e) for e in (entries or [])]
        except Exception:
            return
        if not entries:
            return
        if self._entries_signature(entries) == self._entries_sig:
            return
        old_sig = self._entries_sig
        # 记住当前选中的行键与滚动位置，重载后尽量还原，避免选中行跳走。
        old_keys = []
        focus_key = None
        try:
            sel = list(self.tree.selection())
            focus_iid = self.tree.focus()
        except tk.TclError:
            sel, focus_iid = [], ''
        for iid in sel + ([focus_iid] if focus_iid else []):
            key = self._iid_meta.get(iid, (None, ''))[0]
            if key is not None and key not in old_keys:
                old_keys.append(key)
            if iid == focus_iid:
                focus_key = key
        try:
            yview = self.tree.yview()
        except tk.TclError:
            yview = None
        self.entries = entries
        self.mode = jp_ruby.detect_phonetic_mode(self.entries)
        self._rebuild_entry_maps()
        # 原文删字后永久移除不再命中的人工注音；自动音标随 ASS 重建刷新。
        if self._reconcile_ops_with_entries(old_sig, self._entries_sig):
            self._mark_dirty()
        else:
            self._schedule_annotation_refresh()

        # 行键序列没变（只是文字/时间/行号列变化）时原地更新单元格值，
        # 避免整表删除重建造成的闪烁；行数或注音结构变了才整表重载。
        current_iids = list(self.tree.get_children(''))
        prev_keys = [self._iid_meta.get(iid, (None, ''))[0]
                     for iid in current_iids]
        new_prepared, new_keys, _focus_iids, _best_iid, _focus_max = \
            self._compute_rows()
        if current_iids and prev_keys == new_keys:
            failed = False
            for iid, (_n, values) in zip(current_iids, new_prepared):
                try:
                    if tuple(self.tree.item(iid, 'values')) != tuple(values):
                        self.tree.item(iid, values=values)
                except tk.TclError:
                    failed = True
                    break
            if not failed:
                # 行号/原文变了，让底部面板的行提示与预览跟手。
                self._on_tree_select_for_manual()
                return
        self._reload_tree()
        # _reload_tree 会按 focus_time 重设选中；这里优先还原用户自己的选中。
        new_by_key = {}
        for iid, (key, _line) in self._iid_meta.items():
            new_by_key.setdefault(key, iid)
        restore = [new_by_key[k] for k in old_keys if k in new_by_key]
        if restore:
            try:
                self.tree.selection_set(restore)
                if focus_key in new_by_key:
                    self.tree.focus(new_by_key[focus_key])
                    self.tree.see(new_by_key[focus_key])
            except tk.TclError:
                pass
        elif yview:
            try:
                self.tree.yview_moveto(yview[0])
            except tk.TclError:
                pass

    def _on_dialog_focus_in(self, _event=None):
        """校对窗口获得焦点时兜底拉取最新字幕；签名没变化则无操作。"""
        if callable(getattr(self, 'entries_getter', None)):
            try:
                self.refresh_entries()
            except Exception:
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

    @staticmethod
    def _covered_surfaces(op):
        out = set()
        for s in [op.get('surface', '')] + list(op.get('parts') or []):
            if isinstance(s, dict):
                s = s.get('surface', '')
            s = str(s or '')
            if not s:
                continue
            out.add(s)
            for n in range(1, len(s)):
                out.add(s[:n])
                out.add(s[n:])
        return out

    def _prune_covered_corrections(self):
        """拆分/合并已经覆盖的字，不再显示旧的逐词修正行与手动子串注音/不注音。"""
        covered_by_line = {}
        for op in self._operations:
            if str(op.get('op', '') or '').lower() not in ('split', 'merge'):
                continue
            try:
                start = round(float(op.get('start', 0)), 3)
                end = round(float(op.get('end', 0)), 3)
            except (TypeError, ValueError):
                continue
            covered_by_line.setdefault((start, end), set()).update(
                self._covered_surfaces(op))
        for key in list(self._corrections):
            if key[2] in covered_by_line.get((key[0], key[1]), set()):
                self._corrections.pop(key, None)
        if covered_by_line:
            kept = []
            for op in self._operations:
                kind = str(op.get('op', '') or '').lower()
                if kind in ('sub', 'mute'):
                    key = self._op_key(op)
                    if key is not None and key[2] in covered_by_line.get(
                            (key[0], key[1]), set()):
                        continue
                kept.append(op)
            self._operations = kept

    def _load_existing(self):
        for item in jp_ruby.load_overrides(self.sidecar_path):
            op = str(item.get('op', '') or '').lower()
            if op in ('merge', 'split', 'sub', 'mute'):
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

    def _compute_rows(self):
        """计算当前应显示的表格行；只读状态，不改动 Treeview。

        返回 (prepared, row_keys, focus_iids, best_iid, focus_max)：
        prepared 为 (iid, 显示值) 列表，row_keys 与之一一对应。
        """
        rows = []
        for a in self._annotations:
            start, end = a['start'], a['end']
            surface = a['surface']
            occ = a.get('occurrence', 1)
            x = float(a.get('x', 0) or 0)
            key = self._key(start, end, surface, occ)
            kind = self._row_status(key)[0]
            # 手动注音/不注音不是“自动音标”，自动列留空，状态写在修正列。
            auto = '' if kind in ('manual', 'muted') else a.get('reading', '')
            rows.append((start, end, x, surface, occ, auto, key))
        # 人工添加但自动结果里没有的项也列出来；放在该行最后。
        known = {r[6] for r in rows}
        for key, reading in self._corrections.items():
            if key in known:
                continue
            rows.append((key[0], key[1], 1e9, key[2], key[3], '', key))
            known.add(key)
        for op in self._operations:
            if str(op.get('op', '') or '').lower() not in ('sub', 'mute'):
                continue
            key = self._op_key(op)
            if key is None or key in known:
                continue
            rows.append((key[0], key[1], 1e9, key[2], key[3], '', key))
            known.add(key)
        # 行 -> 原句从左到右的 x -> 词/字
        rows.sort(key=lambda r: (r[0], r[1], r[2], r[3]))
        focus_rows = []
        prepared = []
        row_keys = []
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
            correction = self._correction_display(key)
            iid = f"r{n}"
            self._iid_meta[iid] = (key, line)
            prepared.append((iid, (
                idx + 1 if idx >= 0 else '', time_text, line,
                surface, auto, correction)))
            row_keys.append(key)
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
        return prepared, row_keys, focus_iids, best_iid, focus_max

    def _reload_tree(self, progressive=False):
        self.tree.delete(*self.tree.get_children())
        self._iid_meta = {}
        prepared, _row_keys, focus_iids, best_iid, focus_max = \
            self._compute_rows()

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

    def _cell_reading(self, values):
        return self._clean_reading(values[5] if len(values) > 5 else '') \
            or self._clean_reading(values[4] if len(values) > 4 else '')

    def _copy_reading(self):
        sels = self.tree.selection()
        if not sels:
            return
        lines = []
        for iid in sels:
            reading = self._cell_reading(self._row_values(iid))
            if reading:
                lines.append(reading)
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
            reading = self._cell_reading(values)
            if word or reading:
                lines.append(word + '\t' + reading)
        if lines:
            self._copy('\n'.join(lines))

    def _copy_active(self, _event=None):
        if self._active_col in ('auto', 'correction'):
            self._copy_reading()
        else:
            self._copy_word()
        return 'break'

    def _struct_row_ok(self, iid):
        """只有 ASS 自动分段出来的行才能拆分/合并（手动注音/不注音行不行）。"""
        key = self._iid_meta.get(iid, (None, ''))[0]
        if key is None or not self._is_annotation_key(key):
            return False
        return self._row_status(key)[0] in ('auto', 'corrected')

    def _popup_menu(self, event):
        iid = self.tree.identify_row(event.y)
        if iid and iid not in self.tree.selection():
            self.tree.selection_set(iid)
            self.tree.focus(iid)
        self._active_col = self._column_name(event.x)
        sels = self.tree.selection()
        count = len(sels)
        key = None
        kind = ''
        if count == 1:
            key, _line = self._iid_meta.get(sels[0], (None, ''))
            if key is not None:
                kind = self._row_status(key)[0]
        menu = tk.Menu(self.win, tearoff=0)
        menu.add_command(label="修正读音", command=self._edit_selected,
                         state='normal' if count == 1 and key is not None else 'disabled')
        if count == 1 and key is not None:
            if kind == 'muted':
                menu.add_command(label="恢复自动注音",
                                 command=self._restore_auto_selected)
            elif kind == 'manual':
                menu.add_command(label="删除手动注音",
                                 command=self._delete_manual_selected)
            else:
                menu.add_command(
                    label="删除注音", command=self._mute_selected,
                    state='normal' if self._is_annotation_key(key) else 'disabled')
            if kind == 'corrected':
                menu.add_command(label="清除人工修正",
                                 command=self._clear_correction_selected)
        menu.add_separator()
        menu.add_command(
            label="合并选中", command=self._merge_selected,
            state='normal' if count >= 2 and all(
                self._struct_row_ok(i) for i in sels) else 'disabled')
        menu.add_command(
            label="拆分当前", command=self._split_selected,
            state='normal' if count == 1 and self._struct_row_ok(sels[0])
            else 'disabled')
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _require_single_key(self):
        sels = self.tree.selection()
        if len(sels) != 1:
            messagebox.showinfo('音标校对', '请先选中一行', parent=self.win)
            return None
        key, _line = self._iid_meta.get(sels[0], (None, ''))
        if key is None:
            messagebox.showinfo('音标校对', '这一行没有可用的定位信息', parent=self.win)
            return None
        return key

    def _after_ops_changed(self):
        self._invalidate_segments()
        self._mark_dirty()
        self._reload_tree()

    def _mute_selected(self):
        """自动注音 → 不注音（原文保留，行保留在表里）。"""
        key = self._require_single_key()
        if key is None:
            return
        self._corrections.pop(key, None)
        self._subtract_ops(key, ('sub', 'mute'))
        self._operations.append({
            'op': 'mute', 'start': key[0], 'end': key[1],
            'surface': key[2], 'occurrence': key[3]})
        self._after_ops_changed()

    def _restore_auto_selected(self):
        """不注音 → 恢复自动注音。"""
        key = self._require_single_key()
        if key is None:
            return
        self._corrections.pop(key, None)
        self._subtract_ops(key, ('mute', 'sub'))
        self._after_ops_changed()

    def _delete_manual_selected(self):
        """删除手动注音 → 回到自动结果（原分段合回）。"""
        key = self._require_single_key()
        if key is None:
            return
        self._corrections.pop(key, None)
        self._subtract_ops(key, ('sub',))
        self._after_ops_changed()

    def _clear_correction_selected(self):
        """清除人工修正读音 → 恢复自动读音。"""
        key = self._require_single_key()
        if key is None:
            return
        self._corrections.pop(key, None)
        self._after_ops_changed()

    def _edit_selected(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        iid = sel[0]
        key, _line = self._iid_meta.get(iid, (None, ''))
        if key is None:
            return
        kind, current = self._row_status(key)
        values = self.tree.item(iid, 'values')
        auto = self._clean_reading(values[4] if len(values) > 4 else '')
        surface = values[3] if len(values) > 3 else ''
        initial = current if kind in ('manual', 'corrected') else (
            '' if kind == 'muted' else auto)
        dlg = RubyReadingDialog(
            self.win, '修正音标', surface, initial=initial, mode=self.mode,
            on_pref=self.on_pref)
        reading = dlg.result
        if not reading:
            return
        reading = reading.strip()
        if not reading:
            return
        if kind == 'manual':
            subs = self._ops_for(key, 'sub')
            if subs:
                subs[-1]['reading'] = reading
                self._corrections.pop(key, None)
            else:
                self._corrections[key] = reading
        else:
            if kind == 'muted':
                self._subtract_ops(key, ('mute',))
            self._corrections[key] = reading
        self._after_ops_changed()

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
        if any(not self._struct_row_ok(iid) for iid in sels):
            messagebox.showinfo("音标校对",
                                "只能合并自动注音的段；手动注音/不注音请先删除或恢复",
                                parent=self.win)
            return
        surfaces = []
        readings = []
        for iid in sels:
            vals = self.tree.item(iid, 'values')
            surfaces.append(str(vals[3]))
            readings.append(self._cell_reading(vals))
        surface = ''.join(surfaces)
        dlg = RubyReadingDialog(self.win, '合并音标', surface,
                                initial=''.join(readings), mode=self.mode,
                                on_pref=self.on_pref)
        reading = dlg.result
        if not reading:
            return
        start, end = keys[0][0], keys[0][1]
        self._drop_corrections(start, end, surfaces + [surface])
        # 同一行只保留最后一次结构操作，避免旧的拆分和新的合并同时存在；
        # 手动子串注音/不注音不受结构操作清除（被覆盖的由 prune 处理）。
        self._operations = [
            op for op in self._operations
            if not (str(op.get('op', '') or '').lower() in ('split', 'merge')
                    and round(float(op.get('start', 0)), 3) == start
                    and round(float(op.get('end', 0)), 3) == end)]
        self._operations.append({
            'op': 'merge', 'start': start, 'end': end,
            'surface': surface.strip(), 'parts': surfaces,
            'reading': reading.strip(),
        })
        self._prune_covered_corrections()
        self._after_ops_changed()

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
        if not self._struct_row_ok(iid):
            messagebox.showinfo("音标校对",
                                "只能拆分自动注音的段；手动注音/不注音请先删除或恢复",
                                parent=self.win)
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
        dlg = RubySplitDialog(
            self.win, surface,
            initial=self._clean_reading(values[5] if len(values) > 5 else '')
            or self._clean_reading(values[4] if len(values) > 4 else ''),
            existing_parts=existing, mode=self.mode, on_pref=self.on_pref)
        self.win.wait_window(dlg.win)
        parts = dlg.result
        if not parts:
            return
        self._drop_corrections(key[0], key[1], [surface] + [p['surface'] for p in parts])
        self._operations = [
            op for op in self._operations
            if not (str(op.get('op', '') or '').lower() in ('split', 'merge')
                    and round(float(op.get('start', 0)), 3) == key[0]
                    and round(float(op.get('end', 0)), 3) == key[1])]
        self._operations.append({
            'op': 'split', 'start': key[0], 'end': key[1],
            'surface': surface, 'parts': parts,
        })
        self._prune_covered_corrections()
        self._after_ops_changed()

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
        self._schedule_annotation_refresh()

    def _cancel_refresh(self):
        job = getattr(self, '_ann_refresh_job', None)
        if job is not None:
            try:
                self.win.after_cancel(job)
            except Exception:
                pass
            self._ann_refresh_job = None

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
        self._cancel_refresh()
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
        self._cancel_refresh()
        self._save_review_geometry()
        self.win.destroy()
