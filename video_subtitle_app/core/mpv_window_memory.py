# -*- coding: utf-8 -*-
"""主播放器和字幕编辑器的 MPV 窗口几何，按 owner 分开记忆。

- main   -> mpv_window_main.json
- editor -> mpv_window_editor.json
- 旧的 mpv_window.json 只迁移给 main，不复制给 editor，避免两个窗口一开始就重叠。
- 每个 owner 独立读、独立写；一个窗口关闭不会覆盖另一个。
- 只记普通窗口的 x/y/w/h；最大化、最小化、全屏不保存。
"""
from __future__ import annotations

import ctypes
import json
import os
import tempfile
from pathlib import Path
from typing import Optional

from config.settings import app_config

_FILE_NAME = "mpv_window.json"                 # 旧版共享文件，仅用于 main 迁移
_OWNER_FILES = {
    "main": "mpv_window_main.json",
    "editor": "mpv_window_editor.json",
}
DEFAULT_GEOMETRY = {"x": 0, "y": 86, "w": 570, "h": 321}
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79

_APP_ROOT = Path(__file__).resolve().parent.parent
_LEGACY_SCRIPT = _APP_ROOT / "mpv" / "portable_config" / "scripts" / "window-positioning.lua"


def _owner_key(owner: Optional[str]) -> str:
    key = str(owner or "main").strip().lower()
    return key if key in _OWNER_FILES else "main"


def memory_enabled() -> bool:
    """第三方 window-positioning.lua 存在时让它管；脚本禁用后由 Python 管。"""
    return not _LEGACY_SCRIPT.exists()


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def geometry_file(owner: Optional[str] = "main") -> Path:
    return Path(app_config.app_dir) / _OWNER_FILES[_owner_key(owner)]


def legacy_geometry_file() -> Path:
    return Path(app_config.app_dir) / _FILE_NAME


def _read_geometry(path: Path) -> Optional[dict]:
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        g = {k: int(data[k]) for k in ("x", "y", "w", "h")}
        if g["w"] < 200 or g["h"] < 150:
            return None
        return g
    except (OSError, ValueError, TypeError, KeyError):
        return None


def load_geometry(owner: Optional[str] = "main") -> Optional[dict]:
    """读取指定 owner 的几何；旧版共享文件只迁移给 main。"""
    if not memory_enabled():
        return None
    key = _owner_key(owner)
    g = _read_geometry(geometry_file(key))
    if g is not None or key != "main":
        return g
    # 旧版只有一个共享文件：只给主程序一次迁移机会，编辑器使用自己的默认位置。
    legacy = _read_geometry(legacy_geometry_file())
    if legacy is not None:
        _save_geometry(legacy, key)
        return legacy
    return None


def geometry_arg(owner: Optional[str] = "main") -> str:
    """生成 mpv --geometry 参数，例如 570x321+0+86。"""
    if not memory_enabled():
        return ""
    g = load_geometry(owner) or DEFAULT_GEOMETRY
    return f"{g['w']}x{g['h']}{g['x']:+d}{g['y']:+d}"


def _save_geometry(g: dict, owner: Optional[str] = "main") -> bool:
    if not memory_enabled():
        return False
    try:
        p = geometry_file(owner)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".mpv_window_", dir=str(p.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(g, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
        finally:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
        return True
    except OSError:
        return False


def _get_rect(hwnd) -> Optional[_RECT]:
    if os.name != "nt" or not hwnd:
        return None
    try:
        r = _RECT()
        if not ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(int(hwnd)), ctypes.byref(r)):
            return None
        return r
    except Exception:
        return None


def apply_geometry(hwnd, owner: Optional[str] = "main"):
    """把指定 owner 保存的几何应用到 mpv 窗口。"""
    if not memory_enabled() or os.name != "nt" or not hwnd:
        return False
    g = load_geometry(owner) or DEFAULT_GEOMETRY
    try:
        x, y, w, h = g["x"], g["y"], g["w"], g["h"]
        u = ctypes.windll.user32
        vx = u.GetSystemMetrics(_SM_XVIRTUALSCREEN)
        vy = u.GetSystemMetrics(_SM_YVIRTUALSCREEN)
        vw = u.GetSystemMetrics(_SM_CXVIRTUALSCREEN)
        vh = u.GetSystemMetrics(_SM_CYVIRTUALSCREEN)
        if vw > 0 and vh > 0:
            x = max(vx, min(x, vx + vw - w))
            y = max(vy, min(y, vy + vh - h))
        u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_uint]
        u.SetWindowPos(ctypes.c_void_p(int(hwnd)), None, int(x), int(y),
                       int(w), int(h), _SWP_NOZORDER | _SWP_NOACTIVATE)
        return True
    except Exception:
        return False


def capture_geometry(hwnd, is_fullscreen: bool = False, owner: Optional[str] = "main") -> bool:
    """保存指定 owner 的普通窗口外框几何；最大化/最小化/全屏不覆盖。"""
    if not memory_enabled() or os.name != "nt" or not hwnd or is_fullscreen:
        return False
    try:
        u = ctypes.windll.user32
        if u.IsIconic(ctypes.c_void_p(int(hwnd))) or u.IsZoomed(ctypes.c_void_p(int(hwnd))):
            return False
        r = _get_rect(hwnd)
        if r is None:
            return False
        w, h = int(r.right - r.left), int(r.bottom - r.top)
        if w < 200 or h < 150:
            return False
        return _save_geometry({"x": int(r.left), "y": int(r.top), "w": w, "h": h},
                              owner)
    except Exception:
        return False
