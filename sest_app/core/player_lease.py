# -*- coding: utf-8 -*-
"""主程序播放器 / 字幕编辑器播放器的独占租约。

两套播放器不能同时存在：打开字幕编辑器前由编辑器取得租约并关闭主播放器，
编辑器关闭后释放；主程序播放入口在租约为 editor 时拒绝启动。
"""

import threading

_lock = threading.Lock()
_owner = None          # None / "main" / "editor"


def acquire(owner: str) -> bool:
    global _owner
    with _lock:
        if _owner is None or _owner == owner:
            _owner = owner
            return True
        return False


def release(owner: str):
    global _owner
    with _lock:
        if _owner == owner:
            _owner = None


def current():
    with _lock:
        return _owner


def editor_busy() -> bool:
    return current() == "editor"
