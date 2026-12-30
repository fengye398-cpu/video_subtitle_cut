# -*- coding: utf-8 -*-
"""Smoke-test the migrated advanced AI settings dialog."""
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
TMP = Path(tempfile.mkdtemp(prefix="sest_ai_settings_"))
os.environ["SEST_EDITOR_V2_PREFS"] = str(TMP / "prefs.json")
os.environ["SEST_EDITOR_THEME"] = "light"

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.editor_window_v2 as window_module  # noqa: E402
import ui.editor.editor_v2_settings as settings_module  # noqa: E402
import ui.editor.learning_stats as learning_stats_module  # noqa: E402

learning_stats_module.STATS_PATH = TMP / "learning_stats.json"
window_module.messagebox.showerror = lambda *a, **k: None
window_module.messagebox.showwarning = lambda *a, **k: None
window_module.messagebox.showinfo = lambda *a, **k: None
settings_module._mirror_ai_settings = lambda *a, **k: True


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
            wait(root, 300)
            app.open_settings()
            wait(root, 300)
            settings = app._settings_dialog
            settings._open_ai_settings()
            wait(root, 300)
            dialog = settings._ai_settings_dialog
            assert dialog is not None and dialog.win.winfo_exists()
            dialog.history_var.set("12")
            dialog.temp_var.set("0.7")
            dialog.font_var.set("15")
            dialog.web_var.set(True)
            dialog.auto_ask_var.set(True)
            dialog.system_text.delete("1.0", "end")
            dialog.system_text.insert("1.0", "Sest settings smoke prompt")
            dialog._save()
            wait(root, 200)
            prefs = app._prefs
            print("SEST_AI_SETTINGS", {
                "history": prefs.get("ai_history_rounds"),
                "temperature": prefs.get("ai_temperature"),
                "font_size": prefs.get("ai_font_size"),
                "web_search": prefs.get("ai_web_search"),
                "auto_ask": prefs.get("ai_auto_ask"),
                "prompt": prefs.get("ai_system_prompt"),
            }, flush=True)
            assert prefs.get("ai_history_rounds") == 12
            assert prefs.get("ai_temperature") == 0.7
            assert prefs.get("ai_font_size") == 15
            assert prefs.get("ai_web_search") is True
            assert prefs.get("ai_auto_ask") is True
            assert prefs.get("ai_system_prompt") == "Sest settings smoke prompt"
            try:
                settings.cancel()
            except Exception:
                pass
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
