#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
跟读练习模式导出

以 ffmpeg_cut_complete.lua 为配置格式标准，以 core/complete_exporter.py 为后端：
- 主程序只负责生成与 Lua 脚本一致的配置 JSON，并以子进程运行后端
- 读取后端输出作为进度日志；取消时终止子进程并清理本次生成的全部文件
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from database.models import SubtitleSegment
from database.manager import db_manager

MIN_DURATION_MS = 200  # 与 Lua 脚本一致：时长 <= 200ms 的片段视为过短，直接过滤


@dataclass
class ShadowingParams:
    repeat_count: int = 3
    pause_between_repeats: bool = True
    pause_mode: str = "multiplier"       # multiplier / fixed
    pause_multiplier: float = 1.5
    pause_seconds: float = 2.5
    show_pause_subtitles: bool = True
    crf: int = 24
    preset: str = "veryfast"

    def validate(self) -> Optional[str]:
        """返回错误信息；None 表示参数合法（范围与 Lua 对话框一致）"""
        if not 1 <= self.repeat_count <= 10:
            return "播放次数必须在 1-10 之间"
        if self.pause_mode not in ("multiplier", "fixed"):
            return "停顿模式无效"
        if not 0.1 <= self.pause_multiplier <= 10.0:
            return "停顿倍数必须在 0.1-10 之间"
        if not 0.1 <= self.pause_seconds <= 30.0:
            return "固定停顿秒数必须在 0.1-30 之间"
        if not 0 <= self.crf <= 51:
            return "CRF 必须在 0-51 之间"
        return None


def _sanitize(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\r\n\t]', '_', name).strip()[:60]


def build_config(segments: List[SubtitleSegment], video_path: str, params: ShadowingParams,
                 output_dir: str, naming: str = "index",
                 source_map: Optional[dict] = None,
                 mask: Optional[dict] = None) -> Tuple[dict, dict]:
    """生成后端配置（格式与 Lua 脚本一致）。

    source_map：{project_id: 媒体路径}。传入且涉及多个项目时为跨项目合并导出：
    按 项目ID→序号 排序，片段文件名加 P<项目ID>_ 前缀，每个片段带自己的 source。
    不传（或只有一个项目）时行为与之前完全一致。

    Returns: (config, short_info)；片段时间单位为毫秒（主程序内部是秒）
    """
    multi = bool(source_map) and len({s.project_id for s in segments}) > 1
    ordered = sorted(segments, key=lambda s: (s.project_id if multi else 0,
                                              s.index_num if s.index_num is not None else 0, s.start_time))

    items = []
    per_project_count = {}
    short_indices = []
    short_details = []
    for i, seg in enumerate(ordered, 1):
        start_ms = int(round(seg.start_time * 1000))
        end_ms = int(round(seg.end_time * 1000))
        duration = end_ms - start_ms
        if duration <= MIN_DURATION_MS:
            short_indices.append(i)
            short_details.append({
                'srt_number': seg.index_num if seg.index_num is not None else i,
                'duration': duration,
                'time_range': f"{seg.start_time:.3f}s-{seg.end_time:.3f}s",
            })
            continue
        items.append({'seg': seg, 'start': start_ms, 'end': end_ms, 'duration': duration})

    kept = []
    for idx, it in enumerate(items, 1):
        text = it['seg'].text or ''
        if multi:
            pid = it['seg'].project_id
            per_project_count[pid] = per_project_count.get(pid, 0) + 1
            num = f"P{pid}_{per_project_count[pid]:02d}"
        else:
            num = f"{idx:02d}"
        if naming == "index":
            filename = num
        else:
            filename = f"{num}.{_sanitize(text.replace(chr(10), ' '))}"
        kept.append({
            'index': idx,
            'filename': filename,
            'text': text,
            'start_time': it['start'],
            'end_time': it['end'],
            'duration': it['duration'],
        })
        if multi:
            kept[-1]['source'] = source_map[it['seg'].project_id].replace(chr(92), '/')

    short_info = {
        'detected': bool(short_indices),
        'total_count': len(ordered),
        'short_count': len(short_indices),
        'remaining_count': len(kept),
        'short_indices': short_indices,
        'details': short_details,
    }
    config = {
        'video_path': video_path.replace('\\', '/'),
        'output_dir': output_dir,
        'mode': 'shadowing',
        'naming': naming,
        'crf': params.crf,
        'preset': params.preset,
        'gap': 200,
        'keep_cmd_open': False,
        'segments': kept,
        'short_segments_info': short_info,
        'mask': mask or None,
        'shadowing': {
            'repeat_count': params.repeat_count,
            'pause_between_repeats': params.pause_between_repeats,
            'pause_mode': params.pause_mode,
            'pause_multiplier': params.pause_multiplier,
            'pause_seconds': params.pause_seconds,
            'show_pause_subtitles': params.show_pause_subtitles,
            'keep_cmd_open': False,
        },
    }
    if multi:
        config['output_name'] = 'cross_project_export'
    return config, short_info


