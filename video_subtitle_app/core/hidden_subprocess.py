# -*- coding: utf-8 -*-
"""确保所有 FFmpeg / FFprobe 子进程不弹出控制台窗口。

不修改调用方代码：在程序启动时替换 subprocess.Popen，
只对 ffmpeg(.exe) / ffprobe(.exe) 注入 CREATE_NO_WINDOW 和隐藏窗口的 STARTUPINFO。
ffplay 是播放器，不能套用隐藏主窗口的策略。
"""
from __future__ import annotations

import os
import shlex
import subprocess

from core import diag_log

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_SW_HIDE = 0
_STARTF_USESHOWWINDOW = 0x00000001
_installed = False


def _command_exe(args) -> str:
    try:
        if isinstance(args, (list, tuple)):
            first = args[0] if args else ""
        else:
            parsed = shlex.split(str(args), posix=False)
            first = parsed[0] if parsed else ""
        return os.path.basename(str(first)).strip('"').lower()
    except Exception:
        return ""


def is_ffmpeg_command(args) -> bool:
    # ffplay intentionally excluded: it is used as a visible player.
    return _command_exe(args) in ("ffmpeg", "ffmpeg.exe", "ffprobe", "ffprobe.exe")


def install() -> bool:
    """Install once. Safe to call repeatedly."""
    global _installed
    if _installed or os.name != "nt":
        return False
    _installed = True
    original = subprocess.Popen

    def hidden_popen(*args, **kwargs):
        try:
            if args and is_ffmpeg_command(args[0]):
                flags = int(kwargs.get("creationflags") or 0)
                kwargs["creationflags"] = flags | _CREATE_NO_WINDOW
                si = kwargs.get("startupinfo")
                if si is None:
                    si = subprocess.STARTUPINFO()
                    kwargs["startupinfo"] = si
                si.dwFlags |= _STARTF_USESHOWWINDOW
                si.wShowWindow = _SW_HIDE
                try:
                    diag_log.log(f"FFmpeg子进程隐藏窗口: {_command_exe(args[0])}", tag="SUBPROC")
                except Exception:
                    pass
        except Exception:
            pass
        return original(*args, **kwargs)

    subprocess.Popen = hidden_popen
    return True
