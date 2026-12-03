# -*- coding: utf-8 -*-
"""AI 注音的“该字幕已经生成过音标”状态。

只记录状态，不保存字幕内容，不写 .ruby.json。
路径：程序目录\data\ruby_ai_state.json（绿色版相对路径）
"""
from __future__ import annotations

import json
import os
import threading
import time
import sys

try:
    from .ai_rules_guide import RULES_GUIDE
except Exception:
    RULES_GUIDE = ""
from pathlib import Path

_LOCK = threading.RLock()
_MAX_ENTRIES = 2000


def app_dir() -> Path:
    """绿色版数据目录：程序所在目录；开发环境为 video_subtitle_app。"""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _legacy_state_path() -> Path:
    base = os.environ.get('LOCALAPPDATA') or str(Path.home() / '.subtitlelearn')
    return Path(base) / 'SubtitleLearn' / 'ruby_ai_state.json'


def state_path() -> Path:
    p = app_dir() / 'data' / 'ruby_ai_state.json'
    try:
        old = _legacy_state_path()
        if not p.exists() and old.is_file():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(old.read_bytes())
    except Exception:
        pass
    return p


def identity(srt_path='', video_path='') -> str:
    raw = str(srt_path or video_path or '').strip()
    if not raw:
        return ''
    try:
        return os.path.normcase(os.path.abspath(raw))
    except Exception:
        return raw


def ai_dir() -> Path:
    """AI 规则/缓存目录：程序目录\data\ai_review。"""
    p = state_path().parent / 'ai_review'
    try:
        old = _legacy_state_path().parent / 'ai_review'
        if not p.exists() and old.is_dir():
            import shutil
            shutil.copytree(old, p, dirs_exist_ok=True)
    except Exception:
        pass
    try:
        p.mkdir(parents=True, exist_ok=True)
        guide = p / 'AI规则使用说明.txt'
        if RULES_GUIDE:
            try:
                old_guide = guide.read_text(encoding='utf-8-sig') if guide.exists() else ''
            except Exception:
                old_guide = ''
            if old_guide != RULES_GUIDE:
                guide.write_text(RULES_GUIDE, encoding='utf-8-sig')
    except Exception:
        pass
    return p


def _load() -> dict:
    p = state_path()
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get(srt_path='', video_path='') -> dict:
    key = identity(srt_path, video_path)
    if not key:
        return {}
    with _LOCK:
        item = _load().get(key)
        return dict(item) if isinstance(item, dict) else {}


def initialized(srt_path='', video_path='') -> bool:
    return bool(get(srt_path, video_path).get('initialized'))


def mark(srt_path='', video_path='', cache_key='', ai_used=False) -> bool:
    key = identity(srt_path, video_path)
    if not key:
        return False
    with _LOCK:
        data = _load()
        old = data.get(key) if isinstance(data.get(key), dict) else {}
        old.update({
            'initialized': True,
            'last_key': str(cache_key or ''),
            'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
            'ai_used': bool(ai_used or old.get('ai_used', False)),
        })
        data[key] = old
        if len(data) > _MAX_ENTRIES:
            ordered = sorted(data.items(), key=lambda kv: str(kv[1].get('updated', '')), reverse=True)
            data = dict(ordered[:_MAX_ENTRIES])
        p = state_path()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(p.suffix + '.tmp')
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
            os.replace(tmp, p)
            return True
        except Exception:
            return False
