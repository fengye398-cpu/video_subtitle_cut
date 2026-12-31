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

from ui.editor.player_progress import PlayerProgressBar  # noqa: E402


def main():
    root = tk.Tk()
    root.withdraw()
    seeks = []
    bar = PlayerProgressBar(root, on_seek=seeks.append)
    try:
        bar.set_state(30, 120)
        assert bar._current_text == "00:30", bar._current_text
        assert bar._remaining_text == "01:30", bar._remaining_text
        assert bar._total_text == "02:00", bar._total_text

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

        bar._on_press(SimpleNamespace(x=60))
        assert seeks and abs(seeks[-1] - 50.0) < 1e-6, seeks
        bar._track_left, bar._track_right = 10.0, 110.0
        bar._on_release(SimpleNamespace(x=110))
        assert abs(seeks[-1] - 100.0) < 1e-6, seeks
        assert not bar._dragging
        print("SUBTITLELEARN_PLAYER_PROGRESS", {
            "clock": True,
            "mapping": True,
            "seek_callback": seeks,
        }, flush=True)
    finally:
        root.destroy()


if __name__ == "__main__":
    main()
