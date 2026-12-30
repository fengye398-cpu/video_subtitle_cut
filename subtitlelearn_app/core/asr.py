# -*- coding: utf-8 -*-
"""语音识别后端。

支持：
- DeepSeek /v1/tools/asr
- OpenAI 兼容的 Whisper /v1/audio/transcriptions

编辑器只调用 transcribe_file()/has_api_key()，不直接依赖具体厂商。
"""
from __future__ import annotations

import io
import json
import random
import string
import urllib.error
import urllib.request
import wave
from pathlib import Path
from urllib.parse import urlparse

from config.settings import app_config

DEFAULT_PROVIDER = 'deepseek'
DEFAULT_DEEPSEEK_BASE = 'https://api.deepseek.com/v1'
DEFAULT_WHISPER_BASE = 'https://api.openai.com/v1'
DEFAULT_WHISPER_MODEL = 'whisper-1'
DEEPSEEK_MAX_BYTES = 8 * 1024 * 1024
WHISPER_MAX_BYTES = 25 * 1024 * 1024
MAX_SECONDS = 120


def _err(message, kind='unknown', code=None):
    return {'ok': False, 'error': str(message), 'kind': kind, 'code': code}


def _detect_provider(base_url: str) -> str:
    base = str(base_url or '').strip()
    try:
        host = (urlparse(base).hostname or '').lower()
    except Exception:
        host = ''
    if host in ('127.0.0.1', 'localhost', '::1'):
        return 'local'
    return 'deepseek' if 'deepseek' in base.lower() else 'whisper'


def _config() -> dict:
    def get(key, default=''):
        try:
            return app_config.get('asr.' + key, default)
        except Exception:
            return default

    base_url = str(get('base_url', '') or DEFAULT_DEEPSEEK_BASE).strip()
    provider = _detect_provider(base_url)
    key_by_url = {}
    model_by_url = {}
    try:
        raw = app_config.get('asr.key_by_url', {}) or {}
        if isinstance(raw, dict):
            key_by_url = raw
        raw = app_config.get('asr.model_by_url', {}) or {}
        if isinstance(raw, dict):
            model_by_url = raw
    except Exception:
        pass
    configured = bool(get('configured', False))
    key = str(key_by_url.get(base_url, '') or '').strip()
    if not key:
        key = str(get('api_key', '') or '').strip()
    if not key and not configured:
        try:
            legacy = app_config.get('asr.configs', {}) or {}
            if isinstance(legacy, dict):
                for item in legacy.values():
                    if not isinstance(item, dict):
                        continue
                    if str(item.get('base_url', '') or '').strip() == base_url:
                        key = str(item.get('api_key', '') or '').strip()
                        if key:
                            break
        except Exception:
            pass
    if not key and provider == 'local':
        key = 'local'
    if not key and provider == 'deepseek' and not configured:
        # 旧版本没有 asr.configured 标记时，兼容复用 AI Key；
        # 用户显式清空并保存后不再回退。
        try:
            key = str(app_config.get('ai.api_key', '') or '').strip()
        except Exception:
            key = ''
    default_model = DEFAULT_WHISPER_MODEL if provider in ('whisper', 'local') else ''
    model = str(model_by_url.get(base_url, '') or '').strip()
    if not model:
        model = str(get('model', '') or '').strip()
    if not model:
        model = default_model
    return {
        'provider': provider,
        'api_key': key,
        'base_url': base_url,
        'model': model,
        'language': str(get('language', '') or '').strip(),
        'configured': configured,
    }


def provider_id() -> str:
    return _config()['provider']


def provider_label(provider: str = '') -> str:
    provider = (provider or provider_id()).lower()
    if provider == 'local':
        return '本地识别'
    return 'OpenAI 兼容 ASR' if provider == 'whisper' else 'DeepSeek'


def has_api_key() -> bool:
    cfg = _config()
    return bool(cfg['api_key']) or cfg['provider'] == 'local'


def _api_base(base_url: str) -> str:
    base = (base_url or '').strip().rstrip('/')
    if base.endswith('/chat/completions'):
        base = base[:-len('/chat/completions')]
    if base.endswith('/audio/transcriptions'):
        base = base[:-len('/audio/transcriptions')]
    if not base.endswith('/v1'):
        base += '/v1'
    return base


def _http_error(exc: urllib.error.HTTPError) -> dict:
    detail = ''
    try:
        detail = exc.read().decode('utf-8', 'replace')[:500]
    except Exception:
        pass
    kind = {
        400: 'payload', 413: 'payload',
        401: 'auth', 403: 'auth',
        408: 'timeout',
        429: 'rate_limit',
        500: 'busy', 502: 'busy', 503: 'busy', 504: 'timeout',
    }.get(int(exc.code), 'http')
    return _err('HTTP %s %s' % (exc.code, detail), kind, exc.code)


