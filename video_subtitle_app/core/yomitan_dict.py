# -*- coding: utf-8 -*-
"""Yomitan（format 3）词典索引与查询。

只实现查词窗口需要的部分：
- 读取 Yomitan zip 的 index.json / term_bank_*.json；
- 把 structured-content 释义压成可阅读的纯文本；
- 建立 SQLite 索引，查询时先试词组、再试单词；
- 不处理图片/音频/kanji/频率样式。

词典数据只在本机 app 数据目录生成索引，不随程序分发。
"""
from __future__ import annotations

import html
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import unicodedata
import zipfile
import zlib
from pathlib import Path
from typing import Callable, Optional

try:
    import orjson as _orjson
except Exception:
    _orjson = None

from config.settings import app_config

DICT_DIR = Path(app_config.app_dir) / "yomitan_dictionaries"
_LEGACY_DICT_DIR = Path(app_config.app_dir) / "dictionaries"
try:
    if _LEGACY_DICT_DIR.exists() and not DICT_DIR.exists():
        _LEGACY_DICT_DIR.rename(DICT_DIR)
except Exception:
    pass
INDEX_PATH = DICT_DIR / "yomitan.sqlite"          # 旧版单词典索引，保留迁移用
REGISTRY_PATH = DICT_DIR / "dictionaries.json"
MAX_PHRASE_WORDS = 6
MAX_GLOSS_CHARS = 4_000_000
MAX_HTML_CHARS = 4_000_000
_registry_lock = threading.Lock()
_READING_INDEX_READY = set()
_READING_INDEX_LOCK = threading.Lock()


def _loads_json(raw):
    # orjson 只影响导入速度；没有它时仍可用标准库。
    return _orjson.loads(raw) if _orjson is not None else json.loads(raw)


_IMPORT_TIMING_PATH = Path(tempfile.gettempdir()) / "yomitan_import_timing.log"


def _import_timing(message: str):
    """导入性能日志；不写入词库目录，方便直接查看/清理。"""
    try:
        with _IMPORT_TIMING_PATH.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")
    except Exception:
        pass


def _dumps_json_bytes(obj) -> bytes:
    if _orjson is not None:
        return _orjson.dumps(obj)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

# 这些 class 是 LDOCE 的 Word family 大面板，查词时先不显示，避免每个词条
# 开头先来几百字词族内容；主释义在后面的 ld-entry 里。
_SKIP_CLASS_PARTS = ("ld-panel-wf",)
_BLOCK_TAGS = {
    "div", "p", "li", "ul", "ol", "details", "summary", "section",
    "article", "header", "footer", "table", "tr", "td", "th",
    "h1", "h2", "h3", "h4", "h5", "h6",
}


def _bank_sort_key(name: str):
    m = re.search(r"(\d+)", name)
    return (int(m.group(1)) if m else 10 ** 9, name)


def inspect_zip(zip_path: str) -> dict:
    """快速读取元数据；不解析 term_bank。"""
    with zipfile.ZipFile(str(zip_path)) as zf:
        names = set(zf.namelist())
        if "index.json" not in names:
            raise ValueError("不是 Yomitan 词典：缺少 index.json")
        index = _loads_json(zf.read("index.json"))
        if not isinstance(index, dict):
            raise ValueError("index.json 格式不正确")
        fmt = index.get("format")
        if fmt not in (3, "3"):
            raise ValueError(f"暂不支持 Yomitan format {fmt}（目前支持 format 3）")
        banks = sorted(
            (n for n in names if re.match(r"^term_bank_\d+\.json$", n)),
            key=_bank_sort_key,
        )
        meta_banks = sorted(
            (n for n in names if re.match(r"^term_meta_bank_\d+\.json$", n)),
            key=_bank_sort_key,
        )
        if not banks and not meta_banks:
            raise ValueError("词典里没有 term_bank_*.json 或 term_meta_bank_*.json")
        tag_banks = sorted(
            (n for n in names if re.match(r"^tag_bank_\d+\.json$", n)),
            key=_bank_sort_key,
        )
        kanji_banks = sorted(
            (n for n in names if re.match(r"^kanji_bank_\d+\.json$", n)),
            key=_bank_sort_key,
        )
        source_language = str(index.get("sourceLanguage") or "")
        kind = "term"
        if not banks:
            kind = "frequency"
            if not source_language and meta_banks:
                try:
                    with zf.open(meta_banks[0]) as fh:
                        sample = fh.read(8192).decode("utf-8", "replace")
                    if re.search(r"[\u3040-\u30ff]", sample):
                        source_language = "ja"
                    elif re.search(r"[A-Za-z]", sample):
                        source_language = "en"
                except Exception:
                    pass
        return {
            "title": str(index.get("title") or "未命名词典"),
            "revision": str(index.get("revision") or ""),
            "author": str(index.get("author") or ""),
            "url": str(index.get("url") or ""),
            "description": str(index.get("description") or ""),
            "attribution": str(index.get("attribution") or ""),
            "source_language": source_language,
            "target_language": str(index.get("targetLanguage") or ""),
            "format": int(fmt),
            "kind": kind,
            "banks": banks,
            "meta_banks": meta_banks,
            "tag_banks": tag_banks,
            "kanji_banks": kanji_banks,
            "zip_size": os.path.getsize(str(zip_path)),
        }


def normalize_query_text(text: str) -> str:
    """Fushi normalizeSearchTerm 的 Python 对应。"""
    s = str(text or "")[:2000]
    s = s.replace("\n", " ")
    # 常见 emoji/符号区间转空格（Fushi 使用 RemoveEmoji 的完整正则）
    s = re.sub(
        r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]+", " ", s)
    s = s.strip()
    s = strip_edge_punctuation(s)
    s = s.strip()
    s = re.sub(r"[\ud800-\udfff]", " ", s)
    return s


def strip_edge_punctuation(text: str) -> str:
    """去掉查询串首尾的 Unicode 标点/符号，保留中间标点。"""
    s = str(text or "")
    start = 0
    end = len(s)
    while start < end and unicodedata.category(s[start])[0] in ("P", "S"):
        start += 1
    while end > start and unicodedata.category(s[end - 1])[0] in ("P", "S"):
        end -= 1
    return s[start:end]


def normalize_term(text) -> str:
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u2013", "-").replace("\u2014", "-")
    s = s.strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s


_IRREGULAR_FORMS = {
    "went": "go", "gone": "go", "was": "be", "were": "be", "been": "be",
    "has": "have", "had": "have", "does": "do", "did": "do", "done": "do",
    "made": "make", "children": "child", "men": "man", "women": "woman",
    "mice": "mouse", "feet": "foot", "teeth": "tooth", "geese": "goose",
    "people": "person", "better": "good", "best": "good", "worse": "bad",
    "worst": "bad", "further": "far", "furthest": "far", "lay": "lie",
    "lain": "lie", "fell": "fall", "fallen": "fall", "felt": "feel",
    "left": "leave", "lost": "lose", "met": "meet", "paid": "pay",
    "said": "say", "sold": "sell", "sent": "send", "spent": "spend",
    "taught": "teach", "thought": "think", "told": "tell", "took": "take",
    "taken": "take", "wrote": "write", "written": "write", "spoke": "speak",
    "spoken": "speak", "brought": "bring", "bought": "buy", "caught": "catch",
    "chose": "choose", "chosen": "choose", "drove": "drive", "driven": "drive",
    "ate": "eat", "eaten": "eat", "gave": "give", "given": "give",
    "knew": "know", "known": "know", "saw": "see", "seen": "see",
    "came": "come", "became": "become", "began": "begin", "begun": "begin",
    "arose": "arise", "arisen": "arise", "awoke": "awake", "awoken": "awake",
    "bore": "bear", "borne": "bear", "born": "bear", "beat": "beat",
    "beaten": "beat", "bent": "bend", "bet": "bet", "bound": "bind",
    "bit": "bite", "bitten": "bite", "bled": "bleed", "blew": "blow",
    "blown": "blow", "broke": "break", "broken": "break", "bred": "breed",
    "built": "build", "burnt": "burn", "burst": "burst", "cast": "cast",
    "dealt": "deal", "dug": "dig", "drew": "draw", "drawn": "draw",
    "dreamt": "dream", "drank": "drink", "drunk": "drink", "fed": "feed",
    "fought": "fight", "found": "find", "fled": "flee", "flew": "fly",
    "flown": "fly", "forbade": "forbid", "forbidden": "forbid",
    "forgot": "forget", "forgotten": "forget", "froze": "freeze",
    "frozen": "freeze", "got": "get", "gotten": "get", "grew": "grow",
    "grown": "grow", "hung": "hang", "heard": "hear", "hid": "hide",
    "hidden": "hide", "hit": "hit", "held": "hold", "hurt": "hurt",
    "kept": "keep", "knelt": "kneel", "led": "lead", "lent": "lend",
    "lit": "light", "meant": "mean", "rode": "ride", "ridden": "ride",
    "rang": "ring", "rung": "ring", "rose": "rise", "risen": "rise",
    "ran": "run", "sang": "sing", "sung": "sing", "sank": "sink",
    "sunk": "sink", "sat": "sit", "shook": "shake", "shaken": "shake",
    "shone": "shine", "shot": "shoot", "showed": "show", "shown": "show",
    "shrank": "shrink", "shrunk": "shrink", "slept": "sleep", "slid": "slide",
    "sprang": "spring", "sprung": "spring", "stole": "steal",
    "stolen": "steal", "stuck": "stick", "stung": "sting", "stank": "stink",
    "stunk": "stink", "swam": "swim", "swum": "swim", "swore": "swear",
    "sworn": "swear", "threw": "throw", "thrown": "throw",
    "understood": "understand", "woke": "wake", "woken": "wake",
    "wore": "wear", "worn": "wear", "won": "win", "wound": "wind",
    "dying": "die", "lying": "lie", "tying": "tie",
}

_IRREGULAR_BASES = {v for v in _IRREGULAR_FORMS.values()}

# 英语中一个词形对应多个原形，或不可数/单复数同形时，不要使用通用后缀规则硬拆。
_ENGLISH_EXTRA_FORMS = {
    "axes": ("axe", "axis"),
    "bases": ("base", "basis"),
    "leaves": ("leaf", "leave"),
    "lives": ("life", "live"),
    "indices": ("index",),
    "indexes": ("index",),
    "criteria": ("criterion",),
    "phenomena": ("phenomenon",),
    "cacti": ("cactus",),
    "alumni": ("alumnus",),
    "media": ("medium",),
}
_ENGLISH_EXACT_ONLY = {
    "news", "series", "species", "fish", "sheep", "police", "may",
}


