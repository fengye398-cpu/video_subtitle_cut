# SubtitleLearn · 精听任何外语的字幕编辑器

**Open-source subtitle editor for language learning** — subtitle search, sentence-by-sentence shadowing, dictionary lookup, Anki export, MPV playback, and enhanced offline speech recognition with Cohere Transcribe 2.0.

**开源、免费、Windows 字幕编辑器** — 字幕搜索、逐句精听、跟读、Yomitan / MDX 查词、Anki 制卡、MPV 播放，以及本地 Cohere Transcribe 2.0 增强语音识别。

[![License: GPL-3.0](https://img.shields.io/badge/License-GPL--3.0-blue.svg)](LICENSE)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D4.svg)](#-快速开始--quick-start)
[![Python 3.10](https://img.shields.io/badge/Python-3.10.10-3776AB.svg?logo=python&logoColor=white)](#-快速开始--quick-start)

<p align="center">
  <a href="docs/images/cover-16x9.png">
    <img src="docs/images/cover-16x9.png"
         alt="SubtitleLearn 16:9 cover — open-source subtitle editor for language learning, subtitle search, shadowing, dictionary lookup and Anki"
         width="100%">
  </a>
</p>

<p align="center">
  <b>精听任何外语 · 一句一句，听懂每一句</b><br>
  <sub>美剧 · 日剧 · 动漫 · 播客 · 公开课，都适用</sub>
</p>

---

## 🎬 视频教程 / Video tutorials

| 内容 | 链接 |
|---|---|
| 新手完整教程 | [Bilibili · BV1VM1dz5EKU](https://www.bilibili.com/video/BV1VM1dz5EKU/) |
| 功能与使用教程 | [Bilibili · BV13Us2zYEyb](https://www.bilibili.com/video/BV13Us2zYEyb/) |
| 参考视频 / 灵感来源 | [Bilibili · BV1Ba41187cP](https://www.bilibili.com/video/BV1Ba41187cP/) |

> 如果视频对你有帮助，欢迎点个赞或收藏；这会让更多正在学外语的人搜到这个项目。

---

## 🎬 真实录屏演示 / Demo

以下四段均为实际运行 SubtitleLearn、加载英文影视剧视频与双语字幕的逐帧屏幕录制（非合成动画），演示如何借助字幕进行影视剧精听与跟读学外语。

**1. 影视剧精听：双语对照 → 单语 → 无字幕盲听 → 逐句跳转**

![影视剧精听真实录屏](docs/images/demo-integrated.gif)

[下载 MP4](docs/images/demo-integrated.mp4)

按 `5` 全部显示（双语）、`6` 只看原文、`0` 全部隐藏（无字幕），点击字幕行即可跳转并对齐波形 A/B 点；右侧常驻字幕列表、查词助手、网页 AI、学习笔记。

**2. 字幕行循环与跟读循环（逐句精听 / 影子跟读）**

![字幕行循环与跟读循环真实录屏](docs/images/demo-loop.gif)

[下载 MP4](docs/images/demo-loop.mp4)

`Ctrl+L` 开关字幕行循环，反复播放当前句（状态栏显示第几遍与 A/B 时间）；`Ctrl+Shift+L` 开关跟读循环，按「播放 3 次/句 + 停顿 1.5×本句时长」逐句推进，留出跟读时间。循环次数、停顿时长等均可在 设置 → 播放 中调整。

**3. 波形时间轴四套配色实时切换（暗绿波形 / 纸面浅色 / 墨蓝夜色 / 绛紫夜色）**

![四套配色实时切换录屏](docs/images/demo-themes.gif)

[下载 MP4](docs/images/demo-themes.mp4)

**4. 音标显示 → 查词助手查单词 → 勾选提示词后问 AI**

![音标、查词与提示词问 AI 真实录屏](docs/images/demo-ruby-lookup-ai.gif)

[下载 MP4](docs/images/demo-ruby-lookup-ai.mp4)

按 `9` 开启音标显示，原句上方标注音标；打开查词助手后双击句中单词（如 `outside`）查看释义与 LDOCE5++ 词典；切到 AI 页，在「提示词」面板勾选规则后点「问 AI」带入原句、「发送」即按模板输出分块、音标、直译与意译。

> 演示视频素材仅用于功能展示，界面与功能以实际软件为准。

---

## 📥 资源下载 / Downloads

| 资源 | 链接 |
|---|---|
| 最新完整包（主程序，`SubtitleLearn.V2.7.8.zip`） | [下载 zip](https://github.com/fengye398-cpu/video_subtitle_cut/releases/download/SubtitleLearn.V2.7.8/SubtitleLearn.V2.7.8.zip) · [Release 说明](https://github.com/fengye398-cpu/video_subtitle_cut/releases/tag/SubtitleLearn.V2.7.8) |
| 百度网盘：词典、模型、LocalASR 运行库（提取码：`free`） | [pan.baidu.com/s/1Un4SQc92BP6OpIRyvJLYWQ?pwd=free](https://pan.baidu.com/s/1Un4SQc92BP6OpIRyvJLYWQ?pwd=free) |
| Whisper GGML 模型 | [huggingface.co/ggerganov/whisper.cpp/tree/main](https://huggingface.co/ggerganov/whisper.cpp/tree/main) |
| Cohere Transcribe 2.0 GGUF 模型 | [huggingface.co/handy-computer/cohere-transcribe-2.0-gguf](https://huggingface.co/handy-computer/cohere-transcribe-2.0-gguf) |
| LocalASR CUDA 运行库（可选，`LocalASR-CUDA.zip`） | [下载 zip](https://github.com/fengye398-cpu/video_subtitle_cut/releases/download/SubtitleLearnv2.5.4/LocalASR-CUDA.zip) |
| 硬字幕 OCR 组件（可选，`SubtitleLearn-OCR-Component-0.1.2.zip`） | [下载 zip](https://github.com/fengye398-cpu/video_subtitle_cut/releases/download/SubtitleLearnv2.7.7/SubtitleLearn-OCR-Component-0.1.2.zip) · [SHA256](https://github.com/fengye398-cpu/video_subtitle_cut/releases/download/SubtitleLearnv2.7.7/SubtitleLearn-OCR-Component-0.1.2.zip.sha256) |
| GLM-OCR 模型（Q8 默认 / F16 可选） | [huggingface.co/cstr/glm-ocr-crispembed-GGUF](https://huggingface.co/cstr/glm-ocr-crispembed-GGUF/tree/main) |
| FFmpeg 压缩包（可选，`ffmpeg_v6.1.2-27.zip`） | [下载 zip](https://github.com/fengye398-cpu/video_subtitle_cut/releases/download/SubtitleLearnv2.0.8/ffmpeg_v6.1.2-27.zip) |

> 下载后按软件内的模型/词典导入提示放置即可；模型文件不要改名。硬字幕 OCR 组件为可选独立组件，下载说明见下文“硬字幕 OCR 与硬字幕导出”。CUDA 运行库与 FFmpeg 压缩包同为可选补充：前者用于 `--with-cuda` 打包（解压到 `video_subtitle_app\tools\LocalASR\`，得到 `cuda\whisper-server.exe`），后者可自行解压后把 `ffmpeg.exe`、`ffprobe.exe` 配置给软件。上述可选组件版本未随 V2.7.8 变化，链接仍指向对应旧版本 Release。

---

## ✨ 为什么用 SubtitleLearn？ / Why SubtitleLearn?

- **不是只看字幕，而是把一句练透**：逐句播放、循环、跟读、录音对比。
  - Practice one sentence at a time: loop, shadow, record and compare.
- **查词不打断学习**：选中或悬停即可查 Yomitan / MDX 词典，支持日语和英语。
  - Look up Yomitan / MDX dictionaries without leaving the subtitle.
- **从字幕直接到 Anki**：选中字幕即可制卡，减少重复劳动。
  - Turn subtitles into Anki cards directly.
- **本地优先**：项目库、字幕、笔记、学习统计都在本地；Cohere / Whisper 离线识别不需要把音频上传到云端。
  - Local-first project library, notes and stats; offline Cohere / Whisper keeps audio on your machine.
- **完整工作流**：搜索字幕 → 定位片段 → 精听跟读 → 查词记笔记 → 导出视频/字幕/Anki。
  - Search → locate → shadow → look up → export video, subtitles or Anki cards.

---

## 🚀 核心功能 / Core features

| 中文 | English |
|---|---|
| 导入视频、字幕，建立本地项目库 | Import videos and subtitles into a local project library |
| 字幕全文搜索：模糊、精确、正则 | Full-text subtitle search: fuzzy, exact and regex |
| 时间区间、字幕时长过滤 | Filter by time range and subtitle duration |
| 单片段、连续片段、重复播放 | Play one clip, consecutive clips or repeated loops |
| 字幕编辑器：查找、上下文、时间轴、波形 | Subtitle editor with search, context, timeline and waveform |
| 音标校对：人工注音 / 删除注音 / 逐词修正，实时同步原文 | Ruby review with manual annotation, removal and per-word fixes |
| 字幕列表筛选、标记、只看未掌握；长句自动撑宽 | Subtitle list filters, marks, unmastered-only view and full-width long lines |
| 时间轴配色：暗绿波形 / 纸面浅色（偏好记忆） | Timeline themes: dark green waveform / light paper (remembered) |
| 逐句精听、跟读练习 | Sentence-by-sentence listening and shadowing |
| Yomitan / MDX 词典查词，日语 ruby，英语音标 | Yomitan / MDX lookup, Japanese ruby and English phonetics |
| 词频词典、词典分组、发音 | Frequency dictionaries, grouped results and audio |
| Anki 制卡、Word / JSON 笔记导出 | Anki card creation, Word / JSON note export |
| MPV 悬浮播放器、片段导出 | MPV floating player and clip export |
| Cohere Transcribe 2.0 增强模型（英语优先） | Cohere Transcribe 2.0 enhanced local ASR (English-first) |
| 硬字幕 OCR（可选外部组件，画面框选区域） | Optional hard-subtitle OCR with external component and manual region selection |
| 字幕压制：软字幕内封 / 硬字幕烧录（GPU/CPU） | Subtitle muxing: soft subtitle embed / hard burn-in (GPU/CPU) |
| 日语注音工具 JP_ANNOTATOR | Japanese annotation tool JP_ANNOTATOR |

**适合 / Made for:** 日语学习、英语学习、美剧、日剧、动漫、播客、公开课、影子跟读、精听训练、Anki 学习者。

**Keywords:** subtitle editor, subtitle search, language learning, Japanese learning, English learning, shadowing, Anki, Yomitan, MDX, MPV, Cohere Transcribe 2.0, Whisper, 字幕编辑器, 字幕搜索, 精听, 跟读, 日语, 英语, 单词卡.

---

## 🎙 Cohere Transcribe 2.0 增强模型 / Enhanced model

本版本把本地整片识别升级为 **Cohere Transcribe 2.0 GGUF**，并针对英语时间轴增加了真实停顿检测、句子分组和边界吸附。它取代 Whisper 成为英语整片识别的主路径；Whisper 只保留为日语可选补漏。

### 英语：推荐使用

```text
模型：cohere-transcribe-2.0-Q8_0.gguf（约 2.35 GB）
位置：tools\LocalASR\models\
设置：设置 → AI → 语音识别 → 本地模型
```

英语整片识别建议只选 Cohere，不要选 Whisper 作为主识别。

### 日语：暂不建议整片使用

日语全片识别尚未充分适配，不建议用本机工具直接生成整部日语视频字幕。日语只建议：

```text
短片段识别
已有字幕的辅助校对
外部工具生成后回本软件精听
```

Whisper 日语补漏仍保留，但它只是可选辅助，不代表日语全片质量。

### 安装 Cohere 运行库

源码仓库不提交约 54 MB 的 Cohere 运行库。首次从源码运行或打包前，任选一种：

**方式 A：一键准备（推荐）**

```powershell
.\准备Cohere运行库.bat
```

或：

```powershell
.\.venv\Scripts\python.exe prepare_cohere_runtime.py
```

脚本会依次尝试：

```text
现有 tools\LocalASR\cohere
本地 SubtitleLearn-Cohere-Pack.zip
当前虚拟环境已安装的 transcribe-cpp
pip install transcribe-cpp==0.6.0（需要网络）
```

**方式 B：手动解压 Release 运行库**

1. 打开 [GitHub Releases](https://github.com/fengye398-cpu/video_subtitle_cut/releases)，找到 **SubtitleLearnv2.7.2** 这一版。
2. 下载其中的 `SubtitleLearn-Cohere-Pack.zip`。
3. 解压到 `video_subtitle_app\tools\LocalASR\`，确保存在：

```text
video_subtitle_app\tools\LocalASR\cohere\transcribe_cpp\_native\transcribe.dll
```

运行库和模型都不随源码仓库提交；模型需要用户自行下载。

**方式 C：自己生成运行库包**

如果 `tools\LocalASR\cohere` 已经准备好，可以重新打包成 Release 用的压缩包：

```powershell
.\生成Cohere运行库包.bat
```

或：

```powershell
.\.venv\Scripts\python.exe video_subtitle_app\build_cohere_pack.py
```

输出为 `video_subtitle_app\SubtitleLearn-Cohere-Pack.zip`，结构为 `cohere\transcribe_cpp\...`，不包含模型和 `__pycache__`。`一键打包.bat` 不自动生成这个运行库包；它只负责主程序，以及构建前检查 Cohere 运行库是否已安装。

---

## 🧾 硬字幕 OCR 与硬字幕导出 / Hard-subtitle OCR and burn-in

### 硬字幕 OCR（可选组件）

硬字幕 OCR 是可选功能；缺少组件、模型或 FFmpeg 时只在状态栏提示，不影响其他功能。

1. 下载 [SubtitleLearn-OCR-Component-0.1.2.zip](https://github.com/fengye398-cpu/video_subtitle_cut/releases/download/SubtitleLearnv2.7.7/SubtitleLearn-OCR-Component-0.1.2.zip)（[SHA256](https://github.com/fengye398-cpu/video_subtitle_cut/releases/download/SubtitleLearnv2.7.7/SubtitleLearn-OCR-Component-0.1.2.zip.sha256)）。
2. 解压到 `SubtitleLearn\tools\LocalOCR`，或解压到任意目录后在 `设置 → 硬字幕 OCR → 选择组件目录` 中指定。
3. OCR 组件包含便携 Python、CrispEmbed、VideoSubFinder 和配置，不包含 GLM-OCR 模型和 FFmpeg。
4. 将 GLM-OCR 模型放到组件目录下的 `CrispEmbed\models\glm-ocr-q8_0.gguf`。
5. FFmpeg 使用 `HARDSUB_FFMPEG` / `FFMPEG_PATH` / `FFMPEG` 环境变量指向 `ffmpeg.exe`，或将其加入 PATH。

使用方式：打开一个字幕表为空的项目 → `工具 → 硬字幕 OCR` → 在 MPV 画面中框选字幕区域；选区带 8 个小圆点手柄，可拖框内移动、拖四边/四角缩放，鼠标靠近边/角或框内会显示缩放/移动光标；`Enter` 开始，`Esc` 取消。

OCR 组件和模型说明详见组件包内的 `README_SUBTITLELEARN.txt`。组件版本为 `0.1.2`，对应源码项目：[HardSubOCR v0.1.2](https://github.com/fengye398-cpu/HardSubOCR/releases/tag/v0.1.2)。

### OCR 模型下载

模型仓库（包含 Q8、F16 等文件）：[cstr/glm-ocr-crispembed-GGUF/tree/main](https://huggingface.co/cstr/glm-ocr-crispembed-GGUF/tree/main)

| 模型 | 大小 | 说明 |
| --- | ---: | --- |
| `glm-ocr-q8_0.gguf` | 约 1.18 GB | 当前默认；组件按此模型路径和名称进行检测。 |
| `glm-ocr-f16.gguf` | 约 2.58 GB | 高显存可选版本；精度/速度需自行验证，显存要求明显高于 Q8。 |

当前 OCR 组件默认只检查并加载 `CrispEmbed\models\glm-ocr-q8_0.gguf`。F16 目前未纳入默认加载路径和回归验证；直接放进 `models` 目录不会被组件自动识别，需要等组件增加模型选择/适配后再作为正式选项使用。官方模型仓库：[zai-org/GLM-OCR](https://huggingface.co/zai-org/GLM-OCR)。

### 硬字幕烧录

在 `字幕工具 → 字幕压制` 中选择视频和 SRT/ASS 字幕：

- **开始压制**：保持原功能，软字幕内封为 MKV；可用“替换模式”控制原有字幕轨。
- **右侧 `▾` → 硬字幕烧录**：把字幕直接烧录进画面，输出 MP4。
- 硬字幕默认使用 GPU 参数 `hevc_nvenc / preset p4 / CQ 29`；GPU/NVENC 不可用或编码失败时自动回退 CPU（`libx264 / preset veryfast / CRF 24`）。
- **参数设置**可分别调整 CPU 的 preset/CRF 和 GPU 的 preset/CQ，配置会持久保存。
- 处理中显示实际百分比和已用时间；完成后状态栏显示压制耗时（`HH:MM:SS`）。
- 完成后选择打开输出位置时，Windows 资源管理器会定位并选中输出文件。

硬字幕烧录需要 FFmpeg 带 `libass`/`subtitles` 滤镜，以及 `hevc_nvenc` 或 `libx264` 编码器。FFmpeg、模型和 OCR 组件均不随主源码仓库提交。

---

## 🧪 本机测试数据与配置参考 / Local OCR benchmark reference

以下数据来自 HardSubOCR 0.1.2 开发机，也是当前 OCR 组件的基础版本；用于对照硬件、测试素材和耗时，不是性能保证。

### 测试环境

```text
Windows 10 专业版 22H2（Build 19045，64 位）
Intel Core i5-11400H，6 核 12 线程
16GB 内存
NVIDIA GeForce RTX 3050 Laptop GPU，4GB 显存，驱动 621.47（Vulkan）
Samsung NVMe SSD（512GB）
便携 Python 3.10.10
CrispEmbed + GLM-OCR Q8
```

### T01–T10 回归样本

| 用例 | 语言 | 参考字幕 | 主要检查点 |
| --- | --- | ---: | --- |
| T01 | 日语 + 中文 | 47 条 | 日中清理、拆行、时间轴 |
| T02 | 英语 + 中文 | 50 条 | 英中基线、清理、拆行 |
| T03 | 英语 + 中文 | 70 条 | 时间轴、字符错误、自动拆行 |
| T04 | 英语 + 中文 | 69 条 | 时间轴、字符错误、自动拆行 |
| T05 | 日语 + 中文 | 86 条 | 版权清理、短句保留、时间轴 |
| T06 | 日语 + 中文 | 85 条 | 日中清理、短句保留、时间轴 |
| T07 | 日语 + 中文 | 无人工参考 | 审核误报、制作人员信息、拆行 |
| T08 | 英语 + 中文 | 330 条 | 屏幕短信/图文、片尾职员表、重复拆分 |
| T09 | 英语 + 中文 | 311 条 | 屏幕短信/图文、片尾职员表、低双语占比 |
| T10 | 日语 + 中文 | ASS 357 组 | ASS 样式、OP/ED、注释、行序 |

> 测试视频和参考字幕受版权限制，不随仓库发布；本地实验数据保存在开发机，表中仅记录验证集规模和用途。T07 没有人工 SRT，使用历史行为作为基线；T10 的参考是人工 ASS，不是 SRT。

### 默认配置

- OCR 模型：GLM-OCR Q8。
- 字幕抽帧：VideoSubFinder 高召回配置 `general_high_recall.cfg`。
- 高召回配置与普通配置的主要差异：
  ```text
  general.cfg              ila_points_line_error = 0.3
  general_high_recall.cfg  ila_points_line_error = 0.05
  ```
- 普通配置在 T01–T10 全量回归中为 **2 PASS / 8 FAIL**，T05/T06 出现日文字符误识别，T08 出现漏条和额外条目增加；因此默认继续使用高召回配置，不用普通配置替换。
- 测试时的裁剪上边界：T01 为 80；T02/T03/T04/T08/T09 为 70；T05/T06/T07/T10 为 80。左边界 0、右边界 100、下边界 100。
- 处理链：抽帧 → GLM-OCR → 异常字幕清理 → 近似重复合并 → 制作信息清理 → review → 自动拆行 → SRT 回归门禁。

### 实测耗时

| 视频时长 | 分辨率 | 样本内容 | 实测总耗时 |
| --- | --- | --- | --- |
| 1:58:59 | 1280x720 | 访谈，约 3825 条字幕 | 19:12 |
| 24:45 | 368p–720p | 动画/剧集，多个样本 | 4:34–5:34 |
| 10:15 | 1030x720 | 韩语动画，212 条字幕 | 3:01–5:48 |
| 10:21 | 1280x720 | 美食节目 | 4:42–5:41 |
| 5:12 | 1920x1080 | 动画，47 条字幕 | 1:24–2:38 |

总耗时包含预览、确认/调整裁剪时的等待；抽帧和 OCR 并行执行。正常对话字幕、默认裁剪、720p–1080p 素材可粗略按 **视频时长的 0.2–0.4 倍**预留时间。实际耗时受字幕变化次数、分辨率、裁剪范围、GPU/驱动、字幕密度和后台负载影响，上表只是同一台机器的样本。

完整记录：

- [HardSubOCR v0.1.2](https://github.com/fengye398-cpu/HardSubOCR/releases/tag/v0.1.2)
- [T01–T10 回归测试记录](https://github.com/fengye398-cpu/HardSubOCR/blob/main/docs/%E5%9B%9E%E5%BD%92%E6%B5%8B%E8%AF%95%E8%AE%B0%E5%BD%95.md)
- [VideoSubFinder 高召回/普通配置选择记录](https://github.com/fengye398-cpu/HardSubOCR/blob/main/docs/VSF_CONFIG_SELECTION.md)

---

## 📦 快速开始 / Quick start

### 普通用户 / For users

1. 打开 [GitHub Releases](https://github.com/fengye398-cpu/video_subtitle_cut/releases)。
2. 下载最新的完整 `SubtitleLearn` 压缩包并解压。
3. 双击 `SubtitleLearn.exe`。
4. 首次运行按提示选择本机的 `ffmpeg.exe` 和 `ffprobe.exe`。

> 不要只复制 `SubtitleLearn.exe`，要保留整个文件夹。

### 从源码运行 / Run from source

仓库使用 **Git LFS** 保存 `mpv`、日语词典等大文件。Cohere 运行库不随源码仓库提交，按上面的“安装 Cohere 运行库”准备。

```powershell
git lfs install
git clone https://github.com/fengye398-cpu/video_subtitle_cut.git
cd video_subtitle_cut
git lfs pull
```

创建环境并安装依赖：

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

> 如需与发布包完全一致地复现构建环境（含间接依赖的精确版本），把上面的 `requirements.txt` 换成 `requirements-lock.txt` 安装。

准备 Cohere 运行库：

```powershell
.\准备Cohere运行库.bat
```

运行字幕编辑器（默认入口）：

```powershell
.\.venv\Scripts\python.exe video_subtitle_app\main.py
```

只打开项目库主程序：

```powershell
.\.venv\Scripts\python.exe video_subtitle_app\main.py --main
```

打包前确认运行库已准备，然后：

```powershell
.\一键打包.bat
```

`一键打包.bat` 会先从源码构建 `JP_ANNOTATOR`，再生成 `SubtitleLearn` 主包；首次运行会需要 `requirements.txt` 里的注音工具和 PyInstaller 依赖。打包完成后会自动清理临时构建产物（`build_jp`、`jp_annotator_dist`、`tools\JP_ANNOTATOR`），这些都可从 `jp_annotator` 源码重新生成。

默认基础包和旧公开版一样，不包含 ASR 模型、LocalOCR、CUDA。需要把已放回源码目录的可选运行库一起打包时：

```powershell
.\一键打包.bat --with-cuda
.\一键打包.bat --with-ocr
.\一键打包.bat --full
```

`--full` 会同时加入 OCR、CUDA 和模型；对应目录不存在时构建会报错。

可选运行库不随源码仓库提交：CUDA 可用上方资源表的 `LocalASR-CUDA.zip`（解压到 `video_subtitle_app\tools\LocalASR\`），OCR 组件用 `SubtitleLearn-OCR-Component-0.1.2.zip`（解压到 `video_subtitle_app\tools\LocalOCR\`），模型与 Cohere 运行库见上方资源表和“安装 Cohere 运行库”。

### 环境要求 / Requirements

```text
Windows 10 / 11 64-bit
Python 3.10.10（源码运行）
FFmpeg：ffmpeg.exe、ffprobe.exe（需自行配置）
Cohere Transcribe 2.0 GGUF 模型（英语整片推荐 Q8_0，约 2.35 GB）
可选：Whisper GGML 模型（仅日语补漏/辅助，不建议作为英语主识别）
```

FFmpeg 不随仓库提交。首次运行或 `设置 → 查词/视频` 中按提示配置即可，也可下载上方资源表的 `ffmpeg_v6.1.2-27.zip` 后指定其中的 `ffmpeg.exe` / `ffprobe.exe`。硬字幕烧录需要 FFmpeg 带 `libass`/`subtitles` 滤镜；GPU 硬字幕需要 `hevc_nvenc`，CPU 回退需要 `libx264`。硬字幕 OCR 组件为可选独立组件，需要另行下载。

---

## 📚 词典搭配 / Dictionary pairings

| 语言 | 推荐顺序 |
|---|---|
| 日语 | 明鏡日汉双解辞典（Yomitan）→ 小学館日中辞典v3_2（MDX）→ NHK日本語発音アクセント新辞典（MDX）→ JPDBv2㋕ / BCCWJ 词频 |
| 英语 | 单词释义比例（MDX）→ LDOCE5++ En-Cn V2.15（MDX） |

完整参数、对比和设置建议见：

- [词典选择搭配指南](词典选择搭配指南.docx)
- [Japanese / English dictionary guide](词典选择搭配指南.docx)

> 词典数据请遵循各自原始授权；本项目只提供导入和查询功能。

---

## 🧩 项目结构 / Project layout

```text
video_subtitle_app/
  main.py                 统一入口：默认字幕编辑器，--main 项目库
  editor_main.py          独立编辑器入口及后台 helper
  version_history.py      主程序和编辑器共用的版本更新数据
  SubtitleLearn.spec      PyInstaller 打包配置
  build_subtitlelearn.py  主程序构建脚本
  build_jp_annotator.py   从源码构建 JP_ANNOTATOR
  build_cohere_pack.py    从已安装的 Cohere 运行库生成运行库 zip
  core/                   播放、导出、词典、ASR 等核心逻辑
  ui/                     Tkinter 界面与查词 WebView
  jp_annotator/           日语注音工具源码与词典资源
  mpv/                    MPV 播放器与便携配置
  tools/LocalASR/         本地 ASR 运行库（模型不入库；Cohere 运行时由准备脚本生成）
  tools/LocalOCR/         可选硬字幕 OCR 组件（独立 Release 下载，不入库）
  icons/                  应用图标与内置支持项目收款码
docs/
  images/                 README 封面、演示图和收款码
  media/                  演示视频
  *.md                    功能、OCR 和开发文档
tests/                    源码、项目流程和打包冒烟测试
requirements.txt          主程序 + 注音工具 + 打包工具完整依赖
requirements-lock.txt     含间接依赖的全量锁定版本
一键打包.bat              从源码构建 JP_ANNOTATOR 并打包主程序
打包运行库.bat            可选运行库打包
准备Cohere运行库.bat      准备 Cohere 本地识别运行库
生成Cohere运行库包.bat    从已安装运行库重新生成 SubtitleLearn-Cohere-Pack.zip
prepare_cohere_runtime.py Cohere 运行库准备脚本
extract_pgs_tracks.py     PGS 字幕轨道提取工具
GitHub同步说明.md         维护者同步、打包和发布流程
同步到GitHub.bat          维护者提交、拉取和推送辅助脚本
LICENSE                   GPL-3.0
```

---

## 🧪 源码测试 / Source tests

测试脚本位于 `tests/`，清单和依赖说明见 [tests/README.md](tests/README.md)。

```powershell
.\.venv\Scripts\python.exe tests\smoke_legacy_editor.py
.\.venv\Scripts\python.exe tests\smoke_save_as_project.py
.\.venv\Scripts\python.exe tests\smoke_project_roundtrip.py
.\.venv\Scripts\python.exe tests\smoke_packaged_selfcheck.py
```

完整列表包括项目库、项目模式、旧库迁移、导出、设置页/右键菜单和打包自检。部分测试需要本地 OCR/ASR 组件和模型。

---

## ❤️ 支持项目 / Support

如果 SubtitleLearn 帮你节省了时间、减少了重复劳动，欢迎自愿支持。金额随意，不打赏也完全不影响任何功能。

<p align="center">
  <a href="docs/images/support-qrcode.png">
    <img src="docs/images/support-qrcode.png" alt="SubtitleLearn 支持项目：支付宝 / 微信收款码" width="420">
  </a>
</p>

程序内“帮助 → 支持项目”也内置同一张收款码。

如果打赏了我会开心很久，但不打赏也没关系；请你尊重互联网开源精神，不要向别人收取所谓的“软件资料收集费用”。

---

## 🙏 特别感谢 / Special thanks

SubtitleLearn 的播放、字幕、查词、注音和导出流程，离不开这些开源项目的工作。感谢所有维护者和贡献者：

| 项目 | 在 SubtitleLearn 中的意义 |
|---|---|
| [Aegisub](https://github.com/TypesettingTools/Aegisub) | ASS 字幕样式、时间轴和字幕编辑工作流的重要参考 |
| [transcribe.cpp](https://github.com/handy-computer/transcribe.cpp) | Cohere Transcribe 2.0 本地推理运行库（MIT） |
| [Whisper-api-Launcher](https://github.com/LF12306/Whisper-api-Launcher) | 本地 Whisper 服务启动与接口方案的参考 |
| [Fushi](https://github.com/hajisensai/Fushi) | 外语沉浸学习、视频字幕查词与 Anki 制卡工作流的参考 |
| [Yomitan](https://github.com/yomidevs/yomitan) | 日语查词体验、词典格式与浏览器查词思路的参考 |

其它直接使用或提供重要参考的开源项目：

- [mpv](https://github.com/mpv-player/mpv) — 内置播放器、JSON IPC 控制和便携配置基础。
- [FFmpeg](https://github.com/FFmpeg/FFmpeg) — 音视频解码、转码、裁切和导出。
- [Anki](https://github.com/ankitects/anki) — Anki 制卡与 apkg 兼容。
- [Cohere Transcribe 2.0](https://huggingface.co/handy-computer/cohere-transcribe-2.0-gguf) — 英语优先的本地增强语音识别模型（模型授权见模型页）。
- [whisper.cpp](https://github.com/ggml-org/whisper.cpp) — 本地 Whisper 离线语音识别运行库（日语可选补漏）。
- [SudachiPy](https://github.com/WorksApplications/SudachiPy) / [SudachiDict](https://github.com/WorksApplications/SudachiDict) — 日语分词与注音基础。
- [PyKakasi](https://github.com/hexatomium/pykakasi) — 日语汉字读音转换。
- [mdict-utils](https://github.com/zhansliu/mdict-utils) — MDX 词典读取。
- [TkinterDnD2](https://github.com/pmgagne/tkinterdnd2) — 视频和字幕文件拖放。
- [PyWebView](https://github.com/r0x0r/pywebview) — 查词页面与 WebView 界面。
- [PyInstaller](https://github.com/pyinstaller/pyinstaller) — Windows 分发包构建。

以上项目的版权、许可证和商标归各自作者所有。若你是这些项目的维护者，发现致谢中的描述不准确，欢迎提交 Issue 或 PR 更正。

**English:** SubtitleLearn would not be possible without the open-source projects above. Special thanks to Aegisub, transcribe.cpp, Cohere Transcribe 2.0, Whisper-api-Launcher, Fushi and Yomitan for the ideas and workflows they contributed to subtitle editing, local speech recognition, Japanese study and dictionary lookup. All trademarks and licenses remain with their respective owners.

---

## 📄 开源协议 / License

本项目采用 **GNU General Public License v3.0（GPL-3.0）**。

- 你可以自由使用、学习、修改和分发。
- 分发修改版时，需要继续使用 GPL-3.0 并提供对应源代码。
- GPL 不禁止商业分发，但不允许附加限制来阻止别人获得源代码。
- 详细条款见 [LICENSE](LICENSE)。

**English:** This project is licensed under the GNU General Public License v3.0. You may use, study, modify and redistribute it; distributed modifications must remain GPL-3.0 and include corresponding source code. See [LICENSE](LICENSE).

---

## 🔎 搜索关键词 / Search keywords

`SubtitleLearn` · `subtitle editor` · `subtitle search` · `language learning` · `Japanese subtitles` · `English subtitles` · `shadowing` · `intensive listening` · `Anki` · `Yomitan` · `MDX` · `MPV` · `Cohere Transcribe 2.0` · `Whisper` · `精听` · `跟读` · `字幕编辑器` · `字幕搜索` · `日语学习` · `英语学习` · `单词卡`

如果这个项目对你有帮助，欢迎 **Star**，让更多需要精听和字幕编辑的人找到它。
