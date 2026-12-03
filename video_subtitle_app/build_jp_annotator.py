# -*- coding: utf-8 -*-
"""Build the headless JP_ANNOTATOR attachment.

Build environment is deliberately separate from the app runtime:
    .build_jp/Scripts/python.exe
The built exe is copied below video_subtitle_app/dist/SubtitleLearn/tools.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent
BUILD_PY = PROJECT / '.venv' / 'Scripts' / 'python.exe'
if not BUILD_PY.is_file():
    BUILD_PY = PROJECT / '.build_jp' / 'Scripts' / 'python.exe'
SRC = ROOT / 'jp_annotator'
WORK = ROOT / 'build_jp'
DIST = ROOT / 'jp_annotator_dist'
APP_DIST = ROOT / 'dist' / 'SubtitleLearn'


def main() -> int:
    if not BUILD_PY.is_file():
        print(f'缺少构建环境：{BUILD_PY}')
        return 1
    args = [
        str(BUILD_PY), '-m', 'PyInstaller', '--noconfirm', '--clean',
        '--console', '--name', 'JP_ANNOTATOR',
        '--icon', str(ROOT / 'icons' / 'app_icon.ico'),
        '--distpath', str(DIST), '--workpath', str(WORK),
        '--specpath', str(ROOT), '--paths', str(SRC),
        '--add-data', f'{SRC / "ass_style.json"};.',
        '--add-data', f'{SRC / "jp_dict.sqlite"};.',
        '--add-data', f'{SRC / "en_dict.sqlite"};.',
        '--add-data', f'{SRC / "字体"};字体',
        '--collect-data', 'sudachidict_core',
        '--collect-data', 'pykakasi',
        '--hidden-import', 'kara_fx',
        '--hidden-import', 'docx_ruby',
        '--hidden-import', 'txt_ruby',
        '--hidden-import', 'ai_reviewer',
        str(SRC / 'worker_main.py'),
    ]
    subprocess.run(args, check=True)
    built = DIST / 'JP_ANNOTATOR'
    for name in ('ass_style.json', 'docx_style.json', 'ruby_template.html', '字体'):
        src = SRC / name
        dst = built / name
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        elif src.is_file():
            shutil.copy2(src, dst)
    target = APP_DIST / 'tools' / 'JP_ANNOTATOR'
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(DIST / 'JP_ANNOTATOR', target)
    # kara_fx 在 frozen 模式下从 exe 同级读取样式和字体，不是 _internal。
    for name in ('ass_style.json', 'docx_style.json', 'ruby_template.html', '字体'):
        src = SRC / name
        dst = target / name
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        elif src.is_file():
            shutil.copy2(src, dst)
    # 不把开发机上的个人注音规则/替换规则带进分发包。
    for name in ('context_rules.txt', 'replacement_rules.txt'):
        for path in (target / name, target / '_internal' / name):
            try:
                if path.exists():
                    path.unlink()
                    print(f'[CLEAN] removed personal {path.relative_to(target)}')
            except OSError as exc:
                print(f'[WARN] could not remove {path}: {exc}')
    print(f'worker: {target / "JP_ANNOTATOR.exe"}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
