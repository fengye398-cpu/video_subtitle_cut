# -*- coding: utf-8 -*-
"""AI 助手的默认配置，与参考程序 WINAPI 保持一致。"""

DEFAULT_BASE_URL = 'https://api.deepseek.com/v1'
DEFAULT_MODEL = 'deepseek-flash'
DEFAULT_HISTORY_ROUNDS = 8
DEFAULT_TEMPERATURE = 0.3
DEFAULT_FONT_SIZE = 13
DEFAULT_SYSTEM_PROMPT = (
    '你是一位专业的语言学习助手。请优先遵循用户在消息中给出的格式要求；'
    '若用户没有特别要求，则用简洁的中文回答，排版清晰。'
)
