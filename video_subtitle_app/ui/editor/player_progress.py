# -*- coding: utf-8 -*-
"""Compact player progress strip floating over the bottom of the video.

The values come from mpv's ``time-pos`` and ``duration`` properties, the same
numbers used by the built-in OSC.  It is a custom canvas strip: a slim rounded
track (blue played part, grey rest) with a white-ring/blue-core thumb, and a
floating dark timecode bubble above the cursor while hovering or dragging.

The canvas sits on top of the video picture and uses a Windows color-key
layered child window so its background is transparent: only the track, thumb
and time text are visible, with the video showing through everywhere else.
"""
from __future__ import annotations

import ctypes
import os
import time
from types import SimpleNamespace
import tkinter as tk
import tkinter.font as tkfont

try:
    from PIL import Image, ImageDraw, ImageFont, ImageTk
except Exception:                                    # pragma: no cover
    Image = ImageDraw = ImageFont = ImageTk = None

try:
    from ui.dpi import scale_px as _dpi_px
except Exception:
    def _dpi_px(value):
        return int(round(value))


# 隐藏播放器时 video_wrap 的底色（纯色背景模式）仍沿用这个值。
PLAYER_BACKDROP = "#243240"
# 进度条叠在视频画面底部：BG 同时作为透明色键（纯黑不参与绘制），画布其余
# 区域完全透明，只显示滚条、滑块和时间文字，不再有长方形底色块。
BG = "#000000"
TRACK = "#5b6673"
FILL = "#2150d3"
FILL_ACTIVE = "#3f70f2"
THUMB = "#ffffff"
THUMB_CORE = "#2150d3"
TEXT = "#e6eef8"
TEXT_ACTIVE = "#ffffff"
# 旧版近黑描边色；时间文字已改为无描边，仅保留常量兼容旧引用。
TEXT_OUTLINE = "#070a0f"
BUBBLE_BG = "#1e232a"
BUBBLE_FG = "#f5f8fd"
STRIP_HEIGHT = 24
BUBBLE_TIP = 4
# 右下时间用 Pillow 按目标字号直接渲染 Consolas Bold，文字层二值化成纯色
# 硬边像素（不加描边）：没有灰边也不叠黑边，小字号在浅色画面上也清晰锐利；
# Pillow 或 Consolas 不可用时回退 Tk 粗体文字。
_MONO_FONT_PATH = None


def _mono_font_path():
    """Consolas Bold 字体文件路径（找不到返回 None）。"""
    global _MONO_FONT_PATH
    if _MONO_FONT_PATH is not None:
        return _MONO_FONT_PATH or None
    windir = os.environ.get("WINDIR") or r"C:\Windows"
    for name in ("consolab.ttf", "consola.ttf"):
        path = os.path.join(windir, "Fonts", name)
        if os.path.isfile(path):
            _MONO_FONT_PATH = path
            return path
    _MONO_FONT_PATH = ""
    return None


def _clock_text(seconds: float, with_hours: bool) -> str:
    try:
        total = max(0, int(float(seconds)))
    except (TypeError, ValueError):
        total = 0
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if with_hours or hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


