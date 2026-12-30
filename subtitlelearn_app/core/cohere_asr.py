# -*- coding: utf-8 -*-
"""Cohere Transcribe 2（transcribe.cpp / GGUF）本地引擎。

和 whisper.cpp 分支并存，按模型扩展名分流（见 core/asr.py）：
    ggml-*.bin  -> core.local_asr（whisper-server 子进程，99 语言）
    *.gguf      -> 本模块（同进程 transcribe_cpp，14 语言，快 14 倍）

设计要点
--------
* 模型常驻：加载一次（3.7 s）后常驻显存，单条 3~5 秒字幕约 0.2 s。
* 预热：Vulkan 首次调用要编译着色器（十几秒），在加载阶段用静音跑掉，
  不能留给用户第一次点识别。
* 显存不足：加载/推理抛异常时自动释放 → 重试一次 → 退 CPU，并记下原因。
* 闲置释放：默认 10 分钟没有识别就把显存还回去，避免和视频播放/浏览器抢。
* 长片段：超过安全窗口（日语 14 s、其它 34 s）自动按能量低谷切开再拼文本。

运行库放在 tools/LocalASR/cohere/（54 MB，含 Vulkan + CPU 两个后端），
模型由用户在设置里选，不随包分发。
"""
from __future__ import annotations

import array
import atexit
import math
import re
import sys
import threading
import time
import wave
from pathlib import Path

GGUF_SUFFIX = '.gguf'
DEFAULT_STYLE = 'clean'
IDLE_UNLOAD_SECONDS = 600.0          # 10 分钟没识别就释放显存
WARMUP_SAMPLES = 16000               # 1 秒静音

CJK_LANGS = {'zh', 'ja', 'ko', 'yue'}
SUPPORTED_LANGS = {'en', 'fr', 'de', 'it', 'es', 'pt', 'el', 'nl', 'pl',
                   'zh', 'ja', 'ko', 'vi', 'ar'}

_LOCK = threading.RLock()
_MODEL = None
_SESSION = None
_ENGINE_KEY = None                   # (model_path, backend)
_LAST_BACKEND = ''
_LAST_USED = 0.0
_LAST_ERROR = ''
_TIMER = None


# --------------------------------------------------------------------------- #
# 路径 / 配置
# --------------------------------------------------------------------------- #
def _app_root() -> Path:
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def runtime_dir() -> Path:
    return _app_root() / 'tools' / 'LocalASR'


def pack_dir() -> Path:
    return runtime_dir() / 'cohere'


def models_dir() -> Path:
    return runtime_dir() / 'models'


def _config_get(key, default=''):
    try:
        from config.settings import app_config
        return app_config.get(key, default)
    except Exception:
        return default


def configured_model() -> str:
    return str(_config_get('asr.local.model', '') or '').strip()


def is_gguf_model(path) -> bool:
    return str(path or '').strip().lower().endswith(GGUF_SUFFIX)


def resolve_model() -> tuple[Path | None, str]:
    raw = configured_model()
    if not raw:
        return None, ('尚未指定本地模型。请点击 设置 → AI → 语音识别 → 本地模型，'
                      '选择 transcribe.cpp 的 *.gguf 文件。')
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = models_dir() / path
    if path.is_file():
        return path, ''
    return None, f'本地模型文件不存在：{path}'


def backend_preference() -> str:
    raw = str(_config_get('asr.local.backend', 'auto') or 'auto').strip().lower()
    return raw if raw in ('auto', 'cpu', 'cuda', 'vulkan') else 'auto'


def idle_seconds() -> float:
    try:
        minutes = float(_config_get('asr.local.idle_unload', 10) or 10)
    except (TypeError, ValueError):
        minutes = 10.0
    return max(1.0, minutes) * 60.0


# --------------------------------------------------------------------------- #
# 运行库挂载
# --------------------------------------------------------------------------- #
_PACK_READY = False
_PACK_ERROR = ''


