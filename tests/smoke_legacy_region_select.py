# -*- coding: utf-8 -*-
"""Embedded-player region selection must still receive host mouse/key input.

The old editor used a floating mpv window.  SubtitleLearn embeds mpv as an
output-only Win32 child; if the host does not forward events, Lua region
selectors (subtitle mask and hard-subtitle OCR) cannot select rectangles.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_region_select_"))
os.environ["USERPROFILE"] = str(TMP)
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")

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


def send_video_event(ed, root, sequence, x, y):
    frame = ed.video_frame
    frame.update()
    frame.event_generate(
        sequence, x=int(x), y=int(y),
        rootx=int(frame.winfo_rootx() + x),
        rooty=int(frame.winfo_rooty() + y))
    root.update()
    time.sleep(0.12)
    root.update()


def click(ed, root, x, y):
    send_video_event(ed, root, "<Motion>", x, y)
    send_video_event(ed, root, "<ButtonPress-1>", x, y)
    send_video_event(ed, root, "<ButtonRelease-1>", x, y)


def log_lines(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def main():
    root = TkinterDnD.Tk()
    root.withdraw()
    errors = []

    def on_error(exc, val, tb):
        errors.append((exc, val, tb))
        traceback.print_exception(exc, val, tb)

    root.report_callback_exception = on_error
    ed = legacy_module.SubtitleEditorWindow(
        root, on_closed=lambda _to_library=False: None)
    try:
        # OCR region selection uses Lua mouse bindings plus Enter.
        ed._load_video(str(APP / "assets" / "preview_media.mp4"))
        wait(root, 2800)
        began = []
        ed._begin_hardsub_ocr = lambda region: began.append(region)
        ed.start_hardsub_ocr()
        wait(root, 1000)
        assert ed._hardsub_ocr_selecting, "OCR selection did not start"
        frame = ed.video_frame
        frame.update()
        w, h = frame.winfo_width(), frame.winfo_height()
        click(ed, root, w // 3, h // 3)
        click(ed, root, 2 * w // 3, 2 * h // 3)
        wait(root, 400)
        ed._on_window_lookup_enter(SimpleNamespace(keysym="Return", state=0))
        wait(root, 800)
        ocr_log = TMP / ".video_subtitle_app" / "logs" / "hardsub_ocr_debug.log"
        assert any("commit" in line for line in log_lines(ocr_log)), log_lines(ocr_log)
        assert len(began) == 1, began
        assert not ed._hardsub_ocr_selecting

        # Mask region selection uses the same host mouse forwarding, with a
        # second click finishing the rectangle without Enter.
        ed._load_srt(str(APP / "assets" / "preview_media.srt"))
        wait(root, 500)
        ed.open_subtitle_mask_dialog()
        wait(root, 400)
        assert ed._subtitle_mask_selecting, "mask selection did not start"
        frame.update()
        w, h = frame.winfo_width(), frame.winfo_height()
        click(ed, root, w // 4, h // 4)
        click(ed, root, 3 * w // 4, 3 * h // 4)
        wait(root, 800)
        mask_log = TMP / ".video_subtitle_app" / "logs" / "subtitle_mask_debug.log"
        assert any("select commit" in line for line in log_lines(mask_log)), log_lines(mask_log)
        assert not ed._subtitle_mask_selecting

        # With panscan=1 the full video frame is wider than the embedded window.
        # Clicking the visible window edges must still snap to 0%/100% so the
        # card/clip export mask covers the full bottom strip.
        ed.open_subtitle_mask_dialog()
        wait(root, 400)
        assert ed._subtitle_mask_selecting, "second mask selection did not start"
        frame.update()
        w, h = frame.winfo_width(), frame.winfo_height()
        click(ed, root, 2, int(h * 0.7))
        click(ed, root, w - 2, h - 2)
        wait(root, 800)
        mask_cfg = ed._subtitle_mask_config()
        assert mask_cfg["x"] == 0, mask_cfg
        assert mask_cfg["w"] == 100, mask_cfg
        assert mask_cfg["y"] + mask_cfg["h"] == 100, mask_cfg
        from core.mask_filter import build_mask_filter
        mask_filter = build_mask_filter(mask_cfg)
        assert "overlay=W*0.000000" in mask_filter, mask_filter
        assert "iw*1.000000" in mask_filter, mask_filter

        print("SUBTITLELEARN_LEGACY_REGION_SELECT", {
            "ocr_begin": began,
            "mask_commit": True,
            "ocr_commit": True,
            "mask_full_width": mask_cfg,
        }, flush=True)
    except Exception:
        traceback.print_exc()
        raise
    finally:
        try:
            ed.close(False)
        except Exception:
            pass
        root.after(300, root.destroy)
    root.mainloop()
    os._exit(1 if errors else 0)


if __name__ == "__main__":
    main()
