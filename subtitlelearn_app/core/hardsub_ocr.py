#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Optional hard-subtitle OCR integration (external HardSubOCR component).

The application source tree does not contain CrispEmbed, VideoSubFinder, the
GGUF model, or FFmpeg.  This module only locates the separately installed
component, checks whether it is complete, and builds/cancels the external OCR
command.  Importing this module must stay safe when no OCR component exists.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from config.settings import app_config

COMPONENT_CONFIG_KEY = 'ocr.component_dir'
FFMPEG_ENV_NAMES = ('SUBTITLELEARN_FFMPEG', 'SEST_FFMPEG', 'HARDSUB_FFMPEG', 'FFMPEG_PATH', 'FFMPEG')
MODEL_REL = Path('CrispEmbed') / 'models' / 'glm-ocr-q8_0.gguf'
PYTHON_REL = Path('runtime') / 'python.exe'
CONSOLE_REL = Path('src') / 'entry' / 'hardsub_ocr_console.py'
SERVER_REL = Path('CrispEmbed') / 'crispembed-server.exe'
VSF_REL = Path('videosubfinder-cli-windows-x64') / 'VideoSubFinderCli.exe'
VSF_CONFIG_REL = Path('videosubfinder-cli-windows-x64') / 'settings' / 'general_high_recall.cfg'

FINAL_SRT_RE = re.compile(
    r'\[完成\] OCR 字幕已生成:\s*\r?\n\s*([^\r\n]+?\.srt)\s*(?:\r?\n|$)')


def app_root() -> Path:
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def default_component_dir() -> Path:
    return app_root() / 'tools' / 'LocalOCR'


def component_dir() -> Path:
    raw = str(app_config.get(COMPONENT_CONFIG_KEY, '') or '').strip()
    if raw:
        return Path(raw).expanduser()
    return default_component_dir()


def set_component_dir(path) -> None:
    value = str(path or '').strip()
    if value:
        value = str(Path(value).expanduser().resolve())
    app_config.set(COMPONENT_CONFIG_KEY, value)
    app_config.save_config()


def _resolve_tool_candidate(raw_value: str, executable_names: tuple[str, ...]) -> Path | None:
    raw = str(raw_value or '').strip().strip('"')
    if not raw:
        return None
    candidate = Path(raw).expanduser()
    try:
        if candidate.is_file():
            return candidate.resolve()
        if candidate.is_dir():
            for exe_name in executable_names:
                for rel in (Path(exe_name), Path('bin') / exe_name):
                    direct = candidate / rel
                    if direct.is_file():
                        return direct.resolve()
    except OSError:
        pass
    found = shutil.which(raw)
    if found:
        try:
            return Path(found).resolve()
        except OSError:
            return Path(found)
    return None


def find_ffmpeg() -> Path | None:
    """Find FFmpeg from the documented environment variables or PATH.

    No FFmpeg binary is packaged with SubtitleLearn; the OCR component uses the
    same environment as the rest of the application.
    """
    for name in FFMPEG_ENV_NAMES:
        value = os.environ.get(name)
        if value:
            found = _resolve_tool_candidate(value, ('ffmpeg.exe', 'ffmpeg'))
            if found is not None:
                return found
    found = shutil.which('ffmpeg')
    if found:
        try:
            return Path(found).resolve()
        except OSError:
            return Path(found)
    return None


@dataclass
class ComponentStatus:
    directory: Path
    python: Path
    console: Path
    server: Path
    vsf: Path
    vsf_config: Path
    model: Path
    ffmpeg: Path | None
    missing: list[str] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return not self.missing

    def missing_text(self) -> str:
        return '、'.join(self.missing) if self.missing else '无'


