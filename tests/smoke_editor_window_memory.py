# -*- coding: utf-8 -*-
"""Window geometry memory: main window and ruby-review subwindow.

Regression checks:
- a saved main-window position/size is restored as-is (old-version behavior),
  not clamped to the screen edge on every reopen;
- moving/saving while maximized only records the zoomed flag and keeps the
  last normal geometry of the ruby-review window.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_window_memory_"))
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")

from ui.editor import prefs  # noqa: E402
from ui.editor.legacy_editor_window import SubtitleEditorWindow  # noqa: E402
from ui.editor.ruby_review_dialog import RubyReviewDialog  # noqa: E402


class FakeWin:
    def __init__(self, geom='', state='normal', sw=1536, sh=864):
        self._geom = geom
        self._state = state
        self._sw = sw
        self._sh = sh

    def update_idletasks(self):
        pass

    def geometry(self, value=None):
        if value is None:
            return self._geom
        self._geom = str(value)
        return self._geom

    def state(self, value=None):
        if value is None:
            return self._state
        self._state = str(value)

    def winfo_screenwidth(self):
        return self._sw

    def winfo_screenheight(self):
        return self._sh

    def winfo_width(self):
        return 1000

    def winfo_height(self):
        return 700

    def winfo_rootx(self):
        return 100

    def winfo_rooty(self):
        return 100


def check_main_window_restore():
    prefs.save({"window": "1300x760", "window_pos": [200, 120], "window_maximized": False})
    ed = object.__new__(SubtitleEditorWindow)
    ed._prefs = prefs.load()
    ed._prefs_saved = dict(ed._prefs)
    ed.win = FakeWin()
    ed.parent = FakeWin()
    ed._place_window()
    assert ed.win.geometry() == '1300x760+200+120', ed.win.geometry()

    # 位置完全在屏幕外时仍回到居中，不至于找不到窗口。
    ed._prefs["window_pos"] = [5000, 4000]
    ed._place_window()
    geom = ed.win.geometry()
    assert geom.startswith('1300x760+'), geom
    x, y = geom.split('+')[1:]
    assert 0 <= int(x) <= 1536 - 1300, geom
    assert 0 <= int(y) <= 864 - 760 - 40, geom


def check_ruby_review_zoomed_save():
    prefs.save({
        "ruby_review_geometry": "820x520+300+150",
        "ruby_review_zoomed": False,
    })
    dlg = object.__new__(RubyReviewDialog)
    dlg.win = FakeWin('1536x834+0+0', state='zoomed')
    dlg._geometry_job = None
    calls = []

    def on_pref(key, value):
        calls.append((key, value))
        prefs.update({key: value})

    dlg.on_pref = on_pref
    dlg._save_review_geometry()
    data = prefs.load()
    assert data["ruby_review_geometry"] == "820x520+300+150", data
    assert data["ruby_review_zoomed"] is True, data
    assert all(k != "ruby_review_geometry" for k, _v in calls), calls

    # 普通状态再保存时更新几何。
    dlg.win.state('normal')
    dlg.win.geometry('860x540+260+120')
    dlg._save_review_geometry()
    data = prefs.load()
    assert data["ruby_review_geometry"] == "860x540+260+120", data
    assert data["ruby_review_zoomed"] is False, data


def check_ruby_review_restore_not_shrunk():
    prefs.save({
        "ruby_review_geometry": "900x820+100+20",
        "ruby_review_zoomed": False,
    })
    dlg = object.__new__(RubyReviewDialog)
    dlg.win = FakeWin(sw=1536, sh=864)
    dlg._restore_review_geometry()
    assert dlg.win.geometry() == '900x820+100+20', dlg.win.geometry()


def check_negative_coords_geometry():
    """靠近屏幕左/上边缘时 Tk 输出 '+ -' 形式（如 1226x588+-10+71），
    旧正则解析失败会直接不恢复；必须两种写法都能恢复且位置不丢。"""
    from ui.dpi import parse_geometry, format_geometry
    assert parse_geometry('1226x588+-10+71') == (1226, 588, -10, 71)
    assert parse_geometry('1226x588-10+71') == (1226, 588, -10, 71)
    assert parse_geometry('1226x588+10+71') == (1226, 588, 10, 71)
    assert parse_geometry('bad') is None
    assert format_geometry(1226, 588, -10, 71) == '1226x588+-10+71'

    prefs.save({
        "ruby_review_geometry": "1226x588+-10+71",
        "ruby_review_zoomed": False,
    })
    dlg = object.__new__(RubyReviewDialog)
    dlg.win = FakeWin(sw=1536, sh=864)
    dlg._restore_review_geometry()
    assert dlg.win.geometry() == '1226x588+-10+71', dlg.win.geometry()

    # 负 y 同样原样恢复（上方副屏/贴上边缘）
    prefs.save({
        "ruby_review_geometry": "1226x588+120+-5",
        "ruby_review_zoomed": False,
    })
    dlg.win = FakeWin(sw=1536, sh=864)
    dlg._restore_review_geometry()
    assert dlg.win.geometry() == '1226x588+120+-5', dlg.win.geometry()


def check_other_windows_geometry():
    """其它窗口的几何记忆同类问题回归：
    - 副屏负坐标不再被 scale_px 夹成 1；
    - 重叠/拆分/替换/跟读共用的 _clamp_geometry 原样恢复可见位置（含负坐标），
      仅在记录位置完全离开屏幕时回退居中；
    - 查词窗口恢复不把负坐标夹回 0；
    - mpv 浮动窗口负坐标不写进 --geometry（mpv 会当成距右/下边缘）。"""
    from ui import dpi
    old_scale = dpi.ui_scale
    try:
        dpi.ui_scale = lambda: 1.25
        assert dpi.scale_coord(-8) == -10
        assert dpi.scale_coord(80) == 100
        assert dpi.scale_px(-8) == 1          # 旧行为（夹到 1），坐标不能用它
    finally:
        dpi.ui_scale = old_scale

    from ui.editor.overlap_dialog import _clamp_geometry
    parent = FakeWin()
    assert _clamp_geometry(parent, '780x390+-10+40', 780, 390) == '780x390+-10+40'
    fallback = _clamp_geometry(parent, '780x390+99999+99999', 780, 390)
    assert fallback.startswith('780x390+') and fallback != '780x390+99999+99999', fallback

    prefs.save({'lookup_window': '780x390+-10+40'})
    ed = object.__new__(SubtitleEditorWindow)
    ed._prefs = prefs.load()
    ed.win = FakeWin()
    dlg = FakeWin()
    ed._restore_lookup_geometry(dlg)
    assert dlg.geometry() == '780x390+-10+40', dlg.geometry()

    from core import mpv_window_memory as wm
    orig_enabled, orig_load = wm.memory_enabled, wm.load_geometry
    try:
        wm.memory_enabled = lambda: True
        wm.load_geometry = lambda owner='main': {'x': -10, 'y': 86, 'w': 570, 'h': 321}
        assert wm.geometry_arg() == '570x321'
        wm.load_geometry = lambda owner='main': {'x': 120, 'y': 86, 'w': 570, 'h': 321}
        assert wm.geometry_arg() == '570x321+120+86'
    finally:
        wm.memory_enabled, wm.load_geometry = orig_enabled, orig_load


def main():
    check_main_window_restore()
    check_ruby_review_zoomed_save()
    check_ruby_review_restore_not_shrunk()
    check_negative_coords_geometry()
    check_other_windows_geometry()
    print("SUBTITLELEARN_WINDOW_MEMORY", {
        "main_restore_exact": True,
        "ruby_zoomed_keeps_normal_geom": True,
        "ruby_restore_not_shrunk": True,
        "negative_coords_restore": True,
        "other_windows_geometry": True,
    }, flush=True)


if __name__ == "__main__":
    main()
