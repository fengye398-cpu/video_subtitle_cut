# -*- coding: utf-8 -*-
"""Smoke-test cache listing and safe cache clearing."""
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
TMP = Path(tempfile.mkdtemp(prefix="sest_cache_settings_"))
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
settings_module.messagebox.askyesno = lambda *a, **k: True
settings_module._cache_root = lambda: TMP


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
            wave = TMP / "wave_cache" / "wave.bin"
            log = TMP / "logs" / "debug.log"
            cache_file = TMP / "web_ai" / "provider" / "EBWebView" / "Cache" / "cache.bin"
            cookie_file = TMP / "web_ai" / "provider" / "EBWebView" / "Cookies" / "cookie.bin"
            mdx = TMP / "mdx_cache" / "index.bin"
            for path in (wave, log, cache_file, cookie_file, mdx):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"x")
            log.write_text("log", encoding="utf-8")
            app.open_settings()
            wait(root, 300)
            settings = app._settings_dialog
            settings._open_cache_settings()
            wait(root, 300)
            dialog = settings._cache_settings_dialog
            assert dialog is not None and dialog.win.winfo_exists()
            dialog._select_none()
            for key, var, *_rest in dialog._rows:
                if key in {"wave", "web_ai", "logs"}:
                    var.set(True)
            dialog._clear_selected()
            wait(root, 250)
            assert not wave.exists()
            assert not cache_file.exists()
            assert cookie_file.exists()
            assert mdx.exists()
            assert log.exists() and log.read_text(encoding="utf-8") == ""
            print("SEST_CACHE_SETTINGS", {
                "wave_cleared": not wave.exists(),
                "web_ai_cache_cleared": not cache_file.exists(),
                "cookie_preserved": cookie_file.exists(),
                "mdx_preserved": mdx.exists(),
                "log_truncated": log.exists() and log.read_text(encoding="utf-8") == "",
            }, flush=True)
            try:
                dialog.close()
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