def component_status(directory=None) -> ComponentStatus:
    base = Path(directory).expanduser() if directory else component_dir()
    try:
        base = base.resolve()
    except OSError:
        pass
    status = ComponentStatus(
        directory=base,
        python=base / PYTHON_REL,
        console=base / CONSOLE_REL,
        server=base / SERVER_REL,
        vsf=base / VSF_REL,
        vsf_config=base / VSF_CONFIG_REL,
        model=base / MODEL_REL,
        ffmpeg=find_ffmpeg(),
    )
    checks = (
        ('OCR 组件目录', base.is_dir()),
        ('OCR 运行时', status.python.is_file()),
        ('OCR 主程序', status.console.is_file()),
        ('CrispEmbed', status.server.is_file()),
        ('VideoSubFinder', status.vsf.is_file()),
        ('VideoSubFinder 配置', status.vsf_config.is_file()),
        ('OCR 模型', status.model.is_file()),
        ('FFmpeg', status.ffmpeg is not None),
    )
    for label, ok in checks:
        if not ok:
            status.missing.append(label)
    return status


def crop_from_region(region: Iterable[float]) -> tuple[int, int, int, int]:
    """Convert editor region percentages (x, y, w, h) to HardSubOCR crop.

    HardSubOCR accepts "top,bottom,left,right" percentages.  Values are clamped
    to 0..100 and always satisfy top < bottom and left < right.
    """
    try:
        x, y, w, h = (float(v) for v in list(region)[:4])
    except (TypeError, ValueError) as exc:
        raise ValueError('OCR 区域必须是 x, y, w, h 四个数字') from exc
    x = max(0.0, min(95.0, x))
    y = max(0.0, min(95.0, y))
    w = max(1.0, min(100.0 - x, w))
    h = max(1.0, min(100.0 - y, h))
    top = max(0, min(99, int(round(y))))
    bottom = max(top + 1, min(100, int(round(y + h))))
    left = max(0, min(99, int(round(x))))
    right = max(left + 1, min(100, int(round(x + w))))
    return top, bottom, left, right


def build_command(video, crop: tuple[int, int, int, int], directory=None,
                  no_overlap: bool = False) -> list[str]:
    status = component_status(directory)
    if not status.ready:
        raise RuntimeError(f'硬字幕 OCR 组件不完整（缺少：{status.missing_text()}）')
    command = [
        str(status.python),
        '-u',
        str(status.console),
        '--crop', ','.join(str(int(v)) for v in crop),
        '--no-reveal',
    ]
    if no_overlap:
        # 仅作为并行提取发生 VideoSubFinder 崩溃后的兜底模式。
        command.append('--no-overlap')
    command.append(str(Path(video).expanduser().resolve()))
    return command


def launch_env() -> dict[str, str]:
    env = os.environ.copy()
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONUTF8'] = '1'
    env['PYTHONUNBUFFERED'] = '1'
    ffmpeg = find_ffmpeg()
    if ffmpeg is not None:
        # Keep the child on the exact FFmpeg that Settings reports, including
        # when it came from PATH or the application's normal environment.
        env.setdefault('HARDSUB_FFMPEG', str(ffmpeg))
    return env


def final_srt_from_log(text: str) -> Path | None:
    match = FINAL_SRT_RE.search(text or '')
    if not match:
        return None
    value = match.group(1).strip().strip('"')
    try:
        return Path(value).expanduser().resolve()
    except OSError:
        return Path(value)


def terminate_process_tree(process: subprocess.Popen | None, timeout: float = 8.0) -> None:
    """Best-effort recursive termination for the external Python runner."""
    if process is None:
        return
    try:
        import psutil
        root = psutil.Process(process.pid)
        children = root.children(recursive=True)
        for child in children:
            try:
                child.terminate()
            except Exception:
                pass
        try:
            root.terminate()
        except Exception:
            pass
        try:
            root.wait(timeout=timeout)
        except Exception:
            pass
        for child in children:
            try:
                if child.is_running():
                    child.kill()
            except Exception:
                pass
        if process.poll() is None:
            try:
                process.wait(timeout=2)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass
        return
    except Exception:
        pass
    if os.name == 'nt':
        try:
            subprocess.run(
                ['taskkill', '/F', '/T', '/PID', str(process.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=0x08000000, timeout=timeout)
            return
        except Exception:
            pass
    try:
        process.kill()
    except Exception:
        pass
