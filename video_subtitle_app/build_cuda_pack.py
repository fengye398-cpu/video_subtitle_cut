# -*- coding: utf-8 -*-
"""Build the optional whisper.cpp CUDA pack.

The main package always ships the CPU backend.  This script copies the
optional ``cuda`` runtime next to ``tools/LocalASR/cuda`` and creates a
separate zip.  Models are never included.
"""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / 'tools' / 'LocalASR' / 'cuda'
OUT = ROOT / 'dist' / 'SubtitleLearn-CUDA-Pack'
ZIP = ROOT / 'dist' / 'SubtitleLearn-CUDA-Pack.zip'
README = (
    'SubtitleLearn CUDA Pack\\n'
    '=====================\\n\\n'
    '把本压缩包里的 cuda 文件夹解压到：\\n'
    '  SubtitleLearn\\\\tools\\\\LocalASR\\\\cuda\\n\\n'
    '然后在 SubtitleLearn 的设置 → AI → 语音识别：\\n'
    '  本地后端：自动（推荐）\\n'
    '  本地模型：选择 ggml-*.bin\\n\\n'
    '程序会优先使用 CUDA；如果驱动或运行库不兼容，会自动退回 CPU。\\n'
    '模型不包含在本包中，必须由用户自行准备。\\n'
)


def main() -> int:
    if not (SRC / 'whisper-server.exe').is_file():
        print(f'[ERROR] missing CUDA runtime: {SRC}')
        return 1
    if OUT.exists():
        shutil.rmtree(OUT)
    target = OUT / 'cuda'
    print(f'[CUDA] copy {SRC} -> {target}')
    shutil.copytree(SRC, target)
    (OUT / 'README.txt').write_text(README, encoding='utf-8')
    if ZIP.exists():
        ZIP.unlink()
    print(f'[CUDA] zip {ZIP}')
    with zipfile.ZipFile(ZIP, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in OUT.rglob('*'):
            if path.is_file():
                zf.write(path, path.relative_to(OUT))
    size_mb = ZIP.stat().st_size / (1024 * 1024)
    print(f'[OK] {ZIP} ({size_mb:.1f} MB)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
