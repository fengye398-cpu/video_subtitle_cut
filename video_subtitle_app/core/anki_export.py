# -*- coding: utf-8 -*-
"""字幕编辑器“导到 Anki”的后台入口。

复用应用目录的 Aegisub_to_Anki.py（成熟脚本）完成上传/建卡；
这里只负责：
  1. 读取 batch JSON；
  2. 用 ffmpeg 提取音频 / 截图 / WebM；
  3. 写进度文件；
  4. 调原脚本的 process_batch()。

由 main.py 的 --anki-batch 隐藏模式调用，不创建 Tk 窗口。
"""

import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

from core.mask_filter import build_mask_filter

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def progress_path(batch_path):
    p = Path(batch_path)
    return p.with_name(p.stem + ".progress.json")


def write_progress(batch_path, **data):
    p = progress_path(batch_path)
    data = dict(data)
    data.setdefault("updated", time.time())
    tmp = p.with_name(p.name + ".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(str(tmp), str(p))
    except OSError:
        pass


def _tail(path, n=40):
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-n:])
    except Exception:
        return ""


def _error_tail(path):
    """只取日志里真正的错误行，避免把整份 config/INFO 塞进弹窗。"""
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return ""
    keys = ("错误", "Error", "ERROR", "无法连接", "不存在", "失败", "Traceback", "Exception")
    keep = [ln.strip() for ln in lines if any(k in ln for k in keys)]
    return "\n".join(keep[-10:])


def _config_meta(config):
    return {
        "deck": str(config.get("deck_name", "") or ""),
        "model": str(config.get("model_name", "") or ""),
        "extraction_mode": str(config.get("extraction_mode", "") or ""),
        "anki_url": str(config.get("anki_connect_url", "") or ""),
        "video_crf": config.get("video_crf", ""),
        "video_preset": str(config.get("video_preset", "") or ""),
        "audio_bitrate": str(config.get("audio_bitrate", "") or ""),
        "snapshot_quality": config.get("snapshot_quality", ""),
    }


def _anki_call(url: str, action: str, params: dict, timeout: float = 10.0):
    """直接请求 AnkiConnect；失败抛 RuntimeError，不触发 sys.exit。

    这里不走老脚本的 anki_connect_request：它在连接失败时会 sys.exit(1)，
    会绕过 run_batch 的进度/错误写盘，编辑器只能看到进程莫名退出。
    """
    body = json.dumps({"action": action, "version": 6, "params": params},
                      ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"AnkiConnect 返回 HTTP {e.code}：{url}") from e
    except Exception as e:
        raise RuntimeError(f"无法连接 AnkiConnect：{url}\n{e}") from e

    try:
        data = json.loads(raw)
    except Exception as e:
        raise RuntimeError(f"AnkiConnect 返回了无法解析的数据：{e}") from e
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(f"AnkiConnect 错误：{data['error']}")
    return data.get("result") if isinstance(data, dict) else data


def _validate_anki_config(config: dict):
    """媒体提取前强制验证 AnkiConnect、牌组、模板和字段映射。

    这一步只花几十毫秒；放在提取前，旧配置会在产生任何媒体之前失败。
    """
    url = str(config.get("anki_connect_url") or "http://127.0.0.1:8765").rstrip("/")
    deck = str(config.get("deck_name") or "").strip()
    model = str(config.get("model_name") or "").strip()
    if not deck:
        raise RuntimeError("Anki 配置验证失败：未填写牌组名称")
    if not model:
        raise RuntimeError("Anki 配置验证失败：未填写模板名称")

    _anki_call(url, "version", {})

    decks = _anki_call(url, "deckNames", {})
    if not isinstance(decks, list) or deck not in decks:
        sample = "、".join(map(str, (decks or [])[:10]))
        raise RuntimeError(
            f"Anki 配置验证失败：牌组 '{deck}' 不存在。"
            + (f"\n可用牌组：{sample}" if sample else "")
        )

    models = _anki_call(url, "modelNames", {})
    if not isinstance(models, list) or model not in models:
        sample = "、".join(map(str, (models or [])[:10]))
        raise RuntimeError(
            f"Anki 配置验证失败：模板 '{model}' 不存在。"
            + (f"\n可用模板：{sample}" if sample else "")
        )

    actual_fields = _anki_call(url, "modelFieldNames", {"modelName": model})
    if not isinstance(actual_fields, list) or not actual_fields:
        raise RuntimeError(f"Anki 配置验证失败：无法读取模板 '{model}' 的字段")

    mapping = config.get("field")
    mapping = mapping if isinstance(mapping, dict) else {}
    invalid = []
    for source, target in mapping.items():
        target = str(target or "").strip()
        if target and target not in actual_fields:
            invalid.append(f"{source} → {target}")
    if invalid:
        raise RuntimeError(
            "Anki 配置验证失败：字段映射无效：\n"
            + "\n".join(invalid)
            + f"\n模板实际字段：{'、'.join(map(str, actual_fields))}"
        )

    return actual_fields


