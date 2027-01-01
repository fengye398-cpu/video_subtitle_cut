# -*- coding: utf-8 -*-
"""Regression: only the top toolbar uses flat buttons with blue hover.

- Global TButton / TCheckbutton keep the native vista 3D look (dialogs, find bar);
- FlatBar.TButton / FlatBar.TCheckbutton are flat with Windows blue hover + white text.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_flat_buttons_"))
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")

import tkinter as tk  # noqa: E402
from tkinter import ttk  # noqa: E402
from ui.editor.legacy_editor_window import _setup_flat_buttons  # noqa: E402


def main():
    root = tk.Tk()
    root.withdraw()
    try:
        style = ttk.Style(root)
        tbutton_layout_before = style.layout('TButton')
        tcheck_layout_before = style.layout('TCheckbutton')

        _setup_flat_buttons(root)
        assert 'VsaFlat.Button.border' in style.element_names()
        layout = style.layout('FlatBar.TButton')
        assert layout and layout[0][0] == 'VsaFlat.Button.border', layout

        # 其余按钮依旧是原生立体样式
        assert style.layout('TButton') == tbutton_layout_before
        assert style.layout('TCheckbutton') == tcheck_layout_before
        assert 'VsaFlat.Button.border' not in str(tbutton_layout_before)

        bg_map = dict(style.map('FlatBar.TButton', 'background'))
        fg_map = dict(style.map('FlatBar.TButton', 'foreground'))
        assert bg_map.get('active') == '#0078d7', bg_map
        assert bg_map.get('pressed') == '#005a9e', bg_map
        assert fg_map.get('active') == '#ffffff', fg_map
        assert bg_map.get('disabled') == 'SystemButtonFace', bg_map
        assert fg_map.get('disabled') == 'SystemGrayText', fg_map
        assert style.lookup('FlatBar.TButton', 'relief') == 'flat'
        assert str(style.lookup('FlatBar.TButton', 'borderwidth')) == '0'

        cbg = dict(style.map('FlatBar.TCheckbutton', 'background'))
        cfg = dict(style.map('FlatBar.TCheckbutton', 'foreground'))
        assert cbg.get('active') == '#0078d7' and cfg.get('active') == '#ffffff'

        # 幂等
        _setup_flat_buttons(root)
        assert style.layout('FlatBar.TButton')[0][0] == 'VsaFlat.Button.border'

        # 按钮回调依旧可用
        hits = []
        btn = ttk.Button(root, text='文件', style='FlatBar.TButton',
                         command=lambda: hits.append(1))
        btn.pack()
        root.update()
        btn.invoke()
        assert hits == [1]
    finally:
        root.destroy()
    print('smoke_flat_buttons OK')


if __name__ == '__main__':
    main()
