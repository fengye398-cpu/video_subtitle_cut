# -*- coding: utf-8 -*-
"""Standalone editor entry point for SubtitleLearn.

Default product launch uses main.py, which starts this editor without a
MainWindow. This module remains the direct editor entry and the shared helper
mode implementation.
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

import tkinter as tk
from tkinter import messagebox

# SUBTITLELEARN_APP_DIR can point at an alternate backend checkout/package;
# the old SEST_APP_DIR name remains supported for existing scripts.
APP_DIR = Path(os.environ.get(
    "SUBTITLELEARN_APP_DIR") or os.environ.get("SEST_APP_DIR")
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
    if getattr(subprocess.Popen, "_subtitlelearn_no_window", False):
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
    subprocess.Popen._subtitlelearn_no_window = True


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

    if "--anki-batch" in argv:
        batch_path = ""
        log_path = ""
        try:
            index = argv.index("--anki-batch")
            batch_path = argv[index + 1] if index + 1 < len(argv) else ""
        except Exception:
            pass
        try:
            index = argv.index("--anki-log")
            log_path = argv[index + 1] if index + 1 < len(argv) else ""
        except Exception:
            pass
        _restore_child_streams()
        _patch_child_popen()
        if log_path:
            try:
                Path(log_path).parent.mkdir(parents=True, exist_ok=True)
                stream = open(log_path, "w", encoding="utf-8",
                              errors="replace", buffering=1)
            except Exception:
                stream = open(os.devnull, "w", encoding="utf-8")
        else:
            stream = open(os.devnull, "w", encoding="utf-8")
        sys.stdout = stream
        sys.stderr = stream
        import multiprocessing
        multiprocessing.freeze_support()
        from core.anki_export import run_batch_cli
        code = run_batch_cli(batch_path, log_path or None)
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
                Path(tempfile.gettempdir(), "subtitlelearn_lookup_web_error.log").write_text(
                    traceback.format_exc(), encoding="utf-8")
            except Exception:
                pass
            raise

    if "--self-check" in argv:
        index = argv.index("--self-check")
        report = (argv[index + 1] if index + 1 < len(argv)
                  and not argv[index + 1].startswith("--") else "")
        raise SystemExit(_package_self_check(report))


def _package_self_check(report_path="") -> int:
    """Validate bundled runtimes from a frozen SubtitleLearn package.

    This is a hidden helper mode used by packaging/CI checks; it does not open
    the editor UI.
    """
    import json
    import tempfile
    import traceback

    result = {"ok": False}
    try:
        from config import runtime_paths
        from core import cohere_asr, hardsub_ocr, jp_ruby, local_asr

        result["editable_config_dir"] = str(runtime_paths.app_dir())
        exe = jp_ruby.annotator_exe()
        result["jp_annotator"] = str(exe)
        result["jp_validate"] = list(jp_ruby.validate_tool())
        with tempfile.TemporaryDirectory(prefix="subtitlelearn_pkg_jp_") as out:
            files = jp_ruby.export_files(
                [{"start": 0.0, "end": 2.0, "primary": "こんにちは世界",
                  "secondary": "你好世界"}],
                "ASS", out, language="ja", stem="package_selfcheck")
            result["jp_export"] = [str(path) for path in files]
            result["jp_export_ok"] = bool(files) and all(
                Path(path).is_file() and Path(path).stat().st_size > 0
                for path in files)
        try:
            jp_ruby._headless_stop()
        except Exception:
            pass

        ocr = hardsub_ocr.component_status()
        ffmpeg = hardsub_ocr.find_ffmpeg()
        ocr_present = ocr.directory.exists()
        result["ocr"] = {
            "available": ocr.ready,
            "installed": ocr_present,
            "dir": str(ocr.directory),
            "missing": list(ocr.missing),
            "ffmpeg": str(ffmpeg) if ffmpeg else "",
        }
        result["asr"] = {
            "dir": str(local_asr.runtime_dir()),
            "models_dir": str(local_asr.models_dir()),
            "cuda": local_asr.cuda_available(),
            "models": sorted(p.name for p in local_asr.models_dir().glob("*")
                             if p.suffix.lower() in (".bin", ".gguf")),
        }
        result["cohere"] = cohere_asr.binding_info()
        model, model_error = cohere_asr.resolve_model()
        result["cohere_model"] = str(model or "")
        result["cohere_model_error"] = model_error
        result["ok"] = bool(
            exe.is_file()
            and result["jp_validate"][0]
            and result["jp_export_ok"]
            and result["cohere"].get("available")
            and ((not ocr_present) or ocr.ready)
        )
    except Exception:
        result["error"] = traceback.format_exc()
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if report_path:
        try:
            Path(report_path).write_text(payload, encoding="utf-8")
        except OSError:
            pass
    else:
        try:
            print(payload)
        except Exception:
            pass
    return 0 if result.get("ok") else 1


def _project_library_command():
    """Command that opens the project-library main program only."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--main"]
    return [sys.executable, str(Path(__file__).resolve().parent / "main.py"),
            "--main"]


