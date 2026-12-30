# -*- coding: utf-8 -*-
"""cohere-transcribe-2.0 (GGUF) 音视频 -> SRT 转写工具 [测试版]

设计要点
--------
1. 音视频统一交给 ffmpeg 转成 **16 kHz 单声道 float32 裸流**（-f f32le），
   不做 WAV 解析、不做重采样，transcribe.cpp 要的就是这个格式。
2. 一次 ``session.run()`` 喂完整段音频：transcribe.cpp 内部会自己在低能量点
   切成 <35 s 的小块再拼回来，词时间戳是**整段绝对时间**。
3. **中文/日文的词级时间戳会丢字**（实测 81 字只返回 71 字，标点也丢），
   而 ``result.text`` 是完整的。所以这里用 difflib 把词序列回溯对齐到
   ``text``，还原每个字符的时间，再按标点/停顿断句——文字用准确的 text，
   时间用词级时间戳。
4. 英文词级时间戳是完整的，直接按词断句。

用法
----
    python srt_tool.py video.mp4
    python srt_tool.py a.mp4 b.mkv c.m4a -o D:\\out -l zh
    python srt_tool.py video.mp4 --style verbatim --max-chars 20
    python srt_tool.py D:\\videos            # 目录 -> 批量
    python srt_tool.py video.mp4 --dump-text # 只打印全文，方便核对

环境：全部在这个工作目录的 .venv 里。
"""
from __future__ import annotations

import argparse
import array
import difflib
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from core import cohere_asr

try:
    import numpy as np
except Exception:
    np = None

BASE_DIR = Path(__file__).resolve().parent


def _asr_log(message):
    """写入统一日志，同时保留控制台输出。"""
    text = str(message)
    if text.startswith('[ASR] '):
        text = text[6:]
    try:
        from core import diag_log
        diag_log.log(text, 'ASR')
    except Exception:
        pass
    try:
        print(message)
    except Exception:
        pass

#DEFAULT_MODEL = str(BASE_DIR / 'cohere-transcribe-2.0-BF16.gguf') 
DEFAULT_MODEL = str(BASE_DIR / 'cohere-transcribe-2.0-Q8_0.gguf')

AUDIO_EXT = {'.mp4', '.mkv', '.mov', '.avi', '.flv', '.wmv', '.webm', '.ts',
             '.m4v', '.mpg', '.mpeg', '.wav', '.mp3', '.m4a', '.flac',
             '.aac', '.ogg', '.opus', '.wma'}
CJK_LANGS = {'zh', 'ja', 'yue'}
SUPPORTED_LANGS = {'en', 'fr', 'de', 'it', 'es', 'pt', 'el', 'nl', 'pl',
                   'zh', 'ja', 'ko', 'vi', 'ar'}
CJK_RE = re.compile(r'[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')
SENT_END = set('。！？!?.')
SOFT_END = set('，、；：,;:')
# 从句连接词：句子太长时在这些词前面断，比按字数硬切自然得多。
# 注意别把 for / to / with / as 这类介词放进来——它们和后面的名词绑在一起，
# 断在它们前面会得到 "…can do | for you" 这种半截句。
CLAUSE_WORDS = {
    'if', 'when', 'while', 'because', 'that', 'which', 'who', 'whom',
    'whose', 'where', 'after', 'before', 'though', 'although', 'unless',
    'until', 'since', 'but', 'and', 'so', 'or',
}
PUNCT_ONLY = re.compile(r'^[\s\W_]*$', re.UNICODE)

# --- 日语断句规则（参考 maijev 的 services/elevenlabs/srt_builder.py）--- #
# 小假名和长音符在正字法上绑在前一个字符上，绝不能出现在行首
JA_BOUND_KANA = set('ぁぃぅぇぉゃゅょっゎァィゥェォャュョッヮー')
# 断在这些助词之后比较自然（没有标点时的候补断点）
JA_PARTICLE_AFTER = set('をにへでとはがのもや')
# 这些字符/词作为一条字幕的开头会很难看（打分时扣分，不是硬性禁止）
JA_UNSAFE_START = {
    'を', 'に', 'へ', 'で', 'と', 'は', 'が', 'の', 'も', 'や', 'か',
    'な', 'ね', 'よ', 'ぞ', 'ぜ', 'わ', 'さ', 'し', 'て', 'だ',
    'です', 'ます',
}


ABBREV = {
    'mr', 'mrs', 'ms', 'dr', 'prof', 'st', 'jr', 'sr', 'vs', 'etc', 'inc',
    'ltd', 'fig', 'approx', 'dept', 'est', 'ave', 'blvd', 'rd',
}


def _ends_sentence(text: str) -> bool:
    """判断是否句末。英文的 '.' 要排除小数和缩写。"""
    if not text:
        return False
    last = text[-1]
    if last in '。！？!?':
        return True
    if last == '.':
        if len(text) >= 2 and text[-2].isdigit():
            return False                 # 3.14 / v1.2
        stem = text[:-1].strip()
        if len(stem) == 1 and stem.isalpha():
            return False                 # 人名首字母 J.
        if stem.lower() in ABBREV:
            return False                 # Mr. / Dr. / etc.
        return True
    return False


def _ends_soft(text: str) -> bool:
    return bool(text) and text[-1] in SOFT_END

KANA_RE = re.compile(r'[\u3040-\u30ff]')

CREATE_NO_WINDOW = 0x08000000 if os.name == 'nt' else 0


# --------------------------------------------------------------------------- #
# ffmpeg
# --------------------------------------------------------------------------- #
def find_ffmpeg() -> str:
    try:
        from ui.editor.clip_export import find_tool
        found = find_tool('ffmpeg')
        if found:
            return found
    except Exception:
        pass
    found = shutil.which('ffmpeg')
    if found:
        return found
    for cand in (r'D:\ffmpeg\bin\ffmpeg.exe',):
        if Path(cand).is_file():
            return cand
    raise SystemExit('找不到 ffmpeg，请把它放到 PATH 或 D:\\ffmpeg\\bin\\')


def extract_pcm(src: Path, pcm_path: Path, ffmpeg: str) -> float:
    """音频/视频 -> 16 kHz mono float32 LE 裸流；返回音频时长（秒）。"""
    cmd = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
           '-i', str(src), '-vn', '-ac', '1', '-ar', '16000',
           '-f', 'f32le', '-acodec', 'pcm_f32le', str(pcm_path)]
    started = time.time()
    try:
        src_size = src.stat().st_size
    except OSError:
        src_size = 0
    _asr_log(f'[ASR] FFmpeg 提取开始 file={src} size={src_size} ffmpeg={ffmpeg}')
    _asr_log('[ASR] FFmpeg cmd=' + ' '.join(str(x) for x in cmd))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding='utf-8', errors='replace',
                              creationflags=CREATE_NO_WINDOW, timeout=3600)
    except subprocess.TimeoutExpired:
        _asr_log(f'[ASR] FFmpeg 提取超时 {time.time() - started:.1f}s file={src}')
        raise
    elapsed = time.time() - started
    if proc.returncode != 0 or not pcm_path.is_file():
        err = (proc.stderr or '')[-500:]
        _asr_log(f'[ASR] FFmpeg 提取失败 rc={proc.returncode} {elapsed:.1f}s err={err!r}')
        raise RuntimeError('ffmpeg 提取音频失败：' + err)
    duration = pcm_path.stat().st_size / (16000 * 4)
    _asr_log(f'[ASR] FFmpeg 提取完成 {elapsed:.1f}s duration={duration:.1f}s pcm={pcm_path.stat().st_size}')
    return duration


def read_pcm(pcm_path: Path) -> array.array:
    pcm = array.array('f')
    pcm.frombytes(pcm_path.read_bytes())
    if sys.byteorder == 'big':
        pcm.byteswap()
    return pcm


# --------------------------------------------------------------------------- #
# 长音频：按能量最低点预切块（带重叠）
# --------------------------------------------------------------------------- #
def frame_levels(pcm, hop: float = 0.1):
    """每 hop 秒的 RMS 电平（dB），用来找最安静的切点。

    不用 ffmpeg silencedetect：有背景音乐的片子它经常报“静音 0 处”，
    但能量低谷永远存在。PCM 已经在内存里，顺便算掉，省一次解码。
    """
    step = int(16000 * hop)
    levels = []
    for i in range(0, len(pcm) - step, step):
        seg = pcm[i:i + step:4]              # 抽 1/4 样本足够
        if not seg:
            levels.append(-120.0)
            continue
        acc = 0.0
        for v in seg:
            acc += v * v
        rms = (acc / len(seg)) ** 0.5
        levels.append(20.0 * math.log10(rms + 1e-9))
    return levels, hop