def _mount_pack() -> tuple[bool, str]:
    """把 tools/LocalASR/cohere 挂进 sys.path，返回是否可用。"""
    global _PACK_READY, _PACK_ERROR
    if _PACK_READY:
        return True, ''
    pack = pack_dir()
    if not (pack / 'transcribe_cpp' / '__init__.py').is_file():
        _PACK_ERROR = (f'未安装 Cohere 运行库：{pack}\n'
                       f'请把 SubtitleLearn-Cohere-Pack.zip 解压到 '
                       f'tools\\LocalASR\\ 下。')
        return False, _PACK_ERROR
    if str(pack) not in sys.path:
        sys.path.insert(0, str(pack))
    try:
        import transcribe_cpp  # noqa: F401
    except Exception as exc:
        _PACK_ERROR = f'运行库加载失败：{exc}'
        return False, _PACK_ERROR
    _PACK_READY = True
    _PACK_ERROR = ''
    return True, ''


def binding_info() -> dict:
    ok, error = _mount_pack()
    if not ok:
        return {'available': False, 'error': error}
    import transcribe_cpp
    try:
        return {'available': True,
                'version': transcribe_cpp.__version__,
                'native': transcribe_cpp.native_version(),
                'library': transcribe_cpp.library_path()}
    except Exception as exc:
        return {'available': True, 'error': str(exc)[:200]}


# --------------------------------------------------------------------------- #
# 模型生命周期
# --------------------------------------------------------------------------- #
def _warmup(session) -> None:
    silence = array.array('f', [0.0] * WARMUP_SAMPLES)
    try:
        session.run(silence, language=None, transcript_style=DEFAULT_STYLE,
                    timestamps='none')
    except Exception:
        pass


def _backend_order(preference=None) -> list[str]:
    pref = preference or backend_preference()
    if pref == 'cpu':
        return ['cpu']
    if pref == 'vulkan':
        return ['vulkan', 'cpu']
    if pref == 'cuda':
        return ['cuda', 'vulkan', 'cpu']
    # 自动：先看 transcribe.cpp 是否真的枚举到 GPU；没有就直接 CPU。
    try:
        if _gpu_free_bytes() > 0:
            return ['vulkan', 'cpu']
    except Exception:
        pass
    return ['cpu']


def _gpu_free_bytes():
    """transcribe.cpp 可见 GPU/iGPU 的最大空闲显存（字节）。"""
    try:
        import transcribe_cpp
        values = []
        for dev in transcribe_cpp.backends():
            if str(getattr(dev, 'device_type', '') or '').lower() in ('gpu', 'igpu'):
                try:
                    values.append(int(getattr(dev, 'memory_free', 0) or 0))
                except (TypeError, ValueError):
                    pass
        return max(values) if values else 0
    except Exception:
        return 0


