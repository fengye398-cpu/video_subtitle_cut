# -*- coding: utf-8 -*-
"""Legacy-base integration test: embedded playback, editing/save/undo, tool windows."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_legacy_features_"))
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


def close_dialog(dialog):
    if dialog is None:
        return
    win = getattr(dialog, "win", dialog)
    try:
        if win is not None and win.winfo_exists():
            win.destroy()
    except Exception:
        pass


def main():
    root = TkinterDnD.Tk()
    errors = []

    def on_error(exc, val, tb):
        errors.append((exc, val, tb))
        traceback.print_exception(exc, val, tb)

    root.report_callback_exception = on_error
    legacy = legacy_module.SubtitleEditorWindow(
        root, on_closed=lambda _to_library=False: None)
    srt_path = TMP / "legacy_features.srt"

    def check():
        try:
            wait(root, 900)
            shutil.copy2(APP / "assets" / "preview_media.srt", srt_path)
            legacy._load_video(str(APP / "assets" / "preview_media.mp4"))
            legacy._load_srt(str(srt_path))
            wait(root, 3800)

            engine = legacy.engine
            assert engine is not None and engine.alive and engine.file_loaded

            # Embedded playback controls.
            engine.command("set_property", "pause", True)
            legacy.seek(1.0)
            wait(root, 500)
            before = engine.get_position()
            legacy.toggle_pause()
            wait(root, 900)
            after = engine.get_position()
            assert after[0] > before[0] + 0.25, (before, after)
            legacy.toggle_pause()
            wait(root, 200)

            # Edit, save, undo and redo against a temporary copy.
            original = legacy.entries[0]["text"]
            snap = legacy._snapshot()
            legacy.entries[0]["text"] = "SubtitleLearn legacy feature edit"
            legacy._push_undo("feature edit", snap=snap)
            legacy._set_dirty(True)
            assert legacy.save()
            wait(root, 250)
            assert srt_path.read_text(encoding="utf-8-sig").find(
                "SubtitleLearn legacy feature edit") >= 0
            assert not legacy.dirty
            legacy.undo()
            wait(root, 250)
            assert legacy.entries[0]["text"] == original
            legacy.redo()
            wait(root, 250)
            assert legacy.entries[0]["text"] == "SubtitleLearn legacy feature edit"
            assert legacy.save()

            # Old tool windows still open from the legacy base.
            legacy.tree.selection_set(("2",))
            legacy.tree.focus("2")
            wait(root, 150)
            for name, opener, attr in (
                ("stats", legacy.open_learning_stats, "_stats_dialog"),
                ("subtitle_ai", legacy.open_subtitle_ai, "_subtitle_ai_dialog"),
                ("translate", legacy.open_subtitle_translate,
                 "_subtitle_translate_dialog"),
            ):
                opener()
                wait(root, 500)
                dialog = getattr(legacy, attr, None)
                assert dialog is not None, name
                close_dialog(dialog)
                wait(root, 100)

            # 学习笔记已并入右侧标签，不再是独立 Toplevel。
            legacy.open_bookmark_window()
            wait(root, 300)
            assert legacy.note_dock_tab is not None
            assert legacy._lookup_dock_active_tab() == "note"
            assert legacy._bookmark_tab_var.get() == "note"

            legacy.open_shadowing(2)
            wait(root, 600)
            shadow = getattr(legacy, "_shadowing_dialog", None)
            assert shadow is not None
            close_dialog(shadow)
            wait(root, 100)

            print("SUBTITLELEARN_LEGACY_FEATURES", {
                "playback": True,
                "save_undo_redo": True,
                "stats": True,
                "subtitle_ai": True,
                "translate": True,
                "bookmarks": True,
                "shadowing": True,
            }, flush=True)
        except Exception:
            traceback.print_exc()
            raise
        finally:
            try:
                legacy.close(False)
            except Exception:
                pass
            root.after(350, root.destroy)

    root.after(1200, check)
    root.mainloop()
    os._exit(1 if errors else 0)


if __name__ == "__main__":
    main()
