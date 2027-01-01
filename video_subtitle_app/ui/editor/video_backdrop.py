# -*- coding: utf-8 -*-
"""按 P 隐藏播放器时，视频区域显示的背景。

三种模式：
- color：纯色
- builtin：assets/wallpapers 里的内置壁纸
- custom：用户自选的本地图片

图片按“铺满裁切（cover）”绘制；窗口缩放做防抖和缓存，避免拖动窗口时卡顿。
图片缺失或损坏时自动回退纯色，不影响播放和 P 切换。
"""
from __future__ import annotations

import sys
from pathlib import Path
import tkinter as tk

try:
    from PIL import Image, ImageOps, ImageTk
    _PIL_OK = True
except Exception:
    Image = None
    ImageOps = None
    ImageTk = None
    _PIL_OK = False

if _PIL_OK:
    try:
        _LANCZOS = Image.Resampling.LANCZOS
    except Exception:
        _LANCZOS = Image.LANCZOS
else:
    _LANCZOS = None

DEFAULT_BACKDROP_COLOR = '#243240'
# 无配置时首次使用内置壁纸（BUILTIN_WALLPAPERS 第 1 张：01 列车窗景）。
DEFAULT_BACKDROP_MODE = 'builtin'
MODES = ('color', 'builtin', 'custom')

# (id, 显示名, 文件名)
BUILTIN_WALLPAPERS = (
    ('01', '宫崎骏的夏天 · 列车窗景', '01.jpg'),
    ('02', '宫崎骏的夏天 · 石桥溪水', '02.jpg'),
    ('03', '哆啦A梦 · 彩虹草坪', '03.jpg'),
    ('04', '山湖暮色', '04.jpg'),
    ('05', '静候长风', '05.jpg'),
)
_BUILTIN_MAP = {wid: (label, fname) for wid, label, fname in BUILTIN_WALLPAPERS}


def normalize_color(value, default=DEFAULT_BACKDROP_COLOR):
    c = str(value or '').strip()
    if not c.startswith('#'):
        c = '#' + c.lstrip('0x').lstrip('#')
    if len(c) == 7 and all(ch in '0123456789abcdefABCDEF' for ch in c[1:]):
        return c.lower()
    return default


def normalize_mode(value):
    mode = str(value or '').strip().lower()
    return mode if mode in MODES else DEFAULT_BACKDROP_MODE


def normalize_builtin(value):
    v = str(value or '').strip()
    if v in _BUILTIN_MAP:
        return v
    for wid, label, fname in BUILTIN_WALLPAPERS:
        if v in (label, fname):
            return wid
    return BUILTIN_WALLPAPERS[0][0]


def builtin_label(wid):
    wid = normalize_builtin(wid)
    return _BUILTIN_MAP[wid][0]


def builtin_choices():
    return [(wid, label) for wid, label, _fname in BUILTIN_WALLPAPERS]


def wallpapers_dir() -> Path:
    """内置壁纸目录：兼容源码运行与 PyInstaller 打包后的 _internal/assets。"""
    candidates = []
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        candidates.append(Path(meipass) / 'assets' / 'wallpapers')
    if getattr(sys, 'frozen', False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / 'assets' / 'wallpapers')
        candidates.append(exe_dir / '_internal' / 'assets' / 'wallpapers')
    candidates.append(Path(__file__).resolve().parents[2] / 'assets' / 'wallpapers')
    for path in candidates:
        if path.is_dir():
            return path
    return candidates[-1]


def builtin_wallpaper_path(wid):
    wid = normalize_builtin(wid)
    path = wallpapers_dir() / _BUILTIN_MAP[wid][1]
    return path if path.is_file() else None


def image_ok(path):
    """设置页选择图片时先校验一次，避免保存一个打不开的路径。"""
    if not _PIL_OK:
        return False, '缺少 Pillow 图片组件'
    p = Path(str(path or '').strip())
    if not p.is_file():
        return False, '图片文件不存在'
    try:
        with Image.open(p) as im:
            im.verify()
        return True, ''
    except Exception as exc:
        return False, f'图片无法读取：{exc}'


