# -*- coding: utf-8 -*-
"""Verify P-hidden video backdrop: solid color, builtin wallpaper, custom image, fallback."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_backdrop_"))
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")
os.environ["USERPROFILE"] = str(TMP)
os.environ["HOME"] = str(TMP)

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.legacy_editor_window as legacy_module  # noqa: E402
import ui.editor.settings_dialog as settings_module  # noqa: E402
from ui.editor.video_backdrop import builtin_wallpaper_path  # noqa: E402

legacy_module.messagebox.showerror = lambda *a, **k: None
legacy_module.messagebox.showwarning = lambda *a, **k: None
legacy_module.messagebox.showinfo = lambda *a, **k: None
legacy_module.messagebox.askyesno = lambda *a, **k: True


def _above_in_zorder(top_widget, bottom_widget):
    """同一父窗口内，top_widget 是否在 bottom_widget 之上（Windows Z 序）。"""
    import ctypes
    u = ctypes.windll.user32
    u.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    u.GetWindow.restype = ctypes.c_void_p
    cur = int(top_widget.winfo_id())
    bottom = int(bottom_widget.winfo_id())
    for _ in range(64):
        if cur == bottom:
            return True
        if not cur:
            return False
        cur = u.GetWindow(ctypes.c_void_p(cur), 2) or 0  # GW_HWNDNEXT
    return False


def wait(root, ms):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        root.update()
        time.sleep(0.03)


def main():
    root = TkinterDnD.Tk()
    errors = []

    def on_error(exc, val, tb):
        errors.append((exc, val, tb))
        traceback.print_exception(exc, val, tb)

    root.report_callback_exception = on_error
    legacy = legacy_module.SubtitleEditorWindow(
        root, on_closed=lambda _to_library=False: None)
    custom_src = TMP / "custom.jpg"
    shutil.copy2(builtin_wallpaper_path("01"), custom_src)

    def check():
        try:
            # 首次默认：内置壁纸 01（列车窗景），纯色仅作为兜底/可选项。
            cfg = legacy.player_backdrop_prefs()
            assert (cfg["mode"] == "builtin" and cfg["builtin"] == "01"
                    and cfg["color"] == "#243240"), cfg

            legacy._load_video(str(APP / "assets" / "preview_media.mp4"))
            legacy._load_srt(str(APP / "assets" / "preview_media.srt"))
            wait(root, 3600)
            canvas = legacy.video_backdrop
            assert canvas is not None
            # 背景层常驻并被压在视频层下面，不会盖住嵌入的 mpv 画面。
            assert legacy.video_stage.winfo_manager()
            assert not _above_in_zorder(canvas, legacy.video_stage), "backdrop covers visible video"

            # 设置页：播放分区有背景控件，切换内置图/纯色/自定义图片会立即生效。
            dlg = settings_module.SettingsDialog(legacy)
            wait(root, 300)
            # 设置侧栏：浅蓝分类导航，选中态深蓝底白字；外部 show_page 同步高亮。
            assert dlg._nav_active == "播放", dlg._nav_active
            assert dlg._nav_items["播放"][1].cget("bg") == "#0f5c8f"
            dlg.show_page("快捷键")
            wait(root, 100)
            assert dlg._nav_active == "快捷键", dlg._nav_active
            assert dlg._nav_items["快捷键"][1].cget("fg") == "#ffffff"
            assert dlg._nav_items["播放"][1].cget("bg") == "#eef4fa"
            dlg.show_page("播放")
            wait(root, 100)
            # 内置壁纸：保留旧 01~03 三张，移除旧 04~08 五张，新增 04/05 两张新图。
            assert dlg._bg_builtin_labels == [
                "宫崎骏的夏天 · 列车窗景", "宫崎骏的夏天 · 石桥溪水",
                "哆啦A梦 · 彩虹草坪", "山湖暮色", "静候长风",
            ], dlg._bg_builtin_labels
            # 背景设置的控件不能被窗口右边缘裁掉（内置图片下拉曾在第 0 行被挤出窗口）。
            win_right = dlg.win.winfo_rootx() + dlg.win.winfo_width()
            win_bottom = dlg.win.winfo_rooty() + dlg.win.winfo_height()
            for name in ('bg_mode_combo', 'bg_color_entry', 'bg_builtin_combo',
                         'bg_custom_entry', 'bg_choose_btn', 'bg_clear_btn'):
                c = getattr(dlg, name)
                assert c.winfo_rootx() + c.winfo_width() <= win_right, (
                    name, c.winfo_rootx(), c.winfo_width(), win_right)
                assert c.winfo_rooty() + c.winfo_height() <= win_bottom, (
                    name, c.winfo_rooty(), c.winfo_height(), win_bottom)
            bg_frame = dlg.bg_mode_combo.master
            assert bg_frame.winfo_rootx() + bg_frame.winfo_width() <= win_right
            assert bg_frame.winfo_rooty() + bg_frame.winfo_height() <= win_bottom
            dlg.bg_mode_var.set("内置图片")
            dlg._apply_bg_mode()
            wait(root, 350)
            assert legacy.get_pref("player_bg_mode") == "builtin"
            assert canvas._mode == "builtin"

            idx = dlg._bg_builtin_labels.index("山湖暮色")
            dlg.bg_builtin_var.set(dlg._bg_builtin_labels[idx])
            dlg._apply_bg_builtin()
            wait(root, 300)
            assert legacy.get_pref("player_bg_builtin") == "04"
            assert canvas._builtin == "04"

            # 自定义图片：通过设置页的“选择图片”写入。
            orig_ask = settings_module.filedialog.askopenfilename
            settings_module.filedialog.askopenfilename = lambda **k: str(custom_src)
            try:
                dlg._choose_bg_custom()
            finally:
                settings_module.filedialog.askopenfilename = orig_ask
            wait(root, 350)
            assert legacy.get_pref("player_bg_mode") == "custom"
            assert legacy.get_pref("player_bg_custom") == str(custom_src)
            assert canvas._mode == "custom"

            # 自定义路径失效：回退纯色，不抛异常。
            legacy.set_player_backdrop(mode="custom", custom=str(TMP / "missing.jpg"))
            wait(root, 300)

            # 自定义纯色。
            dlg.bg_mode_var.set("纯色")
            dlg._apply_bg_mode()
            dlg.bg_color_var.set("#112233")
            dlg._apply_bg_color()
            wait(root, 300)
            assert legacy.get_pref("player_bg_color") == "#112233"
            assert not _above_in_zorder(canvas, legacy.video_stage), "backdrop should stay below while playing"

            # 恢复内置图，验证 P 隐藏时背景露出、恢复时视频区重新盖住。
            legacy.set_player_backdrop(mode="builtin", builtin="01")
            wait(root, 300)
            assert canvas._src_img is not None, "builtin source not preloaded"
            legacy.hide_player()
            # 首次按 P：原图已预解码、按父容器尺寸同步出图，不等 110ms 防抖，避免先闪纯色。
            assert canvas._photo is not None, "first P did not render synchronously"
            wait(root, 350)
            assert legacy._audio_only
            # 播放器层不卸载，只把已经画好的背景层提到最上层盖住它。
            assert legacy.video_stage.winfo_manager()
            assert _above_in_zorder(canvas, legacy.video_stage), "backdrop not above video when hidden"
            assert canvas.winfo_ismapped()
            assert canvas._photo is not None, "builtin wallpaper not rendered"
            assert canvas.cget("bg").lower() == legacy.player_backdrop_prefs()["color"]

            # 隐藏状态下切到失效自定义图：回退纯色。
            legacy.set_player_backdrop(mode="custom", custom=str(TMP / "missing.jpg"))
            wait(root, 300)
            assert canvas._photo is None
            assert canvas.cget("bg").lower() == legacy.player_backdrop_prefs()["color"]

            legacy.show_player()
            wait(root, 350)
            assert legacy.video_stage.winfo_manager()
            assert not legacy._audio_only
            assert not _above_in_zorder(canvas, legacy.video_stage), "backdrop still covers restored video"

            # P 同时隐藏波形图：视频区向下变高，背景应立刻按新高度出图，底部不露底色。
            legacy.set_player_backdrop(mode="builtin", builtin="01")
            wait(root, 200)
            legacy.set_pref("p_toggle_timeline", True)
            legacy.toggle_player_visible()
            wait(root, 60)
            assert legacy._audio_only
            assert canvas._photo is not None
            assert _above_in_zorder(canvas, legacy.video_stage)
            # 图片按“宽度 × 视频区最大高度”渲染，视频区变高后直接裁剪即可铺满。
            assert canvas._photo.width() >= legacy.video_wrap.winfo_width()
            assert canvas._photo.height() >= legacy.video_wrap.winfo_height(), \
                "backdrop not filled after timeline hidden"
            legacy.toggle_player_visible()
            wait(root, 250)
            assert not legacy._audio_only

            try:
                dlg.win.destroy()
            except Exception:
                pass
            wait(root, 150)

            legacy.close(False)
            wait(root, 200)
            print("SUBTITLELEARN_BACKDROP", {
                "default_mode": "builtin",
                "builtin_rendered": True,
                "custom_rendered": True,
                "fallback_ok": True,
                "p_toggle": True,
            }, flush=True)
        except Exception:
            traceback.print_exc()
            raise
        finally:
            try:
                legacy.close(False)
            except Exception:
                pass
            root.after(300, root.destroy)

    root.after(1200, check)
    root.mainloop()
    try:
        shutil.rmtree(TMP, ignore_errors=True)
    except Exception:
        pass
    os._exit(1 if errors else 0)


if __name__ == "__main__":
    main()
