# -*- coding: utf-8 -*-
"""用外部 JP_EN注音 工具生成带音标的 ASS。

不把 Sudachi / jp_dict 打进主程序：直接调用 JP_EN注音 自带的虚拟环境，
生成 _merged_actual.ass 后交给 mpv 作为独立字幕轨。
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from config.settings import app_config
from config import runtime_paths

CACHE_VERSION = '22'

_ASS_TEXT_CACHE = {}
_ASS_TEXT_LOCK = threading.Lock()
_ASS_BASE_BOUNDS_CACHE = {}


def read_ass_text(path) -> str:
    """Small read-through cache for large generated ASS files."""
    p = Path(str(path or ''))
    try:
        st = p.stat()
    except OSError:
        raise
    key = (str(p), int(st.st_mtime_ns), int(st.st_size))
    with _ASS_TEXT_LOCK:
        hit = _ASS_TEXT_CACHE.get(key)
    if hit is not None:
        return hit
    text = p.read_text(encoding='utf-8-sig', errors='replace')
    with _ASS_TEXT_LOCK:
        _ASS_TEXT_CACHE.clear()
        _ASS_TEXT_CACHE[key] = text
    return text


def _cache_ass_text(path, text: str) -> None:
    p = Path(str(path or ''))
    try:
        st = p.stat()
    except OSError:
        return
    key = (str(p), int(st.st_mtime_ns), int(st.st_size))
    with _ASS_TEXT_LOCK:
        _ASS_TEXT_CACHE.clear()
        _ASS_TEXT_CACHE[key] = text
# 常见中文/日文异体字：只用于日文原文的注音，不修改字幕文件本身。
_JP_VARIANTS = {
    '晚': '晩', '每': '毎', '强': '強', '实': '実', '变': '変',
    '读': '読', '关': '関', '图': '図', '发': '発', '经': '経',
    '气': '気', '广': '広', '铁': '鉄', '银': '銀', '门': '門',
    '问': '問', '间': '間', '鸡': '鶏', '鸟': '鳥', '马': '馬',
    '鱼': '魚', '龙': '竜', '红': '紅', '绿': '緑', '线': '線',
    '组': '組', '车': '車', '东': '東', '乐': '楽', '习': '習',
    '战': '戦', '残': '残', '杀': '殺', '爱': '愛', '恋': '恋',
}


def normalize_japanese(text):
    return ''.join(_JP_VARIANTS.get(ch, ch) for ch in str(text or ''))


READING_MAX_LEN = 64
READING_WARN_LEN = 32
_READING_FORBIDDEN = '{}|\\'


def reading_problem(text, allow_empty=False):
    """校验手动注音文本（假名/拼音/IPA 或任意文本），返回问题说明；可用返回空串。

    ASS 的 fx 行文本格式是 `{\\k1}原文|<读音`，回读时按 `{}` 和 `|` 切分并
    lstrip('!<')，所以只禁止这几个会破坏结构或回读不一致的字符。
    """
    raw = str(text or '').strip()
    if not raw:
        return '' if allow_empty else '注音不能为空'
    if len(raw) > READING_MAX_LEN:
        return f'注音太长（最多 {READING_MAX_LEN} 个字符）'
    for ch in raw:
        if ch in _READING_FORBIDDEN:
            return '注音不能包含 { } | \\ 这些字符'
        if ord(ch) < 32 or ord(ch) == 127:
            return '注音不能包含换行或控制字符'
    if raw[0] in '!<':
        return '注音不能以 ! 或 < 开头'
    return ''


def _find_target(text, target):
    """在无注音段里找目标子串：先精确匹配，失败再忽略大小写；返回 (位置, 命中原文)。"""
    text = str(text or '')
    target = str(target or '').strip()
    if not text or not target:
        return -1, ''
    pos = text.find(target)
    if pos >= 0:
        return pos, target
    pos = text.lower().find(target.lower())
    if pos < 0:
        return -1, ''
    return pos, text[pos:pos + len(target)]


def _apply_ops_inplace(segs, overrides):
    """在一行的分段列表上按顺序套用人工操作（就地修改），返回是否有改动。

    顺序：拆分/合并 → 不注音 → 子串注音 → 逐词读音修正，
    否则旧拆分里的读音会盖掉新修正，也拆不出人工子串注音。
    """
    order = {'split': 0, 'merge': 0, 'mute': 1, 'sub': 2}
    ops = [x for x in (overrides or ()) if isinstance(x, dict)]
    ops = sorted(ops, key=lambda x: order.get(
        str(x.get('op', '') or '').lower(), 3))
    changed = False
    for item in ops:
        op = str(item.get('op', 'replace') or 'replace').lower()
        if op == 'split':
            surface = str(item.get('surface', '') or '').strip()
            parts = item.get('parts')
            if not surface or not isinstance(parts, list):
                continue
            repl = []
            bad = False
            for part in parts:
                if not isinstance(part, dict):
                    bad = True
                    break
                text = str(part.get('surface', '') or '')
                reading = str(part.get('reading', '') or '').strip()
                if not text or reading_problem(reading):
                    bad = True
                    break
                repl.append({'text': text, 'reading': reading,
                             'base': None, 'ruby': None})
            if bad or not repl or ''.join(p['text'] for p in repl) != surface:
                continue
            for idx, seg in enumerate(segs):
                if seg['text'] != surface:
                    continue
                segs[idx:idx + 1] = repl
                changed = True
                break
        elif op == 'merge':
            surfaces = [str(x) for x in (item.get('parts') or [])]
            reading = str(item.get('reading', '') or '').strip()
            surface = str(item.get('surface', '') or '').strip()
            if len(surfaces) < 2 or not surface or reading_problem(reading):
                continue
            for idx in range(len(segs) - len(surfaces) + 1):
                if [s['text'] for s in segs[idx:idx + len(surfaces)]] != surfaces:
                    continue
                segs[idx:idx + len(surfaces)] = [{
                    'text': surface, 'reading': reading,
                    'base': None, 'ruby': None}]
                changed = True
                break
        elif op == 'mute':
            surface = str(item.get('surface', '') or '').strip()
            occurrence = max(1, int(item.get('occurrence', 1) or 1))
            if not surface:
                continue
            seen = 0
            for seg in segs:
                if seg['text'] != surface:
                    continue
                seen += 1
                if seen == occurrence:
                    if seg.get('reading'):
                        seg['reading'] = ''
                        changed = True
                    break
        elif op == 'sub':
            surface = str(item.get('surface', '') or '').strip()
            reading = str(item.get('reading', '') or '').strip()
            occurrence = max(1, int(item.get('occurrence', 1) or 1))
            if not surface or reading_problem(reading):
                continue
            # 已经拆出来的同名段（重复应用/修改手动读音）：直接更新读音。
            done = False
            for seg in segs:
                if seg['text'] == surface:
                    if seg.get('reading') != reading:
                        seg['reading'] = reading
                        changed = True
                    done = True
                    break
            if done:
                continue
            seen = 0
            for idx, seg in enumerate(segs):
                if seg.get('reading'):
                    continue
                pos, hit = _find_target(seg['text'], surface)
                if pos < 0:
                    continue
                seen += 1
                if seen != occurrence:
                    continue
                before = seg['text'][:pos]
                after = seg['text'][pos + len(hit):]
                repl = []
                if before:
                    repl.append({'text': before, 'reading': '',
                                 'base': None, 'ruby': None})
                repl.append({'text': hit, 'reading': reading,
                             'base': None, 'ruby': None})
                if after:
                    repl.append({'text': after, 'reading': '',
                                 'base': None, 'ruby': None})
                segs[idx:idx + 1] = repl
                changed = True
                break
        else:
            surface = str(item.get('surface', '') or '').strip()
            reading = str(item.get('reading', '') or '').strip()
            occurrence = max(1, int(item.get('occurrence', 1) or 1))
            if not surface or reading_problem(reading):
                continue
            seen = 0
            for seg in segs:
                if seg['text'] != surface:
                    continue
                seen += 1
                if seen == occurrence:
                    if seg.get('reading') != reading:
                        seg['reading'] = reading
                        changed = True
                    break
    return changed


def apply_row_ops(segs, overrides):
    """对一行的分段套用人工操作，返回是否有改动；正文不一致时回滚不写入。"""
    if not segs or not overrides:
        return False
    before = ''.join(str(s.get('text', '') or '') for s in segs)
    snapshot = [dict(s) for s in segs]
    if not _apply_ops_inplace(segs, overrides):
        return False
    after = ''.join(str(s.get('text', '') or '') for s in segs)
    if after != before:
        # 拆分/子串注音不允许改变正文；不一致整行不写，保留原 ASS。
        segs[:] = snapshot
        return False
    return True


DEFAULT_TOOL_DIR = Path.home() / 'JP_EN注音'
WORKER = r'''
import json
import os
import re
import sys
from pathlib import Path

tool_dir, srt_path, out_dir, rules_path, phonetic_mode = sys.argv[1:6]
sys.path.insert(0, tool_dir)
os.chdir(tool_dir)
import phonetic_tool

processor = phonetic_tool.SubtitleProcessor(logger=lambda s: None)
if rules_path and os.path.isfile(rules_path):
    rules = {}
    for prefix, target, suffix, reading in json.loads(
            Path(rules_path).read_text(encoding='utf-8')):
        rules.setdefault(target[0], []).append((prefix, target, suffix, reading))
    for items in rules.values():
        items.sort(key=lambda r: len(r[0]) + len(r[2]), reverse=True)
    processor.context_rules = rules
processor.process_subtitles(
    srt_path,
    output_dir=out_dir,
    export_format='\u6ce8\u97f3ass\u683c\u5f0f',
    phonetic_mode=phonetic_mode,
)
cands = sorted(
    Path(out_dir).glob('*_merged_actual.ass'),
    key=lambda p: p.stat().st_mtime,
)
if not cands:
    raise SystemExit('JP_EN 注音没有生成 _merged_actual.ass')
print(str(cands[-1]))
'''


LAYOUT_WORKER = r'''
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace as NS

tool_dir, req_path, out_path = sys.argv[1:4]
sys.path.insert(0, tool_dir)
os.chdir(tool_dir)
import kara_fx

req = json.loads(Path(req_path).read_text(encoding='utf-8'))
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
Path(out_path).write_text(
    json.dumps({'base': base, 'furi': furi}, ensure_ascii=False),
    encoding='utf-8')
'''


def tool_dir() -> Path:
    # 优先使用随程序分发的内置注音组件；不再读取用户配置的旧外部工具目录。
    exe = annotator_exe()
    if exe.is_file():
        return exe.parent
    source = Path(__file__).resolve().parents[1] / 'jp_annotator'
    if (source / 'phonetic_tool.py').is_file():
        return source
    return DEFAULT_TOOL_DIR


def tool_python(root: Path) -> Path:
    for rel in (r'.venv\Scripts\python.exe', r'venv\Scripts\python.exe'):
        p = root / rel
        if p.is_file():
            return p
    return Path('')


def validate_tool(root: Path | None = None):
    if annotator_exe().is_file():
        return True, f'无界面注音组件：{annotator_exe()}'
    root = Path(root or tool_dir())
    if not root.is_dir():
        return False, f'注音工具目录不存在：{root}'
    if not (root / 'phonetic_tool.py').is_file():
        return False, f'目录里没有 phonetic_tool.py：{root}'
    py = tool_python(root)
    if not py.is_file():
        return False, f'没有找到虚拟环境 Python：{root}\\.venv\\Scripts\\python.exe'
    if not (root / 'jp_dict.sqlite').is_file():
        return False, f'目录里没有 jp_dict.sqlite：{root}'
    return True, str(root)


RUBY_FONT_GROUPS = (
    (('思源黑体 CN Heavy', 'Source Han Sans CN Heavy'), '思源黑体 CN Heavy'),
    (('Liberation Sans Bold', 'LiberationSans-Bold'), 'Liberation Sans'),
)

_FONT_FALLBACK = False


def set_font_fallback(value=True):
    global _FONT_FALLBACK
    _FONT_FALLBACK = bool(value)


def font_fallback():
    return _FONT_FALLBACK


def _font_names_installed():
    names = set()
    if os.name != 'nt':
        return None
    try:
        import winreg
    except Exception:
        return None
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            key = winreg.OpenKey(
                hive, r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts')
            i = 0
            while True:
                try:
                    name, value, _kind = winreg.EnumValue(key, i)
                except OSError:
                    break
                names.add(str(name).lower())
                names.add(str(value).lower())
                i += 1
            winreg.CloseKey(key)
        except OSError:
            continue
    return names


def validate_fonts():
    """生成前检查 ASS 需要的思源字体；返回 (ok, detail)。"""
    if _FONT_FALLBACK:
        return True, ''
    names = _font_names_installed()
    if names is None:
        return True, ''
    missing = []
    for aliases, label in RUBY_FONT_GROUPS:
        if not any(alias.lower() in name for alias in aliases for name in names):
            missing.append(label)
    if not missing:
        return True, ''
    rel = Path('tools') / 'JP_ANNOTATOR' / '字体'
    detail = (
        "缺少注音字体：\n" + "\n".join(missing) +
        "\n\n请先安装分发字体：\n"
        f"{rel / 'SourceHanSansCN-Heavy.otf'}\n"
        f"{rel / 'LiberationSans-Bold.ttf'}\n\n"
        "可在 设置 → 音标 点“安装字体”，或点击当前弹窗[安装字体]或[打开字体目录]手动安装，安装好后重启软件。")
    return False, detail


def detect_phonetic_mode(entries, language='auto'):
    """按原文自动选择，或使用显式语言 auto/ja/zh/en。"""
    language = str(language or 'auto').lower()
    if language in ('ja', 'japanese'):
        return 'japanese'
    if language in ('zh', 'chinese'):
        return 'chinese'
    if language in ('en', 'english'):
        return 'english'
    text = ''.join(
        str(e.get('primary', '') or str(e.get('text', '') or '').split('\n', 1)[0])
        for e in entries or ())
    # 不能只看“有没有中文/英文字符”：中文字幕组片头只有几行，
    # 却会把整部英文片判成中文，导致英文行没有音标。
    # 按原文行的字符占比判断；译文不参与（上面只取第一行）。
    kana = len(re.findall(r'[\u3040-\u30ff]', text))
    han = len(re.findall(r'[\u4e00-\u9fff]', text))
    latin = len(re.findall(r'[A-Za-z]', text))
    if kana:
        return 'japanese'
    if han and latin:
        # 英文为主时拉丁字母通常多于汉字；少量中文片头/人名不应改语言。
        return 'english' if latin > han else 'chinese'
    if han:
        return 'chinese'
    if latin:
        return 'english'
    return 'japanese'


_STYLE_OVERRIDE = ''


def set_style_override(path):
    global _STYLE_OVERRIDE
    _STYLE_OVERRIDE = str(path or '')


def clear_style_override():
    global _STYLE_OVERRIDE
    _STYLE_OVERRIDE = ''


def preview_style_path():
    base = os.environ.get('TEMP') or tempfile.gettempdir()
    return Path(base) / 'SubtitleLearn' / 'ass_style_preview.json'


def user_style_path() -> Path:
    base = os.environ.get('LOCALAPPDATA') or os.environ.get('APPDATA') or tempfile.gettempdir()
    return Path(base) / 'SubtitleLearn' / 'ass_style.json'


def default_style_path() -> Path:
    exe = annotator_exe()
    if exe.is_file():
        p = exe.parent / 'ass_style.json'
        if p.is_file():
            return p
    source = Path(__file__).resolve().parents[1] / 'jp_annotator' / 'ass_style.json'
    if source.is_file():
        return source
    return Path('')


def load_style_dict(path=None):
    import re as _re
    p = Path(path) if path else default_style_path()
    if not p or not p.is_file():
        return {}
    text = p.read_text(encoding='utf-8-sig')
    text = _re.sub(r'(?m)^\s*//.*$', '', text)
    try:
        data = json.loads(text)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def merged_style_dict():
    """默认样式 + 用户样式合并；避免只写 offset_y 时把默认字体/字号盖掉。"""
    data = load_style_dict(default_style_path())
    user = load_style_dict(user_style_path())
    for key, value in (user or {}).items():
        if isinstance(value, dict) and isinstance(data.get(key), dict):
            data[key].update(value)
        else:
            data[key] = value
    return data


def save_user_style(data):
    p = user_style_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n',
                 encoding='utf-8')


def save_preview_style(data):
    p = preview_style_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n',
                 encoding='utf-8')
    return p


def reset_user_style():
    p = user_style_path()
    try:
        if p.is_file():
            p.unlink()
    except OSError:
        pass


def style_signature() -> str:
    import hashlib
    h = hashlib.sha256()
    override = Path(_STYLE_OVERRIDE) if _STYLE_OVERRIDE else None
    for p in (default_style_path(), user_style_path(), override):
        try:
            if p and p.is_file():
                h.update(p.read_bytes())
        except OSError:
            pass
    return h.hexdigest()[:16]


def active_style_path() -> str:
    p = Path(_STYLE_OVERRIDE) if _STYLE_OVERRIDE else user_style_path()
    return str(p) if p and p.is_file() else ''


def ass_play_res_y(path='') -> int:
    """读取 ASS 的 PlayResY；读不到时按 1080 处理。"""
    try:
        p = Path(str(path or ''))
        if not p.is_file():
            return 1080
        for line in read_ass_text(path).splitlines()[:80]:
            if line.startswith('PlayResY:'):
                return max(240, int(float(line.split(':', 1)[1].strip())))
    except Exception:
        pass
    return 1080


def ass_offset_limits(path='') -> tuple[int, int]:
    """ASS 整体偏移范围：允许从画布顶部移到底部，反之亦然。"""
    res_y = ass_play_res_y(path)
    limit = max(300, res_y)
    # 1080p 时约为 -1080 ~ +1080；720p 时约为 -720 ~ +720。
    return -limit, limit


def ass_safe_offset_info(path='', applied_offset=0) -> tuple[int, int, bool]:
    """按 ASS 实际台词块计算安全偏移范围（正数向上）。

    返回 (offset_min, offset_max, feasible)。feasible=False 表示字幕块
    本身高于安全区，数学上无法全部放进画面。
    """
    import re as _re
    res_y = ass_play_res_y(path)
    top_safe = max(24, int(round(res_y * 0.05)))
    bottom_safe = 40
    try:
        applied = int(round(float(applied_offset or 0)))
    except (TypeError, ValueError):
        applied = 0
    cache_key = str(path or '')
    with _ASS_TEXT_LOCK:
        bounds_hit = _ASS_BASE_BOUNDS_CACHE.get(cache_key)
    if bounds_hit is not None:
        base_top, base_bottom = bounds_hit
    else:
        styles = {}
        tops = []
        bottoms = []
        try:
            text = read_ass_text(path)
        except Exception:
            return -res_y, res_y, True
        for line in text.splitlines():
            if line.startswith('Style:'):
                parts = line.split(',')
                if len(parts) >= 3:
                    try:
                        styles[parts[0][6:].strip()] = max(1.0, float(parts[2]))
                    except (TypeError, ValueError):
                        pass
                continue
            if not line.startswith('Dialogue:'):
                continue
            m = _re.search(r'\\pos\(([-0-9.]+),([-0-9.]+)\)', line)
            if not m:
                continue
            try:
                y = float(m.group(2))
            except (TypeError, ValueError):
                continue
            head = line.split(',', 9)
            if len(head) < 4:
                continue
            style_name = head[3].strip()
            size = styles.get(style_name, 40.0)
            an_m = _re.search(r'\\an(\d)', line)
            an = int(an_m.group(1)) if an_m else 5
            if an in (1, 2, 3):
                top, bottom = y - size, y
            elif an in (7, 8, 9):
                top, bottom = y, y + size
            else:
                top, bottom = y - size * 0.6, y + size * 0.6
            tops.append(top + applied)
            bottoms.append(bottom + applied)
        if not tops:
            return -res_y, res_y, True
        base_top = min(tops) - 8
        base_bottom = max(bottoms) + 8
        with _ASS_TEXT_LOCK:
            _ASS_BASE_BOUNDS_CACHE[cache_key] = (base_top, base_bottom)
    off_min = int(round(base_bottom - (res_y - bottom_safe)))
    off_max = int(round(base_top - top_safe))
    if off_min > off_max:
        return 0, 0, False
    return off_min, off_max, True


def ass_safe_offset_limits(path='', applied_offset=0) -> tuple[int, int]:
    lo, hi, feasible = ass_safe_offset_info(path, applied_offset)
    if not feasible:
        return 0, 0
    return lo, hi


def style_offset_y() -> int:
    """ASS 整体垂直偏移（px，正数向上）。"""
    for path in (active_style_path(), default_style_path()):
        if not path:
            continue
        try:
            data = load_style_dict(path)
            raw = data.get('offset_y', 0)
            return max(-3000, min(3000, int(round(float(raw)))))
        except Exception:
            continue
    return 0


def srt_markup_to_ass(text: str) -> str:
    """把 SRT 常见的 HTML 标签转成 ASS 覆盖标签，仅用于播放副本。"""
    s = str(text or '')
    s = re.sub(r'(?i)<br\s*/?>', r'\\N', s)
    s = re.sub(r'(?i)</i\s*>', r'{\\i0}', s)
    s = re.sub(r'(?i)<i(?:\s[^>]*)?>', r'{\\i1}', s)
    s = re.sub(r'(?i)</b\s*>', r'{\\b0}', s)
    s = re.sub(r'(?i)<b(?:\s[^>]*)?>', r'{\\b1}', s)
    s = re.sub(r'(?i)</u\s*>', r'{\\u0}', s)
    s = re.sub(r'(?i)<u(?:\s[^>]*)?>', r'{\\u1}', s)
    s = re.sub(r'(?i)</?font(?:\s[^>]*)?>', '', s)
    s = re.sub(r'<[^>]+>', '', s)
    return s


_ASS_POS_RE = re.compile(
    r'\\pos\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)')
_ASS_MOVE_RE = re.compile(
    r'\\move\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,'
    r'\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)')


def ass_res_x(path) -> int:
    """读取 ASS 的 PlayResX；读不到返回 0。"""
    try:
        with Path(path).open('r', encoding='utf-8-sig', errors='replace') as f:
            for line in f:
                if line.startswith('PlayResX:'):
                    try:
                        return int(float(line.split(':', 1)[1].strip()))
                    except (TypeError, ValueError):
                        return 0
    except OSError:
        pass
    return 0


def _fmt_ass_num(value):
    if abs(value - round(value)) < 1e-6:
        return str(int(round(value)))
    return ('%.3f' % value).rstrip('0').rstrip('.')


def ensure_ass_res_x(path, expected, log=None) -> bool:
    """确保 ASS 画布宽度符合视频比例；旧外部注音工具固定写 1920 时修正。

    注音工具是按 PlayRes 画布生成逐词 \\pos 的。若实际视频不是 16:9，
    但旧工具仍写 PlayResX: 1920，播放器会把 x 坐标压/拉，出现单词粘连
    或大空隙。这里把事件 x 坐标等比缩放到目标画布，并修正文件头。
    返回 True 表示文件可用（可能已修正），False 表示无法处理。
    """
    p = Path(path)
    expected = int(expected or 0)
    if expected <= 0 or not p.is_file():
        return expected <= 0
    current = ass_res_x(p)
    if current <= 0:
        return False
    if current == expected:
        return True
    factor = expected / float(current)
    try:
        text = p.read_text(encoding='utf-8-sig', errors='replace')
    except OSError:
        return False

    def scale_x(raw):
        return _fmt_ass_num(float(raw) * factor)

    out = []
    changed = 0
    for line in text.splitlines():
        if line.startswith(('Dialogue:', 'Comment:')):
            def pos_sub(m):
                return '\\pos(%s,%s)' % (scale_x(m.group(1)), m.group(2))
            def move_sub(m):
                return '\\move(%s,%s,%s,%s)' % (
                    scale_x(m.group(1)), m.group(2),
                    scale_x(m.group(3)), m.group(4))
            new = _ASS_POS_RE.sub(pos_sub, line)
            new = _ASS_MOVE_RE.sub(move_sub, new)
            if new != line:
                changed += 1
            line = new
        elif line.startswith('PlayResX:'):
            line = 'PlayResX: %d' % expected
        out.append(line)
    if changed == 0 and current == expected:
        return True
    try:
        p.write_text('\n'.join(out) + '\n', encoding='utf-8-sig')
    except OSError:
        return False
    if log:
        log('音标：PlayResX %d -> %d（修正画布比例，事件 %d 条）'
            % (current, expected, changed))
    return True


def _add_translation_positions(path):
    """给没有 \\pos 的译文行补上显式位置。

    译文原来是靠 Default_ZH 样式的 MarginV 定位；当用户想把整块字幕
    继续往下移出画面时，MarginV 不能低于 0，译文就会卡在底边。
    这里把译文的当前位置转成 \\an + \\pos，之后就能和原文/注音
    一样任意上下平移。
    """
    p = Path(path)
    try:
        lines = p.read_text(encoding='utf-8-sig').splitlines()
    except OSError:
        return
    res_x, res_y = 1920, 1080
    for line in lines:
        if line.startswith('PlayResX:'):
            try:
                res_x = int(float(line.split(':', 1)[1].strip()))
            except ValueError:
                pass
        elif line.startswith('PlayResY:'):
            try:
                res_y = int(float(line.split(':', 1)[1].strip()))
            except ValueError:
                pass
    styles = {}
    for line in lines:
        if not line.startswith('Style:'):
            continue
        fields = line.partition(':')[2].lstrip().split(',')
        if len(fields) < 22:
            continue
        try:
            styles[fields[0].strip()] = {
                'align': int(fields[18]),
                'ml': int(fields[19]),
                'mr': int(fields[20]),
                'mv': int(fields[21]),
            }
        except (TypeError, ValueError):
            continue
    out = []
    changed = 0
    for line in lines:
        if not line.startswith('Dialogue:'):
            out.append(line)
            continue
        parts = line.split(',', 9)
        if len(parts) < 10 or 'ZH' not in parts[3].upper():
            out.append(line)
            continue
        body = parts[9]
        if re.search(r'\\pos\(', body):
            out.append(line)
            continue
        st = styles.get(parts[3].strip())
        if not st:
            out.append(line)
            continue
        a = st['align']
        if a in (1, 4, 7):
            x = st['ml']
        elif a in (3, 6, 9):
            x = res_x - st['mr']
        else:
            x = res_x // 2
        if a in (1, 2, 3):
            y = res_y - st['mv']
        elif a in (7, 8, 9):
            y = st['mv']
        else:
            y = res_y // 2
        parts[9] = f'{{\\an{a}\\pos({x},{y})}}' + body
        out.append(','.join(parts))
        changed += 1
    if changed:
        p.write_text('\n'.join(out) + '\n', encoding='utf-8-sig')


def _shift_ass_y(path, offset: int):
    """把已生成 ASS 里所有 \\pos/\\move 的 y 坐标统一平移。

    译文行在 _add_translation_positions() 里已经补成显式 \\pos，
    因此原文、注音、译文都可以用同一套坐标平移。
    """
    offset = int(offset)
    if not offset:
        return
    p = Path(path)
    try:
        text = read_ass_text(path)
    except OSError:
        return
    pos_re = re.compile(r'\\pos\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)')
    move_re = re.compile(
        r'\\move\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,'
        r'\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)')

    def fmt(v):
        f = float(v) - offset
        if abs(f - round(f)) < 1e-6:
            return str(int(round(f)))
        return f'{f:.3f}'.rstrip('0').rstrip('.')

    out = []
    for line in text.splitlines():
        if line.startswith('Dialogue:'):
            line = pos_re.sub(lambda m: f'\\pos({m.group(1)},{fmt(m.group(2))})', line)
            line = move_re.sub(
                lambda m: f'\\move({m.group(1)},{fmt(m.group(2))},{m.group(3)},{fmt(m.group(4))})',
                line)
        out.append(line)
    new_text = '\n'.join(out) + '\n'
    p.write_text(new_text, encoding='utf-8-sig')
    _cache_ass_text(path, new_text)


def rules_signature(base_dir='') -> str:
    """规则文件内容指纹：改/删 context_rules 或 ai_veto 后必须换音标缓存。"""
    if not base_dir:
        try:
            from core import ruby_ai_state
            base_dir = str(ruby_ai_state.ai_dir())
        except Exception:
            base_dir = ''
    h = hashlib.sha256()
    for name in ('context_rules.txt', 'ai_veto.txt'):
        h.update(name.encode('utf-8'))
        try:
            p = Path(base_dir) / name
            if p.is_file():
                h.update(p.read_bytes())
            else:
                h.update(b'<missing>')
        except OSError:
            h.update(b'<error>')
    return h.hexdigest()[:16]


def make_key(entries, overrides=None, language='auto', rules_sig=None, res_x=None) -> str:
    """音标只依赖原文和人工修正；时间和译文都增量替换，不触发重算。
    规则文件内容也进 key：改/删规则后旧缓存不能继续冒充新结果。"""
    if rules_sig is None:
        rules_sig = rules_signature()
    payload = []
    mode = detect_phonetic_mode(entries, language)
    for e in entries or ():
        primary = str(e.get('primary', '') or e.get('text', '') or '')
        if mode == 'japanese':
            primary = normalize_japanese(primary)
        payload.append([primary])
    raw = json.dumps([mode, payload, overrides or []], ensure_ascii=False,
                     separators=(',', ':'))
    raw += '|' + str(tool_dir()) + '|v' + CACHE_VERSION + '|style:' + style_signature()
    raw += '|rules:' + str(rules_sig or '') + '|res:' + str(int(res_x or 1920))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]


def cache_path(entries, overrides=None, language='auto', rules_sig=None, res_x=None) -> Path:
    root = runtime_paths.ruby_dir()
    return root / (make_key(entries, overrides, language, rules_sig, res_x) + '.ass')


_JP_WORKER_LOCK = threading.Lock()
_JP_WORKER = None


def _jp_worker_stop():
    _headless_stop()
    global _JP_WORKER
    proc = _JP_WORKER
    _JP_WORKER = None
    if proc is None:
        return
    try:
        if proc.stdin:
            proc.stdin.close()
        proc.terminate()
    except Exception:
        pass


atexit.register(_jp_worker_stop)


def _jp_worker_start():
    global _JP_WORKER
    if _JP_WORKER is not None and _JP_WORKER.poll() is None:
        return _JP_WORKER
    root = tool_dir()
    py = tool_python(root)
    script = Path(__file__).with_name('jp_worker.py')
    if not py or not py.is_file() or not script.is_file():
        raise RuntimeError('没有可用的常驻注音 worker')
    flags = 0
    if os.name == 'nt':
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    proc = subprocess.Popen(
        [str(py), str(script), str(root)],
        cwd=str(root), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
        errors='replace', bufsize=1, creationflags=flags)
    _JP_WORKER = proc
    return proc


_JP_HEADLESS_LOCK = threading.Lock()
_JP_HEADLESS = None


def annotator_exe():
    """返回无界面注音附件 exe；没有则返回空。"""
    try:
        exe_dir = Path(sys.executable).resolve().parent
    except Exception:
        exe_dir = Path('')
    app_root = Path(__file__).resolve().parents[2]
    source_app = Path(__file__).resolve().parents[1]
    for base in (exe_dir, source_app, app_root, source_app / 'tools',
                 source_app / 'dist' / 'SubtitleLearn'):
        for rel in (r'tools\JP_ANNOTATOR\JP_ANNOTATOR.exe',
                    r'JP_ANNOTATOR\JP_ANNOTATOR.exe'):
            p = base / rel
            if p.is_file():
                return p
    return Path('')


def _headless_start():
    exe = annotator_exe()
    if not exe.is_file():
        return None
    global _JP_HEADLESS
    if _JP_HEADLESS is not None and _JP_HEADLESS.poll() is None:
        return _JP_HEADLESS
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
    _JP_HEADLESS = subprocess.Popen(
        [str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
        errors='replace', bufsize=1, creationflags=flags)
    return _JP_HEADLESS


def _headless_request(req, timeout=None):
    global _JP_HEADLESS
    cmd = str((req or {}).get('cmd') or '')
    if timeout is None:
        timeout = {'ai_estimate': 90, 'generate': 900,
                   'readings': 30}.get(cmd, 120)
    with _JP_HEADLESS_LOCK:
        proc = _headless_start()
        if proc is None:
            raise RuntimeError('未找到无界面注音组件')
        if proc.stdin is None or proc.stdout is None:
            raise RuntimeError('注音组件管道不可用')
        proc.stdin.write(json.dumps(req, ensure_ascii=False) + '\n')
        proc.stdin.flush()
        # readline 本身没有超时：组件卡死时主线程会永远等结果，
        # 表现为状态栏一直停在“正在生成/正在检查”。放到线程里等并计时。
        got = queue.Queue(maxsize=1)

        def _reader():
            try:
                got.put(proc.stdout.readline())
            except Exception:
                got.put('')

        threading.Thread(target=_reader, daemon=True).start()
        try:
            line = got.get(timeout=max(1, int(timeout)))
        except queue.Empty:
            try:
                proc.kill()
            except Exception:
                pass
            _JP_HEADLESS = None
            raise RuntimeError(f'注音组件超时（{int(timeout)} 秒无响应）')
        if not line:
            try:
                proc.kill()
            except Exception:
                pass
            _JP_HEADLESS = None
            raise RuntimeError('注音组件无响应')
        result = json.loads(line)
        if not result.get('ok'):
            raise RuntimeError(result.get('error') or '注音失败')
        return result


def sentence_readings(text: str) -> list:
    """用常驻 JP 注音组件对整句做 Sudachi 分词，返回 token 读音。

    只读取，不生成 ASS；查词助手用于 MDX 同形词条排序。
    """
    text = str(text or '')
    if not text:
        return []
    try:
        result = _headless_request({'cmd': 'readings', 'text': text})
        tokens = result.get('tokens') if isinstance(result, dict) else None
        return tokens if isinstance(tokens, list) else []
    except Exception:
        return []


def _headless_stop():
    global _JP_HEADLESS
    with _JP_HEADLESS_LOCK:
        proc = _JP_HEADLESS
        _JP_HEADLESS = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.write('{"cmd":"stop"}\n')
                proc.stdin.flush()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def annotate_one(entry, log=None, mode=None, ai_base_dir=''):
    """常驻 worker 注一行；不负责人工覆盖排版。"""
    root = tool_dir()
    mode = mode or detect_phonetic_mode([entry])
    if annotator_exe().is_file():
        secondary = str(entry.get('secondary', '') or '')
        text = str(entry.get('primary', '') or entry.get('text', '') or '')
        if secondary:
            text = text + '\n' + secondary
        return _headless_request({
            'cmd': 'annotate', 'start': float(entry.get('start', 0)),
            'end': float(entry.get('end', 0)), 'text': text, 'mode': mode,
            'style_json': active_style_path(),
            'ai_base_dir': str(ai_base_dir or '')})['path']
    text = str(entry.get('primary', '') or entry.get('text', '') or '')
    secondary = str(entry.get('secondary', '') or '')
    if secondary:
        text = text + '\n' + secondary
    req = {'cmd': 'annotate', 'start': float(entry.get('start', 0)),
           'end': float(entry.get('end', 0)), 'text': text, 'mode': mode}
    with _JP_WORKER_LOCK:
        proc = _jp_worker_start()
        if proc.stdin is None or proc.stdout is None:
            raise RuntimeError('常驻注音 worker 管道不可用')
        proc.stdin.write(json.dumps(req, ensure_ascii=False) + '\n')
        proc.stdin.flush()
        line = proc.stdout.readline()
    if not line:
        raise RuntimeError('常驻注音 worker 无响应')
    result = json.loads(line)
    if not result.get('ok'):
        raise RuntimeError(result.get('error') or '注音失败')
    return result.get('path')


def prewarm_worker():
    """后台预热常驻注音进程，避免第一次合并/新增时等启动。"""
    try:
        if annotator_exe().is_file():
            _headless_start()
            return
        with _JP_WORKER_LOCK:
            _jp_worker_start()
    except Exception:
        pass


def generate_one(entry, overrides=None, log=None, language='auto', ai_base_dir=''):
    """单行注音：优先常驻 worker，失败回退到一次性 generate。"""
    try:
        fonts_ok, fonts_detail = validate_fonts()
        if not fonts_ok:
            return {'ok': False, 'error': fonts_detail}
        mode = detect_phonetic_mode([entry], language)
        raw = annotate_one(entry, log=log, mode=mode, ai_base_dir=ai_base_dir)
        work = Path(tempfile.mkdtemp(prefix='vsa_one_'))
        path = work / 'row.ass'
        shutil.copyfile(raw, path)
        if overrides:
            aligned = align_overrides([entry], overrides, mode)
            apply_overrides(str(path), aligned, tool_dir(), mode)
        canonicalize_events(str(path))
        _add_translation_positions(path)
        _shift_ass_y(path, style_offset_y())
        return {'ok': True, 'path': str(path), 'one': True}
    except Exception as exc:
        if log:
            log(f'常驻 worker 不可用，回退单次生成: {exc}')
        return generate([entry], overrides, log=log, language=language,
                        ai_base_dir=ai_base_dir)


def _write_input_srt(path: Path, entries, mode='japanese') -> int:
    from core import srt_io
    rows = []
    for e in entries or ():
        text = str(e.get('primary', '') or e.get('text', '') or '').strip()
        if mode == 'japanese':
            text = normalize_japanese(text)
        if not text:
            continue
        # JP 结构校验要求每个块行数一致；译文单独 sync 回去，避免混合单/双语块报错。
        rows.append({'start': float(e.get('start', 0.0)),
                     'end': float(e.get('end', 0.0)),
                     'text': text})
    if not rows:
        return 0
    srt_io.write_srt(str(path), rows, 'utf-8-sig', '\n', backup=False)
    return len(rows)


def _build_rules(entries, overrides, mode='japanese'):
    if mode != 'japanese':
        return []
    by_time = {}
    for e in entries or ():
        key = (round(float(e.get('start', 0.0)), 3),
               round(float(e.get('end', 0.0)), 3))
        by_time[key] = str(e.get('primary', '') or e.get('text', '') or '')
    rules = []
    for item in overrides or ():
        if not isinstance(item, dict):
            continue
        try:
            key = (round(float(item.get('start', 0.0)), 3),
                   round(float(item.get('end', 0.0)), 3))
        except (TypeError, ValueError):
            continue
        line = by_time.get(key, '')
        surface = str(item.get('surface', '') or '')
        reading = str(item.get('reading', '') or '')
        if not line or not surface or not reading or surface not in line:
            continue
        occurrence = int(item.get('occurrence', 1) or 1)
        pos = -1
        for _ in range(max(1, occurrence)):
            pos = line.find(surface, pos + 1)
            if pos < 0:
                break
        if pos < 0:
            pos = line.find(surface)
        if pos < 0:
            continue
        prefix = line[:pos]
        suffix = line[pos + len(surface):]
        rules.append([prefix, surface, suffix, reading])
    return rules


def _clean_ass(path: Path):
    """去掉 JP 工具给“没有译文”时写入的纯数字占位译文行。"""
    try:
        lines = path.read_text(encoding='utf-8-sig', errors='replace').splitlines()
    except Exception:
        return
    out = []
    for line in lines:
        if line.startswith('Dialogue:'):
            parts = line.split(',', 9)
            if (len(parts) >= 10 and 'ZH' in parts[3]
                    and parts[9].strip().isdigit()):
                continue
        out.append(line)
    try:
        path.write_text('\n'.join(out) + '\n', encoding='utf-8')
    except Exception:
        pass


EXPORT_FORMATS = {
    'HTML': '注音html格式',
    'DOCX': '注音docx格式',
    '第一语言纯文本': '第一语言纯文本',
    '第二语言纯文本': '第二语言纯文本',
    '纯时间轴': '纯时间轴',
    '全部格式': '全部格式导出',
    'ASS': 'ASS',
    '第一语言SRT': '第一语言SRT',
    '第二语言SRT': '第二语言SRT',
}


def _export_request(req, timeout=180):
    """导出用一次性 worker，带超时；避免常驻 worker 卡住整个导出窗口。"""
    exe = annotator_exe()
    if not exe.is_file():
        raise RuntimeError('未找到无界面注音组件')
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
    proc = subprocess.Popen(
        [str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, encoding='utf-8',
        errors='replace', creationflags=flags)
    payload = json.dumps(req, ensure_ascii=False) + '\n' + '{"cmd":"stop"}\n'
    try:
        out, err = proc.communicate(payload, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except Exception:
            pass
        raise RuntimeError(f'导出超时（{timeout} 秒）')
    lines = [ln.strip() for ln in (out or '').splitlines() if ln.strip()]
    if not lines:
        raise RuntimeError((err or '注音组件没有返回结果')[-500:])
    try:
        result = json.loads(lines[-1])
    except Exception:
        raise RuntimeError((err or out or '注音组件返回格式错误')[-500:])
    if not result.get('ok'):
        raise RuntimeError(result.get('error') or '导出失败')
    return result


_WIN_RESERVED = {'CON', 'PRN', 'AUX', 'NUL', 'COM1', 'COM2', 'COM3', 'COM4',
                 'COM5', 'COM6', 'COM7', 'COM8', 'COM9', 'LPT1', 'LPT2',
                 'LPT3', 'LPT4', 'LPT5', 'LPT6', 'LPT7', 'LPT8', 'LPT9'}


def safe_export_stem(stem):
    name = str(stem or '').strip()
    name = os.path.basename(name)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name)
    name = name.rstrip(' .')
    if not name:
        name = 'subtitle'
    if name.upper() in _WIN_RESERVED:
        name = '_' + name
    return name[:80]


def _write_export_srt(path, entries, mode='japanese'):
    """导出需要结构一致：有译文时全部写两行，没有则全部一行。"""
    has_secondary = any(
        str(e.get('secondary', '') or '').strip()
        or '\n' in str(e.get('primary', '') or e.get('text', '') or '')
        for e in entries or ())
    blocks = []
    for e in entries or ():
        raw = str(e.get('primary', '') or e.get('text', '') or '')
        primary, _sep, rest = raw.partition('\n')
        primary = primary.strip()
        if not primary:
            continue
        secondary = str(e.get('secondary', '') or rest or '').strip()
        text = primary + ('\n' + secondary if has_secondary else '')
        blocks.append((float(e.get('start', 0) or 0), float(e.get('end', 0) or 0), text))
    lines = []
    for i, (start, end, text) in enumerate(blocks, 1):
        def _t(v):
            ms = int(round(max(0.0, v) * 1000))
            h, rem = divmod(ms, 3600000); m, rem = divmod(rem, 60000); s, ms = divmod(rem, 1000)
            return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'
        lines.append(f'{i}\n{_t(start)} --> {_t(end)}\n{text}\n')
    Path(path).write_text('\n'.join(lines), encoding='utf-8-sig')


def _clean_srt_ass_controls(path):
    p = Path(path)
    try:
        text = p.read_text(encoding='utf-8-sig', errors='replace')
    except OSError:
        return
    cleaned = re.sub(r'\{[^}]*\}', '', text)
    if cleaned != text:
        p.write_text(cleaned, encoding='utf-8-sig')


def _write_mono_srt(path, entries, which='primary'):
    lines = []
    for i, e in enumerate(entries or (), 1):
        raw = str(e.get('primary', '') or e.get('text', '') or '')
        primary, _sep, rest = raw.partition('\n')
        secondary = str(e.get('secondary', '') or rest or '')
        text = primary if which == 'primary' else secondary
        # 单语 SRT 只导出纯文本，避免把 ASS 的 {\an2\pos(...)} 带出去。
        text = re.sub(r'\{[^}]*\}', '', str(text))
        def _t(v):
            ms = int(round(max(0.0, float(v or 0)) * 1000))
            h, rem = divmod(ms, 3600000); m, rem = divmod(rem, 60000); sec, ms = divmod(rem, 1000)
            return f'{h:02d}:{m:02d}:{sec:02d},{ms:03d}'
        lines.append(f'{i}\n{_t(e.get("start"))} --> {_t(e.get("end"))}\n{str(text).strip()}\n')
    Path(path).write_text('\n'.join(lines), encoding='utf-8-sig')


def export_files(entries, export_format, out_dir, language='auto', stem='', log=None, preferred_ass=''):
    exe = annotator_exe()
    if not exe.is_file():
        raise RuntimeError('未找到无界面注音组件')
    entries = [dict(e) for e in (entries or ())]
    if not entries:
        raise RuntimeError('没有可导出的字幕')
    if log:
        log(f'导出开始 format={export_format} entries={len(entries)} language={language}')
    work = Path(tempfile.mkdtemp(prefix='vsa_export_'))
    try:
        srt = work / (safe_export_stem(stem) + '.srt')
        _write_export_srt(srt, entries)
        mode = detect_phonetic_mode(entries, language)
        if log:
            log(f'导出模式 mode={mode} stem={safe_export_stem(stem)}')
        fmt = EXPORT_FORMATS.get(export_format, export_format)
        if preferred_ass and Path(preferred_ass).is_file():
            try:
                ass_text = Path(preferred_ass).read_text(encoding='utf-8-sig', errors='replace')
                if 'karaoke' in ass_text:
                    if log:
                        log(f'导出源：校对版 ASS {preferred_ass}')
                    result = _export_request({'cmd': 'export_ass',
                                              'ass': str(preferred_ass),
                                              'title': safe_export_stem(stem),
                                              'format': fmt, 'mode': mode})
                    files = [Path(x) for x in (result.get('files') or []) if Path(x).is_file()]
                    copied = []
                    for src in files:
                        dst = Path(out_dir) / src.name
                        base, ext, n = dst.stem, dst.suffix, 1
                        while dst.exists():
                            dst = Path(out_dir) / f'{base}_{n}{ext}'; n += 1
                        shutil.copy2(src, dst)
                        if Path(dst).suffix.lower() == '.srt':
                            _clean_srt_ass_controls(dst)
                        copied.append(str(dst))
                    if log:
                        log(f'导出完成 files={len(copied)} source=校对版ASS')
                    return copied
            except Exception as exc:
                if log:
                    log(f'校对版 ASS 导出失败，回退自动注音: {exc!r}')
        if str(fmt).endswith('SRT'):
            suffix = '_jp.srt' if str(fmt).startswith('第一语言') else '_zh.srt'
            target = Path(out_dir) / (safe_export_stem(stem) + suffix)
            target.parent.mkdir(parents=True, exist_ok=True)
            _write_mono_srt(target, entries,
                            'primary' if str(fmt).startswith('第一语言') else 'secondary')
            if log:
                log(f'导出完成 files=1 source=entries(fallback) {target.name}')
            return [str(target)]
        auto_fmt = '注音ass格式' if fmt == 'ASS' else fmt
        req = {'cmd': 'export', 'srt': str(srt),
               'format': auto_fmt,
               'mode': mode, 'style_json': active_style_path()}
        result = _export_request(req)
        files = [Path(x) for x in (result.get('files') or []) if Path(x).is_file()]
        if not files:
            raise RuntimeError('导出没有生成文件')
        target_dir = Path(out_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        copied = []
        for src in files:
            dst = target_dir / src.name
            base = dst.stem; ext = dst.suffix; n = 1
            while dst.exists():
                dst = target_dir / f'{base}_{n}{ext}'; n += 1
            shutil.copy2(src, dst)
            copied.append(str(dst))
        if log:
            for f in copied:
                try:
                    if f.lower().endswith('.html'):
                        n = Path(f).read_text(encoding='utf-8', errors='replace').count('<ruby>')
                        log(f'导出检查 HTML ruby={n} file={Path(f).name}')
                    elif f.lower().endswith('.docx'):
                        import zipfile
                        with zipfile.ZipFile(f) as z:
                            x = z.read('word/document.xml').decode('utf-8', 'replace')
                        n = x.count('<w:ruby') + x.count('<ruby')
                        log(f'导出检查 DOCX ruby={n} file={Path(f).name}')
                    elif f.lower().endswith('.ass'):
                        n = Path(f).read_text(encoding='utf-8-sig', errors='replace').count('|<')
                        log(f'导出检查 ASS readings={n} file={Path(f).name}')
                except Exception as exc:
                    log(f'导出检查失败 {Path(f).name}: {exc}')
        return copied
    finally:
        shutil.rmtree(work, ignore_errors=True)


def estimate_ai(entries, ai_cfg, language='auto', ai_base_dir='', log=None):
    """仅预检 AI 请求数：不生成缓存，不联网。返回 {ok,count,model,error}。"""
    mode = detect_phonetic_mode(entries, language)
    if mode != 'japanese':
        return {'ok': False, 'count': 0, 'model': '', 'error': '只有日语模式支持 AI 注音'}
    if not annotator_exe().is_file():
        return {'ok': False, 'count': 0, 'model': '', 'error': '缺少无界面注音组件'}
    work = Path(tempfile.mkdtemp(prefix='vsa_ai_est_'))
    try:
        inp = work / 'input.srt'
        _write_input_srt(inp, entries, mode)
        req = {'cmd': 'ai_estimate', 'srt': str(inp), 'ai': ai_cfg,
               'ai_base_dir': str(ai_base_dir or '')}
        result = _headless_request(req)
        return {'ok': True, 'count': int(result.get('count') or 0),
                'model': str(result.get('model') or '')}
    except Exception as exc:
        if log:
            log(f'AI 预检失败: {exc}')
        return {'ok': False, 'count': 0, 'model': '', 'error': str(exc)[:500]}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def generate(entries, overrides=None, log=None, language='auto',
             ai_cfg=None, ai_report_path='', ai_base_dir='', ai_source_name='',
             ai_debug_path='', ai_global_debug_path='', res_x=1920):
    """返回 {ok,path,error,cached}。阻塞，调用方应放到线程里。"""
    mode = detect_phonetic_mode(entries, language)
    r_sig = rules_signature(ai_base_dir)
    key = make_key(entries, overrides, language, r_sig, res_x)
    out = cache_path(entries, overrides, language, r_sig, res_x)
    if out.is_file() and out.stat().st_size > 0:
        if not ensure_ass_res_x(out, int(res_x or 1920), log=log):
            return {'ok': False, 'path': '', 'error': '音标缓存画布比例无法修正', 'key': key}
        return {'ok': True, 'path': str(out), 'cached': True, 'key': key}

    fonts_ok, fonts_detail = validate_fonts()
    if not fonts_ok:
        return {'ok': False, 'path': '', 'error': fonts_detail, 'key': key}
    if not annotator_exe().is_file():
        return {
            'ok': False, 'path': '', 'key': key,
            'error': ('内置注音组件缺失：tools\\JP_ANNOTATOR\\JP_ANNOTATOR.exe。\\n'
                      '请重新安装完整分发包，或运行打包脚本生成注音组件。'),
        }
    if annotator_exe().is_file():
        root = tool_dir()
        work = Path(tempfile.mkdtemp(prefix='vsa_gen_'))
        inp = work / 'input.srt'
        _write_input_srt(inp, entries, mode)
        try:
            req = {'cmd': 'generate', 'srt': str(inp),
                   'out_dir': str(work), 'mode': mode,
                   'style_json': active_style_path(),
                   'res_x': int(res_x or 1920),
                   'ai_base_dir': str(ai_base_dir or '')}
            if ai_cfg:
                req['ai'] = ai_cfg
                req['ai_report_path'] = str(ai_report_path or '')
                req['ai_base_dir'] = str(ai_base_dir or '')
                req['ai_source_name'] = str(ai_source_name or '')
                req['ai_debug_path'] = str(ai_debug_path or '')
                req['ai_global_debug_path'] = str(ai_global_debug_path or '')
            result = _headless_request(req)
            out = Path(result.get('path') or '')
            if not out.is_file():
                return {'ok': False, 'path': '', 'error': '注音组件没有生成 ASS', 'key': key}
            shutil.copyfile(out, work / 'out.ass')
            out = work / 'out.ass'
            _clean_ass(out)
            apply_overrides(out, align_overrides(entries, overrides, mode),
                            root, mode)
            sync_translations(out, entries)
            canonicalize_events(out)
            _add_translation_positions(out)
            _shift_ass_y(out, style_offset_y())
            if not ensure_ass_res_x(out, int(res_x or 1920), log=log):
                return {'ok': False, 'path': '', 'error': '音标画布比例无法修正', 'key': key}
            target = cache_path(entries, overrides, language, r_sig, res_x)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(out, target)
            _ai = result.get('ai') if isinstance(result.get('ai'), dict) else None
            if ai_cfg and not _ai:
                _ai = {'ok': False, 'error': '注音组件未返回 AI 状态'}
            if log:
                log(f'音标：已生成 {target.name}（无界面组件）')
            return {'ok': True, 'path': str(target), 'cached': False, 'key': key,
                    'ai': _ai}
        finally:
            shutil.rmtree(work, ignore_errors=True)
    root = tool_dir()
    ok, detail = validate_tool(root)
    if not ok:
        return {'ok': False, 'path': '', 'error': detail, 'key': key}
    py = tool_python(root)
    if log:
        log(f'音标：使用 {root}')

    work = Path(tempfile.mkdtemp(prefix='vsa_ruby_'))
    try:
        srt_path = work / 'input.srt'
        count = _write_input_srt(srt_path, entries, mode)
        if not count:
            return {'ok': False, 'path': '', 'error': '没有可生成注音的日文字幕', 'key': key}
        out_dir = work / 'out'
        out_dir.mkdir(parents=True, exist_ok=True)
        runner = work / 'run_jp_ruby.py'
        runner.write_text(WORKER, encoding='utf-8')
        rules = _build_rules(entries, overrides, mode)
        rules_path = work / 'rules.json'
        rules_path.write_text(json.dumps(rules, ensure_ascii=False),
                              encoding='utf-8')

        flags = 0
        if os.name == 'nt':
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        proc = subprocess.run(
            [str(py), str(runner), str(root), str(srt_path), str(out_dir),
             str(rules_path), mode],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=300, creationflags=flags,
        )
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or '').strip().splitlines()
            msg = '\n'.join(tail[-8:]) or f'注音工具返回 {proc.returncode}'
            return {'ok': False, 'path': '', 'error': msg[:1000], 'key': key}
        actual = ''
        for line in reversed((proc.stdout or '').splitlines()):
            line = line.strip()
            if line.lower().endswith('.ass') and Path(line).is_file():
                actual = line
                break
        if not actual:
            cands = sorted(out_dir.glob('*_merged_actual.ass'),
                           key=lambda p: p.stat().st_mtime)
            if cands:
                actual = str(cands[-1])
        if not actual or not Path(actual).is_file():
            return {'ok': False, 'path': '', 'error': '注音工具没有生成 ASS', 'key': key}

        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix('.tmp')
        shutil.copyfile(actual, tmp)
        os.replace(tmp, out)
        _clean_ass(out)
        apply_overrides(out, align_overrides(entries, overrides, mode),
                        root, mode)
        sync_translations(out, entries)
        canonicalize_events(out)
        _add_translation_positions(out)
        _shift_ass_y(out, style_offset_y())
        if not ensure_ass_res_x(out, int(res_x or 1920), log=log):
            return {'ok': False, 'path': '', 'error': '音标画布比例无法修正', 'key': key}
        if log:
            log(f'音标：已生成 {out.name}（{count} 行）')
        return {'ok': True, 'path': str(out), 'cached': False, 'key': key}
    except subprocess.TimeoutExpired:
        return {'ok': False, 'path': '', 'error': '注音生成超时（300 秒）', 'key': key}
    except Exception as exc:
        return {'ok': False, 'path': '', 'error': str(exc)[:1000], 'key': key}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def overrides_path(srt_path='') -> Path:
    if srt_path:
        return Path(str(srt_path) + '.ruby.json')
    return runtime_paths.ruby_dir() / 'overrides.json'


def load_overrides(path) -> list:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []
    except Exception:
        return []


def save_overrides(path, items):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + '.tmp')
    tmp.write_text(json.dumps(list(items or []), ensure_ascii=False, indent=2),
                   encoding='utf-8')
    os.replace(tmp, p)


def _ass_seconds(text):
    try:
        h, m, rest = str(text).strip().split(':')
        return int(h) * 3600 + int(m) * 60 + float(rest)
    except Exception:
        return 0.0


def parse_annotations(ass_path) -> list:
    """从生成的 ASS 里提取“基础片段 -> 假名”的配对，供校对窗口显示。

    只读 kara-templater 生成的 fx 行；译文和原始行不参与。
    """
    path = Path(str(ass_path or ''))
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding='utf-8-sig', errors='replace')
    except Exception:
        return []
    groups = {}
    for raw in text.splitlines():
        if not raw.startswith('Dialogue:'):
            continue
        parts = raw.split(',', 9)
        if len(parts) < 10:
            continue
        if parts[8].strip() != 'fx':
            continue
        style = parts[3].strip()
        start = _ass_seconds(parts[1])
        end = _ass_seconds(parts[2])
        body = parts[9]
        m = re.search(r'\\pos\((-?\d+),(-?\d+)\)', body)
        x = int(m.group(1)) if m else 0
        clean = re.sub(r'\{[^}]*\}', '', body).strip()
        if not clean:
            continue
        is_ruby = 'furigana' in style.lower()
        key = (round(start, 3), round(end, 3))
        g = groups.setdefault(key, {'base': {}, 'ruby': []})
        if is_ruby:
            g['ruby'].append((x, clean))
        else:
            g['base'][x] = clean

    out = []
    for (start, end), g in sorted(groups.items()):
        base = g['base']
        seen = {}
        for x, reading in sorted(g['ruby'], key=lambda z: z[0]):
            if not base:
                continue
            bx = min(base, key=lambda v: abs(v - x))
            surface = base.get(bx, '')
            if not surface:
                continue
            n = seen.get(surface, 0) + 1
            seen[surface] = n
            out.append({'start': start, 'end': end, 'surface': surface,
                        'reading': reading, 'occurrence': n, 'x': x})
    out.sort(key=lambda a: (a['start'], a['end'], a.get('x', 0)))
    return out


def _pos(body, default_y=900):
    m = re.search(r'\\pos\((-?\d+),(-?\d+)\)', body or '')
    if not m:
        return (0, default_y)
    return (int(m.group(1)), int(m.group(2)))


def _event_line(template, style, text):
    parts = list(template['parts'])
    parts[3] = style
    parts[9] = text
    return ','.join(parts)


def _find_event(events, start, end, surface, used):
    for e in events:
        if (e['start'] == start and e['end'] == end and not e['ruby']
                and e['clean'] == surface and id(e) not in used):
            return e
    return None


def _nearest_ruby(events, base, used):
    pool = [e for e in events if e['start'] == base['start']
            and e['end'] == base['end'] and e['ruby']
            and id(e) not in used]
    if not pool:
        return None
    ruby = min(pool, key=lambda e: abs(e['x'] - base['x']))
    return ruby if abs(ruby['x'] - base['x']) <= 10 else None


import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path


def _layout_positions(tool_root, styles, line_text, start, end, style,
                      res_x, res_y):
    if annotator_exe().is_file():
        try:
            result = _headless_request({
                'cmd': 'layout', 'text': line_text, 'start': start,
                'end': end, 'style': style, 'styles': styles,
                'res_x': res_x, 'res_y': res_y})
            return {'base': result.get('base') or [],
                    'furi': result.get('furi') or []}
        except Exception:
            pass
    if not tool_root:
        return None
    py = tool_python(Path(tool_root))
    if not py.is_file():
        return None
    work = Path(tempfile.mkdtemp(prefix='vsa_layout_'))
    try:
        req = work / 'req.json'
        out = work / 'out.json'
        req.write_text(json.dumps({
            'text': line_text, 'start': start, 'end': end,
            'style': style, 'styles': styles,
            'res_x': res_x, 'res_y': res_y,
        }, ensure_ascii=False), encoding='utf-8')
        runner = work / 'layout_worker.py'
        runner.write_text(LAYOUT_WORKER, encoding='utf-8')
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
        proc = subprocess.run(
            [str(py), str(runner), str(tool_root), str(req), str(out)],
            capture_output=True, text=True, encoding='utf-8',
            errors='replace', timeout=60, creationflags=flags)
        if proc.returncode != 0 or not out.is_file():
            return None
        return json.loads(out.read_text(encoding='utf-8'))
    except Exception:
        return None
    finally:
        import shutil
        shutil.rmtree(work, ignore_errors=True)



def _karaoke_segments(lines, start, end):
    """从 ASS 的 karaoke 注释行取原始分段，保留 JP 工具的 原词|读音 对应。"""
    for raw in lines:
        if not raw.startswith('Comment:'):
            continue
        parts = raw.split(',', 9)
        if len(parts) < 10 or parts[8].strip().lower() != 'karaoke':
            continue
        try:
            if (round(_ass_seconds(parts[1]), 3) != round(start, 3)
                    or round(_ass_seconds(parts[2]), 3) != round(end, 3)):
                continue
        except Exception:
            continue
        pieces = re.split(r'\{[^}]*\}', parts[9])
        segments = []
        for piece in pieces:
            if not piece:
                continue
            main, sep, furi = piece.partition('|')
            if sep:
                furi = furi.lstrip('!<')
            if not main.strip():
                continue
            segments.append({'text': main, 'reading': furi if sep else '',
                             'base': None, 'ruby': None})
        if segments:
            return segments
    return []

def _segments_for(events, start, end):
    bases = sorted([e for e in events
                    if e['start'] == start and e['end'] == end
                    and not e['ruby']], key=lambda e: e['x'])
    rubies = [e for e in events
              if e['start'] == start and e['end'] == end and e['ruby']]
    used = set()
    segments = []
    for base in bases:
        ruby = None
        pool = [r for r in rubies if id(r) not in used]
        if pool:
            ruby = min(pool, key=lambda r: abs(r['x'] - base['x']))
            if abs(ruby['x'] - base['x']) > 12:
                ruby = None
        if ruby is not None:
            used.add(id(ruby))
        segments.append({'text': base['clean'],
                         'reading': ruby['clean'] if ruby else '',
                         'base': base, 'ruby': ruby})
    return segments


def line_segments(ass_path, start, end):
    """读取某条字幕在当前 ASS 里的分段（text/reading，按顺序），供校对预览校验。"""
    path = Path(str(ass_path or ''))
    if not path.is_file():
        return []
    try:
        start = round(float(start), 3)
        end = round(float(end), 3)
    except (TypeError, ValueError):
        return []
    try:
        lines = path.read_text(encoding='utf-8-sig', errors='replace').splitlines()
    except Exception:
        return []
    segs = _karaoke_segments(lines, start, end)
    if segs:
        return [{'text': s['text'], 'reading': s['reading']} for s in segs]
    events = []
    for raw in lines:
        if not raw.startswith('Dialogue:'):
            continue
        parts = raw.split(',', 9)
        if len(parts) < 10 or parts[8].strip() != 'fx':
            continue
        try:
            s = round(_ass_seconds(parts[1]), 3)
            e = round(_ass_seconds(parts[2]), 3)
        except Exception:
            continue
        if s != start or e != end:
            continue
        body = parts[9]
        pos, _y = _pos(body)
        clean = re.sub(r'\{[^}]*\}', '', body).strip()
        if not clean:
            continue
        events.append({'start': s, 'end': e, 'x': pos, 'clean': clean,
                       'ruby': 'furigana' in parts[3].lower()})
    if not events:
        return []
    out = _segments_for(events, start, end)
    return [{'text': s['text'], 'reading': s['reading']} for s in out]


def _fmt_ass_time(seconds: float) -> str:
    cs = int(round(max(0.0, float(seconds or 0)) * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    sec, cs = divmod(rem, 100)
    return f'{h}:{m:02d}:{sec:02d}.{cs:02d}'


def _comment_clean_text(body: str) -> str:
    out = []
    for piece in re.split(r'\{[^}]*\}', str(body or '')):
        if piece:
            out.append(piece.split('|', 1)[0])
    return ''.join(out).replace(r'\N', ' ').strip()


def cache_times_consistent(path) -> tuple[bool, str]:
    """检查生成 ASS 中同一句原文/译文/音标是否使用同一结束时间。

    只读校验，不修改文件。旧缓存可能出现原文 .92、译文 .93 的混合时间；
    这种缓存不能直接复用，否则暂停在句尾 B 点时原文/音标会先消失。
    同一开始时间有多条不同译文时（极少见的同起点字幕）跳过，避免误判。
    """
    p = Path(str(path or ''))
    if not p.is_file():
        return False, '缓存文件不存在'
    try:
        lines = p.read_text(encoding='utf-8-sig', errors='replace').splitlines()
    except OSError as exc:
        return False, f'缓存读取失败：{exc}'
    groups = {}
    for raw in lines:
        if not raw.startswith('Dialogue:'):
            continue
        parts = raw.split(',', 9)
        if len(parts) < 10:
            continue
        style = parts[3].strip()
        upper = style.upper()
        lower = style.lower()
        if lower == 'default':
            category = 'base'
        elif 'ZH' in upper:
            category = 'zh'
        elif 'furigana' in lower:
            category = 'furi'
        else:
            continue
        try:
            start = round(_ass_seconds(parts[1]), 2)
            end = round(_ass_seconds(parts[2]), 2)
        except Exception:
            continue
        item = groups.setdefault(start, {'ends': set(), 'cats': set(),
                                         'zh_text': set()})
        item['ends'].add(end)
        item['cats'].add(category)
        if category == 'zh':
            item['zh_text'].add(parts[9].strip())
    bad = []
    for start, item in groups.items():
        if len(item['cats']) < 2 or len(item['ends']) < 2:
            continue
        # 同一开始时间有多条不同译文，可能是两条同起点字幕，跳过校验。
        if len(item['zh_text']) > 1:
            continue
        bad.append((start, sorted(item['ends'])))
    if bad:
        sample = '; '.join(f'{s:.2f}s={e}' for s, e in bad[:3])
        return False, f'同一句原文/译文/音标结束时间不一致：{sample}'
    return True, ''


def retime_ass(path, entries, changes=None) -> int:
    """只修改 ASS 事件时间，不重新注音；按 karaoke 原文匹配字幕行。

    changes 为空时按原文匹配全部行；给出 [(old, new), ...] 时只应用这些
    时间映射，供编辑器“只改时间轴”的增量路径使用。
    """
    p = Path(str(path or ''))
    if not p.is_file():
        return 0
    try:
        lines = p.read_text(encoding='utf-8-sig', errors='replace').splitlines()
    except Exception:
        return 0
    mapping = {}
    if changes is not None:
        for old, new in changes:
            try:
                # ASS 文件时间只保留厘秒；SRT/编辑器的 3 位小数必须按 2 位匹配。
                old = (round(float(old[0]), 2), round(float(old[1]), 2))
                new = (round(float(new[0]), 3), round(float(new[1]), 3))
            except (TypeError, ValueError, IndexError):
                continue
            if old != new:
                mapping[old] = new
        if not mapping:
            return 0
    else:
        groups = []
        for raw in lines:
            if not raw.startswith('Comment:'):
                continue
            parts = raw.split(',', 9)
            if len(parts) < 10 or parts[8].strip().lower() != 'karaoke':
                continue
            try:
                old = (round(_ass_seconds(parts[1]), 3),
                       round(_ass_seconds(parts[2]), 3))
            except Exception:
                continue
            groups.append({'old': old, 'text': _comment_clean_text(parts[9])})
        if not groups:
            return 0
        by_text = {}
        for i, g in enumerate(groups):
            by_text.setdefault(g['text'], []).append(i)
        used = set()
        for e in entries or ():
            try:
                new = (round(float(e.get('start', 0)), 3),
                       round(float(e.get('end', 0)), 3))
            except (TypeError, ValueError):
                continue
            text = str(e.get('primary', '') or e.get('text', '') or '').strip()
            if not text:
                continue
            for i in by_text.get(text, ()):
                if i in used:
                    continue
                used.add(i)
                g = groups[i]
                if g['old'] != new:
                    mapping[g['old']] = new
                break
        if not mapping:
            return 0
    changed = 0
    for i, raw in enumerate(lines):
        if not (raw.startswith('Dialogue:') or raw.startswith('Comment:')):
            continue
        parts = raw.split(',', 9)
        if len(parts) < 10:
            continue
        try:
            old = (round(_ass_seconds(parts[1]), 3),
                   round(_ass_seconds(parts[2]), 3))
        except Exception:
            continue
        if changes is not None:
            new = mapping.get((round(old[0], 2), round(old[1], 2)))
        else:
            new = mapping.get(old)
        if new is None:
            continue
        parts[1] = _fmt_ass_time(new[0])
        parts[2] = _fmt_ass_time(new[1])
        lines[i] = ','.join(parts)
        changed += 1
    if changed:
        try:
            p.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        except Exception:
            return 0
    return changed


def canonicalize_events(path) -> int:
    """把 Events 整理成：模板 / karaoke 原文 / ZH 译文 / fx 原文+假名，前两类按时间排序。"""
    p = Path(str(path or ''))
    if not p.is_file():
        return 0
    try:
        lines = p.read_text(encoding='utf-8-sig', errors='replace').splitlines()
    except Exception:
        return 0
    try:
        ev_idx = next(i for i, raw in enumerate(lines) if raw.strip() == '[Events]')
    except StopIteration:
        return 0
    templates, karaoke, translations, others = [], [], [], []
    fx_groups = {}
    for idx, raw in enumerate(lines):
        if not (raw.startswith('Dialogue:') or raw.startswith('Comment:')):
            continue
        parts = raw.split(',', 9)
        if len(parts) < 10:
            continue
        try:
            start = round(_ass_seconds(parts[1]), 3)
            end = round(_ass_seconds(parts[2]), 3)
        except Exception:
            start, end = 0.0, 0.0
        style = parts[3].strip()
        effect = parts[8].strip().lower()
        item = (start, end, idx, raw)
        if 'template' in effect:
            templates.append(item)
        elif effect == 'karaoke':
            karaoke.append(item)
        elif 'ZH' in style.upper() and not effect:
            translations.append(item)
        elif effect == 'fx':
            key = (start, end)
            bucket = fx_groups.setdefault(key, {'base': [], 'furi': []})
            if 'furigana' in style.lower():
                bucket['furi'].append(item)
            else:
                bucket['base'].append(item)
        else:
            others.append(item)
    event_lines = [x[3] for x in sorted(templates, key=lambda x: (x[0], x[1], x[2]))]
    event_lines += [x[3] for x in sorted(karaoke, key=lambda x: (x[0], x[1], x[2]))]
    seen_zh = set()
    for x in sorted(translations, key=lambda x: (x[0], x[1], x[2])):
        key = (round(x[0], 2), round(x[1], 2), x[3])
        if key in seen_zh:
            continue
        seen_zh.add(key)
        event_lines.append(x[3])
    for key in sorted(fx_groups):
        bucket = fx_groups[key]
        event_lines += [x[3] for x in sorted(bucket['base'], key=lambda x: x[2])]
        event_lines += [x[3] for x in sorted(bucket['furi'], key=lambda x: x[2])]
    event_lines += [x[3] for x in sorted(others, key=lambda x: (x[0], x[1], x[2]))]
    # 时间轴修订/增量更新可能残留完全相同的重复事件；只保留第一次出现。
    deduped = []
    seen_events = set()
    for event_line in event_lines:
        if event_line in seen_events:
            continue
        seen_events.add(event_line)
        deduped.append(event_line)
    event_lines = deduped

    after = [raw for raw in lines[ev_idx + 1:]
             if not (raw.startswith('Dialogue:') or raw.startswith('Comment:'))]
    insert_at = 0
    for i, raw in enumerate(after):
        if raw.startswith('Format:'):
            insert_at = i + 1
    out = lines[:ev_idx + 1] + after[:insert_at] + event_lines + after[insert_at:]
    try:
        p.write_text('\n'.join(out) + '\n', encoding='utf-8')
    except Exception:
        return 0
    return len(event_lines)


def replace_row(path, old_start, old_end, new_path=None, old_primary=None,
                require_old=False, text_fallback=False) -> int:
    """用单行生成的 ASS 事件替换目标行；old_start=None 表示新增，new_path=None 表示删除。"""
    p = Path(str(path or ''))
    if not p.is_file():
        return 0
    try:
        lines = p.read_text(encoding='utf-8-sig', errors='replace').splitlines()
    except Exception:
        return 0
    old_key = None
    if old_start is not None and old_end is not None:
        old_key = (round(float(old_start), 3), round(float(old_end), 3))
    # 时间可能被 Aegisub 按帧取整；优先用 karaoke 原文找回真正的旧行。
    if old_key is not None and old_primary:
        want = str(old_primary).strip()
        for raw in lines:
            if not raw.startswith('Comment:'):
                continue
            parts = raw.split(',', 9)
            if len(parts) < 10 or parts[8].strip().lower() != 'karaoke':
                continue
            try:
                start = round(_ass_seconds(parts[1]), 3)
                end = round(_ass_seconds(parts[2]), 3)
            except Exception:
                continue
            if abs(start - old_key[0]) <= 0.12 and abs(end - old_key[1]) <= 0.12:
                if _comment_clean_text(parts[9]) == want:
                    old_key = (start, end)
                    break
        if text_fallback:
            candidates = []
            for raw in lines:
                if not raw.startswith('Comment:'):
                    continue
                parts = raw.split(',', 9)
                if len(parts) < 10 or parts[8].strip().lower() != 'karaoke':
                    continue
                if _comment_clean_text(parts[9]) != want:
                    continue
                try:
                    candidates.append((round(_ass_seconds(parts[1]), 3),
                                       round(_ass_seconds(parts[2]), 3)))
                except Exception:
                    pass
            if len(candidates) == 1:
                old_key = candidates[0]
    new_events = []
    if new_path:
        try:
            new_lines = Path(new_path).read_text(encoding='utf-8-sig',
                                                 errors='replace').splitlines()
        except Exception:
            return 0
        for raw in new_lines:
            if raw.startswith('Dialogue:') or raw.startswith('Comment:'):
                parts = raw.split(',', 9)
                if len(parts) < 10:
                    continue
                effect = parts[8].strip().lower()
                if raw.startswith('Comment:'):
                    if 'template' in effect:
                        continue
                    try:
                        if (_ass_seconds(parts[1]) == 0
                                and _ass_seconds(parts[2]) == 0):
                            continue
                    except Exception:
                        continue
                new_events.append(raw)
    out = []
    removed = 0
    for raw in lines:
        if old_key is not None and (raw.startswith('Dialogue:') or raw.startswith('Comment:')):
            parts = raw.split(',', 9)
            if len(parts) >= 10:
                try:
                    key = (round(_ass_seconds(parts[1]), 3),
                           round(_ass_seconds(parts[2]), 3))
                except Exception:
                    key = None
                if (key is not None
                        and abs(key[0] - old_key[0]) <= 0.06
                        and abs(key[1] - old_key[1]) <= 0.06):
                    removed += 1
                    continue
        out.append(raw)
    if old_key is not None and require_old and removed == 0:
        # 找不到旧行时不要追加新行，避免同一句出现两份。
        return 0
    if new_events:
        # 按开始时间插回，不把改动行追加到文件末尾。
        new_start = None
        for raw in new_events:
            parts = raw.split(',', 9)
            if len(parts) >= 10:
                try:
                    new_start = round(_ass_seconds(parts[1]), 3)
                    break
                except Exception:
                    pass
        insert_at = len(out)
        if new_start is not None:
            for idx, raw in enumerate(out):
                if not (raw.startswith('Dialogue:') or raw.startswith('Comment:')):
                    continue
                parts = raw.split(',', 9)
                if len(parts) < 10:
                    continue
                try:
                    start = round(_ass_seconds(parts[1]), 3)
                except Exception:
                    continue
                if start > 0 and start > new_start:
                    insert_at = idx
                    break
        out[insert_at:insert_at] = new_events
    if not new_events and old_key is None:
        return 0
    try:
        p.write_text('\n'.join(out) + '\n', encoding='utf-8')
    except Exception:
        return 0
    return removed + len(new_events)


def _ass_position_prefix(body: str) -> str:
    """取出译文开头 override 块里的 \pos/\an，更新文字时保留。"""
    m = re.match(r'^(\{[^}]*\\pos\([^}]*\})', str(body or ''))
    return m.group(1) if m else ''


def sync_translations(path, entries) -> int:
    """只替换 ASS 中带 ZH 的译文字幕，不重新注音。"""
    p = Path(str(path or ''))
    if not p.is_file():
        return 0
    wanted = {}
    for e in entries or ():
        try:
            key = (round(float(e.get('start', 0)), 2),
                   round(float(e.get('end', 0)), 2))
        except (TypeError, ValueError):
            continue
        wanted[key] = str(e.get('secondary', '') or '')
    if not wanted:
        return 0
    try:
        lines = p.read_text(encoding='utf-8-sig', errors='replace').splitlines()
    except Exception:
        return 0
    changed = 0
    removed = 0
    found = set()
    template = None
    kept = []
    for raw in lines:
        if not raw.startswith('Dialogue:'):
            kept.append(raw)
            continue
        parts = raw.split(',', 9)
        if len(parts) < 10 or 'ZH' not in parts[3].upper():
            kept.append(raw)
            continue
        if template is None:
            template = list(parts)
        try:
            key = (round(_ass_seconds(parts[1]), 2),
                   round(_ass_seconds(parts[2]), 2))
        except Exception:
            kept.append(raw)
            continue
        wanted_text = wanted.get(key)
        # 不属于当前时间轴的旧中文行，或同一时间轴重复的中文行，直接删除。
        # 之前只更新/追加，时间轴移动后旧行会留在 ASS 里，表现为同一句译文两条。
        if key not in wanted or not str(wanted_text or '').strip() or key in found:
            removed += 1
            continue
        text = str(wanted_text).replace('\r\n', '\n').replace('\n', r'\N')
        parts[9] = _ass_position_prefix(parts[9]) + text
        kept.append(','.join(parts))
        found.add(key)
        changed += 1
    lines = kept
    for key, text in wanted.items():
        if key in found or not text.strip():
            continue
        if template is None:
            template = ['Dialogue: 0', '', '', 'Default_ZH', '', '0', '0', '0', '', '']
        parts = list(template)
        parts[1] = _fmt_ass_time(key[0])
        parts[2] = _fmt_ass_time(key[1])
        parts[3] = parts[3] if parts[3].strip() else 'Default_ZH'
        parts[9] = (_ass_position_prefix(template[9])
                    + text.replace('\r\n', '\n').replace('\n', r'\N'))
        lines.append(','.join(parts))
        changed += 1
    if changed or removed:
        try:
            p.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        except Exception:
            return 0
    return changed + removed


def align_overrides(entries, overrides, mode='japanese'):
    """把 sidecar 里的旧时间行对齐到当前 entries，按原文匹配。"""
    out = []
    for raw in overrides or []:
        if not isinstance(raw, dict):
            continue
        op = dict(raw)
        surface = str(op.get('surface', '') or '').strip()
        if surface:
            target = normalize_japanese(surface) if mode == 'japanese' else surface
            best = None
            best_dist = None
            try:
                old_start = float(op.get('start', 0))
            except (TypeError, ValueError):
                old_start = 0.0
            for e in entries or ():
                primary = str(e.get('primary', '') or e.get('text', '') or '')
                if mode == 'japanese':
                    primary = normalize_japanese(primary)
                if target not in primary:
                    continue
                try:
                    dist = abs(float(e.get('start', 0)) - old_start)
                    if best is None or dist < best_dist:
                        best, best_dist = e, dist
                except (TypeError, ValueError):
                    continue
            if best is not None:
                try:
                    # ASS 时间只有百分秒；按 3 位小数对齐会变成 3.066，
                    # 与文件里的 3.07 对不上，导致英文/中文修正不生效。
                    op['start'] = round(float(best.get('start', 0)), 2)
                    op['end'] = round(float(best.get('end', 0)), 2)
                except (TypeError, ValueError):
                    pass
        out.append(op)
    return out


def apply_overrides(path, overrides, tool_root=None, mode='japanese'):
    """按人工修正表重排 ASS。

    简单读音、拆分、合并统一交给 kara_fx 的 GDI 字宽/layout 逻辑重算：
    - 原文片段按真实字宽重新居中
    - 假名按真实字宽重新居中
    """
    items = [x for x in (overrides or ()) if isinstance(x, dict)]
    if not items:
        return
    p = Path(path)
    try:
        lines = p.read_text(encoding='utf-8-sig', errors='replace').splitlines()
    except Exception:
        return
    styles = [ln for ln in lines if ln.startswith('Style:')]
    res_x, res_y = 1920, 1080
    for ln in lines:
        if ln.startswith('PlayResX:'):
            try:
                res_x = int(ln.split(':', 1)[1])
            except ValueError:
                pass
        elif ln.startswith('PlayResY:'):
            try:
                res_y = int(ln.split(':', 1)[1])
            except ValueError:
                pass

    events = []
    for i, raw in enumerate(lines):
        if not raw.startswith('Dialogue:'):
            continue
        parts = raw.split(',', 9)
        if len(parts) < 10 or parts[8].strip() != 'fx':
            continue
        body = parts[9]
        x, y = _pos(body)
        clean = re.sub(r'\{[^}]*\}', '', body).strip()
        events.append({'i': i, 'start': round(_ass_seconds(parts[1]), 3),
                       'end': round(_ass_seconds(parts[2]), 3),
                       'x': x, 'y': y, 'body': body, 'clean': clean,
                       'ruby': 'furigana' in parts[3].lower(),
                       'parts': parts, 'remove': False})

    rows = {}
    for item in items:
        item = dict(item)
        if item.get('surface') and mode == 'japanese':
            item['surface'] = normalize_japanese(item['surface'])
        if isinstance(item.get('parts'), list):
            norm_parts = []
            for part in item['parts']:
                if isinstance(part, dict):
                    part = dict(part)
                    if part.get('surface') and mode == 'japanese':
                        part['surface'] = normalize_japanese(part['surface'])
                elif isinstance(part, str) and mode == 'japanese':
                    part = normalize_japanese(part)
                norm_parts.append(part)
            item['parts'] = norm_parts
        try:
            start = round(float(item.get('start', 0)), 3)
            end = round(float(item.get('end', 0)), 3)
        except (TypeError, ValueError):
            continue
        rows.setdefault((start, end), []).append(item)

    extras = []
    for (start, end), ops in rows.items():
        segs = _karaoke_segments(lines, start, end) or _segments_for(events, start, end)
        if not segs:
            continue
        # 操作顺序、正文一致性校验都在 apply_row_ops 里：拆分/合并 → 不注音
        # → 子串注音 → 逐词修正；不一致整行跳过，不写半成品。
        if not apply_row_ops(segs, ops):
            continue

        line_text = ''
        for seg in segs:
            line_text += '{\\k1}' + seg['text']
            if seg['reading']:
                line_text += '|<' + seg['reading']
        base_style = segs[0].get('base') or next(
            (e for e in events if e['start'] == start and e['end'] == end
             and not e['ruby']), None)
        if base_style is None:
            continue
        style_name = base_style['parts'][3].strip()
        laid = _layout_positions(
            tool_root, styles, line_text, start, end, style_name, res_x, res_y)
        if not laid:
            continue
        base_pos = laid.get('base') or []
        furi_pos = laid.get('furi') or []
        if len(base_pos) != len(segs):
            continue

        # karaoke 注释行也要同步成拆分/合并后的分段，否则 ASS 里会出现
        # “播放正常、Comment 仍是整词”的不一致。
        for ci, raw in enumerate(lines):
            if not raw.startswith('Comment:'):
                continue
            cparts = raw.split(',', 9)
            if len(cparts) < 10 or cparts[8].strip().lower() != 'karaoke':
                continue
            try:
                if (round(_ass_seconds(cparts[1]), 3) != start
                        or round(_ass_seconds(cparts[2]), 3) != end):
                    continue
            except Exception:
                continue
            cparts[9] = line_text
            lines[ci] = ','.join(cparts)

        base_template = base_style
        ruby_template = next(
            (e for e in events if e['start'] == start and e['end'] == end
             and e['ruby']), None)
        if ruby_template is None:
            try:
                ruby_template = dict(base_template)
                ruby_template['parts'] = list(base_template['parts'])
                ruby_template['parts'][3] = style_name + '-furigana'
            except Exception:
                ruby_template = base_template
        base_y = _pos(base_template['body'])[1]
        ruby_y = _pos(ruby_template['body'])[1] if ruby_template else base_y - 50
        if ruby_template is base_template:
            ruby_y = base_y - 50

        old = [e for e in events
               if e['start'] == start and e['end'] == end
               and (not e['ruby'] or e['ruby'])]
        for e in old:
            e['remove'] = True

        # 每个片段按“原文宽度 / 假名宽度”取较大值分配独立槽位，
        # 再整体居中。这样长读音不会压住相邻的字或假名。
        slots = []
        fi = 0
        for seg, pos in zip(segs, base_pos):
            bw = int(pos.get('width', 0) or 0)
            if bw <= 0:
                bw = max(20, 28 * len(seg['text']))
            rw = 0
            if seg['reading'] and fi < len(furi_pos):
                rw = int(furi_pos[fi].get('width', 0) or 0)
                fi += 1
            slots.append(max(bw, rw) + 6)

        total = sum(slots)
        x_cursor = (res_x - total) / 2
        fi = 0
        for seg, pos, slot in zip(segs, base_pos, slots):
            x = int(round(x_cursor + slot / 2))
            x_cursor += slot
            extras.append(_event_line(
                base_template, base_template['parts'][3].strip(),
                '{\\an5\\pos(%d,%d)}%s' % (x, base_y, seg['text'])))
            if seg['reading'] and fi < len(furi_pos):
                fi += 1
                extras.append(_event_line(
                    ruby_template, ruby_template['parts'][3].strip(),
                    '{\\an5\\pos(%d,%d)}%s' % (x, ruby_y, seg['reading'])))

    for e in events:
        if e['remove']:
            lines[e['i']] = ''
    lines.extend(extras)
    try:
        p.write_text('\n'.join(x for x in lines if x != '') + '\n',
                     encoding='utf-8')
    except Exception:
        pass
