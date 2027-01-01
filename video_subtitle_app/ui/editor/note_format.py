"""学习笔记的富文本格式：数据清洗、Word(.docx) 导出与导入。

不依赖 Tk，也不依赖 python-docx（用标准库 zipfile + xml.etree），方便单独测试。

笔记数据：{'text': 纯文本, 'spans': [{'start', 'end', <样式键>: 值}, ...]}
样式键：bold / italic / underline / strike（布尔），size（整数点数），
        color / bg（'#RRGGBB'）。旧笔记只有 bold / underline，照常可读。
"""
from __future__ import annotations

import re
import zipfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as _xml_escape

MAX_TEXT = 20000
MAX_SPANS = 3000
BOOL_KEYS = ('bold', 'italic', 'underline', 'strike')
SIZE_MIN, SIZE_MAX = 6, 48
DEFAULT_SIZE = 10          # 笔记窗口默认 10pt（Word 导出历来是 11pt，见 WORD_BASE_PT）
WORD_BASE_PT = 11

_COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')
_BAD_XML_CHARS = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]')
_TS_LINE_RE = re.compile(
    r'^\s*\[\s*(\d{1,3}:\d{2}(?::\d{2})?\.\d{3})'
    r'(?:\s*-\s*(\d{1,3}:\d{2}(?::\d{2})?\.\d{3}))?\s*\]')

W_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
_W = '{' + W_NS + '}'


def clean_color(value):
    s = str(value or '').strip()
    return s.lower() if _COLOR_RE.match(s) else ''


def clean_size(value):
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        return 0
    return n if SIZE_MIN <= n <= SIZE_MAX else 0


def clean_note(note):
    """清洗笔记：纯文本 + 样式区间。兼容旧版纯字符串和只有 bold/underline 的旧区间。
    所有取值在这里统一校验，不合法的丢弃（不会崩溃）。"""
    if isinstance(note, dict):
        text = str(note.get('text') or '')[:MAX_TEXT]
        raw_spans = note.get('spans')
    else:
        text = str(note or '')[:MAX_TEXT]
        raw_spans = []
    spans = []
    if isinstance(raw_spans, list):
        for item in raw_spans:
            if not isinstance(item, dict):
                continue
            try:
                start = max(0, min(len(text), int(item.get('start'))))
                end = max(0, min(len(text), int(item.get('end'))))
            except (TypeError, ValueError):
                continue
            if end <= start:
                continue
            out = {'start': start, 'end': end}
            for key in BOOL_KEYS:
                if item.get(key):
                    out[key] = True
            size = clean_size(item.get('size'))
            if size:
                out['size'] = size
            for key in ('color', 'bg'):
                c = clean_color(item.get(key))
                if c:
                    out[key] = c
            if len(out) > 2:
                spans.append(out)
            if len(spans) >= MAX_SPANS:
                break
    return {'text': text, 'spans': spans}


def _ts_seconds(value):
    parts = str(value or '').split(':')
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
    except (TypeError, ValueError):
        pass
    return None


def sort_note_by_timestamp(note):
    """把以 [mm:ss.mmm] 开头的笔记条目按时间升序排列，条目之间空一行。

    每个条目从时间戳行开始，到下一个时间戳行之前结束（续行跟着所属条目走）；
    第一条时间戳之前的普通文字视为前言，保持在最前不参与排序。
    没有可排序的时间戳条目（少于两条）时原样返回；富文本样式随条目一起移动。
    """
    note = clean_note(note)
    text, spans = note['text'], note['spans']
    if '\n' not in text:
        return note
    lines = text.split('\n')
    starts = []
    pos = 0
    for ln in lines:
        starts.append(pos)
        pos += len(ln) + 1
    entries = []
    for i, ln in enumerate(lines):
        m = _TS_LINE_RE.match(ln)
        if not m:
            continue
        sec = _ts_seconds(m.group(1))
        if sec is not None:
            entries.append((i, sec))
    if len(entries) < 2:
        return note

    blocks = []

    def add_block(lo, hi, key, seq):
        while lo <= hi and not lines[lo].strip():
            lo += 1
        while hi >= lo and not lines[hi].strip():
            hi -= 1
        if lo > hi:
            return
        blocks.append({
            'old_start': starts[lo],
            'old_end': starts[hi] + len(lines[hi]),
            'text': '\n'.join(lines[lo:hi + 1]),
            'key': key,
            'seq': seq,
        })

    first_line = entries[0][0]
    add_block(0, first_line - 1, None, -1)
    for k, (line_idx, sec) in enumerate(entries):
        end_line = (entries[k + 1][0] - 1) if k + 1 < len(entries) else len(lines) - 1
        add_block(line_idx, end_line, sec, k)

    head = [b for b in blocks if b['key'] is None]
    body = [b for b in blocks if b['key'] is not None]
    body.sort(key=lambda b: (b['key'], b['seq']))
    ordered = head + body

    out = []
    cursor = 0
    for bi, blk in enumerate(ordered):
        if bi:
            out.append('\n\n')
            cursor += 2
        blk['new_start'] = cursor
        out.append(blk['text'])
        cursor += len(blk['text'])
    if text.endswith('\n'):
        out.append('\n')
    new_text = ''.join(out)
    if new_text == text:
        return note

    new_spans = []
    for sp in spans:
        a, b = int(sp['start']), int(sp['end'])
        style = {k: v for k, v in sp.items() if k not in ('start', 'end')}
        for blk in ordered:
            os_, oe_ = blk['old_start'], blk['old_end']
            lo, hi = max(a, os_), min(b, oe_)
            if hi <= lo:
                continue
            item = {'start': blk['new_start'] + (lo - os_),
                    'end': blk['new_start'] + (hi - os_)}
            item.update(style)
            new_spans.append(item)
    new_spans.sort(key=lambda s: (s['start'], s['end']))
    return clean_note({'text': new_text, 'spans': new_spans})


