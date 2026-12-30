# -*- coding: utf-8 -*-
"""Import/path smoke test for SEST without the old repository on sys.path."""
from __future__ import annotations

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "sest_app"
sys.path.insert(0, str(APP))
os.environ.setdefault("SEST_EDITOR_ASSETS_DIR", str(APP / "assets"))


def main():
    import ui.editor.editor_window_v2 as window

    assert window.APP_DIR.resolve() == APP.resolve()
    assert window.APP_DIR.resolve().as_posix().startswith(REPO.resolve().as_posix())
    assert window.POC_DIR.is_dir()
    assert (window.POC_DIR / "mpv-2.dll").is_file()
    assert "SEST" in window.APP_DIR.parent.name.upper()
    print("SEST_IMPORT_OK", window.APP_DIR, window.POC_DIR, flush=True)


if __name__ == "__main__":
    main()
