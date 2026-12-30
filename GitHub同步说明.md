# GitHub 同步说明

本文档给 SubtitleLearn 的日常维护使用：修改代码后如何提交、推送、打包和更新 GitHub。

- 仓库：<https://github.com/fengye398-cpu/video_subtitle_cut>
- 主分支：`main`
- 大文件：Git LFS
- 本地环境：`.venv`

> **首次整体覆盖旧公开仓库**：本地 `main` 已转换为 Git LFS 历史，且与旧公开仓库历史不一致。运行 `同步到GitHub.bat` 时，脚本会明确提示输入 `OVERWRITE`，确认后才执行 `push --force-with-lease origin main`。这是一次性覆盖；完成之后，日常更新继续使用普通 `push`。请先备份需要保留的旧公开仓库内容。

---

## 最短流程（日常小修改）

日常修改程序、测试完成后，最短同步流程就是：

```powershell
cd D:\桌面\Sest
git pull --rebase origin main

# 修改并测试
git status --short
git add <改过的文件>
git commit -m "修复: 具体问题"
git push origin main
```

说明：

```text
git pull --rebase origin main   先拉取远程最新代码
git status --short              查看实际修改了哪些文件
git add <改过的文件>             只添加这次真正改动的文件
git commit -m "..."             生成本地提交
git push origin main            推送到 GitHub
```

不要直接 `git add .` 后再看都不看就提交；先看 `git status`，确认没有把 `.venv`、`dist`、`版本记录` 或个人数据加进去。

### 一键脚本

也可以直接运行仓库根目录的：

```text
同步到GitHub.bat
```

脚本会：

```text
显示当前改动
要求输入提交说明
确认后才执行 git add -A
提交、fetch、检查远端历史
本地领先时直接 push；远端有新提交时 pull --rebase 后 push
首次历史不一致时必须输入 OVERWRITE，使用 force-with-lease 覆盖
使用 127.0.0.1:7897 代理推送
```

如果不希望提交某些改动，在确认提示处输入 `N` 退出即可。

---

## 一、第一次使用前

### 1. 安装 Git 和 Git LFS

```powershell
git --version
git lfs version
```

如果没有 Git LFS：

```powershell
git lfs install
```

### 2. 克隆仓库

```powershell
git lfs install
git clone https://github.com/fengye398-cpu/video_subtitle_cut.git
cd video_subtitle_cut
git lfs pull
```

克隆后确认大文件不是几十字节的 LFS 指针：

```text
video_subtitle_app\mpv\mpv.exe
video_subtitle_app\tools\LocalASR\cpu\whisper-server.exe
video_subtitle_app\jp_annotator\jp_dict.sqlite
video_subtitle_app\jp_annotator\en_dict.sqlite
```

