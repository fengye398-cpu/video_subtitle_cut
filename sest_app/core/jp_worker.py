# -*- coding: utf-8 -*-
"""常驻 JP 注音 worker：导入和词典只加载一次，逐行处理。"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

TOOL_DIR = sys.argv[1]
# 协议走复制出来的原始 stdout；导入/工具自己的输出重定向到 stderr。
_protocol = os.fdopen(os.dup(1), 'w', encoding='utf-8', buffering=1)
os.dup2(2, 1)
sys.stdout = sys.stderr
sys.path.insert(0, TOOL_DIR)
os.chdir(TOOL_DIR)

import phonetic_tool  # noqa: E402

processor = phonetic_tool.SubtitleProcessor(logger=lambda _s: None)


def _srt_time(value: float) -> str:
    ms = int(round(max(0.0, float(value or 0)) * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def annotate(req):
    out_dir = Path(tempfile.gettempdir()) / 'jp_worker_out'
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    srt = out_dir / 'input.srt'
    text = str(req.get('text') or '')
    srt.write_text(
        '1\n' + _srt_time(req.get('start', 0)) + ' --> ' +
        _srt_time(req.get('end', 0)) + '\n' + text + '\n',
        encoding='utf-8-sig')
    processor.context_rules = {}
    with contextlib.redirect_stdout(sys.stderr):
        processor.process_subtitles(
            str(srt), output_dir=str(out_dir),
            export_format='注音ass格式',
            phonetic_mode=str(req.get('mode') or 'japanese'))
    cands = sorted(out_dir.glob('*_merged_actual.ass'),
                   key=lambda p: p.stat().st_mtime)
    if not cands:
        raise RuntimeError('注音工具没有生成 ASS')
    return str(cands[-1])


for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
        if req.get('cmd') == 'stop':
            break
        path = annotate(req)
        print(json.dumps({'ok': True, 'path': path}, ensure_ascii=False),
              file=_protocol, flush=True)
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False),
              file=_protocol, flush=True)
