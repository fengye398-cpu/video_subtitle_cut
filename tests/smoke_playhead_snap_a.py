# -*- coding: utf-8 -*-
"""暂停落点吸附（仅视觉）：暂停时真实位置落在激活块 A 点后 1 帧内，播放头线画在 A 点。

- 只改 _draw_playhead 的绘制坐标，tlv.playhead 保持 mpv 的真实值（取点/循环/日志不受影响）
- 播放中、草稿、区间编辑、hold_playhead（停在 B 等待）、极短块（A-B ≤ 2 帧）、A 点之前 一律不吸附
- 吸附/切换状态都不触发 request_redraw、不重生成波形图
- 编辑器轮询确实调用了 set_playhead_snap（源码检查）
"""
from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))

import tkinter as tk  # noqa: E402

from ui.editor import timeline_view as tv  # noqa: E402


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


def wait(root, ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        root.update()
        time.sleep(0.02)


def ph_x(tlv):
    coords = [float(v) for v in tlv.canvas.coords(tlv._ph_item)]
    assert coords[0] == coords[2], coords
    return coords[0]


def main():
    root = tk.Tk()
    root.geometry("920x220+40+40")
    entries = [
        {"start": 3.0, "end": 5.0, "text": "a"},
        {"start": 5.0, "end": 7.0, "text": "b"},
    ]
    tlv = tv.TimelineView(root, entries, on_seek=lambda t: None,
                          on_select=lambda i: None, on_draft=lambda *a: None)
    tlv.pack(fill="both", expand=True)
    root.update()
    wait(root, 100)

    tlv.min_duration = 10.0
    tlv.pps = 100.0
    tlv.view_start = 0.0
    tlv.set_envelope(_Env())
    tlv.set_playhead(3.5)
    tlv._redraw_impl()
    root.update()
    assert tlv.active == 0, tlv.active
    assert abs(ph_x(tlv) - tlv.t2x(3.5)) < 0.01

    calls = {"n": 0}
    orig_request = tlv.request_redraw

    def _count():
        calls["n"] += 1
        return orig_request()

    tlv.request_redraw = _count
    photo_before = tlv._wave_photo
    key_before = tlv._wave_photo_key

    # 1) 暂停 + 落点偏后 1 帧内（A+0.02）：视觉画在 A 点，真值不变，不重绘
    tlv.set_playhead_snap(True, 0.04)
    tlv.set_playhead(3.02)
    root.update()
    assert tlv.playhead == 3.02, tlv.playhead
    assert tlv.active == 0
    assert abs(ph_x(tlv) - tlv.t2x(3.0)) < 0.01, (ph_x(tlv), tlv.t2x(3.0))
    assert calls["n"] == 0, calls
    assert tlv._wave_photo is photo_before and tlv._wave_photo_key == key_before

    # 2) 超过 1 帧（+0.05 > 0.04+0.005）：不吸附，画真实位置
    tlv.set_playhead(3.05)
    assert abs(ph_x(tlv) - tlv.t2x(3.05)) < 0.01
    assert tlv.playhead == 3.05
    assert calls["n"] == 0

    # 3) A 点之前不吸附（只吸 A 之后）
    tlv.set_playhead(2.99)
    assert abs(ph_x(tlv) - tlv.t2x(2.99)) < 0.01
    assert calls["n"] == 0

    # 4) 播放中绝不吸附
    tlv.set_playhead_snap(False, 0.0)
    tlv.set_playhead(3.02)
    assert abs(ph_x(tlv) - tlv.t2x(3.02)) < 0.01, ph_x(tlv)
    assert calls["n"] == 0

    # 5) 草稿态不吸附；清掉草稿后恢复吸附
    tlv.set_playhead_snap(True, 0.04)
    tlv.draft = {"i": 0, "start": 3.0, "end": 5.0}
    tlv.set_playhead(3.02)
    assert abs(ph_x(tlv) - tlv.t2x(3.02)) < 0.01, ph_x(tlv)
    tlv.draft = None
    tlv.set_playhead(3.02)
    assert abs(ph_x(tlv) - tlv.t2x(3.0)) < 0.01, ph_x(tlv)

    # 6) 激活区间编辑态不吸附
    tlv.interval_edit = {"i": 0, "start": 3.0, "end": 5.0}
    tlv.set_playhead(3.02)
    assert abs(ph_x(tlv) - tlv.t2x(3.02)) < 0.01, ph_x(tlv)
    tlv.interval_edit = None
    tlv.set_playhead(3.02)
    assert abs(ph_x(tlv) - tlv.t2x(3.0)) < 0.01, ph_x(tlv)

    # 7) hold_playhead 非空（停在 B 等待）：播放头固定在 hold 位置，不吸 A
    tlv.hold_playhead = 5.0
    tlv.set_playhead(3.02)
    assert tlv.playhead == 5.0
    assert abs(ph_x(tlv) - tlv.t2x(5.0)) < 0.01, ph_x(tlv)
    tlv.hold_playhead = None
    tlv.set_playhead(3.02)
    assert abs(ph_x(tlv) - tlv.t2x(3.0)) < 0.01, ph_x(tlv)

    assert calls["n"] == 0, calls
    assert tlv._wave_photo is photo_before and tlv._wave_photo_key == key_before
    print("snap paused+A+0.02 -> A: ok; no redraw/no wave regen: ok", flush=True)

    # 8) 极短块（A-B 恰好 2 帧）不吸附，避免 B 点被拉到 A
    entries[:] = [{"start": 3.0, "end": 3.08, "text": "short"}]
    tlv.data_changed()
    tlv.set_playhead(3.02)
    tlv._redraw_impl()
    root.update()
    assert tlv.active == 0, tlv.active
    assert tlv.entries[0]["end"] - tlv.entries[0]["start"] <= 2 * 0.04 + 1e-9
    assert abs(ph_x(tlv) - tlv.t2x(3.02)) < 0.01, ph_x(tlv)

    root.destroy()

    # 9) 编辑器轮询里确实同步了暂停状态和帧长
    src = (APP / "ui" / "editor" / "legacy_editor_window.py").read_text(encoding="utf-8")
    assert "set_playhead_snap(True, self._frame_seconds()[0])" in src
    assert "set_playhead_snap(False, 0.0)" in src
    assert "paused_now = getattr(eng, 'paused', None) is True" in src

    print("SUBTITLELEARN_PLAYHEAD_SNAP_A", {
        "snap_paused": True, "real_value_kept": True, "no_redraw": True,
        "no_snap_playing": True, "no_snap_draft": True, "no_snap_interval": True,
        "no_snap_hold": True, "no_snap_short_block": True, "editor_sync": True,
    }, flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
