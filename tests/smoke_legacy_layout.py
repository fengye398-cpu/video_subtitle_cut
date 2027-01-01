# -*- coding: utf-8 -*-
"""Verify window fitting and 3-region layout memory in the legacy editor."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_legacy_layout_"))
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")
os.environ["USERPROFILE"] = str(TMP)
os.environ["HOME"] = str(TMP)

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.legacy_editor_window as legacy_module  # noqa: E402

legacy_module.messagebox.showerror = lambda *a, **k: None
legacy_module.messagebox.showwarning = lambda *a, **k: None
legacy_module.messagebox.showinfo = lambda *a, **k: None
legacy_module.messagebox.askyesno = lambda *a, **k: True


def wait(root, ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        root.update()
        time.sleep(0.03)


def load_sample(ed):
    ed._load_video(str(APP / "assets" / "preview_media.mp4"))
    ed._load_srt(str(APP / "assets" / "preview_media.srt"))


def main():
    root = TkinterDnD.Tk()
    root.withdraw()
    errors = []

    def on_error(exc, val, tb):
        errors.append((exc, val, tb))
        traceback.print_exception(exc, val, tb)

    root.report_callback_exception = on_error
    first = legacy_module.SubtitleEditorWindow(
        root, on_closed=lambda _to_library=False: None)
    second = None

    def check():
        nonlocal first, second
        try:
            wait(root, 900)
            load_sample(first)
            wait(root, 3600)

            # Drag both splitters and make sure they persist immediately.
            first.win.geometry("1200x760")
            wait(root, 350)
            ws_total = int(first.workspace.winfo_width())
            first.workspace.sashpos(0, int(ws_total * 0.33))
            wait(root, 150)
            pane_total = int(first.panes.winfo_height())
            first.panes.sashpos(0, int(pane_total * 0.78))
            wait(root, 150)
            first._on_pane_sash_release()
            wait(root, 800)
            assert abs(float(first._prefs["workspace_ratio"]) - 0.33) < 0.03
            assert abs(float(first._prefs["timeline_ratio"]) - 0.22) < 0.03
            first.close(False)
            wait(root, 500)
            first = None

            second = legacy_module.SubtitleEditorWindow(
                root, on_closed=lambda _to_library=False: None)
            wait(root, 900)
            load_sample(second)
            wait(root, 3600)
            assert abs(second.win.winfo_width() - 1200) <= 4, second.win.geometry()
            assert abs(second.win.winfo_height() - 760) <= 4, second.win.geometry()
            ws_total = int(second.workspace.winfo_width())
            ws_pos = int(second.workspace.sashpos(0))
            pane_total = int(second.panes.winfo_height())
            pane_pos = int(second.panes.sashpos(0))
            assert abs(ws_pos / ws_total - 0.33) < 0.04, (ws_pos, ws_total)
            assert abs((pane_total - pane_pos) / pane_total - 0.22) < 0.04, (
                pane_pos, pane_total)

            # Simulate a 1366x768 laptop: a fresh/default window is fitted into
            # the usable work area, while an explicitly saved position/size is
            # restored as-is (matching the old version, no shrinking on reopen).
            orig_w, orig_h = (
                second.win.winfo_screenwidth, second.win.winfo_screenheight)
            second.win.winfo_screenwidth = lambda: 1366
            second.win.winfo_screenheight = lambda: 768
            second._prefs["window"] = ""
            second._prefs["window_pos"] = None
            second._place_window()
            wait(root, 400)
            fit_size = (second.win.winfo_width(), second.win.winfo_height())
            try:
                assert second.win.winfo_width() <= 1326, second.win.geometry()
                assert second.win.winfo_height() <= 668, second.win.geometry()

                second._prefs["window"] = "1100x640"
                second._prefs["window_pos"] = [120, 80]
                second._place_window()
                wait(root, 400)
                from ui.dpi import scale_px
                assert abs(second.win.winfo_width() - scale_px(1100)) <= 4, second.win.geometry()
                assert abs(second.win.winfo_height() - scale_px(640)) <= 4, second.win.geometry()
                assert abs(second.win.winfo_x() - scale_px(120)) <= 4, second.win.geometry()
                assert abs(second.win.winfo_y() - scale_px(80)) <= 4, second.win.geometry()
            finally:
                second.win.winfo_screenwidth = orig_w
                second.win.winfo_screenheight = orig_h

            print("SUBTITLELEARN_LEGACY_LAYOUT", {
                "workspace_ratio": round(ws_pos / ws_total, 3),
                "timeline_ratio": round((pane_total - pane_pos) / pane_total, 3),
                "fit_1366x768": fit_size,
            }, flush=True)
        except Exception:
            traceback.print_exc()
            raise
        finally:
            for ed in (first, second):
                if ed is not None:
                    try:
                        ed.close(False)
                    except Exception:
                        pass
            root.after(300, root.destroy)

    root.after(1200, check)
    root.mainloop()
    os._exit(1 if errors else 0)


if __name__ == "__main__":
    main()
