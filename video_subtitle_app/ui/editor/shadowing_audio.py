#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
影子跟读的音频支持：

- 参考原声：复用“导出片段”的 FFmpeg 裁剪方式（-ss / -i / -t），输出 PCM WAV，
  不经过 MP3，避免编码器延迟；只用于影子跟读，不进入用户的片段导出目录。
- 录音：sounddevice（PortAudio）采集默认麦克风，写成 16-bit 单声道 WAV。
- 波形：用标准库 wave 读取 WAV，numpy 压成固定数量的 min/max 包络。

本模块不依赖 Tk，可在后台/测试中直接导入。sounddevice 只在开始录音时导入，
避免未配置麦克风时影响程序启动。
"""
from __future__ import annotations

import os
import subprocess
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

from ui.editor import editor_log as elog
from ui.editor.clip_export import CREATE_NO_WINDOW, find_tool

RESAMPLE_HZ = 48000
WAVE_BINS = 1600
PLAYBACK_TAIL_PAD_SECONDS = 1.0


class ShadowingAudioError(RuntimeError):
    """给用户看的音频错误。"""


def _ms(seconds) -> int:
    return int(round(float(seconds) * 1000.0))


def build_reference_wav_command(ffmpeg: str, source: str, start, end, output: str):
    """构造与“导出片段”同一套裁剪参数，但输出无编码延迟的 PCM WAV。

    导出片段的音频切割是：
        ffmpeg -ss START -i SOURCE -t DURATION ...
    跟读导出另有一步把片段重新提取为 PCM WAV（-vn -acodec pcm_s16le -ar 48000），
    这里把两步合并为一次解码，参数仍使用 -ss / -i / -t。
    """
    start_ms = _ms(start)
    end_ms = _ms(end)
    if end_ms <= start_ms:
        raise ShadowingAudioError('当前字幕时间范围无效，无法提取原声。')
    if not source or not os.path.isfile(source):
        raise ShadowingAudioError('找不到视频/音频文件，无法提取原声。')
    duration_ms = end_ms - start_ms
    cmd = [
        str(ffmpeg or 'ffmpeg'),
        '-y',
        '-nostdin',
        '-hide_banner',
        '-loglevel', 'error',
        '-ss', f'{start_ms / 1000.0:.3f}',
        '-i', str(source),
        '-t', f'{duration_ms / 1000.0:.3f}',
        '-vn',
        '-acodec', 'pcm_s16le',
        '-ar', str(RESAMPLE_HZ),
        str(output),
    ]
    return cmd


def extract_reference_wav(source: str, start, end, output: str) -> Path:
    """按导出片段的精确裁剪方式提取参考 WAV；返回输出路径。"""
    ffmpeg = find_tool('ffmpeg')
    if not ffmpeg:
        raise ShadowingAudioError('未找到 FFmpeg，无法提取当前句原声。')
    out = Path(output)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ShadowingAudioError(f'无法创建临时目录：{exc}')
    cmd = build_reference_wav_command(ffmpeg, source, start, end, str(out))
    try:
        result = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=120,
            creationflags=CREATE_NO_WINDOW if os.name == 'nt' else 0,
        )
    except subprocess.TimeoutExpired:
        _unlink_quiet(out)
        raise ShadowingAudioError('提取原声超时，请检查视频文件或 FFmpeg。')
    except FileNotFoundError:
        _unlink_quiet(out)
        raise ShadowingAudioError('未找到 FFmpeg，无法提取当前句原声。')
    except OSError as exc:
        _unlink_quiet(out)
        raise ShadowingAudioError(f'无法运行 FFmpeg：{exc}')
    if result.returncode != 0 or not out.is_file() or out.stat().st_size <= 44:
        _unlink_quiet(out)
        tail = (result.stderr or '').strip().splitlines()
        detail = '；'.join(tail[-2:]) if tail else f'FFmpeg 返回码 {result.returncode}'
        elog.log(f'[影子跟读] 提取原声失败: {detail}')
        raise ShadowingAudioError(f'提取当前句原声失败：{detail}')
    return out


def append_wav_silence(path: str, seconds: float = PLAYBACK_TAIL_PAD_SECONDS) -> float:
    """在参考 WAV 末尾追加静音，仅供回放使用。

    mpv 读短 WAV 时会在音频缓冲尚未放完前就报告 time-pos=None；如果立刻停止，
    会吞掉结尾一小段。追加一小段静音让位置时钟能走到真正的句尾，播放器仍在
    A-B 末尾停止。
    """
    out = Path(path)
    try:
        seconds = max(0.0, float(seconds))
    except (TypeError, ValueError):
        seconds = 0.0
    if seconds <= 0:
        return 0.0
    try:
        with wave.open(str(out), 'rb') as w:
            if w.getcomptype() != 'NONE':
                raise ShadowingAudioError('参考音频不是 PCM WAV，无法追加尾垫。')
            channels = int(w.getnchannels())
            width = int(w.getsampwidth())
            rate = int(w.getframerate())
            frames = w.readframes(w.getnframes())
        pad_frames = int(round(rate * seconds))
        pad = b'\x00' * (pad_frames * channels * width)
        with wave.open(str(out), 'wb') as w:
            w.setnchannels(channels)
            w.setsampwidth(width)
            w.setframerate(rate)
            w.writeframes(frames)
            w.writeframes(pad)
        return pad_frames / float(rate) if rate else 0.0
    except ShadowingAudioError:
        raise
    except (OSError, wave.Error, ValueError) as exc:
        raise ShadowingAudioError(f'无法追加参考音频尾垫：{exc}')


def _unlink_quiet(path: Path):
    try:
        path.unlink()
    except OSError:
        pass


def _leading_zero_frame_count(raw: bytes, channels: int, sample_width: int) -> int:
    """按 16-bit PCM 结果数开头全零帧；全零文件不裁剪。"""
    channels = int(channels)
    sample_width = int(sample_width)
    if not raw or sample_width != 2 or channels <= 0:
        return 0
    samples = np.frombuffer(raw, dtype='<i2')
    frames = samples.size // channels
    if frames <= 0:
        return 0
    values = samples[:frames * channels].reshape(frames, channels)
    active = np.flatnonzero(np.any(values != 0, axis=1))
    if active.size == 0:
        return 0
    return int(active[0])


def copy_wav_with_silence(src_path: str, dst_path: str,
                          seconds: float = PLAYBACK_TAIL_PAD_SECONDS,
                          trim_leading_zeros: bool = False) -> float:
    """复制 WAV 并追加静音，用于录音回放，不修改源文件。"""
    src = Path(src_path)
    dst = Path(dst_path)
    try:
        seconds = max(0.0, float(seconds))
    except (TypeError, ValueError):
        seconds = 0.0
    try:
        with wave.open(str(src), 'rb') as w:
            if w.getcomptype() != 'NONE':
                raise ShadowingAudioError('录音不是 PCM WAV，无法创建回放尾垫。')
            channels = int(w.getnchannels())
            width = int(w.getsampwidth())
            rate = int(w.getframerate())
            frames = w.readframes(w.getnframes())
        if trim_leading_zeros:
            skip = _leading_zero_frame_count(frames, channels, width)
            if skip:
                frames = frames[skip * channels * width:]
        pad_frames = int(round(rate * seconds))
        pad = b'\x00' * (pad_frames * channels * width)
        dst.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(dst), 'wb') as w:
            w.setnchannels(channels)
            w.setsampwidth(width)
            w.setframerate(rate)
            w.writeframes(frames)
            w.writeframes(pad)
        return pad_frames / float(rate) if rate else 0.0
    except ShadowingAudioError:
        _unlink_quiet(dst)
        raise
    except (OSError, wave.Error, ValueError) as exc:
        _unlink_quiet(dst)
        raise ShadowingAudioError(f'无法创建带尾垫的回放文件：{exc}')


@dataclass
class WavPeaks:
    mins: np.ndarray
    maxs: np.ndarray
    duration: float
    sample_rate: int
    channels: int
    path: str = ''


def read_wav_peaks(path: str, bins: int = WAVE_BINS,
                   trim_leading_zeros: bool = False) -> WavPeaks:
    """读取 16-bit PCM WAV，返回归一化后的 min/max 包络（供 Canvas 绘制）。"""
    p = Path(path)
    try:
        with wave.open(str(p), 'rb') as w:
            channels = int(w.getnchannels())
            sample_width = int(w.getsampwidth())
            rate = int(w.getframerate())
            frames = int(w.getnframes())
            raw = w.readframes(frames)
    except (OSError, wave.Error) as exc:
        raise ShadowingAudioError(f'无法读取 WAV 音频：{exc}')
    if sample_width != 2:
        raise ShadowingAudioError('只支持 16-bit PCM WAV 波形。')
    if frames <= 0 or not raw:
        return WavPeaks(np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32),
                        0.0, max(0, rate), max(1, channels), str(p))
    if trim_leading_zeros:
        skip = _leading_zero_frame_count(raw, channels, sample_width)
        if skip:
            raw = raw[skip * channels * sample_width:]
            frames -= skip
    data = np.frombuffer(raw, dtype='<i2')
    if channels > 1:
        usable = (data.size // channels) * channels
        data = data[:usable].reshape(-1, channels).astype(np.float32).mean(axis=1)
    else:
        data = data.astype(np.float32)
    data = data / 32768.0
    n = int(data.size)
    count = max(1, min(int(bins), n))
    edges = np.linspace(0, n, count + 1).astype(np.int64)
    mins = np.empty(count, dtype=np.float32)
    maxs = np.empty(count, dtype=np.float32)
    for i in range(count):
        seg = data[int(edges[i]):int(edges[i + 1])]
        if seg.size:
            mins[i] = float(seg.min())
            maxs[i] = float(seg.max())
        else:
            mins[i] = 0.0
            maxs[i] = 0.0
    peak = max(float(np.abs(mins).max(initial=0.0)),
               float(np.abs(maxs).max(initial=0.0)))
    if peak > 1e-6:
        mins = (mins / peak).astype(np.float32)
        maxs = (maxs / peak).astype(np.float32)
    else:
        mins[:] = 0.0
        maxs[:] = 0.0
    return WavPeaks(mins, maxs, frames / float(rate) if rate else 0.0,
                    rate, channels, str(p))


@dataclass
class RecordingResult:
    path: str
    duration: float
    sample_rate: int
    channels: int = 1


def leading_zero_seconds(samples, sample_rate: int) -> float:
    """返回按 16-bit PCM 量化后开头连续零采样的时长；用于诊断设备空档。"""
    data = np.asarray(samples, dtype=np.float32).reshape(-1)
    if data.size <= 0 or sample_rate <= 0:
        return 0.0
    pcm = (np.clip(data, -1.0, 1.0) * 32767.0).astype('<i2')
    nonzero = np.flatnonzero(pcm != 0)
    frames = int(nonzero[0]) if nonzero.size else int(data.size)
    return frames / float(sample_rate)


def write_wav(path: str, samples, sample_rate: int = 48000) -> float:
    """把 float32 单声道采样写成 16-bit PCM WAV；返回时长。"""
    data = np.asarray(samples, dtype=np.float32).reshape(-1)
    if data.size <= 0:
        raise ShadowingAudioError('没有录到声音。')
    data = np.clip(data, -1.0, 1.0)
    pcm = (data * 32767.0).astype('<i2')
    out = Path(path)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(sample_rate))
            w.writeframes(pcm.tobytes())
    except (OSError, wave.Error) as exc:
        raise ShadowingAudioError(f'无法写入录音文件：{exc}')
    return data.size / float(sample_rate) if sample_rate else 0.0


class ShadowingRecorder:
    """默认麦克风录音器；回调线程只把采样放进内存，不接触 Tk。"""

    def __init__(self):
        self._stream = None
        self._chunks = []
        self._lock = threading.Lock()
        self._active = False
        self._sample_rate = RESAMPLE_HZ
        self._channels = 1
        self._started_at = 0.0
        self._first_callback_at = 0.0
        self._last_lead_zero_seconds = 0.0
        self._error = ''

    @property
    def active(self) -> bool:
        return bool(self._active)

    @property
    def sample_rate(self) -> int:
        return int(self._sample_rate)

    @property
    def first_callback_at(self) -> float:
        return float(self._first_callback_at or 0.0)

    @property
    def last_lead_zero_seconds(self) -> float:
        return float(self._last_lead_zero_seconds or 0.0)

    @property
    def error(self) -> str:
        return str(self._error or '')

    def elapsed(self) -> float:
        if not self._active or not self._started_at:
            return 0.0
        return max(0.0, time.monotonic() - self._started_at)

    @staticmethod
    def _input_candidates(sd):
        """优先 WASAPI 默认输入，失败时回退系统默认输入。"""
        candidates = []
        default_info = None
        try:
            default_info = sd.query_devices(kind='input')
        except Exception:
            default_info = None
        try:
            hostapis = list(sd.query_hostapis())
        except Exception:
            hostapis = []
        for api in hostapis:
            try:
                name = str(api.get('name') or '')
                if 'wasapi' not in name.lower():
                    continue
                dev = int(api.get('default_input_device'))
                if dev < 0:
                    continue
                info = sd.query_devices(dev)
                if int(info.get('max_input_channels') or 0) <= 0:
                    continue
                candidates.append((dev, info, name, False))
                break
            except Exception:
                continue
        if default_info is not None:
            candidates.append((None, default_info, 'default', True))
        return candidates

    def start(self):
        started = time.monotonic()
        self.cancel()
        self._error = ''
        self._first_callback_at = 0.0
        self._last_lead_zero_seconds = 0.0
        try:
            import sounddevice as sd
        except Exception as exc:
            raise ShadowingAudioError(f'录音组件未安装或无法加载：{exc}')
        query_started = time.monotonic()
        try:
            candidates = self._input_candidates(sd)
        except Exception as exc:
            raise ShadowingAudioError(f'未找到可用麦克风：{exc}')
        query_ms = (time.monotonic() - query_started) * 1000.0
        if not candidates:
            raise ShadowingAudioError('未找到可用麦克风：没有输入设备')
        opened = None
        last_exc = None
        attempts = 0
        for device, info, host_name, fallback in candidates:
            try:
                rate = int(round(float(info.get('default_samplerate') or RESAMPLE_HZ)))
                if rate <= 0:
                    rate = RESAMPLE_HZ
            except (TypeError, ValueError):
                rate = RESAMPLE_HZ
            candidate_exc = None
            for channels in (1, 2):
                attempts += 1
                stream = None
                open_started = time.monotonic()
                try:
                    stream = sd.InputStream(
                        device=device,
                        samplerate=rate,
                        channels=channels,
                        dtype='float32',
                        callback=self._on_audio,
                    )
                    open_ms = (time.monotonic() - open_started) * 1000.0
                    try:
                        latency = float(stream.latency)
                    except Exception:
                        latency = -1.0
                    # 回调线程可能在 start() 内立即执行，必须先准备状态。
                    self._stream = stream
                    self._channels = channels
                    self._sample_rate = rate
                    self._chunks = []
                    self._started_at = time.monotonic()
                    self._first_callback_at = 0.0
                    self._active = True
                    start_started = time.monotonic()
                    stream.start()
                    start_ms = (time.monotonic() - start_started) * 1000.0
                    elog.log(
                        f'[REC][DEVICE] query_ms={query_ms:.1f} '
                        f'open_ms={open_ms:.1f} start_ms={start_ms:.1f} '
                        f'total_ms={(time.monotonic() - started) * 1000.0:.1f} '
                        f'rate={rate} channels={channels} '
                        f'latency={latency:.3f} attempts={attempts} '
                        f'hostapi={host_name!r} device={device!r} '
                        f'device_name={str(info.get("name") or "")!r} '
                        f'fallback={int(fallback)}')
                    opened = (stream, channels)
                    break
                except Exception as exc:
                    candidate_exc = exc
                    self._active = False
                    self._stream = None
                    self._chunks = []
                    self._started_at = 0.0
                    self._first_callback_at = 0.0
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
            if opened is not None:
                break
            last_exc = candidate_exc
            elog.log(f'[REC][DEVICE_FAIL] hostapi={host_name!r} '
                     f'device={device!r} device_name={str(info.get("name") or "")!r} '
                     f'err={candidate_exc!r}')
        if opened is None:
            raise ShadowingAudioError(f'无法打开麦克风：{last_exc}')

    def _on_audio(self, indata, frames, _time_info, _status):
        try:
            with self._lock:
                if self._active:
                    if not self._first_callback_at:
                        self._first_callback_at = time.monotonic()
                    self._chunks.append(np.array(indata, dtype=np.float32, copy=True))
        except Exception:
            pass

    def stop(self, output_path: str) -> RecordingResult:
        with self._lock:
            self._active = False
            stream = self._stream
            chunks = list(self._chunks)
            self._stream = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        if not chunks:
            raise ShadowingAudioError('没有录到声音，请检查麦克风权限或设备。')
        data = np.concatenate(chunks, axis=0)
        if data.ndim > 1 and data.shape[1] > 1:
            data = data.mean(axis=1)
        data = data.reshape(-1)
        lead_zero = leading_zero_seconds(data, self._sample_rate)
        duration = write_wav(output_path, data, self._sample_rate)
        self._started_at = 0.0
        self._first_callback_at = 0.0
        self._last_lead_zero_seconds = lead_zero
        return RecordingResult(str(output_path), duration, self._sample_rate, 1)

    def cancel(self):
        with self._lock:
            self._active = False
            stream = self._stream
            self._stream = None
            self._chunks = []
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        self._started_at = 0.0
        self._first_callback_at = 0.0
        self._last_lead_zero_seconds = 0.0

    def close(self):
        self.cancel()
