# SubtitleLearn smoke tests

Run with the repository virtual environment:

```powershell
.\.venv\Scripts\python.exe tests\smoke_legacy_editor.py
.\.venv\Scripts\python.exe tests\smoke_legacy_lookup_tabs.py
.\.venv\Scripts\python.exe tests\smoke_legacy_features.py
.\.venv\Scripts\python.exe tests\smoke_legacy_components.py
.\.venv\Scripts\python.exe tests\smoke_legacy_layout.py
.\.venv\Scripts\python.exe tests\smoke_legacy_mask_sync.py
.\.venv\Scripts\python.exe tests\smoke_legacy_region_select.py
.\.venv\Scripts\python.exe tests\smoke_main_modes.py
.\.venv\Scripts\python.exe tests\smoke_main_editor_flow.py
.\.venv\Scripts\python.exe tests\smoke_editor_library_switch.py
.\.venv\Scripts\python.exe tests\smoke_save_as_project.py
.\.venv\Scripts\python.exe tests\smoke_project_roundtrip.py
.\.venv\Scripts\python.exe tests\smoke_old_db_schema.py
.\.venv\Scripts\python.exe tests\smoke_clip_export.py
.\.venv\Scripts\python.exe tests\smoke_settings_and_menus.py
.\.venv\Scripts\python.exe tests\smoke_player_progress.py
.\.venv\Scripts\python.exe tests\smoke_audio_envelope_cache.py
.\.venv\Scripts\python.exe tests\smoke_ruby_overrides.py
.\.venv\Scripts\python.exe tests\smoke_ruby_review_refresh.py
.\.venv\Scripts\python.exe tests\smoke_editor_loadfile_start.py
.\.venv\Scripts\python.exe tests\smoke_flat_buttons.py
.\.venv\Scripts\python.exe tests\smoke_slim_scrollbars.py
.\.venv\Scripts\python.exe tests\smoke_timeline_aegisub_theme.py
.\.venv\Scripts\python.exe tests\smoke_jump_landing_log.py
.\.venv\Scripts\python.exe tests\smoke_playhead_snap_a.py

# 先生成 video_subtitle_app\dist\SubtitleLearn 后运行：
.\.venv\Scripts\python.exe tests\smoke_packaged_selfcheck.py
```

These tests target the restored SubtitleLearn editor and main-program modes.
They use temporary user profiles/editor preferences and the bundled sample
media. `smoke_main_modes.py` checks that default launch creates only the editor
window and `--main` creates only the project-library window.
`smoke_main_editor_flow.py` opens the adapted editor from the restored main
window, verifies the project-library button, closes it to the library, and
checks that the main window is restored.
`smoke_editor_library_switch.py` starts a standalone editor, invokes its
project-library button, and checks that the editor closes while the main
program opens.
`smoke_save_as_project.py` runs the standalone editor's “存为项目” path against
a temporary profile and checks that the main-program database receives the
project and all subtitle segments.
`smoke_project_roundtrip.py` creates a temporary project, opens it through the
main program, verifies the project-mode editor, syncs an edit back to the
database and project SRT, returns to the library, and reopens the project.
`smoke_old_db_schema.py` opens a synthetic pre-bilingual database copy and
checks the automatic `text_primary` / `text_secondary` migration.
`smoke_clip_export.py` runs the editor's selected-line export through the
helper-mode subprocess and verifies a real mp4 is produced with FFmpeg.
`smoke_settings_and_menus.py` builds every editor settings page and the main
player context menu with media loaded.
`smoke_player_progress.py` checks the custom video progress strip's elapsed /
remaining clock formatting, track-to-time mapping, and seek callback.
`smoke_slim_scrollbars.py` checks the self-drawn slim scrollbars: auto-hide
when content fits, rounded track/thumb rendering, hover/drag/track-click/wheel
callbacks, and wiring on the subtitle list (vertical + horizontal) and the
waveform timeline's horizontal bar. It also verifies that a long original-text
line widens the `primary` column to its measured width so the bottom horizontal
bar appears and can be dragged to the end (in both auto-fill and manual column
modes).
`smoke_playhead_snap_a.py` checks the paused visual snap of the timeline
playhead to the active block's A point: only the drawn x is snapped (real
`playhead` value kept), no redraw / waveform regeneration, and no snap while
playing, with a draft/interval edit, with `hold_playhead` set, or on very
short blocks.
`smoke_legacy_features.py` covers embedded playback, edit/save/undo, and old
tool windows.
`smoke_legacy_layout.py` checks window-size persistence, video/right and
waveform proportions across a restart, and window fitting for 1366x768.
`smoke_legacy_mask_sync.py` checks that rebuilding the right-click player menu
does not send a mask update to MPV (which would show a spurious OSD message).
`smoke_legacy_region_select.py` checks host-to-MPV pointer and Enter forwarding
for the subtitle-mask and hard-subtitle OCR selectors, including round
edge/corner handles, resize/move cursor hints, interior dragging, and Enter
confirmation.
`smoke_legacy_components.py` requires the locally copied JP/OCR/ASR runtime
packs and exercises the local JP annotator; it does not start OCR/ASR inference.
`smoke_packaged_selfcheck.py` requires the built package; it runs the package's
self-check in an isolated user profile and verifies blank/media editor startup,
the mutually exclusive `--main` project-library startup, and that the two
windows are not created together. It also runs the packaged
`--shadowing-backend` clip exporter. Set `SUBTITLELEARN_PACKAGE_DIR` to test a
package extracted outside the repository.
