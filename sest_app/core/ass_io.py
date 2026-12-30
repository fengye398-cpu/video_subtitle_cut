# -*- coding: utf-8 -*-
"""极简 ASS 读取：把普通 ASS 或 kara_fx 生成的音标 ASS 还原成字幕行。"""
from __future__ import annotations

import re
from pathlib import Path

_TAG_RE = re.compile(r"\{[^}]*\}")


def _seconds(value: str) -> float:
    try:
        h, m, rest = str(value).strip().split(':')
        return int(h) * 3600 + int(m) * 60 + float(rest)
    except Exception:
        return 0.0


def _strip(text: str) -> str:
    text = _TAG_RE.sub('', str(text or ''))
    return text.replace(r'\N', '\n').replace(r'\n', '\n').strip()


def _karaoke_text(text: str) -> str:
    """{\k1}この{\k1}子|<こ → この子"""
    out = []
    for piece in re.split(r"\{[^}]*\}", str(text or '')):
        if not piece:
            continue
        out.append(piece.split('|', 1)[0])
    return ''.join(out).replace(r'\N', '\n').strip()


def read_ass(path: str) -> list:
    text = Path(path).read_text(encoding='utf-8-sig', errors='replace')
    rows = {}
    for raw in text.splitlines():
        if not (raw.startswith('Dialogue:') or raw.startswith('Comment:')):
            continue
        parts = raw.split(',', 9)
        if len(parts) < 10:
            continue
        start = round(_seconds(parts[1]), 3)
        end = round(_seconds(parts[2]), 3)
        style = parts[3].strip()
        effect = parts[8].strip().lower()
        body = parts[9]
        if effect == 'fx':
            continue
        if effect == 'karaoke' or ('template' in effect):
            primary = _karaoke_text(body)
        else:
            primary = _strip(body)
        if not primary:
            continue
        key = (start, end)
        item = rows.setdefault(key, {'start': start, 'end': end,
                                     'primary': '', 'secondary': ''})
        is_zh = ('zh' in style.lower() or 'translation' in style.lower()
                 or '译文' in style or '中文' in style)
        if is_zh:
            item['secondary'] = primary
        elif not item['primary']:
            item['primary'] = primary
    out = []
    for key in sorted(rows):
        item = rows[key]
        if not item['primary']:
            continue
        text = item['primary']
        if item['secondary']:
            text += '\n' + item['secondary']
        out.append({'start': item['start'], 'end': item['end'], 'text': text})
    return out
