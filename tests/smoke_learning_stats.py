# -*- coding: utf-8 -*-
"""Verify that learning time starts accumulating while the editor plays."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "sest_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="sest_learning_stats_"))
os.environ["SEST_EDITOR_V2_PREFS"] = str(TMP / "prefs.json")
os.environ["SEST_EDITOR_THEME"] = "light"

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.editor_window_v2 as module  # noqa: E402
import ui.editor.learning_stats as learning_stats_module  # noqa: E402

learning_stats_module.STATS_PATH = TMP / "learning_stats.json"
module.messagebox.showerror = lambda *a, **k: None
module.messagebox.showwarning = lambda *a, **k: None
module.messagebox.showinfo = lambda *a, **k: None


def wait(root, ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        root.update()
        time.sleep(0.03)


def main():
    root = TkinterDnD.Tk()
    app = module.EditorWindowV2(
        root,
        video_path=str(APP / "assets" / "preview_media.mp4"),
        subtitle_path=str(APP / "assets" / "preview_media.srt"),
    )

    def check():
        try:
            wait(root, 1600)
            # Deterministic foreground for the test; the real implementation
            # checks the foreground Sest window.
            app._foreground_learning_source = lambda: "editor"
            app.player.pause = False
            wait(root, 3200)
            stats = app.learning_stats
            current = stats.current_seconds() if stats else 0
            label = app._learning_stats_label.cget("text") if app._learning_stats_label else ""
            print("SEST_LEARNING", {
                "current": current,
                "label": label,
                "has_stats": stats is not None,
            }, flush=True)
            if stats is None or current <= 0 or not label:
                raise SystemExit(2)
        except Exception:
            traceback.print_exc()
            raise
        finally:
            app.document.dirty = False
            root.after(250, app.close)

    root.after(2200, check)
    root.mainloop()
    os._exit(0)


if __name__ == "__main__":
    main()
