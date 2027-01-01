# -*- coding: utf-8 -*-
"""Regression: 跳转后记录 [跳转落点] 日志（排查暂停时点行播放头与 A 点对不齐）。

- _arm_jump_land_log 记下 (t0, target, row, start)；
- mpv 位置进入 SEEK_GUARD_REACH 内（或等待超过 1.2s）时写一条 [跳转落点]，只写一次；
- 位置还没到且未超时不写，继续等下一帧；
- 空隙跳转（无命中行）row=-1，start=target。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_jump_land_"))
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")

from ui.editor import legacy_editor_window as lew  # noqa: E402
from ui.editor.legacy_editor_window import SubtitleEditorWindow  # noqa: E402

ENTRIES = [
    {'start': 3.23, 'end': 4.44},
    {'start': 5.00, 'end': 7.32},
    {'start': 34.18, 'end': 37.20},
]


def make_owner(entries=None):
    entries = list(ENTRIES if entries is None else entries)
    ed = object.__new__(SubtitleEditorWindow)
    ed.entries = entries
    ed.engine = SimpleNamespace(paused=True)
    ed.timeline = SimpleNamespace(
        _current_range=lambda i: (entries[i]['start'], entries[i]['end']),
        hold_active=None, hold_playhead=None)
    ed._line_at = lambda pos: next(
        (i for i, e in enumerate(entries) if e['start'] <= pos < e['end']), -1)
    return ed


def capture_logs():
    logs = []
    old = lew.elog.log
    lew.elog.log = lambda msg: logs.append(str(msg))
    return logs, (lambda: setattr(lew.elog, 'log', old))


def check_land_inside_guard():
    ed = make_owner()
    logs, restore = capture_logs()
    try:
        ed._arm_jump_land_log(3.23)
        # mpv 实际落到前一帧 3.200（差 0.03，在容差内）→ 立即记一条
        assert ed._take_jump_land(3.20) is True
        assert len(logs) == 1, logs
        line = logs[0]
        assert line.startswith('[跳转落点] '), line
        assert 'row=0 ' in line and 'start=3.230 ' in line and 'a=3.230 ' in line, line
        assert 'target=3.230 ' in line and 'pos=3.200 ' in line, line
        assert 'd_start=-0.030 ' in line and 'd_a=-0.030 ' in line, line
        assert 'd_target=-0.030 ' in line, line
        assert 'paused=True ' in line and 'hold=None/None' in line, line
        # 只记一次，后续帧不再刷
        assert ed._take_jump_land(3.24) is False
        assert len(logs) == 1, logs
    finally:
        restore()


def check_wait_for_real_landing():
    ed = make_owner()
    logs, restore = capture_logs()
    try:
        ed._arm_jump_land_log(34.18)
        # mpv 还报旧位置（离目标远）且未超时：继续等，不写日志
        assert ed._take_jump_land(7.30) is False
        assert logs == [], logs
        assert ed._jump_land_pending is not None
        # 真实落点到来（落在目标容差内）才记录
        assert ed._take_jump_land(34.20) is True
        assert len(logs) == 1 and 'row=2 ' in logs[0] and 'd_start=+0.020' in logs[0], logs
    finally:
        restore()


def check_timeout_fallback():
    ed = make_owner()
    logs, restore = capture_logs()
    try:
        ed._arm_jump_land_log(5.00)
        t0, target, row, start = ed._jump_land_pending
        ed._jump_land_pending = (t0 - 2.0, target, row, start)   # 模拟已等待 2 秒
        # 超时后即使位置还差得远也记一次，便于发现 seek 未追上
        assert ed._take_jump_land(1.00) is True
        assert len(logs) == 1 and 'd_target=-4.000' in logs[0] and 'dt=2.0' in logs[0], logs
        assert ed._take_jump_land(5.00) is False
    finally:
        restore()


def check_gap_target():
    ed = make_owner()
    logs, restore = capture_logs()
    try:
        ed._arm_jump_land_log(4.80)          # 行间空隙，不命中任何行
        t0, target, row, start = ed._jump_land_pending
        assert row == -1 and abs(start - 4.80) < 1e-9, (row, start)
        assert ed._take_jump_land(4.82) is True
        assert len(logs) == 1 and 'row=-1 ' in logs[0] and 'a=4.800' in logs[0], logs
    finally:
        restore()


def check_ignore_none_pos():
    ed = make_owner()
    logs, restore = capture_logs()
    try:
        ed._arm_jump_land_log(3.23)
        assert ed._take_jump_land(None) is False
        assert logs == [] and ed._jump_land_pending is not None
    finally:
        restore()


def main():
    check_land_inside_guard()
    check_wait_for_real_landing()
    check_timeout_fallback()
    check_gap_target()
    check_ignore_none_pos()
    print('smoke_jump_landing_log OK')


if __name__ == '__main__':
    main()