class _TimeBubble:
    """悬浮时间码浮窗：独立置顶小窗，不占用进度条高度，也不留底色块。"""

    def __init__(self, master):
        self._font = tkfont.Font(family="Consolas", size=9, weight="bold")
        self._win = tk.Toplevel(master)
        self._win.withdraw()
        self._win.overrideredirect(True)
        # Windows 透明色键：只让气泡矩形和下指尖角可见，四周透出底下的画面。
        self._key = "#ff00fe"
        try:
            self._win.attributes("-transparentcolor", self._key)
        except tk.TclError:
            self._key = BUBBLE_BG
        try:
            self._win.attributes("-topmost", True)
        except tk.TclError:
            pass
        self._win.configure(bg=self._key)
        self._canvas = tk.Canvas(
            self._win, bg=self._key, bd=0, highlightthickness=0, takefocus=0)
        self._canvas.pack(fill=tk.BOTH, expand=True)
        self._visible = False

    @property
    def visible(self) -> bool:
        return self._visible

    def show(self, text, anchor_x, bottom_y):
        """anchor_x: 指针屏幕 x；bottom_y: 气泡尖角底部要贴住的屏幕 y。"""
        pad_x = _dpi_px(8)
        tip = _dpi_px(BUBBLE_TIP)
        bw = self._font.measure(text) + pad_x * 2
        bh = self._font.metrics("linespace") + _dpi_px(6)
        total_h = bh + tip
        margin = _dpi_px(4)
        sw = self._win.winfo_screenwidth()
        win_x = int(round(anchor_x - bw / 2.0))
        win_x = max(margin, min(max(margin, sw - margin - bw), win_x))
        win_y = int(round(bottom_y - total_h))
        if win_y < margin:
            win_y = margin
        tip_x = max(_dpi_px(6), min(bw - _dpi_px(6), anchor_x - win_x))
        c = self._canvas
        c.configure(width=bw, height=total_h)
        c.delete("all")
        c.create_rectangle(0, 0, bw, bh, fill=BUBBLE_BG, outline="")
        c.create_polygon(
            tip_x - tip, bh - 0.5, tip_x + tip, bh - 0.5,
            tip_x, bh + tip, fill=BUBBLE_BG, outline="")
        c.create_text(
            bw / 2.0, bh / 2.0, text=text, fill=BUBBLE_FG,
            font=self._font, anchor="center")
        self._win.geometry(f"{bw}x{total_h}+{win_x}+{win_y}")
        if not self._visible:
            self._win.deiconify()
            self._visible = True
        self._win.lift()

    def hide(self):
        if self._visible:
            try:
                self._win.withdraw()
            except tk.TclError:
                pass
            self._visible = False

    def destroy(self):
        self._visible = False
        try:
            self._win.destroy()
        except tk.TclError:
            pass


