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


def scale_coord(value: float) -> int:
    """按 DPI 缩放屏幕坐标；坐标可以为负（副屏在主屏左侧/上方），不能像 scale_px 夹到 1。"""
    return int(round(float(value) * ui_scale()))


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


_GEOM_XY_RE = None


def parse_geometry(text):
    """解析窗口几何字符串，返回 (w, h, x, y)；失败返回 None。

    Windows 下 Tk 的 ``win.geometry()`` 对负坐标输出 ``1226x588+-10+71``，
    而旧代码用 ``f"{x:+d}{y:+d}"`` 保存的是 ``1226x588-10+71``；两种写法都按
    负坐标解析，避免窗口拖到屏幕边缘/副屏后恢复时解析失败回到默认位置。
    """
    global _GEOM_XY_RE
    s = str(text or '').strip()
    if not s:
        return None
    s = s.replace('+-', '-')
    try:
        if _GEOM_XY_RE is None:
            import re
            _GEOM_XY_RE = re.compile(r'^(\d+)x(\d+)([+-]\d+)([+-]\d+)$')
        m = _GEOM_XY_RE.match(s)
        if not m:
            return None
        return (int(m.group(1)), int(m.group(2)),
                int(m.group(3)), int(m.group(4)))
    except Exception:
        return None


def format_geometry(w, h, x, y) -> str:
    """生成 Tk 可正确设置的几何字符串。

    注意 Tk 里 ``1226x588-10+71`` 的 ``-10`` 表示“距屏幕右边缘 10px”，
    负坐标必须写成 ``+-10``（即 ``{w}x{h}+{x}+{y}``）才是左边缘在 -10。
    """
    return f"{int(w)}x{int(h)}+{int(x)}+{int(y)}"


def virtual_screen_rect(win=None) -> tuple[int, int, int, int]:
    """返回虚拟桌面外接矩形 (left, top, right, bottom)；多显示器时含负坐标。"""
    if os.name == 'nt':
        try:
            user32 = _user32()
            left = int(user32.GetSystemMetrics(76))      # SM_XVIRTUALSCREEN
            top = int(user32.GetSystemMetrics(77))       # SM_YVIRTUALSCREEN
            width = int(user32.GetSystemMetrics(78))     # SM_CXVIRTUALSCREEN
            height = int(user32.GetSystemMetrics(79))    # SM_CYVIRTUALSCREEN
            if width > 0 and height > 0:
                return left, top, left + width, top + height
        except Exception:
            pass
    try:
        if win is not None:
            return 0, 0, int(win.winfo_screenwidth()), int(win.winfo_screenheight())
    except Exception:
        pass
    return 0, 0, 1920, 1080


def geometry_visible(win, x, y, w, h, min_w: int = 80, min_h: int = 40) -> bool:
    """窗口矩形是否仍有至少 min_w×min_h 的一部分落在任一显示器（虚拟桌面）内。"""
    try:
        vl, vt, vr, vb = virtual_screen_rect(win)
        visible_w = min(int(x) + int(w), vr) - max(int(x), vl)
        visible_h = min(int(y) + int(h), vb) - max(int(y), vt)
        return visible_w >= int(min_w) and visible_h >= int(min_h)
    except Exception:
        return False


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