def plan_cuts(levels, hop: float, duration: float, max_clip: float,
              search: float = 5.0, min_clip: float = 15.0,
              max_core: float | None = None):
    """在目标点 ±search 秒内挑能量最低的一帧作为切点。

    max_core 是核心段长度的硬上限（= 模型能吃的最长音频 - 2×重叠），
    用来保证喂给模型的音频不会超过模型内部的 35 秒切块阈值。
    """
    if duration <= max_clip:
        return [0.0, duration]
    if max_core is None:
        max_core = max_clip
    cuts = [0.0]
    pos = 0.0
    while duration - pos > max_clip:
        target = min(pos + max_clip, duration - 1.0)
        lo_t = max(pos + min_clip, target - search)
        hi_t = min(duration - 1.0, pos + max_core, target + search)
        lo, hi = int(lo_t / hop), min(int(hi_t / hop), len(levels))
        best_t, best_score = target, None
        for k in range(lo, hi):
            t = (k + 0.5) * hop
            # 距离惩罚：宁可稍微吵一点，也别离目标太远把段切得太短
            score = levels[k] + 0.8 * abs(t - target)
            if best_score is None or score < best_score:
                best_score, best_t = score, t
        if best_t <= pos + min_clip:
            best_t = target
        best_t = min(best_t, pos + max_core)
        cuts.append(best_t)
        pos = best_t
    cuts.append(duration)
    return cuts


def plan_spans(cuts, duration: float, overlap: float):
    """返回 [(audio_start, audio_end, core_start, core_end), ...]

    audio_* 是喂给模型的音频范围（左右各带 overlap 秒上下文），
    core_* 是这一段真正负责的时间区间——重叠区的词只用来帮忙对齐，
    不重复收进字幕。
    """
    cores = [(cuts[i], cuts[i + 1]) for i in range(len(cuts) - 1)]
    spans = []
    for a, b in cores:
        spans.append((max(0.0, a - overlap), min(duration, b + overlap), a, b))
    return spans


def slice_pcm(pcm: array.array, start: float, end: float) -> array.array:
    """按秒切 PCM（已经在内存里，直接按样本切片，不用再解码一遍）。"""
    a = max(0, int(round(start * 16000)))
    b = min(len(pcm), int(round(end * 16000)))
    return pcm[a:b]


def quiet_point(pcm: array.array, target: float, window: float = 2.0) -> float:
    """在 target ± window 秒内找能量最低点，用作二分重试的切点。"""
    a = max(0, int((target - window) * 16000))
    b = min(len(pcm), int((target + window) * 16000))
    step = 800                              # 50 ms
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


# --------------------------------------------------------------------------- #
# 词 -> 单元（带时间戳的最小断句单位）
# --------------------------------------------------------------------------- #
def _norm(text: str) -> str:
    """只去空白、保留标点：用来判断词序列是否完整（丢字**或丢标点**都算不完整）。"""
    return re.sub(r'\s+', '', text or '')


def _is_cjk_text(text: str) -> bool:
    return bool(CJK_RE.search(text or ''))


def word_units(result):
    """词级时间戳完整时，直接用词当单元。"""
    words = [w for w in (getattr(result, 'words', None) or [])
             if str(getattr(w, 'text', '') or '').strip()]
    if not words:
        return []
    units = []
    for w in words:
        units.append({'text': str(w.text).strip(),
                      't0': getattr(w, 't0_ms', 0) / 1000.0,
                      't1': getattr(w, 't1_ms', 0) / 1000.0})
    return units


