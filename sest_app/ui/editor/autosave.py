# -*- coding: utf-8 -*-
"""编辑器自动保存、自动备份。

自动保存：有未保存修改时，按空闲/定时把 entries 快照写入独立目录；
自动备份：每次显式保存前复制旧源文件。

两种文件都不覆盖源文件。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path


def _base_dir() -> Path:
    root = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    return Path(root) / 'SubtitleLearn'


def _stamp() -> str:
    return time.strftime('%Y-%m-%d-%H-%M-%S')


class AutoSaveManager:
    def __init__(self):
        base = _base_dir()
        self.auto_dir = base / 'autosave'
        self.back_dir = base / 'autoback'
        self.auto_dir.mkdir(parents=True, exist_ok=True)
        self.back_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def source_key(source, project_id=None):
        raw = f'project:{project_id}' if project_id else (
            os.path.normcase(os.path.abspath(str(source or ''))) if source
            else 'untitled')
        return hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]

    def _auto_path(self, key):
        return self.auto_dir / f'{key}-{_stamp()}.json'

    def save(self, source, entries, mode='srt', project_id=None, extra=None):
        key = self.source_key(source, project_id)
        meta = {
            'source': str(source or ''),
            'project_id': project_id,
            'mode': mode,
            'saved_at': time.time(),
            'saved_text': time.strftime('%Y-%m-%d %H:%M:%S'),
            'entries': json.loads(json.dumps(entries, ensure_ascii=False,
                                             default=str)),
            'extra': json.loads(json.dumps(extra or {}, ensure_ascii=False,
                                          default=str)),
        }
        path = self._auto_path(key)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, path)
        self._prune(self.auto_dir, key, 3)
        return path

    def latest(self, source, project_id=None):
        key = self.source_key(source, project_id)
        files = sorted(self.auto_dir.glob(f'{key}-*.json'),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            return None
        try:
            data = json.loads(files[0].read_text(encoding='utf-8'))
        except Exception:
            return None
        data['_path'] = str(files[0])
        return data

    def list_recent(self, source=None, project_id=None, limit=20):
        if source is not None or project_id is not None:
            key = self.source_key(source, project_id)
            files = list(self.auto_dir.glob(f'{key}-*.json'))
        else:
            files = list(self.auto_dir.glob('*.json'))
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        out = []
        for path in files[:limit]:
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except Exception:
                continue
            data['_path'] = str(path)
            out.append(data)
        return out

    def clear(self, source, project_id=None):
        key = self.source_key(source, project_id)
        for path in self.auto_dir.glob(f'{key}-*.json'):
            try:
                path.unlink()
            except OSError:
                pass

    def backup(self, source):
        src = Path(str(source or ''))
        if not src.is_file():
            return None
        key = self.source_key(src)
        suffix = src.suffix or '.srt'
        path = self.back_dir / f'{key}-{_stamp()}-{src.name}.ORIGINAL{suffix}'
        tmp = path.with_name(path.name + '.tmp')
        try:
            shutil.copyfile(src, tmp)
            os.replace(tmp, path)
        except OSError:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            return None
        self._prune(self.back_dir, key, 10)
        return path

    def list_backups(self, source, limit=20):
        key = self.source_key(source)
        files = sorted(self.back_dir.glob(f'{key}-*'),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        return files[:limit]

    @staticmethod
    def _prune(folder, key, keep):
        files = sorted(folder.glob(f'{key}-*'),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        for path in files[keep:]:
            try:
                path.unlink()
            except OSError:
                pass
