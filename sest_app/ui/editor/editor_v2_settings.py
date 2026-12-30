# -*- coding: utf-8 -*-
"""Minimal settings dialog for the experimental standalone editor.

Migrated so far:
- theme preference (system / light / dark), applied after restart
- configurable playback/zoom shortcuts via the shared keymap module
- AI connection settings
- ASR local model model/backend/language settings
- ASR API service settings
- hard-subtitle OCR component/FFmpeg settings

Older pages for playback, lookup, wordbook, notes, ruby/Anki/export and
project integration depend on features that are not yet in this editor.
"""
from __future__ import annotations

import os
import queue
import shutil
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from core import yomitan_dict  # noqa: E402
from ui.editor import editor_v2_prefs as editor_prefs
from ui.editor import editor_v2_theme
from ui.editor.ai_defaults import (
    DEFAULT_BASE_URL, DEFAULT_FONT_SIZE, DEFAULT_HISTORY_ROUNDS,
    DEFAULT_MODEL, DEFAULT_SYSTEM_PROMPT, DEFAULT_TEMPERATURE,
)
from ui.editor.keymap import (
    KeyMap, MODIFIER_KEYSYMS, display_spec, spec_from_event,
)

FONT = "Microsoft YaHei UI"

ASR_BACKENDS = (
    ("auto", "自动"),
    ("cpu", "CPU"),
    ("vulkan", "GPU (Vulkan)"),
    ("cuda", "GPU (CUDA)"),
)
ASR_LANGUAGES = (
    ("", "自动选择"),
    ("en", "英语 (en)"),
    ("zh", "中文 (zh)"),
    ("ja", "日语 (ja)"),
    ("ko", "韩语 (ko)"),
)


def _read_ai_settings(editor):
    prefs = getattr(editor, "_prefs", {}) or {}
    legacy = _legacy_config()

    def raw(pref_key, legacy_key, default=None):
        if pref_key in prefs:
            return prefs.get(pref_key)
        if legacy is not None:
            return legacy.get(legacy_key, default)
        return default

    def text(pref_key, legacy_key, default=""):
        value = raw(pref_key, legacy_key, default)
        if value is None:
            return default
        return str(value)

    def integer(value, default, low, high):
        try:
            result = int(float(value))
        except (TypeError, ValueError):
            result = default
        return max(low, min(high, result))

    def flag(pref_key, legacy_key):
        value = raw(pref_key, legacy_key, False)
        if isinstance(value, str):
            return value.strip().lower() not in ("", "0", "false", "no", "off")
        return bool(value)

    key = text("ai_api_key", "ai.api_key", "")
    base = text("ai_base_url", "ai.base_url", DEFAULT_BASE_URL) or DEFAULT_BASE_URL
    model = text("ai_model", "ai.model", DEFAULT_MODEL) or DEFAULT_MODEL
    no_thinking = flag("ai_no_thinking", "ai.no_thinking")
    history_rounds = integer(
        raw("ai_history_rounds", "ai.history_rounds", DEFAULT_HISTORY_ROUNDS),
        DEFAULT_HISTORY_ROUNDS, 0, 50,
    )
    font_size = integer(
        raw("ai_font_size", "ai.font_size", DEFAULT_FONT_SIZE),
        DEFAULT_FONT_SIZE, 10, 24,
    )
    temp_raw = raw("ai_temperature", "ai.temperature", DEFAULT_TEMPERATURE)
    try:
        temperature = (
            None if str(temp_raw).strip() == ""
            else max(0.0, min(2.0, float(temp_raw)))
        )
    except (TypeError, ValueError):
        temperature = DEFAULT_TEMPERATURE
    web_search = flag("ai_web_search", "ai.web_search")
    auto_ask = flag("ai_auto_ask", "ai.auto_ask")
    system_prompt = text(
        "ai_system_prompt", "ai.system_prompt", DEFAULT_SYSTEM_PROMPT)
    return (
        key, base, model, no_thinking, history_rounds, temperature,
        font_size, web_search, auto_ask, system_prompt,
    )


def _mirror_ai_settings(
        editor, key, base, model, no_thinking, history_rounds=None,
        temperature=None, font_size=None, web_search=None,
        auto_ask=None, system_prompt=None):
    legacy = _legacy_config()
    if legacy is None:
        return False
    try:
        legacy.set("ai.api_key", key)
        legacy.set("ai.base_url", base)
        legacy.set("ai.model", model)
        legacy.set("ai.no_thinking", bool(no_thinking))
        if history_rounds is not None:
            legacy.set("ai.history_rounds", int(history_rounds))
        if temperature is not None:
            legacy.set("ai.temperature", temperature)
        if font_size is not None:
            legacy.set("ai.font_size", int(font_size))
        if web_search is not None:
            legacy.set("ai.web_search", bool(web_search))
        if auto_ask is not None:
            legacy.set("ai.auto_ask", bool(auto_ask))
        if system_prompt is not None:
            legacy.set("ai.system_prompt", str(system_prompt))
        return True
    except Exception:
        return False


def _legacy_config():
    try:
        from config.settings import app_config
        return app_config
    except Exception:
        return None


def _read_lookup_settings(editor):
    prefs = getattr(editor, "_prefs", {}) or {}

    def flag(key):
        value = prefs.get(key, False)
        if isinstance(value, str):
            return value.strip().lower() not in ("", "0", "false", "no", "off")
        return bool(value)

    def integer(key, default, low, high):
        try:
            value = int(float(prefs.get(key, default) or default))
        except (TypeError, ValueError):
            value = default
        return max(low, min(high, value))

    def number(key, default, low, high):
        try:
            value = float(prefs.get(key, default) or default)
        except (TypeError, ValueError):
            value = default
        return max(low, min(high, value))

    try:
        from core import wordbook
        paths = wordbook.merge_paths(prefs.get("wordbook_paths", {}))
    except Exception:
        paths = {"ja": "", "en": ""}
    return {
        "auto_copy": flag("lookup_auto_copy"),
        "sticky": flag("lookup_dict_sticky"),
        "monolingual": flag("lookup_monolingual"),
        "hover_pause": flag("lookup_pause_on_hover"),
        "ldoce_dark_fix": flag("lookup_ldoce_dark_fix"),
        "copy_word": flag("lookup_copy_word"),
        "nhk_first_only": flag("lookup_nhk_first_only"),
        "example_break": flag("lookup_example_break"),
        "tag_filter": str(prefs.get("lookup_tag_filter", "") or ""),
        "font_size": integer("lookup_font_size", 14, 12, 24),
        "audio_autoplay": flag("lookup_audio_autoplay"),
        "audio_repeat": integer("lookup_audio_repeat", 1, 1, 10),
        "audio_accent": "uk" if str(
            prefs.get("lookup_audio_accent", "us") or "us").lower() == "uk" else "us",
        "audio_phrase": flag("lookup_audio_phrase"),
        "audio_loop_gap": number("lookup_audio_loop_gap", 0.0, 0.0, 30.0),
        "wordbook_auto": flag("wordbook_auto"),
        "wordbook_paths": paths,
    }


def _cache_root():
    return Path.home() / ".video_subtitle_app"


def _format_cache_size(size):
    try:
        size = int(size or 0)
    except (TypeError, ValueError):
        size = 0
    if size >= 1024 ** 3:
        return f"{size / 1024 ** 3:.2f} GB"
    if size >= 1024 ** 2:
        return f"{size / 1024 ** 2:.1f} MB"
    return f"{size / 1024:.0f} KB"


def _web_ai_cache_files(root):
    """Collect only Web AI WebView2 cache files, preserving cookies/logins."""
    root = Path(root)
    if not root.exists():
        return []
    names = {
        "cache", "code cache", "gpucache", "dawncache",
        "grshadercache", "shadercache",
    }
    files = []
    for provider in root.iterdir():
        if not provider.is_dir():
            continue
        profile = provider / "EBWebView"
        if not profile.exists():
            continue
        try:
            for current, dirs, _filenames in os.walk(profile):
                current_path = Path(current)
                keep = []
                for name in dirs:
                    if name.lower() in names:
                        files.extend(
                            item for item in current_path.joinpath(name).rglob("*")
                            if item.is_file())
                    else:
                        keep.append(name)
                dirs[:] = keep
        except OSError:
            continue
    return files


def _cache_entries(editor, base=None):
    base = Path(base) if base else _cache_root()
    lookup_open = bool(getattr(editor, "_lookup_web", None))
    web_ai = getattr(editor, "_web_ai_window", None)
    web_ai_open = bool(web_ai is not None and getattr(web_ai, "alive", False))
    return [
        ("mdx", "MDX 索引", base / "mdx_cache", "可清理", True, "dir"),
        ("wave", "波形缓存", base / "wave_cache", "可清理", True, "dir"),
        ("ruby", "音标播放缓存", base / "vsa_ruby", "可清理", True, "dir"),
        ("webview", "旧 WebView2 缓存", base / "webview2", "可清理", True, "dir"),
        ("webview_editor", "编辑器 WebView2 缓存", base / "webview2_editor_v2",
         "查词助手使用中，关闭查词标签后清理" if lookup_open else "可清理",
         not lookup_open, "dir"),
        ("web_ai", "网页 AI 缓存", base / "web_ai",
         "网页 AI 使用中，关闭窗口后清理" if web_ai_open
         else "可清理（保留登录）",
         not web_ai_open, "web_ai"),
        ("legacy", "旧字幕缓存", base / "cache", "可清理", True, "dir"),
        ("logs", "调试日志", base / "logs", "可清理", True, "logs"),
    ]


def _cache_files(entry):
    path, kind = entry[2], entry[5]
    if kind == "web_ai":
        return _web_ai_cache_files(path)
    if not path.exists():
        return []
    try:
        if kind == "logs":
            return [p for p in path.rglob("*") if p.is_file()]
        return [p for p in path.rglob("*") if p.is_file()]
    except OSError:
        return []


def _read_playback_settings(editor):
    prefs = getattr(editor, "_prefs", {}) or {}
    try:
        loop_count = editor.loop_count_pref()
    except Exception:
        value = prefs.get("loop_count")
        loop_count = (
            int(value) if isinstance(value, int) and not isinstance(value, bool)
            and 1 <= value <= 999 else None)
    try:
        pause_at_end = bool(editor.pause_at_end_pref())
    except Exception:
        pause_at_end = bool(prefs.get("pause_at_end", False))
    try:
        presets = list(editor.speed_presets_pref())
    except Exception:
        presets = [0.5, 1.0, 1.5, 2.0]
    try:
        volume = int(editor.video_volume_pref())
    except Exception:
        volume = 100
    return {
        "loop_count": 0 if loop_count is None else int(loop_count),
        "pause_at_end": pause_at_end,
        "speed_presets": presets,
        "volume": volume,
    }


def _read_asr_settings(editor):
    prefs = getattr(editor, "_prefs", {}) or {}
    legacy = _legacy_config()
    if "asr_model" in prefs:
        model = str(prefs.get("asr_model") or "")
    else:
        model = str(legacy.get("asr.local.model", "") or "") if legacy else ""
    if "asr_backend" in prefs:
        backend = str(prefs.get("asr_backend") or "auto")
    else:
        backend = str(legacy.get("asr.local.backend", "auto") or "auto") if legacy else "auto"
    if "asr_language" in prefs:
        language = str(prefs.get("asr_language") or "")
    else:
        language = str(legacy.get("asr.language", "") or "") if legacy else ""
    if backend not in {v for v, _ in ASR_BACKENDS}:
        backend = "auto"
    if language not in {v for v, _ in ASR_LANGUAGES}:
        language = ""
    return model, backend, language


def _read_asr_service_settings(editor):
    prefs = getattr(editor, "_prefs", {}) or {}
    legacy = _legacy_config()

    def pick(pref_key, legacy_key, default=""):
        if pref_key in prefs:
            return str(prefs.get(pref_key) or "")
        if legacy is not None:
            return str(legacy.get(legacy_key, default) or default)
        return default

    base = pick("asr_service_base_url", "asr.base_url",
                "https://api.deepseek.com/v1") or "https://api.deepseek.com/v1"
    key = pick("asr_service_api_key", "asr.api_key", "")
    model = pick("asr_service_model", "asr.model", "whisper-1") or "whisper-1"
    return base, key, model


def _mirror_asr_service_settings(editor, base, key, model):
    legacy = _legacy_config()
    if legacy is None:
        return False
    try:
        legacy.set("asr.base_url", base)
        legacy.set("asr.api_key", key)
        legacy.set("asr.model", model)
        legacy.set("asr.configured", True)
        return True
    except Exception:
        return False


def _read_ocr_settings(editor):
    prefs = getattr(editor, "_prefs", {}) or {}
    try:
        from core import hardsub_ocr
        component = str(hardsub_ocr.component_dir())
        found = hardsub_ocr.find_ffmpeg()
        ffmpeg = str(found) if found else ""
    except Exception:
        component = ""
        ffmpeg = ""
    if "ocr_component_dir" in prefs:
        component = str(prefs.get("ocr_component_dir") or "")
    if "ocr_ffmpeg" in prefs:
        ffmpeg = str(prefs.get("ocr_ffmpeg") or "")
    return component, ffmpeg


def _apply_ocr_settings(editor, component, ffmpeg):
    editor._prefs["ocr_component_dir"] = component
    editor._prefs["ocr_ffmpeg"] = ffmpeg
    editor_prefs.save(editor._prefs)
    try:
        editor._apply_editor_ocr_settings_to_legacy()
        return True
    except Exception:
        return False


def _mirror_asr_settings(editor, model, backend, language):
    legacy = _legacy_config()
    if legacy is None:
        return False
    try:
        legacy.set("asr.local.model", model)
        legacy.set("asr.local.backend", backend)
        legacy.set("asr.language", language)
        return True
    except Exception:
        return False