def get_single_project_video(segments: List[SubtitleSegment]) -> Tuple[Optional[str], Optional[str]]:
    """返回 (视频路径, 错误信息)。跟读模式仅支持单个项目。"""
    if not segments:
        return None, "没有选中的片段"
    if len({s.project_id for s in segments}) > 1:
        return None, "跟读模式暂不支持跨项目导出，请只选择同一个视频的片段"
    project = db_manager.get_project(segments[0].project_id)
    if not project or not project.video_path:
        return None, "无法获取项目的视频文件路径"
    if not os.path.exists(project.video_path):
        return None, f"视频文件不存在：{project.video_path}"
    return project.video_path, None


_AUDIO_EXTS = {'.mp3', '.wav', '.flac', '.aac', '.m4a', '.ogg', '.wma'}


def _probe_media(path: str) -> dict:
    """读取媒体参数（分辨率、帧率、像素格式、采样率、声道），用于判断能否合并"""
    info = {}
    try:
        r = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_entries',
             'stream=codec_type,width,height,r_frame_rate,pix_fmt,sample_rate,channels',
             '-of', 'json', path],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
        for st in json.loads(r.stdout or '{}').get('streams', []):
            if st.get('codec_type') == 'video' and 'v' not in info:
                info['v'] = (st.get('width'), st.get('height'), st.get('r_frame_rate'), st.get('pix_fmt'))
            elif st.get('codec_type') == 'audio' and 'a' not in info:
                info['a'] = (st.get('sample_rate'), st.get('channels'))
    except Exception:
        pass
    return info


def _describe(info: dict) -> str:
    parts = []
    if 'v' in info:
        w, h, fps, pf = info['v']
        parts.append(f"{w}x{h} {fps} {pf}")
    if 'a' in info:
        parts.append(f"{info['a'][0]}Hz {info['a'][1]}声道")
    return "，".join(parts) or "无法读取参数"


def resolve_sources(segments: List[SubtitleSegment]) -> dict:
    """解析选中片段涉及的项目与媒体文件。

    返回 dict：error（None 表示可继续）、primary（第一个项目的媒体路径）、
    source_map（{项目ID: 路径}）、multi（是否多项目）、
    mismatch（多项目但媒体参数不一致的说明；None 表示可合并）
    """
    out = {'error': None, 'primary': None, 'source_map': {}, 'multi': False, 'mismatch': None, 'groups': []}
    if not segments:
        out['error'] = "没有选中的片段"
        return out
    pids = sorted({s.project_id for s in segments})
    out['multi'] = len(pids) > 1
    for pid in pids:
        project = db_manager.get_project(pid)
        if not project or not project.video_path:
            out['error'] = f"无法获取项目 {pid} 的媒体文件路径"
            return out
        if not os.path.exists(project.video_path):
            out['error'] = f"项目 {pid} 的媒体文件不存在：{project.video_path}"
            return out
        out['source_map'][pid] = project.video_path
    out['primary'] = out['source_map'][pids[0]]
    if not out['multi']:
        return out

    kinds = {Path(p).suffix.lower() in _AUDIO_EXTS for p in out['source_map'].values()}
    if len(kinds) > 1:
        out['error'] = "所选片段同时包含音频项目和视频项目，跟读模式不支持混合导出，请分开导出"
        return out

    # 按媒体参数分组：参数相同的项目合并成一份，参数不同的分开（读取失败的项目自成一组）
    infos = {pid: _probe_media(out['source_map'][pid]) for pid in pids}
    groups = []
    for pid in pids:
        for g in groups:
            if infos[pid] and infos[g[0]] == infos[pid]:
                g.append(pid)
                break
        else:
            groups.append([pid])
    out['groups'] = groups
    if len(groups) > 1:
        lines = ["所选项目的媒体参数不完全一致，将按参数相同的项目分组导出："]
        for gi, g in enumerate(groups, 1):
            kind = "合并导出" if len(g) > 1 else "单独导出"
            lines.append(f"\n第 {gi} 组（{kind}）：{_describe(infos[g[0]])}")
            for pid in g:
                lines.append(f"    项目 {pid}《{os.path.basename(out['source_map'][pid])}》")
        out['mismatch'] = "\n".join(lines)
    return out


