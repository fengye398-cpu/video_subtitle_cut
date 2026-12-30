# -*- coding: utf-8 -*-
"""Smoke-test the migrated File menu export entries."""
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
TMP = Path(tempfile.mkdtemp(prefix="sest_export_menu_"))
os.environ["SEST_EDITOR_V2_PREFS"] = str(TMP / "prefs.json")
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
            wait(root, 300)
            labels = []
            end = app.file_menu.index("end")
            for i in range(end + 1):
                try:
                    labels.append(app.file_menu.entrycget(i, "label"))
                except Exception:
                    labels.append("")
            assert "另存为 ASS…" in labels
            assert "其它格式导出…" in labels
            app.export_subtitle_formats()
            wait(root, 300)
            export = app._export_dialog
            assert export is not None and export.win.winfo_exists()
            print("SEST_EXPORT_MENU", {
                "ass_menu": "另存为 ASS…" in labels,
                "other_menu": "其它格式导出…" in labels,
                "dialog": bool(export and export.win.winfo_exists()),
                "language": app._ruby_language(),
            }, flush=True)
            try:
                export.close()
            except Exception:
                pass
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
