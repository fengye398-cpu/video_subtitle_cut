# -*- coding: utf-8 -*-
"""波形缓存冒烟测试：并行分段重叠补齐接缝、按绝对桶号只填空桶、缓存命中与缺口容差。"""

import os
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "video_subtitle_app"))

from ui.editor import audio_envelope as ae  # noqa: E402
from ui.editor.audio_envelope import AudioEnvelope  # noqa: E402


def _make_wav(path: Path, dur=260.0):
    """生成 8kHz 单声道测试音频：每 10 秒振幅按 0.2 / 0.5 / 0.8 循环。"""
    sr = ae.SAMPLE_RATE
    t = np.arange(int(sr * dur), dtype=np.float64) / sr
    amps = np.array([0.2, 0.5, 0.8])[(t // 10.0).astype(int) % 3]
    pcm = np.rint(np.sin(2 * np.pi * 440 * t) * amps * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def _expected_amp(sec):
    return [0.2, 0.5, 0.8][int(sec // 10.0) % 3]


def main():
    ffmpeg = ae.find_tool("ffmpeg")
    assert ffmpeg, "ffmpeg not found"
    with tempfile.TemporaryDirectory() as tmp:
        ae.CACHE_DIR = Path(tmp) / "wave_cache"
        wav = Path(tmp) / "long_test.wav"
        _make_wav(wav)
        media = str(wav)

        # 1) 长音频并行解码：分段重叠后接缝零缺口、不报错、写缓存
        env = AudioEnvelope(media)
        env._run()
        assert env.mode == "parallel", env.mode
        assert env.error == "", env.error
        assert env._ready.all(), f"gaps={int((~env._ready).sum())}"
        assert not env.from_cache
        cache = ae._cache_path(media)
        assert cache is not None and cache.is_file(), cache

        # 2) 桶号定位准确：接缝附近与各段抽样都对应正确时刻的振幅
        workers = min(ae.PARALLEL_MAX, max(1, (os.cpu_count() or 2) // 2))
        seg_len = 260.0 / workers
        probe_times = [0.5, 259.5]
        for i in range(1, workers):
            probe_times += [i * seg_len - 0.03, i * seg_len + 0.03]
        for sec in probe_times:
            b = int(round(sec * ae.BUCKETS_PER_SEC))
            assert abs(float(env.maxs[b]) - _expected_amp(sec)) < 0.05, (
                sec, float(env.maxs[b]), _expected_amp(sec))

        # 3) 第二次打开命中旧缓存，波形与首次一致
        env2 = AudioEnvelope(media)
        env2._run()
        assert env2.from_cache and env2.mode == "cache"
        assert np.allclose(env2.mins, env.mins, atol=1e-3)
        assert np.allclose(env2.maxs, env.maxs, atol=1e-3)

        # 4) fill_only：已就绪桶绝不被覆盖，只填 _ready=False 的空桶
        env3 = AudioEnvelope(media)
        env3.mins = np.full(100, -0.99, dtype=np.float32)
        env3.maxs = np.full(100, 0.99, dtype=np.float32)
        env3._ready = np.ones(100, dtype=bool)
        env3._ready[50:60] = False
        env3._decode_into(ffmpeg, 0.0, 1.0, 0, fill_only=True)
        assert np.all(env3.maxs[:50] == 0.99)
        assert env3._ready.all()
        assert abs(float(env3.maxs[50]) - 0.2) < 0.05, float(env3.maxs[50])

        # 5) 收尾容差：≤MAX_GAP_BUCKETS 的零星缺口插值补齐；大缺口仍判失败
        def _fake_env(gap):
            e = AudioEnvelope(media)
            e.mins = np.full(1000, 0.3, dtype=np.float32)
            e.maxs = np.full(1000, 0.7, dtype=np.float32)
            e._ready = np.ones(1000, dtype=bool)
            e._ready[400:400 + gap] = False
            return e

        ok = _fake_env(ae.MAX_GAP_BUCKETS)
        assert ok._finish_parallel()
        assert ok.error == "" and ok._ready.all()
        assert np.allclose(ok.maxs[400:400 + ae.MAX_GAP_BUCKETS], 0.7, atol=1e-3)

        bad = _fake_env(ae.MAX_GAP_BUCKETS + 1)
        assert bad._finish_parallel()
        assert bad.error == "部分音频解码失败"
        assert not bad._ready[400:400 + ae.MAX_GAP_BUCKETS + 1].all()

    print("smoke_audio_envelope_cache OK")


if __name__ == "__main__":
    main()