def _load_locked(model_path: Path, backend=None):
    """调用方需持有 _LOCK。按后端顺序尝试加载并预热。"""
    global _MODEL, _SESSION, _ENGINE_KEY, _LAST_BACKEND, _LAST_ERROR

    def _log(message):
        try:
            text = str(message)
            if text.startswith('[ASR] '):
                text = text[6:]
            from core import diag_log
            diag_log.log(text, 'ASR')
        except Exception:
            pass

    import transcribe_cpp
    errors = []
    try:
        model_bytes = model_path.stat().st_size
    except OSError:
        model_bytes = 0
    for backend_name in _backend_order(backend):
        if backend_name in ('vulkan', 'cuda') and model_bytes:
            free = _gpu_free_bytes()
            need = model_bytes + int(0.8 * 1024 ** 3)
            _log(f'[ASR] cohere 显存预检 backend={backend_name} '
                 f'free={free} need={need}')
            if free and free < need:
                _log(f'[ASR] cohere 跳过 {backend_name}：空闲显存不足 '
                     f'{free} < {need}')
                errors.append(f'{backend_name}: 显存不足 {free}/{need}')
                continue
        try:
            _log(f'[ASR] cohere 加载尝试 backend={backend_name} model={model_path}')
            started = time.time()
            model = transcribe_cpp.Model(str(model_path), backend=backend_name)
            load_s = time.time() - started
            _log(f'[ASR] cohere Model 创建 backend={backend_name} {load_s:.1f}s')
            session = model.session()
            _log(f'[ASR] cohere session 创建 backend={backend_name}')
            warm_started = time.time()
            _warmup(session)
            _log(f'[ASR] cohere 预热完成 backend={backend_name} '
                 f'{time.time() - warm_started:.1f}s')
            _MODEL, _SESSION = model, session
            _ENGINE_KEY = (str(model_path), backend_name)
            _LAST_BACKEND = str(getattr(model, 'backend', backend_name))
            _LAST_ERROR = ''
            _log(f'[ASR] cohere 加载成功 backend={_LAST_BACKEND}')
            return model
        except Exception as exc:
            _log(f'[ASR] cohere 加载失败 backend={backend_name}: {str(exc)[:200]}')
            errors.append(f'{backend_name}: {str(exc)[:120]}')
            continue
    _LAST_ERROR = '模型加载失败：' + ' | '.join(errors)
    raise RuntimeError(_LAST_ERROR)


def _new_model_instance(model_path: Path):
    """释放旧模型后重新加载一次（应对显存被别的程序挤掉）。"""
    unload()
    with _LOCK:
        return _load_locked(model_path)


def unload() -> None:
    """释放模型，把显存还回去。"""
    global _MODEL, _SESSION, _ENGINE_KEY, _LAST_BACKEND
    with _LOCK:
        session, model = _SESSION, _MODEL
        _SESSION = None
        _MODEL = None
        _ENGINE_KEY = None
        _LAST_BACKEND = ''
        for obj in (session, model):
            try:
                if obj is not None:
                    obj.close()
            except Exception:
                pass


def _idle_watchdog() -> None:
    """后台线程：闲置超时自动释放。"""
    while True:
        time.sleep(30.0)
        if _MODEL is None:
            continue
        try:
            if time.time() - _LAST_USED > idle_seconds():
                unload()
        except Exception:
            pass


def _ensure_watchdog() -> None:
    global _TIMER
    if _TIMER is None:
        _TIMER = threading.Thread(target=_idle_watchdog, name='cohere-idle',
                                  daemon=True)
        _TIMER.start()


def _ensure_engine(model_path: Path, backend=None):
    """返回 (model, session)，必要时加载。"""
    global _LAST_USED
    _ensure_watchdog()
    with _LOCK:
        requested = str(backend or '').strip().lower() or None
        if (_MODEL is not None and _ENGINE_KEY
                and _ENGINE_KEY[0] == str(model_path)
                and (requested is None or _ENGINE_KEY[1] == requested)):
            _LAST_USED = time.time()
            return _MODEL, _SESSION
        unload()
        model = _load_locked(model_path, backend=requested)
        _LAST_USED = time.time()
        return model, _SESSION


# --------------------------------------------------------------------------- #
# 音频
# --------------------------------------------------------------------------- #
def read_wav_16k(path) -> array.array:
    """读 16 kHz 单声道 16-bit WAV -> float32 PCM。"""
    with wave.open(str(path), 'rb') as w:
        channels = w.getnchannels()
        width = w.getsampwidth()
        rate = w.getframerate()
        frames = w.readframes(w.getnframes())
    if rate != 16000:
        raise ValueError(f'采样率必须是 16 kHz，实际 {rate} Hz')
    if width != 2:
        raise ValueError(f'必须是 16-bit PCM，实际 {width * 8}-bit')
    pcm = array.array('h')
    pcm.frombytes(frames)
    if sys.byteorder == 'big':
        pcm.byteswap()
    if channels > 1:
        count = len(pcm) // channels
        mono = array.array('h', [0]) * count
        for i in range(count):
            base = i * channels
            mono[i] = int(sum(pcm[base + c] for c in range(channels)) / channels)
        pcm = mono
    return array.array('f', (s / 32768.0 for s in pcm))


