# -*- coding: utf-8 -*-
"""Rebuild SubtitleLearn-Cohere-Pack.zip from the installed runtime.

The archive is intentionally separate from ``dist`` and is never produced by
``一键打包.bat``.  It contains only the Cohere runtime files; models are never
included.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "tools" / "LocalASR" / "cohere"
OUT = ROOT / "SubtitleLearn-Cohere-Pack.zip"

REQUIRED = (
    SRC / "transcribe_cpp" / "__init__.py",
    SRC / "transcribe_cpp" / "_native" / "transcribe.dll",
)


def main() -> int:
    missing = [str(path) for path in REQUIRED if not path.is_file()]
    if missing:
        print("[ERROR] Cohere 运行库不完整，缺少：")
        for path in missing:
            print("       ", path)
        print("        请先运行 准备Cohere运行库.bat，再重试。")
        return 1

    if OUT.exists():
        OUT.unlink()
    count = 0
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(SRC.rglob("*")):
            if not path.is_file():
                continue
            if "__pycache__" in path.parts or path.suffix.lower() in (".pyc", ".pyo"):
                continue
            zf.write(path, "cohere/" + path.relative_to(SRC).as_posix())
            count += 1
    print(f"[OK] {OUT} ({OUT.stat().st_size / 1024 / 1024:.1f} MB, {count} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
