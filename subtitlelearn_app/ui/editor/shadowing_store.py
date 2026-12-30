#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
影子跟读录音存储（本地文件，无数据库）。

为后续功能预留的边界：

- RecordingTake 包含 favorite / player_mode，后续可直接增加收藏、历史列表、主 MPV 模式；
- ShadowingPolicy 包含每句保留条数，第一版固定为 1；
- list_takes / latest_take / set_favorite / cleanup 已经按“多条 take”设计；
- 第一版界面只显示最新一条，不显示历史下拉和收藏按钮。

目录结构：

    <录音根目录>/<video_key>/<sentence_key>/<take_id>.wav
                                            <take_id>.json

只写入/清理本模块生成的、带 schema 标记的录音；用户选择任意目录也不会
扫描或删除该目录之外的其它文件。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable, Optional

SCHEMA = 'subtitlelearn.shadowing.take.v1'
DEFAULT_KEEP_PER_SENTENCE = 1
DEFAULT_MAX_TOTAL_MB = 300.0
DEFAULT_MAX_AGE_DAYS = 30.0
DEFAULT_PLAYER_MODE = 'window_audio'


def default_root() -> Path:
    return Path.home() / '.video_subtitle_app' / 'shadowing'


def _safe_stem(text: str, max_len: int = 32) -> str:
    s = re.sub(r'[^0-9A-Za-z_\-\u4e00-\u9fff]+', '_', str(text or '')).strip('_')
    return (s[:max_len].strip('_') or 'video')


def video_key_for(path: str) -> str:
    """视频/音频文件的稳定键：可读文件名前缀 + 完整路径哈希。"""
    p = Path(str(path or ''))
    norm = os.path.normcase(os.path.abspath(str(p)))
    digest = hashlib.sha1(norm.encode('utf-8')).hexdigest()[:10]
    return f'{_safe_stem(p.stem)}_{digest}'


def sentence_key_for(row_index: int, start, end) -> str:
    """当前句的存储键：行号 + 毫秒级 A/B 快照。"""
    try:
        row = int(row_index)
    except (TypeError, ValueError):
        row = 0
    try:
        start_ms = int(round(float(start) * 1000.0))
        end_ms = int(round(float(end) * 1000.0))
    except (TypeError, ValueError):
        start_ms = end_ms = 0
    return f'r{row + 1:05d}_{start_ms:010d}_{end_ms:010d}'


@dataclass
class RecordingTake:
    take_id: str
    video_key: str
    sentence_key: str
    row_index: int
    start: float
    end: float
    created_at: float
    duration: float
    audio_file: str
    favorite: bool = False
    player_mode: str = DEFAULT_PLAYER_MODE
    sample_rate: int = 0
    channels: int = 1
    schema: str = SCHEMA

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class CleanupStats:
    deleted: int = 0
    freed_bytes: int = 0
    errors: int = 0


@dataclass
class ShadowingPolicy:
    keep_per_sentence: Optional[int] = DEFAULT_KEEP_PER_SENTENCE
    max_total_mb: Optional[float] = DEFAULT_MAX_TOTAL_MB
    max_age_days: Optional[float] = DEFAULT_MAX_AGE_DAYS
    protected_paths: tuple = field(default_factory=tuple)


