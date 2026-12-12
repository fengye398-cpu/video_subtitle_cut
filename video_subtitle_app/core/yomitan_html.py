#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把词条转成 Yomitan 风格的 HTML；供 WebView 查词页使用。"""

import html
import re
import zlib

_MARKUP_RE = re.compile(r"\[\[(/?)(b|i|u|s|c)(?:=([^\]]+))?\]\]")
_CJK_RE = re.compile(r"[\u3400-\u9fff]")


def _esc(text: str) -> str:
    return html.escape(str(text or ""), quote=False)


def _inline(markup: str) -> str:
    out = []
    active = []
    pos = 0
    for m in _MARKUP_RE.finditer(markup or ""):
        text = markup[pos:m.start()]
        if text:
            esc = _esc(text)
            if active:
                wrappers = []
                for kind, color in active:
                    if kind == "c":
                        wrappers.append(f'<span style="color:{color}">')
                    else:
                        wrappers.append(f'<span class="md-{kind}">')
                out.append("".join(wrappers) + esc + "</span>" * len(wrappers))
            else:
                out.append(esc)
        closing, kind, color = m.group(1), m.group(2), m.group(3)
        if not closing:
            if kind == "c":
                color = str(color or "").strip()
                if re.match(r"^#[0-9a-fA-F]{3,8}$", color):
                    active.append(("c", color))
            elif not any(k == kind for k, _ in active):
                active.append((kind, ""))
        else:
            for i in range(len(active) - 1, -1, -1):
                if active[i][0] == kind:
                    del active[i:]
                    break
        pos = m.end()
    tail = markup[pos:] if markup else ""
    if tail:
        esc = _esc(tail)
        if active:
            wrappers = []
            for kind, color in active:
                if kind == "c":
                    wrappers.append(f'<span style="color:{color}">')
                else:
                    wrappers.append(f'<span class="md-{kind}">')
            out.append("".join(wrappers) + esc + "</span>" * len(wrappers))
        else:
            out.append(esc)
    return "".join(out)


def _plain(markup: str) -> str:
    return _MARKUP_RE.sub("", markup or "")


def _line_kind(line: str) -> str:
    clean = _plain(line).strip()
    if not clean:
        return "gap"
    if re.match(r"^[•●]\s*\d+", clean):
        return "sense"
    if re.match(r"^[•●]\s*[–—\-]", clean):
        return "example"
    if re.match(r"^(Related topics|Corpus examples|Word family|Word origin|"
                r"Synonyms|Thesaurus|Register|Grammar|Collocations|Phrases)\b",
                clean, re.I):
        return "label"
    if re.match(r"^[►→]", clean):
        return "link"
    if re.match(r"^[•●]", clean):
        return "bullet"
    cjk = len(_CJK_RE.findall(clean))
    letters = sum(1 for c in clean if c.isalpha() and not _CJK_RE.match(c))
    if cjk >= 2 and cjk >= letters:
        return "cn"
    return ""


def _is_bilingual_ja(line: str) -> bool:
    if "/" not in line:
        return False
    if not re.search(r"[\u3040-\u30FF]", line):
        return False
    left, _, right = line.partition("/")
    return bool(right.strip()) and bool(re.search(r"[\u3400-\u9FFF]", right))


def render_gloss(markup: str = "", plain: str = "") -> str:
    text = str(markup or "")
    if not text:
        text = str(plain or "")
    lines = text.split("\n")
    out = []
    for line in lines:
        if _is_bilingual_ja(line):
            jp, _, cn = line.partition("/")
            out.append(
                f'<div class="line jp">{_inline(jp.rstrip())}'
                f'<span class="jp-cn">{_inline(cn.lstrip())}</span></div>')
            continue
        kind = _line_kind(line)
        if kind == "gap":
            out.append('<div class="line gap"></div>')
            continue
        cls = f"line {kind}".strip()
        out.append(f'<div class="{cls}">{_inline(line)}</div>')
    return '<div class="gloss">' + "".join(out) + "</div>"


def _phonetic(entry: dict) -> str:
    text = str(entry.get("markup") or entry.get("gloss") or "")[:600]
    m = re.search(r"(?<![\w/])/[^/\n]{1,80}/", text)
    return m.group(0) if m else ""


_KANA_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FF]")
_KANJI_RE = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\u3005\u3006]")


def _ruby_term(term: str, reading: str) -> str:
    """只给汉字部分加假名，避免 水たまり 被整词重复标注。

    Yomitan 的标注形式：
        水(みず)たまり
    而不是：
        水たまり(みずたまり)
    """
    t = str(term or "").strip()
    r = str(reading or "").strip()
    if not t or not r or t == r:
        return _esc(t)
    # 新 NHK 的【長い，永い】这种并列表记共用同一读音。
    # 不能整串交给假名对齐，否则 header 会完全退化成纯文本。
    for sep in ("，", "、", ","):
        if sep in t:
            parts = [x.strip() for x in t.split(sep) if x.strip()]
            if len(parts) > 1:
                return sep.join(_ruby_term(part, r) for part in parts)
    if not _KANJI_RE.search(t):
        return _esc(t)
    out = []
    pos = 0
    i = 0
    while i < len(t):
        if _KANA_RE.match(t[i]):
            j = i + 1
            while j < len(t) and _KANA_RE.match(t[j]):
                j += 1
            kana = t[i:j]
            found = r.find(kana, pos)
            if found < 0:
                return _esc(t)
            if found != pos:
                return _esc(t)
            pos = found + len(kana)
            out.append(_esc(kana))
            i = j
            continue
        j = i + 1
        while (j < len(t) and not _KANA_RE.match(t[j])
               and _KANJI_RE.match(t[j])):
            j += 1
        run = t[i:j]
        next_kana = None
        if j < len(t) and _KANA_RE.match(t[j]):
            k = j + 1
            while k < len(t) and _KANA_RE.match(t[k]):
                k += 1
            next_kana = t[j:k]
        if next_kana:
            idx = r.find(next_kana, pos)
            if idx < 0:
                return _esc(t)
        else:
            idx = len(r)
        ruby = r[pos:idx]
        if not ruby:
            return _esc(t)
        out.append(f'<ruby>{_esc(run)}<rt>{_esc(ruby)}</rt></ruby>')
        pos = idx
        i = j
    if pos != len(r):
        return _esc(t)
    return "".join(out)


