# -*- coding: utf-8 -*-
"""Sest unified editor window.

Layout (fixed right panel):
  left  : embedded libmpv video, playback controls
  right : fixed-width tabbed panel (subtitle list / lookup assistant)
  bottom: full-width TimelineView waveform

This is the Sest editor window. It reuses the real
TimelineView/AudioEnvelope and embeds libmpv via python-mpv.
"""
import ctypes
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import ImageGrab

# Relocatable runtime hooks. A future standalone editor repository can point
# these at its own backend and media/libmpv folders without editing this file.
_DEFAULT_APP_DIR = Path(__file__).resolve().parents[2]
_DEFAULT_ROOT_DIR = _DEFAULT_APP_DIR.parent
ROOT_DIR = Path(os.environ.get("SEST_ROOT") or os.environ.get("SUBTITLELEARN_ROOT") or _DEFAULT_ROOT_DIR)
APP_DIR = Path(os.environ.get("SEST_APP_DIR") or os.environ.get("SUBTITLELEARN_APP_DIR") or _DEFAULT_APP_DIR)
POC_DIR = Path(os.environ.get(
    "SEST_EDITOR_ASSETS_DIR") or os.environ.get("SUBTITLELEARN_EDITOR_ASSETS_DIR")
    or (_DEFAULT_APP_DIR / "assets"))
MPV_DIR = Path(os.environ.get("SEST_EDITOR_MPV_DIR") or os.environ.get("SUBTITLELEARN_EDITOR_MPV_DIR") or POC_DIR)
VIDEO = POC_DIR / "preview_media.mp4"
SRT = POC_DIR / "preview_media.srt"

sys.path.insert(0, str(APP_DIR))
os.chdir(APP_DIR)
os.environ["PATH"] = str(MPV_DIR) + os.pathsep + os.environ.get("PATH", "")

import mpv  # noqa: E402
from core import srt_io  # noqa: E402
from core import wordbook  # noqa: E402
from ui.editor import editor_v2_prefs as editor_prefs  # noqa: E402
from ui.editor import editor_v2_theme  # noqa: E402
from ui.editor.keymap import KeyMap, display_spec, validate_spec  # noqa: E402
from ui.editor.learning_stats import LearningStats, format_duration  # noqa: E402
from ui.editor.audio_envelope import AudioEnvelope  # noqa: E402
from ui.editor.editor_v2_document import (  # noqa: E402
    MIN_ENTRY_DURATION, SubtitleDocument,
)
from ui.editor import timeline_view as timeline_view_module  # noqa: E402
from ui.editor.timeline_view import TimelineView  # noqa: E402
from ui.editor.editor_v2_row_asr import RowAsrController  # noqa: E402

FONT = "Microsoft YaHei UI"
# Neutral dark palette (VS Code / modern desktop-app style) with a blue accent.
TOPBAR = "#14161a"
MENU_BG = "#1c1f25"
BG = "#1a1c21"
PANEL = "#22252c"
PANEL_2 = "#2a2e36"
BORDER = "#3a404b"
TEXT = "#e8ebf1"
MUTED = "#9da7b7"
ACCENT = "#5aa9ff"
ACCENT_2 = "#e5b94b"
BLUE = "#2f6fde"
BLUE_DARK = "#1f4fa8"
TREE_SELECT = "#2d4f78"
ROW_EVEN = "#24272e"
ROW_ODD = "#1f2228"
ROW_PLAYING = "#27445c"
DANGER = "#ff7b72"
MENU_DISABLED = "#6a7382"
MENU_BUTTON_BG = PANEL_2
INPUT_BG = "#262a32"
BUTTON_BG = "#2d323b"
BUTTON_FG = "#c9e8ff"
BUTTON_ACTIVE = "#3d4c5f"
TREE_HEAD_BG = "#1b1e24"
TREE_HEAD_ACTIVE = "#2a313c"
TAB_BG = "#1b1e24"
TAB_SELECTED = "#2a3748"
SCROLLBAR_BG = "#3a4250"
SCALE_TROUGH = "#2a303a"
VIDEO_BG = "#0c0e11"