def _quiet_point(pcm: array.array, target: float, window: float = 2.0) -> float:
    a = max(0, int((target - window) * 16000))
    b = min(len(pcm), int((target + window) * 16000))
    step = 800
    best, best_score = target, None
    for i in range(a, b - step, step):
        seg = pcm[i:i + step:4]
        if not seg:
            continue
        acc = 0.0
        for v in seg:
            acc += v * v
        db = 10.0 * math.log10(acc / len(seg) + 1e-12)
        t = i / 16000.0
        score = db + 0.5 * abs(t - target)
        if best_score is None or score < best_score:
            best_score, best = score, t
    return best


def _max_audio_seconds(language: str | None) -> float:
    # 日语超过 20 秒会重复退化，必须用短窗口
    return 14.0 if (language or '').lower() == 'ja' else 34.0


def normalize_language(value) -> str | None:
    raw = str(value or '').strip().lower().replace('_', '-')
    if raw in ('', 'auto', 'none', 'detect'):
        return None
    code = raw.split('-')[0]
    return code if code in SUPPORTED_LANGS else None


def _run_text(session, pcm: array.array, language: str | None,
              style: str) -> str:
    try:
        result = session.run(pcm, language=language,
                             transcript_style=style, timestamps='none')
    except Exception as exc:
        if language is not None and 'language' in str(exc).lower():
            result = session.run(pcm, language=None,
                                 transcript_style=style, timestamps='none')
        else:
            raise
    return str(getattr(result, 'text', '') or '').strip()


def _transcribe_pcm(session, pcm: array.array, language: str | None,
                    style: str) -> str:
    """长片段按能量低谷切块后分别识别，再拼回文本。"""
    duration = len(pcm) / 16000.0
    limit = _max_audio_seconds(language)
    if duration <= limit:
        return _run_text(session, pcm, language, style)

    overlap = 2.0 if (language or '') == 'ja' else 3.0
    core = max(6.0, limit - 2 * overlap)
    cuts = [0.0]
    pos = 0.0
    while duration - pos > core:
        target = min(pos + core, duration - 1.0)
        cut = _quiet_point(pcm, target)
        if cut <= pos + 3.0:
            cut = target
        cuts.append(min(cut, pos + core))
        pos = cuts[-1]
    cuts.append(duration)

    parts = []
    for i in range(len(cuts) - 1):
        a = max(0.0, cuts[i] - overlap)
        b = min(duration, cuts[i + 1] + overlap)
        chunk = pcm[int(a * 16000):int(b * 16000)]
        if len(chunk):
            text = _run_text(session, chunk, language, style)
            if text:
                parts.append(text)
    if not parts:
        return ''
    joiner = '' if (language or '').lower() in CJK_LANGS else ' '
    return joiner.join(parts)


# --------------------------------------------------------------------------- #
# 对外接口（与 core.asr 约定一致）
# --------------------------------------------------------------------------- #
def open_session(language=None, style: str = DEFAULT_STYLE, backend=None):
    """返回 (session, backend)。调用方负责连续 run，不要重复加载模型。"""
    global _LAST_USED
    ok, error = _mount_pack()
    if not ok:
        raise RuntimeError(error)
    model_path, error = resolve_model()
    if model_path is None:
        raise RuntimeError(error)
    _model, session = _ensure_engine(model_path, backend=backend)
    _LAST_USED = time.time()
    return session, _LAST_BACKEND


def run_result(session, pcm, language=None, style: str = DEFAULT_STYLE,
               timestamps: str = 'word'):
    """直接对 float32 PCM 跑一次，返回 transcribe.cpp 原始 result。

    与 transcribe_wav 不同，这里保留 words，供整片转写做词级时间轴。
    """
    global _LAST_USED
    lang = normalize_language(language)
    result = session.run(pcm, language=lang,
                         transcript_style=style, timestamps=timestamps)
    _LAST_USED = time.time()
    return result


