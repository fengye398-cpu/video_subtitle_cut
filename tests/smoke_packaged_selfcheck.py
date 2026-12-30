# -*- coding: utf-8 -*-
"""Validate the built Sest package in an isolated user profile.

Run after ``sest_app\\build_sest.py``. This checks the frozen self-check mode
(JP export, OCR component, ASR runtime/model paths) and that the real
executable opens the blank and media-loaded legacy editor.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "sest_app"
EXE = APP / "dist" / "Sest" / "Sest.exe"
SAMPLE_VIDEO = APP / "assets" / "preview_media.mp4"
SAMPLE_SRT = APP / "assets" / "preview_media.srt"

FIND_WINDOW = ctypes.windll.user32.FindWindowW
FIND_WINDOW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
FIND_WINDOW.restype = wintypes.HWND
POST_MESSAGE = ctypes.windll.user32.PostMessageW
POST_MESSAGE.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def launch_window(env, args, expected_title, timeout=20.0):
    proc = subprocess.Popen([str(EXE), *args], env=env)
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
            raise AssertionError(f"未找到打包窗口：{expected_title}")
    finally:
        if hwnd:
            POST_MESSAGE(hwnd, 0x0010, 0, 0)
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=5)
        else:
            proc.terminate()
    return True


def main():
    if not EXE.is_file():
        raise SystemExit(f"缺少打包程序：{EXE}\n请先运行 sest_app\\build_sest.py")
    home = Path(tempfile.mkdtemp(prefix="sest_package_smoke_"))
    env = os.environ.copy()
    env["USERPROFILE"] = str(home)
    env["HOME"] = str(home)
    env["SEST_EDITOR_PREFS"] = str(home / "prefs.json")
    env["SUBTITLELEARN_EDITOR_PREFS"] = str(home / "prefs.json")

    report = home / "selfcheck.json"
    result = subprocess.run([str(EXE), "--self-check", str(report)],
                            env=env, timeout=300)
    assert result.returncode == 0, f"self-check exit={result.returncode}"
    data = json.loads(report.read_text(encoding="utf-8"))
    dist_tools = (EXE.parent / "tools").resolve()
    assert data.get("ok") is True, data
    assert data.get("jp_export_ok") is True, data
    ocr = data["ocr"]
    if ocr.get("installed"):
        assert ocr.get("available") is True, ocr
        assert Path(ocr["dir"]).resolve().is_relative_to(dist_tools)
    assert Path(data["jp_annotator"]).resolve().is_relative_to(dist_tools)
    assert Path(data["asr"]["dir"]).resolve().is_relative_to(dist_tools)
    assert data["cohere"].get("available") is True, data["cohere"]

    launch_window(env, [], "Sest - 未命名")
    launch_window(env, ["--video", str(SAMPLE_VIDEO),
                        "--subtitle", str(SAMPLE_SRT)],
                  "Sest - preview_media.srt")
    print("SEST_PACKAGE_SMOKE", {
        "self_check": True,
        "jp": data["jp_export_ok"],
        "ocr_installed": ocr.get("installed", False),
        "ocr_ready": ocr.get("available", False),
        "asr_models": data["asr"]["models"],
        "blank_window": True,
        "media_window": True,
    }, flush=True)


if __name__ == "__main__":
    main()