def fmt_time(t):
    if t is None:
        return "--:--"
    t = max(0.0, float(t))
    m = int(t // 60)
    s = t - m * 60
    return f"{m:02d}:{s:04.1f}"


def fmt_full_time(t):
    if t is None:
        return "--:--:--.---"
    return srt_io.format_time(float(t)).replace(",", ".")


ENTRIES = []


class EditorWindowV2:
    KEYMAP_ACTIONS = ("play_pause", "loop", "zoom_in", "zoom_out", "zoom_all")
    EXTRA_RESERVED_SPECS = (
        "control-f", "control-1", "control-2", "insert",
        "control-a", "control-shift-a", "control-i", "up", "down",
    )
    MPV_FIXED_SHORTCUTS = {
        "left": "seek_back", "right": "seek_forward",
        "up": "prev_line", "down": "next_line",
        "ctrl+s": "save", "ctrl+shift+s": "save_as",
        "ctrl+z": "undo", "ctrl+y": "redo", "ctrl+shift+z": "redo",
        "ctrl+f": "find", "ins": "add_subtitle", "del": "delete_selected",
        "shift+enter": "split_subtitle",
        "ctrl+shift+up": "merge_up", "ctrl+shift+down": "merge_down",
        "ctrl+1": "tab_list", "ctrl+2": "tab_lookup",
        "F8": "asr_overwrite", "F9": "asr_append", "F2": "edit_text",
        "ctrl+a": "select_all", "ctrl+shift+a": "select_none",
        "ctrl+i": "invert_select",
    }
    MPV_FIXED_ACTIONS = tuple(sorted(set(MPV_FIXED_SHORTCUTS.values())))

    def __init__(self, root: tk.Tk, video_path=None, subtitle_path=None):
        self.root = root
        self.win = root
        self.root.title("Sest — Subtitle Editing & Shadowing Toolkit")
        self.root.minsize(1160, 700)
        self.root.configure(bg=BG)
        try:
            self.root.iconbitmap(str(APP_DIR / "icons" / "app_icon.ico"))
        except Exception:
            pass

        # Match the existing editor's saved layout preferences.
        self._prefs = editor_prefs.load()
        self._apply_theme()
        self._apply_editor_ai_settings_to_legacy()
        self._apply_editor_asr_service_settings_to_legacy()
        self.keymap = KeyMap(self._prefs.get("keymap"))
        self._sanitize_keymap()
        self.root.configure(bg=BG)
        try:
            if bool(self._prefs.get("window_maximized", False)):
                self.root.after(80, lambda: self.root.state("zoomed"))
            else:
                geometry = str(self._prefs.get("window") or "1420x780")
                pos = self._prefs.get("window_pos")
                if isinstance(pos, (list, tuple)) and len(pos) >= 2:
                    geometry = f"{geometry}+{int(pos[0])}+{int(pos[1])}"
                self.root.geometry(geometry)
        except Exception:
            self.root.geometry("1420x780+60+20")

        try:
            raw_timeline_h = int(self._prefs.get("timeline_height", 100))
        except Exception:
            raw_timeline_h = 100
        try:
            from ui.dpi import scale_px
            self._timeline_height = max(60, scale_px(raw_timeline_h))
        except Exception:
            self._timeline_height = max(60, raw_timeline_h)

        video_arg = str(Path(video_path).expanduser().resolve()) if video_path else ""
        subtitle_arg = str(Path(subtitle_path).expanduser().resolve()) if subtitle_path else ""
        sample_mode = not video_arg and not subtitle_arg
        initial_video = video_arg or str(VIDEO)
        if subtitle_arg:
            initial_subtitle = subtitle_arg
        elif video_arg:
            initial_subtitle = self._matching_subtitle(video_arg)
        else:
            initial_subtitle = str(SRT)
        if initial_subtitle and Path(initial_subtitle).is_file():
            self.document = SubtitleDocument(entries=ENTRIES)
            self.document.load(initial_subtitle)
            initial_subtitle = self.document.path
        else:
            ENTRIES[:] = []
            initial_subtitle = ""
            self.document = SubtitleDocument(entries=ENTRIES)
            self.document.clear()
        self.video_path = initial_video
        self.subtitle_path = initial_subtitle
        self._base_title = f"Sest — {Path(self.video_path).name}"
        self.root.title(self._base_title)
        self._sub_added_for = ""
        self.selected_row = 3 if sample_mode and len(ENTRIES) > 3 else (0 if ENTRIES else -1)
        self.playing_row = -1
        self._ignore_tree_select = False
        self._player_ready = False
        self._cell_edit = None
        self._autosave_after = None
        self._autosave_prompt_job = None
        self._autosave_prompt_seen = set()
        self._poll_after = None
        self._status_clear_job = None
        self._find_match = None
        self._find_query_key = None
        self.find_bar_visible = False
        self._closing = False
        self._mpv_sub_dir = None
        self._mpv_sub_path = ""
        self._env_fit = False
        self._env_buckets = -1
        self._last_playing_row = -1
        self._playback_speed = 1.0
        self._speed_fast = 2.0
        self.loop_on = False
        self._loop_line = -1
        self._loop_waiting = False
        self._loop_internal_advance = False
        self._volume_syncing = False
        self._lookup_content = ""
        self._lookup_host = None
        self._lookup_web = None
        self._lookup_web_started = False
        self._lookup_web_error = ""
        self._lookup_web_frame = None
        self._lookup_loading = None
        self._lookup_hover_paused = False
        self._asr_job = None
        self._asr_dialog = None
        self._ocr_job = None
        self._ocr_selecting = False
        self._ocr_tick_after = None
        self._pending_resume_pos = None
        self._keymap_root_sequences = []
        self._keymap_canvas_sequences = []
        self._mpv_bound_keys = []
        self._stats_dialog = None
        self._learning_stats_label = None
        self._stats_tick_after = None
        self._stats_lang_key = None
        self._stats_lang = ""
        self._export_dialog = None
        self._ruby_export_job = None
        self._legacy_editor = None
        try:
            self.learning_stats = LearningStats(
                idle_minutes=self._learning_idle_minutes_pref())
        except Exception:
            self.learning_stats = None

        self._build_styles()
        self._build_ui()
        self._build_player()
        self.row_asr = RowAsrController(self)
        self._bind_keys()
        self.document.add_listener(self._on_document_event)
        self._update_document_state()

        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._set_tree_selection(self.selected_row)
        self._update_lookup(self.selected_row)
        self.root.after(150, self._poll)
        self.root.after(300, self._sync_lookup_surface)
        self.root.after(400, self._schedule_autosave_prompt)
        self.root.after(150, self._apply_dark_titlebar)
        self.root.after(1000, self._learning_tick)

    def _apply_theme(self):
        preference = self._prefs.get("theme", "light")
        self.theme_name = editor_v2_theme.resolve_theme_name(preference)
        palette = editor_v2_theme.ui_palette(self.theme_name)
        globals().update(palette)
        # The old editor always used a dark waveform strip even on its light
        # window chrome; keep that contrast for the embedded timeline.
        try:
            timeline_view_module.apply_editor_theme("dark")
        except Exception:
            pass

    # ---------- style ----------
    def _apply_dark_titlebar(self):
        """Use the Windows immersive dark title bar to match the app theme."""
        if os.name != "nt":
            return
        try:
            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            if not hwnd:
                hwnd = self.root.winfo_id()
            enabled = ctypes.c_int(1 if getattr(self, "theme_name", "dark") == "dark" else 0)
            for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE
                try:
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        hwnd, attribute, ctypes.byref(enabled),
                        ctypes.sizeof(enabled),
                    )
                except Exception:
                    pass
        except Exception:
            pass

    def _build_styles(self):
        style = ttk.Style(self.root)
        # Keep the platform's native ttk theme here. Legacy child dialogs
        # (提取音频, ASR/OCR, export, ...) use the stock ttk styles; forcing
        # "clam" turned all of them beige instead of matching the old editor.
        style.configure("Dark.TFrame", background=PANEL, borderwidth=0)
        style.configure("Panel.TFrame", background=PANEL, borderwidth=0)
        style.configure("Dark.TLabel", background=PANEL, foreground=TEXT, font=(FONT, 10))
        style.configure("DarkMuted.TLabel", background=PANEL, foreground=MUTED, font=(FONT, 9))
        style.configure("DarkTitle.TLabel", background=PANEL, foreground=TEXT, font=(FONT, 11, "bold"))
        style.configure("Top.TLabel", background=TOPBAR, foreground=TEXT, font=(FONT, 13, "bold"))
        style.configure("TopSub.TLabel", background=TOPBAR, foreground=MUTED, font=(FONT, 9))
        style.configure(
            "Dark.Treeview",
            background=ROW_ODD,
            fieldbackground=ROW_ODD,
            foreground=TEXT,
            rowheight=28,
            borderwidth=0,
            font=(FONT, 9),
        )
        style.map("Dark.Treeview",
                  background=[("selected", TREE_SELECT)],
                  foreground=[("selected", "#ffffff")])
        style.configure(
            "Dark.Treeview.Heading",
            background=TREE_HEAD_BG,
            foreground=MUTED,
            relief="flat",
            borderwidth=0,
            font=(FONT, 9, "bold"),
        )
        style.map("Dark.Treeview.Heading", background=[("active", TREE_HEAD_ACTIVE)])
        style.configure("Dark.TNotebook", background=PANEL, borderwidth=0, tabmargins=[0, 0, 0, 0])
        style.configure(
            "Dark.TNotebook.Tab",
            background=TREE_HEAD_BG,
            foreground=MUTED,
            padding=(14, 6),
            font=(FONT, 9),
            borderwidth=0,
        )
        style.map(
            "Dark.TNotebook.Tab",
            background=[("selected", PANEL_2)],
            foreground=[("selected", ACCENT)],
        )
        style.configure("Sub.TNotebook", background=PANEL_2, borderwidth=0,
                        tabmargins=[0, 0, 0, 0])
        style.configure(
            "Sub.TNotebook.Tab",
            background=TREE_HEAD_BG,
            foreground=MUTED,
            padding=(10, 4),
            font=(FONT, 8),
            borderwidth=0,
        )
        style.map(
            "Sub.TNotebook.Tab",
            background=[("selected", TAB_SELECTED)],
            foreground=[("selected", ACCENT)],
        )
        style.configure("Dark.TPanedwindow", background=BG)
        # Ttk scrollbars are orientation-specific: configure both built-in styles
        # so the subtitle list and TimelineView share the same dark appearance.
        style.configure("Vertical.TScrollbar", gripcount=0, background=SCROLLBAR_BG,
                        troughcolor=PANEL, bordercolor=PANEL, arrowcolor=MUTED)
        style.configure("Horizontal.TScrollbar", gripcount=0, background=SCROLLBAR_BG,
                        troughcolor=PANEL, bordercolor=PANEL, arrowcolor=MUTED)
        style.configure("Horizontal.TScale", background=PANEL, troughcolor=SCALE_TROUGH,
                        bordercolor=PANEL, lightcolor=ACCENT, darkcolor=ACCENT,
                        sliderlength=16, gripcount=0)

    # ---------- UI ----------
    def _build_ui(self):
        top = tk.Frame(self.root, bg=TOPBAR, height=42)
        top.pack(fill=tk.X, side=tk.TOP)
        top.pack_propagate(False)

        self._build_menu_bar(top)
        self.status_var = tk.StringVar(value="")
        self.status_label = tk.Label(
            top, textvariable=self.status_var, bg=TOPBAR, fg=MUTED,
            font=(FONT, 9),
        )
        self.status_label.pack(side=tk.RIGHT, padx=(0, 16))
        self._learning_stats_label = tk.Label(
            top, text="", bg=TOPBAR, fg=ACCENT, font=(FONT, 9),
            cursor="hand2",
        )
        self._learning_stats_label.pack(side=tk.RIGHT, padx=(0, 14))
        self._learning_stats_label.bind(
            "<Button-1>", lambda _event: self.open_learning_stats())

        # The waveform is a separate full-width row below the video/panel area.
        self.wave_section = tk.Frame(self.root, bg=BG)
        self.wave_section.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=(0, 10))
        self._build_waveform(self.wave_section)

        workspace = tk.Frame(self.root, bg=BG)
        workspace.pack(fill=tk.BOTH, expand=True, padx=10, pady=(8, 4))
        workspace.grid_rowconfigure(0, weight=1)
        workspace.grid_columnconfigure(0, weight=1)
        workspace.grid_columnconfigure(1, minsize=620, weight=0)
        self.workspace = workspace

        left = tk.Frame(workspace, bg=BG)
        left.grid(row=0, column=0, sticky="nsew")
        right = tk.Frame(workspace, bg=BG, width=620)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        right.pack_propagate(False)

        self._build_left(left)
        self._build_right(right)

    def _styled_menu(self, parent=None):
        return tk.Menu(
            parent or self.root, tearoff=0, bg=MENU_BG, fg=TEXT,
            activebackground=TREE_SELECT, activeforeground="#ffffff",
            disabledforeground=MENU_DISABLED,
        )

    def _build_menu_bar(self, parent):
        bar = tk.Frame(parent, bg=TOPBAR)
        bar.pack(side=tk.LEFT, padx=(4, 0))
        self.menu_bar = bar

        def make_button(text):
            button = tk.Menubutton(
                bar, text=text, bd=0, relief="flat",
                bg=MENU_BUTTON_BG, fg=TEXT, activebackground=BLUE,
                activeforeground="#ffffff", font=(FONT, 9), padx=12, pady=4,
                highlightthickness=0, cursor="hand2",
            )
            button.pack(side=tk.LEFT, padx=(0, 2))
            return button

        # A Tk menubutton can only post a menu that is a descendant of the
        # menubutton itself. Create the buttons first, then the menus.
        file_button = make_button("文件")
        edit_button = make_button("编辑")
        tools_button = make_button("工具")
        settings_button = make_button("设置")
        help_button = make_button("帮助")
        self.menu_buttons = [
            file_button, edit_button, tools_button, settings_button, help_button,
        ]

        file_menu = self._styled_menu(file_button)
        self.file_menu = file_menu
        file_menu.add_command(label="打开视频…", command=self.open_video)
        file_menu.add_command(label="打开字幕…", command=self.open_subtitle)
        self.recent_menu = self._styled_menu(file_menu)
        file_menu.add_cascade(label="最近打开", menu=self.recent_menu)
        recovery_menu = self._styled_menu(file_menu)
        self.recovery_menu = recovery_menu
        recovery_menu.add_command(label="恢复最新自动保存", command=self.restore_latest_autosave)
        recovery_menu.add_command(label="打开自动保存文件夹", command=lambda: self._open_data_folder("auto"))
        recovery_menu.add_command(label="打开备份文件夹", command=lambda: self._open_data_folder("backup"))
        file_menu.add_cascade(label="恢复", menu=recovery_menu)
        file_menu.add_separator()
        file_menu.add_command(label="保存", accelerator="Ctrl+S", command=self.save_document)
        file_menu.add_command(
            label="另存为 SRT…", accelerator="Ctrl+Shift+S",
            command=lambda: self.save_document(save_as=True),
        )
        file_menu.add_command(label="另存为 ASS…", command=self.save_as_ass)
        file_menu.add_command(label="其它格式导出…", command=self.export_subtitle_formats)
        file_menu.add_separator()
        file_menu.add_command(label="打开所在文件夹", command=self.open_current_folder)
        file_menu.add_command(label="退出", command=self.close)

        edit_menu = self._styled_menu(edit_button)
        self.edit_menu = edit_menu
        edit_menu.add_command(label="撤销", accelerator="Ctrl+Z", command=self.undo_document)
        edit_menu.add_command(label="重做", accelerator="Ctrl+Y", command=self.redo_document)
        edit_menu.add_separator()
        edit_menu.add_command(label="查找 / 替换", accelerator="Ctrl+F", command=self.toggle_find_bar)
        edit_menu.add_separator()
        edit_menu.add_command(label="新增字幕", accelerator="Insert", command=self.add_subtitle)
        edit_menu.add_command(label="删除选中字幕", accelerator="Delete", command=self.delete_selected)
        edit_menu.add_command(label="在播放头处拆分", accelerator="Shift+Enter", command=self.split_subtitle)
        edit_menu.add_command(label="与上一行合并", accelerator="Ctrl+Shift+Up", command=self.merge_up)
        edit_menu.add_command(label="与下一行合并", accelerator="Ctrl+Shift+Down", command=self.merge_down)

        tools_menu = self._styled_menu(tools_button)
        self.tools_menu = tools_menu
        tools_menu.add_command(label="查词助手", command=lambda: self._select_right_tab(1))
        tools_menu.add_separator()
        tools_menu.add_command(label="AI 校对…", command=self.open_subtitle_ai)
        tools_menu.add_command(label="AI 翻译…", command=self.open_subtitle_translate)
        tools_menu.add_separator()
        tools_menu.add_command(label="硬字幕 OCR", command=self.start_hardsub_ocr)
        tools_menu.add_command(label="语音识别（整片）", command=self.transcribe_current_video)
        tools_menu.add_command(label="识别选中行…", command=self.transcribe_selected_rows)
        self._ocr_stop_menu_index = tools_menu.index("end") + 1
        tools_menu.add_command(
            label="停止硬字幕 OCR", command=self.cancel_hardsub_ocr, state="disabled",
        )
        tools_menu.add_separator()
        tools_menu.add_command(
            label="提取音频", command=lambda: self._open_external_tool("audio"))
        tools_menu.add_command(label="网页 AI", command=self.open_web_ai)
        tools_menu.add_command(label="文本清理…", command=self.open_cleanup_dialog)
        tools_menu.add_command(label="删除全部译文…", command=self.delete_all_translations)
        tools_menu.add_command(label="原文/译文互换…", command=self.swap_primary_secondary)
        tools_menu.add_separator()
        tools_menu.add_command(
            label="字幕功能", command=lambda: self._open_external_tool("subtitle"))
        tools_menu.add_command(
            label="片段合并", command=lambda: self._open_external_tool("merge"))
        tools_menu.add_separator()
        tools_menu.add_command(label="影子跟读", command=self.open_shadowing)
        tools_menu.add_command(label="学习统计…", command=self.open_learning_stats)
        tools_menu.add_separator()
        tools_menu.add_command(label="完整编辑器（兼容）", command=self.open_legacy_editor)

        settings_menu = self._styled_menu(settings_button)
        self.settings_menu = settings_menu
        settings_menu.add_command(label="设置…", command=self.open_settings)
        settings_menu.add_separator()
        settings_menu.add_command(label="打开偏好文件", command=self.open_pref_file)
        settings_menu.add_command(label="打开偏好文件夹", command=self.open_pref_folder)

        help_menu = self._styled_menu(help_button)
        self.help_menu = help_menu
        help_menu.add_command(label="快捷键说明", command=self.show_shortcuts)
        help_menu.add_command(label="关于", command=self.show_about)

        file_button.configure(menu=file_menu)
        edit_button.configure(menu=edit_menu)
        tools_button.configure(menu=tools_menu)
        settings_button.configure(menu=settings_menu)
        help_button.configure(menu=help_menu)
        self._rebuild_recent_menu()

    def _save_prefs(self):
        try:
            editor_prefs.save(self._prefs)
        except Exception:
            pass

    def _recent_label(self, item):
        video = Path(str(item.get("video") or "")).name or "?"
        subtitle = Path(str(item.get("subtitle") or "")).name if item.get("subtitle") else ""
        label = f"{video} — {subtitle}" if subtitle else video
        return label if len(label) <= 72 else label[:69] + "..."

    def _rebuild_recent_menu(self):
        menu = getattr(self, "recent_menu", None)
        if menu is None:
            return
        menu.delete(0, "end")
        recents = self._prefs.get("recent_files")
        valid = []
        if isinstance(recents, list):
            valid = [item for item in recents
                     if isinstance(item, dict) and item.get("video")]
        if not valid:
            menu.add_command(label="(无)", state="disabled")
            return
        for item in valid[:12]:
            menu.add_command(
                label=self._recent_label(item),
                command=lambda item=item: self._open_recent(item),
            )
        menu.add_separator()
        menu.add_command(label="清空最近列表", command=self._clear_recent)

    def _add_recent(self, video_path, subtitle_path):
        video_path = str(video_path or "")
        subtitle_path = str(subtitle_path or "")
        if not video_path:
            return
        item = {"video": video_path, "subtitle": subtitle_path}
        recents = self._prefs.get("recent_files")
        if not isinstance(recents, list):
            recents = []
        recents = [entry for entry in recents
                   if isinstance(entry, dict) and entry != item]
        recents.insert(0, item)
        self._prefs["recent_files"] = recents[:12]
        self._save_prefs()
        self._rebuild_recent_menu()

    def _clear_recent(self):
        self._prefs["recent_files"] = []
        self._save_prefs()
        self._rebuild_recent_menu()

    def _open_recent(self, item):
        video = str(item.get("video") or "")
        subtitle = str(item.get("subtitle") or "")
        if not video or not Path(video).is_file():
            self._set_list_hint("最近打开的视频文件不存在", error=True)
            return
        if subtitle and not Path(subtitle).is_file():
            subtitle = self._matching_subtitle(video)
        if not self._confirm_unsaved("打开最近文件"):
            return
        try:
            self._load_media(video, subtitle)
        except Exception as exc:
            messagebox.showerror("打开失败", str(exc), parent=self.root)

    def open_current_folder(self):
        target = self.document.path or self.video_path
        if not target:
            return
        folder = Path(target).parent
        try:
            if folder.is_dir():
                os.startfile(str(folder))
        except Exception as exc:
            messagebox.showerror("打开文件夹失败", str(exc), parent=self.root)

    def _open_data_folder(self, kind):
        try:
            manager = self.document.autosave_manager
            folder = manager.auto_dir if kind == "auto" else manager.back_dir
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(str(folder))
        except Exception as exc:
            messagebox.showerror("打开文件夹失败", str(exc), parent=self.root)

    # ---------- external editor tools / cleanup ----------
    def _open_external_tool(self, kind):
        attr = {
            "audio": "_tool_audio", "subtitle": "_tool_subtitle",
            "merge": "_tool_merge",
        }.get(kind)
        if not attr:
            return
        wrapper = getattr(self, attr, None)
        try:
            win = getattr(wrapper, "dialog", None) if wrapper is not None else None
            if win is not None and win.winfo_exists():
                win.deiconify()
                win.lift()
                win.focus_force()
                return
        except tk.TclError:
            pass
        try:
            if kind == "audio":
                from ui.dialogs.video_to_audio_dialog import VideoToAudioDialog
                wrapper = VideoToAudioDialog(self.root)
            elif kind == "subtitle":
                from ui.dialogs.subtitle_tools_dialog import SubtitleToolsDialog
                wrapper = SubtitleToolsDialog(self.root)
            else:
                from ui.dialogs.integrated_merge_dialog import IntegratedMergeDialog
                wrapper = IntegratedMergeDialog(self.root)
            setattr(self, attr, wrapper)
            win = wrapper.dialog
            win.bind(
                "<Destroy>",
                lambda event, k=kind, w=win: (
                    self._clear_external_tool(k)
                    if event.widget is w else None
                ),
                add="+",
            )
        except Exception as exc:
            messagebox.showerror("工具", f"打开工具失败：\n{exc}", parent=self.root)

    def _clear_external_tool(self, kind):
        attr = {
            "audio": "_tool_audio", "subtitle": "_tool_subtitle",
            "merge": "_tool_merge",
        }.get(kind)
        if attr:
            setattr(self, attr, None)

    def _web_ai_text_for_current(self):
        rows = sorted(
            int(x) for x in self.tree.selection() if str(x).isdigit())
        if not rows and 0 <= self.selected_row < len(ENTRIES):
            rows = [self.selected_row]
        parts = []
        for row in rows:
            if not (0 <= row < len(ENTRIES)):
                continue
            entry = ENTRIES[row]
            text = str(entry.get("text") or "").strip()
            if text:
                parts.append(text)
        return "\n".join(parts)

    def open_web_ai(self, text=None, provider=None):
        text = str(
            text if text is not None else self._web_ai_text_for_current() or ""
        ).strip()
        self._web_ai_last_text = text
        dlg = getattr(self, "_web_ai_window", None)
        if dlg is not None and getattr(dlg, "alive", False):
            try:
                if provider:
                    dlg.switch_provider(provider)
                dlg.show(text)
                try:
                    dlg.win.deiconify()
                    dlg.win.lift()
                except Exception:
                    pass
                return
            except Exception:
                pass
        try:
            from ui.editor.deepseek_web import WebAIWindow
            self._web_ai_window = WebAIWindow(
                self.root, text, provider=provider,
                settings_callback=lambda: self.open_settings(),
            )
        except Exception as exc:
            messagebox.showerror("网页 AI", f"打开失败：\n{exc}", parent=self.root)
            return
        if not text:
            self._set_list_hint("已打开网页 AI；当前没有可填入的字幕原文")

    def _send_web_ai_from_lookup(self):
        text = self._web_ai_text_for_current().strip()
        dlg = getattr(self, "_web_ai_window", None)
        try:
            alive = bool(dlg is not None and getattr(dlg, "alive", False))
        except Exception:
            alive = False
        if not alive:
            self.open_web_ai(text)
            return
        try:
            if text:
                dlg.show(text)
            dlg.send_external()
        except Exception:
            pass

    @staticmethod
    def _cleanup_edge(text):
        out = []
        for line in str(text or "").splitlines():
            value = line.strip()
            while value and unicodedata.category(value[0]).startswith("P"):
                value = value[1:]
            while value and unicodedata.category(value[-1]).startswith("P"):
                value = value[:-1]
            out.append(value)
        return "\n".join(out)

    @staticmethod
    def _cleanup_all_punct(text):
        raw = str(text or "")
        protected = []

        def protect(match):
            protected.append(match.group(0))
            return f"\x00{len(protected) - 1}\x00"

        raw = re.sub(r"https?://\S+|www\.\S+|[\w.+-]+@[\w.-]+\.\w+", protect, raw)
        raw = re.sub(
            r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|Mt|vs|etc|e\.g|i\.e)\.",
            protect, raw, flags=re.I,
        )
        raw = re.sub(r"(?:\b[A-Za-z]\.){2,}", protect, raw)
        out = []
        for index, char in enumerate(raw):
            if char == "\x00":
                out.append(char)
                continue
            if char == "・":
                out.append(char)
                continue
            if not unicodedata.category(char).startswith("P"):
                out.append(char)
                continue
            prev = raw[index - 1] if index > 0 else ""
            nxt = raw[index + 1] if index + 1 < len(raw) else ""
            if char in ".,:/" and prev.isdigit() and nxt.isdigit():
                out.append(char)
            elif char == "'" and prev.isalpha() and nxt.isalpha():
                out.append(char)
            elif char == "-" and prev.isalnum() and nxt.isalnum():
                out.append(char)
        text = "".join(out)
        text = re.sub(r"\x00(\d+)\x00", lambda m: protected[int(m.group(1))], text)
        return "\n".join(line.strip() for line in text.splitlines())

    @staticmethod
    def _cleanup_blank_lines(text):
        raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
        if not raw.strip():
            return ""
        cjk_count = len(re.findall(r"[\u3400-\u9fff\u3040-\u30ff]", raw))
        latin_count = len(re.findall(r"[A-Za-z]", raw))
        is_cjk = cjk_count > 0 and cjk_count >= latin_count
        protected = []

        def protect(match):
            protected.append(match.group(0))
            return f"\x00{len(protected) - 1}\x00"

        if is_cjk:
            raw = re.sub(r"[ \t\u3000]+", " ", raw)
            raw = re.sub(
                r"(?<=[\u3400-\u9fff\u3040-\u30ff])[ \t\u3000]+"
                r"(?=[\u3400-\u9fff\u3040-\u30ff])", "", raw)
            raw = re.sub(r"[ \t\u3000]+(?=[，。！？、；：）」』】》・…])", "", raw)
            raw = re.sub(r"(?<=[（「『【《・…])[ \t\u3000]+", "", raw)
            raw = re.sub(r"(?<=[，。！？、；：・…])[ \t\u3000]+", "", raw)
            lines = [line.strip() for line in raw.split("\n") if line.strip()]
            return "\n".join(lines)
        raw = re.sub(r"https?://\S+|www\.\S+|[\w.+-]+@[\w.-]+\.\w+", protect, raw)
        raw = re.sub(
            r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|Mt|vs|etc|e\.g|i\.e)\.",
            protect, raw, flags=re.I,
        )
        raw = re.sub(r"(?:\b[A-Za-z]\.){2,}", protect, raw)
        raw = re.sub(r"\d+(?:[.,:]\d+)+", protect, raw)
        raw = re.sub(r"[ \t\u3000]+", " ", raw)
        raw = re.sub(r"\s+([,.;:!?…])", r"\1", raw)
        raw = re.sub(r"([,;:!?])(?=[A-Za-z0-9])", r"\1 ", raw)
        raw = re.sub(r"\.(?=[A-Za-z])", ". ", raw)
        raw = re.sub(
            r"\x00(\d+)\x00",
            lambda m: protected[int(m.group(1))], raw)
        lines = [line.strip() for line in raw.split("\n")]
        while lines and not lines[0]:
            lines.pop(0)
        while lines and not lines[-1]:
            lines.pop()
        out = []
        blank = False
        for line in lines:
            if line:
                out.append(line)
                blank = False
            elif not blank:
                out.append("")
                blank = True
        return "\n".join(out)

    def _cleanup_scope(self, require_selection=False):
        rows = sorted(int(x) for x in self.tree.selection() if str(x).isdigit())
        if require_selection and not rows:
            messagebox.showwarning("文本清理", "删除全部标点必须先选中要处理的行。", parent=self.root)
            return None
        return rows or list(range(len(ENTRIES)))

    def cleanup_text(self, field, mode):
        if not ENTRIES or not self.document.editable:
            return
        if self._cell_edit is not None and not self._end_cell_edit(True):
            return
        rows = self._cleanup_scope(require_selection=(mode == "all"))
        if rows is None or not rows:
            return
        label = {
            "edge": "清理两端标点", "all": "删除全部标点",
            "blank_lines": "清理文本空白",
        }.get(mode, "文本清理")
        label += {"primary": "（原文）", "secondary": "（译文）", "both": ""}.get(field, "")
        plan = []
        for index in rows:
            if not (0 <= index < len(ENTRIES)):
                continue
            entry = ENTRIES[index]
            primary = str(entry.get("text") or "")
            secondary = str(entry.get("translation") or "")
            if field in ("primary", "both"):
                if mode == "edge":
                    primary = self._cleanup_edge(primary)
                elif mode == "all":
                    primary = self._cleanup_all_punct(primary)
                elif mode == "blank_lines":
                    primary = self._cleanup_blank_lines(primary)
            if field in ("secondary", "both"):
                if mode == "edge":
                    secondary = self._cleanup_edge(secondary)
                elif mode == "all":
                    secondary = self._cleanup_all_punct(secondary)
                elif mode == "blank_lines":
                    secondary = self._cleanup_blank_lines(secondary)
            plan.append((index, primary, secondary))
        applied = self.document.apply_pair_changes(plan, label=label)
        if not applied:
            self._set_list_hint("文本清理：没有可修改的内容")
            return
        self._after_structure_change(
            applied[0], f"{label}：已处理 {len(applied)} 行（Ctrl+Z 可撤销）")

    def cleanup_blank_rows(self):
        if not ENTRIES or not self.document.editable:
            return
        if self._cell_edit is not None and not self._end_cell_edit(True):
            return
        rows = self._cleanup_scope()
        blanks = []
        for index in rows:
            entry = ENTRIES[index]
            if (not str(entry.get("text") or "").strip()
                    and not str(entry.get("translation") or "").strip()):
                blanks.append(index)
        if not blanks:
            self._set_list_hint("文本清理：没有空白字幕行")
            return
        if not messagebox.askyesno(
                "删除空白字幕行",
                f"确定删除 {len(blanks)} 条空白字幕行吗？",
                parent=self.root):
            return
        try:
            next_row = self.document.delete_entries(blanks, label=f"删除空白字幕行 {len(blanks)} 行")
        except Exception as exc:
            self._set_list_hint(str(exc), error=True)
            return
        self._after_structure_change(
            next_row, f"已删除 {len(blanks)} 条空白字幕行（Ctrl+Z 可撤销）")

    def delete_all_translations(self):
        if not ENTRIES or not self.document.editable:
            return
        if self._cell_edit is not None and not self._end_cell_edit(True):
            return
        rows = [i for i, entry in enumerate(ENTRIES)
                if str(entry.get("translation") or "").strip()]
        if not rows:
            self._set_list_hint("没有可删除的译文")
            return
        if not messagebox.askyesno(
                "删除全部译文",
                f"将删除全部 {len(rows)} 行译文，只保留原文。\n"
                "不会修改时间轴，Ctrl+Z 可撤销。是否继续？",
                parent=self.root):
            return
        plan = [(i, str(ENTRIES[i].get("text") or ""), "") for i in rows]
        applied = self.document.apply_pair_changes(plan, label=f"删除全部译文 {len(rows)} 行")
        if applied:
            self._after_structure_change(
                applied[0], f"已删除全部 {len(applied)} 行译文（Ctrl+Z 可撤销）")

    def swap_primary_secondary(self):
        if not ENTRIES or not self.document.editable:
            return
        if self._cell_edit is not None and not self._end_cell_edit(True):
            return
        selected = sorted(int(x) for x in self.tree.selection() if str(x).isdigit())
        rows = selected or list(range(len(ENTRIES)))
        plan = []
        for index in rows:
            if not (0 <= index < len(ENTRIES)):
                continue
            entry = ENTRIES[index]
            primary = str(entry.get("text") or "")
            secondary = str(entry.get("translation") or "")
            if not secondary.strip():
                continue
            plan.append((index, secondary, primary))
        if not plan:
            self._set_list_hint("原文/译文互换：没有可互换的译文")
            return
        scope = f"选中的 {len(plan)} 行" if selected else f"全部 {len(plan)} 行"
        if not messagebox.askyesno(
                "原文/译文互换",
                f"将互换{scope}的原文和译文。\n"
                "时间轴不变，空译文行会跳过，Ctrl+Z 可撤销。\n\n是否继续？",
                parent=self.root):
            return
        applied = self.document.apply_pair_changes(
            plan, label=f"原文/译文互换 {len(plan)} 行")
        if applied:
            self._after_structure_change(
                applied[0], f"已互换 {len(applied)} 行原文/译文（Ctrl+Z 可撤销）")

    def open_cleanup_dialog(self):
        if not ENTRIES:
            messagebox.showwarning("文本清理", "当前字幕表为空。", parent=self.root)
            return
        dlg = getattr(self, "_cleanup_dialog", None)
        try:
            if dlg is not None and dlg.winfo_exists():
                dlg.deiconify()
                dlg.lift()
                return
        except tk.TclError:
            pass
        palette = editor_v2_theme.ui_palette(getattr(self, "theme_name", "light"))
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title("文本清理")
        win.transient(self.root)
        win.configure(bg=palette["BG"])
        self._cleanup_dialog = win

        def close():
            try:
                win.destroy()
            except tk.TclError:
                pass
            self._cleanup_dialog = None

        win.protocol("WM_DELETE_WINDOW", close)
        outer = tk.Frame(win, bg=palette["BG"], padx=14, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)
        tk.Label(
            outer,
            text="有选中行时只处理选中行；没有选中时，两端标点和空行处理全部行。\n"
                 "删除全部标点必须先选中行，并会二次确认。",
            bg=palette["BG"], fg=palette["MUTED"], font=(FONT, 9),
            justify="left", wraplength=430,
        ).pack(anchor="w", pady=(0, 10))
        grid = tk.Frame(outer, bg=palette["BG"])
        grid.pack(fill=tk.X)

        def button(parent, text, command):
            return tk.Button(
                parent, text=text, command=command, bg=palette["BUTTON_BG"],
                fg=palette["BUTTON_FG"], activebackground=palette["BUTTON_ACTIVE"],
                activeforeground=palette["TEXT"], relief="flat", bd=0,
                highlightthickness=0, padx=10, pady=5, cursor="hand2",
                font=(FONT, 9),
            )

        button(grid, "删除原文两端标点", lambda: self.cleanup_text("primary", "edge")).grid(
            row=0, column=0, sticky="ew", padx=3, pady=3)
        button(grid, "删除译文两端标点", lambda: self.cleanup_text("secondary", "edge")).grid(
            row=0, column=1, sticky="ew", padx=3, pady=3)
        button(grid, "删除原文全部标点…", lambda: self.cleanup_text("primary", "all")).grid(
            row=1, column=0, sticky="ew", padx=3, pady=3)
        button(grid, "删除译文全部标点…", lambda: self.cleanup_text("secondary", "all")).grid(
            row=1, column=1, sticky="ew", padx=3, pady=3)
        button(grid, "清理文本内空白", lambda: self.cleanup_text("both", "blank_lines")).grid(
            row=2, column=0, columnspan=2, sticky="ew", padx=3, pady=3)
        button(grid, "删除空白字幕行…", self.cleanup_blank_rows).grid(
            row=3, column=0, columnspan=2, sticky="ew", padx=3, pady=3)
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)
        button(outer, "关闭", close).pack(anchor="e", pady=(12, 0))
        win.update_idletasks()
        w, h = max(460, win.winfo_reqwidth()), max(260, win.winfo_reqheight())
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - w) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - h) // 2)
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.deiconify()
        win.lift()

    # ---------- shadowing ----------
    def _shadowing_get_pref(self, key, default=None):
        return self._prefs.get(key, default)

    def _shadowing_set_pref(self, key, value):
        self._prefs[key] = value
        self._save_prefs()
        return True

    def _shadowing_get_volume(self):
        try:
            if self.player is not None:
                return int(self.player.volume)
        except Exception:
            pass
        return 100

    def _shadowing_sentence(self, row=None):
        if not self.video_path or not ENTRIES:
            return None
        if row is None:
            row = self.selected_row
        try:
            row = int(row)
        except (TypeError, ValueError):
            return None
        if not (0 <= row < len(ENTRIES)):
            return None
        entry = ENTRIES[row]
        try:
            start, end = float(entry["start"]), float(entry["end"])
        except (KeyError, TypeError, ValueError):
            return None
        if end <= start:
            return None
        return {
            "row": row, "count": len(ENTRIES),
            "start": start, "end": end,
            "video_path": str(self.video_path or ""),
            "range_source": "committed",
            "committed_start": start, "committed_end": end,
        }

    def _shadowing_select_row(self, row):
        try:
            row = int(row)
        except (TypeError, ValueError):
            return False
        if not (0 <= row < len(ENTRIES)):
            return False
        self._select_row(row, seek=True, update_tree=True)
        return True

    def _on_shadowing_closed(self):
        self._shadowing_dialog = None

    def _on_legacy_editor_closed(self, _to_library=False):
        self._legacy_editor = None

    def open_legacy_editor(self):
        """Open the complete legacy Tk editor as a compatibility window."""
        legacy = getattr(self, "_legacy_editor", None)
        try:
            if legacy is not None and legacy.win.winfo_exists():
                legacy.win.deiconify()
                legacy.win.lift()
                legacy.win.focus_force()
                return
        except Exception:
            pass
        self._legacy_editor = None
        if self.document.dirty:
            if not messagebox.askyesno(
                    "完整编辑器",
                    "当前有未保存修改。\n\n完整编辑器读取磁盘上的字幕文件，"
                    "未保存修改不会自动带入。\n\n继续打开？",
                    parent=self.root):
                return
        try:
            if self.player is not None and self._player_ready:
                self.player.pause = True
                self._update_play_button()
        except Exception:
            pass
        try:
            from ui.editor.legacy_editor_window import SubtitleEditorWindow
            legacy = SubtitleEditorWindow(
                self.root, on_closed=self._on_legacy_editor_closed)
        except Exception as exc:
            messagebox.showerror(
                "完整编辑器", f"无法打开完整编辑器：\n{exc}", parent=self.root)
            return
        self._legacy_editor = legacy
        if self.video_path:
            try:
                legacy._load_video(self.video_path)
            except Exception:
                pass
        if self.document.path:
            try:
                legacy._load_srt(self.document.path)
            except Exception:
                pass
        try:
            legacy.win.deiconify()
            legacy.win.lift()
            legacy.win.focus_force()
        except Exception:
            pass

    def open_shadowing(self, row=None):
        if not (self.video_path and ENTRIES):
            messagebox.showinfo("影子跟读", "请先打开视频并载入字幕。", parent=self.root)
            return
        if row is None:
            row = self.selected_row
        try:
            row = int(row)
        except (TypeError, ValueError):
            row = -1
        if not (0 <= row < len(ENTRIES)):
            messagebox.showinfo("影子跟读", "请先选中一行字幕。", parent=self.root)
            return
        dlg = getattr(self, "_shadowing_dialog", None)
        try:
            if dlg is not None and dlg.win.winfo_exists():
                dlg.load_row(row)
                dlg.win.deiconify()
                dlg.win.lift()
                return
        except tk.TclError:
            pass
        try:
            from ui.editor.shadowing_dialog import ShadowingDialog
            self._shadowing_dialog = ShadowingDialog(
                self.root,
                get_sentence=self._shadowing_sentence,
                get_pref=self._shadowing_get_pref,
                set_pref=self._shadowing_set_pref,
                get_volume=self._shadowing_get_volume,
                start_row=row,
                geometry=str(self._prefs.get("shadowing_geometry", "") or ""),
                on_geometry=lambda geometry: self._shadowing_set_pref(
                    "shadowing_geometry", geometry),
                on_close=self._on_shadowing_closed,
                on_row_selected=self._shadowing_select_row,
            )
        except Exception as exc:
            self._shadowing_dialog = None
            messagebox.showerror("影子跟读", f"打开影子跟读失败：\n{exc}", parent=self.root)

    # ---------- AI proofreading / translation (reuse old dialogs) ----------
    @property
    def entries(self):
        """Compatibility surface for the shared AI dialogs."""
        return ENTRIES

    @staticmethod
    def _split_text(text):
        primary, _, rest = str(text or "").partition("\n")
        return primary, rest

    def _learning_target_info(self):
        """Cache target for the shared AI dialogs: video first, then SRT."""
        video_path = getattr(self, "video_path", "")
        if video_path:
            try:
                path = os.path.abspath(os.path.expanduser(os.fspath(video_path)))
                return "video:" + os.path.normcase(path), os.path.basename(path)
            except Exception:
                pass
        try:
            srt_path = str(getattr(self.document, "path", "") or "")
        except Exception:
            srt_path = ""
        if srt_path:
            try:
                path = os.path.abspath(os.path.expanduser(srt_path))
                return "srt:" + os.path.normcase(path), os.path.basename(path)
            except Exception:
                pass
        return "", ""

    def _web_language_hint(self):
        text = "\n".join(str(e.get("text") or "") for e in ENTRIES)
        if not text.strip():
            text = "\n".join(str(e.get("translation") or "") for e in ENTRIES)
        if not text.strip():
            return ""
        return self._lookup_language_hint(text)

    # ---------- learning statistics ----------
    def _learning_idle_minutes_pref(self):
        try:
            value = int(float(self._prefs.get("learning_idle_minutes", 3) or 3))
        except (TypeError, ValueError):
            value = 3
        return max(1, min(60, value))

    def _learning_media_ready(self):
        if not getattr(self, "video_path", ""):
            return False
        try:
            return bool(self.player is not None and self._player_ready)
        except Exception:
            return False

    def _learning_windows(self):
        windows = [self.root]
        for attr in (
            "_settings_dialog", "_web_ai_window", "_shadowing_dialog",
            "_stats_dialog", "_subtitle_ai_dialog", "_subtitle_translate_dialog",
        ):
            obj = getattr(self, attr, None)
            if obj is not None:
                windows.append(getattr(obj, "win", obj))
        for attr in ("_tool_audio", "_tool_subtitle", "_tool_merge"):
            obj = getattr(self, attr, None)
            if obj is not None:
                windows.append(getattr(obj, "dialog", obj))
        cleanup = getattr(self, "_cleanup_dialog", None)
        if cleanup is not None:
            windows.append(cleanup)
        return windows

    def _foreground_learning_source(self):
        """Only count while Sest or one of its own windows is foreground."""
        try:
            if not self.root.winfo_viewable():
                return ""
        except tk.TclError:
            return ""
        if os.name != "nt":
            try:
                return "editor" if self.root.focus_displayof() is not None else ""
            except tk.TclError:
                return ""
        try:
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return ""
            fg_root = user32.GetAncestor(hwnd, 2)
            for window in self._learning_windows():
                try:
                    if window is None or not window.winfo_viewable():
                        continue
                    if window.state() == "iconic":
                        continue
                    root = user32.GetAncestor(int(window.winfo_id()), 2)
                    if root and root == fg_root:
                        return "editor"
                except (tk.TclError, ValueError, TypeError):
                    continue
        except Exception:
            pass
        return ""

    def _stats_language_hint(self):
        key, _name = self._learning_target_info()
        if self._stats_lang_key != key:
            try:
                language = self._web_language_hint()
            except Exception:
                language = ""
            self._stats_lang = str(language or "").strip().lower()
            self._stats_lang_key = key
        return self._stats_lang

    def _sync_learning_target(self):
        stats = getattr(self, "learning_stats", None)
        if stats is None:
            return
        try:
            key, name = self._learning_target_info()
            stats.set_target(key, name, self._stats_language_hint())
        except Exception:
            pass

    def _learning_tick(self):
        self._stats_tick_after = None
        if getattr(self, "_closing", False):
            return
        try:
            stats = getattr(self, "learning_stats", None)
            if stats is not None:
                self._sync_learning_target()
                media_ready = self._learning_media_ready()
                stats.set_media_ready(media_ready)
                playing = False
                try:
                    playing = bool(
                        self.player is not None and self._player_ready
                        and not self.player.pause)
                except Exception:
                    playing = False
                allowed = bool(
                    media_ready and self._foreground_learning_source() == "editor")
                if allowed and playing:
                    try:
                        stats.touch()
                    except Exception:
                        pass
                stats.tick(playing=playing, allowed=allowed)
                self._refresh_learning_label()
        except Exception:
            pass
        try:
            self._stats_tick_after = self.root.after(1000, self._learning_tick)
        except tk.TclError:
            self._stats_tick_after = None

    def _refresh_learning_label(self):
        stats = getattr(self, "learning_stats", None)
        label = getattr(self, "_learning_stats_label", None)
        if stats is None or label is None:
            return
        try:
            label.config(
                text=(f"● 今日 {format_duration(stats.today_seconds(), True)}"
                      f" · 本次 {format_duration(stats.current_seconds())}"))
        except tk.TclError:
            pass

    def _save_learning_stats_geometry(self, geometry):
        self._prefs["learning_stats_geometry"] = str(geometry or "")
        self._save_prefs()

    def open_learning_stats(self):
        stats = getattr(self, "learning_stats", None)
        if stats is None:
            messagebox.showinfo("学习统计", "学习统计暂时不可用。", parent=self.root)
            return
        dlg = getattr(self, "_stats_dialog", None)
        try:
            if dlg is not None and dlg.win.winfo_exists():
                dlg.win.deiconify()
                dlg.win.lift()
                dlg.refresh()
                return
        except tk.TclError:
            self._stats_dialog = None
        try:
            from ui.editor.learning_stats_dialog import LearningStatsDialog
            self._stats_dialog = LearningStatsDialog(
                self.root, stats,
                geometry=self._prefs.get("learning_stats_geometry"),
                on_geometry=self._save_learning_stats_geometry,
            )
        except Exception as exc:
            messagebox.showerror("学习统计", str(exc), parent=self.root)

    def open_subtitle_ai(self):
        if not ENTRIES:
            messagebox.showwarning("AI 校对", "当前字幕表为空。", parent=self.root)
            return
        if not getattr(self.document, "editable", True):
            messagebox.showwarning("AI 校对", "ASS 字幕当前只读，无法应用 AI 修改。", parent=self.root)
            return
        self._apply_editor_ai_settings_to_legacy()
        dlg = getattr(self, "_subtitle_ai_dialog", None)
        try:
            if dlg is not None and dlg.win.winfo_exists():
                dlg.win.deiconify()
                dlg.win.lift()
                dlg.win.focus_force()
                return
        except tk.TclError:
            pass
        selected = [int(x) for x in self.tree.selection() if str(x).isdigit()]
        from ui.editor.subtitle_ai_dialog import SubtitleAiDialog
        self._subtitle_ai_dialog = SubtitleAiDialog(
            self, list(range(len(ENTRIES))), selected_indices=selected,
            on_apply=self._apply_subtitle_ai_changes,
            on_locate=self._locate_subtitle_ai_row,
            on_translate=lambda: self.open_subtitle_translate(selected_only=False),
        )

    def open_subtitle_translate(self, selected_only=True):
        if not ENTRIES:
            messagebox.showwarning("AI 翻译", "当前字幕表为空。", parent=self.root)
            return
        if not getattr(self.document, "editable", True):
            messagebox.showwarning("AI 翻译", "ASS 字幕当前只读，无法应用 AI 修改。", parent=self.root)
            return
        self._apply_editor_ai_settings_to_legacy()
        dlg = getattr(self, "_subtitle_translate_dialog", None)
        try:
            if dlg is not None and dlg.win.winfo_exists():
                dlg.win.deiconify()
                dlg.win.lift()
                dlg.win.focus_force()
                return
        except tk.TclError:
            pass
        selected = ([int(x) for x in self.tree.selection() if str(x).isdigit()]
                    if selected_only else [])
        from ui.editor.subtitle_translate_dialog import SubtitleTranslateDialog
        self._subtitle_translate_dialog = SubtitleTranslateDialog(
            self, list(range(len(ENTRIES))), selected,
            on_apply=self._apply_subtitle_translate_changes,
            on_locate=self._locate_subtitle_ai_row,
        )

    def _apply_ai_text_changes(self, changes, label):
        if not changes:
            return
        if self._cell_edit is not None:
            self._end_cell_edit(True)
        try:
            applied = self.document.apply_text_changes(changes, label=label)
        except Exception as exc:
            self._set_list_hint(str(exc), error=True)
            return
        if not applied:
            self._set_list_hint(f"{label}：字幕行已变化，未应用；请重新打开窗口", error=True)
            return
        skipped = len(changes) - len(applied)
        hint = f"{label}：已应用 {len(applied)} 行（Ctrl+Z 可撤销）"
        if skipped:
            hint += f"，跳过 {skipped} 行"
        self._after_structure_change(applied[0], hint)

    def _apply_subtitle_ai_changes(self, changes):
        self._apply_ai_text_changes(changes, "AI 校对")

    def _apply_subtitle_translate_changes(self, changes):
        self._apply_ai_text_changes(changes, "AI 翻译")

    def _locate_subtitle_ai_row(self, idx):
        try:
            idx = int(idx)
        except (TypeError, ValueError):
            return
        if not (0 <= idx < len(ENTRIES)):
            return
        if self._cell_edit is not None:
            self._end_cell_edit(True)
        self._select_row(idx, seek=True, update_tree=True)
        try:
            self.timeline.ensure_range_visible(
                float(ENTRIES[idx]["start"]), float(ENTRIES[idx]["end"]),
            )
        except Exception:
            pass
        self._set_list_hint(f"已定位第 {idx + 1} 行")

    def transcribe_selected_rows(self):
        controller = getattr(self, "row_asr", None)
        if controller is not None:
            controller.transcribe_selected()

    def apply_row_asr_results(self, append=False):
        controller = getattr(self, "row_asr", None)
        if controller is None:
            return "break"
        return controller.apply_results(append)

    def open_settings(self):
        dlg = getattr(self, "_settings_dialog", None)
        try:
            if dlg is not None and dlg.win.winfo_exists():
                dlg.win.deiconify()
                dlg.win.lift()
                dlg.win.focus_force()
                return
        except tk.TclError:
            pass
        from ui.editor.editor_v2_settings import SettingsDialog
        self._settings_dialog = SettingsDialog(self)

    # ---------- hard-subtitle OCR ----------
    @staticmethod
    def _hardsub_ocr_region_valid(values):
        try:
            x, y, w, h = (float(v) for v in list(values)[:4])
        except (TypeError, ValueError):
            return None
        if not all(v == v for v in (x, y, w, h)):
            return None
        x = max(0.0, min(95.0, x))
        y = max(0.0, min(95.0, y))
        w = max(1.0, min(100.0 - x, w))
        h = max(1.0, min(100.0 - y, h))
        return x, y, w, h

    def _hardsub_ocr_video_key(self):
        try:
            return str(Path(self.video_path).resolve())
        except Exception:
            return str(self.video_path or "")

    def _hardsub_ocr_saved_regions(self):
        raw = self._prefs.get("hardsub_ocr_regions", {})
        return dict(raw) if isinstance(raw, dict) else {}

    def _hardsub_ocr_initial_region(self):
        regions = self._hardsub_ocr_saved_regions()
        saved = self._hardsub_ocr_region_valid(regions.get(self._hardsub_ocr_video_key()))
        if saved:
            return saved
        return 10.0, 65.0, 80.0, 25.0

    def _save_hardsub_ocr_region(self, region):
        region = self._hardsub_ocr_region_valid(region)
        if not region:
            return
        regions = self._hardsub_ocr_saved_regions()
        regions[self._hardsub_ocr_video_key()] = [round(v, 2) for v in region]
        self._prefs["hardsub_ocr_regions"] = regions
        self._save_prefs()

    def _set_ocr_menu(self, label=None, state=None):
        index = getattr(self, "_ocr_stop_menu_index", None)
        if index is None:
            return
        try:
            if label is not None:
                self.tools_menu.entryconfigure(index, label=label)
            if state is not None:
                self.tools_menu.entryconfigure(index, state=state)
        except Exception:
            pass

    def _focus_video_for_ocr(self):
        if os.name != "nt":
            return False
        try:
            u = ctypes.windll.user32
            root_hwnd = u.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            video_hwnd = self.video_frame.winfo_id()
            u.ShowWindow(root_hwnd, 9)
            u.BringWindowToTop(root_hwnd)
            u.SetForegroundWindow(root_hwnd)
            u.SetFocus(video_hwnd)
            u.GetForegroundWindow.restype = ctypes.c_void_p
            current = int(u.GetForegroundWindow() or 0)
            return current in (int(root_hwnd), int(video_hwnd))
        except Exception:
            return False

    def _on_hardsub_ocr_region_cancelled(self):
        if not self._ocr_selecting:
            return
        self._ocr_selecting = False
        self._set_ocr_menu("停止硬字幕 OCR", "disabled")
        self._set_list_hint("硬字幕 OCR 已取消")

    def _store_hardsub_ocr_region(self, args):
        if not self._ocr_selecting:
            return
        try:
            values = [float(x) for x in list(args)[-4:]]
        except (TypeError, ValueError):
            self._ocr_selecting = False
            self._set_ocr_menu("停止硬字幕 OCR", "disabled")
            self._set_list_hint("硬字幕 OCR 区域数据无效", error=True)
            return
        region = self._hardsub_ocr_region_valid(values)
        self._ocr_selecting = False
        self._set_ocr_menu("停止硬字幕 OCR", "disabled")
        if not region:
            self._set_list_hint("硬字幕 OCR 区域无效", error=True)
            return
        self._save_hardsub_ocr_region(region)
        self._begin_hardsub_ocr(region)

    def _apply_editor_ai_settings_to_legacy(self):
        """Bridge new editor AI connection prefs into the shared AI core config."""
        prefs = self._prefs
        keys = (
            "ai_api_key", "ai_base_url", "ai_model", "ai_no_thinking",
            "ai_history_rounds", "ai_temperature", "ai_font_size",
            "ai_web_search", "ai_auto_ask", "ai_system_prompt",
        )
        if not any(k in prefs for k in keys):
            return
        try:
            from config.settings import app_config
            if "ai_api_key" in prefs:
                app_config.set("ai.api_key", str(prefs.get("ai_api_key") or ""))
            if "ai_base_url" in prefs:
                app_config.set("ai.base_url", str(prefs.get("ai_base_url") or ""))
            if "ai_model" in prefs:
                app_config.set("ai.model", str(prefs.get("ai_model") or ""))
            if "ai_no_thinking" in prefs:
                app_config.set("ai.no_thinking", bool(prefs.get("ai_no_thinking")))
            if "ai_history_rounds" in prefs:
                try:
                    rounds = max(0, min(50, int(float(prefs.get("ai_history_rounds")))))
                except (TypeError, ValueError):
                    rounds = 8
                app_config.set("ai.history_rounds", rounds)
            if "ai_temperature" in prefs:
                raw = str(prefs.get("ai_temperature") or "").strip()
                if raw:
                    try:
                        temp = max(0.0, min(2.0, float(raw)))
                    except ValueError:
                        temp = ""
                else:
                    temp = ""
                app_config.set("ai.temperature", temp)
            if "ai_font_size" in prefs:
                try:
                    font_size = max(10, min(24, int(float(prefs.get("ai_font_size")))))
                except (TypeError, ValueError):
                    font_size = 13
                app_config.set("ai.font_size", font_size)
            if "ai_web_search" in prefs:
                app_config.set("ai.web_search", bool(prefs.get("ai_web_search")))
            if "ai_auto_ask" in prefs:
                app_config.set("ai.auto_ask", bool(prefs.get("ai_auto_ask")))
            if "ai_system_prompt" in prefs:
                app_config.set("ai.system_prompt", str(prefs.get("ai_system_prompt") or ""))
        except Exception:
            pass

    def _apply_editor_asr_service_settings_to_legacy(self):
        """Bridge new-editor ASR service settings into shared core.asr config."""
        prefs = self._prefs
        keys = ("asr_service_base_url", "asr_service_api_key", "asr_service_model")
        if not any(k in prefs for k in keys):
            return
        try:
            from config.settings import app_config
            if "asr_service_base_url" in prefs:
                app_config.set("asr.base_url", str(prefs.get("asr_service_base_url") or ""))
            if "asr_service_api_key" in prefs:
                app_config.set("asr.api_key", str(prefs.get("asr_service_api_key") or ""))
            if "asr_service_model" in prefs:
                app_config.set("asr.model", str(prefs.get("asr_service_model") or ""))
            app_config.set("asr.configured", True)
        except Exception:
            pass

    def _apply_editor_ocr_settings_to_legacy(self):
        """Bridge new editor OCR component/FFmpeg prefs to the shared backend."""
        prefs = self._prefs
        if "ocr_ffmpeg" in prefs:
            value = str(prefs.get("ocr_ffmpeg") or "").strip()
            if value:
                os.environ["HARDSUB_FFMPEG"] = value
            else:
                os.environ.pop("HARDSUB_FFMPEG", None)
        if "ocr_component_dir" in prefs:
            try:
                from core import hardsub_ocr
                hardsub_ocr.set_component_dir(str(prefs.get("ocr_component_dir") or ""))
            except Exception:
                pass

    def start_hardsub_ocr(self):
        if self._ocr_job is not None:
            self._set_list_hint("硬字幕 OCR 正在进行", error=True)
            return
        if self._ocr_selecting:
            self._set_list_hint("请在视频画面上完成 OCR 区域选择", error=True)
            return
        if self._asr_job is not None:
            self._set_list_hint("语音识别正在进行", error=True)
            return
        if getattr(getattr(self, "row_asr", None), "busy", False):
            self._set_list_hint("选中行语音识别正在进行", error=True)
            return
        if not self.video_path:
            messagebox.showwarning("硬字幕 OCR", "请先打开视频文件。", parent=self.root)
            return
        if ENTRIES:
            messagebox.showwarning(
                "硬字幕 OCR",
                "当前字幕表已有内容；硬字幕 OCR 只支持空字幕表。",
                parent=self.root,
            )
            return
        if not getattr(self.document, "editable", True):
            messagebox.showwarning("硬字幕 OCR", "ASS 字幕当前只读。", parent=self.root)
            return
        if self.player is None or not self._player_ready:
            messagebox.showwarning("硬字幕 OCR", "播放器尚未就绪，无法框选区域。", parent=self.root)
            return
        try:
            self._apply_editor_ocr_settings_to_legacy()
            from core import hardsub_ocr
            status = hardsub_ocr.component_status()
            if not status.ready:
                messagebox.showwarning(
                    "硬字幕 OCR",
                    f"OCR 组件不可用：\n{status.missing_text()}",
                    parent=self.root,
                )
                return
        except Exception as exc:
            messagebox.showerror("硬字幕 OCR", f"OCR 组件加载失败：\n{exc}", parent=self.root)
            return
        if self._ocr_script_path() is None:
            messagebox.showwarning("硬字幕 OCR", "缺少 OCR 区域选择脚本。", parent=self.root)
            return
        region = self._hardsub_ocr_initial_region()
        self._ocr_selecting = True
        self._set_ocr_menu("取消 OCR 框选", "normal")
        self._set_list_hint(
            "硬字幕 OCR：请选择字幕区域，Enter 开始框选 / Esc 取消")
        try:
            self.player.pause = True
        except Exception:
            pass

        def begin_selection():
            if not self._ocr_selecting or self._closing:
                return
            focused = self._focus_video_for_ocr()
            try:
                self.player.script_message(
                    "vsa-ocr-region-start", f"{region[0]:.2f}", f"{region[1]:.2f}",
                    f"{region[2]:.2f}", f"{region[3]:.2f}",
                )
            except Exception as exc:
                self._ocr_selecting = False
                self._set_ocr_menu("停止硬字幕 OCR", "disabled")
                self._set_list_hint(f"无法进入 OCR 框选：{exc}", error=True)
                return
            if not focused:
                self._set_list_hint("硬字幕 OCR：请先点击视频画面，再按 Enter 开始框选/确认")

        try:
            self.root.after(120, begin_selection)
        except tk.TclError:
            begin_selection()

    @staticmethod
    def _new_hardsub_ocr_progress():
        return {
            "phase": "preflight", "extract_pct": 0, "ocr_count": 0,
            "frames": 0, "extract_done": False, "ocr_started": False,
            "finalizing": False,
        }

    def _hardsub_ocr_progress_text(self, job):
        try:
            elapsed = max(0.0, time.monotonic() - float(job.get("opened_at") or time.monotonic()))
        except (TypeError, ValueError):
            elapsed = 0.0
        clock = f"{int(elapsed // 60):02d}:{int(elapsed % 60):02d}"
        prog = job.get("progress") or {}
        if prog.get("finalizing"):
            return f"硬字幕 OCR：正在整理字幕 · {clock}"
        if prog.get("extract_done"):
            return (f"硬字幕 OCR：OCR 识别中 · 已识别 {prog.get('ocr_count', 0)} 条"
                    f" · {clock}")
        phase = str(prog.get("phase") or "preflight")
        if phase == "retry":
            return f"硬字幕 OCR：崩溃后改用串行重试 · {clock}"
        if phase == "compat":
            return f"硬字幕 OCR：媒体转码中 · {clock}"
        if phase == "extract":
            return (f"硬字幕 OCR：提取 {prog.get('extract_pct', 0)}% · "
                    f"已识别 {prog.get('ocr_count', 0)} 条 · {clock}")
        return f"硬字幕 OCR：准备中 · {clock}"

    def _hardsub_ocr_tick(self, job):
        if getattr(self, "_closing", False) or self._ocr_job is not job:
            self._ocr_tick_after = None
            return
        self._set_list_hint(self._hardsub_ocr_progress_text(job))
        try:
            self._ocr_tick_after = self.root.after(
                500, lambda j=job: self._hardsub_ocr_tick(j))
        except tk.TclError:
            self._ocr_tick_after = None

    def _cancel_hardsub_ocr_tick(self):
        after_id = self._ocr_tick_after
        self._ocr_tick_after = None
        if after_id is not None:
            try:
                self.root.after_cancel(after_id)
            except tk.TclError:
                pass

    def cancel_hardsub_ocr(self):
        if self._ocr_selecting:
            self._ocr_selecting = False
            try:
                self.player.script_message("vsa-ocr-region-cancel")
            except Exception:
                pass
            self._set_ocr_menu("停止硬字幕 OCR", "disabled")
            self._set_list_hint("硬字幕 OCR 已取消")
            return
        job = self._ocr_job
        if job is None:
            return
        job["event"].set()
        try:
            from core import hardsub_ocr
            hardsub_ocr.terminate_process_tree(job.get("proc"))
        except Exception:
            pass
        self._set_ocr_menu("正在停止硬字幕 OCR", "disabled")
        self._set_list_hint("硬字幕 OCR：正在取消…")

    def _begin_hardsub_ocr(self, region):
        if self._ocr_job is not None:
            self._set_list_hint("硬字幕 OCR 正在进行", error=True)
            return
        if self._asr_job is not None:
            self._set_list_hint("语音识别正在进行", error=True)
            return
        if ENTRIES:
            self._set_list_hint("字幕表已有内容，已取消硬字幕 OCR", error=True)
            return
        try:
            from core import hardsub_ocr
            status = hardsub_ocr.component_status()
            if not status.ready:
                self._set_list_hint("硬字幕 OCR 组件不可用", error=True)
                return
            crop = hardsub_ocr.crop_from_region(region)
            video = str(Path(self.video_path).resolve())
            cmd = hardsub_ocr.build_command(video, crop, status.directory)
            retry_cmd = hardsub_ocr.build_command(
                video, crop, status.directory, no_overlap=True)
        except Exception as exc:
            self._set_list_hint(f"硬字幕 OCR 启动失败：{exc}", error=True)
            return
        resume_pos = self._release_player_for_asr()
        stop_event = threading.Event()
        job = {
            "event": stop_event, "proc": None, "resume_pos": resume_pos,
            "video": video, "crop": crop, "component_dir": status.directory,
            "cmd": cmd, "retry_cmd": retry_cmd, "opened_at": time.monotonic(),
            "cancel_requested": False, "progress": self._new_hardsub_ocr_progress(),
        }
        self._ocr_job = job
        self._set_ocr_menu("停止硬字幕 OCR", "normal")
        self._set_list_hint("硬字幕 OCR：准备中…")
        try:
            self._ocr_tick_after = self.root.after(
                300, lambda j=job: self._hardsub_ocr_tick(j))
        except tk.TclError:
            self._ocr_tick_after = None
        threading.Thread(
            target=self._run_hardsub_ocr, args=(job,),
            name="vsa-editor-v2-ocr", daemon=True,
        ).start()

    @staticmethod
    def _hardsub_ocr_should_retry(attempt, error, retry_cmd):
        return (int(attempt or 0) == 1
                and "VideoSubFinder 执行失败" in str(error or "")
                and bool(retry_cmd))

    def _run_hardsub_ocr(self, job):
        from core import hardsub_ocr
        error = ""
        cancelled = False
        final_srt = None
        cues = []
        rc = None
        attempts = 0
        started = job.get("opened_at") or time.monotonic()

        def parse_line(line, prog):
            if not isinstance(prog, dict):
                return
            stripped = line.strip()
            if "[1/2]" in stripped:
                prog["phase"] = "extract"
            match = re.search(r"Progress:\s*(\d+)%", line)
            if match:
                prog["phase"] = "extract"
                prog["extract_pct"] = int(match.group(1))
            if stripped.startswith("Frame:"):
                prog["frames"] += 1
            if stripped == "FINISH":
                prog["extract_done"] = True
            if (stripped.startswith("[2/2]") or stripped.startswith("[并行]")
                    or stripped.startswith("[开始]")):
                prog["ocr_started"] = True
            if "[兼容]" in stripped:
                prog["phase"] = "compat"
            if (stripped.startswith("[并行]")
                    and not stripped.startswith("[并行] 等待")
                    and re.match(r"^\[并行\]\s+\d", stripped)):
                prog["ocr_count"] += 1
            serial = re.match(
                r"^\[(\d+)/(\d+)\]\s+\d{2}:\d{2}:\d{2},\d{3}", stripped)
            if serial:
                prog["ocr_count"] = int(serial.group(1))
                prog["frames"] = max(prog.get("frames", 0), int(serial.group(2)))
            done = re.match(r"^\[完成\]\s+(\d+)\s+条字幕", stripped)
            if done:
                prog["ocr_count"] = int(done.group(1))
            if stripped.startswith(("[命名]", "[清理]", "[近似重复]", "[制作信息]")):
                prog["finalizing"] = True

        try:
            while True:
                attempts += 1
                if attempts == 1:
                    cmd = list(job.get("cmd") or [])
                    prog = job.get("progress")
                else:
                    cmd = list(job.get("retry_cmd") or job.get("cmd") or [])
                    job["progress"] = self._new_hardsub_ocr_progress()
                    job["progress"]["phase"] = "retry"
                    prog = job["progress"]
                    if job["event"].is_set():
                        cancelled = True
                        break
                    time.sleep(1.0)
                    if job["event"].is_set():
                        cancelled = True
                        break
                if not cmd:
                    error = "外部 OCR 命令为空"
                    break
                proc = subprocess.Popen(
                    cmd, cwd=str(job["component_dir"]),
                    env=hardsub_ocr.launch_env(),
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace", bufsize=1,
                    creationflags=(0x08000000 if os.name == "nt" else 0),
                )
                job["proc"] = proc
                attempt_lines = []
                for line in proc.stdout:
                    attempt_lines.append(line.rstrip("\r\n"))
                    if job["event"].is_set():
                        hardsub_ocr.terminate_process_tree(proc)
                        break
                    parse_line(line, prog)
                rc = proc.wait()
                job["proc"] = None
                if job["event"].is_set():
                    cancelled = True
                    break
                if rc != 0:
                    errors = [x.strip() for x in attempt_lines
                              if x.strip().startswith("[错误]")]
                    attempt_error = (errors[-1] if errors
                                     else f"外部 OCR 进程退出码 {rc}")
                    if "没有检测到字幕帧" in attempt_error:
                        attempt_error = (
                            "未检测到硬字幕；请确认画面和区域，或改用 语音识别")
                    if self._hardsub_ocr_should_retry(
                            attempts, attempt_error, job.get("retry_cmd")):
                        error = ""
                        continue
                    error = (f"串行重试仍失败：{attempt_error}"
                             if attempts > 1 else attempt_error)
                    break
                final_srt = hardsub_ocr.final_srt_from_log(
                    "\n".join(attempt_lines))
                if final_srt is None or not final_srt.is_file():
                    try:
                        candidates = [
                            p for p in Path(job["video"]).parent.glob(
                                Path(job["video"]).stem + "*.srt")
                            if p.is_file() and p.stat().st_mtime >= started - 2
                        ]
                        if candidates:
                            final_srt = max(candidates, key=lambda p: p.stat().st_mtime)
                    except OSError:
                        pass
                if final_srt is None or not final_srt.is_file():
                    error = "OCR 完成但没有生成 SRT"
                    break
                cues, _encoding, _newline = srt_io.read_srt(str(final_srt))
                if not cues:
                    error = "OCR 生成的 SRT 没有字幕条目"
                    break
                error = ""
                break
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        finally:
            job["proc"] = None
            result = {
                "ok": bool(not cancelled and not error and cues),
                "cancelled": cancelled, "error": error, "cues": cues,
                "srt_path": str(final_srt) if final_srt else "",
                "returncode": rc, "attempts": attempts,
                "elapsed": time.monotonic() - started,
            }
            if not self._closing:
                try:
                    self.root.after(
                        0, lambda j=job, r=result: self._finish_hardsub_ocr(j, r))
                except tk.TclError:
                    pass

    def _finish_hardsub_ocr(self, job, result):
        if self._ocr_job is not job:
            return
        self._cancel_hardsub_ocr_tick()
        self._ocr_job = None
        self._set_ocr_menu("停止硬字幕 OCR", "disabled")
        if getattr(self, "_closing", False):
            return
        resume_pos = job.get("resume_pos")
        if resume_pos is not None:
            self._restore_player_after_asr(resume_pos)
        if not result.get("ok"):
            if result.get("cancelled"):
                self._set_list_hint("硬字幕 OCR 已取消")
            else:
                error = str(result.get("error") or "未知错误")
                self._set_list_hint(f"硬字幕 OCR 失败：{error}", error=True)
                messagebox.showerror("硬字幕 OCR", error, parent=self.root)
            return
        if ENTRIES:
            self._set_list_hint("OCR 已完成，但字幕表已有内容，未导入", error=True)
            return
        cues = result.get("cues") or []
        try:
            count = self.document.replace_generated_entries(cues, label="硬字幕 OCR")
        except Exception as exc:
            self._set_list_hint(str(exc), error=True)
            return
        if not count:
            self._set_list_hint("硬字幕 OCR：没有可导入的字幕条目", error=True)
            return
        elapsed = float(result.get("elapsed") or 0.0)
        self._after_structure_change(0, f"硬字幕 OCR 完成：{count} 条")
        messagebox.showinfo(
            "硬字幕 OCR",
            f"已生成 {count} 条字幕\n用时 {elapsed:.1f} 秒",
            parent=self.root,
        )

    # ---------- whole-video speech recognition ----------
    @staticmethod
    def _asr_backend_label(backend):
        value = str(backend or "").strip()
        low = value.lower()
        if "vulkan" in low:
            return "GPU（Vulkan）"
        if "cuda" in low:
            return "GPU（CUDA）"
        if "cpu" in low:
            return "CPU"
        return value or "未知后端"

    def _release_player_for_asr(self):
        """Close libmpv while the local ASR model runs to free GPU memory."""
        pos = None
        try:
            if self.player is not None:
                pos = self.player.time_pos
        except Exception:
            pass
        try:
            if self.player is not None:
                self.player.terminate()
        except Exception:
            pass
        self.player = None
        self._player_ready = False
        self._sub_added_for = ""
        self._cleanup_mpv_subtitle()
        return pos

    def _restore_player_after_asr(self, pos):
        if getattr(self, "_closing", False) or not self.video_path:
            return
        try:
            self._pending_resume_pos = float(pos) if pos is not None else None
        except (TypeError, ValueError):
            self._pending_resume_pos = None
        self._reload_player()

    def _apply_editor_asr_settings_to_legacy(self):
        """Bridge the new editor's ASR prefs into the shared legacy config."""
        prefs = self._prefs
        if not any(k in prefs for k in ("asr_model", "asr_backend", "asr_language")):
            return
        try:
            from config.settings import app_config
            values = {
                "asr.local.model": str(prefs.get("asr_model") or ""),
                "asr.local.backend": str(prefs.get("asr_backend") or "auto"),
                "asr.language": str(prefs.get("asr_language") or ""),
            }
            for key, value in values.items():
                if app_config.get(key) != value:
                    app_config.set(key, value)
        except Exception:
            pass

    def transcribe_current_video(self):
        """Tools → 语音识别（整片）: transcribe into an empty table."""
        if self._asr_job is not None:
            self._set_list_hint("语音识别正在进行", error=True)
            return
        if self._ocr_job is not None or self._ocr_selecting:
            self._set_list_hint("硬字幕 OCR 正在进行", error=True)
            return
        if getattr(getattr(self, "row_asr", None), "busy", False):
            self._set_list_hint("选中行语音识别正在进行", error=True)
            return
        if not self.video_path:
            messagebox.showwarning("语音识别", "请先打开视频或音频文件。", parent=self.root)
            return
        if ENTRIES:
            messagebox.showwarning(
                "语音识别",
                "当前字幕表已有内容。\n"
                "整片识别目前只支持空字幕表，请先新建或清空字幕表。",
                parent=self.root,
            )
            return
        if not getattr(self.document, "editable", True):
            messagebox.showwarning("语音识别", "ASS 字幕当前只读，无法导入识别结果。", parent=self.root)
            return
        try:
            self._apply_editor_asr_settings_to_legacy()
            from core import cohere_asr
            model = cohere_asr.configured_model()
            if not model or not cohere_asr.is_gguf_model(model):
                messagebox.showwarning(
                    "语音识别",
                    "整片识别需要 Cohere 的 *.gguf 模型。\n"
                    "请先在 设置 → 设置… → 语音识别 → 本地模型设置… 中选择模型。",
                    parent=self.root,
                )
                return
            path, error = cohere_asr.resolve_model()
            if path is None:
                messagebox.showwarning("语音识别", error or "本地模型不可用。", parent=self.root)
                return
        except Exception as exc:
            messagebox.showerror("语音识别", f"本地引擎不可用：\n{exc}", parent=self.root)
            return
        try:
            from core import asr as asr_config
            language = str(asr_config._config().get("language", "") or "")
        except Exception:
            language = ""
        try:
            backend = cohere_asr.backend_preference()
        except Exception:
            backend = "cpu"
        gpu_mode = str(backend).lower() != "cpu"
        duration = float(getattr(self.timeline, "duration", 0.0) or 0.0)
        from ui.editor.asr_progress_dialog import AsrProgressDialog
        dialog = AsrProgressDialog(
            self.root, duration=duration, language=language,
            gpu_mode=gpu_mode, warning="", close_player=True,
        )
        self._asr_dialog = dialog
        stop_event = threading.Event()
        opened_at = time.monotonic()

        def progress(done, total, phase):
            try:
                self.root.after(
                    0,
                    lambda d=done, t=total, p=phase: dialog.update_progress(d, t, p),
                )
            except tk.TclError:
                pass

        def work():
            try:
                from core import cohere_srt
                result = cohere_srt.transcribe_to_cues(
                    str(self.video_path), language=language,
                    progress=progress, should_stop=stop_event.is_set,
                    backend=backend,
                )
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}
            try:
                self.root.after(0, lambda: self._finish_video_asr(result))
            except tk.TclError:
                pass

        def start_work():
            if getattr(self, "_closing", False):
                return
            resume_pos = self._release_player_for_asr()
            self._asr_job = {
                "event": stop_event, "dialog": dialog,
                "resume_pos": resume_pos, "opened_at": opened_at,
            }
            threading.Thread(
                target=work, name="vsa-editor-v2-asr", daemon=True,
            ).start()

        dialog.set_cancel_callback(stop_event.set)
        dialog.set_start_callback(start_work)

    def _finish_video_asr(self, result):
        job = self._asr_job
        self._asr_job = None
        dialog = (job or {}).get("dialog") or self._asr_dialog
        if getattr(self, "_closing", False):
            try:
                if dialog is not None:
                    dialog.close()
            except Exception:
                pass
            return
        resume_pos = (job or {}).get("resume_pos")
        if resume_pos is not None:
            self._restore_player_after_asr(resume_pos)
        try:
            elapsed = time.monotonic() - float((job or {}).get("opened_at", time.monotonic()))
        except (TypeError, ValueError):
            elapsed = 0.0
        elapsed_text = f"用时 {elapsed:.1f} 秒"
        if not isinstance(result, dict):
            if dialog is not None:
                dialog.close()
            messagebox.showerror("语音识别", "识别没有返回结果。", parent=self.root)
            return
        if result.get("cancelled"):
            if dialog is not None:
                dialog.close()
            self._set_list_hint(f"语音识别已取消 · {elapsed_text}")
            return
        if not result.get("ok"):
            if dialog is not None:
                dialog.close()
            error = str(result.get("error") or "识别失败。")
            messagebox.showerror("语音识别", error, parent=self.root)
            self._set_list_hint("语音识别失败", error=True)
            return
        cues = result.get("cues") or []
        if not cues:
            if dialog is not None:
                dialog.close()
            messagebox.showwarning("语音识别", "没有识别到可用字幕。", parent=self.root)
            return
        try:
            count = self.document.replace_generated_entries(cues, label="语音识别")
        except Exception as exc:
            if dialog is not None:
                dialog.close()
            messagebox.showwarning("语音识别", str(exc), parent=self.root)
            return
        if not count:
            if dialog is not None:
                dialog.close()
            messagebox.showwarning("语音识别", "没有可导入的字幕条目。", parent=self.root)
            return
        self._after_structure_change(0, f"语音识别完成：{count} 条")
        if dialog is not None:
            backend = self._asr_backend_label(result.get("backend"))
            dialog.show_result(f"识别完成：{count} 条 · {backend}", elapsed_text)

    def open_pref_file(self):
        try:
            if not editor_prefs.PREFS_PATH.exists():
                self._save_prefs()
            os.startfile(str(editor_prefs.PREFS_PATH))
        except Exception as exc:
            messagebox.showerror("打开偏好文件失败", str(exc), parent=self.root)

    def open_pref_folder(self):
        try:
            folder = editor_prefs.PREFS_PATH.parent
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(str(folder))
        except Exception as exc:
            messagebox.showerror("打开偏好文件夹失败", str(exc), parent=self.root)

    def show_shortcuts(self):
        text = (
            "播放与定位\n"
            f"  {self.keymap.display('play_pause')}                播放 / 暂停\n"
            "  ← / →               后退 / 前进 2 秒\n"
            "  ↑ / ↓               上一句 / 下一句\n"
            f"  {self.keymap.display('loop')}               字幕行循环 开 / 关\n"
            "  Z / X / C            回 1.0× / 减速 / 加速\n"
            "  1–4                  速度预设\n"
            f"  {self.keymap.display('zoom_in')}               放大时间轴\n"
            f"  {self.keymap.display('zoom_out')}              缩小时间轴\n"
            f"  {self.keymap.display('zoom_all')}               显示全部\n"
            "  Ctrl+1 / Ctrl+2     字幕列表 / 查词助手\n"
            "  Ctrl+A / Ctrl+Shift+A / Ctrl+I  字幕表全选 / 取消选择 / 反选\n"
            "  F8 / F9              用识别结果覆盖 / 追加所选行原文\n\n"
            "编辑\n"
            "  双击单元格           编辑时间、原文或译文\n"
            "  单元格 Enter         确认\n"
            "  单元格 Esc           取消\n"
            "  单元格 Shift+Enter   确认（不拆分）\n"
            "  Ctrl+Z / Ctrl+Y      撤销 / 重做\n"
            "  F2                   编辑当前行原文\n"
            "  Ctrl+S               保存\n"
            "  Ctrl+Shift+S         另存为 SRT\n"
            "  Ctrl+F               查找 / 替换\n\n"
            "字幕结构（需先选中列表）\n"
            "  Insert               在播放头处新增\n"
            "  Delete               删除选中字幕\n"
            "  Shift+Enter          在播放头处拆分\n"
            "  Ctrl+Shift+Up / Down 与上一行 / 下一行合并\n"
            "  右键                  打开字幕操作菜单\n"
        )
        messagebox.showinfo("快捷键说明", text, parent=self.root)

    def show_about(self):
        try:
            mpv_version = self.player.mpv_version
        except Exception:
            mpv_version = "未知"
        try:
            from importlib.metadata import version as package_version
            python_mpv_version = package_version("python-mpv")
        except Exception:
            python_mpv_version = "未知"
        try:
            manager = self.document.autosave_manager
            auto_dir = str(manager.auto_dir)
            back_dir = str(manager.back_dir)
        except Exception:
            auto_dir = back_dir = "未知"
        text = (
            "Sest — Subtitle Editing & Shadowing Toolkit\n字幕编辑与影子跟读工具集\n\n"
            f"MPV：{mpv_version}\n"
            f"python-mpv：{python_mpv_version}\n\n"
            f"偏好文件：{editor_prefs.PREFS_PATH}\n"
            f"自动保存：{auto_dir}\n"
            f"自动备份：{back_dir}\n\n"
            "项目库 / 主程序入口：尚未接入"
        )
        messagebox.showinfo("关于", text, parent=self.root)

    def _build_left(self, parent):
        video_wrap = tk.Frame(parent, bg=VIDEO_BG, highlightthickness=1,
                              highlightbackground=BORDER)
        video_wrap.pack(fill=tk.BOTH, expand=True)
        self.video_frame = tk.Frame(video_wrap, bg="black")
        self.video_frame.pack(fill=tk.BOTH, expand=True)

        controls = tk.Frame(parent, bg=PANEL, height=38, highlightthickness=1,
                            highlightbackground=BORDER)
        controls.pack(fill=tk.X, pady=(5, 5))
        controls.pack_propagate(False)

        def control_button(text, command, width=4):
            button = tk.Button(
                controls, text=text, command=command, bg=BUTTON_BG, fg=BUTTON_FG,
                activebackground=BUTTON_ACTIVE, activeforeground="#ffffff",
                relief="flat", bd=0, highlightthickness=0, padx=6, pady=4,
                cursor="hand2", font=(FONT, 8),
            )
            button.configure(width=width)
            return button

        self.play_button = control_button("播放", self.toggle_play, width=4)
        self.play_button.pack(side=tk.LEFT, padx=(6, 2), pady=5)
        self.mute_button = control_button("静音", self.toggle_mute, width=7)
        self.mute_button.pack(side=tk.LEFT, padx=(2, 2), pady=5)
        self.volume_var = tk.DoubleVar(
            value=float(self.video_volume_pref()))
        self.volume_scale = ttk.Scale(
            controls, from_=50.0, to=200.0, orient=tk.HORIZONTAL, length=72,
            variable=self.volume_var, style="Horizontal.TScale",
            command=self._on_volume_scale,
        )
        self.volume_scale.pack(side=tk.LEFT, padx=(0, 2), pady=8)
        self.volume_label = tk.Label(
            controls, text="100%", bg=PANEL, fg=MUTED, font=(FONT, 8), width=4)
        self.volume_label.pack(side=tk.LEFT, padx=(0, 4))

        self._progress_dragging = False
        self._duration = 0.0
        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress_scale = ttk.Scale(
            controls, from_=0.0, to=1.0, orient=tk.HORIZONTAL,
            variable=self.progress_var,
            style="Horizontal.TScale", command=self._on_progress_move,
        )
        self.progress_scale.pack(side=tk.LEFT, fill=tk.X, expand=True,
                                 padx=(4, 8), pady=8)
        self.progress_scale.bind("<ButtonPress-1>", self._on_progress_press, add="+")
        self.progress_scale.bind("<ButtonRelease-1>", self._on_progress_release, add="+")

        self.time_var = tk.StringVar(value="--:--.-- / --:--.--")
        tk.Label(controls, textvariable=self.time_var, bg=PANEL, fg=ACCENT,
                 font=(FONT, 10, "bold")).pack(side=tk.RIGHT, padx=(0, 12))
        self.speed_button = control_button(
            f"{self._current_speed():.1f}×", self._cycle_speed, width=6)
        self.speed_button.pack(side=tk.RIGHT, padx=(0, 6), pady=5)
        self.loop_button = control_button(
            "循环关", self.toggle_loop, width=7)
        self.loop_button.pack(side=tk.RIGHT, padx=(0, 2), pady=5)
        self._update_volume_display()
        self._update_play_button()
        self._update_loop_button()

        # Waveform is built separately in the full-width bottom row.

    def _build_waveform(self, parent):
        wave_header = tk.Frame(parent, bg=BG)
        wave_header.pack(fill=tk.X, pady=(2, 3))
        tk.Label(wave_header, text="音频波形", bg=BG, fg=TEXT,
                 font=(FONT, 10, "bold")).pack(side=tk.LEFT)
        env = AudioEnvelope(self.video_path)
        env.start()
        self.envelope = env
        self.timeline = TimelineView(
            parent, ENTRIES,
            on_seek=self._timeline_seek,
            on_select=self._timeline_select,
            on_draft=lambda *args: None,
            height=self._timeline_height,
            on_select_range=lambda *args: None,
            on_mark=lambda *args: None,
            on_context=lambda *args: None,
            on_interval=lambda *args: None,
            on_interval_drag=lambda *args: None,
            on_interval_done=lambda *args: None,
            on_bookmark_click=lambda *args: None,
            on_bookmark_context=lambda *args: None,
            on_note_context=lambda *args: None,
            on_note_time_context=lambda *args: None,
        )
        self.timeline.pack(fill=tk.X, expand=False)
        self.timeline.set_envelope(env)
        self.timeline.select(self.selected_row)

    def _build_find_bar(self, parent):
        bar = tk.Frame(parent, bg=PANEL_2)
        self.find_bar = bar
        self.find_var = tk.StringVar()
        self.replace_var = tk.StringVar()
        self.find_case_var = tk.BooleanVar(value=False)
        bar.grid_columnconfigure(1, weight=1)

        def label(text, row):
            tk.Label(bar, text=text, bg=PANEL_2, fg=MUTED, font=(FONT, 8)).grid(
                row=row, column=0, sticky="w", padx=(6, 4), pady=3,
            )

        def entry(var, row):
            widget = tk.Entry(
                bar, textvariable=var, bg=INPUT_BG, fg=TEXT,
                insertbackground=TEXT, relief="solid", bd=1,
                highlightthickness=0, font=(FONT, 9),
            )
            widget.grid(row=row, column=1, sticky="ew", padx=4, pady=3)
            return widget

        def button(text, command, row, column):
            widget = tk.Button(
                bar, text=text, command=command, bd=0, relief="flat",
                bg=BUTTON_BG, fg=BUTTON_FG, activebackground=BUTTON_ACTIVE,
                activeforeground="#ffffff", font=(FONT, 8), padx=7, pady=3,
                cursor="hand2",
            )
            widget.grid(row=row, column=column, padx=(2, 4), pady=3)
            return widget

        label("查找", 0)
        self.find_entry = entry(self.find_var, 0)
        self.find_case_check = tk.Checkbutton(
            bar, text="区分大小写", variable=self.find_case_var,
            bg=PANEL_2, fg=MUTED, activebackground=PANEL_2,
            activeforeground=TEXT, selectcolor=INPUT_BG,
            highlightthickness=0, bd=0, font=(FONT, 8),
        )
        self.find_case_check.grid(row=0, column=2, padx=(2, 4), pady=3, sticky="w")
        button("下一个", self.find_next_match, 0, 3)
        button("关闭", self._hide_find_bar, 0, 4)

        label("替换", 1)
        self.replace_entry = entry(self.replace_var, 1)
        button("替换", self.replace_current_match, 1, 3)
        button("全部替换", self.replace_all_matches, 1, 4)

        self.find_entry.bind("<Return>", lambda _e: self.find_next_match())
        self.find_entry.bind("<Escape>", lambda _e: self._hide_find_bar())
        self.replace_entry.bind("<Return>", lambda _e: self.replace_current_match())
        self.replace_entry.bind("<Escape>", lambda _e: self._hide_find_bar())
        self.find_bar.pack_forget()

    def show_find_bar(self):
        if self._cell_edit is not None and not self._end_cell_edit(True):
            return
        try:
            if self.right_tabs.index("current") != 0:
                self.right_tabs.select(0)
        except Exception:
            pass
        if not self.find_bar_visible:
            self.find_bar.pack(before=self.list_wrap, fill=tk.X, padx=6, pady=(6, 4))
            self.find_bar_visible = True
        try:
            self.find_entry.focus_set()
            self.find_entry.select_range(0, tk.END)
        except Exception:
            pass

    def _hide_find_bar(self):
        try:
            self.find_bar.pack_forget()
        except Exception:
            pass
        self.find_bar_visible = False
        self._find_match = None
        self._find_query_key = None
        try:
            self.tree.focus_set()
        except Exception:
            pass

    def toggle_find_bar(self):
        if self.find_bar_visible:
            self._hide_find_bar()
        else:
            self.show_find_bar()

    def find_next_match(self):
        if self._cell_edit is not None and not self._end_cell_edit(True):
            return "break"
        query = self.find_var.get()
        if not query:
            self._set_list_hint("请输入要查找的文字", error=True)
            return "break"
        case_sensitive = bool(self.find_case_var.get())
        key = (query, case_sensitive)
        if (self._find_match is not None and self._find_query_key == key
                and self.selected_row == self._find_match[0]):
            row, field, _start, end = self._find_match
            match = self.document.find_next(query, row, field, end, case_sensitive)
        else:
            start_row = self.selected_row if self.selected_row >= 0 else 0
            match = self.document.find_next(query, start_row, "text", 0, case_sensitive)
        wrapped = False
        if match is None:
            match = self.document.find_next(query, 0, "text", 0, case_sensitive)
            wrapped = True
        if match is None:
            self._find_match = None
            self._find_query_key = key
            self._set_list_hint(f"未找到“{query}”", error=True)
            return "break"
        row, field, start, end = match
        self._find_match = match
        self._find_query_key = key
        try:
            if self.right_tabs.index("current") != 0:
                self.right_tabs.select(0)
        except Exception:
            pass
        self._select_row(row, seek=False, update_tree=True)
        found = str(ENTRIES[row].get(field, ""))[start:end]
        if len(found) > 40:
            found = found[:37] + "..."
        self._set_list_hint(
            f"找到 #{row + 1} {'原文' if field == 'text' else '译文'}：{found}"
            + ("（已回到开头）" if wrapped else "")
        )
        return "break"

    def replace_current_match(self):
        if self._cell_edit is not None and not self._end_cell_edit(True):
            return "break"
        query = self.find_var.get()
        if not query:
            self._set_list_hint("请输入要查找的文字", error=True)
            return "break"
        case_sensitive = bool(self.find_case_var.get())
        key = (query, case_sensitive)
        if (self._find_match is None or self._find_query_key != key
                or self.selected_row != self._find_match[0]):
            self.find_next_match()
        match = self._find_match
        if not match:
            return "break"
        row, field, start, end = match
        replacement = self.replace_var.get()
        try:
            entry = ENTRIES[row]
            expected = str(entry.get(field, ""))[start:end]
            changed = self.document.replace_span(
                row, field, start, end, replacement, expected=expected,
            )
        except Exception as exc:
            self._find_match = None
            self._set_list_hint(str(exc), error=True)
            return "break"
        self._find_match = (row, field, start, start + len(replacement))
        self._find_query_key = key
        if changed:
            self._after_cell_change(row)
            self._set_list_hint(
                f"已替换 #{row + 1} {'原文' if field == 'text' else '译文'}；Ctrl+Z 可撤销"
            )
        else:
            self._set_list_hint("替换内容与原文相同")
        return "break"

    def replace_all_matches(self):
        if self._cell_edit is not None and not self._end_cell_edit(True):
            return "break"
        query = self.find_var.get()
        if not query:
            self._set_list_hint("请输入要查找的文字", error=True)
            return "break"
        replacement = self.replace_var.get()
        case_sensitive = bool(self.find_case_var.get())
        if not messagebox.askyesno(
            "全部替换",
            f"将在所有原文和译文中替换“{query}”为“{replacement}”。\n\n是否继续？\n可用 Ctrl+Z 撤销。",
            parent=self.root,
        ):
            return "break"
        try:
            count = self.document.replace_all_text(query, replacement, case_sensitive)
        except Exception as exc:
            self._set_list_hint(str(exc), error=True)
            return "break"
        if count <= 0:
            self._set_list_hint(f"未找到“{query}”", error=True)
            return "break"
        self._find_match = None
        self._find_query_key = None
        self._after_structure_change(
            self.selected_row, f"已替换 {count} 处；Ctrl+Z 可撤销",
        )
        return "break"

    def _build_right(self, parent):
        self.right_tabs = ttk.Notebook(parent, style="Dark.TNotebook")
        self.right_tabs.pack(fill=tk.BOTH, expand=True)
        list_tab = tk.Frame(self.right_tabs, bg=PANEL)
        lookup_tab = tk.Frame(self.right_tabs, bg=PANEL)
        self.right_tabs.add(list_tab, text="字幕列表")
        self.right_tabs.add(lookup_tab, text="查词助手")
        self.right_tabs.enable_traversal()

        self.list_hint_var = tk.StringVar(value="")
        self._build_find_bar(list_tab)

        list_wrap = tk.Frame(list_tab, bg=PANEL)
        list_wrap.pack(fill=tk.BOTH, expand=True, padx=6, pady=(6, 6))
        self.list_wrap = list_wrap

        columns = ("start", "end", "text", "translation")
        self.tree = ttk.Treeview(list_wrap, columns=columns, show="headings",
                                 style="Dark.Treeview", selectmode="extended")
        self.tree.heading("start", text="开始")
        self.tree.heading("end", text="结束")
        self.tree.heading("text", text="原文")
        self.tree.heading("translation", text="译文")
        self.tree.column("start", width=116, minwidth=112, anchor="center", stretch=False)
        self.tree.column("end", width=116, minwidth=112, anchor="center", stretch=False)
        self.tree.column("text", width=160, minwidth=110, anchor="w", stretch=True)
        self.tree.column("translation", width=160, minwidth=110, anchor="w", stretch=True)
        vsb = ttk.Scrollbar(list_wrap, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.tree.tag_configure("even", background=ROW_EVEN)
        self.tree.tag_configure("odd", background=ROW_ODD)
        self.tree.tag_configure("playing", background=ROW_PLAYING)
        for i, entry in enumerate(ENTRIES):
            self.tree.insert("", tk.END, iid=str(i), values=self._row_values(i, entry),
                             tags=("even" if i % 2 == 0 else "odd",))
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Double-1>", self._on_tree_double_click, add="+")
        self.tree.bind("<Button-3>", self._show_subtitle_menu, add="+")
        self.list_menu = tk.Menu(
            self.root, tearoff=0, bg=PANEL_2, fg=TEXT,
            activebackground=TREE_SELECT, activeforeground="#ffffff",
        )
        self.list_menu.add_command(
            label="在播放头处新增字幕", accelerator="Insert",
            command=self.add_subtitle,
        )
        self.list_menu.add_command(
            label="删除选中字幕", accelerator="Delete",
            command=self.delete_selected,
        )
        self.list_menu.add_command(
            label="语音识别（选中行）", command=self.transcribe_selected_rows,
        )
        self.list_menu.add_separator()
        self.list_menu.add_command(
            label="在播放头处拆分", accelerator="Shift+Enter",
            command=self.split_subtitle,
        )
        self.list_menu.add_command(
            label="与上一行合并", accelerator="Ctrl+Shift+Up",
            command=self.merge_up,
        )
        self.list_menu.add_command(
            label="与下一行合并", accelerator="Ctrl+Shift+Down",
            command=self.merge_down,
        )

        # The real lookup assistant is a WebView2 page hosted in this frame.
        # It brings its own 词典 / AI tab bar, so no extra Tk inner tabs.
        lookup_tab.configure(bg="#ffffff")
        self.lookup_web_frame = tk.Frame(lookup_tab, bg="#ffffff")
        self.lookup_web_frame.pack(fill=tk.BOTH, expand=True)
        self.lookup_web_frame.bind("<Configure>", self._on_lookup_frame_configure, add="+")
        self.lookup_loading = tk.Label(
            lookup_tab, text="正在加载查词助手…", bg="#ffffff", fg="#555555",
            font=(FONT, 10),
        )
        self.lookup_loading.place(relx=0.5, rely=0.5, anchor="center")

        try:
            saved = str(self._prefs.get("right_tab", "list") or "list").strip().lower()
        except Exception:
            saved = "list"
        if saved == "lookup":
            self.right_tabs.select(lookup_tab)
        else:
            self.right_tabs.select(list_tab)

    def _build_player(self):
        self.player = mpv.MPV(
            wid=str(self.video_frame.winfo_id()),
            osc=False,
            osd_level=1,
            input_default_bindings=False,
            input_vo_keyboard=True,
            idle=True,
            keep_open=True,
            pause=True,
            sub_auto="no",
            terminal=False,
            loglevel="error",
        )
        self._install_ocr_script()
        self._install_mpv_shortcuts()
        self.loop_on = False
        self._loop_line = -1
        self._loop_waiting = False
        self._playback_speed = 1.0
        try:
            self.player.volume_max = 200.0
            self.player.volume = float(self.video_volume_pref())
            self.player.speed = 1.0
            self.player.mute = False
        except Exception:
            pass
        self.player.play(self.video_path)
        self._update_volume_display()
        self._update_mute_button()
        self._update_play_button()
        self._update_loop_button()
        self._update_speed_button()

    def _ocr_script_path(self):
        override = str(
            os.environ.get("SEST_EDITOR_OCR_SCRIPT")
            or os.environ.get("SUBTITLELEARN_EDITOR_OCR_SCRIPT") or "").strip()
        candidates = []
        if override:
            candidates.append(Path(override).expanduser())
        candidates.append(Path(__file__).resolve().parent / "assets" / "hardsub-ocr-region.lua")
        candidates.append(
            APP_DIR / "mpv" / "portable_config" / "scripts"
            / "hardsub-ocr-region.lua"
        )
        for candidate in candidates:
            try:
                if candidate.is_file():
                    return candidate
            except OSError:
                pass
        return None

    def _install_ocr_script(self):
        if self.player is None:
            return
        try:
            self.player.register_message_handler(
                "vsa-ocr-region", self._on_mpv_ocr_region)
            self.player.register_message_handler(
                "vsa-ocr-region-cancel", self._on_mpv_ocr_region_cancel)
        except Exception:
            pass
        script = self._ocr_script_path()
        if script is not None:
            try:
                self.player.command("load-script", str(script))
            except Exception:
                pass

    @staticmethod
    def _decode_mpv_arg(value):
        if isinstance(value, (bytes, bytearray)):
            return bytes(value).decode("utf-8", "replace")
        return str(value)

    def _on_mpv_ocr_region(self, *args):
        values = [self._decode_mpv_arg(arg) for arg in args]
        try:
            self.root.after(0, lambda values=values: self._store_hardsub_ocr_region(values))
        except tk.TclError:
            pass

    def _on_mpv_ocr_region_cancel(self, *args):
        try:
            self.root.after(0, self._on_hardsub_ocr_region_cancelled)
        except tk.TclError:
            pass

    @staticmethod
    def _matching_subtitle(video_path):
        base = Path(video_path).with_suffix("")
        for ext in (".srt", ".ass", ".ssa"):
            candidate = base.with_suffix(ext)
            if candidate.is_file():
                return str(candidate)
        return ""

    def open_video(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="打开视频",
            filetypes=[
                ("视频文件", "*.mp4 *.mkv *.avi *.mov *.webm *.ts *.m4v"),
                ("所有文件", "*.*"),
            ],
        )
        if not path:
            return
        subtitle = self._matching_subtitle(path)
        if not subtitle:
            subtitle = filedialog.askopenfilename(
                parent=self.root, title="选择字幕文件（可取消）",
                filetypes=[
                    ("字幕文件", "*.srt *.ass *.ssa"),
                    ("所有文件", "*.*"),
                ],
            )
            if not subtitle:
                if not messagebox.askyesno(
                    "只打开视频", "没有选择字幕文件，是否只打开视频？",
                    parent=self.root,
                ):
                    return
        if not self._confirm_unsaved("打开视频"):
            return
        try:
            self._load_media(path, subtitle)
        except Exception as exc:
            messagebox.showerror("打开失败", str(exc), parent=self.root)

    def open_subtitle(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="打开字幕",
            filetypes=[
                ("字幕文件", "*.srt *.ass *.ssa"),
                ("所有文件", "*.*"),
            ],
        )
        if not path:
            return
        if not self.video_path or not Path(self.video_path).is_file():
            messagebox.showwarning("提示", "请先打开视频。", parent=self.root)
            return
        if not self._confirm_unsaved("打开字幕"):
            return
        try:
            self._load_media(self.video_path, path)
        except Exception as exc:
            messagebox.showerror("打开失败", str(exc), parent=self.root)

    def _load_media(self, video_path, subtitle_path):
        video_path = str(Path(video_path).expanduser().resolve())
        if not Path(video_path).is_file():
            raise FileNotFoundError(f"视频不存在：{video_path}")
        subtitle_path = str(Path(subtitle_path).expanduser().resolve()) if subtitle_path else ""
        if subtitle_path:
            if not Path(subtitle_path).is_file():
                raise FileNotFoundError(f"字幕不存在：{subtitle_path}")
            self.document.load(subtitle_path)
        else:
            self.document.clear()
        self.video_path = video_path
        self.subtitle_path = self.document.path if subtitle_path else ""
        self.selected_row = 0 if ENTRIES else -1
        self.playing_row = -1
        self._last_playing_row = -1
        self._player_ready = False
        self._sub_added_for = ""
        self._duration = 0.0
        self._progress_dragging = False
        self.progress_var.set(0.0)
        self.progress_scale.configure(to=1.0)
        self.time_var.set("--:--.-- / --:--.--")
        self._base_title = f"Sest — {Path(video_path).name}"

        self._refill_subtitle_tree()
        self._restart_waveform()
        self._reload_player()
        if ENTRIES:
            self._set_tree_selection(0)
            self.timeline.select(0)
            self._update_lookup(0)
        else:
            self.timeline.select(-1)
            self._update_lookup(-1)
        self._update_document_state()
        self._add_recent(video_path, subtitle_path)
        self._schedule_autosave_prompt()

    @staticmethod
    def _row_values(row, entry):
        return (
            fmt_full_time(entry.get("start", 0.0)),
            fmt_full_time(entry.get("end", 0.0)),
            str(entry.get("text", "")),
            str(entry.get("translation", "")).replace("\n", " "),
        )

    def _refill_subtitle_tree(self):
        try:
            children = self.tree.get_children()
            if children:
                self.tree.delete(*children)
        except Exception:
            pass
        for i, entry in enumerate(ENTRIES):
            iid = str(i)
            self.tree.insert("", tk.END, iid=iid, values=self._row_values(i, entry),
                             tags=("even" if i % 2 == 0 else "odd",))
            if i == self._last_playing_row:
                self.tree.item(iid, tags=("even" if i % 2 == 0 else "odd", "playing"))
        self._update_document_state()

    # ---------- document state / editing commands ----------
    def _set_list_hint(self, text, error=False):
        try:
            text = str(text)
            if len(text) > 52:
                text = text[:49] + "..."
            self.list_hint_var.set(text)
            self.status_var.set(text)
            self.status_label.configure(fg=DANGER if error else MUTED)
            if self._status_clear_job is not None:
                try:
                    self.root.after_cancel(self._status_clear_job)
                except Exception:
                    pass
            self._status_clear_job = self.root.after(4500, self._clear_status)
        except Exception:
            pass

    def _clear_status(self):
        self._status_clear_job = None
        try:
            self.status_var.set("")
        except Exception:
            pass

    def _on_document_event(self, event, **payload):
        self._update_document_state()
        if event == "loaded":
            self._stats_lang_key = None
        if event in ("loaded", "structure", "undo", "redo"):
            self._find_match = None
            self._find_query_key = None
        if event in ("changed", "structure", "undo", "redo"):
            self._schedule_autosave()

    def _update_document_state(self):
        base = getattr(self, "_base_title", "Sest — Subtitle Editing & Shadowing Toolkit")
        star = " *" if getattr(self.document, "dirty", False) else ""
        try:
            self.root.title(base + star)
        except Exception:
            pass

    def _schedule_autosave_prompt(self):
        if "--shot" in sys.argv:
            return
        if getattr(self, "_closing", False):
            return
        if self._autosave_prompt_job is not None:
            try:
                self.root.after_cancel(self._autosave_prompt_job)
            except Exception:
                pass
        try:
            self._autosave_prompt_job = self.root.after(250, self._maybe_offer_autosave)
        except Exception:
            self._autosave_prompt_job = None

    def _maybe_offer_autosave(self):
        self._autosave_prompt_job = None
        if getattr(self, "_closing", False):
            return
        source = self.document.path
        if (not source or source in self._autosave_prompt_seen
                or self.document.dirty or self._cell_edit is not None):
            return
        data = self.document.latest_autosave()
        if not data:
            return
        try:
            saved_at = float(data.get("saved_at", 0))
            source_mtime = os.path.getmtime(source) if Path(source).exists() else 0
        except Exception:
            return
        if saved_at <= source_mtime + 1:
            return
        entries = data.get("entries")
        if not isinstance(entries, list) or not entries:
            return
        self._autosave_prompt_seen.add(source)
        if not messagebox.askyesno(
            "恢复自动保存",
            "检测到该字幕有比源文件更新的自动保存：\n\n"
            f"自动保存时间：{data.get('saved_text', '')}\n"
            f"条数：{len(entries)}\n\n是否恢复？",
            parent=self.root,
        ):
            return
        self._apply_restored_autosave(data)

    def _apply_restored_autosave(self, data):
        try:
            count = self.document.restore_autosave(data)
        except Exception as exc:
            messagebox.showerror("恢复自动保存失败", str(exc), parent=self.root)
            return False
        self.selected_row = 0 if ENTRIES else -1
        self._after_structure_change(
            self.selected_row,
            f"已恢复自动保存（{count} 条），Ctrl+S 保存；Ctrl+Z 可撤销",
        )
        self._schedule_autosave()
        return True

    def restore_latest_autosave(self):
        if not self.document.editable:
            self._set_list_hint("ASS 字幕当前只读，无法恢复自动保存", error=True)
            return
        if not self.document.path:
            self._set_list_hint("当前没有关联的字幕文件", error=True)
            return
        data = self.document.latest_autosave()
        if not data:
            self._set_list_hint("当前字幕没有自动保存快照", error=True)
            return
        entries = data.get("entries")
        if not isinstance(entries, list) or not entries:
            self._set_list_hint("自动保存中没有可恢复的字幕数据", error=True)
            return
        if self.document.dirty:
            if not messagebox.askyesno(
                "恢复自动保存",
                "当前字幕有未保存修改。\n恢复自动保存会替换内存中的当前内容，是否继续？",
                parent=self.root,
            ):
                return
        if not messagebox.askyesno(
            "恢复自动保存",
            f"自动保存时间：{data.get('saved_text', '')}\n"
            f"条数：{len(entries)}\n\n是否恢复？",
            parent=self.root,
        ):
            return
        self._autosave_prompt_seen.add(self.document.path)
        self._apply_restored_autosave(data)

    def _schedule_autosave(self):
        if self._autosave_after is not None or getattr(self, "_closing", False):
            return
        try:
            self._autosave_after = self.root.after(5000, self._autosave_tick)
        except Exception:
            self._autosave_after = None

    def _autosave_tick(self):
        self._autosave_after = None
        if getattr(self, "_closing", False):
            return
        try:
            if self.document.dirty and ENTRIES:
                self.document.autosave()
                self._set_list_hint("已自动保存 " + time.strftime("%H:%M:%S"))
        except Exception:
            self._set_list_hint("自动保存失败", error=True)
        try:
            self._autosave_after = self.root.after(60000, self._autosave_tick)
        except Exception:
            self._autosave_after = None

    def _confirm_unsaved(self, action="继续"):
        if not self.document.dirty:
            return True
        answer = messagebox.askyesnocancel(
            "未保存",
            f"当前字幕有未保存修改，是否先保存再{action}？",
            parent=self.root,
        )
        if answer is None:
            return False
        if answer:
            return self.save_document()
        return True

    def save_document(self, save_as=False):
        if self._cell_edit is not None and not self._end_cell_edit(True):
            return False
        if not self.document.editable:
            messagebox.showinfo(
                "只读字幕",
                "ASS 字幕当前只读，暂不支持写回。",
                parent=self.root,
            )
            return False
        target = self.document.path
        if save_as or not target:
            if save_as and target:
                initial = Path(target).name
                initialdir = str(Path(target).parent)
            else:
                initial = (Path(self.video_path).stem if self.video_path else "subtitle") + ".srt"
                initialdir = str(Path(self.video_path).parent) if self.video_path else None
            target = filedialog.asksaveasfilename(
                parent=self.root, title="另存为 SRT" if save_as else "保存字幕",
                defaultextension=".srt", initialfile=initial, initialdir=initialdir,
                filetypes=[("SRT 字幕", "*.srt")],
            )
            if not target:
                return False
        try:
            backup = self.document.save(target)
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self.root)
            return False
        self.subtitle_path = self.document.path
        self._update_document_state()
        msg = f"已保存 {Path(self.document.path).name}"
        if backup:
            msg += "（已备份）"
        self._set_list_hint(msg)
        return True

    # ---------- ASS and other-format export ----------
    def _ruby_language(self):
        value = str(self._prefs.get("ruby_language", "auto") or "auto").lower()
        return value if value in ("auto", "ja", "zh", "en") else "auto"

    def _ruby_fonts_ready(self):
        try:
            from core import jp_ruby
            if self._prefs.get("ruby_font_fallback", False):
                jp_ruby.set_font_fallback(True)
            ok, detail = jp_ruby.validate_fonts()
        except Exception as exc:
            messagebox.showerror("注音字体", str(exc), parent=self.root)
            return False
        if not ok:
            messagebox.showwarning(
                "缺少注音字体",
                f"{detail}\n\n生成 ASS/HTML/DOCX 注音需要对应字体。",
                parent=self.root,
            )
            return False
        return True

    def export_subtitle_formats(self):
        if not ENTRIES:
            messagebox.showwarning("其它格式导出", "当前字幕表为空。", parent=self.root)
            return
        if self._export_dialog is not None:
            try:
                if self._export_dialog.win.winfo_exists():
                    self._export_dialog.win.deiconify()
                    self._export_dialog.win.lift()
                    return
            except tk.TclError:
                pass
        from ui.editor.export_dialog import ExportDialog
        self._export_dialog = ExportDialog(
            self.root,
            [dict(entry) for entry in ENTRIES],
            self.document.path or self.video_path or "",
            language=self._ruby_language(),
            preferred_ass="",
            source_provider=lambda: "",
            font_check=self._ruby_fonts_ready,
        )

    def save_as_ass(self):
        if not ENTRIES:
            messagebox.showwarning("另存为 ASS", "当前字幕表为空。", parent=self.root)
            return
        src = str(self.document.path or "")
        if src.lower().endswith(".ass") and Path(src).is_file():
            base = Path(src).stem
            path = filedialog.asksaveasfilename(
                parent=self.root, title="另存为 ASS", defaultextension=".ass",
                initialfile=base + "_副本.ass",
                filetypes=[("ASS 字幕", "*.ass"), ("所有文件", "*.*")],
            )
            if not path:
                return
            try:
                shutil.copyfile(src, path)
            except Exception as exc:
                messagebox.showerror("另存为 ASS", f"保存失败：{exc}", parent=self.root)
                return
            self._set_list_hint(f"ASS 已另存：{Path(path).name}")
            return
        if self._ruby_export_job is not None:
            messagebox.showinfo(
                "另存为 ASS", "正在生成另一个 ASS，请稍候。", parent=self.root)
            return
        if not self._ruby_fonts_ready():
            return
        stem = Path(src).stem if src else (
            Path(self.video_path).stem if self.video_path else "subtitle")
        path = filedialog.asksaveasfilename(
            parent=self.root, title="另存为 ASS", defaultextension=".ass",
            initialfile=stem + ".ass",
            initialdir=str(Path(src).parent) if src else (
                str(Path(self.video_path).parent) if self.video_path else None),
            filetypes=[("ASS 字幕", "*.ass"), ("所有文件", "*.*")],
        )
        if not path:
            return
        target = Path(path).expanduser()
        if target.suffix.lower() != ".ass":
            target = target.with_suffix(".ass")
        self._start_ass_export(target)

    def _start_ass_export(self, target):
        entries = [dict(entry) for entry in ENTRIES]
        language = self._ruby_language()
        fallback = bool(self._prefs.get("ruby_font_fallback", False))
        pending = queue.Queue()
        self._ruby_export_job = {
            "target": str(target),
            "queue": pending,
            "started": time.time(),
        }

        def worker():
            try:
                from core import jp_ruby
                if fallback:
                    jp_ruby.set_font_fallback(True)
                result = jp_ruby.generate(entries, [], language=language)
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}
            pending.put(result)

        threading.Thread(target=worker, daemon=True).start()
        self._set_list_hint(f"正在生成 ASS：{target.name} …")
        self.root.after(200, self._poll_ass_export)

    def _poll_ass_export(self):
        job = self._ruby_export_job
        if job is None:
            return
        try:
            result = job["queue"].get_nowait()
        except queue.Empty:
            try:
                self.root.after(200, self._poll_ass_export)
            except tk.TclError:
                pass
            return
        self._ruby_export_job = None
        target = Path(job["target"])
        if not result.get("ok"):
            messagebox.showerror(
                "另存为 ASS", str(result.get("error") or "生成失败"),
                parent=self.root,
            )
            self._set_list_hint("ASS 生成失败", error=True)
            return
        source = Path(str(result.get("path") or ""))
        try:
            temp = target.with_name(target.name + ".tmp")
            shutil.copyfile(source, temp)
            os.replace(temp, target)
        except Exception as exc:
            messagebox.showerror("另存为 ASS", f"保存失败：{exc}", parent=self.root)
            self._set_list_hint("ASS 保存失败", error=True)
            return
        self._set_list_hint(f"ASS 已保存：{target.name}")
        messagebox.showinfo(
            "另存为 ASS", f"已保存：\n{target}", parent=self.root)

    # ---------- structure operations ----------
    def _current_playhead(self):
        try:
            position = self.player.time_pos
            if position is not None:
                return max(0.0, float(position))
        except Exception:
            pass
        try:
            if self.timeline.playhead is not None:
                return max(0.0, float(self.timeline.playhead))
        except Exception:
            pass
        return None

    def _show_subtitle_menu(self, event):
        if self._cell_edit is not None and not self._end_cell_edit(True):
            return "break"
        row = self.tree.identify_row(event.y)
        if not row:
            return "break"
        try:
            self.tree.selection_set(row)
            self.tree.focus(row)
        except Exception:
            return "break"
        self._select_row(int(row), seek=False)
        try:
            self.list_menu.tk_popup(event.x_root, event.y_root)
        except Exception:
            pass
        return "break"

    def add_subtitle(self):
        if self._keyboard_editing():
            return "break"
        if not self.document.editable:
            self._set_list_hint("ASS 字幕当前只读", error=True)
            return "break"
        playhead = self._current_playhead()
        if playhead is None:
            if ENTRIES and 0 <= self.selected_row < len(ENTRIES):
                playhead = float(ENTRIES[self.selected_row]["start"])
            else:
                playhead = 0.0
        start = round(max(0.0, float(playhead)), 3)
        for entry in ENTRIES:
            if float(entry["start"]) <= start < float(entry["end"]):
                self._set_list_hint("当前位置已有字幕，请把播放头移到空隙再新增", error=True)
                return "break"
        video_duration = 0.0
        try:
            if self._player_ready and self.player.duration:
                video_duration = max(0.0, float(self.player.duration))
        except Exception:
            pass
        if video_duration and start >= video_duration - 1e-9:
            self._set_list_hint("播放头已在视频结尾，无法新增字幕", error=True)
            return "break"
        end = start + 2.0
        if video_duration:
            end = min(end, video_duration)
        for entry in ENTRIES:
            if start < float(entry["start"]) < end:
                end = float(entry["start"])
                break
        if end - start < MIN_ENTRY_DURATION:
            self._set_list_hint("播放头附近的空隙不足 0.2 秒，无法新增字幕", error=True)
            return "break"
        try:
            self.player.pause = True
        except Exception:
            pass
        try:
            row = self.document.add_entry(start, end)
        except Exception as exc:
            self._set_list_hint(str(exc), error=True)
            return "break"
        self._after_structure_change(
            row,
            f"已新增 {fmt_full_time(start)} → {fmt_full_time(end)}；Ctrl+S 保存，Ctrl+Z 可撤销",
        )
        self.root.after(100, lambda: self._edit_new_row(row))
        return "break"

    def _edit_new_row(self, row):
        if self.selected_row != row or self._cell_edit is not None:
            return
        if self.document.editable and 0 <= row < len(ENTRIES):
            self._begin_cell_edit(row, "text")

    def delete_selected(self):
        if self._keyboard_editing():
            return "break"
        if not self.document.editable:
            self._set_list_hint("ASS 字幕当前只读", error=True)
            return "break"
        if not ENTRIES or not (0 <= self.selected_row < len(ENTRIES)):
            self._set_list_hint("请先选择要删除的字幕", error=True)
            return "break"
        row = self.selected_row
        if not messagebox.askyesno(
            "确认删除",
            f"确定删除第 {row + 1} 条字幕吗？\n\n删除后可用 Ctrl+Z 撤销。",
            parent=self.root,
        ):
            return "break"
        try:
            next_row = self.document.delete_entry(row)
        except Exception as exc:
            self._set_list_hint(str(exc), error=True)
            return "break"
        self._after_structure_change(next_row, "已删除字幕；Ctrl+Z 可撤销")
        return "break"

    def split_subtitle(self):
        if self._keyboard_editing():
            return "break"
        if not self.document.editable:
            self._set_list_hint("ASS 字幕当前只读", error=True)
            return "break"
        playhead = self._current_playhead()
        if playhead is None:
            self._set_list_hint("播放器尚未就绪，无法拆分", error=True)
            return "break"
        row = self._row_at(playhead)
        if row < 0:
            self._set_list_hint("播放头不在任何字幕内", error=True)
            return "break"
        try:
            new_row = self.document.split_entry(row, playhead)
        except Exception as exc:
            self._set_list_hint(str(exc), error=True)
            return "break"
        self._after_structure_change(
            new_row,
            f"已在 {fmt_full_time(playhead)} 处拆分为两条；Ctrl+Z 可撤销",
        )
        return "break"

    def merge_up(self):
        return self._merge_current(-1)

    def merge_down(self):
        return self._merge_current(1)

    def _merge_current(self, step):
        if self._keyboard_editing():
            return "break"
        if not self.document.editable:
            self._set_list_hint("ASS 字幕当前只读", error=True)
            return "break"
        if not ENTRIES or not (0 <= self.selected_row < len(ENTRIES)):
            self._set_list_hint("请先选择要合并的字幕", error=True)
            return "break"
        try:
            new_row = self.document.merge_adjacent(self.selected_row, step)
        except Exception as exc:
            self._set_list_hint(str(exc), error=True)
            return "break"
        self._after_structure_change(new_row, "已合并；Ctrl+Z 可撤销")
        return "break"

    def _after_structure_change(self, selected_row, hint):
        self._last_playing_row = -1
        self.playing_row = -1
        self._refill_subtitle_tree()
        if ENTRIES:
            row = max(0, min(len(ENTRIES) - 1, int(selected_row)))
            self.selected_row = row
            self._set_tree_selection(row)
            self.timeline.select(row)
            self._update_lookup(row)
        else:
            row = -1
            self.selected_row = -1
            self._set_tree_selection(-1)
            self.timeline.select(-1)
            self._update_lookup(-1)
        self.timeline.data_changed()
        self.timeline.request_redraw()
        self._reload_edited_subtitle()
        self._update_document_state()
        self._set_list_hint(hint)

    def undo_document(self):
        if self._cell_edit is not None:
            self._end_cell_edit(False)
        label = self.document.undo()
        if label:
            self._after_history_change("撤销", label)
        return "break"

    def redo_document(self):
        if self._cell_edit is not None:
            self._end_cell_edit(False)
        label = self.document.redo()
        if label:
            self._after_history_change("重做", label)
        return "break"

    def _after_history_change(self, action, label):
        self._last_playing_row = -1
        self.playing_row = -1
        row = self.selected_row if ENTRIES else -1
        if ENTRIES:
            row = max(0, min(len(ENTRIES) - 1, row))
        self.selected_row = row
        self._refill_subtitle_tree()
        if row >= 0:
            self._set_tree_selection(row)
            self.timeline.select(row)
            self._update_lookup(row)
        else:
            self._set_tree_selection(-1)
            self.timeline.select(-1)
            self._update_lookup(-1)
        self.timeline.data_changed()
        self.timeline.request_redraw()
        self._reload_edited_subtitle()
        self._update_document_state()
        self._set_list_hint(f"{action}：{label}")

    def _on_tree_double_click(self, event):
        if not self.document.editable:
            self._set_list_hint("ASS 字幕当前只读", error=True)
            return "break"
        row = self.tree.identify_row(event.y)
        col = self.tree.identify_column(event.x)
        if not row or not col:
            return
        try:
            index = int(col[1:]) - 1
        except ValueError:
            return
        columns = ("start", "end", "text", "translation")
        if index < 0 or index >= len(columns):
            return
        if self._cell_edit is not None and not self._end_cell_edit(True):
            return "break"
        self._begin_cell_edit(int(row), columns[index])
        return "break"

    def _begin_cell_edit(self, row, column):
        if not self.document.editable or row < 0 or row >= len(ENTRIES):
            return
        if self._cell_edit is not None and not self._end_cell_edit(True):
            return
        self.tree.see(str(row))
        self.root.update_idletasks()
        bbox = self.tree.bbox(str(row), column)
        if not bbox:
            return
        x, y, width, height = bbox
        entry = ENTRIES[row]
        if column == "start":
            initial = fmt_full_time(entry["start"])
        elif column == "end":
            initial = fmt_full_time(entry["end"])
        elif column == "text":
            initial = str(entry.get("text", ""))
        else:
            initial = str(entry.get("translation", "")).replace("\n", " ")
        editor = tk.Entry(
            self.tree, bg=INPUT_BG, fg=TEXT, insertbackground=TEXT,
            relief="solid", bd=1, highlightthickness=0, font=(FONT, 9),
        )
        editor.insert(0, initial)
        editor.select_range(0, tk.END)
        editor.place(x=x, y=y, width=width, height=height)
        self._cell_edit = (editor, row, column)
        editor.focus_set()
        editor.bind("<Return>", lambda _e: (self._end_cell_edit(True), "break")[1])
        editor.bind("<KP_Enter>", lambda _e: (self._end_cell_edit(True), "break")[1])
        # Old editor behavior: Shift+Enter commits while inline editing and
        # must not reach the split shortcut.
        editor.bind("<Shift-Return>", lambda _e: (self._end_cell_edit(True), "break")[1])
        editor.bind("<Shift-KP_Enter>", lambda _e: (self._end_cell_edit(True), "break")[1])
        editor.bind("<Escape>", lambda _e: (self._end_cell_edit(False), "break")[1])
        editor.bind("<FocusOut>", lambda _e: self._end_cell_edit(True))
        editor.bind("<Control-z>", lambda _e: (self._end_cell_edit(False),
                                                self.undo_document(), "break")[2])
        editor.bind("<Control-y>", lambda _e: (self._end_cell_edit(False),
                                                self.redo_document(), "break")[2])
        self._set_list_hint("Enter 确认，Esc 取消")

    def _end_cell_edit(self, commit=True):
        if self._cell_edit is None:
            return True
        editor, row, column = self._cell_edit
        try:
            value = editor.get()
        except tk.TclError:
            self._cell_edit = None
            return True
        changed = False
        if commit:
            try:
                if column in ("start", "end"):
                    changed = self.document.set_time(row, column, value)
                else:
                    changed = self.document.set_text(row, column, value)
            except Exception as exc:
                self._set_list_hint(str(exc), error=True)
                try:
                    self.root.bell()
                    editor.focus_set()
                except Exception:
                    pass
                return False
        self._cell_edit = None
        try:
            editor.unbind("<FocusOut>")
        except Exception:
            pass
        try:
            editor.destroy()
        except Exception:
            pass
        if commit:
            if changed:
                self._after_cell_change(row)
            else:
                self._set_list_hint("双击单元格编辑")
            try:
                self.tree.focus_set()
            except Exception:
                pass
        return True

    def _refresh_row(self, row):
        if row < 0 or row >= len(ENTRIES):
            return
        tags = ["even" if row % 2 == 0 else "odd"]
        if row == self._last_playing_row:
            tags.append("playing")
        self.tree.item(
            str(row), values=self._row_values(row, ENTRIES[row]), tags=tuple(tags),
        )

    def _after_cell_change(self, row):
        self._refresh_row(row)
        self.timeline.data_changed()
        self.timeline.request_redraw()
        if row == self.selected_row:
            self._update_lookup(row)
        self._reload_edited_subtitle()
        self._update_document_state()
        self._set_list_hint("已修改，Ctrl+S 保存")

    def _restart_waveform(self):
        try:
            if self.envelope is not None:
                self.envelope.stop()
        except Exception:
            pass
        self.timeline.clear_draft()
        self.timeline.data_changed()
        env = AudioEnvelope(self.video_path)
        env.start()
        self.envelope = env
        self._env_fit = False
        self._env_buckets = -1
        self.timeline.set_envelope(env)
        self.timeline.request_redraw()

    def _reload_player(self):
        try:
            if self.player is not None:
                self.player.terminate()
        except Exception:
            pass
        self.player = None
        self._sub_added_for = ""
        self._player_ready = False
        self._cleanup_mpv_subtitle()
        self._build_player()

    def _cleanup_mpv_subtitle(self):
        if self._mpv_sub_dir:
            try:
                shutil.rmtree(self._mpv_sub_dir)
            except Exception:
                pass
        self._mpv_sub_dir = None
        self._mpv_sub_path = ""

    def _mpv_subtitle_path_for_display(self):
        """Return the subtitle file mpv should display.

        Editable SRT documents are rendered from an in-memory snapshot written
        to a temp file, so edits are visible before saving. ASS is read-only
        and keeps using the original source file.
        """
        if self.document.format == "srt" and self.document.editable:
            if not ENTRIES:
                return ""
            if not self._mpv_sub_dir:
                self._mpv_sub_dir = tempfile.mkdtemp(prefix="vsa_editor_v2_sub_")
            path = Path(self._mpv_sub_dir) / "current.srt"
            srt_io.write_srt(
                str(path), self.document.entries_for_write(),
                "utf-8-sig", "\n", backup=False,
            )
            self._mpv_sub_path = str(path)
            return self._mpv_sub_path
        if self.subtitle_path and Path(self.subtitle_path).is_file():
            return self.subtitle_path
        return ""

    def _add_mpv_subtitle(self):
        path = self._mpv_subtitle_path_for_display()
        if not path or self._sub_added_for == path:
            return
        try:
            self.player.command("sub-add", path, "select")
            self._sub_added_for = path
        except Exception:
            pass

    def _reload_edited_subtitle(self):
        if not self._player_ready:
            return
        if self.document.format != "srt" or not self.document.editable:
            return
        path = self._mpv_subtitle_path_for_display()
        if not path:
            return
        try:
            if self._sub_added_for:
                self.player.command("sub-reload")
            else:
                self._add_mpv_subtitle()
        except Exception:
            pass

    # ---------- playback keymap ----------
    def _sanitize_keymap(self):
        for aid in self.KEYMAP_ACTIONS:
            if self.extra_reserved_hit(self.keymap.spec(aid)):
                self.keymap.reset(aid)

    def extra_reserved_hit(self, spec):
        return str(spec or "").strip().lower() in self.EXTRA_RESERVED_SPECS

    def check_key(self, aid, spec):
        """Check a shortcut against fixed editor keys and the current keymap."""
        err = validate_spec(spec)
        if err:
            return False, err
        if self.extra_reserved_hit(spec):
            return False, "这个键已经被固定功能占用"
        msg = self.keymap.conflict(aid, spec)
        if msg:
            return False, msg
        return True, ""

    @staticmethod
    def _mpv_target(action):
        if action in EditorWindowV2.KEYMAP_ACTIONS:
            return "vsa-keymap-" + action
        return "vsa-key-" + action

    def _mpv_shortcut_actions(self):
        return list(self.MPV_FIXED_ACTIONS) + list(self.KEYMAP_ACTIONS)

    def _install_mpv_shortcuts(self):
        self._mpv_bound_keys = []
        if self.player is None:
            return
        for action in self._mpv_shortcut_actions():
            target = self._mpv_target(action)
            try:
                self.player.register_message_handler(
                    target,
                    lambda *args, a=action: self._on_mpv_shortcut(a),
                )
            except Exception:
                pass
        self._bind_mpv_shortcuts()

    def _mpv_shortcut_bindings(self):
        bound = dict(self.MPV_FIXED_SHORTCUTS)
        for aid in self.KEYMAP_ACTIONS:
            try:
                if self.keymap.is_canvas_only(aid):
                    continue
                keys = self.keymap.mpv_keys(aid)
            except Exception:
                continue
            for key in keys:
                bound.setdefault(key, aid)
        return bound

    def _bind_mpv_shortcuts(self):
        if self.player is None:
            return
        for key in getattr(self, "_mpv_bound_keys", []):
            try:
                self.player.command("keybind", key, "ignore")
            except Exception:
                pass
        self._mpv_bound_keys = []
        for key, action in self._mpv_shortcut_bindings().items():
            try:
                self.player.command(
                    "keybind", key,
                    f"script-message {self._mpv_target(action)}",
                )
                self._mpv_bound_keys.append(key)
            except Exception:
                pass

    def _on_mpv_shortcut(self, action):
        try:
            self.root.after(0, lambda a=action: self._run_mpv_shortcut(a))
        except tk.TclError:
            pass

    def _run_mpv_shortcut(self, action):
        if getattr(self, "_closing", False):
            return
        if getattr(self, "_settings_dialog", None) is not None:
            return
        if action == "save":
            self.save_document()
        elif action == "save_as":
            self.save_document(save_as=True)
        elif action == "undo":
            self.undo_document()
        elif action == "redo":
            self.redo_document()
        elif action == "find":
            self.show_find_bar()
        elif action == "seek_back":
            self._seek_relative(-2)
        elif action == "seek_forward":
            self._seek_relative(2)
        elif action == "prev_line":
            self._step_row(-1)
        elif action == "next_line":
            self._step_row(1)
        elif action == "add_subtitle":
            self.add_subtitle()
        elif action == "delete_selected":
            self.delete_selected()
        elif action == "split_subtitle":
            self.split_subtitle()
        elif action == "merge_up":
            self.merge_up()
        elif action == "merge_down":
            self.merge_down()
        elif action == "tab_list":
            self._select_right_tab(0)
        elif action == "tab_lookup":
            self._select_right_tab(1)
        elif action == "asr_overwrite":
            self.apply_row_asr_results(False)
        elif action == "asr_append":
            self.apply_row_asr_results(True)
        elif action == "edit_text":
            if not self._keyboard_editing() and 0 <= self.selected_row < len(ENTRIES):
                self._begin_cell_edit(self.selected_row, "text")
        elif action == "select_all":
            if not self._keyboard_editing():
                self.select_all_rows()
        elif action == "select_none":
            if not self._keyboard_editing():
                self.clear_row_selection()
        elif action == "invert_select":
            if not self._keyboard_editing():
                self.invert_row_selection()
        elif action == "play_pause":
            self.toggle_play()
        elif action == "loop":
            self.toggle_loop()
        elif action == "zoom_in":
            self.timeline.zoom(1.25)
        elif action == "zoom_out":
            self.timeline.zoom(0.8)
        elif action == "zoom_all":
            self.timeline.fit_all()

    def _bind_keymap_keys(self):
        for seq in getattr(self, "_keymap_root_sequences", []):
            try:
                self.root.unbind_all(seq)
            except Exception:
                pass
        for seq in getattr(self, "_keymap_canvas_sequences", []):
            try:
                self.timeline.canvas.unbind(seq)
            except Exception:
                pass
        self._keymap_root_sequences = []
        self._keymap_canvas_sequences = []
        for aid in self.KEYMAP_ACTIONS:
            if aid not in self.keymap.action_ids():
                continue
            try:
                sequences = self.keymap.tk_sequences(aid)
                canvas_only = self.keymap.is_canvas_only(aid)
            except Exception:
                continue
            for seq in sequences:
                handler = (lambda _e, a=aid: self._on_keymap_action(a))
                try:
                    if canvas_only:
                        self.timeline.canvas.bind(seq, handler, add="+")
                        self._keymap_canvas_sequences.append(seq)
                    else:
                        self.root.bind_all(seq, handler, add="+")
                        self._keymap_root_sequences.append(seq)
                except Exception:
                    pass
        self._bind_mpv_shortcuts()

    def _on_keymap_action(self, aid):
        if getattr(self, "_settings_dialog", None) is not None:
            return "break"
        if self._keyboard_editing():
            return "break"
        if aid == "play_pause":
            self.toggle_play()
        elif aid == "loop":
            self.toggle_loop()
        elif aid == "zoom_in":
            self.timeline.zoom(1.25)
        elif aid == "zoom_out":
            self.timeline.zoom(0.8)
        elif aid == "zoom_all":
            self.timeline.fit_all()
        return "break"

    def _bind_keys(self):
        self.root.bind_all("<Left>", lambda e: self._on_arrow_key(-2), add="+")
        self.root.bind_all("<Right>", lambda e: self._on_arrow_key(2), add="+")
        for seq in ("<z>", "<Z>"):
            self.root.bind_all(seq, self._on_speed_toggle_key, add="+")
        for seq in ("<x>", "<X>"):
            self.root.bind_all(
                seq, lambda e: self._on_speed_step_key(-1, e), add="+")
        for seq in ("<c>", "<C>"):
            self.root.bind_all(
                seq, lambda e: self._on_speed_step_key(1, e), add="+")
        for index in range(1, 5):
            for seq in (f"<Key-{index}>", f"<KP_{index}>"):
                self.root.bind_all(
                    seq,
                    lambda e, i=index: self._on_speed_preset_key(i, e),
                    add="+")
        for seq in ("<Control-Key-1>", "<Control-1>"):
            self.root.bind_all(seq, lambda e: self._select_right_tab(0), add="+")
        for seq in ("<Control-Key-2>", "<Control-2>"):
            self.root.bind_all(seq, lambda e: self._select_right_tab(1), add="+")
        for seq in ("<Control-s>", "<Control-S>"):
            self.root.bind_all(seq, lambda e: (self.save_document(), "break")[1], add="+")
        for seq in ("<Control-Shift-s>", "<Control-Shift-S>"):
            self.root.bind_all(
                seq, lambda e: (self.save_document(save_as=True), "break")[1], add="+",
            )
        for seq in ("<Control-f>", "<Control-F>"):
            self.root.bind_all(seq, lambda e: (self.show_find_bar(), "break")[1], add="+")
        for seq in ("<Control-z>", "<Control-Z>"):
            self.root.bind_all(seq, lambda e: self.undo_document(), add="+")
        for seq in ("<Control-y>", "<Control-Y>", "<Control-Shift-z>", "<Control-Shift-Z>"):
            self.root.bind_all(seq, lambda e: self.redo_document(), add="+")
        for seq in ("<Control-a>", "<Control-A>"):
            self.root.bind_all(seq, lambda e: self._on_select_all_key(), add="+")
        for seq in ("<Control-Shift-a>", "<Control-Shift-A>"):
            self.root.bind_all(seq, lambda e: self._on_select_none_key(), add="+")
        for seq in ("<Control-i>", "<Control-I>"):
            self.root.bind_all(seq, lambda e: self._on_invert_select_key(), add="+")
        self.root.bind_all("<F2>", lambda e: self._on_edit_text_key(), add="+")
        self.tree.bind("<Up>", lambda e: self._on_row_nav(-1), add="+")
        self.tree.bind("<Down>", lambda e: self._on_row_nav(1), add="+")
        self.timeline.canvas.bind("<Up>", lambda e: self._on_row_nav(-1), add="+")
        self.timeline.canvas.bind("<Down>", lambda e: self._on_row_nav(1), add="+")
        self.root.bind_all("<Insert>", lambda e: self.add_subtitle(), add="+")
        self.root.bind_all("<Delete>", lambda e: self.delete_selected(), add="+")
        for seq in ("<Shift-Return>", "<Shift-KP_Enter>"):
            self.root.bind_all(seq, lambda e: self.split_subtitle(), add="+")
        self.root.bind_all("<Control-Shift-Up>", lambda e: self.merge_up(), add="+")
        self.root.bind_all("<Control-Shift-Down>", lambda e: self.merge_down(), add="+")
        self.right_tabs.bind("<<NotebookTabChanged>>", self._on_right_tab_changed, add="+")
        self.root.bind_all("<F8>", lambda e: self.apply_row_asr_results(False), add="+")
        self.root.bind_all("<F9>", lambda e: self.apply_row_asr_results(True), add="+")
        self._bind_keymap_keys()

    def _select_right_tab(self, index):
        try:
            self.right_tabs.select(index)
        except Exception:
            pass
        return "break"

    def _on_right_tab_changed(self, _event=None):
        try:
            key = "lookup" if self.right_tabs.index("current") == 1 else "list"
            self._prefs["right_tab"] = key
            editor_prefs.save(self._prefs)
        except Exception:
            pass
        self._sync_lookup_surface()

    def _set_tree_selection(self, row):
        if not ENTRIES or row < 0 or row >= len(ENTRIES):
            try:
                self.tree.selection_remove(*self.tree.selection())
            except Exception:
                pass
            return
        self._ignore_tree_select = True
        try:
            iid = str(row)
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
        finally:
            self.root.after(80, lambda: setattr(self, "_ignore_tree_select", False))

    # ---------- lookup ----------
    def _update_lookup(self, row):
        if not ENTRIES:
            self._lookup_content = ""
            if self._lookup_host is not None:
                try:
                    self._lookup_host.set_content("")
                except Exception:
                    pass
            return
        row = max(0, min(len(ENTRIES) - 1, int(row)))
        self._lookup_content = ENTRIES[row]["text"]
        if self._lookup_host is not None:
            try:
                self._lookup_host.set_content(self._lookup_content)
            except Exception:
                pass
        if (self._prefs.get("lookup_auto_copy", False)
                and self._lookup_content):
            try:
                if self.root.clipboard_get() != self._lookup_content:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(self._lookup_content)
            except Exception:
                try:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(self._lookup_content)
                except Exception:
                    pass

    @staticmethod
    def _lookup_language_hint(text):
        if any("\u3040" <= ch <= "\u30ff" for ch in text):
            return "ja"
        if any("\u4e00" <= ch <= "\u9fff" for ch in text):
            return "zh"
        return "en"

    def _copy_lookup_word(self, word):
        if not bool(self._prefs.get("lookup_copy_word", False)):
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(str(word or ""))
        except Exception:
            pass

    def _lookup_hover_changed(self, active):
        try:
            self.root.after(0, lambda a=bool(active): self._apply_lookup_hover_pause(a))
        except tk.TclError:
            pass

    def _apply_lookup_hover_pause(self, active):
        if getattr(self, "_closing", False):
            return
        if not bool(self._prefs.get("lookup_pause_on_hover", False)):
            if self._lookup_hover_paused:
                self._lookup_hover_paused = False
                try:
                    if self.player is not None and self._player_ready:
                        self.player.pause = False
                except Exception:
                    pass
            return
        try:
            if active:
                if self._lookup_hover_paused:
                    return
                if (self.player is None or not self._player_ready
                        or getattr(self.player, "pause", True)):
                    return
                self.player.pause = True
                self._lookup_hover_paused = True
            elif self._lookup_hover_paused:
                self._lookup_hover_paused = False
                if self.player is not None and self._player_ready:
                    self.player.pause = False
        except Exception:
            pass

    def _refresh_lookup_dictionary_signature(self):
        host = getattr(self, "_lookup_host", None)
        if host is not None:
            try:
                host.refresh_dictionary_signature()
            except Exception:
                pass

    def _lookup_wordbook_settings(self):
        try:
            paths = wordbook.merge_paths(self._prefs.get("wordbook_paths", {}))
        except Exception:
            paths = wordbook.default_paths()
        return paths, bool(self._prefs.get("wordbook_auto", False))

    def _apply_lookup_settings_live(self):
        host = getattr(self, "_lookup_host", None)
        prefs = self._prefs
        if host is not None:
            try:
                host.set_display_options(
                    audio_enabled=bool(prefs.get("lookup_audio_autoplay", False)),
                    audio_repeat=prefs.get("lookup_audio_repeat", 1),
                    audio_accent=prefs.get("lookup_audio_accent", "us"),
                    audio_phrase=bool(prefs.get("lookup_audio_phrase", False)),
                    audio_loop_gap=prefs.get("lookup_audio_loop_gap", 0.0),
                    monolingual=bool(prefs.get("lookup_monolingual", False)),
                    ldoce_dark_fix=bool(prefs.get("lookup_ldoce_dark_fix", False)),
                )
                host.set_sticky_headers(
                    bool(prefs.get("lookup_dict_sticky", False)))
                host.set_dict_font_size(prefs.get("lookup_font_size", 14))
                host.set_tag_filter(str(prefs.get("lookup_tag_filter", "") or ""))
                host.set_nhk_first_only(
                    bool(prefs.get("lookup_nhk_first_only", False)))
                host.set_example_break(
                    bool(prefs.get("lookup_example_break", False)))
                paths, auto = self._lookup_wordbook_settings()
                host.set_wordbook(paths, auto)
            except Exception:
                pass
        if self._lookup_web is not None:
            try:
                self._lookup_web.execute_script(
                    "document.documentElement.style.setProperty("
                    "'--dict-font-size','%dpx');"
                    % max(12, min(24, int(
                        prefs.get("lookup_font_size", 14) or 14))))
            except Exception:
                pass
        if (not prefs.get("lookup_pause_on_hover", False)
                and self._lookup_hover_paused):
            self._apply_lookup_hover_pause(False)

    def _lookup_profile_dir(self):
        # Keep WebView2 isolated from the main app when both are running;
        # a future standalone editor can override this location.
        return str(Path(os.environ.get(
            "SEST_EDITOR_WEBVIEW_DIR")
        or os.environ.get("SUBTITLELEARN_EDITOR_WEBVIEW_DIR") or (
                Path.home() / ".video_subtitle_app" / "webview2_editor_v2")))

    def _ensure_lookup_web(self):
        if self._lookup_web_started:
            return
        self._lookup_web_started = True
        try:
            from ui.editor.lookup_web import WebLookupHost
            from ui.editor.winforms_webview import WinFormsWebView
        except Exception as exc:
            self._lookup_web_error = f"WebView2 组件不可用：{exc}"
            self.lookup_loading.configure(text=self._lookup_web_error)
            return
        host = None
        try:
            self.root.update_idletasks()
            width = max(320, self.lookup_web_frame.winfo_width() or 480)
            height = max(220, self.lookup_web_frame.winfo_height() or 420)
            prefs = self._prefs
            try:
                audio_repeat = max(1, min(10, int(
                    prefs.get("lookup_audio_repeat", 1) or 1)))
            except (TypeError, ValueError):
                audio_repeat = 1
            try:
                audio_gap = max(0.0, min(30.0, float(
                    prefs.get("lookup_audio_loop_gap", 0.0) or 0.0)))
            except (TypeError, ValueError):
                audio_gap = 0.0
            try:
                dict_font_size = max(12, min(24, int(
                    prefs.get("lookup_font_size", 14) or 14)))
            except (TypeError, ValueError):
                dict_font_size = 14
            host = WebLookupHost(
                self._lookup_content,
                str(prefs.get("lookup_tag_filter", "") or ""),
                width=width, height=height,
                x=0, y=0, visible=True,
                on_hover_change=self._lookup_hover_changed,
                on_copy_word=lambda word: self.root.after(
                    0, lambda w=word: self._copy_lookup_word(w)),
                open_ai_settings=lambda: self.root.after(
                    0, self.open_settings),
                on_web_ai=lambda text: self.root.after(
                    0, lambda t=text: self.open_web_ai(t)),
                on_send_web_ai=lambda: self.root.after(
                    0, self._send_web_ai_from_lookup),
                audio_enabled=bool(prefs.get("lookup_audio_autoplay", False)),
                audio_repeat=audio_repeat,
                audio_dict=str(prefs.get("lookup_audio_dict", "LDOCE5++") or "LDOCE5++"),
                audio_accent=str(prefs.get("lookup_audio_accent", "us") or "us"),
                audio_phrase=bool(prefs.get("lookup_audio_phrase", False)),
                audio_loop_gap=audio_gap,
                monolingual=bool(prefs.get("lookup_monolingual", False)),
                ldoce_dark_fix=bool(prefs.get("lookup_ldoce_dark_fix", False)),
                dict_font_size=dict_font_size,
            )
            host.set_language_hint(self._lookup_language_hint(self._lookup_content))
            host.set_sticky_headers(bool(prefs.get("lookup_dict_sticky", False)))
            host.set_nhk_first_only(bool(prefs.get("lookup_nhk_first_only", False)))
            host.set_example_break(bool(prefs.get("lookup_example_break", False)))
            paths, wordbook_auto = self._lookup_wordbook_settings()
            host.set_wordbook(paths, wordbook_auto)
            host.start(server_only=True, ports=[0])
            web = WinFormsWebView(
                host.url, width, height,
                user_data_folder=self._lookup_profile_dir(),
            )
            web.embed(self.lookup_web_frame.winfo_id(), 0, 0, width, height)
            self._lookup_host = host
            self._lookup_web = web
            try:
                self.lookup_loading.place_forget()
            except Exception:
                pass
            self.root.after(100, self._show_lookup_web)
        except Exception as exc:
            self._lookup_web_error = str(exc)
            try:
                if host is not None:
                    host.stop()
            except Exception:
                pass
            self._lookup_host = None
            self._lookup_web = None
            try:
                self.lookup_loading.configure(text=f"查词助手加载失败\n{exc}")
            except Exception:
                pass

    def _sync_lookup_surface(self):
        try:
            active = self.right_tabs.index("current") == 1
        except Exception:
            active = False
        if not active:
            self._hide_lookup_web()
            return
        self._ensure_lookup_web()
        self._show_lookup_web()

    def _show_lookup_web(self):
        if self._lookup_web is None:
            return
        try:
            if self.right_tabs.index("current") != 1:
                return
            ctypes.windll.user32.ShowWindow(self._lookup_web.hwnd, 5)
            self._resize_lookup_web()
        except Exception:
            pass

    def _hide_lookup_web(self):
        if self._lookup_web is None:
            return
        try:
            ctypes.windll.user32.ShowWindow(self._lookup_web.hwnd, 0)
        except Exception:
            pass

    def _on_lookup_frame_configure(self, _event=None):
        self._resize_lookup_web()

    def _resize_lookup_web(self):
        if self._lookup_web is None:
            return
        try:
            if self.right_tabs.index("current") != 1:
                return
            width = self.lookup_web_frame.winfo_width()
            height = self.lookup_web_frame.winfo_height()
            if width > 20 and height > 20:
                self._lookup_web.resize(0, 0, width, height)
        except Exception:
            pass

    # ---------- logic ----------
    def _on_tree_select(self, _event=None):
        if self._ignore_tree_select:
            return
        selected = self.tree.selection()
        if not selected:
            return
        try:
            row = int(selected[0])
        except (TypeError, ValueError):
            return
        self._select_row(row, seek=True)

    def _select_row(self, row, seek=True, update_tree=False):
        if not ENTRIES:
            self.selected_row = -1
            self._update_lookup(-1)
            return
        row = max(0, min(len(ENTRIES) - 1, row))
        changed = row != self.selected_row
        self.selected_row = row
        if update_tree:
            self._set_tree_selection(row)
        self._update_lookup(row)
        if changed:
            self.timeline.select(row)
        if seek and self._player_ready:
            self._seek_absolute(ENTRIES[row]["start"])
        if (self.loop_on and not self._loop_internal_advance
                and row != self._loop_line):
            self._loop_line = row
            self._loop_waiting = False
            if self._player_ready:
                self._arm_loop(row)

    def _timeline_select(self, row):
        if not self._ignore_tree_select:
            self._select_row(row, seek=False, update_tree=True)

    def _timeline_seek(self, t):
        if self._player_ready:
            self._seek_absolute(t)

    def _seek_absolute(self, t):
        try:
            self.player.command("seek", float(t), "absolute")
        except Exception:
            pass
        self.timeline.set_playhead(float(t))

    def _seek_relative(self, delta):
        try:
            pos = self.player.time_pos
            if pos is not None:
                self._seek_absolute(max(0.0, pos + delta))
        except Exception:
            pass

    def _step_row(self, step):
        rows = len(ENTRIES)
        if not rows:
            return
        playing = False
        try:
            playing = not bool(self.player.pause)
        except Exception:
            playing = False
        if playing and self.playing_row >= 0:
            base = self.playing_row
        else:
            base = self.selected_row if self.selected_row >= 0 else self.playing_row
        if base < 0:
            base = 0 if step >= 0 else rows - 1
            row = base
        else:
            row = max(0, min(rows - 1, base + step))
        self._select_row(row, seek=True, update_tree=True)

    def _text_input_has_focus(self):
        try:
            widget = self.root.focus_get()
        except Exception:
            return False
        return isinstance(widget, (tk.Entry, ttk.Entry, tk.Text, ttk.Combobox))

    def _keyboard_editing(self):
        return self._cell_edit is not None or self._text_input_has_focus()

    def _on_row_nav(self, direction, _event=None):
        if self._keyboard_editing():
            return "break"
        self._step_row(direction)
        return "break"

    def select_all_rows(self):
        children = self.tree.get_children()
        if not children:
            return
        self.tree.selection_set(children)
        self.tree.focus(children[0])
        self.tree.see(children[0])

    def clear_row_selection(self):
        try:
            self.tree.selection_remove(*self.tree.selection())
        except Exception:
            pass

    def invert_row_selection(self):
        children = list(self.tree.get_children())
        if not children:
            return
        selected = set(self.tree.selection())
        inverted = [iid for iid in children if iid not in selected]
        if inverted:
            self.tree.selection_set(inverted)
            self.tree.focus(inverted[0])
            self.tree.see(inverted[0])
        else:
            self.clear_row_selection()

    def _on_select_all_key(self):
        if self._keyboard_editing():
            return "break"
        self.select_all_rows()
        return "break"

    def _on_select_none_key(self):
        if self._keyboard_editing():
            return "break"
        self.clear_row_selection()
        return "break"

    def _on_invert_select_key(self):
        if self._keyboard_editing():
            return "break"
        self.invert_row_selection()
        return "break"

    def _on_edit_text_key(self):
        if self._keyboard_editing():
            return "break"
        if 0 <= self.selected_row < len(ENTRIES):
            self._begin_cell_edit(self.selected_row, "text")
        return "break"

    def _on_arrow_key(self, delta, _event=None):
        if self._keyboard_editing():
            return "break"
        self._seek_relative(delta)
        return "break"

    def _on_space(self, _event=None):
        if self._keyboard_editing():
            return "break"
        self.toggle_play()
        return "break"

    def toggle_play(self):
        try:
            if self.player.pause:
                if self.loop_on and self._loop_waiting:
                    self._continue_loop_after_pause()
                self.player.pause = False
            else:
                self.player.pause = True
        except Exception:
            pass
        self._update_play_button()

    def _update_play_button(self):
        button = getattr(self, "play_button", None)
        if button is None:
            return
        try:
            playing = bool(
                self.player is not None and self._player_ready
                and not self.player.pause)
            button.configure(text="暂停" if playing else "播放")
        except Exception:
            pass

    def _volume_scope(self):
        if not self.video_path:
            return ""
        return "file:" + os.path.abspath(self.video_path)

    def video_volume_pref(self):
        raw = self._prefs.get("video_volume")
        scope = self._volume_scope()
        if scope and isinstance(raw, dict):
            try:
                if scope in raw:
                    return max(50, min(200, int(raw.get(scope))))
            except (TypeError, ValueError):
                pass
        return 100

    def set_video_volume_pref(self, percent):
        scope = self._volume_scope()
        if not scope:
            return False
        try:
            pct = max(50, min(200, int(round(float(percent)))))
        except (TypeError, ValueError):
            return False
        raw = self._prefs.get("video_volume")
        data = dict(raw) if isinstance(raw, dict) else {}
        data[scope] = pct
        self._prefs["video_volume"] = data
        self._save_prefs()
        return True

    def _update_volume_display(self, value=None):
        try:
            pct = int(round(float(
                self.video_volume_pref() if value is None else value)))
        except (TypeError, ValueError):
            pct = 100
        pct = max(50, min(200, pct))
        try:
            if getattr(self, "volume_var", None) is not None:
                self._volume_syncing = True
                self.volume_var.set(float(pct))
        except Exception:
            pass
        finally:
            self._volume_syncing = False
        try:
            if getattr(self, "volume_label", None) is not None:
                self.volume_label.configure(text=f"{pct}%")
        except Exception:
            pass

    def _apply_video_volume(self, percent, save=False):
        try:
            pct = max(50, min(200, int(round(float(percent)))))
        except (TypeError, ValueError):
            return
        if self.player is not None and self._player_ready:
            try:
                self.player.volume = float(pct)
            except Exception:
                pass
        self._update_volume_display(pct)
        if save:
            self.set_video_volume_pref(pct)

    def _on_volume_scale(self, value):
        if self._volume_syncing:
            return
        self._apply_video_volume(value, save=True)

    def toggle_mute(self):
        if self.player is None or not self._player_ready:
            return
        try:
            self.player.mute = not bool(self.player.mute)
        except Exception:
            return
        self._update_mute_button()

    def _update_mute_button(self):
        button = getattr(self, "mute_button", None)
        if button is None:
            return
        try:
            muted = bool(self.player is not None and self._player_ready
                         and self.player.mute)
            button.configure(text="取消静音" if muted else "静音")
        except Exception:
            pass

    def speed_presets_pref(self):
        defaults = [0.5, 1.0, 1.5, 2.0]
        raw = self._prefs.get("speed_presets")
        if not isinstance(raw, (list, tuple)) or len(raw) != 4:
            return list(defaults)
        out = []
        for i, value in enumerate(raw):
            try:
                f = round(float(value), 1)
            except (TypeError, ValueError):
                f = defaults[i]
            out.append(max(0.1, min(3.0, f)))
        return out

    def _current_speed(self):
        try:
            if self.player is not None and self._player_ready:
                value = float(self.player.speed)
                if value > 0:
                    return max(0.1, min(3.0, value))
        except Exception:
            pass
        try:
            return max(0.1, min(3.0, float(self._playback_speed)))
        except (TypeError, ValueError):
            return 1.0

    def _update_speed_button(self):
        button = getattr(self, "speed_button", None)
        if button is None:
            return
        try:
            button.configure(text=f"{self._current_speed():.1f}×")
        except Exception:
            pass

    def _apply_speed(self, value, announce=True):
        if self.player is None or not self._player_ready:
            return False
        try:
            speed = round(max(0.1, min(3.0, float(value))), 1)
        except (TypeError, ValueError):
            return False
        try:
            self.player.speed = speed
        except Exception:
            return False
        self._playback_speed = speed
        if speed > 1.0 + 1e-9:
            self._speed_fast = speed
        self._update_speed_button()
        if announce:
            self._set_list_hint(f"播放速度 {speed:.1f}×")
        return True

    def _speed_preset(self, index):
        presets = self.speed_presets_pref()
        if 1 <= index <= len(presets):
            self._apply_speed(presets[index - 1])

    def _speed_toggle(self):
        current = self._current_speed()
        if abs(current - 1.0) < 1e-6:
            target = self._speed_fast if self._speed_fast > 1.0 else 2.0
        else:
            target = 1.0
        self._apply_speed(target)

    def _speed_step(self, direction):
        self._apply_speed(self._current_speed() + direction * 0.1)

    def _on_speed_preset_key(self, index, _event=None):
        if self._keyboard_editing():
            return None
        self._speed_preset(index)
        return "break"

    def _on_speed_toggle_key(self, _event=None):
        if self._keyboard_editing():
            return None
        self._speed_toggle()
        return "break"

    def _on_speed_step_key(self, direction, _event=None):
        if self._keyboard_editing():
            return None
        self._speed_step(direction)
        return "break"

    def _cycle_speed(self):
        options = []
        for value in list(self.speed_presets_pref()) + [1.0]:
            value = round(float(value), 1)
            if value not in options:
                options.append(value)
        current = round(self._current_speed(), 1)
        try:
            at = options.index(current)
        except ValueError:
            at = -1
        target = options[(at + 1) % len(options)] if options else 1.0
        self._apply_speed(target)

    def loop_count_pref(self):
        value = self._prefs.get("loop_count")
        if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 999:
            return value
        return None

    def pause_at_end_pref(self):
        return bool(self._prefs.get("pause_at_end", False))

    def _clear_loop_props(self):
        if self.player is None:
            return
        try:
            self.player.ab_loop_a = "no"
            self.player.ab_loop_b = "no"
            self.player.ab_loop_count = "inf"
        except Exception:
            pass

    def _arm_loop(self, row):
        if self.player is None or not self._player_ready:
            return False
        if not (0 <= row < len(ENTRIES)):
            return False
        try:
            a = float(ENTRIES[row]["start"])
            b = float(ENTRIES[row]["end"])
        except (KeyError, TypeError, ValueError):
            return False
        if b <= a:
            return False
        count = self.loop_count_pref()
        try:
            self.player.ab_loop_a = a
            self.player.ab_loop_b = b
            self.player.ab_loop_count = "inf" if count is None else max(0, count - 1)
        except Exception:
            return False
        self._loop_line = row
        return True

    def _clear_loop(self):
        self.loop_on = False
        self._loop_waiting = False
        self._loop_line = -1
        self._clear_loop_props()
        self._update_loop_button()

    def _update_loop_button(self):
        button = getattr(self, "loop_button", None)
        if button is None:
            return
        try:
            button.configure(
                text="循环开" if self.loop_on else "循环关",
                fg=ACCENT if self.loop_on else BUTTON_FG,
            )
        except Exception:
            pass

    def toggle_loop(self):
        if self.loop_on:
            self._clear_loop()
            self._set_list_hint("字幕行循环：关")
            self._update_play_button()
            return
        if not self._player_ready or not ENTRIES:
            return
        row = self.playing_row
        if not (0 <= row < len(ENTRIES)):
            row = self.selected_row
        if not (0 <= row < len(ENTRIES)):
            return
        self.loop_on = True
        self._loop_waiting = False
        self._loop_line = row
        try:
            pos = self.player.time_pos
            entry = ENTRIES[row]
            a, b = float(entry["start"]), float(entry["end"])
            if pos is None or not (a - 0.05 <= float(pos) <= b + 0.05):
                self._seek_absolute(a)
        except (TypeError, ValueError):
            pass
        if not self._arm_loop(row):
            self._clear_loop()
            return
        try:
            self.player.pause = False
        except Exception:
            pass
        self._update_loop_button()
        self._update_play_button()
        count = self.loop_count_pref()
        self._set_list_hint(
            f"字幕行循环：第 {row + 1} 行，"
            + ("无限" if count is None else f"{count} 遍"))

    def _advance_loop_line(self, current=None):
        current = self._loop_line if current is None else current
        next_row = current + 1
        if next_row >= len(ENTRIES):
            self._clear_loop()
            return False
        entry = ENTRIES[next_row]
        self._loop_internal_advance = True
        try:
            self._select_row(next_row, seek=False, update_tree=True)
        finally:
            self._loop_internal_advance = False
        self._loop_line = next_row
        self._loop_waiting = False
        if not self._arm_loop(next_row):
            self._clear_loop()
            return False
        try:
            self._seek_absolute(float(entry["start"]))
            self.player.pause = False
        except Exception:
            pass
        self._update_play_button()
        return True

    def _continue_loop_after_pause(self):
        if not (self.loop_on and self._loop_waiting):
            return False
        self._loop_waiting = False
        current = self._loop_line
        if self._advance_loop_line(current):
            return True
        return False

    def _poll_loop(self, pos):
        if not self.loop_on or not (0 <= self._loop_line < len(ENTRIES)):
            return
        if pos is None or self._loop_waiting:
            return
        if self.loop_count_pref() is None:
            return
        entry = ENTRIES[self._loop_line]
        try:
            end = float(entry["end"])
        except (KeyError, TypeError, ValueError):
            return
        if float(pos) <= end + 0.02:
            return
        if self.pause_at_end_pref():
            self._loop_waiting = True
            self._clear_loop_props()
            try:
                self.player.pause = True
                self.player.command("seek", end, "absolute")
            except Exception:
                pass
            self._set_list_hint(
                f"字幕行循环：第 {self._loop_line + 1} 行完成，按空格继续下一句")
            self._update_play_button()
        else:
            self._advance_loop_line(self._loop_line)

    def _on_progress_press(self, _event=None):
        self._progress_dragging = True

    def _on_progress_move(self, value):
        if not self._progress_dragging:
            return
        try:
            self.time_var.set(f"{fmt_time(float(value))} / {fmt_time(self._duration)}")
        except Exception:
            pass

    def _on_progress_release(self, _event=None):
        self._progress_dragging = False
        try:
            target = float(self.progress_var.get())
        except Exception:
            return
        if self._player_ready:
            self._seek_absolute(target)

    # ---------- polling ----------
    def _row_at(self, t):
        if t is None:
            return -1
        for i, entry in enumerate(ENTRIES):
            if entry["start"] <= t < entry["end"]:
                return i
        return -1

    def _update_playing_row(self, row):
        if row == self._last_playing_row:
            return
        self._last_playing_row = row
        for i in range(len(ENTRIES)):
            iid = str(i)
            tags = ["even" if i % 2 == 0 else "odd"]
            if i == row:
                tags.append("playing")
            self.tree.item(iid, tags=tuple(tags))
        self.playing_row = row

    def _poll(self):
        self._poll_after = None
        if getattr(self, "_closing", False):
            return
        try:
            pos = self.player.time_pos
            dur = self.player.duration
            if dur and not self._player_ready:
                self._player_ready = True
                self._add_mpv_subtitle()
                if ENTRIES and 0 <= self.selected_row < len(ENTRIES):
                    start = ENTRIES[self.selected_row]["start"] + 0.35
                else:
                    start = 0.0
                if self._pending_resume_pos is not None:
                    try:
                        start = min(max(0.0, float(self._pending_resume_pos)),
                                    float(dur))
                    except (TypeError, ValueError):
                        pass
                    self._pending_resume_pos = None
                self.player.pause = True
                self.player.command("seek", start, "absolute")
                self.timeline.min_duration = dur
                self.timeline.data_changed()
                self.timeline.fit_all()
            if self._player_ready:
                self._duration = float(dur or 0.0)
                if self._duration > 0:
                    self.progress_scale.configure(to=self._duration)
                if pos is not None:
                    if not self._progress_dragging:
                        self.progress_var.set(pos)
                        self.time_var.set(f"{fmt_time(pos)} / {fmt_time(dur)}")
                    self.timeline.set_playhead(pos)
                    row = self._row_at(pos)
                    self._update_playing_row(row)
                    self._poll_loop(pos)
                    self._update_play_button()
        except Exception:
            pass

        try:
            if self.timeline.envelope is not None:
                env = self.timeline.envelope
                if env.loaded_buckets != self._env_buckets:
                    self._env_buckets = env.loaded_buckets
                    self.timeline.request_redraw()
                if env.done and not self._env_fit:
                    self._env_fit = True
                    self.timeline.fit_all()
        except Exception:
            pass
        try:
            self._poll_after = self.root.after(120, self._poll)
        except tk.TclError:
            self._poll_after = None

    def close(self):
        if self._cell_edit is not None and not self._end_cell_edit(True):
            return
        legacy = getattr(self, "_legacy_editor", None)
        if legacy is not None:
            try:
                if legacy.win.winfo_exists():
                    legacy.close(False)
                    if not getattr(legacy, "_closed", False):
                        return
                else:
                    self._legacy_editor = None
            except Exception:
                self._legacy_editor = None
        if self._asr_job is not None:
            try:
                self._asr_job["event"].set()
            except Exception:
                pass
        if self._ocr_job is not None:
            try:
                self._ocr_job["event"].set()
                from core import hardsub_ocr
                hardsub_ocr.terminate_process_tree(self._ocr_job.get("proc"))
            except Exception:
                pass
        try:
            self.row_asr.shutdown()
        except Exception:
            pass
        if self.document.dirty:
            answer = messagebox.askyesnocancel(
                "未保存", "当前字幕有未保存修改，关闭前是否保存？",
                parent=self.root,
            )
            if answer is None:
                return
            if answer and not self.save_document():
                return
        self._closing = True
        if self._autosave_after is not None:
            try:
                self.root.after_cancel(self._autosave_after)
            except Exception:
                pass
            self._autosave_after = None
        if self._autosave_prompt_job is not None:
            try:
                self.root.after_cancel(self._autosave_prompt_job)
            except Exception:
                pass
            self._autosave_prompt_job = None
        if self._poll_after is not None:
            try:
                self.root.after_cancel(self._poll_after)
            except Exception:
                pass
            self._poll_after = None
        if self._stats_tick_after is not None:
            try:
                self.root.after_cancel(self._stats_tick_after)
            except Exception:
                pass
            self._stats_tick_after = None
        try:
            if self.learning_stats is not None:
                self.learning_stats.close()
        except Exception:
            pass
        # WebView2/CLR teardown can occasionally leave a background thread
        # alive after Tk has gone away. This is still an experimental window;
        # force process teardown after the user has confirmed the close.
        threading.Timer(4.0, lambda: os._exit(0)).start()
        try:
            if self._lookup_web is not None:
                self._lookup_web.close()
        except Exception:
            pass
        try:
            if self._lookup_host is not None:
                self._lookup_host.stop()
        except Exception:
            pass
        try:
            self.player.terminate()
        except Exception:
            pass
        self._cleanup_mpv_subtitle()
        self.root.destroy()

    # ---------- screenshot helper ----------
    def capture_client(self, path):
        self.root.update_idletasks()
        image = ImageGrab.grab()
        sx = image.width / max(1, self.root.winfo_screenwidth())
        sy = image.height / max(1, self.root.winfo_screenheight())
        x = int(self.root.winfo_rootx() * sx)
        y = int(self.root.winfo_rooty() * sy)
        w = int(self.root.winfo_width() * sx)
        h = int(self.root.winfo_height() * sy)
        crop = image.crop((x, y, x + w, y + h))
        crop.save(path)
        return crop.size


def main():
    # Match the production app's DPI handling before any Tk window exists.
    try:
        from ui.dpi import enable_high_dpi
        enable_high_dpi()
    except Exception:
        pass
    root = tk.Tk()
    app = EditorWindowV2(root)
    shot_mode = "--shot" in sys.argv
    if shot_mode:
        app.right_tabs.select(0)
        root.attributes("-topmost", True)
        root.lift()

        def capture_and_close():
            root.update_idletasks()
            try:
                app.player.pause = True
                app.right_tabs.select(0)
                app._set_tree_selection(app.selected_row)
                app._update_lookup(app.selected_row)
                app.timeline.select(app.selected_row)
                size = app.capture_client(POC_DIR / "new_editor_v2_preview.png")
                print("SCREENSHOT", size, flush=True)
            except Exception as exc:
                print("SCREENSHOT_ERROR", exc, flush=True)
            root.after(200, app.close)

        root.after(3600, capture_and_close)
    root.mainloop()
    # WebView2/CLR teardown may keep background threads alive after Tk exits.
    # This experimental window has no unsaved state, so force process teardown.
    os._exit(0)


if __name__ == "__main__":
    main()
