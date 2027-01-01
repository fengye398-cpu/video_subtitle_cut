# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the restored SubtitleLearn editor and main program.

The unified entry point is main.py. Default launch opens the Tk editor only;
--main opens the old project-library MainWindow. The external runtime packs
under tools/ are copied next to the executable by build_subtitlelearn.py after
PyInstaller finishes.
"""

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

try:
    import webview as _webview
    _webview_hook = str(Path(_webview.__file__).resolve().parent / '__pyinstaller')
except Exception:
    _webview_hook = str(Path(sys.prefix) / 'Lib' / 'site-packages' / 'webview' / '__pyinstaller')

base_dir = Path(SPECPATH).resolve()

datas = [
    (str(base_dir / 'icons'), 'icons'),
    (str(base_dir / 'assets' / 'wallpapers'), 'assets/wallpapers'),
    (str(base_dir / 'mpv'), 'mpv'),
    (str(base_dir / 'ui' / 'editor' / 'yomitan-ja.js'), 'ui/editor'),
    (str(base_dir / 'ui' / 'editor' / 'yomitan_ja_entry.mjs'), 'ui/editor'),
    (str(base_dir / 'core' / 'jp_worker.py'), 'core'),
    (str(base_dir / 'Aegisub_to_Anki.py'), '.'),
    (str(base_dir / 'config' / 'export_default_config.json'), 'config'),
    (str(base_dir / 'config' / 'storage_dialog_config.json'), 'config'),
]

try:
    datas += collect_data_files('sounddevice')
except Exception:
    pass

try:
    import tkinterdnd2
    tkdnd_path = os.path.join(os.path.dirname(tkinterdnd2.__file__), 'tkdnd')
    if os.path.exists(tkdnd_path):
        datas.append((tkdnd_path, 'tkinterdnd2/tkdnd'))
except Exception:
    pass

hiddenimports = [
    'tkinter',
    'tkinter.ttk',
    'sqlite3',
    'pathlib',
    'subprocess',
    'threading',
    'tempfile',
    'json',
    'configparser',
    'psutil',
    'requests',
    'urllib3',
    'certifi',
    'charset_normalizer',
    'idna',
    'icon_manager',
    'mpv_manager',
    'help_manager',
    'Aegisub_to_Anki',
    'tkinterdnd2',
    'tkinterdnd2.TkinterDnD',
    'ui.dpi',
    'ui.subtitle_font',
    'ui.main_window',
    'ui.editor.subtitle_editor_window',
    'ui.editor.legacy_editor_window',
    'editor_main',
    'ui.editor.settings_dialog',
    'ui.editor.deepseek_web',
    'ui.editor.lookup_web',
    'ui.editor.winforms_webview',
    'ui.editor.shadowing_audio',
    'ui.editor.shadowing_store',
    'ui.editor.shadowing_dialog',
    'ui.editor.subtitle_ai_dialog',
    'ui.editor.subtitle_translate_dialog',
    'ui.editor.timeline_view',
    'ui.editor.audio_envelope',
    'ui.editor.editor_log',
    'ui.editor.prefs',
    'ui.editor.clip_export',
    'utils.app_temp',
    'sounddevice',
    '_sounddevice_data',
    'webview',
    'webview.platforms.edgechromium',
    'clr',
    'pythonnet',
    'mdict_utils',
    'xxhash',
    'zhconv',
    'orjson',
    'pysrt',
    'PIL.Image',
    'PIL.ImageOps',
    'PIL.ImageTk',
]

# The legacy editor imports many dialogs/tools lazily.  Collecting the package
# modules keeps those optional paths available without hand-maintaining a long
# import list.
hiddenimports += collect_submodules('ui')
hiddenimports += collect_submodules('core')
hiddenimports += collect_submodules('database')
hiddenimports += collect_submodules('config')
hiddenimports += collect_submodules('utils')

excludes = [
    'matplotlib',
    'pandas',
    'scipy',
    'PIL.ImageQt',
    'PyQt5',
    'PyQt6',
    'PySide2',
    'PySide6',
    'IPython',
    'jupyter',
    'notebook',
    'pytest',
    'test',
    'unittest',
    'doctest',
    'pydoc',
    'distutils',
    'setuptools',
    'pip',
    'wheel',
    'pkg_resources',
    'cv2',
    'opencv-python',
    'opencv-contrib-python',
    'opencv-python-headless',
    'PIL._avif',
    'PIL._webp_anim',
    'PIL.ImageWin',
    'PIL.FpxImagePlugin',
    'PIL.MicImagePlugin',
    'imageio_ffmpeg',
    'imageio_ffmpeg.binaries',
]

a = Analysis(
    [str(base_dir / 'main.py')],
    pathex=[str(base_dir)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[_webview_hook],
    hooksconfig={},
    runtime_hooks=[str(base_dir / 'hook-moviepy.py')],
    excludes=excludes,
    noarchive=False,
    optimize=0,
    module_collection_mode={
        'PIL': 'pyz',
    },
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='SubtitleLearn',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(base_dir / 'icons' / 'app_icon.ico'),
    version=str(base_dir / 'version_info.txt'),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='SubtitleLearn',
)
