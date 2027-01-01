# -*- coding: utf-8 -*-
"""Alt+M mask toggle must send an explicit set, not a blind toggle.

After switching videos the mpv filter can be dropped/disabled while Lua still
thinks the mask is on.  A toggle message then flips the wrong way and the
status bar says "on" while the video has no mask.  The editor should always
send `vsa-subtitle-mask-set` with the wanted state instead.
"""
from __future__ import annotations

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
        self._subtitle_mask_active = False
        self._subtitle_mask_config_sent = True
        self._subtitle_mask_var = None
        self._subtitle_mask_request_at = None
        self.engine = FakeEngine()
        self.said = []

    def set_pref(self, key, value):
        self._prefs[key] = value

    def get_pref(self, key, default=None):
        return self._prefs.get(key, default)

    def _say(self, msg):
        self.said.append(msg)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="subtitlelearn_mask_recovery_"))
    probe = Probe()
    with patch.object(legacy.Path, "home", return_value=tmp):
        probe.toggle_subtitle_mask()
    assert probe._subtitle_mask_active is True
    sent = [c for c in probe.engine.commands if c and c[0] == "script-message"]
    assert sent, probe.engine.commands
    cmd = sent[-1]
    assert cmd[1] == "vsa-subtitle-mask-set", cmd
    assert cmd[2] == "1", cmd
    assert "vsa-subtitle-mask-toggle" not in [x[1] for x in sent], sent
    assert probe.said and "遮挡硬字幕：开（模糊）" in probe.said[-1], probe.said

    # Lua reports a different real state (e.g. filter failed) -> status bar
    # must be corrected instead of staying at the optimistic "on" message.
    probe.said.clear()
    probe._set_subtitle_mask_state(False)
    assert probe._subtitle_mask_active is False
    assert probe.said and probe.said[-1] == "遮挡硬字幕：关", probe.said
    probe.said.clear()
    probe._set_subtitle_mask_state(True)
    assert probe.said and probe.said[-1] == "遮挡硬字幕：开（模糊）", probe.said

    print("SUBTITLELEARN_LEGACY_MASK_RECOVERY", {
        "set_command": list(cmd),
        "said": probe.said[-1],
    }, flush=True)


if __name__ == "__main__":
    main()
