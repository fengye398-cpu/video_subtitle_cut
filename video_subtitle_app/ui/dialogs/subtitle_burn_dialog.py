"""
字幕压制对话框
使用 FFmpeg 将 SRT/ASS 字幕内封到视频文件，或烧录为硬字幕。
"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import os
import shutil
import subprocess
import tempfile
import threading
import time
import re
from pathlib import Path

from config.settings import app_config
from core import diag_log
from core.ffmpeg_guidance import show_ffmpeg_missing

# 尝试导入拖拽支持库
try:
    from tkinterdnd2 import DND_FILES
    DRAG_DROP_AVAILABLE = True
except ImportError:
    DRAG_DROP_AVAILABLE = False
    print("[WARN] tkinterdnd2 not available, drag-drop disabled")

# 导入图标管理器
try:
    from icon_manager import set_window_icon
    ICON_AVAILABLE = True
except ImportError:
    ICON_AVAILABLE = False
    def set_window_icon(window):
        pass


def format_elapsed(seconds: float) -> str:
    """将秒数格式化为 HH:MM:SS；不足 1 秒的耗时向上取整。"""
    value = max(0.0, float(seconds))
    total = int(value)
    if value > total:
        total += 1
    return f"{total // 3600:02d}:{(total % 3600) // 60:02d}:{total % 60:02d}"


CPU_PRESET_VALUES = (
    "ultrafast", "superfast", "veryfast", "faster", "fast",
    "medium", "slow", "slower", "veryslow",
)
GPU_PRESET_VALUES = ("p1", "p2", "p3", "p4", "p5", "p6", "p7")
DEFAULT_CPU_PRESET = "veryfast"
DEFAULT_CPU_CRF = 24
DEFAULT_GPU_PRESET = "p4"
DEFAULT_GPU_CQ = 29
_FFMPEG_TIME_RE = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")


def _clamped_int(value, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def load_burn_options() -> dict:
    """读取硬字幕 CPU/GPU 参数；异常或缺失时回退默认值。"""
    cpu_preset = str(app_config.get(
        "subtitle_burn.cpu.preset", DEFAULT_CPU_PRESET) or DEFAULT_CPU_PRESET).lower()
    if cpu_preset not in CPU_PRESET_VALUES:
        cpu_preset = DEFAULT_CPU_PRESET
    gpu_preset = str(app_config.get(
        "subtitle_burn.gpu.preset", DEFAULT_GPU_PRESET) or DEFAULT_GPU_PRESET).lower()
    if gpu_preset not in GPU_PRESET_VALUES:
        gpu_preset = DEFAULT_GPU_PRESET
    return {
        "cpu": {
            "preset": cpu_preset,
            "crf": _clamped_int(
                app_config.get("subtitle_burn.cpu.crf", DEFAULT_CPU_CRF),
                0, 51, DEFAULT_CPU_CRF),
        },
        "gpu": {
            "preset": gpu_preset,
            "cq": _clamped_int(
                app_config.get("subtitle_burn.gpu.cq", DEFAULT_GPU_CQ),
                1, 51, DEFAULT_GPU_CQ),
        },
    }


def save_burn_options(options: dict) -> None:
    app_config.set("subtitle_burn", {
        "cpu": {
            "preset": str(options["cpu"]["preset"]),
            "crf": _clamped_int(options["cpu"]["crf"], 0, 51, DEFAULT_CPU_CRF),
        },
        "gpu": {
            "preset": str(options["gpu"]["preset"]),
            "cq": _clamped_int(options["gpu"]["cq"], 1, 51, DEFAULT_GPU_CQ),
        },
    })


def probe_video_duration(video_file: str) -> float:
    """读取视频总时长；失败返回 0，后续用不确定进度显示。"""
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=nw=1:nk=1", video_file,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if result.returncode == 0:
            value = float(result.stdout.strip())
            if value > 0:
                return value
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return 0.0


def parse_ffmpeg_time(line: str) -> float | None:
    match = _FFMPEG_TIME_RE.search(line)
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


class ToolTip:
    """可复用的 tkinter 悬浮提示。"""

    def __init__(self, widget, text: str, delay: int = 350):
        self.widget = widget
        self.text = text
        self.delay = delay
        self._after_id = None
        self._tipwindow = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<Destroy>", self._on_destroy, add="+")

    def _schedule(self, event=None):
        self._cancel()
        try:
            self._after_id = self.widget.after(self.delay, self._show)
        except tk.TclError:
            self._after_id = None

    def _cancel(self):
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _show(self):
        self._after_id = None
        try:
            if not self.widget.winfo_exists() or self._tipwindow is not None:
                return
            x = self.widget.winfo_rootx()
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
            tip = tk.Toplevel(self.widget)
            tip.wm_overrideredirect(True)
            tip.wm_attributes("-topmost", True)
            tip.wm_geometry(f"+{x}+{y}")
            label = tk.Label(
                tip,
                text=self.text,
                justify=tk.LEFT,
                background="#ffffe1",
                foreground="#222222",
                relief=tk.SOLID,
                borderwidth=1,
                padx=8,
                pady=4,
                font=("Microsoft YaHei UI", 9),
            )
            label.pack()
            self._tipwindow = tip
        except tk.TclError:
            self._tipwindow = None

    def _hide(self, event=None):
        self._cancel()
        if self._tipwindow is not None:
            try:
                self._tipwindow.destroy()
            except tk.TclError:
                pass
            self._tipwindow = None

    def _on_destroy(self, event=None):
        self._hide()


class BurnOptionsDialog:
    """CPU/GPU 硬字幕编码参数设置。"""

    def __init__(self, parent):
        self.parent = parent
        self.result = False
        self.dialog = tk.Toplevel(parent)
        self.dialog.withdraw()
        self.dialog.title("硬字幕参数设置")
        self.dialog.transient(parent)
        self.dialog.resizable(False, False)
        if ICON_AVAILABLE:
            set_window_icon(self.dialog)

        options = load_burn_options()
        self.cpu_preset_var = tk.StringVar(value=options["cpu"]["preset"])
        self.cpu_crf_var = tk.StringVar(value=str(options["cpu"]["crf"]))
        self.gpu_preset_var = tk.StringVar(value=options["gpu"]["preset"])
        self.gpu_cq_var = tk.StringVar(value=str(options["gpu"]["cq"]))

        main = ttk.Frame(self.dialog, padding=14)
        main.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            main,
            text="硬字幕默认优先使用 GPU；NVENC 不可用或编码失败时自动回退 CPU。",
            foreground="#666666",
        ).pack(anchor=tk.W, pady=(0, 10))

        cpu_frame = ttk.LabelFrame(main, text="CPU 编码（libx264）", padding=10)
        cpu_frame.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(cpu_frame, text="速度 preset：").grid(row=0, column=0, sticky=tk.W, pady=3)
        ttk.Combobox(
            cpu_frame, textvariable=self.cpu_preset_var, state="readonly",
            values=CPU_PRESET_VALUES, width=18,
        ).grid(row=0, column=1, sticky=tk.W, padx=(0, 20), pady=3)
        ttk.Label(cpu_frame, text="画质 CRF：").grid(row=0, column=2, sticky=tk.W, pady=3)
        ttk.Spinbox(
            cpu_frame, from_=0, to=51, increment=1, width=6,
            textvariable=self.cpu_crf_var,
        ).grid(row=0, column=3, sticky=tk.W, pady=3)
        ttk.Label(
            cpu_frame,
            text="CRF 越小画质越高、文件越大；preset 越慢画质越高。",
            foreground="#666666",
        ).grid(row=1, column=0, columnspan=4, sticky=tk.W, pady=(4, 0))

        gpu_frame = ttk.LabelFrame(main, text="GPU 编码（hevc_nvenc）", padding=10)
        gpu_frame.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(gpu_frame, text="速度 preset：").grid(row=0, column=0, sticky=tk.W, pady=3)
        ttk.Combobox(
            gpu_frame, textvariable=self.gpu_preset_var, state="readonly",
            values=GPU_PRESET_VALUES, width=18,
        ).grid(row=0, column=1, sticky=tk.W, padx=(0, 20), pady=3)
        ttk.Label(gpu_frame, text="画质 CQ：").grid(row=0, column=2, sticky=tk.W, pady=3)
        ttk.Spinbox(
            gpu_frame, from_=1, to=51, increment=1, width=6,
            textvariable=self.gpu_cq_var,
        ).grid(row=0, column=3, sticky=tk.W, pady=3)
        ttk.Label(
            gpu_frame,
            text="CQ 越小画质越高、文件越大；p1 最快，p7 最慢。",
            foreground="#666666",
        ).grid(row=1, column=0, columnspan=4, sticky=tk.W, pady=(4, 0))

        buttons = ttk.Frame(main)
        buttons.pack(fill=tk.X, pady=(2, 0))
        ttk.Button(buttons, text="保存", command=self.save).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="恢复默认", command=self.reset_defaults).pack(
            side=tk.RIGHT, padx=(0, 6))

        self.dialog.protocol("WM_DELETE_WINDOW", self.cancel)
        self._center()
        self.dialog.deiconify()
        self.dialog.wait_visibility()
        self.dialog.grab_set()

    def _center(self):
        self.dialog.update_idletasks()
        width = max(500, self.dialog.winfo_reqwidth())
        height = max(300, self.dialog.winfo_reqheight())
        try:
            parent_x = self.parent.winfo_rootx()
            parent_y = self.parent.winfo_rooty()
            parent_w = self.parent.winfo_width()
            parent_h = self.parent.winfo_height()
        except tk.TclError:
            parent_x = parent_y = 0
            parent_w = self.dialog.winfo_screenwidth()
            parent_h = self.dialog.winfo_screenheight()
        x = parent_x + max(0, (parent_w - width) // 2)
        y = parent_y + max(0, (parent_h - height) // 2)
        self.dialog.geometry(f"{width}x{height}+{x}+{y}")

    def reset_defaults(self):
        self.cpu_preset_var.set(DEFAULT_CPU_PRESET)
        self.cpu_crf_var.set(str(DEFAULT_CPU_CRF))
        self.gpu_preset_var.set(DEFAULT_GPU_PRESET)
        self.gpu_cq_var.set(str(DEFAULT_GPU_CQ))

    def save(self):
        cpu_preset = self.cpu_preset_var.get().strip().lower()
        gpu_preset = self.gpu_preset_var.get().strip().lower()
        if cpu_preset not in CPU_PRESET_VALUES:
            messagebox.showerror("错误", "CPU 速度 preset 无效", parent=self.dialog)
            return
        if gpu_preset not in GPU_PRESET_VALUES:
            messagebox.showerror("错误", "GPU 速度 preset 无效", parent=self.dialog)
            return
        try:
            cpu_crf = int(self.cpu_crf_var.get().strip())
            gpu_cq = int(self.gpu_cq_var.get().strip())
        except ValueError:
            messagebox.showerror("错误", "请输入整数 CRF/CQ", parent=self.dialog)
            return
        if not 0 <= cpu_crf <= 51:
            messagebox.showerror("错误", "CPU CRF 范围应为 0–51", parent=self.dialog)
            return
        if not 1 <= gpu_cq <= 51:
            messagebox.showerror("错误", "GPU CQ 范围应为 1–51", parent=self.dialog)
            return
        save_burn_options({
            "cpu": {"preset": cpu_preset, "crf": cpu_crf},
            "gpu": {"preset": gpu_preset, "cq": gpu_cq},
        })
        self.result = True
        self.dialog.destroy()

    def cancel(self):
        self.result = False
        self.dialog.destroy()


class SubtitleBurnDialog:
    """字幕压制对话框"""

    def __init__(self, parent):
        self.parent = parent

        # 创建模态对话框
        self.dialog = tk.Toplevel(parent)
        self.dialog.withdraw()          # 先隐藏，界面和位置准备好后再显示，避免先出现在左上角再跳到中间
        self._alpha_hidden = False
        try:
            self.dialog.attributes('-alpha', 0.0)   # 首帧透明：等布局/主题绘制完再显示，老电脑不闪白
            self._alpha_hidden = True
        except tk.TclError:
            pass
        self.dialog.title("字幕压制")
        try:
            from ui.dpi import scale_geometry
            self.dialog.geometry(scale_geometry("900x650"))
        except Exception:
            self.dialog.geometry("900x650")
        self.dialog.resizable(True, True)
        self.dialog.transient(parent)

        # 设置窗口图标
        if ICON_AVAILABLE:
            set_window_icon(self.dialog)

        # 文件路径变量
        self.video_file = ""
        self.subtitle_file = ""
        self.output_file = ""
        self.output_dir = ""

        # 处理状态
        self.is_processing = False
        self.process = None

        # 创建UI
        self.setup_ui()

        # 设置占位符提示
        self.setup_placeholder_hints()

        # 居中显示，然后再显示窗口；先透明映射，等首帧绘制完再恢复不透明
        self.center_dialog()
        self.dialog.deiconify()
        self.dialog.update_idletasks()
        self.dialog.after(60, self._show_ready)

        # FFmpeg 检测放到窗口显示之后，避免打开瞬间被 subprocess 卡住/闪控制台
        self.dialog.after(150, self.check_ffmpeg)

    def _show_ready(self):
        """首帧绘制后恢复不透明度、置顶并设置模态；避免老电脑看到多次白屏/半成品。"""
        try:
            if not self.dialog.winfo_exists():
                return
            self.dialog.update_idletasks()
            if self._alpha_hidden:
                self.dialog.attributes('-alpha', 1.0)
                self._alpha_hidden = False
            self.dialog.lift()
            self.dialog.grab_set()
        except tk.TclError:
            pass

    def setup_ui(self):
        """设置用户界面"""
        # 主框架
        main_frame = ttk.Frame(self.dialog, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # 标题
        title_label = ttk.Label(main_frame, text="字幕压制工具", font=('Microsoft YaHei UI', 14, 'bold'))
        title_label.pack(pady=(0, 10))

        # 说明文字
        info_text = "[提示] 使用FFmpeg将SRT/ASS字幕内封或硬字幕烧录到视频文件中"
        info_label = ttk.Label(main_frame, text=info_text, foreground="#666666")
        info_label.pack(pady=(0, 10))

        # 视频文件选择
        self.create_video_frame(main_frame)

        # 字幕文件选择
        self.create_subtitle_frame(main_frame)

        # 输出文件选择
        self.create_output_frame(main_frame)

        # 按钮区域
        self.create_button_frame(main_frame)

        # 进度条
        self.create_progress_frame(main_frame)

        # 状态栏
        self.create_status_bar(main_frame)

    def create_video_frame(self, parent):
        """创建视频文件选择区域"""
        frame = ttk.LabelFrame(parent, text="视频文件 (MP4/MKV)", padding="10")
        frame.pack(fill=tk.X, pady=(0, 10))

        input_frame = ttk.Frame(frame)
        input_frame.pack(fill=tk.X)

        self.video_var = tk.StringVar()
        self.video_entry = ttk.Entry(input_frame, textvariable=self.video_var)
        self.video_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        ttk.Button(input_frame, text="浏览...", command=self.browse_video_file).pack(side=tk.LEFT)

        # 拖拽支持
        if DRAG_DROP_AVAILABLE:
            self.video_entry.drop_target_register(DND_FILES)
            self.video_entry.dnd_bind('<<Drop>>', self.on_video_drop)

    def create_subtitle_frame(self, parent):
        """创建字幕文件选择区域"""
        frame = ttk.LabelFrame(parent, text="字幕文件 (SRT/ASS)", padding="10")
        frame.pack(fill=tk.X, pady=(0, 10))

        input_frame = ttk.Frame(frame)
        input_frame.pack(fill=tk.X)

        self.subtitle_var = tk.StringVar()
        self.subtitle_entry = ttk.Entry(input_frame, textvariable=self.subtitle_var)
        self.subtitle_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        ttk.Button(input_frame, text="浏览...", command=self.browse_subtitle_file).pack(side=tk.LEFT)

        # 拖拽支持
        if DRAG_DROP_AVAILABLE:
            self.subtitle_entry.drop_target_register(DND_FILES)
            self.subtitle_entry.dnd_bind('<<Drop>>', self.on_subtitle_drop)

    def create_output_frame(self, parent):
        """创建输出目录区域"""
        frame = ttk.LabelFrame(parent, text="输出目录", padding="10")
        frame.pack(fill=tk.X, pady=(0, 10))

        input_frame = ttk.Frame(frame)
        input_frame.pack(fill=tk.X)

        self.output_var = tk.StringVar()
        self.output_entry = ttk.Entry(input_frame, textvariable=self.output_var, state='readonly')
        self.output_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        ttk.Button(input_frame, text="选择目录", command=self.select_output_dir).pack(side=tk.LEFT)

        # 自动设置输出路径
        self.video_var.trace_add("write", self.auto_set_output)
        self.subtitle_var.trace_add("write", self.auto_set_output)

    def create_button_frame(self, parent):
        """创建按钮区域"""
        frame = ttk.Frame(parent)
        frame.pack(fill=tk.X, pady=10)

        start_frame = ttk.Frame(frame)
        start_frame.pack(side=tk.LEFT, padx=(0, 5))
        self.start_btn = ttk.Button(start_frame, text="开始压制", command=self.start_burn)
        self.start_btn.pack(side=tk.LEFT)
        self.arrow_btn = ttk.Button(start_frame, text="▾", width=2, command=self.show_burn_menu)
        self.arrow_btn.pack(side=tk.LEFT)

        self.burn_menu = tk.Menu(self.dialog, tearoff=0)
        self.burn_menu.add_command(label="硬字幕烧录", command=self.start_hardsub)

        tooltip_text = "选择压制方式：默认内封字幕"
        self.start_tooltip = ToolTip(self.start_btn, tooltip_text)
        self.arrow_tooltip = ToolTip(self.arrow_btn, tooltip_text)

        ttk.Button(frame, text="输出目录", command=self.open_output_folder).pack(side=tk.LEFT, padx=5)

        self.cancel_btn = ttk.Button(frame, text="取消", command=self.cancel_burn, state=tk.DISABLED)
        self.cancel_btn.pack(side=tk.LEFT, padx=5)

        self.params_btn = ttk.Button(frame, text="参数设置", command=self.open_burn_options)
        self.params_btn.pack(side=tk.LEFT, padx=5)

        # 新增：替换模式复选框
        self.replace_mode_var = tk.BooleanVar(value=False)  # False=追加模式(默认)
        replace_checkbox = ttk.Checkbutton(
            frame,
            text="替换模式",
            variable=self.replace_mode_var
        )
        replace_checkbox.pack(side=tk.LEFT, padx=(15, 5))

        # 绑定鼠标悬浮提示
        replace_checkbox.bind('<Enter>', self.on_replace_checkbox_enter)
        replace_checkbox.bind('<Leave>', self.on_replace_checkbox_leave)

        # 绑定复选框值变化事件
        self.replace_mode_var.trace_add('write', self.on_replace_mode_change)

    def create_progress_frame(self, parent):
        """创建进度条区域"""
        frame = ttk.Frame(parent)
        frame.pack(fill=tk.X, pady=5)

        ttk.Label(frame, text="处理进度:").pack(side=tk.LEFT)

        self.progress_var = tk.DoubleVar()
        self.progress_bar = ttk.Progressbar(frame, variable=self.progress_var, maximum=100)
        self.progress_bar.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=5)

    def create_status_bar(self, parent):
        """创建状态栏"""
        frame = ttk.Frame(parent)
        frame.pack(fill=tk.X)

        self.status_var = tk.StringVar(value="就绪")
        self.status_label = ttk.Label(frame, textvariable=self.status_var, foreground="gray")
        self.status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

    def setup_placeholder_hints(self):
        """设置占位符提示"""
        # 设置初始提示文本
        if not self.video_var.get():
            self.video_entry.insert(0, "拖拽视频文件到此处或点击浏览..")
            self.video_entry.config(foreground='gray')

        if not self.subtitle_var.get():
            self.subtitle_entry.insert(0, "拖拽字幕文件到此处或点击浏览..")
            self.subtitle_entry.config(foreground='gray')

        # 绑定焦点事件
        self.video_entry.bind('<FocusIn>', self.on_video_entry_focus_in)
        self.video_entry.bind('<FocusOut>', self.on_video_entry_focus_out)
        self.subtitle_entry.bind('<FocusIn>', self.on_subtitle_entry_focus_in)
        self.subtitle_entry.bind('<FocusOut>', self.on_subtitle_entry_focus_out)

    def on_video_entry_focus_in(self, event):
        """视频输入框获得焦点 - 清除占位符"""
        if self.video_entry.get() == "拖拽视频文件到此处或点击浏览..":
            self.video_entry.delete(0, tk.END)
            self.video_entry.config(foreground='black')

    def on_video_entry_focus_out(self, event):
        """视频输入框失去焦点 - 恢复占位符"""
        if not self.video_entry.get():
            self.video_entry.insert(0, "拖拽视频文件到此处或点击浏览..")
            self.video_entry.config(foreground='gray')

    def on_subtitle_entry_focus_in(self, event):
        """字幕输入框获得焦点 - 清除占位符"""
        if self.subtitle_entry.get() == "拖拽字幕文件到此处或点击浏览..":
            self.subtitle_entry.delete(0, tk.END)
            self.subtitle_entry.config(foreground='black')

    def on_subtitle_entry_focus_out(self, event):
        """字幕输入框失去焦点 - 恢复占位符"""
        if not self.subtitle_entry.get():
            self.subtitle_entry.insert(0, "拖拽字幕文件到此处或点击浏览..")
            self.subtitle_entry.config(foreground='gray')

    def check_ffmpeg(self):
        """检查FFmpeg是否可用（只查 PATH，不在打开窗口时启动子进程/闪控制台）"""
        try:
            if not self.dialog.winfo_exists():
                return False
            if shutil.which('ffmpeg'):
                self.update_status("[成功] FFmpeg已就绪")
                return True
            self.show_ffmpeg_error()
            return False
        except Exception as e:
            self.update_status(f"[错误] FFmpeg检测失败: {e}")
            return False

    def show_ffmpeg_error(self):
        """Show detailed three-tool FFmpeg installation guidance."""
        show_ffmpeg_missing(self.dialog)
        self.update_status("[错误] 请先安装FFmpeg")
        self.start_btn.config(state=tk.DISABLED)

    def browse_video_file(self):
        """浏览选择视频文件"""
        file_path = filedialog.askopenfilename(
            parent=self.dialog,
            title="选择视频文件",
            filetypes=[
                ("视频文件", "*.mp4 *.mkv"),
                ("MP4文件", "*.mp4"),
                ("MKV文件", "*.mkv"),
                ("所有文件", "*.*")
            ]
        )
        self._restore_focus()
        if file_path:
            # 清除占位符
            if self.video_entry.get() == "拖拽视频文件到此处或点击浏览..":
                self.video_entry.delete(0, tk.END)
                self.video_entry.config(foreground='black')
            self.video_var.set(file_path)
            self.update_status(f"[成功] 已选择视频: {os.path.basename(file_path)}")

    def browse_subtitle_file(self):
        """浏览选择字幕文件"""
        file_path = filedialog.askopenfilename(
            parent=self.dialog,
            title="选择字幕文件",
            filetypes=[
                ("字幕文件", "*.srt *.ass"),
                ("SRT文件", "*.srt"),
                ("ASS文件", "*.ass"),
                ("所有文件", "*.*")
            ]
        )
        self._restore_focus()
        if file_path:
            # 清除占位符
            if self.subtitle_entry.get() == "拖拽字幕文件到此处或点击浏览..":
                self.subtitle_entry.delete(0, tk.END)
                self.subtitle_entry.config(foreground='black')
            self.subtitle_var.set(file_path)
            self.update_status(f"[成功] 已选择字幕: {os.path.basename(file_path)}")

    def select_output_dir(self):
        """选择输出目录"""
        directory = filedialog.askdirectory(title="选择输出目录", parent=self.dialog)
        self._restore_focus()
        if directory:
            # 更新输出目录（这将触发auto_set_output重新设置输出文件名）
            self.output_var.set(directory)
            self.update_status(f"[成功] 已选择输出目录: {directory}")

    def browse_output_file(self):
        """浏览选择输出文件"""
        file_path = filedialog.asksaveasfilename(
            parent=self.dialog,
            title="保存输出文件",
            defaultextension=".mkv",
            filetypes=[
                ("MKV文件", "*.mkv"),
                ("所有文件", "*.*")
            ]
        )
        self._restore_focus()
        if file_path:
            self.output_var.set(file_path)
            self.update_status(f"[成功] 已设置输出: {os.path.basename(file_path)}")

    def on_video_drop(self, event):
        """处理视频文件拖拽"""
        try:
            file_path = self.parse_drop_file(event.data)
            if file_path:
                ext = os.path.splitext(file_path)[1].lower()
                if ext in ['.mp4', '.mkv']:
                    # 清除占位符
                    if self.video_entry.get() == "拖拽视频文件到此处或点击浏览..":
                        self.video_entry.delete(0, tk.END)
                        self.video_entry.config(foreground='black')
                    self.video_var.set(file_path)
                    self.update_status(f"[成功] 已拖入视频: {os.path.basename(file_path)}")
                else:
                    messagebox.showwarning("警告", "[警告] 请拖入MP4或MKV视频文件", parent=self.dialog)
        except Exception as e:
            print(f"[字幕压制] 拖拽处理失败: {e}")

    def on_subtitle_drop(self, event):
        """处理字幕文件拖拽"""
        try:
            file_path = self.parse_drop_file(event.data)
            if file_path:
                ext = os.path.splitext(file_path)[1].lower()
                if ext in ['.srt', '.ass']:
                    # 清除占位符
                    if self.subtitle_entry.get() == "拖拽字幕文件到此处或点击浏览..":
                        self.subtitle_entry.delete(0, tk.END)
                        self.subtitle_entry.config(foreground='black')
                    self.subtitle_var.set(file_path)
                    self.update_status(f"[成功] 已拖入字幕: {os.path.basename(file_path)}")
                else:
                    messagebox.showwarning("警告", "[警告] 请拖入SRT或ASS字幕文件", parent=self.dialog)
        except Exception as e:
            print(f"[字幕压制] 拖拽处理失败: {e}")

    def parse_drop_file(self, data):
        """解析拖拽的文件数据"""
        # 移除大括号和引号
        file_path = data.strip().strip('{}').strip('"').strip("'")
        if os.path.exists(file_path):
            return file_path
        return None

    def auto_set_output(self, *args):
        """自动设置输出目录路径"""
        video_path = self.video_var.get().strip()
        # 排除占位符文本
        if video_path and video_path != "拖拽视频文件到此处或点击浏览.." and os.path.exists(video_path):
            # 自动设置输出目录为视频所在目录
            video_dir = os.path.dirname(video_path)

            if not self.output_var.get():
                # 设置输出目录路径（不是具体文件）
                self.output_var.set(video_dir)
                print(f"[字幕压制] 自动设置输出目录: {video_dir}")

            # 如果已设置了目录，检查是否需要更新防覆盖序号
            elif self.output_var.get() != video_dir:
                self.output_var.set(video_dir)
                print(f"[字幕压制] 更新输出目录: {video_dir}")

    def validate_inputs(self):
        """验证输入"""
        video_file = self.video_var.get().strip()
        subtitle_file = self.subtitle_var.get().strip()
        output_dir = self.output_var.get().strip()

        self._tool_log(
            f"校验输入: video={bool(video_file)} subtitle={bool(subtitle_file)} "
            f"output={bool(output_dir)} dialog_state={self.dialog.state()}")

        # 排除占位符文本
        if not video_file or video_file == "拖拽视频文件到此处或点击浏览..":
            self.update_status("[警告] 请选择视频文件")
            self._tool_log("校验失败: 未选择视频文件")
            return False

        if not os.path.exists(video_file):
            messagebox.showerror("错误", f"[错误] 视频文件不存在:\n{video_file}", parent=self.dialog)
            return False

        # 排除占位符文本
        if not subtitle_file or subtitle_file == "拖拽字幕文件到此处或点击浏览..":
            self.update_status("[警告] 请选择字幕文件")
            self._tool_log("校验失败: 未选择字幕文件")
            return False

        if not os.path.exists(subtitle_file):
            messagebox.showerror("错误", f"[错误] 字幕文件不存在:\n{subtitle_file}", parent=self.dialog)
            return False

        if not output_dir:
            self.update_status("[警告] 请选择输出目录")
            self._tool_log("校验失败: 未选择输出目录")
            return False

        # 检查输出目录是否存在
        if not os.path.exists(output_dir):
            messagebox.showerror("错误", f"[错误] 输出目录不存在:\n{output_dir}", parent=self.dialog)
            return False

        return True

    def open_burn_options(self):
        """打开 CPU/GPU 硬字幕参数设置。"""
        if self.is_processing:
            return
        try:
            dialog = BurnOptionsDialog(self.dialog)
            self.dialog.wait_window(dialog.dialog)
            try:
                self.dialog.grab_set()
            except tk.TclError:
                pass
            if dialog.result:
                self.update_status("[提示] 硬字幕参数已更新")
        except Exception as e:
            messagebox.showerror("错误", f"[错误] 打开参数设置失败:\n{e}", parent=self.dialog)

    def show_burn_menu(self):
        """打开右侧压制方式菜单。"""
        if self.is_processing:
            return
        try:
            x = self.arrow_btn.winfo_rootx()
            y = self.arrow_btn.winfo_rooty() + self.arrow_btn.winfo_height()
            self.burn_menu.tk_popup(x, y)
        finally:
            try:
                self.burn_menu.grab_release()
            except tk.TclError:
                pass

    def start_burn(self):
        """开始原内封压制流程。"""
        self._start_burn("soft")

    def start_hardsub(self):
        """开始硬字幕烧录流程。"""
        self._start_burn("hard")

    def _start_burn(self, mode: str):
        if self.is_processing or not self.validate_inputs():
            return

        # 禁用开始按钮，启用取消按钮
        self.start_btn.config(state=tk.DISABLED)
        self.arrow_btn.config(state=tk.DISABLED)
        self.params_btn.config(state=tk.DISABLED)
        self.cancel_btn.config(state=tk.NORMAL)
        self.is_processing = True

        # 重置进度
        self._set_progress_determinate(0)
        mode_name = "硬字幕烧录" if mode == "hard" else "字幕压制"
        self.update_status(f"[提示] 开始{mode_name}...")

        # 在新线程中执行压制
        thread = threading.Thread(target=self._burn_thread, args=(mode,))
        thread.daemon = True
        thread.start()

    def on_replace_mode_change(self, *args):
        """复选框值变化时更新状态栏"""
        if self.replace_mode_var.get():
            # 勾选状态：替换模式
            self.update_status("[提示] 替换模式：将移除视频中的所有原有字幕轨道，只保留新压制的字幕")
            print(f"[字幕压制] 模式切换: 替换原有字幕")
        else:
            # 未勾选状态：追加模式（默认）
            self.update_status("[提示] 追加模式（默认）：保留视频中的原有字幕轨道，新增1个字幕轨道")
            print(f"[字幕压制] 模式切换: 追加字幕轨道（保留原有字幕）")

    def on_replace_checkbox_enter(self, event):
        """鼠标悬浮到复选框 - 显示提示"""
        if self.replace_mode_var.get():
            hint = "[提示] 替换模式：将移除视频中的所有原有字幕轨道，只保留新压制的字幕"
        else:
            hint = "[提示] 追加模式（默认）：保留视频中的原有字幕轨道，新增1个字幕轨道"
        self.update_status(hint)

    def on_replace_checkbox_leave(self, event):
        """鼠标离开复选框 - 恢复到当前模式状态"""
        # 恢复到当前选择模式的状态信息
        if self.replace_mode_var.get():
            self.update_status("[提示] 替换模式：将移除视频中的所有原有字幕轨道，只保留新压制的字幕")
        else:
            self.update_status("[提示] 追加模式（默认）：保留视频中的原有字幕轨道，新增1个字幕轨道")

    def _burn_thread(self, mode="soft"):
        """压制线程；mode 为 soft（内封）或 hard（硬字幕烧录）。"""
        started = time.perf_counter()
        temp_dir = None
        current_mode = "hard" if mode == "hard" else "soft"
        mode_name = "硬字幕烧录" if current_mode == "hard" else "字幕压制"
        progress_label = "正在烧录硬字幕..." if current_mode == "hard" else "正在压制字幕..."
        used_cpu_fallback = False
        try:
            video_file = self.video_var.get().strip()
            subtitle_file = self.subtitle_var.get().strip()
            output_dir = self.output_var.get().strip()

            # 生成完整的输出文件路径（带防覆盖逻辑）
            video_name = os.path.splitext(os.path.basename(video_file))[0]
            if current_mode == "hard":
                base_name = f"{video_name}_hardsub"
                output_ext = ".mp4"
            else:
                base_name = f"{video_name}_subtitled"
                output_ext = ".mkv"
            output_file = os.path.join(output_dir, base_name + output_ext)

            # 防覆盖检查：如果文件存在则自动递增序号
            counter = 1
            while os.path.exists(output_file):
                output_file = os.path.join(
                    output_dir, f"{base_name}_{counter}{output_ext}")
                counter += 1

            print(f"[字幕压制] 生成输出文件路径: {output_file}")
            duration = probe_video_duration(video_file)

            popen_cwd = None
            attempts = []
            if current_mode == "hard":
                # 字幕复制到 ASCII 临时文件名，并让 FFmpeg 在该目录下运行，
                # 避免 subtitles 过滤器因中文路径、引号、逗号等路径字符出错。
                temp_dir = tempfile.mkdtemp(prefix="sl_hardsub_")
                subtitle_ext = os.path.splitext(subtitle_file)[1].lower()
                if subtitle_ext not in (".srt", ".ass"):
                    subtitle_ext = ".srt"
                subtitle_name = "sub" + subtitle_ext
                shutil.copy2(subtitle_file, os.path.join(temp_dir, subtitle_name))
                popen_cwd = temp_dir
                options = load_burn_options()
                common = [
                    'ffmpeg',
                    '-hide_banner',
                    '-nostdin',
                    '-y',
                    '-stats_period', '0.25',
                    '-i', video_file,
                    '-vf', f'subtitles={subtitle_name}',
                ]
                # 默认 GPU 参数与 压制字幕.bat 一致：hevc_nvenc / p4 / CQ29。
                gpu_cmd = common + [
                    '-c:v', 'hevc_nvenc',
                    '-preset', options["gpu"]["preset"],
                    '-rc', 'vbr',
                    '-cq', str(options["gpu"]["cq"]),
                    '-b:v', '0',
                    '-c:a', 'copy',
                    output_file,
                ]
                # GPU 不可用或失败时，回退到参数设置中的 CPU 参数。
                cpu_cmd = common + [
                    '-c:v', 'libx264',
                    '-preset', options["cpu"]["preset"],
                    '-crf', str(options["cpu"]["crf"]),
                    '-c:a', 'copy',
                    output_file,
                ]
                attempts = [("GPU", gpu_cmd), ("CPU", cpu_cmd)]
                print("[字幕压制] 使用模式: 硬字幕烧录")
            else:
                # 获取内封模式
                replace_mode = self.replace_mode_var.get()
                if replace_mode:
                    # 替换模式：移除所有原字幕，只保留新字幕
                    cmd = [
                        'ffmpeg',
                        '-stats_period', '0.25',
                        '-i', video_file,
                        '-i', subtitle_file,
                        '-map', '0:v',        # 映射视频流
                        '-map', '0:a',        # 映射音频流
                        '-map', '1:s',        # 映射新字幕流（不映射原字幕）
                        '-c', 'copy',
                        '-y',  # 覆盖输出文件
                        output_file
                    ]
                    print("[字幕压制] 使用模式: 替换原有字幕")
                else:
                    # 追加模式（默认）：保留原字幕，追加新字幕
                    cmd = [
                        'ffmpeg',
                        '-stats_period', '0.25',
                        '-i', video_file,
                        '-i', subtitle_file,
                        '-map', '0',          # 保留输入0的所有流(视频/音频/原字幕)
                        '-map', '1:s',        # 添加输入1的字幕流
                        '-c', 'copy',
                        '-y',  # 覆盖输出文件
                        output_file
                    ]
                    print("[字幕压制] 使用模式: 追加字幕轨道（保留原有字幕）")
                attempts = [("内封", cmd)]

            # Windows: 添加 CREATE_NO_WINDOW 标志隐藏CMD窗口
            import platform
            base_popen_kwargs = {
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "ignore",
            }
            if popen_cwd:
                base_popen_kwargs["cwd"] = popen_cwd
            if platform.system() == 'Windows':
                base_popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

            if duration <= 0:
                self.dialog.after(0, self._set_progress_indeterminate)

            success = False
            final_error = ""
            for attempt_index, (attempt_label, cmd) in enumerate(attempts):
                if not self.is_processing:
                    break
                if attempt_index > 0:
                    # GPU 失败后清理半成品，再回退 CPU；计时继续累计。
                    used_cpu_fallback = True
                    try:
                        if os.path.exists(output_file):
                            os.remove(output_file)
                    except OSError:
                        pass
                    if duration > 0:
                        self.dialog.after(0, lambda: self._set_progress_determinate(0))
                    else:
                        self.dialog.after(0, self._set_progress_indeterminate)
                    self.dialog.after(0, lambda: self.update_status(
                        "[提示] GPU 编码失败，已回退 CPU 编码..."))
                    self._tool_log("GPU 硬字幕编码失败，回退 CPU")
                    print("[字幕压制] GPU 编码失败，开始回退 CPU")

                print(f"[字幕压制] 尝试: {attempt_label}")
                print(f"[字幕压制] FFmpeg命令: {' '.join(cmd)}")
                error_lines = []
                last_percent = -1.0
                last_elapsed_sec = -1
                self.process = subprocess.Popen(cmd, **base_popen_kwargs)

                for line in self.process.stderr:
                    if not self.is_processing:
                        break
                    parsed_time = parse_ffmpeg_time(line)
                    if parsed_time is not None:
                        elapsed = time.perf_counter() - started
                        elapsed_text = format_elapsed(elapsed)
                        if duration > 0:
                            percent = max(0.0, min(100.0, parsed_time / duration * 100.0))
                            if abs(percent - last_percent) >= 0.05:
                                last_percent = percent
                                self.dialog.after(
                                    0,
                                    lambda p=percent, t=elapsed_text: self._update_burning_progress(
                                        p, f"[提示] {progress_label} {p:.1f}%（已用 {t}）"))
                        elif int(elapsed) != last_elapsed_sec:
                            last_elapsed_sec = int(elapsed)
                            self.dialog.after(
                                0, lambda t=elapsed_text: self.update_status(
                                    f"[提示] {progress_label}（已用 {t}）"))
                    elif line.strip():
                        error_lines.append(line.rstrip())
                        if len(error_lines) > 30:
                            error_lines.pop(0)

                self.process.wait()

                if self.process.returncode == 0 and self.is_processing:
                    success = True
                    break
                if not self.is_processing:
                    break
                if current_mode == "hard" and attempt_index < len(attempts) - 1:
                    print("[字幕压制] GPU 失败信息: " + "".join(error_lines[-8:])[:500])
                    continue
                final_error = "".join(error_lines[-20:])

            if success:
                elapsed = format_elapsed(time.perf_counter() - started)
                result_label = (
                    "硬字幕烧录完成（CPU 回退）" if used_cpu_fallback else f"{mode_name}完成")
                self.dialog.after(0, lambda: self._set_progress_determinate(100))
                self.dialog.after(0, lambda: self.update_status(
                    f"[成功] {result_label}，压制耗时 {elapsed}"))
                self.dialog.after(0, lambda: self.ask_open_output_folder(output_file))
            elif not self.is_processing:
                self.dialog.after(0, lambda: self.update_status("[提示] 操作已取消"))
            else:
                self.dialog.after(0, lambda: self.update_status("[错误] 压制失败"))
                self.dialog.after(0, lambda: messagebox.showerror(
                    "错误",
                    f"[错误] FFmpeg执行失败\n\n{final_error[:500]}",
                    parent=self.dialog))

        except Exception as e:
            self.dialog.after(0, lambda: self.update_status(f"[错误] 处理失败: {e}"))
            self.dialog.after(0, lambda: messagebox.showerror(
                "错误", f"[错误] 处理过程中发生错误:\n{e}", parent=self.dialog))

        finally:
            if temp_dir:
                shutil.rmtree(temp_dir, ignore_errors=True)
            # 恢复按钮状态
            self.dialog.after(0, lambda: self.start_btn.config(state=tk.NORMAL))
            self.dialog.after(0, lambda: self.arrow_btn.config(state=tk.NORMAL))
            self.dialog.after(0, lambda: self.params_btn.config(state=tk.NORMAL))
            self.dialog.after(0, lambda: self.cancel_btn.config(state=tk.DISABLED))
            self.dialog.after(0, self._stop_progress_animation)
            self.is_processing = False
            self.process = None

    def cancel_burn(self):
        """取消压制"""
        if self.is_processing and self.process:
            try:
                self.is_processing = False
                self.process.terminate()
                self.update_status("[提示] 正在取消...")
            except Exception as e:
                print(f"[字幕压制] 取消进程失败: {e}")

    def _tool_log(self, message: str):
        try:
            diag_log.log(f"字幕压制: {message}", tag="TOOL")
        except Exception:
            pass

    def _restore_focus(self):
        try:
            self.dialog.deiconify()
            self.dialog.lift()
            self.dialog.focus_force()
        except tk.TclError:
            pass

    def update_status(self, message: str):
        """更新状态栏"""
        self.status_var.set(message)
        self.dialog.update_idletasks()

    def _set_progress_determinate(self, value: float = 0):
        try:
            self.progress_bar.stop()
        except tk.TclError:
            pass
        try:
            self.progress_bar.configure(mode="determinate")
        except tk.TclError:
            pass
        self.progress_var.set(value)

    def _set_progress_indeterminate(self):
        try:
            self.progress_bar.stop()
            self.progress_bar.configure(mode="indeterminate")
            self.progress_bar.start(80)
        except tk.TclError:
            pass

    def _stop_progress_animation(self):
        try:
            self.progress_bar.stop()
        except tk.TclError:
            pass
        try:
            if self.progress_bar.cget("mode") != "determinate":
                self.progress_bar.configure(mode="determinate")
        except tk.TclError:
            pass

    def _update_burning_progress(self, percent: float, message: str):
        try:
            if self.progress_bar.cget("mode") != "determinate":
                self.progress_bar.stop()
                self.progress_bar.configure(mode="determinate")
        except tk.TclError:
            pass
        self.progress_var.set(percent)
        self.update_status(message)

    def center_dialog(self):
        """相对父窗口客户区居中；先定尺寸和位置，再显示，避免闪烁。"""
        try:
            self.dialog.update_idletasks()
            try:
                parent_x = int(self.parent.winfo_rootx())
                parent_y = int(self.parent.winfo_rooty())
                parent_width = int(self.parent.winfo_width())
                parent_height = int(self.parent.winfo_height())
            except Exception:
                parent_x = parent_y = 0
                parent_width = int(self.dialog.winfo_screenwidth())
                parent_height = int(self.dialog.winfo_screenheight())
            if parent_width < 320 or parent_height < 240:
                parent_x, parent_y = 0, 0
                parent_width = int(self.dialog.winfo_screenwidth())
                parent_height = int(self.dialog.winfo_screenheight())
            w = int(self.dialog.winfo_width())
            h = int(self.dialog.winfo_height())
            if w <= 2:
                w = int(self.dialog.winfo_reqwidth())
            if h <= 2:
                h = int(self.dialog.winfo_reqheight())
            w = max(640, min(w, max(640, parent_width - 40)))
            h = max(420, min(h, max(420, parent_height - 40)))
            x = parent_x + max(0, (parent_width - w) // 2)
            y = parent_y + max(0, (parent_height - h) // 2)
            self.dialog.geometry(f"{w}x{h}+{x}+{y}")
            self.dialog.update_idletasks()
        except Exception as e:
            print(f"居中对话框失败: {e}")

    def open_output_folder(self):
        """打开输出文件夹"""
        output_dir = self.output_var.get().strip()

        if not output_dir:
            messagebox.showwarning("警告", "[警告] 请先选择输出目录", parent=self.dialog)
            return

        if not os.path.exists(output_dir):
            messagebox.showwarning("警告", f"[警告] 输出目录不存在:\n{output_dir}", parent=self.dialog)
            return

        try:
            import subprocess
            import platform

            system = platform.system()
            if system == 'Windows':
                subprocess.run(['explorer', os.path.abspath(output_dir)])
            elif system == 'Darwin':
                subprocess.run(['open', output_dir])
            else:
                subprocess.run(['xdg-open', output_dir])

            self.update_status(f"[成功] 已打开输出文件夹: {output_dir}")

        except Exception as e:
            messagebox.showerror("错误", f"[错误] 无法打开文件夹: {e}", parent=self.dialog)

    def ask_open_output_folder(self, output_file):
        """询问是否打开输出文件夹"""
        try:
            response = messagebox.askyesno(
                "完成",
                f"[成功] 字幕压制完成！\n\n输出文件:\n{output_file}\n\n是否打开输出位置并选中输出文件?",
                icon='info',
                parent=self.dialog
            )
            self._restore_focus()

            if response:
                output_dir = os.path.dirname(output_file)
                if output_dir and os.path.exists(output_dir):
                    import subprocess
                    import platform

                    system = platform.system()
                    if system == 'Windows':
                        if os.path.exists(output_file):
                            subprocess.run([
                                'explorer', '/select,', os.path.abspath(output_file)
                            ])
                            print(f"[字幕压制] 已打开输出位置并选中文件: {output_file}")
                        else:
                            subprocess.run(['explorer', os.path.abspath(output_dir)])
                            print(f"[字幕压制] 已打开输出文件夹: {output_dir}")
                    elif system == 'Darwin':
                        subprocess.run(['open', '-R', os.path.abspath(output_file)])
                    else:
                        subprocess.run(['xdg-open', output_dir])

        except Exception as e:
            print(f"[字幕压制] 打开输出文件夹失败: {e}")