class ShadowingStore:
    """本地录音仓库。所有操作在单进程内用锁串行化。"""

    def __init__(self, root):
        self.root = Path(os.path.abspath(os.path.expanduser(str(root))))
        self._lock = threading.RLock()

    def _video_dir(self, video_key: str) -> Path:
        return self.root / video_key

    def _sentence_dir(self, video_key: str, sentence_key: str) -> Path:
        return self.root / video_key / sentence_key

    def _safe_rel_path(self, rel: str) -> Optional[Path]:
        """把元数据里的相对路径解析到当前根目录内。"""
        if not rel or os.path.isabs(rel):
            return None
        try:
            p = (self.root / Path(*str(rel).replace('\\', '/').split('/'))).resolve()
            p.relative_to(self.root.resolve())
            return p
        except (OSError, ValueError):
            return None

    def audio_path(self, take_or_rel) -> Optional[Path]:
        rel = take_or_rel.audio_file if isinstance(take_or_rel, RecordingTake) else str(take_or_rel or '')
        return self._safe_rel_path(rel)

    def _write_meta(self, path: Path, take: RecordingTake):
        tmp = path.with_name(path.name + '.tmp')
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(take.as_dict(), f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def save_take(self, audio_path, *, video_path: str, row_index: int,
                  start, end, duration: Optional[float] = None,
                  created_at: Optional[float] = None,
                  favorite: bool = False,
                  player_mode: str = DEFAULT_PLAYER_MODE,
                  sample_rate: int = 0) -> RecordingTake:
        source = Path(audio_path)
        if not source.is_file():
            raise FileNotFoundError(f'找不到录音源文件：{source}')
        video_key = video_key_for(video_path)
        sentence_key = sentence_key_for(row_index, start, end)
        sentence_dir = self._sentence_dir(video_key, sentence_key)
        sentence_dir.mkdir(parents=True, exist_ok=True)
        created = float(created_at if created_at is not None else time.time())
        stamp = time.strftime('%Y%m%d_%H%M%S', time.localtime(created))
        ms = int((created % 1.0) * 1000) % 1000
        take_id = f'{stamp}_{ms:03d}_{uuid.uuid4().hex[:6]}'
        target = sentence_dir / f'{take_id}.wav'
        shutil.copy2(source, target)
        rel = target.relative_to(self.root).as_posix()
        take = RecordingTake(
            take_id=take_id,
            video_key=video_key,
            sentence_key=sentence_key,
            row_index=int(row_index),
            start=float(start),
            end=float(end),
            created_at=created,
            duration=float(duration if duration is not None else 0.0),
            audio_file=rel,
            favorite=bool(favorite),
            player_mode=str(player_mode or DEFAULT_PLAYER_MODE),
            sample_rate=int(sample_rate or 0),
        )
        try:
            self._write_meta(sentence_dir / f'{take_id}.json', take)
        except Exception:
            try:
                target.unlink()
            except OSError:
                pass
            raise
        return take

    def _read_meta(self, meta_path: Path) -> Optional[RecordingTake]:
        try:
            with open(meta_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get('schema') != SCHEMA:
            return None
        try:
            take = RecordingTake(
                take_id=str(data['take_id']),
                video_key=str(data['video_key']),
                sentence_key=str(data['sentence_key']),
                row_index=int(data.get('row_index', 0)),
                start=float(data.get('start', 0.0)),
                end=float(data.get('end', 0.0)),
                created_at=float(data.get('created_at', 0.0)),
                duration=float(data.get('duration', 0.0)),
                audio_file=str(data['audio_file']),
                favorite=bool(data.get('favorite', False)),
                player_mode=str(data.get('player_mode') or DEFAULT_PLAYER_MODE),
                sample_rate=int(data.get('sample_rate', 0)),
                channels=int(data.get('channels', 1)),
            )
        except (KeyError, TypeError, ValueError):
            return None
        if self._safe_rel_path(take.audio_file) is None:
            return None
        return take

    def list_takes(self, video_key: str, sentence_key: str) -> list[RecordingTake]:
        target = self._sentence_dir(video_key, sentence_key)
        if not target.is_dir():
            return []
        out = []
        try:
            paths = list(target.glob('*.json'))
        except OSError:
            return []
        for meta in paths:
            if meta.name.endswith('.tmp'):
                continue
            take = self._read_meta(meta)
            if take is not None and take.video_key == video_key and take.sentence_key == sentence_key:
                out.append(take)
        out.sort(key=lambda t: (t.created_at, t.take_id), reverse=True)
        return out

    def latest_take(self, video_key: str, sentence_key: str) -> Optional[RecordingTake]:
        takes = self.list_takes(video_key, sentence_key)
        return takes[0] if takes else None

    def _iter_meta_paths(self) -> Iterable[Path]:
        if not self.root.is_dir():
            return []
        video_dirs = []
        try:
            video_dirs = [p for p in self.root.iterdir() if p.is_dir()]
        except OSError:
            return []
        for vd in video_dirs:
            try:
                sentence_dirs = [p for p in vd.iterdir() if p.is_dir()]
            except OSError:
                continue
            for sd in sentence_dirs:
                try:
                    for meta in sd.glob('*.json'):
                        if not meta.name.endswith('.tmp'):
                            yield meta
                except OSError:
                    continue

    def _iter_takes(self):
        out = []
        for meta in self._iter_meta_paths():
            take = self._read_meta(meta)
            if take is None:
                continue
            audio = self._safe_rel_path(take.audio_file)
            if audio is None:
                continue
            try:
                size = audio.stat().st_size if audio.is_file() else 0
            except OSError:
                size = 0
            out.append((meta, take, audio, size))
        return out

    def usage(self) -> tuple[int, int]:
        count = 0
        total = 0
        for _meta, _take, audio, size in self._iter_takes():
            count += 1
            total += size
        return count, total

    @staticmethod
    def _norm(path) -> str:
        try:
            return os.path.normcase(os.path.abspath(str(path)))
        except Exception:
            return str(path)

    def cleanup(self, policy: Optional[ShadowingPolicy] = None,
                protected_paths: Iterable = ()) -> CleanupStats:
        """按每句保留条数、总容量、天数清理自动保存录音；收藏和当前保护文件不删。"""
        policy = policy or ShadowingPolicy()
        stats = CleanupStats()
        protected = {self._norm(p) for p in (policy.protected_paths or ())}
        protected.update(self._norm(p) for p in (protected_paths or ()) if p)
        with self._lock:
            records = self._iter_takes()
            if not records:
                return stats
            by_meta = {rec[0]: rec for rec in records}
            delete = set()
            by_group = {}
            for rec in records:
                _meta, take, _audio, _size = rec
                by_group.setdefault((take.video_key, take.sentence_key), []).append(rec)

            # 1) 同一句只保留最近 N 条非收藏录音
            limit = policy.keep_per_sentence
            if limit is not None and int(limit) >= 0:
                limit = int(limit)
                for group in by_group.values():
                    group.sort(key=lambda r: (r[1].created_at, r[1].take_id), reverse=True)
                    kept_normal = 0
                    for rec in group:
                        meta, take, audio, _size = rec
                        if take.favorite or self._norm(audio) in protected or self._norm(meta) in protected:
                            continue
                        if kept_normal < limit:
                            kept_normal += 1
                        else:
                            delete.add(meta)

            # 2) 超过最长保留天数
            age_days = policy.max_age_days
            if age_days is not None and float(age_days) > 0:
                cutoff = time.time() - float(age_days) * 86400.0
                for meta, take, audio, _size in records:
                    if meta in delete:
                        continue
                    if take.favorite or self._norm(audio) in protected or self._norm(meta) in protected:
                        continue
                    if take.created_at < cutoff:
                        delete.add(meta)

            # 3) 超过总容量
            cap_mb = policy.max_total_mb
            if cap_mb is not None and float(cap_mb) > 0:
                cap = int(float(cap_mb) * 1024 * 1024)
                remaining = [r for r in records if r[0] not in delete]
                total = sum(r[3] for r in remaining)
                if total > cap:
                    candidates = [r for r in remaining
                                  if not r[1].favorite
                                  and self._norm(r[2]) not in protected
                                  and self._norm(r[0]) not in protected]
                    candidates.sort(key=lambda r: (r[1].created_at, r[1].take_id))
                    for meta, take, audio, size in candidates:
                        if total <= cap:
                            break
                        delete.add(meta)
                        total -= size

            for meta in delete:
                rec = by_meta.get(meta)
                if rec is None:
                    continue
                _meta, _take, audio, _size = rec
                if self._norm(audio) in protected or self._norm(meta) in protected:
                    continue
                try:
                    freed = audio.stat().st_size if audio.is_file() else 0
                except OSError:
                    freed = 0
                ok = True
                try:
                    if audio.is_file():
                        audio.unlink()
                except OSError:
                    ok = False
                    stats.errors += 1
                try:
                    if meta.is_file():
                        meta.unlink()
                except OSError:
                    ok = False
                    stats.errors += 1
                if ok:
                    stats.deleted += 1
                    stats.freed_bytes += freed

            # 清理变空的本模块目录（不删根目录）
            for sentence_dir in sorted(
                    {Path(meta).parent for meta in delete}, key=lambda p: len(p.parts), reverse=True):
                try:
                    if sentence_dir.is_dir() and not any(sentence_dir.iterdir()):
                        sentence_dir.rmdir()
                except OSError:
                    pass
                try:
                    parent = sentence_dir.parent
                    if parent != self.root and parent.is_dir() and not any(parent.iterdir()):
                        parent.rmdir()
                except OSError:
                    pass
        return stats

    def set_favorite(self, take_id: str, favorite: bool) -> bool:
        """收藏钩子：后续历史列表可直接调用；当前界面暂不暴露。"""
        with self._lock:
            for meta in self._iter_meta_paths():
                take = self._read_meta(meta)
                if take is None or take.take_id != take_id:
                    continue
                take.favorite = bool(favorite)
                try:
                    self._write_meta(meta, take)
                    return True
                except OSError:
                    return False
        return False

    def delete_take(self, take: RecordingTake) -> bool:
        """删除单条 take 的钩子（后续历史/收藏界面使用）。"""
        with self._lock:
            meta = self._sentence_dir(take.video_key, take.sentence_key) / f'{take.take_id}.json'
            audio = self.audio_path(take)
            if audio is None:
                return False
            ok = True
            for path in (audio, meta):
                try:
                    if path.is_file():
                        path.unlink()
                except OSError:
                    ok = False
            return ok
