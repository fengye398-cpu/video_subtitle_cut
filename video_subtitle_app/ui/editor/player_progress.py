# -*- coding: utf-8 -*-
"""Compact player progress strip below the embedded video.

The values come from mpv's ``time-pos`` and ``duration`` properties, the same
numbers used by the built-in OSC.  It is intentionally a custom, low-contrast
canvas instead of a default ttk.Scale so it blends into the dark video area.
"""
from __future__ import annotations

import time
import tkinter as tk
import tkinter.font as tkfont

try:
    from ui.dpi import scale_px as _dpi_px
except Exception:
    def _dpi_px(value):
        return int(round(value))


PLAYER_BACKDROP = "#243240"
BG = PLAYER_BACKDROP
DIVIDER = "#2c3b49"
TRACK = "#3a4c5c"
FILL = "#5d7f97"
THUMB = "#9eb3c4"
TEXT = "#9eafbd"
TEXT_ACTIVE = "#c0ceda"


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


class PlayerProgressBar(tk.Frame):
    """Slim progress + timecode strip; click/drag seeks the player."""

    def __init__(self, master, on_seek=None):
        super().__init__(master, bg=BG, bd=0, highlightthickness=0)
        self.on_seek = on_seek
        self._position = 0.0
        self._duration = 0.0
        self._current_text = "00:00"
        self._remaining_text = "--:--"
        self._total_text = "--:--"
        self._track_left = 0.0
        self._track_right = 0.0
        self._dragging = False
        self._last_emit = 0.0
        self._pad = _dpi_px(10)
        self._gap = _dpi_px(10)
        self._font = tkfont.Font(family="Consolas", size=8)
        self.canvas = tk.Canvas(
            self, height=_dpi_px(19), bg=BG, bd=0, highlightthickness=0,
            cursor="hand2", takefocus=0)
        self.canvas.pack(fill=tk.X)
        self.canvas.bind("<Configure>", self._redraw)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self._redraw()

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

    def _on_press(self, event):
        # Only the track is seekable; the timecode labels keep normal clicks.
        margin = _dpi_px(3)
        if not (self._track_left - margin <= event.x <= self._track_right + margin):
            return
        target = self.time_from_x(event.x)
        if target is None:
            return
        self._dragging = True
        self._emit_seek(target, force=True)

    def _on_drag(self, event):
        if not self._dragging:
            return
        self._emit_seek(self.time_from_x(event.x), force=False)

    def _on_release(self, event):
        if not self._dragging:
            return
        self._dragging = False
        self._emit_seek(self.time_from_x(event.x), force=True)

    def _emit_seek(self, target, force=False):
        if target is None:
            return
        now = time.monotonic()
        if not force and now - self._last_emit < 0.08:
            return
        self._last_emit = now
        self._position = max(0.0, min(self._duration, float(target)))
        self._redraw()
        if self.on_seek is not None:
            try:
                self.on_seek(self._position)
            except Exception:
                pass

    def _redraw(self, _event=None):
        canvas = self.canvas
        width = max(1, canvas.winfo_width())
        height = max(1, canvas.winfo_height())
        canvas.delete("all")
        canvas.create_line(0, 0, width, 0, fill=DIVIDER)
        with_hours = self._duration >= 3600.0 or self._position >= 3600.0
        self._current_text = _clock_text(self._position, with_hours)
        if self._duration > 0:
            self._total_text = _clock_text(self._duration, with_hours)
            remaining = max(0.0, self._duration - self._position)
            self._remaining_text = _clock_text(remaining, with_hours)
        else:
            self._total_text = "--:--"
            self._remaining_text = "--:--"
        color = TEXT_ACTIVE if self._dragging else TEXT
        cy = height / 2.0
        time_group = f"{self._current_text} / {self._remaining_text}"
        canvas.create_text(
            width - self._pad, cy, text=time_group, anchor="e",
            fill=color, font=self._font)
        group_w = self._font.measure(time_group)
        self._track_left = self._pad
        self._track_right = width - self._pad - group_w - self._gap
        if self._track_right - self._track_left < _dpi_px(18):
            self._track_left = self._track_right = 0.0
            return
        line_w = max(2, _dpi_px(2))
        canvas.create_line(
            self._track_left, cy, self._track_right, cy,
            fill=TRACK, width=max(3, line_w + 1), capstyle="round")
        ratio = (self._position / self._duration
                 if self._duration > 0 else 0.0)
        ratio = max(0.0, min(1.0, ratio))
        fill_x = self._track_left + (self._track_right - self._track_left) * ratio
        if ratio > 0:
            canvas.create_line(
                self._track_left, cy, fill_x, cy,
                fill=FILL, width=line_w, capstyle="round")
        radius = max(2, _dpi_px(3))
        canvas.create_oval(
            fill_x - radius, cy - radius, fill_x + radius, cy + radius,
            fill=THUMB, outline=BG)