class ProgressTracker:
    """把后端输出行换算成 0-99 的总进度（只增不减）。

    后端按阶段运行并打印「【阶段 k/n】」；部分阶段有「[i/N]」逐片段行；
    耗时最长的阶段（生成跟读视频）没有逐片段行，用其中的文字步骤标记推进。
    解析不到任何行时返回 None，进度条保持不动，不影响导出本身。
    """

    # 阶段总数 -> {阶段号: (起点%, 终点%)}；5=视频模式，3=音频模式
    RANGES = {
        5: {1: (0, 25), 2: (25, 35), 3: (35, 70), 4: (70, 92), 5: (92, 99)},
        3: {1: (0, 40), 2: (40, 90), 3: (90, 99)},
    }
    # 有「[i/N]」行的阶段 -> 这些行覆盖阶段内的比例
    INDEXED = {
        5: {1: 1.0, 2: 1.0, 4: 0.5},
        3: {1: 1.0, 2: 0.5},
    }
    # 阶段内的文字步骤标记 -> 阶段内进度比例
    MARKS = {
        5: {
            3: [("重复版本", 0.5), ("测量", 0.75), ("合并所有", 0.9)],
            4: [("重复版本", 0.65), ("合并所有", 0.85)],
            5: [("视频字幕", 0.2), ("音频字幕", 0.6)],
        },
        3: {
            2: [("重复版本", 0.65), ("合并所有", 0.85)],
            3: [("音频字幕", 0.6)],
        },
    }
    MAX_PERCENT = 99.0   # 100% 只在导出成功后由调用方设置

    def __init__(self):
        self.total = None
        self.stage = 0
        self.percent = 0.0

    def feed(self, line: str):
        """处理一行输出；进度前进时返回新的百分比，否则返回 None"""
        m = re.search(r'【阶段\s*(\d+)/(\d+)】', line)
        if m:
            self.stage, self.total = int(m.group(1)), int(m.group(2))
            if self.total not in self.RANGES or self.stage not in self.RANGES[self.total]:
                return None
            return self._advance(self.RANGES[self.total][self.stage][0])

        if self.total not in self.RANGES or self.stage not in self.RANGES[self.total]:
            return None

        frac = None
        m = re.search(r'\[(\d+)/(\d+)\]', line)
        scale = self.INDEXED.get(self.total, {}).get(self.stage)
        if m and scale:
            i, n = int(m.group(1)), int(m.group(2))
            if n > 0:
                frac = min(i / n, 1.0) * scale
        for key, f in self.MARKS.get(self.total, {}).get(self.stage, []):
            if key in line and (frac is None or f > frac):
                frac = f
        if frac is None:
            return None
        lo, hi = self.RANGES[self.total][self.stage]
        return self._advance(lo + (hi - lo) * frac)

    def _advance(self, value: float):
        value = min(value, self.MAX_PERCENT)
        if value > self.percent:
            self.percent = value
            return round(value, 1)
        return None


