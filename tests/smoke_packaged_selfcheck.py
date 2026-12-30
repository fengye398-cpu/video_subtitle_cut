# -*- coding: utf-8 -*-
"""Validate the built SubtitleLearn package in an isolated user profile.

Run after ``video_subtitle_app\\build_subtitlelearn.py``. This checks the frozen self-check mode
(JP export, OCR component, ASR runtime/model paths) and that the real
executable opens the blank and media-loaded legacy editor.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
PACKAGE_DIR = Path(os.environ.get(
    "SUBTITLELEARN_PACKAGE_DIR") or (APP / "dist" / "SubtitleLearn"))
EXE = PACKAGE_DIR / "SubtitleLearn.exe"
SAMPLE_VIDEO = APP / "assets" / "preview_media.mp4"
SAMPLE_SRT = APP / "assets" / "preview_media.srt"

from core import srt_io  # noqa: E402
from ui.editor import clip_export  # noqa: E402

FIND_WINDOW = ctypes.windll.user32.FindWindowW
FIND_WINDOW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
FIND_WINDOW.restype = wintypes.HWND
POST_MESSAGE = ctypes.windll.user32.PostMessageW
POST_MESSAGE.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

EDITOR_TITLE = "字幕编辑器 - 未命名"
MAIN_TITLE = "SubtitleLearn - 外语学习字幕片段工具"


def launch_window(env, args, expected_title, forbidden_titles=(), timeout=20.0):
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
        for title in forbidden_titles:
            if FIND_WINDOW(None, title):
                raise AssertionError(f"不应同时启动窗口：{title}")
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
        raise SystemExit(f"缺少打包程序：{EXE}\n请先运行 video_subtitle_app\\build_subtitlelearn.py")
    home = Path(tempfile.mkdtemp(prefix="subtitlelearn_package_smoke_"))
    env = os.environ.copy()
    env["USERPROFILE"] = str(home)
    env["HOME"] = str(home)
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

    # The packaged unified entry must route --shadowing-backend to the exporter
    # with a valid argv[0]. This is used by the editor's clip export and by
    # shadowing export child processes.
    entries, _encoding, _newline = srt_io.read_srt(SAMPLE_SRT)
    export_dir = home / "helper_export"
    export_cfg, _meta = clip_export.build_config(
        entries, [0], str(SAMPLE_VIDEO), mode="segment", naming="index",
        crf=24, preset="veryfast", output_dir=str(export_dir))
    export_cfg_path = home / "helper_export.json"
    export_cfg_path.write_text(
        json.dumps(export_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    result = subprocess.run(
        [str(EXE), "--shadowing-backend", "--config", str(export_cfg_path)],
        env=env, timeout=300)
    assert result.returncode == 0, f"backend helper exit={result.returncode}"
    helper_media = list(export_dir.rglob("*.mp4"))
    assert helper_media, "打包后的剪辑导出没有生成 mp4"

    launch_window(env, [], EDITOR_TITLE, forbidden_titles=(MAIN_TITLE,))
    launch_window(env, ["--video", str(SAMPLE_VIDEO),
                        "--subtitle", str(SAMPLE_SRT)],
                  "字幕编辑器 - preview_media.srt",
                  forbidden_titles=(MAIN_TITLE,))
    launch_window(env, ["--main"], MAIN_TITLE,
                  forbidden_titles=(EDITOR_TITLE,))
    print("SUBTITLELEARN_PACKAGE_SMOKE", {
        "self_check": True,
        "jp": data["jp_export_ok"],
        "ocr_installed": ocr.get("installed", False),
        "ocr_ready": ocr.get("available", False),
        "asr_models": data["asr"]["models"],
        "blank_window": True,
        "media_window": True,
        "main_window": True,
        "backend_export": True,
    }, flush=True)


if __name__ == "__main__":
    main()
