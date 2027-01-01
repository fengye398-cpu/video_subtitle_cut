# -*- coding: utf-8 -*-
"""人工注音操作（sub / mute / 自由文本 / 拆分合并 / 回退）的数据层回归测试。

全部用真实 JP_ANNOTATOR 组件跑的 layout 与回读链路，不涉及界面。
运行：.venv/Scripts/python.exe tests/smoke_ruby_overrides.py
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))

from core import jp_ruby  # noqa: E402


def _export(tmp, entries, language, stem):
    out = os.path.join(tmp, stem)
    os.makedirs(out, exist_ok=True)
    files = jp_ruby.export_files(entries, 'ASS', out, language=language, stem=stem)
    return files[0] if isinstance(files, list) else files


def _copy(src, tmp, name):
    dst = os.path.join(tmp, name)
    shutil.copyfile(src, dst)
    return dst


def _segs(path, start, end):
    return [(s['text'], s['reading']) for s in jp_ruby.line_segments(path, start, end)]


def _ann(path, start):
    return [(a['surface'], a['reading'])
            for a in jp_ruby.parse_annotations(path)
            if abs(a['start'] - start) < 0.01]


def test_reading_problem():
    assert jp_ruby.reading_problem('さん') == ''
    assert jp_ruby.reading_problem('three') == ''
    assert jp_ruby.reading_problem('three', allow_empty=True) == ''
    assert jp_ruby.reading_problem('') != ''
    for bad in ('a|b', 'a{b', 'a}b', 'a\\b', 'a\nb', 'a\tb', '!a', '<a'):
        assert jp_ruby.reading_problem(bad), bad
    assert jp_ruby.reading_problem('あ' * (jp_ruby.READING_MAX_LEN + 1)) != ''
    assert jp_ruby.reading_problem('あ' * jp_ruby.READING_MAX_LEN) == ''


def test_japanese(tmp):
    src = _export(tmp, [
        {'start': 1.0, 'end': 3.0,
         'primary': 'ベッドで寝てなきゃダメです3年間', 'secondary': ''},
        {'start': 4.0, 'end': 6.0, 'primary': 'これはペンです', 'secondary': ''},
    ], 'ja', 'ja')
    base = _segs(src, 1.0, 3.0)
    assert ('寝', 'ね') in base and ('年間', 'ねんかん') in base, base
    assert any(t.endswith('3') and not r for t, r in base), base

    # 1) 空读数段手动注音：3 → さん
    work = _copy(src, tmp, 'sub.ass')
    jp_ruby.apply_overrides(work, [
        {'op': 'sub', 'start': 1.0, 'end': 3.0, 'surface': '3',
         'reading': 'さん', 'occurrence': 1}], jp_ruby.tool_dir(), 'japanese')
    segs = _segs(work, 1.0, 3.0)
    assert ('3', 'さん') in segs, segs
    # 正文不变：整行拼回仍等于原文
    assert ''.join(t for t, _ in segs) == 'ベッドで寝てなきゃダメです3年間'
    # 回读修正表与 karaoke 注释同步
    assert ('3', 'さん') in _ann(work, 1.0), _ann(work, 1.0)
    txt = Path(work).read_text(encoding='utf-8')
    assert any(ln.startswith('Comment:') and 'karaoke' in ln.lower()
               and '3' in ln and '|<さん' in ln for ln in txt.splitlines())
    # 另一行不受影响
    assert _segs(work, 4.0, 6.0) == _segs(src, 4.0, 6.0)

    # 2) 修改手动读音：覆盖旧值，不重复叠加
    jp_ruby.apply_overrides(work, [
        {'op': 'sub', 'start': 1.0, 'end': 3.0, 'surface': '3',
         'reading': 'みっつ', 'occurrence': 1}], jp_ruby.tool_dir(), 'japanese')
    segs = _segs(work, 1.0, 3.0)
    assert [t for t, _ in segs].count('3') == 1, segs
    assert ('3', 'みっつ') in segs, segs

    # 3) 删除自动注音：年間 不再带读音，字仍在
    jp_ruby.apply_overrides(work, [
        {'op': 'sub', 'start': 1.0, 'end': 3.0, 'surface': '3',
         'reading': 'みっつ', 'occurrence': 1},
        {'op': 'mute', 'start': 1.0, 'end': 3.0, 'surface': '年間',
         'occurrence': 1},
    ], jp_ruby.tool_dir(), 'japanese')
    segs = _segs(work, 1.0, 3.0)
    assert ('年間', '') in segs, segs
    assert ('寝', 'ね') in segs and ('3', 'みっつ') in segs, segs
    assert ''.join(t for t, _ in segs) == 'ベッドで寝てなきゃダメです3年間'
    assert all(s != '年間' for s, _ in _ann(work, 1.0)), _ann(work, 1.0)

    # 4) 自由文本注音：非假名的任意文本原样使用
    work2 = _copy(src, tmp, 'free.ass')
    jp_ruby.apply_overrides(work2, [
        {'op': 'sub', 'start': 1.0, 'end': 3.0, 'surface': '3',
         'reading': 'three', 'occurrence': 1}], jp_ruby.tool_dir(), 'japanese')
    segs = _segs(work2, 1.0, 3.0)
    assert ('3', 'three') in segs, segs
    assert ('3', 'three') in _ann(work2, 1.0)
    txt = Path(work2).read_text(encoding='utf-8')
    assert '|<three' in txt

    # 5) 取消所有人工操作：从原 ASS 重新套用空操作，结果回到基线
    work3 = _copy(src, tmp, 'revert.ass')
    jp_ruby.apply_overrides(work3, [], jp_ruby.tool_dir(), 'japanese')
    assert _segs(work3, 1.0, 3.0) == base
    assert _ann(work3, 1.0) == _ann(src, 1.0)

    # 6) 非法人工操作：含禁止字符 / 目标不存在
    work4 = _copy(src, tmp, 'bad.ass')
    jp_ruby.apply_overrides(work4, [
        {'op': 'sub', 'start': 1.0, 'end': 3.0, 'surface': '3',
         'reading': 'a|b', 'occurrence': 1},
        {'op': 'sub', 'start': 1.0, 'end': 3.0, 'surface': '不存在的词',
         'reading': 'なし', 'occurrence': 1},
    ], jp_ruby.tool_dir(), 'japanese')
    assert _segs(work4, 1.0, 3.0) == base, _segs(work4, 1.0, 3.0)

    # 7) 多次命中按 occurrence 定位
    work5 = _copy(src, tmp, 'occ.ass')
    jp_ruby.apply_overrides(work5, [
        {'op': 'sub', 'start': 1.0, 'end': 3.0, 'surface': '3',
         'reading': 'さん', 'occurrence': 2}], jp_ruby.tool_dir(), 'japanese')
    # 只出现一次 3：occurrence 2 找不到，不应误改
    assert _segs(work5, 1.0, 3.0) == base, _segs(work5, 1.0, 3.0)

    # 8) 拆分与子串注音同用时：拆分先生效，子串注音作用于拆出的段
    work6 = _copy(src, tmp, 'split.ass')
    jp_ruby.apply_overrides(work6, [
        {'op': 'sub', 'start': 1.0, 'end': 3.0, 'surface': '3',
         'reading': 'さん', 'occurrence': 1},
        {'op': 'split', 'start': 1.0, 'end': 3.0, 'surface': 'てなきゃダメです3',
         'parts': [{'surface': 'てなきゃ', 'reading': 'てなきゃ'},
                   {'surface': 'ダメです', 'reading': 'だめです'},
                   {'surface': '3', 'reading': 'さん'}]},
    ], jp_ruby.tool_dir(), 'japanese')
    segs = _segs(work6, 1.0, 3.0)
    assert ('てなきゃ', 'てなきゃ') in segs, segs
    assert ('ダメです', 'だめです') in segs, segs
    # 拆出的 3 与同次操作的 sub 合并为一段，不重复
    assert [t for t, _ in segs].count('3') == 1, segs
    assert ('3', 'さん') in segs, segs
    assert ''.join(t for t, _ in segs) == 'ベッドで寝てなきゃダメです3年間'

    # 9) 合并操作仍正常
    work7 = _copy(src, tmp, 'merge.ass')
    jp_ruby.apply_overrides(work7, [
        {'op': 'merge', 'start': 1.0, 'end': 3.0,
         'surface': '寝てなきゃダメです3', 'parts': ['寝', 'てなきゃダメです3'],
         'reading': 'ねてなきゃだめさん'}], jp_ruby.tool_dir(), 'japanese')
    segs = _segs(work7, 1.0, 3.0)
    assert ('寝てなきゃダメです3', 'ねてなきゃだめさん') in segs, segs
    assert ''.join(t for t, _ in segs) == 'ベッドで寝てなきゃダメです3年間'


def test_chinese_english(tmp):
    zh = _export(tmp, [
        {'start': 1.0, 'end': 3.0, 'primary': '这是2026年的测试', 'secondary': ''},
    ], 'zh', 'zh')
    work = _copy(zh, tmp, 'zh_sub.ass')
    jp_ruby.apply_overrides(work, [
        {'op': 'sub', 'start': 1.0, 'end': 3.0, 'surface': '2026',
         'reading': 'èr líng èr liù', 'occurrence': 1}], jp_ruby.tool_dir(), 'chinese')
    segs = _segs(work, 1.0, 3.0)
    assert ('2026', 'èr líng èr liù') in segs, segs
    assert ''.join(t for t, _ in segs) == '这是2026年的测试'

    en = _export(tmp, [
        {'start': 1.0, 'end': 3.0, 'primary': 'This is a 2026 test', 'secondary': ''},
    ], 'en', 'en')
    work = _copy(en, tmp, 'en_sub.ass')
    jp_ruby.apply_overrides(work, [
        {'op': 'sub', 'start': 1.0, 'end': 3.0, 'surface': '2026',
         'reading': 'twenty twenty six', 'occurrence': 1}], jp_ruby.tool_dir(), 'english')
    segs = _segs(work, 1.0, 3.0)
    assert any(t == '2026' and r == 'twenty twenty six' for t, r in segs), segs
    # 英文空格由排版隐式保留：只比对去掉空格后的分段文字未被改动
    assert [t for t, _ in segs] == [t.strip() for t, _ in _segs(en, 1.0, 3.0)]


def main():
    ok, msg = jp_ruby.validate_tool()
    if not ok:
        print('SKIP: 注音组件不可用 -', msg)
        return 0
    test_reading_problem()
    with tempfile.TemporaryDirectory(prefix='ruby_ops_') as tmp:
        test_japanese(tmp)
        test_chinese_english(tmp)
    print('smoke_ruby_overrides OK')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
