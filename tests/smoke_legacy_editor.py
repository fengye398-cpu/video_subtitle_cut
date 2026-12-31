# -*- coding: utf-8 -*-
"""Verify the legacy Tk editor base launches standalone."""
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
            legacy.hide_player()
            wait(root, 250)
            assert not legacy.video_stage.winfo_manager()
            assert legacy.video_wrap.cget("bg").lower() == legacy_module.PLAYER_BACKDROP.lower()
            legacy.show_player()
            wait(root, 350)
            assert legacy.video_stage.winfo_manager()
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