# 后端启动时顺带打印的内部信息：对用户没有参考意义（其中 [Hook] 行在 UTF-8 设置之前输出，还会乱码）
_NOISE_PREFIXES = ("[Hook]", "[ROCKET]", "OpenCV", "=====", "按字幕切割音视频软件")


def _is_startup_noise(line: str) -> bool:
    s = line.strip()
    return s.startswith(_NOISE_PREFIXES) or (s and set(s) == {"="})


class ShadowingExporter:
    """运行后端子进程并管理取消与清理"""

    def __init__(self, log: Callable[[str], None] = print):
        self.log = log
        self._proc: Optional[subprocess.Popen] = None
        self._cancelled = False
        self._lock = threading.Lock()
        self.output_base_dir: Optional[Path] = None   # 后端生成的 <名称>_<时间戳> 目录

    @staticmethod
    def backend_script() -> str:
        return str(Path(__file__).with_name('complete_exporter.py'))

    def cancel(self):
        """终止子进程；run() 返回后由其负责清理本次输出"""
        self._cancelled = True
        with self._lock:
            proc = self._proc
        if proc and proc.poll() is None:
            try:
                # 连同后端启动的 ffmpeg 子进程一起结束
                subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)],
                               capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def run(self, config: dict, on_progress: Optional[Callable[[float], None]] = None,
            should_cancel: Optional[Callable[[], bool]] = None) -> Tuple[bool, str]:
        """执行导出。返回 (是否成功, 说明)。取消时清理本次生成的全部文件。

        on_progress(percent)：进度前进时调用（0-99），在读取后端输出的线程中触发；成功后的 100% 由调用方设置。
        should_cancel()：返回 True 时终止导出（队列用它检测停止请求）；取消后同样清理本次生成的文件。
        """
        out_root = Path(config['output_dir'])
        before = {p.name for p in out_root.iterdir()} if out_root.exists() else set()
        out_prefix = self._output_prefix(config)

        cfg_fd, cfg_path = tempfile.mkstemp(prefix='shadowing_cfg_', suffix='.json')
        os.close(cfg_fd)
        try:
            with open(cfg_path, 'w', encoding='utf-8') as f:
                json.dump(config, f, ensure_ascii=False, indent=2)

            if getattr(sys, 'frozen', False):
                # 打包环境：没有 python 解释器，用本程序自身运行后端（见 main.py 的 --shadowing-backend）
                cmd = [sys.executable, '--shadowing-backend', '--config', cfg_path]
            else:
                cmd = [sys.executable, self.backend_script(), '--config', cfg_path]
            env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1')
            self.log("开始跟读导出...")
            with self._lock:
                self._proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding='utf-8', errors='replace', env=env,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            tracker = ProgressTracker()
            watcher_stop = threading.Event()
            if should_cancel:
                def watch():
                    # 后端长时间无输出时（如编码中）也要能及时响应取消，所以单独轮询
                    while not watcher_stop.wait(0.3):
                        try:
                            if should_cancel():
                                self.cancel()
                                return
                        except Exception:
                            return
                threading.Thread(target=watch, daemon=True).start()
            for line in self._proc.stdout:
                line = line.rstrip()
                if line and not _is_startup_noise(line):
                    self.log(line)
                    if on_progress:
                        pct = tracker.feed(line)
                        if pct is not None:
                            try:
                                on_progress(pct)
                            except Exception:
                                pass  # 进度显示失败不能影响导出
                if self._cancelled:
                    break
            watcher_stop.set()
            rc = self._proc.wait() if not self._cancelled else -1
        except Exception as e:
            self._cleanup_new_outputs(out_root, before, out_prefix)
            return False, f"跟读导出异常：{e}"
        finally:
            try:
                os.remove(cfg_path)
            except OSError:
                pass

        new_dirs = [out_root / n for n in ({p.name for p in out_root.iterdir()} - before)] if out_root.exists() else []
        self.output_base_dir = new_dirs[0] if new_dirs else None

        if self._cancelled:
            self._cleanup_new_outputs(out_root, before, out_prefix)
            self.output_base_dir = None
            return False, "已取消，本次生成的文件已清理"
        if rc != 0:
            return False, f"后端返回错误码 {rc}，请查看日志"
        if self.output_base_dir and config.get('cleanup_intermediate', True):
            self._cleanup_intermediate(self.output_base_dir, config)
        return True, str(self.output_base_dir) if self.output_base_dir else str(out_root)

    # 片段目录最终只保留：<文件名>.mp3、<文件名>.mp4、<文件名>.srt
    # 其余（frame_N.jpg、<文件名>.wav、<文件名>_repeated.*、pause_N.mp4、silence_N.wav、concat 列表等）是合成用的中间文件
    def _cleanup_intermediate(self, base_dir: Path, config: dict):
        """导出成功后，删除片段目录中的中间文件（合成已全部完成，后端不会再读取它们）"""
        chunk_dir = base_dir / (config.get('output_name') or Path(config['video_path']).stem)
        if not chunk_dir.is_dir():
            return
        self._write_segment_srts(chunk_dir, config)
        keep_names = set()
        for seg in config.get('segments', []):
            keep_names.add(f"{seg['filename']}.mp3")
            keep_names.add(f"{seg['filename']}.mp4")
            keep_names.add(f"{seg['filename']}.srt")
        removed = 0
        freed = 0
        for f in chunk_dir.iterdir():
            if not f.is_file():
                continue
            if f.name in keep_names:
                continue
            try:
                freed += f.stat().st_size
                f.unlink()
                removed += 1
            except OSError as e:
                self.log(f"[清理] 无法删除 {f.name}: {e}")
        self.log(f"[清理] 已删除 {removed} 个中间文件，释放 {freed / 1024 / 1024:.1f} MB")

    @staticmethod
    def _ms_to_srt(ms: int) -> str:
        ms = round(ms)
        return f"{ms // 3600000:02d}:{ms % 3600000 // 60000:02d}:{ms % 60000 // 1000:02d},{ms % 1000:03d}"

    def _write_segment_srts(self, chunk_dir: Path, config: dict):
        """为每个片段写一个单独的 srt：只含这一句，时间从 0 开始（与后端 generate_segment_subtitles 格式一致）"""
        written = 0
        for seg in config.get('segments', []):
            try:
                text = (seg.get('text') or '').replace('\\N', '\n')
                with open(chunk_dir / f"{seg['filename']}.srt", 'w', encoding='utf-8') as f:
                    f.write("1\n")
                    f.write(f"00:00:00,000 --> {self._ms_to_srt(seg['duration'])}\n")
                    f.write(text + "\n\n")
                written += 1
            except OSError as e:
                self.log(f"[字幕] 无法写入 {seg['filename']}.srt: {e}")
        self.log(f"[字幕] 已为 {written} 个片段生成单独的 srt")

    @staticmethod
    def _output_prefix(config: dict) -> str:
        return str(config.get('output_name') or Path(config.get('video_path') or '').stem or '')

    def _cleanup_new_outputs(self, out_root: Path, before: set, prefix: str = ''):
        """只清理本次导出可能创建的目录，保留输出目录里其他人的新文件。"""
        if not out_root.exists():
            return
        for p in out_root.iterdir():
            if p.name in before:
                continue
            if prefix and not p.name.startswith(prefix):
                continue
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink(missing_ok=True)


