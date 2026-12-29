#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
独立提取 MKV / MP4 / TS 等视频中的 HDMV PGS 图形字幕，输出为 .sup 文件。

说明：
- 这是“原始图形字幕提取”，不是 OCR，不会生成 SRT/ASS 文本字幕。
- 仅使用 Python 标准库和系统已有的 ffmpeg/ffprobe，不依赖 SubtitleLearn。
- 输出 .sup 可交给 Subtitle Edit、PgsToSrt 等工具继续做 OCR。

用法：
    python extract_pgs_tracks.py "视频.mkv"
    python extract_pgs_tracks.py "视频.mkv" -o "输出目录"
    python extract_pgs_tracks.py "视频.mkv" --force
    python extract_pgs_tracks.py            # 没有参数时弹出文件选择框

依赖：
    ffmpeg、ffprobe 必须在 PATH 中，或通过 --ffmpeg / --ffprobe 指定。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


try:
    # 让脚本在重定向输出、PowerShell 或 UTF-8 终端中都能正确显示中文。
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def pick_video() -> str | None:
    """没有命令行参数时，弹出一个选择视频的窗口。"""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        path = filedialog.askopenfilename(
            title="选择包含 PGS 字幕的视频",
            filetypes=[
                ("视频文件", "*.mkv *.mp4 *.mka *.ts *.m2ts"),
                ("所有文件", "*.*"),
            ],
        )
        root.destroy()
        return path or None
    except Exception as exc:
        print(f"[错误] 无法打开文件选择框：{exc}")
        return None


def find_executable(name: str, override: str | None = None) -> str:
    """查找 ffmpeg / ffprobe。"""
    if override:
        path = Path(override).expanduser()
        if path.is_file():
            return str(path)
        raise FileNotFoundError(f"找不到 {name}：{path}")

    env_name = name.upper()
    env_path = os.environ.get(env_name)
    if env_path and Path(env_path).is_file():
        return env_path

    found = shutil.which(name)
    if found:
        return found

    # 兼容常见部署位置；找不到时让用户通过 --ffmpeg / --ffprobe 指定。
    common_dirs = [
        Path(r"D:\ffmpeg\bin"),
        Path(r"C:\ffmpeg\bin"),
        Path(r"C:\Program Files\ffmpeg\bin"),
    ]
    suffix = ".exe" if os.name == "nt" else ""
    for directory in common_dirs:
        candidate = directory / f"{name}{suffix}"
        if candidate.is_file():
            return str(candidate)

    raise FileNotFoundError(
        f"找不到 {name}。请安装 FFmpeg 并把它加入 PATH，"
        f"或使用 --{name} 指定完整路径。"
    )


def probe_subtitle_streams(video: Path, ffprobe: str) -> list[dict]:
    cmd = [
        ffprobe,
        "-v", "error",
        "-select_streams", "s",
        "-show_entries",
        "stream=index,codec_name,codec_long_name:stream_tags=language,title",
        "-of", "json",
        str(video),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe 检测字幕失败：\n{proc.stderr.strip()}")
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"无法解析 ffprobe 输出：{exc}") from exc
    return data.get("streams", [])


def extract_tracks(
    video: Path,
    streams: list[dict],
    out_dir: Path,
    ffmpeg: str,
    force: bool,
) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    failed = 0
    pgs_streams = [s for s in streams if s.get("codec_name") == "hdmv_pgs_subtitle"]

    if not pgs_streams:
        print("\n未找到 HDMV PGS 图形字幕轨道。")
        other = [s.get("codec_name", "?") for s in streams]
        if other:
            print("检测到的其他字幕编码：" + ", ".join(other))
        return 0

    print(f"\n共发现 {len(pgs_streams)} 条 PGS 字幕轨道：")
    for ordinal, stream in enumerate(pgs_streams, 1):
        index = int(stream["index"])
        tags = stream.get("tags") or {}
        lang = str(tags.get("language") or "").strip()
        title = str(tags.get("title") or "").strip()
        info = f"language={lang or '未知'}"
        if title:
            info += f", title={title}"
        print(f"  PGS 轨道 {ordinal - 1}（流索引 {index}）: {info}")

    print(f"\n输出目录：{out_dir}")
    for ordinal, stream in enumerate(pgs_streams):
        index = int(stream["index"])
        output = out_dir / f"track{ordinal:02d}_stream{index:02d}.sup"

        if output.exists() and not force:
            print(f"[跳过] 已存在：{output.name}（用 --force 覆盖）")
            continue

        cmd = [
            ffmpeg,
            "-nostdin",
            "-hide_banner",
            "-loglevel", "error",
            "-y",
            "-i", str(video),
            "-map", f"0:{index}",
            "-c:s", "copy",
            "-f", "sup",
            str(output),
        ]
        print(f"[提取] 轨道 {ordinal}（流索引 {index}） -> {output.name} ...")
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except Exception as exc:
            print(f"[失败] 无法启动 ffmpeg：{exc}")
            failed += 1
            continue

        if proc.returncode != 0 or not output.is_file() or output.stat().st_size == 0:
            print(f"[失败] 轨道 {ordinal}（流索引 {index}）")
            if proc.stderr.strip():
                print("       " + proc.stderr.strip().replace("\n", "\n       "))
            failed += 1
        else:
            size_mb = output.stat().st_size / (1024 * 1024)
            print(f"[成功] {output.name}（{size_mb:.2f} MB）")

    if failed:
        print(f"\n完成，但有 {failed} 条轨道提取失败。")
        return 1

    print(
        f"\n完成：{len(pgs_streams)} 条 PGS 轨道已处理。\n"
        "提示：.sup 是图形字幕；如需可编辑的 SRT/ASS，请继续用 OCR 工具转换。"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="提取视频中的 HDMV PGS 图形字幕为 .sup 文件（不含 OCR）。"
    )
    parser.add_argument("video", nargs="?", help="视频文件路径；省略时弹出文件选择框")
    parser.add_argument("-o", "--output-dir", help="输出目录；默认在视频旁创建 <视频名>_PGS")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的 .sup 文件")
    parser.add_argument("--ffmpeg", help="ffmpeg.exe 的完整路径")
    parser.add_argument("--ffprobe", help="ffprobe.exe 的完整路径")
    args = parser.parse_args(argv)

    raw_path = args.video or pick_video()
    if not raw_path:
        print("未选择视频文件。")
        return 1

    video = Path(raw_path).expanduser()
    if not video.is_file():
        print(f"[错误] 视频文件不存在：{video}")
        return 1

    try:
        ffmpeg = find_executable("ffmpeg", args.ffmpeg)
        ffprobe = find_executable("ffprobe", args.ffprobe)
    except FileNotFoundError as exc:
        print(f"[错误] {exc}")
        return 1

    try:
        streams = probe_subtitle_streams(video, ffprobe)
    except Exception as exc:
        print(f"[错误] {exc}")
        return 1

    print(f"视频：{video}")
    print(f"字幕流总数：{len(streams)}")
    for ordinal, stream in enumerate(streams):
        codec = stream.get("codec_name", "?")
        index = stream.get("index", "?")
        tags = stream.get("tags") or {}
        lang = tags.get("language") or "未知"
        title = tags.get("title") or ""
        extra = f" / {title}" if title else ""
        print(f"  轨道 {ordinal}（流索引 {index}）：{codec}，语言={lang}{extra}")

    out_dir = (
        Path(args.output_dir).expanduser()
        if args.output_dir
        else video.parent / f"{video.stem}_PGS"
    )
    return extract_tracks(video, streams, out_dir, ffmpeg, args.force)


if __name__ == "__main__":
    sys.exit(main())