def _read_audio(path, max_bytes: int):
    p = Path(str(path or '')).expanduser()
    try:
        if not p.is_file():
            return None, _err('找不到音频文件：' + str(p), 'file')
        size = p.stat().st_size
        if size <= 0:
            return None, _err('音频为空', 'payload')
        if size > max_bytes:
            return None, _err(
                '音频超过 %.1f MiB' % (max_bytes / 1024 / 1024), 'payload')
        raw = p.read_bytes()
    except OSError as exc:
        return None, _err(str(exc)[:300], 'file')

    try:
        with wave.open(io.BytesIO(raw), 'rb') as wav:
            duration = wav.getnframes() / max(1, wav.getframerate())
            if duration > MAX_SECONDS:
                return None, _err('音频超过 %d 秒' % MAX_SECONDS, 'payload')
    except Exception:
        # 非 WAV 交给接口自行判断。
        pass
    return raw, None


def _multipart_body(fields, filename, raw, mime='audio/wav'):
    boundary = '----VSAASR' + ''.join(
        random.choice(string.ascii_letters) for _ in range(12))
    parts = []
    for name, value in fields:
        parts.append((
            '--' + boundary + '\r\n'
            'Content-Disposition: form-data; name="' + name + '"\r\n\r\n'
            + str(value) + '\r\n'
        ).encode('utf-8'))
    parts.append((
        '--' + boundary + '\r\n'
        'Content-Disposition: form-data; name="file"; filename="' + filename + '"\r\n'
        'Content-Type: ' + mime + '\r\n\r\n'
    ).encode('utf-8'))
    parts.append(raw)
    parts.append(('\r\n--' + boundary + '--\r\n').encode('utf-8'))
    return b''.join(parts), boundary


def _request(url, api_key, body, boundary, timeout=120):
    req = urllib.request.Request(
        url, data=body, method='POST',
        headers={'Authorization': 'Bearer ' + api_key,
                 'Content-Type': 'multipart/form-data; boundary=' + boundary})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8', 'replace'))


def _transcribe_deepseek(path):
    cfg = _config()
    if not cfg['api_key']:
        return _err('尚未配置 DeepSeek ASR API Key', 'auth')
    raw, error = _read_audio(path, DEEPSEEK_MAX_BYTES)
    if error:
        return error
    url = _api_base(cfg['base_url']) + '/tools/asr'
    body, boundary = _multipart_body([], Path(path).name or 'audio.wav', raw)
    try:
        payload = _request(url, cfg['api_key'], body, boundary)
    except urllib.error.HTTPError as exc:
        if cfg['provider'] == 'local':
            try:
                from core.local_asr import stop_running
                stop_running()
            except Exception:
                pass
        return _http_error(exc)
    except Exception as exc:
        if cfg['provider'] == 'local':
            try:
                from core.local_asr import stop_running
                stop_running()
            except Exception:
                pass
        return _err(str(exc)[:300],
                    'timeout' if 'timed out' in str(exc).lower() else 'network')
    text = str(payload.get('text') or '').strip()
    if not text:
        return _err('语音识别返回空文本', 'empty')
    return {'ok': True, 'text': text,
            'duration_ms': payload.get('duration_ms') or 0,
            'request_id': payload.get('request_id') or '',
            'provider': 'deepseek'}


def _transcribe_local_gguf(path, cfg):
    """本地 GGUF 模型：走 transcribe.cpp（core.cohere_asr），不开 whisper-server。"""
    _raw, error = _read_audio(path, WHISPER_MAX_BYTES)
    if error:
        return error
    try:
        from core import cohere_asr
    except Exception as exc:
        return _err('GGUF 本地引擎不可用：%s' % exc, 'local_runtime')
    result = cohere_asr.transcribe_wav(path, language=cfg.get('language'))
    result.setdefault('provider', 'local')
    return result


