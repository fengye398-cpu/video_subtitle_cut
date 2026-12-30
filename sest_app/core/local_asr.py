# -*- coding: utf-8 -*-
"""本地 whisper.cpp ASR 服务管理。

分发包只带 whisper.cpp CPU 运行库，不附带模型。
模型由用户放入 tools/LocalASR/models 后在设置里选择。
"""
from __future__ import annotations

import atexit
import ctypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from config.settings import app_config

DEFAULT_PORT = 8086
DEFAULT_BASE = f'http://127.0.0.1:{DEFAULT_PORT}/v1'
START_TIMEOUT = 180.0

_lock = threading.RLock()
_process = None
_process_port = 0
_process_model = ''
_process_backend = ''
_log_handle = None
_last_error = ''
_reused_external = False
_job_handle = None


def app_root() -> Path:
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def runtime_dir() -> Path:
    return app_root() / 'tools' / 'LocalASR'


def models_dir() -> Path:
    return runtime_dir() / 'models'


def cpu_dir() -> Path:
    return runtime_dir() / 'cpu'


def server_exe() -> Path:
    exe = cpu_dir() / 'whisper-server.exe'
    if exe.is_file():
        return exe
    # 兼容旧版把 CPU 运行库直接放在 LocalASR 根目录的安装。
    legacy = runtime_dir() / 'whisper-server.exe'
    return legacy if legacy.is_file() else exe


def cuda_dir() -> Path:
    return runtime_dir() / 'cuda'


def cuda_server_exe() -> Path:
    return cuda_dir() / 'whisper-server.exe'


def backend_preference() -> str:
    raw = str(app_config.get('asr.local.backend', 'auto') or 'auto').strip().lower()
    return raw if raw in ('auto', 'cpu', 'cuda') else 'auto'


def cuda_available() -> tuple[bool, str]:
    exe = cuda_server_exe()
    if not exe.is_file():
        return False, '未安装 CUDA 运行库'
    if os.name != 'nt':
        return False, '仅 Windows 支持 CUDA 运行库'
    try:
        ctypes.WinDLL('nvcuda.dll')
    except Exception:
        return False, '未检测到 NVIDIA 驱动'
    return True, ''


def _backend_attempts() -> list[str]:
    pref = backend_preference()
    if pref == 'cpu':
        return ['cpu']
    ok, _msg = cuda_available()
    if pref == 'cuda':
        return ['cuda']
    return ['cuda', 'cpu'] if ok else ['cpu']


def _log_path() -> Path:
    try:
        base = Path.home() / '.video_subtitle_app' / 'logs'
        base.mkdir(parents=True, exist_ok=True)
        return base / 'local_asr.log'
    except OSError:
        return Path(os.environ.get('TEMP', '.')) / 'local_asr.log'


def _config_port() -> int:
    try:
        raw = str(app_config.get('asr.base_url', '') or '')
        port = urlparse(raw).port if raw else None
        if port:
            return int(port)
    except Exception:
        pass
    try:
        return int(app_config.get('asr.local.port', DEFAULT_PORT) or DEFAULT_PORT)
    except (TypeError, ValueError):
        return DEFAULT_PORT


