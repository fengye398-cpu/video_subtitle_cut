#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
字幕编辑器的日志（排查卡死用）

- 文件：用户目录/.video_subtitle_app/logs/SubtitleLearn_debug.log；统一追加，单次会话超过 2MB 不再写入
- 写入走独立线程和队列：日志本身不会阻塞界面；任何异常都吞掉，不影响编辑器
- 看门狗：主线程每次轮询会“打卡”；超过 STALL_SEC 秒没打卡，就把主线程当前的调用栈写进日志，
  这样卡死时能直接看到它卡在哪一行
"""

import os
import queue
import sys
import threading
import time
import traceback
from pathlib import Path

from core import diag_log
LOG_PATH = diag_log.LOG_PATH
MAX_BYTES = 2 * 1024 * 1024
STALL_SEC = 2.0                    # 主线程超过这么久没打卡，记一次调用栈
STALL_REPEAT_SEC = 5.0             # 持续卡住时，每隔这么久再记一次

_q = queue.Queue(maxsize=5000)
_writer = None
_watch = None
_main_ident = None
_beat = [0.0]
_beat_note = ['']
_stop = threading.Event()
_written = [0]
_lock = threading.Lock()


def _now():
    return time.strftime('%H:%M:%S') + ('.%03d' % (int(time.time() * 1000) % 1000))


def log(msg: str):
    """记一条日志（线程安全，不阻塞，不抛异常）"""
    try:
        _q.put_nowait(f"{_now()} [{threading.current_thread().name}] {msg}\n")
    except Exception:
        pass


def _writer_loop():
    f = None
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        f = open(LOG_PATH, 'a', encoding='utf-8', buffering=1)
        f.write(f"\n==== 字幕编辑器日志 {time.strftime('%Y-%m-%d %H:%M:%S')}  pid={os.getpid()}  python={sys.version.split()[0]} ====\n")
    except Exception:
        f = None
    while not _stop.is_set() or not _q.empty():
        try:
            line = _q.get(timeout=0.3)
        except queue.Empty:
            continue
        if f is None or _written[0] > MAX_BYTES:
            continue
        try:
            f.write(line)
            f.flush()
            _written[0] += len(line.encode('utf-8', 'ignore'))
        except Exception:
            pass
    try:
        if f:
            f.close()
    except Exception:
        pass


def _watch_loop():
    last_dump = 0.0
    while not _stop.is_set():
        time.sleep(0.5)
        try:
            b = _beat[0]
            if not b:
                continue
            gap = time.time() - b
            if gap >= STALL_SEC and time.time() - last_dump >= STALL_REPEAT_SEC:
                last_dump = time.time()
                frames = sys._current_frames()
                fr = frames.get(_main_ident)
                stack = ''.join(traceback.format_stack(fr)) if fr is not None else '(取不到主线程调用栈)'
                others = []
                for t in threading.enumerate():
                    if t.ident == _main_ident or t.name in ('editor-log-writer', 'editor-log-watch'):
                        continue
                    others.append(f"{t.name}{'(daemon)' if t.daemon else ''}")
                log(f"!!! 主线程已 {gap:.1f} 秒没有响应（最后一次打卡备注: {_beat_note[0]}）\n"
                    f"--- 主线程调用栈 ---\n{stack}--- 其他线程: {', '.join(others) or '无'} ---")
            elif gap < STALL_SEC and last_dump and time.time() - last_dump > 0:
                if last_dump and gap < 0.5:
                    log(f"主线程恢复响应")
                    last_dump = 0.0
        except Exception:
            pass


def start():
    """编辑器窗口创建时调用一次；重复调用无害"""
    global _writer, _watch, _main_ident
    with _lock:
        if _writer is not None and _writer.is_alive():
            return
        _stop.clear()
        _written[0] = 0
        _main_ident = threading.get_ident()
        _beat[0] = time.time()
        _writer = threading.Thread(target=_writer_loop, name='editor-log-writer', daemon=True)
        _writer.start()
        _watch = threading.Thread(target=_watch_loop, name='editor-log-watch', daemon=True)
        _watch.start()
    log("日志已启动")


def heartbeat(note: str = ''):
    """主线程轮询里调用：证明界面线程还活着"""
    _beat[0] = time.time()
    if note:
        _beat_note[0] = note


def clear():
    """清空当前统一日志；文件被写入线程占用时用截断而不是删除。"""
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, 'w', encoding='utf-8'):
            pass
        _written[0] = 0
        log("日志已手动清空")
        return True
    except Exception:
        return False


def stop():
    """编辑器关闭时调用：停止看门狗，等待队列写完"""
    log("日志停止")
    _beat[0] = 0.0
    _stop.set()
    w = _writer
    if w is not None:
        w.join(timeout=2)
