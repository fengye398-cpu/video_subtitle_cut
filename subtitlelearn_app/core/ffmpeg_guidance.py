# -*- coding: utf-8 -*-
"""统一的 FFmpeg 缺失提示文案。"""
from __future__ import annotations

import tkinter as tk
import webbrowser

FFMPEG_DOWNLOAD_URL = "https://ffmpeg.org/download.html"


def ffmpeg_install_guide(missing_tools=None) -> str:
    missing = [str(x) for x in (missing_tools or []) if str(x).strip()]
    if missing:
        head = "未检测到以下 FFmpeg 工具：\n" + "\n".join(f"  - {x}" for x in missing)
    else:
        head = "未检测到 FFmpeg 三件套。"
    return f"""[错误] {head}

SubtitleLearn 需要 FFmpeg 三件套：
  - ffmpeg.exe   视频/音频转码、切割、压制
  - ffprobe.exe  读取媒体时长、轨道和编码信息
  - ffplay.exe   备用音频/视频播放

[提示] 解决方案：
1. 下载 FFmpeg：{FFMPEG_DOWNLOAD_URL}
2. 解压到任意目录
3. 将解压目录下的 bin 文件夹加入系统 PATH
   例如：C:\\ffmpeg\\bin
4. 重启 SubtitleLearn

[提示] 验证安装：
在命令行分别运行：
  ffmpeg -version
  ffprobe -version
  ffplay -version
三条都显示版本信息才算配置完成。"""


def show_ffmpeg_missing(parent=None, title="FFmpeg环境配置", missing_tools=None):
    """Simplified FFmpeg missing prompt, matching the compact legacy dialog."""
    from tkinter import messagebox
    from core import diag_log

    message = (
        "检测到FFmpeg未正确配置\n\n"
        "SubtitleLearn需要FFmpeg来处理视频和音频文件。\n\n"
        "请按照以下步骤配置FFmpeg：\n"
        "1. 下载FFmpeg并解压到任意目录\n"
        "2. 将FFmpeg的bin目录添加到系统环境变量PATH中\n"
        "3. 重启应用程序\n\n"
        "是否现在打开FFmpeg下载页面？"
    )
    try:
        if messagebox.askyesno(title, message, icon="warning", parent=parent):
            webbrowser.open(FFMPEG_DOWNLOAD_URL)
    except Exception:
        pass
    try:
        diag_log.log(f"{title}: show ffmpeg guide", tag="TOOL")
    except Exception:
        pass
    return None