def _ruby_reading(term: str, reading: str) -> str:
    """复制“音”时只返回汉字上的假名，例如 確かめる/たしかめる -> たし。"""
    t = str(term or "").strip()
    r = str(reading or "").strip()
    if not t or not r:
        return r
    if not _KANJI_RE.search(t) or not _KANA_RE.search(r):
        return r
    out = []
    pos = 0
    i = 0
    while i < len(t):
        if _KANA_RE.match(t[i]):
            j = i + 1
            while j < len(t) and _KANA_RE.match(t[j]):
                j += 1
            kana = t[i:j]
            found = r.find(kana, pos)
            if found != pos:
                return r
            pos = found + len(kana)
            i = j
            continue
        j = i + 1
        while (j < len(t) and not _KANA_RE.match(t[j])
               and _KANJI_RE.match(t[j])):
            j += 1
        next_kana = None
        if j < len(t) and _KANA_RE.match(t[j]):
            k = j + 1
            while k < len(t) and _KANA_RE.match(t[k]):
                k += 1
            next_kana = t[j:k]
        if next_kana:
            idx = r.find(next_kana, pos)
            if idx < 0:
                return r
        else:
            idx = len(r)
        ruby = r[pos:idx]
        if not ruby:
            return r
        out.append(ruby)
        pos = idx
        i = j
    if pos != len(r):
        return r
    return "".join(out) or r


def _freq_color_class(title: str) -> str:
    try:
        value = zlib.crc32(str(title or "").encode("utf-8")) % 8
    except Exception:
        value = 0
    return f"freq-c{value}"


def _merge_display_entries(entries: list, language: str = "") -> list:
    """按 Yomitan 的 headword 合并同词条定义，避免一个词头重复多段。
    英语按 term+pos 区分词头；boots→Boots（品牌）不能吞掉 boot。
    日语保持原来的合并规则。"""
    is_en = str(language or "").lower().startswith("en")
    exact_heads = set()
    exact_glosses = {}
    for e in entries:
        if e.get("lemmatized_from"):
            continue
        term = str(e.get("term") or e.get("source") or e.get("match") or "").strip().casefold()
        if term:
            pos = str(e.get("pos") or "").strip().casefold() if is_en else ""
            exact_heads.add((str(e.get("dict_id") or ""),
                             str(e.get("dict_title") or ""), term, pos))
            source = str(e.get("source") or e.get("match") or term).strip().casefold()
            gkey = (str(e.get("dict_id") or ""),
                    str(e.get("dict_title") or ""), source)
            exact_glosses.setdefault(gkey, []).append(
                re.sub(r"\s+", "", str(e.get("gloss") or "")).casefold())
    filtered = []
    for e in entries:
        lemma = str(e.get("lemmatized_from") or "").strip()
        if lemma:
            term = str(e.get("term") or "").strip().casefold()
            pos = str(e.get("pos") or "").strip().casefold() if is_en else ""
            key = (str(e.get("dict_id") or ""),
                   str(e.get("dict_title") or ""), term, pos)
            if key in exact_heads:
                continue
            if is_en:
                # 频率/比例词典常用 boots 和 boot 各存一份相同百分比；
                # 如果变形词条的释义只是精确词条释义的重复，去掉后者。
                source = str(e.get("source") or lemma).strip().casefold()
                gkey = (str(e.get("dict_id") or ""),
                        str(e.get("dict_title") or ""), source)
                text = re.sub(r"\s+", "", str(e.get("gloss") or "")).casefold()
                if text and any(
                        (len(old) >= 8 and old in text) or
                        (len(text) >= 8 and text in old)
                        for old in exact_glosses.get(gkey, [])):
                    continue
        filtered.append(e)
    merged = []
    index = {}
    for e in filtered:
        key = (
            str(e.get("dict_id") or ""),
            str(e.get("dict_title") or ""),
            str(e.get("term") or ""),
            str(e.get("reading") or ""),
            str(e.get("pos") or "") if is_en else "",
        )
        if key in index:
            target = index[key]
            body = str(e.get("html") or "")
            if body:
                if target.get("html"):
                    target["html"] += '<div class="def-sep"></div>' + body
                else:
                    target["html"] = body
            gloss = str(e.get("gloss") or "")
            if gloss:
                target["gloss"] = (str(target.get("gloss") or "")
                                   + ("\n\n" if target.get("gloss") else "") + gloss)
            tags = []
            for value in (target.get("tags"), e.get("tags")):
                for tag in re.split(r"[\s,]+", str(value or "")):
                    if tag and tag not in tags:
                        tags.append(tag)
            target["tags"] = " ".join(tags)
            tm = dict(target.get("tag_meta") or {})
            tm.update(e.get("tag_meta") or {})
            target["tag_meta"] = tm
            meta = {}
            for src in (target.get("meta") or {}, e.get("meta") or {}):
                for typ, values in src.items():
                    bucket = meta.setdefault(typ, [])
                    for value in values or []:
                        if value not in bucket:
                            bucket.append(value)
            target["meta"] = meta
            freq_meta = list(target.get("freq_meta") or [])
            seen_freq = {str(item.get("title") or "") for item in freq_meta}
            for item in (e.get("freq_meta") or []):
                title = str(item.get("title") or "")
                if title not in seen_freq:
                    freq_meta.append(item)
                    seen_freq.add(title)
            if freq_meta:
                target["freq_meta"] = freq_meta
            continue
        item = dict(e)
        item["tag_meta"] = dict(e.get("tag_meta") or {})
        item["meta"] = dict(e.get("meta") or {})
        index[key] = item
        merged.append(item)
    return merged


def _has_embedded_headword(raw_html: str) -> bool:
    """判断词典正文是否已经自带词头；OALD10 这类没有，需要外层补。"""
    text = str(raw_html or "")
    if re.search(r"<h1\b", text, re.I):
        return True
    return bool(re.search(
        r'class\s*=\s*["\'][^"\']*\b(?:headword|entry-term|entry-head|HWD|hwd)\b',
        text, re.I))


def _inject_copy_buttons(raw_html: str, copy_inline: str):
    """把词/音按钮放到原始 HTML 词头后面，和 Yomitan 头部布局一致。"""
    raw = str(raw_html or "")
    m = re.search(
        r'<span[^>]*class=["\'][^"\']*\bheadword\b[^"\']*["\'][^>]*>.*?</span>',
        raw, re.I | re.S)
    if m:
        return raw[:m.end()] + copy_inline + raw[m.end():], True
    m = re.search(r"</h1\s*>", raw, re.I)
    if m:
        return raw[:m.end()] + copy_inline + raw[m.end():], True
    return raw, False