def char_units_from_alignment(result):
    """词级时间戳丢字时，把 text 的每个字符对齐回词时间去重建时间轴。

    返回 [{'text': 字符, 't0':.., 't1':..}]，'' 表示这是空格。
    """
    text = str(getattr(result, 'text', '') or '')
    words = [w for w in (getattr(result, 'words', None) or [])
             if str(getattr(w, 'text', '') or '')]
    if not text or not words:
        return []

    # 把词展开成字符时间
    chars, times = [], []
    for w in words:
        label = str(w.text)
        t0 = getattr(w, 't0_ms', 0) / 1000.0
        t1 = getattr(w, 't1_ms', 0) / 1000.0
        for ch in label:
            chars.append(ch)
            times.append((t0, t1))

    joined = ''.join(chars)
    sm = difflib.SequenceMatcher(None, joined, text, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            for k in range(i2 - i1):
                out.append({'text': text[j1 + k],
                            't0': times[i1 + k][0],
                            't1': times[i1 + k][1]})
        elif tag in ('replace', 'insert'):
            n = j2 - j1
            if i1 < len(times):
                t0, t1 = times[i1]
            elif out:
                t0 = t1 = out[-1]['t1']
            else:
                t0 = t1 = 0.0
            span = max(t1 - t0, 1e-3) / max(n, 1)
            for k in range(n):
                out.append({'text': text[j1 + k],
                            't0': t0 + span * k,
                            't1': t0 + span * (k + 1)})
        # tag == 'delete'：词里有、text 里没有的字符，丢弃
    return out


def segment_units(result):
    """没有词时间戳时的兜底：把整段文本按标点切开，时间按字数比例分配。

    只有 10 来秒的段才会走到这里，比例分配误差在可接受范围内，
    总比一条字幕横跨 14 秒强。
    """
    out = []
    for seg in (getattr(result, 'segments', None) or []):
        body = str(getattr(seg, 'text', '') or '').strip()
        if not body:
            continue
        t0 = seg.t0_ms / 1000.0
        t1 = max(seg.t1_ms / 1000.0, t0 + 0.5)
        parts = [p for p in re.split(r'(?<=[。！？!?])|(?<=[、，,])', body)
                 if p.strip()]
        if len(parts) <= 1:
            out.append({'text': body, 't0': t0, 't1': t1})
            continue
        total = sum(len(p) for p in parts) or 1
        cursor = t0
        for part in parts:
            share = (t1 - t0) * len(part) / total
            out.append({'text': part.strip(), 't0': cursor,
                        't1': cursor + share})
            cursor += share
    return out


def build_units(result):
    """返回 (units, mode)。mode: word / char / segment / none"""
    units = word_units(result)
    text = str(getattr(result, 'text', '') or '').strip()
    if units and _norm(''.join(u['text'] for u in units)) == _norm(text):
        return units, 'word'
    chars = char_units_from_alignment(result)
    if chars:
        return chars, 'char'
    segs = segment_units(result)
    if segs:
        return segs, 'segment'
    return [], 'none'


# --------------------------------------------------------------------------- #
# 单元 -> 字幕条
# --------------------------------------------------------------------------- #
def _last_alnum(text: str) -> str:
    for ch in reversed(text):
        if ch.isalnum():
            return ch
    return ''


def join_units(units, cjk=False) -> str:
    """拼字幕文本，按每个单元自己的模式处理（同一文件里可能混着两种）。

    - char 模式：单元就是 ``result.text`` 里的字符，原样拼接，text 自带正确空格。
    - word 模式：英文词间补空格，中文/日文直接连；标点紧贴前文。
    """
    out = ''
    for unit in units:
        body = unit['text']
        if not body:
            continue
        if not out:
            out = body
            continue
        if unit.get('mode') == 'char':
            out += body                      # 字符级：text 里空格已还原
            continue
        first = body[0]
        prev = _last_alnum(out)
        if first in '.,!?;:%\')]}，。！？；：、':
            out += body                      # 标点紧贴前面
        elif (prev.isascii() and prev.isalnum()
              and first.isascii() and first.isalnum()
              and not (prev.isdigit() and first.isdigit())):
            out += ' ' + body                # 英文词间空格（数字串不拆）
        else:
            out += body                      # 中文/日文/数字 直接连
    return out.strip()


def _unsafe_start(text: str) -> bool:
    """这条字幕以助词/小假名/标点开头就算难看。"""
    if not text:
        return True
    first = text[0]
    if first in JA_BOUND_KANA or first in SOFT_END or first in SENT_END:
        return True
    if first in JA_UNSAFE_START:
        return True
    return any(len(w) > 1 and text.startswith(w) for w in JA_UNSAFE_START)


def _cue_break_score(units, k: int, target: int, cjk: bool):
    """给「在第 k 个单元前断开」打分，越高越好（参考 maijev 的换行打分）。"""
    line1 = join_units(units[:k], cjk)
    line2 = join_units(units[k:], cjk)
    if not line1 or not line2:
        return None

    score = 0.0
    last, first = line1[-1], line2[0]
    ends_clause = last in SENT_END or last in SOFT_END

    if not ends_clause and _unsafe_start(line2):
        score -= 50.0                      # 行首是助词/小假名/标点
    shorter = min(len(line1), len(line2))
    if shorter <= 2:
        score -= 30.0
    elif shorter <= 4:
        score -= 6.0
    if last.isascii() and last.isalnum() and first.isascii() and first.isalnum():
        score -= 80.0                      # 别把 12345 之类切开
    # 同一个词内部的相邻字符不要切开（时间几乎相接）
    if units[k]['t0'] - units[k - 1]['t1'] < 0.06:
        score -= 100.0
    # 小假名/长音不能结尾（っ 表示促音，必须跟着后一个字）
    if last in JA_BOUND_KANA:
        score -= 60.0
    # と + い/っ 是「という / といって」，切开会把引用句拦腰截断
    if last == 'と' and first in 'いっ':
        score -= 60.0

    if last in SENT_END:
        score += 40.0
    elif last in SOFT_END:
        score += 30.0
    elif last in JA_PARTICLE_AFTER:
        score += 15.0

    score -= abs(len(line1) - target) * 1.0
    return score


def _best_break(units, target: int, cjk: bool, blocked=None):
    """在 units 里挑一个最自然的断点，返回下标；找不到返回 None。"""
    if len(units) < 2:
        return None
    lo = max(1, target // 2)
    best_k, best_score = None, None
    for k in range(lo, len(units)):
        if blocked and k in blocked:
            continue
        score = _cue_break_score(units, k, target, cjk)
        if score is None:
            continue
        if best_score is None or score > best_score:
            best_k, best_score = k, score
    return best_k


EN_UNSAFE_START = {
    'a', 'an', 'the', 'to', 'of', 'in', 'for', 'with', 'at', 'on', 'by',
    'from', 'as', 'is', 'are', 'was', 'were', 'be', 'been', 'being',
    'and', 'or', 'but', 'that', 'which', 'who', 'whom', 'whose',
}


def _best_english_break(units, target: int, blocked=None):
    """英语长句断点：优先标点、连词、停顿，其次左右长度平衡。"""
    n = len(units)
    if n < 2:
        return None
    best_k, best_score = None, None
    total = sum(len(u['text']) for u in units) + max(0, n - 1)
    for k in range(1, n):
        if blocked and k in blocked:
            continue
        left = join_units(units[:k], False)
        right = join_units(units[k:], False)
        llen, rlen = len(left), len(right)
        if not left or not right:
            continue
        if llen < max(12, target // 3) or rlen < max(12, target // 3):
            continue

        score = 0.0
        gap = float(units[k]['t0']) - float(units[k - 1]['t1'])
        if gap > 0:
            score += min(gap, 0.6) * 10.0
        if left.rstrip().endswith(('.', '!', '?')):
            score += 30.0
        elif left.rstrip().endswith((',', ';', ':')):
            score += 16.0

        first = right.lstrip().split(None, 1)[0].strip('.,!?;:').lower()
        if first in CLAUSE_WORDS:
            score += 18.0
        elif first in EN_UNSAFE_START:
            score -= 24.0

        # 不要切在 "because | in" / "the | long" 这种半截位置
        left_last = left.rstrip().split(None, 1)[-1].lower()
        if left_last in {'because', 'although', 'though', 'if', 'when',
                         'that', 'which', 'who', 'where', 'since'}:
            score -= 18.0

        score -= abs(llen - target) * 0.8
        score -= abs(llen - rlen) * 0.35
        # 尽量接近整句一半，避免 70/20 这种极不平衡切法
        score -= abs(llen - total / 2) * 0.25
        if best_score is None or score > best_score:
            best_k, best_score = k, score
    return best_k


_EN_NUMBER = re.compile(
    r'[+-]?\d+(?:[.,:]\d+)*(?:\s*(?:%|fps|px|mm|cm|km|kg|GB|MB|ms|s))?',
    re.IGNORECASE)
_EN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-_.'’][A-Za-z0-9]+)*")
_QUOTE_PAIRS = {'"': '"', '“': '”', '‘': '’', '「': '」', '『': '』'}


def _quote_spans(text):
    spans = []
    stack = []
    for i, ch in enumerate(text):
        if ch in ('"', "'") and i and i + 1 < len(text):
            left, right = text[i - 1], text[i + 1]
            if left.isascii() and left.isalnum() and right.isascii() and right.isalnum():
                continue
        if stack and ch == stack[-1]:
            start = stack.pop()
            spans.append((start, i + 1))
        elif ch in _QUOTE_PAIRS:
            stack.append(_QUOTE_PAIRS[ch])
    return spans


def _english_blocked_boundaries(units):
    text = join_units(units, False)
    if not text:
        return set()
    blocked_spans = []
    for pattern in (_EN_NUMBER, _EN_WORD):
        for match in pattern.finditer(text):
            if match.end() - match.start() > 1:
                blocked_spans.append((match.start() + 1, match.end()))
    blocked_spans.extend((a + 1, b - 1) for a, b in _quote_spans(text) if b - a > 2)
    blocked = set()
    for k in range(1, len(units)):
        offset = len(join_units(units[:k], False))
        if any(a < offset < b for a, b in blocked_spans):
            blocked.add(k)
    return blocked


_JP_TOKEN_CACHE = {}


def _jp_allowed_offsets(text):
    """Sudachi token 的字符边界；服务不可用时返回 None。"""
    if not text or not KANA_RE.search(text):
        return None
    cached = _JP_TOKEN_CACHE.get(text)
    if cached is not None:
        return cached if cached != () else None
    try:
        from core import jp_ruby
        tokens = jp_ruby.sentence_readings(text)
    except Exception:
        tokens = []
    if not tokens:
        _JP_TOKEN_CACHE[text] = ()
        return None
    allowed = {0, len(text)}
    for token in tokens:
        try:
            start = int(token.get('start', -1))
            end = int(token.get('end', -1))
        except (TypeError, ValueError):
            continue
        if 0 <= start <= len(text):
            allowed.add(start)
        if 0 <= end <= len(text):
            allowed.add(end)
    if len(allowed) <= 2:
        _JP_TOKEN_CACHE[text] = ()
        return None
    if len(_JP_TOKEN_CACHE) > 2048:
        _JP_TOKEN_CACHE.clear()
    _JP_TOKEN_CACHE[text] = frozenset(allowed)
    return _JP_TOKEN_CACHE[text]


def _blocked_boundaries(units, cjk):
    if cjk:
        return set()
    return _english_blocked_boundaries(units)
    text = join_units(units, True)
    allowed = _jp_allowed_offsets(text)
    if not allowed:
        return set()
    blocked = set()
    for k in range(1, len(units)):
        if len(join_units(units[:k], True)) not in allowed:
            blocked.add(k)
    return blocked


def _short_tail_len(units, start, cjk, limit=12):
    """从 start 起看下一句是否很短（如 ", George."）。"""
    if start >= len(units):
        return 0
    picked = []
    prev_end = None
    for unit in units[start:start + limit]:
        if prev_end is not None and unit['t0'] - prev_end > 0.8:
            break
        picked.append(unit)
        prev_end = unit['t1']
        if _ends_sentence(unit['text']):
            break
    return len(join_units(picked, cjk))


def units_to_cues(units, cjk=False, max_chars=None, max_dur=6.0,
                  max_gap=0.8, min_dur=0.8, mode='sentence'):
    """断句。

    mode='sentence'（默认）：一句话一条字幕。只有句末标点才收尾；超过软上限
        时优先在逗号或从句连接词（if / when / that / but …）前面断，实在没有
        断点才硬切。适合学习/对轴，不会把半句扔到下一行。
    mode='line'：传统字幕规格，到 max_chars 就在标点附近收尾。
    """
    soft_ratio = 0.6 if mode == 'line' else 0.75
    clause_mode = (mode != 'line')

    if max_chars is None:
        if mode == 'line':
            soft, hard = (18, 26) if cjk else (42, 54)
        else:
            soft, hard = (24, 34) if cjk else (58, 88)
    else:
        soft = max(4, int(max_chars))
        hard = int(soft * 1.3) + 2

    def text_of(items):
        return join_units(items, cjk)

    cues, cur = [], []

    def emit(items):
        text = text_of(items)
        if not text:
            return
        start = items[0]['t0']
        end = max(items[-1]['t1'], start + min_dur)
        cues.append({'start': start, 'end': end, 'text': text})

    def flush():
        if cur:
            emit(cur)
            cur.clear()

    i = 0
    while i < len(units):
        unit = units[i]
        body = unit['text']
        if not cur:
            cur.append(unit)
            i += 1
            continue

        gap = unit['t0'] - cur[-1]['t1']
        length = len(text_of(cur))
        span = unit['t1'] - cur[0]['t0']
        prev_text = cur[-1]['text']

        if gap > max_gap or span > max_dur:
            flush()
            continue
        if _ends_soft(prev_text) and length >= soft * soft_ratio:
            # 英语逗号后只剩 "George." 这类短尾巴时不要单独成条。
            if not cjk and _short_tail_len(units, i, cjk) <= 12:
                pass
            else:
                flush()
                continue
        if clause_mode and length >= soft and body.lower().strip('.,!?') in CLAUSE_WORDS:
            flush()
            continue

        cur.append(unit)
        i += 1
        length = len(text_of(cur))
        if _ends_sentence(body):
            # 英语整句以句号收尾时，若已经超过硬上限，先按连词/标点切开，
            # 否则会直接输出一条 90+ 字符的长字幕。
            if (not cjk and length > hard and len(cur) >= 4):
                k = _best_english_break(cur, soft,
                                        _blocked_boundaries(cur, False))
                if k and 0 < k < len(cur):
                    emit(cur[:k])
                    del cur[:k]
            if clause_mode or length >= soft * 0.35:
                flush()
        elif _ends_soft(body) and length >= soft * soft_ratio:
            if not cjk and _short_tail_len(units, i, cjk) <= 12:
                pass
            else:
                flush()
        elif length >= hard:
            # 到硬上限了。日语/中文：在候选断点里挑最自然的（助词、词边界）；
            # 英文没有对应的正字法规则，直接收尾，保持原有行为。
            blocked = _blocked_boundaries(cur, cjk)
            k = (_best_break(cur, soft, cjk, blocked) if cjk
                 else _best_english_break(cur, soft, blocked))
            if k and 0 < k < len(cur):
                emit(cur[:k])
                del cur[:k]
            else:
                flush()

    flush()

    # 收尾：去重叠、丢掉纯标点条
    fixed = []
    for cue in cues:
        if not cue['text'].strip(' .,;:，。；：'):
            continue
        if fixed and cue['start'] < fixed[-1]['end']:
            prev = fixed[-1]
            prev['end'] = max(prev['start'] + 0.2,
                              min(prev['end'], cue['start'] - 0.02))
        fixed.append(cue)
    return fixed


def split_long_cues(cues, max_dur=6.0, max_chars=18):
    """兜底：整段只有一条词级单元时，会把十几秒塞进一条字幕。

    超过 max_dur 的条按标点/字数再切，时间按字数比例分配。
    """
    out = []
    for cue in cues:
        text = cue['text']
        dur = cue['end'] - cue['start']
        if dur <= max_dur and len(text) <= max_chars * 1.6:
            out.append(cue)
            continue

        pieces, cur = [], ''
        for part in re.split(r'(?<=[。！？!?.])|(?<=[，,、；;：:])', text):
            if not part:
                continue
            if cur and len(cur) + len(part) > max_chars:
                pieces.append(cur)
                cur = part
            else:
                cur += part
        if cur:
            pieces.append(cur)
        if len(pieces) <= 1:
            step = max(1, min(max_chars, len(text)))
            pieces = [text[i:i + step] for i in range(0, len(text), step)]

        total = sum(len(p) for p in pieces) or 1
        cursor = cue['start']
        for part in pieces:
            share = dur * len(part) / total
            out.append({'start': cursor, 'end': cursor + share,
                        'text': part.strip()})
            cursor += share
    return out


LEAD_PUNCT = re.compile(r'^[!?！？。、，,.;；：:]+')


def fix_leading_punctuation(cues):
    """模型偶尔把 ``!`` ``?`` 当成独立 token 吐到下一句开头。

    例如上一条是「なに」，下一条是「?違うよ」——这个问号其实属于上一句。
    能挪就挪回上一条末尾；上一条已经以句末标点结尾、或者这是第一条，就直接丢掉。
    """
    for i, cue in enumerate(cues):
        text = cue['text']
        match = LEAD_PUNCT.match(text)
        if not match:
            continue
        lead = match.group(0)
        rest = text[match.end():].strip()
        if i > 0:
            prev = cues[i - 1]
            prev_text = prev['text'].rstrip()
            if prev_text and prev_text[-1] not in SENT_END and lead[0] in '!?！？':
                prev['text'] = prev_text + lead[0]
        cue['text'] = rest
    return [c for c in cues if c['text'].strip()]


def snap_cue_starts_to_onset(cues, pcm, cjk=False):
    """句首提前落在静音里时，吸附到后面的真实起音前 0.1 秒。

    只有“句首后先出现静音、再出现语音”才移动，避免连续语音里乱调。
    """
    if not cues or not len(pcm):
        return cues
    levels, hop = frame_levels(pcm, hop=0.05)
    if not levels:
        return cues
    ordered = sorted(levels)
    p20 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.20))]
    threshold = min(-30.0, max(-50.0, p20 + 6.0))
    out = sorted(cues, key=lambda c: float(c['start']))
    for index, cue in enumerate(out):
        if index == 0:
            continue
        prev = out[index - 1]
        a = float(cue['start'])
        gap = a - float(prev['end'])
        if gap > 0.8:
            continue
        # 句首已经在说话、且与前一句有明显间隔时，不要因为句中停顿往后吸。
        try:
            ai = max(0, min(len(levels) - 1, int(a / hop)))
            start_level = levels[ai]
        except Exception:
            start_level = -120.0
        if start_level > threshold and gap > 0.10:
            continue
        first = max(0, int((a - 0.05) / hop))
        last = min(len(levels), int((a + 1.2) / hop))
        quiet = False
        onset = None
        for i in range(first, last):
            if levels[i] <= threshold:
                quiet = True
                continue
            if quiet:
                onset = i * hop
                break
        if onset is None:
            continue
        shift = onset - a
        if 0.15 <= shift <= 1.0:
            new_start = max(float(prev['end']) + 0.01, onset - 0.10)
            if new_start < float(cue['end']) - 0.2:
                cue['start'] = round(new_start, 3)
    return out


