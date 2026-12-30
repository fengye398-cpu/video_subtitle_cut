# Sest

Sest = **Subtitle Editing & Shadowing Toolkit**

字幕编辑与影子跟读工具集。当前仓库是从旧 SubtitleLearn 项目中拆出的独立编辑器基线；旧仓库只作为参考，不再被本仓库导入。

## 当前状态

- 独立入口：`sest_app/editor_main.py`
- 当前默认主体：使用旧版完整 Tk 编辑器 `legacy_editor_window.py`；旧版设置窗口、右键菜单和既有编辑/播放功能直接沿用
- 当前结构与外观：左侧嵌入式播放器、右侧字幕表、底部黑色波形；加载视频或字幕后，整个右侧是常驻标签页：字幕列表 / 查词助手 / 网页 AI
- 标签页内容按需加载：查词助手和网页 AI 的 WebView2 在首次打开时创建，之后常驻复用
- 查词/网页 AI 切换：网页 AI 首次通过标签或按钮打开；之后焦点在编辑器或字幕表时按 `Enter` 在查词助手与网页 AI 间切换，`Ctrl+Enter` 发送网页 AI；`Ctrl+1/2/3` 切到字幕列表/查词助手/网页 AI
- 当前功能：字幕编辑、MPV 播放、快捷键、AI 校对/翻译、硬字幕 OCR、整片 ASR、选中行 ASR、影子跟读、查词助手、网页 AI、设置窗口等
- 新版 `EditorWindowV2`、新版编辑器专用设置和旧兼容入口已移除；当前只保留旧版完整编辑器这一套界面
- 外部组件已从旧发行版复制接入：`tools/JP_ANNOTATOR`、`tools/LocalOCR`、`tools/LocalASR`（含 CUDA 运行库和 whisper/Cohere 模型）；大组件保留在本地工作区，不提交到 Git
- PyInstaller 打包配置已接入：`sest_app/Sest.spec`、`sest_app/build_sest.py`、`打包Sest.bat`；打包后运行资源与词典/Anki 模板放在 exe 同级目录
- 旧主程序入口未迁入；项目库/存为项目入口仍隐藏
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

不带参数启动时按旧版空白状态打开，不会自动加载测试视频或字幕；未加载视频或字幕时不显示左侧视频窗格、右侧标签和空表头。加载视频或字幕后显示对应窗格与三个标签（只有字幕时仍不显示视频窗格）。

## 目录

```text
sest_app/
  editor_main.py
  core/
  config/
  ui/
  utils/
  mpv/              # 影子跟读等旧工具使用的 mpv.exe
  tools/LocalASR/   # CPU/CUDA/Vulkan 运行库及本地 ASR 模型
  tools/LocalOCR/   # 硬字幕 OCR 组件与模型
  tools/JP_ANNOTATOR/ # 无界面注音工具
  jp_annotator/     # 注音/音标运行库源码
  词典/
  assets/           # 测试样例（内嵌播放使用外部 mpv.exe，不依赖 libmpv）
tests/              # 交互冒烟测试
```

## 用户数据

第一版拆分先继续读取旧用户目录 `%USERPROFILE%/.video_subtitle_app`，避免词典、WebView2 登录、OCR/ASR 路径丢失。正式切换到 Sest 独立数据目录和一次性迁移会单独实施。

## 说明

- 大模型（Cohere/Whisper/OCR GGUF）当前作为本地运行资源保存在工作区，不提交到 Git；默认打包会带上已复制的本地模型，`--lean` 可只带运行库、不带 ASR 模型。
- FFmpeg 默认走系统路径/设置项。
- WebView2 使用系统 Evergreen 运行时；固定版运行时以后按需分包。

## 打包

```powershell
.\打包Sest.bat
# 或
.\.venv\Scripts\python.exe sest_app\build_sest.py
# 只带运行库、不带本地 ASR 模型
.\.venv\Scripts\python.exe sest_app\build_sest.py --lean
```

输出目录：`sest_app\dist\Sest\`，入口为 `Sest.exe`。打包使用
`sest_app\Sest.spec`，运行资源（JP_ANNOTATOR、LocalOCR、LocalASR、词典、Anki 模板）在 PyInstaller 完成后复制到 exe 同级目录。

打包后的自检模式（不打开编辑器窗口）：

```powershell
.\sest_app\dist\Sest\Sest.exe --self-check .\sest-selfcheck.json
.\.venv\Scripts\python.exe tests\smoke_packaged_selfcheck.py
```


## 测试

```powershell
.\.venv\Scripts\python.exe tests\smoke_legacy_editor.py
.\.venv\Scripts\python.exe tests\smoke_legacy_lookup_tabs.py
.\.venv\Scripts\python.exe tests\smoke_legacy_features.py
.\.venv\Scripts\python.exe tests\smoke_legacy_components.py
```

拆分后的验证重点是入口、资源路径、Tk/mpv 焦点快捷键、WebView2、旧工具窗口能否打开，不重复回归业务核心逻辑。
