# Sest

Sest = **Subtitle Editing & Shadowing Toolkit**

字幕编辑与影子跟读工具集。当前仓库是从旧 SubtitleLearn 项目中拆出的独立编辑器基线；旧仓库只作为参考，不再被本仓库导入。

## 当前状态

- 独立入口：`sest_app/editor_main.py`
- 当前功能：字幕编辑、MPV 播放、快捷键、AI 校对/翻译、硬字幕 OCR、整片 ASR、选中行 ASR、影子跟读、查词助手、网页 AI、设置窗口等
- 当前外观：新版结构（内嵌播放器 + 波形图），浅色主窗口，子窗口使用 Windows/Tk 默认浅色 ttk 主题，波形区域固定旧版深色；设置窗口旧版左导航布局尚待改造
- 完整兼容模式：原版 `subtitle_editor_window.py` / `settings_dialog.py` 已迁入为 `legacy_editor_window.py` / `settings_dialog.py`，可从新版 `工具 → 完整编辑器（兼容）` 启动，覆盖旧版完整编辑器和设置页
- 旧主程序入口未迁入；兼容模式已隐藏项目库/存为项目入口
- Qt Widgets 迁移尚未确认；当前仍为 Tk 前端
- 项目 ID、项目库和主程序入口最后阶段再处理

## 环境

- Python 3.10.10
- 独立虚拟环境：`.venv`

```powershell
C:\Users\JINGDAN\AppData\Local\Programs\Python\Python310\python.exe -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 启动

```powershell
.\.venv\Scripts\pythonw.exe .\sest_app\editor_main.py
```

或双击 `启动Sest.bat`。

## 目录

```text
sest_app/
  editor_main.py
  core/
  config/
  ui/
  utils/
  mpv/              # 影子跟读等旧工具使用的 mpv.exe
  tools/LocalASR/   # CPU/Vulkan/Cohere 运行库，模型不随包
  jp_annotator/     # 注音/音标运行库
  词典/
  assets/           # mpv-2.dll 和测试样例
tests/              # 交互冒烟测试
```

## 用户数据

第一版拆分先继续读取旧用户目录 `%USERPROFILE%/.video_subtitle_app`，避免词典、WebView2 登录、OCR/ASR 路径丢失。正式切换到 Sest 独立数据目录和一次性迁移会单独实施。

## 说明

- 大模型（Cohere/Whisper/OCR GGUF）不放入主仓库，按需下载或作为可选包。
- FFmpeg 默认走系统路径/设置项。
- WebView2 使用系统 Evergreen 运行时；固定版运行时以后按需分包。


## 测试

```powershell
.\.venv\Scripts\python.exe tests\smoke_import.py
.\.venv\Scripts\python.exe tests\smoke_interaction.py
.\.venv\Scripts\python.exe tests\smoke_lookup.py
.\.venv\Scripts\python.exe tests\smoke_optional_tools.py
.\.venv\Scripts\python.exe tests\smoke_learning_stats.py
.\.venv\Scripts\python.exe tests\smoke_ai_settings.py
.\.venv\Scripts\python.exe tests\smoke_lookup_settings.py
.\.venv\Scripts\python.exe tests\smoke_cache_settings.py
.\.venv\Scripts\python.exe tests\smoke_export_menu.py
.\.venv\Scripts\python.exe tests\smoke_dictionary_manager.py
.\.venv\Scripts\python.exe tests\smoke_playback.py
.\.venv\Scripts\python.exe tests\smoke_legacy_editor.py
.\.venv\Scripts\python.exe tests\smoke_theme.py
```

拆分后的验证重点是入口、资源路径、Tk/mpv 焦点快捷键、WebView2、旧工具窗口能否打开，不重复回归业务核心逻辑。
