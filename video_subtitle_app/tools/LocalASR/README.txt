SubtitleLearn LocalASR runtime packs
====================================

LocalASR-CPU.zip
  解压到 SubtitleLearn\tools\LocalASR\
  生成 cpu\ 目录。主程序已自带 CPU 运行库，此包用于备份/修复。

LocalASR-CUDA.zip
  解压到 SubtitleLearn\tools\LocalASR\
  生成 cuda\ 目录。之后在 设置 → AI → 语音识别：
    本地后端：自动（推荐）
    本地模型：选择 ggml-*.bin
  程序会优先使用 CUDA，驱动或运行库不兼容时自动回退 CPU。

两个包都不包含模型。模型必须由用户自行准备。
FFmpeg、Aegisub 和模型都不在这些运行库包中。
