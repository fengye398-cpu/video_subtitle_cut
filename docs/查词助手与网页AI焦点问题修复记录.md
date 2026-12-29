# 查词助手与网页 AI 焦点问题修复记录

- 修复日期：2026-11-29
- 基线版本：SubtitleLearn 2.5.0（打包时间 2026-11-29 11:19:26）
- 环境：Python 3.10.10、Tkinter 编辑器、mpv、WinForms WebView2、Windows 10，屏幕逻辑分辨率 1536×864（DPI 120，缩放 125%）
- 来源：当天会话 `99618689` 中写入 `查词助手-网页AI焦点问题说明.md` 的第 9 节，以及当时的日志分析。该说明文件已不在项目目录，本文据会话记录恢复。
- 验证范围：只用 DeepSeek 验证。其他站点(Kimi、千问、豆包等)的窗口层级和按键接收逻辑共用同一套代码，预期一致，未单独测试。

## 1. 问题

查词助手和网页 AI 是两个独立的置顶窗口。期望的操作是：

1. 查词助手在最上面，不点击波形图、字幕块或网页 AI。
2. 用方向键切换字幕行。
3. 按一次 Ctrl+Enter，当前行原文发给网页 AI，网页 AI 出现在最上面并盖住查词助手。
4. 按回车，查词助手回到最上面。

实际表现：Ctrl+Enter 往往没有反应，要连续按多次，或先点击波形图再按才稳定。

## 2. 走过的弯路

之前尝试过 Tk 绑定、WebView2 `AcceleratorKeyPressed`、全局低级键盘钩子、线程安全队列、隐藏或降低查词助手层级、显式抬高网页 AI、取消发送后的焦点恢复，均未稳定。当时推测是"WebView2 焦点下收不到按键"和"两个置顶窗口互抢层级"，并建议改成单窗口双标签。

日志分析后发现这两条推测不是主因：Ctrl+Enter 能收到并发送成功(`result='true'`)。结论是保留双窗口，小改两个文件。

## 3. 真实原因

1. **字幕表吃掉了 Ctrl+Enter（主因）。** `self.tree` 把 `<Return>` 绑定到 `_on_lookup_enter` 并返回 `'break'`。Tk 的 `<Return>` 也匹配带 Ctrl 的回车，所以焦点在字幕表时，Ctrl+Enter 被当成"回车打开查词助手"，窗口级 `<Control-Return>` 收不到。日志表现是查词助手与编辑器每秒往返一次，且没有任何"Ctrl+Enter 路由"行。
2. **合成 Enter 时 Ctrl 还按着。** 网页找不到发送按钮时，`_native_send_enter` 用 `keybd_event` 合成 Enter。此时 Ctrl 未松开，网页收到的是 Ctrl+Enter，不会发送。合成的 Enter 又被页面当成新的 Ctrl+Enter，形成循环(日志连续刷"原生 Enter 发送")，并漏给编辑器重新打开查词助手。
3. **同一次按键处理两遍。** Tk 绑定与页面 JS 转发(`/send-web-ai`)两条路径同时触发。
4. **发送后网页 AI 被压下去。** `send_external()` 在 350ms 后调用 `_restore_parent_focus()`，`parent.focus_force()` 让刚抬起的网页 AI 落到编辑器后面。回车打开查词助手时排的 200ms"焦点还给编辑器"定时器，若在 Ctrl+Enter 之后才触发，也会压低网页 AI。
5. **网页 AI 窗口越界（次要）。** 保存位置 `573x725+1335+94`，Tk 逻辑屏幕宽 1536，右边界 1908 超出屏幕。原恢复检查只要求 `x < sw - 80`，放行了该位置。此前用 `GetSystemMetrics` 做检查，在 DPI 缩放下返回约 1920，误判窗口在屏幕内。

## 4. 修复内容

### `ui/editor/subtitle_editor_window.py`

- `_on_lookup_enter`：检测到 Ctrl(无 Shift)时直接转给 `_send_web_ai_app`，不再当成回车打开查词助手。
- `_send_web_ai_app`：300ms 去重；进入时取消尚未触发的 `_focus_editor_after_lookup` 定时器(新增 `self._lookup_focus_job`)。
- 查词助手窗口 `dlg` 自己绑定 `<Control-Return>`、`<Control-KP_Enter>`、`<Control-Shift-Return>`、`<Control-Shift-KP_Enter>`。

### `ui/editor/deepseek_web.py`

- `_restore_geometry`：恢复位置时用 Tk 逻辑屏幕尺寸(已含 DPI 缩放)把窗口夹回屏幕内。
- 新增 `_ensure_on_screen()`：每次发送前矫正越界，并写日志 `[WebAI] 窗口越界已矫正`。
- `send_external`：发送前 `deiconify`、矫正位置、`focus_force`，并把 `-topmost` 关掉再打开一次，排到所有置顶窗口之上。
- 新增 `_raise_no_activate()`：`SetWindowPos(HWND_TOPMOST, SWP_NOSIZE|SWP_NOMOVE|SWP_NOACTIVATE)`。`_restore_parent_focus` 把焦点还给编辑器后，立即和 120ms 后各调用一次，网页 AI 留在最上面且不抢键盘焦点。
- `_native_send_enter`：1.5 秒防抖；网页 AI 不是前台窗口时跳过；用 `GetAsyncKeyState` 等 Ctrl 松开后再合成 Enter(最多 300ms，早于 350ms 的焦点恢复)。

