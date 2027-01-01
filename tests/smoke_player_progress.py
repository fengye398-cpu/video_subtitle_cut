# -*- coding: utf-8 -*-
"""Unit checks for the custom video progress strip and its time mapping."""
from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))

from ui.editor import player_progress as pp  # noqa: E402
from ui.editor.player_progress import PlayerProgressBar  # noqa: E402


def main():
    root = tk.Tk()
    root.withdraw()
    seeks = []
    bar = PlayerProgressBar(root, on_seek=seeks.append)
    try:
        # 进度条底色与视频区黑色一致、高度贴近滚条，不再是一块显眼的蓝色横条。
        assert bar.canvas.cget("bg").lower() == "#000000", bar.canvas.cget("bg")
        assert int(bar.canvas.cget("height")) == pp._dpi_px(pp.STRIP_HEIGHT)
        assert pp.STRIP_HEIGHT <= 28, pp.STRIP_HEIGHT
        assert bar._bubble.visible is False
        # 默认收起：不画任何内容（整窗色键透明），只露出视频画面。
        assert bar.revealed is False
        assert list(bar.find_all()) == []
        bar.set_state(30, 120)
        assert bar._current_text == "00:30", bar._current_text
        assert bar._remaining_text == "01:30", bar._remaining_text
        assert bar._total_text == "02:00", bar._total_text
        # 收起状态下 set_state 也不应画出内容。
        assert list(bar.find_all()) == []
        # 显示后绘制时间文字：无描边、加粗放大；Pillow 可用时是 1 张纯色硬边
        # 文字图（无近黑描边像素），回退 Tk 文字时只有 1 条主体亮字。
        bar.reveal()
        assert bar.revealed is True
        kinds = [bar.type(i) for i in bar.find_all()]
        if "image" in kinds:
            assert kinds.count("image") == 1, kinds
            assert bar._time_text_photo("01:38 / 08:33", pp.TEXT) is not None
            assert bar._font.measure("01:38") > 0
        else:
            text_items = [i for i in bar.find_all() if bar.type(i) == "text"]
            assert len(text_items) == 1, len(text_items)
            assert bar.itemcget(text_items[0], "fill").lower() == pp.TEXT.lower()
        bar.hide_now()
        assert bar.revealed is False
        assert list(bar.find_all()) == []

        # 滑块：纯白实心小圆点（只有一个圆，无蓝色内芯），半径对齐轨道线宽级别，
        # 不再是旧版的大号「白圈蓝心」滑块；悬停/拖动只略放大。
        bar.reveal()
        bar.set_state(30, 120)
        bar.canvas.winfo_width = lambda: 400
        bar.canvas.winfo_height = lambda: bar.canvas.winfo_reqheight()
        bar._redraw()
        ovals = [i for i in bar.find_all() if bar.type(i) == "oval"]
        assert len(ovals) == 1, ovals
        assert bar.itemcget(ovals[0], "fill").lower() == pp.THUMB.lower()
        coords = [float(v) for v in bar.coords(ovals[0])]
        rest_r = (coords[2] - coords[0]) / 2.0
        assert abs(rest_r - pp._dpi_px(4.0)) < 1e-6, rest_r
        assert rest_r <= pp._dpi_px(5), rest_r
        bar._dragging = True
        bar._redraw()
        ovals = [i for i in bar.find_all() if bar.type(i) == "oval"]
        assert len(ovals) == 1, ovals
        coords = [float(v) for v in bar.coords(ovals[0])]
        drag_r = (coords[2] - coords[0]) / 2.0
        assert drag_r > rest_r and drag_r <= pp._dpi_px(5), drag_r
        bar._dragging = False
        bar.hide_now()

        bar.set_state(3661, 7200)
        assert bar._current_text == "1:01:01", bar._current_text
        assert bar._remaining_text == "0:58:59", bar._remaining_text
        assert bar._total_text == "2:00:00", bar._total_text

        bar.set_state(0, 0)
        assert bar._remaining_text == "--:--", bar._remaining_text
        assert bar._total_text == "--:--", bar._total_text

        # Fixed track bounds avoid depending on widget mapping in headless tests.
        bar.set_state(0, 100)
        bar._track_left, bar._track_right = 10.0, 110.0
        assert abs(bar.time_from_x(60) - 50.0) < 1e-6
        assert bar.time_from_x(0) == 0.0
        assert bar.time_from_x(500) == 100.0

        # 悬浮时间码：轨道内跟随，端点夹紧；超出轨道范围不显示。
        assert bar._hover_target_x(60) == 60.0
        assert bar._hover_target_x(110) == 110.0
        assert bar._hover_target_x(500) is None
        assert bar._hover_target_x(-500) is None
        bar.reveal()
        bar._track_left, bar._track_right = 10.0, 110.0
        bar._on_motion(SimpleNamespace(x=60))
        assert bar._hover_x == 60.0
        bar._on_leave()
        assert bar._hover_x is None

        bar._track_left, bar._track_right = 10.0, 110.0
        bar._on_press(SimpleNamespace(x=60))
        assert seeks and abs(seeks[-1] - 50.0) < 1e-6, seeks
        bar._track_left, bar._track_right = 10.0, 110.0
        bar._on_release(SimpleNamespace(x=110))
        assert abs(seeks[-1] - 100.0) < 1e-6, seeks
        assert not bar._dragging

        # 单击：按下已经 seek 到目标，松开同一位置不能再重复 seek（否则首次播放会重复几帧）。
        seeks.clear()
        bar._track_left, bar._track_right = 10.0, 110.0
        bar._on_press(SimpleNamespace(x=60))
        bar._track_left, bar._track_right = 10.0, 110.0
        bar._on_release(SimpleNamespace(x=60))
        assert len(seeks) == 1, seeks
        assert abs(seeks[0] - 50.0) < 1e-6, seeks

        # 拖动后松开：收尾目标与最后一次不同，要补一次 seek。
        seeks.clear()
        bar._last_emit = 0.0
        bar._track_left, bar._track_right = 10.0, 110.0
        bar._on_press(SimpleNamespace(x=20))
        bar._last_emit = 0.0
        bar._track_left, bar._track_right = 10.0, 110.0
        bar._on_drag(SimpleNamespace(x=70))
        bar._track_left, bar._track_right = 10.0, 110.0
        bar._on_release(SimpleNamespace(x=90))
        assert len(seeks) == 3, seeks
        assert abs(seeks[-1] - 80.0) < 1e-6, seeks
        assert not bar._dragging

        # 快速连点同一位置：新的按下仍然立即生效。
        seeks.clear()
        for _ in range(2):
            bar._track_left, bar._track_right = 10.0, 110.0
            bar._on_press(SimpleNamespace(x=60))
            bar._track_left, bar._track_right = 10.0, 110.0
            bar._on_release(SimpleNamespace(x=60))
        assert len(seeks) == 2, seeks
        print("SUBTITLELEARN_PLAYER_PROGRESS", {
            "clock": True,
            "mapping": True,
            "seek_callback": True,
        }, flush=True)
    finally:
        root.destroy()


if __name__ == "__main__":
    main()
