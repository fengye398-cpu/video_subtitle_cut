# -*- coding: utf-8 -*-
"""Restored main program must open the adapted editor and return to library."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_main_editor_flow_"))
os.environ["USERPROFILE"] = str(TMP)
os.environ["HOME"] = str(TMP)
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
import tkinter.messagebox as mb  # noqa: E402

for _name in ("showerror", "showwarning", "showinfo", "askyesno"):
    setattr(mb, _name, lambda *a, **k: True)

from ui.main_window import MainWindow  # noqa: E402


def main():
    mw = None
    code = 1
    try:
        mw = MainWindow(start_in_editor=False)

        def pump(ms):
            end = time.monotonic() + ms / 1000.0
            while time.monotonic() < end:
                mw.root.update()
                time.sleep(0.03)

        pump(700)
        assert mw.root.title() == "SubtitleLearn - 外语学习字幕片段工具", mw.root.title()
        mw.show_subtitle_editor()
        pump(1000)
        ed = mw._editor_window
        assert ed is not None, "主程序没有打开编辑器"
        assert ed.win.title() == "字幕编辑器 - 未命名", ed.win.title()
        assert getattr(ed, "_show_library", False) is True
        assert hasattr(ed, "btn_library"), "主程序打开的编辑器缺少项目库按钮"

        ed.close(True)
        pump(800)
        assert not mw._editor_alive(), "返回项目库后编辑器仍存活"
        assert mw.root.state() == "normal", mw.root.state()
        print("SUBTITLELEARN_MAIN_EDITOR_FLOW", {
            "main_window": True,
            "editor_from_main": True,
            "return_to_library": True,
        }, flush=True)
        code = 0
    except Exception:
        traceback.print_exc()
    finally:
        if mw is not None:
            try:
                mw.player.stop()
            except Exception:
                pass
            try:
                if hasattr(mw.player, "shutdown_engine"):
                    mw.player.shutdown_engine()
            except Exception:
                pass
            try:
                mw.root.destroy()
            except Exception:
                pass
    os._exit(code)


if __name__ == "__main__":
    main()
