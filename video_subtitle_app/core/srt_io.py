#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
SRT 读写（字幕编辑器专用，独立于数据库）

- 读取时记住编码和换行风格，保存时原样写回
- 保存前备份为 xxx.backup.srt；备份已存在则不覆盖（保留最早的原始文件）
- 先写临时文件再替换，写失败不会损坏原文件
"""

import os
import re
import shutil
from typing import Dict, List, Tuple

_TIME_RE = re.compile(r'(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})')


def parse_time(text: str) -> float:
    """'00:01:02,345' 或 '1.5'（秒）-> 秒；格式不对抛 ValueError"""
    text = text.strip()
    m = _TIME_RE.fullmatch(text)
    if m:
        h, mi, s, ms = m.groups()
        return int(h) * 3600 + int(mi) * 60 + int(s) + int(ms.ljust(3, '0')) / 1000.0
    return float(text)


def format_time(sec: float) -> str:
    if sec < 0:
        sec = 0.0
    total_ms = int(round(sec * 1000))
    h, rem = divmod(total_ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _decode(raw: bytes) -> Tuple[str, str]:
    if raw.startswith(b'\xef\xbb\xbf'):
        return raw.decode('utf-8-sig'), 'utf-8-sig'      # 带 BOM，保存时也带
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16'), 'utf-16'
    try:
        return raw.decode('utf-8'), 'utf-8'              # 无 BOM 的 UTF-8 保持无 BOM
    except (UnicodeDecodeError, UnicodeError):
        pass
    # 旧日文字幕常见 CP932/Shift-JIS；旧中文字幕常见 GB18030。
    # 两者都可能“解码成功”，用假名密度和非法控制字符选择更像原文的一项。
    def score(text):
        kana = len(re.findall(r'[\u3040-\u30ff]', text))
        han = len(re.findall(r'[\u3400-\u9fff]', text))
        bad = text.count('\ufffd')
        ctrl = sum(1 for ch in text if ord(ch) < 32 and ch not in '\n\r\t')
        return kana * 5 + min(han, 2000) - bad * 20 - ctrl * 5

    best = None
    for enc in ('gb18030', 'cp932', 'shift_jis'):
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
        value = score(text)
        if best is None or value > best[0]:
            best = (value, text, enc)
    if best is not None:
        return best[1], best[2]
    return raw.decode('utf-8', 'replace'), 'utf-8' 


def read_srt(path: str) -> Tuple[List[Dict], str, str]:
    """返回 (条目列表, 编码, 换行符)。条目: {'start','end','text'}，按开始时间排序"""
    with open(path, 'rb') as f:
        raw = f.read()
    content, enc = _decode(raw)
    newline = '\r\n' if '\r\n' in content else '\n'
    content = content.replace('\r\n', '\n').replace('\r', '\n')

    entries: List[Dict] = []
    for block in re.split(r'\n\s*\n', content.strip('\n')):
        lines = block.split('\n')
        for i, line in enumerate(lines):
            if '-->' in line:
                left, right = line.split('-->', 1)
                try:
                    start, end = parse_time(left), parse_time(right.split()[0])
                except (ValueError, IndexError):
                    break
                text = '\n'.join(lines[i + 1:]).strip('\n')
                entries.append({'start': start, 'end': end, 'text': text})
                break
    entries.sort(key=lambda e: e['start'])
    return entries, enc, newline


def backup_path_of(path: str) -> str:
    base, _ = os.path.splitext(path)
    return base + '.backup.srt'


def write_srt(path: str, entries: List[Dict], encoding: str = 'utf-8-sig',
              newline: str = '\n', backup: bool = True) -> str:
    """写回 SRT，返回备份文件路径（未备份返回空串）。失败抛异常，原文件保持不变"""
    bak = ''
    if backup and os.path.exists(path):
        bak = backup_path_of(path)
        if not os.path.exists(bak):
            tmp_bak = bak + '.tmp'
            try:
                shutil.copy2(path, tmp_bak)
                os.replace(tmp_bak, bak)
            finally:
                if os.path.exists(tmp_bak):
                    try:
                        os.remove(tmp_bak)
                    except OSError:
                        pass

    parts = []
    for i, e in enumerate(entries, 1):
        text = (e.get('text') or '').replace('\r\n', '\n').replace('\r', '\n')
        parts.append(f"{i}\n{format_time(e['start'])} --> {format_time(e['end'])}\n{text}\n")
    data = ''.join(p + '\n' for p in parts).replace('\n', newline)

    # utf-16 编码不能再加 BOM 两次；Python 的 'utf-16' 会自动写 BOM
    tmp = path + '.tmp_write'
    try:
        with open(tmp, 'wb') as f:
            f.write(data.encode(encoding))
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return bak
