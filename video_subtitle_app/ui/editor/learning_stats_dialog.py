"""学习统计窗口。"""
from __future__ import annotations

import calendar as calendar_module
import tkinter as tk
from datetime import date, datetime, timedelta
from tkinter import ttk, messagebox

from icon_manager import set_window_icon
from ui.editor.learning_stats import format_hm


_LANG_LABELS = {
    'ja': '日语',
    'en': '英语',
    'zh': '中文',
    'ko': '韩语',
}


def _language_label(code):
    code = str(code or '').strip().lower()
    if not code:
        return '未标注'
    return _LANG_LABELS.get(code, '其他')


class LearningStatsDialog:
    def __init__(self, parent, stats, geometry=None, on_geometry=None):
        self.parent = parent
        self.stats = stats
        self._on_geometry = on_geometry
        self._after = None
        win = tk.Toplevel(parent)
        self.win = win
        win.withdraw()
        win.title('学习统计')
        try:
            set_window_icon(win)
        except Exception:
            pass
        try:
            win.transient(parent)
        except tk.TclError:
            pass
        _saved = str(geometry or '')
        _used_saved = False
        try:
            if _saved:
                from ui.dpi import parse_geometry, format_geometry, geometry_visible
                parsed = parse_geometry(_saved)
                if (parsed and parsed[0] >= 420 and parsed[1] >= 460
                        and geometry_visible(win, parsed[2], parsed[3],
                                             parsed[0], parsed[1])):
                    win.geometry(format_geometry(*parsed))
                    _used_saved = True
        except (ValueError, tk.TclError):
            _used_saved = False
        except Exception:
            _used_saved = False
        if not _used_saved:
            try:
                parent.update_idletasks()
                pw, ph = parent.winfo_width(), parent.winfo_height()
                sw, sh = 600, 700
                if pw <= 1 or ph <= 1:
                    x = max(0, (win.winfo_screenwidth() - sw) // 2)
                    y = max(0, (win.winfo_screenheight() - sh) // 3)
                else:
                    x = parent.winfo_rootx() + max(0, (pw - sw) // 2)
                    y = parent.winfo_rooty() + max(0, (ph - sh) // 3)
                win.geometry(f'{sw}x{sh}+{x}+{y}')
            except tk.TclError:
                win.geometry('600x700')
        try:
            win.minsize(560, 560)
        except tk.TclError:
            pass
        win.protocol('WM_DELETE_WINDOW', self.close)

        outer = ttk.Frame(win, padding=12)
        outer.pack(fill=tk.BOTH, expand=True)
        ttk.Label(outer, text='学习统计', font=('Microsoft YaHei UI', 14, 'bold')).pack(anchor='w')

        cards = ttk.Frame(outer)
        cards.pack(fill=tk.X, pady=(10, 4))
        for col in range(3):
            cards.columnconfigure(col, weight=1)
        self.today_value = self._card(cards, 0, '今日')
        self.week_value = self._card(cards, 1, '本周')
        self.streak_value = self._card(cards, 2, '连续')

        self.secondary = ttk.Label(outer, text='', foreground='#555555')
        self.secondary.pack(anchor='w', pady=(2, 10))

        view_bar = ttk.Frame(outer)
        view_bar.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(view_bar, text='学习记录', foreground='#52677d').pack(side=tk.LEFT)
        self._view_var = tk.StringVar(master=win, value='chart')
        ttk.Radiobutton(view_bar, text='最近 7 天', value='chart',
                        variable=self._view_var, style='Toolbutton',
                        command=self._switch_view).pack(side=tk.LEFT, padx=(10, 0))
        ttk.Radiobutton(view_bar, text='日历', value='calendar',
                        variable=self._view_var, style='Toolbutton',
                        command=self._switch_view).pack(side=tk.LEFT, padx=(4, 0))

        record_holder = ttk.Frame(outer)
        record_holder.pack(fill=tk.X, pady=(0, 10))

        self._chart_box = ttk.LabelFrame(record_holder, text='最近 7 天', padding=8)
        self.chart = tk.Canvas(self._chart_box, height=120, highlightthickness=0,
                               background='#f7f9fc')
        self.chart.pack(fill=tk.X)
        self.chart.bind('<Configure>', lambda e: self._draw_chart())

        self._calendar_box = ttk.LabelFrame(record_holder, text='学习日历', padding=8)
        cal_head = ttk.Frame(self._calendar_box)
        cal_head.pack(fill=tk.X, pady=(0, 2))
        ttk.Button(cal_head, text='‹', width=3,
                   command=lambda: self._shift_month(-1)).pack(side=tk.LEFT)
        self._cal_month_label = ttk.Label(cal_head, text='', anchor='center')
        self._cal_month_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(cal_head, text='›', width=3,
                   command=lambda: self._shift_month(1)).pack(side=tk.RIGHT)
        self._cal_show_duration = tk.BooleanVar(master=win, value=False)
        self._cal_duration_btn = ttk.Button(
            cal_head, text='显示时长', width=8, command=self._toggle_cal_duration)
        self._cal_duration_btn.pack(side=tk.RIGHT, padx=(0, 4))
        self.calendar = tk.Canvas(self._calendar_box, height=220, highlightthickness=0,
                                   background='#ffffff')
        self.calendar.pack(fill=tk.X)
        self._cal_hint = ttk.Label(self._calendar_box, text='', foreground='#52677d')
        self._cal_hint.pack(anchor='w', pady=(3, 0))
        self._cal_month = date.today().replace(day=1)
        self._cal_hits = []
        self._cal_last = None
        self._video_row_keys = {}
        self.calendar.bind('<Configure>', lambda e: self._draw_calendar())
        self.calendar.bind('<Motion>', self._on_calendar_motion)
        self.calendar.bind('<Leave>', lambda e: self._hide_calendar_tip())
        self._chart_box.pack(fill=tk.X)

        self._cal_tip = tk.Toplevel(win)
        self._cal_tip.withdraw()
        self._cal_tip.overrideredirect(True)
        try:
            self._cal_tip.attributes('-topmost', True)
        except tk.TclError:
            pass
        self._cal_tip_label = tk.Label(
            self._cal_tip, text='', bg='#173a5e', fg='#ffffff',
            font=('Microsoft YaHei UI', 9), padx=7, pady=4)
        self._cal_tip_label.pack()

        bottom_nb = ttk.Notebook(outer)
        bottom_nb.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

        recent_tab = ttk.Frame(bottom_nb)
        bottom_nb.add(recent_tab, text='最近学习')
        recent_box = ttk.Frame(recent_tab)
        recent_box.pack(fill=tk.BOTH, expand=True)
        self.tree = ttk.Treeview(recent_box, columns=('time', 'duration'),
                                 show='headings', height=7, selectmode='none')
        self.tree.heading('time', text='时间')
        self.tree.heading('duration', text='时长')
        self.tree.column('time', width=300, anchor='w')
        self.tree.column('duration', width=110, anchor='e', stretch=False)
        sb = ttk.Scrollbar(recent_box, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        videos_tab = ttk.Frame(bottom_nb)
        bottom_nb.add(videos_tab, text='按影片')
        videos_box = ttk.Frame(videos_tab)
        videos_box.pack(fill=tk.BOTH, expand=True)
        self.video_tree = ttk.Treeview(
            videos_box, columns=('name', 'today', 'total', 'last'),
            show='headings', height=8, selectmode='browse')
        self.video_tree.heading('name', text='影片')
        self.video_tree.heading('today', text='今日')
        self.video_tree.heading('total', text='累计')
        self.video_tree.heading('last', text='最近学习')
        self.video_tree.column('name', width=240, anchor='w')
        self.video_tree.column('today', width=80, anchor='e', stretch=False)
        self.video_tree.column('total', width=90, anchor='e', stretch=False)
        self.video_tree.column('last', width=110, anchor='w', stretch=False)
        vsb = ttk.Scrollbar(videos_box, orient='vertical',
                            command=self.video_tree.yview)
        self.video_tree.configure(yscrollcommand=vsb.set)
        self.video_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        language_tab = ttk.Frame(bottom_nb)
        bottom_nb.add(language_tab, text='按语言')
        language_box = ttk.Frame(language_tab)
        language_box.pack(fill=tk.BOTH, expand=True)
        self.language_tree = ttk.Treeview(
            language_box, columns=('language', 'today', 'total', 'videos', 'percent'),
            show='headings', height=8, selectmode='none')
        self.language_tree.heading('language', text='语言')
        self.language_tree.heading('today', text='今日')
        self.language_tree.heading('total', text='累计')
        self.language_tree.heading('videos', text='影片数')
        self.language_tree.heading('percent', text='占比')
        # 固定数值列宽，语言列吸收剩余宽度；宽度覆盖 125% / 150% DPI 下的中文时长。
        self.language_tree.column('language', width=120, minwidth=100, anchor='w', stretch=True)
        self.language_tree.column('today', width=128, minwidth=120, anchor='e', stretch=False)
        self.language_tree.column('total', width=128, minwidth=120, anchor='e', stretch=False)
        self.language_tree.column('videos', width=62, minwidth=58, anchor='e', stretch=False)
        self.language_tree.column('percent', width=70, minwidth=64, anchor='e', stretch=False)
        lsb = ttk.Scrollbar(language_box, orient='vertical',
                            command=self.language_tree.yview)
        self.language_tree.configure(yscrollcommand=lsb.set)
        self.language_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        lsb.pack(side=tk.RIGHT, fill=tk.Y)

        self.win.bind('<Button-3>', self._show_stats_context_menu, add='+')
        self.refresh()
        win.deiconify()
        win.lift()

    @staticmethod
    def _card(parent, column, title):
        box = tk.Frame(parent, background='#eef5fb', bd=0, highlightthickness=1,
                       highlightbackground='#d7e5f2')
        box.grid(row=0, column=column, sticky='nsew', padx=(0 if column == 0 else 5, 0))
        tk.Label(box, text=title, background='#eef5fb', foreground='#52677d',
                 font=('Microsoft YaHei UI', 9)).pack(anchor='w', padx=10, pady=(8, 0))
        value = tk.Label(box, text='0 分钟', background='#eef5fb',
                         foreground='#173a5e', font=('Microsoft YaHei UI', 15, 'bold'))
        value.pack(anchor='w', padx=10, pady=(0, 9))
        return value

    def refresh(self):
        try:
            self.today_value.config(text=format_hm(self.stats.today_seconds()))
            self.week_value.config(text=format_hm(self.stats.week_seconds()))
            self.streak_value.config(text=f'{self.stats.streak_days()} 天')
            self.secondary.config(
                text=(f'本月 {format_hm(self.stats.month_seconds())}    '
                      f'本年 {format_hm(self.stats.year_seconds())}    '
                      f'累计 {format_hm(self.stats.total_seconds())}'))
            self._draw_chart()
            self._draw_calendar()
            self._fill_sessions()
            self._fill_video_rows()
            self._fill_language_rows()
        except tk.TclError:
            pass

    def _switch_view(self):
        value = self._view_var.get() if getattr(self, '_view_var', None) else 'chart'
        for box in (getattr(self, '_chart_box', None), getattr(self, '_calendar_box', None)):
            if box is not None:
                try:
                    box.pack_forget()
                except tk.TclError:
                    pass
        if value == 'calendar' and self._calendar_box is not None:
            self._calendar_box.pack(fill=tk.X)
            self._draw_calendar()
        elif self._chart_box is not None:
            self._chart_box.pack(fill=tk.X)
            self._draw_chart()

    def _shift_month(self, delta):
        m = self._cal_month
        month = m.month + int(delta)
        year = m.year
        while month < 1:
            month += 12
            year -= 1
        while month > 12:
            month -= 12
            year += 1
        self._cal_month = date(year, month, 1)
        self._hide_calendar_tip()
        self._draw_calendar()

    def _draw_calendar(self):
        c = self.calendar
        c.delete('all')
        self._cal_hits = []
        first = self._cal_month
        self._cal_month_label.config(text=first.strftime('%Y 年 %m 月'))
        today = date.today()
        width = max(360, c.winfo_width())
        height = max(210, c.winfo_height())
        header_h = 22
        weekdays = '一二三四五六日'
        cell_w = width / 7.0
        month_days = calendar_module.monthrange(first.year, first.month)[1]
        offset = first.weekday()
        rows = max(1, (offset + month_days + 6) // 7)
        cell_h = max(28, (height - header_h) / rows)
        for i, ch in enumerate(weekdays):
            c.create_text(i * cell_w + cell_w / 2, 10, text=ch,
                          fill='#71859a', font=('Microsoft YaHei UI', 9))
        prefix = first.strftime('%Y-%m')
        study_days = sum(1 for k, v in self.stats.days.items()
                         if str(k).startswith(prefix) and int(v) > 0)

        show_duration = bool(self._cal_show_duration.get())

        def color_for(sec):
            if sec <= 0:
                return '#f4f4f4', '#8e8e8e'
            # 参考热力图：只有两种状态，已学习使用柔和青蓝。
            return '#b0e1ef', '#40545f'

        for day in range(1, month_days + 1):
            d = date(first.year, first.month, day)
            col = (offset + day - 1) % 7
            row = (offset + day - 1) // 7
            x0 = col * cell_w + 2
            y0 = header_h + row * cell_h + 2
            x1 = (col + 1) * cell_w - 2
            y1 = header_h + (row + 1) * cell_h - 2
            sec = int(self.stats.days.get(d.isoformat(), 0))
            fill, fg = color_for(sec)
            outline = '#f0a33b' if d == today else '#e4edf5'
            lw = 2 if d == today else 1
            c.create_rectangle(x0, y0, x1, y1, fill=fill, outline=outline, width=lw)
            c.create_text(x0 + 7, y0 + 6, text=str(day), anchor='nw',
                          fill=fg, font=('Microsoft YaHei UI', 10, 'bold'))
            if show_duration and sec > 0:
                # 日期在左上，时长放右下，避免小格子里文字重叠。
                c.create_text(x1 - 5, y1 - 4, text=self._calendar_duration(sec),
                              anchor='se', fill=fg,
                              font=('Microsoft YaHei UI', 7, 'bold'))
            self._cal_hits.append((x0, y0, x1, y1, d, sec))
        self._cal_hint.config(
            text=f'{prefix} 已学习 {study_days} 天 · 鼠标移到日期查看当天时长')

    def _toggle_cal_duration(self):
        value = not bool(self._cal_show_duration.get())
        self._cal_show_duration.set(value)
        try:
            self._cal_duration_btn.config(text='隐藏时长' if value else '显示时长')
        except tk.TclError:
            pass
        self._draw_calendar()

    @staticmethod
    def _calendar_duration(seconds):
        try:
            total = max(0, int(round(float(seconds))))
        except (TypeError, ValueError):
            total = 0
        if total < 60:
            return f'{total}s'
        minutes = total // 60
        if minutes < 60:
            return f'{minutes}m'
        hours = total / 3600.0
        return f'{hours:.1f}h' if hours < 10 else f'{hours:.0f}h'

    def _show_calendar_tip(self, event, text):
        try:
            self._cal_tip_label.config(text=text)
            self._cal_tip.geometry(f'+{event.x_root + 14}+{event.y_root + 12}')
            self._cal_tip.deiconify()
            self._cal_tip.lift()
        except tk.TclError:
            pass

    def _hide_calendar_tip(self):
        try:
            self._cal_tip.withdraw()
        except tk.TclError:
            pass

    def _on_calendar_motion(self, event):
        for x0, y0, x1, y1, d, sec in self._cal_hits:
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                if sec > 0:
                    text = f'{d.strftime("%Y-%m-%d")} 学习 {format_hm(sec)}'
                else:
                    text = f'{d.strftime("%Y-%m-%d")} 未学习'
                if self._cal_last != (d, sec):
                    self._cal_last = (d, sec)
                    self._show_calendar_tip(event, text)
                else:
                    try:
                        self._cal_tip.geometry(f'+{event.x_root + 14}+{event.y_root + 12}')
                    except tk.TclError:
                        pass
                return
        self._cal_last = None
        self._hide_calendar_tip()

    def _draw_chart(self):
        c = self.chart
        c.delete('all')
        width = max(200, c.winfo_width())
        height = max(90, c.winfo_height())
        values = []
        today = date.today()
        for n in range(6, -1, -1):
            d = today - timedelta(days=n)
            values.append((d, int(self.stats.days.get(d.isoformat(), 0))))
        peak = max([v for _, v in values] + [1])
        left, right = 18, width - 14
        top, bottom = 12, height - 28
        slot = (right - left) / 7.0
        c.create_line(left, bottom, right, bottom, fill='#c9d8e6')
        weekdays = '一二三四五六日'
        for i, (d, sec) in enumerate(values):
            x0 = left + i * slot + slot * 0.22
            x1 = left + (i + 1) * slot - slot * 0.22
            bar_h = 0 if peak <= 0 else int((bottom - top) * sec / peak)
            y0 = bottom - max(2, bar_h) if sec > 0 else bottom
            color = '#4f9bd9' if d == today else '#9bc4e8'
            c.create_rectangle(x0, y0, x1, bottom, fill=color, outline='')
            c.create_text((x0 + x1) / 2, bottom + 10,
                          text=weekdays[d.weekday()], fill='#71859a',
                          font=('Microsoft YaHei UI', 8))
            if sec > 0:
                c.create_text((x0 + x1) / 2, max(4, y0 - 8),
                              text=format_hm(sec), fill='#4b647c',
                              font=('Microsoft YaHei UI', 7))

    @staticmethod
    def _session_label(item):
        start = str(item.get('start') or '')
        end = str(item.get('end') or '')
        try:
            ds = datetime.fromisoformat(start)
            de = datetime.fromisoformat(end) if end else None
            if de:
                return f'{ds.strftime("%m-%d %H:%M")}–{de.strftime("%H:%M")}'
            return ds.strftime('%m-%d %H:%M')
        except (TypeError, ValueError):
            return start or '—'

    @staticmethod
    def _last_study_label(value):
        try:
            dt = datetime.fromisoformat(str(value))
            return dt.strftime('%m-%d %H:%M')
        except (TypeError, ValueError):
            return ''

    def _fill_video_rows(self):
        tree = getattr(self, 'video_tree', None)
        if tree is None:
            return
        for iid in tree.get_children(''):
            tree.delete(iid)
        self._video_row_keys = {}
        try:
            rows = self.stats.video_rows()
        except Exception:
            rows = []
        if not rows:
            tree.insert('', 'end', values=('暂无按影片记录', '', '', ''))
            return
        for row in rows[:80]:
            iid = tree.insert('', 'end', values=(
                row.get('name') or row.get('key') or '',
                format_hm(row.get('today') or 0),
                format_hm(row.get('seconds') or 0),
                self._last_study_label(row.get('last_study')),
            ))
            key = str(row.get('key') or '')
            if key:
                self._video_row_keys[iid] = key

    def _fill_language_rows(self):
        tree = getattr(self, 'language_tree', None)
        if tree is None:
            return
        for iid in tree.get_children(''):
            tree.delete(iid)
        try:
            rows = self.stats.language_rows()
        except Exception:
            rows = []
        if not rows:
            tree.insert('', 'end', values=('暂无语言记录', '', '', '', ''))
            return
        total = sum(max(0, int(row.get('seconds') or 0)) for row in rows)
        for row in rows:
            seconds = max(0, int(row.get('seconds') or 0))
            percent = (seconds / total * 100.0) if total else 0.0
            tree.insert('', 'end', values=(
                _language_label(row.get('lang')),
                format_hm(row.get('today') or 0),
                format_hm(seconds),
                str(int(row.get('videos') or 0)),
                f'{percent:.1f}%',
            ))

    def _popup_stats_menu(self, event, items):
        menu = tk.Menu(self.win, tearoff=0)
        for label, command in items:
            menu.add_command(label=label, command=command)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass

    def _confirm_clear_all(self):
        if not messagebox.askyesno(
                '清空全部学习记录',
                '确定清空全部学习记录？\n\n'
                '今日/本周/累计、按影片记录和最近会话都会删除，且无法恢复。',
                parent=self.win):
            return
        try:
            self.stats.clear_all()
        except Exception as exc:
            messagebox.showerror('清空失败', str(exc), parent=self.win)
            return
        self.refresh()

    def _confirm_clear_video(self, key):
        rows = self._video_row_keys
        name = key
        for iid, row_key in rows.items():
            if row_key != key:
                continue
            try:
                name = str(self.video_tree.item(iid, 'values')[0] or key)
            except (tk.TclError, IndexError):
                name = key
            break
        if not messagebox.askyesno(
                '清除影片记录',
                f'确定清除《{name}》的学习记录？\n\n'
                '会从总时长和最近会话中移除该影片的时间，且无法恢复。',
                parent=self.win):
            return
        try:
            ok = self.stats.clear_video(key)
        except Exception as exc:
            messagebox.showerror('清除失败', str(exc), parent=self.win)
            return
        if not ok:
            messagebox.showinfo('清除影片记录', '没有找到该影片记录。', parent=self.win)
        self.refresh()

    def _show_stats_context_menu(self, event=None):
        """统一处理统计窗口右键；影片行与空白区域只显示不同菜单。"""
        key = ''
        iid = ''
        if (event is not None and
                getattr(event, 'widget', None) is self.video_tree):
            try:
                iid = self.video_tree.identify_row(event.y)
                if not iid:
                    selected = self.video_tree.selection()
                    iid = selected[0] if selected else ''
                key = self._video_row_keys.get(iid, '')
            except tk.TclError:
                key = ''
        if key:
            try:
                self.video_tree.selection_set(iid)
                self.video_tree.focus(iid)
                self.video_tree.see(iid)
            except tk.TclError:
                pass
            self._popup_stats_menu(event, [
                ('清除此影片学习记录', lambda: self._confirm_clear_video(key)),
                ('清空全部学习记录', self._confirm_clear_all),
            ])
        else:
            self._popup_stats_menu(event, [
                ('清空全部学习记录', self._confirm_clear_all),
            ])
        return 'break'

    def _fill_sessions(self):
        for iid in self.tree.get_children(''):
            self.tree.delete(iid)
        for item in self.stats.last_sessions(12):
            try:
                sec = int(item.get('seconds') or 0)
            except (TypeError, ValueError):
                sec = 0
            self.tree.insert('', 'end', values=(self._session_label(item),
                                               format_hm(sec)))

    def close(self):
        try:
            if self.win.winfo_exists() and self._on_geometry is not None:
                self._on_geometry(self.win.geometry())
        except Exception:
            pass
        if self._after is not None:
            try:
                self.win.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        try:
            self._cal_tip.destroy()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass

