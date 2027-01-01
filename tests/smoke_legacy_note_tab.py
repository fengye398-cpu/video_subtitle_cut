# -*- coding: utf-8 -*-
"""Verify the 学习笔记 right-side tab: default note sub-page, shortcuts, scope flush."""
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
TMP = Path(tempfile.mkdtemp(prefix="subtitlelearn_note_tab_"))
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

            tabs = [legacy.lookup_dock_tabs.tab(t, "text")
                    for t in legacy.lookup_dock_tabs.tabs()]
            assert tabs == ["字幕列表", "查词助手", "网页 AI", "学习笔记"], tabs
            assert legacy._bookmark_note_text is not None
            assert legacy._bookmark_tree is not None

            # 点击“学习笔记”标签：默认落在笔记子页，焦点进入笔记框。
            legacy._show_lookup_dock_tab("note")
            wait(root, 250)
            assert legacy._lookup_dock_active_tab() == "note"
            assert legacy._bookmark_tab_var.get() == "note"
            legacy.win.focus_force()
            legacy._bookmark_note_text.focus_set()
            wait(root, 150)
            assert legacy.win.focus_get() is legacy._bookmark_note_text
            assert legacy._bookmark_note_tab.winfo_ismapped()

            # 笔记框内窗口级快捷键不能误触发编辑器动作。
            note = legacy._bookmark_note_text
            note.delete("1.0", "end")
            note.insert("1.0", "note shortcut guard")
            note.mark_set("insert", "end-1c")
            before_tab = legacy._lookup_dock_active_tab()
            for seq in ("<Control-Key-1>", "<Control-Key-3>", "<Control-Return>",
                        "<F8>", "<Escape>"):
                note.event_generate(seq)
                wait(root, 120)
                assert legacy._lookup_dock_active_tab() == before_tab, seq
            assert legacy._web_ai_window is None
            assert note.get("1.0", "end-1c") == "note shortcut guard"

            # Ctrl+S 只保存笔记，不改变字幕表。
            entries_before = [dict(e) for e in legacy.entries]
            note.event_generate("<Control-s>")
            wait(root, 200)
            assert legacy.entries == entries_before
            scope = legacy._bookmark_scope()
            saved = (legacy._prefs.get("bookmark_notes") or {}).get(scope) or {}
            assert "note shortcut guard" in (saved.get("text") or ""), saved

            # 自动保存：输入后等 400ms 落盘。
            note.insert("end", "\nautosave line")
            wait(root, 700)
            saved = (legacy._prefs.get("bookmark_notes") or {}).get(scope) or {}
            assert "autosave line" in (saved.get("text") or ""), saved

            # 添加笔记：切到笔记子页并插入时间戳。
            legacy._show_lookup_dock_tab("list")
            wait(root, 150)
            legacy.add_note_at_current()
            wait(root, 250)
            assert legacy._lookup_dock_active_tab() == "note"
            assert legacy._bookmark_tab_var.get() == "note"
            assert "[" in note.get("1.0", "end-1c")

            # 添加书签：切到书签列表子页并写入书签。
            legacy._ask_bookmark_name = lambda *a, **k: "测试书签"
            legacy.add_bookmark_at_current()
            wait(root, 250)
            assert legacy._lookup_dock_active_tab() == "note"
            assert legacy._bookmark_tab_var.get() == "list"
            assert legacy._bookmark_tree.get_children(), "bookmark row missing"
            assert legacy._bookmark_note_tab is not None

            # 笔记条目按时间排序，条目之间空一行；书签列表也按时间升序。
            legacy._bookmark_tab_var.set("note")
            legacy._switch_bookmark_tab()
            legacy._set_bookmark_note_value({
                "text": "[00:00:05.000] B\n[00:00:01.000] A\n",
                "spans": [],
            })
            body = note.get("1.0", "end-1c")
            assert body == "[00:00:01.000] A\n\n[00:00:05.000] B\n", repr(body)
            legacy._save_bookmarks([
                {"time": 8.0, "name": "b"},
                {"time": 2.0, "name": "a"},
            ])
            wait(root, 120)
            rows = [legacy._bookmark_tree.item(i, "values")[0]
                    for i in legacy._bookmark_tree.get_children()]
            assert rows == sorted(rows), rows

            # 范围切换：未到 400ms 的笔记必须先写回旧范围，再加载新范围。
            legacy._bookmark_tab_var.set("note")
            legacy._switch_bookmark_tab()
            wait(root, 100)
            note.insert("end", "\nflush-before-switch")
            old_scope = legacy._bookmark_scope()
            new_scope = "file:" + str((TMP / "another_video.mp4").resolve())
            legacy.video_path = str(TMP / "another_video.mp4")
            legacy._attach_bookmarks()
            wait(root, 150)
            saved = (legacy._prefs.get("bookmark_notes") or {}).get(old_scope) or {}
            assert "flush-before-switch" in (saved.get("text") or ""), saved
            assert "flush-before-switch" not in note.get("1.0", "end-1c")
            # 新范围里的输入只写到新范围。
            note.insert("1.0", "new scope text")
            wait(root, 700)
            all_notes = legacy._prefs.get("bookmark_notes") or {}
            assert "new scope text" in ((all_notes.get(new_scope) or {}).get("text") or "")
            assert "new scope text" not in ((all_notes.get(old_scope) or {}).get("text") or "")

            # 关闭编辑器后没有遗留定时保存任务。
            legacy.close(False)
            wait(root, 200)
            assert legacy._bookmark_note_after is None

            print("SUBTITLELEARN_NOTE_TAB", {
                "tabs": tabs,
                "default_subtab": "note",
                "shortcuts_guarded": True,
                "scope_flush": True,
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
    os._exit(1 if errors else 0)


if __name__ == "__main__":
    main()