def _valid_english_variant(word: str, form: str) -> bool:
    """过滤 Yomitan 英语后缀规则的过度生成（used → us/U，lives → liv）。"""
    if not form or len(form) < 3:
        return False
    if word.endswith("ves") and form == word[:-2]:
        return False
    return True

_JP_RE = re.compile(
    r"[\u3005\u3006\u3007\u30FC\u3040-\u309F\u30A0-\u30FF"
    r"\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]")


def _jp_morph_variants(word: str):
    """日语没有空格，先做常见的活用还原（跳ねた -> 跳ねる）。"""
    w = normalize_term(word)
    if not w or not _JP_RE.search(w):
        return []
    out = []

    def add(x):
        x = normalize_term(x)
        if x and x != w and x not in out:
            out.append(x)

    # 一段动词/助动词的常见后缀；长的优先。
    for suffix, base in (
        ("ませんでした", "る"),
        ("ません", "る"),
        ("ました", "る"),
        ("なかった", "る"),
        ("なくて", "ない"),
        ("なかった", "ない"),
        ("ます", "る"),
        ("ません", "る"),
        ("た", "る"),
        ("て", "る"),
        ("ない", "る"),
        ("れば", "る"),
        ("よう", "る"),
        ("ろ", "る"),
    ):
        if len(w) > len(suffix) and w.endswith(suffix):
            add(w[:-len(suffix)] + base)

    # 五段动词的て/た形。
    godan = {
        "った": ("う", "つ", "る"),
        "いた": ("く",),
        "いだ": ("ぐ",),
        "した": ("す",),
        "んだ": ("ぬ", "ぶ", "む"),
    }
    for suffix, bases in godan.items():
        if len(w) > len(suffix) and w.endswith(suffix):
            stem = w[:-len(suffix)]
            for b in bases:
                add(stem + b)
    if w.endswith("した"):
        add(w[:-2] + "する")
    if w.endswith("来た") or w.endswith("きた"):
        add("来る")

    # ます形词干：履き -> 履く、食べ -> 食べる。
    if len(w) >= 2 and re.search(r"[\u3040-\u30FF]$", w):
        stem = w[:-1]
        for ending in "うくぐすつぬぶむる":
            add(stem + ending)
    return out


def _chinese_variants(word: str):
    try:
        from zhconv import convert
    except Exception:
        return []
    w = str(word or "")
    out = []
    for target in ("zh-hans", "zh-hant"):
        try:
            value = convert(w, target)
        except Exception:
            continue
        if value and value != w and value not in out:
            out.append(value)
    return out


def _kana_key(value: str) -> str:
    """片假名/平假名归一，用于前缀结果过滤，不用于展示。"""
    text = unicodedata.normalize("NFKC", str(value or ""))
    chars = []
    for ch in text:
        code = ord(ch)
        if 0x30A1 <= code <= 0x30F6:
            chars.append(chr(code - 0x60))
        else:
            chars.append(ch)
    return re.sub(r"\s+", "", "".join(chars)).lower()


def _kana_variants(word: str):
    """Yomitan 的日语文本预处理：片假名/平假名互转。"""
    w = normalize_term(word)
    if not w:
        return []
    out = []
    hira = "".join(
        chr(ord(c) - 0x60) if "\u30a1" <= c <= "\u30f6" else c
        for c in w)
    kata = "".join(
        chr(ord(c) + 0x60) if "\u3041" <= c <= "\u3096" else c
        for c in w)
    for x in (hira, kata):
        if x and x != w and x not in out:
            out.append(x)
    return out


def _morph_variants(word: str):
    """Yomitan 词典里没有 puddles/boots 这类屈折形式时的初步回退。"""
    w = normalize_term(word)
    out = []

    def add(x):
        x = normalize_term(x)
        if x and x != w and x not in out:
            out.append(x)

    mapped = _IRREGULAR_FORMS.get(w)
    if mapped:
        add(mapped)
    if w.endswith("'s") and len(w) > 2:
        add(w[:-2])
    if w.endswith("s'") and len(w) > 2:
        add(w[:-2])

    if w.endswith("ies") and len(w) > 4:
        add(w[:-3] + "y")
    if w.endswith("ves") and len(w) > 4:          # leaves -> leaf / life
        add(w[:-3] + "f")
        add(w[:-3] + "fe")
    if w.endswith("es") and len(w) > 3:
        add(w[:-2])
    if w.endswith("s") and not w.endswith("ss"):
        add(w[:-1])
    if w.endswith("ied") and len(w) > 4:
        add(w[:-3] + "y")
    if w.endswith("ed") and len(w) > 3:
        base = w[:-2]
        add(base)
        add(base + "e")
        if len(base) > 2 and base[-1] == base[-2]:
            add(base[:-1])
    if w.endswith("ing") and len(w) > 4:
        base = w[:-3]
        add(base)
        add(base + "e")
        if len(base) > 2 and base[-1] == base[-2]:
            add(base[:-1])
    if w.endswith("ier") and len(w) > 4:
        add(w[:-3] + "y")
    if w.endswith("iest") and len(w) > 5:
        add(w[:-4] + "y")
    if w.endswith("est") and len(w) > 4:
        add(w[:-3])
        add(w[:-2])
    if w.endswith("er") and len(w) > 3:
        add(w[:-2])
        add(w[:-1])
    if w.endswith("ily") and len(w) > 4:
        add(w[:-3] + "y")
    if w.endswith("ly") and len(w) > 4:
        add(w[:-2])
    return out


def _class_of(node: dict) -> str:
    data = node.get("data")
    if isinstance(data, dict):
        return str(data.get("class") or "")
    return ""


def _flatten_node(node, out: list, state: list, limit: int):
    if state[0] >= limit:
        return
    if node is None:
        return
    if isinstance(node, str):
        remain = max(0, limit - state[0])
        text = node[:remain]
        out.append(text)
        state[0] += len(text)
        return
    if isinstance(node, (int, float)):
        text = str(node)
        out.append(text)
        state[0] += len(text)
        return
    if isinstance(node, list):
        for item in node:
            if state[0] >= limit:
                break
            _flatten_node(item, out, state, limit)
        return
    if not isinstance(node, dict):
        return

    typ = str(node.get("type") or "")
    if typ in ("image", "audio", "video"):
        return

    tag = str(node.get("tag") or "").lower()
    if tag in ("style", "script", "img"):
        return

    cls = _class_of(node)
    if cls and any(part in cls for part in _SKIP_CLASS_PARTS):
        return

    content = node.get("content")
    if tag == "br":
        out.append("\n")
        state[0] += 1
        return

    block = tag in _BLOCK_TAGS
    if block:
        out.append("\n")
        state[0] += 1
    if tag == "li":
        out.append("• ")
        state[0] += 2
    _flatten_node(content, out, state, limit)
    if block:
        out.append("\n")
        state[0] += 1


def _contains_redirect(node) -> bool:
    if isinstance(node, str):
        return node.strip().lower() == "redirect"
    if isinstance(node, list):
        return any(_contains_redirect(x) for x in node)
    if isinstance(node, dict):
        return _contains_redirect(node.get("content"))
    return False


def _form_of_redirect(node) -> str:
    """non-lemma 的 [['base form', ['redirect']]] 取 base form。"""
    if not isinstance(node, list):
        return ""
    for item in node:
        if not isinstance(item, list) or not item:
            continue
        form = item[0]
        if isinstance(form, str) and form.strip():
            return form.strip()
    return ""


def flatten_glossary(glossary) -> str:
    out = []
    if isinstance(glossary, str):
        text = glossary
    else:
        _flatten_node(glossary, out, [0], MAX_GLOSS_CHARS)
        text = "".join(out)
    text = html.unescape(text)
    # 少量词典把 HTML 片段直接塞在字符串里；structured-content 不经过这里。
    if "<" in text and ">" in text:
        text = re.sub(r"<[^>]{1,200}>", " ", text)
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text


def _markup_text(out: list, state: list, text: str, limit: int, raw: bool = False):
    if not text or state[0] >= limit:
        return
    remain = max(0, limit - state[0])
    text = str(text)[:remain]
    if not raw:
        text = text.replace("[[", "[ [")
    out.append(text)
    state[0] += len(text)


def _markup_node(node, out: list, state: list, limit: int):
    if state[0] >= limit or node is None:
        return
    if isinstance(node, str):
        _markup_text(out, state, node, limit)
        return
    if isinstance(node, (int, float)):
        _markup_text(out, state, str(node), limit)
        return
    if isinstance(node, list):
        for item in node:
            if state[0] >= limit:
                break
            _markup_node(item, out, state, limit)
        return
    if not isinstance(node, dict):
        return
    typ = str(node.get("type") or "")
    if typ in ("image", "audio", "video"):
        return
    tag = str(node.get("tag") or "").lower()
    if tag in ("style", "script", "img"):
        return
    cls = _class_of(node)
    if cls and any(part in cls for part in _SKIP_CLASS_PARTS):
        return

    content = node.get("content")
    wrappers = []
    if tag in ("b", "strong"):
        wrappers.append("b")
    if tag in ("i", "em"):
        wrappers.append("i")
    if tag in ("u", "ins"):
        wrappers.append("u")
    if tag in ("s", "del", "strike"):
        wrappers.append("s")
    style = node.get("style")
    if isinstance(style, dict):
        weight = str(style.get("fontWeight") or "").lower()
        if weight in ("bold", "700", "800", "900"):
            wrappers.append("b")
        if str(style.get("fontStyle") or "").lower() == "italic":
            wrappers.append("i")
        deco = str(style.get("textDecorationLine") or style.get("textDecoration") or "").lower()
        if "underline" in deco:
            wrappers.append("u")
        if "line-through" in deco:
            wrappers.append("s")
        color = str(style.get("color") or "").strip()
        if re.match(r"^#[0-9a-fA-F]{3,8}$", color):
            wrappers.append("c=" + color)

    if tag in _BLOCK_TAGS or tag in ("tr",):
        _markup_text(out, state, "\n", limit)
    if tag == "li":
        _markup_text(out, state, "• ", limit)
    if tag in ("td", "th") and content:
        # 表格单元格之间加分隔符；内容本身仍会递归。
        pass

    for w in wrappers:
        _markup_text(out, state, f"[[{w}]]", limit, raw=True)
    _markup_node(content, out, state, limit)
    for w in reversed(wrappers):
        _markup_text(out, state, f"[[/{w.split('=')[0]}]]", limit, raw=True)
    if tag in _BLOCK_TAGS or tag in ("tr",):
        _markup_text(out, state, "\n", limit)
    if tag in ("td", "th"):
        _markup_text(out, state, " | ", limit)


