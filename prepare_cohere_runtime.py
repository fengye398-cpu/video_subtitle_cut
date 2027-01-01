#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Prepare the Cohere runtime under video_subtitle_app/tools/LocalASR/cohere.

Preferred order:
1. Use an existing tools/LocalASR/cohere directory.
2. Extract a local SubtitleLearn-Cohere-Pack.zip.
3. Copy the prebuilt transcribe-cpp wheel already installed in this venv.
4. pip install the pinned wheel, then copy it.

No C++ compiler is required. Models are never downloaded by this script.
"""
from __future__ import annotations

import argparse
import importlib.util
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / "video_subtitle_app"
LOCAL_ASR = APP / "tools" / "LocalASR"
DEST = LOCAL_ASR / "cohere"
NATIVE = DEST / "transcribe_cpp" / "_native" / "transcribe.dll"
WHEEL_VERSION = "0.6.0"
RELEASES = "https://github.com/fengye398-cpu/video_subtitle_cut/releases"
PACK_CANDIDATES = (
    ROOT / "SubtitleLearn-Cohere-Pack.zip",
    APP / "SubtitleLearn-Cohere-Pack.zip",
    LOCAL_ASR / "SubtitleLearn-Cohere-Pack.zip",
)


def ok() -> bool:
    return (DEST / "transcribe_cpp" / "__init__.py").is_file() and NATIVE.is_file()


def extract_pack(path: Path) -> bool:
    print(f"[PACK] 使用运行库压缩包: {path}")
    with tempfile.TemporaryDirectory(prefix="cohere_pack_") as td:
        tmp = Path(td)
        with zipfile.ZipFile(path) as zf:
            for member in zf.infolist():
                target = (tmp / member.filename).resolve()
                if tmp.resolve() not in target.parents and target != tmp.resolve():
                    raise RuntimeError(f"压缩包包含非法路径: {member.filename}")
            zf.extractall(tmp)
        source = tmp / "cohere"
        if not (source / "transcribe_cpp" / "_native" / "transcribe.dll").is_file():
            nested = list(tmp.rglob("transcribe_cpp/_native/transcribe.dll"))
            if nested:
                source = nested[0].parents[2]
        if not (source / "transcribe_cpp" / "_native" / "transcribe.dll").is_file():
            print("[ERROR] 压缩包里没有 cohere/transcribe_cpp/_native/transcribe.dll")
            return False
        if DEST.exists():
            shutil.rmtree(DEST)
        shutil.copytree(source, DEST)
    return ok()


def copy_installed() -> bool:
    try:
        pkg_spec = importlib.util.find_spec("transcribe_cpp")
        native_spec = importlib.util.find_spec("transcribe_cpp_native")
    except Exception:
        return False
    if not pkg_spec or not native_spec or not pkg_spec.origin:
        return False
    pkg = Path(pkg_spec.origin).parent
    native_root = Path(native_spec.origin).parent
    native = native_root / "_native"
    if not (pkg / "__init__.py").is_file() or not (native / "transcribe.dll").is_file():
        return False
    print(f"[PYPI] 使用已安装的 transcribe-cpp: {pkg}")
    if DEST.exists():
        shutil.rmtree(DEST)
    shutil.copytree(pkg, DEST / "transcribe_cpp",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(native, DEST / "transcribe_cpp" / "_native")
    return ok()


def install_wheel() -> bool:
    print(f"[PIP] 安装 transcribe-cpp=={WHEEL_VERSION}（需要网络）...")
    # transcribe-cpp 自身只是 Python 绑定（约 50 KB），原生 DLL 在依赖包
    # transcribe-cpp-native 里。必须一起安装；只装 transcribe-cpp 会在
    # copy_installed() 找不到 transcribe_cpp_native 而失败。
    cmd = [sys.executable, "-m", "pip", "install", "--no-deps", "--upgrade",
           f"transcribe-cpp=={WHEEL_VERSION}",
           f"transcribe-cpp-native=={WHEEL_VERSION}"]
    try:
        subprocess.run(cmd, check=True)
    except Exception as exc:
        print(f"[ERROR] pip 安装失败: {exc}")
        return False
    return copy_installed()


def main() -> int:
    ap = argparse.ArgumentParser(description="准备 Cohere 本地识别运行库")
    ap.add_argument("--from-pack", default="", help="指定 SubtitleLearn-Cohere-Pack.zip")
    ap.add_argument("--force", action="store_true", help="已存在也重新安装")
    ap.add_argument("--no-pip", action="store_true", help="只使用本地包/已安装包，不联网")
    args = ap.parse_args()

    print("SubtitleLearn Cohere 运行库准备")
    print(f"目标: {DEST}")
    if ok() and not args.force:
        print("[OK] 运行库已存在，无需安装。")
        print("     如需重装，加 --force。")
        return 0

    packs = [Path(args.from_pack)] if args.from_pack else list(PACK_CANDIDATES)
    for pack in packs:
        if pack.is_file() and pack.stat().st_size > 0:
            if extract_pack(pack):
                print("[OK] Cohere 运行库已安装。")
                return 0
            print("[WARN] 这个压缩包不可用，继续尝试下一种方式。")

    if copy_installed():
        print("[OK] Cohere 运行库已安装。")
        return 0
    if args.no_pip:
        print("[ERROR] 没有本地运行库包，也没有已安装的 transcribe-cpp。")
        print(f"        请从 {RELEASES} 下载 SubtitleLearn-Cohere-Pack.zip，")
        print("        或去掉 --no-pip 后重试。")
        return 1
    if install_wheel():
        print("[OK] Cohere 运行库已安装。")
        return 0
    print("[ERROR] 安装失败，未修改现有文件。")
    print(f"        请从 {RELEASES} 下载 SubtitleLearn-Cohere-Pack.zip，解压到:")
    print(f"        {LOCAL_ASR}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
