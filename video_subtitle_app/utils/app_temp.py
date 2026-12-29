#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
导出临时目录：优先放在 SubtitleLearn.exe 旁边的 _temp，写不了再回退系统临时目录。

只给“导出片段”“导到 Anki”和影子跟读用：
- Anki 的 mp3/jpg/WebM、batch、日志；
- 导出片段的 last_output_path.txt 等后端临时文件；
- 影子跟读的原声片段和本次会话临时录音；
- 正常完成/取消由调用方删除；崩溃遗留由 sweep_inactive() 在下次启动/下次导出时清理。

不碰波形缓存、偏好、日志、编辑器的其他临时文件。
"""

import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

DIR_NAME = '_temp'
PREFIXES = ('vsa_anki_', 'vsa_clip_', 'vsa_shadow_')
STALE_HOURS = 24

_lock = threading.Lock()
_root = None
_fallback = False
_probed = False


def _candidate() -> Path:
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent / DIR_NAME
    # 开发环境：video_subtitle_app/_temp，方便测试，不污染仓库根目录
    return Path(__file__).resolve().parents[1] / DIR_NAME


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        if not path.is_dir():
            return False
        probe = path / f'.write_test_{os.getpid()}_{secrets.token_hex(3)}'
        probe.write_text('ok', encoding='utf-8')
        probe.unlink()
        return True
    except OSError:
        return False


def app_temp_root() -> Path:
    """返回本次会话的临时根目录；首次调用时探测，结果缓存。"""
    global _root, _fallback, _probed
    with _lock:
        if _root is not None:
            return _root
        cand = _candidate()
        # 网络盘（UNC）上不放临时媒体：Anki/ffmpeg 可能读得慢或读不到
        ok = False if str(cand).startswith('\\\\') else _writable(cand)
        if ok:
            _root = cand
            _fallback = False
        else:
            _root = Path(tempfile.gettempdir())
            _fallback = True
            try:
                _root.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
        _probed = True
        return _root


def fallback_used() -> bool:
    """是否回退到了系统临时目录（会触发一次探测）"""
    app_temp_root()
    return _fallback


def new_dir(prefix: str) -> Path:
    """在临时根下新建一个唯一作业目录；prefix 用 vsa_anki_ / vsa_clip_"""
    root = app_temp_root()
    stamp = time.strftime('%Y%m%d_%H%M%S')
    name = f"{prefix}{stamp}_{os.getpid()}_{secrets.token_hex(3)}"
    path = root / name
    path.mkdir(parents=True, exist_ok=False)
    return path


def cleanup(path) -> None:
    """删除作业目录；失败留给下次 sweep，绝不向上删父目录。"""
    if not path:
        return
    try:
        shutil.rmtree(str(path), ignore_errors=True)
    except Exception:
        pass


def _pid_of(name: str):
    """从 vsa_anki_20261117_153000_12345_abcdef 里取 12345；旧格式返回 None"""
    m = re.search(r'_(\d+)_[0-9a-f]{6}$', name)
    return int(m.group(1)) if m else None


def _pid_alive(pid: int) -> bool:
    try:
        import psutil
        return bool(psutil.pid_exists(pid))
    except Exception:
        # 没有 psutil 时保守处理：不删，等时间阈值
        return True


def _existing_root():
    with _lock:
        root = _root
    if root is not None:
        return root if root.is_dir() else None
    cand = _candidate()
    return cand if cand.is_dir() else None


def sweep_inactive(max_age_hours: int = STALE_HOURS) -> int:
    """清理已经结束的进程留下的作业目录。

    优先按目录名里的 PID 判断：进程还在就保留，进程已经不在就立即删除，
    这样“下一次导出/下一次打开编辑器”就会清掉上一次崩溃留下的临时媒体。
    解析不出 PID 的旧目录按 max_age_hours 兜底，避免误删正在跑的任务。
    """
    root = _existing_root()
    if root is None:
        return 0
    cutoff = time.time() - max(1, int(max_age_hours)) * 3600
    try:
        children = list(root.iterdir())
    except OSError:
        return 0
    removed = 0
    for path in children:
        try:
            if not path.is_dir():
                continue
            if not any(path.name.startswith(p) for p in PREFIXES):
                continue
            pid = _pid_of(path.name)
            if pid is not None:
                if _pid_alive(pid):
                    continue
                # 进程已经不在了：上一次中断/崩溃的作业，立即删
                shutil.rmtree(str(path), ignore_errors=True)
                if not path.exists():
                    removed += 1
                continue
            # 旧格式（tempfile.mkdtemp 的随机后缀）没有 PID：按时间兜底
            if path.stat().st_mtime < cutoff:
                shutil.rmtree(str(path), ignore_errors=True)
                if not path.exists():
                    removed += 1
        except OSError:
            continue
    return removed


def sweep_stale(max_age_hours: int = STALE_HOURS) -> int:
    """删除临时根下超过 max_age_hours 的作业目录。

    只处理本模块创建的 vsa_anki_ / vsa_clip_ 目录；不创建 _temp，不删根目录，
    不删普通文件。多实例靠时间阈值避免误删正在跑的作业。
    """
    with _lock:
        root = _root
    if root is None:
        cand = _candidate()
        if not cand.is_dir():
            return 0
        root = cand
    if not root.is_dir():
        return 0
    cutoff = time.time() - max(1, int(max_age_hours)) * 3600
    try:
        children = list(root.iterdir())
    except OSError:
        return 0
    removed = 0
    for path in children:
        try:
            if not path.is_dir():
                continue
            if not any(path.name.startswith(p) for p in PREFIXES):
                continue
            if path.stat().st_mtime >= cutoff:
                continue
            shutil.rmtree(str(path), ignore_errors=True)
            if not path.exists():
                removed += 1
        except OSError:
            continue
    return removed
