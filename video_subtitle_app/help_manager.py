#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
帮助管理模块
提供软件使用帮助和说明文档

2026-11-15：帮助窗口改成“侧边栏目录 + 阅读卡片”布局；
正文仍是 Text，但保持 normal 状态、只拦截编辑键，选中 / Ctrl+C / 右键复制都可用。
"""

import os
import re
import subprocess
import sys
import tkinter as tk
import webbrowser
from datetime import datetime
from pathlib import Path

from core import diag_log
from icon_manager import set_window_icon, get_icon_path, get_app_info
from version_history import CHANGELOG_TEXT


class HelpTextView(tk.Frame):
    """只读、可选中复制的帮助正文。保留 Text 的 normal 状态以支持原生选择/复制。"""

    def __init__(self, parent, on_copy=None):
        super().__init__(parent, bg="#ffffff")
        self.on_copy = on_copy

        body = tk.Frame(self, bg="#ffffff")
        body.pack(fill=tk.BOTH, expand=True)
        self.text = tk.Text(
            body, wrap="word", font=("Microsoft YaHei UI", 10),
            bg="#ffffff", fg="#2f3b48", selectbackground="#cfe6ff",
            selectforeground="#102a43", insertwidth=0, relief="flat", bd=0,
            highlightthickness=0, padx=24, pady=14, cursor="arrow",
        )
        sb = tk.Scrollbar(body, orient=tk.VERTICAL, command=self.text.yview,
                          width=10, bg="#e8eef5", activebackground="#d2e0ec",
                          troughcolor="#ffffff", bd=0, relief="flat",
                          highlightthickness=0)
        self.text.configure(yscrollcommand=sb.set)
        self.text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        self._configure_tags()
        self.text.bind("<Key>", self._on_key)
        self.text.bind("<<Paste>>", lambda e: "break")
        self.text.bind("<<Cut>>", lambda e: "break")
        self.text.bind("<<Clear>>", lambda e: "break")
        self.text.bind("<Button-3>", self._context_menu)
        self.text.bind("<Control-Insert>", lambda e: (self.copy_selection(), "break")[1])

    def _configure_tags(self):
        yahei = "Microsoft YaHei UI"
        self.text.tag_configure("h1", font=(yahei, 17, "bold"), foreground="#14324f",
                                spacing1=4, spacing3=8, lmargin1=2, lmargin2=2)
        self.text.tag_configure("h2", font=(yahei, 12, "bold"), foreground="#1f5f8b",
                                spacing1=14, spacing3=8, lmargin1=2, lmargin2=2)
        self.text.tag_configure("h3", font=(yahei, 10, "bold"), foreground="#3d6b8c",
                                spacing1=10, spacing3=3, lmargin1=2, lmargin2=2)
        self.text.tag_configure("body", font=(yahei, 10), foreground="#2f3b48",
                                spacing1=2, spacing3=2, lmargin1=4, lmargin2=4)
        self.text.tag_configure("indent", font=(yahei, 10), foreground="#44515e",
                                spacing1=2, spacing3=2, lmargin1=34, lmargin2=34)
        self.text.tag_configure("bullet", font=(yahei, 10), foreground="#2f3b48",
                                spacing1=2, spacing3=2, lmargin1=22, lmargin2=38)
        self.text.tag_configure("bullet2", font=(yahei, 10), foreground="#3b4b5c",
                                spacing1=1, spacing3=1, lmargin1=38, lmargin2=54)
        self.text.tag_configure("note", font=(yahei, 9), foreground="#758391",
                                spacing1=3, spacing3=3, lmargin1=24, lmargin2=24)
        self.text.tag_configure("sep", foreground="#dbe4ee", spacing1=8, spacing3=8)
        self.text.tag_configure("key", font=("Consolas", 9, "bold"),
                                background="#eaf3fb", foreground="#134a73")
        self.text.tag_configure("link", foreground="#0b63b6", underline=True)

    def set_text(self, content):
        self.text.delete("1.0", tk.END)
        self._insert_content((content or "").strip("\n"))
        self._add_links()
        self.text.mark_set("insert", "1.0")
        self.text.see("1.0")
        self.text.edit_reset()

    def get_text(self):
        return self.text.get("1.0", "end-1c")

    def _insert_content(self, content):
        lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        seen_title = False
        after_sep = False
        blank = 0
        last_heading = False
        for idx, raw in enumerate(lines):
            line = raw.rstrip()
            if not line.strip():
                if blank < 1 and not last_heading:
                    self.text.insert(tk.END, "\n")
                blank += 1
                continue
            blank = 0
            stripped = line.strip()
            next_line = next((x.strip() for x in lines[idx + 1:] if x.strip()), "")

            if re.fullmatch(r"[=\-─]{3,}", stripped):
                after_sep = True
                last_heading = True
                blank = 1
                continue
            if not seen_title:
                self._insert_inline(stripped, "h1")
                seen_title = True
                after_sep = False
                last_heading = True
                continue
            if after_sep:
                self._insert_inline(stripped, "h2")
                after_sep = False
                last_heading = True
                continue
            if stripped.startswith("【") and stripped.endswith("】"):
                self._insert_inline(stripped, "h3")
                last_heading = True
                continue
            if (stripped.startswith("[") and stripped.endswith("]")
                    and len(stripped) <= 24):
                self._insert_inline(stripped, "h3")
                last_heading = True
                continue

            m = re.match(r"^(\s*)[•·\-]\s*(.*)$", line)
            if m:
                indent = len(m.group(1).expandtabs(4))
                self._insert_inline("•  " + m.group(2), "bullet2" if indent >= 2 else "bullet")
                last_heading = False
                continue
            if re.match(r"^\s*\d+[.、]\s*\S.{0,30}[：:]$", line):
                self._insert_inline(stripped, "h3")
                last_heading = True
                continue
            if re.match(r"^\s*\d+[.、]\s+", line):
                self._insert_inline(stripped, "bullet")
                last_heading = False
                continue

            if re.match(r"^第[一二三四五六七八九十百0-9]+步[：:]", stripped):
                self._insert_inline(stripped, "h2")
                last_heading = True
                continue
            if re.match(r"^(示例|技巧|场景|Q)\s*\d*[：:]", stripped):
                self._insert_inline(stripped, "h3")
                last_heading = True
                continue
            if re.match(r"^A\s*\d+[：:]", stripped):
                self._insert_inline(stripped, "body")
                last_heading = False
                continue
            if len(stripped) <= 32 and stripped.endswith(("：", ":")):
                self._insert_inline(stripped, "h2")
                last_heading = True
                continue
            if (len(stripped) <= 24 and next_line.startswith(("•", "-", "·"))
                    and not stripped.endswith(("。", "！", "？", "；", "，", "、", "）", ")"))):
                self._insert_inline(stripped, "h3")
                last_heading = True
                continue
            if re.match(r"^\s{2,}\S", line):
                self._insert_inline(stripped, "indent")
                last_heading = False
                continue
            self._insert_inline(stripped, "body")
            last_heading = False

    def _insert_inline(self, line, tag):
        parts = re.split(r"(`[^`]+`)", line)
        for part in parts:
            if not part:
                continue
            if len(part) > 2 and part.startswith("`") and part.endswith("`"):
                self.text.insert(tk.END, part[1:-1], (tag, "key"))
            else:
                self.text.insert(tk.END, part, tag)
        self.text.insert(tk.END, "\n", tag)

    def _add_links(self):
        content = self.text.get("1.0", tk.END)
        for i, m in enumerate(re.finditer(r"https?://[^\s　-〿＀-￯]+", content)):
            url = m.group(0).rstrip(".,;)")
            start = f"1.0+{m.start()}c"
            end = f"1.0+{m.start() + len(url)}c"
            tag = f"link_{i}"
            self.text.tag_add("link", start, end)
            self.text.tag_add(tag, start, end)
            self.text.tag_bind(tag, "<Button-1>", lambda e, u=url: webbrowser.open(u))
            self.text.tag_bind(tag, "<Enter>", lambda e: self.text.config(cursor="hand2"))
            self.text.tag_bind(tag, "<Leave>", lambda e: self.text.config(cursor="arrow"))

    def _on_key(self, event):
        """除选择/复制/导航外一律拦截，保证只读但可复制。"""
        key = event.keysym
        ctrl = bool(event.state & 0x4)
        nav = {"Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next",
               "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
               "F11", "Escape"}
        if key in nav:
            return None
        if ctrl and key.lower() in ("c", "a"):
            return None
        return "break"

    def _context_menu(self, event):
        m = tk.Menu(self, tearoff=0)
        has_sel = bool(self.text.tag_ranges("sel"))
        m.add_command(label="复制选中", command=self.copy_selection,
                      state="normal" if has_sel else "disabled")
        m.add_command(label="全选", command=self.select_all)
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()
        return "break"

    def select_all(self):
        self.text.tag_add("sel", "1.0", "end-1c")
        self.text.mark_set("insert", "end-1c")
        self.text.see("insert")

    def copy_selection(self):
        if not self.text.tag_ranges("sel"):
            return self.copy_all()
        self._copy(self.text.get("sel.first", "sel.last"))

    def copy_all(self):
        self._copy(self.get_text())

    def _copy(self, text):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update_idletasks()
        if self.on_copy:
            self.on_copy(len(text))


def about_banner_path():
    roots = []
    try:
        roots.append(Path(sys._MEIPASS))
    except Exception:
        pass
    try:
        roots.append(Path(sys.executable).resolve().parent)
    except Exception:
        pass
    roots.append(Path(__file__).resolve().parent)
    for root in roots:
        p = root / 'icons' / 'about_banner.png'
        if p.is_file():
            return p
    return None


def open_log_file(parent=None):
    """打开日志所在目录并选中日志文件，由用户决定是否打开文本。"""
    try:
        path = diag_log.ensure_file()
        if os.name == 'nt':
            subprocess.Popen(['explorer', '/select,', str(path)])
        else:
            subprocess.Popen(['xdg-open', str(path.parent)])
    except Exception as e:
        from tkinter import messagebox
        messagebox.showerror("打开日志", f"打开日志目录失败：{e}", parent=parent)


REPOSITORY_URL = "https://github.com/fengye398-cpu/video_subtitle_cut"


def open_repository(parent=None):
    """打开项目 GitHub 仓库，供用户查看源码、更新和反馈。"""
    try:
        webbrowser.open(REPOSITORY_URL, new=2)
    except Exception as e:
        from tkinter import messagebox
        messagebox.showerror("GitHub 仓库", f"无法打开仓库地址：\n{REPOSITORY_URL}\n\n{e}", parent=parent)


def show_donation(parent=None):
    """支持项目：支付宝 / 微信收款码，自愿、不强制。"""
    win = tk.Toplevel(parent)
    win.withdraw()
    win.title("支持 SubtitleLearn")
    win.configure(bg="#ffffff")
    win.resizable(False, False)
    try:
        set_window_icon(win)
    except Exception:
        pass

    body = tk.Frame(win, bg="#ffffff", padx=26, pady=18)
    body.pack(fill=tk.BOTH, expand=True)

    tk.Label(body, text="谢谢你把 SubtitleLearn 用在真正需要的地方",
             bg="#ffffff", fg="#183a56",
             font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
    tk.Label(body,
             text="如果打赏了我会开心很久，但不打赏也没关系；请你尊重互联网开源精神，\n"
                 "不要向别人收取所谓的“软件资料收集费用”。\n"
                 "如果它帮你节省了时间、减少了重复劳动，欢迎自愿打赏支持。\n"
                 "金额随意，不打赏也完全不影响任何功能。",
             bg="#ffffff", fg="#526477", justify="left",
             font=("Microsoft YaHei UI", 10), wraplength=660).pack(
                 anchor="w", pady=(8, 2))
    tk.Label(body, text="感谢你的支持，愿它继续帮你更轻松地学习外语。",
             bg="#ffffff", fg="#7a4b16",
             font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", pady=(0, 14))

    self_photos = []
    try:
        photo = tk.PhotoImage(file=str(get_icon_path("donation/alipay_wechat_640.png")))
        self_photos.append(photo)
        tk.Label(body, image=photo, bg="#ffffff", bd=0).pack(
            anchor="center", pady=(0, 10))
    except Exception:
        tk.Label(body,
                 text="未找到收款码图片。\n请确认 icons/donation/alipay_wechat_640.png 存在。",
                 bg="#ffffff", fg="#526477", justify="center",
                 font=("Microsoft YaHei UI", 9),
                 wraplength=600).pack(pady=40)

    tk.Label(body, text="两种方式任选其一 · 每一份支持都感谢",
             bg="#ffffff", fg="#8a98a8",
             font=("Microsoft YaHei UI", 9)).pack(anchor="center")
    win.update_idletasks()
    w, h = 720, max(600, win.winfo_reqheight())
    try:
        px = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
        py = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
    except Exception:
        px = (win.winfo_screenwidth() - w) // 2
        py = (win.winfo_screenheight() - h) // 2
    win.geometry(f"{w}x{h}+{max(0, px)}+{max(0, py)}")
    try:
        win.transient(parent)
    except Exception:
        pass
    win.deiconify()
    win.lift()
    win.focus_set()
    win._donation_photos = self_photos
    win.bind("<Escape>", lambda e: win.destroy())
    return win


class AboutWindow(tk.Toplevel):
    """固定大小的关于窗口：图标、版本、日志位置。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.withdraw()
        self.title("关于 SubtitleLearn")
        self.resizable(False, False)
        self.configure(bg='#ffffff')
        set_window_icon(self)
        body = tk.Frame(self, bg='#ffffff')
        body.pack(fill=tk.BOTH, expand=True)
        content = tk.Frame(body, bg='#ffffff')
        content.place(relx=0.5, rely=0.5, anchor='center')
        banner = about_banner_path()
        if banner:
            try:
                self._photo = tk.PhotoImage(file=str(banner))
                tk.Label(content, image=self._photo, bg='#ffffff', bd=0).pack(
                    pady=(0, 4))
            except Exception:
                pass
        try:
            version = str(get_app_info().get('version') or '')
        except Exception:
            version = ''
        try:
            build_src = Path(sys.executable if getattr(sys, 'frozen', False) else __file__)
            build_date = datetime.fromtimestamp(build_src.stat().st_mtime).strftime('%Y-%m-%d')
        except Exception:
            build_date = ''
        info_card = tk.Frame(content, bg='#f7f9fc',
                             highlightthickness=1, highlightbackground='#e3e9f0')
        info_card.pack(fill=tk.X, padx=30, pady=(7, 3))
        tk.Label(info_card, text=f'版本 {version}', bg='#f7f9fc', fg='#14324f',
                 font=('Microsoft YaHei UI', 15, 'bold')).pack(pady=(8, 0))
        tk.Label(info_card, text=f'Build {build_date}', bg='#f7f9fc', fg='#7f91a3',
                 font=('Microsoft YaHei UI', 9)).pack(pady=(1, 8))
        tk.Label(content, text='字幕学习 · 日语注音 · 本地 ASR · 网页 AI 多站点', bg='#ffffff',
                 fg='#8a9aab', font=('Microsoft YaHei UI', 9)).pack(pady=(1, 5))

        bar = tk.Frame(content, bg='#ffffff')
        bar.pack(pady=(2, 8))
        tk.Button(bar, text='GitHub 仓库', command=lambda: open_repository(self),
                  bg='#eef3f8', fg='#174f78', activebackground='#dce9f4',
                  relief='flat', padx=14, pady=4).pack(side='left', padx=4)
        tk.Button(bar, text='打开日志', command=lambda: open_log_file(self),
                  bg='#eef3f8', fg='#174f78', activebackground='#dce9f4',
                  relief='flat', padx=14, pady=4).pack(side='left', padx=4)
        self.update_idletasks()
        w, h = 520, 380
        try:
            px = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            py = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
        except Exception:
            px = (self.winfo_screenwidth() - w) // 2
            py = (self.winfo_screenheight() - h) // 2
        self.geometry(f"{w}x{h}+{max(0, px)}+{max(0, py)}")
        self.transient(parent)
        self.grab_set()
        self.deiconify()
        self.lift()
        self.focus_set()
        self.bind('<Escape>', lambda e: self.destroy())