def normalize_cue_timings(cues, pcm):
    """日语最终时间轴校正：起点后移、句尾静音回缩，均保守处理。"""
    if not cues or not len(pcm):
        return cues
    levels, hop = frame_levels(pcm, hop=0.05)
    if not levels:
        return cues
    ordered = sorted(levels)
    p20 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.20))]
    threshold = min(-30.0, max(-50.0, p20 + 6.0))
    out = sorted(cues, key=lambda c: float(c['start']))

    def level_at(t):
        i = int(t / hop)
        return levels[i] if 0 <= i < len(levels) else -120.0

    for index, cue in enumerate(out):
        a, b = float(cue['start']), float(cue['end'])
        # 起点：只有先静音后起音，才后移到起音前 0.1 秒。
        if level_at(a) <= threshold:
            first = max(0, int(a / hop))
            last = min(len(levels), int((a + 1.2) / hop))
            quiet = False
            onset = None
            for i in range(first, last):
                if levels[i] <= threshold:
                    quiet = True
                elif quiet:
                    onset = i * hop
                    break
            if onset is not None and 0.15 <= onset - a <= 1.0:
                cue['start'] = round(max(a, onset - 0.10), 3)
                a = cue['start']
        # 终点：后面有明确静音，且当前终点深入静音时才回缩。
        last_speech = None
        for t in [b - i * 0.05 for i in range(0, 17)]:
            if t <= a:
                break
            if level_at(t) > threshold:
                last_speech = t
                break
        if last_speech is not None and b - last_speech >= 0.30:
            tail = level_at(last_speech + 0.20)
            if tail <= threshold:
                cue['end'] = round(min(b, last_speech + 0.15), 3)
        nxt = out[index + 1] if index + 1 < len(out) else None
        if nxt is not None and cue['end'] > nxt['start'] - 0.02:
            cue['end'] = round(max(cue['start'] + 0.2, nxt['start'] - 0.02), 3)
        if index > 0 and cue['start'] < out[index - 1]['end'] + 0.01:
            cue['start'] = round(out[index - 1]['end'] + 0.01, 3)
    return out


# --------------------------------------------------------------------------- #
# 英语时间轴后处理（移植自字幕精校工具 cohere-asr 的 build_lines / snap_cues）
# --------------------------------------------------------------------------- #
_EN_SPLIT_AFTER = "。！？.!?；;，,、"
_EN_SENT_END = "。！？.!?…"
_EN_CLOSE_QUOTES = "\"'”’)）]】"
_EN_ABBREV = {
    "mr", "mrs", "ms", "dr", "jr", "sr", "st", "dept", "vs", "etc", "inc", "ltd", "co",
    "prof", "rev", "hon", "gen", "sgt", "capt", "lt", "gov", "rep", "sen", "apt", "ave",
    "blvd", "mt", "ft", "hr", "min", "sec", "no", "jan", "feb", "mar", "apr", "jun",
    "jul", "aug", "sep", "oct", "nov", "dec",
}
_EN_MAX_WORDS = 12
_EN_MIN_WORDS = 3
_EN_MAX_CUE_SECONDS = 8.0
_EN_CONJ = {
    "and", "or", "but", "so", "yet", "for", "nor", "if", "then", "when", "where",
    "while", "because", "since", "as", "until", "before", "after", "though",
    "although", "that", "which", "who", "whom", "whose", "however", "ever",
    "just", "still", "even", "instead", "otherwise", "meanwhile",
}
_EN_DANGLING = {
    "a", "an", "the", "and", "or", "but", "nor", "so", "yet", "for", "of", "to", "in",
    "on", "at", "by", "with", "from", "as", "than", "that", "into", "onto", "upon",
    "over", "under", "about", "through", "between", "among", "during", "before",
    "after", "while", "my", "your", "his", "her", "its", "our", "their", "this",
    "these", "those", "is", "am", "are", "was", "were", "be", "been", "being", "do",
    "does", "did", "have", "has", "had", "will", "would", "can", "could", "shall",
    "should", "may", "might", "must", "not", "no", "very", "quite", "just", "like",
    "including",
}
_EN_PHRASE_START = _EN_CONJ | {
    "through", "including", "across", "around", "along", "within", "without",
    "despite", "about", "for", "from", "with", "in", "on", "at", "by", "as", "of",
}


