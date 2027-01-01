# -*- coding: utf-8 -*-
"""Verify the copied JP / OCR / local ASR components used by the legacy editor."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_components_"))
os.environ["USERPROFILE"] = str(TMP)
os.environ["HOME"] = str(TMP)

from config.settings import app_config  # noqa: E402
from core import cohere_asr, hardsub_ocr, jp_ruby, local_asr  # noqa: E402

# Use the copied model explicitly; the isolated temporary profile has no user config.
app_config.set(
    "asr.local.model",
    str(APP / "tools" / "LocalASR" / "models" / "cohere-transcribe-2.0-Q8_0.gguf"),
)


def main():
    # JP annotator: the copied exe is preferred over the source fallback.
    exe = jp_ruby.annotator_exe()
    assert exe.is_file(), f"missing JP_ANNOTATOR: {exe}"
    # 组件可能在源码目录 tools\JP_ANNOTATOR（本地构建产物），也可能在打包目录
    # dist\SubtitleLearn\tools\JP_ANNOTATOR（打包时生成，源码树不保留）。
    assert any(exe.resolve().is_relative_to(base.resolve()) for base in (
        APP / "tools",
        APP / "dist" / "SubtitleLearn" / "tools",
    )), exe
    assert jp_ruby.validate_tool()[0]

    entry = {
        "start": 0.0,
        "end": 2.0,
        "primary": "こんにちは世界",
        "secondary": "你好世界",
    }
    with tempfile.TemporaryDirectory(prefix="subtitlelearn_jp_smoke_") as out:
        files = jp_ruby.export_files([entry], "ASS", out, language="ja",
                                     stem="component_smoke")
        assert files and Path(files[0]).is_file()
        assert Path(files[0]).stat().st_size > 0

    # Hard-subtitle OCR component and FFmpeg.
    status = hardsub_ocr.component_status(hardsub_ocr.default_component_dir())
    assert status.ready, f"OCR component incomplete: {status.missing_text()}"
    assert status.directory == (APP / "tools" / "LocalOCR")
    assert hardsub_ocr.find_ffmpeg() is not None

    # Local ASR runtimes and copied models.  Do not load the multi-GB models
    # here; just verify the runtimes and model paths are present.
    cuda_exe = local_asr.cuda_server_exe()
    assert cuda_exe.is_file(), f"missing CUDA runtime: {cuda_exe}"
    models = local_asr.models_dir()
    assert (models / "ggml-large-v3.bin").is_file()
    assert (models / "cohere-transcribe-2.0-Q8_0.gguf").is_file()
    model, error = cohere_asr.resolve_model()
    assert model is not None and model.is_file(), error
    binding = cohere_asr.binding_info()
    assert binding.get("available"), binding

    print("SUBTITLELEARN_LEGACY_COMPONENTS", {
        "jp_annotator": str(exe),
        "ocr_ready": status.ready,
        "ffmpeg": str(hardsub_ocr.find_ffmpeg()),
        "asr_model": str(model),
        "asr_cuda_runtime": cuda_exe.is_file(),
    }, flush=True)


if __name__ == "__main__":
    main()
