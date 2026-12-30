# -*- coding: utf-8 -*-
"""Integration hooks for launching the new editor from the main program.

Nothing in the main program calls this yet. It exists so the future
integration only needs to depend on the command-line contract, not on
Tk/editor internals.
"""
from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess
import sys


APP_DIR = Path(os.environ.get(
    "SEST_APP_DIR") or os.environ.get("SUBTITLELEARN_APP_DIR")
    or Path(__file__).resolve().parents[2])


@dataclass
class EditorLaunchOptions:
    video: str = ""
    subtitle: str = ""
    # Future hooks: project loading, read-only mode, host window, etc. Extra
    # arguments are passed through unchanged so the CLI contract can grow
    # without changing this module.
    extra_args: list[str] = field(default_factory=list)
    executable: str = ""


def editor_entry_path() -> Path:
    return APP_DIR / "editor_main.py"


def build_editor_command(options: EditorLaunchOptions | None = None) -> list[str]:
    options = options or EditorLaunchOptions()
    if options.executable:
        command = [str(options.executable)]
    else:
        command = [sys.executable, str(editor_entry_path())]
    if options.video:
        command.extend(["--video", str(options.video)])
    if options.subtitle:
        command.extend(["--subtitle", str(options.subtitle)])
    command.extend(str(arg) for arg in options.extra_args)
    return command


def launch_editor(options: EditorLaunchOptions | None = None, wait: bool = False):
    """Launch the editor as a separate process and return the Popen handle.

    The main program can call this later from a menu/button. For a packaged
    standalone editor, pass EditorLaunchOptions(executable=...).
    """
    command = build_editor_command(options)
    process = subprocess.Popen(command, cwd=str(APP_DIR))
    if wait:
        process.wait()
    return process