def detect_silences(pcm, sr=16000, win=0.02, min_gap=0.16, drop_db=30.0):
    """Return silence spans; mirrors the subtitle tool used for English timing."""
    if np is None or not len(pcm):
        return []
    audio = np.asarray(pcm, dtype=np.float32)
    n = int(sr * win)
    m = len(audio) // n
    if m <= 0:
        return []
    frames = audio[:m * n].reshape(m, n)
    rms = np.sqrt((frames.astype(np.float32) ** 2).mean(axis=1)) + 1e-9
    db = 20 * np.log10(rms)
    thr = np.percentile(db, 92) - drop_db
    quiet = db < thr
    out, start = [], None
    for i, q in enumerate(quiet):
        if q and start is None:
            start = i
        elif not q and start is not None:
            if (i - start) * win >= min_gap:
                out.append((start * win, i * win))
            start = None
    if start is not None and (m - start) * win >= min_gap:
        out.append((start * win, m * win))
    return out


def snap_cues(cues, silences, tol=0.9):
    """Snap cue edges to pauses, but never cut the first/last spoken word.

    A naive nearest-pause snap moves a cue start forward when a short pause
    follows its first word (e.g. "Daddy, | pause | it's..."), cutting "Daddy".
    Only use a pause for the start when the cue starts inside it, or the pause
    ends before the cue start; similarly only trim an end when it is inside a
    pause. Never extend a cue into a later pause.
    """
    if not silences:
        return cues
    prev_end = -1.0
    for c in cues:
        start, end = c["start"], c["end"]
        first_word = c.get("_first_word_start", start)
        last_word = c.get("_last_word_end", end)
        start_cands = []
        for s, e in silences:
            if e < prev_end - 0.01:
                continue
            starts_in_pause = (s <= start + 0.20 and e > start
                               and e - s >= 0.30)
            if e > first_word + 0.05 and not starts_in_pause:
                continue
            if starts_in_pause or s <= start <= e or (e <= start and start - e <= tol):
                start_cands.append((abs(e - start), e))
        if start_cands:
            c["start"] = min(start_cands)[1]
        if c["start"] < prev_end:
            c["start"] = prev_end
        end_cands = []
        for s, e in silences:
            if s < last_word - 0.05 or s < c["start"]:
                continue
            if s <= end <= e:
                end_cands.append((abs(end - s), s))
            elif end < s and s - end <= tol:
                end_cands.append((abs(s - end), s))
        if end_cands:
            c["end"] = min(end_cands)[1]
        if c["end"] <= c["start"] + 0.15:
            c["end"] = c["start"] + 0.6
        prev_end = c["end"]
    for cur, nxt in zip(cues, cues[1:]):
        if cur["end"] > nxt["start"] - 0.01:
            cur["end"] = max(cur["start"] + 0.2, nxt["start"] - 0.01)
    return cues


def _en_trim(word):
    while word and word[-1] in _EN_CLOSE_QUOTES:
        word = word[:-1]
    return word


def _en_is_abbrev(piece):
    word = piece.strip().strip('"\')]}”’').lower()
    if re.fullmatch(r"([a-z]\.)+", word):
        return True
    return word.rstrip(".") in _EN_ABBREV


def _en_join(words):
    return " ".join(w["text"].strip() for w in words if w["text"].strip()).strip()


def _en_boundary_cost(words, i, j):
    if j >= len(words):
        return 0.0
    prev = _en_trim(words[j - 1]["text"].strip())
    nxt = words[j]["text"].strip()
    gap = words[j]["timestamp"][0] - words[j - 1]["timestamp"][1]
    cost = -min(gap, 0.5) * 3
    if prev[-1:] in _EN_SPLIT_AFTER:
        cost -= 1.5
    last = prev.lower().strip(",.;:!?\"'”’")
    nxt_l = nxt.lower().strip(",.;:!?\"'”’")
    if last in _EN_DANGLING:
        cost += 4.0
    if nxt_l == "of":
        cost += 5.0
    elif nxt_l in _EN_PHRASE_START:
        cost -= 3.0
    if nxt_l == "since" and last == "ever":
        cost += 4.0
    return cost


def _en_split_overlong(group):
    text = _en_join(group)
    if len(text.split()) <= _EN_MAX_WORDS or len(group) < 2:
        return [group]
    words = [w for w in group if w["text"].strip()]
    n = len(words)
    best = [float("inf")] * (n + 1)
    back = [-1] * (n + 1)
    best[0] = 0.0
    for j in range(1, n + 1):
        acc = 0
        for i in range(j - 1, -1, -1):
            acc += 1
            if acc > _EN_MAX_WORDS:
                break
            cost = best[i] + 3.5 + (_EN_MAX_WORDS - acc) * 0.04
            if acc < _EN_MIN_WORDS:
                cost += 50.0
            cost += _en_boundary_cost(words, i, j)
            if cost < best[j]:
                best[j] = cost
                back[j] = i
        if back[j] < 0:
            back[j] = j - 1
            best[j] = best[j - 1] + 100.0
    cut, out = n, []
    while cut > 0:
        out.append(words[back[cut]:cut])
        cut = back[cut]
    out.reverse()
    return out


def _en_split_duration(group):
    dur = group[-1]["timestamp"][1] - group[0]["timestamp"][0]
    if dur <= _EN_MAX_CUE_SECONDS or len(group) < 2:
        return [group]
    n = len(group)
    best, best_gap = n // 2, -1.0
    for i in range(max(1, int(n * 0.25)), min(n - 1, int(n * 0.75) + 1)):
        gap = group[i]["timestamp"][0] - group[i - 1]["timestamp"][1]
        if gap > best_gap:
            best, best_gap = i, gap
    return _en_split_duration(group[:best]) + _en_split_duration(group[best:])


def english_words_from_units(units):
    """Convert word/char units to word-like units for English post-processing.

    Some audio pieces fall back to character alignment when the word text
    does not exactly match result.text; grouping characters by whitespace
    preserves their timestamps and still lets build_english_lines work.
    """
    out, chars = [], []

    def flush():
        if not chars:
            return
        text = ''.join(ch for ch, _t0, _t1 in chars).strip()
        if text:
            out.append({'text': text,
                        'timestamp': (min(x[1] for x in chars),
                                      max(x[2] for x in chars))})
        chars.clear()

    for unit in units:
        mode = unit.get('mode')
        text = str(unit.get('text') or '')
        t0, t1 = unit.get('t0', 0.0), unit.get('t1', 0.0)
        if mode == 'char':
            for ch in text:
                if ch.isspace():
                    flush()
                else:
                    chars.append((ch, t0, t1))
        elif mode == 'word':
            flush()
            text = text.strip()
            if text:
                out.append({'text': text, 'timestamp': (t0, t1)})
        else:
            return []
    flush()
    return out


def build_english_lines(words, silences=None):
    """Sentence grouping + silence-aware splitting used by the external tool."""
    if not words:
        return []
    silences = silences or []

    def has_pause(a, b):
        for s, e in silences:
            if e - s >= 0.3 and s >= a - 0.06 and e <= b + 0.06:
                return True
        return False

    groups, cur = [], []
    for w in words:
        t = w["text"].strip()
        if not t:
            continue
        if cur:
            prev_text = _en_join(cur)
            gap = w["timestamp"][0] - cur[-1]["timestamp"][1]
            tail = prev_text.split()[-1].lower().strip(",.;:!?\"'”’") if prev_text else ""
            blocked = tail in _EN_DANGLING
            if not blocked and len(prev_text) >= 10 and (has_pause(cur[-1]["timestamp"][1], w["timestamp"][0]) or gap >= 0.6):
                groups.append(cur)
                cur = []
        cur.append(w)
        last = _en_trim(t)
        if last and last[-1] in _EN_SENT_END and len(_en_join(cur)) >= 8:
            if last[-1] != "." or not _en_is_abbrev(last):
                groups.append(cur)
                cur = []
    if cur:
        groups.append(cur)

    split = []
    for group in groups:
        for part in _en_split_overlong(group):
            split.extend(_en_split_duration(part))

    merged = []
    for group in split:
        if merged:
            prev = merged[-1]
            ptxt, gtxt = _en_join(prev), _en_join(group)
            if (
                len(gtxt.split()) <= _EN_MIN_WORDS
                and len(ptxt.split()) + len(gtxt.split()) <= _EN_MAX_WORDS
                and group[0]["timestamp"][0] - prev[-1]["timestamp"][1] < 0.8
                and _en_trim(ptxt)[-1:] not in _EN_SENT_END
            ):
                merged[-1] = prev + group
                continue
        merged.append(group)

    return [
        {"start": g[0]["timestamp"][0], "end": g[-1]["timestamp"][1],
         "text": _en_join(g),
         "_first_word_start": g[0]["timestamp"][0],
         "_last_word_end": g[-1]["timestamp"][1]}
        for g in merged
    ]