def _launch_project_library():
    """Start the main program in its own process for a standalone editor."""
    command = _project_library_command()
    if getattr(sys, "frozen", False):
        cwd = Path(sys.executable).resolve().parent
    else:
        cwd = Path(__file__).resolve().parent
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(command, cwd=str(cwd), **kwargs)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="SubtitleLearn（默认启动字幕编辑器；--main 启动项目库主程序）",
    )
    parser.add_argument(
        "--video", default="",
        help="启动时打开的视频文件；省略时不打开文件",
    )
    parser.add_argument(
        "--subtitle", default="",
        help="启动时打开的字幕文件（.srt/.ass/.ssa）",
    )
    return parser.parse_args(argv)


def _show_startup_splash():
    """Show the old main-program startup prompt before heavy imports.

    The default launch path is the editor, so this mirrors the splash that the
    legacy main program showed while its modules were loading.  Keep it
    topmost and borderless until the editor window has been created.
    """
    try:
        root = tk.Tk()
        root.title('SubtitleLearn - 正在启动…')
        root.overrideredirect(True)
        root.attributes('-topmost', True)
        root.configure(bg='#f7f8fa')
        tk.Label(
            root, text='SubtitleLearn', bg='#f7f8fa', fg='#1d2733',
            font=('Microsoft YaHei UI', 16, 'bold'),
        ).pack(padx=36, pady=(24, 4))
        tk.Label(
            root, text='正在启动…', bg='#f7f8fa', fg='#66727e',
            font=('Microsoft YaHei UI', 10),
        ).pack(padx=36, pady=(0, 24))
        root.update_idletasks()
        w = max(240, root.winfo_reqwidth())
        h = max(90, root.winfo_reqheight())
        x = max(0, (root.winfo_screenwidth() - w) // 2)
        y = max(0, (root.winfo_screenheight() - h) // 2)
        root.geometry(f'{w}x{h}+{x}+{y}')
        root.update()
        return root
    except Exception:
        return None


def _close_startup_splash(root):
    if root is None:
        return
    try:
        root.destroy()
    except Exception:
        pass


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

    splash = _show_startup_splash()
    root = None
    try:
        from ui.editor.legacy_editor_window import SubtitleEditorWindow

        try:
            from tkinterdnd2 import TkinterDnD
            root = TkinterDnD.Tk()
        except Exception:
            root = tk.Tk()
        # The legacy editor creates its own Toplevel. Keep the host root hidden
        # so the standalone app has only one visible window.  The splash uses a
        # temporary Tk root, so restore the default root before closing it.
        try:
            tk._default_root = root
        except Exception:
            pass
        root.withdraw()

        if video_path and not subtitle_path:
            candidate = Path(video_path).with_suffix(".srt")
            if candidate.is_file():
                subtitle_path = str(candidate)

        def _editor_closed(to_library=False):
            if to_library:
                try:
                    _launch_project_library()
                except Exception as exc:
                    try:
                        messagebox.showerror(
                            "打开项目库",
                            f"无法启动项目库主程序：\n{exc}",
                            parent=root,
                        )
                    except Exception:
                        pass
            try:
                root.destroy()
            except tk.TclError:
                pass

        legacy = SubtitleEditorWindow(
            root,
            on_closed=_editor_closed,
            show_library=True,
        )
        if video_path:
            legacy._load_video(video_path)
        if subtitle_path:
            legacy._load_srt(subtitle_path)
    except Exception as exc:
        _close_startup_splash(splash)
        splash = None
        try:
            messagebox.showerror("启动失败", str(exc), parent=root)
        except Exception:
            pass
        try:
            if root is not None:
                root.destroy()
        except Exception:
            pass
        raise
    finally:
        _close_startup_splash(splash)
    root.mainloop()
    # WebView2/CLR teardown can leave background threads behind. The editor
    # has no unsaved state yet, so force process teardown for now.
    os._exit(0)


if __name__ == "__main__":
    main()
