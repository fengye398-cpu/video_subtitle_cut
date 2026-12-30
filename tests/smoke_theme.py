# -*- coding: utf-8 -*-
"""Smoke-test the light chrome + dark waveform appearance settings."""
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
TMP = Path(tempfile.mkdtemp(prefix="sest_theme_"))
os.environ["SEST_EDITOR_V2_PREFS"] = str(TMP / "prefs.json")
os.environ["SEST_EDITOR_THEME"] = "light"

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
from tkinterdnd2 import TkinterDnD  # noqa: E402
from tkinter import ttk  # noqa: E402
import ui.editor.editor_window_v2 as window_module  # noqa: E402
import ui.editor.learning_stats as learning_stats_module  # noqa: E402
from ui.editor import timeline_view  # noqa: E402

learning_stats_module.STATS_PATH = TMP / "learning_stats.json"
window_module.messagebox.showerror = lambda *a, **k: None
window_module.messagebox.showwarning = lambda *a, **k: None
window_module.messagebox.showinfo = lambda *a, **k: None


def wait(root, ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        root.update()
        time.sleep(0.03)


def main():
    root = TkinterDnD.Tk()
    app = window_module.EditorWindowV2(
        root,
        video_path=str(APP / "assets" / "preview_media.mp4"),
        subtitle_path=str(APP / "assets" / "preview_media.srt"),
    )

    def check():
        try:
            wait(root, 500)
            theme = ttk.Style(root).theme_use()
            result = {
                "theme": app.theme_name,
                "ttk_theme": theme,
                "waveform_bg": timeline_view.BG,
            }
            print("SEST_THEME", result, flush=True)
            assert app.theme_name == "light"
            assert theme != "clam"
            assert timeline_view.BG == "#1e1e1e"
        except Exception:
            traceback.print_exc()
            raise
        finally:
            app.document.dirty = False
            root.after(200, app.close)

    root.after(1800, check)
    root.mainloop()
    os._exit(0)


if __name__ == "__main__":
    main()
