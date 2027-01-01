# -*- coding: utf-8 -*-
"""用户目录整理：配置 JSON 从 ~/.video_subtitle_app 根迁到 settings/ 子目录。

覆盖：
- 根目录旧配置一次性迁入 settings/，数据库/日志/无关文件不动；
- 目标已存在时不覆盖新内容，只清理根目录旧文件；
- 重复调用幂等；settings_path 自动建目录；
- 各模块统一走 settings/ 路径；Lua 遮挡状态写 settings/。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))

from config import user_paths  # noqa: E402


def _make_root():
    tmp = Path(tempfile.mkdtemp(prefix="subtitlelearn_settings_"))
    root = tmp / ".video_subtitle_app"
    root.mkdir(parents=True)
    return tmp, root


def check_migrate_all():
    tmp, root = _make_root()
    names = list(user_paths.LEGACY_ROOT_FILES)
    assert "config.json" in names and "editor_prefs.json" in names
    assert "mpv_window_editor.json" in names and "lookup_web_control.json" in names
    for name in names:
        (root / name).write_text(json.dumps({"name": name}), encoding="utf-8")
    # 非配置文件不参与迁移
    (root / "app.db").write_bytes(b"db")
    (root / "ai_batch_usage.jsonl").write_text("{}\n", encoding="utf-8")
    (root / "other.json").write_text("{}", encoding="utf-8")

    moved = user_paths.migrate_legacy_settings(root)
    assert moved == len(names), (moved, len(names))
    settings = root / "settings"
    for name in names:
        dst = settings / name
        assert dst.is_file(), name
        assert not (root / name).exists(), name
        assert json.loads(dst.read_text(encoding="utf-8")) == {"name": name}, name
    for keep in ("app.db", "ai_batch_usage.jsonl", "other.json"):
        assert (root / keep).exists(), keep

    # 幂等：重复调用不再迁移
    assert user_paths.migrate_legacy_settings(root) == 0
    # 新会话（进程重启）同样幂等
    user_paths._migrated_roots.clear()
    assert user_paths.migrate_legacy_settings(root) == 0


def check_existing_target_kept():
    tmp, root = _make_root()
    settings = root / "settings"
    settings.mkdir()
    (settings / "editor_prefs.json").write_text('{"new": true}', encoding="utf-8")
    (root / "editor_prefs.json").write_text('{"old": true}', encoding="utf-8")
    (root / "config.json").write_text('{"old": true}', encoding="utf-8")

    moved = user_paths.migrate_legacy_settings(root)
    assert moved == 1, moved
    assert json.loads((settings / "editor_prefs.json").read_text(encoding="utf-8")) == {"new": True}
    assert not (root / "editor_prefs.json").exists()
    assert (settings / "config.json").is_file()
    assert not (root / "config.json").exists()


def check_settings_path_and_modules():
    tmp, root = _make_root()
    with patch.object(Path, "home", return_value=tmp):
        p = user_paths.settings_path("prompts.json")
        assert p == root / "settings" / "prompts.json", p
        assert p.parent.is_dir()

    from ui.editor import prefs
    from ui.editor import learning_stats
    from core import mpv_window_memory
    from core.main_marks import MainMarkStore

    if not os.environ.get("SUBTITLELEARN_EDITOR_PREFS"):
        assert prefs.PREFS_PATH == user_paths.settings_path("editor_prefs.json"), prefs.PREFS_PATH
        assert prefs.PREFS_PATH.parent.name == "settings", prefs.PREFS_PATH
    assert learning_stats.STATS_PATH == user_paths.settings_path("learning_stats.json")
    assert mpv_window_memory.geometry_file("main") == user_paths.settings_path("mpv_window_main.json")
    assert mpv_window_memory.geometry_file("editor") == user_paths.settings_path("mpv_window_editor.json")
    assert mpv_window_memory.legacy_geometry_file() == user_paths.settings_path("mpv_window.json")
    store = MainMarkStore()
    assert store.path == user_paths.settings_path("main_marks.json"), store.path
    assert store.path.parent.name == "settings"


def check_lua_mask_state_path():
    lua = (APP / "mpv" / "portable_config" / "scripts" / "subtitle-mask.lua").read_text(
        encoding="utf-8")
    assert ".video_subtitle_app/settings/subtitle_mask_state.json" in lua
    assert ".video_subtitle_app/subtitle_mask_state.json" in lua  # settings 未建时的回退


def main():
    check_migrate_all()
    check_existing_target_kept()
    check_settings_path_and_modules()
    check_lua_mask_state_path()
    print("SUBTITLELEARN_SETTINGS_FOLDER", {
        "migrated_all": True,
        "existing_target_kept": True,
        "module_paths": True,
        "lua_settings_path": True,
    }, flush=True)


if __name__ == "__main__":
    main()