class PlayerProgressBar(tk.Canvas):
    """Slim progress + timecode strip; click/drag seeks the player."""

    def __init__(self, master, on_seek=None):
        super().__init__(
            master, bg=BG, bd=0, highlightthickness=0,
            height=_dpi_px(STRIP_HEIGHT), cursor="hand2", takefocus=0)
        self.canvas = self
        self.on_seek = on_seek
        self._position = 0.0
        self._duration = 0.0
        self._current_text = "00:00"
        self._remaining_text = "--:--"
        self._total_text = "--:--"
        self._track_left = 0.0
        self._track_right = 0.0
        self._dragging = False
        self._hover_x = None
        self._last_emit = 0.0
        self._last_target = None
        self._pad = _dpi_px(10)
        self._gap = _dpi_px(10)
        self._font = tkfont.Font(family="Consolas", size=12, weight="bold")
        self._bubble = _TimeBubble(self)
        # 默认收起（整窗色键透明）：鼠标靠近视频底部热区时由宿主调用 reveal()
        # 才画出滚条和时间文字，平时只看到干净的视频画面。
        self._revealed = False
        self._text_cache = {}
        # 宿主回调：鼠标在条带/滚条上活动（重置隐藏计时）、离开条带（开始计时）。
        self.on_activity = None
        self.on_leave_strip = None
        self._apply_transparency()
        self.bind("<Configure>", self._redraw)
        self.bind("<Map>", self._on_map, add="+")
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._redraw()

    def _on_map(self, _event=None):
        # 重新映射后确保色键透明还在（某些窗口管理器/主题切换会重设样式）。
        self._apply_transparency()

    def _apply_transparency(self):
        """Windows 色键透明：BG 像素透出下方视频画面，只保留滚条与文字。"""
        if os.name != "nt":
            return
        try:
            hwnd = int(self.winfo_id())
            u = ctypes.windll.user32
            gwl_exstyle = -20
            ws_ex_layered = 0x80000
            lwa_colorkey = 1
            u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
            u.GetWindowLongW.restype = ctypes.c_long
            u.SetWindowLongW.argtypes = [
                ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            u.SetWindowLongW.restype = ctypes.c_long
            u.SetLayeredWindowAttributes.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint8, ctypes.c_uint32]
            u.SetLayeredWindowAttributes.restype = ctypes.c_int
            ex = u.GetWindowLongW(hwnd, gwl_exstyle)
            if not (ex & ws_ex_layered):
                u.SetWindowLongW(hwnd, gwl_exstyle, ex | ws_ex_layered)
            # COLORREF: 0x00bbggrr，BG = #000000。
            u.SetLayeredWindowAttributes(hwnd, 0x00000000, 0, lwa_colorkey)
        except Exception:
            pass

    def _on_destroy(self, event):
        if event.widget is self:
            self._bubble.destroy()

    def clear_hover(self):
        """立即收起进度条与悬浮时间码（播放器被隐藏/换源时调用）。"""
        self.hide_now()

    @property
    def revealed(self) -> bool:
        return self._revealed

    def _note_activity(self):
        cb = self.on_activity
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def reveal(self):
        """显示滚条与时间文字（鼠标靠近视频底部热区时由宿主调用）。"""
        if not self._revealed:
            self._revealed = True
            self._redraw()
        return self._revealed

    def hide_now(self):
        """收起：清空画布让整窗色键透明，平时只显示视频画面。"""
        if self._dragging:
            return
        self._hover_x = None
        self._bubble.hide()
        if self._revealed:
            self._revealed = False
            self._redraw()

    # 视频画面覆盖层：透明区域不接收鼠标，由宿主 video_frame 把条带内的
    # 指针事件换算后转发到这几个入口，保持和以前整条可点击/拖动一致。
    def pointer_motion(self, x):
        self._on_motion(SimpleNamespace(x=int(x)))

    def pointer_press(self, x):
        self._on_press(SimpleNamespace(x=int(x)))

    def pointer_drag(self, x):
        self._on_drag(SimpleNamespace(x=int(x)))

    def pointer_release(self, x):
        self._on_release(SimpleNamespace(x=int(x)))

    def pointer_leave(self):
        self._on_leave()

    @property
    def duration(self) -> float:
        return self._duration

    @property
    def position(self) -> float:
        return self._position

    def set_state(self, position, duration=None):
        """Update the displayed position (seconds) and optionally duration."""
        old_position = self._position
        old_duration = self._duration
        try:
            new_position = max(0.0, float(position))
        except (TypeError, ValueError):
            new_position = 0.0
        new_duration = old_duration
        if duration is not None:
            try:
                new_duration = max(0.0, float(duration))
            except (TypeError, ValueError):
                new_duration = 0.0
        if new_duration > 0:
            new_position = min(new_position, new_duration)
        if (abs(new_position - old_position) < 0.0005
                and abs(new_duration - old_duration) < 0.0005):
            return
        self._position = new_position
        self._duration = new_duration
        self._redraw()

    def time_from_x(self, x):
        """Map a canvas x coordinate to a playback time, or None."""
        if self._duration <= 0 or self._track_right <= self._track_left:
            return None
        ratio = (float(x) - self._track_left) / (self._track_right - self._track_left)
        ratio = max(0.0, min(1.0, ratio))
        return ratio * self._duration

    def _hover_target_x(self, x):
        """鼠标在轨道附近时返回夹紧后的 x，否则 None（不显示悬浮时间码）。"""
        if self._duration <= 0 or self._track_right <= self._track_left:
            return None
        margin = _dpi_px(3)
        if not (self._track_left - margin <= x <= self._track_right + margin):
            return None
        return max(self._track_left, min(self._track_right, float(x)))

    def _on_motion(self, event):
        x = self._hover_target_x(event.x)
        if x is not None:
            self._note_activity()
        if x != self._hover_x:
            self._hover_x = x
            self._redraw()

    def _on_leave(self, event=None):
        if self._dragging:
            return
        # 指针从可见像素移到同一进度条条带的透明区时，事件会交给宿主
        # video_frame 继续转发；此时不算真正离开，避免气泡来回闪烁。
        if event is not None:
            try:
                xr = int(getattr(event, 'x_root', -1))
                yr = int(getattr(event, 'y_root', -1))
                bx, by = int(self.winfo_rootx()), int(self.winfo_rooty())
                bw, bh = int(self.winfo_width()), int(self.winfo_height())
                if bx <= xr < bx + bw and by <= yr < by + bh:
                    return
            except (AttributeError, TypeError, ValueError, tk.TclError):
                pass
        if self._hover_x is not None:
            self._hover_x = None
            self._redraw()
        cb = self.on_leave_strip
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _on_press(self, event):
        # Only the track is seekable; the timecode labels keep normal clicks.
        target_x = self._hover_target_x(event.x)
        if target_x is None:
            return
        target = self.time_from_x(event.x)
        if target is None:
            return
        self._note_activity()
        self._dragging = True
        self._hover_x = target_x
        self._emit_seek(target, force=True)

    def _on_drag(self, event):
        if not self._dragging:
            return
        target = self.time_from_x(event.x)
        if target is None:
            return
        self._note_activity()
        hover_x = max(self._track_left, min(self._track_right, float(event.x)))
        changed_hover = hover_x != self._hover_x
        self._hover_x = hover_x
        if changed_hover:
            self._redraw()
        # 同一个位置不重复 seek（拖动很慢时鼠标没移出像素也会触发 Motion）
        if self._last_target is not None and abs(target - self._last_target) <= 0.005:
            return
        self._emit_seek(target, force=False)

    def _on_release(self, event):
        if not self._dragging:
            return
        self._dragging = False
        self._hover_x = self._hover_target_x(event.x)
        target = self.time_from_x(event.x)
        if target is None:
            self._redraw()
            return
        # 单击时按下已经 exact seek 到目标位置；松开再对同一位置 seek 一次，
        # mpv 会从目标点重新解码，把这两次 seek 之间已经播出的几帧再放一遍
        # （表现为首次播放时短暂重复几帧）。同一目标就跳过松开的收尾 seek。
        if self._last_target is not None and abs(target - self._last_target) <= 0.005:
            self._redraw()
            return
        self._emit_seek(target, force=True)

    def _emit_seek(self, target, force=False):
        if target is None:
            return
        now = time.monotonic()
        if not force and now - self._last_emit < 0.08:
            return
        self._last_emit = now
        self._position = max(0.0, min(self._duration, float(target)))
        self._last_target = self._position
        self._redraw()
        if self.on_seek is not None:
            try:
                self.on_seek(self._position)
            except Exception:
                pass

    def _time_text_photo(self, text, fill):
        """Pillow 渲染无描边纯色硬边时间文字并缓存。

        只对文字层按阈值二值化，像素只有全透明和纯色两种，没有半透明灰边，
        也不叠加黑色描边；放大后的 Consolas Bold 在浅色画面上依然清晰锐利。
        Pillow 或 Consolas 字体不可用时返回 None，由调用方回退 Tk 文字。
        """
        if Image is None or ImageDraw is None or ImageFont is None or ImageTk is None:
            return None
        path = _mono_font_path()
        if not path:
            return None
        size_px = max(12, int(round(_dpi_px(14))))
        key = (text, fill, size_px)
        cached = self._text_cache.get(key)
        if cached is not None:
            return cached
        try:
            font = ImageFont.truetype(path, size_px)
            probe = Image.new("L", (8, 8))
            bbox = ImageDraw.Draw(probe).textbbox((0, 0), text, font=font)
            pad = 2
            w = bbox[2] - bbox[0] + pad * 2
            h = bbox[3] - bbox[1] + pad * 2
            origin = (pad - bbox[0], pad - bbox[1])
            img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            text_mask = Image.new("L", (w, h), 0)
            ImageDraw.Draw(text_mask).text(
                origin, text, font=font, fill=255)
            text_mask = text_mask.point(lambda v: 255 if v >= 96 else 0)
            img.paste(Image.new("RGBA", (w, h), fill), (0, 0), text_mask)
            photo = ImageTk.PhotoImage(img)
        except Exception:
            return None
        if len(self._text_cache) >= 64:
            self._text_cache.clear()
        self._text_cache[key] = photo
        return photo

    def _draw_time_text(self, canvas, x, y, text, fill):
        """回退方案：直接绘制无描边粗体时间文字。"""
        canvas.create_text(
            x, y, text=text, anchor="e", fill=fill, font=self._font)

    def _redraw(self, _event=None):
        canvas = self.canvas
        width = max(1, canvas.winfo_width())
        height = max(1, canvas.winfo_height())
        with_hours = self._duration >= 3600.0 or self._position >= 3600.0
        self._current_text = _clock_text(self._position, with_hours)
        if self._duration > 0:
            self._total_text = _clock_text(self._duration, with_hours)
            remaining = max(0.0, self._duration - self._position)
            self._remaining_text = _clock_text(remaining, with_hours)
        else:
            self._total_text = "--:--"
            self._remaining_text = "--:--"
        if not self._revealed:
            # 收起状态：清空画布（整窗色键透明），只露出视频画面。
            if canvas.find_all():
                canvas.delete("all")
            self._hover_x = None
            self._track_left = self._track_right = 0.0
            self._update_time_bubble()
            return
        canvas.delete("all")
        active = self._dragging or self._hover_x is not None
        color = TEXT_ACTIVE if active else TEXT
        cy = height / 2.0
        time_group = f"{self._current_text} / {self._remaining_text}"
        photo = self._time_text_photo(time_group, color)
        if photo is not None:
            canvas.create_image(width - self._pad, cy, image=photo, anchor="e")
            group_w = photo.width()
        else:
            self._draw_time_text(
                canvas, width - self._pad, cy, time_group, color)
            group_w = self._font.measure(time_group)
        self._track_left = self._pad
        self._track_right = width - self._pad - group_w - self._gap
        if self._track_right - self._track_left < _dpi_px(18):
            self._track_left = self._track_right = 0.0
            self._update_time_bubble()
            return
        line_w = max(3, _dpi_px(5))
        canvas.create_line(
            self._track_left, cy, self._track_right, cy,
            fill=TRACK, width=line_w, capstyle="round")
        ratio = (self._position / self._duration
                 if self._duration > 0 else 0.0)
        ratio = max(0.0, min(1.0, ratio))
        fill_x = self._track_left + (self._track_right - self._track_left) * ratio
        if ratio > 0:
            canvas.create_line(
                self._track_left, cy, fill_x, cy,
                fill=FILL_ACTIVE if self._dragging else FILL,
                width=line_w, capstyle="round")
        # 白圈蓝心滑块：静止半径 6.5，悬停/拖动时略放大。
        radius = _dpi_px(7.5 if active else 6.5)
        canvas.create_oval(
            fill_x - radius, cy - radius, fill_x + radius, cy + radius,
            fill=THUMB, outline="")
        core = radius * 0.55
        canvas.create_oval(
            fill_x - core, cy - core, fill_x + core, cy + core,
            fill=THUMB_CORE, outline="")
        self._update_time_bubble()

    def _update_time_bubble(self):
        """悬停/拖动时在轨道上方弹出独立时间码气泡（不占进度条高度）。"""
        bubble = getattr(self, "_bubble", None)
        if bubble is None:
            return
        if (self._hover_x is None or self._duration <= 0
                or self._track_right <= self._track_left):
            bubble.hide()
            return
        try:
            viewable = bool(self.canvas.winfo_viewable())
        except tk.TclError:
            viewable = False
        if not viewable:
            bubble.hide()
            return
        x = max(self._track_left, min(self._track_right, float(self._hover_x)))
        t = self.time_from_x(x)
        if t is None:
            bubble.hide()
            return
        hours = self._duration >= 3600.0 or self._position >= 3600.0 or t >= 3600.0
        text = _clock_text(t, hours)
        try:
            root_x = self.canvas.winfo_rootx()
            root_y = self.canvas.winfo_rooty()
        except tk.TclError:
            bubble.hide()
            return
        anchor = root_x + int(round(x))
        bubble.show(text, anchor, root_y - _dpi_px(2))
