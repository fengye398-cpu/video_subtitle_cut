# -*- coding: utf-8 -*-
"""Verify the self-drawn SlimScrollbar on subtitle list and waveform timeline."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_slimsb_"))
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")
os.environ["USERPROFILE"] = str(TMP)
os.environ["HOME"] = str(TMP)

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
import tkinter as tk  # noqa: E402
from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.legacy_editor_window as legacy_module  # noqa: E402
from ui.editor.slim_scrollbar import (  # noqa: E402
    SlimScrollbar, THUMB_THICKNESS, MIN_THUMB_LEN)

legacy_module.messagebox.showerror = lambda *a, **k: None
legacy_module.messagebox.showwarning = lambda *a, **k: None
legacy_module.messagebox.showinfo = lambda *a, **k: None
legacy_module.messagebox.askyesno = lambda *a, **k: True


def wait(root, ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        root.update()
        time.sleep(0.03)


def test_unit_scrollbar(root):
    calls = []
    sb = SlimScrollbar(root, command=lambda *a: calls.append(a), orient="vertical")
    sb.place(x=10, y=10, width=20, height=200)
    root.update()

    # 内容未溢出：自动隐藏（画布上没有轨道/滑块）
    sb.set(0.0, 1.0)
    root.update()
    assert not sb.find_all(), sb.find_all()

    # 有溢出：画轨道 + 滑块两条圆头线，颜色用浅色默认值
    sb.set(0.25, 0.50)
    root.update()
    items = sb.find_all()
    assert len(items) == 2, items
    for i in items:
        assert sb.type(i) == "line"
        assert int(float(sb.itemcget(i, "width"))) == THUMB_THICKNESS
        assert sb.itemcget(i, "capstyle") == "round"
    fills = {sb.itemcget(i, "fill") for i in items}
    assert "#eef1f4" in fills and "#b9c5d2" in fills, fills
    assert sb.get() == (0.25, 0.5)

    # 滑块最短长度限制
    sb.set(0.0, 0.01)
    root.update()
    _lo, _span, thumb_len, _pos = sb._geometry()
    assert thumb_len >= MIN_THUMB_LEN, thumb_len

    # 悬停：滑块变深
    sb.set(0.25, 0.50)
    sb._on_enter(None)
    root.update()
    fills_hover = {sb.itemcget(i, "fill") for i in sb.find_all()}
    assert "#9fb0c1" in fills_hover, fills_hover
    sb._on_leave(None)
    root.update()

    # 拖拽滑块：命令收到 moveto 且分数增大
    lo, span, thumb_len, pos = sb._geometry()
    calls.clear()
    sb._on_press(SimpleNamespace(x=10, y=int(pos + thumb_len / 2)))
    sb._on_drag(SimpleNamespace(x=10, y=int(pos + thumb_len / 2 + 60)))
    sb._on_release(None)
    assert calls and calls[-1][0] == "moveto", calls
    assert calls[-1][1] > 0.25, calls

    # 点轨道空白处：直接跳转并进入拖动
    calls.clear()
    sb._on_press(SimpleNamespace(x=10, y=int(lo + span - 5)))
    sb._on_release(None)
    assert calls and calls[-1][0] == "moveto" and calls[-1][1] > 0.5, calls

    # 滚轮：scroll units
    calls.clear()
    sb._on_wheel(SimpleNamespace(delta=120))
    assert calls and calls[0] == ("scroll", -1, "units"), calls
    calls.clear()
    sb._on_wheel(SimpleNamespace(delta=-120))
    assert calls and calls[0] == ("scroll", 1, "units"), calls

    # 横向 + 深色（波形时间轴配色）
    hb = SlimScrollbar(root, command=lambda *a: calls.append(a),
                       orient="horizontal", variant="dark")
    hb.place(x=10, y=240, width=240, height=12)
    root.update()
    assert hb.orient == "horizontal"
    hb.set(0.0, 0.5)
    root.update()
    hfills = {hb.itemcget(i, "fill") for i in hb.find_all()}
    assert "#262b2e" in hfills and "#768492" in hfills, hfills
    lo, span, thumb_len, pos = hb._geometry()
    calls.clear()
    hb._on_press(SimpleNamespace(x=int(pos + thumb_len / 2), y=6))
    hb._on_drag(SimpleNamespace(x=int(pos + thumb_len / 2 + 80), y=6))
    hb._on_release(None)
    assert calls and calls[-1][0] == "moveto" and calls[-1][1] > 0.0, calls
    sb.destroy()
    hb.destroy()
    root.update()


def main():
    root = TkinterDnD.Tk()
    errors = []

    def on_error(exc, val, tb):
        errors.append((exc, val, tb))
        traceback.print_exception(exc, val, tb)

    root.report_callback_exception = on_error
    legacy = legacy_module.SubtitleEditorWindow(
        root, on_closed=lambda _to_library=False: None)

    def check():
        try:
            legacy._load_video(str(APP / "assets" / "preview_media.mp4"))
            legacy._load_srt(str(APP / "assets" / "preview_media.srt"))
            legacy.win.deiconify()
            legacy.win.lift()
            wait(root, 1800)
            test_unit_scrollbar(root)

            # 旧类名仍指向共享实现，文本弹窗里的用法不受影响
            assert legacy_module._SlimScrollbar is SlimScrollbar

            # 字幕列表：竖向 + 横向都用自绘条
            assert isinstance(legacy.tree_vsb, SlimScrollbar), type(legacy.tree_vsb)
            assert isinstance(legacy.tree_hsb, SlimScrollbar), type(legacy.tree_hsb)
            assert legacy.tree_vsb.orient == "vertical"
            assert legacy.tree_hsb.orient == "horizontal"
            assert not isinstance(legacy.tree_vsb, legacy_module.ttk.Scrollbar)
            assert legacy.tree.cget("yscrollcommand") and legacy.tree.cget("xscrollcommand")

            # 波形区：横向「Aegisub 绿波」自绘条（配色跟随时间轴主题）
            hbar = legacy.timeline.hbar
            assert isinstance(hbar, SlimScrollbar), type(hbar)
            assert hbar.orient == "horizontal"
            assert hbar._thumb_color == "#2f9a36", hbar._thumb_color
            assert hbar._bg == "#000000", hbar._bg

            # 波形横向滚动：自绘条命令真的能改视野
            legacy.timeline.min_duration = 200.0
            legacy.timeline.set_view_start(0.0)
            wait(root, 80)
            hbar._command("moveto", 0.4)
            wait(root, 80)
            assert legacy.timeline.view_start > 0.0, legacy.timeline.view_start
            legacy.timeline.request_redraw()
            wait(root, 120)
            assert hbar.get()[0] > 0.0, hbar.get()
            assert len(hbar.find_all()) == 2, hbar.find_all()

            # 字幕列表竖条：插入足够多行后出现溢出，滑块出现且可滚动
            for i in range(80):
                legacy.tree.insert("", "end", values=(i, "00:00:01.000", "row %d" % i))
            legacy.tree.yview_moveto(0.5)
            wait(root, 180)
            assert 0.0 < legacy.tree_vsb.get()[0] < 1.0, legacy.tree_vsb.get()
            assert len(legacy.tree_vsb.find_all()) == 2

            # 文字不被裁：把第 0 行改成长句 -> 原文列自动撑宽到能放下整句，
            # 列总宽超出视口时横向自绘条出现，拖到最右可看到句尾
            long_text = ("Let's clean up quickly before Mummy sees the messy "
                         "puddles all over the kitchen floor.")
            legacy.entries[0]["text"] = long_text
            legacy._refresh_row(0)
            wait(root, 360)
            need = legacy._text_column_needs()["primary"]
            assert need > 0, need
            assert int(legacy.tree.column("primary", "width")) >= need, (
                legacy.tree.column("primary", "width"), need)
            assert legacy.tree.xview()[1] < 1.0, legacy.tree.xview()
            assert len(legacy.tree_hsb.find_all()) == 2
            legacy.tree.xview_moveto(1.0)
            wait(root, 150)
            assert legacy.tree_hsb.get()[1] == 1.0, legacy.tree_hsb.get()

            # 手动列宽模式（用户拖过列宽）：文字列同样不允许小于最长文本宽度
            legacy._columns_manual = True
            legacy.tree.column("primary", width=80)
            legacy._fit_columns()
            wait(root, 80)
            assert int(legacy.tree.column("primary", "width")) >= need, (
                legacy.tree.column("primary", "width"), need)
            legacy._columns_manual = False

            # 字幕列表横条：把列拉宽制造横向溢出，滚动后滑块出现
            legacy.tree.column("primary", width=4000)
            wait(root, 120)
            legacy.tree.xview_moveto(0.3)
            wait(root, 150)
            assert legacy.tree_hsb.get()[0] > 0.0, legacy.tree_hsb.get()
            assert len(legacy.tree_hsb.find_all()) == 2

            legacy.close(False)
            wait(root, 200)
            print("SUBTITLELEARN_SLIM_SCROLLBARS", {
                "list_vsb": True, "list_hsb": True, "timeline_hbar": True,
                "drag_moveto": True, "dark_theme": True, "auto_hide": True,
            }, flush=True)
        except Exception:
            traceback.print_exc()
            raise
        finally:
            try:
                legacy.close(False)
            except Exception:
                pass
            root.after(250, root.destroy)

    root.after(1100, check)
    root.mainloop()
    try:
        shutil.rmtree(TMP, ignore_errors=True)
    except Exception:
        pass
    os._exit(1 if errors else 0)


if __name__ == "__main__":
    main()
