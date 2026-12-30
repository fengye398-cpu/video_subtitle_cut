# Sest smoke tests

Run with the repository virtual environment:

```powershell
.\.venv\Scripts\python.exe tests\smoke_legacy_editor.py
.\.venv\Scripts\python.exe tests\smoke_legacy_lookup_tabs.py
.\.venv\Scripts\python.exe tests\smoke_legacy_features.py
.\.venv\Scripts\python.exe tests\smoke_legacy_components.py
.\.venv\Scripts\python.exe tests\smoke_legacy_layout.py
.\.venv\Scripts\python.exe tests\smoke_legacy_mask_sync.py
.\.venv\Scripts\python.exe tests\smoke_legacy_region_select.py

# 先生成 sest_app\dist\Sest 后运行：
.\.venv\Scripts\python.exe tests\smoke_packaged_selfcheck.py
```

These tests target the legacy editor base directly. They use temporary editor
preferences and the bundled sample media. `smoke_legacy_features.py` covers
embedded playback, edit/save/undo, and old tool windows.
`smoke_legacy_layout.py` checks window-size persistence, video/right and
waveform proportions across a restart, and window fitting for 1366x768.
`smoke_legacy_mask_sync.py` checks that rebuilding the right-click player menu
does not send a mask update to MPV (which would show a spurious OSD message).
`smoke_legacy_region_select.py` checks host-to-MPV mouse and Enter forwarding
for both the subtitle-mask selector and the hard-subtitle OCR selector.
`smoke_legacy_components.py` requires the locally copied JP/OCR/ASR runtime
packs and exercises the local JP annotator; it does not start OCR/ASR inference.
`smoke_packaged_selfcheck.py` requires the built package; it runs the package's
self-check in an isolated user profile and verifies blank/media startup.
