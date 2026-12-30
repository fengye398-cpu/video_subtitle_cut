#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""MDX/MDD 词典适配器。

底层挂载/按需读取复用 TinyDict（MIT）的 mdx_access.py；
本文件只负责把 MDX 词条包装成现有查词引擎需要的 lookup_groups 结构。
"""

import html
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import quote, unquote

from core.mdx_access import (
    LazyMDX, LazyMDD, find_mdd_files, quick_mdx_title,
    normalize_resource_path,
)

_TAG_RE = re.compile(r"<[^>]+>")
_ATTR_RE = re.compile(
    r'''(?P<pre>\b(?:src|href|poster|data-src)\s*=\s*["'])(?P<url>[^"']+)(?P<post>["'])''',
    re.I)
_CSS_URL_RE = re.compile(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", re.I)
_ABSOLUTE_RE = re.compile(r"^(?:[a-z]+:|//|#|data:)", re.I)
_MDX_CACHE_DIR = Path.home() / ".video_subtitle_app" / "mdx_cache"
_MDX_CACHE_MAX_BYTES = 256 * 1024 * 1024


def prune_mdx_cache(max_bytes=_MDX_CACHE_MAX_BYTES):
    """MDX 词条缓存超过上限时，从最旧的索引文件开始清理。"""
    try:
        files = [p for p in _MDX_CACHE_DIR.iterdir() if p.is_file()]
    except OSError:
        return 0
    infos = []
    total = 0
    for path in files:
        try:
            stat = path.stat()
        except OSError:
            continue
        infos.append((stat.st_mtime, stat.st_size, path))
        total += stat.st_size
    removed = 0
    for _mtime, size, path in sorted(infos, key=lambda item: item[0]):
        if total <= max_bytes:
            break
        try:
            path.unlink()
            total -= size
            removed += 1
        except OSError:
            pass
    return removed


def _guess_language(mdx: LazyMDX) -> str:
    try:
        sample = []
        for _kid, text in (mdx._key_list or [])[:400]:
            sample.append(text.decode("utf-8", "ignore"))
        s = " ".join(sample)
        kana = len(re.findall(r"[\u3040-\u30ff]", s))
        han = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]", s))
        latin = len(re.findall(r"[A-Za-z]", s))
        if kana > 3:
            return "ja"
        # 有些日语 MDX 的 key 是内部编号（例如 Jitendex 的 @jitendex-...），
        # 只看 key 会把整本词典误判成英语。用常见日语词条探测实际正文。
        jp_hits = 0
        for probe in ("これ", "です", "ます", "待つ", "日本語"):
            try:
                hit = mdx.lookup(probe)
            except Exception:
                hit = None
            if not hit:
                continue
            try:
                body = hit[1].decode("utf-8", "ignore")
            except Exception:
                continue
            if re.search(r"[\u3040-\u30ff]", body):
                jp_hits += 1
        if jp_hits >= 2:
            return "ja"
        if han > latin:
            return "zh"
        if latin > 0:
            return "en"
    except Exception:
        pass
    return ""


def _strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", text or ""))).strip()


def register_mdx(info: dict, mdx_path: str) -> dict:
    """把 MDX 文件挂载信息注册到现有词典注册表。"""
    from core import yomitan_dict
    path = Path(mdx_path).resolve()
    entry = yomitan_dict.register_mdx_dictionary(path, info)
    return entry


def _split_braced_headword(text: str) -> tuple:
    """解析 NHK 的「ほんと{本当}」词头：返回 (本当, ほんと)。"""
    raw = _strip_html(text or "")
    # NHK 词头还有「じき{直}(～に)」「あした{明日}（副）」这种
    # 词干后带用法说明的格式；说明不是词头本身。
    m = re.match(r"^(.*?)[\{｛](.*?)[\}｝](.*)$", raw)
    if m:
        reading = m.group(1).strip()
        term = m.group(2).strip()
        if term:
            return term, reading
    return "", ""


def _fold_kana(text: str) -> str:
    """把片假名折成平假名，便于和 worker 的读音 hint 比较。"""
    out = []
    for ch in str(text or ""):
        code = ord(ch)
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        else:
            out.append(ch)
    return "".join(out)


def _display_headword(raw_html: str, reading_hint: str = "") -> tuple:
    """从 Jitendex 一类原始 HTML 中提取显示词头和读音。"""
    raw = str(raw_html or "")
    term = ""
    reading = ""
    h3_term = ""
    h3_reading = ""
    try:
        # 小学馆日中第三版：<h3>愛<span class="pinyin_h">あい</span></h3>
        # 词头和读音在 h3 里；通用逻辑不认识时，外层就只剩汉字、没有假名。
        h3_candidates = []
        for inner in re.findall(r"<h3\b[^>]*>(.*?)</h3\s*>", raw,
                                re.I | re.S):
            pm = re.search(
                r'<span[^>]*class=["\'][^"\']*\bpinyin_h\b[^"\']*["\'][^>]*>(.*?)</span\s*>',
                inner, re.I | re.S)
            if not pm:
                continue
            base = re.sub(
                r'<span[^>]*class=["\'][^"\']*\bpinyin_h\b[^"\']*["\'][^>]*>.*?</span\s*>',
                "", inner, flags=re.I | re.S)
            cand_term = _strip_html(base).strip()
            cand_reading = _strip_html(pm.group(1)).strip()
            if cand_term:
                h3_candidates.append((cand_term, cand_reading))
        if h3_candidates:
            wanted = _fold_kana(reading_hint)
            exact = [x for x in h3_candidates
                     if wanted and _fold_kana(x[1]) == wanted]
            h3_term, h3_reading = (exact or h3_candidates)[0]
        lemma = re.search(r"<LEMMA\b[^>]*>(.*?)</LEMMA\s*>", raw,
                          re.I | re.S)
        if lemma:
            term, reading = _split_braced_headword(lemma.group(1))
        kana_values = [
            _strip_html(x).strip() for x in re.findall(
                r'<span[^>]*\btype=["\']かな["\'][^>]*>(.*?)</span\s*>',
                raw, re.I | re.S) if _strip_html(x).strip()
        ]
        hyouki_values = [
            _strip_html(x).strip() for x in re.findall(
                r'<span[^>]*\btype=["\']表記["\'][^>]*>(.*?)</span\s*>',
                raw, re.I | re.S) if _strip_html(x).strip()
        ]
        if reading_hint and kana_values:
            wanted = _fold_kana(reading_hint)
            exact = [x for x in kana_values
                     if _fold_kana(x) == wanted]
            if exact:
                reading = exact[0]
            else:
                def _common(value):
                    folded = _fold_kana(value)
                    n = 0
                    for a, b in zip(folded, wanted):
                        if a != b:
                            break
                        n += 1
                    return n
                reading = max(kana_values, key=_common)
        elif kana_values and not reading:
            reading = kana_values[0]
        # NHK 把多个汉字表记合并成「塞;欝」。直接把这个 key 放词头，
        # ruby 无法对齐，所以取第一个表记，并按读音补回送假名：
        # ふさぎ + 塞ぐ -> 塞ぎ；ふさぐ + 塞ぐ -> 塞ぐ。
        if (";" in term or "、" in term) and hyouki_values:
            base = hyouki_values[0]
            m = re.match(r"^([\u3400-\u9fff々]+)(.*)$", base)
            if m:
                kanji, okuri = m.group(1), m.group(2)
                if not reading or not okuri:
                    term = base
                elif reading.endswith(okuri):
                    term = base
                else:
                    tail = (reading[-len(okuri):]
                            if len(reading) >= len(okuri) else "")
                    term = kanji + tail
            else:
                term = base
        m = re.search(
            r'<span[^>]*class=["\'][^"\']*\bheadword\b[^"\']*["\'][^>]*>(.*?)</span>',
            raw, re.I | re.S)
        headword_inner = m.group(1) if m else ""
        if headword_inner:
            base = re.sub(r"<rt[^>]*>.*?</rt>", "", headword_inner, flags=re.I | re.S)
            term = _strip_html(base)
            if re.search(r"[\u3040-\u30ff\u3400-\u9fff]", term):
                term = re.sub(r"\s+", "", term)
        pm = re.search(
            r'<span[^>]*class=["\'][^"\']*\bpronunciation-text\b[^"\']*["\'][^>]*>(.*?)</span>',
            raw, re.I | re.S)
        if pm:
            reading = _strip_html(pm.group(1))
        elif headword_inner:
            # 没有 pronunciation-text 时，从词头自身的 ruby 还原完整读音：
            # <ruby>思<rt>おも</rt></ruby>い -> おもい，不能抓全篇所有 rt。
            reading_html = re.sub(
                r"<ruby[^>]*>(.*?)<rt[^>]*>(.*?)</rt>(.*?)</ruby>",
                r"\2\3", headword_inner, flags=re.I | re.S)
            reading = _strip_html(reading_html)
        if re.search(r"[\u3040-\u30ff]", reading):
            reading = re.sub(r"\s+", "", reading)
    except Exception:
        pass
    if h3_term:
        term, reading = h3_term, h3_reading
    # NHK 读音是片假名（ナカ/チュウ）；词头上方统一显示平假名。
    return term.strip(), _fold_kana(reading.strip())


def _nhk_redirect_target(raw_html: str) -> str:
    """新 NHK 的「なにようび → 50521」跳转条目：返回 entry:// 目标 key。"""
    raw = str(raw_html or '')
    if '<refheadword' not in raw:
        return ''
    m = re.search(
        r'<a\b[^>]*\bhref=["\']entry://([^"\']+)["\']',
        raw, re.I | re.S)
    if not m:
        return ''
    return unquote(m.group(1) or '').strip()


