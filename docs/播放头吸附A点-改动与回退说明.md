# 播放头暂停落点吸附 A 点（仅视觉）——改动与回退说明

日期：2027-01-01（版本仍为 V2.7.8，未升版本号）

## 背景

暂停状态下点击字幕行跳转后，部分行的播放头（白线）压在激活块 A 点（红线）上，部分行则偏开几像素。
日志 `[跳转落点]` 证实这是 mpv 精确 seek 的帧对齐结果：

| 点击行（界面行号） | start / A 点 | mpv 实际落点 | 偏差 d_a | start 在 25fps 帧网格上的位置 |
|---|---|---|---|---|
| 3（row=2） | 7.900 | 7.920 | +0.020 | 197.5 帧 |
| 8（row=7） | 28.730 | 28.760 | +0.030 | 718.25 帧 |
| 18（row=17） | 90.540 | 90.560 | +0.020 | 2263.5 帧 |
| 19（row=18） | 101.490 | 101.520 | +0.030 | 2537.25 帧 |
| 20（row=19） | 111.440 | 111.440 | 0.000 | 2786.0 帧（整帧） |

mpv 只能停在整帧上（25fps 帧间隔 0.04s）：`start` 不在帧网格上的行固定偏后 0~1 帧（约 2~5px，pps=150 时），
正好在帧网格上的行则完全重合。

## 改动内容

只改播放头线的**绘制坐标**，不改播放位置、字幕时间、波形图、亮波切片、激活块判断、重绘逻辑。

1. `video_subtitle_app/ui/editor/timeline_view.py`
   - `__init__` 新增 `_snap_paused = False`、`_snap_frame = 0.0`。
   - 新增 `set_playhead_snap(paused, frame)`：编辑器轮询时同步暂停状态与一帧秒数；状态变化时只调一次 `_draw_playhead()`。
   - 新增 `_snap_playhead_time(t)`：仅在同时满足以下条件时返回激活块 A 点，否则原样返回 `t`：
     - `_snap_paused` 为 True（暂停中）
     - 没有草稿（`draft is None`）、没有激活区间编辑（`interval_edit` 为空）、没有 `hold_playhead`（未停在 B 点等待）
     - 块长 `b - a > 2 帧 + 1e-6`（极短块不吸，避免 B 点被拉到 A）
     - 真实位置 `t` 落在 `[a, a + 1帧 + 0.005]`（只吸 A 点之后，不吸 A 点之前）
   - `_draw_playhead()` 第一行改为 `t = self._snap_playhead_time(self.playhead)`，其余（视野判断、x 换算、line 创建/更新）不变。
   - `self.playhead` 永远保持 mpv 的真实位置：取点、循环、激活判断、`[跳转落点]` 日志均不受影响。
2. `video_subtitle_app/ui/editor/legacy_editor_window.py`
   - `_poll()` 中在 `self.timeline.set_playhead(pos)` 之前同步：
     ```python
     paused_now = getattr(eng, 'paused', None) is True
     if paused_now:
         self.timeline.set_playhead_snap(True, self._frame_seconds()[0])
     else:
         self.timeline.set_playhead_snap(False, 0.0)
     ```
   - 帧长来自现有 `_frame_seconds()`（`container-fps` → `estimated-vf-fps` → 25fps 兜底）。
3. 新增冒烟测试 `tests/smoke_playhead_snap_a.py`：覆盖暂停吸附、A 前不吸、超过 1 帧不吸、播放不吸、草稿/区间/停 B 不吸、极短块不吸、真实值保留、零重绘/零波形重生成、编辑器轮询同步。
4. 文档与说明：`version_history.py`（V2.7.8 条目追加说明）、`docs/本地开发说明.md`、`tests/README.md`。
   未改任何主题配色、波形渲染、亮波切片、时间轴交互逻辑。

## 已知边界

- 吸附是纯视觉的：屏幕白线在 A 点，`self.playhead` 仍为 A+0.02 左右，状态栏时间与“以播放头为边界”等取点操作仍按真实值。
- 播放中不吸附；按播放后播放头会从 A 点回到真实帧位置（约 1 帧的轻微起跳，正常播放几乎不可见）。
- 高倍缩放时不设像素上限，吸附跳动的像素数随缩放等比放大。
- 可变帧率（VFR）视频若某帧间隔大于 `1/fps` 可能吸不到（退回改动前表现），不会产生错误偏移。

## 回退方法（恢复到改动前）

改前原始文件已备份在 `docs/backups/2027-01-01_播放头吸附A点/`（仅本地保留，已加入 `.gitignore`，不随 Git 推送到远端；本说明文档随仓库提交）：

| 文件 | 说明 |
|---|---|
| `timeline_view.py.bak` | 改动前 `video_subtitle_app/ui/editor/timeline_view.py` 原样副本 |
| `legacy_editor_window.py.bak` | 改动前 `video_subtitle_app/ui/editor/legacy_editor_window.py` 原样副本 |
| `回退补丁.diff` | 两个源文件从备份到改动后的 unified diff（可逆序 `patch -R`） |

> 备份只包含这两个被改的源文件；备份里已经带着本次改动之前的所有既有功能（亮波切片、时间轴配色记忆、跳转落点日志等），不会把更早的改动一起退掉。

### 方式 A：直接复制备份覆盖（最稳妥）

在仓库根目录（`D:\桌面\Sest`）执行：

```bash
cp "docs/backups/2027-01-01_播放头吸附A点/timeline_view.py.bak" video_subtitle_app/ui/editor/timeline_view.py
cp "docs/backups/2027-01-01_播放头吸附A点/legacy_editor_window.py.bak" video_subtitle_app/ui/editor/legacy_editor_window.py
rm -f tests/smoke_playhead_snap_a.py
```

然后还原文档说明（可选）：删掉 `version_history.py` V2.7.8 里「暂停落点播放头与 A 点视觉对齐……」这一条、删掉 `docs/本地开发说明.md` 里的「暂停落点吸附」那一条、删掉 `tests/README.md` 里的 `smoke_playhead_snap_a.py` 行与说明，同步 `D:\桌面\video_subtitle_cut\docs\` 副本，最后重新运行 `一键打包.bat`。

### 方式 B：用补丁逆序还原

```bash
cd D:/桌面/Sest
patch -R -p0 < "docs/backups/2027-01-01_播放头吸附A点/回退补丁.diff"
rm -f tests/smoke_playhead_snap_a.py
```

（Windows 下没有 `patch` 时请用方式 A。）

### 验证回退成功

```powershell
.\.venv\Scripts\python.exe -m py_compile video_subtitle_app\ui\editor\timeline_view.py video_subtitle_app\ui\editor\legacy_editor_window.py
.\.venv\Scripts\python.exe tests\smoke_timeline_aegisub_theme.py
.\.venv\Scripts\python.exe tests\smoke_jump_landing_log.py
```

## 本次验证记录

- `tests/smoke_playhead_snap_a.py` 通过
- `tests/smoke_timeline_aegisub_theme.py` 通过（1000 次 A/B 切换 0.360s，无重绘）
- `tests/smoke_jump_landing_log.py`、`smoke_legacy_editor.py`、`smoke_editor_window_memory.py`、
  `smoke_editor_loadfile_start.py`、`smoke_slim_scrollbars.py` 均通过
