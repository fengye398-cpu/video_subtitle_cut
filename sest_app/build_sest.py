# -*- coding: utf-8 -*-
"""Build Sest's legacy editor with PyInstaller and copy external runtime packs.

Usage:
    .venv\\Scripts\\python.exe sest_app\\build_sest.py
    .venv\\Scripts\\python.exe sest_app\\build_sest.py --lean

The default build includes the local ASR models copied into tools/LocalASR/models.
--lean omits those multi-GB model files but keeps the ASR runtimes.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST_ROOT = ROOT / "dist"
DIST = DIST_ROOT / "Sest"
TOOLS_SRC = ROOT / "tools"
TOOLS_DST = DIST / "tools"


def say(text: str) -> None:
    print(text, flush=True)


def remove_path(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def copy_tree(src: Path, dst: Path, ignore_names: tuple[str, ...] = ()) -> None:
    if not src.is_dir():
        raise FileNotFoundError(src)
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns(*(ignore_names + ("__pycache__", "*.pyc")))
    shutil.copytree(src, dst, ignore=ignore)


def check_sources() -> None:
    required = [
        ROOT / "editor_main.py",
        ROOT / "Sest.spec",
        ROOT / "hook-moviepy.py",
        ROOT / "icons" / "app_icon.ico",
        ROOT / "mpv" / "mpv.exe",
        TOOLS_SRC / "JP_ANNOTATOR" / "JP_ANNOTATOR.exe",
        TOOLS_SRC / "LocalOCR" / "runtime" / "python.exe",
        TOOLS_SRC / "LocalOCR" / "CrispEmbed" / "models" / "glm-ocr-q8_0.gguf",
        TOOLS_SRC / "LocalASR" / "cohere" / "transcribe_cpp" / "__init__.py",
        TOOLS_SRC / "LocalASR" / "cpu" / "whisper-server.exe",
        ROOT / "词典",
        ROOT / "Anki模板",
    ]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise FileNotFoundError("缺少打包源文件：\n" + "\n".join(missing))


def find_dist_processes() -> list[tuple[int, str, str]]:
    try:
        import psutil
    except Exception:
        return []
    prefix = str(DIST).lower().rstrip("\\") + "\\"
    found = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            exe = (proc.info.get("exe") or "").lower()
            if exe.startswith(prefix):
                found.append((proc.info.get("pid"), proc.info.get("name"), proc.info.get("exe")))
        except Exception:
            continue
    return found


def build() -> None:
    running = find_dist_processes()
    if running:
        raise RuntimeError(
            "分发包仍在运行，请先关闭：\n" +
            "\n".join(f"PID {pid}: {name} -> {exe}" for pid, name, exe in running)
        )

    # pyinstaller creates ROOT/build; keep dist/Sest as the only deliverable.
    for path in (DIST_ROOT / "Sest", ROOT / "build"):
        try:
            remove_path(path)
        except PermissionError as exc:
            raise RuntimeError(f"无法清理 {path}：{exc}。请先关闭正在运行的 Sest / mpv。") from exc

    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        str(ROOT / "Sest.spec"), "--distpath", str(DIST_ROOT),
    ]
    say("[build] " + " ".join(command))
    started = time.monotonic()
    result = subprocess.run(command, cwd=str(ROOT), text=True, encoding="utf-8",
                            errors="replace")
    if result.returncode != 0:
        raise RuntimeError(f"PyInstaller 失败，退出码 {result.returncode}")
    if not (DIST / "Sest.exe").is_file():
        raise RuntimeError("PyInstaller 输出中没有 Sest.exe")
    say(f"[build] PyInstaller 完成，用时 {time.monotonic() - started:.0f}s")


def copy_runtime_packs(lean: bool) -> None:
    say("[copy] 复制外部运行组件与词典...")
    TOOLS_DST.mkdir(parents=True, exist_ok=True)

    copy_tree(
        TOOLS_SRC / "JP_ANNOTATOR", TOOLS_DST / "JP_ANNOTATOR",
        ("context_rules.txt", "replacement_rules.txt"),
    )

    copy_tree(
        TOOLS_SRC / "LocalOCR", TOOLS_DST / "LocalOCR",
        ("ocr_projects",),
    )
    (TOOLS_DST / "LocalOCR" / "ocr_projects").mkdir(
        parents=True, exist_ok=True)

    asr_ignore: tuple[str, ...] = ()
    if lean:
        asr_ignore = ("*.bin", "*.gguf")
    copy_tree(TOOLS_SRC / "LocalASR", TOOLS_DST / "LocalASR", asr_ignore)
    (TOOLS_DST / "LocalASR" / "models").mkdir(parents=True, exist_ok=True)
    if lean:
        readme = TOOLS_DST / "LocalASR" / "models" / "README.txt"
        readme.write_text(
            "本地 ASR 模型未放入分发包；请把模型放到此目录。\n",
            encoding="utf-8",
        )

    for name in ("词典", "Anki模板"):
        copy_tree(ROOT / name, DIST / name)

    for name in ("README.md", "LICENSE"):
        src = ROOT.parent / name
        if src.is_file():
            shutil.copy2(src, DIST / name)


def sanitize() -> None:
    say("[clean] 清理个人数据与运行缓存...")
    # JP annotator personal rules.
    for base in (DIST / "tools" / "JP_ANNOTATOR",):
        for name in ("context_rules.txt", "replacement_rules.txt"):
            for path in (base / name, base / "_internal" / name):
                if path.exists():
                    remove_path(path)

    ocr_projects = DIST / "tools" / "LocalOCR" / "ocr_projects"
    if ocr_projects.exists():
        for child in list(ocr_projects.iterdir()):
            remove_path(child)
    else:
        ocr_projects.mkdir(parents=True, exist_ok=True)

    # mpv runtime caches and user history must not enter the package.
    mpv_conf_root = DIST / "_internal" / "mpv" / "portable_config"
    for rel in (
        "history.log",
        "cache",
        "watch_later",
        "windowpos",
        "scripts/test1.txt",
        "script-opts/版本记录",
    ):
        path = mpv_conf_root / rel
        if path.exists():
            remove_path(path)

    for rel in (
        "data",
        "vsa_autocopy.log",
        "video_subtitle_cache",
        "vsa_ruby",
        "subtitlelearn_ruby_debug.log",
    ):
        path = DIST / rel
        if path.exists():
            remove_path(path)

    mpv_conf = mpv_conf_root / "mpv.conf"
    if mpv_conf.is_file():
        try:
            text = mpv_conf.read_text(encoding="utf-8", errors="replace")
            new = "\n".join(
                line for line in text.splitlines()
                if not line.lstrip().startswith("screenshot-directory=")
            )
            if new != text:
                mpv_conf.write_text(new + ("\n" if new else ""), encoding="utf-8")
        except OSError as exc:
            say(f"[warn] 清理 mpv.conf 失败: {exc}")


def verify(lean: bool) -> None:
    say("[verify] 检查打包结果...")
    required = [
        DIST / "Sest.exe",
        DIST / "tools" / "JP_ANNOTATOR" / "JP_ANNOTATOR.exe",
        DIST / "tools" / "LocalOCR" / "runtime" / "python.exe",
        DIST / "tools" / "LocalOCR" / "CrispEmbed" / "models" / "glm-ocr-q8_0.gguf",
        DIST / "tools" / "LocalASR" / "cohere" / "transcribe_cpp" / "__init__.py",
        DIST / "tools" / "LocalASR" / "cpu" / "whisper-server.exe",
        DIST / "词典",
        DIST / "Anki模板",
    ]
    if not lean:
        required += [
            DIST / "tools" / "LocalASR" / "models" / "ggml-large-v3.bin",
            DIST / "tools" / "LocalASR" / "models" / "cohere-transcribe-2.0-Q8_0.gguf",
        ]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise RuntimeError("打包结果缺少文件：\n" + "\n".join(missing))

    total = sum(p.stat().st_size for p in DIST.rglob("*") if p.is_file())
    say(f"[verify] 运行组件完整；分发包体积 {total / (1024 ** 3):.2f} GB")
    say(f"[verify] 输出目录: {DIST}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build Sest legacy editor")
    parser.add_argument("--lean", action="store_true",
                        help="不打包 LocalASR 的模型文件（保留运行库）")
    args = parser.parse_args(argv)
    try:
        import PyInstaller  # noqa: F401
    except Exception:
        say("[error] 缺少 PyInstaller，请在 .venv 中安装 requirements.txt")
        return 1
    try:
        check_sources()
        build()
        copy_runtime_packs(args.lean)
        sanitize()
        verify(args.lean)
        say("[done] Sest 打包完成")
        return 0
    except Exception as exc:
        say(f"[error] {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
