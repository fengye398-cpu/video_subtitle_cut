# -*- coding: utf-8 -*-
"""Smoke-test Web AI and shadowing windows from the Sest tree."""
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
TMP = Path(tempfile.mkdtemp(prefix="sest_optional_tools_"))
os.environ["SEST_EDITOR_V2_PREFS"] = str(TMP / "prefs.json")
os.environ["SEST_EDITOR_THEME"] = "light"

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.editor_window_v2 as module  # noqa: E402
import ui.editor.learning_stats as learning_stats_module  # noqa: E402

learning_stats_module.STATS_PATH = TMP / "learning_stats.json"
module.messagebox.showerror = lambda *a, **k: None
module.messagebox.showwarning = lambda *a, **k: None
module.messagebox.showinfo = lambda *a, **k: None


def wait(root, ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        root.update()
        time.sleep(0.04)


def main():
    root = TkinterDnD.Tk()
    app = module.EditorWindowV2(
        root,
        video_path=str(APP / "assets" / "preview_media.mp4"),
        subtitle_path=str(APP / "assets" / "preview_media.srt"),
    )

    def check():
        results = {}
        try:
            wait(root, 300)
            app.tree.selection_set("0")
            wait(root, 200)

            app.open_web_ai()
            wait(root, 2500)
            ai = getattr(app, "_web_ai_window", None)
            results["web_ai"] = bool(ai and getattr(ai, "alive", False))
            if ai is not None:
                try:
                    ai.close()
                except Exception:
                    pass
                wait(root, 300)

            # The Tools menu must still be able to open the window when the
            # current row has no subtitle text.
            app.open_web_ai("")
            wait(root, 2000)
            empty_ai = getattr(app, "_web_ai_window", None)
            results["web_ai_empty"] = bool(
                empty_ai and getattr(empty_ai, "alive", False))
            if empty_ai is not None:
                try:
                    empty_ai.close()
                except Exception:
                    pass
                wait(root, 300)

            app.open_shadowing(0)
            wait(root, 1800)
            shadow = getattr(app, "_shadowing_dialog", None)
            results["shadowing"] = bool(
                shadow and shadow.win.winfo_exists())
            if shadow is not None:
                try:
                    shadow.close()
                except Exception:
                    try:
                        shadow.win.destroy()
                    except Exception:
                        pass
                wait(root, 300)

            print("SEST_OPTIONAL_TOOLS", results, flush=True)
            if (not results.get("web_ai") or not results.get("web_ai_empty")
                    or not results.get("shadowing")):
                raise SystemExit(2)
        except Exception:
            traceback.print_exc()
            raise
        finally:
            app.document.dirty = False
            root.after(400, app.close)

    root.after(2200, check)
    root.mainloop()
    os._exit(0)


if __name__ == "__main__":
    main()
