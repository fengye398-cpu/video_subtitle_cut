# -*- coding: utf-8 -*-
"""Standalone entry point for Sest.

Sest = Subtitle Editing & Shadowing Toolkit.
This is intentionally an independent process and repository.
"""
import argparse
import os
import sys
from pathlib import Path

import tkinter as tk
from tkinter import messagebox

# SEST_APP_DIR can point at an alternate backend checkout/package.
APP_DIR = Path(os.environ.get(
    "SEST_APP_DIR") or os.environ.get("SUBTITLELEARN_APP_DIR")
    or Path(__file__).resolve().parent)
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))


def _restore_child_streams():
    """Make stdout/stderr usable from a pythonw/PyInstaller backend child."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None:
            fd = 1 if name == "stdout" else 2
            try:
                import stat
                mode = os.fstat(fd).st_mode
                if stat.S_ISFIFO(mode) or stat.S_ISREG(mode):
                    stream = os.fdopen(
                        fd, "w", encoding="utf-8", errors="replace",
                        buffering=1,
                    )
            except Exception:
                stream = None
            if stream is None:
                stream = open(os.devnull, "w", encoding="utf-8")
            setattr(sys, name, stream)
        else:
            try:
                stream.reconfigure(
                    encoding="utf-8", errors="replace",
                    line_buffering=True, write_through=True,
                )
            except Exception:
                pass


def _patch_child_popen():
    """Hide ffmpeg/ffprobe console windows for the background exporter."""
    if os.name != "nt":
        return
    import subprocess
    if getattr(subprocess.Popen, "_sest_no_window", False):
        return
    original = subprocess.Popen.__init__

    def no_window(self, *args, **kwargs):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
        try:
            startupinfo = kwargs.get("startupinfo") or subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE
            kwargs["startupinfo"] = startupinfo
        except Exception:
            pass
        return original(self, *args, **kwargs)

    subprocess.Popen.__init__ = no_window
    subprocess.Popen._sest_no_window = True


def _run_helper_modes(argv=None):
    """Handle hidden child-process modes before creating any editor window."""
    argv = list(sys.argv if argv is None else argv)

    if "--shadowing-backend" in argv:
        try:
            argv.remove("--shadowing-backend")
            sys.argv = argv
        except ValueError:
            pass
        _restore_child_streams()
        _patch_child_popen()
        import multiprocessing
        multiprocessing.freeze_support()
        from core.complete_exporter import main as backend_main
        code = backend_main()
        try:
            sys.stdout.flush()
        except Exception:
            pass
        raise SystemExit(code)

    if "--lookup-web" in argv:
        index = argv.index("--lookup-web")
        arg = argv[index + 1] if index + 1 < len(argv) else "{}"
        try:
            from ui.editor.lookup_web import run_web_lookup
            raise SystemExit(run_web_lookup([arg]))
        except SystemExit:
            raise
        except BaseException:
            import tempfile
            import traceback
            try:
                Path(tempfile.gettempdir(), "sest_lookup_web_error.log").write_text(
                    traceback.format_exc(), encoding="utf-8")
            except Exception:
                pass
            raise


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Sest · Subtitle Editing & Shadowing Toolkit（独立进程）",
    )
    parser.add_argument(
        "--video", default="",
        help="启动时打开的视频文件；省略时使用开发样例视频",
    )
    parser.add_argument(
        "--subtitle", default="",
        help="启动时打开的字幕文件（.srt/.ass/.ssa）",
    )
    return parser.parse_args(argv)


def main(argv=None):
    _run_helper_modes(sys.argv if argv is None else argv)
    args = parse_args(argv)
    video_path = str(Path(args.video).expanduser().resolve()) if args.video else ""
    subtitle_path = str(Path(args.subtitle).expanduser().resolve()) if args.subtitle else ""
    if video_path and not Path(video_path).is_file():
        raise SystemExit(f"视频不存在：{args.video}")
    if subtitle_path and not Path(subtitle_path).is_file():
        raise SystemExit(f"字幕不存在：{args.subtitle}")

    # DPI awareness must be set before the first Tk window is created.
    try:
        from ui.dpi import enable_high_dpi
        enable_high_dpi()
    except Exception:
        pass

    from ui.editor.legacy_editor_window import SubtitleEditorWindow

    try:
        from tkinterdnd2 import TkinterDnD
        root = TkinterDnD.Tk()
    except Exception:
        root = tk.Tk()
    # The legacy editor creates its own Toplevel. Keep the host root hidden
    # so the standalone app has only one visible window.
    root.withdraw()

    if not video_path and not subtitle_path:
        sample_video = APP_DIR / "assets" / "preview_media.mp4"
        sample_subtitle = APP_DIR / "assets" / "preview_media.srt"
        if sample_video.is_file():
            video_path = str(sample_video)
        if sample_subtitle.is_file():
            subtitle_path = str(sample_subtitle)
    elif video_path and not subtitle_path:
        candidate = Path(video_path).with_suffix(".srt")
        if candidate.is_file():
            subtitle_path = str(candidate)

    try:
        legacy = SubtitleEditorWindow(
            root,
            on_closed=lambda _to_library=False: root.destroy(),
        )
        if video_path:
            legacy._load_video(video_path)
        if subtitle_path:
            legacy._load_srt(subtitle_path)
    except Exception as exc:
        try:
            messagebox.showerror("启动失败", str(exc), parent=root)
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass
        raise
    root.mainloop()
    # WebView2/CLR teardown can leave background threads behind. The editor
    # has no unsaved state yet, so force process teardown for now.
    os._exit(0)


if __name__ == "__main__":
    main()