_MARKUP_TOKEN_RE = re.compile(r"\[\[(/?)(b|i|u|s|c)(?:=([^\]]+))?\]\]")


def flatten_markup(glossary) -> str:
    out = []
    if isinstance(glossary, str):
        text = glossary
    else:
        _markup_node(glossary, out, [0], MAX_GLOSS_CHARS)
        text = "".join(out)
    text = html.unescape(text)
    if "<" in text and ">" in text:
        text = re.sub(r"<[^>]{1,200}>", " ", text)
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text


def strip_markup(text: str) -> str:
    text = _MARKUP_TOKEN_RE.sub("", text or "")
    return text.replace("[[/b]]", "").replace("[[/i]]", "").replace("[[/u]]", "").replace("[[/s]]", "").replace("[[/c]]", "")


_HTML_ALLOWED = {
    "div", "span", "p", "b", "i", "em", "strong", "u", "s", "del",
    "ol", "ul", "li", "br", "a", "details", "summary", "table", "thead",
    "tbody", "tr", "td", "th", "ruby", "rt", "rp", "sup", "sub", "small",
    "section", "dl", "dt", "dd",
}


def _css_style(style) -> str:
    if not isinstance(style, dict):
        return ""
    parts = []
    for key, value in style.items():
        name = re.sub(r"([A-Z])", lambda m: "-" + m.group(1).lower(), str(key))
        if isinstance(value, (int, float)) and name in (
                "margin-top", "margin-left", "margin-right", "margin-bottom"):
            value = f"{value}em"
        parts.append(f"{name}:{value}")
    return ";".join(parts)


def _html_node(node, out: list, state: list, limit: int):
    if state[0] >= limit or node is None:
        return
    if isinstance(node, str):
        text = html.escape(node[:max(0, limit - state[0])], quote=False)
        out.append(text)
        state[0] += len(text)
        return
    if isinstance(node, (int, float)):
        text = html.escape(str(node), quote=False)
        out.append(text)
        state[0] += len(text)
        return
    if isinstance(node, list):
        for item in node:
            if state[0] >= limit:
                break
            _html_node(item, out, state, limit)
        return
    if not isinstance(node, dict):
        return
    typ = str(node.get("type") or "")
    if typ in ("image", "audio", "video"):
        return
    tag = str(node.get("tag") or "").lower()
    if tag in ("style", "script", "img", "audio", "video"):
        return

    content = node.get("content")
    if tag not in _HTML_ALLOWED:
        _html_node(content, out, state, limit)
        return

    attrs = []
    data = node.get("data")
    if isinstance(data, dict):
        for key, value in data.items():
            key = str(key)
            if key == "class":
                attrs.append(('data-sc-class', str(value)))
                attrs.append(('class', str(value)))
            else:
                # Yomitan structured-content 的 data 键统一映射为
                # data-sc-<key>；词典 styles.css 依赖这个前缀。
                attr_key = key if key.startswith("sc-") else f"sc-{key}"
                attrs.append((f"data-{attr_key}", str(value)))
    style = _css_style(node.get("style"))
    if style:
        attrs.append(("style", style))
    for key in ("class", "href", "title", "lang", "colspan", "rowspan"):
        if key in node and node[key] is not None:
            attrs.append((key, str(node[key])))
    attr_text = "".join(
        f' {html.escape(k, quote=True)}="{html.escape(v, quote=True)}"' for k, v in attrs)
    if tag == "br":
        out.append("<br>")
        state[0] += 4
        return
    out.append(f"<{tag}{attr_text}>")
    _html_node(content, out, state, limit)
    out.append(f"</{tag}>")


def flatten_html(glossary) -> str:
    """保留 Yomitan data-sc-class，供词典自己的 styles.css 使用。"""
    out = []
    _html_node(glossary, out, [0], MAX_HTML_CHARS)
    return "".join(out)


