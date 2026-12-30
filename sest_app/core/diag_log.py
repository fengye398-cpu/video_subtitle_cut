# -*- coding: utf-8 -*-
"""绿色版统一调试日志。

所有排查信息尽量汇总到：
    C:/Users/<用户名>/.video_subtitle_app/logs/SubtitleLearn_debug.log
放在用户目录，避免软件目录被删除或覆盖时日志一起丢失。
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

_LOCK = threading.Lock()


def app_dir() -> Path:
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


LOG_DIR = Path.home() / '.video_subtitle_app' / 'logs'
LOG_PATH = LOG_DIR / 'SubtitleLearn_debug.log'
LOG_BACKUP = LOG_PATH.with_name(LOG_PATH.name + '.prev')
LOG_LEGACY_PATTERNS = ('debug_trace.log*', 'editor_debug.log*')


def cleanup_logs(keep_days: int = 7) -> None:
    """启动时轮转主日志，并删除过期旧日志。

    每次启动只保留上一份 SubtitleLearn_debug.log.prev，避免日志无限增长；
    清理在创建编辑器日志线程之前调用，不会碰到正在写入的文件。
    """
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        # 删除过期的旧版日志和上次轮转备份；保留最近 keep_days 天。
        cutoff = time.time() - max(1, int(keep_days)) * 86400
        for pattern in LOG_LEGACY_PATTERNS:
            for path in LOG_DIR.glob(pattern):
                try:
                    if path.is_file() and path.stat().st_mtime < cutoff:
                        path.unlink()
                except OSError:
                    pass
        if LOG_PATH.exists():
            try:
                if LOG_PATH.stat().st_size > 0:
                    if LOG_BACKUP.exists():
                        LOG_BACKUP.unlink()
                    LOG_PATH.replace(LOG_BACKUP)
            except OSError:
                pass
        if LOG_BACKUP.exists():
            try:
                if LOG_BACKUP.stat().st_mtime < cutoff:
                    LOG_BACKUP.unlink()
            except OSError:
                pass
    except Exception:
        pass


def ensure_file() -> Path:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        if not LOG_PATH.exists():
            with open(LOG_PATH, 'w', encoding='utf-8') as f:
                f.write(
                    "SubtitleLearn 统一调试日志\n"
                    "生成时间：%s\n"
                    "程序目录：%s\n"
                    "说明：排查问题时请把这个文件发给开发者。\n\n"
                    % (time.strftime('%Y-%m-%d %H:%M:%S'), app_dir())
                )
    except Exception:
        pass
    return LOG_PATH


def log(message: str, tag: str = 'APP') -> None:
    """追加一条统一日志；永远不抛异常。"""
    try:
        ensure_file()
        line = "%s [%s] %s\n" % (
            time.strftime('%Y-%m-%d %H:%M:%S'), tag, str(message))
        with _LOCK:
            with open(LOG_PATH, 'a', encoding='utf-8') as f:
                f.write(line)
    except Exception:
        pass