def transcribe_wav(path, language='', style: str = DEFAULT_STYLE) -> dict:
    """识别一个 16 kHz 单声道 WAV，返回 {'ok', 'text', ...}。"""
    global _LAST_USED, _LAST_ERROR

    ok, error = _mount_pack()
    if not ok:
        return {'ok': False, 'error': error, 'kind': 'local_runtime'}

    model_path, error = resolve_model()
    if model_path is None:
        return {'ok': False, 'error': error, 'kind': 'local_model'}

    try:
        pcm = read_wav_16k(path)
    except Exception as exc:
        return {'ok': False, 'error': f'音频读取失败：{exc}', 'kind': 'payload'}
    if not len(pcm):
        return {'ok': False, 'error': '音频为空', 'kind': 'payload'}

    lang = normalize_language(language)
    started = time.time()
    try:
        model, session = _ensure_engine(model_path)
        text = _transcribe_pcm(session, pcm, lang, style)
    except Exception as exc:
        # 显存被挤掉最常见，释放后重来一次；仍失败就退 CPU
        _LAST_ERROR = str(exc)[:300]
        try:
            unload()
            old_pref = _config_get('asr.local.backend', 'auto')
            try:
                from config.settings import app_config
                app_config.set('asr.local.backend', 'cpu')
                app_config.save_config()
            except Exception:
                pass
            model, session = _ensure_engine(model_path)
            text = _transcribe_pcm(session, pcm, lang, style)
            _LAST_ERROR = (f'原后端失败已切 CPU（{old_pref} → cpu）：'
                           f'{_LAST_ERROR[:120]}')
        except Exception as exc2:
            _LAST_ERROR = f'{_LAST_ERROR} | 重试失败：{exc2}'
            return {'ok': False, 'error': _LAST_ERROR[:400],
                    'kind': 'local_service'}
    finally:
        _LAST_USED = time.time()

    if not text:
        return {'ok': False, 'error': '语音识别返回空文本', 'kind': 'empty',
                'backend': _LAST_BACKEND}
    return {'ok': True, 'text': text, 'provider': 'local',
            'request_mode': 'gguf', 'engine': 'transcribe.cpp',
            'backend': _LAST_BACKEND, 'elapsed_ms': int((time.time() - started) * 1000),
            'language': lang or 'auto'}


def preload() -> dict:
    """提前加载+预热（设置界面点"测试"时用，省得第一次识别卡住）。"""
    ok, error = _mount_pack()
    if not ok:
        return {'ok': False, 'error': error}
    model_path, error = resolve_model()
    if model_path is None:
        return {'ok': False, 'error': error}
    try:
        t = time.time()
        _ensure_engine(model_path)
        return {'ok': True, 'backend': _LAST_BACKEND,
                'seconds': round(time.time() - t, 2)}
    except Exception as exc:
        return {'ok': False, 'error': str(exc)[:300]}


def backend_devices():
    """返回 transcribe.cpp 可见的 GPU/CPU 设备，供显存预检使用。"""
    try:
        _mount_pack()
        import transcribe_cpp
        return list(transcribe_cpp.backends())
    except Exception:
        return []


def status() -> dict:
    model_path, error = resolve_model()
    info = binding_info()
    return {
        'available': info.get('available', False),
        'binding': info,
        'pack': str(pack_dir()),
        'model': str(model_path) if model_path else '',
        'loaded': _MODEL is not None,
        'backend': _LAST_BACKEND,
        'preference': backend_preference(),
        'idle_unload_min': round(idle_seconds() / 60.0, 1),
        'error': error or info.get('error', ''),
        'last_error': _LAST_ERROR,
    }


atexit.register(unload)