def html_to_text(text: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", text or "", flags=re.I)
    text = re.sub(r"</(?:div|p|li|tr|details|summary|h[1-6])>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]{1,200}>", " ", text)
    text = html.unescape(text).replace("\xa0", " ")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text



def _read_frequency_data(zf, meta_banks: list) -> dict:
    """term_meta: ["term", "freq", {"value":1000,"displayValue":"S1"}]"""
    data = {}
    for name in meta_banks:
        try:
            entries = _loads_json(zf.read(name))
        except Exception:
            continue
        for item in entries or []:
            if not isinstance(item, list) or len(item) < 3 or item[1] != 'freq':
                continue
            norm = normalize_term(item[0])
            payload = item[2]
            value = None
            label = ''
            if isinstance(payload, dict):
                value = payload.get('value', payload.get('frequency'))
                label = str(payload.get('displayValue') or payload.get('display') or '')
            elif isinstance(payload, (int, float)):
                value = payload
            try:
                value = int(value)
            except (TypeError, ValueError):
                continue
            cur = data.get(norm)
            if cur is None or value < cur[0]:
                data[norm] = (value, label)
            elif value == cur[0] and label and label not in cur[1]:
                data[norm] = (cur[0], (cur[1] + ' ' + label).strip())
    return data


def _entry_tags(entry) -> str:
    tags = []
    for idx in (2, 7):
        if len(entry) > idx:
            raw = str(entry[idx] or '')
            # Yomitan 用 NBSP 表示 tag 内部的普通空格；
            # 这里只能按 ASCII 空白切分，不能把 NBSP 当分隔符。
            for t in re.split(r"[ \t\r\n]+", raw):
                t = t.strip()
                if t and t not in tags:
                    tags.append(t)
    return " ".join(tags)

def _make_meta(index_info: dict) -> dict:
    return {
        "title": index_info["title"],
        "revision": index_info["revision"],
        "author": index_info["author"],
        "url": index_info["url"],
        "description": index_info["description"],
        "attribution": index_info["attribution"],
        "source_language": index_info["source_language"],
        "target_language": index_info["target_language"],
        "kind": index_info.get("kind") or "term",
        "format": str(index_info["format"]),
    }


def build_index(zip_path: str, db_path: Path = INDEX_PATH,
                progress: Optional[Callable[[int, int, str], None]] = None) -> dict:
    """从 Yomitan zip 建立 SQLite；返回词典元数据。"""
    zip_path = Path(zip_path)
    t_all = time.perf_counter()
    t = time.perf_counter()
    index_info = inspect_zip(str(zip_path))
    t_inspect = time.perf_counter() - t
    banks = index_info["banks"]
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_name(db_path.name + ".building")
    try:
        if tmp.exists():
            tmp.unlink()
    except OSError:
        pass

    conn = None
    entry_count = 0
    try:
        t_schema = time.perf_counter()
        conn = sqlite3.connect(str(tmp))
        conn.execute("PRAGMA journal_mode=OFF")
        conn.execute("PRAGMA synchronous=OFF")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "CREATE TABLE terms ("
            "id INTEGER PRIMARY KEY, term TEXT, norm TEXT, reading TEXT, "
            "pos TEXT, score REAL, gloss TEXT, markup TEXT, html TEXT, freq INTEGER, "
            "freq_label TEXT, tags TEXT, bank TEXT, seq INTEGER)"
        )
        conn.execute(
            "CREATE TABLE inflections ("
            "term TEXT, norm TEXT, reading TEXT, form_of TEXT, bank TEXT, seq INTEGER)"
        )
        conn.execute(
            "CREATE TABLE tags ("
            "tag TEXT PRIMARY KEY, category TEXT, sort_order INTEGER, "
            "label TEXT, notes TEXT)"
        )
        conn.execute(
            "CREATE TABLE term_meta ("
            "term TEXT, norm TEXT, type TEXT, data TEXT, bank TEXT, seq INTEGER)"
        )
        conn.execute(
            "CREATE TABLE kanji ("
            "character TEXT, onyomi TEXT, kunyomi TEXT, tags TEXT, "
            "data BLOB, bank TEXT, seq INTEGER)"
        )

        meta = _make_meta(index_info)
        meta["schema_version"] = "3"
        conn.executemany("INSERT INTO meta(key,value) VALUES(?,?)", meta.items())
        t_schema = time.perf_counter() - t_schema
        _import_timing(
            f"开始 {zip_path.name}：inspect={t_inspect:.3f}s schema={t_schema:.3f}s "
            f"banks={len(banks)}")

        with zipfile.ZipFile(str(zip_path)) as zf:
            t_sidecar = time.perf_counter()
            styles_css = ""
            try:
                if "styles.css" in zf.namelist():
                    styles_css = zf.read("styles.css").decode("utf-8", "replace")
            except Exception:
                styles_css = ""
            freq_data = ({} if not banks
                         else _read_frequency_data(zf, index_info.get("meta_banks") or []))
            # tag_bank
            tag_rows = []
            for name in index_info.get("tag_banks") or []:
                try:
                    data = _loads_json(zf.read(name)) or []
                except Exception:
                    continue
                for seq, item in enumerate(data):
                    if not isinstance(item, list) or len(item) < 3:
                        continue
                    tag = str(item[0] or "").strip()
                    if not tag:
                        continue
                    notes = item[4] if len(item) > 4 else ""
                    tag_rows.append((
                        tag, str(item[1] or ""), int(item[2] or 0),
                        str(item[3] or ""),
                        json.dumps(notes, ensure_ascii=False)))
            if tag_rows:
                conn.executemany(
                    "INSERT OR REPLACE INTO tags(tag,category,sort_order,label,notes) "
                    "VALUES(?,?,?,?,?)", tag_rows)
            # term_meta（频率之外的数据也保留）
            meta_rows = []
            for name in index_info.get("meta_banks") or []:
                try:
                    data = _loads_json(zf.read(name)) or []
                except Exception:
                    continue
                for seq, item in enumerate(data):
                    if not isinstance(item, list) or len(item) < 3:
                        continue
                    term = str(item[0] or "").strip()
                    if not term:
                        continue
                    meta_rows.append((
                        term, normalize_term(term), str(item[1] or ""),
                        json.dumps(item[2], ensure_ascii=False), name, seq))
                    if len(meta_rows) >= 5000:
                        conn.executemany(
                            "INSERT INTO term_meta(term,norm,type,data,bank,seq) "
                            "VALUES(?,?,?,?,?,?)", meta_rows)
                        meta_rows.clear()
            if meta_rows:
                conn.executemany(
                    "INSERT INTO term_meta(term,norm,type,data,bank,seq) "
                    "VALUES(?,?,?,?,?,?)", meta_rows)
                meta_rows.clear()
            # kanji_bank
            kanji_rows = []
            for name in index_info.get("kanji_banks") or []:
                try:
                    data = _loads_json(zf.read(name)) or []
                except Exception:
                    continue
                for seq, item in enumerate(data):
                    if not isinstance(item, list) or len(item) < 6:
                        continue
                    ch = str(item[0] or "").strip()
                    if not ch:
                        continue
                    try:
                        blob = b"J1" + zlib.compress(
                            _dumps_json_bytes(item[4]), 1)
                    except Exception:
                        blob = b""
                    kanji_rows.append((
                        ch, str(item[1] or ""), str(item[2] or ""),
                        str(item[3] or ""), blob, name, seq))
            if kanji_rows:
                conn.executemany(
                    "INSERT INTO kanji(character,onyomi,kunyomi,tags,data,bank,seq) "
                    "VALUES(?,?,?,?,?,?,?)", kanji_rows)
            conn.commit()
            _import_timing(
                f"sidecar={time.perf_counter() - t_sidecar:.3f}s"
                f" tags={len(tag_rows)} freq={len(freq_data)}")
            infl_rows = []
            for bi, name in enumerate(banks, 1):
                t_bank = time.perf_counter()
                if progress:
                    progress(bi - 1, len(banks), f"正在读取 {name}…")
                with zf.open(name) as f:
                    t_read = time.perf_counter()
                    raw = f.read()
                    t_read = time.perf_counter() - t_read
                t_parse = time.perf_counter()
                data = _loads_json(raw)
                t_parse = time.perf_counter() - t_parse
                t_transform = time.perf_counter()
                compress_s = 0.0
                normalize_s = 0.0
                insert_s = 0.0
                entry_total = 0
                rows = []
                for seq, entry in enumerate(data or []):
                    if not isinstance(entry, list) or len(entry) < 6:
                        continue
                    term = str(entry[0] or "").strip()
                    if not term:
                        continue
                    entry_total += 1
                    pos = str(entry[2] or "").strip()
                    reading = str(entry[1] or "").strip()
                    # non-lemma 不直接展示，但保留词形 -> 辞书形映射，
                    # 对应 Yomitan 的 dictionary-defined deinflection。
                    if pos == "non-lemma":
                        form_of = _form_of_redirect(entry[5])
                        if form_of:
                            tn = time.perf_counter()
                            norm = normalize_term(term)
                            normalize_s += time.perf_counter() - tn
                            infl_rows.append((
                                term, norm, reading,
                                form_of, name, seq))
                            if len(infl_rows) >= 2000:
                                conn.executemany(
                                    "INSERT INTO inflections(term,norm,reading,form_of,bank,seq) "
                                    "VALUES(?,?,?,?,?,?)", infl_rows)
                                infl_rows.clear()
                        continue
                    content = entry[5]
                    if content is None or content == "" or content == []:
                        continue
                    # Yomitan 的 structured-content 原样压缩保存，查到时再
                    # 转 HTML。导入不再逐条 flatten/html_to_text，速度提升
                    # 主要来自这里；旧索引的纯 HTML 仍然兼容。
                    try:
                        tc = time.perf_counter()
                        html_blob = b"J1" + zlib.compress(
                            _dumps_json_bytes(content), 1)
                        compress_s += time.perf_counter() - tc
                    except Exception:
                        continue
                    glossary = ""
                    markup = ""
                    reading = str(entry[1] or "").strip()
                    try:
                        score = float(entry[4])
                    except (TypeError, ValueError):
                        score = 0.0
                    tn = time.perf_counter()
                    norm = normalize_term(term)
                    normalize_s += time.perf_counter() - tn
                    freq, freq_label = freq_data.get(norm, (None, ""))
                    rows.append((
                        term, norm, reading, pos, score, glossary, markup, html_blob,
                        freq, freq_label, _entry_tags(entry), name, seq,
                    ))
                    entry_count += 1
                    if len(rows) >= 1000:
                        ti = time.perf_counter()
                        conn.executemany(
                            "INSERT INTO terms(term,norm,reading,pos,score,gloss,markup,html,"
                            "freq,freq_label,tags,bank,seq) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                        insert_s += time.perf_counter() - ti
                        rows.clear()
                if rows:
                    ti = time.perf_counter()
                    conn.executemany(
                        "INSERT INTO terms(term,norm,reading,pos,score,gloss,markup,html,"
                        "freq,freq_label,tags,bank,seq) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                    insert_s += time.perf_counter() - ti
                if infl_rows:
                    ti = time.perf_counter()
                    conn.executemany(
                        "INSERT INTO inflections(term,norm,reading,form_of,bank,seq) "
                        "VALUES(?,?,?,?,?,?)", infl_rows)
                    insert_s += time.perf_counter() - ti
                    infl_rows.clear()
                t_commit = time.perf_counter()
                conn.commit()
                t_commit = time.perf_counter() - t_commit
                _import_timing(
                    f"bank {bi}/{len(banks)} {name} entries={entry_total} "
                    f"read={t_read:.3f}s parse={t_parse:.3f}s "
                    f"transform={time.perf_counter() - t_transform:.3f}s "
                    f"compress={compress_s:.3f}s normalize={normalize_s:.3f}s "
                    f"insert={insert_s:.3f}s commit={t_commit:.3f}s "
                    f"bank_total={time.perf_counter() - t_bank:.3f}s")
                if progress:
                    progress(bi, len(banks), f"已读取 {name}")

        t_index = time.perf_counter()
        conn.execute("CREATE INDEX idx_terms_norm ON terms(norm)")
        conn.execute("CREATE INDEX idx_terms_reading ON terms(reading)")
        conn.execute("CREATE INDEX idx_infl_norm ON inflections(norm)")
        conn.execute("CREATE INDEX idx_meta_norm ON term_meta(norm)")
        conn.execute("CREATE INDEX idx_kanji_char ON kanji(character)")
        conn.execute("INSERT INTO meta(key,value) VALUES('entry_count',?)", (str(entry_count),))
        conn.commit()
        t_index = time.perf_counter() - t_index
        _import_timing(f"indexes={t_index:.3f}s create_index_done")
        conn.close()
        conn = None
        os.replace(str(tmp), str(db_path))
        styles_file = ""
        if styles_css:
            css_path = db_path.with_suffix(".css")
            try:
                css_path.write_text(styles_css, encoding="utf-8")
                styles_file = css_path.name
            except OSError:
                styles_file = ""
        if progress:
            progress(len(banks), len(banks), "词典索引建立完成")
        _import_timing(
            f"完成 {zip_path.name}：total={time.perf_counter() - t_all:.3f}s "
            f"inspect={t_inspect:.3f}s entries={entry_count} "
            f"db={db_path.stat().st_size / 1024 / 1024:.1f}MB")
        return {
            **index_info,
            "entry_count": entry_count,
            "db_path": str(db_path),
            "styles_file": styles_file,
        }
    except Exception:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def format_size(num_bytes: int) -> str:
    try:
        n = float(num_bytes)
    except (TypeError, ValueError):
        return "0 B"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} GB"


class YomitanDictionary:
    def __init__(self, db_path: Path = INDEX_PATH):
        self.db_path = Path(db_path)

    @property
    def available(self) -> bool:
        try:
            return self.db_path.is_file() and self.db_path.stat().st_size > 1024
        except OSError:
            return False

    def info(self) -> dict:
        if not self.available:
            return {}
        try:
            conn = sqlite3.connect(f"file:{self.db_path.as_posix()}?mode=ro", uri=True)
            try:
                rows = dict(conn.execute("SELECT key,value FROM meta").fetchall())
            finally:
                conn.close()
            out = dict(rows)
            try:
                out["entry_count"] = int(rows.get("entry_count") or 0)
            except (TypeError, ValueError):
                out["entry_count"] = 0
            out["db_path"] = str(self.db_path)
            try:
                out["db_size"] = self.db_path.stat().st_size
            except OSError:
                out["db_size"] = 0
            return out
        except Exception:
            return {}

    def _connect(self):
        key = str(self.db_path)
        if key not in _READING_INDEX_READY:
            with _READING_INDEX_LOCK:
                if key not in _READING_INDEX_READY:
                    try:
                        # 旧索引没有 reading 索引；补一次，避免 reading 补查全表扫描。
                        rw = sqlite3.connect(str(self.db_path), timeout=5)
                        try:
                            rw.execute(
                                "CREATE INDEX IF NOT EXISTS idx_terms_reading ON terms(reading)")
                            rw.commit()
                        finally:
                            rw.close()
                        _READING_INDEX_READY.add(key)
                    except sqlite3.Error:
                        pass
        conn = sqlite3.connect(f"file:{self.db_path.as_posix()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def _select_terms(self, conn, where: str, params: tuple, limit: int, order: str = "score DESC, id"):
        try:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(terms)").fetchall()}
        except sqlite3.Error:
            cols = set()
        if {"markup", "freq", "freq_label", "tags"} <= cols:
            has_html = "html" in cols
            fields = ("term,norm,reading,pos,score,gloss,markup,"
                      + ("html," if has_html else "NULL AS html,")
                      + "freq,freq_label,tags")
            rich = True
        else:
            fields = ("term,norm,reading,pos,score,gloss,"
                      "NULL AS markup,NULL AS html,NULL AS freq,NULL AS freq_label,pos AS tags")
            rich = False
        if not rich:
            order = ("length(norm), score DESC, id" if "length(norm)" in order
                     else "score DESC, id")
        sql = (f"SELECT {fields} FROM terms WHERE {where} "
               f"ORDER BY {order} LIMIT {int(limit)}")
        rows = conn.execute(sql, params).fetchall()
        if rich:
            out = []
            for row in rows:
                d = dict(row)
                if not d.get("gloss") and d.get("markup"):
                    d["gloss"] = strip_markup(d["markup"])
                html_value = d.get("html")
                if isinstance(html_value, (bytes, bytearray)):
                    raw = bytes(html_value)
                    try:
                        if raw.startswith(b"J1"):
                            content = _loads_json(zlib.decompress(raw[2:]))
                            d["html"] = flatten_html(content)
                        else:
                            d["html"] = zlib.decompress(raw).decode("utf-8", "replace")
                    except Exception:
                        d["html"] = ""
                out.append(d)
            return out
        return rows

    def lookup(self, phrases) -> dict:
        """phrases 按“最长词组→单词”排列；返回匹配到的词组和词条。"""
        candidates = []
        for p in phrases or []:
            p = normalize_term(p)
            if p and p not in candidates:
                candidates.append(p)
        if not candidates or not self.available:
            return {"match": "", "entries": [], "prefix": False}

        conn = self._connect()
        try:
            # 一次查出所有候选的精确结果，避免每个候选单独打开/关闭一次 SQLite。
            placeholders = ",".join("?" for _ in candidates)
            rows = self._select_terms(
                conn,
                f"norm IN ({placeholders})",
                tuple(candidates),
                400,
                "freq IS NULL, freq ASC, score DESC, id",
            )
            by_norm = {}
            for row in rows:
                by_norm.setdefault(row["norm"], []).append(dict(row))
            for phrase in candidates:
                if len(phrase) <= 1:
                    continue
                if phrase in by_norm:
                    return {"match": phrase, "entries": by_norm[phrase], "prefix": False}

            # 日语候选是连续子串，先对常见活用做一次批量还原。
            jp_variants = []
            jp_from = {}
            for phrase in candidates:
                if len(phrase) > 10:
                    continue
                for variant in _jp_morph_variants(phrase):
                    if variant not in jp_from:
                        jp_from[variant] = phrase
                        jp_variants.append(variant)
                    if len(jp_variants) >= 300:
                        break
                if len(jp_variants) >= 300:
                    break
            if jp_variants:
                jp_placeholders = ",".join("?" for _ in jp_variants)
                jp_rows = self._select_terms(
                    conn,
                    f"norm IN ({jp_placeholders})",
                    tuple(jp_variants),
                    400,
                    "freq IS NULL, freq ASC, score DESC, id",
                )
                jp_by_norm = {}
                for row in jp_rows:
                    jp_by_norm.setdefault(row["norm"], []).append(dict(row))
                for variant in jp_variants:
                    if variant in jp_by_norm:
                        return {
                            "match": variant,
                            "entries": jp_by_norm[variant],
                            "prefix": False,
                            "lemmatized_from": jp_from[variant],
                        }

            # Yomitan 词典自带的 non-lemma 词形映射（formOf/redirect）。
            try:
                infl_placeholders = ",".join("?" for _ in candidates)
                infl_rows = conn.execute(
                    f"SELECT norm,form_of FROM inflections WHERE norm IN ({infl_placeholders})",
                    tuple(candidates)).fetchall()
                infl_map = {row[0]: row[1] for row in infl_rows if row[1]}
            except sqlite3.Error:
                infl_map = {}
            for phrase in candidates:
                form_of = infl_map.get(phrase)
                if form_of and normalize_term(form_of) != phrase:
                    rows = self._select_terms(
                        conn, "norm=?", (normalize_term(form_of),), 30,
                        "freq IS NULL, freq ASC, score DESC, id")
                    if rows:
                        return {
                            "match": form_of,
                            "entries": [dict(r) for r in rows],
                            "prefix": False,
                            "lemmatized_from": phrase,
                        }

            # 词组最后一位有屈折时也尝试：muddy puddles -> muddy puddle
            for phrase in candidates:
                parts = phrase.split()
                if len(parts) < 2:
                    continue
                for variant in _morph_variants(parts[-1]):
                    cand = " ".join(parts[:-1] + [variant])
                    rows = self._select_terms(
                        conn, "norm=?", (cand,), 30,
                        "freq IS NULL, freq ASC, score DESC, id")
                    if rows:
                        return {
                            "match": cand,
                            "entries": [dict(r) for r in rows],
                            "prefix": False,
                            "lemmatized_from": phrase,
                        }

            # 精确词组/单词都没命中时，尝试 puddles -> puddle、boots -> boot
            for phrase in candidates:
                if len(phrase) == 1 and phrase in by_norm:
                    return {"match": phrase, "entries": by_norm[phrase], "prefix": False}

            word = candidates[-1]
            for variant in _morph_variants(word):
                rows = self._select_terms(
                    conn, "norm=?", (variant,), 30,
                    "freq IS NULL, freq ASC, score DESC, id")
                if rows:
                    return {
                        "match": variant,
                        "entries": [dict(r) for r in rows],
                        "prefix": False,
                        "lemmatized_from": word,
                    }

            # 没精确命中时，用最短候选做前缀建议；不把它当成命中的词组。
            # 用范围比较而不是 LIKE ?||'%'，SQLite 才能走 norm 索引。
            upper = word + "\uffff"
            rows = self._select_terms(
                conn, "norm >= ? AND norm < ?", (word, upper), 12,
                "length(norm), freq IS NULL, freq ASC, score DESC, id")
            return {"match": word, "entries": [dict(r) for r in rows], "prefix": True}
        finally:
            conn.close()

    def lookup_groups(self, phrases, limit: int = 8) -> list:
        """日语连词查词：返回所有精确命中的候选子串，而不仅是第一个。

        例如候选里有 長靴 / 長 / 靴，Yomitan 会把多个词条一起展示；
        这里用一次 SQL 批量取回，避免逐字查询造成卡顿。
        """
        candidates = []
        for p in phrases or []:
            p = normalize_term(p)
            if p and p not in candidates:
                candidates.append(p)
        if not candidates or not self.available:
            return []
        conn = self._connect()
        try:
            placeholders = ",".join("?" for _ in candidates)
            rows = self._select_terms(
                conn,
                f"norm IN ({placeholders})",
                tuple(candidates),
                400,
                "freq IS NULL, freq ASC, score DESC, id",
            )
            by_norm = {}
            for row in rows:
                by_norm.setdefault(row["norm"], []).append(dict(row))
            out = []
            for phrase in candidates:
                if phrase in by_norm:
                    out.append({
                        "match": phrase,
                        "entries": by_norm[phrase],
                        "prefix": False,
                    })
                    if len(out) >= limit:
                        break
            return out
        finally:
            conn.close()

    def tag_map(self) -> dict:
        try:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT tag,category,sort_order,label,notes FROM tags").fetchall()
            finally:
                conn.close()
            return {str(r[0]): {
                "category": str(r[1] or ""),
                "order": int(r[2] or 0),
                "label": str(r[3] or ""),
                "notes": str(r[4] or ""),
            } for r in rows}
        except sqlite3.Error:
            return {}

    def meta_map(self, norms, types=None) -> dict:
        values = []
        for n in norms or []:
            n = normalize_term(n)
            if n and n not in values:
                values.append(n)
        if not values:
            return {}
        try:
            conn = self._connect()
            try:
                placeholders = ",".join("?" for _ in values)
                sql = (f"SELECT norm,type,data FROM term_meta WHERE norm IN ({placeholders})")
                rows = conn.execute(sql, tuple(values)).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            return {}
        out = {}
        for norm, typ, data in rows:
            typ = str(typ or "")
            if types and typ not in types:
                continue
            try:
                payload = json.loads(data)
            except Exception:
                continue
            out.setdefault(norm, {}).setdefault(typ, []).append(payload)
        return out

    def lookup_kanji(self, characters) -> list:
        chars = []
        for ch in characters or "":
            if ch and ch not in chars:
                chars.append(ch)
        if not chars:
            return []
        try:
            conn = self._connect()
            try:
                placeholders = ",".join("?" for _ in chars)
                rows = conn.execute(
                    "SELECT character,onyomi,kunyomi,tags,data,bank,seq "
                    f"FROM kanji WHERE character IN ({placeholders}) ORDER BY seq",
                    tuple(chars)).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            return []
        out = []
        for row in rows:
            data = row[4]
            html = ""
            if isinstance(data, (bytes, bytearray)):
                raw = bytes(data)
                try:
                    if raw.startswith(b"J1"):
                        html = flatten_html(_loads_json(zlib.decompress(raw[2:])))
                    else:
                        html = zlib.decompress(raw).decode("utf-8", "replace")
                except Exception:
                    html = ""
            out.append({
                "term": str(row[0] or ""),
                "reading": str(row[2] or row[1] or ""),
                "pos": "kanji",
                "score": 0.0,
                "gloss": "",
                "markup": "",
                "html": html,
                "freq": None,
                "freq_label": "",
                "tags": str(row[3] or ""),
                "kind": "kanji",
            })
        return out

    def lookup_reading_groups(self, readings, limit: int = 16) -> list:
        """按 reading 补查同读音词条（ドロンコ -> 泥んこ/泥）。"""
        values = []
        for r in readings or []:
            r = normalize_term(r)
            if r and r not in values:
                values.append(r)
        if not values or not self.available:
            return []
        conn = self._connect()
        try:
            placeholders = ",".join("?" for _ in values)
            rows = self._select_terms(
                conn,
                f"reading IN ({placeholders})",
                tuple(values),
                600,
                "freq IS NULL, freq ASC, score DESC, id",
            )
            by_reading = {}
            for row in rows:
                by_reading.setdefault(row["reading"], []).append(dict(row))
            out = []
            for reading in values:
                if reading in by_reading:
                    out.append({
                        "match": reading,
                        "entries": by_reading[reading],
                        "prefix": False,
                    })
                    if len(out) >= limit:
                        break
            return out
        finally:
            conn.close()


# ---------- 多词典注册表 ----------

def _dictionary_id(title: str, revision: str = "") -> str:
    raw = (str(title or "") + "\x1f" + str(revision or "")).encode("utf-8", "replace")
    return hashlib.sha1(raw).hexdigest()[:12]


def dictionary_db_path(info: dict) -> Path:
    ident = _dictionary_id(info.get("title") or "", info.get("revision") or "")
    return DICT_DIR / f"yomitan_{ident}.sqlite"


def _read_registry() -> list:
    try:
        data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError, TypeError):
        return []


def _write_registry(entries: list):
    DICT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = REGISTRY_PATH.with_name(REGISTRY_PATH.name + ".tmp")
    tmp.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, REGISTRY_PATH)


