# -*- coding: utf-8 -*-
"""Build SubtitleLearn's legacy editor with PyInstaller and copy external runtime packs.

Default packaging follows the old SubtitleLearn strategy: keep JP_ANNOTATOR and
the CPU/Cohere LocalASR runtimes, but leave ASR models, the CUDA pack and
LocalOCR out of the main package.

Usage:
    .venv\\Scripts\\python.exe video_subtitle_app\\build_subtitlelearn.py
    .venv\\Scripts\\python.exe video_subtitle_app\\build_subtitlelearn.py --with-ocr --with-cuda
    .venv\\Scripts\\python.exe video_subtitle_app\\build_subtitlelearn.py --with-models
    .venv\\Scripts\\python.exe video_subtitle_app\\build_subtitlelearn.py --full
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
DIST = DIST_ROOT / "SubtitleLearn"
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


def check_sources(include_ocr: bool = False, include_cuda: bool = False,
                  include_models: bool = False) -> None:
    required = [
        ROOT / "main.py",
        ROOT / "editor_main.py",
        ROOT / "ui" / "main_window.py",
        ROOT / "SubtitleLearn.spec",
        ROOT / "version_info.txt",
        ROOT / "hook-moviepy.py",
        ROOT / "icons" / "app_icon.ico",
        ROOT / "mpv" / "mpv.exe",
        TOOLS_SRC / "JP_ANNOTATOR" / "JP_ANNOTATOR.exe",
        TOOLS_SRC / "LocalASR" / "cohere" / "transcribe_cpp" / "__init__.py",
        TOOLS_SRC / "LocalASR" / "cpu" / "whisper-server.exe",
        ROOT / "词典",
        ROOT / "Anki模板",
    ]
    if include_ocr:
        required += [
            TOOLS_SRC / "LocalOCR" / "runtime" / "python.exe",
            TOOLS_SRC / "LocalOCR" / "CrispEmbed" / "models" / "glm-ocr-q8_0.gguf",
        ]
    if include_cuda:
        required.append(TOOLS_SRC / "LocalASR" / "cuda" / "whisper-server.exe")
    if include_models:
        required += [
            TOOLS_SRC / "LocalASR" / "models" / "ggml-large-v3.bin",
            TOOLS_SRC / "LocalASR" / "models" / "cohere-transcribe-2.0-Q8_0.gguf",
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

    # pyinstaller creates ROOT/build; keep dist/SubtitleLearn as the only deliverable.
    for path in (DIST, ROOT / "build"):
        try:
            remove_path(path)
        except PermissionError as exc:
            raise RuntimeError(f"无法清理 {path}：{exc}。请先关闭正在运行的 SubtitleLearn / mpv。") from exc

    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        str(ROOT / "SubtitleLearn.spec"), "--distpath", str(DIST_ROOT),
    ]
    say("[build] " + " ".join(command))
    started = time.monotonic()
    result = subprocess.run(command, cwd=str(ROOT), text=True, encoding="utf-8",
                            errors="replace")
    if result.returncode != 0:
        raise RuntimeError(f"PyInstaller 失败，退出码 {result.returncode}")
    if not (DIST / "SubtitleLearn.exe").is_file():
        raise RuntimeError("PyInstaller 输出中没有 SubtitleLearn.exe")
    say(f"[build] PyInstaller 完成，用时 {time.monotonic() - started:.0f}s")


def copy_runtime_packs(include_ocr: bool = False, include_cuda: bool = False,
                       include_models: bool = False) -> None:
    TOOLS_DST.mkdir(parents=True, exist_ok=True)

    copy_tree(
        TOOLS_SRC / "JP_ANNOTATOR", TOOLS_DST / "JP_ANNOTATOR",
        ("context_rules.txt", "replacement_rules.txt"),
    )

    if include_ocr:
        copy_tree(
            TOOLS_SRC / "LocalOCR", TOOLS_DST / "LocalOCR",
            ("ocr_projects",),
        )
        (TOOLS_DST / "LocalOCR" / "ocr_projects").mkdir(
            parents=True, exist_ok=True)

    asr_ignore: list[str] = []
    if not include_cuda:
        asr_ignore.append("cuda")
    if not include_models:
        asr_ignore += ["*.bin", "*.gguf"]
    copy_tree(TOOLS_SRC / "LocalASR", TOOLS_DST / "LocalASR",
              tuple(asr_ignore))
    (TOOLS_DST / "LocalASR" / "models").mkdir(parents=True, exist_ok=True)
    if not include_models:
        readme = TOOLS_DST / "LocalASR" / "models" / "README.txt"
        readme.write_text(
            "本地 ASR 模型未放入分发包；请把 ggml-*.bin 或 *.gguf 放到此目录。\n",
            encoding="utf-8",
        )

    for name in ("词典", "Anki模板"):
        copy_tree(ROOT / name, DIST / name)

    for name in ("README.md", "LICENSE"):
        src = ROOT.parent / name
        if src.is_file():
            shutil.copy2(src, DIST / name)

    manual = ROOT / "软件使用说明.txt"
    if manual.is_file():
        shutil.copy2(manual, DIST / manual.name)

    # The old package always had an empty runtime temp folder; keeping it
    # avoids first-run writes failing on read-only install locations.
    (DIST / "_temp").mkdir(parents=True, exist_ok=True)

    # Optional entry to the old project-library main program. Default exe
    # startup remains editor-only so a normal start never opens both windows.
    # Use a VBS launcher (wscript) instead of a .bat: a .bat necessarily
    # creates a console window that flashes briefly before closing.
    old_launcher = DIST / "启动SubtitleLearn项目库.bat"
    if old_launcher.exists():
        old_launcher.unlink()
    launcher = DIST / "启动SubtitleLearn项目库.vbs"
    with launcher.open("w", encoding="ascii", newline="") as stream:
        stream.write(
            "' Launch SubtitleLearn project library without a console window.\r\n"
            "Option Explicit\r\n"
            "Dim fso, sh, baseDir, exePath\r\n"
            "Set fso = CreateObject(\"Scripting.FileSystemObject\")\r\n"
            "Set sh = CreateObject(\"WScript.Shell\")\r\n"
            "baseDir = fso.GetParentFolderName(WScript.ScriptFullName)\r\n"
            "exePath = fso.BuildPath(baseDir, \"SubtitleLearn.exe\")\r\n"
            "sh.CurrentDirectory = baseDir\r\n"
            "sh.Run \"\"\"\" & exePath & \"\"\" --main\", 1, False\r\n"
        )


def sanitize() -> None:
    say("[clean] 清理个人数据与运行缓存...")
    # JP annotator personal rules.
    for base in (DIST / "tools" / "JP_ANNOTATOR",):
        for name in ("context_rules.txt", "replacement_rules.txt"):
            for path in (base / name, base / "_internal" / name):
                if path.exists():
                    remove_path(path)

    ocr_dir = DIST / "tools" / "LocalOCR"
    if ocr_dir.exists():
        ocr_projects = ocr_dir / "ocr_projects"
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


def verify(include_ocr: bool = False, include_cuda: bool = False,
           include_models: bool = False) -> None:
    say("[verify] 检查打包结果...")
    required = [
        DIST / "SubtitleLearn.exe",
        DIST / "tools" / "JP_ANNOTATOR" / "JP_ANNOTATOR.exe",
        DIST / "tools" / "LocalASR" / "cohere" / "transcribe_cpp" / "__init__.py",
        DIST / "tools" / "LocalASR" / "cpu" / "whisper-server.exe",
        DIST / "词典",
        DIST / "Anki模板",
    ]
    optional = [
        (include_ocr, DIST / "tools" / "LocalOCR" / "runtime" / "python.exe",
         "LocalOCR"),
        (include_cuda, DIST / "tools" / "LocalASR" / "cuda" / "whisper-server.exe",
         "LocalASR CUDA"),
        (include_models, DIST / "tools" / "LocalASR" / "models" / "ggml-large-v3.bin",
         "LocalASR models"),
        (include_models,
         DIST / "tools" / "LocalASR" / "models" / "cohere-transcribe-2.0-Q8_0.gguf",
         "LocalASR models"),
    ]
    required += [path for enabled, path, _name in optional if enabled]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise RuntimeError("打包结果缺少文件：\n" + "\n".join(missing))

    unexpected = [
        path for enabled, path, _name in optional
        if not enabled and path.exists()
    ]
    if unexpected:
        raise RuntimeError(
            "精简包中出现了未启用的可选组件：\n" +
            "\n".join(str(path) for path in unexpected)
        )

    total = sum(p.stat().st_size for p in DIST.rglob("*") if p.is_file())
    say(f"[verify] 运行组件完整；分发包体积 {total / (1024 ** 3):.2f} GB")
    say(f"[verify] 输出目录: {DIST}")


def ensure_jp_annotator() -> None:
    """确保 tools/JP_ANNOTATOR 存在；缺失时从 jp_annotator 源码重建。"""
    exe = TOOLS_SRC / "JP_ANNOTATOR" / "JP_ANNOTATOR.exe"
    if exe.is_file():
        return
    script = ROOT / "build_jp_annotator.py"
    if not script.is_file():
        raise RuntimeError(f"缺少 {exe}，且找不到构建脚本 {script}")
    say("[jp] tools/JP_ANNOTATOR 缺失，先运行 build_jp_annotator.py 重建 ...")
    result = subprocess.run([sys.executable, str(script)], cwd=str(ROOT))
    if result.returncode != 0 or not exe.is_file():
        raise RuntimeError(
            "JP_ANNOTATOR 重建失败，请先运行 一键打包.bat 或 "
            "video_subtitle_app\\build_jp_annotator.py")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build SubtitleLearn legacy editor")
    parser.add_argument("--with-ocr", action="store_true",
                        help="把 LocalOCR 组件和 OCR 模型放入分发包")
    parser.add_argument("--with-cuda", action="store_true",
                        help="把 LocalASR CUDA 运行库放入分发包")
    parser.add_argument("--with-models", action="store_true",
                        help="把本地 Whisper/Cohere ASR 模型放入分发包")
    parser.add_argument("--full", action="store_true",
                        help="等同同时开启 --with-ocr --with-cuda --with-models")
    parser.add_argument("--lean", action="store_true",
                        help=argparse.SUPPRESS)  # 旧参数；默认已经精简
    args = parser.parse_args(argv)
    include_ocr = bool(args.with_ocr or args.full)
    include_cuda = bool(args.with_cuda or args.full)
    include_models = bool(args.with_models or args.full)
    try:
        import PyInstaller  # noqa: F401
    except Exception:
        say("[error] 缺少 PyInstaller，请在 .venv 中安装 requirements.txt")
        return 1
    try:
        ensure_jp_annotator()
        check_sources(include_ocr, include_cuda, include_models)
        build()
        copy_runtime_packs(include_ocr, include_cuda, include_models)
        sanitize()
        verify(include_ocr, include_cuda, include_models)
        if not (include_ocr or include_cuda or include_models):
            say("[done] SubtitleLearn 基础包打包完成（旧版打包策略：不含 OCR/CUDA/ASR 模型）")
        else:
            say("[done] SubtitleLearn 打包完成")
        return 0
    except Exception as exc:
        say(f"[error] {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
