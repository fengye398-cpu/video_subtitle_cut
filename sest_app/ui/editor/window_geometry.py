# -*- coding: utf-8 -*-
"""Accurate outer-window geometry on Windows.

Tk's wm geometry mixes the outer-frame position (+x+y) with the client-area
size (WxH).  Reading winfo_rootx/y instead gives client coordinates.  Saving
one and restoring the other causes a title-bar-sized drift on every reopen.
This helper reads/writes the real outer rectangle via Win32, so position and
size round-trip exactly (including multi-monitor negative coordinates).
"""
from __future__ import annotations

import ctypes
import sys


class _RECT(ctypes.Structure):
    _fields_ = [
        ('left', ctypes.c_long),
        ('top', ctypes.c_long),
        ('right', ctypes.c_long),
        ('bottom', ctypes.c_long),
    ]


def _outer_hwnd(win):
    hwnd = int(win.winfo_id())
    parent = int(ctypes.windll.user32.GetParent(hwnd) or 0)
    return parent or hwnd


def outer_rect(win):
    """Return (x, y, w, h) of the real outer window frame."""
    if sys.platform != 'win32':
        return (win.winfo_rootx(), win.winfo_rooty(),
                win.winfo_width(), win.winfo_height())
    hwnd = _outer_hwnd(win)
    rect = _RECT()
    if not ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise OSError('GetWindowRect failed')
    return (int(rect.left), int(rect.top),
            int(rect.right - rect.left), int(rect.bottom - rect.top))


def set_outer_rect(win, x, y, w, h):
    """Set position and size using the real outer window frame."""
    if sys.platform != 'win32':
        win.geometry(f'{int(w)}x{int(h)}+{int(x)}+{int(y)}')
        return
    hwnd = _outer_hwnd(win)
    # SWP_NOZORDER | SWP_NOACTIVATE
    ok = ctypes.windll.user32.SetWindowPos(
        hwnd, 0, int(x), int(y), int(w), int(h), 0x0004 | 0x0010)
    if not ok:
        raise OSError('SetWindowPos failed')