def _normalize_entry(entry: dict) -> Optional[dict]:
    if not isinstance(entry, dict):
        return None
    fmt = str(entry.get("format") or "yomitan")
    db = str(entry.get("db") or "")
    if fmt == "mdx":
        # MDX 挂载原始文件，不复制到词典目录；db 只是注册表占位。
        if not db:
            db = "mdx_" + str(entry.get("id") or "mount") + ".mount"
        if Path(db).name != db:
            return None
    elif not db or Path(db).name != db:
        return None
    out = {
        "id": str(entry.get("id") or _dictionary_id(entry.get("title") or "", entry.get("revision") or "")),
        "title": str(entry.get("title") or "Yomitan 词典"),
        "revision": str(entry.get("revision") or ""),
        "db": db,
        "entry_count": int(entry.get("entry_count") or 0),
        "db_size": int(entry.get("db_size") or 0),
        "enabled": bool(entry.get("enabled", True)),
        "imported_at": float(entry.get("imported_at") or 0),
        "source_zip": str(entry.get("source_zip") or ""),
        "styles_file": str(entry.get("styles_file") or ""),
        "source_language": str(entry.get("source_language") or ""),
        "target_language": str(entry.get("target_language") or ""),
        "kind": str(entry.get("kind") or "term"),
        "format": fmt,
    }
    if fmt == "mdx":
        out["mdx_path"] = str(entry.get("mdx_path") or "")
        out["mdd_paths"] = [str(x) for x in (entry.get("mdd_paths") or [])]
        # MDX 标题可能带版本换行；同时修正已知日语 MDX 的语言元数据。
        # Jitendex 的 key 是内部编号，旧版本导入时曾被识别成 en。
        out["title"] = re.sub(r"\s+", " ", str(out.get("title") or "")).strip()
        haystack = (out["title"] + " " + out["mdx_path"]).lower()
        if "jitendex" in haystack:
            out["source_language"] = "ja"
    return out