### 3. 创建虚拟环境

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-all.txt
```

运行源码：

```powershell
.\.venv\Scripts\python.exe video_subtitle_app\main.py
```

---

## 二、日常修改流程

### 1. 开始前先同步远程

```powershell
cd <项目目录>
git pull --rebase origin main
```

不要在有未提交改动时直接 pull；先执行 `git status` 看清楚。

### 2. 修改代码并本地测试

```powershell
.\.venv\Scripts\python.exe video_subtitle_app\main.py
```

### 3. 查看改了什么

```powershell
git status --short
```

### 4. 只添加真正修改的文件

例如修改设置页：

```powershell
git add video_subtitle_app\ui\editor\settings_dialog.py
```

修改多个文件：

```powershell
git add README.md video_subtitle_app\ui video_subtitle_app\core
```

不要添加这些本地内容：

```text
.venv\
dist\
build\
runtime_packs\
版本记录\
video_subtitle_app\data\
__pycache__
日志文件
```

它们已经在 `.gitignore` 里，但不要用 `git add -f` 强行加入。

### 5. 提交

```powershell
git commit -m "修复: 设置页词典列表滚轮"
```

建议格式：

```text
修复: 具体问题
新增: 新功能
调整: 行为或界面调整
```

### 6. 推送

```powershell
git push origin main
```

普通 `.py`、`.md`、`.json` 修改不需要处理 LFS，推送会很快。

---

## 三、什么时候涉及 Git LFS

以下文件由 Git LFS 管理：

```text
video_subtitle_app\mpv\**\*.exe
video_subtitle_app\mpv\**\*.dll
video_subtitle_app\mpv\**\*.com
video_subtitle_app\tools\LocalASR\**\*.exe
video_subtitle_app\tools\LocalASR\**\*.dll
video_subtitle_app\jp_annotator\*.sqlite
```

只有修改这些文件时才会上传大对象。确认状态：

```powershell
git lfs ls-files
```

如果新机器克隆后大文件很小，执行：

```powershell
git lfs pull
```

---

## 四、推送被拒绝怎么办

如果提示 `non-fast-forward` 或远程有新提交：

- 如果只是远程比本地多提交，先同步再推送：

```powershell
git fetch origin
git pull --rebase origin main
```

解决冲突后：

```powershell
git add <冲突文件>
git rebase --continue
git push origin main
```

- 如果是本次计划的“本地新版本整体覆盖旧公开仓库”，本地历史与旧公开仓库历史不一致，`同步到GitHub.bat` 会要求输入 `OVERWRITE` 后使用 `--force-with-lease` 覆盖 `main`。这是一次性覆盖操作，执行前应确认旧公开历史已备份。
- 日常修改和普通同步不要使用 force push；只在明确要整体替换历史且确认没有其他协作者需要保留旧历史时，才执行上面的覆盖流程。

---

## 五、修改后重新打包

```powershell
cd <项目目录>
.\一键打包.bat
```

输出：

```text
video_subtitle_app\dist\SubtitleLearn\
```

> 本项目固定使用 `.venv` 打包，不使用系统 Python。若安全策略阻止 `.venv` 里的 Python 写入项目目录，请把 venv 重建到非受保护目录（例如 `%LOCALAPPDATA%\SubtitleLearnBuild\venv`），再让项目 `.venv` 指向它。不要切换到系统 Python，否则会把全局依赖带进分发包，体积明显变大。

检查：

```text
SubtitleLearn.exe
tools\JP_ANNOTATOR\JP_ANNOTATOR.exe
tools\LocalASR\cpu\whisper-server.exe
_internal\mpv\mpv.exe
```

### 压缩分发包

```powershell
Compress-Archive `
  -LiteralPath "video_subtitle_app\dist\SubtitleLearn" `
  -DestinationPath "video_subtitle_app\dist\SubtitleLearn_v2.5.7_分发包.zip" `
  -CompressionLevel Fastest
```

`dist` 不会进入 Git，打包产物只用于分发或上传 Releases。

### 打包前检查

```text
dist\SubtitleLearn\data 不存在
没有加入个人 AI 规则
没有加入个人播放历史
没有加入个人 mpv 配置
```

构建脚本会自动清理大部分个人数据；仍然建议人工检查一次。

---

## 六、发布新版本时

如果只是修复代码，不改版本号：

```text
修改 → 测试 → commit → push
```

如果准备发新版：

1. 修改版本号：

```text
video_subtitle_app\version_info.txt
video_subtitle_app\icon_manager.py
video_subtitle_app\help_manager.py
video_subtitle_app\main.py
video_subtitle_app\软件使用说明.txt
```

2. 在 `help_manager.py` 增加更新记录。
3. 重新打包并测试。
4. 提交代码并推送。
5. 在 GitHub Releases 上传分发包。

---

## 七、误提交了不该提交的文件

### 还没有 push

```powershell
git rm --cached <文件>
git commit --amend --no-edit
```

### 已经 push

不要直接在原提交上继续叠加删除，因为文件仍留在历史里。先确认文件是否包含密钥、个人信息或版权素材，再决定是否重写历史。重写历史会影响所有协作者，操作前先备份。

---

## 八、常用命令速查

```powershell
# 同步
git pull --rebase origin main

# 查看状态
git status --short

# 添加单个文件
git add video_subtitle_app\ui\editor\settings_dialog.py

# 提交
git commit -m "修复: 具体问题"

# 推送
git push origin main

# 查看最近提交
git log --oneline -5

# 查看 LFS 文件
git lfs ls-files

# 运行程序
.\.venv\Scripts\python.exe video_subtitle_app\main.py

# 打包
.\一键打包.bat
```

---

## 九、原则

```text
先 pull，再修改
只 add 真正改过的文件
不提交 .venv、dist、版本记录和个人数据
普通代码修改不用碰 LFS
推送失败先 rebase，不随便 force push
打包产物只用于分发，不进入源码仓库
```
