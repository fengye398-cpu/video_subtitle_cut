# -*- coding: utf-8 -*-
"""Verify the optional complete legacy Tk editor can launch from Sest."""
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
TMP = Path(tempfile.mkdtemp(prefix="sest_legacy_editor_"))
os.environ["SEST_EDITOR_V2_PREFS"] = str(TMP / "prefs.json")
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "legacy_prefs.json")
os.environ["SEST_EDITOR_THEME"] = "light"

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.editor_window_v2 as window_module  # noqa: E402
import ui.editor.learning_stats as learning_stats_module  # noqa: E402

learning_stats_module.STATS_PATH = TMP / "learning_stats.json"
window_module.messagebox.showerror = lambda *a, **k: None
window_module.messagebox.showwarning = lambda *a, **k: None
window_module.messagebox.showinfo = lambda *a, **k: None
window_module.messagebox.askyesno = lambda *a, **k: True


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
            wait(root, 1300)
            app.open_legacy_editor()
            wait(root, 1200)
            legacy = app._legacy_editor
            assert legacy is not None
            assert legacy.win.winfo_exists()
            assert len(legacy.entries) == 8
            assert Path(legacy.video_path).name == "preview_media.mp4"
            assert Path(legacy.srt_path).name == "preview_media.srt"
            legacy.show_settings()
            wait(root, 600)
            assert legacy._settings_dlg is not None
            assert legacy._settings_dlg.win.winfo_exists()
            legacy._settings_dlg.win.destroy()
            wait(root, 200)
            print("SEST_LEGACY_EDITOR", {
                "window": bool(legacy.win.winfo_exists()),
                "entries": len(legacy.entries),
                "settings": True,
                "title": legacy.win.title(),
            }, flush=True)
            legacy.close(False)
            wait(root, 700)
            assert app._legacy_editor is None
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
