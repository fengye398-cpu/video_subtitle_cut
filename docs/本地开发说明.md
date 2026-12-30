# SubtitleLearn

SubtitleLearn - 外语学习字幕片段工具。

当前仓库以旧版完整 Tk 编辑器为界面基础，恢复了旧版主程序/项目库，并保留内嵌 MPV、右侧标签栏、布局记忆和旧版精简打包等改动。

## 当前状态

- 统一入口：`video_subtitle_app/main.py`
- 默认启动：**只启动字幕编辑器**，不创建主程序窗口，也不启动隐藏的主程序进程
- 可选主程序：`--main` 只启动项目库主程序；主程序可以按需打开字幕编辑器。主程序启动时不会自动再开编辑器
- 项目库入口：独立启动的编辑器也显示“项目库”按钮；点击后先保存/确认，再关闭编辑器并启动项目库主程序。从主程序打开的编辑器，点击“项目库”返回已有的主程序窗口
- 主程序窗口标题：`SubtitleLearn - 外语学习字幕片段工具`
- 编辑器窗口标题：`字幕编辑器 - <文件名>` / `字幕编辑器 - 项目：<项目名>`（空白时为 `字幕编辑器 - 未命名`）
- 编辑器结构和外观：左侧嵌入式播放器、右侧字幕表、底部黑色波形；加载视频或字幕后，右侧为常驻标签页：字幕列表 / 查词助手 / 网页 AI
- 标签页内容按需加载：查词助手和网页 AI 的 WebView2 在首次打开时创建，之后常驻复用
- 查词/网页 AI 切换：网页 AI 首次通过标签或按钮打开；之后焦点在编辑器或字幕表时按 `Enter` 在查词助手与网页 AI 间切换，`Ctrl+Enter` 发送网页 AI；`Ctrl+1/2/3` 切到字幕列表/查词助手/网页 AI
- 当前功能：字幕编辑、MPV 播放、快捷键、AI 校对/翻译、硬字幕 OCR、整片 ASR、选中行 ASR、影子跟读、查词助手、网页 AI、设置窗口等
- 新版 `EditorWindowV2`、新版编辑器专用设置和旧兼容入口已移除；当前只保留旧版完整编辑器这一套界面
- 旧版主程序、项目库、项目模式和“存为项目”已恢复；从主程序打开的编辑器可通过“项目库”返回
- 外部组件从旧发行版复制接入：`tools/JP_ANNOTATOR`、`tools/LocalOCR`、`tools/LocalASR`（含 CUDA 运行库和 whisper/Cohere 模型）；大组件保留在本地工作区，不提交到 Git
- 主包默认沿用旧版策略：带 JP_ANNOTATOR 与 LocalASR CPU/Cohere，不带 ASR 模型、CUDA 和 LocalOCR；其他组件可通过打包开关加入或另行分发
- PyInstaller 打包配置：`video_subtitle_app/SubtitleLearn.spec`、`video_subtitle_app/build_subtitlelearn.py`、`打包SubtitleLearn.bat`；打包后运行资源与词典/Anki 模板放在 exe 同级目录
- 界面布局记忆：保存窗口位置/大小/最大化状态、视频与右侧区域比例、波形区域占比；默认窗口沿用旧版 `1100x640`，波形默认 100 逻辑像素，视频/字幕默认 42%/58%
- 数据目录保持旧版 `%USERPROFILE%\.video_subtitle_app`，不迁移旧项目库、设置和 WebView2 登录数据
- 源码目录和构建名称已统一为 `SubtitleLearn` / `video_subtitle_app`；仓库根目录和 `.venv` 保留原名

## 环境

- Python 3.10.10
- 独立虚拟环境：`.venv`

```powershell
C:\Users\JINGDAN\AppData\Local\Programs\Python\Python310\python.exe -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 启动

默认只启动字幕编辑器：

```powershell
.\.venv\Scripts\pythonw.exe .\video_subtitle_app\main.py
```

或双击 `启动SubtitleLearn.bat`。

只启动项目库主程序：

```powershell
.\.venv\Scripts\pythonw.exe .\video_subtitle_app\main.py --main
```

或双击 `启动SubtitleLearn项目库.bat`。打包版根目录也提供 `启动SubtitleLearn项目库.bat`。

不带参数启动时按旧版空白状态打开，不会自动加载测试视频或字幕；未加载视频或字幕时不显示左侧视频窗格、右侧标签和空表头。加载视频或字幕后显示对应窗格与三个标签（只有字幕时仍不显示视频窗格）。

默认入口不会创建主程序窗口；`--main` 入口不会自动打开编辑器。独立编辑器里的“项目库”按钮会切换到主程序，不会同时保留两个窗口。

## 布局与屏幕

- 默认窗口为旧版 `1100x640` 逻辑像素，第一次居中；保存窗口位置、大小和最大化状态。
- 屏幕适配：按当前 DPI 缩放一次，并按屏幕可用区域限制窗口大小；14/15 寸常见的 1366×768、1920×1080（125%/150% 缩放）不会打开成超出屏幕的大窗口。
- 三个区域的比例会记住：视频/右侧区域的是横向分隔比例，波形/上方区域的是纵向占比；拖动分隔条后立即保存，关闭时再核对一次。空白状态不会覆盖已有布局。
- 旧版默认波形高度为 100 逻辑像素；视频/字幕默认分隔为 42%/58%。首次从旧版本升级且没有新比例记录时，会先沿用旧波形高度。
- 嵌入播放器是 Windows 输出子窗口；遮挡范围和硬字幕 OCR 的框选由主窗口转发鼠标及 Enter/Esc/R，继续使用旧版 Lua 框选逻辑。框选按 MPV 实际视频区域（含 panscan 裁切）映射，可拉到窗口四边。

## 目录

```text
video_subtitle_app/
  main.py           # 统一入口：默认编辑器，--main 项目库主程序
  editor_main.py    # 独立编辑器入口和共享后台模式
  ui/main_window.py # 旧版项目库主程序
  ui/editor/subtitle_editor_window.py  # 兼容旧主程序的转发层
  ui/editor/legacy_editor_window.py    # 旧版完整编辑器
  core/
  config/
  database/
  ui/
  utils/
  mpv/              # mpv.exe 与便携配置
  tools/LocalASR/   # CPU/CUDA/Vulkan 运行库及本地 ASR 模型
  tools/LocalOCR/   # 硬字幕 OCR 组件与模型
  tools/JP_ANNOTATOR/ # 无界面注音工具
  jp_annotator/     # 注音/音标运行库源码
  词典/
  assets/           # 测试样例（内嵌播放使用外部 mpv.exe，不依赖 libmpv）
