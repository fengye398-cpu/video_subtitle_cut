# Sest smoke tests

Run with the repository virtual environment:

```powershell
.\.venv\Scripts\python.exe tests\smoke_import.py
.\.venv\Scripts\python.exe tests\smoke_interaction.py
.\.venv\Scripts\python.exe tests\smoke_lookup.py
.\.venv\Scripts\python.exe tests\smoke_optional_tools.py
.\.venv\Scripts\python.exe tests\smoke_learning_stats.py
.\.venv\Scripts\python.exe tests\smoke_ai_settings.py
.\.venv\Scripts\python.exe tests\smoke_lookup_settings.py
.\.venv\Scripts\python.exe tests\smoke_cache_settings.py
.\.venv\Scripts\python.exe tests\smoke_export_menu.py
.\.venv\Scripts\python.exe tests\smoke_dictionary_manager.py
.\.venv\Scripts\python.exe tests\smoke_playback.py
.\.venv\Scripts\python.exe tests\smoke_legacy_editor.py
.\.venv\Scripts\python.exe tests\smoke_legacy_lookup_tabs.py
.\.venv\Scripts\python.exe tests\smoke_legacy_components.py
.\.venv\Scripts\python.exe tests\smoke_theme.py
```

These tests use temporary editor preferences and the bundled sample media. `smoke_legacy_components.py` requires the locally copied JP/OCR/ASR runtime packs and exercises the local JP annotator; it does not start OCR/ASR inference.
