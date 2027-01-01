#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
整条音频包络（字幕编辑器时间轴用）

- 后台用 ffmpeg 解码（8kHz 单声道 PCM），边读边压缩成每秒 100 个 (min, max) 桶
- 长音频分成若干时间段，同时开多个 ffmpeg 并行解码（E-AC3 等解码器是单线程的，并行能成倍提速），
  各段完成后陆续显示；并行没有明显加速时自动退回串行
- 解码完整的结果缓存在 ~/.video_subtitle_app/wave_cache/，同一个视频再次打开接近瞬间
- 2 小时音频只占约 11MB，不会把原始采样全放进内存
- 后台线程只写结果对象，不碰 Tk 控件；主线程轮询 progress / done
"""

import hashlib
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional

from ui.editor import editor_log as elog

import numpy as np

SAMPLE_RATE = 8000
BUCKETS_PER_SEC = 100
GAIN_PERCENTILE = 99.5          # 默认以第 99.5 百分位的峰值作为满幅：个别爆音不再把整条波形压得很小（设置里可改）
SAMPLES_PER_BUCKET = SAMPLE_RATE // BUCKETS_PER_SEC   # 80
_FALLBACK_DIRS = (r"D:\ffmpeg\bin", r"C:\ffmpeg\bin")
CACHE_DIR = Path.home() / ".video_subtitle_app" / "wave_cache"
CACHE_KEEP = 20                 # 最多保留最近用过的 20 个缓存
CACHE_VERSION = 1
PARALLEL_MIN_SEC = 120.0        # 短于这个时长不并行
PARALLEL_MAX = 8                # 最多并行路数（实际取逻辑核数的一半）
PARALLEL_PAD_SEC = 1.0          # 并行分段重叠秒数：消除 -ss/-t 毫秒取整造成的接缝漏桶
MAX_GAP_BUCKETS = 20            # 收尾时允许插值补齐的最大零星缺口桶数（0.2s），超出仍判失败不写缓存
PROBE_SEC = 4.0                 # 并行开始后观察多久，判断是否真的比串行快
SLOW_RATE = 60.0                # 前 PROBE_SEC 秒里每秒解出的音频秒数低于它，说明并行没有加速，改回串行
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_tool(name: str = 'ffmpeg') -> Optional[str]:
    """先查 PATH，再查常见安装目录；找不到返回 None"""
    p = shutil.which(name)
    if p:
        return p
    for d in _FALLBACK_DIRS:
        cand = os.path.join(d, name + '.exe')
        if os.path.isfile(cand):
            return cand
    return None


def probe_duration(media_path: str) -> float:
    """用 ffprobe 取时长（秒）；取不到返回 0"""
    ffprobe = find_tool('ffprobe')
    if not ffprobe:
        return 0.0
    try:
        r = subprocess.run([ffprobe, '-v', 'error', '-show_entries', 'format=duration', '-of',
                            'default=nw=1:nk=1', media_path], capture_output=True, text=True, timeout=20,
                           creationflags=_NO_WINDOW)
        return max(0.0, float(r.stdout.strip().splitlines()[0]))
    except Exception:
        return 0.0


def _cache_path(media_path: str) -> Optional[Path]:
    """缓存文件路径：由完整路径、文件大小、修改时间一起决定，视频被替换或修改后旧缓存自然失效"""
    try:
        st = os.stat(media_path)
        key = f"{CACHE_VERSION}|{os.path.abspath(media_path)}|{st.st_size}|{int(st.st_mtime)}"
        return CACHE_DIR / (hashlib.sha1(key.encode('utf-8')).hexdigest() + ".npz")
    except OSError:
        return None


def _trim_cache():
    """只保留最近用过的 CACHE_KEEP 个缓存"""
    try:
        files = sorted(CACHE_DIR.glob("*.npz"), key=lambda f: f.stat().st_mtime, reverse=True)
        for f in files[CACHE_KEEP:]:
            try:
                f.unlink()
            except OSError:
                pass
    except OSError:
        pass


class AudioEnvelope:
    """整条音频的 min/max 包络"""

    def __init__(self, media_path: str):
        self.media_path = media_path
        self.mins = np.zeros(0, dtype=np.float32)
        self.maxs = np.zeros(0, dtype=np.float32)
        self.done = False
        self.error = ''
        self.loaded_buckets = 0        # 从开头起连续可用的桶数（进度；也是 duration 的依据）
        self._stop = False
        self._top = 0.0
        self._top_n = -1
        self.gain_percentile = GAIN_PERCENTILE
        self._top_pct = None
        self._procs = []               # 正在运行的 ffmpeg 子进程（并行时有多个）
        self._plock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._ready = np.zeros(0, dtype=bool)     # 并行时：哪些桶已经填好
        self.from_cache = False
        self.mode = ''                 # 'cache' / 'serial' / 'parallel'，供测试和日志看

    @property
    def duration(self) -> float:
        return self.loaded_buckets / BUCKETS_PER_SEC

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop = True
        with self._plock:
            procs = list(self._procs)
        for p in procs:
            try:
                if p.poll() is None:
                    p.kill()
            except Exception:
                pass

    # ---------- 缓存 ----------
    def _load_cache(self) -> bool:
        path = _cache_path(self.media_path)
        if path is None or not path.is_file():
            return False
        try:
            with np.load(path) as z:
                mins = z['mins'].astype(np.float32) / 32767.0
                maxs = z['maxs'].astype(np.float32) / 32767.0
            if len(mins) == 0 or len(mins) != len(maxs):
                return False
            self.mins, self.maxs = mins, maxs
            self._ready = np.ones(len(mins), dtype=bool)
            self.loaded_buckets = len(mins)
            try:
                os.utime(path, None)                       # 标记为最近使用
            except OSError:
                pass
            self.from_cache = True
            self.mode = 'cache'
            return True
        except Exception:
            try:
                path.unlink()                              # 缓存损坏：删掉，重新解码
            except OSError:
                pass
            return False

    def _save_cache(self):
        path = _cache_path(self.media_path)
        if path is None or self.error or self._stop or not self.loaded_buckets:
            return
        tmp = None
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix('.tmp')
            q = lambda a: np.clip(np.rint(a * 32767.0), -32767, 32767).astype(np.int16)
            with open(tmp, 'wb') as f:
                np.savez_compressed(f, mins=q(self.mins), maxs=q(self.maxs))
            os.replace(tmp, path)
            _trim_cache()
        except Exception:
            pass
        finally:
            if tmp is not None and tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    # ---------- 解码 ----------
    def _spawn(self, ffmpeg, start, length):
        cmd = [ffmpeg, '-v', 'error']
        if start > 0:
            cmd += ['-ss', f"{start:.3f}"]
        if length is not None:
            cmd += ['-t', f"{length:.3f}"]
        cmd += ['-i', self.media_path, '-vn', '-ac', '1', '-ar', str(SAMPLE_RATE), '-f', 's16le', '-']
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        elog.log(f"启动 ffmpeg pid={p.pid} 起点={start:.1f}s 长度={length if length is None else round(length, 1)}")
        with self._plock:
            self._procs.append(p)
            if self._stop:                                  # stop() 与启动撞车时，新进程也要杀掉
                try:
                    p.kill()
                except Exception:
                    pass
        return p

    def _decode_into(self, ffmpeg, start, length, first_bucket, counter=None, fill_only=False):
        """解码 [start, start+length) 这一段，写进 mins/maxs 的 first_bucket 起的位置；返回写入的桶数。

        fill_only=True 时（并行重叠段）只填 _ready=False 的空桶，绝不覆盖已解好的桶，
        因此重叠解码不会改变已就绪波形，也不会引入时间偏移。
        """
        p = self._spawn(ffmpeg, start, length)
        written = 0
        carry = b''
        block = SAMPLES_PER_BUCKET * 2 * 2000                # 每次约 20 秒
        unit = SAMPLES_PER_BUCKET * 2
        try:
            while not self._stop:
                data = p.stdout.read(block)
                if not data:
                    break
                data = carry + data
                usable = len(data) // unit * unit
                carry = data[usable:]
                if usable == 0:
                    continue
                arr = np.frombuffer(data[:usable], dtype=np.int16).astype(np.float32) / 32768.0
                arr = arr.reshape(-1, SAMPLES_PER_BUCKET)
                n = len(arr)
                end = min(first_bucket + written + n, len(self.mins))
                n = end - (first_bucket + written)
                if n <= 0:
                    break
                lo = first_bucket + written
                chunk = arr[:n]
                if fill_only:
                    missing = np.flatnonzero(~self._ready[lo:lo + n])
                    if len(missing):
                        positions = missing + lo
                        self.mins[positions] = chunk[missing].min(axis=1)
                        self.maxs[positions] = chunk[missing].max(axis=1)
                        self._ready[positions] = True
                    added = len(missing)
                else:
                    self.mins[lo:lo + n] = chunk.min(axis=1)
                    self.maxs[lo:lo + n] = chunk.max(axis=1)
                    self._ready[lo:lo + n] = True
                    added = n
                written += n
                if counter is not None:
                    counter[0] += added
                self._update_progress()
        finally:
            try:
                if p.poll() is None:
                    p.kill()
                p.stdout.close()
                p.wait(timeout=5)
            except Exception:
                pass
            with self._plock:
                if p in self._procs:
                    self._procs.remove(p)
            elog.log(f"ffmpeg pid={p.pid} 结束 写入桶数={written}")
        return written

    def _update_progress(self):
        """并行解码时总长已知：loaded_buckets 在开始时就设成总桶数，这里只在全部填好后确认一次"""
        r = self._ready
        if r.size and self.mode != 'parallel':
            self.loaded_buckets = len(r) if r.all() else int(np.argmin(r))

    def _run(self):
        elog.log(f"解码开始: {self.media_path}")
        t_begin = time.time()
        try:
            if self._load_cache():
                elog.log(f"命中缓存 桶数={self.loaded_buckets}")
                return
            ffmpeg = find_tool('ffmpeg')
            if not ffmpeg:
                self.error = "找不到 ffmpeg（已查 PATH 与 D:\\ffmpeg\\bin）"
                return
            t_p = time.time()
            dur = probe_duration(self.media_path)
            workers = min(PARALLEL_MAX, max(1, (os.cpu_count() or 2) // 2))
            elog.log(f"ffprobe 时长={dur:.1f}s 用时 {time.time() - t_p:.2f}s 并行路数={workers} ffmpeg={ffmpeg}")
            if dur >= PARALLEL_MIN_SEC and workers >= 2 and not self._stop:
                if self._run_parallel(ffmpeg, dur, workers):
                    elog.log(f"并行解码结束 用时 {time.time() - t_begin:.1f}s")
                    return                                   # 并行成功
                if self._stop:
                    return
                elog.log("并行没有明显加速，退回串行")
                # 并行没有明显加速：清空后改用串行
                self.mins = np.zeros(0, dtype=np.float32)
                self.maxs = np.zeros(0, dtype=np.float32)
                self._ready = np.zeros(0, dtype=bool)
                self.loaded_buckets = 0
            self._run_serial(ffmpeg)
        except Exception as e:
            import traceback
            elog.log(f"解码异常: {e}\n{traceback.format_exc()}")
            self.error = f"解码失败: {e}"
        finally:
            with self._plock:
                procs = list(self._procs)
            for p in procs:
                try:
                    if p.poll() is None:
                        p.kill()
                except Exception:
                    pass
            if not self._stop and not self.error and self.loaded_buckets and not self.from_cache:
                t_c = time.time()
                self._save_cache()
                elog.log(f"写缓存用时 {time.time() - t_c:.2f}s")
            elog.log(f"解码线程结束 总用时 {time.time() - t_begin:.1f}s 停止={self._stop} 错误={self.error!r} 桶数={self.loaded_buckets}")
            self.done = True

    def _run_serial(self, ffmpeg):
        """串行：一个 ffmpeg 从头解到尾，边读边显示（总长度事先不知道，用增长的数组）"""
        self.mode = 'serial'
        mins_chunks, maxs_chunks = [], []
        p = self._spawn(ffmpeg, 0, None)
        carry = b''
        block = SAMPLES_PER_BUCKET * 2 * 2000
        unit = SAMPLES_PER_BUCKET * 2
        try:
            while not self._stop:
                data = p.stdout.read(block)
                if not data:
                    break
                data = carry + data
                usable = len(data) // unit * unit
                carry = data[usable:]
                if usable == 0:
                    continue
                arr = np.frombuffer(data[:usable], dtype=np.int16).astype(np.float32) / 32768.0
                arr = arr.reshape(-1, SAMPLES_PER_BUCKET)
                mins_chunks.append(arr.min(axis=1))
                maxs_chunks.append(arr.max(axis=1))
                mins = np.concatenate(mins_chunks)
                maxs = np.concatenate(maxs_chunks)
                mins_chunks, maxs_chunks = [mins], [maxs]
                self._ready = np.ones(len(mins), dtype=bool)
                self.mins, self.maxs = mins, maxs
                self.loaded_buckets = len(mins)
        finally:
            try:
                if p.poll() is None:
                    p.kill()
                p.stdout.close()
                p.wait(timeout=5)
            except Exception:
                pass
            with self._plock:
                if p in self._procs:
                    self._procs.remove(p)
        if self._stop:
            return
        if not self.loaded_buckets:
            self.error = "没有读到音频（文件无音轨或解码失败）"

    def _run_parallel(self, ffmpeg, dur, workers) -> bool:
        """并行：按时间平均切成 workers 段，同时解码。返回 True 表示成功完成；
        返回 False 表示并行没有明显加速（调用方清空后改用串行）"""
        total = int(dur * BUCKETS_PER_SEC)
        self.mins = np.zeros(total, dtype=np.float32)
        self.maxs = np.zeros(total, dtype=np.float32)
        self._ready = np.zeros(total, dtype=bool)
        self.mode = 'parallel'
        self.loaded_buckets = total          # 总长已知，时间轴一开始就是完整长度
        seg_len = dur / workers
        pad_buckets = int(round(PARALLEL_PAD_SEC * BUCKETS_PER_SEC))
        counter = [0]
        errors = []
        t0 = time.time()

        def work(i):
            try:
                start_bucket = int(round(i * seg_len * BUCKETS_PER_SEC))
                end_bucket = total if i == workers - 1 else int(round((i + 1) * seg_len * BUCKETS_PER_SEC))
                # 相邻段向前重叠 PARALLEL_PAD_SEC 秒；-ss 与桶号都对齐 10ms 整数倍，
                # 消除 -ss/-t 毫秒取整造成的接缝漏桶；fill_only 保证只补空桶、不覆盖已解波形
                pad = 0 if i == 0 else min(pad_buckets, start_bucket)
                decode_first = start_bucket - pad
                start = decode_first / BUCKETS_PER_SEC
                length = None if i == workers - 1 else (end_bucket - decode_first) / BUCKETS_PER_SEC
                self._decode_into(ffmpeg, start, length, decode_first, counter, fill_only=True)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=work, args=(i,), daemon=True) for i in range(workers)]
        for t in threads:
            t.start()
        # 观察前 PROBE_SEC 秒：并行的产出速度应明显高于单路（单路约实时的 150 倍以上才算“没必要并行”）
        probe_end = t0 + PROBE_SEC
        decided = False
        while any(t.is_alive() for t in threads) and not self._stop:
            time.sleep(0.1)
            if not decided and time.time() >= probe_end:
                decided = True
                rate = counter[0] / BUCKETS_PER_SEC / max(0.001, time.time() - t0)   # 每秒解出多少秒音频
                elog.log(f"并行速度评估: 每秒解出 {rate:.0f} 秒音频（阈值 {SLOW_RATE:.0f}）")
                if rate < SLOW_RATE:
                    self.stop_workers_only()
                    for t in threads:
                        t.join(timeout=5)
                    return False
        for t in threads:
            t.join()
        if self._stop:
            return True
        if errors:
            raise errors[0]
        return self._finish_parallel()

    def _finish_parallel(self):
        """收尾：时长是 ffprobe 的估计值，实际写入的桶数以 ready 为准，多余的尾部裁掉；
        仅 ≤MAX_GAP_BUCKETS 的零星接缝缺口插值补齐，大缺口仍判失败不写缓存。"""
        if not self._ready.any():
            self.error = "没有读到音频（文件无音轨或解码失败）"
            self.loaded_buckets = 0
            return True
        last = int(np.flatnonzero(self._ready).max()) + 1
        missing = np.flatnonzero(~self._ready[:last])
        if len(missing):
            if len(missing) > MAX_GAP_BUCKETS:
                self.error = "部分音频解码失败"              # 缺口过大（某一段提前失败），不插值、不写缓存
            else:
                known = np.flatnonzero(self._ready[:last])
                if len(known):
                    self.mins[missing] = np.interp(missing, known, self.mins[known])
                    self.maxs[missing] = np.interp(missing, known, self.maxs[known])
                    self._ready[missing] = True
                elog.log(f"并行接缝补齐 缺口桶数={len(missing)} 阈值={MAX_GAP_BUCKETS}")
        self.mins, self.maxs, self._ready = self.mins[:last], self.maxs[:last], self._ready[:last]
        self.loaded_buckets = last
        return True

    def stop_workers_only(self):
        """只结束当前所有 ffmpeg 子进程，不置 _stop（用于并行退回串行）"""
        with self._plock:
            procs = list(self._procs)
        for p in procs:
            try:
                if p.poll() is None:
                    p.kill()
            except Exception:
                pass

    def peaks(self, t0: float, t1: float, width: int):
        """返回 width 列的 (min, max) 数组，已按整体最大值归一化。范围外为 0"""
        out = np.zeros((width, 2), dtype=np.float32)
        mins, maxs = self.mins, self.maxs
        n = min(len(mins), len(maxs))
        ready = self._ready
        ready = ready.copy() if len(ready) == n else None     # 快照：之后所有判断都用这份，不受解码线程并发修改影响
        if n == 0 or width <= 0 or t1 <= t0:
            return out
        edges = np.round((t0 + np.arange(width + 1) / width * (t1 - t0)) * BUCKETS_PER_SEC).astype(np.int64)
        lo = np.clip(edges[:-1], 0, n)
        hi = np.clip(np.maximum(edges[1:], edges[:-1] + 1), 0, n)
        valid = hi > lo
        if not valid.any():
            return out
        # 可见范围内每像素列只覆盖少量桶，逐列取极值（列数 = 画布宽度，开销很小）
        for i in np.nonzero(valid)[0]:
            a, b = int(lo[i]), int(hi[i])
            if ready is not None and not ready[a:b].any():
                continue                                   # 这一段还没解码出来：先空着
            out[i, 0] = mins[a:b].min()
            out[i, 1] = maxs[a:b].max()
        nready = int(ready.sum()) if ready is not None else n
        if self._top_n != nready or self._top_pct != self.gain_percentile:
            if ready is not None:
                idx = np.flatnonzero(ready)
                peak = np.concatenate((np.abs(mins[idx]), np.abs(maxs[idx])))
            else:
                peak = np.concatenate((np.abs(mins[:n]), np.abs(maxs[:n])))
            if peak.size:
                self._top = float(np.percentile(peak, self.gain_percentile))
            self._top_n = nready
            self._top_pct = self.gain_percentile
        if self._top > 0:
            out /= self._top
            np.clip(out, -1.0, 1.0, out=out)          # 超出满幅的峰值在画布边缘截断
        return out
