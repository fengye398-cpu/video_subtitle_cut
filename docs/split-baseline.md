# SubtitleLearn 拆分基线

> 历史文档：本文记录拆分初期以新版编辑器为主体的方案。后续已改为以旧版完整编辑器为主体，`EditorWindowV2` 已删除；当前状态见仓库 README。

## 名称

- 显示名：SubtitleLearn
- 全称：Subtitle Editing & Shadowing Toolkit
- 中文：字幕编辑与影子跟读工具集
- 副标题：Film & TV Subtitle Shadowing
- 仓库：SubtitleLearn（目录 `D:\桌面\SubtitleLearn`）
- 入口：`video_subtitle_app/editor_main.py`

## 本次拆分包含

- 新编辑器：`editor_main.py`、`ui/editor/editor_window_v2.py`
- 新文档模型、偏好、主题、快捷键
- 当前已迁移工具：AI 校对/翻译、硬字幕 OCR、整片 ASR、选中行 ASR、影子跟读、查词助手、网页 AI、提取音频、文本清理、删除全部译文、原文/译文互换、字幕功能、片段合并
- 共享代码与资源：`core`、`config`、`ui`、`utils`、mpv、LocalASR CPU/Vulkan、JP 注音运行库、词典、图标、测试样例

## 本次明确未迁入

- 旧主程序 `main.py`、`ui/main_window.py`
- 旧编辑器 `ui/editor/subtitle_editor_window.py`
- 旧设置窗口 `ui/editor/settings_dialog.py`、`ui/dialogs/settings_dialog.py`
- 旧打包脚本和旧 spec
- 项目 ID、项目库、主程序同步（按计划最后处理）

## 兼容数据

第一版仍读取旧的用户数据目录 `%USERPROFILE%/.video_subtitle_app`，以免词典、WebView2 登录、OCR/ASR 路径和窗口位置丢失。继续使用旧用户目录，不做数据迁移。

## 待处理

- Qt Widgets + WebView2 最小验证（当前仍是 Tk）
- 剩余旧设置页：播放/启动/编辑/查词/单词本/备注/音标/缓存管理/Anki/导出、AI 高级项、ASR 高级项
- 文件菜单：其它格式导出、另存为 ASS、重新生成全部音标、学习统计
- OCR 外部组件（`tools/LocalOCR`）和 ASR 模型仍需按路径/可选包提供
- 用户数据迁移
- 网页 AI 第三标签 + 弹出窗口（见 `docs/待办-网页AI标签化.md`，暂缓到剩余功能迁移后）
- 项目和主程序入口

## 交互冒烟

```powershell
.\.venv\Scripts\python.exe tests\smoke_interaction.py
```
