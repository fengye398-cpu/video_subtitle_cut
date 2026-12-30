# 新增：Cohere Transcribe 2 本地语音识别

> 交接文档 · 2026-12-08
> 状态：**已跑通并完成打包验证**，与原有 whisper.cpp 分支并存。

---

## 1. 一句话概述

在原有「本地 whisper.cpp」之外，新增一条**同进程**的本地识别引擎，用
`cohere-transcribe-2.0`（GGUF 模型，transcribe.cpp 运行时）。按模型扩展名
自动分流，两者共用同一套设置界面和识别入口。

在 RTX 3050 Laptop（4 GB 显存）实测：**单条 3～5 秒字幕从约 4 秒降到 0.2 秒**。

---

## 2. 为什么要做

原方案用 whisper.cpp + `ggml-large-v3.bin`（2.95 GB）。问题出在显存：
large-v3 权重 3094 MB，加计算缓冲超过 4 GB 显存，触发 PCIe 溢出，导致每次
识别都要 4 秒以上（1 秒片段也要 6.9 秒）。

换成 cohere Q8_0（2242 MiB）后能全驻显存，速度恢复正常。

### 实测对比（同一台机器、同一批日语素材）

| 片段长度 | whisper large-v3（CUDA 路径） | whisper large-v3（纯 CPU） | **cohere Q8_0（Vulkan）** | cohere Q8_0（纯 CPU） |
|---:|---:|---:|---:|---:|
| 1 s | 6 920 ms | 18 950 ms | **103 ms** | 553 ms |
| 3 s | 3 866 ms | 19 507 ms | **140 ms** | 1 243 ms |
| 5 s | 4 194 ms | 20 068 ms | **181 ms** | 2 039 ms |
| 10 s | 4 029 ms | 19 088 ms | **241 ms** | 3 917 ms |
| 30 s | 11 150 ms | 41 777 ms | **490 ms** | 11 639 ms |

两个关键结论：

1. **whisper 的耗时与音频长度无关**（固定按 30 秒窗口跑编码器），所以短片段
   特别吃亏；cohere 按实际长度计算。
2. 即使在**纯 CPU** 上，cohere 也比 whisper 快 10～15 倍。

### 逐后端对比（cohere Q8_0，仅运行时库不同）

| 后端 | 运行库体积 | 稳态速度 | 首次调用 |
|---|---:|---:|---:|
| CUDA | 295 MB + 925 MB NVIDIA 依赖 = **1220 MB** | 55～80× 实时 | 0.4 s |
| **Vulkan** | **54 MB** | 35× 实时 | 16 s（编译着色器，需预热） |
| CPU | 同上 54 MB | 2.5× 实时 | 无 |

**CUDA 与 Vulkan 输出文本逐字相同**，实测三组完全一致。Vulkan 只慢 1.6 倍，
但体积小 22 倍，因此最终只做 Vulkan 包。

---

## 3. 架构

```
core/asr.py :: transcribe_file(路径)
        │
        ├── 模型是 *.bin  →  core/local_asr.py  →  whisper-server.exe 子进程 + HTTP
        │                                          （原样保留，99 种语言）
        │
        └── 模型是 *.gguf →  core/cohere_asr.py →  transcribe_cpp 同进程调用
                                                   （14 种语言，快 14 倍）
```

分流判据是**设置里选中的模型文件扩展名**，不是新增开关。

### 共用 / 不共用

| 共用 | 不共用 |
|---|---|
| 设置界面、模型选择框、后端选项、语言设置 | 引擎实现 |
| 识别入口 `asr.transcribe_file()` | 子进程 / 端口 / HTTP（cohere 不需要） |
| 错误提示、超时、结果结构 `{'ok','text',...}` | 模型格式与语言覆盖范围 |

---

## 4. 改动清单

| 文件 | 改动 | 回滚 |
|---|---|---|
| `core/cohere_asr.py` | **新增**（约 460 行，v2） | 删除该文件 |
| `core/asr.py` | 新增 `_transcribe_local_gguf()`；`_transcribe_whisper()` 开头加 4 行分流 | 删函数 + 删分支 |
| `ui/editor/settings_dialog.py` | 模型选择框加 `*.gguf` 过滤器；提示文案改为「ggml-*.bin 或 *.gguf」 | 恢复原 `("Whisper GGML", "*.bin")` |
| `tools/LocalASR/cohere/` | **新增** 54 MB 运行库 | 删除目录 |

