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

# 先生成 subtitlelearn_app\dist\SubtitleLearn 后运行：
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
`smoke_legacy_features.py` covers embedded playback, edit/save/undo, and old
tool windows.
`smoke_legacy_layout.py` checks window-size persistence, video/right and
waveform proportions across a restart, and window fitting for 1366x768.
`smoke_legacy_mask_sync.py` checks that rebuilding the right-click player menu
does not send a mask update to MPV (which would show a spurious OSD message).
`smoke_legacy_region_select.py` checks host-to-MPV mouse and Enter forwarding
for both the subtitle-mask selector and the hard-subtitle OCR selector.
`smoke_legacy_components.py` requires the locally copied JP/OCR/ASR runtime
packs and exercises the local JP annotator; it does not start OCR/ASR inference.
`smoke_packaged_selfcheck.py` requires the built package; it runs the package's
self-check in an isolated user profile and verifies blank/media editor startup,
the mutually exclusive `--main` project-library startup, and that the two
windows are not created together.