def load_dictionaries() -> list:
    """读取多词典列表；旧版 yomitan.sqlite 自动迁移成第一条。"""
    with _registry_lock:
        if REGISTRY_PATH.exists():
            entries = [e for e in (_normalize_entry(x) for x in _read_registry()) if e]
        else:
            entries = []
            if INDEX_PATH.exists():
                info = YomitanDictionary(INDEX_PATH).info()
                if info:
                    entries.append(_normalize_entry({
                        "id": _dictionary_id(info.get("title"), info.get("revision")),
                        "title": info.get("title") or "Yomitan 词典",
                        "revision": info.get("revision") or "",
                        "db": INDEX_PATH.name,
                        "entry_count": info.get("entry_count") or 0,
                        "db_size": info.get("db_size") or 0,
                        "enabled": True,
                        "imported_at": time.time(),
                    }))
            _write_registry(entries)
        # 只保留仍存在的索引/挂载文件
        valid = []
        for e in entries:
            if e.get("format") == "mdx":
                if Path(str(e.get("mdx_path") or "")).is_file():
                    valid.append(e)
            elif (DICT_DIR / e["db"]).is_file():
                valid.append(e)
        if len(valid) != len(entries):
            _write_registry(valid)
        return valid


def save_dictionaries(entries: list):
    clean = [e for e in (_normalize_entry(x) for x in entries) if e]
    with _registry_lock:
        _write_registry(clean)


def register_dictionary(info: dict, db_path: Path, source_zip: str = "") -> dict:
    entry = _normalize_entry({
        "id": _dictionary_id(info.get("title") or "", info.get("revision") or ""),
        "title": info.get("title") or "Yomitan 词典",
        "revision": info.get("revision") or "",
        "db": Path(db_path).name,
        "entry_count": info.get("entry_count") or 0,
        "db_size": Path(db_path).stat().st_size if Path(db_path).exists() else 0,
        "enabled": True,
        "imported_at": time.time(),
        "source_zip": source_zip,
        "styles_file": str(info.get("styles_file") or ""),
        "source_language": str(info.get("source_language") or ""),
        "target_language": str(info.get("target_language") or ""),
        "kind": str(info.get("kind") or "term"),
    })
    entries = load_dictionaries()
    entries = [e for e in entries if e["db"] != entry["db"] and e["id"] != entry["id"]]
    entries.append(entry)
    save_dictionaries(entries)
    return entry


def register_mdx_dictionary(mdx_path: Path, info: dict = None) -> dict:
    """注册一个挂载式 MDX；原文件留在原位，不复制。"""
    from core.mdx_dict import inspect_mdx
    info = dict(info or {})
    if not info.get("title"):
        info.update(inspect_mdx(str(mdx_path)))
    path = Path(mdx_path).resolve()
    mdd_paths = []
    for i in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10):
        p = path.with_name(path.stem + ("" if i == 0 else f".{i}") + ".mdd")
        if p.is_file():
            mdd_paths.append(str(p))
    for p in sorted(path.parent.glob("*.mdd")):
        if str(p) not in mdd_paths:
            mdd_paths.append(str(p))
    ident = _dictionary_id(str(info.get("title") or path.stem), "")
    entry = _normalize_entry({
        "id": ident,
        "title": info.get("title") or path.stem,
        "revision": info.get("revision") or "",
        "db": f"mdx_{ident}.mount",
        "entry_count": info.get("entry_count") or 0,
        "db_size": path.stat().st_size,
        "enabled": True,
        "imported_at": time.time(),
        "source_language": info.get("source_language") or "",
        "target_language": info.get("target_language") or "",
        "kind": "term",
        "format": "mdx",
        "mdx_path": str(path),
        "mdd_paths": mdd_paths,
    })
    entries = load_dictionaries()
    entries = [e for e in entries if e["id"] != entry["id"] and e.get("mdx_path") != entry["mdx_path"]]
    entries.append(entry)
    save_dictionaries(entries)
    # 重新导入/更新同一路径的 MDX 时，丢弃旧适配器和旧 key 缓存，
    # 否则运行中的进程还会查旧内容。
    _MDX_ADAPTER_CACHE.clear()
    return entry


def set_dictionary_enabled(dict_id: str, enabled: bool):
    entries = load_dictionaries()
    for e in entries:
        if e["id"] == dict_id:
            e["enabled"] = bool(enabled)
    save_dictionaries(entries)


def move_dictionary(dict_id: str, delta: int):
    """按 UI 顺序移动词典；顺序即查词结果中的词典优先顺序。"""
    entries = load_dictionaries()
    index = next((i for i, e in enumerate(entries) if e.get("id") == dict_id), -1)
    if index < 0:
        return
    target = max(0, min(len(entries) - 1, index + int(delta)))
    if target == index:
        return
    item = entries.pop(index)
    entries.insert(target, item)
    save_dictionaries(entries)


def set_dictionary_order(ids: list):
    """按给定 id 顺序重排词典；未列出的词典保持原相对顺序放在末尾。"""
    entries = load_dictionaries()
    by_id = {e.get("id"): e for e in entries}
    ordered = []
    seen = set()
    for dict_id in ids or []:
        item = by_id.get(dict_id)
        if item is not None and dict_id not in seen:
            ordered.append(item)
            seen.add(dict_id)
    ordered.extend(e for e in entries if e.get("id") not in seen)
    if ordered:
        save_dictionaries(ordered)


def remove_dictionary(dict_id: str):
    entries = load_dictionaries()
    keep = []
    for e in entries:
        if e["id"] == dict_id:
            try:
                (DICT_DIR / e["db"]).unlink()
            except OSError:
                pass
        else:
            keep.append(e)
    save_dictionaries(keep)
    _MDX_ADAPTER_CACHE.clear()


_MDX_ADAPTER_CACHE = {}


def enabled_dictionaries() -> list:
    """返回 [(entry, dictionary), ...]，按导入顺序。"""
    out = []
    for e in load_dictionaries():
        if not e.get("enabled"):
            continue
        if e.get("format") == "mdx":
            from core.mdx_dict import MdxDictionary
            cache_key = (e.get("id"), e.get("mdx_path"))
            d = _MDX_ADAPTER_CACHE.get(cache_key)
            if d is None:
                d = MdxDictionary(e)
                _MDX_ADAPTER_CACHE[cache_key] = d
            if d.available:
                out.append((e, d))
            continue
        d = YomitanDictionary(DICT_DIR / e["db"])
        if d.available:
            out.append((e, d))
    return out


def _language_matches(source_language: str, language: str) -> bool:
    src = str(source_language or "").lower()
    lang = str(language or "").lower()
    if not lang:
        return True
    aliases = {
        "ja": ("ja", "jpn", "jp"),
        "en": ("en", "eng"),
        "zh": ("zh", "zho", "chi", "chs", "cht"),
        "ko": ("ko", "kor"),
    }
    if lang in aliases:
        return any(src == x or src.startswith(x + "-") for x in aliases[lang])
    return src == lang


def dictionaries_for_language(language: str) -> list:
    """按当前字幕语言选词典；没有匹配项时回退全部，避免直接查不到。"""
    all_dicts = enabled_dictionaries()
    if not language:
        return all_dicts
    matched = [(e, d) for e, d in all_dicts
               if _language_matches(e.get("source_language"), language)]
    return matched or all_dicts


def prewarm_indexes():
    """后台补齐旧索引的 reading 索引，避免第一次查词卡在建索引。"""
    for entry, dictionary in enabled_dictionaries():
        try:
            if entry.get('format') == 'mdx' and hasattr(dictionary, 'prewarm'):
                dictionary.prewarm()
            else:
                dictionary._connect().close()
        except Exception:
            pass


def prewarm_indexes_async():
    threading.Thread(target=prewarm_indexes, daemon=True,
                     name="yomitan-index-prewarm").start()


