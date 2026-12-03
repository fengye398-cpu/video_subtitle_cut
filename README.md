# SubtitleLearn

面向外语学习的视频字幕检索、定位、切片段与导出工具。

通过字幕全文搜索、时间区间过滤、片段播放和导出，帮助用户快速找到需要反复精听、跟读或整理的内容。

[![GitHub](https://img.shields.io/badge/GitHub-video__subtitle__cut-181717?logo=github)](https://github.com/fengye398-cpu/video_subtitle_cut)

- GitHub 仓库：<https://github.com/fengye398-cpu/video_subtitle_cut>
- 运行平台：Windows 10 / 11
- 当前版本：2.5.3
- Python 版本：3.10.10

## 功能简介

- 导入视频、字幕，建立本地项目库。
- 字幕全文搜索：模糊、精确、正则。
- 字幕上下文扩展：显示匹配行前后字幕。
- 时间区间过滤和字幕时长过滤。
- 单片段、连续片段播放，支持重复次数。
- 字幕编辑器：查找、上下文、时间轴、波形、跟读练习。
- 视频片段导出、字幕导出、跨项目合并。
- 本地 Whisper 离线语音识别：运行库需自行准备，模型用户自行导入。
- 编辑器导出方式：片段切割、连续切割、跟读模式。
- 日语注音工具 JP_ANNOTATOR。
- MPV 悬浮播放器，支持独立窗口位置记忆。

## 参考开源项目与致谢

本项目在实现和设计过程中参考了以下开源项目，感谢这些项目的作者与贡献者：

1. [Whisper-api-Launcher](https://github.com/LF12306/Whisper-api-Launcher)
   - 本地 Whisper 服务启动、进程管理和 API 封装的参考。
2. [Fushi](https://github.com/hajisensai/Fushi)
   - 日语学习、字幕浏览与交互设计的参考。
3. [Yomitan](https://github.com/yomidevs/yomitan)
   - 词典格式、词条结构和查词交互的参考；本项目支持导入 Yomitan 词典。
4. [Aegisub](https://github.com/TypesettingTools/Aegisub)
   - 字幕编辑、时间轴调整和 ASS 字幕工作流的参考。

以上项目由各自作者维护，版权归原作者所有。本项目参考这些项目的思路、格式和交互方式；相关代码、词典数据和资源的再分发请遵循各项目自己的许可证。

同时感谢 FFmpeg、mpv、Python、Tkinter、PyInstaller 等开源或开放组件提供的运行基础。

## 环境要求

| 组件 | 要求 |
| --- | --- |
| 操作系统 | Windows 10 / 11 64 位 |
| Python | 3.10.10（推荐） |
| Git | 用于克隆仓库 |
| FFmpeg | ffmpeg.exe、ffprobe.exe、ffplay.exe |
| MPV | mpv.exe，放在 `video_subtitle_app\mpv\` |

## 从 GitHub 克隆并安装

### 1. 克隆仓库（含 Git LFS 资源）

仓库使用 Git LFS 保存 `mpv.exe`、LocalASR 运行库和日语词典数据库。先安装 Git LFS，再克隆：

```powershell
git lfs install
git clone https://github.com/fengye398-cpu/video_subtitle_cut.git
cd video_subtitle_cut
git lfs pull
```

> 如果克隆后 `video_subtitle_app\mpv\mpv.exe` 或词典文件只有几百字节，说明 LFS 没有拉取，执行 `git lfs pull` 即可。

### 2. 创建虚拟环境

在仓库根目录执行：

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

如果 PowerShell 禁止执行脚本，可以改用：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

也可以直接使用虚拟环境里的 Python，不必激活：

```powershell
.\.venv\Scripts\python.exe --version
```

### 3. 安装依赖

仓库根目录提供了完整的依赖清单：

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements-all.txt
```

如果下载速度慢，可以使用国内镜像：

```powershell
python -m pip install -r requirements-all.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

> `video_subtitle_app\requirements.txt` 是主程序的精简依赖；从源码完整运行和打包时，请使用仓库根目录的 `requirements-all.txt`。
>
> `requirements-all.txt` 已包含主程序和注音工具的完整依赖。
> 播放器使用自带的 `mpv.exe` + JSON IPC，不需要 `python-mpv`，也不需要 `libmpv`。
> `opencv-python` 只是可选的源码校验依赖；不安装时 OpenCV 校验会自动跳过。

## 配置 FFmpeg

FFmpeg 不随源码仓库提交。把下面三个文件放到：

```text
video_subtitle_app\
├─ ffmpeg.exe
├─ ffprobe.exe
└─ ffplay.exe
```

也可以把 FFmpeg 的 `bin` 目录加入系统 `PATH`。

检查是否可用：

```powershell
ffmpeg -version
ffprobe -version
ffplay -version
```

说明：

- 优先使用与程序同目录的 FFmpeg。
- 程序已统一隐藏 FFmpeg/FFprobe 的控制台窗口；`ffplay` 播放窗口仍会显示。
- 推荐使用项目验证过的 FFmpeg 版本，不同版本可能影响剪切速度或编码兼容性。

## 配置 MPV

MPV 可执行文件体积较大，GitHub 仓库可能不直接包含 `mpv.exe`。

请保证目录结构为：

```text
video_subtitle_app\
└─ mpv\
   ├─ mpv.exe
   ├─ mpv.com
   ├─ d3dcompiler_43.dll
   └─ portable_config\
```

如果仓库提供了 `mpv.zip`：

1. 解压 `mpv.zip`。
2. 把解压后的内容放入 `video_subtitle_app\mpv\`。
3. 确认 `video_subtitle_app\mpv\mpv.exe` 存在。

程序启动时会自动检查 MPV。缺少 MPV 时，导入和编辑功能仍可使用，但播放相关功能不可用。

## 从源码运行

在仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe .\video_subtitle_app\main.py
```

也可以先激活虚拟环境，再执行：

```powershell
cd video_subtitle_app
..\.venv\Scripts\python.exe main.py
```

首次启动会在用户目录创建配置、数据库和日志。

日志位置：

```text
C:\Users\<用户名>\.video_subtitle_app\logs\SubtitleLearn_debug.log
```

## 打包为 Windows 程序

### 一键打包

在仓库根目录双击或执行：

```powershell
.\一键打包.bat
```

脚本会：

1. 检查 `.venv\Scripts\python.exe`。
2. 清理旧的 `dist` 和构建缓存。
3. 打包主程序 `SubtitleLearn.exe`。
4. 打包注音工具 `JP_ANNOTATOR.exe`。
5. 检查主程序、注音工具和关于页图片是否齐全。

打包完成后，分发整个目录：

```text
video_subtitle_app\dist\SubtitleLearn\
```

主程序：

```text
video_subtitle_app\dist\SubtitleLearn\SubtitleLearn.exe
```

注音工具：

```text
video_subtitle_app\dist\SubtitleLearn\tools\JP_ANNOTATOR\JP_ANNOTATOR.exe
```

### 手动执行打包脚本

如果不想使用批处理，也可以在仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe .\video_subtitle_app\build_config.py
.\.venv\Scripts\python.exe .\video_subtitle_app\build_jp_annotator.py
```

### 打包注意事项

- 必须在仓库根目录的 `.venv` 环境中打包。
- 打包前关闭正在运行的 `SubtitleLearn.exe`，否则 `dist` 可能被占用。
- 不要把 `.venv`、`build`、`dist` 提交到 Git。
- FFmpeg 默认不打包进程序；首次运行由用户配置。
- 分发时请分发整个 `dist\SubtitleLearn` 文件夹，不要只复制单个 exe。

## 目录结构

```text
video_subtitle_cut\
├─ .venv\                         # 本地虚拟环境，不提交
├─ requirements-all.txt           # 完整依赖
├─ 一键打包.bat                    # 主程序 + 注音工具打包
└─ video_subtitle_app\
   ├─ main.py                     # 主程序入口
   ├─ build_config.py             # 主程序打包配置
   ├─ build_jp_annotator.py       # 注音工具打包配置
   ├─ requirements.txt            # 主程序精简依赖
   ├─ config\                     # 配置
   ├─ core\                       # 播放器、导出、字幕处理
   ├─ database\                   # SQLite 数据访问
   ├─ ui\                         # 主界面、编辑器、对话框
   ├─ jp_annotator\               # 注音工具
   ├─ icons\                      # 图标和关于页图片
   ├─ mpv\                        # MPV 播放器
   └─ dist\                       # 打包输出，不提交
```

## 字幕时长过滤怎么填

“开始时间 / 结束时间”是视频位置，不是片段时长。

查片段时长小于等于 2 秒，请在**搜索框**输入：

```text
<=00:00:02,000
```

然后点击“搜索”。

其他示例：

```text
<00:00:02,000                  # 小于 2 秒
<=00:00:02,000                 # 小于等于 2 秒
>00:00:01,000 <=00:00:02,000   # 1 到 2 秒之间
```

格式固定为：

```text
HH:MM:SS,mmm
```

时间区间输入框用于按视频中的时间位置筛选，例如第 10 秒到第 20 秒。

## 常见问题

### 启动提示找不到 FFmpeg

确认下面三个文件存在，或把 FFmpeg 加入 `PATH`：

```text
video_subtitle_app\ffmpeg.exe
video_subtitle_app\ffprobe.exe
video_subtitle_app\ffplay.exe
```

### 播放没有声音或没有窗口

确认：

```text
video_subtitle_app\mpv\mpv.exe
```

存在，并且没有被杀毒软件隔离。

### 双击片段不能播放

- 单击只选中片段。
- 双击片段才会播放。
- 右键菜单中的“播放视频”也可以播放选中片段。
- 如果字幕编辑器占用了播放器，请先关闭编辑器或从编辑器返回项目库。

### 打包时报 dist 被占用

关闭正在运行的 `SubtitleLearn.exe`、`mpv.exe` 和相关进程后重新打包。

### 首次打开下拉框显示空白

项目已对主要下拉框和输入框做首次显示同步。如果仍然出现，请附上日志：

```text
C:\Users\<用户名>\.video_subtitle_app\logs\SubtitleLearn_debug.log
```

## 项目主页

如果这个项目对你有帮助，欢迎访问仓库、Star 或分享给需要的人：

<https://github.com/fengye398-cpu/video_subtitle_cut>

本项目不提供私人联系方式或邮箱订阅；更新和问题反馈请通过 GitHub Issues 进行。

问题反馈：<https://github.com/fengye398-cpu/video_subtitle_cut/issues>

## 支持项目

如果 SubtitleLearn 帮你节省了时间、减少了重复劳动，欢迎自愿支持项目。金额随意，不打赏也完全不影响任何功能。

开源仓库不内置个人收款码；如需支持，请通过 GitHub 仓库主页或 Issues 联系。也请尊重互联网开源精神，不要向别人收取所谓的“软件资料收集费用”。

感谢你的支持。

## 贡献

1. Fork 仓库。
2. 创建功能分支。
3. 提交改动并说明测试范围。
4. 发起 Pull Request。

提交前请至少确认：

```text
程序可以启动
改动涉及的界面/功能可以正常使用
没有把 .venv、dist、build 和本地数据库提交进去
```

## 许可证

仓库尚未附带独立的 LICENSE 文件。上传开源前，请根据实际意愿补充许可证；在补充之前，请勿默认视为可自由再分发。

- 本地 ASR 运行库另存于 `runtime_packs/`：`LocalASR-CPU.zip`、`LocalASR-CUDA.zip`（不含模型）。