class ShadowingJob:
    """跟读导出：单项目 / 跨项目合并 / 参数不一致时按参数分组导出"""

    def __init__(self, log: Callable[[str], None] = print):
        self.log = log
        self._cancelled = False
        self._current: Optional[ShadowingExporter] = None
        self.output_dir: Optional[str] = None

    def cancel(self):
        self._cancelled = True
        cur = self._current
        if cur:
            cur.cancel()

    def run(self, segments, params, output_dir, naming="index", on_progress=None,
            should_cancel=None, split=True) -> Tuple[bool, str]:
        res = resolve_sources(segments)
        if res['error']:
            return False, res['error']
        
        parent_dir = None
        if not res['multi']:
            groups = [(res['primary'], segments, None, output_dir)]
        elif not res['mismatch']:
            groups = [(res['primary'], segments, res['source_map'], output_dir)]
        else:
            # 按参数分组：多项目的组合并，单项目的组单独导出
            stamp = time.strftime('%Y%m%d_%H%M%S_%f')
            parent_dir = os.path.join(output_dir, f"cross_project_export_{stamp}")
            groups = []
            for gi, g in enumerate(res['groups'], 1):
                gsegs = [s for s in segments if s.project_id in g]
                gdir = os.path.join(parent_dir, f"group{gi}_" + "_".join(f"P{pid}" for pid in g))
                smap = {pid: res['source_map'][pid] for pid in g} if len(g) > 1 else None
                groups.append((res['source_map'][g[0]], gsegs, smap, gdir))

        n = len(groups)
        results = []
        for gi, (video, segs, smap, out) in enumerate(groups):
            if parent_dir:
                os.makedirs(out, exist_ok=True)
                self.log(f"[分组导出] {gi + 1}/{n}：{os.path.basename(out)}")
            config, info = build_config(segs, video, params, out, naming=naming, source_map=smap)
            if info['short_count']:
                self.log(f"已过滤 {info['short_count']} 个过短片段（时长 ≤ 200ms）")
            if not config['segments']:
                if n == 1:
                    return False, "所有选中片段时长均不超过 200 毫秒，无法导出"
                self.log("该项目所有片段均过短，已跳过")
                continue
            exporter = ShadowingExporter(log=self.log)
            self._current = exporter
            if self._cancelled:
                exporter.cancel()
            cb = (lambda p, gi=gi: on_progress(round((gi * 100 + p) / n, 1))) if on_progress else None
            ok, msg = exporter.run(config, on_progress=cb, should_cancel=should_cancel)
            self._current = None
            if not ok:
                if parent_dir:
                    shutil.rmtree(parent_dir, ignore_errors=True)
                return False, msg
            results.append(msg)
        if not results:
            return False, "所有选中片段时长均不超过 200 毫秒，无法导出"
        self.output_dir = parent_dir or results[-1]
        return True, self.output_dir


