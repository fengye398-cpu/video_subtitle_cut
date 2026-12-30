import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

class SearchBarWidget(ttk.Frame):
    """搜索栏组件"""
    
    def __init__(self, parent):
        super().__init__(parent)

        self.search_callback: Optional[Callable] = None
        self.current_keyword = ""
        self.current_mode = "fuzzy"  # 记录当前搜索模式

        # 缓存扩展字幕行参数，用于判断是否需要重新搜索
        self.current_context_before = 0
        self.current_context_after = 0

        # 上下文扩展设置
        self.context_enabled = False
        self.context_before = 0
        self.context_after = 0
        self.return_focus_callback = None
        self.manage_marks_callback = None
        self.mark_menu_callback = None
        self.filter_marks_callback = None

        self.create_widgets()
        self.bind_events()
        try:
            self.search_var.trace_add('write', self._on_search_text_trace)
            self.search_entry.bind('<Button-1>', lambda _e: self.search_entry.focus_set(), add='+')
        except Exception:
            pass
        try:
            self.after(120, self._log_context_check_state)
        except Exception:
            pass
    
    def _log_context_check_state(self, tag='init'):
        try:
            from core import debug_trace as _dt
            enabled = bool(self.context_enabled)
            _dt.trace('SEARCH', 'context_check', tag=tag,
                      var=enabled,
                      state=['selected'] if enabled else [],
                      selected=enabled,
                      alternate=False,
                      enabled=enabled)
        except Exception:
            pass

    def _on_search_text_trace(self, *args):
        try:
            from core import debug_trace as _dt
            f = self.focus_get()
            _dt.trace('SEARCH', 'entry_text', text=self.search_var.get(),
                      entry=getattr(self, 'search_entry', None).get() if getattr(self, 'search_entry', None) else None,
                      focus=(f.winfo_class() if f is not None else None),
                      state=self.search_entry.cget('state'))
        except Exception:
            pass

    def _trace_search(self, action, **kv):
        try:
            from core import debug_trace as _dt
            _dt.trace('SEARCH', 'action', action=action,
                      keyword=self.search_var.get(),
                      entry_text=self.search_entry.get(),
                      mode=self.current_mode,
                      context=bool(self.context_enabled_var.get()),
                      callback=bool(self.search_callback),
                      entry_state=self.search_entry.cget('state'), **kv)
        except Exception:
            pass

    def create_widgets(self):
        """创建组件"""
        # 第一行：文本搜索
        first_row = ttk.Frame(self)
        first_row.pack(fill=tk.X, pady=(0, 5))

        # 搜索标签
        ttk.Label(first_row, text="搜索:").pack(side=tk.LEFT, padx=(0, 5))

        # 搜索输入框
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(first_row, textvariable=self.search_var, width=30)
        self.search_entry.pack(side=tk.LEFT, padx=(0, 5))

        # 搜索按钮
        ttk.Button(first_row, text="搜索", command=self.do_search).pack(side=tk.LEFT, padx=(0, 5))

        # 清空按钮
        ttk.Button(first_row, text="清空", command=self.clear_search).pack(side=tk.LEFT, padx=(0, 10))

        # 搜索模式选择
        mode_frame = ttk.Frame(first_row)
        mode_frame.pack(side=tk.LEFT, padx=(10, 0))

        ttk.Label(mode_frame, text="模式:").pack(side=tk.LEFT, padx=(0, 5))

        self.search_mode_var = tk.StringVar(value="fuzzy")
        self.mode_fuzzy = tk.Radiobutton(
            mode_frame, text="模糊",
            value="fuzzy", command=lambda: self.on_mode_changed('fuzzy'),
            bg='#f0f0f0', fg='black', activebackground='#e8e8e8',
            selectcolor='white', relief='flat', bd=0, highlightthickness=0)
        self.mode_fuzzy.pack(side=tk.LEFT, padx=(0, 5))
        self.mode_exact = tk.Radiobutton(
            mode_frame, text="精确",
            value="exact", command=lambda: self.on_mode_changed('exact'),
            bg='#f0f0f0', fg='black', activebackground='#e8e8e8',
            selectcolor='white', relief='flat', bd=0, highlightthickness=0)
        self.mode_exact.pack(side=tk.LEFT, padx=(0, 5))
        self.mode_regex = tk.Radiobutton(
            mode_frame, text="正则",
            value="regex", command=lambda: self.on_mode_changed('regex'),
            bg='#f0f0f0', fg='black', activebackground='#e8e8e8',
            selectcolor='white', relief='flat', bd=0, highlightthickness=0)
        self.mode_regex.pack(side=tk.LEFT)
        self.mode_fuzzy.select()
        self.mode_exact.deselect()
        self.mode_regex.deselect()
        # 上下文扩展控制
        context_frame = ttk.Frame(first_row)
        context_frame.pack(side=tk.LEFT, padx=(10, 0))

        # 扩展字幕行复选框
        self.context_enabled_var = tk.BooleanVar(value=False)
        self.context_checkbox = tk.Checkbutton(
            context_frame,
            text="扩展字幕行",
            command=self.on_context_enabled_changed,
            onvalue=True, offvalue=False,
            bg='#f0f0f0', fg='black', activebackground='#e8e8e8',
            activeforeground='black', selectcolor='white',
            relief='flat', bd=0, highlightthickness=0, takefocus=True
        )
        self.context_checkbox.pack(side=tk.LEFT, padx=(0, 5))
        self.context_checkbox.deselect()

        # 添加 tooltip 提示
        self._create_tooltip(self.context_checkbox, "为匹配字幕行添加上下文，便于学习理解")

        # 上文行数
        ttk.Label(context_frame, text="上:").pack(side=tk.LEFT, padx=(0, 2))
        self.context_before_var = tk.IntVar(value=0)
        self.context_before_spinbox = tk.Spinbox(
            context_frame,
            from_=0,
            to=99,
            width=5,
            textvariable=self.context_before_var,
            command=self.on_context_changed,
            bg='white', fg='black', buttonbackground='#f0f0f0',
            relief='solid', bd=1, highlightthickness=0
        )
        self.context_before_spinbox.pack(side=tk.LEFT, padx=(0, 5))

        # 下文行数
        ttk.Label(context_frame, text="下:").pack(side=tk.LEFT, padx=(0, 2))
        self.context_after_var = tk.IntVar(value=0)
        self.context_after_spinbox = tk.Spinbox(
            context_frame,
            from_=0,
            to=99,
            width=5,
            textvariable=self.context_after_var,
            command=self.on_context_changed,
            bg='white', fg='black', buttonbackground='#f0f0f0',
            relief='solid', bd=1, highlightthickness=0
        )
        self.context_after_spinbox.pack(side=tk.LEFT, padx=(0, 5))

        # 搜索结果信息
        self.result_label = ttk.Label(first_row, text="", foreground="gray")
        self.result_label.pack(side=tk.RIGHT, padx=(10, 0))

        # 第二行：时间区间过滤
        second_row = ttk.Frame(self)
        second_row.pack(fill=tk.X)

        # 时间区间标签
        ttk.Label(second_row, text="时间区间:").pack(side=tk.LEFT, padx=(0, 5))

        # 开始时间输入框
        ttk.Label(second_row, text="开始时间:").pack(side=tk.LEFT, padx=(10, 5))
        self.start_time_var = tk.StringVar()
        self.start_time_entry = ttk.Entry(second_row, textvariable=self.start_time_var, width=15)
        self.start_time_entry.pack(side=tk.LEFT, padx=(0, 5))

        # 结束时间输入框
        ttk.Label(second_row, text="结束时间:").pack(side=tk.LEFT, padx=(10, 5))
        self.end_time_var = tk.StringVar()
        self.end_time_entry = ttk.Entry(second_row, textvariable=self.end_time_var, width=15)
        self.end_time_entry.pack(side=tk.LEFT, padx=(0, 5))

        # 时间过滤按钮
        ttk.Button(second_row, text="时间过滤", command=self.do_time_filter).pack(side=tk.LEFT, padx=(10, 5))

        # 清空时间过滤按钮
        ttk.Button(second_row, text="清空时间", command=self.clear_time_filter).pack(side=tk.LEFT, padx=(0, 10))

        # 标记操作：筛选 / 标记（放在清空时间后面；管理在标记菜单里）
        self.filter_marks_button = ttk.Button(
            second_row, text="筛选 ▾", command=self._on_filter_marks, state='disabled')
        self.filter_marks_button.pack(side=tk.LEFT, padx=(0, 5))
        self.mark_menu_button = ttk.Button(
            second_row, text="标记 ▾", command=self._on_mark_menu, state='disabled')
        self.mark_menu_button.pack(side=tk.LEFT)
    
    def bind_events(self):
        """绑定事件"""
        # 回车键搜索
        self.search_entry.bind('<Return>', lambda e: self.do_search())

        # 上下文上下行：输入时黄色，Enter/失焦应用并恢复白色
        for box in (self.context_before_spinbox, self.context_after_spinbox):
            box.bind('<Return>', lambda e: (self.on_context_changed(),
                                            self._return_focus_after_context()))
            box.bind('<FocusOut>', lambda e: self.on_context_changed())
            box.bind('<KeyRelease>', lambda e: self._update_context_pending_bg())

        # 时间输入框回车键触发过滤
        self.start_time_entry.bind('<Return>', lambda e: self.do_time_filter())
        self.end_time_entry.bind('<Return>', lambda e: self.do_time_filter())

        # 实时搜索（可选）
        # self.search_var.trace('w', self.on_search_text_changed)
    
    def set_search_callback(self, callback: Callable):
        """设置搜索回调函数"""
        self.search_callback = callback

    def set_return_focus_callback(self, callback):
        """上下文输入按 Enter 应用后，把焦点交还给列表/表格。"""
        self.return_focus_callback = callback

    def _return_focus_after_context(self):
        try:
            if self.return_focus_callback:
                self.return_focus_callback()
            else:
                self.focus_set()
        except Exception:
            pass
    
    def do_search(self):
        """执行搜索"""
        self._trace_search('do_search')
        try:
            keyword = (self.search_entry.get() or self.search_var.get()).strip()
        except Exception:
            keyword = self.search_var.get().strip()
        current_mode = self.current_mode
        if not keyword:
            self.result_label.config(text="请输入搜索关键词")
            self.search_entry.focus_set()
            self._trace_search('empty_search_ignored')
            return

        # 获取当前的扩展字幕行参数
        current_context_before = 0
        current_context_after = 0
        if self.context_enabled:
            try:
                current_context_before = int(self.context_before_spinbox.get())
                current_context_after = int(self.context_after_spinbox.get())
            except (TypeError, ValueError, tk.TclError):
                pass

        # 当关键词、模式或扩展字幕行参数改变时，触发搜索
        if (keyword != self.current_keyword or
            current_mode != self.current_mode or
            current_context_before != self.current_context_before or
            current_context_after != self.current_context_after):

            # 更新缓存值
            self.current_keyword = keyword
            self.current_mode = current_mode
            self.current_context_before = current_context_before
            self.current_context_after = current_context_after

            if self.search_callback:
                self.search_callback(keyword)

            # 更新结果显示
            if keyword:
                self.result_label.config(text=f"搜索: '{keyword}'")
            else:
                self.result_label.config(text="")
    
    def set_mark_callbacks(self, manage_callback=None, mark_callback=None,
                           filter_callback=None):
        self.manage_marks_callback = manage_callback
        self.mark_menu_callback = mark_callback
        self.filter_marks_callback = filter_callback
        for btn, cb in ((self.mark_menu_button, mark_callback),
                        (self.filter_marks_button, filter_callback)):
            try:
                btn.config(state=('normal' if cb else 'disabled'))
            except tk.TclError:
                pass

    def _on_mark_menu(self):
        if callable(self.mark_menu_callback):
            self.mark_menu_callback()

    def _on_filter_marks(self):
        if callable(self.filter_marks_callback):
            self.filter_marks_callback()

    def clear_search(self):
        """清空搜索"""
        self._trace_search('clear_search')
        try:
            self.search_entry.delete(0, tk.END)
        except Exception:
            pass
        self.search_var.set("")
        self.current_keyword = ""
        self.current_mode = self.current_mode
        self.result_label.config(text="")

        if self.search_callback:
            self.search_callback("")
    
    def focus_search(self):
        """聚焦到搜索框"""
        self.search_entry.focus_set()
        self.search_entry.select_range(0, tk.END)
    
    def get_search_keyword(self) -> str:
        """获取当前搜索关键词"""
        return self.current_keyword
    
    def set_search_keyword(self, keyword: str):
        """设置搜索关键词"""
        self.search_var.set(keyword)
        self.current_keyword = keyword
    
    def get_search_options(self) -> dict:
        """获取搜索选项"""
        options = {'mode': self.current_mode}
        if self.context_enabled:
            try:
                before = int(self.context_before_spinbox.get())
                after = int(self.context_after_spinbox.get())
                if 0 <= before <= 99 and 0 <= after <= 99:
                    options['context_before'] = before
                    options['context_after'] = after
            except (TypeError, ValueError, tk.TclError):
                pass
        return options

    def get_search_mode(self) -> str:
        """获取搜索模式"""
        return self.current_mode
    
    def set_result_info(self, info: str):
        """设置搜索结果信息"""
        self.result_label.config(text=info)
    
    def on_search_text_changed(self, *args):
        """搜索文本改变事件（实时搜索用）"""
        # 可以实现实时搜索功能
        pass

    def on_mode_changed(self, mode=None):
        """搜索模式改变事件；显式维护三个单选项的选中状态。"""
        if mode in ('fuzzy', 'exact', 'regex'):
            self.current_mode = mode
            self.search_mode_var.set(mode)
            for value, widget in (('fuzzy', self.mode_fuzzy),
                                  ('exact', self.mode_exact),
                                  ('regex', self.mode_regex)):
                if value == mode:
                    widget.select()
                else:
                    widget.deselect()
        self._trace_search('mode_changed')
        if self.current_keyword:
            self.do_search()

    def on_context_enabled_changed(self):
        """上下文扩展启用状态改变事件；不依赖易失的 Tk 变量。"""
        self.context_enabled = not self.context_enabled
        self.context_enabled_var.set(self.context_enabled)
        if self.context_enabled:
            self.context_checkbox.select()
        else:
            self.context_checkbox.deselect()
        self._log_context_check_state('toggle')
        if self.current_keyword:
            self.do_search()

    def _update_context_pending_bg(self):
        """上下文数值未应用时黄色；非法输入淡红；等于生效值白色。"""
        for box, current in ((self.context_before_spinbox, self.context_before),
                             (self.context_after_spinbox, self.context_after)):
            try:
                raw = box.get().strip()
                if not raw:
                    box.config(bg='#ffff00')
                    continue
                try:
                    val = int(raw)
                except ValueError:
                    box.config(bg='#FFCDD2')
                    continue
                if val < 0 or val > 99 or val != current:
                    box.config(bg='#ffff00')
                else:
                    box.config(bg='white')
            except tk.TclError:
                pass

    def on_context_changed(self):
        """应用上下文上下行数值；非法输入回退到上次生效值。"""
        try:
            raw_before = self.context_before_spinbox.get().strip()
            raw_after = self.context_after_spinbox.get().strip()
            before = max(0, min(99, int(raw_before)))
            after = max(0, min(99, int(raw_after)))
        except (TypeError, ValueError, tk.TclError):
            before, after = self.context_before, self.context_after
        self.context_before = before
        self.context_after = after
        self.context_before_var.set(before)
        self.context_after_var.set(after)
        self.context_before_spinbox.config(bg='white')
        self.context_after_spinbox.config(bg='white')
        if self.context_enabled and self.current_keyword:
            self.do_search()

    def _create_tooltip(self, widget, text):
        """为控件创建 tooltip 提示"""
        def on_enter(event):
            # 创建提示窗口
            tooltip = tk.Toplevel()
            tooltip.wm_overrideredirect(True)
            tooltip.wm_geometry(f"+{event.x_root+10}+{event.y_root+10}")

            label = tk.Label(
                tooltip,
                text=text,
                background="lightyellow",
                relief=tk.SOLID,
                borderwidth=1,
                font=('', 9)
            )
            label.pack()

            # 保存引用
            widget._tooltip = tooltip

        def on_leave(event):
            # 销毁提示窗口
            if hasattr(widget, '_tooltip'):
                widget._tooltip.destroy()
                del widget._tooltip

        widget.bind('<Enter>', on_enter)
        widget.bind('<Leave>', on_leave)

    def do_time_filter(self):
        """执行时间区间过滤"""
        self._trace_search('time_filter', start=self.start_time_var.get(), end=self.end_time_var.get())
        try:
            start_time_str = (self.start_time_entry.get() or self.start_time_var.get()).strip()
            end_time_str = (self.end_time_entry.get() or self.end_time_var.get()).strip()
        except Exception:
            start_time_str = self.start_time_var.get().strip()
            end_time_str = self.end_time_var.get().strip()

        # 验证时间格式并转换为秒数
        start_time_seconds = None
        end_time_seconds = None

        if start_time_str:
            start_time_seconds = self.parse_time_to_seconds(start_time_str)
            if start_time_seconds is None:
                from tkinter import messagebox
                messagebox.showerror(
                    "时间格式错误",
                    f"开始时间格式错误\n\n正确格式: HH:MM:SS,mmm\n示例: 00:00:05,000"
                )
                return

        if end_time_str:
            end_time_seconds = self.parse_time_to_seconds(end_time_str)
            if end_time_seconds is None:
                from tkinter import messagebox
                messagebox.showerror(
                    "时间格式错误",
                    f"结束时间格式错误\n\n正确格式: HH:MM:SS,mmm\n示例: 00:00:10,000"
                )
                return

        # 验证时间范围合理性
        if start_time_seconds is not None and end_time_seconds is not None:
            if start_time_seconds >= end_time_seconds:
                from tkinter import messagebox
                messagebox.showerror(
                    "时间范围错误",
                    "开始时间必须小于结束时间"
                )
                return

        # 执行过滤（通过搜索回调）
        if self.search_callback:
            # 构建时间过滤关键词（特殊格式）
            filter_keyword = f"__TIME_FILTER__:{start_time_seconds or 0}:{end_time_seconds or float('inf')}"
            self.search_callback(filter_keyword)

            # 更新结果显示
            if start_time_str or end_time_str:
                time_range_text = ""
                if start_time_str and end_time_str:
                    time_range_text = f"{start_time_str} ~ {end_time_str}"
                elif start_time_str:
                    time_range_text = f">= {start_time_str}"
                else:
                    time_range_text = f"<= {end_time_str}"
                self.result_label.config(text=f"时间过滤: {time_range_text}")
            else:
                self.result_label.config(text="")

    def clear_time_filter(self):
        """清空时间过滤"""
        self._trace_search('clear_time_filter')
        for entry, var in ((self.start_time_entry, self.start_time_var),
                           (self.end_time_entry, self.end_time_var)):
            try:
                entry.delete(0, tk.END)
            except Exception:
                pass
            var.set("")
        self.result_label.config(text="")

        # 重新加载所有数据
        if self.search_callback:
            self.search_callback("")

    def parse_time_to_seconds(self, time_str: str) -> Optional[float]:
        """解析时间字符串为秒数

        Args:
            time_str: 时间字符串，格式: HH:MM:SS,mmm

        Returns:
            秒数（浮点数），格式错误返回None
        """
        import re

        # 时间格式正则：HH:MM:SS,mmm
        pattern = r'^(\d{2}):(\d{2}):(\d{2}),(\d{3})$'
        match = re.match(pattern, time_str)

        if not match:
            return None

        try:
            hours = int(match.group(1))
            minutes = int(match.group(2))
            seconds = int(match.group(3))
            milliseconds = int(match.group(4))

            # 验证范围
            if minutes >= 60 or seconds >= 60 or milliseconds >= 1000:
                return None

            # 转换为总秒数
            total_seconds = hours * 3600 + minutes * 60 + seconds + milliseconds / 1000.0
            return total_seconds

        except ValueError:
            return None

    def get_time_filter(self) -> tuple:
        """获取当前时间过滤条件

        Returns:
            (start_seconds, end_seconds) 元组，未设置的返回None
        """
        start_time_str = self.start_time_var.get().strip()
        end_time_str = self.end_time_var.get().strip()

        start_seconds = self.parse_time_to_seconds(start_time_str) if start_time_str else None
        end_seconds = self.parse_time_to_seconds(end_time_str) if end_time_str else None

        return (start_seconds, end_seconds)