def _strip_raw_headline(raw_html: str) -> str:
    """Jitendex MDX 已有自己的词头；用外层 Yomitan 词头时去掉重复的 headline。"""
    raw = str(raw_html or "")
    raw = re.sub(
        r'<div[^>]*class=["\'][^"\']*\bheadline\b[^"\']*["\'][^>]*>.*?</div>',
        "", raw, count=1, flags=re.I | re.S)
    raw = re.sub(r"<h1\b[^>]*>.*?</h1\s*>", "", raw, count=1,
                 flags=re.I | re.S)
    return raw


def render_entries(match: str, entries: list, prefix: bool = False,
                   limit: int = None, language: str = "") -> str:
    if limit:
        entries = entries[:limit]
    entries = _merge_display_entries(entries, language=language)
    if not entries:
        return ('<div class="empty">没有找到词条。</div>')
    out = []

    last_dict = None
    shown = 0
    freq_tags = {"S1", "S2", "S3", "W1", "W2", "W3"}
    for idx, e in enumerate(entries, 1):
        term = str(e.get("term") or match)
        pos = str(e.get("pos") or "").strip()
        dict_title = str(e.get("dict_title") or "").strip()
        freq = str(e.get("freq_label") or e.get("freq") or "").strip()
        freq_text = ", ".join(freq.split())
        reading = str(e.get("reading") or "").strip()
        display_term = str(e.get("display_term") or term).strip()
        display_reading = str(e.get("display_reading") or reading).strip()
        phon = _phonetic(e)
        # 词头含假名（如「もう」reading 为空），或 reading 含假名
        # （如「私」reading=あたし），都应判为日语。
        # 只看其中一个条件会漏掉 lang=ja，导致译文换行 CSS 不生效。
        is_ja = bool(str(e.get("lang") or "").lower().startswith("ja")
                     or re.search(r"[\u3040-\u30FF]", term)
                     or re.search(r"[\u3040-\u30FF]", reading))
        lang_attr = ' lang="ja"' if is_ja else ''
        term_html = _ruby_term(display_term, display_reading)
        # “音”只复制日文汉字上的假名：確かめる/たしかめる -> たし。
        copy_reading = (_ruby_reading(display_term, display_reading)
                        if is_ja else (reading or phon.strip('/')))
        copy_attrs = f' data-copy-term="{html.escape(display_term, quote=True)}"'
        copy_buttons = '<button type="button" class="entry-copy" title="复制单词" data-copy="term">词</button>'
        if copy_reading:
            copy_attrs += f' data-copy-reading="{html.escape(copy_reading, quote=True)}"'
            copy_buttons += '<button type="button" class="entry-copy" title="复制音标" data-copy="reading">音</button>'
        raw_html = str(e.get("html") or "")
        # 明镜的译文以「/ 」开头；换行时这个分隔符就没有意义了，
        # 单独包一层，默认仍显示，只有开启译文换行时才隐藏。
        raw_html = re.sub(
            r'(<span\b[^>]*\bclass=["\'][^"\']*\bdfcn\b[^"\']*["\'][^>]*>)\s*/\s*',
            r'\1<span class="dict-translation-slash">/</span>',
            raw_html, flags=re.I | re.S)
        # 小学馆用 ┏┓┗┛ 作为短语/搭配的排版角标；它不是词义内容，
        # Windows 字体缺字时会显示成方框问号。这里只去掉这四个角标。
        if ("小学館" in dict_title or "小学馆" in dict_title):
            raw_html = re.sub(r"[\u250F\u2513\u2517\u251B]", "", raw_html)
        copy_only = bool(raw_html and _has_embedded_headword(raw_html))
        if copy_only and is_ja:
            # 统一用外层 Yomitan 词头：字体、词/音按钮位置与 Yomitan 一致，
            # 同时去掉 Jitendex 原始 headline（含星标），避免重复词头。
            raw_html = _strip_raw_headline(raw_html)
        top_meta = (f'<div class="entry-top"{copy_attrs}><span class="entry-term">'
                    f'{term_html}{copy_buttons}</span></div>')
        raw_freq_html = ""
        if not is_ja:
            seen_raw_freq = set()
            for raw_tag in re.findall(
                    r'class="[^"]*\bFREQ\b[^"]*"[^>]*>\s*(S[123]|W[123])\s*<',
                    raw_html, re.I):
                raw_tag = raw_tag.upper()
                if raw_tag in seen_raw_freq:
                    continue
                seen_raw_freq.add(raw_tag)
                raw_freq_html += f'<span class="freq-box">{_esc(raw_tag)}</span>'
        freq_row = (f'<div class="entry-freq">{raw_freq_html}</div>'
                    if raw_freq_html else '')
        freq_html = ""
        if freq_text:
            freq_items = e.get("freq_meta") or []
            if freq_items:
                for f_idx, item in enumerate(freq_items):
                    labels = ", ".join(str(x) for x in (item.get("labels") or []))
                    title = str(item.get("title") or "")
                    freq_html += (
                        f'<span class="freq-box freq-c{f_idx % 8}" '
                        f'title="{_esc(title)}">'
                        f'<span class="freq-dict">{_esc(title)}</span> '
                        f'{_esc(labels)}</span>')
            else:
                freq_html += f'<span class="freq-box">{_esc(freq_text)}</span>'
        raw_tokens = re.split(r"[ \t\r\n,]+", (str(e.get("tags") or "") + " " + pos).strip())
        chips = []
        for p in raw_tokens:
            if not p:
                continue
            cls = "freq" if p in freq_tags else "pos"
            key = (cls, p.lower())
            if key not in chips:
                chips.append(key)
        tag_meta = e.get("tag_meta") or {}

        def chip_info(p):
            info = tag_meta.get(p) or {}
            category = str(info.get("category") or "")
            if not category:
                category = "freq" if p in freq_tags else "pos"
            return {
                "label": str(info.get("label") or p),
                "category": category,
                "order": int(info.get("order") or 0),
                "notes": str(info.get("notes") or ""),
            }

        def chip_label(p):
            return chip_info(p)["label"]

        def chip_markup(cls, p):
            info = chip_info(p)
            return (
                f'<span class="chip {cls}" data-category="{_esc(info["category"])}" '
                f'title="{_esc(info["notes"] or p)}">'
                f'{_esc(p.upper() if cls == "freq" else chip_label(p))}</span>')

        chip_items = sorted(
            chips,
            key=lambda kv: (
                0 if kv[0] == "pos" else 1,
                chip_info(kv[1])["category"],
                chip_info(kv[1])["order"],
                {"noun": 0, "verb": 1, "adj": 2,
                 "phrasal-v": 3}.get(kv[1], 9),
                kv[1]))
        grouped = {}
        for cls, p in chip_items:
            grouped.setdefault(chip_info(p)["category"], []).append((cls, p))
        if len(grouped) > 1:
            cat_labels = {
                "popular": "常用",
                "part-of-speech": "词性",
                "pos": "词性",
                "form": "形式",
                "frequency": "频率",
                "freq": "频率",
                "misc": "其他",
            }
            chip_html = "".join(
                f'<span class="chip-group" data-category="{_esc(cat)}">'
                f'<span class="chip-cat">{_esc(cat_labels.get(cat, cat))}</span>'
                + "".join(chip_markup(cls, p) for cls, p in items)
                + '</span>'
                for cat, items in grouped.items())
        else:
            chip_html = "".join(chip_markup(cls, p) for cls, p in chip_items)
        meta_html = ""
        meta = e.get("meta") or {}
        for item in (meta.get("pitch") or []):
            if isinstance(item, dict):
                text = item.get("display") or item.get("pitch") or item.get("value")
                if text:
                    meta_html += f'<span class="meta-pitch">音调 {_esc(text)}</span>'
        for item in (meta.get("audio") or []):
            url = ""
            if isinstance(item, str):
                url = item
            elif isinstance(item, dict):
                url = str(item.get("url") or item.get("data") or "")
            if url:
                meta_html += (
                    f'<button class="audio-btn" data-url="{_esc(url)}" '
                    'title="播放音频">🔊</button>')
        lemma = str(e.get("lemmatized_from") or "").strip()
        term = str(e.get("term") or "").strip()
        if lemma and lemma != term:
            chip_html += f'<span class="chip lemma">词形 {_esc(lemma)}</span>'
        if dict_title:
            chip_html += f'<span class="chip dict">{_esc(dict_title)}</span>'
        if freq_html:
            chip_html = freq_html + chip_html
        dict_id = str(e.get("dict_id") or dict_title)
        dict_attr = (f'data-dict-id="{_esc(dict_id)}" '
                     f'data-dict-title="{_esc(dict_title)}"')
        preferred_audio = str(e.get("preferred_audio") or "").strip()
        preferred_attr = (f' data-preferred-audio="{_esc(preferred_audio)}"'
                          if preferred_audio else "")
        nhk_format = str(e.get("nhk_format") or "").strip()
        nhk_attr = (f' data-nhk-format="{_esc(nhk_format)}"'
                    if nhk_format else "")
        show_headword = ""
        if not is_ja and not _has_embedded_headword(raw_html):
            show_headword = ' data-show-headword="1"'
        if raw_html:
            out.append(
                f'<section class="entry yomitan-entry" data-dictionary="{_esc(dict_title)}" '
                f'{dict_attr}{lang_attr}{show_headword}{preferred_attr}{nhk_attr}>'
                + top_meta + freq_row +
                f'<div class="entry-tools"><span class="chips">{chip_html}</span>{meta_html}</div>'
                # 不能给整段原始 HTML 再套一层 .glossary：
                # Jitendex 的 .glossary li {display:inline} 会命中 sense-list 的 li，
                # 导致 ① 编号消失、义项挤成一行。词典自己的 .glossary 元素保留。
                '<div class="structured-content raw-content">'
                + raw_html + '</div></section>'
            )
            shown += 1
            continue
        out.append(
            f'<section class="entry yomitan-entry" data-dictionary="{_esc(dict_title)}" '
            f'{dict_attr}{lang_attr}{show_headword}{preferred_attr}{nhk_attr}>'
            + top_meta + freq_row +
            f'<div class="entry-tools"><span class="chips">{chip_html}</span>{meta_html}</div>'
            + render_gloss(str(e.get("markup") or ""), str(e.get("gloss") or ""))
            + "</section>"
        )
        shown += 1
    return "".join(out)