def merge_orphans(cues, cjk=False, min_chars=None):
    """把“。”这种只剩标点、或极短的碎片并到上一条。"""
    if min_chars is None:
        min_chars = 4 if cjk else 8
    out = []
    for cue in cues:
        body = cue['text'].strip()
        if out and (len(body) <= 2 or PUNCT_ONLY.match(body)):
            prev = out[-1]
            prev['text'] = (prev['text'].rstrip('..,，。') + body)
            prev['end'] = max(prev['end'], cue['end'])
            continue
        out.append(cue)
    return out


# --------------------------------------------------------------------------- #
# SRT
# --------------------------------------------------------------------------- #
def fmt_ts(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def write_srt(cues, path: Path) -> None:
    lines = []
    for i, cue in enumerate(cues, 1):
        lines.append(str(i))
        lines.append(f"{fmt_ts(cue['start'])} --> {fmt_ts(cue['end'])}")
        lines.append(cue['text'])
        lines.append('')
    path.write_text('\n'.join(lines), encoding='utf-8')


# --------------------------------------------------------------------------- #
# 引擎
# --------------------------------------------------------------------------- #
class Engine:
    """一次加载模型，多文件复用。"""

    def __init__(self, model: str, backend: str = 'auto'):
        import transcribe_cpp
        self._tc = transcribe_cpp
        self.model = None
        self.backend = ''
        attempts = [backend] if backend != 'auto' else ['cuda', 'cpu']
        last = None
        started = time.time()
        for cand in attempts:
            try:
                self.model = transcribe_cpp.Model(model, backend=cand)
                self.backend = str(getattr(self.model, 'backend', cand))
                break
            except Exception as exc:
                last = exc
                print(f'  [load] {cand} 失败：{exc}')
        if self.model is None:
            raise SystemExit(f'模型加载失败：{last}')
        print(f'模型   : {Path(model).name}')
        print(f'版本   : transcribe_cpp {transcribe_cpp.__version__} '
              f'(native {transcribe_cpp.native_version()})')
        print(f'后端   : {self.backend}  加载 {time.time() - started:.2f} s')
        self.session = self.model.session()

    def transcribe(self, pcm, language=None, style='clean',
                   timestamps='word'):
        return self.session.run(pcm, language=language,
                                transcript_style=style,
                                timestamps=timestamps)

    def transcribe_piece(self, pcm, language=None, style='clean'):
        """识别一段音频，并处理 auto 模式下中日文时间戳退化的问题。

        上游已知问题比文档写的更糟：``language=None`` 时中日文词级时间戳
        可能退化成**一整个词**（实测 32 s 的中文只返回 1 个词，显式 -l zh
        则有 25 个），字幕时间就只能按字数比例瞎分。这里检测到话就按文字
        脚本（有假名=ja，否则=zh）重跑一次显式语言。
        """
        result = self.transcribe(pcm, language=language, style=style)
        note = ''
        if language is None:
            text = str(getattr(result, 'text', '') or '')
            packed = re.sub(r'\s+', '', text)
            cjk = len(CJK_RE.findall(text))
            words = len(getattr(result, 'words', None) or [])
            # 只有“中文/日文占主导”的片段才值得重跑；中英混排的片段
            # 强行指定 zh 会把英文段落带坏。
            dominant = packed and cjk / len(packed) >= 0.5
            if dominant and words < cjk * 0.6:
                guess = 'ja' if KANA_RE.search(text) else 'zh'
                try:
                    alt = self.transcribe(pcm, language=guess, style=style)
                    if len(getattr(alt, 'words', None) or []) > words:
                        result = alt
                        note = f'auto->{guess}'
                except Exception:
                    pass
        return result, note

    def close(self):
        for obj in (self.session, self.model):
            try:
                obj.close()
            except Exception:
                pass


# --------------------------------------------------------------------------- #
# 单文件
# --------------------------------------------------------------------------- #
def collect_piece(engine, pcm, a, b, args, depth: int = 0) -> dict:
    """识别 [a, b)。解码撞 512 token 上限时二分重试；子段仍失败就跳过。

    返回 {'units','modes','texts','elapsed','notes','lang'}，units 的时间已加 a。
    """
    chunk = slice_pcm(pcm, a, b)
    if not len(chunk):
        return {'units': [], 'modes': [], 'texts': [], 'elapsed': 0.0,
                'notes': [], 'lang': ''}

    started = time.time()
    try:
        result, note = engine.transcribe_piece(chunk, language=args.language,
                                               style=args.style)
    except Exception as exc:
        elapsed = time.time() - started
        if depth >= 3 or (b - a) < 7.0:
            print(f'    [跳过] {a:.1f}-{b:.1f}s 解码失败：{str(exc)[:80]}')
            return {'units': [], 'modes': [], 'texts': [], 'elapsed': elapsed,
                    'notes': ['skip'], 'lang': ''}
        mid = quiet_point(pcm, (a + b) / 2.0)
        if mid <= a + 3.0 or mid >= b - 3.0:
            mid = (a + b) / 2.0
        print(f'    [二分] {a:.1f}-{b:.1f}s 截断，在 {mid:.1f}s 拆开重试')
        out = {'units': [], 'modes': [], 'texts': [], 'elapsed': elapsed,
               'notes': ['bisect'], 'lang': ''}
        for x, y in ((a, mid), (mid, b)):
            sub = collect_piece(engine, pcm, x, y, args, depth + 1)
            for key in ('units', 'modes', 'texts', 'notes'):
                out[key].extend(sub[key])
            out['elapsed'] += sub['elapsed']
            out['lang'] = out['lang'] or sub['lang']
        return out

    elapsed = time.time() - started
    units, mode = build_units(result)
    for unit in units:
        unit['t0'] += a
        unit['t1'] += a
        unit['mode'] = mode
    text = str(getattr(result, 'text', '') or '').strip()
    return {'units': units, 'modes': [mode], 'texts': [text],
            'elapsed': elapsed, 'notes': ([note] if note else []),
            'lang': str(getattr(result, 'language', '') or '')}


def transcribe_one(engine: Engine, src: Path, outdir: Path, args,
                   ffmpeg: str, progress=None, should_stop=None) -> dict:
    t0 = time.time()
    print(f'\n[{src.name}]')
    with tempfile.TemporaryDirectory(prefix='srt_') as tmp:
        pcm_path = Path(tmp) / 'audio.pcm'
        duration = extract_pcm(src, pcm_path, ffmpeg)
        pcm = read_pcm(pcm_path)
    extract_s = time.time() - t0
    if progress:
        progress(0.0, duration, 'chunk')
    print(f'  音频   : {duration:.1f} s  提取 {extract_s:.2f} s')
    if not len(pcm):
        print('  [跳过] 没有音频流')
        return {'file': str(src), 'skipped': True}

    # 长音频：按能量最低点切块，左右各带 overlap 秒上下文
    if args.max_clip and duration > args.max_clip:
        levels, hop = frame_levels(pcm)
        max_core = max(12.0, args.max_audio - 2 * args.overlap)
        cuts = plan_cuts(levels, hop, duration, args.max_clip,
                         search=args.cut_search, max_core=max_core)
        spans = plan_spans(cuts, duration, args.overlap)
        print(f'  切块   : {len(spans)} 段（重叠 {args.overlap:g}s，'
              f'最长 {max(b - a for a, b, _c, _d in spans):.1f}s）')
    else:
        spans = [(0.0, duration, 0.0, duration)]

    all_units = []
    modes = []
    texts = []
    all_notes = []
    lang = ''
    infer_total = 0.0
    for idx, (a, b, core_a, core_b) in enumerate(spans):
        if should_stop and should_stop():
            return {'file': str(src), 'cancelled': True, 'duration': duration}
        piece = collect_piece(engine, pcm, a, b, args)
        infer_total += piece['elapsed']
        modes.extend(piece['modes'])
        texts.extend(piece['texts'])
        all_notes.extend(piece['notes'])
        if not lang:
            lang = piece['lang']
        if progress:
            progress(core_b, duration, 'asr')

        # 只保留落在本段核心区间的词；重叠区的词只帮忙对齐，不重复收
        kept = 0
        for unit in piece['units']:
            mid = (unit['t0'] + unit['t1']) / 2.0
            if mid < core_a - 0.05 or mid >= core_b - 0.05:
                continue
            all_units.append(unit)
            kept += 1

        if len(spans) > 1:
            extra = ''.join(f'  [{n}]' for n in piece['notes'] if n)
            print(f'    片段 {idx + 1}/{len(spans)}  '
                  f'{core_a:6.1f}-{core_b:6.1f}s  取 {kept:4d} 单元  '
                  f'{piece["elapsed"]:5.2f}s{extra}')

    # 全部词按时间排序，全局统一断句（跨段的句子才能合到一起）
    all_units.sort(key=lambda u: u['t0'])
    if len(spans) == 1:
        for note in all_notes:
            if note:
                print(f'  语言修正: {note}（auto 下时间戳退化，改用显式语言重跑）')
    mode = modes[0] if len(set(modes)) == 1 else 'mixed'
    joined_text = ''.join(texts)
    cjk = (lang or '').lower() in CJK_LANGS or _is_cjk_text(joined_text)
    max_gap = args.max_gap if args.max_gap is not None else (0.8 if cjk else 1.0)
    max_dur = args.max_dur if args.max_dur is not None else (
        6.0 if args.mode == 'line' else 8.0)
    # 软上限要和 units_to_cues 内部保持一致，否则 split_long_cues 会拿
    # 传统字幕的 42 字符去切整句模式的长句，把好句子切开。
    if args.max_chars:
        soft_chars = args.max_chars
    elif args.mode == 'line':
        soft_chars = 18 if cjk else 42
    else:
        soft_chars = 24 if cjk else 58

    lang_code = str(lang or args.language or '').lower()[:2]
    english_mode = (lang_code in ('en', '') and not cjk and
                    bool(all_units) and
                    all(u.get('mode') in ('word', 'char') for u in all_units))
    if english_mode:
        words = english_words_from_units(all_units)
        silences = detect_silences(pcm)
        cues = build_english_lines(words, silences)
        snap_cues(cues, silences)
        mode = 'en-align'
    else:
        cues = units_to_cues(all_units, cjk=cjk, max_chars=args.max_chars,
                             max_dur=max_dur, max_gap=max_gap, mode=args.mode)
    cues = merge_orphans(cues, cjk=cjk)
    cues = split_long_cues(cues, max_dur=max_dur, max_chars=soft_chars)
    # 模型偶尔把 ! ? 吐到下一句开头：能挪回上一句就挪，挪不了就丢掉
    cues = fix_leading_punctuation(cues)
    if not cues:
        cues = [{'start': 0.0, 'end': duration, 'text': joined_text}]
        mode = 'fallback'

    if args.dump_text:
        print('\n----- 全文 -----')
        for i, body in enumerate(texts, 1):
            if body:
                print(f'[{i}] {body}' if len(texts) > 1 else body)
        print('----------------')

    out = outdir / (src.stem + '.srt')
    write_srt(cues, out)

    rtf = duration / infer_total if infer_total > 0 else 0
    shown_lang = args.language or lang or 'auto'
    print(f'  语言   : {shown_lang}  识别 {infer_total:.2f} s  '
          f'({rtf:.1f}× 实时)')
    print(f'  字幕   : {len(cues)} 条（{mode} 单元）-> {out}')
    return {'file': str(src), 'duration': duration, 'cues': cues,
            'cues_count': len(cues),
            'infer_s': infer_total, 'extract_s': extract_s, 'rtf': rtf,
            'out': str(out), 'language': lang, 'mode': mode,
            'pieces': len(spans)}


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
class _AppEngine:
    """Adapt the app's resident cohere session to Engine.transcribe_piece()."""

    def __init__(self, language=None, style='clean', backend=None):
        self.language = language
        self.style = style
        self.session, self.backend = cohere_asr.open_session(backend=backend)

    def transcribe_piece(self, pcm, language=None, style='clean'):
        result = cohere_asr.run_result(
            self.session, pcm, language=language, style=style,
            timestamps='word')
        note = ''
        if language is None:
            text = str(getattr(result, 'text', '') or '')
            packed = re.sub(r'\s+', '', text)
            cjk = len(CJK_RE.findall(text))
            words = len(getattr(result, 'words', None) or [])
            dominant = packed and cjk / len(packed) >= 0.5
            if dominant and words < cjk * 0.6:
                guess = 'ja' if KANA_RE.search(text) else 'zh'
                try:
                    alt = cohere_asr.run_result(
                        self.session, pcm, language=guess, style=style,
                        timestamps='word')
                    if len(getattr(alt, 'words', None) or []) > words:
                        result = alt
                        note = f'auto->{guess}'
                except Exception:
                    pass
        return result, note

    def close(self):
        pass


def transcribe_to_cues(path, language=None, style='clean',
                       progress=None, should_stop=None, backend=None):
    """Transcribe a video/audio file into cues without touching the editor."""
    raw_lang = str(language or '').strip().lower()
    if raw_lang in ('', 'auto', 'none'):
        lang = None
    elif raw_lang in SUPPORTED_LANGS:
        lang = raw_lang
    else:
        return {'ok': False, 'error': f'不支持的语言：{raw_lang}'}
    args = argparse.Namespace(
        language=lang, style='verbatim' if style == 'verbatim' else 'clean',
        mode='sentence', max_chars=None, max_dur=None, max_gap=None,
        max_clip=10.0 if lang == 'ja' else 28.0,
        max_audio=14.0 if lang == 'ja' else 34.0,
        cut_search=5.0, overlap=3.0, dump_text=False)
    engine = None
    total_started = time.time()
    load_s = 0.0
    try:
        if progress:
            progress(0.0, 0.0, 'load')
        try:
            import platform
            import psutil
            mem = psutil.virtual_memory()
            mem_text = f'{mem.total / (1024 ** 3):.1f}GB/{mem.available / (1024 ** 3):.1f}GB可用'
        except Exception:
            platform = None
            mem_text = '未知'
        _asr_log(f'[ASR] 环境 os={platform.platform() if platform else "?"} '
                 f'python={sys.version.split()[0]} frozen={getattr(sys, "frozen", False)} '
                 f'cpu={os.cpu_count()} ram={mem_text}')
        try:
            devices = cohere_asr.backend_devices()
            for dev in devices:
                _asr_log(f'[ASR] 设备 name={getattr(dev, "name", "?")} '
                         f'kind={getattr(dev, "kind", "?")} '
                         f'type={getattr(dev, "device_type", "?")} '
                         f'desc={getattr(dev, "description", "?")} '
                         f'total={getattr(dev, "memory_total", 0)} '
                         f'free={getattr(dev, "memory_free", 0)}')
        except Exception as exc:
            _asr_log(f'[ASR] 设备枚举失败 {exc!r}')
        try:
            ffmpeg = find_ffmpeg()
        except SystemExit as exc:
            _asr_log(f'[ASR] FFmpeg 未找到: {exc}')
            return {'ok': False, 'error': str(exc)}
        try:
            ver = subprocess.run([ffmpeg, '-version'], capture_output=True,
                                 text=True, encoding='utf-8',
                                 errors='replace', timeout=5,
                                 creationflags=CREATE_NO_WINDOW)
            ver_line = (ver.stdout or '').splitlines()[0] if ver.stdout else ''
        except Exception:
            ver_line = ''
        _asr_log(f'[ASR] FFmpeg path={ffmpeg} version={ver_line!r}')
        try:
            mp, _me = cohere_asr.resolve_model()
            if mp is not None:
                _asr_log(f'[ASR] 模型 path={mp} size={Path(mp).stat().st_size} '
                         f'backend_pref={backend!r}')
        except Exception as exc:
            _asr_log(f'[ASR] 模型信息读取失败 {exc!r}')
        try:
            cohere_asr.unload()
        except Exception:
            pass
        load_started = time.time()
        _asr_log(f'[ASR] 模型加载开始 backend_pref={backend!r}')
        engine = _AppEngine(backend=backend)
        load_s = time.time() - load_started
        _asr_log(f'[ASR] 模型加载完成 backend={getattr(engine, "backend", "?")} '
                 f'{load_s:.1f}s')
        if progress:
            progress(0.0, 0.0, 'extract')
        with tempfile.TemporaryDirectory(prefix='vsa_asr_') as tmp:
            res = transcribe_one(engine, Path(path), Path(tmp), args,
                                 ffmpeg, progress=progress,
                                 should_stop=should_stop)
        if res.get('cancelled'):
            return {'ok': False, 'cancelled': True, 'error': '已取消'}
        cues = res.get('cues') or []
        if not cues:
            return {'ok': False, 'error': '没有识别到语音'}
        whisper_s = 0.0
        whisper_added = 0
        whisper_refined = 0
        whisper_removed = 0
        fragment_repaired = 0
        whisper_error = ''
        whisper_ready = False
        if lang == 'ja':
            try:
                from core import cohere_ja_whisper
                exe, model_path, cwd = cohere_ja_whisper.locate()
                whisper_ready = bool(exe and model_path and cwd)
            except Exception:
                whisper_ready = False
            if not whisper_ready:
                _asr_log('[ASR] 日语 Whisper 运行库/模型缺失，跳过补漏')
        if whisper_ready:
            try:
                from core import cohere_ja_whisper
                cohere_asr.unload()
                if progress:
                    progress(0.0, 0.0, 'whisper')
                cues, whisper_added, whisper_s, whisper_error, whisper_cancelled = \
                    cohere_ja_whisper.fill_gaps(
                        path, cues, ffmpeg, progress=progress,
                        should_stop=should_stop)
                if whisper_cancelled:
                    return {'ok': False, 'cancelled': True, 'error': '已取消'}
                if whisper_error:
                    print(f'  [Whisper补漏] {whisper_error}')
                elif whisper_added:
                    print(f'  [Whisper补漏] 新增 {whisper_added} 条，{whisper_s:.1f}s')
                # 已有但明显可疑的字幕：长而空、重复假名、疑似音乐/幻听。
                if not whisper_error:
                    cues, whisper_refined, whisper_removed, refine_s, refine_err,                         refine_cancelled = cohere_ja_whisper.refine_suspicious(
                            path, cues, res.get('duration', 0.0), ffmpeg,
                            progress=progress, should_stop=should_stop)
                    whisper_s += refine_s
                    if refine_cancelled:
                        return {'ok': False, 'cancelled': True, 'error': '已取消'}
                    if refine_err:
                        print(f'  [Whisper重跑] {refine_err}')
                    elif whisper_refined or whisper_removed:
                        print(f'  [Whisper重跑] 替换 {whisper_refined} 条，'
                              f'删除 {whisper_removed} 条，{refine_s:.1f}s')
            except Exception as exc:
                whisper_error = str(exc)[:200]
                print(f'  [Whisper补漏] 跳过：{whisper_error}')
        total_s = time.time() - total_started
        infer_s = float(res.get('infer_s', 0.0) or 0.0)
        extract_s = float(res.get('extract_s', 0.0) or 0.0)
        segment_s = max(0.0, total_s - load_s - extract_s - infer_s
                        - whisper_s)
        _asr_log(f'[ASR] 识别完成 cues={len(cues)} '
                 f'backend={getattr(engine, "backend", "?")} '
                 f'total={total_s:.1f}s load={load_s:.1f}s '
                 f'extract={extract_s:.1f}s infer={infer_s:.1f}s '
                 f'whisper={whisper_s:.1f}s')
        return {'ok': True, 'cues': cues,
                'duration': res.get('duration', 0.0),
                'backend': getattr(engine, 'backend', ''),
                'language': res.get('language') or lang or 'auto',
                'pieces': res.get('pieces', 0),
                'timing': {'total_s': total_s, 'load_s': load_s,
                           'extract_s': extract_s, 'infer_s': infer_s,
                           'segment_s': segment_s,
                           'whisper_s': whisper_s},
                'whisper_added': whisper_added,
                'whisper_refined': whisper_refined,
                'whisper_removed': whisper_removed,
                'fragment_repaired': fragment_repaired,
                'whisper_error': whisper_error}
    except Exception as exc:
        _asr_log(f'[ASR] 识别异常 {type(exc).__name__}: {str(exc)[:500]}')
        return {'ok': False, 'error': str(exc)[:300]}
    finally:
        if engine is not None:
            try:
                engine.close()
            except Exception:
                pass
        try:
            cohere_asr.unload()
        except Exception:
            pass


def collect_inputs(items) -> list[Path]:
    files = []
    for item in items:
        p = Path(item).expanduser()
        if p.is_dir():
            files += [f for f in sorted(p.iterdir())
                      if f.is_file() and f.suffix.lower() in AUDIO_EXT]
        elif p.is_file():
            files.append(p)
        else:
            print(f'跳过（不存在）：{p}')
    return files


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description='cohere-transcribe-2.0 (GGUF) 音视频 -> SRT')
    ap.add_argument('inputs', nargs='+', help='视频/音频文件或目录')
    ap.add_argument('-o', '--outdir', default=None, help='输出目录（默认与源文件同目录）')
    ap.add_argument('-m', '--model', default=DEFAULT_MODEL, help='GGUF 模型路径')
    ap.add_argument('-l', '--language', default=None,
                    help='语言码 en/zh/ja...；省略=自动检测')
    ap.add_argument('--style', default='clean', choices=['clean', 'verbatim'],
                    help='clean 去口癖/重复（默认），verbatim 保留')
    ap.add_argument('--backend', default='auto', choices=['auto', 'cuda', 'cpu'])
    ap.add_argument('--mode', default='sentence', choices=['sentence', 'line'],
                    help='sentence=一句一条（默认，适合学习/对轴）；line=传统字幕规格')
    ap.add_argument('--max-chars', type=int, default=None,
                    help='单条字幕软上限字数（默认 句号模式 英58/中24）')
    ap.add_argument('--max-dur', type=float, default=None,
                    help='单条字幕最大秒数（默认 sentence 8 / line 6）')
    ap.add_argument('--max-gap', type=float, default=None,
                    help='停顿超过多久断句（默认 英文1.0 / 中日0.8）')
    ap.add_argument('--max-clip', type=float, default=None,
                    help='预切块单块核心秒数（默认 日语10 / 其它28；0=不切）')
    ap.add_argument('--max-audio', type=float, default=None,
                    help='喂给模型的最长音频秒数（默认 日语14 / 其它34）')
    ap.add_argument('--cut-search', type=float, default=5.0,
                    help='切点在目标点前后多少秒内找能量低谷')
    ap.add_argument('--overlap', type=float, default=3.0,
                    help='切块时左右各带多少秒上下文（重叠区不重复出字幕）')
    ap.add_argument('--dump-text', action='store_true', help='打印全文')
    args = ap.parse_args(argv)

    raw_lang = args.language
    lang = str(raw_lang or '').strip().lower()
    if lang in ('', 'auto', 'none'):
        args.language = None
    elif lang in SUPPORTED_LANGS:
        args.language = lang
    else:
        raise SystemExit(
            f'不支持的语言码 "{raw_lang}"。\n'
            f'可用：{" ".join(sorted(SUPPORTED_LANGS))}\n'
            f'注意：日语是 ja（不是 jp），中文是 zh（不是 cn），'
            f'英文是 en。')

    # 日语必须用短窗口：实测 20 秒以上解码就会重复退化、撞 512 token 上限，
    # 只剩最后一句；8-10 秒窗口反而汉字和标点都正常。
    if args.max_clip is None:
        args.max_clip = 10.0 if args.language == 'ja' else 28.0
    if args.max_audio is None:
        args.max_audio = 14.0 if args.language == 'ja' else 34.0

    if not Path(args.model).is_file():
        raise SystemExit(f'模型不存在：{args.model}')

    files = collect_inputs(args.inputs)
    if not files:
        raise SystemExit('没有可处理的音视频文件')

    ffmpeg = find_ffmpeg()
    engine = Engine(args.model, args.backend)
    total0 = time.time()
    rows = []
    try:
        for src in files:
            outdir = Path(args.outdir) if args.outdir else src.parent
            outdir.mkdir(parents=True, exist_ok=True)
            try:
                rows.append(transcribe_one(engine, src, outdir, args, ffmpeg))
            except Exception as exc:
                print(f'  [失败] {src.name}: {exc}')
    finally:
        engine.close()

    done = [r for r in rows if r.get('duration')]
    if done:
        print('\n===== 汇总 =====')
        total_dur = sum(r['duration'] for r in done)
        total_inf = sum(r['infer_s'] for r in done)
        for r in done:
            _f = r.get('file')
            while isinstance(_f, (list, tuple)):
                _f = _f[0] if _f else ''
            print(f"{Path(str(_f)).name:<28} {r['duration']:7.1f}s  "
                  f"{r['cues']:4d} 条  {r['rtf']:5.1f}×  "
                  f"[{r['mode']}/{r.get('pieces', 1)}段]")
        print(f"合计 {total_dur:.1f}s 音频，识别 {total_inf:.1f}s，"
              f"{total_dur / total_inf if total_inf else 0:.1f}× 实时，"
              f"总耗时 {time.time() - total0:.1f}s")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
