# -*- coding: utf-8 -*-
"""Verify the legacy clip export backend and its helper-mode subprocess."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_clip_export_"))
os.environ["USERPROFILE"] = str(TMP)
os.environ["HOME"] = str(TMP)
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")

from core import srt_io  # noqa: E402
from ui.editor import clip_export  # noqa: E402


def main():
    video = APP / "assets" / "preview_media.mp4"
    entries, _encoding, _newline = srt_io.read_srt(
        str(APP / "assets" / "preview_media.srt"))
    output_dir = TMP / "export"
    config, meta = clip_export.build_config(
        entries,
        [0],
        str(video),
        mode="segment",
        naming="index",
        crf=24,
        preset="veryfast",
        output_dir=str(output_dir),
    )
    done = threading.Event()
    events = []

    def on_event(event):
        events.append(event)
        if event.get("type") == "done":
            done.set()

    job = clip_export.ClipExportJob(config, on_event=on_event)
    job.start()
    if not done.wait(timeout=90):
        job.cancel()
        raise AssertionError(f"导出超时；最近事件：{events[-3:]}")
    job._thread.join(timeout=10)
    result = next(e for e in reversed(events) if e.get("type") == "done")
    assert result["rc"] == 0, result
    assert not result.get("cancelled"), result
    assert result.get("error") is None, result
    out = Path(result.get("output_dir") or "")
    assert out.is_dir() and out.is_relative_to(output_dir), out
    media = list(out.rglob("*.mp4"))
    assert media, list(out.rglob("*"))
    assert any(p.stat().st_size > 0 for p in media), media

    print("SUBTITLELEARN_CLIP_EXPORT", {
        "mode": meta["mode"],
        "segments": meta["count"],
        "output_dir": str(out),
        "media": [p.name for p in media],
    }, flush=True)


if __name__ == "__main__":
    main()