`.bin` 链路**一行未改**，现有用户与既有模型不受影响。

---

## 5. 引擎行为（`core/cohere_asr.py`）

| 机制 | 说明 | 相关常量/配置 |
|---|---|---|
| **模型常驻** | 加载一次（3.5～4 s）后复用，后续 0.19 s/条 | — |
| **预热** | 加载后用 1 秒静音跑一次，吃掉 Vulkan 首次着色器编译（约 16 s） | `WARMUP_SAMPLES` |
| **后端回退** | `auto` → Vulkan，失败 → CPU；`cuda` → CUDA/Vulkan/CPU | `asr.local.backend` |
| **显存不足重试** | 推理抛异常 → 释放模型 → 重试一次 → 仍失败切 CPU 并写回配置 | — |
| **闲置释放** | 后台守护线程，10 分钟无识别则 `unload()` | `asr.local.idle_unload` |
| **长片段切块** | 超过安全窗口（日语 14 s / 其它 34 s）按能量低谷切开再拼文本 | `_max_audio_seconds()` |
| **语言归一** | `zh-CN` → `zh`；不在 14 种内则退回自动检测 | `normalize_language()` |

对外接口：

```python
cohere_asr.status()        # 状态字典，给设置界面用
cohere_asr.preload()       # 提前加载 + 预热（可选）
cohere_asr.transcribe_wav(path, language='ja')  # -> {'ok','text',...}
cohere_asr.unload()        # 释放显存
```

---

## 6. 运行库与模型

### 运行库（已就位）

```
tools\LocalASR\cohere\            54.3 MB / 21 个文件
├── README.txt
└── transcribe_cpp\
    ├── __init__.py, _abi.py, _generated.py, _library.py, errors.py
    └── _native\
        ├── transcribe.dll          2.5 MB   引擎主体
        ├── ggml-vulkan.dll        41.3 MB  Vulkan 后端
        ├── ggml-cpu-*.dll ×9      10 MB    CPU 后端（按 CPU 型号自动选择）
        └── ggml-base.dll / ggml.dll
```

**不需要 pip 安装**。`cohere_asr._mount_pack()` 在运行时把该目录插入
`sys.path`，`import transcribe_cpp` 直接从包内 `_native` 加载 DLL。

压缩包另存：`SubtitleLearn-Cohere-Pack.zip`（约 17.5 MB）。当前仓库可用
`生成Cohere运行库包.bat` 或 `video_subtitle_app\build_cohere_pack.py` 从已安装的
`tools\LocalASR\cohere` 重新生成该压缩包；模型不包含在包内。

### 模型（不随包分发，用户自备）

| 项目 | 说明 |
|---|---|
| 下载地址 | https://huggingface.co/handy-computer/cohere-transcribe-2.0-gguf |
| 推荐 | `cohere-transcribe-2.0-Q8_0.gguf`，2.35 GB，Apache-2.0 |
| 放置位置 | `tools\LocalASR\models\`（也可任意路径，在设置里选） |
| 显存 | Q8_0 约 2.2 GB；Q4_K_M 约 1.4 GB 更省 |
| 语言 | 14 种：en fr de it es pt el nl pl zh ja ko vi ar（**无俄语/泰语等**） |

---

## 7. 打包说明

`build_config.py::copy_local_asr()`（第 476 行）会整目录复制
`tools\LocalASR\`，忽略 `cuda`、`*.bin`、`*.gguf` 等。`cohere\` 内只有
`.dll/.py/.json/.txt`，**不会被 ignore 命中，自动随包带上，打包脚本无需修改**。

打包后路径对应冻结版的 `_app_root()`：

```
dist\SubtitleLearn\SubtitleLearn.exe
dist\SubtitleLearn\tools\LocalASR\cohere\transcribe_cpp\_native\ggml-vulkan.dll
                                                                ↑ 正好匹配