def _parse_duplicates(log_path):
    if not log_path:
        return {"count": 0, "items": [], "more": 0}
    try:
        text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return {"count": 0, "items": [], "more": 0}
    m = re.search(r"DUPLICATE_COUNT:(\d+)", text)
    count = int(m.group(1)) if m else 0
    items = [{"index": int(a), "range": b.strip()}
             for a, b in re.findall(r"DUPLICATE_CARD:(\d+):([^\r\n]+)", text)]
    more = 0
    mm = re.search(r"DUPLICATE_MORE:(\d+)", text)
    if mm:
        more = int(mm.group(1))
    return {"count": count, "items": items, "more": more}


_LEGACY_MOD = None


def _legacy_path():
    if getattr(sys, 'frozen', False):
        bases = [Path(getattr(sys, '_MEIPASS', '')) if getattr(sys, '_MEIPASS', '') else None,
                 Path(sys.executable).parent]
        for base in bases:
            if base is not None:
                p = base / 'Aegisub_to_Anki.py'
                if p.exists():
                    return p
        return None
    return Path(__file__).resolve().parents[1] / 'Aegisub_to_Anki.py'


def _load_legacy():
    global _LEGACY_MOD
    if _LEGACY_MOD is not None:
        return _LEGACY_MOD
    path = _legacy_path()
    if path is None or not path.exists():
        raise RuntimeError("找不到 Aegisub_to_Anki.py（安装包缺少该文件）")
    spec = importlib.util.spec_from_file_location('aegisub_to_anki_legacy', str(path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载制卡脚本: {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules['aegisub_to_anki_legacy'] = mod
    spec.loader.exec_module(mod)
    _LEGACY_MOD = mod
    return mod


def _run_ffmpeg(args):
    subprocess.run(
        ["ffmpeg", "-y"] + args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
        check=True,
    )


def _run_masked_ffmpeg(args, mask_filter, mask_filter_safe):
    """Run ffmpeg with full chroma blur; retry low-res with luma-only blur."""
    if not mask_filter:
        _run_ffmpeg(args)
        return
    try:
        _run_ffmpeg(args)
    except subprocess.CalledProcessError:
        if mask_filter_safe == mask_filter:
            raise
        print("[anki] boxblur 色度半径超出当前分辨率，回退为亮度模糊")
        retry = [mask_filter_safe if a == mask_filter else a for a in args]
        _run_ffmpeg(retry)


def _extract_one(task, config, legacy):
    video = task.get("input_file") or ""
    if not video or not Path(video).exists():
        raise RuntimeError(f"视频文件不存在: {video}")
    start_ms = int(task.get("start_time") or 0)
    end_ms = int(task.get("end_time") or 0)
    if end_ms <= start_ms:
        raise RuntimeError(f"时间范围无效: {start_ms}-{end_ms}")
    start_sec = start_ms / 1000.0
    duration = (end_ms - start_ms) / 1000.0

    mode = str(config.get("extraction_mode") or "audio_snapshot_video")
    if mode not in ("audio", "audio_snapshot", "audio_snapshot_video"):
        mode = "audio_snapshot_video"
    audio_bitrate = str(config.get("audio_bitrate") or "128k")
    snapshot_quality = int(config.get("snapshot_quality") or 3)
    video_crf = int(config.get("video_crf") or 35)
    video_preset = str(config.get("video_preset") or "veryfast")
    deadline, cpu_used = legacy.VP9_PRESET.get(video_preset, ("realtime", 5))

    audio = Path(task.get("audio") or "")
    snapshot = Path(task.get("snapshot") or "")
    video_out = Path(task.get("video") or "")
    mask_filter = build_mask_filter(task.get("mask"))
    mask_filter_safe = build_mask_filter(task.get("mask"), safe_chroma=True)
    for p in (audio, snapshot, video_out):
        if str(p):
            p.parent.mkdir(parents=True, exist_ok=True)

    _run_ffmpeg([
        "-ss", str(start_sec), "-i", video, "-t", str(duration),
        "-vn", "-c:a", "libmp3lame", "-b:a", audio_bitrate, str(audio),
    ])
    if not audio.exists() or audio.stat().st_size == 0:
        raise RuntimeError("音频提取失败")

    if mode in ("audio_snapshot", "audio_snapshot_video"):
        snap_args = [
            "-ss", str(start_sec), "-i", video, "-vframes", "1",
            "-q:v", str(snapshot_quality), str(snapshot),
        ]
        if mask_filter:
            snap_args[4:4] = ["-vf", mask_filter]
        _run_masked_ffmpeg(snap_args, mask_filter, mask_filter_safe)
        if not snapshot.exists() or snapshot.stat().st_size == 0:
            raise RuntimeError("截图提取失败")

    if mode == "audio_snapshot_video":
        video_args = [
            "-ss", str(start_sec), "-i", video, "-t", str(duration),
            "-c:v", "libvpx-vp9", "-crf", str(video_crf), "-b:v", "0",
            "-deadline", deadline, "-cpu-used", str(cpu_used),
            "-row-mt", "1", "-pix_fmt", "yuv420p",
            "-c:a", "libvorbis", "-b:a", audio_bitrate, "-ac", "2", "-sn",
            str(video_out),
        ]
        if mask_filter:
            video_args[4:4] = ["-vf", mask_filter]
        _run_masked_ffmpeg(video_args, mask_filter, mask_filter_safe)
        if not video_out.exists() or video_out.stat().st_size == 0:
            raise RuntimeError("视频提取失败")

    task["audio"] = str(audio)
    task["snapshot"] = str(snapshot) if mode in ("audio_snapshot", "audio_snapshot_video") else ""
    task["video"] = str(video_out) if mode == "audio_snapshot_video" else ""
    task["extraction_mode"] = mode
    return mode


def run_batch(batch_path, log_path=None):
    batch_path = Path(batch_path).resolve()
    log_path = Path(log_path).resolve() if log_path else None
    started = time.time()
    extract_elapsed = 0.0
    config = {}
    total = 0
    power = None
    try:
        # 制卡和媒体提取可能持续很久：后台进程自己持有防休眠 + 防息屏状态，
        # 不依赖编辑器窗口是否仍然在前台。
        from utils.power_manager import PowerManager
        PowerManager.prevent_sleep()
        power = PowerManager
    except Exception as e:
        print(f"[anki] 防休眠设置失败（不影响制卡）: {e}", file=sys.stderr)
    try:
        legacy = _load_legacy()
        raw = json.loads(batch_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get('tasks'), list):
            config = raw.get('config') if isinstance(raw.get('config'), dict) else {}
            tasks = raw['tasks']
            # 不再读写 exe 旁的 config.json：把设置里的配置直接喂给老脚本。
            # 虚拟配置目录不要指向 batch 所在目录，否则 process_batch 开头的
            # aegisub_* 临时文件清理会把刚提取的媒体删掉。
            cfg_dir = batch_path.parent / "_anki_runtime"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            cfg_path = cfg_dir / "config.json"
            legacy.load_config = lambda *a, **k: (config, cfg_path)
        else:
            config, _config_path = legacy.load_config()
            tasks = raw
        if not isinstance(tasks, list) or not tasks:
            raise RuntimeError("批量任务为空")
        # 编辑器可能没点“测试连接”，也可能配置已过期：提取前强制验证一次。
        # 失败时一个媒体都不会生成；成功后的 process_batch 仍可跳过重复的牌组/模板请求。
        legacy.ANKI_CONNECT_URL = str(config.get('anki_connect_url') or 'http://127.0.0.1:8765').rstrip('/')
        legacy.SKIP_VALIDATION = True
        total = len(tasks)
        write_progress(batch_path, stage="validate", index=0, total=total,
                       message="正在验证 Anki 牌组、模板和字段…", **_config_meta(config))
        _validate_anki_config(config)
        write_progress(batch_path, stage="extract", index=0, total=total,
                       message=f"准备提取 0/{total}", **_config_meta(config))
        mode = None
        extract_started = time.time()
        for i, task in enumerate(tasks, 1):
            write_progress(batch_path, stage="extract", index=i, total=total,
                           message=f"正在提取媒体 {i}/{total}", **_config_meta(config))
            mode = _extract_one(task, config, legacy)
        extract_elapsed = time.time() - extract_started

        # 媒体已全部生成：让原脚本跳过它自己的提取，直接上传/建卡
        for task in tasks:
            task["input_file"] = task.get("input_file") or ""
        batch_path.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), encoding="utf-8")
        write_progress(batch_path, stage="anki", index=total, total=total,
                       message=f"媒体提取完成，正在上传并建卡（{mode}）", **_config_meta(config))

        code = 0
        try:
            legacy.process_batch(str(batch_path))
        except SystemExit as e:
            code = int(e.code or 0)

        status_file = batch_path.parent / "toanki_status.txt"
        if not status_file.exists():
            raise RuntimeError("制卡未返回状态（请检查 Anki 是否运行、AnkiConnect 是否安装、设置里的牌组/模板/字段是否正确）")
        info = {}
        for line in status_file.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                info[k.strip()] = v.strip()
        success = int(float(info.get("success", 0) or 0))
        total = int(float(info.get("total", total) or total))
        elapsed = float(info.get("time", 0) or 0)
        duplicates = _parse_duplicates(log_path)
        write_progress(batch_path, stage="done", success=success, total=total,
                       elapsed=elapsed, extract_elapsed=extract_elapsed,
                       total_elapsed=time.time() - started,
                       duplicates=duplicates, mode=mode,
                       message=f"完成：{success}/{total}", **_config_meta(config))
        return 0 if code == 0 else 1
    except SystemExit as e:
        msg = f"Anki 脚本提前退出（code={e.code}）"
        if log_path:
            tail = _error_tail(log_path)
            if tail:
                msg += "\n\n" + tail
        write_progress(batch_path, stage="error", message=msg, total=total,
                       extract_elapsed=extract_elapsed,
                       total_elapsed=time.time() - started,
                       duplicates=_parse_duplicates(log_path),
                       **_config_meta(config))
        print(f"[anki] 失败: {msg}", file=sys.stderr)
        return 1
    except Exception as e:
        detail = f"{e}"
        ffmpeg_missing = isinstance(e, FileNotFoundError)
        if log_path:
            tail = _error_tail(log_path)
            if tail:
                detail += "\n\n" + tail
        write_progress(batch_path, stage="error", message=detail, total=total,
                       extract_elapsed=extract_elapsed,
                       total_elapsed=time.time() - started,
                       duplicates=_parse_duplicates(log_path),
                       ffmpeg_missing=ffmpeg_missing,
                       **_config_meta(config))
        print(f"[anki] 失败: {e}", file=sys.stderr)
        traceback.print_exc()
        return 1
    finally:
        if power is not None:
            power.allow_sleep()


def run_batch_cli(batch_path, log_path=None):
    return run_batch(batch_path, log_path)
