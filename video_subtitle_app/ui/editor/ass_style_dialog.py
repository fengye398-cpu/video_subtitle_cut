# -*- coding: utf-8 -*-
"""ASS 注音样式编辑：基础表单 + 高级 JSON。"""
from __future__ import annotations

import json
import os
import re
import tempfile
import tkinter as tk
from tkinter import ttk, messagebox, colorchooser, font as tkfont

from core import jp_ruby
from icon_manager import set_window_icon

BLOCKS = (
    ('original', '原文'),
    ('furigana', '注音'),
    ('translation', '译文'),
)
COMMON_FIELDS = ('font', 'size', 'color', 'bold', 'outline', 'shadow', 'margin_v')
BLOCK_FIELDS = {
    'original': COMMON_FIELDS + ('margin_l', 'margin_r'),
    'furigana': COMMON_FIELDS,
    'translation': COMMON_FIELDS + ('margin_l', 'margin_r'),
}
DEFAULTS = {
    'font': '思源黑体 CN Heavy',
    'size': 50,
    'color': '#FFFFFF',
    'bold': True,
    'outline': 0.5,
    'shadow': 1,
    'margin_v': 50,
    'margin_l': 10,
    'margin_r': 10,
}
COLOR_RE = re.compile(r'^#[0-9A-Fa-f]{6}$')
_FONT_FAMILIES = None
_FONT_CACHE_PATH = os.path.join(tempfile.gettempdir(), 'SubtitleLearn',
                                'ass_font_families.json')


def _load_font_cache():
    global _FONT_FAMILIES
    if _FONT_FAMILIES is not None:
        return _FONT_FAMILIES
    try:
        with open(_FONT_CACHE_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, list) and data:
            _FONT_FAMILIES = sorted(set(map(str, data)), key=str.lower)
            return _FONT_FAMILIES
    except Exception:
        pass
    _FONT_FAMILIES = []
    return _FONT_FAMILIES


def warm_font_families():
    """返回 Tk 当前真正能枚举到的字体；旧缓存只能作为兜底，不能代表已安装字体。"""
    global _FONT_FAMILIES
    try:
        actual = sorted(set(tkfont.families()), key=str.lower)
    except Exception:
        actual = []
    if actual:
        _FONT_FAMILIES = actual
    elif _FONT_FAMILIES:
        return _FONT_FAMILIES
    else:
        _FONT_FAMILIES = list(_load_font_cache())
    try:
        if actual:
            os.makedirs(os.path.dirname(_FONT_CACHE_PATH), exist_ok=True)
            with open(_FONT_CACHE_PATH, 'w', encoding='utf-8') as f:
                json.dump(_FONT_FAMILIES, f, ensure_ascii=False)
    except Exception:
        pass
    return _FONT_FAMILIES


def _prewarm_font_stack(widget):
    # 第一次创建 ttk.Combobox 时 Tk 会做一次较慢的字体/主题初始化；
    # 在设置页空闲时先创建一个隐藏控件吸收这次开销。
    try:
        cb = ttk.Combobox(widget)
        cb.update_idletasks()
        cb.destroy()
    except Exception:
        pass
    warm_font_families()


def prewarm_font_families(widget=None):
    try:
        if widget is not None:
            widget.after(120, lambda: _prewarm_font_stack(widget))
        else:
            _prewarm_font_stack(widget)
    except Exception:
        pass



def _center(win, width, height):
    win.update_idletasks()
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    win.geometry(f'{width}x{height}+{max(0, (sw-width)//2)}+{max(0, (sh-height)//2)}')