def lookup_prefixes(prefixes, tag_filter: str = "", form_map=None,
                    language: str = "", fast: bool = False,
                    reading_hint: str = "") -> list:
    """Yomitan 式前缀查词：从光标开始尝试 1..N 字前缀，返回全部命中。

    Yomitan 的 _getAlgorithmDeinflections() 就是从光标文本开始不断去掉末尾
    字符，对每个前缀做 deinflection，再批量查词典；不是任意子串枚举。
    """
    candidates = []
    for p in prefixes or []:
        p = normalize_term(p)
        if p and p not in candidates:
            candidates.append(p)
    if not candidates:
        return []
    # Yomitan 的 scan_candidates 是从长到短的；这里也先查长候选，
    # 否则同一个变形词会先由较短的前缀命中，match/高亮停在中途。
    if language in ("", "ja") and any(_JP_RE.search(c) for c in candidates):
        candidates.sort(key=len, reverse=True)
    filter_tokens = []
    for t in re.split(r"[,，\s]+", str(tag_filter or "")):
        t = t.strip().lower()
        if t:
            filter_tokens.append(t)

    out = []
    active_dicts = dictionaries_for_language(language)
    for dict_index, (entry, d) in enumerate(active_dicts):
        groups = []
        try:
            # 同一个 headword 可能有多条 @@@LINK（前/まえ、前/ぜん…），
            # limit=len(candidates) 会只取第一条；给每段留出多条空间。
            if entry.get("format") == "mdx":
                groups.extend(d.lookup_groups(
                    candidates, limit=max(8, len(candidates) * 4),
                    reading_hint=reading_hint))
            else:
                groups.extend(d.lookup_groups(
                    candidates, limit=max(8, len(candidates) * 4)))
        except Exception:
            pass

        # 对前缀做 Yomitan 式变形还原；例如 履き -> 履く。
        variants = []
        variant_from = {}
        for phrase in candidates:
            # 英语不规则变形以服务端映射为准；Yomitan 的通用 -er 规则
            # 会把 better 错误拆成 bet（tter → t），这里优先 good/bad/far 等。
            if language in ("", "en") and phrase in _ENGLISH_EXACT_ONLY:
                variant_list = []
            elif language in ("", "en") and phrase in _ENGLISH_EXTRA_FORMS:
                variant_list = list(_ENGLISH_EXTRA_FORMS[phrase])
            elif language in ("", "en") and phrase in _IRREGULAR_FORMS:
                variant_list = [_IRREGULAR_FORMS[phrase]]
            elif form_map and phrase in form_map:
                variant_list = list(form_map.get(phrase) or [])
            else:
                variant_list = []
                if language in ("", "ja"):
                    variant_list += list(_jp_morph_variants(phrase))
                if language in ("", "en"):
                    variant_list += list(_morph_variants(phrase))
            if language in ("", "en"):
                variant_list = [
                    form for form in variant_list
                    if _valid_english_variant(phrase, form)
                ]
            if language in ("", "ja"):
                variant_list += list(_kana_variants(phrase))
            if language in ("", "zh"):
                variant_list += list(_chinese_variants(phrase))
            for variant in variant_list:
                if variant not in variant_from:
                    variant_from[variant] = phrase
                    variants.append(variant)
        if variants:
            # 活用形 variant（怒る）继承原候选（怒っちゃう）的读音 hint；
            # 否则 NHK 会按词典顺序取第一个读音（怒る → イカル）。
            variant_hint = reading_hint
            if isinstance(reading_hint, dict):
                variant_hint = dict(reading_hint)
                for variant, source in variant_from.items():
                    if variant in variant_hint:
                        continue
                    hint = reading_hint.get(source, "")
                    if hint:
                        variant_hint[variant] = hint
            try:
                for group in (d.lookup_groups(
                        variants, limit=max(8, len(variants) * 4),
                        reading_hint=variant_hint)
                        if entry.get("format") == "mdx"
                        else d.lookup_groups(
                            variants, limit=max(8, len(variants) * 4))):
                    group = dict(group)
                    group["lemmatized_from"] = variant_from.get(group.get("match"))
                    groups.append(group)
            except Exception:
                pass

        # 同读音补查：ドロンコ -> 泥んこ / 泥（reading=どろんこ）。
        if language in ("", "ja"):
            reading_values = list(variants)
            for phrase in candidates:
                if phrase not in reading_values:
                    reading_values.append(phrase)
            if reading_values:
                try:
                    for group in d.lookup_reading_groups(reading_values, limit=200):
                        group = dict(group)
                        group["lemmatized_from"] = (
                            variant_from.get(group.get("match"))
                            or group.get("match"))
                        groups.append(group)
                except Exception:
                    pass

        if entry.get("format") == "mdx" and reading_hint:
            def _group_hint_value(group):
                if isinstance(reading_hint, dict):
                    for key in ("match", "lemmatized_from"):
                        value = str(group.get(key) or "")
                        if value and value in reading_hint:
                            return reading_hint.get(value, "")
                    return ""
                return reading_hint
            def _mdx_hint_rank(group):
                raw = re.sub(r"\s+", "", str(_group_hint_value(group) or "")).lower()
                if not raw:
                    return 1
                for item in group.get("entries") or []:
                    reading = re.sub(
                        r"\s+", "",
                        str(item.get("display_reading") or "")).lower()
                    if reading and (reading == raw or reading.startswith(raw)
                                    or raw.startswith(reading)):
                        return 0
                return 1
            groups.sort(key=_mdx_hint_rank)

        if language.lower().startswith("en"):
            irregular = {c for c in candidates if c in _IRREGULAR_FORMS}
            if irregular:
                # 不规则比较级/过去式只接受原词和明确映射的原形。
                # 例如 better 的 Yomitan 规则会额外生成 bet，这里将它挡住。
                allowed = set(candidates)
                allowed.update(_IRREGULAR_FORMS[c] for c in irregular)
                groups = [
                    g for g in groups
                    if normalize_term(str(g.get("match") or "")) in allowed
                ]
            if len(groups) > 1:
                # 英语按 Fushi/Yomitan 的最长匹配优先；同长度时精确匹配在前。
                groups.sort(key=lambda g: (
                    -len(str(g.get("match") or "")),
                    0 if not g.get("lemmatized_from") else 1,
                ))
        seen = set()
        for group in groups:
            match = str(group.get("match") or "")
            if not match:
                continue
            source = group.get("lemmatized_from") or match
            # 与 Yomitan 的 scan 顺序一致：越长的命中前缀越靠前。
            rank = -len(source)
            for item in group.get("entries") or []:
                row = dict(item)
                key = (normalize_term(row.get("term") or ""),
                       str(row.get("pos") or ""),
                       str(row.get("reading") or ""))
                if language.lower().startswith("en"):
                    # 英语同一词头/词性可能有多个义项；只去掉内容完全相同的
                    # 重复行，不能因为 term+pos+reading 相同就丢掉其它义项。
                    body = str(row.get("html") or row.get("gloss") or "")
                    key += (hashlib.sha1(
                        body.encode("utf-8", "replace")).hexdigest(),)
                if key in seen:
                    continue
                seen.add(key)
                if filter_tokens:
                    tags = set(re.split(r"[\s,]+", str(row.get("tags") or "").lower()))
                    ok = True
                    for ft in filter_tokens:
                        if ft.startswith("-"):
                            if ft[1:] in tags:
                                ok = False
                                break
                        elif ft not in tags:
                            ok = False
                            break
                    if not ok:
                        continue
                row["dict_id"] = entry["id"]
                row["dict_title"] = entry["title"]
                row["dict_order"] = dict_index
                row["match"] = match
                row["rank"] = rank
                row["prefix"] = False
                row["source"] = group.get("lemmatized_from") or match
                row["lemmatized_from"] = group.get("lemmatized_from")
                out.append(row)

    # 独立频率词典（BCCWJ/JPDB）没有 term 行，频率只在 term_meta；
    # 这里把启用的频率词典按 term + reading 应用到其他词典的词条。
    if out and not fast:
        norms = []
        for row in out:
            n = normalize_term(row.get("term") or "")
            if n and n not in norms:
                norms.append(n)
        freq_maps = []
        for entry, d in active_dicts:
            try:
                mm = d.meta_map(norms, types={"freq"})
            except Exception:
                mm = {}
            if mm:
                freq_maps.append((entry, mm))
        order_map = {e["id"]: i for i, (e, _d) in enumerate(active_dicts)}
        for row in out:
            norm = normalize_term(row.get("term") or "")
            reading = normalize_term(row.get("reading") or "")
            by_dict = {}
            for entry, mm in freq_maps:
                values = []
                for payload in (mm.get(norm) or {}).get("freq") or []:
                    if not isinstance(payload, dict):
                        continue
                    p_reading = normalize_term(payload.get("reading") or "")
                    if p_reading and reading and p_reading != reading:
                        continue
                    raw = payload.get("frequency", payload.get("value"))
                    if isinstance(raw, dict):
                        raw_value = raw.get("value", raw.get("frequency"))
                        raw_label = raw.get("displayValue") or raw_value
                    else:
                        raw_value = raw
                        raw_label = payload.get("displayValue") or raw_value
                    try:
                        value = float(raw_value)
                    except (TypeError, ValueError):
                        continue
                    if value.is_integer():
                        value = int(value)
                    label = str(raw_label if raw_label is not None else value)
                    values.append((value, label))
                if values:
                    values.sort(key=lambda item: (item[0], item[1]))
                    # 同一词/读音在频率库里可能有多条媒体/语料 rank；
                    # 标签只显示最优一条，避免 片 这种超长频率串。
                    labels = [values[0][1]] if values else []
                    by_dict[entry["id"]] = {
                        "title": entry["title"],
                        "labels": labels,
                        "value": values[0][0],
                        "order": order_map.get(entry["id"], 999),
                    }
            if by_dict:
                freq_meta = sorted(by_dict.values(),
                                   key=lambda item: (item["order"], item["title"]))
                row["freq_meta"] = freq_meta
                row["freq"] = min(item["value"] for item in freq_meta)
                row["freq_label"] = ", ".join(
                    label for item in freq_meta for label in item["labels"])

    # 附带 tag_bank 标签信息和 term_meta（pitch/audio 等）。
    dict_cache = {e["id"]: d for e, d in active_dicts}
    for row in out:
        d = dict_cache.get(row.get("dict_id"))
        if d is None:
            continue
        try:
            tmap = d.tag_map()
            labels = {}
            for t in re.split(r"[\s,]+", str(row.get("tags") or "")):
                if t and t in tmap:
                    labels[t] = tmap[t]
            row["tag_meta"] = labels
        except Exception:
            row["tag_meta"] = {}
    try:
        for dict_id, d in dict_cache.items():
            norms = [row.get("term") or "" for row in out
                     if row.get("dict_id") == dict_id]
            if not norms:
                continue
            mm = d.meta_map(norms)
            for row in out:
                if row.get("dict_id") == dict_id:
                    row["meta"] = mm.get(normalize_term(row.get("term") or ""), {})
    except Exception:
        pass

    query_norms = {normalize_term(c) for c in candidates if normalize_term(c)}
    dict_formats = {e["id"]: e.get("format") for e, _d in active_dicts}

    def _jp_reading_key(value):
        text = unicodedata.normalize("NFKC", str(value or ""))
        out_chars = []
        for ch in text:
            code = ord(ch)
            if 0x30A1 <= code <= 0x30F6:
                out_chars.append(chr(code - 0x60))
            else:
                out_chars.append(ch)
        text = "".join(out_chars)
        text = re.sub(r"[○＼━・\s]", "", text)
        return text.lower()

    def _candidate_hint(candidate):
        if isinstance(reading_hint, dict):
            return reading_hint.get(candidate, "")
        return reading_hint

    # 新 NHK 的部分假名 key 会把同音汉字词一起挂出来：
    # ケーキ 会带出 刑期/計器/契機/景気，match 却都写成 ケーキ。
    # 纯假名查询且有精确 hint 时，只保留读音等于 hint 的行。
    exact_reading_drop = set()
    if reading_hint:
        for row in out:
            if dict_formats.get(row.get("dict_id")) != "mdx":
                continue
            cand = str(row.get("match") or row.get("source") or "")
            if not cand or re.search(r"[\u3400-\u9fff]", cand):
                continue
            hint = (reading_hint.get(cand, "")
                    if isinstance(reading_hint, dict) else reading_hint)
            wanted = _kana_key(hint)
            if not wanted:
                continue
            actual = _kana_key(row.get("display_reading"))
            if actual and actual != wanted:
                exact_reading_drop.add(id(row))
    if exact_reading_drop:
        out = [row for row in out if id(row) not in exact_reading_drop]

    # 最长候选有精确读音命中时，丢掉同一本 MDX 里更短的前缀词条。
    # 例：お願い 精确命中后，麻/緒/尾 这些「お」前缀结果不再显示。
    if len(candidates) > 1:
        drop_ids = set()
        by_mdx = {}
        for row in out:
            if dict_formats.get(row.get("dict_id")) == "mdx":
                by_mdx.setdefault(row.get("dict_id"), []).append(row)
        for rows in by_mdx.values():
            winner = ""
            for candidate in sorted(candidates, key=len, reverse=True):
                hint = _candidate_hint(candidate)
                if not hint:
                    continue
                wanted = _jp_reading_key(hint)
                if not wanted:
                    continue
                for row in rows:
                    matched = str(row.get("match") or row.get("source") or "")
                    if matched != candidate:
                        continue
                    if _jp_reading_key(row.get("display_reading")) == wanted:
                        winner = candidate
                        break
                if winner:
                    break
            if not winner:
                continue
            winner_key = _kana_key(winner)
            for row in rows:
                # forms 可能把 キ 变形为 きる 等，match 与 source 都要看；
                # 统一转平假名后再判断短前缀，避免 キュウリ 漏掉 き 的结果。
                for value in (row.get("match"), row.get("source")):
                    key = _kana_key(str(value or ""))
                    if (key and key != winner_key
                            and len(key) < len(winner_key)
                            and winner_key.startswith(key)):
                        drop_ids.add(id(row))
                        break
        if drop_ids:
            out = [row for row in out if id(row) not in drop_ids]

    def _row_hint(x):
        if not reading_hint:
            return ""
        if isinstance(reading_hint, dict):
            # 活用/变形行：match 是辞书形，source/lemmatized_from 才是
            # 光标处的原词（埋めて、入って）。hint 必须沿这两个键回退。
            for key in ("match", "source", "lemmatized_from"):
                value = str(x.get(key) or "")
                if value and value in reading_hint:
                    return reading_hint.get(value, "")
            return ""
        return reading_hint

    def _hint_rank_for(raw, reading):
        raw = re.sub(r"\s+", "", str(raw or "")).lower()
        reading = re.sub(r"\s+", "", str(reading or "")).lower()
        if not raw or not reading:
            return 10
        if reading == raw:
            return 0
        common = 0
        for a, b in zip(raw, reading):
            if a != b:
                break
            common += 1
        return 10 - min(common, 9) if common else 10

    def mdx_hint_rank(x):
        if dict_formats.get(x.get("dict_id")) != "mdx":
            return 0
        return _hint_rank_for(_row_hint(x), x.get("display_reading") or "")

    def mdx_surface_rank(x):
        if dict_formats.get(x.get("dict_id")) != "mdx":
            return 0
        return -len(str(x.get("match") or ""))

    def match_quality(x):
        term = normalize_term(x.get("term") or "")
        reading = normalize_term(x.get("reading") or "")
        source = normalize_term(x.get("source") or x.get("match") or "")
        if term in query_norms:
            return 0
        if reading in query_norms:
            return 1
        if source in query_norms:
            return 2
        return 3

    def sort_key(x):
        try:
            freq_key = int(x.get("freq")) if x.get("freq") is not None else 10 ** 12
        except (TypeError, ValueError):
            freq_key = 10 ** 12
        return (x.get("dict_order", 999), mdx_hint_rank(x),
                mdx_surface_rank(x), match_quality(x), x.get("rank", 99),
                freq_key, x.get("dict_title", ""),
                -float(x.get("score") or 0))
    out.sort(key=sort_key)
    # 汉字条目：Yomitan 对有 kanji_bank 的词典会额外显示汉字解释。
    if (out and not fast and language in ("", "ja")
            and _JP_RE.search(str(out[0].get("term") or ""))):
        chars = "".join(re.findall(
            r"[\u3400-\u4DBF\u4E00-\u9FFF]", str(out[0].get("term") or "")))
        if chars:
            order_map = {e["id"]: i for i, (e, _d) in
                         enumerate(active_dicts)}
            for dict_id, d in dict_cache.items():
                try:
                    k_rows = d.lookup_kanji(chars)
                except Exception:
                    k_rows = []
                for k in k_rows:
                    k["dict_id"] = dict_id
                    k["dict_order"] = order_map.get(dict_id, 999)
                    k["dict_title"] = next(
                        (r.get("dict_title") for r in out
                         if r.get("dict_id") == dict_id), "")
                    k["match"] = k.get("term") or ""
                    k["rank"] = 50
                    k["lemmatized_from"] = None
                    k["tag_meta"] = {}
                    k["meta"] = {}
                    out.append(k)

    def prefix_sort_key(x):
        freq = x.get("freq")
        try:
            freq_key = int(freq) if freq is not None else 10 ** 12
        except (TypeError, ValueError):
            freq_key = 10 ** 12
        # 只在同一本词典内排序：词典顺序不动；组内匹配越长越靠前，
        # 其次是精确词形，最后才看频率/分数，避免短词条压过正确的变形词条。
        return (x.get("dict_order", 999), mdx_hint_rank(x),
                mdx_surface_rank(x), x.get("rank", 99),
                0 if not x.get("lemmatized_from") else 1,
                freq_key, -float(x.get("score") or 0))
    out.sort(key=prefix_sort_key)
    return out


