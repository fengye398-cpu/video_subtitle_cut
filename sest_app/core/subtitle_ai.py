# -*- coding: utf-8 -*-
"""字幕 AI 校对与翻译：只处理文本，不改时间轴、不增删行。"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Iterable

from config.settings import app_config

DEFAULT_BASE = 'https://api.deepseek.com/v1'
DEFAULT_MODEL = 'deepseek-flash'
BATCH = 30
CONTEXT = 2
PROMPT_VERSION = 'p9'
PROOF_PROMPT_VERSION = 'p9'
CACHE_ROOT = Path.home() / '.video_subtitle_app' / 'ai_cache'
LEGACY_CACHE_PATH = Path.home() / '.video_subtitle_app' / 'ai_text_cache.jsonl'
_CACHE_LOCK = threading.RLock()
_CACHE = {}  # {(scope, video_token): {hashed_key: value}}


def _cache_scope(scope):
    return 'proof' if str(scope or '').lower().startswith('proof') else 'translate'


def _cache_video_token(video_key):
    raw = str(video_key or 'default')
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()[:20]


def _cache_path(scope, video_key=''):
    return CACHE_ROOT / _cache_scope(scope) / (_cache_video_token(video_key) + '.jsonl')


def _cache_slot(scope, video_key=''):
    return (_cache_scope(scope), _cache_video_token(video_key))


def _cache_load(scope='translate', video_key=''):
    slot = _cache_slot(scope, video_key)
    if slot in _CACHE:
        return _CACHE[slot]
    data = {}
    path = _cache_path(scope, video_key)
    try:
        if path.is_file():
            with path.open('r', encoding='utf-8') as f:
                for line in f:
                    try:
                        item = json.loads(line)
                        data[str(item['k'])] = item.get('v')
                    except Exception:
                        continue
    except Exception:
        pass
    _CACHE[slot] = data
    return data


try:
    if LEGACY_CACHE_PATH.is_file():
        LEGACY_CACHE_PATH.unlink()
except OSError:
    pass


def _cache_key(kind, text, target='', quality=None):
    cfg = config()
    model = str(cfg.get('model', '') or '')
    think_off = (bool(cfg.get('no_thinking')) if quality is None else (not bool(quality)))
    mode = 'think0' if think_off else 'think1'
    temp = cfg.get('temperature', 0.2)
    terms = '|'.join(f'{a}={b}' for a, b in cfg.get('glossary', []))
    raw = f'{PROMPT_VERSION}|{model}|{kind}|{target}|{text}|{mode}|{temp}|{terms}'
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()


def cache_info(scope=None, video_key=None):
    """Return (entry_count, file_size). video_key=None means all videos."""
    with _CACHE_LOCK:
        if scope is None:
            count = 0
            size = 0
            for sc in ('proof', 'translate'):
                c, b = cache_info(sc, video_key)
                count += c
                size += b
            return count, size
        sc = _cache_scope(scope)
        if video_key is not None:
            data = _cache_load(sc, video_key)
            path = _cache_path(sc, video_key)
            size = path.stat().st_size if path.is_file() else 0
            return len(data), size
        folder = CACHE_ROOT / sc
        count = 0
        size = 0
        if folder.is_dir():
            for path in folder.glob('*.jsonl'):
                try:
                    size += path.stat().st_size
                    with path.open('r', encoding='utf-8') as f:
                        count += sum(1 for line in f if line.strip())
                except Exception:
                    continue
        return count, size


def clear_cache(scope=None, video_key=None):
    """Clear one scope/video. scope=None clears all AI caches."""
    with _CACHE_LOCK:
        if scope is None:
            count = 0
            for sc in ('proof', 'translate'):
                c, _ = cache_info(sc, None)
                count += c
            _CACHE.clear()
            try:
                import shutil
                if CACHE_ROOT.is_dir():
                    shutil.rmtree(CACHE_ROOT)
            except Exception:
                pass
            return count
        sc = _cache_scope(scope)
        if video_key is not None:
            count = len(_cache_load(sc, video_key))
            _CACHE.pop(_cache_slot(sc, video_key), None)
            try:
                path = _cache_path(sc, video_key)
                if path.is_file():
                    path.unlink()
            except OSError:
                pass
            return count
        count, _ = cache_info(sc, None)
        for key in [k for k in _CACHE if k[0] == sc]:
            _CACHE.pop(key, None)
        try:
            import shutil
            folder = CACHE_ROOT / sc
            if folder.is_dir():
                shutil.rmtree(folder)
        except Exception:
            pass
        return count


def _cache_get(key, scope='translate', video_key=''):
    with _CACHE_LOCK:
        data = _cache_load(scope, video_key)
        return data.get(key, None) if key in data else None


def _cache_has(key, scope='translate', video_key=''):
    with _CACHE_LOCK:
        return key in _cache_load(scope, video_key)


def _cache_put(key, value, scope='translate', video_key=''):
    try:
        with _CACHE_LOCK:
            data = _cache_load(scope, video_key)
            if key in data and data[key] == value:
                return
            data[key] = value
            path = _cache_path(scope, video_key)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('a', encoding='utf-8') as f:
                f.write(json.dumps({'k': key, 'v': value}, ensure_ascii=False) + '\n')
    except Exception:
        pass


def _context_for(all_rows, batch, context):
    if not context or not all_rows:
        return [], []
    ids = [int(r['i']) for r in all_rows]
    pos = {i: n for n, i in enumerate(ids)}
    start = pos.get(int(batch[0]['i']), 0)
    end = pos.get(int(batch[-1]['i']), start) + 1
    before = all_rows[max(0, start - context):start]
    after = all_rows[end:end + context]
    return before, after


def _context_text(rows):
    return '\n'.join(f"{int(r['i'])}| {str(r['text'])}" for r in rows)


def config() -> dict:
    key = str(app_config.get('ai.api_key', '') or '').strip()
    base = str(app_config.get('ai.base_url', DEFAULT_BASE) or DEFAULT_BASE).strip()
    model = str(app_config.get('ai.model', DEFAULT_MODEL) or DEFAULT_MODEL).strip()
    no_thinking = bool(app_config.get('ai.no_thinking', False))
    try:
        temp_raw = str(app_config.get('ai.temperature', '') or '').strip()
        temperature = float(temp_raw) if temp_raw else 0.2
    except (TypeError, ValueError):
        temperature = 0.2
    glossary = []
    for item in (app_config.get('ai.glossary', []) or []):
        if isinstance(item, dict):
            source = str(item.get('source', '') or '').strip()
            target = str(item.get('target', '') or '').strip()
            if source:
                glossary.append((source, target))
    return {'api_key': key, 'base_url': base, 'model': model,
            'no_thinking': no_thinking, 'temperature': temperature,
            'glossary': glossary}


def configured() -> bool:
    c = config()
    return bool(c['api_key'] and c['base_url'] and c['model'])


def _endpoint(base: str) -> str:
    base = (base or DEFAULT_BASE).rstrip('/')
    return base if base.endswith('/chat/completions') else base + '/chat/completions'


def _chat(messages, timeout=120, temperature=None, thinking=None) -> str:
    cfg = config()
    if not cfg['api_key']:
        raise RuntimeError('设置 → AI 未填 API Key')
    payload = {
        'model': cfg['model'], 'messages': messages,
        'temperature': (cfg.get('temperature', 0.2) if temperature is None else temperature),
        'stream': False,
    }
    no_thinking = bool(cfg.get('no_thinking')) if thinking is None else (not bool(thinking))
    if no_thinking:
        payload['thinking'] = {'type': 'disabled'}

    def post(data: bytes):
        req = urllib.request.Request(
            _endpoint(cfg['base_url']), data=data,
            headers={'Content-Type': 'application/json',
                     'Authorization': 'Bearer ' + cfg['api_key']},
            method='POST')
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8', errors='replace'))

    started = __import__('time').monotonic()
    try:
        try:
            data = post(json.dumps(payload, ensure_ascii=False).encode('utf-8'))
        except urllib.error.HTTPError as exc:
            if cfg.get('no_thinking') and exc.code in (400, 422):
                payload.pop('thinking', None)
                data = post(json.dumps(payload, ensure_ascii=False).encode('utf-8'))
            else:
                detail = exc.read().decode('utf-8', errors='replace')[:300]
                raise RuntimeError(f'AI 接口返回 {exc.code}: {detail}') from exc
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='replace')[:300]
        raise RuntimeError(f'AI 接口返回 {exc.code}: {detail}') from exc
    except Exception as exc:
        if isinstance(exc, RuntimeError):
            raise
        raise RuntimeError(f'AI 请求失败: {exc}') from exc
    try:
        message = data['choices'][0]['message']
        content = message.get('content') or message.get('reasoning_content') or ''
    except Exception as exc:
        raise RuntimeError('AI 返回格式无法解析') from exc
    if isinstance(content, list):
        content = ''.join(str(x.get('text', '') if isinstance(x, dict) else x)
                          for x in content)
    try:
        usage = data.get('usage') or {}
        detail = usage.get('completion_tokens_details') or {}
        line = {
            'seconds': round(__import__('time').monotonic() - started, 2),
            'model': cfg['model'],
            'thinking_off': bool(no_thinking),
            'prompt_tokens': usage.get('prompt_tokens'),
            'completion_tokens': usage.get('completion_tokens'),
            'reasoning_tokens': detail.get('reasoning_tokens'),
        }
        log_path = Path.home() / '.video_subtitle_app' / 'ai_batch_usage.jsonl'
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open('a', encoding='utf-8') as f:
            f.write(json.dumps(line, ensure_ascii=False) + '\n')
    except Exception:
        pass
    return str(content or '')

def _json_list(text: str) -> list:
    text = (text or '').strip()
    text = re.sub(r'^```(?:json)?\s*', '', text, flags=re.I)
    text = re.sub(r'\s*```$', '', text)
    start = text.find('[')
    end = text.rfind(']')
    if start < 0 or end <= start:
        raise RuntimeError('AI 没有返回 JSON 数组')
    data = json.loads(text[start:end + 1])
    if not isinstance(data, list):
        raise RuntimeError('AI 返回不是数组')
    return data


def _rows_payload(rows: Iterable[dict]) -> str:
    return json.dumps([{'i': int(r['i']), 'text': str(r['text'])}
                       for r in rows], ensure_ascii=False)


def _run_batches(rows, system, field, progress=None, should_stop=None,
                 all_rows=None, context=CONTEXT):
    rows = list(rows)
    batches = [rows[i:i + BATCH] for i in range(0, len(rows), BATCH)]
    total = len(rows)
    done = 0

    def run_one(batch):
        before, after = _context_for(all_rows, batch, context)
        parts = []
        if before:
            parts.append('【前文参考】（只读，不要返回）\n' + _context_text(before))
        parts.append('【待处理字幕】')
        parts.append(_rows_payload(batch))
        if after:
            parts.append('【后文参考】（只读，不要返回）\n' + _context_text(after))
        user = ('请逐条处理【待处理字幕】，只返回 JSON 数组，不要解释。\n'
                '每项必须包含 i 和 ' + field + '，i 必须与待处理条目完全一致。\n'
                '禁止合并、拆分、增删条目；禁止修改时间轴。\n'
                '如果不需要修改，' + field + ' 原样返回。\n' + '\n'.join(parts))
        text = _chat([
            {'role': 'system', 'content': system},
            {'role': 'user', 'content': user},
        ])
        data = _json_list(text)
        expected = {int(r['i']) for r in batch}
        found = {}
        for item in data:
            if not isinstance(item, dict):
                continue
            try:
                idx = int(item.get('i'))
            except (TypeError, ValueError):
                continue
            if idx not in expected:
                continue
            value = str(item.get(field, '') or '').strip()
            if value:
                found[idx] = value
        if set(found) != expected:
            missing = sorted(expected - set(found))
            raise RuntimeError(f'AI 返回缺行: {missing[:8]}')
        return found

    if not batches:
        return {}
    result = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(2, len(batches))) as pool:
        futures = [pool.submit(run_one, b) for b in batches]
        try:
            for fut in concurrent.futures.as_completed(futures):
                if should_stop and should_stop():
                    for f in futures:
                        f.cancel()
                    raise RuntimeError('已取消')
                found = fut.result()
                result.update(found)
                done += BATCH
                if progress:
                    progress(min(total, done), total)
        except Exception:
            for f in futures:
                f.cancel()
            raise
    return result


def _glossary_terms(texts):
    terms = config().get('glossary', [])
    if not terms:
        return []
    joined = '\n'.join(str(t or '') for t in texts)
    picked = []
    for source, target in terms:
        if target and source in joined:
            picked.append((source, target))
        if len(picked) >= 40:
            break
    return picked


def _glossary_text(terms):
    if not terms:
        return ''
    return ('【术语表】（必须使用目标术语）\n' +
            '\n'.join(f'{source} → {target}' for source, target in terms))


def _cn_number(value):
    raw = str(value or '').strip()
    if not raw:
        return None
    if raw.isdigit():
        return int(raw)
    digits = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3,
              '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
    if '十' in raw:
        left, _, right = raw.partition('十')
        tens = digits.get(left, 1) if left else 1
        ones = digits.get(right, 0) if right else 0
        return tens * 10 + ones
    total = 0
    for ch in raw:
        if ch not in digits:
            return None
        total = total * 10 + digits[ch]
    return total


def _time_tuple(text):
    """Recognize 5:30 / 5点30分 / 5点半 / 五点半 / 5点一刻."""
    raw = str(text or '')
    m = re.search(r'(?<!\d)(\d{1,2})\s*[:：]\s*(\d{2})(?!\d)', raw)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(
        r'(?:(?<!\d)(\d{1,2})|([零〇一二两三四五六七八九十]{1,3}))\s*点'
        r'\s*(?:(半)|(一刻)|(三刻)|(\d{1,2})\s*分?|([零〇一二两三四五六七八九十]{1,3})\s*分?)?',
        raw)
    if m:
        hour = int(m.group(1)) if m.group(1) else _cn_number(m.group(2))
        minute = 0
        if m.group(3):
            minute = 30
        elif m.group(4):
            minute = 15
        elif m.group(5):
            minute = 45
        elif m.group(6):
            minute = int(m.group(6))
        elif m.group(7):
            minute = _cn_number(m.group(7))
        if hour is not None and minute is not None:
            return hour, minute
    return None

def _strip_time(text):
    raw = str(text or '')
    raw = re.sub(r'(?<!\d)\d{1,2}\s*[:：]\s*\d{2}(?!\d)', ' ', raw)
    raw = re.sub(
        r'(?:(?<!\d)\d{1,2}|[零〇一二两三四五六七八九十]{1,3})\s*点'
        r'\s*(?:半|一刻|三刻|(?:\d{1,2}|[零〇一二两三四五六七八九十]{1,3})\s*分?)?',
        ' ', raw)
    return raw


def _translation_numbers(text):
    return re.findall(r'\d+(?:[.,]\d+)*%?', str(text or ''))


NUMBER_CHECK_ENABLED = False


def _number_issue(src, dst):
    if not NUMBER_CHECK_ENABLED:
        return None
    src = str(src or '').strip()
    dst = str(dst or '').strip()
    src_time = _time_tuple(src)
    if src_time is not None:
        if _time_tuple(dst) != src_time:
            return 'time'
        src = _strip_time(src)
        dst = _strip_time(dst)
    src_nums = _translation_numbers(src)
    dst_nums = _translation_numbers(dst)
    if src_nums != dst_nums:
        # Compare as multisets, ignoring order (Chinese word order may move numbers).
        if sorted(src_nums) != sorted(dst_nums):
            return 'number'
    return None


def translation_number_issue(src, dst):
    """Public helper: disabled by default; returns None when number checking is off."""
    if not NUMBER_CHECK_ENABLED:
        return None
    return _number_issue(src, dst)


def _translation_issue(src, dst, terms=None):
    if not str(src or '').strip() or not str(dst or '').strip():
        return 'empty'
    if _number_issue(src, dst):
        return 'number'
    # 翻译仅供参考：术语表只放进提示词，不再做硬校验。
    return None


def _translation_ok(src, dst, terms=None):
    return _translation_issue(src, dst, terms) is None


def _translation_accept(src, dst, terms=None):
    # Number/time mismatch is a soft warning; keep the translation for manual review.
    return _translation_issue(src, dst, terms) in (None, 'number')

def _translation_prompt(batch, all_rows, context, terms=None):
    before, after = _context_for(all_rows, batch, context)
    parts = []
    if before:
        parts.append('【前文参考】（只读，不要翻译，不要返回）\n' + _context_text(before))
    parts.append('【待翻译字幕】')
    parts.append(_rows_payload(batch))
    if after:
        parts.append('【后文参考】（只读，不要翻译，不要返回）\n' + _context_text(after))
    gt = _glossary_text(terms)
    if gt:
        parts.append(gt)
    parts.append(
        '请只翻译【待翻译字幕】中每一条，返回 JSON 数组，不要解释。\n'
        '每项必须包含 i 和 translation，i 必须与待翻译条目完全一致。\n'
        '一条原文对应一条译文；禁止合并、拆分、增删条目；禁止返回前后文。\n'
        '按中文口语习惯翻译，不逐词直译；可以补出必要的主语和语气，'
        '但不得增加原文没有的事实、动作或对象。\n'
        '保留数字、日期、单位、专名、否定、条件、时态和不确定性；术语表优先。'
    )
    return '\n'.join(parts)


def _parse_translations(text, expected, source_by_id, terms=None):
    data = _json_list(text)
    found = {}
    for item in data:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get('i'))
        except (TypeError, ValueError):
            continue
        if idx not in expected or idx in found:
            continue
        value = str(item.get('translation', '') or '').strip()
        if not _translation_accept(source_by_id.get(idx, ''), value, terms):
            continue
        found[idx] = value
    return found


def _is_fatal_ai_error(exc):
    text = str(exc)
    return bool(re.search(r'(^|\D)(401|403)(\D|$)', text))


def _translate_batch(batch, all_rows, source_by_id, system, glossary=None, depth=0, temperature=0.1, quality=None):
    """Return (found, failed). Retries missing IDs, then splits, then singles."""
    results = {}
    if not batch:
        return results, set()

    terms = _glossary_terms([source_by_id.get(int(r['i']), '') for r in batch])
    prompt = _translation_prompt(batch, all_rows, CONTEXT, terms)
    pending = list(batch)
    attempts = 2

    for attempt in range(attempts):
        if should_stop_holder[0] and should_stop_holder[0]():
            raise RuntimeError('已取消')
        try:
            text = _chat([
                {'role': 'system', 'content': system},
                {'role': 'user', 'content': prompt if attempt == 0 else
                 _translation_prompt(pending, all_rows, CONTEXT, terms)},
            ], temperature=temperature, thinking=quality)
            expected = {int(r['i']) for r in pending}
            found = _parse_translations(text, expected, source_by_id, terms)
            results.update(found)
            missing = expected - set(found)
            if not missing:
                return results, set()
            # Retry only missing IDs, with the same context.
            pending = [r for r in pending if int(r['i']) in missing]
            if not pending:
                return results, set()
            prompt = _translation_prompt(pending, all_rows, CONTEXT, terms)
        except Exception as exc:
            if _is_fatal_ai_error(exc):
                raise
            if attempt == 0 and len(pending) > 1:
                # A malformed/truncated response is often batch-size related.
                # Retry once with the same batch before splitting.
                __import__('time').sleep(0.8)
                continue
            break

    # Missing/errored rows: split recursively, then single fallback.
    if len(pending) > 1 and depth < 6:
        mid = len(pending) // 2
        left_r, left_f = _translate_batch(pending[:mid], all_rows, source_by_id, system, glossary, depth + 1, temperature, quality)
        right_r, right_f = _translate_batch(pending[mid:], all_rows, source_by_id, system, glossary, depth + 1, temperature, quality)
        results.update(left_r)
        results.update(right_r)
        return results, set(left_f) | set(right_f)

    return results, {int(r['i']) for r in pending}


# Set by translate_rows during one run; used for cooperative cancellation.
should_stop_holder = [None]


def translate_rows(rows, all_rows=None, progress=None, should_stop=None,
                   use_cache=True, return_failures=True, quality=None,
                   video_key=''):
    system = (
        '你是专业影视字幕译者。把每条原文逐条翻译成自然、符合中文口语习惯的简体中文。'
        '不要逐词直译，不要保留源语言的语序；口语、缩写、省略按中文习惯处理。'
        '可以补出中文必要的主语和语气，但不得增加原文没有的事实、动作或对象。'
        '原文的感叹、反问、评价和语气要自然译出，不要只译字面导致语义变弱。'
        '按中文真实搭配选词，避免字面直译造成搭配不当。'
        '必须保留数字、金额、单位、专有名词、否定、条件、时态、不确定性和程度。'
        '术语表优先：原文含术语时，必须使用目标术语。'
        '逐条完整翻译，不得漏译从句、条件、否定、修饰成分或任何信息；'
        '不解释、不输出原文、不合并、不拆分，每条只输出译文。'
    )
    rows = [r for r in rows if str(r.get('text') or '').strip()]
    glossary = config().get('glossary', [])
    cached = {}
    todo = []
    for r in rows:
        key = _cache_key('translate', str(r['text']), 'zh', quality=quality)
        terms = _glossary_terms([str(r['text'])])
        if use_cache and _cache_has(key, 'translate', video_key):
            value = str(_cache_get(key, 'translate', video_key) or '')
            if _translation_accept(str(r['text']), value, terms):
                cached[int(r['i'])] = value
                continue
        todo.append(r)

    should_stop_holder[0] = should_stop
    results = dict(cached)
    failed = set()
    try:
        if todo:
            source_by_id = {int(r['i']): str(r['text']) for r in rows}
            batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
            done = len(cached)

            def run_one(batch):
                return _translate_batch(batch, all_rows, source_by_id, system, glossary, 0, 0.1, quality)

            with concurrent.futures.ThreadPoolExecutor(max_workers=min(2, len(batches))) as pool:
                futures = [pool.submit(run_one, b) for b in batches]
                try:
                    for fut in concurrent.futures.as_completed(futures):
                        if should_stop and should_stop():
                            for f in futures:
                                f.cancel()
                            raise RuntimeError('已取消')
                        found, bad = fut.result()
                        for i, text in found.items():
                            results[int(i)] = text
                            if use_cache:
                                _cache_put(_cache_key('translate', source_by_id[int(i)], 'zh', quality=quality),
                           text, 'translate', video_key)
                        failed |= set(bad)
                        done += len(found) + len(bad)
                        if progress:
                            progress(min(len(rows), done), len(rows))
                except Exception:
                    for f in futures:
                        f.cancel()
                    raise
    finally:
        should_stop_holder[0] = None

    # Cached successes are already in results; failures are explicit.
    if return_failures:
        return results, sorted(failed)
    return results

def _proof_language_prompt(language):
    code = str(language or '').strip().lower()[:2]
    if code == 'ja':
        return (
            '\n\n日语书写规范：这是语音识别后的日语字幕。只修正语音识别错误；'
            '没有绝对把握时给出最可能候选，并用 confidence 表示把握。'
            '按现代标准日语和字幕常用写法处理假名/汉字，不要为了“更正式”把常用假名改成生僻汉字，'
            '也不要把常用汉字硬改成假名。例如通常写假名的：いる、ある、こと、もの、できる、'
            'たくさん、すごい、やっぱり、ありがとう、こんにちは、おはよう、すみません、'
            'ください、いただく、しまう；通常写汉字的：時間、学校、先生、電車、今日、明日、'
            '友達、意味、理由、準備、説明、質問。和语词、拟声拟态词和日常口语按通常平假名写，'
            '不要随意片假名化；例如通常写“どろんこ”，不写成“ドロンコ”；通常写“きれい”，'
            '不写成“キレイ”（强调、外来语或作品固定风格除外）。同一作品的人名/专名前后写法'
            '要统一；明显的误听专名可按作品固定写法修正；没有把握时给候选并降低 confidence。'
            '助词、送假名和假名遣い按标准；保留方言、口语、角色语气和作品风格；'
            '不要改变意思、人名、数字。\n'
            '补充：中文式词或中文简化字按日语常用说法处理，例如 斑馬→シマウマ、'
            'キッチー→キッチン、郵便客→郵便局；不要写生僻的縞馬。'
            '同音异字只在有明确依据时改，没把握就给低置信度候选。'
            '角色语、古语、方言、幼儿语、口癖、歌词、拟声词和标题不要为了“更标准”而改写。'
            '同一作品的人名/专名前后统一；专名候选优先匹配同集已出现且语境一致的名字，'
            '不要因为发音相似就改成另一个已有人名；没有明确依据时降低 confidence，不要造新名字。'
            '重复词只有明显机械重复才改；结巴、强调、幼儿语造成的重复保留。'
            '标点：不要以“补停顿、补分隔、更自然”为由添加逗号、句号或引号；'
            '只有原标点确实会造成歧义时才改。'
            '疑似截断/漏词：如果句子明显停在助词或动词词干，可以给候选，但只改有把握的助词/词形，'
            'confidence 0.55–0.75，reason 注明“疑似截断/漏词”；不要凭剧情补全，不要合并句子。'
            '专名：人名/作品名中的长音、促音、小写假名不要因为“更常见”而删改；'
            '没有明确依据就保留原样。'
            '纯风格偏好、没有实际错误的表达不要返回。'
        )
    if code == 'ko':
        return (
            '\n\n韩语书写规范：这是语音识别后的韩语字幕。只修正确有把握的识别错误，'
            '按现代标准韩语修正拼写、助词、语尾和띄어쓰기（分写）；不要过度拆分或合并句子，'
            '不要把韩文改成汉字/汉文，除非原文本来就有；保留方言、口语、角色语气、人名、'
            '数字和专名；没有绝对把握时给候选并降低 confidence，不要凭剧情补写，不要改变意思。'
        )
    return ''


def normalize_spacing(text, language='', target=''):
    """Normalize sentence-internal spacing using the text-cleanup rules.

    It only changes whitespace/spacing, never punctuation content.
    """
    raw = str(text or '')
    lang = str(language or '').strip().lower()[:2]
    if target == 'secondary':
        lang = 'zh'
    protected = []

    def protect(m):
        protected.append(m.group(0))
        return f'\x00{len(protected) - 1}\x00'

    # Protect markup, URLs, emails, abbreviations and numeric tokens.
    raw = re.sub(
        r'<[^<>\n]{1,80}>|\{\\[^}\n]{1,120}\}|https?://\S+|www\.\S+|'
        r'[\w.+-]+@[\w.-]+\.\w+',
        protect, raw, flags=re.I)
    raw = re.sub(
        r'\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|Mt|vs|etc|e\.g|i\.e)\.',
        protect, raw, flags=re.I)
    raw = re.sub(r'(?:\b[A-Za-z]\.){2,}', protect, raw)
    raw = re.sub(r'\d+(?:[.,:]\d+)+', protect, raw)

    if lang in ('ja', 'zh'):
        def collapse_cjk_spaces(m):
            before = raw[m.start() - 1] if m.start() > 0 else ''
            after = raw[m.end()] if m.end() < len(raw) else ''
            # Keep one space only between two ASCII letters (an English phrase
            # embedded in Japanese/Chinese); remove all CJK/punctuation spaces.
            if (before.isascii() and before.isalpha() and
                    after.isascii() and after.isalpha()):
                return ' '
            return ''

        raw = re.sub(r'[ \t\u3000]+', collapse_cjk_spaces, raw)
        raw = re.sub(r'[ \t]+(?=[，。！？、；：）」』】》・…])', '', raw)
        raw = re.sub(r'(?<=[（「『【《・…])[ \t]+', '', raw)
        raw = re.sub(r'(?<=[，。！？、；：・…])[ \t]+', '', raw)
        raw = re.sub(r'[ \t]+(?=[,.!?;:])', '', raw)
        raw = re.sub(r'(?<=[,.!?;:])[ \t]+', '', raw)
        lines = [line.strip(' \t\u3000') for line in raw.split('\n')]
        text = '\n'.join(lines)
    else:
        raw = re.sub(r'[ \t\u3000]+', ' ', raw)
        raw = re.sub(r'\s+([,.;:!?…])', r'\1', raw)
        raw = re.sub(r'([,;:!?])(?=[A-Za-z0-9])', r'\1 ', raw)
        raw = re.sub(r'\.(?=[A-Za-z])', '. ', raw)
        lines = [line.strip(' \t\u3000') for line in raw.split('\n')]
        text = '\n'.join(lines)

    text = re.sub(r'\x00(\d+)\x00', lambda m: protected[int(m.group(1))], text)
    return text

def _apply_format_candidates(result, rows, target, language):
    lang = 'zh' if target == 'secondary' else language
    for row in rows:
        i = int(row['i'])
        src = str(row.get('text') or '')
        cleaned = normalize_spacing(src, lang, target)
        if cleaned == src:
            continue
        cur = result.get(i)
        if not cur:
            result[i] = {
                'text': cleaned,
                'confidence': 0.98,
                'reason': '空格或标点间距规范化',
            }
            continue
        new_text = normalize_spacing(str(cur.get('text') or ''), lang, target)
        if new_text != str(cur.get('text') or ''):
            cur['text'] = new_text
            reason = str(cur.get('reason') or '').strip()
            if '空格' not in reason and '标点间距' not in reason:
                cur['reason'] = (reason + '；空格/标点间距规范化').strip('；')
    return result

def _reason_looks_japanese(reason):
    han = len(re.findall(r'[\u4e00-\u9fff]', reason))
    kana = len(re.findall(r'[\u3040-\u30ff]', reason))
    if not kana:
        return False
    if han < 3:
        return True
    return (kana / float(han + kana)) > 0.35


def _fallback_reason(old, new):
    old_n = re.sub(r'[\s\W]+', '', old)
    new_n = re.sub(r'[\s\W]+', '', new)
    if old_n == new_n:
        return '标点、空格或大小写调整'
    if abs(len(old_n) - len(new_n)) <= 2:
        return '识别错字或专名写法修正'
    return '按上下文修正识别写法'


def proofread_rows(rows, target='primary', all_rows=None, progress=None,
                   should_stop=None, use_cache=True, context=CONTEXT, quality=None,
                   language='', video_key=''):
    """保守校对。target=primary 校原文，secondary 校已有译文。"""
    rows = list(rows)
    if target == 'secondary':
        system = (
            '你是字幕译文校对员。只修正已有中文译文中的明显错别字、标点、'
            '人名/专名前后不一致；不要重译，不要润色风格，不要改变原意，'
            '不要合并或拆分句子，不要修改数字、金额、否定、时态和事实。'
            '中英文/中日文标点混用时，按目标语言常用标点替换，不要新增或删除句子内容。'
            '不确定就不要改。只返回确实发生改动的条目，没有改动就返回空 corrections。'
        )
    else:
        system = (
            '你是字幕识别校对员。只修正语音识别造成的同音/近音错字、明显拼写错误、'
            '必要的大小写和标点问题。不要润色风格，不要改变原意，不要合并或拆分句子，'
            '不要修改数字、金额、专名、否定、时态和事实。'
            '中英文/中日文标点混用时，按目标语言常用标点替换，不要新增或删除句子内容；'
            '例如日文「，」改「、」，中文句中的半角逗号/句号改全角，英文句中的全角标点改半角。'
            '不确定时：如果怀疑有实际错误，给出你认为最可能的修正候选；'
            'confidence 必须按真实把握给出，不要一律高分。'
            '不要凭剧情补写，不要为了凑数修改正常表达。'
            '只返回需要修改的条目，没有改动就返回空 corrections。'
        )
        system += _proof_language_prompt(language)

    proof_kind = f'proof_{target}_{str(language or "auto").lower()[:2]}_{PROOF_PROMPT_VERSION}'
    result = {}
    todo = []
    hit = 0
    for r in rows:
        text = str(r['text'])
        key = _cache_key(proof_kind, text, target, quality=quality)
        if use_cache and _cache_has(key, 'proof', video_key):
            cached = _cache_get(key, 'proof', video_key)
            if isinstance(cached, dict):
                if cached:
                    result[int(r['i'])] = cached
                hit += 1
                continue
        todo.append(r)

    total = len(rows)
    done = hit
    if progress and hit:
        progress(min(total, done), total)

    if not todo:
        return _apply_format_candidates(result, rows, target, language)

    def run_one(batch):
        before, after = _context_for(all_rows, batch, context)
        parts = []
        if before:
            parts.append('【前文参考】（只读，不要返回）\n' + _context_text(before))
        parts.append('【待处理字幕】')
        parts.append(_rows_payload(batch))
        if after:
            parts.append('【后文参考】（只读，不要返回）\n' + _context_text(after))
        user = (
            '请校对【待处理字幕】，只返回 JSON 对象，不要解释、不要代码块：\n'
            '{"corrections":[{"i":12,"text":"修改后的完整文本",'
            '"reason":"错误类型与依据","confidence":0.9}]}\n'
            'i 必须与待处理条目一致；不要合并、拆分、增删条目；不要返回未改动的行；\n'
            'reason 必须使用简体中文，不得使用日文或英文；\n'
            'confidence 是 0–1 的 AI 自评置信度，仅在确有把握修改时给出高分。\n'
            + '\n'.join(parts)
        )
        text = _chat([
            {'role': 'system', 'content': system},
            {'role': 'user', 'content': user},
        ], thinking=quality)
        cleaned = text.strip()
        cleaned = re.sub(r'^```(?:json)?\s*', '', cleaned, flags=re.I)
        cleaned = re.sub(r'\s*```$', '', cleaned)
        a, b = cleaned.find('{'), cleaned.rfind('}')
        if a < 0 or b <= a:
            raise RuntimeError('AI 没有返回 corrections JSON')
        data = json.loads(cleaned[a:b + 1])
        allowed = {int(r['i']): str(r['text']) for r in batch}
        out = {}
        for item in (data.get('corrections') or []):
            if not isinstance(item, dict):
                continue
            try:
                idx = int(item.get('i', item.get('index')))
            except (TypeError, ValueError):
                continue
            if idx not in allowed:
                continue
            value = str(item.get('text') or item.get('corrected') or '').strip()
            if not value:
                continue
            if re.sub(r'\s+', '', value) == re.sub(r'\s+', '', allowed[idx]):
                continue
            try:
                conf = float(item.get('confidence', 0.5))
            except (TypeError, ValueError):
                conf = 0.5
            reason = str(item.get('reason') or '').strip()
            if _reason_looks_japanese(reason):
                reason = _fallback_reason(allowed[idx], value)
            out[idx] = {
                'text': value,
                'reason': reason,
                'confidence': max(0.0, min(1.0, conf)),
            }
        return out

    batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(2, len(batches))) as pool:
        futures = [pool.submit(run_one, b) for b in batches]
        try:
            for fut in concurrent.futures.as_completed(futures):
                if should_stop and should_stop():
                    for f in futures:
                        f.cancel()
                    raise RuntimeError('已取消')
                found = fut.result()
                result.update(found)
                done += BATCH
                if progress:
                    progress(min(total, done), total)
        except Exception:
            for f in futures:
                f.cancel()
            raise

    if use_cache:
        by_id = {int(r['i']): str(r['text']) for r in todo}
        for i, text in by_id.items():
            _cache_put(_cache_key(proof_kind, text, target, quality=quality),
                               result.get(i, {}), 'proof', video_key)
    return _apply_format_candidates(result, rows, target, language)
