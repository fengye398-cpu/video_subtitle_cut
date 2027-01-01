# -*- coding: utf-8 -*-
"""Verify the legacy Tk editor base launches standalone."""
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
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_legacy_editor_"))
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


def _above_in_zorder(top_widget, bottom_widget):
    """同一父窗口内，top_widget 是否在 bottom_widget 之上（Windows Z 序）。"""
    import ctypes
    u = ctypes.windll.user32
    u.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    u.GetWindow.restype = ctypes.c_void_p
    cur = int(top_widget.winfo_id())
    bottom = int(bottom_widget.winfo_id())
    for _ in range(64):
        if cur == bottom:
            return True
        if not cur:
            return False
        cur = u.GetWindow(ctypes.c_void_p(cur), 2) or 0  # GW_HWNDNEXT
    return False


def wait(root, ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        root.update()
        time.sleep(0.03)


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
            wait(root, 900)
            assert legacy.video_path == ""
            assert legacy.entries == []
            assert str(legacy.video_wrap) not in legacy.workspace.panes()
            assert str(legacy.side_pane) not in legacy.workspace.panes()
            # A subtitle alone should bring back the right tabs/table without
            # bringing back the video pane.
            legacy._load_srt(str(APP / "assets" / "preview_media.srt"))
            wait(root, 600)
            assert str(legacy.side_pane) in legacy.workspace.panes()
            assert str(legacy.video_wrap) not in legacy.workspace.panes()
            assert len(legacy.entries) == 8
            assert list(legacy._display_cols) == ['index', 'start', 'primary'], \
                legacy._display_cols
            legacy._set_table_column_visible('secondary', True)
            assert 'secondary' in legacy._display_cols
            legacy._set_table_column_visible('secondary', False)
            assert 'secondary' not in legacy._display_cols
            legacy._load_video(str(APP / "assets" / "preview_media.mp4"))
            wait(root, 3600)
            assert legacy.win.winfo_exists()
            assert str(legacy.video_wrap) in legacy.workspace.panes()
            assert str(legacy.side_pane) in legacy.workspace.panes()
            assert len(legacy.entries) == 8
            assert Path(legacy.video_path).name == "preview_media.mp4"
            assert Path(legacy.srt_path).name == "preview_media.srt"
            assert legacy.video_progress.duration > 0, "mpv duration was not mapped to the progress bar"
            assert legacy.video_progress._total_text != "--:--"
            assert legacy.video_progress._remaining_text != "--:--"
            # 进度条是透明覆盖层：铺在视频画面底部，不再是单独占位的底色块。
            assert legacy.video_progress.winfo_manager() == "place"
            assert _above_in_zorder(legacy.video_progress, legacy.video_frame)
            assert abs(
                (legacy.video_progress.winfo_rooty()
                 + legacy.video_progress.winfo_height())
                - (legacy.video_frame.winfo_rooty()
                   + legacy.video_frame.winfo_height())) <= 2
            if os.name == "nt":
                import ctypes
                from ctypes import wintypes
                _ex = ctypes.windll.user32.GetWindowLongW(
                    wintypes.HWND(int(legacy.video_progress.winfo_id())), -20)
                assert _ex & 0x80000, "progress strip should be a layered window"
            # 视频区单击左键 = 切换播放/暂停；拖动不算单击；选区模式下不切换。
            cx = max(20, legacy.video_frame.winfo_width() // 2)
            cy = max(20, legacy.video_frame.winfo_height() // 2)
            calls = []
            orig_toggle = legacy.toggle_pause
            orig_send = legacy._send_region_pointer
            orig_mask_sel = getattr(legacy, "_subtitle_mask_selecting", False)
            try:
                legacy.toggle_pause = lambda: calls.append(1)
                legacy._on_video_selection_press(SimpleNamespace(x=cx, y=cy))
                legacy._on_video_selection_release(SimpleNamespace(x=cx + 2, y=cy + 1))
                assert len(calls) == 1, calls
                legacy._on_video_selection_press(SimpleNamespace(x=cx, y=cy))
                legacy._on_video_selection_release(SimpleNamespace(x=cx + 60, y=cy))
                assert len(calls) == 1, "drag must not toggle play/pause"
                sent = []
                legacy._send_region_pointer = lambda _ev, action: sent.append(action)
                legacy._subtitle_mask_selecting = True
                legacy._on_video_selection_press(SimpleNamespace(x=cx, y=cy))
                legacy._on_video_selection_release(SimpleNamespace(x=cx, y=cy))
                assert sent == ["press", "release"], sent
                assert len(calls) == 1, "selection mode must not toggle play/pause"
                # 底部进度条平时收起；鼠标靠近底部热区才显示，条带内点击转交 seek。
                legacy._subtitle_mask_selecting = False
                calls.clear()
                strip_y = max(1, legacy.video_frame.winfo_height()
                              - legacy.video_progress.winfo_height() + 4)
                bar = legacy.video_progress
                assert bar.revealed is False, "progress strip should start hidden"
                legacy._on_video_selection_motion(SimpleNamespace(x=cx, y=strip_y))
                assert bar.revealed is True, "hovering bottom hot zone reveals strip"
                sx = int(bar._track_left + (bar._track_right - bar._track_left) * 0.5)
                seek_calls = []
                orig_bar_seek = bar.on_seek
                try:
                    bar.on_seek = lambda t: seek_calls.append(t)
                    legacy._on_video_selection_press(SimpleNamespace(x=sx, y=strip_y))
                    legacy._on_video_selection_release(SimpleNamespace(x=sx, y=strip_y))
                finally:
                    bar.on_seek = orig_bar_seek
                assert not calls, "strip click must not toggle play/pause"
                assert len(seek_calls) == 1, seek_calls
                bar.hide_now()
                assert bar.revealed is False
            finally:
                legacy.toggle_pause = orig_toggle
                legacy._send_region_pointer = orig_send
                legacy._subtitle_mask_selecting = orig_mask_sel
            legacy.hide_player()
            wait(root, 250)
            assert _above_in_zorder(legacy.video_backdrop, legacy.video_stage)
            assert legacy.video_wrap.cget("bg").lower() == legacy_module.PLAYER_BACKDROP.lower()
            legacy.show_player()
            wait(root, 350)
            assert legacy.video_stage.winfo_manager()
            assert not _above_in_zorder(legacy.video_backdrop, legacy.video_stage)
            legacy.show_settings()
            wait(root, 500)
            assert legacy._settings_dlg is not None
            assert legacy._settings_dlg.win.winfo_exists()
            legacy._settings_dlg.win.destroy()
            wait(root, 150)
            print("SUBTITLELEARN_LEGACY_EDITOR", {
                "window": bool(legacy.win.winfo_exists()),
                "entries": len(legacy.entries),
                "default_columns": list(legacy._display_cols),
                "settings": True,
                "progress": legacy.video_progress._total_text,
                "title": legacy.win.title(),
            }, flush=True)
            legacy.close(False)
            wait(root, 400)
            assert legacy._closed
        except Exception:
            traceback.print_exc()
            raise
        finally:
            root.after(250, root.destroy)

    root.after(700, check)
    root.mainloop()
    os._exit(1 if errors else 0)


if __name__ == "__main__":
    main()
