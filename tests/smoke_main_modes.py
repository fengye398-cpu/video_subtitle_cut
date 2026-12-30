# -*- coding: utf-8 -*-
"""Verify default editor-only launch and opt-in --main program launch."""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
MAIN_PY = APP / "main.py"
EDITOR_TITLE = "字幕编辑器 - 未命名"
MAIN_TITLE = "SubtitleLearn - 外语学习字幕片段工具"

FIND_WINDOW = ctypes.windll.user32.FindWindowW
FIND_WINDOW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
FIND_WINDOW.restype = wintypes.HWND
POST_MESSAGE = ctypes.windll.user32.PostMessageW
POST_MESSAGE.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def launch(env, args, expected_title, forbidden_title, timeout=25.0):
    proc = subprocess.Popen([sys.executable, str(MAIN_PY), *args],
                            cwd=str(APP), env=env)
    hwnd = None
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            hwnd = FIND_WINDOW(None, expected_title)
            if hwnd:
                break
            time.sleep(0.25)
        if not hwnd:
            raise AssertionError(f"未找到窗口：{expected_title}")
        if FIND_WINDOW(None, forbidden_title):
            raise AssertionError(f"不应同时启动窗口：{forbidden_title}")
    finally:
        if hwnd:
            POST_MESSAGE(hwnd, 0x0010, 0, 0)
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=5)
        else:
            proc.terminate()
    if proc.returncode not in (0, None):
        raise AssertionError(f"模式启动异常：{args} returncode={proc.returncode}")


def main():
    home = Path(tempfile.mkdtemp(prefix="subtitlelearn_main_modes_"))
    env = os.environ.copy()
    env["USERPROFILE"] = str(home)
    env["HOME"] = str(home)
    env["SUBTITLELEARN_EDITOR_PREFS"] = str(home / "prefs.json")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    # No args: editor only, no MainWindow, hidden or otherwise.
    launch(env, [], EDITOR_TITLE, MAIN_TITLE)
    # Explicit --main: project library only; the editor is not auto-open.
    launch(env, ["--main"], MAIN_TITLE, EDITOR_TITLE)
    print("SUBTITLELEARN_MAIN_MODES", {
        "default_editor_only": True,
        "main_only": True,
    }, flush=True)


if __name__ == "__main__":
    main()
