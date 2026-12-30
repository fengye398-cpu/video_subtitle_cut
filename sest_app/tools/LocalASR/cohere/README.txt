SubtitleLearn · Cohere Transcribe 2 运行库（Vulkan + CPU）
=========================================================

这是什么
--------
transcribe.cpp 的 Python 绑定 + 原生库，用来在 SubtitleLearn 里跑
cohere-transcribe-2.0 的 GGUF 模型（离线语音识别）。

包含两种计算后端，同一个包，不需要另装：
  - Vulkan：有 Vulkan 显卡时自动使用（NVIDIA / AMD / 较新的 Intel 核显）
  - CPU   ：没有可用显卡时自动回退，x64 且支持 SSE4.2 即可

体积约 54 MB。不包含模型文件。


怎么安装
--------
把本压缩包里的 cohere 文件夹解压到：

    SubtitleLearn\tools\LocalASR\cohere\

解压后目录结构应该是：

    tools\LocalASR\cohere\transcribe_cpp\__init__.py
    tools\LocalASR\cohere\transcribe_cpp\_native\transcribe.dll
    tools\LocalASR\cohere\transcribe_cpp\_native\ggml-vulkan.dll
    ...


模型怎么办
----------
模型不包含在本包中，需要单独下载（Apache-2.0）：

    https://huggingface.co/handy-computer/cohere-transcribe-2.0-gguf

推荐 Q8_0（2.35 GB）：
    cohere-transcribe-2.0-Q8_0.gguf

放到 tools\LocalASR\models\ 下，然后在
设置 → AI → 语音识别 → 本地模型 里选中它（.gguf 文件）。

显存/内存参考：
    Q8_0  需要约 2.4 GB 显存（Vulkan）或 2.5 GB 内存（CPU）
    Q4_K_M 需要约 1.6 GB，更省资源


速度参考（RTX 3050 4GB / 12 线程 CPU，日语，每条字幕 3～5 秒）
----------------------------------------------------------------
    Vulkan  约 0.10 ～ 0.20 秒/条
    CPU     约 1.2  ～ 2.0  秒/条

首次使用 Vulkan 时会编译一次着色器，需要几秒预热，之后就是上面的速度。


常见问题
--------
Q: 提示运行库不可用？
A: 检查 tools\LocalASR\cohere\transcribe_cpp\_native\ 下的 DLL 是否被杀软
   拦截或删除，重新解压一次即可。

Q: 识别很慢？
A: 说明回退到 CPU 了。检查显卡驱动是否支持 Vulkan（N 卡 LTS 驱动都支持）。

Q: 支持哪些语言？
A: 14 种：en fr de it es pt el nl pl zh ja ko vi ar。
   注意日语必须用短音频（App 按字幕行识别，天然满足）。
