"""Compatibility shim for the legacy main program.

The old project-library window imports ``ui.editor.subtitle_editor_window``;
SubtitleLearn's editor lives in ``legacy_editor_window`` after the embedded-player
adaptation.  Keep the import path stable for the restored main program.
"""
from ui.editor.legacy_editor_window import (  # noqa: F401
    SubtitleEditorWindow,
    open_subtitle_editor,
)
