# -*- coding: utf-8 -*-
"""主程序项目 ↔ 字幕编辑器的桥接（C1：单项目、显式同步）。

- 只从数据库的 subtitle_segments 取数据（project.subtitle_path 可能过期）；
- 编辑器里的每条 entry 带隐藏的 seg_id；
- 同步时按 id 做 diff：更新 / 新增 / 删除，事务写回；
- 时间变了清全部切片文件，只改文字清 subtitle_file。
"""

import hashlib


def split_entry_text(text: str):
    """编辑器约定：第一行原文，其余行译文（和 SubtitleEditorWindow._split_text 一致）"""
    primary, _, rest = (text or '').partition('\n')
    return primary, rest


def segment_text(seg):
    """SubtitleSegment -> (原文, 译文)，兼容 text_primary 为空的老数据"""
    primary = seg.text_primary
    secondary = seg.text_secondary
    if not primary:
        primary, secondary = split_entry_text(seg.text or '')
    return primary or '', secondary or ''


def segment_to_entry(seg):
    primary, secondary = segment_text(seg)
    text = primary + ('\n' + secondary if secondary else '')
    return {'start': float(seg.start_time), 'end': float(seg.end_time),
            'text': text, 'seg_id': seg.id}


def baseline_from_segments(segments):
    out = {}
    for seg in segments:
        primary, secondary = segment_text(seg)
        out[seg.id] = {
            'start': float(seg.start_time), 'end': float(seg.end_time),
            'primary': primary, 'secondary': secondary,
            'video_file': seg.video_file, 'audio_file': seg.audio_file,
            'subtitle_file': seg.subtitle_file,
        }
    return out


def segments_fingerprint(segments):
    """内容快照：检测编辑器打开期间主程序是否改过同一项目"""
    h = hashlib.sha1()
    for seg in sorted(segments, key=lambda s: (s.id or 0)):
        primary, secondary = segment_text(seg)
        h.update(f"{seg.id}|{float(seg.start_time):.6f}|{float(seg.end_time):.6f}|"
                 f"{primary}|{secondary}\n".encode('utf-8'))
    return h.hexdigest()


def load_project_context(project_id, on_synced=None):
    from database.manager import db_manager
    project = db_manager.get_project(project_id)
    if project is None:
        raise ValueError(f"项目 {project_id} 不存在")
    segments = db_manager.get_all_segments_by_project(project_id)
    return {
        'project': project,
        'segments': segments,
        'entries': [segment_to_entry(s) for s in segments],
        'baseline': baseline_from_segments(segments),
        'fingerprint': segments_fingerprint(segments),
        'on_synced': on_synced,
    }


def make_sync_plan(entries, baseline):
    """把编辑器 entries 和导入基线做 diff。
    返回 {'updates','inserts','deletes','counts'}，不写数据库。"""
    updates, inserts, deletes = [], [], []
    seen = set()
    for entry in entries:
        sid = entry.get('seg_id')
        if sid is not None:
            if sid in seen:
                raise ValueError(f"编辑器里有重复的片段 id {sid}")
            seen.add(sid)
        primary, secondary = split_entry_text(entry.get('text', ''))
        text = primary + ('\n' + secondary if secondary else '')
        start, end = float(entry.get('start', 0.0)), float(entry.get('end', 0.0))
        if end < start:
            start, end = end, start
        if sid is None:
            inserts.append({'start_time': start, 'end_time': end, 'text': text,
                            'text_primary': primary, 'text_secondary': secondary or None})
            continue
        old = baseline.get(sid)
        if old is None:
            raise ValueError(f"未知片段 id {sid}，请重新从项目载入")
        old_secondary = old.get('secondary') or ''
        changed_time = (abs(start - old['start']) > 1e-9 or abs(end - old['end']) > 1e-9)
        changed_text = (primary != old.get('primary', '') or secondary != old_secondary)
        if not (changed_time or changed_text):
            continue
        video_file = old.get('video_file')
        audio_file = old.get('audio_file')
        subtitle_file = old.get('subtitle_file')
        if changed_time:
            video_file = audio_file = subtitle_file = None
        elif changed_text:
            subtitle_file = None
        updates.append({'id': sid, 'start_time': start, 'end_time': end, 'text': text,
                        'text_primary': primary, 'text_secondary': secondary or None,
                        'video_file': video_file, 'audio_file': audio_file,
                        'subtitle_file': subtitle_file})
    deletes = [sid for sid in baseline if sid not in seen]
    return {
        'updates': updates,
        'inserts': inserts,
        'deletes': deletes,
        'counts': {'update': len(updates), 'insert': len(inserts), 'delete': len(deletes)},
    }


def backup_database(db_path):
    """同步前备份数据库；创建后按保留策略自动清理旧备份。"""
    from database.backup_manager import create_db_backup
    return create_db_backup(db_path)


def current_fingerprint(project_id):
    from database.manager import db_manager
    return segments_fingerprint(db_manager.get_all_segments_by_project(project_id))


def rebuild_baseline(project_id):
    from database.manager import db_manager
    segments = db_manager.get_all_segments_by_project(project_id)
    return segments, baseline_from_segments(segments), segments_fingerprint(segments)
