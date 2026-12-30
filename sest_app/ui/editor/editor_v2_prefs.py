# -*- coding: utf-8 -*-
"""Preferences owned by the new editor.

The new editor no longer shares the legacy editor's prefs file or the main
program's config.json. On first launch it copies the legacy editor prefs once
for compatibility, then keeps its own file.

Environment hooks:
  SUBTITLELEARN_EDITOR_V2_PREFS  new editor prefs path
  SUBTITLELEARN_EDITOR_PREFS     legacy prefs path, migration only
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_USER_DIR = Path.home() / ".video_subtitle_app"
LEGACY_PREFS_PATH = Path(os.environ.get("SEST_EDITOR_PREFS")
                          or os.environ.get("SUBTITLELEARN_EDITOR_PREFS") or (
    DEFAULT_USER_DIR / "editor_prefs.json"))
PREFS_PATH = Path(os.environ.get("SEST_EDITOR_V2_PREFS")
                   or os.environ.get("SUBTITLELEARN_EDITOR_V2_PREFS") or (
    DEFAULT_USER_DIR / "editor_v2_prefs.json"))


def _read(path: Path) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save(data: dict) -> bool:
    tmp = str(PREFS_PATH) + ".tmp"
    try:
        os.makedirs(str(PREFS_PATH.parent), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, PREFS_PATH)
        return True
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def load() -> dict:
    if PREFS_PATH.exists():
        return _read(PREFS_PATH)
    # First launch of the standalone editor: copy legacy editor prefs once.
    # Do not read the main program's config.json here; the new editor should
    # remain runnable without the main application.
    data = _read(LEGACY_PREFS_PATH)
    data.setdefault("right_tab", "list")
    save(data)
    return data
