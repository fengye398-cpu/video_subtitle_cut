# -*- coding: utf-8 -*-
"""可选的日语补漏：只对 Cohere 字幕中的长空档调用 CUDA Whisper。

CUDA Whisper 运行库和 ggml-large-v3.bin 都不随主包分发。
找不到运行库或模型、或者调用失败时，直接返回原字幕，不影响主流程。
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import tempfile
import time
import urllib.request
import uuid
import wave
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000
JP_RE = re.compile(r'[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]')
# Whisper 在音乐/片头片尾很容易生成的固定幻听。
HALLUCINATION_RE = re.compile(
    r'ご視聴ありがとう|チャンネル登録|字幕由|字幕提供|おやすみなさい|'
    r'ありがとうございました|ご覧いただき')


def _candidate_roots():
    try:
        from core import local_asr
        yield local_asr.runtime_dir()
        yield local_asr.app_root() / 'LocalASR'
    except Exception:
        pass
    yield Path(__file__).resolve().parent.parent / 'LocalASR'


def locate():
    """返回 (whisper-cli, model, cwd)；缺少任一项返回 (None, None, None)。"""
    exe = model = None
    roots = []
    for root in _candidate_roots():
        try:
            root = Path(root)
        except Exception:
            continue
        if root in roots:
            continue
        roots.append(root)
        for cuda in (root / 'cuda', root / 'CUDA', root):
            candidate = cuda / 'whisper-cli.exe'
            if exe is None and candidate.is_file():
                exe = candidate
        for models in (root / 'models', root / 'Models'):
            candidate = models / 'ggml-large-v3.bin'
            if model is None and candidate.is_file():
                model = candidate
    if exe is None or model is None:
        return None, None, None
    return exe, model, model.parent


def _server_exe(cli_exe: Path) -> Path:
    return cli_exe.parent / 'whisper-server.exe'


def _valid_jp(text: str) -> bool:
    body = (text or '').strip()
    if len(body) < 2 or HALLUCINATION_RE.search(body):
        return False
    letters = [ch for ch in body if not ch.isspace()]
    if not letters:
        return False
    if len(JP_RE.findall(body)) / len(letters) < 0.35:
        return False
    # 音乐/笑声幻听通常是同一两个假名重复。
    if len(set(letters)) <= 2:
        return False
    if len(letters) >= 4:
        most = max(letters.count(ch) for ch in set(letters))
        if most / len(letters) > 0.45:
            return False
    return True


def _extract_wav(src, start, end, ffmpeg, outdir):
    wav = Path(outdir) / 'slice.wav'
    cmd = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
           '-ss', f'{start:.3f}', '-t', f'{end - start:.3f}',
           '-i', str(src), '-vn', '-ac', '1', '-ar', '16000',
           '-c:a', 'pcm_s16le', str(wav)]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding='utf-8', errors='replace',
                          creationflags=CREATE_NO_WINDOW, timeout=120)
    if proc.returncode != 0 or not wav.is_file():
        return None, f'ffmpeg slice failed: {(proc.stderr or "")[-160:]}'
    return wav, ''


def _parse_json(data, start):
    cues = []
    for row in data.get('transcription') or []:
        offsets = row.get('offsets') or {}
        text = str(row.get('text') or '').strip()
        if not _valid_jp(text):
            continue
        a = start + float(offsets.get('from', 0) or 0) / 1000.0
        b = start + float(offsets.get('to', 0) or 0) / 1000.0
        if b > a:
            cues.append({'start': round(a, 3), 'end': round(b, 3),
                         'text': text})
    return cues


def _run_cli(exe, model, cwd, wav, start, language, timeout):
    out = Path(wav).with_name('out')
    cmd = [str(exe), '-m', model.name, '-f', str(wav), '-l', language,
           '-oj', '-of', str(out), '-np']
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True,
                          text=True, encoding='utf-8', errors='replace',
                          creationflags=CREATE_NO_WINDOW, timeout=timeout)
    if proc.returncode != 0:
        return [], f'whisper failed: {(proc.stderr or "")[-200:]}'
    data_path = out.with_suffix('.json')
    if not data_path.is_file():
        return [], 'whisper json missing'
    try:
        data = json.loads(data_path.read_text(encoding='utf-8'))
    except Exception as exc:
        return [], f'whisper json invalid: {exc}'
    return _parse_json(data, start), ''


def _multipart(wav, language):
    boundary = '----vsa' + uuid.uuid4().hex
    raw = Path(wav).read_bytes()

    def field(name, value):
        return (f'--{boundary}\r\n'
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f'{value}\r\n').encode()

    body = (field('model', 'whisper-1')
            + field('language', language)
            + field('response_format', 'verbose_json')
            + (f'--{boundary}\r\n'
               f'Content-Disposition: form-data; name="file"; '
               f'filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n').encode()
            + raw + f'\r\n--{boundary}--\r\n'.encode())
    return body, boundary


def _health(port, timeout=1.0):
    try:
        with urllib.request.urlopen(
                f'http://127.0.0.1:{port}/health', timeout=timeout) as resp:
            return 200 <= int(resp.status) < 300
    except Exception:
        return False


class _WhisperServer:
    def __init__(self, exe, model, cwd):
        self.exe = exe
        self.model = model
        self.cwd = cwd
        self.proc = None
        self.port = 0
        self.log = None

    def __enter__(self):
        sock = socket.socket()
        try:
            sock.bind(('127.0.0.1', 0))
            self.port = sock.getsockname()[1]
        finally:
            sock.close()
        self.log = tempfile.NamedTemporaryFile(
            prefix='vsa_whisper_', suffix='.log', delete=False)
        cmd = [str(self.exe), '-m', self.model.name,
               '--host', '127.0.0.1', '--port', str(self.port),
               '--inference-path', '/v1/audio/transcriptions']
        self.proc = subprocess.Popen(
            cmd, cwd=str(self.cwd), stdout=subprocess.DEVNULL,
            stderr=self.log, creationflags=CREATE_NO_WINDOW)
        deadline = time.time() + 90.0
        while time.time() < deadline:
            if self.proc.poll() is not None:
                self.__exit__(None, None, None)
                raise RuntimeError('whisper-server exited during startup')
            if _health(self.port, timeout=0.5):
                return self
            time.sleep(0.2)
        self.__exit__(None, None, None)
        raise RuntimeError('whisper-server startup timeout')

    def transcribe(self, wav, start, language='ja', timeout=300):
        body, boundary = _multipart(wav, language)
        req = urllib.request.Request(
            f'http://127.0.0.1:{self.port}/v1/audio/transcriptions',
            data=body, method='POST',
            headers={'Content-Type':
                     f'multipart/form-data; boundary={boundary}'})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        # verbose_json 的 segments 是相对时间。
        cues = []
        for seg in data.get('segments') or []:
            text = str(seg.get('text') or '').strip()
            if not _valid_jp(text):
                continue
            a = start + float(seg.get('start', 0) or 0)
            b = start + float(seg.get('end', 0) or 0)
            if b > a:
                cues.append({'start': round(a, 3), 'end': round(b, 3),
                             'text': text})
        return cues, ''

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
        except Exception:
            pass
        try:
            if self.log:
                self.log.close()
                Path(self.log.name).unlink(missing_ok=True)
        except Exception:
            pass


def _suspicious_cue(cue):
    """明显可疑、值得整段重跑 Whisper 的已有字幕。"""
    body = str(cue.get('text') or '').strip()
    letters = [ch for ch in body if not ch.isspace()]
    if not letters:
        return False
    dur = float(cue['end']) - float(cue['start'])
    if HALLUCINATION_RE.search(body):
        return True
    if dur >= 8.0 and len(letters) <= 12:
        return True
    if len(set(letters)) <= 2:
        return True
    if len(letters) >= 6:
        most = max(letters.count(ch) for ch in set(letters))
        if most / len(letters) > 0.45:
            return True
    return False


def refine_suspicious(src, cues, duration, ffmpeg, progress=None,
                      should_stop=None):
    """对长而空/疑似音乐/幻听的已有字幕整段重跑，返回替换结果。

    返回 (new_cues, replaced, removed, elapsed, error, cancelled)。
    """
    exe, model, cwd = locate()
    if not (exe and model and cwd):
        return cues, 0, 0, 0.0, 'whisper runtime/model missing', False
    started = time.time()
    targets = [(i, c) for i, c in enumerate(cues) if _suspicious_cue(c)]
    if not targets:
        return cues, 0, 0, 0.0, '', False
    server = None
    errors = []
    if len(targets) >= 2:
        server_exe = _server_exe(exe)
        if server_exe.is_file():
            try:
                server = _WhisperServer(server_exe, model, cwd).__enter__()
            except Exception as exc:
                errors.append(f'server start failed: {exc}')
                server = None
    replacements = {}
    dropped = set()
    cancelled = False
    total = len(targets)
    try:
        for pos, (idx, cue) in enumerate(targets, 1):
            if should_stop and should_stop():
                cancelled = True
                break
            if progress:
                try:
                    progress(pos - 1, total, 'whisper')
                except Exception:
                    pass
            a = max(0.0, float(cue['start']) - 0.3)
            b = min(float(duration or cue['end']), float(cue['end']) + 0.3)
            with tempfile.TemporaryDirectory(prefix='vsa_whisper_') as td:
                wav, err = _extract_wav(src, a, b, ffmpeg, td)
                if err:
                    errors.append(err)
                    continue
                found = []
                server_ok = False
                if server is not None:
                    try:
                        found, err = server.transcribe(wav, a)
                        server_ok = True
                    except Exception as exc:
                        errors.append(f'server: {exc}')
                        err = ''
                if not found and not server_ok:
                    found, err = _run_cli(exe, model, cwd, wav, a, 'ja', 600)
                if err:
                    errors.append(err)
                    continue
                # 重跑结果如果仍然“长而空”，说明还是音乐，直接删。
                found = [c for c in found if not _suspicious_cue(c)]
                if found:
                    replacements[idx] = found
                else:
                    dropped.add(idx)
            if progress:
                try:
                    progress(pos, total, 'whisper')
                except Exception:
                    pass
    finally:
        if server is not None:
            server.__exit__(None, None, None)
    if cancelled or (should_stop and should_stop()):
        return cues, 0, 0, time.time() - started, '', True
    out = []
    for idx, cue in enumerate(cues):
        if idx in dropped:
            continue
        if idx in replacements:
            for item in replacements[idx]:
                if item['end'] > item['start']:
                    out.append(item)
            continue
        out.append(cue)
    out.sort(key=lambda c: (float(c['start']), float(c['end'])))
    # 片尾曲常被 Whisper 输出成同一句 3 次以上；整组删除，避免留下歌词幻听。
    cleaned = []
    i = 0
    while i < len(out):
        text = re.sub(r'\s+', '', str(out[i].get('text') or ''))
        j = i + 1
        while j < len(out) and re.sub(r'\s+', '', str(out[j].get('text') or '')) == text:
            j += 1
        if j - i >= 3 and len(text) >= 4:
            i = j
            continue
        cleaned.extend(out[i:j])
        i = j
    return (cleaned, len(replacements), len(dropped),
            time.time() - started, (errors[0] if errors else ''), False)


def repair_short_fragments(src, cues, duration, ffmpeg, progress=None,
                           should_stop=None):
    """日语：短残片前面有长空档时，整段重跑并替换附近字幕。"""
    exe, model, cwd = locate()
    if not (exe and model and cwd):
        return cues, 0, 0.0, 'whisper runtime/model missing', False
    ordered = sorted(cues, key=lambda c: float(c['start']))
    targets = []
    for i, cue in enumerate(ordered):
        body = str(cue.get('text') or '').strip()
        if not body or len(body) > 3:
            continue
        if float(cue['end']) - float(cue['start']) > 1.2:
            continue
        prev = ordered[i - 1] if i else None
        nxt = ordered[i + 1] if i + 1 < len(ordered) else None
        if prev is None or nxt is None:
            continue
        if float(cue['start']) - float(prev['end']) < 2.0:
            continue
        if float(nxt['start']) > float(cue['end']) + 0.35:
            continue
        targets.append(i)
    if not targets:
        return cues, 0, 0.0, '', False
    started = time.time()
    added = []
    errors = []
    total = len(targets)
    for pos, i in enumerate(targets, 1):
        if should_stop and should_stop():
            return cues, 0, time.time() - started, '', True
        if progress:
            try:
                progress(pos - 1, total, 'whisper')
            except Exception:
                pass
        cue = ordered[i]
        start = max(0.0, float(cue['start']) - 6.0)
        end = min(float(duration or cue['end']), float(ordered[min(i + 2, len(ordered) - 1)]['end']) + 0.2)
        found, err = transcribe_range(src, start, end, ffmpeg)
        if err:
            errors.append(err)
            continue
        for item in found:
            if item['start'] >= start - 0.1 and item['end'] <= end + 0.1:
                added.append(item)
        if progress:
            try:
                progress(pos, total, 'whisper')
            except Exception:
                pass
    if should_stop and should_stop():
        return cues, 0, time.time() - started, '', True
    if not added:
        return cues, 0, time.time() - started, (errors[0] if errors else ''), False
    # 只删除与 Whisper 实际输出重叠的旧字幕；计划窗口只用于提供上下文。
    removed = set()
    for j, other in enumerate(ordered):
        oa, ob = float(other['start']), float(other['end'])
        for item in added:
            if ob > float(item['start']) + 0.05 and oa < float(item['end']) - 0.05:
                removed.add(j)
                break
    out = [c for j, c in enumerate(ordered) if j not in removed] + added
    out.sort(key=lambda c: (float(c['start']), float(c['end'])))
    return out, len(targets), time.time() - started, (errors[0] if errors else ''), False


def transcribe_range(src, start, end, ffmpeg, language='ja', timeout=600):
    """单区间调试入口，返回绝对时间 cues。"""
    exe, model, cwd = locate()
    if not (exe and model and cwd):
        return [], 'whisper runtime/model missing'
    start = max(0.0, float(start))
    end = max(start + 0.2, float(end))
    with tempfile.TemporaryDirectory(prefix='vsa_whisper_') as td:
        wav, err = _extract_wav(src, start, end, ffmpeg, td)
        if err:
            return [], err
        return _run_cli(exe, model, cwd, wav, start, language, timeout)


def fill_gaps(src, cues, ffmpeg, min_gap=2.5, max_gap=20.0,
              progress=None, should_stop=None):
    """只填补相邻字幕之间 2.5–20 秒的空档。

    返回 (new_cues, added, elapsed, error, cancelled)。
    没有运行时/模型时不报错，原字幕原样返回。
    """
    exe, model, cwd = locate()
    if not (exe and model and cwd):
        return cues, 0, 0.0, 'whisper runtime/model missing', False
    started = time.time()
    ordered = sorted(cues, key=lambda c: float(c['start']))
    gaps = []
    for prev, nxt in zip(ordered, ordered[1:]):
        a = float(prev['end'])
        b = float(nxt['start'])
        if max_gap >= b - a >= 3.0:
            gaps.append((a, b))
    if not gaps:
        return cues, 0, time.time() - started, '', False

    added = []
    errors = []
    cancelled = False
    total = len(gaps)
    server = None
    if len(gaps) >= 2:
        server_exe = _server_exe(exe)
        if server_exe.is_file():
            try:
                server = _WhisperServer(server_exe, model, cwd).__enter__()
            except Exception as exc:
                errors.append(f'server start failed: {exc}')
                server = None
    try:
        for index, (a, b) in enumerate(gaps, 1):
            if should_stop and should_stop():
                cancelled = True
                break
            if progress:
                try:
                    progress(index - 1, total, 'whisper')
                except Exception:
                    pass
            with tempfile.TemporaryDirectory(prefix='vsa_whisper_') as td:
                wav, err = _extract_wav(src, a, b, ffmpeg, td)
                if err:
                    errors.append(err)
                    continue
                found = []
                server_ok = False
                if server is not None:
                    try:
                        found, err = server.transcribe(wav, a)
                        server_ok = True
                    except Exception as exc:
                        errors.append(f'server: {exc}')
                        err = ''
                # 服务端正常返回但内容被幻听过滤掉时，不要再启动一次 CLI。
                if not found and not server_ok:
                    found, err = _run_cli(exe, model, cwd, wav, a, 'ja', 600)
                if err:
                    errors.append(err)
                for cue in found:
                    if cue['end'] <= a + 0.1 or cue['start'] >= b - 0.1:
                        continue
                    cue['start'] = max(a, cue['start'])
                    cue['end'] = min(b, cue['end'])
                    if cue['end'] > cue['start']:
                        added.append(cue)
            if progress:
                try:
                    progress(index, total, 'whisper')
                except Exception:
                    pass
    finally:
        if server is not None:
            server.__exit__(None, None, None)

    if should_stop and should_stop():
        cancelled = True
    if cancelled:
        return cues, 0, time.time() - started, '', True
    if not added:
        return cues, 0, time.time() - started, (errors[0] if errors else ''), False
    merged = list(ordered) + added
    merged.sort(key=lambda c: (float(c['start']), float(c['end'])))
    out = []
    for cue in merged:
        body = re.sub(r'\s+', '', str(cue.get('text') or ''))
        if out and body and body == re.sub(r'\s+', '', str(out[-1].get('text') or '')) \
                and cue['start'] <= out[-1]['end'] + 0.2:
            out[-1]['end'] = max(out[-1]['end'], cue['end'])
            continue
        if out and cue['start'] < out[-1]['end'] - 0.05:
            if cue['end'] <= out[-1]['end'] + 0.05:
                continue
            cue['start'] = out[-1]['end']
        if cue['end'] > cue['start']:
            out.append(cue)
    return out, len(added), time.time() - started, (errors[0] if errors else ''), False
