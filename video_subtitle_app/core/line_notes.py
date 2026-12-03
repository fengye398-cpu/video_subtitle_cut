# -*- coding: utf-8 -*-
"""字幕行备注 sidecar：<字幕>.notes.json。"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


def notes_path(srt_path: str, project_id=None) -> Path:
    base = str(srt_path or '').strip()
    if base:
        return Path(base + '.notes.json')
    name = f'project_{project_id}.notes.json' if project_id else 'notes.json'
    return Path(tempfile.gettempdir()) / 'SubtitleLearn' / name


def entry_key(entry: dict) -> str:
    sid = (entry or {}).get('seg_id')
    if sid is not None:
        return f'seg:{sid}'
    try:
        start = round(float((entry or {}).get('start', 0.0)), 3)
        end = round(float((entry or {}).get('end', 0.0)), 3)
    except (TypeError, ValueError):
        start, end = 0.0, 0.0
    return f't:{start:.3f}:{end:.3f}'


def load(path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save(path, notes: dict) -> bool:
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + '.tmp')
        tmp.write_text(json.dumps(notes or {}, ensure_ascii=False, indent=2),
                       encoding='utf-8')
        os.replace(tmp, path)
        return True
    except Exception:
        return False
