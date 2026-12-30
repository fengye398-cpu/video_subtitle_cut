# -*- coding: utf-8 -*-
"""Standalone editor's project-library button must switch to the main program."""
from __future__ import annotations

import ctypes
import os
import sys
import tempfile
import time
import traceback
from ctypes import wintypes
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_library_switch_"))
os.environ["USERPROFILE"] = str(TMP)
os.environ["HOME"] = str(TMP)
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
import editor_main  # noqa: E402
import ui.editor.legacy_editor_window as legacy  # noqa: E402
from tkinterdnd2 import TkinterDnD  # noqa: E402

for _name in ("showerror", "showwarning", "showinfo"):
    setattr(legacy.messagebox, _name, lambda *a, **k: None)
legacy.messagebox.askyesno = lambda *a, **k: True
legacy.messagebox.askyesnocancel = lambda *a, **k: False

EDITOR_TITLE = "字幕编辑器 - 未命名"
MAIN_TITLE = "SubtitleLearn - 外语学习字幕片段工具"
FIND_WINDOW = ctypes.windll.user32.FindWindowW
FIND_WINDOW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
FIND_WINDOW.restype = wintypes.HWND
POST_MESSAGE = ctypes.windll.user32.PostMessageW
POST_MESSAGE.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def main():
    root = None
    ed = None
    main_proc = None
    code = 1
    try:
        root = TkinterDnD.Tk()
        root.withdraw()

        def on_closed(to_library=False):
            nonlocal main_proc
            if to_library:
                main_proc = editor_main._launch_project_library()
            try:
                root.destroy()
            except Exception:
                pass

        ed = legacy.SubtitleEditorWindow(
            root, on_closed=on_closed, show_library=True)
        end = time.monotonic() + 1.0
        while time.monotonic() < end:
            root.update()
            time.sleep(0.03)
        assert ed.win.title() == EDITOR_TITLE, ed.win.title()
        assert hasattr(ed, "btn_library"), "独立编辑器缺少项目库按钮"
        ed.btn_library.invoke()

        deadline = time.monotonic() + 20
        hwnd = None
        while time.monotonic() < deadline:
            hwnd = FIND_WINDOW(None, MAIN_TITLE)
            if hwnd:
                break
            time.sleep(0.2)
        assert hwnd, "点击项目库后没有打开主程序"
        assert not FIND_WINDOW(None, EDITOR_TITLE), "切换后编辑器仍然存在"

        POST_MESSAGE(hwnd, 0x0010, 0, 0)
        if main_proc is not None:
            try:
                main_proc.wait(timeout=20)
            except Exception:
                main_proc.terminate()
        print("SUBTITLELEARN_EDITOR_LIBRARY_SWITCH", {
            "editor": True,
            "main_window": True,
            "editor_closed": True,
        }, flush=True)
        code = 0
    except Exception:
        traceback.print_exc()
    finally:
        if main_proc is not None and main_proc.poll() is None:
            try:
                main_proc.terminate()
            except Exception:
                pass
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