def lookup_all(phrases, tag_filter: str = "") -> list:
    """查所有启用词典，返回扁平词条列表；每条带 dict_title / match。"""
    candidates = []
    for p in phrases or []:
        p = normalize_term(p)
        if p and p not in candidates:
            candidates.append(p)
    filter_tokens = []
    for t in re.split(r"[,，\s]+", str(tag_filter or "")):
        t = t.strip().lower()
        if t:
            filter_tokens.append(t)
    out = []
    for order, (entry, d) in enumerate(enabled_dictionaries()):
        try:
            result = d.lookup(candidates)
        except Exception:
            continue
        entries = result.get("entries") or []
        if not entries:
            continue
        match = result.get("match") or ""
        rank_source = result.get("lemmatized_from") or match
        try:
            rank = candidates.index(normalize_term(rank_source))
        except ValueError:
            rank = len(candidates)
        seen_terms = set()

        def add_result(res, use_rank):
            nonlocal out
            res_entries = res.get("entries") or []
            res_match = res.get("match") or ""
            for item in res_entries:
                row = dict(item)
                key = (normalize_term(row.get("term") or ""),
                       str(row.get("pos") or ""),
                       str(row.get("reading") or ""),
                       str(row.get("id") or row.get("gloss") or "")[:120])
                if key in seen_terms:
                    continue
                seen_terms.add(key)
                if filter_tokens:
                    tags = set(re.split(r"[\s,]+", str(row.get("tags") or "").lower()))
                    ok = True
                    for ft in filter_tokens:
                        if ft.startswith("-"):
                            if ft[1:] in tags:
                                ok = False
                                break
                        elif ft not in tags:
                            ok = False
                            break
                    if not ok:
                        continue
                row["dict_id"] = entry["id"]
                row["dict_title"] = entry["title"]
                row["match"] = res_match
                row["rank"] = use_rank
                row["prefix"] = bool(res.get("prefix"))
                row["lemmatized_from"] = res.get("lemmatized_from")
                out.append(row)

        add_result(result, rank)
        # 日语没有空格：一次悬停可能同时命中 長靴 / 長 / 靴。
        # 一次性批量取出所有精确子串，按最长优先展示。
        is_japanese = any(_JP_RE.search(c) for c in candidates)
        if is_japanese:
            group_candidates = list(candidates)
            component_rank = {}
            # Yomitan 对 長靴 这类复合词还会显示 長、靴 的独立词条；
            # 候选只围绕光标生成，这里把命中词内部的汉字成分也补进去。
            for run in re.findall(r"[\u3400-\u4DBF\u4E00-\u9FFF\u3005\u3006]+",
                                  str(match or "")):
                parts = [run]
                if len(run) > 1:
                    parts.extend(run)
                for part in parts:
                    if part and part not in group_candidates:
                        group_candidates.append(part)
                    if part and part != run and part not in component_rank:
                        component_rank[part] = len(component_rank) + 1
            try:
                groups = d.lookup_groups(group_candidates, limit=32)
            except Exception:
                groups = []
            for group in groups:
                group_match = str(group.get("match") or "")
                if not group_match or normalize_term(group_match) == normalize_term(match):
                    continue
                # 子串结果只补汉字词（水、長、靴）；纯假名片段
                # （たま、まり）会制造大量无关词条，交给主候选。
                if not re.search(r"[\u3400-\u4DBF\u4E00-\u9FFF]", group_match):
                    continue
                if group_match in component_rank:
                    group_rank = component_rank[group_match]
                else:
                    try:
                        group_rank = candidates.index(normalize_term(group_match))
                    except ValueError:
                        group_rank = len(candidates)
                add_result(group, group_rank)
        # Yomitan 的词组结果通常还会带出基础词条（jump in + jump）。
        # 这里在词组命中后补查最短候选，避免只显示 jump in 一小条。
        word = candidates[-1] if candidates else ""
        if word and " " in str(match or "") and normalize_term(match) != word:
            try:
                base = d.lookup([word])
            except Exception:
                base = None
            if base and (base.get("entries") or []) and normalize_term(base.get("match") or "") != normalize_term(match):
                add_result(base, len(candidates) + 1)
    def sort_key(x):
        freq = x.get("freq")
        try:
            freq_key = int(freq) if freq is not None else 10 ** 12
        except (TypeError, ValueError):
            freq_key = 10 ** 12
        return (x.get("dict_order", 999), x.get("rank", 99),
                freq_key, x.get("dict_title", ""),
                -float(x.get("score") or 0))
    out.sort(key=sort_key)
    return out
