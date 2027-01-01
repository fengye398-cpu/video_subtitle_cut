# -*- coding: utf-8 -*-
"""用户目录（~/.video_subtitle_app）下的路径统一入口。

配置类 JSON 统一放在 settings/ 子目录里，用户目录根下只保留 app.db、日志/缓存等
目录。旧版本直接放在根目录的配置文件，在首次取用设置路径时自动搬进 settings/
（只搬白名单文件，不覆盖新位置已存在的文件，重复调用无副作用）。

多进程（主程序 / 字幕编辑器 / 查词子进程 / mpv Lua）共用这里，不要在其它模块里
再写 Path.home() / '.video_subtitle_app' / 'xxx.json'。
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

APP_DIR_NAME = ".video_subtitle_app"
SETTINGS_DIR_NAME = "settings"

# 旧版放在用户目录根下的配置文件；只迁移这些，不碰 app.db、缓存目录和其它文件。
LEGACY_ROOT_FILES = (
    "config.json",
    "editor_prefs.json",
    "editor_video_progress.json",
    "learning_stats.json",
    "prompts.json",
    "mpv_window.json",
    "mpv_window_main.json",
    "mpv_window_editor.json",
    "subtitle_ai_window.json",
    "subtitle_translate_window.json",
    "lookup_web_window.json",
    "lookup_web_draft.json",
    "lookup_web_nested.json",
    "lookup_web_control.json",
    "subtitle_mask_state.json",
    "main_marks.json",
)

# 已经检查/迁移过的用户目录（normcase 后的绝对路径），避免每次取路径都扫一遍目录。
_migrated_roots: set[str] = set()


def user_dir() -> Path:
    """用户数据根目录（~/.video_subtitle_app，不保证存在）。"""
    return Path.home() / APP_DIR_NAME


def legacy_root_path(name: str) -> Path:
    """旧版位于用户目录根下的文件路径（只用于兼容/回退读取）。"""
    return user_dir() / str(name)


def migrate_legacy_settings(root=None) -> int:
    """把旧版放在用户目录根下的配置文件迁到 settings/。

    - 幂等：重复调用直接返回 0；
    - 目标已存在时保留目标（可能是另一个进程刚迁入/刚写入的新内容），只清理根目录旧文件；
    - 使用 os.rename 移动，Windows 下目标已存在不会覆盖；
    - 只处理白名单文件；任何单文件失败都不影响其它文件和程序启动。

    返回实际迁移的文件数。
    """
    root_path = Path(root) if root is not None else user_dir()
    try:
        key = os.path.normcase(os.path.abspath(str(root_path)))
    except OSError:
        key = str(root_path)
    if key in _migrated_roots:
        return 0
    target_dir = root_path / SETTINGS_DIR_NAME
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        # 目录建不出来时下次再试，不能让程序启动失败
        return 0
    _migrated_roots.add(key)
    moved = 0
    for name in LEGACY_ROOT_FILES:
        src = root_path / name
        dst = target_dir / name
        try:
            if not src.is_file():
                continue
            if dst.exists():
                # 新位置已有内容：保留新位置，清理根目录旧文件，避免根目录继续残留
                try:
                    src.unlink()
                except OSError:
                    pass
                continue
            try:
                os.rename(src, dst)
                moved += 1
            except FileExistsError:
                try:
                    src.unlink()
                except OSError:
                    pass
            except OSError:
                # 极少数情况（跨盘、被安全软件临时拦截）：退回复制再删源
                try:
                    if not dst.exists():
                        shutil.copy2(src, dst)
                        moved += 1
                    try:
                        src.unlink()
                    except OSError:
                        pass
                except OSError:
                    pass
        except OSError:
            continue
    return moved


def settings_dir() -> Path:
    """settings/ 子目录（自动创建并完成旧文件迁移）。"""
    d = user_dir() / SETTINGS_DIR_NAME
    migrate_legacy_settings()
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def settings_path(name: str) -> Path:
    """settings/ 下某个配置文件的完整路径。"""
    return settings_dir() / str(name)
