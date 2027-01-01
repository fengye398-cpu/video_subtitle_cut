#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
视频字幕定位应用
主程序入口

功能特性：
- 根据字幕文件切割视频为独立片段
- 支持快速播放和预览
- 支持批量导出和合并
- 本地数据库管理
- 关键词搜索和筛选
"""
#前端导入没问题了，但导出还要修复
#跨项目合并导出没有问题，但是导出顺序不对，需要在优化。
#导出成提示10秒后会关闭缺陷；导出窗口删除不需要的"片段合并"按钮
#修复导入成成功提示10S自动关闭窗口已修复；增加输入目录路径按钮
#修复了"打开输入目录"报错问题；单个项目数据删除；基本能凑合用了
#2.”视频字幕定位运用“主界面的”打开缓存目录“按钮移除
# 3.“存储管理”窗口中的”项目管理“栏增加滚条、参考”视频字幕定位运用“主界面的列表增加项目管理按页面显示及首页 、上页 、自动跳转第几页 、下页、末页，自定义页数相关功能
# 4.将”储存统计“栏中的”数据库大小： 412.0 KB 缓存大小： 14.5 KB“者两个数据单独在”管理操作“右侧在开一个栏，其余的参数及”整个“储存统计”栏移除，这样项目管理窗口就更大了
#跨项目生成合并片段问题已修复；数据库大小显示问题已修复，但是清完后最低都还有40KB而不是0KB
#单个项目和多个跨项目导出时间轴和闪轴基本可以用了
#跨项目输出srt修正输出，存在时间轴重大不对会停止输出，建议重新编码，只对跨项目修正
#单项目和跨项目增加输出SRT校验
import sys
import os
import time
import traceback
from pathlib import Path

_STARTUP_T0 = time.perf_counter()
_STARTUP_LOG = Path(os.environ.get('TEMP') or os.environ.get('TMP') or '.') / 'subtitlelearn_startup.log'

# 所有 FFmpeg/FFprobe 子进程统一隐藏控制台窗口。
try:
    from core.hidden_subprocess import install as _install_hidden_subprocess
    _install_hidden_subprocess()
except Exception:
    pass


def _startup_log(message: str):
    """把启动阶段写入临时日志，方便定位冷启动慢在哪。"""
    try:
        with _STARTUP_LOG.open('a', encoding='utf-8') as f:
            f.write(f"+{(time.perf_counter() - _STARTUP_T0):7.3f}s  {message}\n")
    except Exception:
        pass

# Windows 控制台默认可能是 GBK；导出/切割日志里的 ✓ / ✗ / 日文等字符
# 直接 print 会抛 UnicodeEncodeError，不能让日志中断业务。
for _stream_name in ('stdout', 'stderr'):
    _stream = getattr(sys, _stream_name, None)
    if _stream is None:
        continue
    try:
        _stream.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


def _install_safe_print():
    import builtins
    original = builtins.print

    def safe_print(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        except UnicodeEncodeError:
            stream = kwargs.get('file') or getattr(sys, 'stdout', None)
            if stream is None:
                return None
            sep = kwargs.get('sep', ' ')
            end = kwargs.get('end', '\n')
            text = sep.join(str(a) for a in args) + end
            try:
                buf = getattr(stream, 'buffer', None)
                if buf is not None:
                    buf.write(text.encode('utf-8', 'replace'))
                    buf.flush()
                else:
                    stream.write(text.encode('ascii', 'replace').decode('ascii'))
            except Exception:
                pass
            return None
        except Exception:
            return None

    builtins.print = safe_print


def _install_safe_subprocess():
    """所有 text=True 的 ffmpeg/ffprobe 输出统一按 UTF-8 解码。"""
    import subprocess

    def _fix(kwargs):
        if kwargs.get('text') or kwargs.get('universal_newlines'):
            kwargs.setdefault('encoding', 'utf-8')
            kwargs.setdefault('errors', 'replace')
        return kwargs

    original_run = subprocess.run
    original_popen = subprocess.Popen
    original_popen_init = original_popen.__init__
    original_check_output = subprocess.check_output

    def run(*args, **kwargs):
        return original_run(*args, **_fix(kwargs))

    def popen_init(self, *args, **kwargs):
        original_popen_init(self, *args, **_fix(kwargs))

    def check_output(*args, **kwargs):
        return original_check_output(*args, **_fix(kwargs))

    subprocess.run = run
    original_popen.__init__ = popen_init
    subprocess.check_output = check_output


_install_safe_subprocess()
_install_safe_print()

# 添加项目根目录到Python路径
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

# Default launch is the subtitle editor only.  The main program (project
# library) is opt-in via --main so a normal start never creates a hidden
# MainWindow or two Tk/player stacks.
if __name__ == "__main__" and "--main" not in sys.argv:
    from editor_main import main as _editor_entry
    # Keep sys.argv intact: helper modes such as --shadowing-backend hand it to
    # a second argparse parser, which requires argv[0] to remain the program path.
    _editor_entry()
    raise SystemExit(0)
if __name__ == "__main__" and "--main" in sys.argv:
    sys.argv.remove("--main")

# 跟读导出后端入口：打包后 sys.executable 是本程序自身，
# 由 core/shadowing_export.py 以「本程序 --shadowing-backend --config x.json」启动，
# 这里直接运行导出后端并退出，不创建任何窗口。必须放在其他初始化之前。
if "--shadowing-backend" in sys.argv:
    sys.argv.remove("--shadowing-backend")
    for _name in ("stdout", "stderr"):
        # 无控制台的打包程序中 stdout/stderr 可能为 None；管道输出需要 UTF-8
        _stream = getattr(sys, _name)
        if _stream is None:
            # 打包成窗口程序（console=False）后 sys.stdout/stderr 是 None；
            # 但被父进程用管道启动时 fd 1/2 仍然有效，恢复它才能回传进度和错误。
            _fd = 1 if _name == "stdout" else 2
            _recovered = None
            try:
                import stat as _stat
                _mode = os.fstat(_fd).st_mode
                if _stat.S_ISFIFO(_mode) or _stat.S_ISREG(_mode):
                    _recovered = os.fdopen(_fd, "w", encoding="utf-8",
                                           errors="replace", buffering=1)
            except Exception:
                _recovered = None
            setattr(sys, _name, _recovered or open(os.devnull, "w", encoding="utf-8"))
        else:
            try:
                _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True, write_through=True)
            except Exception:
                pass
    # 后端启动的 ffmpeg/ffprobe 默认不弹控制台窗口（无控制台的打包程序里，子进程会各自新开可见窗口）
    if os.name == "nt":
        import subprocess as _sp
        _orig_popen_init = _sp.Popen.__init__

        def _popen_no_window(self, *args, **kwargs):
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | _sp.CREATE_NO_WINDOW
            try:
                startupinfo = kwargs.get("startupinfo") or _sp.STARTUPINFO()
                startupinfo.dwFlags |= _sp.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = _sp.SW_HIDE
                kwargs["startupinfo"] = startupinfo
            except Exception:
                pass
            _orig_popen_init(self, *args, **kwargs)

        _sp.Popen.__init__ = _popen_no_window
    import multiprocessing
    multiprocessing.freeze_support()
    from core.complete_exporter import main as _backend_main
    _code = _backend_main()
    sys.stdout.flush()
    sys.exit(_code)

# 导到 Anki 的后台入口：由字幕编辑器用同一个 exe 启动，不创建任何窗口。
# 必须在 early_ffmpeg_check / Tk 初始化之前。
if "--anki-batch" in sys.argv:
    _batch_path = ""
    _log_path = ""
    try:
        _i = sys.argv.index("--anki-batch")
        _batch_path = sys.argv[_i + 1] if _i + 1 < len(sys.argv) else ""
    except Exception:
        pass
    try:
        _j = sys.argv.index("--anki-log")
        _log_path = sys.argv[_j + 1] if _j + 1 < len(sys.argv) else ""
    except Exception:
        pass
    _stream = None
    if _log_path:
        try:
            Path(_log_path).parent.mkdir(parents=True, exist_ok=True)
            _stream = open(_log_path, "w", encoding="utf-8", errors="replace", buffering=1)
        except Exception:
            _stream = None
    if _stream is None:
        _stream = open(os.devnull, "w", encoding="utf-8")
    sys.stdout = _stream
    sys.stderr = _stream
    import multiprocessing
    multiprocessing.freeze_support()
    from core.anki_export import run_batch_cli
    _code = run_batch_cli(_batch_path, _log_path or None)
    try:
        sys.stdout.flush()
    except Exception:
        pass
    sys.exit(_code)

# WebView2 查词窗口子进程：必须放在 FFmpeg/Tk 初始化之前。
if "--lookup-web" in sys.argv:
    _idx = sys.argv.index("--lookup-web")
    _arg = sys.argv[_idx + 1] if _idx + 1 < len(sys.argv) else "{}"
    try:
        from ui.editor.lookup_web import run_web_lookup
        sys.exit(run_web_lookup([_arg]))
    except BaseException:
        import traceback as _tb
        import tempfile as _tempfile
        try:
            Path(_tempfile.gettempdir(), 'vsa_lookup_web_error.log').write_text(
                _tb.format_exc(), encoding='utf-8')
        except Exception:
            pass
        raise

# 早期FFmpeg检查，避免导入时错误
def early_ffmpeg_check():
    """在导入其他模块前进行FFmpeg检查"""
    try:
        import subprocess
        subprocess.run(
            ["ffmpeg", "-version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        )
        return True
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        # FFmpeg不可用，显示友好提示
        try:
            import tkinter as tk
            from tkinter import messagebox

            root = tk.Tk()
            root.withdraw()

            result = messagebox.askyesno(
                "FFmpeg环境配置",
                "⚠️ 检测到FFmpeg未正确配置\n\n"
                "SubtitleLearn需要FFmpeg来处理视频和音频文件。\n\n"
                "请按照以下步骤配置FFmpeg：\n"
                "1. 下载FFmpeg并解压到任意目录\n"
                "2. 将FFmpeg的bin目录添加到系统环境变量PATH中\n"
                "3. 重启应用程序\n\n"
                "是否现在打开FFmpeg下载页面？",
                icon="warning"
            )

            if result:
                import webbrowser
                webbrowser.open("https://ffmpeg.org/download.html")

            root.destroy()

        except Exception:
            # 如果GUI不可用，使用控制台输出
            print("=" * 50)
            print("⚠️  FFmpeg环境配置错误")
            print("=" * 50)
            print("SubtitleLearn需要FFmpeg来处理视频和音频文件。")
            print()
            print("请按照以下步骤配置FFmpeg：")
            print("1. 下载FFmpeg: https://ffmpeg.org/download.html")
            print("2. 解压到任意目录（如：C:\\ffmpeg）")
            print("3. 将FFmpeg的bin目录添加到系统环境变量PATH中")
            print("4. 重启应用程序")
            print("=" * 50)
            input("按回车键退出...")

        return False

# 执行早期检查
def _show_startup_splash(tk):
    """在导入重模块前先显示一个轻量启动画面。"""
    try:
        root = tk.Tk()
        root.title('SubtitleLearn - 正在启动…')
        root.overrideredirect(True)
        root.attributes('-topmost', True)
        root.configure(bg='#f7f8fa')
        tk.Label(root, text='SubtitleLearn', bg='#f7f8fa', fg='#1d2733',
                 font=('Microsoft YaHei UI', 16, 'bold')).pack(padx=36, pady=(24, 4))
        tk.Label(root, text='正在启动…', bg='#f7f8fa', fg='#66727e',
                 font=('Microsoft YaHei UI', 10)).pack(padx=36, pady=(0, 24))
        root.update_idletasks()
        w, h = max(240, root.winfo_reqwidth()), max(90, root.winfo_reqheight())
        x = max(0, (root.winfo_screenwidth() - w) // 2)
        y = max(0, (root.winfo_screenheight() - h) // 2)
        root.geometry(f'{w}x{h}+{x}+{y}')
        root.update()
        _startup_log('启动画面已显示')
        return root
    except Exception as e:
        _startup_log(f'启动画面显示失败: {e!r}')
        return None


def _close_startup_splash(root):
    if root is None:
        return
    try:
        root.destroy()
    except Exception:
        pass


def _apply_high_dpi_config():
    """在创建任何 Tk 窗口之前启用正式的高 DPI 渲染。"""
    try:
        from ui.dpi import enable_high_dpi, process_dpi_awareness
        enabled = os.environ.get('VSA_DISABLE_HIGH_DPI', '').strip().lower() not in (
            '1', 'true', 'yes', 'on')
        if enabled:
            enable_high_dpi()
            print(f"[DPI] awareness={process_dpi_awareness()}")
    except Exception as e:
        print(f"[DPI] 设置失败: {e}")


_apply_high_dpi_config()
_startup_log('DPI 初始化完成')

if not early_ffmpeg_check():
    _startup_log('FFmpeg 检查失败，退出')
    sys.exit(1)
_startup_log('FFmpeg 检查完成')

# 启动前轮转上一次统一日志：只保留一份 .prev，避免日志跨会话无限增长。
try:
    from core import diag_log as _diag_log
    _diag_log.cleanup_logs()
    _startup_log('日志轮转完成')
except Exception as _log_exc:
    _startup_log(f'日志轮转失败: {_log_exc!r}')

_SPLASH = None
try:
    import tkinter as tk
    from tkinter import messagebox

    _SPLASH = _show_startup_splash(tk)
    _startup_log('开始导入 MainWindow')
    # 导入应用模块
    from ui.main_window import MainWindow
    from config.settings import app_config
    from database.manager import db_manager
    _startup_log('MainWindow 导入完成')

except ImportError as e:
    _close_startup_splash(_SPLASH)
    print(f"导入模块失败：{e}")
    print("请确保已安装所有依赖包：")
    print("pip install -r requirements.txt")
    sys.exit(1)

def check_dependencies():
    """检查依赖项"""
    missing_deps = []

    try:
        import pysrt
    except ImportError:
        missing_deps.append("pysrt")

    # MoviePy 延迟到第一次导出时再导入，避免拖慢启动。
    os.environ['FFMPEG_BINARY'] = 'ffmpeg'
    os.environ['IMAGEIO_FFMPEG_EXE'] = 'ffmpeg'
    if 'imageio_ffmpeg' not in sys.modules:
        class FakeImageIOFFmpeg:
            def get_ffmpeg_exe(self):
                return 'ffmpeg'
        sys.modules['imageio_ffmpeg'] = FakeImageIOFFmpeg()

    # 检查其他依赖项
    if missing_deps:
        error_msg = "缺少以下依赖项：\n" + "\n".join(f"• {dep}" for dep in missing_deps)
        error_msg += "\n\n请安装缺少的依赖项后重试。"

        # 尝试显示图形界面错误
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("依赖项检查失败", error_msg)
            root.destroy()
        except:
            print(error_msg)

        return False

    return True

def setup_error_handling():
    """设置全局错误处理"""
    def handle_exception(exc_type, exc_value, exc_traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return

        error_msg = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
        print(f"未处理的异常：\n{error_msg}")

        # 尝试显示图形界面错误
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror(
                "程序错误",
                f"程序遇到未处理的错误：\n\n{exc_type.__name__}: {exc_value}\n\n"
                "详细错误信息已输出到控制台。"
            )
            root.destroy()
        except:
            pass

    sys.excepthook = handle_exception

def initialize_app():
    """初始化应用"""
    try:
        # 确保应用目录存在
        app_config.app_dir.mkdir(exist_ok=True)
        app_config.cache_dir.mkdir(exist_ok=True)

        # 初始化数据库
        db_manager.init_database()

        print(f"应用初始化完成")
        print(f"配置目录：{app_config.app_dir}")
        print(f"缓存目录：{app_config.cache_dir}")
        print(f"数据库文件：{app_config.db_file}")

        return True

    except Exception as e:
        error_msg = f"应用初始化失败：{e}"
        print(error_msg)

        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("初始化失败", error_msg)
            root.destroy()
        except:
            pass

        return False

def main():
    """主函数"""
    _startup_log('main() 开始')
    print("=" * 50)
    print("SubtitleLearn - 外语学习字幕片段工具")
    print("版本：2.7.8")
    print("=" * 50)

    # 设置错误处理
    setup_error_handling()

    # 检查依赖项
    print("检查依赖项...")
    _startup_log('开始检查依赖项')
    if not check_dependencies():
        _startup_log('依赖项检查失败')
        _close_startup_splash(_SPLASH)
        return 1
    _startup_log('依赖项检查完成')
    print("依赖项检查通过")

    # 初始化应用
    print("初始化应用...")
    _startup_log('开始初始化应用')
    if not initialize_app():
        _startup_log('应用初始化失败')
        _close_startup_splash(_SPLASH)
        return 1
    _startup_log('应用初始化完成')

    try:
        # 创建并运行主窗口
        print("启动主界面...")
        # --main always opens the project library itself; the old hidden
        # "main window + editor" startup is intentionally not used anymore.
        _startup_log('开始创建 MainWindow')
        app = MainWindow(start_in_editor=False)
        _startup_log('MainWindow 创建完成')
        # 启动画面用的是临时 Tk root；销毁后 tkinter 的默认 root 可能为空，
        # 后续设置窗口里不带 master 的 BooleanVar 会报 "no default root window"。
        try:
            tk._default_root = app.root
        except Exception:
            pass
        _close_startup_splash(_SPLASH)
        _startup_log('启动画面关闭')

        # 设置信号处理器，用于强制退出
        import signal
        def signal_handler(signum, frame):
            print(f"收到信号 {signum}，强制退出...")
            try:
                app.force_exit()
            except:
                import os
                os._exit(1)

        signal.signal(signal.SIGINT, signal_handler)
        if hasattr(signal, 'SIGTERM'):
            signal.signal(signal.SIGTERM, signal_handler)

        app.run()

        print("应用正常退出")
        return 0

    except KeyboardInterrupt:
        print("\n用户中断程序")
        return 0

    except Exception as e:
        print(f"程序运行错误：{e}")
        traceback.print_exc()
        return 1

    finally:
        _close_startup_splash(_SPLASH)
        # 清理资源
        try:
            # 播放器资源由MainWindow.on_closing()负责清理
            # 这里无需额外清理
            print("应用程序资源清理完成")

        except Exception as e:
            print(f"清理资源时异常：{e}")

        print("程序清理完成")

if __name__ == "__main__":
    _exit_code = main()
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    # 内嵌 WebView2 会创建 .NET/浏览器线程；正常 Python 退出时这些线程
    # 可能让进程悬挂。主窗口关闭和保存已在 main()/on_closing() 完成。
    os._exit(int(_exit_code or 0))
