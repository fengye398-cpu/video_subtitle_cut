# -*- coding: utf-8 -*-
"""Verify the timeline theme selection: unified dark-green base with a pre-rendered
bright active-block wave slice (switch = image swap only, no pixel work), paper option,
runtime switching and preference persistence."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))

TMP = Path(tempfile.mkdtemp(prefix="sl_theme_prefs_"))
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")

import tkinter as tk  # noqa: E402

from ui.editor import prefs  # noqa: E402
from ui.editor import timeline_view as tv  # noqa: E402
from ui.editor.legacy_editor_window import SubtitleEditorWindow  # noqa: E402


class _Env:
    duration = 10.0
    loaded_buckets = 1
    error = None
    gain_percentile = None

    def peaks(self, a, b, w):
        arr = np.zeros((w, 2), dtype=np.float32)
        arr[:, 1] = 0.5
        arr[:, 0] = -0.5
        return arr


class _FakeTimeline:
    def __init__(self):
        self.refreshed = 0

    def refresh_theme(self):
        self.refreshed += 1


def wait(root, ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        root.update()
        time.sleep(0.02)


def _editor_proxy():
    """Minimal state needed by prefs / theme methods (no Tk window)."""
    obj = object.__new__(SubtitleEditorWindow)
    obj._prefs = prefs.load()
    obj._prefs_saved = dict(obj._prefs)
    obj.timeline = _FakeTimeline()
    return obj


def main():
    # 默认主题：暗绿底 + 暗绿基线波，激活块内单独亮波
    assert tv.DEFAULT_THEME == "aegisub"
    assert tv.THEME_KEYS == ("aegisub", "paper", "molan", "purple_night"), tv.THEME_KEYS
    assert all("aegisub" not in label.lower() for _k, label in tv.THEME_CHOICES), tv.THEME_CHOICES
    assert all(len(label) == 4 for _k, label in tv.THEME_CHOICES), tv.THEME_CHOICES
    assert tv._CURRENT_THEME == "aegisub", tv._CURRENT_THEME
    assert tv.BG == "#000000"
    assert tv.STATE_BG == ("#000000", "#000000", "#0c250c"), tv.STATE_BG
    assert tv.STATE_WAVE == ("#1f7a26", "#1f7a26", "#55c655"), tv.STATE_WAVE
    assert tv.EDGE_OTHER == "#bebebe", tv.EDGE_OTHER
    assert tv.EDGE_START == "#ff3b30" and tv.EDGE_END == "#4d8cff"
    assert tv.PLAYHEAD == "#f2f2f2"
    assert tv.TICK == "#3fbe46"
    assert not hasattr(tv, "ACTIVE_OUTLINE")

    root = tk.Tk()
    root.geometry("920x220+40+40")
    entries = [
        {"start": 1.0, "end": 2.0, "text": "a"},
        {"start": 3.0, "end": 5.0, "text": "b"},
    ]
    tlv = tv.TimelineView(root, entries, on_seek=lambda t: None,
                          on_select=lambda i: None, on_draft=lambda *a: None)
    tlv.pack(fill="both", expand=True)
    root.update()
    wait(root, 120)

    tlv.min_duration = 10.0
    tlv.pps = 100.0
    tlv.view_start = 0.0
    tlv.set_envelope(_Env())
    tlv.set_playhead(3.5)
    tlv._redraw_impl()
    root.update()

    # 画布与滚动条使用纯黑 / 深绿配色
    assert tlv.canvas.cget("bg") == "#000000", tlv.canvas.cget("bg")
    hbar = tlv.hbar
    assert hbar._bg == "#000000", hbar._bg
    assert hbar._thumb_color == "#2f9a36", hbar._thumb_color

    # 激活块：深绿底 overlay，行 2（3~5s），无描边（底色层仍只靠 overlay）
    assert tlv.active == 1, tlv.active
    rid = tlv._active_rect
    assert rid is not None
    assert tlv.canvas.itemcget(rid, "fill") == "#0c250c", tlv.canvas.itemcget(rid, "fill")
    assert float(tlv.canvas.itemcget(rid, "width")) == 0.0, tlv.canvas.itemcget(rid, "width")

    # 亮波切片：整幅重绘时已为两个可见字幕块预生成，底图状态数组仍只有 0/1 两态
    slices = tlv._active_wave_photos
    assert set(slices.keys()) == {0, 1}, slices.keys()
    assert slices[0][1] == 100, slices[0][1]
    assert slices[1][1] == 300, slices[1][1]
    item = tlv._active_wave_item
    assert item is not None
    assert tlv.canvas.itemcget(item, "state") == "normal"
    assert str(tlv.canvas.itemcget(item, "image")) == str(slices[1][0])
    coords = [float(v) for v in tlv.canvas.coords(item)]
    assert coords[0] == 300.0 and coords[1] == float(tv.RULER_H + 2), coords
    wstate_a = np.frombuffer(tlv._wave_photo_key[-1], dtype=np.int8)
    assert wstate_a[150] == 1, wstate_a[150]
    assert wstate_a[350] == 1, wstate_a[350]
    assert wstate_a[50] == 0, wstate_a[50]
    assert int(wstate_a.max()) == 1

    # 播放头换到第 1 句：只移动 overlay、换亮波切片图/位置；不整幅重绘，不重生成任何图片
    calls = {"n": 0}
    orig_request = tlv.request_redraw

    def _count():
        calls["n"] += 1
        return orig_request()

    tlv.request_redraw = _count
    photo_before = tlv._wave_photo
    key_before = tlv._wave_photo_key
    slice_ids_before = {k: id(v[0]) for k, v in slices.items()}
    tlv.set_playhead(1.5)
    root.update()
    assert tlv.active == 0, tlv.active
    assert calls["n"] == 0, calls
    assert tlv._wave_photo is photo_before and tlv._wave_photo_key == key_before
    assert tlv.canvas.itemcget(rid, "fill") == "#0c250c"
    assert tlv.canvas.itemcget(item, "state") == "normal"
    assert str(tlv.canvas.itemcget(item, "image")) == str(slices[0][0])
    coords0 = [float(v) for v in tlv.canvas.coords(item)]
    assert coords0[0] == 100.0, coords0
    assert {k: id(v[0]) for k, v in tlv._active_wave_photos.items()} == slice_ids_before
    wstate_b = np.frombuffer(tlv._wave_photo_key[-1], dtype=np.int8)
    assert wstate_b[150] == 1 and wstate_b[350] == 1 and wstate_b[50] == 0
    assert not hasattr(tlv, "_wave_item")

    # 压力：A/B 来回切 1000 次，只换图/挪位置，零重绘、零新图片生成
    t0 = time.perf_counter()
    for k in range(1000):
        tlv.set_playhead(3.5 if k % 2 == 0 else 1.5)
        if k % 50 == 49:
            root.update()
    elapsed = time.perf_counter() - t0
    root.update()
    assert calls["n"] == 0, calls
    assert {k: id(v[0]) for k, v in tlv._active_wave_photos.items()} == slice_ids_before
    assert tlv._wave_photo is photo_before and tlv._wave_photo_key == key_before
    print(f"stress switch 1000x: {elapsed:.3f}s (no redraw, no photo regen)", flush=True)
    assert elapsed < 2.0, elapsed

    # 运行中切到纸面浅色：画布、滚动条、激活块底色、亮波切片全部按新主题重画
    tv.apply_editor_theme("paper")
    tlv.refresh_theme()
    wait(root, 120)
    tlv.set_playhead(3.5)
    tlv._redraw_impl()
    root.update()
    assert tlv.canvas.cget("bg") == "#f4f6f9", tlv.canvas.cget("bg")
    assert hbar._bg == "#f4f6f9", hbar._bg
    assert hbar._thumb_color == "#a2b2c3", hbar._thumb_color
    assert tlv._wave_photo is not photo_before
    rid2 = tlv._active_rect
    assert tlv.canvas.itemcget(rid2, "fill") == "#ffe08a", tlv.canvas.itemcget(rid2, "fill")
    assert set(tlv._active_wave_photos.keys()) == {0, 1}
    assert tlv.canvas.itemcget(tlv._active_wave_item, "state") == "normal"
    # 底图仍只有 0/1 两态，没有新增波形状态分支
    wstate_paper = np.frombuffer(tlv._wave_photo_key[-1], dtype=np.int8)
    assert int(wstate_paper.max()) == 1
    assert ((wstate_paper == 0) | (wstate_paper == 1)).all()

    # 新增的「墨蓝夜色」「绛紫夜色」：只换色板，仍走同一套亮波切片机制
    for key, bg, thumb, active_fill in (
        ("molan", "#131b25", "#5f7b93", "#a08a28"),
        ("purple_night", "#141322", "#7d7bc0", "#3c2d63"),
    ):
        tv.apply_editor_theme(key)
        tlv.refresh_theme()
        wait(root, 60)
        tlv._redraw_impl()
        root.update()
        assert tlv.canvas.cget("bg") == bg
        assert hbar._bg == bg and hbar._thumb_color == thumb
        assert tlv.canvas.itemcget(tlv._active_rect, "fill") == active_fill
        assert set(tlv._active_wave_photos.keys()) == {0, 1}
        wstate = np.frombuffer(tlv._wave_photo_key[-1], dtype=np.int8)
        assert int(wstate.max()) == 1

    # 再切回默认主题：全部恢复
    tv.apply_editor_theme("aegisub")
    tlv.refresh_theme()
    wait(root, 120)
    tlv._redraw_impl()
    root.update()
    assert tlv.canvas.cget("bg") == "#000000"
    assert hbar._bg == "#000000" and hbar._thumb_color == "#2f9a36"
    assert tlv.canvas.itemcget(tlv._active_rect, "fill") == "#0c250c"
    assert set(tlv._active_wave_photos.keys()) == {0, 1}

    root.destroy()

    # 偏好持久化：默认没有键时回退 aegisub；设置后写入文件，关掉重开仍能读回
    assert tv.normalize_theme_name(None) == "aegisub"
    assert tv.normalize_theme_name("bogus") == "aegisub"
    assert tv.normalize_theme_name("paper") == "paper"
    assert tv.normalize_theme_name("molan") == "molan"
    assert tv.normalize_theme_name("purple_night") == "purple_night"
    assert not prefs.load().get("timeline_theme")
    first = _editor_proxy()
    assert first.timeline_theme_pref() == "aegisub"
    assert first.set_timeline_theme("paper") is True
    assert prefs.load()["timeline_theme"] == "paper"
    assert tv._CURRENT_THEME == "paper"
    assert first.timeline.refreshed == 1
    # 模拟关闭后重新打开：新实例读取偏好恢复纸面浅色
    reopened = _editor_proxy()
    assert reopened.timeline_theme_pref() == "paper"
    tv.apply_editor_theme(reopened.timeline_theme_pref())
    assert tv.BG == "#f4f6f9" and tv._CURRENT_THEME == "paper"
    # 新增两套深色主题同样能落盘并在重开后恢复
    assert reopened.set_timeline_theme("molan") is True
    assert prefs.load()["timeline_theme"] == "molan"
    assert _editor_proxy().timeline_theme_pref() == "molan"
    assert reopened.set_timeline_theme("purple_night") is True
    assert prefs.load()["timeline_theme"] == "purple_night"
    assert tv.BG == "#141322" and _editor_proxy().timeline_theme_pref() == "purple_night"
    # 改回默认主题也落盘
    assert reopened.set_timeline_theme("aegisub") is True
    assert prefs.load()["timeline_theme"] == "aegisub"
    assert tv.BG == "#000000"
    # 非法值按默认处理并写回 aegisub，不会把坏值存进文件
    bad = _editor_proxy()
    prefs.update({"timeline_theme": "neon"})
    bad._prefs = prefs.load()
    bad._prefs_saved = dict(bad._prefs)
    assert bad.timeline_theme_pref() == "aegisub"
    bad.set_timeline_theme("neon")
    assert prefs.load()["timeline_theme"] == "aegisub"
    tv.apply_editor_theme("aegisub")

    print("SUBTITLELEARN_TIMELINE_AEGISUB_THEME", {
        "palette": True, "unified_base": True, "bright_active_slice": True,
        "no_wave_regen": True, "stress_switch": True, "scrollbar": True,
        "theme_switch": True, "pref_persist": True,
    }, flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