def run_queue_task(task, queue_processor=None, log: Callable[[str], None] = print,
                   on_progress: Optional[Callable[[float], None]] = None) -> Tuple[bool, Optional[str]]:
    """执行队列中的跟读任务（由 main_window._export_task_for_queue 调用）。

    Returns: (是否成功, 错误信息)。成功时把输出目录写入 task.output_base_dir。
    取消时返回 (False, 说明)；队列处理器随后会把任务恢复为"待处理"。
    """
    cfg = task.config
    sh = cfg.shadowing or {}
    params = ShadowingParams(
        repeat_count=int(sh.get('repeat_count', 3)),
        pause_between_repeats=bool(sh.get('pause_between_repeats', True)),
        pause_mode=sh.get('pause_mode', 'multiplier'),
        pause_multiplier=float(sh.get('pause_multiplier', 1.5)),
        pause_seconds=float(sh.get('pause_seconds', 2.5)),
        show_pause_subtitles=bool(sh.get('show_pause_subtitles', True)),
        crf=int(cfg.crf or 24),
        preset=cfg.encoding_preset or 'veryfast',
    )
    err = params.validate()
    if err:
        return False, err

    # 队列任务保存的是 SegmentInfo；还原成 SubtitleSegment 供 build_config 使用
    segments = [
        SubtitleSegment(id=s.segment_id, project_id=s.project_id, index_num=s.segment_id,
                        start_time=s.start_time, end_time=s.end_time, text=s.subtitle_text)
        for s in task.segments
    ]
    naming = "index" if cfg.naming_mode == "sequence" else "subtitle"

    def should_cancel():
        return bool(queue_processor and (queue_processor.cancel_requested or not queue_processor.is_running))

    job = ShadowingJob(log=log)
    ok, msg = job.run(segments, params, cfg.output_dir, naming=naming, on_progress=on_progress,
                      should_cancel=should_cancel, split=bool(sh.get('split_by_project')))
    if ok:
        task.output_base_dir = msg
        # 跟读任务整体成功或失败，没有逐片段完成的概念；成功后统一标记，
        # 队列统计栏的「片段进度」和 remaining_segments 才能得到正确的 N/N
        for seg in task.segments:
            seg.is_processed = True
        task.update_progress()
        return True, None
    return False, msg