## 5. 设计取舍

- 保留发送后把焦点还给编辑器：用户发送后还要用方向键切行。靠"发送后重新抬升且不激活"让两个要求同时成立。
- API AI 路由不变：查词助手可见且 API AI 可用时，Ctrl+Enter 仍发给 API AI；Ctrl+Shift+Enter 强制发网页 AI。
- 不做单窗口双标签重构：预计 350–900 行，风险中到中高，且问题根因不在双窗口架构。
- 能否真正发出消息取决于各站点的 `send_selectors` 是否有效，网站改版会使其失效，与本次修复无关。

## 6. 排查要点

日志文件：`C:\Users\JINGDAN\.video_subtitle_app\logs\SubtitleLearn_debug.log`

| 日志行 | 含义 |
|---|---|
| `[WebAI] Ctrl+Enter 路由` | 每次按键应出现一次。缺失说明按键没到发送逻辑 |
| `[WebAI] 外部发送 ... result=` | `true` 已触发；`false` 没找到内容或发送按钮 |
| `[WebAI] 原生 Enter 发送` / `跳过` | 不应连续刷屏 |
| `[WebAI] 窗口越界已矫正` | 出现说明保存位置越界 |
| `foreground` 记录 | 看谁是前台窗口、持续多久 |

打包注意：必须用项目 `.venv`(`D:\桌面\video_subtitle_cut\.venv`)。系统 Python 缺少 pythonnet、webview、tkinterdnd2、xxhash，查词助手和网页 AI 会无法运行。构建脚本不会带上 `tools\JP_ANNOTATOR` 和 `data\`，需从上一版 `dist` 复制。

## 7. 查词助手的其他改动（未提交，来自当前工作区）

以下改动出现在当前未提交的 `lookup_web.py` 中，与焦点问题无直接关系，不是 11-29 那次修复的一部分，列在这里便于对照：

- 嵌套弹窗的位置和大小持久化：`saveNestedBounds()` 写入 `localStorage` 并 POST `/nested-bounds`，由 `save_nested_bounds()` 原子写入 `lookup_web_nested.json`。拖动改为按增量计算。
- 生词本记录原形：服务端返回 `lemma`、`lemma_source`，前端仅在选中文本与查词结果的 surface 一致时采用原形。缓存版本升到 `vsa_lookup_cache_v40`。
- 原生窗口显示改到后台线程并用 `ShowWindowAsync`，避免子进程窗口无响应时编辑器"未响应"(此项已在 `_native_show` 中，来源提交未确认)。

## 8. 验证清单

1. 同时打开查词助手和网页 AI，按回车让查词助手在最上面，不点任何地方，用方向键切行，按一次 Ctrl+Enter：网页 AI 在最上面，内容已发送。
2. 发送后方向键仍能切行(焦点在编辑器)，再按一次 Ctrl+Enter 仍有效。
3. 按住 Ctrl 触发发送，只发送一次，不连续刷"原生 Enter 发送"。
4. 把网页 AI 窗口拖到屏幕右侧之外后重启，窗口被夹回屏幕内。
5. 切换 Kimi、豆包等站点各试一次，确认发送。

## 9. 2026-12-07 再次复现与最终修复

- 复现版本：SubtitleLearn 2.5.9。
- 现象：查词助手置顶、网页 AI 在下，点击波形后 Ctrl+Enter 无反应；日志中查词助手与编辑器每秒来回抢前台。
- 旧修复未覆盖：第 8 节验证条件是“不点击波形图、字幕块或网页 AI”；点击波形后的焦点路径没有测试。
- 直接原因：查词助手窗口 `<FocusIn>/<Activate>` → `_restore_lookup_web_focus()` → `web.focus_web()` 再次触发窗口激活，形成自激循环。该逻辑从 v2.4.3 起存在，v2.4.3–v2.6.0 备份均未包含保护。
- 处理：
  1. 保留 `_on_lookup_enter` 的 Ctrl+Enter 路由。
  2. 不再自动监听查词窗口 `<Activate>/<FocusIn>`，移除自动 `focus_web()`；WebView 页面点击后由系统原生聚焦。
  3. 保留波形点击焦点交接和 `_send_web_ai_app` 的 300ms 去重。
  4. Ctrl+Enter 时取消 `_lookup_focus_job` 与 `_lookup_web_focus_job`。
  5. 网页 AI 发送后仍恢复编辑器焦点并保持置顶。
- 验证日志：点击波形后不再出现连续 `[查词焦点] 查词窗口激活`；`[WebAI] Ctrl+Enter -> 网页 AI` 与 `result='true'` 正常。
- 取舍：点击查词助手标题栏后，键盘可能需先点击 WebView 页面内容；不再为了自动聚焦而抢编辑器焦点。

