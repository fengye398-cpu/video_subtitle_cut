# -*- coding: utf-8 -*-
"""Build the headless JP_ANNOTATOR attachment from source.

The build uses the active Python/PyInstaller environment. The result is copied
to ``video_subtitle_app/tools/JP_ANNOTATOR`` so the main build can find it on a
clean source checkout, and also to the main package when that package exists.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent
BUILD_PY = Path(sys.executable)
SRC = ROOT / 'jp_annotator'
WORK = ROOT / 'build_jp'
DIST = ROOT / 'jp_annotator_dist'
APP_DIST = ROOT / 'dist' / 'SubtitleLearn'
TOOLS_TARGET = ROOT / 'tools' / 'JP_ANNOTATOR'


def install_jp_annotator(target: Path) -> None:
    """Install built JP_ANNOTATOR plus its frozen-mode adjacent data."""
    target.parent.mkdir(parents=True, exist_ok=True)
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
    # 不把开发机上的个人注音规则/替换规则带进源码工具或分发包。
    for name in ('context_rules.txt', 'replacement_rules.txt'):
        for path in (target / name, target / '_internal' / name):
            try:
                if path.exists():
                    path.unlink()
                    print(f'[CLEAN] removed personal {path.relative_to(target)}')
            except OSError as exc:
                print(f'[WARN] could not remove {path}: {exc}')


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
    install_jp_annotator(TOOLS_TARGET)
    if APP_DIST.is_dir():
        try:
            install_jp_annotator(APP_DIST / 'tools' / 'JP_ANNOTATOR')
        except OSError as exc:
            # 旧分发包可能仍在运行/被占用；主打包脚本会重建 dist 并重新复制。
            print(f'[WARN] 无法更新已存在的分发包：{exc}')
    print(f'worker: {TOOLS_TARGET / "JP_ANNOTATOR.exe"}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
