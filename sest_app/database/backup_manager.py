# -*- coding: utf-8 -*-
"""app.db 备份的创建、保留策略与恢复。

备份文件与数据库同目录，命名：
    app.db.bak_YYYYMMDD_HHMMSS
    app.db.bak_YYYYMMDD_HHMMSS_ffffff   （同一秒内多次备份时）

策略：
- 每次同步前创建一份完整数据库副本；
- 只保留最近 DEFAULT_BACKUP_KEEP 份，多余的自动删除；
- 恢复前先把当前库另存为 app.db.before_restore_*，再原子替换；
- 恢复前做 SQLite 头 + PRAGMA quick_check 校验，损坏的备份不覆盖当前库。
"""

from __future__ import annotations

import os
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional

DEFAULT_BACKUP_KEEP = 10
_BACKUP_MARK = '.bak_'


@dataclass(frozen=True)
class DbBackup:
    """一份数据库备份。"""

    path: str
    created: datetime
    size: int

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @property
    def label(self) -> str:
        return self.created.strftime('%Y-%m-%d %H:%M:%S')


def _parse_backup_time(path: str) -> datetime:
    name = os.path.basename(path)
    tail = name.split(_BACKUP_MARK, 1)[1] if _BACKUP_MARK in name else name
    for fmt, n in (('%Y%m%d_%H%M%S_%f', 22), ('%Y%m%d_%H%M%S', 15)):
        try:
            return datetime.strptime(tail[:n], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromtimestamp(os.path.getmtime(path))
    except OSError:
        return datetime.fromtimestamp(0)


def list_db_backups(db_path: Optional[str]) -> List[DbBackup]:
    """按时间从新到旧列出数据库备份；忽略空文件。"""
    if not db_path:
        return []
    p = Path(db_path)
    if not p.parent.exists():
        return []
    items: List[DbBackup] = []
    for f in p.parent.glob(p.name + _BACKUP_MARK + '*'):
        try:
            if not f.is_file():
                continue
            size = f.stat().st_size
            if size <= 0:
                continue
            items.append(DbBackup(str(f), _parse_backup_time(str(f)), size))
        except OSError:
            continue
    items.sort(key=lambda b: (b.created, b.name), reverse=True)
    return items


def latest_db_backup(db_path: Optional[str]) -> Optional[DbBackup]:
    backups = list_db_backups(db_path)
    return backups[0] if backups else None


def prune_db_backups(db_path: Optional[str], keep: int = DEFAULT_BACKUP_KEEP) -> List[str]:
    """只保留最新 keep 份，返回被删除的路径。"""
    if not db_path:
        return []
    try:
        keep = max(1, int(keep))
    except (TypeError, ValueError):
        keep = DEFAULT_BACKUP_KEEP
    backups = list_db_backups(db_path)
    removed: List[str] = []
    for b in backups[keep:]:
        try:
            os.remove(b.path)
            removed.append(b.path)
        except OSError:
            pass
    return removed


def validate_db_file(path: str) -> bool:
    """检查是否为可读的 SQLite 数据库（不修改文件）。"""
    try:
        if not os.path.isfile(path) or os.path.getsize(path) <= 0:
            return False
        with open(path, 'rb') as f:
            if f.read(16) != b'SQLite format 3\x00':
                return False
        uri = Path(path).resolve().as_uri() + '?mode=ro'
        conn = sqlite3.connect(uri, uri=True)
        try:
            row = conn.execute('PRAGMA quick_check').fetchone()
            return bool(row and row[0] == 'ok')
        finally:
            conn.close()
    except (OSError, sqlite3.Error, ValueError):
        return False


def create_db_backup(db_path: Optional[str], keep: int = DEFAULT_BACKUP_KEEP) -> str:
    """复制一份完整数据库备份；成功返回路径，失败返回空串。"""
    if not db_path or not os.path.isfile(db_path):
        return ''
    now = datetime.now()
    dst = f"{db_path}{_BACKUP_MARK}{now.strftime('%Y%m%d_%H%M%S')}"
    if os.path.exists(dst):
        # 同一秒内同步两次：加微秒，避免覆盖上一份备份
        dst = f"{db_path}{_BACKUP_MARK}{now.strftime('%Y%m%d_%H%M%S_%f')}"
    try:
        shutil.copy2(db_path, dst)
        try:
            os.utime(dst, None)       # copy2 会保留源文件 mtime；这里改成备份创建时间
        except OSError:
            pass
        prune_db_backups(db_path, keep)
        return dst
    except OSError:
        try:
            if os.path.exists(dst):
                os.remove(dst)
        except OSError:
            pass
        return ''


def restore_db_backup(backup_path: str, db_path: str) -> str:
    """把 backup_path 恢复成 db_path，返回当前库的另存路径。

    调用前应确保没有编辑器/其他进程正在写数据库。
    先备份当前库，再校验备份副本，最后 os.replace 原子替换；
    任一步失败都不会把当前库写坏。
    """
    if not os.path.isfile(backup_path):
        raise FileNotFoundError(f"备份文件不存在：{backup_path}")
    if not validate_db_file(backup_path):
        raise ValueError("备份文件不是有效的 SQLite 数据库，已取消恢复")
    if not db_path:
        raise ValueError("数据库路径为空")

    stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    safety = f"{db_path}.before_restore_{stamp}"
    if os.path.exists(db_path):
        shutil.copy2(db_path, safety)

    tmp = f"{db_path}.restore_tmp"
    try:
        shutil.copy2(backup_path, tmp)
        if not validate_db_file(tmp):
            raise ValueError("恢复副本校验失败，已保留当前数据库")
        os.replace(tmp, db_path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
    return safety
