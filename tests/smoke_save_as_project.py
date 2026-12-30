# -*- coding: utf-8 -*-
"""Standalone editor's 存为项目 must create a real main-program project."""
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
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_save_as_project_"))
os.environ["USERPROFILE"] = str(TMP)
os.environ["HOME"] = str(TMP)
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
import tkinter.messagebox as mb  # noqa: E402

for _name in ("showerror", "showwarning", "showinfo", "askyesno"):
    setattr(mb, _name, lambda *a, **k: True)
mb.askyesnocancel = lambda *a, **k: False

from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.legacy_editor_window as legacy  # noqa: E402
from database.manager import db_manager  # noqa: E402


def main():
    root = None
    ed = None
    code = 1
    try:
        root = TkinterDnD.Tk()
        root.withdraw()
        video = TMP / "saveas.mp4"
        srt = TMP / "saveas.srt"
        shutil.copy2(APP / "assets" / "preview_media.mp4", video)
        shutil.copy2(APP / "assets" / "preview_media.srt", srt)

        ed = legacy.SubtitleEditorWindow(
            root, on_closed=lambda _to_library=False: root.destroy(),
            show_library=True)

        end = time.monotonic() + 1.2
        while time.monotonic() < end:
            root.update()
            time.sleep(0.03)
        ed._load_video(str(video))
        ed._load_srt(str(srt))
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            root.update()
            time.sleep(0.03)
        assert len(ed.entries) == 8

        ed.save_as_project()
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            root.update()
            time.sleep(0.05)
            if not ed._save_project_busy:
                break
        assert not ed._save_project_busy, "存为项目超时"
        projects = db_manager.get_all_projects()
        assert len(projects) == 1, projects
        project = projects[0]
        assert project.name == "saveas", project.name
        assert db_manager.get_segment_count(project.id) == 8
        assert Path(project.video_path) == video
        assert Path(project.subtitle_path) == srt

        print("SUBTITLELEARN_SAVE_AS_PROJECT", {
            "project": project.name,
            "segments": 8,
            "created_by_standalone_editor": True,
        }, flush=True)
        code = 0
    except Exception:
        traceback.print_exc()
    finally:
        if ed is not None:
            try:
                ed.close(False)
            except Exception:
                pass
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        os._exit(code)


if __name__ == "__main__":
    main()
