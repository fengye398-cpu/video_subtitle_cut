# -*- coding: utf-8 -*-
"""字体分发、检测与当前用户安装。"""
from __future__ import annotations

import ctypes
import os
import shutil
import sys
from pathlib import Path

HEAVY_FILE = 'SourceHanSansCN-Heavy.otf'
MEDIUM_FILE = 'SourceHanSansCN-Medium.otf'
LIBERATION_FILE = 'LiberationSans-Bold.ttf'
HEAVY_NAMES = ('思源黑体 CN Heavy', 'Source Han Sans CN Heavy')
LIBERATION_NAMES = ('Liberation Sans Bold', 'LiberationSans-Bold')
LOCAL_FONT_VALUE = '思源黑体 CN Heavy (OpenType)'
LOCAL_LIBERATION_VALUE = 'Liberation Sans Bold (TrueType)'


def _base_dirs():
    dirs = []
    try:
        dirs.append(Path(sys.executable).resolve().parent)
    except Exception:
        pass
    try:
        dirs.append(Path(__file__).resolve().parents[1])
    except Exception:
        pass
    try:
        dirs.append(Path(__file__).resolve().parents[2])
    except Exception:
        pass
    return dirs


def font_dir():
    # 优先统一放在 tools/JP_ANNOTATOR/字体，避免安装根目录出现显眼的“字体”文件夹。
    for base in _base_dirs():
        for rel in (Path('tools') / 'JP_ANNOTATOR' / '字体',
                    Path('jp_annotator') / '字体', Path('字体')):
            path = base / rel
            if path.is_dir():
                return path
    return None


def _bundled(name):
    folder = font_dir()
    if not folder:
        return None
    path = folder / name
    return path if path.is_file() else None


def bundled_heavy():
    return _bundled(HEAVY_FILE)


def bundled_liberation():
    return _bundled(LIBERATION_FILE)


def open_font_dir():
    folder = font_dir()
    if not folder:
        return False
    try:
        os.startfile(str(folder))  # noqa: S606
        return True
    except Exception:
        return False


def _registry_names():
    names = set()
    if os.name != 'nt':
        return names
    try:
        import winreg
    except Exception:
        return names
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            key = winreg.OpenKey(
                hive, r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts')
            i = 0
            while True:
                try:
                    name, value, _kind = winreg.EnumValue(key, i)
                except OSError:
                    break
                names.add(str(name).lower())
                names.add(str(value).lower())
                i += 1
            winreg.CloseKey(key)
        except OSError:
            continue
    return names


def heavy_installed():
    if os.name != 'nt':
        return True
    names = _registry_names()
    return any(alias.lower() in name for alias in HEAVY_NAMES for name in names)


def liberation_installed():
    if os.name != 'nt':
        return True
    names = _registry_names()
    return any(alias.lower() in name for alias in LIBERATION_NAMES for name in names)


def _install_font_file(src, target_name, reg_name):
    target_dir = Path(os.environ.get('LOCALAPPDATA', '')) / 'Microsoft' / 'Windows' / 'Fonts'
    target = target_dir / target_name
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        if not target.is_file():
            shutil.copy2(src, target)
        import winreg
        key = winreg.CreateKey(
            winreg.HKEY_CURRENT_USER,
            r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts')
        winreg.SetValueEx(key, reg_name, 0, winreg.REG_SZ, str(target))
        winreg.CloseKey(key)
        try:
            gdi32 = ctypes.windll.gdi32
            gdi32.AddFontResourceExW(str(target), 0, 0)
            user32 = ctypes.windll.user32
            user32.SendMessageTimeoutW(
                0xFFFF, 0x001D, 0, 0, 0x0002, 1000,
                ctypes.byref(ctypes.c_ulong()))
        except Exception:
            pass
        return True, str(target)
    except Exception as exc:
        return False, str(exc)


def install_heavy():
    """安装思源 Heavy 到当前用户；返回 (ok, message)。"""
    if os.name != 'nt':
        return False, '当前系统不支持自动安装字体'
    src = bundled_heavy()
    if not src:
        return False, '字体文件中找不到 SourceHanSansCN-Heavy.otf，请重新安装程序'
    ok, msg = _install_font_file(src, HEAVY_FILE, LOCAL_FONT_VALUE)
    if ok:
        return True, f'已安装：{msg}\n\n如播放器仍显示旧字体，请重启编辑器和播放器。'
    return False, f'字体安装失败：{msg}'


def install_liberation():
    """安装 Liberation Sans（英文音标压制建议）。
    返回 (ok, message)。
    """
    if os.name != 'nt':
        return False, '当前系统不支持自动安装字体'
    src = bundled_liberation()
    if not src:
        return False, '字体文件中找不到 LiberationSans-Bold.ttf，请重新安装程序'
    ok, msg = _install_font_file(src, LIBERATION_FILE, LOCAL_LIBERATION_VALUE)
    if ok:
        return True, f'已安装：{msg}\n\n英文音标压制建议使用该字体。'
    return False, f'字体安装失败：{msg}'


def install_default_fonts():
    """安装默认 Heavy 和可选 Liberation；返回 (ok, message)。"""
    ok1, msg1 = install_heavy()
    ok2, msg2 = install_liberation()
    if ok1 and ok2:
        return True, msg1 + '\n\n' + msg2
    if ok1:
        return True, msg1 + '\n\nLiberation Sans：' + msg2
    return False, msg1 + '\n\nLiberation Sans：' + msg2
