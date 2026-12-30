# -*- coding: utf-8 -*-
"""无界面注音 worker：从 stdin 读取 JSON，向 stdout 返回 JSON。

支持：
  {"cmd":"annotate","start":1.0,"end":2.0,"text":"...","mode":"japanese"}
  {"cmd":"generate","srt":"...","out_dir":"...","mode":"japanese"}
  {"cmd":"ping"}
  {"cmd":"stop"}
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent

# 协议使用复制出来的原始 stdout；工具自身的日志全部导向 stderr。
_protocol = os.fdopen(os.dup(1), 'w', encoding='utf-8', buffering=1)
os.dup2(2, 1)
sys.stdout = sys.stderr
try:
    sys.stdin.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass
sys.path.insert(0, str(TOOL_DIR))
os.chdir(TOOL_DIR)

import phonetic_tool  # noqa: E402

processor = phonetic_tool.SubtitleProcessor(logger=lambda s: None)


def _srt_time(value: float) -> str:
    ms = int(round(max(0.0, float(value or 0)) * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def _ai_config(req):
    import ai_reviewer
    cfg = ai_reviewer.load_config()
    supplied = req.get('ai') or {}
    if isinstance(supplied, dict):
        for key in ('base_url', 'api_key', 'model', 'thinking_off'):
            if key in supplied and supplied[key] not in (None, ''):
                cfg[key] = supplied[key]
    cfg['enabled'] = True
    cfg['mode'] = 'adopt'
    cfg['free_reading'] = True
    cfg['strict'] = True
    return cfg


def _run(srt_path: str, out_dir: str, mode: str, style_json: str = '',
         ai_cfg=None, ai_report_path: str = '', ai_base_dir: str = '',
         ai_source_name: str = '', ai_debug_path: str = '',
         ai_global_debug_path: str = '', res_x: int = 1920) -> str:
    os.makedirs(out_dir, exist_ok=True)
    try:
        processor.context_rules = {}
        processor._load_context_rules()
    except Exception:
        processor.context_rules = {}
    if ai_base_dir:
        try:
            processor.load_context_rules_file(os.path.join(str(ai_base_dir), 'context_rules.txt'))
        except Exception:
            pass
    processor.ai_review = bool(ai_cfg)
    processor.ai_config = ai_cfg
    processor.ai_report_path = str(ai_report_path or '')
    processor.ai_base_dir = str(ai_base_dir or '')
    processor.ai_source_name = str(ai_source_name or '')
    processor.ai_debug_log = str(ai_debug_path or '')
    processor.ai_global_debug_log = str(ai_global_debug_path or '')
    processor.ai_status = {}
    try:
        processor.ass_res_x = max(320, int(res_x or 1920))
    except (TypeError, ValueError):
        processor.ass_res_x = 1920
    import kara_fx
    original_convert = kara_fx.convert
    style = str(style_json or '')
    if style and os.path.isfile(style):
        def _convert(text, *args, **kwargs):
            kwargs['style_file'] = style
            return original_convert(text, *args, **kwargs)
        kara_fx.convert = _convert
    try:
        with contextlib.redirect_stdout(sys.stderr):
            processor.process_subtitles(
                str(srt_path),
                output_dir=str(out_dir),
                export_format='注音ass格式',
                phonetic_mode=str(mode or 'japanese'),
                res_x=res_x)
    finally:
        kara_fx.convert = original_convert
    cands = sorted(Path(out_dir).glob('*_merged_actual.ass'),
                   key=lambda p: p.stat().st_mtime)
    if not cands:
        raise RuntimeError('注音工具没有生成 ASS')
    return str(cands[-1])


def annotate(req):
    out_dir = Path(tempfile.gettempdir()) / 'jp_worker_out'
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    srt = out_dir / 'input.srt'
    text = str(req.get('text') or '')
    srt.write_text(
        '1\n' + _srt_time(req.get('start', 0)) + ' --> ' +
        _srt_time(req.get('end', 0)) + '\n' + text + '\n',
        encoding='utf-8-sig')
    return _run(str(srt), str(out_dir), str(req.get('mode') or 'japanese'),
                str(req.get('style_json') or ''),
                ai_base_dir=str(req.get('ai_base_dir') or ''),
                res_x=req.get('res_x', 1920))


def layout(req):
    from types import SimpleNamespace as NS
    import kara_fx
    styles = {}
    for raw in req.get('styles', []):
        st = kara_fx.parse_style(raw)
        styles[st.name] = st
    line = NS(text=req['text'], start=float(req['start']),
              end=float(req['end']), style=req['style'],
              margin_l=0, margin_r=0, margin_t=0, margin_b=0)
    kara_fx.preproc_text(line)
    kara_fx.preproc_size(line, styles, kara_fx.GdiMetrics())
    kara_fx.preproc_pos(line, NS(res_x=req.get('res_x', 1920),
                                 res_y=req.get('res_y', 1080)))
    base = []
    for syl in line.kara:
        if getattr(syl, 'text_stripped', ''):
            base.append({'text': syl.text_stripped,
                         'x': round(line.left + syl.center),
                         'width': max(1, round(syl.width))})
    furi = []
    for f in line.furi:
        furi.append({'text': f.text,
                     'x': round(line.left + f.center),
                     'width': max(1, round(f.width))})
    return {'base': base, 'furi': furi}


def export(req):
    srt = str(req.get('srt') or '')
    if not srt or not os.path.isfile(srt):
        raise RuntimeError('export 缺少输入 SRT')
    out_dir = tempfile.mkdtemp(prefix='jp_export_')
    fmt = str(req.get('format') or '注音html格式')
    mode = str(req.get('mode') or 'japanese')
    style = str(req.get('style_json') or '')
    import kara_fx
    original_convert = kara_fx.convert
    if style and os.path.isfile(style):
        def _convert(text, *args, **kwargs):
            kwargs['style_file'] = style
            return original_convert(text, *args, **kwargs)
        kara_fx.convert = _convert
    try:
        processor.context_rules = {}
        with contextlib.redirect_stdout(sys.stderr):
            processor.process_subtitles(
                srt, output_dir=out_dir, export_format=fmt,
                phonetic_mode=mode)
    finally:
        kara_fx.convert = original_convert
    files = [str(p) for p in sorted(Path(out_dir).iterdir()) if p.is_file()]
    if not files:
        raise RuntimeError('导出没有生成文件')
    return files


def _ass_seconds(value):
    text = str(value or '0:00:00.00').strip()
    h, m, rest = text.split(':')
    return int(h) * 3600 + int(m) * 60 + float(rest)


def _strip_ass_controls(text):
    import re
    return re.sub(r'\{[^{}]*\}', '', str(text or ''))


def _split_text(text):
    import re
    clean = str(text or '')
    # 先去掉 |<读音，读音一直延伸到下一个 { 标签；再去掉 karaoke 标签。
    clean = re.sub(r'\|<[^{}]*', '', clean)
    clean = re.sub(r'\{[^{}]*\}', '', clean)
    return clean.strip()


def _parse_ass(path):
    rows, translations = [], []
    text = Path(path).read_text(encoding='utf-8-sig', errors='replace')
    for raw in text.splitlines():
        if not raw.startswith(('Comment:', 'Dialogue:')):
            continue
        parts = raw.split(',', 9)
        if len(parts) < 10:
            continue
        style = parts[3].strip()
        body = parts[9]
        start = round(_ass_seconds(parts[1]), 2)
        end = round(_ass_seconds(parts[2]), 2)
        if raw.startswith('Comment:') and parts[8].strip().lower() == 'karaoke':
            if 'template' in body or '{$' in body or start == 0 and end == 0:
                continue
            rows.append({'start': start, 'end': end, 'text': body})
        elif 'ZH' in style.upper() and body.strip():
            translations.append({'start': start, 'end': end, 'text': body.replace('\\N', ' ')})
    rows.sort(key=lambda x: (x['start'], x['end']))
    return rows, translations


def _pair_translations(rows, translations):
    result = []
    for row in rows:
        selected = []
        for tr in translations:
            if tr['start'] == row['start'] and tr['end'] == row['end']:
                selected = [tr]
                break
        if not selected:
            selected = [tr for tr in translations
                        if tr['start'] < row['end'] - 0.001
                        and tr['end'] > row['start'] + 0.001]
        selected.sort(key=lambda x: (x['start'], x['end']))
        result.append(' '.join(x['text'].strip() for x in selected if x['text'].strip()))
    return result


def _srt_time(value):
    ms = int(round(max(0.0, float(value)) * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    sec, ms = divmod(rem, 1000)
    return f'{h:02d}:{m:02d}:{sec:02d},{ms:03d}'


def _write_simple_srt(path, times, texts):
    out = []
    for i, ((start, end), text) in enumerate(zip(times, texts), 1):
        out.append(f'{i}\n{_srt_time(start)} --> {_srt_time(end)}\n{text}\n')
    Path(path).write_text('\n'.join(out), encoding='utf-8-sig')


def export_ass(req):
    ass_path = str(req.get('ass') or '')
    if not os.path.isfile(ass_path):
        raise RuntimeError('export_ass 缺少校对版 ASS')
    rows, translations = _parse_ass(ass_path)
    # 只清理译文中的 ASS 布局控制标签；ruby 行必须保持原样，
    # HTML/DOCX 依赖这里的注音标记渲染。
    for _t in translations:
        _t['text'] = _strip_ass_controls(_t.get('text', ''))
    if not rows:
        raise RuntimeError('ASS 中没有 karaoke 注释，无法按校对版导出')
    fmt = str(req.get('format') or '注音html格式')
    mode = str(req.get('mode') or 'japanese')
    out_dir = tempfile.mkdtemp(prefix='vsa_export_ass_')
    title = str(req.get('title') or os.path.splitext(os.path.basename(ass_path))[0])
    trans = _pair_translations(rows, translations)
    double = any(x.strip() for x in trans)
    ruby_path = Path(out_dir) / 'ruby_before_k1.txt'
    ruby_path.write_text('\n'.join(r['text'] for r in rows) + '\n', encoding='utf-8-sig')
    zh_path = Path(out_dir) / 'zh_kashi.txt'
    zh_path.write_text('\n'.join(trans) + '\n', encoding='utf-8-sig')
    files = []
    processor.context_rules = {}
    if fmt in ('注音html格式', '全部格式导出'):
        html = Path(out_dir) / ('%s_jp_ruby.html' % title)
        processor.save_ruby_html(str(ruby_path), str(html),
                                 'double' if double else 'single',
                                 str(zh_path) if double else None)
        files.append(str(html))
    if fmt in ('注音docx格式', '全部格式导出'):
        import docx_ruby
        docx_path = Path(out_dir) / ('%s_jp_ruby.docx' % title)
        lines = [x.strip() for x in ruby_path.read_text(encoding='utf-8-sig').splitlines() if x.strip()]
        docx_ruby.build_docx(lines, mode, str(docx_path), lambda _s: None,
                             trans_lines=trans if double else None, title=title)
        files.append(str(docx_path))
    if fmt in ('第一语言纯文本', '全部格式导出'):
        p = Path(out_dir) / ('%s_a_jp_kashi.txt' % title)
        p.write_text('\n'.join(_split_text(r['text']) for r in rows) + '\n', encoding='utf-8-sig')
        files.append(str(p))
    if fmt in ('第二语言纯文本', '全部格式导出'):
        p = Path(out_dir) / ('%s_a_zh_kashi.txt' % title)
        p.write_text('\n'.join(trans) + '\n', encoding='utf-8-sig')
        files.append(str(p))
    if fmt in ('第一语言SRT', '第二语言SRT'):
        if fmt == '第一语言SRT':
            solo = Path(out_dir) / ('%s_jp.srt' % title)
            _write_simple_srt(solo, [(r['start'], r['end']) for r in rows],
                              [_split_text(r['text']) for r in rows])
            files.append(str(solo))
        elif double:
            solo = Path(out_dir) / ('%s_zh.srt' % title)
            _write_simple_srt(solo, [(r['start'], r['end']) for r in rows], trans)
            files.append(str(solo))
    if fmt in ('全部格式导出', '综合'):
        jp_srt = Path(out_dir) / ('%s_jp.srt' % title)
        _write_simple_srt(jp_srt, [(r['start'], r['end']) for r in rows],
                          [_split_text(r['text']) for r in rows])
        files.append(str(jp_srt))
        if double:
            zh_srt = Path(out_dir) / ('%s_zh.srt' % title)
            _write_simple_srt(zh_srt, [(r['start'], r['end']) for r in rows],
                              trans)
            files.append(str(zh_srt))
    if fmt in ('纯时间轴', '全部格式导出'):
        p = Path(out_dir) / ('%s_timeline_index.srt' % title)
        lines = []
        for i, r in enumerate(rows, 1):
            def t(v):
                ms = int(round(v * 1000)); h, rem = divmod(ms, 3600000); m, rem = divmod(rem, 60000); s, ms = divmod(rem, 1000)
                return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'
            lines.append(f'{i}\n{t(r["start"])} --> {t(r["end"])}\n{i}\n')
        p.write_text('\n'.join(lines), encoding='utf-8-sig')
        files.append(str(p))
    if fmt in ('全部格式导出', 'ASS', '注音ass格式'):
        p = Path(out_dir) / ('%s_merged_actual.ass' % title)
        shutil.copyfile(ass_path, p)
        files.append(str(p))
    if not files:
        raise RuntimeError('没有可导出的格式')
    return files


def estimate_ai(req):
    srt = str(req.get('srt') or '')
    if not srt or not os.path.isfile(srt):
        raise RuntimeError('estimate_ai 缺少输入 SRT')
    texts = []
    raw = Path(srt).read_text(encoding='utf-8-sig', errors='replace').replace('\r\n', '\n')
    for blk in __import__('re').split(r'\n\s*\n', raw.strip()):
        lines = blk.split('\n')
        if len(lines) >= 3 and lines[0].strip().isdigit():
            first = lines[2].strip()
            if first:
                texts.append(first)
    cfg = _ai_config(req)
    base_dir = str(req.get('ai_base_dir') or '').strip()
    if not base_dir:
        base_dir = os.path.join(tempfile.gettempdir(), 'vsa_ruby_ai')
    os.makedirs(base_dir, exist_ok=True)
    import ai_reviewer
    n = ai_reviewer.count_requests(processor, texts, cfg, base_dir=base_dir)
    return {'count': int(n), 'model': str(cfg.get('model') or '')}


def generate(req):
    srt = str(req.get('srt') or '')
    if not srt or not os.path.isfile(srt):
        raise RuntimeError('generate 缺少输入 SRT')
    out_dir = str(req.get('out_dir') or '')
    if not out_dir:
        out_dir = tempfile.mkdtemp(prefix='jp_generate_')
    ai_cfg = _ai_config(req) if req.get('ai') else None
    return _run(srt, out_dir, str(req.get('mode') or 'japanese'), str(req.get('style_json') or ''),
                ai_cfg=ai_cfg, ai_report_path=str(req.get('ai_report_path') or ''),
                ai_base_dir=str(req.get('ai_base_dir') or ''),
                ai_source_name=str(req.get('ai_source_name') or ''),
                ai_debug_path=str(req.get('ai_debug_path') or ''),
                ai_global_debug_path=str(req.get('ai_global_debug_path') or ''),
                res_x=req.get('res_x', 1920))


def _strip_html_text(value):
    import html as _html
    import re as _re
    text = _re.sub(r'<[^>]*>', '', str(value or ''))
    return _html.unescape(text)


def readings(req):
    """返回整句最终注音结果，供查词助手做排序参考。

    不能只返回 Sudachi 原始 reading：例如「他」Sudachi 可能给「た」，
    但注音管线按词典/词频会输出「ほか」。这里直接解析注音 HTML。
    """
    import re as _re
    text = str(req.get('text') or '')
    out = []
    try:
        html, _count = processor.japanese_to_kana_html(text)
        pos = 0
        last = 0
        for m in _re.finditer(r'<ruby>(.*?)</ruby>', html, _re.I | _re.S):
            before = html[last:m.start()]
            plain = _strip_html_text(before)
            if plain:
                out.append({
                    'surface': plain, 'reading': plain,
                    'start': pos, 'end': pos + len(plain),
                })
                pos += len(plain)
            inner = m.group(1)
            rt = _re.search(r'<rt[^>]*>(.*?)</rt>', inner, _re.I | _re.S)
            if rt:
                surface_html = _re.sub(
                    r'<rp[^>]*>.*?</rp>', '', inner[:rt.start()],
                    flags=_re.I | _re.S)
                surface = _strip_html_text(surface_html)
                reading = _strip_html_text(rt.group(1))
                if surface:
                    out.append({
                        'surface': surface, 'reading': reading,
                        'start': pos, 'end': pos + len(surface),
                    })
                    pos += len(surface)
            last = m.end()
        tail = _strip_html_text(html[last:])
        if tail:
            out.append({
                'surface': tail, 'reading': tail,
                'start': pos, 'end': pos + len(tail),
            })
        # 解析失败或 HTML 为空时，回退 Sudachi token 读音。
        if not out:
            for token in processor.tokenizer_obj.tokenize(text, processor.mode):
                reading = token.reading_form() or ''
                if reading:
                    reading = phonetic_tool._kata_to_hira(reading)
                out.append({
                    'surface': token.surface(), 'reading': reading,
                    'start': int(token.begin()), 'end': int(token.end()),
                })
    except Exception:
        out = []
    return {'tokens': out}


for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
        cmd = str(req.get('cmd') or '')
        if cmd == 'stop':
            break
        if cmd == 'ping':
            result = {'ok': True, 'tool': str(TOOL_DIR)}
        elif cmd == 'annotate':
            result = {'ok': True, 'path': annotate(req)}
        elif cmd == 'generate':
            path = generate(req)
            result = {'ok': True, 'path': path, 'ai': getattr(processor, 'ai_status', {})}
        elif cmd == 'ai_estimate':
            result = {'ok': True, **estimate_ai(req)}
        elif cmd == 'export_ass':
            result = {'ok': True, 'files': export_ass(req)}
        elif cmd == 'export':
            result = {'ok': True, 'files': export(req)}
        elif cmd == 'layout':
            result = {'ok': True, **layout(req)}
        elif cmd == 'readings':
            result = {'ok': True, **readings(req)}
        else:
            result = {'ok': False, 'error': f'未知命令：{cmd}'}
    except Exception as exc:
        result = {'ok': False, 'error': str(exc)}
    print(json.dumps(result, ensure_ascii=False), file=_protocol, flush=True)
