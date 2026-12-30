# -*- coding: utf-8 -*-
"""Smoke-test playback controls, settings, and line-loop pausing/continuation."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "sest_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="sest_playback_"))
os.environ["SEST_EDITOR_V2_PREFS"] = str(TMP / "prefs.json")
os.environ["SEST_EDITOR_THEME"] = "light"

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.editor_window_v2 as window_module  # noqa: E402
import ui.editor.learning_stats as learning_stats_module  # noqa: E402

learning_stats_module.STATS_PATH = TMP / "learning_stats.json"
window_module.messagebox.showerror = lambda *a, **k: None
window_module.messagebox.showwarning = lambda *a, **k: None
window_module.messagebox.showinfo = lambda *a, **k: None


def wait(root, ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        root.update()
        time.sleep(0.03)


def main():
    root = TkinterDnD.Tk()
    app = window_module.EditorWindowV2(
        root,
        video_path=str(APP / "assets" / "preview_media.mp4"),
        subtitle_path=str(APP / "assets" / "preview_media.srt"),
    )

    def check():
        try:
            wait(root, 1600)
            assert app.play_button.winfo_exists()
            assert app.volume_scale.winfo_exists()
            assert app.speed_button.winfo_exists()
            assert app.loop_button.winfo_exists()

            app.open_settings()
            wait(root, 300)
            settings = app._settings_dialog
            settings._open_playback_settings()
            wait(root, 300)
            dialog = settings._playback_settings_dialog
            assert dialog is not None and dialog.win.winfo_exists()
            dialog.loop_var.set("1")
            dialog.pause_at_end_var.set(True)
            for var, value in zip(dialog.speed_vars, ("0.5", "1.0", "1.5", "2.0")):
                var.set(value)
            dialog.volume_var.set("120")
            dialog._save()
            wait(root, 250)
            settings.cancel()
            wait(root, 200)
            prefs = app._prefs
            assert prefs.get("loop_count") == 1
            assert prefs.get("pause_at_end") is True
            assert prefs.get("speed_presets") == [0.5, 1.0, 1.5, 2.0]
            assert app.video_volume_pref() == 120
            assert abs(float(app.player.volume) - 120.0) < 0.5
            app._apply_speed(1.5)
            wait(root, 100)
            assert abs(float(app.player.speed) - 1.5) < 0.05
            assert app.speed_button.cget("text") == "1.5×"
            app._apply_speed(1.0)

            app._select_row(0, seek=True, update_tree=True)
            app._update_playing_row(-1)
            app.toggle_loop()
            wait(root, 200)
            assert app.loop_on and app._loop_line == 0
            assert app.player.ab_loop_a is not None
            wait(root, 3800)
            paused = bool(app._loop_waiting and app.player.pause)
            app.toggle_play()
            wait(root, 500)
            result = {
                "loop_paused": paused,
                "advanced_line": app._loop_line,
                "loop_on": app.loop_on,
                "waiting": app._loop_waiting,
                "playing": not bool(app.player.pause),
                "speed": app._current_speed(),
            }
            print("SEST_PLAYBACK", result, flush=True)
            assert paused
            assert app._loop_line == 1
            assert not app._loop_waiting
            assert not bool(app.player.pause)
        except Exception:
            traceback.print_exc()
            raise
        finally:
            app.document.dirty = False
            root.after(250, app.close)

    root.after(2200, check)
    root.mainloop()
    os._exit(0)


if __name__ == "__main__":
    main()
