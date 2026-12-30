#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
字幕编辑器“导出片段”的后端配置与进程封装。

编辑器只负责选行和参数，真正的切割/合并/写片段字幕都交给
``core/complete_exporter.py``（与主程序导出、跟读导出同一套后端）：

- 片段切割：``mode='reencode'``，每行切一段 mp4/mp3/srt，后端最后合并；
- 连续切割：``mode='continuous'``，从首行选到末行切一整条，保留中间内容。

本模块不碰 Tk，只做三件事：
1. 把字幕行（秒）换成后端要的毫秒 segments；
2. 生成与 Lua / 主程序一致的 config JSON；
3. 起子进程、读 stdout，把进度/完成事件交给线程安全的回调。
"""

import collections
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

from utils import app_temp

MIN_DURATION_MS = 200              # 与 Lua / 跟读导出一致：<=200ms 视为过短
DEFAULT_CRF = 24
DEFAULT_PRESET = 'veryfast'
CRF_CHOICES = tuple(range(16, 32))
PRESET_CHOICES = ('ultrafast', 'superfast', 'veryfast', 'faster', 'fast',
                  'medium', 'slow', 'slower', 'veryslow')
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _hidden_startupinfo():
    if os.name != 'nt':
        return None
    try:
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = subprocess.SW_HIDE
        return info
    except Exception:
        return None

_PROGRESS_RE = re.compile(r'\[(\d+)/(\d+)\]')
_PHASE_RE = re.compile(r'【阶段\s*(\d+)/(\d+)】')
_SUB_PROGRESS_RE = re.compile(r'处理进度[:：]\s*(\d+)\s*/\s*(\d+)')
_OUT_DIR_RE = re.compile(r'^输出目录[:：]\s*(.+)$')
_ILLEGAL_CHARS = '<>:"/\\|?*'
_FALLBACK_DIRS = (r'D:\ffmpeg\bin', r'C:\ffmpeg\bin')
AUDIO_EXTS = {'.mp3', '.wav', '.flac', '.aac', '.m4a', '.ogg', '.wma'}


class ClipExportError(RuntimeError):
    """配置不合法（给用户看的提示）"""


def find_tool(name: str = 'ffmpeg') -> Optional[str]:
    """先查 PATH，再查常见安装目录；与 audio_envelope.find_tool 保持一致"""
    p = shutil.which(name)
    if p:
        return p
    for d in _FALLBACK_DIRS:
        cand = os.path.join(d, name + '.exe')
        if os.path.isfile(cand):
            return cand
    return None


def has_audio_stream(media_path: str) -> bool:
    """文件里有没有音轨；纯音频扩展名直接算有，判断失败时按“有”处理交给后端"""
    if Path(media_path).suffix.lower() in AUDIO_EXTS:
        return True
    ffprobe = find_tool('ffprobe')
    if not ffprobe:
        return True
    try:
        r = subprocess.run(
            [ffprobe, '-v', 'error', '-select_streams', 'a:0',
             '-show_entries', 'stream=index', '-of', 'csv=p=0', media_path],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding='utf-8', errors='replace',
            creationflags=CREATE_NO_WINDOW if os.name == 'nt' else 0,
            timeout=20,
        )
        return r.returncode == 0 and bool((r.stdout or '').strip())
    except Exception:
        return True


def sanitize_name(text: str, max_len: int = 40) -> str:
    """清理字幕文本用于文件名：保留中文/字母/数字，非法字符换 _，截断到 max_len"""
    s = str(text or '').replace('\\N', ' ')
    s = s.replace('\r\n', ' ').replace('\r', ' ').replace('\n', ' ').replace('\t', ' ')
    s = ''.join('_' if ch in _ILLEGAL_CHARS else ch for ch in s)
    s = ''.join(ch for ch in s if ord(ch) >= 32)
    s = re.sub(r'[\s_]+', '_', s).strip('_ .')
    if len(s) > max_len:
        s = s[:max_len].strip('_ .')
    return s or 'clip'


def _ms(seconds) -> int:
    return int(round(float(seconds) * 1000))


def _srt_time(ms: int) -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _entry_text(entry: dict) -> str:
    return str(entry.get('text') or '').replace('\r\n', '\n').replace('\r', '\n')


def _segment_dict(seq: int, start_ms: int, end_ms: int, text: str, naming: str,
                  source_row: int = -1) -> dict:
    filename = f"{seq:02d}"
    if naming == 'index_text':
        filename += '.' + sanitize_name(text)
    return {
        'index': seq,
        'filename': filename,
        'text': text,
        'start_time': start_ms,
        'end_time': end_ms,
        'duration': end_ms - start_ms,
        'source_row': int(source_row),
    }


def _short_info(total: int, kept: int, short: List[Tuple[int, int, int, str]]) -> dict:
    details = []
    for row_no, start_ms, end_ms, text in short:
        details.append({
            'srt_number': row_no,
            'duration': end_ms - start_ms,
            'time_range': f"{_srt_time(start_ms)} --> {_srt_time(end_ms)}",
            'text': text,
        })
    return {
        'detected': bool(details),
        'total_count': total,
        'short_count': len(details),
        'remaining_count': kept,
        'short_indices': [d['srt_number'] for d in details],
        'details': details,
    }


def build_config(entries: Sequence[dict], indices: Sequence[int], video_path: str,
                 mode: str = 'segment', naming: str = 'index',
                 crf: int = DEFAULT_CRF, preset: str = DEFAULT_PRESET,
                 output_dir: str = '', mask: Optional[dict] = None) -> Tuple[dict, dict]:
    """把选中的字幕行整理成后端 config。

    Returns: (config, meta)
    meta: mode / naming / count / total / skipped / duration / output_dir / short_info
    Raises: ClipExportError（视频不存在、没有有效行、全部过短等）
    """
    if not video_path or not Path(video_path).is_file():
        raise ClipExportError("请先打开存在的视频或音频文件。")
    mode = mode if mode in ('segment', 'continuous') else 'segment'
    naming = naming if naming in ('index', 'index_text') else 'index'
    if mode == 'continuous':
        naming = 'index'                       # 连续模式固定 01，后端也不读 naming
    try:
        crf = max(0, min(51, int(crf)))
    except (TypeError, ValueError):
        crf = DEFAULT_CRF
    preset = str(preset or DEFAULT_PRESET)
    if preset not in PRESET_CHOICES:
        preset = DEFAULT_PRESET

    rows = []
    for i in indices:
        try:
            i = int(i)
        except (TypeError, ValueError):
            continue
        if not (0 <= i < len(entries)):
            continue
        e = entries[i]
        try:
            start, end = float(e['start']), float(e['end'])
        except (KeyError, TypeError, ValueError):
            continue
        if end <= start:
            continue
        start_ms, end_ms = _ms(start), _ms(end)
        if end_ms <= start_ms:
            continue
        rows.append((i, start_ms, end_ms, _entry_text(e)))
    if not rows:
        raise ClipExportError("选中的行没有有效的时间范围。")
    rows.sort(key=lambda r: (r[1], r[2], r[0]))

    short: List[Tuple[int, int, int, str]] = []
    kept: List[Tuple[int, int, int, str]] = []

    if mode == 'segment':
        for row_no, start_ms, end_ms, text in rows:
            if end_ms - start_ms <= MIN_DURATION_MS:
                short.append((row_no + 1, start_ms, end_ms, text))
            else:
                kept.append((row_no, start_ms, end_ms, text))
        if not kept:
            raise ClipExportError(
                f"选中的 {len(rows)} 条都短于 0.2 秒，没有可导出的片段。")
        segments = [_segment_dict(n, s, e, text, naming, source_row=_row)
                    for n, (_row, s, e, text) in enumerate(kept, 1)]
        total_ms = sum(e - s for _r, s, e, _t in kept)
        out_start_ms, out_end_ms = kept[0][1], kept[-1][2]
        total_count = len(rows)
    else:
        first_ms = min(r[1] for r in rows)
        last_ms = max(r[2] for r in rows)
        candidates = []
        for i, e in enumerate(entries):
            try:
                start_ms, end_ms = _ms(e['start']), _ms(e['end'])
            except (KeyError, TypeError, ValueError):
                continue
            if end_ms <= start_ms:
                continue
            # 与 Lua export_continuous 一致：只收“完全落在范围内”的行
            if start_ms >= first_ms and end_ms <= last_ms:
                candidates.append((i, start_ms, end_ms, _entry_text(e)))
        if not candidates:
            raise ClipExportError("选中的时间范围内没有可导出的字幕。")
        candidates.sort(key=lambda r: (r[1], r[2], r[0]))
        for row_no, start_ms, end_ms, text in candidates:
            if end_ms - start_ms <= MIN_DURATION_MS:
                short.append((row_no + 1, start_ms, end_ms, text))
            else:
                kept.append((row_no, start_ms, end_ms, text))
        if not kept:
            raise ClipExportError("选中范围内的字幕都短于 0.2 秒，没有可导出的片段。")
        segments = [_segment_dict(n, s, e, text, 'index', source_row=_row)
                    for n, (_row, s, e, text) in enumerate(kept, 1)]
        out_start_ms = kept[0][1]
        out_end_ms = kept[-1][2]
        total_ms = out_end_ms - out_start_ms
        total_count = len(candidates)

    out_root = str(output_dir or '').strip()
    if not out_root:
        out_root = str(Path(video_path).resolve().parent)
    out_root = str(Path(out_root).expanduser().resolve())
    try:
        Path(out_root).mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ClipExportError(f"输出目录不可用：{e}")

    info = _short_info(total_count, len(kept), short)
    config = {
        'video_path': str(Path(video_path).resolve()).replace('\\', '/'),
        'output_dir': out_root,
        'mode': 'reencode' if mode == 'segment' else 'continuous',
        'naming': naming,
        'crf': crf,
        'preset': preset,
        'gap': 200,
        'keep_cmd_open': False,
        'segments': segments,
        'short_segments_info': info,
        'mask': mask or None,
    }
    meta = {
        'mode': mode,
        'naming': naming,
        'count': len(kept),
        'total': total_count,
        'skipped': len(short),
        'duration': max(0.0, (total_ms or 0) / 1000.0),
        'output_dir': out_root,
        'short_info': info,
        'video': str(Path(video_path).resolve()),
        'crf': crf,
        'preset': preset,
        'range': (out_start_ms / 1000.0, out_end_ms / 1000.0),
    }
    return config, meta


def _backend_command(config_path: str) -> List[str]:
    """打包后用本程序的后端入口；开发环境也走 editor_main.py 的同一分支。

    走 editor_main.py 而不是直接跑 core/complete_exporter.py，是为了复用它在后端分支里
    给 subprocess.Popen 统一加 CREATE_NO_WINDOW 的补丁；否则 GUI 程序里每个
    ffmpeg 子进程都会闪一下控制台窗口。
    """
    app_root = Path(__file__).resolve().parents[2]
    if getattr(sys, 'frozen', False):
        return [sys.executable, '--shadowing-backend', '--config', config_path]
    exe = sys.executable
    # 万一用 pythonw 启动，stdout 是空的，换回 python.exe 才能读到后端输出
    if os.name == 'nt' and exe.lower().endswith('pythonw.exe'):
        cand = str(Path(exe).with_name('python.exe'))
        if os.path.isfile(cand):
            exe = cand
    return [exe, str(app_root / 'editor_main.py'), '--shadowing-backend', '--config', config_path]


class ClipExportJob:
    """在后台线程里跑一次完整导出；事件通过 on_event(dict) 回调（线程安全由调用方保证）。

    事件类型：
    - {'type': 'output',   'output_dir': str}
    - {'type': 'phase',    'phase': int, 'phases': int, 'text': str}
    - {'type': 'progress', 'done': int, 'total': int, 'line': str}
    - {'type': 'done',     'rc': int, 'output_dir': str, 'cancelled': bool,
                          'tail': [str], 'error': str|None}
    """

    def __init__(self, config: dict, on_event: Optional[Callable[[dict], None]] = None):
        self.config = config
        self.on_event = on_event or (lambda _ev: None)
        self.output_dir = ''
        self._parent = Path(config.get('output_dir') or '.')
        self._before = set()
        self._tail = collections.deque(maxlen=80)
        self._proc: Optional[subprocess.Popen] = None
        self._thread: Optional[threading.Thread] = None
        self._cancelled = threading.Event()
        self._job_temp: Optional[Path] = None

    # ---- 对外 ----
    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self):
        if self.running:
            return
        self._thread = threading.Thread(target=self._run, name='clip-export', daemon=True)
        self._thread.start()

    def cancel(self):
        self._cancelled.set()
        self._kill()

    # ---- 内部 ----
    def _emit(self, **ev):
        try:
            self.on_event(ev)
        except Exception:
            pass

    def _kill(self):
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=CREATE_NO_WINDOW)
            else:
                proc.terminate()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _snapshot_dirs(self):
        try:
            self._before = {p.name for p in self._parent.iterdir() if p.is_dir()}
        except OSError:
            self._before = set()

    def _detect_output(self) -> str:
        if self.output_dir:
            p = Path(self.output_dir)
            if p.is_dir():
                return str(p)
        try:
            now = {p.name for p in self._parent.iterdir() if p.is_dir()}
        except OSError:
            return ''
        new = [self._parent / n for n in (now - self._before)]
        if not new:
            return ''
        try:
            best = max(new, key=lambda p: p.stat().st_mtime)
        except OSError:
            best = new[0]
        return str(best)

    def _handle_line(self, line: str):
        m = _OUT_DIR_RE.match(line)
        if m:
            self.output_dir = m.group(1).strip().strip('"')
            self._emit(type='output', output_dir=self.output_dir)
            return
        m = _PHASE_RE.search(line)
        if m:
            self._emit(type='phase', phase=int(m.group(1)),
                       phases=int(m.group(2)), text=line)
            return
        m = _SUB_PROGRESS_RE.search(line)
        if m:
            self._emit(type='progress', done=int(m.group(1)),
                       total=int(m.group(2)), kind='subtitle', line=line)
            return
        m = _PROGRESS_RE.search(line)
        if m:
            self._emit(type='progress', done=int(m.group(1)),
                       total=int(m.group(2)), kind='item', line=line)

    def _env(self) -> dict:
        env = dict(os.environ)
        env['PYTHONIOENCODING'] = 'utf-8'
        env['PYTHONUNBUFFERED'] = '1'
        extra = []
        for tool in ('ffmpeg', 'ffprobe'):
            p = find_tool(tool)
            if p:
                extra.append(str(Path(p).parent))
        if extra:
            env['PATH'] = os.pathsep.join(dict.fromkeys(extra + [env.get('PATH', '')]))
        if self._job_temp is not None:
            # 后端的 concat 复制目录、last_output_path.txt 等跟着作业目录走
            env['TEMP'] = str(self._job_temp)
            env['TMP'] = str(self._job_temp)
        return env

    def _cleanup_temp(self):
        if self._job_temp is not None:
            app_temp.cleanup(self._job_temp)
            self._job_temp = None

    def _run(self):
        cfg_path = ''
        started = time.time()
        try:
            self._job_temp = app_temp.new_dir('vsa_clip_')
            self._snapshot_dirs()
            fd, cfg_path = tempfile.mkstemp(prefix='vsa_clip_', suffix='.json')
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(self.config, f, ensure_ascii=False, indent=2)
            cmd = _backend_command(cfg_path)
            app_root = str(Path(__file__).resolve().parents[2])
            self._proc = subprocess.Popen(
                cmd, cwd=app_root, env=self._env(),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding='utf-8', errors='replace',
                creationflags=CREATE_NO_WINDOW if os.name == 'nt' else 0,
                startupinfo=_hidden_startupinfo(),
            )
            assert self._proc.stdout is not None
            for line in self._proc.stdout:
                line = line.rstrip()
                if line:
                    self._tail.append(line)
                    self._handle_line(line)
                if self._cancelled.is_set():
                    break
            if self._cancelled.is_set():
                self._kill()
            try:
                rc = self._proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self._kill()
                rc = self._proc.wait()
            out = self._detect_output()
            self._cleanup_temp()
            self._emit(type='done', rc=rc, output_dir=out,
                       cancelled=self._cancelled.is_set(),
                       tail=list(self._tail), error=None,
                       elapsed=time.time() - started)
        except Exception as e:
            self._kill()
            self._cleanup_temp()
            self._emit(type='done', rc=-1, output_dir=self._detect_output(),
                       cancelled=self._cancelled.is_set(),
                       tail=list(self._tail), error=str(e),
                       elapsed=time.time() - started)
        finally:
            if cfg_path:
                try:
                    os.remove(cfg_path)
                except OSError:
                    pass
            if self._proc is not None and self._proc.stdout is not None:
                try:
                    self._proc.stdout.close()
                except OSError:
                    pass
            self._cleanup_temp()