def _transcribe_whisper(path):
    cfg = _config()
    if cfg['provider'] == 'local':
        try:
            from core import cohere_asr as _cohere
        except Exception:
            _cohere = None
        # 模型是 *.gguf 时走 transcribe.cpp，其余（ggml-*.bin）保持原逻辑。
        if _cohere is not None and _cohere.is_gguf_model(_cohere.configured_model()):
            return _transcribe_local_gguf(path, cfg)
        try:
            from core.local_asr import ensure_running
            state = ensure_running()
            if not state.get('ok'):
                return _err(str(state.get('error') or '本地 ASR 启动失败'), 'local_service')
        except Exception as exc:
            return _err(f'本地 ASR 启动失败：{exc}', 'local_service')
    if not cfg['api_key']:
        return _err('尚未配置 OpenAI 兼容 ASR API Key', 'auth')
    raw, error = _read_audio(path, WHISPER_MAX_BYTES)
    if error:
        return error
    url = _api_base(cfg['base_url']) + '/audio/transcriptions'
    model = cfg['model'] or DEFAULT_WHISPER_MODEL
    if cfg['provider'] == 'local':
        # 本地 Whisper 只需要文本；不请求 verbose_json / 词级时间戳，
        # CPU 上可减少约一半推理时间。
        fields = [('model', model)]
        # whisper-server 在没有 language 字段时默认英语，不是自动检测。
        # 本地“自动选择”必须显式发送 auto，否则日语会被当成英语。
        fields.append(('language', cfg['language'] or 'auto'))
        mode = 'minimal'
    else:
        fields = [
            ('model', model),
            ('response_format', 'verbose_json'),
            ('timestamp_granularities[]', 'word'),
        ]
        if cfg['language']:
            fields.append(('language', cfg['language']))
        mode = 'verbose'

    def call(extra_fields):
        body, boundary = _multipart_body(
            extra_fields, Path(path).name or 'audio.wav', raw)
        timeout = 600 if cfg['provider'] == 'local' else 120
        return _request(url, cfg['api_key'], body, boundary, timeout=timeout)

    try:
        try:
            payload = call(fields)
        except urllib.error.HTTPError as exc:
            # 远程 OpenAI 兼容服务：400 时退回最小字段。
            if cfg['provider'] == 'local' or int(exc.code) != 400:
                raise
            minimal = [('model', model)]
            if cfg['language']:
                minimal.append(('language', cfg['language']))
            payload = call(minimal)
            mode = 'minimal'
    except urllib.error.HTTPError as exc:
        if cfg['provider'] == 'local':
            try:
                from core.local_asr import stop_running
                stop_running()
            except Exception:
                pass
        return _http_error(exc)
    except Exception as exc:
        if cfg['provider'] == 'local':
            try:
                from core.local_asr import stop_running
                stop_running()
            except Exception:
                pass
        return _err(str(exc)[:300],
                    'timeout' if 'timed out' in str(exc).lower() else 'network')
    text = str(payload.get('text') or '').strip()
    if not text:
        return _err('语音识别返回空文本', 'empty')
    words = []
    for item in (payload.get('words') or []):
        if not isinstance(item, dict):
            continue
        word = str(item.get('word') or '').strip()
        if word:
            words.append({'word': word,
                          'start': item.get('start'),
                          'end': item.get('end')})
    duration = payload.get('duration') or 0
    try:
        duration_ms = int(round(float(duration) * 1000))
    except (TypeError, ValueError):
        duration_ms = 0
    return {'ok': True, 'text': text, 'words': words,
            'duration_ms': duration_ms,
            'provider': 'whisper', 'request_mode': mode}


def transcribe_file(path) -> dict:
    """使用当前配置的 ASR 服务商识别一个本地音频文件。"""
    provider = provider_id()
    try:
        if provider in ('whisper', 'local'):
            result = _transcribe_whisper(path)
        else:
            result = _transcribe_deepseek(path)
        result.setdefault('provider', provider)
        return result
    except Exception as exc:
        return _err(str(exc)[:300],
                    'timeout' if 'timed out' in str(exc).lower() else 'network')


def test_connection() -> dict:
    """用极短静音 WAV 验证 Key/地址/模型是否可用。

    大部分服务商会返回 200 + 空文本，这同样说明连接和鉴权成功。
    """
    cfg = _config()
    if not cfg['api_key']:
        return {'ok': False, 'error': '尚未配置 API Key', 'kind': 'auth',
                'provider': cfg['provider']}
    import tempfile
    path = Path(tempfile.gettempdir()) / 'vsa_asr_connection_test.wav'
    try:
        with wave.open(str(path), 'wb') as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(b'\x00\x00' * 8000)   # 0.5 秒静音
        result = transcribe_file(path)
    finally:
        try:
            path.unlink()
        except OSError:
            pass
    if result.get('ok') or result.get('kind') == 'empty':
        return {'ok': True,
                'detail': '连接成功，服务和鉴权正常（静音样本无文本）',
                'provider': result.get('provider') or cfg['provider']}
    return {'ok': False,
            'error': result.get('error') or '连接失败',
            'kind': result.get('kind') or 'unknown',
            'provider': result.get('provider') or cfg['provider']}
