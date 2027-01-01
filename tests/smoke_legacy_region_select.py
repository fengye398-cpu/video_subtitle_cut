# -*- coding: utf-8 -*-
"""Embedded-player region selection must support box editing.

The old editor used a floating mpv window. SubtitleLearn embeds mpv as an
output-only Win32 child; the host forwards pointer press/move/release to Lua.
The mask and OCR selectors draw OSD boxes with edge/corner handles, allow
moving the box from its interior, and only confirm on Enter.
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
    """Deliver the same event payload to the host selection handler.

    Using event_generate here let a real mouse resting over the test window
    race with the synthetic drag.  Invoking the bound host handlers keeps the
    host-to-Lua pointer protocol under test without depending on the desktop
    cursor.
    """
    frame = ed.video_frame
    frame.update()
    event = SimpleNamespace(
        x=int(x), y=int(y),
        x_root=int(frame.winfo_rootx() + x),
        y_root=int(frame.winfo_rooty() + y))
    handler = {
        "<Motion>": ed._on_video_selection_motion,
        "<ButtonPress-1>": ed._on_video_selection_press,
        "<ButtonRelease-1>": ed._on_video_selection_release,
    }[sequence]
    handler(event)
    root.update()
    time.sleep(0.12)
    root.update()


def drag(ed, root, x1, y1, x2, y2):
    send_video_event(ed, root, "<Motion>", x1, y1)
    send_video_event(ed, root, "<ButtonPress-1>", x1, y1)
    send_video_event(ed, root, "<Motion>", x2, y2)
    send_video_event(ed, root, "<ButtonRelease-1>", x2, y2)


def click(ed, root, x, y):
    send_video_event(ed, root, "<Motion>", x, y)
    send_video_event(ed, root, "<ButtonPress-1>", x, y)
    send_video_event(ed, root, "<ButtonRelease-1>", x, y)


def confirm(ed, root):
    ed._on_window_lookup_enter(SimpleNamespace(keysym="Return", state=0))
    wait(root, 800)


def display_rect(ed):
    frame = ed.video_frame
    frame.update()
    od = getattr(ed.engine, "osd_dimensions", None)
    if isinstance(od, dict) and od.get("w") and od.get("h"):
        ml = float(od.get("ml") or 0)
        mr = float(od.get("mr") or 0)
        mt = float(od.get("mt") or 0)
        mb = float(od.get("mb") or 0)
        return ml, mt, float(od["w"]) - ml - mr, float(od["h"]) - mt - mb
    return 0.0, 0.0, float(frame.winfo_width()), float(frame.winfo_height())


def box_pixels(region, rect):
    left, top, width, height = rect
    x, y, w, h = region
    x1 = left + x / 100.0 * width
    y1 = top + y / 100.0 * height
    return x1, y1, x1 + w / 100.0 * width, y1 + h / 100.0 * height


def set_mask_region(ed, region):
    x, y, w, h = region
    ed.set_prefs({
        "subtitle_mask_x": x,
        "subtitle_mask_y": y,
        "subtitle_mask_w": w,
        "subtitle_mask_h": h,
    })


def roughly(actual, expected, tolerance=0.4):
    return all(abs(float(a) - float(e)) <= tolerance
               for a, e in zip(actual, expected))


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
        # OCR generation is optional; this test only expects to reach the
        # selection callback and never runs OCR inference.
        legacy_module.hardsub_ocr.component_status = (
            lambda *_a, **_k: SimpleNamespace(ready=True, missing=[]))
        ed._load_video(str(APP / "assets" / "preview_media.mp4"))
        wait(root, 3000)
        rect = display_rect(ed)
        width, height = rect[2], rect[3]

        # Keep the initial box away from panscan edges so its SE handle is
        # inside the visible player window.
        set_mask_region(ed, (20, 20, 40, 30))
        began = []
        ed._begin_hardsub_ocr = lambda region: began.append(region)
        # 遮挡框选未结束时启动 OCR 框选：应先结束遮挡选区，避免画面上叠出两个框。
        ed.open_subtitle_mask_dialog()
        wait(root, 500)
        assert ed._subtitle_mask_selecting, "mask selection did not start"
        ed.start_hardsub_ocr()
        wait(root, 1000)
        assert ed._hardsub_ocr_selecting, "OCR selection did not start"
        assert not ed._subtitle_mask_selecting, (
            "OCR selection should cancel an active mask selection")
        initial = ed._hardsub_ocr_initial_region()
        assert initial and roughly(initial, (20, 20, 40, 30)), initial

        # 选区模式下鼠标靠近视频底部仍可调出进度条并拖动 seek，
        # 用来在按 Enter 前确认硬字幕是否都在选区范围内；条带内的拖动不能传给 Lua。
        frame = ed.video_frame
        frame.update()
        fw, fh = frame.winfo_width(), frame.winfo_height()
        bar = ed.video_progress
        strip_y = fh - max(8, bar.winfo_height() // 2)
        send_video_event(ed, root, "<Motion>", int(fw * 0.3), strip_y)
        wait(root, 250)
        assert bar.revealed, "progress bar should reveal in selection mode"
        track_x = int((bar._track_left + bar._track_right) / 2.0)
        assert bar._track_right > bar._track_left, "progress track should be laid out"
        calls = []
        orig_send = ed._send_region_pointer

        def _spy(event, action):
            calls.append(action)
            return orig_send(event, action)

        ed._send_region_pointer = _spy
        try:
            pos_before = bar.position
            send_video_event(ed, root, "<ButtonPress-1>", track_x, strip_y)
            assert bar._dragging, "press on strip should start progress drag"
            send_video_event(ed, root, "<Motion>", track_x + 50, strip_y)
            wait(root, 200)
            send_video_event(ed, root, "<ButtonRelease-1>", track_x + 50, strip_y)
            wait(root, 300)
            assert not bar._dragging
            assert bar.position != pos_before, (bar.position, pos_before)
            assert not calls, f"strip drag should not reach Lua selector: {calls}"
        finally:
            ed._send_region_pointer = orig_send
        assert ed._hardsub_ocr_selecting, "seek while selecting must not commit or cancel OCR"

        # 反向互斥：OCR 框选进行中打开遮挡框选，应先取消 OCR 选区。
        ed.open_subtitle_mask_dialog()
        wait(root, 500)
        assert ed._subtitle_mask_selecting, "mask selection should start"
        assert not ed._hardsub_ocr_selecting, (
            "mask selection should cancel an active OCR selection")
        ed.start_hardsub_ocr()
        wait(root, 1000)
        assert ed._hardsub_ocr_selecting, "OCR selection should restart"
        assert not ed._subtitle_mask_selecting
        initial = ed._hardsub_ocr_initial_region()
        assert initial and roughly(initial, (20, 20, 40, 30)), initial

        x1, y1, x2, y2 = box_pixels(initial, rect)
        send_video_event(ed, root, "<Motion>", x2, y2)
        wait(root, 250)
        assert ed.video_frame.cget("cursor") == "size_nw_se", ed.video_frame.cget("cursor")
        send_video_event(ed, root, "<Motion>", (x1 + x2) / 2, (y1 + y2) / 2)
        wait(root, 250)
        assert ed.video_frame.cget("cursor") == "fleur", ed.video_frame.cget("cursor")
        drag(ed, root, x2, y2, x2 + 40, y2 + 30)
        wait(root, 300)
        confirm(ed, root)
        assert len(began) == 1, began
        expected_ocr = (20, 20, 40 + 40 / width * 100,
                        30 + 30 / height * 100)
        assert roughly(began[0], expected_ocr), (began[0], expected_ocr)
        assert not ed._hardsub_ocr_selecting
        assert ed.video_frame.cget("cursor") == "", ed.video_frame.cget("cursor")

        # Mask: resize from the east edge, then move from the box interior.
        # Neither edit commits until Enter.
        ed._load_srt(str(APP / "assets" / "preview_media.srt"))
        wait(root, 400)
        set_mask_region(ed, (20, 20, 40, 30))
        ed.open_subtitle_mask_dialog()
        wait(root, 500)
        assert ed._subtitle_mask_selecting, "mask selection did not start"
        rect = display_rect(ed)
        width, height = rect[2], rect[3]
        initial = (20, 20, 40, 30)
        x1, y1, x2, y2 = box_pixels(initial, rect)
        mid_y = (y1 + y2) / 2.0
        send_video_event(ed, root, "<Motion>", x2, mid_y)
        wait(root, 250)
        assert ed.video_frame.cget("cursor") == "size_we", ed.video_frame.cget("cursor")
        send_video_event(ed, root, "<Motion>", (x1 + x2) / 2, (y1 + y2) / 2)
        wait(root, 250)
        assert ed.video_frame.cget("cursor") == "fleur", ed.video_frame.cget("cursor")
        drag(ed, root, x2, mid_y, x2 + 35, mid_y)
        wait(root, 300)
        after_edge = (20, 20, 40 + 35 / width * 100, 30)
        assert ed._subtitle_mask_selecting, "edge drag should not commit"
        x1, y1, x2, y2 = box_pixels(after_edge, rect)
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        drag(ed, root, cx, cy, cx + 25, cy + 12)
        wait(root, 300)
        after_move = (20 + 25 / width * 100,
                      20 + 12 / height * 100,
                      after_edge[2], after_edge[3])
        assert ed._subtitle_mask_selecting, "box move should not commit"
        confirm(ed, root)
        assert not ed._subtitle_mask_selecting
        mask_cfg = ed._subtitle_mask_config()
        assert roughly((mask_cfg["x"], mask_cfg["y"],
                        mask_cfg["w"], mask_cfg["h"]), after_move, 0.6), (
            mask_cfg, after_move)

        # Press-drag creation plus window-edge snapping still produces a
        # full-width bottom mask.
        set_mask_region(ed, (20, 20, 40, 30))
        ed.open_subtitle_mask_dialog()
        wait(root, 500)
        assert ed._subtitle_mask_selecting, "second mask selection did not start"
        rect = display_rect(ed)
        width, height = rect[2], rect[3]
        drag(ed, root, 2, int(height * 0.7), width - 2, height - 2)
        wait(root, 300)
        confirm(ed, root)
        mask_cfg = ed._subtitle_mask_config()
        assert mask_cfg["x"] == 0, mask_cfg
        assert mask_cfg["w"] == 100, mask_cfg
        assert mask_cfg["y"] + mask_cfg["h"] == 100, mask_cfg
        from core.mask_filter import build_mask_filter
        mask_filter = build_mask_filter(mask_cfg)
        assert "overlay='floor(W*0.000000/2)*2'" in mask_filter, mask_filter
        assert "ceil(iw*1.000000/2)*2" in mask_filter, mask_filter
        # Full-bottom masks must round the crop out to even source pixels;
        # fractional 76%+24% masks otherwise leave a visible bottom strip.
        assert "ceil(ih*1.000000/2)*2" in mask_filter, mask_filter
        frost_filter = build_mask_filter(dict(mask_cfg, style="frost"))
        assert "overlay='floor(W*0.000000/2)*2'" in frost_filter, frost_filter
        assert "ceil(ih*1.000000/2)*2" in frost_filter, frost_filter

        # Reopen the cropped bottom mask: its off-screen left/right handles are
        # clamped to the visible window edges and remain draggable.
        ed.open_subtitle_mask_dialog()
        wait(root, 500)
        assert ed._subtitle_mask_selecting, "full-width mask reopen did not start"
        rect = display_rect(ed)
        mid_y = rect[1] + 0.85 * rect[3]
        send_video_event(ed, root, "<Motion>", 0, mid_y)
        wait(root, 250)
        assert ed.video_frame.cget("cursor") == "size_we", ed.video_frame.cget("cursor")
        drag(ed, root, 0, mid_y, 140, mid_y)
        wait(root, 300)
        assert ed._subtitle_mask_selecting, "cropped handle drag should not commit"
        confirm(ed, root)
        mask_cfg = ed._subtitle_mask_config()
        assert 20 < mask_cfg["x"] < 50 and mask_cfg["w"] < 90, mask_cfg

        # The original click-start -> click-end creation still works alongside
        # press-drag-release, and still requires Enter to commit.
        ed.open_subtitle_mask_dialog()
        wait(root, 500)
        assert ed._subtitle_mask_selecting, "click-click mask selection did not start"
        frame = ed.video_frame
        frame.update()
        w, h = frame.winfo_width(), frame.winfo_height()
        click(ed, root, w * 0.2, h * 0.2)
        click(ed, root, w * 0.7, h * 0.5)
        wait(root, 300)
        assert ed._subtitle_mask_selecting, "click-click selection should not commit"
        confirm(ed, root)
        mask_cfg = ed._subtitle_mask_config()
        assert not ed._subtitle_mask_selecting
        assert mask_cfg["w"] < 100 and mask_cfg["y"] < 70, mask_cfg

        print("SUBTITLELEARN_LEGACY_REGION_SELECT", {
            "ocr_begin": began,
            "mask_commit": mask_cfg,
            "mask_full_width": True,
            "handle_resize": True,
            "box_move": True,
            "confirm_requires_enter": True,
            "cropped_handle_resize": True,
            "click_click_create": True,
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
