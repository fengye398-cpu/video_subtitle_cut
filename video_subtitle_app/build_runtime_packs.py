# -*- coding: utf-8 -*-
"""Build standalone LocalASR runtime archives inside the project.

These archives live outside ``dist`` so a main build (which cleans dist)
never removes them. Models are never included.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / 'tools' / 'LocalASR'
OUT = ROOT / 'runtime_packs'
README = """SubtitleLearn LocalASR runtime packs
====================================

LocalASR-CPU.zip
  解压到 SubtitleLearn\\tools\\LocalASR\\
  生成 cpu\\ 目录。主程序已自带 CPU 运行库，此包用于备份/修复。

LocalASR-CUDA.zip
  解压到 SubtitleLearn\\tools\\LocalASR\\
  生成 cuda\\ 目录。之后在 设置 → AI → 语音识别：
    本地后端：自动（推荐）
    本地模型：选择 ggml-*.bin
  程序会优先使用 CUDA，驱动或运行库不兼容时自动回退 CPU。

两个包都不包含模型。模型必须由用户自行准备。
FFmpeg、Aegisub 和模型都不在这些运行库包中。
"""


def add_tree(zf: zipfile.ZipFile, src: Path, arc_root: str) -> None:
    for path in src.rglob('*'):
        if path.is_file():
            zf.write(path, arc_root + '/' + path.relative_to(src).as_posix())


def build(name: str, src_name: str) -> Path:
    src = RUNTIME / src_name
    if not (src / 'whisper-server.exe').is_file():
        raise FileNotFoundError(f'missing {src / "whisper-server.exe"}')
    output = OUT / name
    if output.exists():
        output.unlink()
    print(f'[PACK] {name}: {src}')
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        add_tree(zf, src, src_name)
        zf.writestr('README.txt', README)
    print(f'[OK] {output} ({output.stat().st_size / 1024 / 1024:.1f} MB)')
    return output


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'README.txt').write_text(README, encoding='utf-8')
    build('LocalASR-CPU.zip', 'cpu')
    build('LocalASR-CUDA.zip', 'cuda')
    print(f'[DONE] {OUT}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