def style_at(spans, pos):
    """某个字符位置上的样式合集（多个区间叠加，后写的同类取值覆盖先写的）。"""
    st = {}
    for sp in spans or []:
        try:
            if int(sp.get('start') or 0) <= pos < int(sp.get('end') or 0):
                for k, v in sp.items():
                    if k not in ('start', 'end') and v:
                        st[k] = v
        except (TypeError, ValueError):
            continue
    return st


def style_runs(text, spans):
    """把一段文字按样式切成 [(文字, 样式字典), ...]：相邻字符样式相同才合并。"""
    runs = []
    n = len(text)
    # 只在区间边界处才可能变样式，不用逐字符比较
    cuts = {0, n}
    for sp in spans or []:
        try:
            cuts.add(max(0, min(n, int(sp.get('start') or 0))))
            cuts.add(max(0, min(n, int(sp.get('end') or 0))))
        except (TypeError, ValueError):
            continue
    pts = sorted(cuts)
    for a, b in zip(pts, pts[1:]):
        if b <= a:
            continue
        st = style_at(spans, a)
        if runs and runs[-1][1] == st:
            runs[-1] = (runs[-1][0] + text[a:b], st)
        else:
            runs.append((text[a:b], st))
    return runs


# ---------------------------------------------------------------- 导出

def _run_xml(value, st):
    props = ('<w:rPr><w:rFonts w:ascii="Microsoft YaHei" '
             'w:hAnsi="Microsoft YaHei" w:eastAsia="Microsoft YaHei"/>')
    if st.get('bold'):
        props += '<w:b/>'
    if st.get('italic'):
        props += '<w:i/>'
    if st.get('strike'):
        props += '<w:strike/>'
    color = clean_color(st.get('color'))
    if color:
        props += f'<w:color w:val="{color[1:].upper()}"/>'
    # 字号：Word 用半磅。没设字号时保持历来的 11pt，旧导出结果不变。
    pt = clean_size(st.get('size')) or WORD_BASE_PT
    if clean_size(st.get('size')):
        # 笔记窗口里默认 10pt 对应 Word 的 11pt，按比例放大，保证两边看起来一致
        pt = max(SIZE_MIN, min(SIZE_MAX + 4, round(pt * WORD_BASE_PT / DEFAULT_SIZE)))
    if st.get('underline'):
        props += '<w:u w:val="single"/>'
    bg = clean_color(st.get('bg'))
    if bg:
        props += f'<w:shd w:val="clear" w:color="auto" w:fill="{bg[1:].upper()}"/>'
    props += f'<w:sz w:val="{pt * 2}"/><w:szCs w:val="{pt * 2}"/></w:rPr>'
    value = _BAD_XML_CHARS.sub('', str(value or ''))
    return ('<w:r>' + props + '<w:t xml:space="preserve">' +
            _xml_escape(value) + '</w:t></w:r>')


def write_docx(path, note):
    note = clean_note(note)
    text, spans = note['text'], note['spans']
    body = []
    offset = 0
    for line in (text.split('\n') if text else ['']):
        runs = ''.join(_run_xml(seg, st)
                       for seg, st in style_runs(line, _shift(spans, offset, len(line))))
        body.append('<w:p><w:pPr><w:spacing w:after="120" w:line="300" '
                    'w:lineRule="auto"/></w:pPr>' + runs + '</w:p>')
        offset += len(line) + 1
    xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="' + W_NS + '"><w:body>' + ''.join(body) +
           '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr>'
           '</w:body></w:document>')
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                     '</Types>')
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                 '</Relationships>')
    doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"></Relationships>')
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', content_types)
        z.writestr('_rels/.rels', root_rels)
        z.writestr('word/document.xml', xml)
        z.writestr('word/_rels/document.xml.rels', doc_rels)


def _shift(spans, offset, length):
    """把整篇笔记里的区间换算成"这一行"内的区间（只保留与这一行相交的部分）。"""
    out = []
    for sp in spans or []:
        a = int(sp['start']) - offset
        b = int(sp['end']) - offset
        if b <= 0 or a >= length:
            continue
        item = dict(sp)
        item['start'], item['end'] = max(0, a), min(length, b)
        out.append(item)
    return out


# ---------------------------------------------------------------- 导入

class DocxImportError(Exception):
    pass