```

主包体积增加 **54 MB**。若希望主包不带，可改为可选包：用户自行解压
`SubtitleLearn-Cohere-Pack.zip`；缺失时 `_mount_pack()` 会给出明确路径提示。

---

## 8. 性能与资源实测

| 项目 | 数值 |
|---|---|
| 模型加载 | 3.5～4 s（一次性） |
| 预热 | 0.4 s（着色器已缓存）/ 约 16 s（全新机器首次） |
| 单条识别（3～5 s 字幕） | 0.10～0.20 s |
| ffmpeg 切片 | 约 80 ms（**已成为整条链路的新瓶颈**） |
| 模型常驻显存 | 2225 MiB |
| 视频播放同时进行 | 额外 9～26 MiB，识别速度无衰减（0.15～0.32 s） |
| 释放后显存回落 | 干净回收（3314 → 1132 MiB） |

20 条 3～5 秒字幕端到端：**5.7 秒**（切片 82 ms + 识别 202 ms/条）。

---

## 9. 踩过的坑（避免重复）

1. **日语不能用长窗口**：超过约 20 秒解码会重复退化，撞 512 token 上限，只
   输出最后一句（实测 33.8 秒窗口丢掉 70% 内容）。8～10 秒窗口反而能输出正确
   汉字与标点。已按语言自动限制窗口长度。
2. **不要依赖模型内部的 35 秒切块**：它的切点不受控，容易切在词中间。已在
   外面自己做能量低谷切块。
3. **中文/日文词级时间戳会丢字**（81 字只返回 71 字），若将来需要时间戳，
   必须用 difflib 把词序列回溯对齐到 `result.text`。
4. **auto 语言模式下中日文时间戳会塌缩成一个词**，需要按文字脚本（假名/汉字）
   显式重跑。
5. **whisper.cpp 在 Windows 上读不了含中文的路径**：必须把 cwd 设为模型目录、
   只传文件名（你现有 `local_asr.py` 已处理）。
6. **Vulkan 首次调用要编译着色器**（约 16 秒），必须预热，不能留给用户第一次识别。

---

## 10. 已知限制

| 限制 | 影响 | 规避 |
|---|---|---|
| 仅 14 种语言 | 俄语、泰语等无法识别 | 保留 whisper 分支（`.bin`）|
| 长片段拼接可能轻微重复 | 只影响手动选 60 s 以上音频 | App 按字幕行切，遇不到 |
| 低于 3 GB 显存的机器 | 加载失败 | 自动退 CPU（1.2～2.0 s/条） |
| 模型不进包 | 用户需自行下载 2.35 GB | 设置界面引导 + 缺失时报明确路径 |
| transcribe.cpp 许可证 | 未核对 | **发布前需确认**（模型权重为 Apache-2.0） |

---

## 11. 可选的后续改进

1. **设置界面加状态显示**：`cohere_asr.status()` 已返回现成字典（可用性、
   已加载、后端、偏好、闲置时间、最近错误），加一行文字 + 一个「预加载」按钮。
2. **文案统一**：`asr.provider_label()` 仍返回「本地 Whisper」，现在底层可能
   跑 cohere，建议改为「本地识别」。
3. **设置项**：`asr.local.idle_unload`（闲置释放分钟数）目前走默认 10 分钟，
   没有 UI。
4. 如需更高速度，可追加 CUDA 增强包（1220 MB），但收益仅 1.6 倍，不建议。

---

## 12. 验证记录

- 干净 Python 3.10（未安装任何依赖）从 `tools\LocalASR\cohere` 加载成功
- `available=True`，首次识别 4.11 s，第二次 0.19 s，60 s 长片段 2.65 s
- 常驻显存 3314 MiB，`unload()` 后回落 1132 MiB
- 模型常驻 + mpv 播放 1080p 同时进行，识别 0.15～0.32 s，无异常
- **用户已自行打包并跑通**

## 13. 相关工具脚本（临时，位于 `D:\cohere-transcribe\`）

| 脚本 | 用途 |
|---|---|
| `bench_backends.py` | 对比 CUDA / Vulkan / CPU 速度与文本一致性 |
| `bench_clip.py` | 按片段长度测推理延迟（含 ffmpeg 切片） |
| `bench_whisper.py` | whisper-server 基准（复刻 App 启动方式） |
| `srt_tool.py` | 独立音视频转 SRT 工具（本次开发的副产品） |
