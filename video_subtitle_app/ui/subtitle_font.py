# -*- coding: utf-8 -*-
"""主程序/编辑器字幕表共用的字号样式。"""

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from config.settings import app_config

FONT_FAMILY = 'Microsoft YaHei UI'
STYLE_NAME = 'Subtitle.Treeview'
HEADING_STYLE = 'Subtitle.Treeview.Heading'
DEFAULT_SIZE = 10
MIN_SIZE = 8
MAX_SIZE = 24


def get_size() -> int:
    try:
        size = int(app_config.get('ui.subtitle_font_size', DEFAULT_SIZE))
    except (TypeError, ValueError):
        size = DEFAULT_SIZE
    return max(MIN_SIZE, min(MAX_SIZE, size))


def set_size(size: int):
    value = max(MIN_SIZE, min(MAX_SIZE, int(size)))
    app_config.set('ui.subtitle_font_size', value)
    return value


def font_tuple(size: int = None, bold: bool = False):
    value = get_size() if size is None else int(size)
    return (FONT_FAMILY, value, 'bold') if bold else (FONT_FAMILY, value)


def apply_named_fonts(root) -> int:
    """把 Tk 默认命名字体统一成中文字体，避免不同控件回退到不同字体。"""
    changed = 0
    for name in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont',
                 'TkHeadingFont', 'TkCaptionFont', 'TkSmallCaptionFont',
                 'TkIconFont', 'TkTooltipFont'):
        try:
            tkfont.nametofont(name, root=root).configure(family=FONT_FAMILY)
            changed += 1
        except (tk.TclError, AttributeError):
            pass
    return changed


def apply_style(widget) -> int:
    """把字幕表样式应用到当前 Tk 解释器；主程序和编辑器共用。"""
    size = get_size()
    style = ttk.Style(widget)
    font = tkfont.Font(widget, family=FONT_FAMILY, size=size)
    line = max(1, int(font.metrics('linespace')))
    style.configure(STYLE_NAME, font=font_tuple(size), rowheight=max(24, line + 9),
                    background='#ffffff', fieldbackground='#ffffff', foreground='#111111')
    style.configure(
        HEADING_STYLE,
        font=(FONT_FAMILY, max(MIN_SIZE, size - 1), 'bold'),
        rowheight=max(24, line + 9),
    )
    return size


def apply_to_tree(tree) -> int:
    size = apply_style(tree)
    try:
        tree.configure(style=STYLE_NAME)
    except tk.TclError:
        pass
    return size
