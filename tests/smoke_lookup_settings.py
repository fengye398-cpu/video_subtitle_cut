# -*- coding: utf-8 -*-
"""Smoke-test migrated lookup and wordbook settings."""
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
TMP = Path(tempfile.mkdtemp(prefix="sest_lookup_settings_"))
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
            wait(root, 300)
            app.open_settings()
            wait(root, 300)
            settings = app._settings_dialog
            settings._open_lookup_settings()
            wait(root, 300)
            dialog = settings._lookup_settings_dialog
            assert dialog is not None and dialog.win.winfo_exists()
            dialog.auto_copy_var.set(True)
            dialog.sticky_var.set(True)
            dialog.monolingual_var.set(True)
            dialog.hover_pause_var.set(True)
            dialog.ldoce_dark_fix_var.set(True)
            dialog.copy_word_var.set(True)
            dialog.nhk_var.set(True)
            dialog.example_break_var.set(True)
            dialog.tag_var.set("news")
            dialog.font_var.set("18")
            dialog.audio_auto_var.set(True)
            dialog.audio_repeat_var.set("3")
            dialog.audio_accent_var.set("uk")
            dialog.audio_phrase_var.set(True)
            dialog.audio_gap_var.set("0.8")
            dialog.wordbook_auto_var.set(True)
            dialog.ja_path_var.set(str(TMP / "words-ja.txt"))
            dialog.en_path_var.set(str(TMP / "words-en.txt"))
            dialog._save()
            wait(root, 200)
            prefs = app._prefs
            print("SEST_LOOKUP_SETTINGS", {
                "auto_copy": prefs.get("lookup_auto_copy"),
                "sticky": prefs.get("lookup_dict_sticky"),
                "monolingual": prefs.get("lookup_monolingual"),
                "hover_pause": prefs.get("lookup_pause_on_hover"),
                "tag": prefs.get("lookup_tag_filter"),
                "font": prefs.get("lookup_font_size"),
                "audio": prefs.get("lookup_audio_autoplay"),
                "accent": prefs.get("lookup_audio_accent"),
                "wordbook_auto": prefs.get("wordbook_auto"),
                "wordbook_paths": prefs.get("wordbook_paths"),
            }, flush=True)
            assert prefs.get("lookup_auto_copy") is True
            assert prefs.get("lookup_dict_sticky") is True
            assert prefs.get("lookup_monolingual") is True
            assert prefs.get("lookup_pause_on_hover") is True
            assert prefs.get("lookup_ldoce_dark_fix") is True
            assert prefs.get("lookup_copy_word") is True
            assert prefs.get("lookup_nhk_first_only") is True
            assert prefs.get("lookup_example_break") is True
            assert prefs.get("lookup_tag_filter") == "news"
            assert prefs.get("lookup_font_size") == 18
            assert prefs.get("lookup_audio_autoplay") is True
            assert prefs.get("lookup_audio_repeat") == 3
            assert prefs.get("lookup_audio_accent") == "uk"
            assert prefs.get("lookup_audio_phrase") is True
            assert prefs.get("lookup_audio_loop_gap") == 0.8
            assert prefs.get("wordbook_auto") is True
            assert prefs.get("wordbook_paths", {}).get("ja") == str(TMP / "words-ja.txt")
            assert prefs.get("wordbook_paths", {}).get("en") == str(TMP / "words-en.txt")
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
