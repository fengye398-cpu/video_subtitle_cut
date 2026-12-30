# -*- coding: utf-8 -*-
"""Small interaction smoke test for the independent Sest tree.

Run after installing requirements:
    .venv\\Scripts\\python.exe tests\\smoke_interaction.py

It intentionally uses a temporary prefs file and the bundled sample media.
No real OCR/ASR requests or AI network calls are made.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "sest_app"
sys.path.insert(0, str(APP))

TMP = Path(tempfile.mkdtemp(prefix="sest_smoke_"))
os.environ["SEST_EDITOR_V2_PREFS"] = str(TMP / "prefs.json")
os.environ["SEST_EDITOR_THEME"] = "light"

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
import tkinter as tk  # noqa: E402
from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.editor_window_v2 as editor_module  # noqa: E402
import ui.editor.learning_stats as learning_stats_module  # noqa: E402

learning_stats_module.STATS_PATH = TMP / "learning_stats.json"
editor_module.messagebox.askyesno = lambda *a, **k: True
editor_module.messagebox.showwarning = lambda *a, **k: None
editor_module.messagebox.showerror = lambda *a, **k: None
editor_module.messagebox.showinfo = lambda *a, **k: None


def wait(root, ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        root.update()
        time.sleep(0.02)


def main():
    root = TkinterDnD.Tk()
    app = editor_module.EditorWindowV2(
        root,
        video_path=str(APP / "assets" / "preview_media.mp4"),
        subtitle_path=str(APP / "assets" / "preview_media.srt"),
    )
    results = {}

    def run_checks():
        try:
            wait(root, 250)
            results["title"] = root.title()
            results["entries"] = len(app.entries)
            results["title_has_sest"] = root.title().startswith("Sest")

            # Shortcuts coming back from the libmpv video-owned window.
            calls = {"play": 0, "save": 0}
            app.toggle_play = lambda *a, **k: calls.__setitem__("play", calls["play"] + 1)
            app.save_document = lambda *a, **k: calls.__setitem__("save", calls["save"] + 1)
            app.player.command("keypress", "space")
            app.player.command("keypress", "ctrl+s")
            wait(root, 300)
            results["mpv_shortcuts"] = calls

            # Tk-owned focus path for navigation/selection.
            root.focus_force()
            app.tree.selection_set("1")
            app.tree.focus_set()
            root.update()
            app.tree.event_generate("<Down>")
            wait(root, 200)
            down_row = app.selected_row
            app.tree.event_generate("<Up>")
            wait(root, 200)
            results["tree_navigation"] = (down_row, app.selected_row)
            root.event_generate("<Control-a>")
            wait(root, 150)
            results["select_all"] = len(app.tree.selection())
            root.event_generate("<Control-Shift-a>")
            wait(root, 150)
            results["select_none"] = len(app.tree.selection())

            # Tool windows that are pure Tk/TkinterDnD.
            app._open_external_tool("audio")
            wait(root, 300)
            wrapper = getattr(app, "_tool_audio", None)
            win = getattr(wrapper, "dialog", None) if wrapper is not None else None
            results["audio_tool"] = bool(win is not None and win.winfo_exists())
            if win is not None:
                win.destroy()

            # New settings window exists.
            app.open_settings()
            wait(root, 300)
            settings = app._settings_dialog
            results["settings"] = bool(settings is not None and settings.win.winfo_exists())
            if settings is not None:
                results["ai_summary"] = settings.ai_summary_var.get()
                settings.cancel()
                wait(root, 150)

            app.open_learning_stats()
            wait(root, 300)
            stats_dialog = getattr(app, "_stats_dialog", None)
            results["learning_stats"] = bool(
                stats_dialog is not None
                and stats_dialog.win.winfo_exists())
            if stats_dialog is not None:
                try:
                    stats_dialog.close()
                except Exception:
                    pass
                wait(root, 150)

            print("SEST_SMOKE", results, flush=True)
            ok = (
                results.get("title_has_sest")
                and results.get("entries", 0) > 0
                and results.get("mpv_shortcuts", {}).get("play") == 1
                and results.get("mpv_shortcuts", {}).get("save") == 1
                and results.get("tree_navigation") == (2, 1)
                and results.get("select_all") == results.get("entries")
                and results.get("select_none") == 0
                and results.get("audio_tool")
                and results.get("settings")
                and results.get("learning_stats")
            )
            if not ok:
                raise SystemExit(2)
        except Exception:
            traceback.print_exc()
            raise
        finally:
            app.document.dirty = False
            root.after(250, app.close)

    root.after(2200, run_checks)
    root.mainloop()
    os._exit(0)


if __name__ == "__main__":
    main()