class SettingsDialog:
    def __init__(self, editor):
        self.editor = editor
        self.win = tk.Toplevel(editor.root)
        self.win.title("设置")
        self.win.transient(editor.root)
        self.win.resizable(False, False)
        self.win.configure(bg=editor_v2_theme.ui_palette(editor.theme_name)["BG"])
        self._closed = False
        self._capture_dialog = None
        self._palette = editor_v2_theme.ui_palette(editor.theme_name)
        p = self._palette
        self.BG = p["BG"]
        self.PANEL = p["PANEL"]
        self.INPUT_BG = p["INPUT_BG"]
        self.BUTTON_BG = p["BUTTON_BG"]
        self.BUTTON_FG = p["BUTTON_FG"]
        self.BUTTON_ACTIVE = p["BUTTON_ACTIVE"]
        self.TEXT = p["TEXT"]
        self.MUTED = p["MUTED"]
        self.ACCENT = p["ACCENT"]
        self.BLUE = p["BLUE"]

        self.theme_var = tk.StringVar(value=str(editor._prefs.get("theme", "system") or "system"))
        self.draft_keymap = KeyMap(editor.keymap.to_dict())
        self._key_labels = {}
        self._asr_settings_dialog = None
        self._ocr_settings_dialog = None
        self._ai_settings_dialog = None
        self._asr_service_dialog = None
        self._lookup_settings_dialog = None
        self._cache_settings_dialog = None
        self._playback_settings_dialog = None
        self.ai_summary_var = tk.StringVar(value="")
        self.lookup_summary_var = tk.StringVar(value="")
        self.playback_summary_var = tk.StringVar(value="")
        self.asr_summary_var = tk.StringVar(value="")
        self.asr_service_summary_var = tk.StringVar(value="")
        self.ocr_summary_var = tk.StringVar(value="")
        self._refresh_ai_summary()
        self._refresh_lookup_summary()
        self._refresh_playback_summary()
        self._refresh_asr_summary()
        self._refresh_asr_service_summary()
        self._refresh_ocr_summary()

        self._build_ui()
        self.win.protocol("WM_DELETE_WINDOW", self.cancel)
        self.win.bind("<Escape>", lambda _event: self.cancel())
        self._center()
        try:
            self.win.grab_set()
            self.win.focus_force()
        except tk.TclError:
            pass

    def _build_ui(self):
        self._settings_canvas = tk.Canvas(
            self.win, bg=self.BG, highlightthickness=0, bd=0)
        self._settings_scroll = ttk.Scrollbar(
            self.win, orient="vertical", command=self._settings_canvas.yview)
        self._settings_canvas.configure(yscrollcommand=self._settings_scroll.set)
        self._settings_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._settings_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        outer = tk.Frame(self._settings_canvas, bg=self.BG, padx=18, pady=14)
        self._settings_window_id = self._settings_canvas.create_window(
            (0, 0), window=outer, anchor="nw")
        outer.bind(
            "<Configure>",
            lambda _e: self._settings_canvas.configure(
                scrollregion=self._settings_canvas.bbox("all")),
        )
        self.win.bind(
            "<MouseWheel>", self._on_settings_mousewheel, add="+")

        tk.Label(outer, text="设置", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 13, "bold")).pack(anchor="w")
        tk.Label(outer, text="外观、快捷键、AI 和识别组件；快捷键保存后立即生效，主题重启后生效。",
                 bg=self.BG, fg=self.MUTED, font=(FONT, 9)).pack(anchor="w", pady=(3, 12))

        self._section(outer, "外观")
        theme_box = tk.Frame(outer, bg=self.BG)
        theme_box.pack(fill=tk.X, padx=(2, 0), pady=(0, 12))
        system_now = "浅色" if editor_v2_theme.system_theme() == "light" else "深色"
        for value, label in (
            ("system", f"跟随系统（当前：{system_now}）"),
            ("light", "浅色"),
            ("dark", "深色"),
        ):
            tk.Radiobutton(
                theme_box, text=label, value=value, variable=self.theme_var,
                bg=self.BG, fg=self.TEXT, activebackground=self.BG,
                activeforeground=self.TEXT, selectcolor=self.INPUT_BG,
                highlightthickness=0, font=(FONT, 9), anchor="w",
            ).pack(anchor="w", pady=2)

        self._section(outer, "AI 助手")
        ai_row = tk.Frame(outer, bg=self.BG)
        ai_row.pack(fill=tk.X, pady=(0, 10))
        tk.Label(ai_row, textvariable=self.ai_summary_var, bg=self.BG,
                 fg=self.MUTED, font=(FONT, 9)).pack(side=tk.LEFT)
        self._button(ai_row, "AI 设置…", self._open_ai_settings,
                     width=14).pack(side=tk.RIGHT)

        self._section(outer, "查词与单词本")
        lookup_row = tk.Frame(outer, bg=self.BG)
        lookup_row.pack(fill=tk.X, pady=(0, 10))
        tk.Label(lookup_row, textvariable=self.lookup_summary_var, bg=self.BG,
                 fg=self.MUTED, font=(FONT, 9)).pack(side=tk.LEFT)
        self._button(lookup_row, "查词与单词本…", self._open_lookup_settings,
                     width=17).pack(side=tk.RIGHT)

        self._section(outer, "播放")
        play_row = tk.Frame(outer, bg=self.BG)
        play_row.pack(fill=tk.X, pady=(0, 10))
        tk.Label(play_row, textvariable=self.playback_summary_var, bg=self.BG,
                 fg=self.MUTED, font=(FONT, 9)).pack(side=tk.LEFT)
        self._button(play_row, "播放设置…", self._open_playback_settings,
                     width=14).pack(side=tk.RIGHT)

        self._section(outer, "播放快捷键")
        keys_box = tk.Frame(outer, bg=self.BG)
        keys_box.pack(fill=tk.X, pady=(0, 10))
        for aid in self.editor.KEYMAP_ACTIONS:
            row = tk.Frame(keys_box, bg=self.PANEL, padx=10, pady=6)
            row.pack(fill=tk.X, pady=2)
            tk.Label(row, text=self.draft_keymap.label(aid), bg=self.PANEL,
                     fg=self.TEXT, font=(FONT, 9)).pack(side=tk.LEFT)
            val = tk.Label(row, text=self.draft_keymap.display(aid), bg=self.PANEL,
                           fg=self.ACCENT, font=(FONT, 10, "bold"))
            val.pack(side=tk.LEFT, padx=(14, 0))
            self._key_labels[aid] = val
            self._button(row, "默认", lambda a=aid: self._reset_key(a), width=6).pack(
                side=tk.RIGHT)
            self._button(row, "修改…", lambda a=aid: self._capture(a), width=6).pack(
                side=tk.RIGHT, padx=(0, 6))

        tk.Label(
            outer,
            text="箭头快退/快进 2 秒以及保存、撤销、查找等固定键不在自定义范围内。",
            bg=self.BG, fg=self.MUTED, font=(FONT, 8),
        ).pack(anchor="w", pady=(0, 10))

        self._section(outer, "语音识别")
        asr_row = tk.Frame(outer, bg=self.BG)
        asr_row.pack(fill=tk.X, pady=(0, 10))
        tk.Label(asr_row, textvariable=self.asr_summary_var, bg=self.BG,
                 fg=self.MUTED, font=(FONT, 9)).pack(side=tk.LEFT)
        self._button(asr_row, "本地模型设置…", self._open_asr_settings,
                     width=15).pack(side=tk.RIGHT)
        asr_service_row = tk.Frame(outer, bg=self.BG)
        asr_service_row.pack(fill=tk.X, pady=(0, 10))
        tk.Label(asr_service_row, textvariable=self.asr_service_summary_var, bg=self.BG,
                 fg=self.MUTED, font=(FONT, 9)).pack(side=tk.LEFT)
        self._button(asr_service_row, "识别服务设置…", self._open_asr_service_settings,
                     width=15).pack(side=tk.RIGHT)

        self._section(outer, "硬字幕 OCR")
        ocr_row = tk.Frame(outer, bg=self.BG)
        ocr_row.pack(fill=tk.X, pady=(0, 10))
        tk.Label(ocr_row, textvariable=self.ocr_summary_var, bg=self.BG,
                 fg=self.MUTED, font=(FONT, 9)).pack(side=tk.LEFT)
        self._button(ocr_row, "组件与路径设置…", self._open_ocr_settings,
                     width=17).pack(side=tk.RIGHT)

        self._section(outer, "缓存管理")
        cache_row = tk.Frame(outer, bg=self.BG)
        cache_row.pack(fill=tk.X, pady=(0, 10))
        tk.Label(cache_row, text="清理应用缓存和日志；保留词典、项目、提示词和登录状态",
                 bg=self.BG, fg=self.MUTED, font=(FONT, 9)).pack(side=tk.LEFT)
        self._button(cache_row, "缓存管理…", self._open_cache_settings,
                     width=14).pack(side=tk.RIGHT)

        bottom = tk.Frame(outer, bg=self.BG)
        bottom.pack(fill=tk.X, pady=(6, 0))
        self._button(bottom, "全部恢复默认", self._reset_all, width=12).pack(side=tk.LEFT)
        self._button(bottom, "取消", self.cancel, width=8).pack(side=tk.RIGHT)
        save = tk.Button(
            bottom, text="保存", command=self._save, bg=self.BLUE, fg="#ffffff",
            activebackground="#1f4fa8", activeforeground="#ffffff",
            relief="flat", bd=0, highlightthickness=0, padx=16, pady=5,
            cursor="hand2", font=(FONT, 9, "bold"),
        )
        save.pack(side=tk.RIGHT, padx=(0, 6))
        bottom.bind("<Return>", lambda _event: self._save())
        outer.update_idletasks()
        content_width = max(outer.winfo_reqwidth(), 560)
        content_height = outer.winfo_reqheight()
        max_height = max(360, min(840, self.win.winfo_screenheight() - 150))
        self._settings_canvas.configure(
            width=content_width,
            height=min(content_height, max_height),
            scrollregion=(0, 0, content_width, content_height),
        )

    def _on_settings_mousewheel(self, event):
        try:
            self._settings_canvas.yview_scroll(
                int(-event.delta / 120), "units")
        except (tk.TclError, AttributeError):
            pass

    def _section(self, parent, text):
        tk.Label(parent, text=text, bg=self.BG, fg=self.TEXT,
                 font=(FONT, 10, "bold")).pack(anchor="w", pady=(2, 4))

    def _button(self, parent, text, command, width=None):
        button = tk.Button(
            parent, text=text, command=command, bg=self.BUTTON_BG, fg=self.BUTTON_FG,
            activebackground=self.BUTTON_ACTIVE, activeforeground=self.TEXT,
            relief="flat", bd=0, highlightthickness=0, padx=10, pady=4,
            cursor="hand2", font=(FONT, 9),
        )
        if width is not None:
            button.configure(width=width)
        return button

    def _center(self):
        try:
            self.win.update_idletasks()
            w = max(self.win.winfo_reqwidth(), 520)
            h = self.win.winfo_reqheight()
            root = self.editor.root
            x = root.winfo_rootx() + max(0, (root.winfo_width() - w) // 2)
            y = root.winfo_rooty() + max(0, (root.winfo_height() - h) // 3)
            self.win.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            self.win.geometry("540x390")

    def _refresh_key_labels(self):
        for aid, label in self._key_labels.items():
            try:
                label.configure(text=self.draft_keymap.display(aid))
            except tk.TclError:
                pass

    def _refresh_asr_summary(self):
        model, _backend, _language = _read_asr_settings(self.editor)
        if model:
            text = "本地模型：" + Path(model).name
        else:
            text = "本地模型：未选择"
        try:
            self.asr_summary_var.set(text)
        except tk.TclError:
            pass

    def _refresh_asr_service_summary(self):
        base, key, model = _read_asr_service_settings(self.editor)
        try:
            self.asr_service_summary_var.set(
                f"识别服务：{'已配置' if key else '未配置'} · {model}")
        except tk.TclError:
            pass

    def _open_asr_service_settings(self):
        if self._asr_service_dialog is not None:
            try:
                if self._asr_service_dialog.win.winfo_exists():
                    self._asr_service_dialog.win.lift()
                    return
            except tk.TclError:
                pass
        self._asr_service_dialog = AsrServiceDialog(self)

    def _open_asr_settings(self):
        if self._asr_settings_dialog is not None:
            try:
                if self._asr_settings_dialog.win.winfo_exists():
                    self._asr_settings_dialog.win.lift()
                    return
            except tk.TclError:
                pass
        self._asr_settings_dialog = AsrLocalModelDialog(self)

    def _refresh_ai_summary(self):
        key, base, model, _no_thinking, *_rest = _read_ai_settings(self.editor)
        text = f"API：{'已配置' if key else '未配置'} · 模型：{model}"
        try:
            self.ai_summary_var.set(text)
        except tk.TclError:
            pass

    def _open_ai_settings(self):
        if self._ai_settings_dialog is not None:
            try:
                if self._ai_settings_dialog.win.winfo_exists():
                    self._ai_settings_dialog.win.lift()
                    return
            except tk.TclError:
                pass
        self._ai_settings_dialog = AiSettingsDialog(self)

    def _refresh_lookup_summary(self):
        values = _read_lookup_settings(self.editor)
        state = "自动保存" if values.get("wordbook_auto") else "手动保存"
        text = f"查词助手：已内嵌 · 单词本：{state}"
        try:
            self.lookup_summary_var.set(text)
        except tk.TclError:
            pass

    def _open_lookup_settings(self):
        if self._lookup_settings_dialog is not None:
            try:
                if self._lookup_settings_dialog.win.winfo_exists():
                    self._lookup_settings_dialog.win.lift()
                    return
            except tk.TclError:
                pass
        self._lookup_settings_dialog = LookupSettingsDialog(self)

    def _refresh_playback_summary(self):
        values = _read_playback_settings(self.editor)
        loop = values.get("loop_count") or 0
        loop_text = "∞" if loop == 0 else str(loop)
        text = f"字幕行循环：{loop_text} 遍 · 当前视频音量：{values.get('volume')}%"
        try:
            self.playback_summary_var.set(text)
        except tk.TclError:
            pass

    def _open_playback_settings(self):
        if self._playback_settings_dialog is not None:
            try:
                if self._playback_settings_dialog.win.winfo_exists():
                    self._playback_settings_dialog.win.lift()
                    return
            except tk.TclError:
                pass
        self._playback_settings_dialog = PlaybackSettingsDialog(self)

    def _open_cache_settings(self):
        if self._cache_settings_dialog is not None:
            try:
                if self._cache_settings_dialog.win.winfo_exists():
                    self._cache_settings_dialog.win.lift()
                    return
            except tk.TclError:
                pass
        self._cache_settings_dialog = CacheSettingsDialog(self)

    def _refresh_ocr_summary(self):
        component, ffmpeg = _read_ocr_settings(self.editor)
        if component:
            name = Path(component).name or component
            text = f"OCR 组件：{name}"
        else:
            text = "OCR 组件：默认/未设置"
        try:
            self.ocr_summary_var.set(text)
        except tk.TclError:
            pass

    def _open_ocr_settings(self):
        if self._ocr_settings_dialog is not None:
            try:
                if self._ocr_settings_dialog.win.winfo_exists():
                    self._ocr_settings_dialog.win.lift()
                    return
            except tk.TclError:
                pass
        self._ocr_settings_dialog = OcrSettingsDialog(self)

    def _capture(self, aid):
        if self._capture_dialog is not None:
            try:
                if self._capture_dialog.win.winfo_exists():
                    self._capture_dialog.win.lift()
                    return
            except tk.TclError:
                pass
        self._capture_dialog = CaptureKeyDialog(self, aid)

    def assign_key(self, aid, spec):
        err = self.draft_keymap.conflict(aid, spec)
        if err:
            return False, err
        if self.editor.extra_reserved_hit(spec):
            return False, "这个键已经被固定功能占用"
        self.draft_keymap.set(aid, spec)
        self._refresh_key_labels()
        return True, ""

    def _reset_key(self, aid):
        self.draft_keymap.reset(aid)
        self._refresh_key_labels()

    def _reset_all(self):
        for aid in self.editor.KEYMAP_ACTIONS:
            self.draft_keymap.reset(aid)
        self._refresh_key_labels()

    def _save(self):
        old_theme = str(self.editor._prefs.get("theme", "system") or "system")
        new_theme = str(self.theme_var.get() or "system")
        self.editor._prefs["theme"] = new_theme
        self.editor._prefs["keymap"] = self.draft_keymap.to_dict()
        editor_prefs.save(self.editor._prefs)
        self.editor.keymap = self.draft_keymap
        try:
            self.editor._bind_keymap_keys()
        except Exception:
            pass
        theme_changed = old_theme != new_theme
        self._close()
        try:
            self.editor._set_list_hint("设置已保存")
        except Exception:
            pass
        if theme_changed:
            messagebox.showinfo(
                "主题", "主题设置已保存，重启编辑器后生效。",
                parent=self.editor.root,
            )

    def cancel(self):
        self._close()

    def _close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        try:
            if getattr(self.editor, "_settings_dialog", None) is self:
                self.editor._settings_dialog = None
        except Exception:
            pass


class CaptureKeyDialog:
    def __init__(self, settings, aid):
        self.settings = settings
        self.editor = settings.editor
        self.aid = aid
        self.win = tk.Toplevel(settings.win)
        self.win.title("修改快捷键")
        self.win.transient(settings.win)
        self.win.resizable(False, False)
        self.win.configure(bg=settings.BG)
        self._closed = False

        outer = tk.Frame(self.win, bg=settings.BG, padx=16, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)
        tk.Label(outer, text=f"为「{settings.draft_keymap.label(aid)}」设置新快捷键",
                 bg=settings.BG, fg=settings.TEXT, font=(FONT, 11, "bold")).pack(anchor="w")
        tk.Label(outer, text="请按下新快捷键。Esc 取消；Ctrl/Alt 组合键全局生效，"
                             "单键只在波形画布获得焦点时生效。",
                 bg=settings.BG, fg=settings.MUTED, font=(FONT, 9),
                 wraplength=400, justify="left").pack(anchor="w", pady=(6, 8))
        self.key_lbl = tk.Label(outer, text="…", bg=settings.BG, fg=settings.ACCENT,
                                font=("Consolas", 16, "bold"))
        self.key_lbl.pack(anchor="w", pady=(0, 4))
        self.msg = tk.Label(outer, text="", bg=settings.BG, fg=settings.MUTED,
                            wraplength=400, justify="left", font=(FONT, 9))
        self.msg.pack(anchor="w")
        settings._button(outer, "取消", self.close, width=8).pack(anchor="e", pady=(10, 0))

        self._probe = tk.Label(self.win, text="", bg=settings.BG, takefocus=True)
        self._probe.place(x=0, y=0, width=1, height=1)
        self.win.bind("<KeyPress>", self._on_key)
        self.win.protocol("WM_DELETE_WINDOW", self.close)

        self.win.update_idletasks()
        w, h = max(self.win.winfo_reqwidth(), 440), self.win.winfo_reqheight()
        try:
            x = settings.win.winfo_rootx() + max(0, (settings.win.winfo_width() - w) // 2)
            y = settings.win.winfo_rooty() + 80
            self.win.geometry(f"{w}x{h}+{x}+{y}")
            self.win.grab_set()
        except tk.TclError:
            pass
        try:
            self.win.lift()
            self.win.focus_force()
            self._probe.focus_set()
        except tk.TclError:
            pass

    def _on_key(self, event):
        if event.keysym == "Escape":
            self.close()
            return "break"
        if event.keysym in MODIFIER_KEYSYMS:
            mods = []
            state = int(getattr(event, "state", 0) or 0)
            if state & 0x4:
                mods.append("Ctrl")
            if state & 0x1:
                mods.append("Shift")
            if state & 0x8 or state & 0x20000:
                mods.append("Alt")
            self.key_lbl.configure(text="+".join(mods) + "+…" if mods else "…")
            return "break"
        spec, err = spec_from_event(event)
        if err:
            self.msg.configure(text=err)
            return "break"
        self.key_lbl.configure(text=display_spec(spec))
        ok, msg = self.settings.assign_key(self.aid, spec)
        if not ok:
            self.msg.configure(text=msg)
            return "break"
        self.close()
        return "break"

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        try:
            if self.settings._capture_dialog is self:
                self.settings._capture_dialog = None
            if self.settings.win.winfo_exists():
                self.settings.win.grab_set()
        except tk.TclError:
            pass


class AsrLocalModelDialog:
    """Select the local GGUF model used by whole-video speech recognition."""

    def __init__(self, settings):
        self.settings = settings
        self.editor = settings.editor
        p = settings._palette
        self.BG = p["BG"]
        self.PANEL = p["PANEL"]
        self.INPUT_BG = p["INPUT_BG"]
        self.TEXT = p["TEXT"]
        self.MUTED = p["MUTED"]
        self.ACCENT = p["ACCENT"]
        self.BLUE = p["BLUE"]
        self._closed = False

        model, backend, language = _read_asr_settings(self.editor)
        self.model_var = tk.StringVar(value=model)
        self.backend_var = tk.StringVar(value=dict(ASR_BACKENDS).get(backend, "自动"))
        self.language_var = tk.StringVar(value=dict(ASR_LANGUAGES).get(language, "自动选择"))
        self._backend_labels = [label for _value, label in ASR_BACKENDS]
        self._language_labels = [label for _value, label in ASR_LANGUAGES]
        self._old_model = model
        self._old_backend = backend
        self._old_language = language

        self.win = tk.Toplevel(settings.win)
        self.win.title("本地语音识别")
        self.win.transient(settings.win)
        self.win.resizable(False, False)
        self.win.configure(bg=self.BG)

        outer = tk.Frame(self.win, bg=self.BG, padx=16, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)
        tk.Label(outer, text="本地语音识别", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tk.Label(
            outer,
            text="整片语音识别使用 Cohere 的 *.gguf 模型。配置保存在新编辑器偏好，"
                 "并同步到旧共享配置以兼容现有识别实现。",
            bg=self.BG, fg=self.MUTED, font=(FONT, 9),
            wraplength=580, justify="left",
        ).pack(anchor="w", pady=(4, 10))

        style = ttk.Style(self.win)
        style.configure(
            "Settings.TCombobox",
            fieldbackground=self.INPUT_BG, background=self.settings.BUTTON_BG,
            foreground=self.TEXT, arrowcolor=self.TEXT,
            bordercolor=p["BORDER"], lightcolor=p["BORDER"],
            darkcolor=p["BORDER"], selectbackground=self.INPUT_BG,
            selectforeground=self.TEXT, padding=(6, 3),
        )
        style.map(
            "Settings.TCombobox",
            fieldbackground=[("readonly", self.INPUT_BG)],
            foreground=[("readonly", self.TEXT)],
            background=[("active", self.settings.BUTTON_ACTIVE)],
            selectbackground=[("readonly", self.INPUT_BG)],
            selectforeground=[("readonly", self.TEXT)],
        )
        for pattern, value in (
            ("*TCombobox*Listbox.background", self.settings.BUTTON_BG),
            ("*TCombobox*Listbox.foreground", self.TEXT),
            ("*TCombobox*Listbox.selectBackground", self.BLUE),
            ("*TCombobox*Listbox.selectForeground", "#ffffff"),
        ):
            try:
                self.win.option_add(pattern, value, "interactive")
            except tk.TclError:
                pass

        form = tk.Frame(outer, bg=self.BG)
        form.pack(fill=tk.X)
        tk.Label(form, text="模型文件", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).grid(row=0, column=0, sticky="w", pady=4)
        entry = tk.Entry(
            form, textvariable=self.model_var, bg=self.INPUT_BG, fg=self.TEXT,
            insertbackground=self.TEXT, relief="flat", highlightthickness=1,
            highlightbackground=p["BORDER"], highlightcolor=self.ACCENT,
            font=(FONT, 9), width=44,
        )
        entry.grid(row=0, column=1, sticky="ew", padx=(10, 6), pady=4)
        settings._button(form, "浏览…", self._browse, width=6).grid(
            row=0, column=2, sticky="e", pady=4)
        tk.Label(form, text="后端", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).grid(row=1, column=0, sticky="w", pady=4)
        ttk.Combobox(
            form, textvariable=self.backend_var, values=self._backend_labels,
            state="readonly", style="Settings.TCombobox", width=18,
            font=(FONT, 9),
        ).grid(row=1, column=1, sticky="w", padx=(10, 6), pady=4)
        tk.Label(form, text="语言", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).grid(row=2, column=0, sticky="w", pady=4)
        ttk.Combobox(
            form, textvariable=self.language_var, values=self._language_labels,
            state="readonly", style="Settings.TCombobox", width=18,
            font=(FONT, 9),
        ).grid(row=2, column=1, sticky="w", padx=(10, 6), pady=4)
        form.grid_columnconfigure(1, weight=1)

        tk.Label(
            outer,
            text="模型路径为空时，整片识别会提示未配置；完成后可在新设置中更换。",
            bg=self.BG, fg=self.MUTED, font=(FONT, 8),
        ).pack(anchor="w", pady=(8, 10))

        bottom = tk.Frame(outer, bg=self.BG)
        bottom.pack(fill=tk.X)
        settings._button(bottom, "取消", self.close, width=8).pack(side=tk.RIGHT)
        save = tk.Button(
            bottom, text="保存", command=self._save, bg=self.BLUE, fg="#ffffff",
            activebackground="#1f4fa8", activeforeground="#ffffff",
            relief="flat", bd=0, highlightthickness=0, padx=16, pady=5,
            cursor="hand2", font=(FONT, 9, "bold"),
        )
        save.pack(side=tk.RIGHT, padx=(0, 6))

        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda _event: self.close())
        self.win.update_idletasks()
        w = max(self.win.winfo_reqwidth(), 620)
        h = self.win.winfo_reqheight()
        try:
            parent = settings.win
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
            self.win.geometry(f"{w}x{h}+{x}+{y}")
        except tk.TclError:
            pass
        try:
            self.win.grab_set()
            self.win.lift()
            self.win.focus_force()
            entry.focus_set()
        except tk.TclError:
            pass

    def _browse(self):
        initial = None
        try:
            from core import cohere_asr
            folder = cohere_asr.models_dir()
            folder.mkdir(parents=True, exist_ok=True)
            initial = str(folder)
        except Exception:
            pass
        path = filedialog.askopenfilename(
            parent=self.win, title="选择本地 ASR 模型",
            initialdir=initial,
            filetypes=[
                ("Cohere 本地模型", "*.gguf"),
                ("所有文件", "*.*"),
            ],
        )
        if path:
            self.model_var.set(path)

    def _save(self):
        raw_model = self.model_var.get().strip()
        model = ""
        if raw_model:
            path = Path(raw_model).expanduser()
            try:
                path = path.resolve()
            except OSError:
                pass
            if not path.is_file():
                messagebox.showwarning(
                    "语音识别", f"模型文件不存在：\n{path}", parent=self.win)
                return
            if path.suffix.lower() != ".gguf":
                messagebox.showwarning(
                    "语音识别", "整片语音识别只支持 Cohere 的 .gguf 模型。",
                    parent=self.win,
                )
                return
            model = str(path)
        backend = dict((label, value) for value, label in ASR_BACKENDS).get(
            self.backend_var.get(), "auto")
        language = dict((label, value) for value, label in ASR_LANGUAGES).get(
            self.language_var.get(), "")
        self.editor._prefs["asr_model"] = model
        self.editor._prefs["asr_backend"] = backend
        self.editor._prefs["asr_language"] = language
        editor_prefs.save(self.editor._prefs)
        mirrored = _mirror_asr_settings(self.editor, model, backend, language)
        if model != self._old_model:
            try:
                from core import cohere_asr
                cohere_asr.unload()
            except Exception:
                pass
        self.settings._refresh_asr_summary()
        self.close()
        try:
            if not mirrored:
                self.editor._set_list_hint(
                    "语音识别模型已保存到新偏好；旧共享配置写入失败", error=True)
        except Exception:
            pass

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        try:
            if self.settings._asr_settings_dialog is self:
                self.settings._asr_settings_dialog = None
            if self.settings.win.winfo_exists():
                self.settings.win.grab_set()
        except tk.TclError:
            pass


class OcrSettingsDialog:
    """Configure the external hard-subtitle OCR component and FFmpeg path."""

    def __init__(self, settings):
        self.settings = settings
        self.editor = settings.editor
        p = settings._palette
        self.BG = p["BG"]
        self.PANEL = p["PANEL"]
        self.INPUT_BG = p["INPUT_BG"]
        self.TEXT = p["TEXT"]
        self.MUTED = p["MUTED"]
        self.ACCENT = p["ACCENT"]
        self.BLUE = p["BLUE"]
        self._closed = False

        component, ffmpeg = _read_ocr_settings(self.editor)
        self.component_var = tk.StringVar(value=component)
        self.ffmpeg_var = tk.StringVar(value=ffmpeg)
        self.status_var = tk.StringVar(value="")

        self.win = tk.Toplevel(settings.win)
        self.win.title("硬字幕 OCR 设置")
        self.win.transient(settings.win)
        self.win.resizable(False, False)
        self.win.configure(bg=self.BG)

        outer = tk.Frame(self.win, bg=self.BG, padx=16, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)
        tk.Label(outer, text="硬字幕 OCR", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tk.Label(
            outer,
            text="OCR 组件和 FFmpeg 都是可选项；未安装时不影响其它字幕编辑功能。"
                 "配置保存在新编辑器偏好，并同步到旧共享配置；FFmpeg 通过环境变量兼容现有 OCR 实现。",
            bg=self.BG, fg=self.MUTED, font=(FONT, 9),
            wraplength=580, justify="left",
        ).pack(anchor="w", pady=(4, 10))

        form = tk.Frame(outer, bg=self.BG)
        form.pack(fill=tk.X)
        tk.Label(form, text="组件目录", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).grid(row=0, column=0, sticky="w", pady=4)
        entry_component = tk.Entry(
            form, textvariable=self.component_var, bg=self.INPUT_BG, fg=self.TEXT,
            insertbackground=self.TEXT, relief="flat", highlightthickness=1,
            highlightbackground=p["BORDER"], highlightcolor=self.ACCENT,
            font=(FONT, 9), width=44,
        )
        entry_component.grid(row=0, column=1, sticky="ew", padx=(10, 6), pady=4)
        settings._button(form, "浏览…", self._browse_component, width=6).grid(
            row=0, column=2, sticky="e", pady=4)
        tk.Label(form, text="FFmpeg", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).grid(row=1, column=0, sticky="w", pady=4)
        entry_ffmpeg = tk.Entry(
            form, textvariable=self.ffmpeg_var, bg=self.INPUT_BG, fg=self.TEXT,
            insertbackground=self.TEXT, relief="flat", highlightthickness=1,
            highlightbackground=p["BORDER"], highlightcolor=self.ACCENT,
            font=(FONT, 9), width=44,
        )
        entry_ffmpeg.grid(row=1, column=1, sticky="ew", padx=(10, 6), pady=4)
        settings._button(form, "浏览…", self._browse_ffmpeg, width=6).grid(
            row=1, column=2, sticky="e", pady=4)
        form.grid_columnconfigure(1, weight=1)

        tk.Label(
            outer,
            text="组件目录留空时使用默认目录；FFmpeg 留空时使用环境变量或 PATH。",
            bg=self.BG, fg=self.MUTED, font=(FONT, 8),
        ).pack(anchor="w", pady=(8, 4))
        tk.Label(outer, textvariable=self.status_var, bg=self.BG, fg=self.ACCENT,
                 font=(FONT, 8), wraplength=580, justify="left").pack(
                     anchor="w", pady=(0, 8))

        bottom = tk.Frame(outer, bg=self.BG)
        bottom.pack(fill=tk.X)
        settings._button(bottom, "重新检查", self._refresh_status, width=9).pack(
            side=tk.LEFT)
        settings._button(bottom, "取消", self.close, width=8).pack(side=tk.RIGHT)
        save = tk.Button(
            bottom, text="保存", command=self._save, bg=self.BLUE, fg="#ffffff",
            activebackground="#1f4fa8", activeforeground="#ffffff",
            relief="flat", bd=0, highlightthickness=0, padx=16, pady=5,
            cursor="hand2", font=(FONT, 9, "bold"),
        )
        save.pack(side=tk.RIGHT, padx=(0, 6))

        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda _event: self.close())
        self.win.update_idletasks()
        w = max(self.win.winfo_reqwidth(), 620)
        h = self.win.winfo_reqheight()
        try:
            parent = settings.win
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
            self.win.geometry(f"{w}x{h}+{x}+{y}")
        except tk.TclError:
            pass
        self._refresh_status()
        try:
            self.win.grab_set()
            self.win.lift()
            self.win.focus_force()
            entry_component.focus_set()
        except tk.TclError:
            pass

    def _browse_component(self):
        initial = self.component_var.get().strip() or None
        folder = filedialog.askdirectory(
            parent=self.win, title="选择硬字幕 OCR 组件目录",
            initialdir=initial if initial and Path(initial).is_dir() else None)
        if folder:
            self.component_var.set(folder)
            self._refresh_status()

    def _browse_ffmpeg(self):
        current = self.ffmpeg_var.get().strip()
        initial = str(Path(current).parent) if current and Path(current).parent.is_dir() else None
        path = filedialog.askopenfilename(
            parent=self.win, title="选择 FFmpeg 可执行文件",
            initialdir=initial,
            filetypes=[("FFmpeg", "ffmpeg.exe ffmpeg"), ("可执行文件", "*.exe"), ("所有文件", "*.*")],
        )
        if path:
            self.ffmpeg_var.set(path)
            self._refresh_status()

    def _refresh_status(self):
        component = self.component_var.get().strip()
        ffmpeg = self.ffmpeg_var.get().strip()
        parts = []
        try:
            from core import hardsub_ocr
            status = hardsub_ocr.component_status(component or None)
            missing = [x for x in status.missing if x != "FFmpeg"]
            if not Path(component).is_dir() if component else not status.directory.is_dir():
                parts.append("组件目录不存在")
            elif missing:
                parts.append("缺少：" + "、".join(missing))
            else:
                parts.append("OCR 组件可用")
        except Exception as exc:
            parts.append(f"组件检查失败：{exc}")
        if ffmpeg:
            ff_path = Path(ffmpeg).expanduser()
            if ff_path.is_file() or (ff_path.is_dir() and any(
                    (ff_path / name).is_file() for name in ("ffmpeg.exe", "ffmpeg", "bin/ffmpeg.exe", "bin/ffmpeg"))):
                parts.append("FFmpeg 路径有效")
            else:
                parts.append("FFmpeg 路径无效")
        else:
            parts.append("FFmpeg 使用环境变量/PATH")
        self.status_var.set("；".join(parts))

    def _save(self):
        component = self.component_var.get().strip()
        ffmpeg = self.ffmpeg_var.get().strip()
        if component and not Path(component).expanduser().is_dir():
            messagebox.showwarning(
                "硬字幕 OCR", f"组件目录不存在：\n{component}", parent=self.win)
            return
        if ffmpeg:
            path = Path(ffmpeg).expanduser()
            if not (path.is_file() or path.is_dir()):
                messagebox.showwarning(
                "硬字幕 OCR", f"FFmpeg 路径不存在：\n{ffmpeg}", parent=self.win)
                return
        if component:
            component = str(Path(component).expanduser().resolve())
        if ffmpeg:
            ffmpeg = str(Path(ffmpeg).expanduser().resolve())
        applied = _apply_ocr_settings(self.editor, component, ffmpeg)
        self.settings._refresh_ocr_summary()
        try:
            self.settings._refresh_asr_summary()
        except Exception:
            pass
        self.close()
        try:
            if not applied:
                self.editor._set_list_hint("OCR 设置已保存，但旧共享配置同步失败", error=True)
        except Exception:
            pass

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        try:
            if self.settings._ocr_settings_dialog is self:
                self.settings._ocr_settings_dialog = None
            if self.settings.win.winfo_exists():
                self.settings.win.grab_set()
        except tk.TclError:
            pass


class AiSettingsDialog:
    """Basic AI endpoint settings for proofreading, translation and lookup AI."""

    def __init__(self, settings):
        self.settings = settings
        self.editor = settings.editor
        p = settings._palette
        self.BG = p["BG"]
        self.INPUT_BG = p["INPUT_BG"]
        self.TEXT = p["TEXT"]
        self.MUTED = p["MUTED"]
        self.BLUE = p["BLUE"]
        self._closed = False

        (key, base, model, no_thinking, history_rounds, temperature,
         font_size, web_search, auto_ask, system_prompt) = _read_ai_settings(
            self.editor)
        self.key_var = tk.StringVar(value=key)
        self.base_var = tk.StringVar(value=base)
        self.model_var = tk.StringVar(value=model)
        self.no_thinking_var = tk.BooleanVar(value=bool(no_thinking))
        self.history_var = tk.StringVar(value=str(history_rounds))
        self.temp_var = tk.StringVar(
            value="" if temperature is None else f"{temperature:g}")
        self.font_var = tk.StringVar(value=str(font_size))
        self.web_var = tk.BooleanVar(value=bool(web_search))
        self.auto_ask_var = tk.BooleanVar(value=bool(auto_ask))

        self.win = tk.Toplevel(settings.win)
        self.win.title("AI 设置")
        self.win.transient(settings.win)
        self.win.resizable(False, False)
        self.win.configure(bg=self.BG)

        outer = tk.Frame(self.win, bg=self.BG, padx=16, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)
        tk.Label(outer, text="AI 设置", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tk.Label(
            outer,
            text="用于 AI 校对、AI 翻译、查词助手和网页 AI 里的 AI 请求。\n"
                 "配置保存在新编辑器偏好，并同步到旧共享配置。",
            bg=self.BG, fg=self.MUTED, font=(FONT, 9),
            wraplength=580, justify="left",
        ).pack(anchor="w", pady=(4, 10))

        form = tk.Frame(outer, bg=self.BG)
        form.pack(fill=tk.X)

        def add_field(row, label, variable, show=None):
            tk.Label(form, text=label, bg=self.BG, fg=self.TEXT,
                     font=(FONT, 9)).grid(row=row, column=0, sticky="w", pady=4)
            entry = tk.Entry(
                form, textvariable=variable, show=show or "",
                bg=self.INPUT_BG, fg=self.TEXT, insertbackground=self.TEXT,
                relief="flat", highlightthickness=1,
                highlightbackground=p["BORDER"], highlightcolor=p["ACCENT"],
                font=(FONT, 9), width=48,
            )
            entry.grid(row=row, column=1, sticky="ew", padx=(10, 0), pady=4)
            return entry

        add_field(0, "API Key", self.key_var, show="*")
        add_field(1, "Base URL", self.base_var)
        add_field(2, "模型", self.model_var)

        checks = tk.Frame(form, bg=self.BG)
        checks.grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 0))
        for label, variable in (
            ("关闭思考模式（部分模型不支持思考参数时使用）", self.no_thinking_var),
            ("联网搜索（按次收费）", self.web_var),
            ("自动问 AI", self.auto_ask_var),
        ):
            tk.Checkbutton(
                checks, text=label, variable=variable, bg=self.BG, fg=self.TEXT,
                activebackground=self.BG, activeforeground=self.TEXT,
                selectcolor=self.INPUT_BG, highlightthickness=0,
                font=(FONT, 9),
            ).pack(anchor="w")

        def add_spin(row, label, variable, start, end, increment=1):
            tk.Label(form, text=label, bg=self.BG, fg=self.TEXT,
                     font=(FONT, 9)).grid(row=row, column=0, sticky="w", pady=4)
            spin = tk.Spinbox(
                form, textvariable=variable, from_=start, to=end,
                increment=increment, width=8, bg=self.INPUT_BG, fg=self.TEXT,
                insertbackground=self.TEXT, relief="flat", highlightthickness=1,
                highlightbackground=p["BORDER"], highlightcolor=p["ACCENT"],
                font=(FONT, 9),
            )
            spin.grid(row=row, column=1, sticky="w", padx=(10, 0), pady=4)
            return spin

        add_spin(4, "上下文轮数", self.history_var, 0, 50)
        tk.Label(form, text="温度", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).grid(row=5, column=0, sticky="w", pady=4)
        tk.Entry(
            form, textvariable=self.temp_var, bg=self.INPUT_BG, fg=self.TEXT,
            insertbackground=self.TEXT, relief="flat", highlightthickness=1,
            highlightbackground=p["BORDER"], highlightcolor=p["ACCENT"],
            font=(FONT, 9), width=10,
        ).grid(row=5, column=1, sticky="w", padx=(10, 0), pady=4)
        tk.Label(form, text="（0–2；留空使用模型默认）", bg=self.BG, fg=self.MUTED,
                 font=(FONT, 8)).grid(row=5, column=2, sticky="w", padx=(6, 0))
        add_spin(6, "AI 字号", self.font_var, 10, 24)
        tk.Label(form, text="系统提示词", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).grid(row=7, column=0, sticky="nw", pady=4)
        self.system_text = tk.Text(
            form, width=60, height=5, wrap="word", undo=True,
            bg=self.INPUT_BG, fg=self.TEXT, insertbackground=self.TEXT,
            relief="flat", highlightthickness=1,
            highlightbackground=p["BORDER"], highlightcolor=p["ACCENT"],
            font=(FONT, 9),
        )
        self.system_text.insert("1.0", str(system_prompt or ""))
        self.system_text.grid(row=7, column=1, columnspan=2, sticky="ew",
                              padx=(10, 0), pady=4)
        form.grid_columnconfigure(1, weight=1)

        prompt_bar = tk.Frame(outer, bg=self.BG)
        prompt_bar.pack(fill=tk.X, pady=(6, 0))
        settings._button(
            prompt_bar, "恢复默认提示词", self._restore_default_prompt,
            width=16,
        ).pack(side=tk.LEFT)
        settings._button(
            prompt_bar, "AI 术语库…", self._open_glossary,
            width=12,
        ).pack(side=tk.LEFT, padx=(6, 0))

        bottom = tk.Frame(outer, bg=self.BG)
        bottom.pack(fill=tk.X, pady=(14, 0))
        settings._button(bottom, "取消", self.close, width=8).pack(side=tk.RIGHT)
        save = tk.Button(
            bottom, text="保存", command=self._save, bg=self.BLUE, fg="#ffffff",
            activebackground="#1f4fa8", activeforeground="#ffffff",
            relief="flat", bd=0, highlightthickness=0, padx=16, pady=5,
            cursor="hand2", font=(FONT, 9, "bold"),
        )
        save.pack(side=tk.RIGHT, padx=(0, 6))

        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda _event: self.close())
        self.win.update_idletasks()
        w = max(self.win.winfo_reqwidth(), 620)
        h = self.win.winfo_reqheight()
        try:
            parent = settings.win
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
            self.win.geometry(f"{w}x{h}+{x}+{y}")
        except tk.TclError:
            pass
        try:
            self.win.grab_set()
            self.win.lift()
            self.win.focus_force()
        except tk.TclError:
            pass

    def _restore_default_prompt(self):
        try:
            self.system_text.delete("1.0", "end")
            self.system_text.insert("1.0", DEFAULT_SYSTEM_PROMPT)
        except tk.TclError:
            pass

    def _open_glossary(self):
        try:
            from ui.editor.glossary_dialog import GlossaryDialog
            GlossaryDialog(self.win, on_saved=lambda: None)
        except Exception as exc:
            messagebox.showerror("AI 术语库", str(exc), parent=self.win)

    def _save(self):
        key = self.key_var.get().strip()
        base = self.base_var.get().strip() or DEFAULT_BASE_URL
        model = self.model_var.get().strip() or DEFAULT_MODEL
        no_thinking = bool(self.no_thinking_var.get())
        try:
            history_rounds = int(float(self.history_var.get().strip()))
        except (TypeError, ValueError):
            messagebox.showwarning("AI 设置", "上下文轮数需要是 0–50 的整数。", parent=self.win)
            return
        if not (0 <= history_rounds <= 50):
            messagebox.showwarning("AI 设置", "上下文轮数需要是 0–50 的整数。", parent=self.win)
            return
        temp_raw = self.temp_var.get().strip()
        temperature = None
        if temp_raw:
            try:
                temperature = float(temp_raw)
            except ValueError:
                messagebox.showwarning("AI 设置", "温度需要是 0–2 的数字，或留空。", parent=self.win)
                return
            if not (0.0 <= temperature <= 2.0):
                messagebox.showwarning("AI 设置", "温度需要是 0–2 的数字，或留空。", parent=self.win)
                return
        try:
            font_size = int(float(self.font_var.get().strip()))
        except (TypeError, ValueError):
            messagebox.showwarning("AI 设置", "AI 字号需要是 10–24 的整数。", parent=self.win)
            return
        if not (10 <= font_size <= 24):
            messagebox.showwarning("AI 设置", "AI 字号需要是 10–24 的整数。", parent=self.win)
            return
        web_search = bool(self.web_var.get())
        auto_ask = bool(self.auto_ask_var.get())
        system_prompt = self.system_text.get("1.0", "end-1c").strip()
        self.editor._prefs["ai_api_key"] = key
        self.editor._prefs["ai_base_url"] = base
        self.editor._prefs["ai_model"] = model
        self.editor._prefs["ai_no_thinking"] = no_thinking
        self.editor._prefs["ai_history_rounds"] = history_rounds
        self.editor._prefs["ai_temperature"] = "" if temperature is None else temperature
        self.editor._prefs["ai_font_size"] = font_size
        self.editor._prefs["ai_web_search"] = web_search
        self.editor._prefs["ai_auto_ask"] = auto_ask
        self.editor._prefs["ai_system_prompt"] = system_prompt
        editor_prefs.save(self.editor._prefs)
        mirrored = _mirror_ai_settings(
            self.editor, key, base, model, no_thinking,
            history_rounds, temperature, font_size, web_search, auto_ask,
            system_prompt,
        )
        self.settings._refresh_ai_summary()
        self.close()
        try:
            if not mirrored:
                self.editor._set_list_hint(
                    "AI 设置已保存到新偏好；旧共享配置写入失败", error=True)
        except Exception:
            pass

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        try:
            if self.settings._ai_settings_dialog is self:
                self.settings._ai_settings_dialog = None
            if self.settings.win.winfo_exists():
                self.settings.win.grab_set()
        except tk.TclError:
            pass


class AsrServiceDialog:
    """API/base/model settings for row ASR via the shared core.asr module."""

    def __init__(self, settings):
        self.settings = settings
        self.editor = settings.editor
        p = settings._palette
        self.BG = p["BG"]
        self.INPUT_BG = p["INPUT_BG"]
        self.TEXT = p["TEXT"]
        self.MUTED = p["MUTED"]
        self.BLUE = p["BLUE"]
        self._closed = False

        base, key, model = _read_asr_service_settings(self.editor)
        self.base_var = tk.StringVar(value=base)
        self.key_var = tk.StringVar(value=key)
        self.model_var = tk.StringVar(value=model)

        self.win = tk.Toplevel(settings.win)
        self.win.title("语音识别服务设置")
        self.win.transient(settings.win)
        self.win.resizable(False, False)
        self.win.configure(bg=self.BG)

        outer = tk.Frame(self.win, bg=self.BG, padx=16, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)
        tk.Label(outer, text="语音识别服务设置", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tk.Label(
            outer,
            text="用于“识别选中行…”。本地 Whisper 服务可填 http://127.0.0.1:8086/v1；"
                 "DeepSeek/OpenAI 兼容服务填写对应 Base URL、API Key 和模型。整片 Cohere 识别仍使用“本地模型设置”。",
            bg=self.BG, fg=self.MUTED, font=(FONT, 9),
            wraplength=580, justify="left",
        ).pack(anchor="w", pady=(4, 10))

        form = tk.Frame(outer, bg=self.BG)
        form.pack(fill=tk.X)

        def add_field(row, label, variable, show=None):
            tk.Label(form, text=label, bg=self.BG, fg=self.TEXT,
                     font=(FONT, 9)).grid(row=row, column=0, sticky="w", pady=4)
            entry = tk.Entry(
                form, textvariable=variable, show=show or "",
                bg=self.INPUT_BG, fg=self.TEXT, insertbackground=self.TEXT,
                relief="flat", highlightthickness=1,
                highlightbackground=p["BORDER"], highlightcolor=p["ACCENT"],
                font=(FONT, 9), width=48,
            )
            entry.grid(row=row, column=1, sticky="ew", padx=(10, 0), pady=4)
            return entry

        add_field(0, "Base URL", self.base_var)
        add_field(1, "API Key", self.key_var, show="*")
        add_field(2, "模型", self.model_var)
        form.grid_columnconfigure(1, weight=1)

        bottom = tk.Frame(outer, bg=self.BG)
        bottom.pack(fill=tk.X, pady=(14, 0))
        settings._button(bottom, "取消", self.close, width=8).pack(side=tk.RIGHT)
        save = tk.Button(
            bottom, text="保存", command=self._save, bg=self.BLUE, fg="#ffffff",
            activebackground="#1f4fa8", activeforeground="#ffffff",
            relief="flat", bd=0, highlightthickness=0, padx=16, pady=5,
            cursor="hand2", font=(FONT, 9, "bold"),
        )
        save.pack(side=tk.RIGHT, padx=(0, 6))

        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda _event: self.close())
        self.win.update_idletasks()
        w = max(self.win.winfo_reqwidth(), 620)
        h = self.win.winfo_reqheight()
        try:
            parent = settings.win
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
            self.win.geometry(f"{w}x{h}+{x}+{y}")
        except tk.TclError:
            pass
        try:
            self.win.grab_set()
            self.win.lift()
            self.win.focus_force()
        except tk.TclError:
            pass

    def _save(self):
        base = self.base_var.get().strip() or "https://api.deepseek.com/v1"
        key = self.key_var.get().strip()
        model = self.model_var.get().strip() or "whisper-1"
        self.editor._prefs["asr_service_base_url"] = base
        self.editor._prefs["asr_service_api_key"] = key
        self.editor._prefs["asr_service_model"] = model
        editor_prefs.save(self.editor._prefs)
        mirrored = _mirror_asr_service_settings(self.editor, base, key, model)
        self.settings._refresh_asr_service_summary()
        self.close()
        try:
            if not mirrored:
                self.editor._set_list_hint(
                    "识别服务已保存到新偏好；旧共享配置写入失败", error=True)
        except Exception:
            pass

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        try:
            if self.settings._asr_service_dialog is self:
                self.settings._asr_service_dialog = None
            if self.settings.win.winfo_exists():
                self.settings.win.grab_set()
        except tk.TclError:
            pass


class LookupSettingsDialog:
    """Lookup display/audio options and TXT wordbook paths."""

    def __init__(self, settings):
        self.settings = settings
        self.editor = settings.editor
        p = settings._palette
        self.BG = p["BG"]
        self.INPUT_BG = p["INPUT_BG"]
        self.TEXT = p["TEXT"]
        self.MUTED = p["MUTED"]
        self.BLUE = p["BLUE"]
        self.BORDER = p["BORDER"]
        self.ACCENT = p["ACCENT"]
        self._closed = False
        self._dict_manager_dialog = None

        values = _read_lookup_settings(self.editor)
        self.auto_copy_var = tk.BooleanVar(value=bool(values["auto_copy"]))
        self.sticky_var = tk.BooleanVar(value=bool(values["sticky"]))
        self.monolingual_var = tk.BooleanVar(value=bool(values["monolingual"]))
        self.hover_pause_var = tk.BooleanVar(value=bool(values["hover_pause"]))
        self.ldoce_dark_fix_var = tk.BooleanVar(value=bool(values["ldoce_dark_fix"]))
        self.copy_word_var = tk.BooleanVar(value=bool(values["copy_word"]))
        self.nhk_var = tk.BooleanVar(value=bool(values["nhk_first_only"]))
        self.example_break_var = tk.BooleanVar(value=bool(values["example_break"]))
        self.tag_var = tk.StringVar(value=str(values["tag_filter"]))
        self.font_var = tk.StringVar(value=str(values["font_size"]))
        self.audio_auto_var = tk.BooleanVar(value=bool(values["audio_autoplay"]))
        self.audio_repeat_var = tk.StringVar(value=str(values["audio_repeat"]))
        self.audio_accent_var = tk.StringVar(value=str(values["audio_accent"]))
        self.audio_phrase_var = tk.BooleanVar(value=bool(values["audio_phrase"]))
        self.audio_gap_var = tk.StringVar(value=f"{values['audio_loop_gap']:g}")
        self.wordbook_auto_var = tk.BooleanVar(value=bool(values["wordbook_auto"]))
        paths = values["wordbook_paths"]
        self.ja_path_var = tk.StringVar(value=str(paths.get("ja", "")))
        self.en_path_var = tk.StringVar(value=str(paths.get("en", "")))

        self.win = tk.Toplevel(settings.win)
        self.win.title("查词与单词本")
        self.win.transient(settings.win)
        self.win.resizable(False, False)
        self.win.configure(bg=self.BG)
        outer = tk.Frame(self.win, bg=self.BG, padx=16, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)
        tk.Label(outer, text="查词与单词本", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tk.Label(
            outer,
            text="查词助手直接嵌入编辑器；这里设置词典显示、发音和 TXT 单词本。\n"
                 "词典导入、启用、排序和索引管理请点下方‘词库管理…’。",
            bg=self.BG, fg=self.MUTED, font=(FONT, 9),
            wraplength=640, justify="left",
        ).pack(anchor="w", pady=(4, 10))

        def check(parent, text, var):
            return tk.Checkbutton(
                parent, text=text, variable=var, bg=self.BG, fg=self.TEXT,
                activebackground=self.BG, activeforeground=self.TEXT,
                selectcolor=self.INPUT_BG, highlightthickness=0,
                font=(FONT, 9),
            )

        def label_frame(text):
            frame = tk.LabelFrame(
                outer, text=text, bg=self.BG, fg=self.MUTED, bd=1,
                relief="solid", padx=10, pady=8,
                font=(FONT, 9),
            )
            frame.pack(fill=tk.X, pady=(0, 8))
            return frame

        display = label_frame("词典显示")
        checks1 = tk.Frame(display, bg=self.BG)
        checks1.pack(fill=tk.X)
        for index, (text, var) in enumerate((
            ("换行时自动复制原文", self.auto_copy_var),
            ("词典标题悬浮", self.sticky_var),
            ("隐藏中文翻译", self.monolingual_var),
            ("查询单词时暂停播放", self.hover_pause_var),
            ("LDOCE 防黑灰背景", self.ldoce_dark_fix_var),
            ("复制单词", self.copy_word_var),
            ("新 NHK 每组只显示首条有音频词条", self.nhk_var),
            ("日文词典例句译文换行", self.example_break_var),
        )):
            check(checks1, text, var).grid(
                row=index // 2, column=index % 2, sticky="w", padx=(0, 18),
                pady=2,
            )
        checks1.columnconfigure(0, weight=1)
        checks1.columnconfigure(1, weight=1)
        tag_row = tk.Frame(display, bg=self.BG)
        tag_row.pack(fill=tk.X, pady=(6, 0))
        tk.Label(tag_row, text="标签过滤", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).pack(side=tk.LEFT)
        tk.Entry(
            tag_row, textvariable=self.tag_var, bg=self.INPUT_BG, fg=self.TEXT,
            insertbackground=self.TEXT, relief="flat", highlightthickness=1,
            highlightbackground=self.BORDER, highlightcolor=self.ACCENT,
            font=(FONT, 9), width=34,
        ).pack(side=tk.LEFT, padx=(8, 14))
        tk.Label(tag_row, text="词典字号", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).pack(side=tk.LEFT)
        tk.Spinbox(
            tag_row, textvariable=self.font_var, from_=12, to=24, width=5,
            bg=self.INPUT_BG, fg=self.TEXT, insertbackground=self.TEXT,
            relief="flat", highlightthickness=1, highlightbackground=self.BORDER,
            highlightcolor=self.ACCENT, font=(FONT, 9),
        ).pack(side=tk.LEFT, padx=(6, 0))

        audio = label_frame("单词发音")
        row1 = tk.Frame(audio, bg=self.BG)
        row1.pack(fill=tk.X)
        check(row1, "查词后自动播放", self.audio_auto_var).pack(side=tk.LEFT)
        tk.Label(row1, text="重复", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).pack(side=tk.LEFT, padx=(16, 4))
        tk.Spinbox(
            row1, textvariable=self.audio_repeat_var, from_=1, to=10, width=4,
            bg=self.INPUT_BG, fg=self.TEXT, insertbackground=self.TEXT,
            relief="flat", highlightthickness=1, highlightbackground=self.BORDER,
            highlightcolor=self.ACCENT, font=(FONT, 9),
        ).pack(side=tk.LEFT)
        tk.Label(row1, text="次", bg=self.BG, fg=self.MUTED,
                 font=(FONT, 9)).pack(side=tk.LEFT, padx=(4, 0))
        tk.Label(row1, text="口音", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).pack(side=tk.LEFT, padx=(16, 4))
        for value, label in (("us", "美式"), ("uk", "英式")):
            tk.Radiobutton(
                row1, text=label, value=value, variable=self.audio_accent_var,
                bg=self.BG, fg=self.TEXT, activebackground=self.BG,
                activeforeground=self.TEXT, selectcolor=self.INPUT_BG,
                highlightthickness=0, font=(FONT, 9),
            ).pack(side=tk.LEFT)
        row2 = tk.Frame(audio, bg=self.BG)
        row2.pack(fill=tk.X, pady=(4, 0))
        check(row2, "短语模式", self.audio_phrase_var).pack(side=tk.LEFT)
        tk.Label(row2, text="循环间隔", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).pack(side=tk.LEFT, padx=(16, 4))
        tk.Spinbox(
            row2, textvariable=self.audio_gap_var, from_=0.0, to=30.0,
            increment=0.1, width=5, bg=self.INPUT_BG, fg=self.TEXT,
            insertbackground=self.TEXT, relief="flat", highlightthickness=1,
            highlightbackground=self.BORDER, highlightcolor=self.ACCENT,
            font=(FONT, 9),
        ).pack(side=tk.LEFT)
        tk.Label(row2, text="秒", bg=self.BG, fg=self.MUTED,
                 font=(FONT, 9)).pack(side=tk.LEFT, padx=(4, 0))

        wordbook_box = label_frame("单词本（TXT）")
        check(wordbook_box, "查词后自动保存单词（默认关闭）",
              self.wordbook_auto_var).pack(anchor="w", pady=(0, 6))
        self._wordbook_rows = {}
        for code, label, var in (
            ("ja", "日语", self.ja_path_var),
            ("en", "英语", self.en_path_var),
        ):
            row = tk.Frame(wordbook_box, bg=self.BG)
            row.pack(fill=tk.X, pady=3)
            tk.Label(row, text=label, bg=self.BG, fg=self.TEXT,
                     font=(FONT, 9), width=5, anchor="w").pack(side=tk.LEFT)
            tk.Entry(
                row, textvariable=var, bg=self.INPUT_BG, fg=self.TEXT,
                insertbackground=self.TEXT, relief="flat", highlightthickness=1,
                highlightbackground=self.BORDER, highlightcolor=self.ACCENT,
                font=(FONT, 9), width=54,
            ).pack(side=tk.LEFT, padx=(6, 6))
            settings._button(
                row, "选择", lambda c=code: self._choose_wordbook(c),
                width=6,
            ).pack(side=tk.LEFT, padx=(0, 4))
            settings._button(
                row, "打开", lambda c=code: self._open_wordbook(c),
                width=6,
            ).pack(side=tk.LEFT)

        bottom = tk.Frame(outer, bg=self.BG)
        bottom.pack(fill=tk.X, pady=(10, 0))
        settings._button(
            bottom, "词库管理…", self._open_dictionary_manager, width=12,
        ).pack(side=tk.LEFT)
        settings._button(bottom, "取消", self.close, width=8).pack(side=tk.RIGHT)
        save = tk.Button(
            bottom, text="保存", command=self._save, bg=self.BLUE, fg="#ffffff",
            activebackground="#1f4fa8", activeforeground="#ffffff",
            relief="flat", bd=0, highlightthickness=0, padx=16, pady=5,
            cursor="hand2", font=(FONT, 9, "bold"),
        )
        save.pack(side=tk.RIGHT, padx=(0, 6))

        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda _event: self.close())
        self.win.update_idletasks()
        w = max(self.win.winfo_reqwidth(), 740)
        h = self.win.winfo_reqheight()
        try:
            parent = settings.win
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
            self.win.geometry(f"{w}x{h}+{x}+{y}")
        except tk.TclError:
            pass
        try:
            self.win.grab_set()
            self.win.lift()
            self.win.focus_force()
        except tk.TclError:
            pass

    def _open_dictionary_manager(self):
        if self._dict_manager_dialog is not None:
            try:
                if self._dict_manager_dialog.win.winfo_exists():
                    self._dict_manager_dialog.win.lift()
                    return
            except tk.TclError:
                pass
        self._dict_manager_dialog = DictionaryManagerDialog(self)

    def _wordbook_var(self, code):
        return self.ja_path_var if code == "ja" else self.en_path_var

    def _choose_wordbook(self, code):
        var = self._wordbook_var(code)
        current = var.get().strip()
        initial = Path(current).expanduser() if current else Path.home()
        path = filedialog.asksaveasfilename(
            parent=self.win,
            title=("日语" if code == "ja" else "英语") + "单词本",
            initialdir=str(initial.parent if initial.suffix else initial),
            initialfile=initial.name if initial.suffix else f"单词本-{code}.txt",
            defaultextension=".txt",
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")],
        )
        if path:
            var.set(str(Path(path).expanduser()))

    def _open_wordbook(self, code):
        path = self._wordbook_var(code).get().strip()
        if not path:
            return
        try:
            os.startfile(str(Path(path).expanduser()))
        except Exception as exc:
            messagebox.showerror("单词本", str(exc), parent=self.win)

    def _save(self):
        try:
            font_size = int(float(self.font_var.get().strip()))
        except (TypeError, ValueError):
            messagebox.showwarning("查词设置", "词典字号需要是 12–24 的整数。", parent=self.win)
            return
        if not (12 <= font_size <= 24):
            messagebox.showwarning("查词设置", "词典字号需要是 12–24 的整数。", parent=self.win)
            return
        try:
            audio_repeat = int(float(self.audio_repeat_var.get().strip()))
        except (TypeError, ValueError):
            messagebox.showwarning("查词设置", "发音重复次数需要是 1–10 的整数。", parent=self.win)
            return
        if not (1 <= audio_repeat <= 10):
            messagebox.showwarning("查词设置", "发音重复次数需要是 1–10 的整数。", parent=self.win)
            return
        try:
            gap = float(self.audio_gap_var.get().strip() or "0")
        except ValueError:
            messagebox.showwarning("查词设置", "循环间隔需要是 0–30 秒。", parent=self.win)
            return
        if not (0.0 <= gap <= 30.0):
            messagebox.showwarning("查词设置", "循环间隔需要是 0–30 秒。", parent=self.win)
            return
        ja_path = self.ja_path_var.get().strip()
        en_path = self.en_path_var.get().strip()
        if not ja_path or not en_path:
            messagebox.showwarning("查词设置", "日语和英语单词本路径都不能为空。", parent=self.win)
            return
        if os.path.normcase(os.path.abspath(os.path.expanduser(ja_path))) == os.path.normcase(
                os.path.abspath(os.path.expanduser(en_path))):
            messagebox.showwarning("查词设置", "日语和英语单词本不能使用同一个文件。", parent=self.win)
            return
        try:
            from core import wordbook
            paths = wordbook.merge_paths(
                self.editor._prefs.get("wordbook_paths", {}))
        except Exception:
            paths = {"ja": ja_path, "en": en_path}
        paths["ja"] = ja_path
        paths["en"] = en_path
        prefs = self.editor._prefs
        prefs["lookup_auto_copy"] = bool(self.auto_copy_var.get())
        prefs["lookup_dict_sticky"] = bool(self.sticky_var.get())
        prefs["lookup_monolingual"] = bool(self.monolingual_var.get())
        prefs["lookup_pause_on_hover"] = bool(self.hover_pause_var.get())
        prefs["lookup_ldoce_dark_fix"] = bool(self.ldoce_dark_fix_var.get())
        prefs["lookup_copy_word"] = bool(self.copy_word_var.get())
        prefs["lookup_nhk_first_only"] = bool(self.nhk_var.get())
        prefs["lookup_example_break"] = bool(self.example_break_var.get())
        prefs["lookup_tag_filter"] = self.tag_var.get().strip()
        prefs["lookup_font_size"] = font_size
        prefs["lookup_audio_autoplay"] = bool(self.audio_auto_var.get())
        prefs["lookup_audio_repeat"] = audio_repeat
        prefs["lookup_audio_accent"] = self.audio_accent_var.get()
        prefs["lookup_audio_phrase"] = bool(self.audio_phrase_var.get())
        prefs["lookup_audio_loop_gap"] = gap
        prefs["wordbook_auto"] = bool(self.wordbook_auto_var.get())
        prefs["wordbook_paths"] = paths
        editor_prefs.save(prefs)
        try:
            self.editor._apply_lookup_settings_live()
        except Exception:
            pass
        self.settings._refresh_lookup_summary()
        self.close()

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        try:
            if self.settings._lookup_settings_dialog is self:
                self.settings._lookup_settings_dialog = None
            if self.settings.win.winfo_exists():
                self.settings.win.grab_set()
        except tk.TclError:
            pass


class CacheSettingsDialog:
    """Show app cache/log locations and clear selected paths safely."""

    def __init__(self, settings):
        self.settings = settings
        self.editor = settings.editor
        p = settings._palette
        self.BG = p["BG"]
        self.PANEL = p["PANEL"]
        self.INPUT_BG = p["INPUT_BG"]
        self.TEXT = p["TEXT"]
        self.MUTED = p["MUTED"]
        self.BLUE = p["BLUE"]
        self.ACCENT = p["ACCENT"]
        self._closed = False
        self._rows = []

        self.win = tk.Toplevel(settings.win)
        self.win.title("缓存管理")
        self.win.transient(settings.win)
        self.win.resizable(False, False)
        self.win.configure(bg=self.BG)
        outer = tk.Frame(self.win, bg=self.BG, padx=16, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)
        tk.Label(outer, text="缓存管理", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tk.Label(
            outer,
            text="只清理应用缓存和日志；词典、视频、项目、AI 历史、提示词和网页 AI 登录 Cookie 不会被删除。\n"
                 "正在使用的缓存会跳过。",
            bg=self.BG, fg=self.MUTED, font=(FONT, 9),
            wraplength=650, justify="left",
        ).pack(anchor="w", pady=(4, 10))
        self.rows_frame = tk.Frame(outer, bg=self.BG)
        self.rows_frame.pack(fill=tk.BOTH, expand=True)
        self.summary_var = tk.StringVar(value="")
        tk.Label(outer, textvariable=self.summary_var, bg=self.BG, fg=self.MUTED,
                 font=(FONT, 9)).pack(anchor="w", pady=(8, 0))
        bar = tk.Frame(outer, bg=self.BG)
        bar.pack(fill=tk.X, pady=(10, 0))
        settings._button(bar, "刷新", self._refresh, width=7).pack(side=tk.LEFT)
        settings._button(bar, "全选", self._select_all, width=7).pack(side=tk.LEFT, padx=(6, 0))
        settings._button(bar, "全不选", self._select_none, width=7).pack(side=tk.LEFT, padx=(6, 0))
        settings._button(bar, "打开缓存目录", self._open_cache_dir, width=12).pack(
            side=tk.LEFT, padx=(6, 0))
        settings._button(bar, "清理所选", self._clear_selected, width=10).pack(
            side=tk.RIGHT)
        settings._button(bar, "关闭", self.close, width=7).pack(
            side=tk.RIGHT, padx=(0, 6))

        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda _event: self.close())
        self._refresh()
        self.win.update_idletasks()
        w = max(self.win.winfo_reqwidth(), 700)
        h = self.win.winfo_reqheight()
        try:
            parent = settings.win
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
            self.win.geometry(f"{w}x{h}+{x}+{y}")
        except tk.TclError:
            pass
        try:
            self.win.grab_set()
            self.win.lift()
            self.win.focus_force()
        except tk.TclError:
            pass

    def _refresh(self):
        checked = {
            key for key, var, *_rest in self._rows if bool(var.get())
        }
        first = not bool(self._rows)
        for child in self.rows_frame.winfo_children():
            child.destroy()
        self._rows = []
        entries = _cache_entries(self.editor)
        total_size = 0
        selected_size = 0
        selected_count = 0
        for index, entry in enumerate(entries):
            key, name, path, status, enabled, kind = entry
            files = _cache_files(entry)
            size = sum(self._file_size(item) for item in files)
            total_size += size
            if enabled and files:
                selected = (key in checked) if not first else True
            else:
                selected = False
            var = tk.BooleanVar(value=selected)
            row = tk.Frame(self.rows_frame, bg=self.BG)
            row.pack(fill=tk.X, pady=2)
            check = tk.Checkbutton(
                row, text=name, variable=var, bg=self.BG, fg=self.TEXT,
                activebackground=self.BG, activeforeground=self.TEXT,
                selectcolor=self.INPUT_BG,
                highlightthickness=0, font=(FONT, 9), anchor="w",
                width=22, state="normal" if enabled and files else "disabled",
            )
            check.pack(side=tk.LEFT)
            tk.Label(row, text=_format_cache_size(size), bg=self.BG, fg=self.MUTED,
                     font=(FONT, 9), width=10, anchor="e").pack(side=tk.LEFT)
            tk.Label(row, text=status if files else "当前为空/不存在", bg=self.BG,
                     fg=self.MUTED, font=(FONT, 9), anchor="w").pack(
                         side=tk.LEFT, padx=(14, 0))
            self._rows.append((key, var, check, entry, size, files))
            if selected:
                selected_size += size
                selected_count += 1
        self.summary_var.set(
            f"总计 {_format_cache_size(total_size)}，已选择 {selected_count} 项 / "
            f"{_format_cache_size(selected_size)}")
        try:
            self.win.update_idletasks()
            h = max(300, self.win.winfo_reqheight())
            self.win.geometry(f"{max(self.win.winfo_width(), 700)}x{h}")
        except tk.TclError:
            pass

    @staticmethod
    def _file_size(path):
        try:
            return path.stat().st_size
        except OSError:
            return 0

    def _select_all(self):
        for _key, var, check, _entry, _size, _files in self._rows:
            if str(check.cget("state")) == "normal":
                var.set(True)
        self._refresh()

    def _select_none(self):
        for _key, var, _check, _entry, _size, _files in self._rows:
            var.set(False)
        self._refresh()

    def _clear_selected(self):
        chosen = [
            row for row in self._rows
            if bool(row[1].get()) and str(row[2].cget("state")) == "normal"
        ]
        if not chosen:
            messagebox.showinfo("缓存管理", "请先选择要清理的缓存。", parent=self.win)
            return
        if not messagebox.askyesno(
                "缓存管理",
                f"将清理 {len(chosen)} 项缓存/日志。\n\n"
                "词典、视频、项目、AI 提示词和登录 Cookie 不会被删除。\n"
                "是否继续？",
                parent=self.win):
            return
        errors = []
        for _key, _var, _check, entry, _size, files in chosen:
            kind = entry[5]
            for item in files:
                try:
                    if kind == "logs":
                        item.write_text("", encoding="utf-8")
                    else:
                        item.unlink()
                except OSError as exc:
                    errors.append(f"{item}: {exc}")
        self._refresh()
        if errors:
            messagebox.showwarning(
                "缓存管理",
                f"已清理，但有 {len(errors)} 个文件未能清理（可能正在使用）。",
                parent=self.win,
            )

    def _open_cache_dir(self):
        path = _cache_root()
        try:
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(str(path))
        except Exception as exc:
            messagebox.showerror("缓存管理", str(exc), parent=self.win)

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        try:
            if self.settings._cache_settings_dialog is self:
                self.settings._cache_settings_dialog = None
            if self.settings.win.winfo_exists():
                self.settings.win.grab_set()
        except tk.TclError:
            pass


class DictionaryManagerDialog:
    """Dictionary import, enable/order, removal and index maintenance."""

    def __init__(self, lookup_settings):
        self.lookup_settings = lookup_settings
        self.settings = lookup_settings.settings
        self.editor = self.settings.editor
        p = self.settings._palette
        self.BG = p["BG"]
        self.PANEL = p["PANEL"]
        self.INPUT_BG = p["INPUT_BG"]
        self.TEXT = p["TEXT"]
        self.MUTED = p["MUTED"]
        self.ACCENT = p["ACCENT"]
        self.BLUE = p["BLUE"]
        self._closed = False
        self._entries = []
        self._build_thread = None
        self._build_queue = None

        self.win = tk.Toplevel(lookup_settings.win)
        self.win.title("词库管理")
        self.win.transient(lookup_settings.win)
        self.win.resizable(False, False)
        self.win.configure(bg=self.BG)
        outer = tk.Frame(self.win, bg=self.BG, padx=16, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)
        tk.Label(outer, text="词库管理", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tk.Label(
            outer,
            text="词典按列表顺序查询；取消启用只是临时不查该词典，移除只取消注册，不会删除原始词典文件。\n"
                 "MDX 原文件不会被复制；Yomitan 导入会在本机建立 SQLite 索引。",
            bg=self.BG, fg=self.MUTED, font=(FONT, 9),
            wraplength=680, justify="left",
        ).pack(anchor="w", pady=(4, 8))
        self.status_var = tk.StringVar(value="")
        tk.Label(outer, textvariable=self.status_var, bg=self.BG, fg=self.MUTED,
                 font=(FONT, 9)).pack(anchor="w", pady=(0, 5))

        list_wrap = tk.Frame(outer, bg=self.BG)
        list_wrap.pack(fill=tk.BOTH, expand=True)
        self.listbox = tk.Listbox(
            list_wrap, height=10, activestyle="none", exportselection=False,
            bg=self.INPUT_BG, fg=self.TEXT,
            selectbackground=self.BLUE, selectforeground="#ffffff",
            relief="flat", highlightthickness=1,
            highlightbackground=p["BORDER"], highlightcolor=self.ACCENT,
            font=(FONT, 9),
        )
        self.listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll = tk.Scrollbar(list_wrap, orient="vertical",
                              command=self.listbox.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.bind("<<ListboxSelect>>", lambda _e: self._on_select())
        self.listbox.bind("<Double-Button-1>", lambda _e: self._toggle_selected())

        self.info_var = tk.StringVar(value="")
        tk.Label(outer, textvariable=self.info_var, bg=self.BG, fg=self.MUTED,
                 font=(FONT, 8), justify="left", anchor="w").pack(
                     fill=tk.X, pady=(6, 4))

        bar1 = tk.Frame(outer, bg=self.BG)
        bar1.pack(fill=tk.X, pady=(8, 0))
        settings = self.settings
        settings._button(bar1, "启用/禁用", self._toggle_selected, width=10).pack(
            side=tk.LEFT)
        settings._button(bar1, "上移", lambda: self._move_selected(-1), width=7).pack(
            side=tk.LEFT, padx=(6, 0))
        settings._button(bar1, "下移", lambda: self._move_selected(1), width=7).pack(
            side=tk.LEFT, padx=(6, 0))
        settings._button(bar1, "移除", self._remove_selected, width=7).pack(
            side=tk.LEFT, padx=(6, 0))
        settings._button(bar1, "刷新", self._refresh, width=7).pack(
            side=tk.LEFT, padx=(6, 0))
        settings._button(bar1, "打开词典目录", self._open_dict_dir, width=13).pack(
            side=tk.RIGHT)

        bar2 = tk.Frame(outer, bg=self.BG)
        bar2.pack(fill=tk.X, pady=(8, 0))
        settings._button(bar2, "导入 Yomitan…", self._import_yomitan, width=15).pack(
            side=tk.LEFT)
        settings._button(bar2, "导入 MDX…", self._import_mdx_dialog, width=11).pack(
            side=tk.LEFT, padx=(6, 0))
        settings._button(bar2, "重建索引", self._rebuild_selected, width=10).pack(
            side=tk.LEFT, padx=(6, 0))
        settings._button(bar2, "索引文件", self._open_index, width=9).pack(
            side=tk.LEFT, padx=(6, 0))
        settings._button(bar2, "关闭", self.close, width=7).pack(
            side=tk.RIGHT)

        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda _event: self.close())
        self._refresh()
        self.win.update_idletasks()
        w = max(self.win.winfo_reqwidth(), 780)
        h = max(self.win.winfo_reqheight(), 480)
        try:
            parent = lookup_settings.win
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
            self.win.geometry(f"{w}x{h}+{x}+{y}")
        except tk.TclError:
            pass
        try:
            self.win.grab_set()
            self.win.lift()
            self.win.focus_force()
        except tk.TclError:
            pass

    @staticmethod
    def _label_for(entry):
        mark = "[✓]" if entry.get("enabled") else "[ ]"
        fmt = "MDX" if entry.get("format") == "mdx" else "Yomitan"
        count = int(entry.get("entry_count") or 0)
        if entry.get("kind") == "frequency" and not count:
            count_text = "频率"
        else:
            count_text = f"{count} 条"
        lang = str(entry.get("source_language") or "")
        return f"{mark} {entry.get('title') or '词典'}  ·  {fmt}  ·  {count_text}" + (
            f"  ·  {lang}" if lang else "")

    def _refresh(self, select_id=None):
        try:
            entries = yomitan_dict.load_dictionaries()
        except Exception as exc:
            entries = []
            messagebox.showerror("词库管理", str(exc), parent=self.win)
        self._entries = entries
        selected = select_id
        if selected is None:
            current = self._selected_entry()
            selected = current.get("id") if current else None
        self.listbox.delete(0, tk.END)
        index = None
        for idx, entry in enumerate(entries):
            self.listbox.insert(tk.END, self._label_for(entry))
            if selected and entry.get("id") == selected:
                index = idx
        if entries:
            if index is None:
                index = 0
            self.listbox.selection_set(index)
            self.listbox.activate(index)
            self.listbox.see(index)
        enabled = sum(1 for entry in entries if entry.get("enabled"))
        self.status_var.set(
            f"已导入 {len(entries)} 本词典（{enabled} 本启用）"
            if entries else "还没有导入词典。导入后可鼠标悬停查词。")
        self._on_select()

    def _selected_entry(self):
        selection = self.listbox.curselection()
        if not selection:
            return None
        idx = selection[0]
        if 0 <= idx < len(self._entries):
            return self._entries[idx]
        return None

    def _select_id(self, dict_id):
        for idx, entry in enumerate(self._entries):
            if entry.get("id") == dict_id:
                self.listbox.selection_clear(0, tk.END)
                self.listbox.selection_set(idx)
                self.listbox.activate(idx)
                self.listbox.see(idx)
                self._on_select()
                return

    def _on_select(self):
        entry = self._selected_entry()
        if not entry:
            self.info_var.set("")
            return
        if entry.get("format") == "mdx":
            path = entry.get("mdx_path") or ""
        else:
            path = str(yomitan_dict.DICT_DIR / str(entry.get("db") or ""))
        parts = [
            f"{entry.get('title') or '词典'}  ·  {entry.get('format') or 'yomitan'}",
            f"格式：{'MDX 挂载' if entry.get('format') == 'mdx' else 'Yomitan'}  ·  "
            f"{int(entry.get('entry_count') or 0)} 条  ·  "
            f"语言：{entry.get('source_language') or '未知'}",
            f"路径：{path}",
        ]
        if entry.get("source_zip"):
            parts.append(f"来源：{entry.get('source_zip')}")
        self.info_var.set("\n".join(parts))

    def _toggle_selected(self):
        entry = self._selected_entry()
        if not entry:
            return
        try:
            yomitan_dict.set_dictionary_enabled(entry["id"], not entry.get("enabled"))
        except Exception as exc:
            messagebox.showerror("词库管理", str(exc), parent=self.win)
            return
        self._refresh(entry["id"])
        self._notify_lookup()

    def _move_selected(self, delta):
        entry = self._selected_entry()
        if not entry:
            return
        try:
            yomitan_dict.move_dictionary(entry["id"], int(delta))
        except Exception as exc:
            messagebox.showerror("词库管理", str(exc), parent=self.win)
            return
        self._refresh(entry["id"])
        self._notify_lookup()

    def _remove_selected(self):
        entry = self._selected_entry()
        if not entry:
            return
        if entry.get("format") == "mdx":
            text = (f"移除词典：{entry.get('title')}\n\n"
                    "只取消挂载登记，不会删除原始 .mdx/.mdd。继续？")
        else:
            text = (f"移除词典：{entry.get('title')}\n\n"
                    "会删除本地索引文件，不影响原始 zip。继续？")
        if not messagebox.askyesno("移除词典", text, parent=self.win):
            return
        try:
            yomitan_dict.remove_dictionary(entry["id"])
        except Exception as exc:
            messagebox.showerror("移除词典", str(exc), parent=self.win)
            return
        self._refresh()
        self._notify_lookup()

    def _notify_lookup(self):
        try:
            self.editor._refresh_lookup_dictionary_signature()
        except Exception:
            pass

    def _open_dict_dir(self):
        try:
            yomitan_dict.DICT_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(yomitan_dict.DICT_DIR))
        except Exception as exc:
            messagebox.showerror("打开词典目录", str(exc), parent=self.win)

    def _open_index(self):
        entry = self._selected_entry()
        if not entry:
            messagebox.showinfo("索引文件", "还没有导入词典。", parent=self.win)
            return
        if entry.get("format") == "mdx":
            path = Path(str(entry.get("mdx_path") or ""))
        else:
            name = Path(str(entry.get("db") or "")).name
            path = yomitan_dict.DICT_DIR / name if name else Path("")
        try:
            if path.is_file():
                subprocess.Popen(["explorer", "/select,", str(path)])
            else:
                target = path.parent if path.parent.as_posix() else yomitan_dict.DICT_DIR
                target.mkdir(parents=True, exist_ok=True)
                os.startfile(str(target))
        except Exception as exc:
            messagebox.showerror("索引文件", str(exc), parent=self.win)

    def _import_yomitan(self):
        if self._build_thread is not None and self._build_thread.is_alive():
            messagebox.showinfo("词库管理", "正在建立索引，请稍候。", parent=self.win)
            return
        path = filedialog.askopenfilename(
            parent=self.win, title="选择 Yomitan 词典（.zip）",
            filetypes=[("Yomitan 词典", "*.zip"), ("所有文件", "*.*")],
        )
        if not path:
            return
        if str(path).lower().endswith(".mdx"):
            self._import_mdx(path)
            return
        try:
            info = yomitan_dict.inspect_zip(path)
            target = yomitan_dict.dictionary_db_path(info)
        except Exception as exc:
            messagebox.showerror("导入词典", f"无法读取这个词典：\n{exc}", parent=self.win)
            return
        if not messagebox.askyesno(
                "导入 Yomitan 词典",
                f"词典：{info.get('title')}\n"
                f"版本：{info.get('revision') or '未知'}\n"
                f"目标：{target.name}\n\n"
                "导入会建立本地 SQLite 索引，可能需要 1–2 分钟。继续？",
                parent=self.win):
            return
        self._begin_build(path, target, path)

    def _import_mdx_dialog(self):
        path = filedialog.askopenfilename(
            parent=self.win, title="选择 MDX 词典（.mdx）",
            filetypes=[("MDX 词典", "*.mdx"), ("所有文件", "*.*")],
        )
        if path:
            self._import_mdx(path)

    def _import_mdx(self, path):
        try:
            from core.mdx_dict import inspect_mdx
            info = inspect_mdx(path)
        except Exception as exc:
            messagebox.showerror("导入 MDX", f"无法读取这个 MDX：\n{exc}", parent=self.win)
            return
        if not messagebox.askyesno(
                "挂载 MDX 词典",
                f"词典：{info.get('title')}\n"
                f"词条：{info.get('entry_count') or 0}\n"
                f"文件：{path}\n\n"
                "MDX 原文件不会被复制，只登记挂载路径。继续？",
                parent=self.win):
            return
        try:
            entry = yomitan_dict.register_mdx_dictionary(Path(path), info)
        except Exception as exc:
            messagebox.showerror("导入 MDX", f"挂载失败：\n{exc}", parent=self.win)
            return
        self._refresh(entry.get("id") if isinstance(entry, dict) else None)
        self._notify_lookup()

    def _rebuild_selected(self):
        entry = self._selected_entry()
        if not entry:
            return
        if entry.get("format") == "mdx":
            messagebox.showinfo(
                "重建索引", "MDX 是挂载式词典，原文件常驻原位，不需要重建索引。",
                parent=self.win)
            return
        if self._build_thread is not None and self._build_thread.is_alive():
            messagebox.showinfo("词库管理", "正在建立索引，请稍候。", parent=self.win)
            return
        source = str(entry.get("source_zip") or "")
        if not source or not Path(source).is_file():
            source = filedialog.askopenfilename(
                parent=self.win, title="选择这本词典的原始 Yomitan zip",
                filetypes=[("Yomitan 词典", "*.zip"), ("所有文件", "*.*")],
            )
            if not source:
                return
        target = yomitan_dict.DICT_DIR / str(entry.get("db") or "")
        if not target.name:
            messagebox.showerror("重建索引", "词典索引文件名无效。", parent=self.win)
            return
        if not messagebox.askyesno(
                "重建索引",
                f"重建：{entry.get('title')}\n来源：{source}\n\n"
                "会重新生成索引，期间查词可能查不到这本词典。继续？",
                parent=self.win):
            return
        self._begin_build(source, target, source)

    def _begin_build(self, zip_path, target, source_zip):
        self._build_queue = queue.Queue()
        pending = self._build_queue

        def worker():
            try:
                info = yomitan_dict.build_index(zip_path, target)
                entry = yomitan_dict.register_dictionary(
                    info, target, source_zip=source_zip)
                pending.put(("done", entry))
            except Exception as exc:
                pending.put(("error", str(exc)))

        self._build_thread = threading.Thread(target=worker, daemon=True)
        self._build_thread.start()
        self.status_var.set("正在建立词典索引，请稍候…")
        self.win.after(250, self._poll_build)

    def _poll_build(self):
        if self._closed:
            return
        pending = self._build_queue
        if pending is None:
            return
        try:
            kind, payload = pending.get_nowait()
        except queue.Empty:
            if self._build_thread is not None and self._build_thread.is_alive():
                try:
                    self.win.after(250, self._poll_build)
                except tk.TclError:
                    pass
                return
            self._build_thread = None
            self._build_queue = None
            self._refresh()
            return
        self._build_thread = None
        self._build_queue = None
        if kind == "error":
            self._refresh()
            messagebox.showerror("导入词典", f"建立索引失败：\n{payload}", parent=self.win)
            return
        entry = payload if isinstance(payload, dict) else {}
        self._refresh(entry.get("id") if entry else None)
        self._notify_lookup()
        messagebox.showinfo("词库管理", "词典索引已建立，可以在查词窗口悬停查词。",
                            parent=self.win)

    def close(self):
        if self._closed:
            return
        if self._build_thread is not None and self._build_thread.is_alive():
            if not messagebox.askyesno(
                    "词库管理",
                    "正在建立词典索引。关闭窗口后索引仍会在后台继续建立。确定关闭？",
                    parent=self.win):
                return
        self._closed = True
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        try:
            if self.lookup_settings._dict_manager_dialog is self:
                self.lookup_settings._dict_manager_dialog = None
            if self.settings.win.winfo_exists():
                self.settings.win.grab_set()
        except tk.TclError:
            pass


class PlaybackSettingsDialog:
    """Core playback options: line loop, pause-at-end, speed presets, volume."""

    def __init__(self, settings):
        self.settings = settings
        self.editor = settings.editor
        p = settings._palette
        self.BG = p["BG"]
        self.INPUT_BG = p["INPUT_BG"]
        self.TEXT = p["TEXT"]
        self.MUTED = p["MUTED"]
        self.BLUE = p["BLUE"]
        self.BORDER = p["BORDER"]
        self.ACCENT = p["ACCENT"]
        self._closed = False

        values = _read_playback_settings(self.editor)
        self.loop_var = tk.StringVar(value=str(values["loop_count"]))
        self.pause_at_end_var = tk.BooleanVar(value=bool(values["pause_at_end"]))
        self.speed_vars = [
            tk.StringVar(value=f"{float(value):g}")
            for value in values["speed_presets"]
        ]
        self.volume_var = tk.StringVar(value=str(values["volume"]))

        self.win = tk.Toplevel(settings.win)
        self.win.title("播放设置")
        self.win.transient(settings.win)
        self.win.resizable(False, False)
        self.win.configure(bg=self.BG)
        outer = tk.Frame(self.win, bg=self.BG, padx=16, pady=14)
        outer.pack(fill=tk.BOTH, expand=True)
        tk.Label(outer, text="播放设置", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 12, "bold")).pack(anchor="w")
        tk.Label(
            outer,
            text="字幕行循环、句尾暂停、速度预设和当前视频音量。\n"
                 "循环次数 0 表示无限；1–999 表示每句循环遍数。",
            bg=self.BG, fg=self.MUTED, font=(FONT, 9),
            wraplength=540, justify="left",
        ).pack(anchor="w", pady=(4, 10))

        loop_box = tk.LabelFrame(
            outer, text="字幕行循环", bg=self.BG, fg=self.MUTED, bd=1,
            relief="solid", padx=10, pady=8, font=(FONT, 9))
        loop_box.pack(fill=tk.X, pady=(0, 8))
        row = tk.Frame(loop_box, bg=self.BG)
        row.pack(fill=tk.X)
        tk.Label(row, text="循环次数", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).pack(side=tk.LEFT)
        tk.Spinbox(
            row, textvariable=self.loop_var, from_=0, to=999, width=7,
            bg=self.INPUT_BG, fg=self.TEXT, insertbackground=self.TEXT,
            relief="flat", highlightthickness=1, highlightbackground=self.BORDER,
            highlightcolor=self.ACCENT, font=(FONT, 9),
        ).pack(side=tk.LEFT, padx=(8, 6))
        tk.Label(row, text="次（0 = 无限）", bg=self.BG, fg=self.MUTED,
                 font=(FONT, 9)).pack(side=tk.LEFT)
        tk.Checkbutton(
            loop_box, text="次数播完后暂停在句尾",
            variable=self.pause_at_end_var, bg=self.BG, fg=self.TEXT,
            activebackground=self.BG, activeforeground=self.TEXT,
            selectcolor=self.INPUT_BG, highlightthickness=0, font=(FONT, 9),
        ).pack(anchor="w", pady=(6, 0))

        speed_box = tk.LabelFrame(
            outer, text="速度预设", bg=self.BG, fg=self.MUTED, bd=1,
            relief="solid", padx=10, pady=8, font=(FONT, 9))
        speed_box.pack(fill=tk.X, pady=(0, 8))
        speed_row = tk.Frame(speed_box, bg=self.BG)
        speed_row.pack(fill=tk.X)
        for index, variable in enumerate(self.speed_vars):
            tk.Label(speed_row, text=f"{index + 1}", bg=self.BG, fg=self.MUTED,
                     font=(FONT, 9)).pack(side=tk.LEFT)
            tk.Spinbox(
                speed_row, textvariable=variable, from_=0.1, to=3.0,
                increment=0.1, width=6, bg=self.INPUT_BG, fg=self.TEXT,
                insertbackground=self.TEXT, relief="flat", highlightthickness=1,
                highlightbackground=self.BORDER, highlightcolor=self.ACCENT,
                font=(FONT, 9),
            ).pack(side=tk.LEFT, padx=(3, 12))
        tk.Label(
            speed_box, text="数字键 1–4 的播放倍数（0.1–3.0）",
            bg=self.BG, fg=self.MUTED, font=(FONT, 8)).pack(anchor="w", pady=(4, 0))

        volume_box = tk.LabelFrame(
            outer, text="当前视频音量", bg=self.BG, fg=self.MUTED, bd=1,
            relief="solid", padx=10, pady=8, font=(FONT, 9))
        volume_box.pack(fill=tk.X, pady=(0, 8))
        volume_row = tk.Frame(volume_box, bg=self.BG)
        volume_row.pack(fill=tk.X)
        tk.Label(volume_row, text="音量", bg=self.BG, fg=self.TEXT,
                 font=(FONT, 9)).pack(side=tk.LEFT)
        tk.Spinbox(
            volume_row, textvariable=self.volume_var, from_=50, to=200,
            width=7, bg=self.INPUT_BG, fg=self.TEXT, insertbackground=self.TEXT,
            relief="flat", highlightthickness=1, highlightbackground=self.BORDER,
            highlightcolor=self.ACCENT, font=(FONT, 9),
        ).pack(side=tk.LEFT, padx=(8, 6))
        tk.Label(volume_row, text="%（按视频路径保存，50–200）",
                 bg=self.BG, fg=self.MUTED, font=(FONT, 9)).pack(side=tk.LEFT)

        bottom = tk.Frame(outer, bg=self.BG)
        bottom.pack(fill=tk.X, pady=(10, 0))
        settings._button(bottom, "取消", self.close, width=8).pack(side=tk.RIGHT)
        save = tk.Button(
            bottom, text="保存", command=self._save, bg=self.BLUE, fg="#ffffff",
            activebackground="#1f4fa8", activeforeground="#ffffff",
            relief="flat", bd=0, highlightthickness=0, padx=16, pady=5,
            cursor="hand2", font=(FONT, 9, "bold"),
        )
        save.pack(side=tk.RIGHT, padx=(0, 6))

        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda _event: self.close())
        self.win.update_idletasks()
        w = max(self.win.winfo_reqwidth(), 540)
        h = self.win.winfo_reqheight()
        try:
            parent = settings.win
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
            self.win.geometry(f"{w}x{h}+{x}+{y}")
        except tk.TclError:
            pass
        try:
            self.win.grab_set()
            self.win.lift()
            self.win.focus_force()
        except tk.TclError:
            pass

    def _save(self):
        try:
            loop_count = int(float(self.loop_var.get().strip() or "0"))
        except ValueError:
            messagebox.showwarning("播放设置", "循环次数需要是 0–999 的整数。", parent=self.win)
            return
        if not (0 <= loop_count <= 999):
            messagebox.showwarning("播放设置", "循环次数需要是 0–999 的整数。", parent=self.win)
            return
        presets = []
        for index, variable in enumerate(self.speed_vars):
            try:
                value = round(float(variable.get().strip()), 1)
            except ValueError:
                messagebox.showwarning(
                    "播放设置", f"速度预设 {index + 1} 需要是 0.1–3.0 的数字。",
                    parent=self.win)
                return
            if not (0.1 <= value <= 3.0):
                messagebox.showwarning(
                    "播放设置", f"速度预设 {index + 1} 需要是 0.1–3.0 的数字。",
                    parent=self.win)
                return
            presets.append(value)
        try:
            volume = int(float(self.volume_var.get().strip()))
        except ValueError:
            messagebox.showwarning("播放设置", "音量需要是 50–200 的整数。", parent=self.win)
            return
        if not (50 <= volume <= 200):
            messagebox.showwarning("播放设置", "音量需要是 50–200 的整数。", parent=self.win)
            return
        prefs = self.editor._prefs
        prefs["loop_count"] = loop_count
        prefs["pause_at_end"] = bool(self.pause_at_end_var.get())
        prefs["speed_presets"] = presets
        editor_prefs.save(prefs)
        try:
            self.editor._apply_video_volume(volume, save=True)
        except Exception:
            pass
        try:
            if self.editor.loop_on and 0 <= self.editor._loop_line < len(self.editor.ENTRIES):
                self.editor._arm_loop(self.editor._loop_line)
        except Exception:
            pass
        self.settings._refresh_playback_summary()
        self.close()

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        try:
            if self.settings._playback_settings_dialog is self:
                self.settings._playback_settings_dialog = None
            if self.settings.win.winfo_exists():
                self.settings.win.grab_set()
        except tk.TclError:
            pass
