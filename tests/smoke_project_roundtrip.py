# -*- coding: utf-8 -*-
"""Project mode roundtrip: main list -> project editor -> DB sync -> reopen."""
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
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_project_roundtrip_"))
os.environ["USERPROFILE"] = str(TMP)
os.environ["HOME"] = str(TMP)
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
import tkinter.messagebox as mb  # noqa: E402

for _name in ("showerror", "showwarning", "showinfo", "askyesno"):
    setattr(mb, _name, lambda *a, **k: True)
mb.askyesnocancel = lambda *a, **k: False

from config.settings import app_config  # noqa: E402
from core import srt_io  # noqa: E402
from database.manager import db_manager  # noqa: E402
from database.models import Project  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402


def main():
    mw = None
    code = 1
    try:
        assert str(app_config.db_file).startswith(str(TMP)), app_config.db_file
        video = TMP / "roundtrip.mp4"
        srt = TMP / "roundtrip.srt"
        shutil.copy2(APP / "assets" / "preview_media.mp4", video)
        shutil.copy2(APP / "assets" / "preview_media.srt", srt)

        entries, _encoding, _newline = srt_io.read_srt(str(srt))
        project_id = db_manager.create_project(Project(
            name="roundtrip",
            video_path=str(video),
            subtitle_path=str(srt),
            cache_dir=str(TMP / "cache"),
        ))
        inserts = []
        for entry in entries[:3]:
            primary, _sep, rest = (entry.get("text") or "").partition("\n")
            inserts.append({
                "start_time": entry["start"],
                "end_time": entry["end"],
                "text": entry.get("text") or "",
                "text_primary": primary,
                "text_secondary": rest or None,
            })
        seg_ids = db_manager.apply_segment_sync(
            project_id, [], inserts, [])
        assert len(seg_ids) == 3

        mw = MainWindow(start_in_editor=False)

        def pump(ms):
            end = time.monotonic() + ms / 1000.0
            while time.monotonic() < end:
                mw.root.update()
                time.sleep(0.03)

        pump(700)
        assert mw.root.title() == "SubtitleLearn - 外语学习字幕片段工具"
        values = tuple(mw.project_combo["values"])
        assert any("roundtrip" in str(v) for v in values), values

        mw.open_project_editor(project_id)
        pump(2500)
        ed = mw._editor_window
        assert ed is not None, "主程序没有打开项目编辑器"
        assert ed.project_id == project_id
        assert ed.win.title() == "字幕编辑器 - 项目：roundtrip", ed.win.title()
        assert len(ed.entries) == 3
        assert all(entry.get("seg_id") for entry in ed.entries)

        ed.entries[0]["text"] = "Project roundtrip edit\n项目同步测试"
        ed._set_dirty(True)
        assert ed.dirty and ed.project_dirty
        assert ed.sync_to_project() is True
        pump(600)
        assert not ed.dirty and not ed.project_dirty

        segments = db_manager.get_all_segments_by_project(project_id)
        assert len(segments) == 3
        assert segments[0].text_primary == "Project roundtrip edit"
        assert segments[0].text_secondary == "项目同步测试"
        assert "Project roundtrip edit" in srt.read_text(encoding="utf-8-sig")

        ed.close(True)
        pump(800)
        assert not mw._editor_alive(), "返回项目库后编辑器仍存活"
        assert mw.root.state() == "normal"

        mw.open_project_editor(project_id)
        pump(1800)
        ed2 = mw._editor_window
        assert ed2 is not None, "项目重开失败"
        assert ed2.entries[0]["text"].startswith("Project roundtrip edit")
        assert ed2.entries[0]["text"].endswith("项目同步测试")
        ed2.close(True)
        pump(400)

        print("SUBTITLELEARN_PROJECT_ROUNDTRIP", {
            "project_in_list": True,
            "project_editor_open": True,
            "sync_to_db": True,
            "return_to_library": True,
            "reopen": True,
        }, flush=True)
        code = 0
    except Exception:
        traceback.print_exc()
    finally:
        if mw is not None:
            try:
                mw.player.stop()
            except Exception:
                pass
            try:
                if hasattr(mw.player, "shutdown_engine"):
                    mw.player.shutdown_engine()
            except Exception:
                pass
            try:
                mw.root.destroy()
            except Exception:
                pass
    os._exit(code)


if __name__ == "__main__":
    main()
