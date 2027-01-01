# -*- coding: utf-8 -*-
"""校对窗口实时同步最新原文冒烟测试（真实 JP_ANNOTATOR 组件 + 真实 Tk）。

覆盖：原文更新后原地刷新（不重建表格/不闪烁）、选中保持、无变化不重载、
getter 异常不崩、FocusIn 兜底、删行同步。
"""
import sys
import tempfile
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'video_subtitle_app'))
from core import jp_ruby  # noqa: E402
from ui.editor.ruby_review_dialog import RubyReviewDialog  # noqa: E402


def _line_col_values(dlg, line_key):
    """返回原文列里等于指定文本的 (iid, values) 列表。"""
    out = []
    for iid in dlg.tree.get_children(''):
        vals = tuple(dlg.tree.item(iid, 'values'))
        if len(vals) > 2 and vals[2] == line_key:
            out.append((iid, vals))
    return out


def test_refresh(tmp):
    entries = [
        {'start': 1.0, 'end': 3.0,
         'primary': 'ベッドで寝てなきゃダメです3年間', 'secondary': ''},
        {'start': 4.0, 'end': 6.0,
         'primary': 'これはペンです', 'secondary': ''},
    ]
    ass = jp_ruby.export_files(entries, 'ASS', tmp, language='ja', stem='t')[0]
    state = {'entries': [dict(e) for e in entries], 'fail': False}

    def getter():
        if state['fail']:
            raise RuntimeError('simulated getter failure')
        return [dict(e) for e in state['entries']]

    root = tk.Tk()
    root.withdraw()
    dlg = None
    try:
        dlg = RubyReviewDialog(
            root, getter(), ass, str(Path(tmp) / 't.ruby.json'),
            entries_getter=getter)
        dlg.win.update_idletasks()

        # 基线：注音行（寝 / 年間）的原文列带第一句原文。
        orig_line = entries[0]['primary']
        base = _line_col_values(dlg, orig_line)
        assert base, '基线原文列未显示'
        iid0, vals0 = base[0]
        dlg.tree.selection_set(iid0)
        dlg.tree.focus(iid0)
        iids_before = tuple(dlg.tree.get_children(''))
        token_before = getattr(dlg, '_load_token', 0)

        # 1) 改原文：原地更新（iid 集合不变 = 无整表重建 = 不闪烁），选中保持。
        state['entries'][0]['primary'] = '修改后的原文'
        dlg.refresh_entries()
        assert tuple(dlg.tree.get_children('')) == iids_before, '表格被整表重建'
        assert getattr(dlg, '_load_token', 0) == token_before
        vals_new = tuple(dlg.tree.item(iid0, 'values'))
        assert vals_new[2] == '修改后的原文', vals_new
        assert vals_new[4] == vals0[4] and vals_new[5] == vals0[5], \
            '自动音标/修正列不应被刷新改动'
        assert dlg.tree.selection() == (iid0,), '选中未保持'

        # 2) 签名未变化：直接早退，不做任何重载。
        dlg.refresh_entries()
        assert getattr(dlg, '_load_token', 0) == token_before

        # 3) getter 抛异常：静默返回，不崩、不改显示。
        state['fail'] = True
        dlg.refresh_entries()
        assert tuple(dlg.tree.item(iid0, 'values'))[2] == '修改后的原文'
        state['fail'] = False

        # 4) FocusIn 兜底：切回校对窗口时拉取最新原文。
        state['entries'][0]['primary'] = '切回窗口后的最新原文'
        dlg._on_dialog_focus_in()
        assert tuple(dlg.tree.item(iid0, 'values'))[2] == '切回窗口后的最新原文'

        # 5) 删行（第二行无注音，直接删除）：不崩，已有注音行原文保持。
        del state['entries'][1]
        dlg.refresh_entries()
        assert tuple(dlg.tree.item(iid0, 'values'))[2] == '切回窗口后的最新原文'
    finally:
        if dlg is not None:
            dlg._cancel_refresh()
            dlg.win.destroy()
        root.destroy()