class VideoBackdrop(tk.Canvas):
    """放在 video_wrap 最底层的背景画布；video_stage 隐藏时露出。"""

    RESIZE_DEBOUNCE_MS = 110
    MAX_SOURCE_SIDE = 2560

    def __init__(self, master, on_error=None, max_height=None, **kw):
        super().__init__(
            master, bg=DEFAULT_BACKDROP_COLOR, highlightthickness=0, bd=0,
            takefocus=0, **kw)
        self._on_error = on_error
        self._max_height = max_height
        self._mode = DEFAULT_BACKDROP_MODE
        self._color = DEFAULT_BACKDROP_COLOR
        self._builtin = BUILTIN_WALLPAPERS[0][0]
        self._custom = ''
        self._photo = None
        self._src_key = None
        self._src_img = None
        self._photo_key = None
        self._resize_after = None
        self._error_key = None
        self.bind('<Configure>', self._on_configure, add='+')
        self.bind('<Destroy>', self._on_destroy, add='+')

    # ---- 配置 ----
    def apply(self, mode=None, color=None, builtin=None, custom=None, redraw=True):
        mode = normalize_mode(self._mode if mode is None else mode)
        color = normalize_color(self._color if color is None else color)
        builtin = normalize_builtin(self._builtin if builtin is None else builtin)
        custom = str(self._custom if custom is None else custom or '').strip()
        changed = (mode, color, builtin, custom) != (
            self._mode, self._color, self._builtin, self._custom)
        if changed:
            self._mode, self._color, self._builtin, self._custom = (
                mode, color, builtin, custom)
            self._photo_key = None
            self._error_key = None
        self._apply_bg()
        if redraw:
            self.refresh()

    def refresh(self):
        """强制按当前配置重画（P 隐藏后、设置变更后调用）。"""
        self._cancel_resize()
        self._apply_bg()
        # 画布未映射/刚 place 时尺寸可能还没算好，先把原图解码缓存好，
        # 避免首次按 P 时先闪一下纯色、过一会才出现壁纸。
        if self._mode != 'color':
            self._ensure_source()
        self._redraw()

    def _apply_bg(self):
        try:
            self.configure(bg=self._color)
        except tk.TclError:
            pass

    # ---- 事件 ----
    def _on_configure(self, _event=None):
        self._cancel_resize()
        try:
            self._resize_after = self.after(
                self.RESIZE_DEBOUNCE_MS, self._redraw)
        except tk.TclError:
            self._resize_after = None

    def _on_destroy(self, _event=None):
        self._cancel_resize()
        self._photo = None
        self._src_img = None
        self._src_key = None

    def _cancel_resize(self):
        if self._resize_after is not None:
            try:
                self.after_cancel(self._resize_after)
            except Exception:
                pass
            self._resize_after = None

    # ---- 绘制 ----
    def _resolve_path(self):
        if self._mode == 'builtin':
            return builtin_wallpaper_path(self._builtin)
        if self._mode == 'custom':
            if self._custom:
                p = Path(self._custom)
                if p.is_file():
                    return p
            return None
        return None

    def _fail(self, key, message):
        if self._error_key == key:
            return
        self._error_key = key
        if callable(self._on_error):
            try:
                self._on_error(message)
            except Exception:
                pass

    def _canvas_size(self):
        """返回绘制尺寸；画布刚 place 还没完成布局时用父容器尺寸兜底。"""
        try:
            w, h = self.winfo_width(), self.winfo_height()
        except tk.TclError:
            return 0, 0
        if w <= 1 or h <= 1:
            try:
                mw, mh = self.master.winfo_width(), self.master.winfo_height()
            except (tk.TclError, AttributeError):
                mw = mh = 0
            if mw > 1 and mh > 1:
                return mw, mh
        return w, h

    def _render_size(self, w, h):
        """渲染尺寸：高度取“视频区可能达到的最大高度”，这样隐藏波形图
        导致视频区变高时，画布只需裁剪，不必等重新渲染就能立即铺满。"""
        rh = h
        if callable(self._max_height):
            try:
                mh = int(self._max_height())
            except Exception:
                mh = 0
            if mh > rh:
                rh = mh
        return w, rh

    def _ensure_source(self):
        """解码并缓存原图（与画布尺寸无关），成功返回 src_key。"""
        if self._mode == 'color':
            return None
        path = self._resolve_path()
        if path is None:
            self._fail((self._mode, self._builtin, self._custom),
                       '未找到背景图片，已回退纯色背景')
            return None
        if not _PIL_OK:
            self._fail('pil', '缺少 Pillow，无法显示背景图片，已回退纯色背景')
            return None
        try:
            st = path.stat()
            src_key = (str(path), st.st_mtime_ns, st.st_size)
            if self._src_key != src_key or self._src_img is None:
                with Image.open(path) as im:
                    im = ImageOps.exif_transpose(im).convert('RGB')
                    if max(im.size) > self.MAX_SOURCE_SIDE:
                        im.thumbnail(
                            (self.MAX_SOURCE_SIDE, self.MAX_SOURCE_SIDE),
                            _LANCZOS)
                    self._src_img = im.copy()
                self._src_key = src_key
            return src_key
        except Exception as exc:
            self._src_img = None
            self._src_key = None
            self._fail((str(path), str(exc)),
                       f'背景图片加载失败，已回退纯色背景：{exc}')
            return None

    def _redraw(self):
        self._resize_after = None
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        w, h = self._canvas_size()
        if w <= 1 or h <= 1:
            return
        self.delete('all')
        self._apply_bg()
        if self._mode == 'color':
            self._photo = None
            return
        src_key = self._ensure_source()
        if src_key is None:
            self._photo = None
            self._photo_key = None
            return
        try:
            rw, rh = self._render_size(w, h)
            photo_key = (src_key, rw, rh)
            if self._photo_key != photo_key or self._photo is None:
                img = ImageOps.fit(
                    self._src_img, (rw, rh), method=_LANCZOS,
                    centering=(0.5, 0.5))
                self._photo = ImageTk.PhotoImage(img)
                self._photo_key = photo_key
            self.create_image(0, 0, anchor='nw', image=self._photo)
            self._error_key = None
        except Exception as exc:
            self._photo = None
            self._photo_key = None
            self._fail((str(src_key), str(exc)),
                       f'背景图片加载失败，已回退纯色背景：{exc}')