def _flag(rpr, tag):
    """<w:b/> 开；<w:b w:val="0|false|off"/> 关；没有这个元素 = 未设置。"""
    el = rpr.find(_W + tag)
    if el is None:
        return None
    v = el.get(_W + 'val')
    return not (v is not None and v.lower() in ('0', 'false', 'off', 'none'))


def read_docx(path):
    """读取 .docx，返回 (笔记 dict, 提示列表)。

    只读 run 上直接写的格式（本工具导出的文件就是这样）；
    不读 styles.xml；只有正文引用了非默认样式（标题、强调等）时才提示"部分格式没有导入"。
    表格里的文字按段落读出；图片、超链接对象、页眉页脚、脚注不导入。
    """
    notes = []
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if 'word/document.xml' not in names:
                raise DocxImportError('这不是有效的 .docx 文件（缺少 word/document.xml）。')
            if any(n.startswith('word/media/') for n in names):
                notes.append('文档里的图片未导入')
            if 'word/footnotes.xml' in names:
                notes.append('脚注未导入')
            if any(n.startswith('word/header') or n.startswith('word/footer') for n in names):
                notes.append('页眉页脚未导入')
            has_styles = 'word/styles.xml' in names
            data = z.read('word/document.xml')
    except zipfile.BadZipFile:
        raise DocxImportError('文件不是有效的 .docx（可能是旧版 .doc、加密文件或已损坏）。')
    except OSError as exc:
        raise DocxImportError(f'读取失败：{exc}')
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise DocxImportError(f'文档内容无法解析：{exc}')
    body = root.find(_W + 'body')
    if body is None:
        raise DocxImportError('文档里没有正文。')
    if has_styles and _uses_styles(root):
        notes.append('部分格式来自文档样式（如标题、强调），没有导入，这些文字按普通文字显示')
    if root.find('.//' + _W + 'tbl') is not None:
        notes.append('表格按普通段落导入，表格线和对齐丢失')

    out_text = []
    spans = []
    pos = 0
    paras = list(body.iter(_W + 'p'))
    for pi, p in enumerate(paras):
        for r in p.iter(_W + 'r'):
            seg = []
            for node in r:
                tag = node.tag
                if tag == _W + 't':
                    seg.append(node.text or '')
                elif tag == _W + 'tab':
                    seg.append('\t')
                elif tag in (_W + 'br', _W + 'cr'):
                    seg.append('\n')
            value = ''.join(seg)
            if not value:
                continue
            st = _run_style(r.find(_W + 'rPr'))
            out_text.append(value)
            if st:
                item = {'start': pos, 'end': pos + len(value)}
                item.update(st)
                spans.append(item)
            pos += len(value)
        if pi < len(paras) - 1:
            out_text.append('\n')
            pos += 1
    text = ''.join(out_text)
    truncated = len(text) > MAX_TEXT
    note = clean_note({'text': text, 'spans': spans})
    if truncated:
        notes.append(f'文档超过 {MAX_TEXT} 字，已截断')
    if len(spans) > MAX_SPANS:
        notes.append(f'格式区间过多，只保留前 {MAX_SPANS} 段')
    return note, notes


# 几乎每个文档都带这些默认样式，引用它们不代表有格式被漏掉
_DEFAULT_STYLE_IDS = {'normal', 'a', '1', 'defaultparagraphfont', 'a0', 'normalweb',
                      'bodytext', 'plaintext', 'listparagraph'}


def _uses_styles(root):
    """正文里是否引用了非默认的段落样式 / 字符样式。
    只有引用了才可能有格式（标题、强调、引用等）来自样式表而没被读到。"""
    for tag in ('pStyle', 'rStyle'):
        for el in root.iter(_W + tag):
            val = (el.get(_W + 'val') or '').strip().lower()
            if val and val not in _DEFAULT_STYLE_IDS:
                return True
    return False


def _run_style(rpr):
    if rpr is None:
        return {}
    st = {}
    for key, tag in (('bold', 'b'), ('italic', 'i'), ('strike', 'strike')):
        if _flag(rpr, tag):
            st[key] = True
    u = rpr.find(_W + 'u')
    if u is not None and (u.get(_W + 'val') or 'single').lower() != 'none':
        st['underline'] = True
    col = rpr.find(_W + 'color')
    if col is not None:
        v = (col.get(_W + 'val') or '').strip()
        if re.fullmatch(r'[0-9a-fA-F]{6}', v):
            st['color'] = '#' + v.lower()
    shd = rpr.find(_W + 'shd')
    if shd is not None:
        v = (shd.get(_W + 'fill') or '').strip()
        if re.fullmatch(r'[0-9a-fA-F]{6}', v):
            st['bg'] = '#' + v.lower()
    sz = rpr.find(_W + 'sz')
    if sz is not None:
        try:
            half_pt = int(sz.get(_W + 'val'))
            pt = round(half_pt / 2 * DEFAULT_SIZE / WORD_BASE_PT)
            # 恰好等于默认大小的不记，避免每个字都带一个 size
            if pt != DEFAULT_SIZE:
                size = clean_size(pt)
                if size:
                    st['size'] = size
        except (TypeError, ValueError):
            pass
    return st