def test_reconcile_ops(tmp):
    """删掉原文字符后对应人工注音永久移除；时间轴微调不误删。"""
    entries = [
        {'start': 1.0, 'end': 3.0,
         'primary': 'All right, run along you two. 2', 'secondary': ''},
        {'start': 4.0, 'end': 6.0,
         'primary': 'Peppa loves muddy puddles.', 'secondary': ''},
    ]
    ass = jp_ruby.export_files(entries, 'ASS', tmp, language='ja', stem='r')[0]
    sidecar = Path(tmp) / 'r.ruby.json'
    jp_ruby.save_overrides(sidecar, [
        {'op': 'sub', 'start': 1.0, 'end': 3.0,
         'surface': '99', 'occurrence': 1, 'reading': '悬空'},
        {'op': 'sub', 'start': 1.0, 'end': 3.0,
         'surface': '2', 'occurrence': 1, 'reading': '二'},
        {'op': 'sub', 'start': 1.0, 'end': 3.0,
         'surface': 'two', 'occurrence': 1, 'reading': '二'},
        {'op': 'sub', 'start': 4.0, 'end': 6.0,
         'surface': 'Peppa', 'occurrence': 1, 'reading': 'ペッパ'},
    ])
    state = {'entries': [dict(e) for e in entries], 'changes': []}

    def getter():
        return [dict(e) for e in state['entries']]

    root = tk.Tk()
    root.withdraw()
    dlg = None
    try:
        dlg = RubyReviewDialog(
            root, getter(), ass, str(sidecar),
            on_change=lambda items: state['changes'].append(list(items)),
            entries_getter=getter)
        dlg.win.update_idletasks()

        def manual_surfaces():
            return [v[3] for _iid, v in dlg._compute_rows()[0]
                    if str(v[5]).endswith('（手动）')]

        assert {'2', 'two', 'Peppa'} <= set(manual_surfaces()), manual_surfaces()
        # 0) 打开时即清理旧版残留的悬空注音并落盘。
        assert '99' not in [o['surface'] for o in dlg._operations]
        assert state['changes'] and all(
            o['surface'] != '99' for o in state['changes'][-1])

        # 1) 删掉原文里的「2」：对应手动注音永久移除，并触发自动保存落盘。
        state['entries'][0]['primary'] = 'All right, run along you two.'
        dlg.refresh_entries()
        assert '2' not in manual_surfaces(), manual_surfaces()
        assert {'two', 'Peppa'} <= set(manual_surfaces())
        assert state['changes'], '失效注音被移除后应通知落盘'
        assert all(o['surface'] != '2' for o in state['changes'][-1])

        # 2) 时间轴微调：按行对齐后保留注音并同步时间，不误删。
        state['entries'][0]['start'] = 1.05
        state['entries'][0]['end'] = 3.05
        dlg.refresh_entries()
        assert any(o['surface'] == 'two' and abs(o['start'] - 1.05) < 1e-6
                   for o in dlg._operations), dlg._operations
        assert 'two' in manual_surfaces()

        # 3) 整行删除：该行的人工注音也一并移除。
        del state['entries'][0]
        dlg.refresh_entries()
        assert [o['surface'] for o in dlg._operations] == ['Peppa']

        # 4) 新增原文：保留命中注音，并调度自动音标重读。
        state['entries'][0]['primary'] = 'Peppa loves muddy puddles. 2026'
        dlg.refresh_entries()
        assert [o['surface'] for o in dlg._operations] == ['Peppa']
        assert dlg._ann_refresh_job is not None, '应调度自动音标刷新'
    finally:
        if dlg is not None:
            dlg._cancel_refresh()
            dlg.win.destroy()
        root.destroy()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        test_refresh(tmp)
    with tempfile.TemporaryDirectory() as tmp:
        test_reconcile_ops(tmp)
    print('smoke_ruby_review_refresh OK')


if __name__ == '__main__':
    main()
