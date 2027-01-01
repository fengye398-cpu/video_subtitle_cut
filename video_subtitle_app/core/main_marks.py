# -*- coding: utf-8 -*-
"""主程序独立标记存储（与编辑器 learned sidecar 隔离）。"""
import hashlib
import json
import time
from pathlib import Path

from config.user_paths import settings_path

DEFAULT_MARKS = (
    {'id': 'fav', 'name': '收藏'},
    {'id': 'important', 'name': '重点'},
)


class MainMarkStore:
    """main_marks.json：按 project_id:segment_id 保存多标记。"""

    def __init__(self, path=None):
        self.path = Path(path) if path else settings_path('main_marks.json')
        self.marks = []
        self.items = {}
        self.filter = {'learned': 'all', 'marks': [], 'mode': 'any'}
        self._load()

    def key(self, project_id, segment_id):
        return f'{project_id}:{segment_id}'

    def _load(self):
        raw = None
        if self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding='utf-8'))
            except Exception:
                raw = None
        if not isinstance(raw, dict):
            raw = {}
        marks = []
        seen_ids, seen_names = set(), set()
        raw_marks = raw.get('marks')
        if raw_marks is None:
            raw_marks = DEFAULT_MARKS
        if isinstance(raw_marks, (list, tuple)):
            for item in raw_marks:
                if not isinstance(item, dict):
                    continue
                mid = str(item.get('id') or '').strip()
                name = str(item.get('name') or '').strip()[:20]
                if not mid or not name or mid in seen_ids or name in seen_names:
                    continue
                seen_ids.add(mid)
                seen_names.add(name)
                marks.append({'id': mid, 'name': name})
                if len(marks) >= 40:
                    break
        self.marks = marks
        items = {}
        raw_items = raw.get('items')
        if isinstance(raw_items, dict):
            for key, rec in raw_items.items():
                if not isinstance(rec, dict):
                    continue
                got = [str(x) for x in (rec.get('marks') or [])
                       if str(x) in seen_ids]
                learned = bool(rec.get('learned'))
                if got or learned:
                    items[str(key)] = {
                        'marks': list(dict.fromkeys(got)),
                        'learned': learned,
                    }
        self.items = items
        filt = raw.get('filter')
        if isinstance(filt, dict):
            self.filter = {
                'learned': (filt.get('learned') if filt.get('learned') in
                            ('all', 'learned', 'unmastered') else 'all'),
                'marks': [str(x) for x in (filt.get('marks') or [])
                          if str(x) in seen_ids],
                'mode': 'all' if filt.get('mode') == 'all' else 'any',
            }

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            'version': 1,
            'marks': [dict(m) for m in self.marks],
            'items': self.items,
            'filter': self.filter,
            'updated': round(time.time(), 3),
        }
        tmp = self.path.with_suffix(self.path.suffix + '.tmp')
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                       encoding='utf-8')
        tmp.replace(self.path)

    def record(self, project_id, segment_id):
        return self.items.get(self.key(project_id, segment_id)) or {}

    def marks_for(self, project_id, segment_id):
        return list(self.record(project_id, segment_id).get('marks') or [])

    def learned_for(self, project_id, segment_id):
        return bool(self.record(project_id, segment_id).get('learned'))

    def name_of(self, mid):
        for m in self.marks:
            if m['id'] == mid:
                return m['name']
        return ''

    def label(self, project_id, segment_id):
        rec = self.record(project_id, segment_id)
        parts = []
        if rec.get('learned'):
            parts.append('已掌握')
        for mid in rec.get('marks') or []:
            name = self.name_of(mid)
            if name:
                parts.append(name)
        return ' · '.join(parts)

    def _put(self, project_id, segment_id, marks, learned):
        key = self.key(project_id, segment_id)
        if not marks and not learned:
            self.items.pop(key, None)
        else:
            self.items[key] = {'marks': list(dict.fromkeys(marks)),
                               'learned': bool(learned)}

    def set_rows(self, rows, mid=None, on=False, learned=None):
        """rows: [(project_id, segment_id)]；mid=None 时只改 learned。"""
        for pid, sid in rows:
            rec = self.record(pid, sid)
            marks = [x for x in (rec.get('marks') or []) if x != mid]
            if mid and on:
                marks.append(mid)
            new_learned = bool(rec.get('learned')) if learned is None else bool(learned)
            self._put(pid, sid, marks, new_learned)
        self.save()

    def add_mark(self, name):
        name = str(name or '').strip()[:20]
        if not name or len(self.marks) >= 40:
            return ''
        if any(m['name'] == name for m in self.marks):
            return ''
        base = 'm' + hashlib.sha1(name.encode('utf-8')).hexdigest()[:8]
        mid, n = base, 1
        used = {m['id'] for m in self.marks}
        while mid in used:
            n += 1
            mid = f'{base}{n}'
        self.marks.append({'id': mid, 'name': name})
        self.save()
        return mid

    def rename_mark(self, mid, name):
        name = str(name or '').strip()[:20]
        if not name:
            return False
        for m in self.marks:
            if m['id'] == mid:
                if any(x['id'] != mid and x['name'] == name for x in self.marks):
                    return False
                m['name'] = name
                self.save()
                return True
        return False

    def delete_mark(self, mid):
        before = len(self.marks)
        self.marks = [m for m in self.marks if m['id'] != mid]
        if len(self.marks) == before:
            return False
        for key, rec in list(self.items.items()):
            rec['marks'] = [x for x in (rec.get('marks') or []) if x != mid]
            if not rec['marks'] and not rec.get('learned'):
                self.items.pop(key, None)
        self.filter['marks'] = [x for x in self.filter.get('marks', []) if x != mid]
        self.save()
        return True

    def move_mark(self, mid, delta):
        ids = [m['id'] for m in self.marks]
        if mid not in ids:
            return False
        old = ids.index(mid)
        new = max(0, min(len(self.marks) - 1, old + int(delta)))
        if new == old:
            return False
        item = self.marks.pop(old)
        self.marks.insert(new, item)
        self.save()
        return True
