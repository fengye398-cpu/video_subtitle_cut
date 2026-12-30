#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
字幕编辑器的界面偏好（列宽、时间轴高度、缩放），单独存文件，不碰主程序的 config.json
"""

import json
import os
from pathlib import Path

PREFS_PATH = Path(os.environ.get("SUBTITLELEARN_EDITOR_PREFS") or (
    Path.home() / ".video_subtitle_app" / "editor_prefs.json"))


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