PAGE_CSS = r"""
:root {
  --bg: #ffffff; --fg: #1d2733; --muted: #707b86; --line: #e4e8ed;
  --blue: #1f5f99; --purple: #6a3fa0; --accent: #14324f;
  --text-color: #1d2733; --background-color: #ffffff;
}
* { box-sizing: border-box; }
html, body { margin: 0; height: 100%; }
body {
  font-family: "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei",
               "Yu Gothic UI", "Meiryo", "Noto Sans JP", sans-serif;
  font-size: 14px; color: var(--fg); background: var(--bg);
  display: flex; flex-direction: column; overflow: hidden;
}
#draft {
  flex: 0 0 auto; height: 56px; min-height: 40px; max-height: 38vh; overflow: auto;
  padding: 8px 12px; font-size: 16px; line-height: 1.45;
  white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word;
  outline: none; border-bottom: 1px solid var(--line);
  user-select: text; caret-color: #1f5f99;
  width: 100%; max-width: 1080px; margin-left: auto; margin-right: auto;
}
#draft:focus { background: #fbfdff; }
#splitter {
  flex: 0 0 3px; cursor: ns-resize; background: transparent;
  border: 0; border-top: 1px solid #edf1f5;
  position: relative;
  width: 100%; max-width: 1080px; margin-left: auto; margin-right: auto;
}
#splitter::after { display: none; }
#splitter:hover { background: #e4eef7; }
#result {
  flex: 1 1 auto; overflow-y: auto; overflow-x: hidden; padding: 14px 18px 48px;
  scroll-behavior: smooth;
  width: 100%; max-width: 1080px; margin-left: auto; margin-right: auto;
  box-sizing: border-box;
}
#result::-webkit-scrollbar { width: 10px; }
#result::-webkit-scrollbar-thumb { background: #cfd7df; border-radius: 8px; }
#result::-webkit-scrollbar-track { background: transparent; }
#lookup-back {
  position: fixed; top: 32px; right: 16px; z-index: 30;
  padding: 3px 10px; border: 1px solid #b9c6d3; border-radius: 999px;
  background: #f7fbff; color: #24496a; cursor: pointer;
  font: 600 12px/1.5 "Microsoft YaHei UI", "Segoe UI", sans-serif;
}
#lookup-back:hover { background: #e8f3ff; }
#audio-loop-badge {
  position: fixed; right: 16px; top: 62px; z-index: 80;
  padding: 4px 9px; border: 1px solid #e6c35c; border-radius: 5px;
  background: #fff8dc; color: #7a5a00; font-size: 11px; cursor: pointer;
  box-shadow: 0 2px 8px rgba(80, 60, 0, .12); max-width: 70vw;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
#audio-loop-badge[hidden] { display: none; }
#nested-popup {
  position: fixed; z-index: 80; width: 400px; min-width: 320px;
  min-height: 220px; max-width: calc(100vw - 24px);
  max-height: calc(100vh - 16px); display: flex; flex-direction: column;
  overflow: hidden; padding: 8px 10px 10px;
  background: #ffffff; border: 1px solid #b8c6d4; border-radius: 8px;
  box-shadow: 0 10px 30px rgba(20, 45, 70, .22);
}
#nested-popup[hidden] { display: none; }
#dict-menu {
  position: fixed; z-index: 120; min-width: 128px; padding: 4px;
  background: #ffffff; border: 1px solid #b8c6d4; border-radius: 7px;
  box-shadow: 0 6px 18px rgba(35, 60, 85, .16);
}
#dict-menu[hidden] { display: none; }
#dict-menu button {
  display: block; width: 100%; padding: 7px 10px; border: 0;
  border-radius: 5px; background: transparent; color: #24496a;
  font: 13px/1.35 "Microsoft YaHei UI", "Segoe UI", sans-serif;
  text-align: left; cursor: pointer;
}
#dict-menu button + button { margin-top: 2px; }
#dict-menu button:hover { background: #eaf2fb; }
#nested-body {
  flex: 1 1 auto; min-height: 0; overflow: auto;
}
#nested-resize {
  position: absolute; right: 0; bottom: 0; width: 16px; height: 16px;
  cursor: nwse-resize; z-index: 4; touch-action: none;
}
#nested-resize::before {
  content: ''; position: absolute; right: 3px; bottom: 3px;
  width: 8px; height: 8px; border-right: 2px solid #9aa8b6;
  border-bottom: 2px solid #9aa8b6;
}
#nested-resize:hover::before { border-color: #2f6fd0; }
#nested-head {
  display: flex; align-items: center; gap: 8px; padding-bottom: 4px;
  border-bottom: 1px solid #e4e8ed; margin-bottom: 6px;
  position: sticky; top: -8px; background: #ffffff; z-index: 2;
  cursor: move; user-select: none;
}
#nested-title { font: 600 13px/1.4 "Microsoft YaHei UI", "Segoe UI", sans-serif; color: #24496a; }
#nested-close {
  margin-left: auto; border: 0; background: transparent; cursor: pointer;
  font-size: 18px; line-height: 1; color: #7b8794;
}
#nested-body .entry-term { font-size: 20px; line-height: 1.6; }
#nested-body .freq-box { font-size: 12px; }
.result-title {
  font-size: 20px; font-weight: 700; color: var(--accent);
  display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap;
  margin: 0 0 10px;
}
.result-title .count { font-size: 12px; font-weight: 400; color: var(--muted); }
.top-dict {
  display: inline-block; padding: 3px 10px; border-radius: 999px;
  background: #2e9e5b; color: #ffffff; font-size: 12px; font-weight: 700;
}
.dict-label {
  margin: 12px 0 6px; padding: 5px 10px; display: inline-block;
  border-radius: 999px; background: #8f6bb3; color: #ffffff;
  font-size: 12px; font-weight: 700;
}
.dict-sep { height: 1px; background: var(--line); margin: 18px 0 10px; }
.entry { padding: 8px 0 2px; }
.dict-collapse {
  display: grid; align-items: center; justify-items: stretch; gap: 8px;
  grid-template-columns: 16px minmax(0, 1fr) auto;
  width: 100%; min-width: 100%; max-width: 100%;
  box-sizing: border-box;
  margin: 10px 0 2px !important;
  margin-left: 0 !important;
  margin-right: 0 !important;
  padding: 6px 10px;
  border: 1px solid #d7dee6; border-radius: 6px;
  background: #f5f8fb; color: #27445f; cursor: pointer;
  font: 400 13px/1.4 "Microsoft YaHei UI", "Segoe UI", sans-serif;
  text-align: left;
}
.dict-collapse .dict-arrow {
  width: 16px; text-align: center;
}
.dict-collapse .dict-title,
.dict-collapse .dict-title * {
  font-weight: 400 !important;
  color: #27445f !important;
}
.dict-collapse .dict-title {
  min-width: 0; text-align: left !important;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
body.sticky-dict .dict-collapse {
  position: sticky; top: 0; z-index: 6;
}
.dict-collapse:hover { background: #eaf2fa; }
.dict-collapse .dict-arrow { transition: transform .15s ease; }
.dict-collapse.collapsed .dict-arrow { transform: rotate(-90deg); }
.dict-collapse .dict-count { margin-left: 0; text-align: right; color: #7b8794; font-weight: 400; }
section.entry.dict-collapsed { display: none; }
section.entry.dict-preview-hidden { display: none; }
.nhk-preview-more {
  display: block; width: fit-content; margin: 1px 0 9px 2px;
  padding: 0; border: 0; background: transparent;
  color: #8793a1; cursor: pointer;
  font: 400 11px/1.6 "Microsoft YaHei UI", "Segoe UI", sans-serif;
}
.nhk-preview-more:hover { color: #2f6fd0; text-decoration: underline; }
section.entry {
  content-visibility: auto;
  contain-intrinsic-size: auto 320px;
}
section.entry .chip.dict { display: none; }
.def-sep { height: 1px; background: var(--line); margin: 10px 0; }
.entry-top {
  display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
  margin: 1px 0 3px; min-height: 20px;
}
.entry-copy {
  border: 1px solid #b9c6d3; border-radius: 3px; background: #fff;
  color: #536579; cursor: pointer; font-size: 11px; line-height: 1.2;
  padding: 0 4px; margin-left: 3px; opacity: .65;
}
.entry-copy:hover { opacity: 1; }
.entry-top.copy-only {
  justify-content: flex-end; margin: -2px 0 2px;
}
.entry-top.copy-only .entry-term { display: none !important; }
.mdx-copy-inline {
  display: inline-flex; align-items: center; gap: 2px;
  margin-left: 7px; vertical-align: middle;
}
.mdx-copy-inline .entry-copy {
  margin-left: 0; font-size: 11px; padding: 0 4px;
}
.entry-term {
  flex: 0 0 100%; font-size: 20px; line-height: 1.6; font-weight: 700;
  color: #1d2733; letter-spacing: .1px; max-width: 100%;
  overflow-wrap: anywhere;
  font-family: "BIZ UDPGothic", "Meiryo UI", "Meiryo",
               "Yu Gothic UI", "Yu Gothic", "MS UI Gothic", sans-serif;
}
/* 英语词头由词典正文承担；日语词头/振假名仍保留。 */
section.entry:not([lang="ja"]) .entry-top { display: none !important; }
/* OALD10 等 Yomitan 正文不带词头时，显示外层词头（字号略小，避免压过释义）。 */
section.entry[data-show-headword="1"] .entry-top { display: flex !important; }
section.entry[data-show-headword="1"] .entry-term {
  font-size: 18px; line-height: 1.5;
}
.entry-tools {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px;
  margin: 0 0 7px;
}
/* 词头行不再显示频率标签，保持整行只放词头。 */
.entry-top .freq-box,
.entry-tools .freq-box,
.entry-tools .chip.freq { display: none !important; }
/* 日语保留词频/词性等标签；英语词头行只留词头，不显示词典名等 chip。 */
section.entry[lang="ja"] .entry-top .freq-box,
section.entry[lang="ja"] .entry-tools .freq-box,
section.entry[lang="ja"] .entry-tools .chip.freq { display: inline-block !important; }
section.entry:not([lang="ja"]) .entry-tools .chips { display: none !important; }
.freq-box {
  border: 1px solid #b9c4cf; border-radius: 3px; background: #ffffff;
  padding: 1px 6px; font-size: 12px; color: #1d2733; white-space: nowrap;
}
.entry-freq { display: none !important; }
.freq-dict { color: #2d7a46; font-weight: 700; }
.freq-c0 { border-color: #7fb98b; background: #f2faf4; }
.freq-c1 { border-color: #7aa8cf; background: #f1f7fd; }
.freq-c2 { border-color: #d1a35f; background: #fff9ef; }
.freq-c3 { border-color: #a98ac5; background: #faf5ff; }
.freq-c4 { border-color: #6fbbb2; background: #f0fbf9; }
.freq-c5 { border-color: #cf8c8c; background: #fff5f5; }
.freq-c6 { border-color: #b6a37d; background: #fbf8f1; }
.freq-c7 { border-color: #a7b0ba; background: #f6f8fa; }
.chip.dict { background: #8f6bb3; color: #ffffff; }
.meta-pitch { font-size: 12px; color: #59636d; margin-left: 4px; }
.audio-btn {
  border: 0; background: transparent; cursor: pointer; font-size: 14px;
  padding: 0 3px; color: #2e6da4;
}
.entry-tools {
  display: flex; align-items: center; flex-wrap: wrap; gap: 8px;
  margin: 0 0 7px;
}
.entry-tools .chips { display: inline-flex; margin: 0; }
.raw-content {
  overflow-wrap: anywhere; word-break: break-word; max-width: 100%;
}
/* 小学馆 MDX 原本继承 14px，比 Yomitan 卡片小一档；统一到 15px。 */
section.entry[data-dict-title*="小学館"] .raw-content,
section.entry[data-dict-title*="小学馆"] .raw-content {
  font-size: 15px;
}
.raw-content * { max-width: 100%; }
/* 小学馆日中第三版：词头 h3 已由外层渲染，正文里的自定义标签补上阅读样式。 */
.raw-content section.description > p[data-orgtag="meaning"] {
  margin: .28em 0; line-height: 1.55;
}
.raw-content p[data-orgtag="meaning"] > b:first-child { margin-right: .22em; }
/* 小学馆的 [注意] 段落是用法说明，不是普通释义；做成浅色注记块。 */
.raw-content section.description > p[type="注意"],
.raw-content [data-sc-type="注意"] {
  margin: .55em 0; padding: .45em .65em;
  background: #fffaf0; border-left: 3px solid #e0b96b;
  border-radius: 0 4px 4px 0; color: #4f4638; line-height: 1.7;
}
/* 可选：日文词典例句译文换行；NHK 和 Jitendex 保持原样。 */
body.ja-example-break section.entry[lang="ja"]:not([data-nhk-format]):not([data-dict-title*="jitendex" i]) p[data-orgtag="example"] jae,
body.ja-example-break section.entry[lang="ja"]:not([data-nhk-format]):not([data-dict-title*="jitendex" i]) p[data-orgtag="example"] ja_cn {
  display: block;
}
body.ja-example-break section.entry[lang="ja"]:not([data-nhk-format]):not([data-dict-title*="jitendex" i]) p[data-orgtag="example"] ja_cn {
  margin-left: 0;
}
body.ja-example-break section.entry[lang="ja"]:not([data-nhk-format]):not([data-dict-title*="jitendex" i]) [data-sc-orgtag="example"] > span {
  display: block;
}
/* 明镜日汉：释义译文 dfcn、例句译文 excn */
body.ja-example-break section.entry[lang="ja"]:not([data-nhk-format]):not([data-dict-title*="jitendex" i]) .dfcn,
body.ja-example-break section.entry[lang="ja"]:not([data-nhk-format]):not([data-dict-title*="jitendex" i]) .excn {
  display: block;
}
body.ja-example-break .dict-translation-slash { display: none; }
.raw-content section.description > p[data-orgtag="example"] {
  margin: .04em 0 .08em 0; padding-left: 0;
  border-left: 0;
}
.raw-content p[data-orgtag="example"] jae {
  color: #1f5f99; font-weight: 600; line-height: 1.45;
}
.raw-content p[data-orgtag="example"] ja_cn {
  color: #5a6b7c; font-size: .94em; line-height: 1.45;
  margin-left: .2em;
}
.raw-content .white-square {
  display: inline-block; background: #f1f3f5; border-radius: 3px;
  padding: 0 4px; margin-left: .18em; color: #6b7f94;
  font-size: .82em; line-height: 1.4; vertical-align: .08em;
}
.raw-content span[type^="語義区分"] {
  color: #6a3fa0; font-size: .9em; margin-right: .18em; font-weight: 500;
}
.raw-content div[data-orgtag="subhead"] {
  margin-top: .4em; padding-top: .22em; border-top: 1px dashed #e4e8ed;
}
.raw-content div[data-orgtag="subheadword"] {
  color: #14324f; font-weight: 600; margin: 0 0 .08em;
}
.raw-content .subhw_meaning { margin: .04em 0 .12em; }
.raw-content .pinyin_h {
  color: #6b7f94; font-size: .72em; font-weight: 400; margin-left: .35em;
}
.raw-content h3 {
  margin: .55em 0 .15em; color: #14324f; font-size: 1.05em;
  font-weight: 600; line-height: 1.45;
}
/* 词头已由容器统一渲染，隐藏词典原文中重复的词头行。 */
section.entry .raw-content > div > [data-sc-previous_h3] { display: none; }
/* 英语 LDOCE 的子词条深色块归一化为浅色，避免局部深色背景。
   只限定 LDOCE，避免影响其它可能使用 .Subentry 的 MDX。 */
body.ldoce-dark-fix section.entry[data-dict-title*="LDOCE"] .raw-content .Subentry {
  background: #f7f8fa !important;
  color: #1d2733 !important;
}
body.ldoce-dark-fix section.entry[data-dict-title*="LDOCE"] .raw-content .Subentry * {
  color: inherit !important;
}
body.ldoce-dark-fix section.entry[data-dict-title*="LDOCE"] .raw-content .Subentry a {
  color: #1f5f99 !important;
}
/* OALDPE 的例句默认同时带英音/美音两个隐藏按钮。
   查词窗口每个例句只保留一个：有音频显示喇叭并隐藏 ◆，没有音频保留 ◆。 */
section.entry[data-dict-title*="OALDPE"] ul.examples > li {
  padding-left: 24px;
}
section.entry[data-dict-title*="OALDPE"] ul.examples > li.has-audio::before {
  display: none;
}
section.entry[data-dict-title*="OALDPE"] ul.examples > li a.audio_play_button.lookup-example-audio {
  position: absolute !important;
  display: inline-block !important;
  left: 0 !important;
  right: auto !important;
  top: 0 !important;
  width: 18px !important;
  height: 1.5em;
  line-height: 1.5em;
  text-align: center;
  border-radius: 3px;
}
section.entry[data-dict-title*="OALDPE"] ul.examples > li a.audio_play_button.lookup-example-audio:hover {
  background: #eaf2fb;
}
section.entry[data-dict-title*="OALDPE"] ul.examples > li a.audio_play_button.lookup-example-audio::before {
  color: #2e6da4;
  opacity: .9;
}
/* 单语模式：只隐藏词典里的中文翻译，保留英文释义/例句。 */
body.monolingual .cn_txt,
body.monolingual chn,
body.monolingual .chn,
body.monolingual .chinese,
body.monolingual .zh,
body.monolingual .translation-cn,
body.monolingual ja_cn,
body.monolingual [lang="zh"],
body.monolingual [data-lang="zh"] { display: none !important; }
.raw-content img { max-width: 100%; height: auto; }
/* Jitendex 的声调符号是 300×300 的小 SVG；不能被上面的 height:auto 放大。 */
.raw-content img.accent-symbol,
.raw-content img.heiban-symbol {
  width: auto !important;
  height: 1.5em !important;
  max-width: 3em !important;
  display: inline-block !important;
  vertical-align: -0.2em !important;
}
/* MDX 日语发音：蓝色圆形播放按钮，替换 Jitendex 的灰色渐变三角。 */
.raw-content .audio-list a[data-mdx-audio] {
  display: inline-flex !important;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  margin-right: 6px;
  border-radius: 50%;
  background: #2e6da4;
  color: #fff;
  text-decoration: none;
  vertical-align: middle;
  cursor: pointer;
  transition: background .15s ease, transform .15s ease;
}
.raw-content .audio-list a[data-mdx-audio]:hover {
  background: #245783;
  transform: scale(1.06);
}
.raw-content .audio-list a[data-mdx-audio] .play-button {
  display: inline-flex !important;
  align-items: center;
  justify-content: center;
  width: auto !important;
  height: auto !important;
  margin: 0 !important;
  padding: 0 !important;
  background: none !important;
  clip-path: none !important;
  color: #fff !important;
  font-size: 10px !important;
  line-height: 1 !important;
}
/* 新 NHK：整块“発音図 + 三弧”可点击；不显示喇叭/三角形。 */
section.entry[data-nhk-format="new"] .raw-content a[data-mdx-audio] {
  display: inline-flex !important;
  align-items: center;
  justify-content: center;
  gap: 3px;
  width: auto;
  height: 20px;
  margin: 0 3px;
  padding: 0 5px;
  border-radius: 3px;
  background: #4fb7e8;
  color: #fff;
  font-size: 10px;
  line-height: 1;
  font-weight: 500;
  text-decoration: none;
  vertical-align: middle;
  white-space: nowrap;
  cursor: pointer;
  transition: background .15s ease;
}
section.entry[data-nhk-format="new"] .raw-content a[data-mdx-audio]:hover {
  background: #2d9bd0;
}
section.entry[data-nhk-format="new"] .raw-content a[data-mdx-audio] > img {
  display: none !important;
}
section.entry[data-nhk-format="new"] .raw-content a[data-mdx-audio]::before {
  content: "発音図";
  font-size: 10px;
  line-height: 1;
}
section.entry[data-nhk-format="new"] .raw-content a[data-mdx-audio]::after {
  content: "";
  width: 12px;
  height: 12px;
  background: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Cpath d='M3 5.2c1.2 1.2 1.2 4.4 0 5.6' fill='none' stroke='white' stroke-width='1.4' stroke-linecap='round'/%3E%3Cpath d='M6.6 3.5c2.4 2 2.4 7 0 9' fill='none' stroke='white' stroke-width='1.4' stroke-linecap='round'/%3E%3Cpath d='M10.2 1.9c3.5 2.8 3.5 9.4 0 12.2' fill='none' stroke='white' stroke-width='1.4' stroke-linecap='round'/%3E%3C/svg%3E") center/contain no-repeat;
}
/* 新 NHK 原生记号排版：不再显示原始 dic-item/HTML。 */
.raw-content .nhk-new-body {
  margin-top: 2px;
}
.raw-content .nhk-pron-row {
  display: flex;
  align-items: center;
  gap: 9px;
  min-height: 34px;
  padding: 2px 0;
  flex-wrap: wrap;
}
.raw-content .nhk-pron-row + .nhk-pron-row {
  border-top: 1px solid #f1f3f6;
}
.raw-content .nhk-marks {
  font-family: "Yu Gothic UI", "Microsoft YaHei UI", sans-serif;
  font-size: 17px;
  line-height: 1.45;
  color: #26313c;
  letter-spacing: .02em;
}
.raw-content .nhk-down,
.raw-content .nhk-flat {
  color: #df4b4b;
  font-weight: 700;
  padding: 0 1px;
}
.raw-content .nhk-round {
  border: 1.5px dotted #6b7c8d;
  border-radius: 50%;
  padding: 0 2px;
}
.raw-content .nhk-forms {
  margin-top: 5px;
}
.raw-content .nhk-forms > summary {
  display: inline-block;
  padding: 3px 6px;
  border-radius: 4px;
  background: #f4f7fa;
  color: #617283;
  font-size: 11px;
  cursor: pointer;
  user-select: none;
}
.raw-content .nhk-forms > summary:hover {
  background: #eaf1f7;
}
.raw-content .nhk-forms-body {
  margin-top: 5px;
  padding-left: 2px;
}
.raw-content .nhk-kind-row {
  margin-top: 4px;
}
.raw-content .nhk-kind {
  display: inline-block;
  margin-right: 5px;
  padding: 3px 6px;
  border-radius: 4px;
  background: #eef1f5;
  color: #586775;
  font-size: 10px;
  line-height: 1;
}
.raw-content .nhk-subhead {
  display: flex;
  align-items: center;
  gap: 5px;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed #e3e7ec;
  font-family: "Yu Gothic UI", "Microsoft YaHei UI", sans-serif;
  font-size: 16px;
  font-weight: 600;
  color: #2f3b47;
}
.raw-content .nhk-examples {
  margin-top: 6px;
}
.raw-content .nhk-examples > summary {
  display: inline-block;
  padding: 3px 6px;
  border-radius: 4px;
  background: #f4f7fa;
  color: #617283;
  font-size: 11px;
  cursor: pointer;
  user-select: none;
}
.raw-content .nhk-examples > summary:hover {
  background: #eaf1f7;
}
.raw-content .nhk-examples-body {
  margin-top: 4px;
  padding-left: 2px;
}
.raw-content .nhk-example-row {
  display: flex;
  align-items: center;
  gap: 9px;
  min-height: 32px;
  flex-wrap: wrap;
}
.raw-content .nhk-ex-head {
  min-width: 4em;
  font-family: "Yu Gothic UI", "Microsoft YaHei UI", sans-serif;
  font-size: 14px;
  color: #3a4652;
}
.raw-content .nhk-josushi {
  margin-top: 6px;
}
.raw-content .nhk-josushi > summary {
  display: inline-block;
  padding: 3px 6px;
  border-radius: 4px;
  background: #f4f7fa;
  color: #617283;
  font-size: 11px;
  cursor: pointer;
  user-select: none;
}
.raw-content .nhk-josushi > summary:hover {
  background: #eaf1f7;
}
.raw-content .nhk-josushi-body {
  margin-top: 4px;
  padding-left: 2px;
  max-height: 420px;
  overflow-y: auto;
}
.raw-content .nhk-josushi-row {
  display: flex;
  align-items: center;
  gap: 9px;
  min-height: 30px;
  flex-wrap: wrap;
}
.raw-content [data-mdx-audio],
.raw-content .audio-list a,
.raw-content .play-button {
  cursor: pointer;
}
/* LDOCE 的 CSS 默认隐藏 Corpus，原词典靠 JS 开关；
   查词窗口不执行第三方 JS，这里直接放出来。 */
.raw-content .corpus,
.raw-content .assetlink.corpus,
.raw-content .asset.div.corpus { display: block !important; }
.raw-content table { border-collapse: collapse; max-width: 100%; }
.raw-content th, .raw-content td {
  border: 1px solid #aeb7c0;
  padding: 2px 6px;
  vertical-align: middle;
}
.raw-content th { background: #f1f3f5; font-weight: 600; }
.entry-head {
  display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px;
  margin: 2px 0 7px;
}
.entry-head .idx { font-size: 13px; color: #8b96a1; font-weight: 600; }
.entry-head .term { font-size: 24px; font-weight: 700; color: var(--accent); }
.entry-head .phon { font-size: 14px; color: var(--muted); }

.chips { display: flex; flex-wrap: wrap; gap: 5px; margin: 2px 0 9px; }
.chip {
  display: inline-block; padding: 3px 9px; border-radius: 999px;
  font-size: 11px; font-weight: 700; line-height: 1.5;
}
.chip.pos { background: #4a4a4a; color: #ffffff; }
.chip.freq { background: #2e9e5b; color: #ffffff; }
.chip.lemma { background: #f0e9ff; color: #5b3f91; }
.chip-group { display: inline-flex; align-items: center; gap: 4px; margin-right: 8px; }
.chip-cat { font-size: 10px; color: #8a95a1; font-weight: 600; }
.gloss { line-height: 1.62; font-size: 14px; }
.line { min-height: 1px; }
.line.gap { height: 7px; }
.line.jp { color: #1d2733; margin: 1px 0 3px; }
.line.jp .jp-cn { color: var(--purple); margin-left: 6px; }
ruby { line-height: 1.8; ruby-align: center; }
ruby rt {
  font-size: 15px; line-height: 1.3; color: #5f6b76;
  font-weight: 500; letter-spacing: .01em;
  padding-bottom: 2px;
}
section[lang="ja"] .gloss,
section[lang="ja"] .line.jp {
  font-family: "BIZ UDPGothic", "Meiryo UI", "Meiryo",
               "Yu Gothic UI", "Yu Gothic", "MS UI Gothic",
               "Microsoft YaHei UI", "Segoe UI", sans-serif;
}
section[lang="ja"] .gloss { font-size: 15px; line-height: 1.65; }
.line.sense {
  margin: 12px 0 3px; color: var(--blue); font-weight: 700; font-size: 15px;
}
.line.example {
  margin: 1px 0 1px 18px; color: #59636d; font-size: 13.5px;
}
.line.cn {
  margin: 1px 0 3px 12px; color: var(--purple); font-size: 13.5px;
}
.line.label {
  margin: 12px 0 4px; color: #68737d; font-size: 12px; font-weight: 700;
  letter-spacing: .02em;
}
.line.link { margin: 5px 0 2px; color: #4169a8; }
.line.bullet { margin-left: 10px; }
.md-b { font-weight: 700; }
.md-i { font-style: italic; }
.md-u { text-decoration: underline; }
.md-s { text-decoration: line-through; }
.empty { color: var(--muted); padding: 18px 0; }
.more { color: var(--muted); font-size: 12px; margin-top: 14px; }
::selection { background: #b8dcff; color: #102a43; }
::highlight(lookup-hover) { background-color: #b8dcff; color: #102a43; }
"""
