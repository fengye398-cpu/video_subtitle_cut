# -*- coding: utf-8 -*-
"""Verify editor preference saves merge changed keys instead of overwriting the file.

Two editor instances (or an older library process + the editor) share
editor_prefs.json.  A stale in-memory snapshot must not wipe window geometries
written by the other instance.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_prefs_merge_"))
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")

from ui.editor import prefs  # noqa: E402
from ui.editor.legacy_editor_window import SubtitleEditorWindow  # noqa: E402


def make_instance():
    """仅构造保存偏好所需的最小状态，避免创建整个 Tk 编辑器。"""
    obj = object.__new__(SubtitleEditorWindow)
    obj._prefs = prefs.load()
    obj._prefs_saved = dict(obj._prefs)
    return obj


def main():
    prefs.save({
        "ruby_review_geometry": "1080x680+192+192",
        "learning_stats_geometry": "1016x700+173+70",
        "window": "1100x640",
    })

    older = make_instance()
    newer = make_instance()

    # 新实例移动音标校对窗口并保存。
    newer.set_pref("ruby_review_geometry", "760x460+260+140")
    assert prefs.load()["ruby_review_geometry"] == "760x460+260+140"

    # 旧实例（快照里还是旧几何）保存无关键，不能把新几何盖回去。
    older.set_pref("p_toggle_timeline", True)
    data = prefs.load()
    assert data["p_toggle_timeline"] is True
    assert data["ruby_review_geometry"] == "760x460+260+140", data
    assert data["learning_stats_geometry"] == "1016x700+173+70", data

    # 旧实例整份 _collect_prefs 保存（关闭编辑器）：同样保留对方的新几何。
    stale = make_instance()
    full = dict(stale._prefs)
    full["window"] = "1200x700"
    stale._persist_prefs(full)
    data = prefs.load()
    assert data["window"] == "1200x700", data
    assert data["ruby_review_geometry"] == "760x460+260+140", data
    assert data["p_toggle_timeline"] is True, data

    # prefs.update 本身也只打补丁。
    assert prefs.update({"split_geometry": "560x264+488+296"})
    data = prefs.load()
    assert data["split_geometry"] == "560x264+488+296"
    assert data["ruby_review_geometry"] == "760x460+260+140"

    print("SUBTITLELEARN_PREFS_MERGE", {
        "ruby_geometry_preserved": True,
        "full_save_preserved": True,
        "patch_update": True,
    }, flush=True)


if __name__ == "__main__":
    main()
