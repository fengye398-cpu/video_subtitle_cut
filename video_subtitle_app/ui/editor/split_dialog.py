#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
拆分字幕弹窗：原文、译文各一个文本框，导入时各占一行
  在原文里按回车 = 切点（原文必须 2 行）
  译文也换行就按你切的地方同步切分；不换行则按原文的切开比例自动分好（译文可以留空）
切点时间 = 播放头位置，由编辑器传入，这里不能改。只有“确认”按钮；关闭窗口等于取消。
"""

import tkinter as tk
from tkinter import ttk

try:
    from icon_manager import set_window_icon
except Exception:                                   # 图标不可用时不影响功能
    def set_window_icon(window, *a, **k):
        pass


def split_by_ratio(text: str, frac: float):
    """把一段文字按比例切成前后两半，切点就近落在空格 / 标点之后；没有这类位置就直接按比例切"""
    text = text.strip()
    if not text:
        return '', ''
    if len(text) == 1:
        return text, ''
    target = max(1, min(len(text) - 1, round(len(text) * frac)))
    marks = ' ,.;:!?，。；：！？、'
    best = None
    for k in range(1, len(text)):
        if text[k - 1] in marks:
            if best is None or abs(k - target) < abs(best - target):
                best = k
    cut = best if (best is not None and abs(best - target) <= max(3, len(text) // 3)) else target
    return text[:cut].strip(), text[cut:].strip()


def _text_lines(raw: str):
    """文本框内容 -> 非空行列表（去掉首尾空白，忽略空行）"""
    raw = (raw or '').replace('\r\n', '\n').replace('\r', '\n')
    return [x.strip() for x in raw.split('\n') if x.strip()]


def parse_split(primary_raw: str, secondary_raw: str):
    """解析两个文本框，返回 ((原文前, 原文后, 译文前, 译文后), 错误)
    原文必须正好 2 行（回车处就是切点）；译文最多 2 行，只有 1 行时按原文切口比例自动分"""
    p = _text_lines(primary_raw)
    if not p:
        return None, "原文不能为空"
    if len(p) == 1:
        return None, "请在原文要切开的地方按回车（原文需要 2 行）"
    if len(p) > 2:
        return None, "原文只保留 2 行：在切点处换行"
    s = _text_lines(secondary_raw)
    if len(s) > 2:
        return None, "译文最多 2 行：在切点处换行"
    p1, p2 = p
    if len(s) == 2:
        s1, s2 = s
    elif len(s) == 1:
        ratio = len(p1) / max(1, len(p1) + len(p2))
        s1, s2 = split_by_ratio(s[0], ratio)
    else:
        s1, s2 = '', ''
    return (p1, p2, s1, s2), ''


class SplitDialog:
    def __init__(self, parent, index: int, cut_text: str, primary: str, secondary: str, on_confirm):
        """on_confirm(原文前, 原文后, 译文前, 译文后)：校验通过后调用，调用后窗口关闭"""
        self.on_confirm = on_confirm
        self.win = tk.Toplevel(parent)
        self.win.withdraw()
        self.win.title("拆分字幕")
        self.win.transient(parent)
        set_window_icon(self.win)
        body = ttk.Frame(self.win, padding=10)
        body.pack(fill=tk.BOTH, expand=True)
        ttk.Label(body, text=f"#{index + 1}  在 {cut_text} 处拆分").pack(anchor='w')
        ttk.Label(body, text="原文：在要切开的地方按回车（回车处就是切点，必须 2 行）").pack(anchor='w', pady=(8, 2))
        self.text = self._box(body, primary)
        ttk.Label(body, text="译文：也换行就跟着切；不换行就按原文切口比例自动分（可留空）").pack(anchor='w', pady=(8, 2))
        self.text2 = self._box(body, secondary)
        self.tip = ttk.Label(body, text="", foreground='#c62828')
        self.tip.pack(anchor='w', pady=(6, 0))
        row = ttk.Frame(body)
        row.pack(fill=tk.X, pady=(6, 0))
        self.btn = ttk.Button(row, text="确认", command=self._confirm)
        self.btn.pack(side=tk.RIGHT)
        self.win.update_idletasks()
        w, h = self.win.winfo_width(), self.win.winfo_height()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
        self.win.geometry(f"+{x}+{y}")
        self.win.deiconify()
        self.win.grab_set()
        self.text.focus_set()

    def _box(self, parent, content: str):
        """单个文本框 + 横向滚动条：不自动换行，看得见“真换行”和“排版换行”的区别"""
        box = ttk.Frame(parent)
        box.pack(fill=tk.BOTH, expand=True)
        t = tk.Text(box, width=64, height=3, wrap='none', undo=True)
        xs = ttk.Scrollbar(box, orient='horizontal', command=t.xview)
        t.configure(xscrollcommand=xs.set)
        t.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        xs.pack(side=tk.BOTTOM, fill=tk.X)
        t.insert('1.0', content or '')
        t.mark_set('insert', 'end-1c')
        t.bind('<Key>', lambda e: self.tip.config(text=''))      # 一改动就清掉上一次的提示
        return t

    def _confirm(self):
        res, err = parse_split(self.text.get('1.0', 'end-1c'), self.text2.get('1.0', 'end-1c'))
        if err:
            self.tip.config(text=err)
            return
        self.win.destroy()
        self.on_confirm(*res)
