# -*- coding: utf-8 -*-
"""把编辑器当前 SRT 的人工注音规则映射到片段导出后的合并 SRT。

只在导出成功后调用；任何不确定情况都跳过并返回统计，绝不猜测行。
"""
from pathlib import Path
import shutil
import time

from core import srt_io


def _norm_text(text):
    return str(text or '').replace('\r\n', '\n').replace('\r', '\n').strip()


def _pick_merged_srt(out_dir, expected_texts, preferred_stem=''):
    best = None
    best_score = -1
    stem = str(preferred_stem or '').strip().lower()
    for p in Path(out_dir).glob('*.srt'):
        try:
            rows, _enc, _nl = srt_io.read_srt(str(p))
        except Exception:
            continue
        if not rows:
            continue
        texts = [_norm_text(r.get('text', '')) for r in rows]
        score = 0
        if len(rows) == len(expected_texts):
            score += 10
        score += sum(1 for a, b in zip(texts, expected_texts) if a == b)
        name = p.name.lower()
        if stem:
            if name == f'{stem}_video.srt':
                score += 30
            elif name == f'{stem}.srt':
                score += 25
            elif name.endswith('_video.srt') and name.startswith(stem):
                score += 20
            elif '_audio.srt' in name:
                score -= 10
        if score > best_score:
            best, best_score = p, score
    return best


def _row_for_rule(entries, overrides, op):
    """优先按旧时间精确匹配；否则仅当 surface 唯一匹配时才使用。"""
    try:
        old_a = float(op.get('start', 0))
        old_b = float(op.get('end', 0))
    except (TypeError, ValueError):
        return -1
    exact = []
    for i, e in enumerate(entries):
        try:
            if (abs(float(e.get('start', 0)) - old_a) <= 0.021
                    and abs(float(e.get('end', 0)) - old_b) <= 0.021):
                exact.append(i)
        except (TypeError, ValueError):
            continue
    if len(exact) == 1:
        return exact[0]
    surface = str(op.get('surface', '') or '').strip()
    if not surface:
        return -1
    hits = []
    for i, e in enumerate(entries):
        primary = str(e.get('primary', '') or e.get('text', '') or '')
        if surface in primary:
            hits.append(i)
    return hits[0] if len(hits) == 1 else -1


def write_remapped_ruby_sidecar(entries, segments, overrides, out_dir, source_srt='',
                                preferred_stem=''):
    """返回 {ok,path,total,mapped,skipped,reason}；失败不影响导出。"""
    result = {'ok': False, 'path': '', 'total': len(overrides or ()),
              'mapped': 0, 'skipped': 0, 'reason': ''}
    if not overrides:
        result['reason'] = '没有人工规则'
        return result
    if not segments:
        result['reason'] = '没有导出片段'
        return result
    if not out_dir or not Path(out_dir).is_dir():
        result['reason'] = '输出目录不存在'
        return result

    expected = [_norm_text(s.get('text', '')) for s in segments]
    final_srt = _pick_merged_srt(out_dir, expected, preferred_stem)
    if final_srt is None:
        result['reason'] = '没找到合并后的 SRT'
        return result
    try:
        final_rows, _enc, _nl = srt_io.read_srt(str(final_srt))
    except Exception as exc:
        result['reason'] = f'读取合并 SRT 失败: {exc}'
        return result
    if len(final_rows) != len(segments):
        result['reason'] = f'SRT 行数不匹配 ({len(final_rows)} != {len(segments)})'
        return result

    source_rows = []
    for seg in segments:
        try:
            source_rows.append(int(seg.get('source_row')))
        except (TypeError, ValueError):
            source_rows.append(-1)
    if len(set(r for r in source_rows if r >= 0)) != len([r for r in source_rows if r >= 0]):
        result['reason'] = '片段行映射重复'
        return result
    row_to_final = {r: i for i, r in enumerate(source_rows) if r >= 0}

    mapped = []
    skipped = 0
    for op in overrides:
        if not isinstance(op, dict):
            skipped += 1
            continue
        row = _row_for_rule(entries, overrides, op)
        fidx = row_to_final.get(row)
        if fidx is None:
            skipped += 1
            continue
        try:
            new = dict(op)
            new['start'] = round(float(final_rows[fidx]['start']), 3)
            new['end'] = round(float(final_rows[fidx]['end']), 3)
        except (KeyError, TypeError, ValueError):
            skipped += 1
            continue
        mapped.append(new)

    result['mapped'] = len(mapped)
    result['skipped'] = skipped
    if not mapped:
        result['reason'] = '没有可安全映射的规则'
        return result

    target = Path(str(final_srt) + '.ruby.json')
    try:
        if target.exists():
            bak = target.with_suffix(target.suffix + '.bak')
            if not bak.exists():
                shutil.copy2(target, bak)
        tmp = target.with_suffix(target.suffix + f'.{int(time.time())}.tmp')
        import json
        tmp.write_text(json.dumps(mapped, ensure_ascii=False, indent=2),
                       encoding='utf-8')
        tmp.replace(target)
    except Exception as exc:
        result['reason'] = f'写入规则失败: {exc}'
        return result
    result['ok'] = True
    result['path'] = str(target)
    return result
