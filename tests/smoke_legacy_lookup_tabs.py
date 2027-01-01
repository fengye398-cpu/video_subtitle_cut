# -*- coding: utf-8 -*-
"""Verify the fixed lookup / web AI tabs and Enter switching in the legacy base."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "video_subtitle_app"
sys.path.insert(0, str(APP))
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_legacy_tabs_"))
os.environ["SUBTITLELEARN_EDITOR_PREFS"] = str(TMP / "prefs.json")
os.environ["USERPROFILE"] = str(TMP)
os.environ["HOME"] = str(TMP)

from ui.dpi import enable_high_dpi  # noqa: E402

enable_high_dpi()
from tkinterdnd2 import TkinterDnD  # noqa: E402
import ui.editor.legacy_editor_window as legacy_module  # noqa: E402

legacy_module.messagebox.showerror = lambda *a, **k: None
legacy_module.messagebox.showwarning = lambda *a, **k: None
legacy_module.messagebox.showinfo = lambda *a, **k: None
legacy_module.messagebox.askyesno = lambda *a, **k: True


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

    def check():
        try:
            legacy._load_video(str(APP / "assets" / "preview_media.mp4"))
            legacy._load_srt(str(APP / "assets" / "preview_media.srt"))
            wait(root, 3600)
            assert [legacy.lookup_dock_tabs.tab(t, "text")
                    for t in legacy.lookup_dock_tabs.tabs()] == [
                        "字幕列表", "查词助手", "网页 AI", "学习笔记"]
            assert legacy._lookup_dock_active_tab() == "list"
            assert legacy._embedded_web is None
            assert legacy._web_ai_window is None
            assert legacy._prewarm_web_started, "lookup WebView2 prewarm was not scheduled"
            assert legacy._prewarm_web_ready.wait(10.0), "lookup WebView2 prewarm timed out"
            root.update()
            assert legacy._prewarm_web is not None, "prewarmed WebView2 was not retained"

            legacy.tree.selection_set(("3",))
            legacy.tree.focus("3")
            legacy.win.focus_force()
            legacy.tree.focus_set()
            wait(root, 200)

            legacy.tree.event_generate("<Return>")
            wait(root, 1700)
            assert legacy._lookup_dock_active_tab() == "lookup"
            assert legacy.win.focus_get() is legacy.win
            assert legacy._embedded_web is not None
            assert legacy._embedded_server is not None
            assert legacy._prewarm_web is None

            # First Enter from lookup must open Web AI even before the user has
            # clicked its tab or button.
            legacy.win.focus_force()
            wait(root, 120)
            legacy.win.event_generate("<Return>")
            wait(root, 3200)
            assert legacy._lookup_dock_active_tab() == "webai"
            assert legacy._web_ai_window is not None
            assert legacy._web_ai_window.alive
            assert getattr(legacy._web_ai_window, "_embedded", False)

            # The table is covered by the tabs; Enter is handled at the
            # top-level window and keeps switching between lookup and web AI.
            legacy.win.focus_force()
            wait(root, 150)
            legacy.win.event_generate("<Return>")
            wait(root, 350)
            assert legacy._lookup_dock_active_tab() == "lookup"
            legacy.win.event_generate("<Return>")
            wait(root, 350)
            assert legacy._lookup_dock_active_tab() == "webai"

            # The lookup WebView has focus after a user click: plain Enter in
            # the page must also open Web AI (but not in editable controls).
            legacy.win.focus_force()
            wait(root, 150)
            legacy.win.event_generate("<Return>")
            wait(root, 400)
            assert legacy._lookup_dock_active_tab() == "lookup"
            legacy._embedded_web.execute_script(
                "document.body.dispatchEvent(new KeyboardEvent('keydown', "
                "{key:'Enter', code:'Enter', keyCode:13, bubbles:true, cancelable:true}))"
            )
            wait(root, 900)
            assert legacy._lookup_dock_active_tab() == "webai"

            # JS Ctrl+Enter path sends its notification back to Tk and should
            # keep keyboard focus on the editor window.
            legacy._web_ai_window._handle_web_message("vsa-webai-sent")
            wait(root, 150)
            assert legacy.win.focus_get() is legacy.win
            focus_tree = legacy.win.focus_get() is legacy.win

            # Ctrl+1 goes back to the subtitle list and focuses the table.
            legacy._on_right_tab_shortcut("list")
            wait(root, 200)
            assert legacy._lookup_dock_active_tab() == "list"
            assert legacy.win.focus_get() is legacy.tree

            legacy.show_settings("查词")
            wait(root, 500)
            assert legacy._settings_dlg is not None
            assert legacy._settings_dlg.win.winfo_exists()
            legacy._settings_dlg.win.destroy()

            print("SUBTITLELEARN_LEGACY_LOOKUP_TABS", {
                "lookup": legacy._embedded_web is not None,
                "webai": legacy._web_ai_window.alive,
                "tabs": legacy._lookup_dock_active_tab(),
                "settings": True,
                "prewarmed": True,
                "focus_tree": focus_tree,
            }, flush=True)
        except Exception:
            traceback.print_exc()
            raise
        finally:
            try:
                legacy.close(False)
            except Exception:
                pass
            root.after(350, root.destroy)

    root.after(1200, check)
    root.mainloop()
    os._exit(1 if errors else 0)


if __name__ == "__main__":
    main()