tests/              # 交互冒烟测试
```

## 用户数据

继续使用旧版用户目录：

```text
%USERPROFILE%\.video_subtitle_app
```

不迁移现有项目库、设置、词典、WebView2 登录数据和组件配置。可选组件的路径如从本机源码目录切换，需要按实际安装目录重新确认。

## 说明

- 大模型（Cohere/Whisper/OCR GGUF）当前作为本地运行资源保存在工作区，不提交到 Git；主包默认不带 ASR 模型、CUDA、LocalOCR，需要时通过打包开关加入或由用户自行放入。
- FFmpeg 默认走系统路径/设置项。
- WebView2 使用系统 Evergreen 运行时；固定版运行时以后按需分包。
- 主程序与编辑器共用一个数据目录；两者都通过同一份 `app.db` 和编辑器偏好工作。

## 打包

默认沿用旧版打包策略：带 JP_ANNOTATOR、LocalASR CPU/Cohere 运行库、词典和 Anki 模板；不带 ASR 模型、CUDA 和 LocalOCR。

```powershell
.\打包SubtitleLearn.bat
# 或
.\.venv\Scripts\python.exe video_subtitle_app\build_subtitlelearn.py
```

可选组件：

```powershell
.\.venv\Scripts\python.exe video_subtitle_app\build_subtitlelearn.py --with-ocr
.\.venv\Scripts\python.exe video_subtitle_app\build_subtitlelearn.py --with-cuda
.\.venv\Scripts\python.exe video_subtitle_app\build_subtitlelearn.py --with-models
.\.venv\Scripts\python.exe video_subtitle_app\build_subtitlelearn.py --full
```

默认基础包体积约 0.71 GB，压缩后的 `video_subtitle_app\dist\SubtitleLearn-base.zip` 约 319 MB。输出目录：`video_subtitle_app\dist\SubtitleLearn\`，入口为 `SubtitleLearn.exe`。打包使用
`video_subtitle_app\SubtitleLearn.spec`，运行资源（JP_ANNOTATOR、LocalASR、按开关加入的 LocalOCR/CUDA/模型、词典、Anki 模板）在 PyInstaller 完成后复制到 exe 同级目录。

按旧版分发方式，可选组件单独放在 `video_subtitle_app\dist\optional\`：CUDA 压缩包、OCR 组件压缩包、OCR 模型、Whisper/Cohere 模型、Cohere 运行库备份；解压位置见该目录的 `README.txt`。主包不合并这些文件。

打包后：

- 直接运行 `SubtitleLearn.exe` 只打开字幕编辑器
- 运行 `启动SubtitleLearn项目库.bat` 或 `SubtitleLearn.exe --main` 只打开项目库主程序
- 编辑器与项目库标题按旧版窗口名恢复

打包后的自检模式（不打开编辑器窗口）：

```powershell
.\video_subtitle_app\dist\SubtitleLearn\SubtitleLearn.exe --self-check .\subtitlelearn-selfcheck.json
.\.venv\Scripts\python.exe tests\smoke_packaged_selfcheck.py
```

## 测试

```powershell
.\.venv\Scripts\python.exe tests\smoke_legacy_editor.py
.\.venv\Scripts\python.exe tests\smoke_legacy_lookup_tabs.py
.\.venv\Scripts\python.exe tests\smoke_legacy_features.py
.\.venv\Scripts\python.exe tests\smoke_legacy_components.py
.\.venv\Scripts\python.exe tests\smoke_legacy_layout.py
.\.venv\Scripts\python.exe tests\smoke_legacy_mask_sync.py
.\.venv\Scripts\python.exe tests\smoke_legacy_region_select.py
.\.venv\Scripts\python.exe tests\smoke_main_modes.py
.\.venv\Scripts\python.exe tests\smoke_main_editor_flow.py
.\.venv\Scripts\python.exe tests\smoke_editor_library_switch.py
.\.venv\Scripts\python.exe tests\smoke_save_as_project.py
.\.venv\Scripts\python.exe tests\smoke_project_roundtrip.py
.\.venv\Scripts\python.exe tests\smoke_old_db_schema.py
.\.venv\Scripts\python.exe tests\smoke_clip_export.py
.\.venv\Scripts\python.exe tests\smoke_settings_and_menus.py
```

验证重点是入口、资源路径、Tk/mpv 焦点快捷键、WebView2、旧工具窗口、默认纯编辑器启动和 `--main` 项目库启动，不重复回归业务核心逻辑。
