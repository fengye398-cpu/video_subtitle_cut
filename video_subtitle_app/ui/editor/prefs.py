#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
字幕编辑器的界面偏好（列宽、时间轴高度、缩放），单独存文件，不碰主程序的 config.json
"""

import json
import os
from pathlib import Path

from config.user_paths import settings_path

# 测试/便携场景可用 SUBTITLELEARN_EDITOR_PREFS 覆盖；否则统一放 settings/ 子目录。
_ENV_PREFS = os.environ.get("SUBTITLELEARN_EDITOR_PREFS")
PREFS_PATH = Path(_ENV_PREFS) if _ENV_PREFS else settings_path("editor_prefs.json")


def load() -> dict:
    try:
        with open(PREFS_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save(data: dict) -> bool:
    """原子写入；失败只返回 False，不影响编辑器"""
    tmp = str(PREFS_PATH) + '.tmp'
    try:
        os.makedirs(os.path.dirname(PREFS_PATH), exist_ok=True)
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, PREFS_PATH)
        return True
    except Exception as e:
        print(f"[字幕编辑器] 保存界面偏好失败: {e}")
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def update(updates: dict) -> bool:
    """只写入给定的键：先读磁盘最新内容，合并后再原子保存。

    编辑器与项目库/多个子窗口可能同时在写这个文件，整份覆盖会把别人刚写进去的
    窗口位置/大小等键用旧快照冲掉；按最新磁盘内容打补丁可以避免互相覆盖。
    """
    try:
        data = load()
        data.update(dict(updates or {}))
        return save(data)
    except Exception as e:
        print(f"[字幕编辑器] 合并保存界面偏好失败: {e}")
        return False
