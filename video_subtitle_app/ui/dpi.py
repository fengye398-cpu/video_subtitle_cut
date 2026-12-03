#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""进程级 DPI awareness 开关。

必须在创建任何 Tk 窗口之前调用；运行中切换不会生效。
默认关闭，由配置 ui.high_dpi 控制，避免影响现有 100% 缩放布局。
"""

import ctypes
import os


def _user32():
    try:
        return ctypes.windll.user32
    except Exception:
        return None


def process_dpi_awareness() -> int:
    """返回 PROCESS_DPI_AWARENESS：0 unaware，1 system，2 per-monitor。"""
    if os.name != 'nt':
        return 0
    try:
        value = ctypes.c_int(0)
        if ctypes.windll.shcore.GetProcessDpiAwareness(0, ctypes.byref(value)) == 0:
            return int(value.value)
    except Exception:
        pass
    return 0


def is_process_dpi_aware() -> bool:
    return process_dpi_awareness() > 0


def enable_high_dpi() -> bool:
    """尽量启用 Per-Monitor V2；失败时退回 System DPI aware。"""
    if os.name != 'nt' or is_process_dpi_aware():
        return is_process_dpi_aware()
    user32 = _user32()
    if user32 is None:
        return False
    try:
        # -4 = PER_MONITOR_AWARE_V2
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return True
    except Exception:
        pass
    try:
        # 2 = PROCESS_PER_MONITOR_DPI_AWARE
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
            return True
    except Exception:
        pass
    try:
        # 1 = PROCESS_SYSTEM_DPI_AWARE
        if ctypes.windll.shcore.SetProcessDpiAwareness(1) == 0:
            return True
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
        return True
    except Exception:
        return False


def dpi_scale_for_window(hwnd: int = 0) -> float:
    """当前窗口/系统的 DPI 比例；失败返回 1.0。"""
    if os.name != 'nt':
        return 1.0
    user32 = _user32()
    if user32 is None:
        return 1.0
    dpi = 96
    try:
        if hwnd:
            dpi = int(user32.GetDpiForWindow(int(hwnd)))
    except Exception:
        dpi = 96
    if dpi <= 96:
        try:
            dpi = int(user32.GetDpiForSystem())
        except Exception:
            dpi = 96
    if dpi <= 0:
        dpi = 96
    return max(1.0, min(4.0, dpi / 96.0))


def ui_scale() -> float:
    """只在进程已 DPI-aware 时按物理像素放大 UI 尺寸。"""
    if not is_process_dpi_aware():
        return 1.0
    return dpi_scale_for_window(0)


def scale_px(value: float) -> int:
    return max(1, int(round(float(value) * ui_scale())))


def fit_window_size(win, width: int, height: int,
                    margin_x: int = 40, margin_y: int = 100) -> tuple[int, int]:
    """把窗口客户区限制在当前屏幕内，给标题栏和任务栏留出空间。"""
    try:
        sw = int(win.winfo_screenwidth())
        sh = int(win.winfo_screenheight())
        return (max(320, min(int(width), max(320, sw - margin_x))),
                max(240, min(int(height), max(240, sh - margin_y))))
    except Exception:
        return int(width), int(height)


def scale_geometry(size: str) -> str:
    """把 '900x800' / '900x800+10+20' 的宽高按 DPI 放大，位置不动。"""
    try:
        import re
        m = re.match(r'^(\d+)x(\d+)(.*)$', str(size or ''))
        if not m:
            return size
        return f"{scale_px(int(m.group(1)))}x{scale_px(int(m.group(2)))}{m.group(3)}"
    except Exception:
        return size