class HelpWindow(tk.Toplevel):
    """帮助窗口：侧边栏目录 + 阅读卡片，所有正文可选中/复制。"""

    def __init__(self, parent, on_close_callback=None):
        super().__init__(parent)
        self.withdraw()
        self.parent = parent
        self.on_close_callback = on_close_callback

        self.title("SubtitleLearn - 帮助中心")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        try:
            from ui.dpi import scale_px
            base_w, base_h = scale_px(760), scale_px(520)
            max_w, max_h = scale_px(1040), scale_px(820)
        except Exception:
            base_w, base_h, max_w, max_h = 760, 520, 1040, 820
        w = min(max_w, max(base_w, sw - 80))
        h = min(max_h, max(base_h, sh - 100))
        self.geometry(f"{w}x{h}")
        self.minsize(base_w, base_h)
        self.configure(bg="#f4f7fb")
        set_window_icon(self)

        self.fullscreen = False
        self.bind("<F11>", self.toggle_fullscreen)
        self.bind("<Escape>", self.exit_fullscreen)

        self._pages = []
        self._page_views = {}
        self._page_frames = {}
        self._page_buttons = {}
        self._page_labels = {}
        self._current_key = None
        self._about_window = None

        self.create_widgets()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.center_window()
        self.deiconify()
        self.lift()

    def show_about(self):
        if self._about_window is not None:
            try:
                if self._about_window.winfo_exists():
                    self._about_window.lift()
                    return
            except tk.TclError:
                pass
        self._about_window = AboutWindow(self)
        self._about_window.bind('<Destroy>', lambda e: setattr(self, '_about_window', None), add='+')

    def _on_close(self):
        if self.on_close_callback:
            self.on_close_callback()
        self.destroy()

    def center_window(self):
        self.update_idletasks()
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 1 or h <= 1:
            w, h = 1040, 760
        x = (self.winfo_screenwidth() // 2) - (w // 2)
        y = (self.winfo_screenheight() // 2) - (h // 2)
        self.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")

    def toggle_fullscreen(self, event=None):
        self.fullscreen = not self.fullscreen
        self.attributes("-fullscreen", self.fullscreen)
        return "break"

    def exit_fullscreen(self, event=None):
        self.fullscreen = False
        self.attributes("-fullscreen", False)
        return "break"

    def create_widgets(self):
        shell = tk.Frame(self, bg="#f4f7fb")
        shell.pack(fill=tk.BOTH, expand=True)

        header = tk.Frame(shell, bg="#123b5d")
        header.pack(fill=tk.X)

        left = tk.Frame(header, bg="#123b5d")
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=24, pady=(12, 10))
        tk.Label(left, text="SubtitleLearn 帮助中心", bg="#123b5d", fg="#ffffff",
                 font=("Microsoft YaHei UI", 19, "bold")).pack(anchor="w")
        tk.Label(left, text="字幕搜索 · 片段循环 · 字幕编辑器 · 项目同步 · 导出",
                 bg="#123b5d", fg="#b9d4ea",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(5, 0))

        body = tk.Frame(shell, bg="#f4f7fb")
        body.pack(fill=tk.BOTH, expand=True, padx=18, pady=(14, 14))

        sidebar = tk.Frame(body, bg="#eaf1f7", width=188)
        sidebar.pack(side=tk.LEFT, fill=tk.Y)
        sidebar.pack_propagate(False)
        tk.Label(sidebar, text="目  录", bg="#eaf1f7", fg="#8194a6",
                 font=("Microsoft YaHei UI", 9, "bold"),
                 anchor="w").pack(fill=tk.X, padx=18, pady=(14, 8))

        self.page_host = tk.Frame(body, bg="#ffffff", highlightthickness=1,
                                  highlightbackground="#dbe4ee")
        self.page_host.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(12, 0))

        sections = [
            ("overview", "功能速览", self.create_overview_tab),
            ("intro", "软件介绍", self.create_intro_tab),
            ("quickstart", "快速入门", self.create_quickstart_tab),
            ("search", "搜索与过滤", self.create_search_filter_tab),
            ("features", "功能详解", self.create_features_tab),
            ("editor", "字幕编辑器", self.create_editor_tab),
            ("faq", "常见问题", self.create_faq_tab),
            ("mpv", "MPV 快捷键", self.create_mpv_keys_tab),
            ("changelog", "版本更新", self.create_changelog_tab),
        ]
        self._sections = sections
        self._builders = {key: builder for key, _label, builder in sections}
        for key, label, _builder in sections:
            page = tk.Frame(self.page_host, bg="#ffffff")
            page.place(relx=0, rely=0, relwidth=1, relheight=1)
            self._page_frames[key] = page
            self._page_views[key] = None
            self._page_labels[key] = label

            btn = tk.Button(sidebar, text="   " + label, anchor="w", relief="flat", bd=0,
                            bg="#eaf1f7", fg="#334b60", activebackground="#dce9f5",
                            activeforeground="#123b5d", highlightthickness=0,
                            font=("Microsoft YaHei UI", 10), padx=10, pady=7,
                            cursor="hand2", command=lambda k=key: self.show_page(k))
            btn.pack(fill=tk.X, padx=8, pady=1)
            self._page_buttons[key] = btn

        tk.Button(sidebar, text="   支持项目", anchor="w", relief="flat", bd=0,
                  bg="#fff4e5", fg="#8a4b00", activebackground="#ffe7c2",
                  activeforeground="#6b3a00", highlightthickness=0,
                  font=("Microsoft YaHei UI", 10), padx=10, pady=7,
                  cursor="hand2", command=lambda: show_donation(self)).pack(
                      side=tk.BOTTOM, fill=tk.X, padx=8, pady=1)
        tk.Button(sidebar, text="   关于", anchor="w", relief="flat", bd=0,
                  bg="#eaf1f7", fg="#334b60", activebackground="#dce9f5",
                  activeforeground="#123b5d", highlightthickness=0,
                  font=("Microsoft YaHei UI", 10), padx=10, pady=7,
                  cursor="hand2", command=self.show_about).pack(
                      side=tk.BOTTOM, fill=tk.X, padx=8, pady=(6, 10))

        self.show_page("overview")

    def _help_text(self, parent):
        view = HelpTextView(parent)
        view.pack(fill=tk.BOTH, expand=True)
        self._pages.append(view)
        return view

    def _build_page(self, key):
        """按需构建页面：首次打开只构建当前页，其余页第一次点开时再建。"""
        if self._page_views.get(key) is not None:
            return self._page_views[key]
        builder = self._builders.get(key)
        frame = self._page_frames.get(key)
        if builder is None or frame is None:
            return None
        before = len(self._pages)
        builder(frame)
        view = self._pages[before] if len(self._pages) > before else None
        # 关于页不使用 HelpTextView，也要标记为已构建，否则每次点“关于”都会重复追加控件
        self._page_views[key] = view if view is not None else True
        return view

    def show_page(self, key):
        frame = self._page_frames.get(key)
        if frame is None:
            return
        self._build_page(key)
        frame.lift()
        self._current_key = key
        for k, btn in self._page_buttons.items():
            if k == key:
                btn.config(bg="#0f5c8f", fg="#ffffff",
                           font=("Microsoft YaHei UI", 10, "bold"))
            else:
                btn.config(bg="#eaf1f7", fg="#334b60",
                           font=("Microsoft YaHei UI", 10))


    def create_overview_tab(self, parent):
        """创建功能速览标签页：首次打开帮助先看这一页"""
        text_widget = self._help_text(parent)

        overview_text = """
功能速览

【这个软件解决什么问题】
把带字幕的外语视频变成可以逐句精听、跟读和做 Anki 卡片的句子库，省去手动剪视频、对时间轴和逐句做卡。

一句话：主程序负责选句、切割和同步字幕；字幕编辑器负责逐句精听、跟读和 Anki 制卡。

【主要功能】
• 视频导入与项目管理：把一个视频和对应字幕导入成项目，统一管理片段、SRT、切片文件和数据库记录。
• 按字幕切割：按每条字幕的起止时间把视频/音频切成独立片段。
• 连续切割：从第一条选中开始到最后一条结束切一整条，保留中间所有内容，适合连续观看。
• 批量与跨项目导出：多个项目可以加入队列批量导出，跨项目时统一编码参数后合并成一个视频。
• 快速/重新编码导出：快速模式适合同源片段，重新编码可统一分辨率、帧率和画质，适合跨项目合并。
• 片段命名与输出：支持按序号或“序号+字幕”命名，自动生成片段视频、音频、字幕和合并成品。
• 跟读模式导出：在句子之间插入自定义停顿或重复，导出适合影子跟读和逐句精听的音频或视频。
• Anki 制卡（字幕编辑器）：在字幕编辑器选中字幕后右键“导到Anki”，批量导出带音频、截图、短视频和原文/译文字段的 Anki 卡片。
• 字幕编辑窗口：在表格里改原文、译文和时间，支持增删、合并、拆分，保存 SRT 或同步回主程序项目；编辑器和主程序字幕表共用「字幕表字号」，可在 设置 → 编辑 调整。
• 波形时间轴：在波形上直接拖动字幕起止、点句跳转，所见即所得地校正时间轴。
• 逐句播放与循环：支持单句循环、多句连续播放、A-B 循环和帧级临时区间，适合反复精听。
• 播放控制：可调倍速、后退/前进、隐藏播放器只听音频，常用快捷键可自定义。
• 播放进度：打开视频时自动恢复该视频上次的播放位置，恢复后保持暂停；按视频分别记忆，关闭或切换时保存。
• 字幕显示模式：播放器字幕可切换原文+译文、只原文、只译文或全隐藏，字幕表列同步变化。
• 查词助手：选中句子打开查词/笔记窗口，可复制文本，结果不写回字幕；导入 Yomitan 或 MDX 词典后鼠标悬停单词即可查词，也可选中词后按 `Ctrl` 键；MDX 词条里点击英文例句可切换中文翻译。
• 查词结果词头右侧有 `词` / `音` 小按钮：`词` 只复制单词，`音` 只复制假名/拼音/音标，避免鼠标选中 ruby 时把单词和假名一起复制；英语、日语、中文词典都按词条自带的 reading 复制。
• AI 助手：查词助手顶部有 `词典` / `AI` 页签，可直接提问；支持提示词、历史会话、流式回答、上下文轮数和回答字号。`发送` 带勾选的提示词，`纯发送` 只跳过勾选的提示词；两种发送都不再自动带当前字幕/查词。要接近原生 API，还需清空系统提示词、将上下文轮数设为 0 并关闭联网搜索。
• 语音转文字：AI 工具栏 `语音` 可选择音频文件，或直接输入 WAV/MP3 等路径，调用 DeepSeek ASR 转成文字填入输入框。
• 草稿快捷：草稿栏右侧 `复制` 一键复制原文，`问 AI` 切到 AI 页并填入输入框。
• 编辑器内导出片段：在字幕编辑窗口里按当前设置直接导出选中句子，不弹额外导出对话框。
• 片段合并：把已导出的 chunks 重新合并，可设置句子间隔，适合二次剪辑。
• 附加音视频工具：附带视频转音频、字幕压制、字幕提取等常用工具，减少在多个软件之间切换。
• 网页 AI：编辑器 文件 → 工具 → 网页 AI，查词助手也有一个入口；一个窗口内切换 DeepSeek / Kimi / 千问 / 豆包 / 智谱清言 / 讯飞星火 / 腾讯元宝 / 文心一言，各站独立登录 profile，程序只自动填入原文。查词助手或字幕表按 Enter 可打开/切换网页 AI；Ctrl+Enter 发送，Ctrl+Shift+Enter 强制发送网页 AI；网页 AI 页面内单独 Enter / Shift+Enter 保持网页原行为，也不会自动抓取回答或使用 API。
• 本地语音识别：设置 → AI → 语音识别 → 本地模型。英语整片优先 Cohere Transcribe 2.0 GGUF（推荐 Q8_0），本机英语时间轴按这条路径优化，建议不要选 Whisper 作为英语主识别；日语全片暂未充分适配，不建议用本机直接生成整部日语字幕，Whisper 只保留为可选补漏。whisper.cpp 选择 ggml-*.bin，模型下载：https://huggingface.co/ggerganov/whisper.cpp/tree/main ；Cohere Transcribe 2 选择 *.gguf，模型下载：https://huggingface.co/handy-computer/cohere-transcribe-2.0-gguf 。Cohere 使用内置 Vulkan/CPU 运行库，whisper.cpp 首次识别启动本地 whisper-server，均不做云端上传。模型由用户自行下载，FFmpeg 仍使用用户已配置的版本。
• 提取音频支持 0.2×–3.0× 变速：倍速框可填 `1.5`，也可填 `1.5,2.0` 一次排队导出多个版本；输出名带 `_1.5x` / `_2.0x`，上次倍速会记住。
• 存储管理：管理项目、切片文件和数据库备份，避免误删和同步冲突。
• AI 注音：编辑器 设置 → 音标 开启后，首次生成 / 重新生成全部音标 调用 设置 → AI 的模型；普通编辑、导出离线；AI 失败回退完整离线；不写 .ruby.json。AI 状态和规则保存在用户目录 .video_subtitle_app\data，换新分发包/升级版本不会重复确认。
• 规则与日志：AI 改动清单可把认可的读音沉淀为 context_rules.txt / ai_veto.txt；统一日志在用户目录 .video_subtitle_app\logs，帮助 → 关于 → 打开日志。
• 启动流程：默认先打开字幕编辑器，可直接拖入视频/字幕编辑；“存为项目”后，点“项目库”或关闭编辑器即可回到主窗口。

【备注】
Anki 制卡需要本机运行 Anki 并安装 AnkiConnect；普通切割、跟读和导出不需要 Anki。Anki 制卡只在字幕编辑器中操作，主程序界面没有这个入口。
        """

        text_widget.set_text(overview_text)

    def create_intro_tab(self, parent):
        """创建软件介绍标签页"""
        text_widget = self._help_text(parent)
        
        intro_text = """
SubtitleLearn - 外语学习字幕片段工具

SubtitleLearn 是一款专为外语学习者设计的视频字幕处理工具。
通过智能的字幕搜索和片段提取功能，帮助用户高效学习外语。

核心特色：

智能字幕搜索
• 在众多视频中输入关键词，快速找到包含该词汇的所有片段
• 支持精确匹配和模糊搜索

片段循环播放
• 自动提取包含目标词汇的视频片段
• 支持单个片段或批量片段循环播放
• 可调节播放速度和重复次数

灵活导出功能
• 导出包含目标词汇的视频片段和对应字幕
• 支持导出纯对白视频（自动删除无对白部分）
• 多种格式选择，便于在不同设备上学习

学习效率提升
• 集中学习特定词汇的使用场景
• 通过重复观看加深记忆
• 支持制作个人学习素材库

字幕编辑器（项目模式）：
• 从主程序直接打开整个项目，在波形里批量校正时间轴和文字
• 同步回项目时保留未改动片段的 id，自动清理失效的切割文件
• 项目下拉框、字幕表行、存储管理项目列表右键都能打开

适用场景：
• 外语词汇学习和巩固
• 语音语调模仿练习
• 制作个人学习资料
• 语言教学辅助工具

技术特点：
• 支持多种视频和字幕格式
• 高精度时间轴同步
• 智能字幕匹配算法
• 用户友好的操作界面
        """
        
        text_widget.set_text(intro_text)
    
    def create_quickstart_tab(self, parent):
        """创建快速入门标签页"""
        text_widget = self._help_text(parent)
        
        quickstart_text = """
快速入门指南

启动后默认先进入字幕编辑器：
• 新内容：直接把视频/字幕拖进编辑器，编辑后 文件 → 存为项目
• 已有项目：点工具栏“项目库”，在项目列表里打开编辑器
• 想恢复旧启动方式：编辑器 设置 → 启动，取消“启动时先进入字幕编辑器”，重启程序后生效

第一步：准备材料
1. 准备视频文件（支持 MP4、MKV 等格式）
2. 准备对应的字幕文件（支持 SRT格式）
3. 确保视频和字幕文件同名且在同一目录下

第二步：导入已有项目（可选）
1. 点“项目库”回到主程序
2. 点击"导入视频"
3. 选择视频文件，软件会自动查找对应字幕
4. 如果字幕未自动找到，可手动选择字幕文件
5. 设置项目名称和保存位置

第三步：搜索目标词汇
1. 在搜索框中输入要学习的词汇
2. 选择搜索模式：
   • 精确匹配：完全匹配输入的词汇
   • 模糊搜索：包含输入词汇的片段
3. 点击"搜索"按钮开始查找

第四步：预览和播放
1. 在搜索结果中选择感兴趣的片段
2. 使用"播放视频"功能观看完整片段
3. 可调节播放速度和重复次数

第五步：导出学习材料
1. 选择要导出的片段（可多选）
2. 选择导出格式：
   • 视频+字幕：完整的学习材料
   • 纯对白视频：去除无对白部分
   • 仅字幕：文本学习材料
3. 设置导出参数并开始导出

第六步：用字幕编辑器批量校正
1. 三种入口：项目下拉框右键、字幕表行右键、存储管理项目列表右键 → “打开编辑器”
2. 从字幕行进入会自动选中并跳到那一条，整个项目一起载入
3. 改完按 Ctrl+S 只写项目 SRT；要写回数据库点“文件 → 同步回主程序项目”
4. 同步前会显示修改/新增/删除条数，并备份 app.db；主程序里同一项目被改过时会提示，默认取消

小贴士：
• 建议先从简单词汇开始练习
• 可以创建不同主题的项目分类管理
• 定期整理和复习导出的学习材料
• 利用重复播放功能加强记忆
• 暂时不支持GPU加速切割导出
• 1791行字幕，重新编码下片段切割用时12分35秒（电脑差异仅供参考）
• 1780行字幕，导出到Anki用时1小时4分17秒,切割参数都用默认的（电脑差异仅供参考）
• 电脑配置:6 核 12 线程、15.84GB 内存、当前可用 4.62GB
• CPU:Intel Core i5-11400H @ 2.70GHz
• FFmpeg版本：ffmpeg version n6.1.2-27-ge16ff06adb-20250331

        """
        
        text_widget.set_text(quickstart_text)

    def create_search_filter_tab(self, parent):
        """创建搜索与过滤标签页"""
        text_widget = self._help_text(parent)

        search_filter_text = """
搜索与过滤使用场景举例

========================================
1. 文本搜索 - 模糊搜索 (fuzzy)
========================================

示例1: 搜索单词
  输入: hello
  匹配: Hello world / say hello to you / hello!
  不匹配: hell / helo

示例2: 搜索短语
  输入: thank you
  匹配: Thank you / thank you very much / Thanks, thank you
  不匹配: thanks / thank

示例3: 中文搜索
  输入: 你好
  匹配: 你好 / 你好吗 / 跟你好好说
  不匹配: 你 / 好


========================================
2. 文本搜索 - 精确搜索 (exact)
========================================

示例1: 精确匹配单词
  输入: hello
  匹配: hello (完全一样)
  不匹配: Hello / hello! / say hello

示例2: 精确匹配短语
  输入: Good morning
  匹配: Good morning (完全一样)
  不匹配: Good morning! / Good morning everyone / good morning

示例3: 精确匹配中文
  输入: 早上好
  匹配: 早上好 (完全一样)
  不匹配: 早上好! / 早上好啊


========================================
3. 文本搜索 - 正则搜索 (regex)
========================================

示例1: 以某词开头
  输入: ^Hello
  匹配: Hello world / Hello everyone
  不匹配: Say Hello / Hi Hello

示例2: 以某词结尾
  输入: world\W*$
  匹配: Hello world / beautiful world/ world!
  不匹配: world is 

示例3: 开头和结尾组合
  输入: ^Hello.*world$
  匹配: Hello world / Hello beautiful world
  不匹配: Say Hello world / Hello world!

示例4: 多个关键词 (或关系)
  输入: hello|hi|hey
  匹配: hello there / hi everyone / hey you
  不匹配: good morning / bye

示例5: 疑问句查找
  输入: ^How|^What|^Where|^When|^Why
  匹配: How are you / What is this / Where are you
  不匹配: I know how / Tell me what

示例6: 单词边界 - 匹配完整单词 (\\b)
  输入: \\bcat\\b
  匹配: cat / a cat / cat. / the cat is
  不匹配: catch / concatenate / tomcat

  说明: \\b 表示单词边界, 用于精确匹配完整单词

示例7: 单词边界 - 匹配以某词开头的单词
  输入: \\bhello
  匹配: hello / hello123 / helloworld
  不匹配: ohello / say hello (hello前有其他字母)

示例8: 单词边界 - 匹配以某词结尾的单词
  输入: ing\\b
  匹配: running / singing / playing
  不匹配: ingredient / ingot

示例9: 单词边界 - 精确匹配"is"(避免匹配this/his)
  输入: \\bis\\b
  匹配: is / it is / is good
  不匹配: this / his / island

示例10: 单词边界 + 多个关键词
  输入: \\b(hello|hi|hey)\\b
  匹配: hello / hi there / hey!
  不匹配: helloworld / ohello / hiya

示例11: 查找所有过去式动词 (ed结尾)
  输入: \\w+ed\\b
  匹配: played / walked / finished / loved
  不匹配: red / bed (不是ed结尾的动词)

示例12: 查找所有ing形式动词
  输入: \\b\\w+ing\\b
  匹配: running / playing / singing
  不匹配: thing / ring (不是动词ing形式)

注意: \\b 只对英文字母数字有效, 中文不适用


========================================
4. 文本搜索 - 上下文扩展
========================================

示例: 查看关键词的上下文语境
  搜索词: important
  设置: 上下文前2行 + 后2行
  结果显示:
    [上文] I want to tell you something
    [上文] This is very
    [匹配] important for our project
    [下文] Please remember this
    [下文] Thank you for listening

  说明: 搜索框右侧勾选"上下文扩展"并设置行数


========================================
5. 时长过滤 - 小于 (<)
========================================

重要: 时长过滤填在搜索框，不是“时间区间”的开始/结束时间框。

示例1: 小于3秒
  输入: <00:00:03,000
  匹配: 时长2.9秒 / 时长1秒 / 时长0.5秒
  不匹配: 时长3秒 / 时长3.1秒 / 时长5秒

示例2: 小于10秒
  输入: <00:00:10,000
  匹配: 时长9.9秒 / 时长5秒 / 时长1秒
  不匹配: 时长10秒 / 时长12秒


========================================
6. 时长过滤 - 小于等于 (<=)
========================================

示例1: 小于等于3秒
  输入: <=00:00:03,000
  匹配: 时长3秒 / 时长2.5秒 / 时长1秒
  不匹配: 时长3.1秒 / 时长5秒

示例2: 小于等于5秒
  输入: <=00:00:05,000
  匹配: 时长5秒 / 时长4秒 / 时长2秒
  不匹配: 时长5.1秒 / 时长10秒


========================================
7. 时长过滤 - 大于 (>)
========================================

示例1: 大于10秒
  输入: >00:00:10,000
  匹配: 时长10.1秒 / 时长12秒 / 时长20秒
  不匹配: 时长10秒 / 时长9.9秒 / 时长5秒

示例2: 大于5秒
  输入: >00:00:05,000
  匹配: 时长5.1秒 / 时长8秒 / 时长15秒
  不匹配: 时长5秒 / 时长3秒


========================================
8. 时长过滤 - 大于等于 (>=)
========================================

示例1: 大于等于10秒
  输入: >=00:00:10,000
  匹配: 时长10秒 / 时长12秒 / 时长20秒
  不匹配: 时长9.9秒 / 时长5秒

示例2: 大于等于3秒
  输入: >=00:00:03,000
  匹配: 时长3秒 / 时长5秒 / 时长10秒
  不匹配: 时长2.9秒 / 时长1秒


========================================
9. 时长过滤 - 范围组合
========================================

示例1: 3到8秒之间 (包含边界)
  输入: >=00:00:03,000 <=00:00:08,000
  匹配: 时长3秒 / 时长5秒 / 时长8秒
  不匹配: 时长2.9秒 / 时长8.1秒

示例2: 3到8秒之间 (不包含边界)
  输入: >00:00:03,000 <00:00:08,000
  匹配: 时长3.1秒 / 时长5秒 / 时长7.9秒
  不匹配: 时长3秒 / 时长8秒

示例3: 5到15秒之间
  输入: >00:00:05,000 <=00:00:15,000
  匹配: 时长5.1秒 / 时长10秒 / 时长15秒
  不匹配: 时长5秒 / 时长15.1秒


========================================
10. 时间区间过滤
========================================

说明: “时间区间”只按视频位置过滤；查片段时长请在搜索框输入，例如 <=00:00:02,000。

示例1: 电影开头5分钟
  设置: 开始时间=0秒, 结束时间=300秒
  匹配: 片段时间在0-300秒区间内的所有字幕
  不匹配: 片段开始时间>300秒

示例2: 电影5-10分钟片段
  设置: 开始时间=300秒, 结束时间=600秒
  匹配: 片段时间在300-600秒区间内的所有字幕
  不匹配: 片段完全在此区间外

示例3: 电影10分钟后的所有内容
  设置: 开始时间=600秒, 结束时间=不限制
  匹配: 片段开始时间>=600秒的所有字幕


========================================
11. 项目范围 - 单项目搜索
========================================

示例1: 在单个视频中搜索
  项目选择: [视频] Friends S01E01
  搜索: coffee
  匹配: 该集中所有包含"coffee"的字幕
  不匹配: 其他集(S01E02等)中的"coffee"

示例2: 在单个音频中搜索
  项目选择: [音频] BBC News 2024-01-01
  搜索: president
  匹配: 该音频中所有包含"president"的字幕
  不匹配: 其他音频中的"president"


========================================
12. 项目范围 - 全局搜索
========================================

示例: 跨所有项目搜索
  项目选择: 全部视频
  搜索: thank you
  匹配: 所有已导入项目中包含"thank you"的字幕
  结果示例:
    [视频] Friends S01E01 - 第23行: Thank you
    [视频] Friends S01E02 - 第45行: Thank you so much
    [音频] BBC News - 第12行: thank you


========================================
13. 组合过滤使用
========================================

示例1: 文本 + 时长组合
  步骤1: 搜索"how are you" (找到50个结果)
  步骤2: 清空搜索框, 输入"<=00:00:05,000" (筛选短片段)
  最终: 需要分两次搜索操作

示例2: 项目 + 文本 + 上下文
  步骤1: 选择项目"[视频] TED演讲"
  步骤2: 搜索"innovation"
  步骤3: 勾选"上下文扩展"前后各3行
  结果: 在指定视频中查看关键词的完整语境


========================================
14. 实际应用场景
========================================

场景1: 学习单词"awesome"的用法
  操作: 模糊搜索"awesome"
  结果: 找到所有包含该词的对话场景

场景2: 精确学习单词"is"的用法(不包含this/his等)
  操作: 正则搜索"\\bis\\b"
  结果: 只匹配完整单词"is", 排除this/his/island等

场景3: 查找适合跟读的短句
  操作: 时长过滤"<=00:00:05,000"
  结果: 找到所有5秒以内的短句

场景4: 复习电影开头10分钟
  操作: 时间区间过滤(0-600秒)
  结果: 显示开头10分钟的所有字幕

场景5: 制作3-8秒学习卡片
  操作: 时长范围">00:00:03,000 <=00:00:08,000"
  结果: 找到3-8秒片段

场景6: 查找所有疑问句
  操作: 正则搜索"^How|^What|^Where|^When|^Why"
  结果: 找到所有疑问句开头的字幕

场景7: 查找所有过去式动词学习
  操作: 正则搜索"\\w+ed\\b"
  结果: 找到played/walked/finished等过去式动词

场景8: 查找所有进行时动词
  操作: 正则搜索"\\b\\w+ing\\b"
  结果: 找到running/playing/singing等ing形式

场景9: 批量查找打招呼用语(完整单词)
  操作: 正则搜索"\\b(hello|hi|hey)\\b"
  结果: 只匹配hello/hi/hey完整单词, 不匹配helloworld等


========================================
15. 搜索状态持久化
========================================

系统自动保存当前搜索条件:
- 翻页保持: 翻到第5页时依然保持搜索结果
- 状态显示: 状态栏提示当前搜索条件
- 清空重置: 清空搜索框后恢复全部片段


========================================
16. 快捷键
========================================

Ctrl+F: 快速定位到搜索框
F5: 刷新数据
ESC: 清空搜索结果


========================================
17. 高级技巧
========================================

技巧1: 先文本后时长
  先用文本搜索缩小范围, 再用时长过滤精确定位

技巧2: 正则表达式批量查找
  用正则搜索"^How|^What"找出所有疑问句

技巧3: 上下文理解语境
  搜索单词时开启"上下文扩展", 查看完整对话

技巧4: 时间区间提取章节
  用时间区间过滤提取电影精彩片段
        """

        text_widget.set_text(search_filter_text)

    def create_features_tab(self, parent):
        """创建功能详解标签页"""
        text_widget = self._help_text(parent)

        features_text = """
功能详解

========================================
一、项目导入
========================================

[功能说明]
导入视频和字幕文件，自动切割成可搜索的片段

[使用场景]
- 场景1: 导入单个美剧/电影学习特定词汇
- 场景2: 批量导入整季美剧建立学习素材库

[操作步骤]

1. 单文件导入模式:
   (1) 点击"导入项目"按钮
   (2) 选择视频文件
   (3) 软件自动查找同名字幕（或手动选择）
   (4) 等待切割完成（显示进度日志）

2. 批量导入模式:
   (1) 点击"导入项目"按钮
   (2) 切换到"批量导入（扫描目录）"
   (3) 选择包含多个视频的目录
   (4) 软件自动扫描并匹配视频-字幕对
   (5) 点击"开始导入"批量处理

[注意事项]
- 字幕必须是UTF-8编码的SRT格式
- 视频和字幕文件名需相同（扩展名除外）
- 过短片段(<200ms)会弹窗提示，建议过滤

[实际例子]
例: 导入《老友记》第1季第1集
- 准备文件: Friends.S01E01.mp4 + Friends.S01E01.srt
- 导入后生成: 项目"Friends.S01E01"，包含约300个字幕片段
- 可搜索关键词如"coffee"找到所有相关对白场景


========================================
二、搜索与过滤
========================================

[功能说明]
在导入的视频中快速查找包含特定词汇的片段

[使用场景]
- 场景1: 学习单词"awesome"的实际用法
- 场景2: 查找时长3-5秒的短句练习口语
- 场景3: 复习视频前10分钟的所有对白

[操作步骤]

1. 文本搜索:
   (1) 在搜索框输入关键词，如"awesome"
   (2) 选择搜索模式: 模糊（推荐）/精确/正则
   (3) 点击搜索，结果列表显示所有匹配片段
   (4) 可勾选"上下文扩展"显示前后几行字幕

2. 时长过滤:
   搜索框输入: >00:00:03,000 <=00:00:05,000
   查找3-5秒的片段

3. 时间区间过滤:
   (1) 点击搜索框右侧的"时间区间"按钮
   (2) 设置开始时间和结束时间
   (3) 筛选指定时间段的片段

[实际例子]

例1: 搜索"awesome"
- 输入"awesome" -> 模糊搜索
- 结果: 找到12个片段，显示"That's awesome!"等用法

例2: 筛选短句
- 输入: <=00:00:03,000
- 结果: 所有3秒以内的短句，适合跟读练习


========================================
三、播放功能
========================================

[功能说明]
预览片段内容，支持重复播放和连续播放

[使用场景]
- 场景1: 重复播放单个片段练习发音
- 场景2: 连续播放多个片段沉浸式学习

[操作步骤]

1. 片段播放模式（默认）:
   (1) 选中一个或多个片段
   (2) 点击"播放视频"或双击片段
   (3) 设置"片段重复"次数（右上角，如5次）
   (4) 每个片段播放5次后自动跳到下一个

2. 连续播放模式:
   (1) 切换播放模式为"连续播放"
   (2) 选中多个片段
   (3) 播放整个时间区间，完整字幕显示

3. 跳转模式设置:
   - MPV播放器支持"智能"（快速但略不准）和"精确"（慢但准确）
   - 默认"精确"模式即可

[快捷键]
- ESC: 停止播放
- 空格: 暂停/继续（MPV默认）
- 左右箭头: 快进/快退（MPV默认）
- Delete: 删除选中的字幕片段
- Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z: 撤销 / 重做“删除片段”（只在主窗口生效；搜索框等输入框里仍是文本撤销）

[实际例子]
例: 练习"How are you doing"的语调
- 搜索"how are you" -> 找到5个片段
- 设置重复5次
- 点击播放 -> 每个片段播放5次，跟读模仿


========================================
四、导出功能
========================================

[功能说明]
导出选中的片段为独立视频，方便离线学习或分享

[使用场景]
- 场景1: 导出所有包含"thank you"的片段制作学习视频
- 场景2: 导出单个项目的精选片段到手机观看
- 场景3: 跨多个视频导出片段合并为主题学习视频

[操作步骤]

1. 快速添加到队列:
   (1) 选中片段 -> 右键菜单"快速添加到队列"
   (2) 使用上次的导出配置，立即加入队列

2. 配置后添加:
   (1) 选中片段 -> 点击"导出项目"
   (2) 设置输出目录、导出模式、质量参数
   (3) 点击"添加到队列"

3. 导出模式选择:
   - 标准模式: 也会重新编码，只支持预设速度和CRF和文件命名方式的自定义
   - 重新编码: 可调整分辨率/帧率/质量，速度比标准模式快一倍

4. 切割模式选择:
   - 连续切割: 片段间无间隔，适合流畅观看
   - 片段切割: 严格按时间轴，适合精确学习

[输出文件结构]

单项目导出:
  project_output/
  |-- project_name.mp4          # 合并后的完整视频
  |-- project_name.mp3          # 合并后的音频
  |-- project_name.srt          # 合并后的字幕
  |-- Calibrated_validated.srt  # 智能校准后的字幕（推荐使用）
  +-- chunks/                   # 单个片段文件夹
      |-- 001.mp4, 001.mp3, 001.srt
      |-- 002.mp4, 002.mp3, 002.srt
      +-- ...

跨项目导出:
  cross_project_output/
  |-- 合并视频、音频、字幕（同上）
  +-- chunks/ （包含来自不同视频的片段）

[注意事项]
- 跨项目导出可能因编码格式不同导致音画不同步
- 建议单项目分别导出后再用"片段合并"功能合并
- 校准后的字幕(Calibrated_validated.srt)时间轴更准确

[实际例子]
例: 导出"thank you"学习视频
- 搜索"thank you" -> 找到20个片段
- 全选 -> 点击"导出项目"
- 选择"标准模式" + "连续切割"
- 添加到队列 -> 自动处理
- 输出: 包含20个片段的合并视频 + 单独片段文件


========================================
五、队列管理
========================================

[功能说明]
管理批量导出任务，支持后台处理多个任务

[使用场景]
- 场景1: 同时导出多个搜索结果，避免重复操作
- 场景2: 添加任务后最小化窗口，后台自动处理

[操作步骤]

1. 查看队列:
   (1) 点击"队列管理"按钮
   (2) 显示所有任务：待处理、处理中、已完成、失败

2. 任务控制:
   - 暂停/继续: 控制单个任务的处理
   - 删除: 移除待处理或失败的任务
   - 重试: 重新处理失败的任务

3. 实时监控:
   - 查看当前任务进度（片段进度、总进度）
   - 查看处理日志和错误信息

[Toast通知]
- 添加任务后弹出提示，显示任务信息
- 支持"撤销"按钮快速取消刚添加的任务
- 支持"打开队列管理器"快速查看任务

[实际例子]
例: 批量导出多个关键词的片段
- 搜索"hello" -> 选中片段 -> 快速添加到队列
- 搜索"goodbye" -> 选中片段 -> 快速添加到队列
- 搜索"thank you" -> 选中片段 -> 快速添加到队列
- 打开队列管理器 -> 3个任务自动依次处理


========================================
六、片段合并
========================================

[功能说明]
将已导出的切割片段重新合并为完整视频

[使用场景]
- 场景1: 合并之前导出的多个chunks目录
- 场景2: 合并跨项目导出的片段（避免音画不同步）
- 场景3: 调整片段间隔时间重新合并

[操作步骤]
(1) 点击"片段合并"按钮
(2) 选择"输入目录"（包含001.mp4, 002.mp4...的文件夹）
(3) 选择"输出目录"
(4) 设置"片段间隔"（秒，默认0）
(5) 点击"开始合并"

[注意事项]
- 输入目录必须包含按序号命名的文件（001.mp4, 002.mp4...）
- 所有片段的编码格式、分辨率、帧率应一致
- 推荐用于合并单项目或使用"重新编码"模式导出的片段

[实际例子]
例: 合并跨项目片段
- 之前从3个视频中分别导出了片段到chunks1/, chunks2/, chunks3/
- 使用"片段合并"分别合并3个chunks目录
- 再使用视频剪辑软件将3个合并视频拼接


========================================
七、存储管理
========================================

[功能说明]
管理数据库和媒体文件，清理磁盘空间

[使用场景]
- 场景1: 删除不需要的项目释放空间
- 场景2: 查看数据库统计信息
- 场景3: 清理无效记录优化性能

[操作步骤]

1. 查看统计信息:
   (1) 点击"存储管理"按钮
   (2) 查看项目数量、片段数量
   (3) 查看数据库大小、媒体文件占用空间

2. 删除项目:
   (1) 选择要删除的项目
   (2) 点击"删除" -> 确认
   (3) 删除项目及其所有关联媒体文件

3. 数据库备份与恢复:
   (1) 打开“存储管理” → “数据库备份”，可看到最近备份时间、份数和总大小
   (2) 点“恢复最近备份”，确认后把数据库恢复到最近一次同步前的状态
   (3) 恢复前会先把当前数据库另存为 app.db.before_restore_*
   (4) 恢复后主界面自动刷新；字幕编辑器开着时不能恢复，需先关闭

4. 数据库优化:
   (1) 点击"优化数据库"
   (2) 清理无效记录、压缩数据库文件

[注意事项]
- 删除项目会永久删除所有切割的视频、音频、字幕片段
- 建议定期备份重要项目
- 优化数据库前建议先备份数据库文件
- 同步回主程序项目前会自动备份 app.db；默认只保留最近 10 份，旧备份自动清理
- “恢复最近备份”回退的是整个数据库快照，备份之后的其他项目改动也会一起回退
- 一键恢复只恢复 app.db；项目 SRT 不会一起回退，需要时用项目旁的 `.backup.srt` 恢复，或在编辑器里按 Ctrl+S 从数据库重写

[实际例子]
例: 清理测试项目
- 打开存储管理 -> 看到测试项目占用5GB空间
- 选中测试项目 -> 删除 -> 释放5GB磁盘空间


========================================
八、字幕工具
========================================

[功能说明]
提供7个独立的字幕处理功能

[使用场景]
各功能独立，适用于不同字幕处理需求

----------------------------------------
8.1 双语分离
----------------------------------------

[功能]
将双语字幕（中英对照）拆分为两个单语字幕

[使用场景]
只需要英文字幕或中文字幕时

[操作]
选择双语SRT -> 输出两个单语SRT文件

[示例]
输入: Friends.srt（含中英双语）
输出: Friends_lang1.srt（英文）+ Friends_lang2.srt（中文）

----------------------------------------
8.2 单语合并
----------------------------------------

[功能]
将两个单语字幕合并为双语字幕

[使用场景]
有分离的中英字幕，想合并为双语

[操作]
选择两个单语SRT -> 输出一个双语SRT

[注意]
两个文件的字幕数量应一致

[示例]
输入: Friends_en.srt + Friends_cn.srt
输出: Friends_merged.srt（双语）

----------------------------------------
8.3 提取纯文本
----------------------------------------

[功能]
提取字幕中的文本内容，去除时间轴

[使用场景]
制作词汇表、文本学习材料

[操作]
选择SRT文件 -> 输出TXT文本文件

[自动检测]
单语输出1个TXT，双语输出2个TXT

[示例]
输入: Friends.srt（双语）
输出: Friends_lang1.txt（英文文本）+ Friends_lang2.txt（中文文本）

----------------------------------------
8.4 提取时间轴
----------------------------------------

[功能]
只提取字幕的时间轴信息，去除文本

[使用场景]
需要时间轴数据用于其他用途

[输出格式]
4行格式（序号、时间轴、序号、空行）

[示例]
输入: Friends.srt
输出: Friends_timeline.txt
内容示例:
  1
  00:00:01,000 --> 00:00:03,000
  1

  2
  00:00:03,500 --> 00:00:05,000
  2

----------------------------------------
8.5 双语互换
----------------------------------------

[功能]
交换双语字幕的上下行顺序

[使用场景]
想让中文在上、英文在下（或相反）

[操作]
选择双语SRT -> 输出互换后的SRT

[示例]
输入:
  This is a test.
  这是一个测试。
输出:
  这是一个测试。
  This is a test.

----------------------------------------
8.6 SRT<->ASS格式转换
----------------------------------------

[功能]
SRT和ASS字幕格式互相转换

[使用场景]
不同播放器/软件对格式要求不同

[操作]
选择SRT或ASS文件 -> 自动转换为另一格式

[注意]
简单转换，不保留ASS的高级样式

[示例]
SRT -> ASS: Friends.srt -> Friends.ass
ASS -> SRT: Friends.ass -> Friends.srt

----------------------------------------
8.7 字幕压制（新功能）
----------------------------------------

[功能]
使用FFmpeg将SRT字幕内封到视频中

[使用场景]
制作带内置字幕的视频，分享给他人

[操作]
(1) 选择视频文件（MP4/MKV）
(2) 选择字幕文件（SRT）
(3) 设置输出路径（自动生成MKV）
(4) 点击"开始压制"

[输出]
MKV格式视频（含内封字幕轨道）

[速度]
使用复制模式，无需重新编码，速度快

[注意]
需要系统已安装FFmpeg并加入PATH

[示例]
输入: Friends.mp4 + Friends.srt
输出: Friends_subtitled.mkv（内封字幕）

----------------------------------------
字幕工具通用说明
----------------------------------------

[通用操作]
- 所有功能支持拖拽文件到输入框
- 支持批量处理（除了单语合并需要精确2个文件）
- 处理完成后提示是否打开输出文件夹
- 严格的文件校验，发现错误会详细提示

[实际综合例子]
场景: 处理一个双语字幕文件
(1) 双语分离 -> 得到英文和中文单语字幕
(2) 提取纯文本（英文） -> 得到纯文本词汇表
(3) 字幕压制（视频+英文字幕） -> 得到只有英文字幕的视频


========================================
九、高级功能
========================================

[时间轴编辑]
- 右键点击片段 -> "编辑时间轴"
- 可微调片段的开始和结束时间
- 适用于时间轴不准确的情况

[项目切换]
- 顶部下拉框选择"全部视频"或单个项目
- 搜索和导出会在当前选择范围内进行

[分页浏览]
- 底部显示分页信息
- 可快速跳转到指定页码
- 每页显示30个片段（可在设置中调整）
        """

        text_widget.set_text(features_text)
    
    def create_editor_tab(self, parent):
        """创建字幕编辑器标签页"""
        text_widget = self._help_text(parent)

        editor_text = """
字幕编辑器（项目模式）

主程序负责找片段、管理项目；编辑器负责修改整个项目的字幕、时间轴和音标。详细操作请以编辑器窗口工具栏的“帮助”为准；主程序帮助这里只列入口和概括。

【打开方式】
• 主程序项目下拉框右键 → `打开编辑器`：打开当前项目。
• 主程序字幕表任意一行右键 → `打开编辑器`：打开该行所属项目，并自动选中、跳到这一句。
• 存储管理 → 项目列表右键 → `打开编辑器`：打开选中项目。
• 普通模式：编辑器里 `文件 → 打开视频 / 打开字幕`，支持 SRT 和 ASS，不碰数据库。

【两种模式】
• 普通模式：文件保存在 SRT/ASS；`文件 → 存为项目` 可把当前字幕保存为 SRT，并在主程序新建项目。
• 项目模式：数据来自数据库 `subtitle_segments`，标题显示“项目：…”；`Ctrl+S` 只写项目 SRT，必须点 `文件 → 同步回主程序项目` 才写数据库。

【编辑与同步】
• 波形：点击字幕块跳到句首；拖动红线/蓝线或 `Ctrl+左键` / `Ctrl+右键` 定 A/B；`G` 提交草稿，`Esc` 放弃。
• 表格：双击单元格改原文、译文或时间；常用增删、合并、拆分、循环、F5/F6 整句试听等都在编辑器里操作。
• 同步：确认修改/新增/删除条数后，会先备份 `app.db`，再事务写回数据库并重写项目 SRT；主程序片段列表随后刷新。
• 关闭时如有未同步修改，会询问“同步并关闭 / 只保存 SRT / 取消”。

【重要：mpv 窗口记忆脚本】
本项目已把 `portable_config/scripts/window-positioning.lua` 改名为 `window-positioning.lua.disabled`。窗口位置和大小由程序按主程序/编辑器分别记录（用户目录 settings/mpv_window_main.json / settings/mpv_window_editor.json），互不覆盖。
以后整体替换 `portable_config` 后，请检查 `scripts/window-positioning.lua`：存在就删除或改名为 `.disabled`，否则两个 mpv 会抢同一份 `windowpos`，窗口位置/大小不稳定。

【详细帮助】
编辑器快捷键、字幕表列显示/隐藏、音标校对、AI 注音与 AI 改动清单、导出片段、查词助手、项目模式、自动保存等详细说明，请看 `编辑器 → 帮助`。主程序帮助只保留入口和概括。
"""
        text_widget.set_text(editor_text)

    def create_faq_tab(self, parent):
        """创建常见问题标签页"""
        text_widget = self._help_text(parent)
        
        faq_text = """
常见问题解答

Q1: 软件支持哪些视频格式？
A1: 支持主流视频格式，包括：
• MP4、MKV
• 建议使用 MP4 格式以获得最佳兼容性

Q2: 字幕文件找不到怎么办？
A2: 请检查以下几点：
• 字幕文件与视频文件同名
• 字幕文件与视频文件在同一目录
• 字幕文件格式正确SRT
• 可以手动选择字幕文件

Q3: 搜索结果为空是什么原因？
A3: 可能的原因：
• 输入的词汇在字幕中不存在
• 搜索模式设置不当
• 字幕文件编码问题
• 尝试使用模糊搜索模式

Q4: 播放时没有声音怎么办？
A4: 检查以下设置：
• 系统音量设置
• 软件音量设置
• 视频文件是否包含音频轨道
• 音频编解码器是否支持

Q5: 导出的视频质量不好？
A5: 可以调整以下参数：
• 选择更高的质量设置
• 调整视频编码参数
• 确保原视频质量足够
• 选择合适的输出格式

Q6: 软件运行缓慢怎么办？
A6: 优化建议：
• 关闭不必要的后台程序
• 增加系统内存
• 使用SSD硬盘
• 降低视频处理质量

Q7: 如何备份我的项目？
A7: 备份方法：
• 使用"导出项目"功能
• 手动复制项目文件夹
• 定期备份数据库文件
• 存储管理 →“数据库备份”：同步前自动备份，默认保留最近 10 份，可一键恢复最近备份
• 使用云存储同步

Q8: 软件崩溃了怎么办？
A8: 解决步骤：
• 重启软件
• 检查系统资源
• 更新到最新版本
• 联系技术支持

Q9: 可以处理多个视频吗？
A9: 是的，软件支持：
• 批量导入多个视频
• 跨视频搜索词汇
• 批量处理和导出
• 项目管理功能

Q10: 如何获得技术支持？
A10: 支持渠道：
• 查看内置帮助文档
• 项目主页：https://github.com/fengye398-cpu/SubtitleLearn
• 反馈时请附上版本号、操作步骤和相关日志

Q11: 跨项目合并音画不同步或字幕时间轴不准？
A11: 因为跨项目存在视频编码格式、分辨率、帧率会有差异
• 建议单项目分别导出然后再进行"片段合并"

Q12: 找不到项目文件/播放器打不开？
A12: 先确认项目文件存在且路径正确；还是报错时：
• 在资源管理器里进入 SubtitleLearn\_internal\mpv，双击 mpv.exe 单独打开播放器
• 打不开说明该版本播放器不兼容当前电脑环境，下载最新版本试试

Q13: 右键“打开编辑器”没反应？
A13: 常见原因：
• 项目下拉框没有选中项目，或该项目视频文件不存在
• 编辑器一次只能绑定一个项目，已经打开另一个项目时先关闭当前编辑器
• 项目模式下 Ctrl+S 只写 SRT，不会更新主程序数据库；要写数据库点“文件 → 同步回主程序项目”

Q14: 同步时提示“项目已被修改”？
A14: 编辑器打开期间主程序改过同一个项目，默认取消。
• 取消后可以点“文件 → 从项目重新载入”，再重新修改
• 确认覆盖会按当前数据库重算差异，并先备份 app.db
• 如果主程序删除了编辑器里仍保留的片段 id，会拒绝覆盖，必须重新载入

        
Q15: AI 注音没有反应，或者需要发日志排查？
A15: 先确认：
• 设置 → 音标 已勾选 AI 注音
• 设置 → AI 已填 API Key / 模型
• 当前是首次生成，或点过 文件 → 重新生成全部音标
普通编辑、导出、中文/英语模式不会调用 AI。
日志在 用户目录\.video_subtitle_app\logs\SubtitleLearn_debug.log。
打开方式：主程序 帮助 → 关于 → 打开日志，在资源管理器中选中日志文件后自行打开。
反馈时请附上这个日志、版本号和操作步骤。
"""
        
        text_widget.set_text(faq_text)

    def create_changelog_tab(self, parent):
        """创建版本更新标签页"""
        text_widget = self._help_text(parent)

        text_widget.set_text(CHANGELOG_TEXT)

    def create_mpv_keys_tab(self, parent):
        """创建MPV快捷键标签页"""
        text_widget = self._help_text(parent)

        keys_text = r"""
MPV 播放窗口快捷键
（先用鼠标点一下 MPV 窗口，再按键。字母区分大小写：大写 = Shift+字母）

【播放控制】
• 空格 / 鼠标左键：暂停 / 继续
• ↑ / ↓：后退 / 前进 1 秒（精确）
• f / v：前一帧 / 后一帧（逐帧）
• 回车：全屏 / 退出全屏
• T（Shift+T）或 小键盘 9：窗口置顶 开 / 关
• PageUp / PageDown：播放列表上一个 / 下一个
• H（Shift+H）：乱序播放列表
• F11：显示播放列表　F12：选择文件

【退出】
• q、ESC 或 Alt+Q：关闭 MPV 窗口，焦点回到 SubtitleLearn
• 注意：大写 Q（Shift+Q）是“退出选词模式”，不会关闭窗口

【播放速度】
• 1 / 2 / 3 / 4：速度 0.5 / 1.0 / 1.5 / 2.0 倍
• X / C（Shift）：速度 -0.1 / +0.1

【字幕显示】
• V（Shift+V）：显示 / 隐藏字幕
• S / A（Shift）：字幕缩小 / 放大 5%
• Alt+← / Alt+→：字幕延迟 -0.1 / +0.1 秒
• Alt+↑ / Alt+↓：字幕上移 / 下移
• R（Shift+R）：重新加载字幕
• l：切换字幕轨　L（Shift+L）：切换音轨

【字幕学习（循环 / 跟读）】
• E / D（Shift，或小键盘 8 / 5）：跳到上一句 / 下一句字幕并循环播放
• \ ：开启 / 解除字幕循环
• h：开启 / 解除当前文件循环
• M（Shift+M）：切换跟读停顿模式（连续循环 → 重复间停顿 → 连续后停顿）
• Alt+h / Alt+l：跳到上一句 / 下一句字幕并暂停

【单词复制】
• W（Shift+W）：显示单词列表，进入选词模式
• ← / →：上一个 / 下一个单词
• Shift+← / Shift+→：向左 / 向右扩展选区（框选词组）
• Ctrl+C：复制选中内容到剪贴板
• Q（Shift+Q）：退出选词模式

【截图与信息】
• j：截图（带字幕）　J（Shift+J）：截图（仅视频画面）
• F10：显示视频 / 音频 / 字幕轨道信息
• O（Shift+O）：显示 / 隐藏播放控制条

【Anki 制卡（mpvacious）】
• a：打开 mpvacious 菜单
• N（Shift+N）：用当前字幕创建 Anki 卡片

【连续播放：高亮当前字幕 / 边播边改】
• 选中片段后用“播放”按钮、播放模式选“连续播放”时，字幕列表会用浅黄底标出正在播放的那一行；
  播放结束或按 ESC 停止后高亮消失。只对当前页里的行生效，不会自动翻页，也不会改变你的选中状态。
• 发现某行字幕或时间不对：先在 MPV 窗口按空格暂停，再回到主界面，在高亮的那一行右键“调整时间轴”。
• 修改并保存时间后，会询问“是否从这一行开头重新连续播放”，选“是”即可立即用新的时间重听；只改文字不会询问。

【选区模糊（selection-blur.lua）】
• b：开始框选模糊；再按 b 取消。Ctrl+B：反选模糊。
• 编辑器焦点也能按 b / B 触发同一个选区模糊。

【说明】
• 以上按键定义在 mpv\portable_config\input.conf，可自行修改；脚本在 mpv\portable_config\scripts 目录。
• 其余按键沿用 MPV 默认快捷键，完整列表见 mpv\doc\mpbindings.png。
"""

        text_widget.set_text(keys_text)


def show_help(parent=None):
    """显示帮助窗口的便捷函数"""
    if parent is None:
        # 创建临时根窗口
        root = tk.Tk()
        root.withdraw()  # 隐藏根窗口
        help_window = HelpWindow(root)
        help_window.protocol("WM_DELETE_WINDOW", lambda: (help_window.destroy(), root.destroy()))
        root.mainloop()
    else:
        help_window = HelpWindow(parent)

# 测试函数
if __name__ == "__main__":
    show_help()