class MdxDictionary:
    """现有 lookup_prefixes 可用的 MDX 适配器。"""

    def __init__(self, entry: dict):
        self.entry = dict(entry or {})
        self.dict_id = str(self.entry.get("id") or "")
        self.language = str(self.entry.get("source_language") or "").lower()
        # 有些 MDX 标题自带换行（例如 Jitendex.org\n [2026-11-23]）。
        # 换行会进入 HTML 属性和 CSS 属性选择器，导致整段词典 CSS 失效。
        self.title = re.sub(r"\s+", " ", str(self.entry.get("title") or "MDX 词典")).strip()
        mdx_path = str(self.entry.get("mdx_path") or "")
        if "jitendex" in (self.title + " " + mdx_path).lower():
            self.language = "ja"
        self.path = Path(mdx_path)
        self._mdx = None
        self._mdd = None
        self._mdd_paths = [Path(p) for p in (self.entry.get("mdd_paths") or [])]
        self._mdds = {}
        self._audio_cache = {}
        self._audio_lock = threading.Lock()
        self._nhk_format = None
        self._lock = threading.RLock()
        self._svg_logo = None
        self._svg_logo_loaded = False

    @property
    def available(self) -> bool:
        return self.path.is_file()

    def _ensure_mdx(self) -> bool:
        if self._mdx is not None:
            return True
        if not self.available:
            return False
        with self._lock:
            if self._mdx is None:
                prune_mdx_cache()
                self._mdx = LazyMDX(str(self.path), cache_dir=str(_MDX_CACHE_DIR))
        return True

    def prewarm(self):
        """后台预加载 key 索引，避免第一次悬浮等 1–2 秒。"""
        try:
            self._ensure_mdx()
        except Exception:
            pass

    def _mdd_for_index(self, index: int):
        """按需打开第 index 个 MDD；OALDPE 等词典把音频拆在 .1/.2/.3.mdd。"""
        with self._lock:
            mdd = self._mdds.get(index)
            if mdd is not None:
                return mdd
            if not (0 <= index < len(self._mdd_paths)):
                return None
            p = self._mdd_paths[index]
            if not p.is_file():
                return None
            try:
                mdd = LazyMDD(str(p), cache_dir=str(_MDX_CACHE_DIR))
            except Exception:
                return None
            self._mdds[index] = mdd
            if self._mdd is None:
                self._mdd = mdd
            return mdd

    def _ensure_mdd(self):
        """保留旧接口：返回第一个可用的 MDD。"""
        return self._mdd_for_index(0)

    @staticmethod
    def _ffmpeg_exe() -> str:
        """定位 ffmpeg；NHK 等词典音频是 Ogg Speex，浏览器不能直接解码。"""
        candidates = [
            shutil.which("ffmpeg"),
            os.environ.get("FFMPEG_BINARY", ""),
            str(Path(sys.executable).resolve().parent / "ffmpeg.exe"),
            str(Path(sys.executable).resolve().parent / "ffmpeg" / "ffmpeg.exe"),
        ]
        for raw in candidates:
            if not raw:
                continue
            p = Path(str(raw)).expanduser()
            if p.is_file():
                return str(p)
        return ""

    def _transcode_speex(self, data: bytes, cache_key: str):
        """把 Ogg Speex(.spx) 转成 WebView2 可播放的 WAV；失败返回 None。"""
        with self._audio_lock:
            cached = self._audio_cache.get(cache_key)
            if cached is not None:
                return cached
        exe = self._ffmpeg_exe()
        if not exe:
            return None
        try:
            with tempfile.TemporaryDirectory(prefix="mdx_speex_") as tmp:
                src = Path(tmp) / "in.spx"
                dst = Path(tmp) / "out.wav"
                src.write_bytes(data)
                flags = 0
                if os.name == "nt":
                    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.run(
                    [exe, "-hide_banner", "-loglevel", "error", "-y",
                     "-i", str(src), "-ac", "1", "-ar", "24000",
                     "-c:a", "pcm_s16le", str(dst)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    timeout=15, creationflags=flags)
                if proc.returncode != 0 or not dst.is_file():
                    return None
                wav = dst.read_bytes()
        except Exception:
            return None
        if not wav.startswith(b"RIFF"):
            return None
        with self._audio_lock:
            if len(self._audio_cache) >= 128:
                self._audio_cache.pop(next(iter(self._audio_cache)))
            self._audio_cache[cache_key] = (wav, "audio/wav")
        return wav, "audio/wav"

    def _playable_resource(self, data, ctype, rel_path):
        """音频资源若是 Speex，转成 WAV；图片/CSS 等原样返回。"""
        try:
            low = str(rel_path or "").lower()
            is_speex = low.endswith(".spx") or (
                data[:4] == b"OggS" and b"Speex" in data[:256])
            if not is_speex:
                return data, ctype
            converted = self._transcode_speex(bytes(data), low)
            if converted is not None:
                return converted
        except Exception:
            pass
        return data, ctype

    @staticmethod
    def _reading_key(value: str) -> str:
        text = _fold_kana(str(value or ""))
        text = text.replace("ー", "う").replace("〜", "").replace("～", "")
        return re.sub(r"\s+", "", text)

    @classmethod
    def _kata_group_reading(cls, group_html: str) -> str:
        """从 NHK 的 kata/1チ.jpg 图片序列还原发音假名。"""
        chars = []
        for src in re.findall(
                r"<img\b[^>]*\bsrc=[\"']([^\"']*?kata/[^\"']+)[\"']",
                str(group_html or ""), re.I):
            name = unquote(src.rsplit("/", 1)[-1])
            stem = re.sub(r"\.(?:jpe?g|png|gif|webp)$", "", name,
                          flags=re.I)
            m = re.match(r"^\d+(.+)$", stem)
            ch = (m.group(1) if m else stem).strip()
            ch = re.sub(r"[bq]$", "", ch, flags=re.I)
            if ch:
                chars.append(ch[0])
        return "".join(chars)

    def _preferred_audio(self, raw_html: str, reading: str) -> str:
        """按上下文读音选 NHK 音频组；匹配失败返回空，由前端回退。"""
        wanted = self._reading_key(reading)
        if not wanted:
            return ""
        groups = re.findall(r"<p\b[^>]*>(.*?)</p\s*>", str(raw_html or ""),
                            re.I | re.S)
        for group in groups:
            urls = re.findall(
                r"href=[\"']sound://([^\"']+?\.spx)[\"']", group, re.I)
            if not urls:
                continue
            # 一组里有 J/K 两段：只取第一段（発音図），
            # 否则图片序列会拼成 チューチュー / ナカナカ。
            first_segment = re.split(
                r"<br\b[^>]*>", group, maxsplit=1, flags=re.I)[0]
            group_reading = self._kata_group_reading(first_segment)
            if not group_reading:
                continue
            if self._reading_key(group_reading) != wanted:
                continue
            # 同一组通常 J=発音図、K=助詞付；自动播放优先発音図。
            plain = [u for u in urls
                     if not re.search(r"(?:^|/)K\d", u, re.I)]
            target = (plain or urls)[0]
            return self._resource_url(target)
        return ""

    def _detect_nhk_format(self) -> str:
        """按词条结构判断旧/新 NHK；标题只作最后回退。"""
        with self._lock:
            if self._nhk_format is not None:
                return self._nhk_format
            self._nhk_format = ""
            if not self._ensure_mdx():
                return ""
            samples = []
            for word in ("日本", "中", "本当", "愛", "東京"):
                try:
                    hit = self._mdx.lookup(word)
                except Exception:
                    hit = None
                if hit and isinstance(hit, tuple) and len(hit) > 1:
                    samples.append(bytes(hit[1]))
            for key_id, _key in list(self._mdx._key_list)[:24]:
                try:
                    data = self._mdx._read_record(key_id)
                except Exception:
                    data = None
                if data:
                    samples.append(bytes(data))
            new_score = old_score = 0
            for data in samples:
                try:
                    h = data.decode(self._mdx._encoding or "utf-8", "replace")
                except Exception:
                    continue
                low = h.lower()
                new_score += sum((
                    "<dic-item" in low,
                    "<accent_text" in low,
                    "<con_table" in low,
                    "<headword" in low,
                    "sound://audio/" in low,
                ))
                old_score += sum((
                    "<lemma" in low,
                    "<cont" in low,
                    'type="かな"' in h,
                    "sound://spx" in low,
                    ".spx" in low,
                ))
            fmt = ""
            if new_score >= 2 and new_score > old_score:
                fmt = "new"
            elif old_score >= 2 and old_score > new_score:
                fmt = "old"
            elif "新辞典" in self.title:
                fmt = "new"
            elif "発音アクセント辞書" in self.title:
                fmt = "old"
            self._nhk_format = fmt
            return fmt

    @staticmethod
    def _new_nhk_clean(value: str) -> str:
        text = _strip_html(str(value or ""))
        text = text.replace("【", "").replace("】", "")
        text = re.sub(r"《[^》]*》", "", text)
        text = re.sub(r"^[〜～]+|[〜～]+$", "", text)
        return re.sub(r"\s+", "", text).strip()

    @staticmethod
    def _new_nhk_clean_angle(value: str) -> str:
        text = _strip_html(str(value or ""))
        text = text.replace("《", "").replace("》", "").replace("×", "")
        return re.sub(r"\s+", "", text).strip()

    def _new_nhk_header(self, raw: str):
        head = re.search(r"<headword\b[^>]*>(.*?)</headword\s*>",
                         raw, re.I | re.S)
        reading = self._new_nhk_clean(head.group(1)) if head else ""
        term = ""
        for bracket in re.findall(
                r"<black_branckets\b[^>]*>(.*?)</black_branckets\s*>",
                raw, re.I | re.S):
            candidate = self._new_nhk_clean(bracket)
            if candidate and re.search(r"[\u3400-\u9fff]", candidate):
                term = candidate
                break
        if not term:
            for bracket in re.findall(
                    r"<(?:d_angle_brackets|angle_brackets)\b[^>]*>"
                    r"(.*?)</(?:d_angle_brackets|angle_brackets)\s*>",
                    raw, re.I | re.S):
                candidate = self._new_nhk_clean_angle(bracket)
                if candidate and re.search(r"[\u3400-\u9fff]", candidate):
                    term = candidate
                    break
        return term or reading, reading

    def _new_nhk_marks(self, block: str):
        text = str(block or "")
        text = re.sub(r"<sound\b[^>]*>.*?</sound\s*>", "", text,
                      flags=re.I | re.S)
        text = re.sub(r"<accent_text\b[^>]*>|</accent_text\s*>", "", text,
                      flags=re.I)
        text = re.sub(
            r"<symbol_backslash\b[^>]*>(.*?)</symbol_backslash\s*>",
            r'<span class="nhk-down">\1</span>', text, flags=re.I | re.S)
        text = re.sub(
            r"<symbol_macron\b[^>]*>(.*?)</symbol_macron\s*>",
            r'<span class="nhk-flat">\1</span>', text, flags=re.I | re.S)
        text = re.sub(
            r"<round_box\b[^>]*>(.*?)</round_box\s*>",
            r'<span class="nhk-round">\1</span>', text, flags=re.I | re.S)
        text = re.sub(r"<(?!/?span\b)[^>]+>", "", text, flags=re.I)
        return re.sub(r"\s+", " ", text).strip()

    def _new_nhk_audio(self, block: str) -> str:
        m = re.search(r'href=["\']sound://([^"\']+?\.aac)["\']',
                      str(block or ""), re.I)
        if not m:
            return ""
        return self._resource_url(html.unescape(m.group(1)))

    def _new_nhk_row(self, block: str, label: str = "",
                     base: bool = False) -> str:
        marks = self._new_nhk_marks(block)
        url = self._new_nhk_audio(block)
        if not marks:
            return ""
        button = ""
        if url:
            button = (f'<a class="nhk-audio" data-mdx-audio="'
                      f'{html.escape(url, quote=True)}" title="播放发音"></a>')
        row_class = "nhk-pron-row nhk-base-row" if base else "nhk-pron-row"
        return (f'<div class="{row_class}">{button}'
                f'<span class="nhk-marks">{marks}</span></div>')

    def _new_nhk_examples(self, section: str):
        rows = []
        first_audio = ""
        for example in re.findall(
                r"<example\b[^>]*>(.*?)</example\s*>",
                str(section or ""), re.I | re.S):
            head = re.search(r"<ex_head\b[^>]*>(.*?)</ex_head\s*>",
                             example, re.I | re.S)
            label = self._new_nhk_clean(head.group(1)) if head else ""
            accent = re.search(
                r"<accent_example\b[^>]*>(.*?)</accent_example\s*>",
                example, re.I | re.S)
            if not accent:
                continue
            block = accent.group(1)
            marks = self._new_nhk_marks(block)
            if not marks:
                continue
            url = self._new_nhk_audio(block)
            if not first_audio and url:
                first_audio = url
            button = ""
            if url:
                button = (f'<a class="nhk-audio" data-mdx-audio="'
                          f'{html.escape(url, quote=True)}" title="播放例句"></a>')
            head_html = (f'<span class="nhk-ex-head">'
                         f'{html.escape(label, quote=False)}</span>'
                         if label else "")
            rows.append(f'<div class="nhk-example-row">{head_html}'
                        f'{button}<span class="nhk-marks">{marks}</span></div>')
        return rows, first_audio

    def _new_nhk_josushi(self, raw: str):
        rows = []
        sections = re.findall(
            r"<div\b[^>]*\bclass\s*=\s*[\"']josushi[\"'][^>]*>(.*?)</div\s*>",
            str(raw or ""), re.I | re.S)
        for section in sections:
            sub = re.search(r"<subheadword\b[^>]*>(.*?)</subheadword\s*>",
                            section, re.I | re.S)
            label = self._new_nhk_clean(sub.group(1)) if sub else ""
            accents = re.findall(
                r"<accent\b[^>]*>(.*?)</accent\s*>", section, re.I | re.S)
            for block in accents:
                marks = self._new_nhk_marks(block)
                if not marks:
                    continue
                url = self._new_nhk_audio(block)
                button = ""
                if url:
                    button = (f'<a class="nhk-audio" data-mdx-audio="'
                              f'{html.escape(url, quote=True)}" title="播放读音"></a>')
                head = (f'<span class="nhk-ex-head">'
                        f'{html.escape(label, quote=False)}</span>'
                        if label else "")
                rows.append(f'<div class="nhk-josushi-row">{head}'
                            f'{button}<span class="nhk-marks">{marks}</span></div>')
        return rows

    @staticmethod
    def _new_nhk_reading_key(value: str) -> str:
        text = _fold_kana(_strip_html(str(value or "")))
        text = text.replace("○", "").replace("＼", "")
        text = text.replace("━", "").replace("・", "")
        text = text.replace("ー", "う")
        return re.sub(r"\s+", "", text).strip()

    def _new_nhk_pick_audio(self, candidates, hint: str) -> str:
        """按 JP worker 最终读音选基础音频；绝不回退到例句音频。"""
        if not candidates:
            return ""
        wanted = self._new_nhk_reading_key(hint)
        first_url = ""
        best_url = ""
        best_score = -1
        for section_reading, marks, url in candidates:
            if not url:
                continue
            if not first_url:
                first_url = url
            if not wanted:
                continue
            for raw in (section_reading, marks):
                key = self._new_nhk_reading_key(raw)
                if not key:
                    continue
                if key == wanted:
                    score = 10000
                elif key.startswith(wanted) or wanted.startswith(key):
                    score = 5000 + min(len(key), len(wanted))
                else:
                    common = 0
                    for a, b in zip(key, wanted):
                        if a != b:
                            break
                        common += 1
                    score = common
                if score > best_score:
                    best_score = score
                    best_url = url
        return best_url or first_url

    def _parse_new_nhk(self, raw: str, reading_hint: str = ""):
        term, reading = self._new_nhk_header(raw)
        if not term:
            return None
        sections = re.findall(r"<head-g\b[^>]*>(.*?)</head-g\s*>",
                              raw, re.I | re.S) or [raw]
        body_parts = []
        base_candidates = []
        for index, section in enumerate(sections):
            head = re.search(r"<headword\b[^>]*>(.*?)</headword\s*>",
                             section, re.I | re.S)
            section_reading = (self._new_nhk_clean(head.group(1))
                               if head else reading)
            sub = re.search(r"<subheadword\b[^>]*>(.*?)</subheadword\s*>",
                            section, re.I | re.S)
            joshi = re.search(r"<joshiword\b[^>]*>(.*?)</joshiword\s*>",
                              section, re.I | re.S)
            kinds = [self._new_nhk_clean(x) for x in re.findall(
                r"<square_box\b[^>]*>(.*?)</square_box\s*>",
                section, re.I | re.S)]
            kinds = [x for x in kinds if x]
            prefix = ""
            if index > 0:
                if sub:
                    label = self._new_nhk_clean(sub.group(1))
                elif joshi:
                    label = self._new_nhk_clean(joshi.group(1))
                else:
                    label = section_reading
                kind_html = (''.join(f'<span class="nhk-kind">{html.escape(k, quote=False)}</span>'
                                     for k in kinds))
                prefix = (f'<div class="nhk-subhead">{kind_html}'
                          f'<span>{html.escape(label, quote=False)}</span></div>')
            elif kinds:
                prefix = ('<div class="nhk-kind-row">'
                          + ''.join(f'<span class="nhk-kind">{html.escape(k, quote=False)}</span>'
                                    for k in kinds)
                          + '</div>')
            body = re.sub(r"<div class=\"head\".*?</div>", "", section,
                          flags=re.I | re.S)
            table = re.search(r"<con_table\b[^>]*>(.*?)</con_table\s*>",
                              body, re.I | re.S)
            table_html = table.group(1) if table else ""
            base_html = re.sub(r"<con_table\b[^>]*>.*?</con_table\s*>", "",
                               body, flags=re.I | re.S)
            base_blocks = re.findall(
                r"<accent\b[^>]*>(.*?)</accent\s*>", base_html, re.I | re.S)
            form_blocks = re.findall(
                r"<accent\b[^>]*>(.*?)</accent\s*>", table_html, re.I | re.S)
            seen = set()

            def make_rows(blocks, base=False):
                rows = []
                for block in blocks:
                    marks = self._new_nhk_marks(block)
                    if not marks:
                        continue
                    url = self._new_nhk_audio(block)
                    key = (marks, url)
                    if key in seen:
                        continue
                    seen.add(key)
                    row = self._new_nhk_row(block, base=base)
                    if not row:
                        continue
                    if base:
                        base_candidates.append(
                            (section_reading, marks, url))
                    rows.append(row)
                return rows

            base_rows = make_rows(base_blocks, base=True)
            form_rows = make_rows(form_blocks)
            if not base_rows and form_rows:
                base_rows = [form_rows.pop(0)]
            example_rows, example_audio = self._new_nhk_examples(section)
            if not (base_rows or form_rows or example_rows):
                continue
            body_parts.append(prefix)
            if base_rows:
                body_parts.append('<div class="nhk-base-rows">'
                                  + ''.join(base_rows) + '</div>')
            if form_rows:
                body_parts.append(
                    '<details class="nhk-forms"><summary>词形 / 发音变化 '
                    f'{len(form_rows)}</summary><div class="nhk-forms-body">'
                    + ''.join(form_rows) + '</div></details>')
            if example_rows:
                # 例句默认折叠：学校这类「後部一」条目有 9 条例句，
                # 展开会把词头和词/音按钮顶到小窗上方，先让用户看到词头。
                body_parts.append(
                    f'<details class="nhk-examples"><summary>例句 '
                    f'{len(example_rows)}</summary><div class="nhk-examples-body">'
                    + ''.join(example_rows) + '</div></details>')
        josushi_rows = self._new_nhk_josushi(raw)
        if josushi_rows:
            body_parts.append(
                '<details class="nhk-josushi"><summary>助数词读音 '
                f'{len(josushi_rows)}</summary><div class="nhk-josushi-body">'
                + ''.join(josushi_rows) + '</div></details>')
        if not body_parts:
            return None
        preferred = self._new_nhk_pick_audio(base_candidates, reading_hint)
        return term, reading, ('<div class="nhk-new-body">'
                               + ''.join(body_parts) + '</div>'), preferred

    def _resource_url(self, raw: str) -> str:
        p = normalize_resource_path(raw)
        if not p:
            return raw
        return f"/mdx-resource/{quote(self.dict_id)}/{quote(p, safe='')}"

    def _script_logo(self) -> str:
        """部分 MDX 的 logo 由脚本运行后注入，脚本被过滤后留下空位。
        从同目录脚本里取静态 SVG，避免只显示一个空框。"""
        if self._svg_logo_loaded:
            return self._svg_logo or ""
        self._svg_logo_loaded = True
        try:
            for js_path in sorted(self.path.parent.glob("*.js"))[:12]:
                try:
                    text = js_path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                match = re.search(
                    r"var\s+svg_logo\s*=\s*'((?:\\.|[^'])*)'\s*;",
                    text, re.S)
                if not match:
                    continue
                raw = match.group(1)
                raw = raw.replace("\\'", "'").replace('\\"', '"').replace("\\\\", "\\")
                if raw.lstrip().startswith("<svg"):
                    self._svg_logo = raw
                    break
        except OSError:
            pass
        return self._svg_logo or ""

    def _rewrite_html(self, raw: str) -> str:
        text = str(raw or "")
        # NHK 日本語発音アクセント辞書：LEMMA/かな/表記 是词头元数据，
        # 不是正文；保留会在词头下重复出现「ほんと{本当}」。
        text = re.sub(r"<LEMMA\b[^>]*>.*?</LEMMA\s*>", "", text,
                      flags=re.I | re.S)
        text = re.sub(
            r'<span\b[^>]*\btype=["\'](?:かな|表記)["\'][^>]*>.*?</span\s*>',
            "", text, flags=re.I | re.S)
        text = re.sub(r"<CONT\b[^>]*>", '<div class="nhk-body">', text,
                      flags=re.I)
        text = re.sub(r"</CONT\s*>", "</div>", text, flags=re.I)

        def attr(m):
            url = (m.group("url") or "").strip()
            if not url:
                return m.group(0)
            if url.lower().startswith("sound://"):
                target = url[8:]
                return (f'data-mdx-audio="{html.escape(self._resource_url(target), quote=True)}"')
            if url.lower().startswith("entry://"):
                target = unquote(url[8:])
                return (f'data-mdx-entry="{html.escape(target, quote=True)}"')
            if _ABSOLUTE_RE.match(url):
                return m.group(0)
            return (m.group("pre") + self._resource_url(url)
                    + m.group("post"))

        text = _ATTR_RE.sub(attr, text)

        def css_url(m):
            url = (m.group(1) or "").strip()
            if not url or _ABSOLUTE_RE.match(url):
                return m.group(0)
            return f'url("{self._resource_url(url)}")'

        text = _CSS_URL_RE.sub(css_url, text)
        # MDX 里的脚本/外链样式不适合在查词窗口中执行：脚本会拖慢
        # 首次渲染，样式已由页面统一内联。保留 <style> 和正文。
        text = re.sub(r'<script\b[^>]*>.*?</script\s*>', '', text, flags=re.I | re.S)
        text = re.sub(r'<link\b[^>]*>', '', text, flags=re.I | re.S)
        # 小学馆：h3 词头已由外层统一渲染，正文里不能再重复一个没有 ruby 的词头。
        stripped_head = [False]
        def _strip_pinyin_h3(m):
            block = m.group(0)
            if (not stripped_head[0]
                    and re.search(r'\bpinyin_h\b', block, re.I)):
                stripped_head[0] = True
                return ''
            return block
        text = re.sub(r'<h3\b[^>]*>.*?</h3\s*>', _strip_pinyin_h3,
                      text, flags=re.I | re.S)
        logo = self._script_logo()
        if logo:
            text = re.sub(
                r'(<span\b(?=[^>]*\bid=["\']lm5ppMenu_logo["\'])[^>]*>)'
                r'(?:\s|&nbsp;)*(</span>)',
                lambda m: m.group(1) + logo + m.group(2),
                text, count=1, flags=re.I)
        # MDX 自带的大标题由我们统一的词头区显示，避免重复一个大词头。
        text = re.sub(
            r'<h1[^>]*\bclass\s*=\s*["\'][^"\']*\bpagetitle\b[^"\']*["\'][^>]*>.*?</h1>',
            '', text, flags=re.I | re.S)
        return text

    def lookup_groups(self, phrases, limit: int = 8,
                      reading_hint: str = "") -> list:
        if not self.available or not self._ensure_mdx():
            return []
        seen = set()
        out = []
        ordered = sorted({str(p) for p in (phrases or []) if p}, key=len, reverse=True)
        for phrase in ordered:
            if len(out) >= limit:
                break
            nhk_format = self._detect_nhk_format()
            phrase_hint = (reading_hint.get(phrase, "")
                           if isinstance(reading_hint, dict)
                           else reading_hint)
            used_reading_fallback = False
            try:
                if hasattr(self._mdx, "lookup_all"):
                    hits = self._mdx.lookup_all(phrase)
                else:
                    hit = self._mdx.lookup(phrase)
                    hits = [hit] if hit else []
            except Exception:
                hits = []
            supplement_keys = set()
            if (hits and nhk_format == "new" and phrase_hint
                    and re.search(r"[\u3400-\u9fff]", phrase)):
                # 他：精确 key 只有 他/た，但新 NHK 另有假名词条 ほか。
                # 只有精确结果没有任何一条匹配 hint 时才补，避免正常多音词被塞入同音词。
                wanted = self._new_nhk_reading_key(str(phrase_hint))
                matched = False
                if wanted:
                    for key_text, data in hits:
                        try:
                            raw = bytes(data).decode(
                                getattr(self._mdx, "_encoding", "") or "utf-8",
                                "replace")
                        except Exception:
                            continue
                        parsed = self._parse_new_nhk(raw, phrase_hint)
                        if parsed and self._new_nhk_reading_key(parsed[1]) == wanted:
                            matched = True
                            break
                fallback_key = _fold_kana(str(phrase_hint))
                if (not matched and fallback_key and fallback_key != phrase
                        and re.search(r"[\u3040-\u30ff]", fallback_key)):
                    exact_keys = {str(x[0]) for x in hits}
                    try:
                        if hasattr(self._mdx, "lookup_all"):
                            hint_hits = self._mdx.lookup_all(fallback_key)
                        else:
                            hit = self._mdx.lookup(fallback_key)
                            hint_hits = [hit] if hit else []
                    except Exception:
                        hint_hits = []
                    for key_text, data in hint_hits:
                        if key_text in exact_keys:
                            continue
                        try:
                            raw = bytes(data).decode(
                                getattr(self._mdx, "_encoding", "") or "utf-8",
                                "replace")
                        except Exception:
                            continue
                        parsed = self._parse_new_nhk(raw, phrase_hint)
                        if not parsed:
                            continue
                        term = str(parsed[0] or "")
                        # 只补本来就没有汉字表记的假名词条；不要把同音汉字词塞进来。
                        if not term or re.search(r"[\u3400-\u9fff]", term):
                            continue
                        hits.append((key_text, data))
                        supplement_keys.add(key_text)
            if (not hits and nhk_format == "new" and phrase_hint
                    and re.search(r"[\u3400-\u9fff]", phrase)):
                # 新 NHK 有些词只登録假名（いったん），没有汉字 key（一旦）。
                # 用 JP worker 的最终读音回查一次假名 headword。
                fallback_key = _fold_kana(str(phrase_hint))
                if (fallback_key and fallback_key != phrase
                        and re.search(r"[\u3040-\u30ff]", fallback_key)):
                    try:
                        if hasattr(self._mdx, "lookup_all"):
                            hits = self._mdx.lookup_all(fallback_key)
                        else:
                            hit = self._mdx.lookup(fallback_key)
                            hits = [hit] if hit else []
                        used_reading_fallback = bool(hits)
                    except Exception:
                        hits = []
            built = []
            for key_text, data in hits:
                enc = getattr(self._mdx, "_encoding", "") or "utf-8"
                try:
                    raw_html = bytes(data).decode(enc, "replace")
                except Exception:
                    raw_html = bytes(data).decode("utf-8", "replace")
                # 新 NHK 有些假名条目只是跳转（49970 → 50521）。
                # 不跟随的话，会显示成「49970」词头和裸 XML。
                if nhk_format == "new":
                    for _ in range(2):
                        target_key = _nhk_redirect_target(raw_html)
                        if not target_key or target_key == key_text:
                            break
                        try:
                            target_hits = (
                                self._mdx.lookup_all(target_key)
                                if hasattr(self._mdx, "lookup_all")
                                else [self._mdx.lookup(target_key)])
                        except Exception:
                            target_hits = []
                        target_hits = [x for x in target_hits if x]
                        if not target_hits:
                            break
                        key_text, target_data = target_hits[0]
                        try:
                            raw_html = bytes(target_data).decode(
                                enc, "replace")
                        except Exception:
                            raw_html = bytes(target_data).decode(
                                "utf-8", "replace")
                    if _nhk_redirect_target(raw_html):
                        # 目标仍是跳转，宁可跳过，也不显示 49970 裸 XML。
                        continue
                if key_text in seen:
                    continue
                seen.add(key_text)
                preferred_audio = ""
                parsed_new = None
                if nhk_format == "new":
                    parsed_new = self._parse_new_nhk(raw_html, phrase_hint)
                if parsed_new:
                    display_term, display_reading, raw_html, preferred_audio = parsed_new
                    if used_reading_fallback or key_text in supplement_keys:
                        # 假名回查可能同时命中同读音的另一个词（一方/一端）。
                        # 只保留本来就没有汉字表记的那一条，避免把「一端」当成「一旦」。
                        if (display_term and display_term != phrase
                                and re.search(r"[\u3400-\u9fff]", display_term)
                                and not (phrase.startswith(display_term)
                                         or display_term.startswith(phrase))):
                            continue
                        display_term = phrase
                        display_reading = _fold_kana(str(phrase_hint))
                else:
                    # 旧 NHK / 普通 MDX。
                    display_term, display_reading = _display_headword(
                        raw_html, phrase_hint)
                    preferred_audio = self._preferred_audio(
                        raw_html, display_reading)
                    raw_html = self._rewrite_html(raw_html)
                    if not display_term:
                        key_term, key_reading = _split_braced_headword(
                            key_text or phrase)
                        if key_term:
                            display_term, display_reading = key_term, key_reading
                source = phrase
                entry = {
                    "term": key_text or phrase,
                    "reading": display_reading,
                    "pos": "",
                    "score": float(len(phrase)),
                    "gloss": _strip_html(raw_html),
                    "markup": "",
                    "html": raw_html,
                    "tags": "",
                    "freq": None,
                    "freq_label": "",
                    "match": phrase,
                    "source": source,
                    # NHK key 是「ほんと{本当}」，不能用 key 判断词形；
                    # 只有查询原词和显示词头不同才显示“词形”chip。
                    # 普通同形候选（家/屋）不能伪造词形关系；
                    # 真正的活用形由 lookup_prefixes 的 variant_from 设置。
                    "lemmatized_from": "",
                    "prefix": False,
                    "rank": -len(phrase),
                    "dict_id": self.dict_id,
                    "dict_title": self.title,
                    "dict_order": int(self.entry.get("order") or 0),
                    "lang": self.language,
                    "display_term": display_term or (key_text or phrase),
                    "display_reading": display_reading,
                    "preferred_audio": preferred_audio,
                    "nhk_format": nhk_format,
                }
                built.append(entry)
            if isinstance(reading_hint, dict):
                raw_hint = reading_hint.get(phrase, "")
            else:
                raw_hint = reading_hint
            one_hint = re.sub(r"\s+", "", str(raw_hint or "")).lower()
            hints = {one_hint} if one_hint else set()

            def _hint_rank(e):
                reading = re.sub(
                    r"\s+", "", str(e.get("display_reading") or "")).lower()
                if not hints or not reading:
                    return 0
                if reading in hints:
                    return 0
                best_common = 0
                for hint in hints:
                    common = 0
                    for a, b in zip(hint, reading):
                        if a != b:
                            break
                        common += 1
                    if common > best_common:
                        best_common = common
                return 10 - min(best_common, 9) if best_common else 10

            built.sort(key=lambda e: (
                _hint_rank(e),
                0 if str(e.get("display_term") or "") == phrase else 1,
                0 if str(e.get("display_reading") or "") else 1,
            ))
            for entry in built:
                if len(out) >= limit:
                    break
                out.append({
                    "match": phrase,
                    "lemmatized_from": entry["lemmatized_from"],
                    "entries": [entry],
                    "prefix": False,
                })
        return out

    def lookup_reading_groups(self, readings, limit: int = 16) -> list:
        return []

    def tag_map(self):
        return {}

    def meta_map(self, norms, types=None):
        return {}

    def _connect(self):
        class _Conn:
            def close(self):
                return None
        return _Conn()

    @staticmethod
    def _resource_candidates(raw_path: str):
        """MDX 里常见一次/两次 URL 编码的资源名；返回从全解码到原样的候选。"""
        p = normalize_resource_path(raw_path)
        out = []
        for _ in range(4):
            q = normalize_resource_path(p)
            if q and q not in out:
                out.append(q)
            nxt = unquote(p)
            if nxt == p:
                break
            p = nxt
        out.reverse()
        return out

    def get_resource(self, raw_path: str):
        """返回 (bytes, content_type) 或 None。"""
        candidates = self._resource_candidates(raw_path)
        if not candidates:
            return None
        # 词典旁边的松散资源优先：CSS/JS/图片直接在磁盘上时不必先加载
        # 1GB+ 的 MDD key 索引，避免第一次渲染长时间无样式。
        try:
            base = self.path.parent.resolve()
            for p in candidates:
                target = (base / p).resolve()
                if target.is_file() and base in target.parents:
                    ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
                    return self._playable_resource(
                        target.read_bytes(), ctype, str(p))
        except Exception:
            pass
        # 多 MDD 词典：OALDPE 等把单词音频拆在 .1.mdd、例句音频拆在 .3.mdd，
        # 不能只查第一个 MDD。
        for p in candidates:
            for index in range(len(self._mdd_paths)):
                mdd = self._mdd_for_index(index)
                if mdd is None:
                    continue
                try:
                    data = mdd.get_resource(p)
                    if data is not None:
                        ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
                        return self._playable_resource(bytes(data), ctype, p)
                except Exception:
                    continue
        if self._ensure_mdx():
            for p in candidates:
                try:
                    data = self._mdx.get_resource(p)
                    if data is not None:
                        ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
                        return self._playable_resource(bytes(data), ctype, p)
                except Exception:
                    continue
        return None


def create_mdx_dictionary(entry: dict) -> MdxDictionary:
    return MdxDictionary(entry)


def inspect_mdx(path: str) -> dict:
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(str(p))
    title = re.sub(r"\s+", " ", quick_mdx_title(str(p)) or p.stem).strip()
    mdx = LazyMDX(str(p), cache_dir=str(
        Path.home() / ".video_subtitle_app" / "mdx_cache"))
    return {
        "title": title,
        "revision": "",
        "entry_count": len(mdx),
        "source_language": _guess_language(mdx),
    }
