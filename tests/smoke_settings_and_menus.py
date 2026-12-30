# -*- coding: utf-8 -*-
"""Build every settings page and the main editor context menu with media loaded."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_settings_menus_"))
os.environ["USERPROFILE"] = str(TMP)
os.environ["HOME"] = str(TMP)
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
import tkinter as tk  # noqa: E402
from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.legacy_editor_window as legacy  # noqa: E402

for _name in ("showerror", "showwarning", "showinfo", "askyesno"):
    setattr(legacy.messagebox, _name, lambda *a, **k: True)


def main():
    root = None
    ed = None
    code = 1
    try:
        root = TkinterDnD.Tk()
        root.withdraw()

        def pump(ms):
            end = time.monotonic() + ms / 1000.0
            while time.monotonic() < end:
                root.update()
                time.sleep(0.03)

        ed = legacy.SubtitleEditorWindow(
            root, on_closed=lambda _to_library=False: root.destroy(),
            show_library=True)
        pump(300)
        video = TMP / "menus.mp4"
        srt = TMP / "menus.srt"
        shutil.copy2(APP / "assets" / "preview_media.mp4", video)
        shutil.copy2(APP / "assets" / "preview_media.srt", srt)
        ed._load_video(str(video))
        ed._load_srt(str(srt))
        pump(1800)

        ed.show_settings()
        pump(500)
        dlg = ed._settings_dlg
        assert dlg is not None, "设置窗口未创建"
        pages = list(dlg._page_builders)
        assert len(pages) >= 10, pages
        for page in pages:
            dlg.show_page(page)
            pump(120)
        assert dlg.win.winfo_exists()
        dlg.win.destroy()
        ed._settings_dlg = None
        pump(150)

        with patch.object(tk.Menu, "tk_popup", lambda self, x, y: None), \
                patch.object(tk.Menu, "grab_release", lambda self: None):
            ed._player_menu(SimpleNamespace(x_root=100, y_root=100))
        menu = ed._last_menu
        assert menu is not None and menu.index("end") is not None
        assert menu.index("end") >= 5, menu.index("end")
        labels = []
        for idx in range(menu.index("end") + 1):
            try:
                labels.append(str(menu.entrycget(idx, "label")))
            except tk.TclError:
                continue
        assert any("播放" in label for label in labels), labels
        menu_items = menu.index("end") + 1

        ed.close(False)
        print("SUBTITLELEARN_SETTINGS_MENUS", {
            "settings_pages": len(pages),
            "player_menu_items": menu_items,
            "settings_open": True,
            "context_menu_open": True,
        }, flush=True)
        code = 0
    except Exception:
        traceback.print_exc()
    finally:
        if ed is not None:
            try:
                ed.close(False)
            except Exception:
                pass
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        os._exit(code)


if __name__ == "__main__":
    main()
