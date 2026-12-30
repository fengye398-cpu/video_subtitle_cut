#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
调试跟踪日志（排查双击响应、焦点、mpv 切换时序）

输出文件：用户目录/.video_subtitle_app/logs/SubtitleLearn_debug.log（追加，统一日志的一部分）
格式（竖线分隔，便于 grep / 人工阅读）：
    时间 | 距启动秒数 | 线程 | 类别 | 事件 | key=value ...

类别：
    UI      鼠标按下/松开/双击（含两次按下的间隔、点击时的前台窗口）
    FOCUS   前台窗口变化（main=本程序主窗口 / mpv / other）
    PLAYER  播放器调用的开始、结束与耗时
    MPV     发给 mpv 的命令、mpv 返回的事件和属性变化
    WIN     mpv 窗口快照（可见/最小化/所有者/位置/前台）

关闭：在 config.json 中设置 "debug": {"trace": false}
"""

import ctypes
import json
import threading
import time
from ctypes import wintypes
from typing import Callable, Optional

from config.settings import app_config

_lock = threading.Lock()
_fh = None
_started = False
_t0 = time.time()
_main_hwnd: Optional[int] = None
_mpv_pid_fn: Callable[[], Optional[int]] = lambda: None

_u = ctypes.WinDLL('user32', use_last_error=True)
_u.GetForegroundWindow.restype = wintypes.HWND
_u.GetWindow.restype = wintypes.HWND
_u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]


def enabled() -> bool:
    return bool(app_config.get('debug.trace', True))


def _open():
    global _fh, _started
    if _started:
        return
    _started = True
    try:
        from core import diag_log
        path = diag_log.ensure_file()
        _fh = open(path, 'a', encoding='utf-8', buffering=1)
        _fh.write(f"===== [TRACE] started {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
    except Exception as e:
        print(f"调试日志无法创建: {e}")


def _fmt(v) -> str:
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, float):
        return f"{v:.3f}"
    return str(v)


def trace(cat: str, event: str, **kv):
    if not enabled():
        return
    now = time.time()
    with _lock:
        _open()
        if _fh is None:
            return
        ms = int(now * 1000) % 1000
        line = (f"{time.strftime('%H:%M:%S', time.localtime(now))}.{ms:03d} | "
                f"+{now - _t0:8.3f}s | {threading.current_thread().name[:12]:<12} | "
                f"{cat:<6} | {event:<20} | " + " ".join(f"{k}={_fmt(v)}" for k, v in kv.items()))
        try:
            _fh.write("[TRACE] " + line + "\n")
        except Exception:
            pass


# ---------- 窗口信息 ----------
def _text(hwnd, getter) -> str:
    buf = ctypes.create_unicode_buffer(256)
    getter(hwnd, buf, 256)
    return buf.value


def describe(hwnd) -> dict:
    if not hwnd:
        return {'hwnd': 0, 'role': 'none'}
    pid = wintypes.DWORD()
    _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    mpv_pid = _mpv_pid_fn()
    if hwnd == _main_hwnd:
        role = 'main'
    elif mpv_pid and pid.value == mpv_pid:
        role = 'mpv'
    else:
        role = 'other'
    return {'hwnd': hwnd, 'role': role, 'pid': pid.value,
            'cls': _text(hwnd, _u.GetClassNameW), 'title': _text(hwnd, _u.GetWindowTextW)[:40]}


def foreground() -> dict:
    return describe(_u.GetForegroundWindow())


def snapshot_mpv_window(label: str, hwnd: Optional[int]):
    """记录 mpv 窗口当前状态（可见/最小化/所有者/位置/前台）"""
    if not enabled():
        return
    if not hwnd or not _u.IsWindow(hwnd):
        trace('WIN', label, mpv_window='missing')
        return
    r = wintypes.RECT()
    _u.GetWindowRect(hwnd, ctypes.byref(r))
    owner = _u.GetWindow(hwnd, 4)  # GW_OWNER
    fg = foreground()
    trace('WIN', label, hwnd=hwnd, visible=bool(_u.IsWindowVisible(hwnd)),
          minimized=bool(_u.IsIconic(hwnd)), owner_is_main=(owner == _main_hwnd),
          rect=f"{r.left},{r.top},{r.right - r.left}x{r.bottom - r.top}",
          fg_role=fg['role'], fg_title=fg.get('title', ''))


# ---------- 前台窗口采样 + 鼠标事件 ----------
def _foreground_sampler():
    last = None
    while True:
        try:
            fg = foreground()
            key = fg['hwnd']
            if key != last:
                last = key
                trace('FOCUS', 'foreground', **fg)
        except Exception:
            pass
        time.sleep(0.02)


def install(root, tree, main_hwnd: Optional[int], mpv_pid_fn: Callable[[], Optional[int]]):
    """挂接 UI 事件跟踪（只读，不改变任何已有绑定）"""
    global _main_hwnd, _mpv_pid_fn
    if not enabled():
        return
    _main_hwnd = main_hwnd
    _mpv_pid_fn = mpv_pid_fn
    trace('UI', 'trace_installed', main_hwnd=main_hwnd)
    threading.Thread(target=_foreground_sampler, name='fg-sampler', daemon=True).start()

    state = {'last_press': None}

    def on_press(e):
        now = time.time()
        gap = None if state['last_press'] is None else (now - state['last_press']) * 1000
        state['last_press'] = now
        fg = foreground()
        trace('UI', 'press', x=e.x, y=e.y, row=tree.identify_row(e.y), tk_time=e.time,
              gap_since_prev_press_ms=('-' if gap is None else round(gap)), fg_role=fg['role'])

    def on_release(e):
        trace('UI', 'release', x=e.x, y=e.y, row=tree.identify_row(e.y), tk_time=e.time)

    def on_double(e):
        trace('UI', 'double_click', x=e.x, y=e.y, row=tree.identify_row(e.y), tk_time=e.time)

    tree.bind('<ButtonPress-1>', on_press, add='+')
    tree.bind('<ButtonRelease-1>', on_release, add='+')
    tree.bind('<Double-1>', on_double, add='+')