class AssStyleDialog:
    def __init__(self, parent, on_saved=None, on_preview=None, on_cancel=None,
                 offset_limits=None):
        self.parent = parent
        self.on_saved = on_saved
        self.on_preview = on_preview
        self.on_cancel = on_cancel
        self._previewed = False
        self._saved = False
        if offset_limits:
            self.offset_min = int(offset_limits[0])
            self.offset_max = int(offset_limits[1])
        else:
            self.offset_min, self.offset_max = -3000, 3000
        self.families = list(warm_font_families())
        self._font_boxes = []
        self.data = self._load_merged()
        self.vars = {}

        self.win = tk.Toplevel(parent)
        self.win.withdraw()
        self.win.title('ASS 注音样式')
        set_window_icon(self.win)
        self.win.resizable(True, True)
        self.win.minsize(620, 620)
        self.win.transient(parent)
        try:
            self.win.grab_set()
        except tk.TclError:
            pass

        body = ttk.Frame(self.win)
        body.pack(fill='both', expand=True, padx=12, pady=(10, 4))
        self.offset_var = tk.StringVar(
            value=str(int(self.data.get('offset_y', 0) or 0)))
        self._offset_preview_job = None
        self.nb = ttk.Notebook(body)
        self.nb.pack(fill='both', expand=True)
        for key, label in BLOCKS:
            self._build_block(key, label)

        adv = ttk.Frame(self.nb)
        self.nb.add(adv, text='高级 JSON')
        self.json_text = tk.Text(adv, wrap='none', undo=True,
                                 font=('Consolas', 10))
        ys = ttk.Scrollbar(adv, orient='vertical', command=self.json_text.yview)
        xs = ttk.Scrollbar(adv, orient='horizontal', command=self.json_text.xview)
        self.json_text.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.json_text.grid(row=0, column=0, sticky='nsew')
        ys.grid(row=0, column=1, sticky='ns')
        xs.grid(row=1, column=0, sticky='ew')
        adv.rowconfigure(0, weight=1)
        adv.columnconfigure(0, weight=1)

        bar = ttk.Frame(self.win)
        bar.pack(fill='x', padx=12, pady=(4, 10))
        # side=RIGHT 的打包顺序：先放的更靠右，最终视觉从左到右为：
        # 从表单同步 JSON、应用 JSON 到表单、恢复默认、保存配置
        ttk.Button(bar, text='保存配置', command=self.save).pack(side='right')
        ttk.Button(bar, text='预览配置', command=self.preview).pack(
            side='right', padx=(6, 0))
        ttk.Button(bar, text='恢复默认', command=self.restore).pack(
            side='right', padx=(6, 0))
        ttk.Button(bar, text='应用 JSON 到表单', command=self.apply_json).pack(
            side='right', padx=(6, 0))
        ttk.Button(bar, text='从表单同步 JSON', command=self.sync_json).pack(
            side='right', padx=(6, 0))

        self.win.protocol('WM_DELETE_WINDOW', self.close)
        self._refresh_forms()
        self._refresh_json()
        _center(self.win, 760, 680)
        self.win.deiconify()
        self.win.lift()
        self.win.after(80, self._load_fonts_deferred)

    def _load_merged(self):
        default = jp_ruby.load_style_dict(jp_ruby.default_style_path())
        user = jp_ruby.load_style_dict(jp_ruby.user_style_path())
        data = {}
        for key, _label in BLOCKS:
            data[key] = dict(DEFAULTS)
            data[key].update(default.get(key) or {})
            data[key].update(user.get(key) or {})
        for extra in ('furigana_scale', 'keep_merged', 'offset_y'):
            if extra in user:
                data[extra] = user[extra]
            elif extra in default:
                data[extra] = default[extra]
        return data

    def _font_values(self, current=''):
        # 未安装的字体不能出现在下拉里，也不能被选中。
        return list(self.families)

    def _load_fonts_deferred(self):
        if not self.families:
            self.families = list(warm_font_families())
        if self.families:
            installed = {f.lower() for f in self.families}
            for cb in self._font_boxes:
                try:
                    current = cb.get()
                    cb.configure(values=self._font_values(current))
                    if current and current.lower() not in installed:
                        cb.set('')
                except tk.TclError:
                    pass

    def _build_block(self, key, label):
        frame = ttk.Frame(self.nb)
        self.nb.add(frame, text=label)
        grid = ttk.Frame(frame)
        grid.pack(fill='x', padx=12, pady=12)
        block_vars = {}
        for row, field in enumerate(BLOCK_FIELDS[key]):
            ttk.Label(grid, text={
                'font': '字体', 'size': '字号', 'color': '颜色',
                'bold': '粗体', 'outline': '描边', 'shadow': '阴影',
                'margin_v': '上下边距', 'margin_l': '左边距',
                'margin_r': '右边距',
            }.get(field, field), style='Set.TLabel').grid(
                row=row, column=0, sticky='e', padx=(0, 10), pady=5)
            if field == 'font':
                var = tk.StringVar()
                cb = ttk.Combobox(grid, textvariable=var,
                                  values=self._font_values(var.get()),
                                  width=34)
                cb.grid(row=row, column=1, sticky='w', pady=5)
                self._font_boxes.append(cb)
                block_vars[field] = var
            elif field == 'bold':
                var = tk.BooleanVar()
                ttk.Checkbutton(grid, variable=var).grid(
                    row=row, column=1, sticky='w', pady=5)
                block_vars[field] = var
            elif field == 'color':
                var = tk.StringVar()
                color_row = ttk.Frame(grid)
                color_row.grid(row=row, column=1, sticky='w', pady=5)
                ttk.Entry(color_row, textvariable=var, width=14).pack(
                    side='left')
                self._make_color_picker(color_row, var)
                block_vars[field] = var
            else:
                var = tk.StringVar()
                ttk.Entry(grid, textvariable=var, width=14).grid(
                    row=row, column=1, sticky='w', pady=5)
                block_vars[field] = var
        if key in ('original', 'translation'):
            self._build_offset_row(frame)
        ttk.Label(frame, text='改完保存后会清除旧音标缓存',
                  style='Set.TLabel').pack(anchor='w', padx=12, pady=(0, 4))
        if key == 'furigana':
            ttk.Label(
                frame,
                text='日常播放/精听使用思源黑体即可。\n'
                     '若要把英文音标压制进视频，部分压制软件可能与思源字体不兼容，\n'
                     '可把注音字体改为 Liberation Sans；\n'
                     '不压制视频不需要改。',
                style='Set.TLabel', wraplength=620, justify='left').pack(
                    anchor='w', padx=12, pady=(0, 8))
        self.vars[key] = block_vars

    def _build_offset_row(self, frame):
        row = ttk.Frame(frame)
        row.pack(fill='x', padx=12, pady=(6, 4))
        ttk.Label(row, text='整体上下偏移', style='Set.TLabel').pack(side='left')
        spin = tk.Spinbox(
            row, textvariable=self.offset_var, from_=self.offset_min, to=self.offset_max,
            increment=1, width=6, command=self._on_offset_edit)
        spin.pack(side='left', padx=(6, 0))
        spin.bind('<Return>', self._on_offset_enter)
        spin.bind('<KP_Enter>', self._on_offset_enter)
        spin.bind('<FocusOut>', lambda _e: self._on_offset_edit())
        ttk.Label(row, text='px', style='Set.TLabel').pack(side='left', padx=(4, 0))
        self.win.bind('<Alt-Up>', lambda _e: self.nudge_offset(10))
        self.win.bind('<Alt-Down>', lambda _e: self.nudge_offset(-10))
        return spin

    def _make_color_picker(self, parent, var):
        """和备注设置相同的彩色调色盘，避免 emoji 在部分系统显示成灰色。"""
        picker = tk.Canvas(parent, width=26, height=24, bg='white',
                           cursor='hand2', highlightthickness=1,
                           highlightbackground='#888888')
        picker.pack(side='left', padx=(6, 0))
        picker.create_oval(3, 5, 21, 21, fill='#f4f4f4',
                           outline='#555555', width=1)
        for px, py, color in ((9, 9, '#E74C3C'), (14, 8, '#F1C40F'),
                              (17, 12, '#2ECC71'), (13, 15, '#3498DB'),
                              (9, 14, '#9B59B6')):
            picker.create_oval(px, py, px + 3, py + 3, fill=color, outline='')
        picker.bind('<Button-1>',
                    lambda e, v=var: self._show_color_palette(e, v))
        return picker

    def _show_color_palette(self, event, var):
        presets = (
            ('白色', '#FFFFFF'),
            ('浅黄', '#FFF3B0'),
            ('亮黄', '#FFE45C'),
            ('浅绿', '#C8F7C5'),
            ('浅蓝', '#BDE3FF'),
            ('浅粉', '#FFD1DC'),
            ('浅橙', '#FFD8A8'),
            ('浅紫', '#D8C8FF'),
            ('浅青', '#B7F5F0'),
        )
        menu = tk.Menu(self.win, tearoff=0)
        for name, color in presets:
            menu.add_command(
                label=f'{name}   {color}',
                background=color, foreground='#222222',
                activebackground=color, activeforeground='#000000',
                command=lambda c=color: var.set(c.upper()))
        menu.add_separator()
        menu.add_command(label='自定义颜色…',
                         command=lambda: self._choose_color(var))
        self._palette_menu = menu
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass

    def _choose_color(self, var):
        try:
            _rgb, value = colorchooser.askcolor(
                color=var.get() or '#FFFFFF', parent=self.win,
                title='选择注音字体颜色')
        except tk.TclError:
            return
        if value:
            var.set(value.upper())

    def _on_offset_edit(self):
        try:
            value = int(round(float(self.offset_var.get().strip() or '0')))
        except (TypeError, ValueError):
            return
        value = max(self.offset_min, min(self.offset_max, value))
        if str(value) != self.offset_var.get().strip():
            self.offset_var.set(str(value))
        if self._offset_preview_job is not None:
            try:
                self.win.after_cancel(self._offset_preview_job)
            except tk.TclError:
                pass
        self._offset_preview_job = self.win.after(250, self._preview_offset)

    def _preview_offset(self):
        self._offset_preview_job = None
        self.preview()

    def _on_offset_enter(self, _event=None):
        # 回车立即预览并作用到 MPV；返回 break 阻止焦点跳走。
        self._on_offset_edit()
        if self._offset_preview_job is not None:
            try:
                self.win.after_cancel(self._offset_preview_job)
            except tk.TclError:
                pass
            self._offset_preview_job = None
        self._preview_offset()
        return 'break'

    def nudge_offset(self, delta):
        try:
            value = int(round(float(self.offset_var.get().strip() or '0')))
        except (TypeError, ValueError):
            value = 0
        value = max(self.offset_min, min(self.offset_max, value + int(delta)))
        self.offset_var.set(str(value))
        self._on_offset_edit()
        return value

    def _refresh_forms(self):
        try:
            self.offset_var.set(str(int(self.data.get('offset_y', 0) or 0)))
        except (TypeError, ValueError):
            self.offset_var.set('0')
        for key, block_vars in self.vars.items():
            data = self.data.get(key) or {}
            for field, var in block_vars.items():
                value = data.get(field, DEFAULTS.get(field, ''))
                if isinstance(var, tk.BooleanVar):
                    var.set(bool(value))
                elif field == 'size' and isinstance(value, (int, float)):
                    var.set(str(int(value)) if float(value).is_integer() else str(value))
                elif field == 'font':
                    text = str(value or '')
                    installed = {f.lower() for f in self.families}
                    var.set(text if text.lower() in installed else '')
                else:
                    var.set(str(value))

    def _collect_forms(self):
        data = {}
        if not self.families:
            self.families = list(warm_font_families())
        installed = {f.lower() for f in self.families}
        for key, block_vars in self.vars.items():
            block = {}
            for field, var in block_vars.items():
                if field == 'font':
                    value = var.get().strip()
                    if not value:
                        raise ValueError(f'{key}: 字体不能为空')
                    if value.lower() not in installed:
                        raise ValueError(f'{key}: 字体未安装：{value}')
                    block[field] = value
                elif field == 'bold':
                    block[field] = bool(var.get())
                elif field == 'color':
                    value = var.get().strip().upper()
                    if not COLOR_RE.match(value):
                        raise ValueError(f'{key}: 颜色必须是 #RRGGBB')
                    block[field] = value
                else:
                    try:
                        value = float(var.get().strip())
                    except ValueError:
                        raise ValueError(f'{key}: {field} 必须是数字')
                    if field == 'size':
                        block[field] = int(value) if value.is_integer() else value
                    else:
                        block[field] = int(value) if field.startswith('margin') else value
            data[key] = block
        for extra in ('furigana_scale', 'keep_merged', 'offset_y'):
            if extra in self.data:
                data[extra] = self.data[extra]
        try:
            data['offset_y'] = max(self.offset_min, min(self.offset_max, int(round(float(
                self.offset_var.get().strip() or '0')))))
        except (TypeError, ValueError):
            raise ValueError('整体上下偏移必须是 -300 到 300 的整数')
        return data

    def _refresh_json(self):
        text = json.dumps(self.data, ensure_ascii=False, indent=2)
        self.json_text.delete('1.0', tk.END)
        self.json_text.insert('1.0', text)

    def _current_data(self):
        if self.nb.index(self.nb.select()) == len(BLOCKS):
            data = json.loads(self.json_text.get('1.0', tk.END))
            if not isinstance(data, dict):
                raise ValueError('顶层必须是对象')
            return data
        return self._collect_forms()

    def preview(self):
        try:
            data = self._current_data()
        except Exception as exc:
            messagebox.showerror('ASS 样式', str(exc), parent=self.win)
            return
        if self.on_preview:
            try:
                self.on_preview(data)
                self._previewed = True
            except Exception as exc:
                messagebox.showerror('预览配置', str(exc), parent=self.win)

    def sync_json(self):
        try:
            self.data = self._collect_forms()
            self._refresh_json()
        except Exception as exc:
            messagebox.showerror('ASS 样式', str(exc), parent=self.win)

    def apply_json(self):
        try:
            data = json.loads(self.json_text.get('1.0', tk.END))
            if not isinstance(data, dict):
                raise ValueError('顶层必须是对象')
        except Exception as exc:
            messagebox.showerror('ASS 样式', f'JSON 无效：{exc}', parent=self.win)
            return
        self.data = data
        self._refresh_forms()

    def save(self):
        try:
            data = self._current_data()
            jp_ruby.save_user_style(data)
        except Exception as exc:
            messagebox.showerror('ASS 样式', str(exc), parent=self.win)
            return
        self._saved = True
        if self.on_saved:
            try:
                self.on_saved()
            except Exception:
                pass
        self.close()

    def restore(self):
        if self._previewed and self.on_cancel:
            try:
                self.on_cancel()
            except Exception:
                pass
            self._previewed = False
        if not messagebox.askyesno(
                '恢复默认', '删除用户 ASS 样式，恢复程序默认样式？',
                parent=self.win):
            return
        jp_ruby.reset_user_style()
        self.data = self._load_merged()
        self._refresh_forms()
        self._refresh_json()
        if self.on_saved:
            try:
                self.on_saved()
            except Exception:
                pass

    def close(self):
        if self._previewed and not self._saved and self.on_cancel:
            try:
                self.on_cancel()
            except Exception:
                pass
            self._previewed = False
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