class EditorShadowingJob:
    """编辑器内跟读导出任务。

    直接把编辑器当前 entries 转成 SubtitleSegment，调用 build_config + ShadowingExporter，
    不走数据库 resolve_sources，因此未保存的时间修改和临时增删行也能正确导出。
    事件格式与 clip_export.ClipExportJob 对齐：phase / progress / done。
    """

    def __init__(self, entries, indices, video_path, params, output_dir,
                 naming='index', on_event=None, mask=None):
        self.entries = entries
        self.indices = list(indices)
        self.video_path = video_path
        self.params = params
        self.output_dir = output_dir
        self.naming = naming
        self.mask = mask or None
        self.on_event = on_event or (lambda _ev: None)
        self.output_dir_result = ''
        self.count_result = 0
        self.skipped_result = 0
        self._cancelled = threading.Event()
        self._thread = None
        self._exporter = None
        self._tail = []
        self._started = time.time()

    @property
    def running(self):
        return bool(self._thread is not None and self._thread.is_alive())

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name='editor-shadowing-export')
        self._thread.start()

    def cancel(self):
        self._cancelled.set()
        exp = self._exporter
        if exp is not None:
            try:
                exp.cancel()
            except Exception:
                pass

    def _emit(self, ev):
        try:
            self.on_event(ev)
        except Exception:
            pass

    def _log(self, line):
        text = str(line or '').strip()
        if text:
            self._tail.append(text)
            if len(self._tail) > 80:
                del self._tail[:-80]

    def _run(self):
        ok = False
        msg = ''
        try:
            segments = []
            for i in self.indices:
                if not (0 <= int(i) < len(self.entries)):
                    continue
                e = self.entries[int(i)]
                try:
                    start = float(e['start'])
                    end = float(e['end'])
                except (KeyError, TypeError, ValueError):
                    continue
                if end <= start:
                    continue
                segments.append(SubtitleSegment(
                    project_id=0,
                    index_num=int(i) + 1,
                    start_time=start,
                    end_time=end,
                    text=str(e.get('text') or ''),
                ))
            if not segments:
                msg = '没有可导出的有效字幕行'
                return
            config, info = build_config(
                segments, self.video_path, self.params, self.output_dir,
                naming=self.naming, mask=self.mask)
            self.count_result = int(info.get('remaining_count') or 0)
            self.skipped_result = int(info.get('short_count') or 0)
            if not config.get('segments'):
                msg = '所选片段时长均不超过 200 毫秒，无法导出'
                return
            self._emit({'type': 'phase', 'phase': 1, 'phases': 1,
                        'text': '跟读模式导出'})
            self._exporter = ShadowingExporter(log=self._log)
            if self._cancelled.is_set():
                self._exporter.cancel()

            def progress(pct):
                self._emit({'type': 'progress', 'kind': 'shadow', 'pct': pct})

            ok, msg = self._exporter.run(
                config, on_progress=progress,
                should_cancel=lambda: self._cancelled.is_set())
            if ok:
                self.output_dir_result = msg
        except Exception as e:
            import traceback
            self._log(f'跟读导出异常：{e}')
            self._log(traceback.format_exc())
            msg = f'跟读导出异常：{e}'
            ok = False
        finally:
            self._exporter = None
            self._emit({
                'type': 'done',
                'rc': 0 if ok else 1,
                'output_dir': self.output_dir_result,
                'cancelled': self._cancelled.is_set(),
                'tail': list(self._tail),
                'error': None if ok else (msg or '跟读导出失败'),
                'elapsed': max(0.0, time.time() - self._started),
                'count': self.count_result,
                'skipped': self.skipped_result,
            })

