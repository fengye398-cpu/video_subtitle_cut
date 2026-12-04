# -*- coding: utf-8 -*-
"""可写的运行时目录。

不要再用 tempfile.gettempdir() 存放这些持久/半持久输出：
某些 Windows 环境下 TEMP 不可写时，Python 会退回到当前工作目录，
于是分发包根目录会重新出现 vsa_autocopy.log、vsa_ruby、视频缓存等文件。
"""
from __future__ import annotations

from pathlib import Path

from config.settings import app_config


def _ensure(path: Path) -> Path:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path


def app_dir() -> Path:
    return Path(app_config.app_dir)


def logs_dir() -> Path:
    return _ensure(app_dir() / "logs")


def log_path(name: str) -> Path:
    return logs_dir() / str(name or "runtime.log")


def ruby_dir() -> Path:
    return _ensure(app_dir() / "vsa_ruby")


def subtitle_cache_dir() -> Path:
    return _ensure(Path(app_config.cache_dir) / "video_subtitle_cache")
