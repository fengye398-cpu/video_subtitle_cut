# -*- coding: utf-8 -*-
"""Smoke-test the migrated dictionary manager against a temporary registry."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "sest_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="sest_dictionary_manager_"))
os.environ["SEST_EDITOR_V2_PREFS"] = str(TMP / "prefs.json")
os.environ["SEST_EDITOR_THEME"] = "light"

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.editor_window_v2 as window_module  # noqa: E402
import ui.editor.editor_v2_settings as settings_module  # noqa: E402
import ui.editor.learning_stats as learning_stats_module  # noqa: E402
from core import yomitan_dict  # noqa: E402

learning_stats_module.STATS_PATH = TMP / "learning_stats.json"
window_module.messagebox.showerror = lambda *a, **k: None
window_module.messagebox.showwarning = lambda *a, **k: None
window_module.messagebox.showinfo = lambda *a, **k: None
window_module.messagebox.askyesno = lambda *a, **k: True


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
    old_dir = yomitan_dict.DICT_DIR
    old_registry = yomitan_dict.REGISTRY_PATH
    old_index = yomitan_dict.INDEX_PATH
    dict_dir = TMP / "yomitan_dictionaries"
    dict_dir.mkdir(parents=True, exist_ok=True)
    (dict_dir / "one.sqlite").write_bytes(b"")
    (dict_dir / "two.sqlite").write_bytes(b"")
    registry = [
        {"id": "one", "title": "One", "db": "one.sqlite", "enabled": True,
         "entry_count": 1, "format": "yomitan", "source_language": "ja"},
        {"id": "two", "title": "Two", "db": "two.sqlite", "enabled": False,
         "entry_count": 2, "format": "yomitan", "source_language": "en"},
    ]
    (dict_dir / "dictionaries.json").write_text(
        json.dumps(registry, ensure_ascii=False), encoding="utf-8")
    yomitan_dict.DICT_DIR = dict_dir
    yomitan_dict.REGISTRY_PATH = dict_dir / "dictionaries.json"
    yomitan_dict.INDEX_PATH = dict_dir / "yomitan.sqlite"

    def check():
        try:
            wait(root, 300)
            app.open_settings()
            wait(root, 300)
            settings = app._settings_dialog
            settings._open_lookup_settings()
            wait(root, 300)
            lookup = settings._lookup_settings_dialog
            lookup._open_dictionary_manager()
            wait(root, 300)
            manager = lookup._dict_manager_dialog
            assert manager is not None and manager.win.winfo_exists()
            assert manager.listbox.size() == 2
            manager._on_select()
            manager._toggle_selected()
            wait(root, 150)
            toggled = yomitan_dict.load_dictionaries()
            assert toggled[0]["enabled"] is False
            manager._move_selected(1)
            wait(root, 150)
            moved = yomitan_dict.load_dictionaries()
            assert [entry["id"] for entry in moved] == ["two", "one"]
            print("SEST_DICTIONARY_MANAGER", {
                "count": manager.listbox.size(),
                "toggled_first": toggled[0]["enabled"],
                "order": [entry["id"] for entry in moved],
            }, flush=True)
            try:
                manager.close()
                lookup.close()
                settings.cancel()
            except Exception:
                pass
        except Exception:
            traceback.print_exc()
            raise
        finally:
            yomitan_dict.DICT_DIR = old_dir
            yomitan_dict.REGISTRY_PATH = old_registry
            yomitan_dict.INDEX_PATH = old_index
            app.document.dirty = False
            root.after(250, app.close)

    root.after(2200, check)
    root.mainloop()
    os._exit(0)


if __name__ == "__main__":
    main()
