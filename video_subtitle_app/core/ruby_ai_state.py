# -*- coding: utf-8 -*-
"""AI 注音的“该字幕已经生成过音标”状态。

只记录状态，不保存字幕内容，不写 .ruby.json。

新路径（所有分发包共用，换版本不会丢）：
    %USERPROFILE%\\.video_subtitle_app\\data\\ruby_ai_state.json

旧版程序目录 data\\ 与 %LOCALAPPDATA%\\SubtitleLearn 下的状态/规则会在
第一次运行时自动合并过来，之后不再写程序目录。
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import sys
from pathlib import Path

try:
    from .ai_rules_guide import RULES_GUIDE
except Exception:
    RULES_GUIDE = ""

_LOCK = threading.RLock()
_MAX_ENTRIES = 2000
_STATE_MIGRATED = False
_AI_DIR_MIGRATED = False


def app_dir() -> Path:
    """程序所在目录；只用于迁移旧版程序目录 data\\ 下的状态。"""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def user_data_dir() -> Path:
    """与分发包无关的稳定用户数据目录。"""
    return Path.home() / '.video_subtitle_app' / 'data'


def _legacy_state_paths() -> list[Path]:
    out = [app_dir() / 'data' / 'ruby_ai_state.json']
    base = os.environ.get('LOCALAPPDATA') or str(Path.home() / '.subtitlelearn')
    out.append(Path(base) / 'SubtitleLearn' / 'ruby_ai_state.json')
    return out


def _legacy_ai_dirs() -> list[Path]:
    out = [app_dir() / 'data' / 'ai_review']
    base = os.environ.get('LOCALAPPDATA') or str(Path.home() / '.subtitlelearn')
    out.append(Path(base) / 'SubtitleLearn' / 'ai_review')
    return out


def _read_json(path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_json(path: Path, data: dict) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + '.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                       encoding='utf-8')
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def _merge_legacy_state(dest: Path):
    """合并旧版各分发包/本地目录里的状态，按 updated 取较新的记录。"""
    merged = _read_json(dest) if dest.is_file() else {}
    changed = False
    for src in _legacy_state_paths():
        if not src.is_file():
            continue
        old = _read_json(src)
        for key, item in old.items():
            if not isinstance(item, dict):
                continue
            cur = merged.get(key)
            if (not isinstance(cur, dict)
                    or str(item.get('updated', '')) >= str(cur.get('updated', ''))):
                merged[key] = item
                changed = True
    if merged and (changed or not dest.exists()):
        _write_json(dest, merged)


def state_path() -> Path:
    global _STATE_MIGRATED
    p = user_data_dir() / 'ruby_ai_state.json'
    with _LOCK:
        if not _STATE_MIGRATED:
            _STATE_MIGRATED = True
            _merge_legacy_state(p)
    return p


def identity(srt_path='', video_path='') -> str:
    raw = str(srt_path or video_path or '').strip()
    if not raw:
        return ''
    try:
        return os.path.normcase(os.path.abspath(raw))
    except Exception:
        return raw


def _merge_ai_dir(src: Path, dest: Path):
    """把旧规则/缓存目录里缺失的文件补到用户目录；已有文件不覆盖。"""
    if not src.is_dir():
        return
    try:
        files = [p for p in src.rglob('*') if p.is_file()]
    except Exception:
        return
    for old in files:
        try:
            rel = old.relative_to(src)
            new = dest / rel
            if new.exists():
                continue
            new.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old, new)
        except Exception:
            continue


def ai_dir() -> Path:
    """AI 规则/缓存目录（所有分发包共用）：用户目录\\data\\ai_review。"""
    global _AI_DIR_MIGRATED
    p = user_data_dir() / 'ai_review'
    with _LOCK:
        try:
            p.mkdir(parents=True, exist_ok=True)
            if not _AI_DIR_MIGRATED:
                _AI_DIR_MIGRATED = True
                for src in _legacy_ai_dirs():
                    _merge_ai_dir(src, p)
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
    return _read_json(p)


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
        return _write_json(state_path(), data)