def _health(port: int, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(
                f'http://127.0.0.1:{int(port)}/health', timeout=timeout) as resp:
            if int(resp.status) != 200:
                return False
            data = json.loads(resp.read().decode('utf-8', 'replace'))
            return str(data.get('status', '')).lower() == 'ok'
    except Exception:
        return False


def _port_open(port: int) -> bool:
    try:
        with socket.socket() as sock:
            sock.settimeout(0.25)
            return sock.connect_ex(('127.0.0.1', int(port))) == 0
    except OSError:
        return False


def _short_path(path: Path) -> str:
    text = str(path)
    if os.name != 'nt' or not any(ord(ch) > 127 for ch in text):
        return text
    try:
        buf = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetShortPathNameW(text, buf, len(buf)):
            short = buf.value
            if short and not any(ord(ch) > 127 for ch in short):
                return short
    except Exception:
        pass
    return text


def _resolve_model():
    raw = str(app_config.get('asr.local.model', '') or '').strip()
    if not raw:
        return None, ('尚未指定本地模型。请点击 设置 → AI → 语音识别 → 本地模型，'
                      '选择 whisper.cpp 的 ggml-*.bin 文件。')
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = models_dir() / path
    if path.is_file():
        return path, ''
    return None, f'本地模型文件不存在：{path}'

def _tail(count: int = 20) -> str:
    try:
        lines = _log_path().read_text(encoding='utf-8', errors='replace').splitlines()
        return '\n'.join(lines[-count:])
    except OSError:
        return ''


def _attach_job(proc) -> None:
    """把子进程放进 kill-on-close Job，主程序异常退出也不会留下服务。"""
    global _job_handle
    if os.name != 'nt' or proc is None:
        return
    try:
        import ctypes
        from ctypes import wintypes

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [('ReadOperationCount', ctypes.c_ulonglong),
                        ('WriteOperationCount', ctypes.c_ulonglong),
                        ('OtherOperationCount', ctypes.c_ulonglong),
                        ('ReadTransferCount', ctypes.c_ulonglong),
                        ('WriteTransferCount', ctypes.c_ulonglong),
                        ('OtherTransferCount', ctypes.c_ulonglong)]

        class BASIC_LIMIT(ctypes.Structure):
            _fields_ = [('PerProcessUserTimeLimit', ctypes.c_longlong),
                        ('PerJobUserTimeLimit', ctypes.c_longlong),
                        ('LimitFlags', wintypes.DWORD),
                        ('MinimumWorkingSetSize', ctypes.c_size_t),
                        ('MaximumWorkingSetSize', ctypes.c_size_t),
                        ('ActiveProcessLimit', wintypes.DWORD),
                        ('Affinity', ctypes.c_size_t),
                        ('PriorityClass', wintypes.DWORD),
                        ('SchedulingClass', wintypes.DWORD)]

        class EXTENDED_LIMIT(ctypes.Structure):
            _fields_ = [('BasicLimitInformation', BASIC_LIMIT),
                        ('IoInfo', IO_COUNTERS),
                        ('ProcessMemoryLimit', ctypes.c_size_t),
                        ('JobMemoryLimit', ctypes.c_size_t),
                        ('PeakProcessMemoryUsed', ctypes.c_size_t),
                        ('PeakJobMemoryUsed', ctypes.c_size_t)]

        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return
        info = EXTENDED_LIMIT()
        info.BasicLimitInformation.LimitFlags = 0x00002000  # KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
                job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            kernel32.CloseHandle(job)
            return
        if not kernel32.AssignProcessToJobObject(
                job, wintypes.HANDLE(int(proc._handle))):
            kernel32.CloseHandle(job)
            return
        _job_handle = job
    except Exception:
        pass


def _wait_ready(port: int, proc=None, timeout: float = START_TIMEOUT) -> bool:
    deadline = time.time() + float(timeout)
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            return False
        if _health(port, timeout=0.6):
            return True
        time.sleep(0.4)
    return False


def _start_backend(backend: str, port: int, model: Path) -> tuple[bool, str]:
    """启动指定后端；失败时清理并返回错误。"""
    global _process, _process_port, _process_model, _process_backend
    global _log_handle, _last_error, _reused_external

    exe = cuda_server_exe() if backend == 'cuda' else server_exe()
    if not exe.is_file():
        return False, f'缺少 {backend.upper()} 运行库：{exe}'
    try:
        _log_handle = open(_log_path(), 'a', encoding='utf-8', errors='replace')
        _log_handle.write(
            f'\n===== {time.strftime("%Y-%m-%d %H:%M:%S")} '
            f'start backend={backend} {model} port={port} =====\n')
        _log_handle.flush()
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        model_arg = model.name
        run_cwd = model.parent
        if any(ord(ch) > 127 for ch in model_arg):
            model_arg = _short_path(model)
            run_cwd = runtime_dir()
        cmd = [str(exe), '-m', model_arg, '--host', '127.0.0.1',
               '--port', str(port), '--inference-path', '/v1/audio/transcriptions']
        if backend == 'cpu':
            threads = max(2, min(12, os.cpu_count() or 4))
            cmd += ['-t', str(threads), '--no-flash-attn']
        # CUDA 不加 --no-flash-attn；该参数会让 GPU 推理极慢。
        _process = subprocess.Popen(
            cmd, cwd=str(run_cwd), stdout=_log_handle,
            stderr=subprocess.STDOUT, creationflags=flags)
        _process_port = port
        _process_model = str(model)
        _process_backend = backend
        _attach_job(_process)
        _last_error = ''
        _reused_external = False
        if not _wait_ready(port, _process):
            code = _process.poll()
            tail = _tail(12)
            error = (f'{backend.upper()} 启动失败（退出码 {code}）。\n{tail}').strip()
            stop_running()
            return False, error
        return True, ''
    except Exception as exc:
        stop_running()
        return False, f'{backend.upper()} 启动失败：{exc}'


def ensure_running() -> dict:
    """确保本地服务已启动；自动优先 CUDA，失败回退 CPU。"""
    global _process, _process_port, _process_model, _process_backend
    global _log_handle, _last_error, _reused_external
    with _lock:
        port = _config_port()
        configured_model = str(app_config.get('asr.local.model', '') or '').strip()
        desired, _model_error = _resolve_model()
        pref = backend_preference()
        if _process is not None and _process.poll() is None:
            same_model = True
            if desired is not None and _process_model:
                try:
                    same_model = (Path(_process_model).resolve() == desired.resolve())
                except OSError:
                    same_model = str(_process_model) == str(desired)
            same_backend = (pref == 'auto' or not pref or _process_backend == pref)
            if not same_model or not same_backend:
                stop_running()
            elif _health(port):
                return {'ok': True, 'port': port, 'model': _process_model,
                        'backend': _process_backend or 'cpu',
                        'reused': False, 'path': str(runtime_dir())}
            else:
                stop_running()
        if _health(port):
            _reused_external = True
            _process_port = port
            _process_backend = 'external'
            _last_error = ''
            return {'ok': True, 'port': port, 'model': configured_model,
                    'backend': 'external', 'reused': True,
                    'path': str(runtime_dir())}
        if _port_open(port):
            _last_error = f'本地端口 {port} 已被其它程序占用，请关闭占用程序或修改 Base URL 端口。'
            return {'ok': False, 'error': _last_error, 'port': port}
        model, error = _resolve_model()
        if not model:
            _last_error = error
            return {'ok': False, 'error': error, 'port': port}
        attempts = _backend_attempts()
        errors = []
        for backend in attempts:
            ok, error = _start_backend(backend, port, model)
            if ok:
                app_config.set('asr.local.port', port)
                app_config.set('asr.local.model', str(model))
                try:
                    app_config.save_config()
                except Exception:
                    pass
                return {'ok': True, 'port': port, 'model': str(model),
                        'backend': backend, 'reused': False,
                        'path': str(runtime_dir())}
            errors.append(error)
            _last_error = error
            if pref != 'auto':
                break
        _last_error = '\n'.join(errors) or '本地 ASR 启动失败'
        return {'ok': False, 'error': _last_error, 'port': port}


def stop_running() -> None:
    """只停止本程序启动的服务；外部已在运行的服务不动。"""
    global _process, _process_port, _process_model, _process_backend, _log_handle, _reused_external
    with _lock:
        proc = _process
        _process = None
        _process_port = 0
        _process_model = ''
        _process_backend = ''
        _reused_external = False
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if _log_handle is not None:
            try:
                _log_handle.close()
            except Exception:
                pass
            _log_handle = None
        global _job_handle
        if _job_handle is not None:
            try:
                ctypes.windll.kernel32.CloseHandle(_job_handle)
            except Exception:
                pass
            _job_handle = None


def status() -> dict:
    with _lock:
        running = bool((_process is not None and _process.poll() is None)
                       or _health(_process_port or _config_port()))
        return {'running': running,
                'port': _process_port or _config_port(),
                'model': _process_model or str(app_config.get('asr.local.model', '') or ''),
                'backend': _process_backend or 'cpu',
                'reused': _reused_external,
                'error': _last_error,
                'dir': str(runtime_dir()),
                'models_dir': str(models_dir())}


atexit.register(stop_running)
