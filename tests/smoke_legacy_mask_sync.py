# -*- coding: utf-8 -*-
"""Right-click mask-state sync must not re-send the mask config to MPV.

The context menu syncs the subtitle-mask checkbox from the state file.  If it
calls a preference setter that pushes to MPV, subtitle-mask.lua answers with
an OSD "遮挡硬字幕：开" even though the user only opened the menu.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "video_subtitle_app"))

import ui.editor.legacy_editor_window as legacy  # noqa: E402


class FakeEngine:
    alive = True

    def __init__(self):
        self.commands = []

    def command(self, *args):
        self.commands.append(args)


class Probe(legacy.SubtitleEditorWindow):
    def __init__(self):
        self._prefs = {}
        self._subtitle_mask_active = True
        self.engine = FakeEngine()

    def set_pref(self, key, value):
        self._prefs[key] = value

    def get_pref(self, key, default=None):
        return self._prefs.get(key, default)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="subtitlelearn_mask_sync_"))
    state = tmp / ".video_subtitle_app" / "subtitle_mask_state.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({
        "enabled": True, "x": 0, "y": 73, "w": 100, "h": 27,
        "blur": 20, "style": "blur", "color": "0x2b2d31",
    }), encoding="utf-8")
    probe = Probe()
    with patch.object(legacy.Path, "home", return_value=tmp):
        probe._sync_subtitle_mask_state()
    assert probe.engine.commands == [], probe.engine.commands
    assert probe._prefs.get("subtitle_mask_color") == "#2b2d31"
    assert probe._subtitle_mask_active is True
    print("SUBTITLELEARN_LEGACY_MASK_SYNC", {
        "menu_sync_commands": len(probe.engine.commands),
        "color": probe._prefs.get("subtitle_mask_color"),
    }, flush=True)


if __name__ == "__main__":
    main()
