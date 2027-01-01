# -*- coding: utf-8 -*-
"""Regression: loadfile carries start so long videos do one big seek, not two.

- _load_video_at emits mpv's `start=...,hr-seek=yes` loadfile option;
- _finish_pending_open skips the redundant exact seek only when mpv really
  landed at the target, otherwise still issues `seek absolute+exact`.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_loadfile_start_"))
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")

from ui.editor.legacy_editor_window import SubtitleEditorWindow  # noqa: E402


class FakeEngine:
    def __init__(self, pos=None):
        self.alive = True
        self.file_loaded = True
        self.paused = None
        self.pos = pos
        self.commands = []

    def command(self, *args):
        self.commands.append(list(args))
        # 模拟 loadfile start 生效后的 time-pos
        if args[0] == 'loadfile' and len(args) >= 5:
            opt = str(args[4])
            if opt.startswith('start='):
                self.pos = float(opt.split('start=', 1)[1].split(',', 1)[0])
        elif args[0] == 'seek':
            self.pos = float(args[1])
        elif args[0] == 'set_property' and args[1] == 'pause':
            self.paused = args[2]
        return True

    def get_position(self):
        return self.pos, 1


def make_owner(eng, pending):
    ed = object.__new__(SubtitleEditorWindow)
    ed.engine = eng
    ed._pending_open = pending
    ed.loop_on = False
    ed._playback_speed = 1.0
    ed._prefs = {}
    ed.guard_calls = []
    ed.reloaded = 0
    ed.video_volume_pref = lambda: 80.0
    ed._arm_progress_restore_guard = lambda pos: ed.guard_calls.append(pos)
    ed._reload_sub_in_mpv = lambda: setattr(ed, 'reloaded', ed.reloaded + 1)
    ed._sync_loop = lambda: None
    return ed


def check_load_video_at():
    eng = FakeEngine()
    ed = make_owner(eng, None)
    video = r'D:\test\long.mp4'

    pos = ed._load_video_at(eng, video, 5417.76)
    assert pos == 5417.76
    assert eng.commands == [
        ['loadfile', video, 'replace', '-1', 'start=5417.760,hr-seek=yes']
    ], eng.commands

    eng.commands.clear()
    assert ed._load_video_at(eng, video, 0.0) == 0.0
    assert eng.commands == [['loadfile', video, 'replace']], eng.commands
    assert ed._load_video_at(eng, video, None) == 0.0
    assert eng.commands[-1] == ['loadfile', video, 'replace']


def check_finish_pending_open_skips_when_landed():
    eng = FakeEngine()
    ed = make_owner(eng, None)
    video = r'D:\test\long.mp4'
    started = ed._load_video_at(eng, video, 5417.76)
    ed._pending_open = {'seek': 5417.76, 'loaded_at': started}
    ed._finish_pending_open()

    names = [c[0] for c in eng.commands]
    assert names.count('seek') == 0, eng.commands
    assert ['set_property', 'pause', True] in eng.commands
    assert ed.guard_calls == [5417.76]
    assert ed.reloaded == 1


def check_finish_pending_open_fallback_seek():
    # mpv 位置还没到位时仍补 exact seek，保证帧级精度
    for pos in (None, 0.0, 5410.0):
        eng = FakeEngine(pos=pos)
        ed = make_owner(eng, {'seek': 5417.76, 'loaded_at': 5417.76})
        ed._finish_pending_open()
        assert ['seek', 5417.76, 'absolute+exact'] in eng.commands, (pos, eng.commands)
        assert ed.reloaded == 1

    # 旧路径（没有 loaded_at）照旧发 exact seek
    eng = FakeEngine(pos=5417.76)
    ed = make_owner(eng, {'seek': 5417.76})
    ed._finish_pending_open()
    assert ['seek', 5417.76, 'absolute+exact'] in eng.commands, eng.commands


def main():
    check_load_video_at()
    check_finish_pending_open_skips_when_landed()
    check_finish_pending_open_fallback_seek()
    print('smoke_editor_loadfile_start OK')


if __name__ == '__main__':
    main()
