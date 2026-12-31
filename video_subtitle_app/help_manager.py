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
                 text="开源版本不内置个人收款码。\n如需支持，可自行放入 icons/donation/alipay_wechat_640.png。",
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
本项目已把 `portable_config/scripts/window-positioning.lua` 改名为 `window-positioning.lua.disabled`。窗口位置和大小由程序按主程序/编辑器分别记录（mpv_window_main.json / mpv_window_editor.json），互不覆盖。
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

        changelog_text = """
版本更新日志

========================================
V2.7.7 (2026-12-29)
========================================
主要更新：

• 新增可选“硬字幕 OCR”：编辑器 工具 → 硬字幕 OCR，直接在 MPV 画面中框选字幕区域；选区带边/角手柄，可拖动移动和缩放，Enter 使用/确认当前区域，点击空白处重新框选，Esc 取消。OCR 只支持空字幕表，不弹独立 OCR 设置/确认对话框；缺少组件、模型或 FFmpeg 时只在状态栏提示，不影响其它功能。FFmpeg 不随主包分发，使用 HARDSUB_FFMPEG / FFMPEG_PATH / FFMPEG 环境变量或 PATH。
• OCR 进度显示：运行期间只在编辑器状态栏右侧任务区显示提取百分比、OCR 已识别数量/帧数、已用时间和“取消”，左侧状态栏不再重复进度；抽帧结束后如果 OCR 仍在识别，明确显示“OCR 识别中 · 已识别/总帧数 帧”，不再显示容易被误解的“提取完成”。OCR 完成后不再用状态栏临时显示总用时，而是弹出标题栏带程序自定义图标的完成窗口，内容不重复标题、正常字重且不提供关闭按钮，显示导入数量、总用时（HH:MM:SS）和输出 SRT 文件名，用户通过窗口 X/Esc/Enter 主动关闭；左侧不再重复成功信息。
• 修复 工具 → 硬字幕 OCR 后首次按 Enter 不生效的问题：进入框选前先把 MPV 窗口切到前台并聚焦，菜单关闭后生效；若系统焦点切换失败，状态栏会提示先点一下 MPV 画面。
• 硬字幕 OCR 默认保持并行提取与识别；只有 VideoSubFinder 发生 BEX64/0xc0000409 崩溃时，才自动改用串行模式重试一次。日志和 Windows 错误事件显示此前提取失败是 VideoSubFinder 原生崩溃（并非模型或 FFmpeg 报错），不是并行模式本身不可用。
• OCR 设置页精简为“组件与模型”卡片：只显示组件目录、可用状态、模型文件名、FFmpeg 状态和必要按钮，隐藏冗长路径和说明；OCR 组件、模型均独立分发。
• AV1 视频 OCR：沿用 HardSubOCR 兼容处理，检测到 AV1 时会先临时转为 H.264 再交给 VideoSubFinder；不修改源视频。H.264 是当前 VideoSubFinder 解码环境的兼容方案，不是 OCR 的理论要求；H.265 是否需要转码取决于实际 VSF 解码支持。
• 2026-12-29 补充：字幕压制右侧下拉箭头新增“硬字幕烧录”，主“开始压制”按钮保持原内封字幕逻辑；硬字幕默认使用 hevc_nvenc / preset p4 / CQ29 / VBR，GPU/NVENC 不可用或编码失败时自动回退 CPU（libx264 / preset veryfast / CRF24），音频直接复制。参数设置可分别调整 CPU/GPU 的速度与画质；“替换模式”仅用于内封。处理中进度条按实际视频时长实时更新并显示百分比和已用时间，完成后状态栏显示压制耗时（HH:MM:SS）；确认打开输出位置时会定位并选中输出文件。“关闭”按钮改为“参数设置”，参数窗口移除“取消”并把“恢复默认”移到原取消位置；“开始压制”及箭头提供悬浮提示“选择压制方式：默认内封字幕”。本次补充仍归入 V2.7.7，版本号不变。
• 版本号升级到 V2.7.7。

========================================
V2.7.6 (2026-12-17)
========================================
主要更新：

• 工具菜单和字幕右键新增“影子跟读”：独立窗口可逐句听原声、录音、查看原声/录音双波形并回放；默认窗口置顶，可设置录音目录、仅当前会话或自动保存、总容量/天数自动清理；默认每个句子只保留最新一条。句子编号显示在标题栏，窗口拉矮时自动收起为单行工具栏（上一句/下一句/听原声/录音/听录音/设置），拉高恢复两条波形和状态栏；窗口位置和大小按实际外框精准记忆。已有录音时再次按“录音”即重新录制。上下句会按编辑器普通选中行同步，主 MPV 按编辑器原有选中逻辑切换画面；窗口有焦点时快捷键为：Space 听原声/停止、R 录音/停止、P 听录音/停止、←/→ 上/下一句；鼠标悬停按钮会显示对应快捷键提示。回放原声或录音时，正在播放的波形上显示一条红色竖线播放头。窗口自身的原声试听和录音仍使用独立音频，录音不按句长自动停止，由用户手动停止。
• 影子跟读：原声回放增加尾部安全垫，句尾与 Q/F6 对齐，避免截尾；编辑器修改当前句 A/B 或草稿后，影子窗口会自动重新提取当前句，无需关闭重开（播放/录音中不打断，结束后刷新）；修复切句时按钮短暂禁用闪烁；修复中文输入法下单键快捷键失效；新增 [SHADOW] 范围/播放诊断日志；录音新增 [REC] 按键/焦点/麦克风启动/首帧耗时诊断日志。
• 录音回放使用带静音尾垫的临时副本，避免录音结尾提前结束；原始录音文件不修改；日志新增 [SHADOW][PLAY_PAD] / PLAY_PAD_FAIL。
• 录音输入优先使用 Windows WASAPI，失败时回退系统默认输入；[REC][STOP] 的 zero_ms 改为按 16-bit 量化统计开头静音。
• 录音波形与回放自动跳过开头连续数字静音，已有和新增录音都生效；原始 WAV 文件不修改；只删除开头静音，不补回启动空档内未采集到的语音。
• 影子跟读反向跟行：在编辑器手动选中单个字幕行时，跟读窗口会跟随切换到该行，重复点击已选中的同一行也可以；录音中不切换，需停止录音后重新选择；删除/合并/拆分、筛选等静默程序化选中以及多选、主播放自动播放不触发跟随。
• 字幕行循环：S/D/F5/F6 试听会挂起循环并在 B 点暂停；按空格恢复时从挂起时的当前遍继续，不再重置为第 1 遍。有限次数会按剩余遍数重设 mpv 的 ab-loop-count，无限循环继续累计当前遍数；如果挂起期间切换了行、修改了 A/B 或循环次数/模式，则恢复时从第 1 遍重新开始。修复无限循环在试听挂起后按空格恢复时，播放头 seek 回 A 过程中旧的 B 点位置被误计为完成一圈，导致 3/∞ 瞬间跳到 4/∞；循环恢复/重开时的 seek 现在会增加位置保护，等 mpv 位置真正到达 A 后才继续统计遍数。
• 设置 → 播放：新增“字幕行循环”分组，将循环次数、行间停顿及停顿倍数/秒数归入其中，并放在“跟读循环”分组上方；将波形增益、句尾试听、遮挡模糊、数字键 1~4 放在“显示选项”上方，数字键后增加“播放倍数”提示；将“显示选项”移到“跟读循环”分组下方；播放逻辑和快捷键不变。
• 字幕提取：支持将内封 PGS（hdmv_pgs_subtitle）图形字幕直接导出为 .sup，保留原始图形字幕，可用 Subtitle Edit 等外部工具继续 OCR；文本字幕提取行为不变，不做内置 OCR。
• 2026-12-25 补充：遮挡硬字幕的模糊算法改用 selection-blur.lua 的 boxblur 方案，保留色度模糊，20 档等效最大半径 25px，并给选区增加边缘 overscan；修复高半径档位仍能看清硬字幕的问题。Anki、片段、连续、跟读导出使用同一算法。本次补充仍归入 V2.7.6，版本号不变。
• 2026-12-27 补充：修复字幕行循环或播放自动推进到下一行后，黄色激活行与表格选中行不一致，导致 [ / ]、; / ' 可能仍修改旧选中行的问题。现在时间微调优先当前草稿、B 点固定行、循环目标和播放激活行，开启或切换循环时同步单行选中；多选、单元格编辑、跟读及普通不循环播放的选中逻辑不变。日志新增 [循环选中同步] 诊断记录。本次补充仍归入 V2.7.6，版本号不变。
• 2026-12-28 补充：为排查播放中短暂无声，新增音频诊断记录：日志记录 mute、volume、aid、audio-device、current-ao、audio-out-params、audio-params 变化；编辑器主 mpv 的音频输出日志写入用户目录 logs\mpv_editor_audio.log。不改变播放和音量行为。本次补充仍归入 V2.7.6，版本号不变。
• 2026-12-28 补充：修复遮挡模糊强度调到 15 及以上时滤镜失效、遮挡不可见的问题。原因是 2026-12-25 改为色度一起放大后，选区较扁时色度半径超过色度平面上限（例如 368p 默认 20% 高度选区，色度半径上限只有 18px，而 UI 15 档映射到 19px），libavfilter 异步拒绝滤镜后 MPV 会直接禁用它；现在亮度半径仍最高 25px，色度半径按实际选区自动限制，日志记录 mask blur clamped。本次补充仍归入 V2.7.6，版本号不变。
• 2026-12-28 补充：修复在字幕行循环中停在 B 点暂停后关闭循环、再恢复播放时，视频继续但音频停在 EOF/暂停状态、持续无声的问题；关闭循环且播放器仍暂停时会对当前位置做一次原地 seek 以重新初始化音频，并记录 [循环退出音频复位]。本次补充仍归入 V2.7.6，版本号不变。
• 2026-12-29 补充：AI 校对窗口“范围”默认改为“全部行”并记住上次选择；AI 建议/改动/改动原因列按当前显示内容自动设置最小宽度，单元格文字不再因列宽不足被截断；总列宽超出可视区域时水平滚动条可左右浏览整列（横向滚动条只滚动列，不会滚动单元格内部的行内文字，查看右侧列需向右拖动）。AI 翻译窗口同步采用内容自适应列宽和水平滚动条修复，范围默认/记忆逻辑保持原样。本次补充仍归入 V2.7.6，版本号不变。
• 版本号升级到 V2.7.6。

========================================
V2.7.5 (2026-12-16)
========================================
主要更新：

• 字幕行循环：播放中且播放头位于字幕块中间时开启循环，会先播完当前块到 B 再回到 A，不再立即跳回 A；暂停、句尾、空隙和 S/D 等状态保持原行为。
• 字幕行循环暂停时点击当前波形块内部，会从暂停位置继续播放，不跳到 A，也不跳到鼠标点击时间；点击其他字幕块、刻度或空白仍保持原跳转行为。
• 顶部“查找”、替换窗口“查找目标”和“替换为”新增三栏独立历史下拉，各保留最近 10 条，执行查找或替换时记录，重启后保留。
• 历史下拉支持在输入框上右键“清空历史”：只清空当前栏历史，不清空当前输入文字；历史保存在用户目录 editor_prefs.json。
• 设置 → 播放新增“按 P 同时隐藏播放器和波形图”复选框（默认不勾选）：勾选后按 P 同时隐藏/显示播放器画面和波形图，H 仍单独控制波形。
• 波形标尺随缩放细分：主刻度之间增加 10 个小刻度，标尺文字保持原来的整秒格式，便于目测相邻字幕块间隔；只显示刻度，不自动检测或修改间隔。
• 状态栏显示当前标尺小格对应的秒数和帧数，并随缩放、视频帧率动态更新；只显示，不检测间隔。
• 修复仅修改字幕时间后音标缓存实际未写入、但界面显示“音标时间轴已更新”的问题；修复拆分字幕后音标增量更新失败时反复重试、状态栏在“正在更新”和“音标未更新”之间切换的问题，失败后自动完整重建音标。
• 拆分字幕弹窗首次按内容居中，之后记住上次大小和位置；打开前完成定位，避免先在左上角闪现再移到中间。保存时读取实际窗口外框位置，拖动后立即关闭也能记住。
• 修复按 `]` 调整 B 点后，用 E/F6 试听结束再按 Esc 放弃草稿时会误跳到下一字幕块的问题；Esc 现在保留当前句 B 点与循环挂起状态，空格仍可重新进入本行循环。
• 版本号升级到 V2.7.5。

========================================
V2.7.4 (2026-12-13)
========================================
主要更新：

• 修复遮挡模糊设为 18–20 时遮挡消失：高半径优先使用关闭 chroma 的 boxblur，失败再回退普通 boxblur；已移除会触发 mpv 0xC0000005 崩溃的 gblur，并把每次尝试写入 subtitle_mask_debug.log。
• 双击波形编辑当前句时先暂停；编辑期间阻止字幕行循环、空格、S/D、F5 等重新起播。
• 字幕行循环开启时，Enter/Esc 结束编辑后恢复播放；非循环模式保持原来的播放状态。简化循环下的状态收尾，避免 ab-loop、轮询和编辑器争抢暂停状态。
• 网页 AI 下拉新增“自定义API”：复用查词助手的本地 AI 页面，使用独立窗口，读取 设置 → AI 的 API Key / Base URL / 模型，无需登录官网；标题显示“AI · 当前模型”，不限制字符长度，顶部不再显示“附带提示词”。
• 自定义API 的规则统一到页面 [提示词]/[历史] 面板：与查词助手共用 prompts.json 提示词和 ai_sessions 历史；[发送] 带勾选规则，[纯发送] 不带规则；真正的 system 提示词由 设置 → AI → 系统提示词统一发送，两个窗口共用。
• 自定义API 新增输入草稿保存、无 API Key / 请求失败提示；用户消息改为浅蓝卡片，取消显眼的深蓝左边框。
• 修复自定义API“设置”按钮无法打开 设置 → AI；修复切换 provider 或重建本地页面时可能显示 forbidden 的问题，并改用临时端口避免与查词助手本地服务冲突。
• 修复自定义API 请求可能沿用历史会话或旧页面模型的问题：模型只认 设置 → AI 的当前值；模型不存在/无权限时显示中文提示，不再把服务商原始 JSON 和 request_id 显示到聊天区。
• 缓存管理新增 Web AI 缓存（只清理浏览器缓存，保留登录 Cookie）和音标播放缓存；日志清理覆盖全部日志；词典、AI 历史、提示词仍不清理。
• 历史会话支持右键重命名：只修改会话标题，不改 session id、updated 时间和文件修改时间，列表排序保持不变。
• AI 设置支持按 URL 绑定模型和 API Key：切换 DeepSeek / DashScope 自动恢复对应模型（DashScope 默认 qwen3.8-flash）；自定义 URL/模型保存后刷新下拉；Base URL / 模型下拉可右键删除并清空当前项。
• 本次功能补充仍归入 V2.7.4，版本号不变。

========================================
V2.7.3 (2026-12-12)
========================================
主要更新：

• 修复非 16:9 视频注音错位：内置注音组件按视频显示宽高比生成 PlayResX，并在生成/复用缓存前校验；旧缓存比例不符时自动缩放事件 x 坐标修正，避免 4:3 单词粘连、2.35:1 单词被拉开。
• 注音生成只使用随程序提供的内置 JP_ANNOTATOR，不再读取外部旧注音工具目录；外部旧工具缺少 res_x，会固定写 1920 画布，是本次错位的根源。
• 修复英文注音语言误判：少量中文制作组片头不再把整部英文片判成中文；改为按原文行的汉字/拉丁字母占比判断，日文假名仍优先。
• 打轴性能：G 提交且顺序不变时只刷新当前行，不再重建整张 1290+ 行表格；纯时间轴改动只更新时间映射，跳过译文全量同步和事件重排。
• 字幕刷新去重：合并 G 提交后的重复刷新，只生成当前显示模式需要的 ruby 播放副本，避免一次提交生成两份 1.5MB 播放 ASS。
• 新增 [PERF] 主日志计时，记录 G 提交、音标写入、播放副本生成和字幕轨道刷新各阶段耗时。
• 版本号升级到 V2.7.3。

========================================
V2.7.2 (2026-12-11)
========================================
主要更新：

• 校对/翻译范围保持“选中行 / 全部行（全部字幕）”：每次开始前重新读取主编辑器最新文本和当前选中行，不必关闭窗口重开；选中行模式下没有选中会提示，不会自动跑全部。
• 校对/翻译窗口位置保存改用 Windows 外框矩形，重新打开后位置和大小准确恢复，兼容多显示器负坐标；窗口改为普通顶层窗口，可最小化到任务栏，右上角为标准最小化/最大化/关闭；工具栏“置顶”默认开启并记住。
• 文件 → 工具 / 右键 → 文本清理新增“删除全部译文…”和“原文/译文互换…”；互换不改时间轴、空译文跳过、可 Ctrl+Z 撤销。
• AI 校对按字幕语言追加书写规范：日语优先常用假名/常用汉字，避免把常用假名改成生僻汉字或反过来，也避免把和语词随意片假名化（如ドロンコ→どろんこ）；韩语按标准拼写、助词、语尾和分写校对；只对“原文”校对生效，译文校对不受影响。
• AI 校对表新增“改动”列：日语/中文按字符级、英语按词级提取变化片段；详情窗口用红色删除、绿色新增高亮，并支持“上一处/下一处”跳转。
• AI 校对新增程序层空格检测：英文多空格、日文/中文句子内空格、韩文多空格；保护标签/URL/缩写/数字，空格候选 0.98，人工可拒绝。中英文/中日文标点混用交给 AI 校对提示处理，按 AI 自评置信度筛选；专名候选优先匹配同集已出现、语境一致的名字。
• AI 建议列支持双击临时编辑/删改和右键复制，修改只影响显示与复制；“采用并应用”仍使用最开始 AI 返回的原始建议。
• 校对表支持 Ctrl+A 或右键“全选候选”，底部动态显示已选行数；多选后右键可批量拒绝选中的建议。翻译表支持 Ctrl+A 全选当前已有译文行，点“应用译文”只应用表格选中的行，未选中会提示先选择，不再默认全部采用。
• 校对/翻译窗口恢复工具栏“置顶”“开启思考”，状态分别保存为 ai.proofread_topmost / ai.translate_topmost / ai.proofread_quality / ai.translate_quality；置顶默认开启，思考默认开启。
• 英语时间轴：移植字幕精校工具 cohere-asr 的 build_lines + 静音检测 + 边界吸附；按词级时间、真实停顿和句末标点分组，边界吸附到停顿。吸附不会越过首词/末词，避免切掉开头词；末端在容差内延伸到停顿，句尾不再提前消失。外部 transformers 对齐模型本身未搬，仍使用本机 transcribe_cpp 词级时间戳；中日韩/其它语言保持原逻辑。
• AI 缓存按“影片 + 校对/翻译”分开存放：校对窗口“清除缓存”只清当前影片校对缓存，翻译窗口只清当前影片翻译缓存；右键清除按钮可清该类型全部影片。旧合并缓存升级时直接清除。
• 翻译只保留结构校验：JSON/ID/条数/非空/不合并拆分；数字、时间、术语等内容校验关闭，术语表只作为提示词参考。翻译提示词保持中文口语优先，温度 0.1，提示词版本升到 p9。
• 查词助手 AI 默认提示词改为一条英日通用“分块 + 音标 + 直译 + 意译”模板，不再默认放英文、日文两条。
• 软件说明明确本地识别选型：英语整片优先 Cohere Transcribe 2.0 GGUF，日语全片暂未充分适配，不建议用本机直接生成整部日语字幕；Whisper 只保留为可选补漏。
• 版本号升级到 V2.7.2。

========================================
V2.7.1 (2026-12-10)
========================================
主要更新：

• 字幕表右键新增“文本清理”，文件 → 工具新增“文本清理…”，两处使用同一套处理逻辑。
• 文件 → 工具、右键 → 文本清理新增“删除全部译文…”和“原文/译文互换…”：删除只清译文保留原文；互换在同一条字幕内交换原文/译文，不改时间轴，空译文跳过，均可 Ctrl+Z 撤销；日文注音项目互换前会提示。
• 默认只删除原文/译文两端标点；删除全部标点必须先选中行并二次确认。
• 数字小数点、时间冒号、URL 和 Mr./Mrs./Dr./U.S./e.g./i.e. 等英文缩写会保留，避免误删。
• 空行拆分为“清理文本内空白”和“删除空白字幕行”；前者把英文多空格归一为一个、删除标点前空格、逗号/句号后补一个空格，最多保留一个空行，中文汉字间不留空白并清理中文标点前后空格；日文会清理“・/…”两侧空格，删除全部标点时默认保留人名中点“・”；后者会改变字幕行数并需确认。
• 清理操作支持 Ctrl+Z 撤销；关于窗口版本更新到 V2.7.1。

========================================
V2.7.0 (2026-12-10)
========================================
主要更新：

• AI 校对：首次加入批量校对窗口，支持校对原文/已有译文、范围选择、建议表格和采用并应用。
• AI 翻译：首次加入独立整篇翻译窗口，按行 ID 对应，支持全部/选中范围，应用后写回译文列。
• AI 请求：接入“设置 → AI → 关闭思考/温度”，附带前后各 2 条只读上下文；同模型同原文命中本地缓存；记录耗时和 usage。
• AI 术语库：设置 → AI 提供入口，支持源术语→目标术语、添加/删除/导入/导出；翻译时注入相关术语。
• 中英文时间轴：跳过音频起音吸附，直接使用词级 t0；日文保持原有逻辑。
• 清理旧缓存：提示词版本升级，旧日文原因缓存不再命中；日文原因按比例识别。
• 关于窗口版本更新到 V2.7.0。

========================================
V2.6.2 (2026-12-08)
========================================
主要更新：

• 新增 工具 → 语音识别：当前视频/音频 + Cohere GGUF 模型整片生成字幕，完成后填入字幕表。
• 英语长句断句优化：按标点、连词、停顿和左右长度平衡拆分，避免 90 字符长字幕。
• 语音识别完成后保留摘要窗口，显示总用时、后端和分项耗时，避免状态栏被音标提示覆盖。
• 识别前动态检查 transcribe.cpp 可见的 GPU/CPU 设备与显存：无 GPU 会提示将使用 CPU；BF16 等超大模型会提示显存不足并建议改用 Q8/Q6/Q5/Q4。
• 工具 → “AI 校对…” 打开非模态窗口：顶部可选校对原文/已有译文，并可选“全部行/选中行”；表格只显示当前目标的 AI 建议、置信度和中文原因；只返回真正改动，默认只显示置信度 ≥ 0.80 的建议；左键单击行跳转视频，右键查看单实例详情；采用并应用后一次写回，可 Ctrl+Z 撤销；窗口工具栏“置顶”默认开启，缩小窗口时底部状态固定可见。同模型同原文会命中本地缓存，重复校对更快；请求会附带前后各 2 条只读上下文；“设置 → AI → 关闭思考”现在会作用于批量校对/翻译；耗时和 usage 记录在 ~/.video_subtitle_app/ai_batch_usage.jsonl。左键单击行跳转视频，右键可“翻译整篇…”；工具栏保留“清除缓存”；状态栏显示当前模型。
• 设置 → AI → “AI 术语库…” 可维护源术语→目标术语，支持导入/导出；翻译时会注入本批相关术语并校验译文是否使用目标术语。
• 工具 → “AI 翻译…” 独立翻译整篇字幕：可选全部/选中范围，已有译文默认不跳过；翻译按行 ID 对应，空原文跳过并保留原译文，不合并/拆分/改时间轴；批次失败会重试、缺失行拆分兜底，失败行明确标记；只保留结构/空行检查；表格 Ctrl+A 全选当前已有译文行，点“应用译文”只应用表格选中的行，未选中会提示先选择；写回后可 Ctrl+Z 撤销。同模型同原文会命中本地缓存；请求附带前后各 2 条只读上下文；左键单击行跳转字幕；工具栏保留“清除缓存”；状态栏显示模型、成功/失败/空原文数量。
• 设置 → AI 提供 DeepSeek 出厂预设；语音识别提供本地 http://127.0.0.1:8086/v1 + whisper-1 预设。DeepSeek 需要真实 API Key；本地识别会自动填占位值 local，无需真实密钥。本地端口可直接改 Base URL。
• 句首落在静音里时，按音频起音把字幕起点后移约 0.1 秒，减少字幕早于语音出现的问题。
• 日语可选 CUDA Whisper 补漏：长空档补漏，并对长而空、重复假名、疑似音乐/幻听的已有字幕整段重跑；运行库和模型不随包，缺失/失败自动回退 Cohere 结果。即使 Cohere 主识别选择 CPU，只要 Whisper 运行库和模型齐全，日语补漏仍会独立使用 CUDA。
• 仅支持空字幕表，已有字幕时拒绝，避免误覆盖；不做撤销，导入时会清空旧撤销栈。
• 保留进度、取消和失败不写入；整片识别按设置后端运行。识别前统一关闭播放器，完成/取消/失败后重新打开并恢复位置和字幕，不再区分 CPU/GPU。完成后状态栏显示总用时、识别用时和后端（Vulkan/CPU）。
• 不改变现有逐句 F5/F6/查词等流程。
• 导入层预留 replace 参数，后续可扩展为覆盖已有字幕表。
• 关于窗口版本更新到 V2.6.2。

========================================
V2.6.1 (2026-12-08)
========================================
主要更新：

• 主包加入 Cohere Transcribe 2.0 的 Vulkan/CPU 运行库（约 54 MB），支持 *.gguf 模型；模型仍需用户自行下载，CUDA 保持可选。
• 本地识别统一命名：whisper.cpp（.bin）和 Cohere transcribe.cpp（.gguf）共用设置入口。
• 补充 transcribe.cpp 的 MIT 许可和 Cohere 模型的 Apache-2.0 许可声明。
• 关于窗口版本更新到 V2.6.1。

========================================
V2.6.0 (2026-12-08)
========================================
主要更新：

• 播放记录恢复更准确：切换视频、字幕行循环开启时，加载后的片头早期位置不会覆盖已保存位置。
• 字幕行循环恢复保护：恢复 seek 完成前不按片头位置重选循环行，避免从第 N 行跳回第 1 行。
• 播放进度日志降噪：恢复保护期间只记录一次跳过；10 秒定时触发不再单独写日志；保留暂停触发、写入和恢复命中日志。
• 帧级循环快捷键由 M 改为 L；只开关帧级循环，不影响字幕行循环和播放头。
• 关于窗口版本更新到 V2.6.0。

========================================
V2.5.9 (2026-12-07)
========================================
主要更新：

• 新增 L：只开关帧级循环，不影响字幕行循环、播放头和其他播放状态；右键菜单“帧级循环”同步勾选。

• 全面修复查词助手与网页 AI 焦点抢占：保留字幕表 Ctrl+Enter 路由；移除查词窗口自动激活聚焦，避免两个置顶窗口反复切换；波形点击后保护编辑器焦点；Ctrl+Enter 时取消查词焦点定时器；发送后网页 AI 正常置顶。

• 音频/视频 B 点停靠修正：逻辑播放头仍记录 B；视频实际暂停位置从最多回退 3–5 帧改为最多回退 1 帧；音频仍停在 B 附近，减少句尾吞音。
• F6 音频结束时新增“最终停点”日志，记录实际 pos、逻辑 B 和 delta_ms，便于低帧率/高帧率视频核对。
• 25fps 实测视频暂停约 1 帧（40ms）；29.97fps 约 1 帧（33ms）；音频最终误差实测 0–20ms。
• 已知边界：若上一句 B 正好等于下一句起点，极少数帧取整仍可能显示下一句字幕；当前保持 1 帧策略，不新增“校验后回退”逻辑，也不恢复全局 2–5 帧回退。
• 学习统计：编辑器自己的 MPV 播放窗口在前台时也计入学习时间，包括编辑器最小化的情况；字幕行循环时增加前台 mpv 兜底判定，并记录 10 秒一次的 [学习统计] 诊断日志。
• 关于窗口版本更新到 V2.5.9。

========================================
V2.5.8 (2026-12-06)
========================================
主要更新：

• 修复非 16:9 视频的 ASS 注音错位：ASS PlayResX 按视频宽高比计算，保持高度 1080；3:2 使用 1620×1080、4:3 使用 1440×1080、21:9 使用 2520×1080，逐词 \pos 会按对应画布重新排版。
• 已回归测试 16:9、3:2、4:3、21:9、1:1 五种画布，单词与音标不再因字形宽度和坐标缩放不一致而重叠。
• 音频/视频 B 点对齐：逻辑播放头仍停在 B；视频暂停最多回退 1 帧，音频路径保持停在 B，既保留句尾字幕，又不再吞掉 2–5 帧。
• 注音缓存 key 加入画布宽度，切换视频宽高比后会重新生成，不会误用旧 ASS。
• 关于窗口版本更新到 V2.5.8。

========================================
V2.5.7 (2026-12-06)
========================================
主要更新：

• 大 ASS 性能优化：缓存生成 ASS 的文本和字幕块安全边界，避免每次上下移动都重复读取、解析 2MB+ 文件。
• 整体上下移动改为 180ms 停顿后只平移一次；字幕表获得焦点时 Alt+↑/↓ 也与波形区域一致，不再只切换文本。
• 播放副本把开始时间相差 30ms 内的原文、注音、译文归为同一句，统一使用最早开始时间和最晚结束时间，避免暂停在句首时只显示译文。
• ASS 音标播放副本支持 SRT 的 <i>/<b>/<u>/<br> 标签，转换为 ASS 斜体、粗体、下划线和换行；SRT 轨道继续由 MPV 原生处理。
• 第一语言/第二语言 SRT、纯文本、HTML、DOCX 导出继续使用校对版 ASS，但会统一清理 {\an2\pos(...)} 等 ASS 控制标签；ASS 导出保留原样。
• 修复非 16:9 视频的 ASS 注音错位：ASS PlayResX 按视频宽高比计算（如 3:2 用 1620×1080），逐词 \pos 随视频宽高比重新排版，单词不再因字形与坐标缩放不一致而重叠。
• 修复低性能设备 A/B 点播放卡顿：激活行变化时只重画旧/新两行的三角脚，不再全量重建所有可见字幕块的三角脚；字幕块很多时经过 A/B 点也不再明显停顿。新增 [PERF] active_switch 日志记录可见块数、三角脚数量和耗时。
• 批量替换文字时，超限行高亮改为最后统一计算一次，避免逐行扫描全部字幕导致替换窗口卡顿。
• 导到 Anki 的译文会过滤校对版 ASS 的 {\an2\pos(...)} 等布局标签；音标 Ruby 行保持原样。
• 遮挡硬字幕支持“模糊 / 磨砂板”两种方式，默认模糊 20；磨砂板为不透明纯色板加静态颗粒，不会随背景运动跳动，颜色可自定义（默认 #2B2D31），下拉选择会记住。
• 框选遮挡区域时，起点或终点靠近视频画面边缘 8px 自动吸附，方便铺满宽度和底部；已有选区有边/角手柄，可拖动移动和缩放，按 Enter 应用。
• 设置 → Anki 和 设置 → 导出 的遮挡硬字幕都使用当前方式与颜色；Anki 截图/视频、片段/连续/跟读及停顿帧保持一致，音频不变。
• 修复 O 键与“隐藏播放器进度条”复选框不同步；OSC 只在 auto / never 间切换，并同步 MPV 实际可见模式。
• 修复播放头落在两句之间空隙时，↑/↓ 使用旧蓝色选中行当锚点导致跳错；空隙现在按时间取前一句/后一句。
• 修复打包遗漏活动 mpvacious subs2srs.conf，避免回退英文版配置。
• 单词本保存日语/英语时优先使用词典原形（如 食べた → 食べる、running → run）；词典没有可靠原形、fallback 或选中短语时保存选中形式。英语查词没有显式 lemmatized_from 时会单独再查基础形，兼容 LDOCE5++ 等 MDX 词典单独使用。单词本仍是一行一词的纯文本，保存提示格式不变。
• 源 SRT、缓存和 ASS 导出保持原样。

• 关于窗口版本更新到 V2.5.7。

========================================
V2.5.6 (2026-12-04)
========================================
主要更新：

音标与 ASS 偏移
• 修复“音标显示 / 音标原文”切换后原文和注音回到默认底部的问题；两条音标轨保持当前偏移。
• 正常切换音标模式时直接选择已有轨道，不再异步重建；只有整体偏移变化后才重建目标轨，并清理同标题旧轨，避免状态栏已更新但画面未切换。
• ASS 整体偏移改为按实际字幕块计算安全范围：原文、注音、译文都保留在画布内；顶部留 5%、底部留 40px 安全区。
• 首次打开、切换视频、切换 SRT/ASS、切换音标模式和修改字幕后都会重新校验；合法位置原样保留，越界位置拉回最近边界并提示。
• 修复底层仍把偏移下限钳制在 -300px，以及固定 ±1080px 在不同字幕块下限制错误的问题。
• SRT 和 ASS 位置独立记忆；SRT 的 sub-pos 保持在 0–100，全局记忆，不按视频分别记忆。
• 字幕块高到无法完整放进安全区时，退回默认位置并提示。

遮挡硬字幕
• 新增“遮挡硬字幕”：Alt+M 开关视频区域模糊滤镜，右键“播放设置项 → 遮挡硬字幕 / 遮挡范围”可框选区域；ASS 字幕仍在模糊层上方。
• 框选中第一次 Esc 只取消当前起点并保持框选，焦点回字幕列表；已有选区或正在拖动时按 Esc 退出选区编辑；完成后按 Enter 应用。
• 增加遮挡开关和滤镜实际应用耗时日志。

• 关于窗口版本更新到 V2.5.6。

========================================
V2.5.5 (2026-12-04)
========================================
主要更新：

备注与界面
• 新增 N 键：焦点在字幕表/波形/播放器时，给当前句或选中行打开“添加备注”；输入框和单元格编辑中不触发。
• 设置 → 备注的四个复选框不再显示设置页说明和 MPV OSD 提示，只在编辑器状态栏保留反馈；“加粗”默认开启，描边/阴影默认改为 1.0 / 0.5。
• ASS 注音样式颜色按钮改为彩色调色盘，提供白、浅黄、亮黄、浅绿、浅蓝、浅粉、浅橙、浅紫、浅青和“自定义颜色…”。

快捷键
• 编辑器焦点下 Alt+↑/↓：ASS 音标模式整体上下移动 10px；SRT 模式调整 MPV sub-pos 1%；当前值显示在 OSD。
• 整体偏移输入框按回车立即预览并作用到 MPV，同时保留输入框焦点。
• 编辑器焦点下 Alt+= / Alt+- 调整 SRT 字幕字号 2pt（20–100），即时生效并记忆；ASS 模式提示改用 ASS 样式设置。
• ASS 整体偏移范围按画布高度计算，1080p 约 -1080～+1080px；移动时只平移现有 ASS 并替换当前音标轨，不重新注音。

字幕与词典
• 译文改为显式 pos 定位，原文、注音、译文可以一起移出画面底部。
• 修复人工校准/增量更新后译文回到底部：sync_translations 更新文字时保留译文的 pos 定位。
• 修复 SRT 切回 ASS 后译文被 MPV sub-pos 单独推走：ASS 模式自动把 sub-pos 归位 100，SRT 位置仍会恢复。
• 修复明镜等日文词典中文释义/例句译文不换行：词头含假名，或 reading 含假名（如「私 / あたし」「もう」）时都标记 lang=ja，使换行 CSS 生效。
• 修复保存 ASS 整体偏移时只写入 offset_y、覆盖默认字体/字号/边距的问题；现在保存前会先合并默认样式。
• 新增“遮挡硬字幕”：Alt+M 开关视频区域模糊滤镜，右键“播放设置项 → 遮挡范围”可在 MPV 画面框选区域；ASS 字幕仍在模糊层上方。
• 查词助手嵌套小窗现在同时记住宽高和位置，并保存到用户目录，不再只依赖 localStorage。

运行与打包
• 运行日志、AI 注音状态、ruby 导入目录和字幕缓存改到用户目录；分发包不再携带这些运行数据。
• 修复编辑器关闭时保存 MPV 窗口位置可能卡住的问题，关闭流程增加兜底超时。
• AI 注音状态迁移到用户目录，并兼容旧版 data/ 和 LOCALAPPDATA 下的状态记录。

• 关于窗口版本更新到 V2.5.5。

========================================
V2.5.4 (2026-12-03)
========================================
主要更新：

• 学习统计新增“按语言”标签页：按日语、英语、中文、韩语、其他、未标注汇总今日与累计时长。
• 学习统计升级到 v3，旧版本地统计会清空一次，之后按影片语言重新累计。
• 学习统计列宽适配 14 寸及高 DPI 屏幕，今日、累计、影片数和占比不再截断。
• 分发包根目录附带“词典”和“Anki模板”，与 SubtitleLearn.exe 同级，方便直接导入。
• 查找栏和替换窗口的输入框支持 Ctrl+Z 撤销、Ctrl+Y / Ctrl+Shift+Z 恢复，连续输入合并为一步。
• 修复句中片假名词读音提示带前文导致新 NHK 漏查的问题。
• 设置 → 查词 → 词典列表支持鼠标滚轮上下滚动。
• 字幕右键菜单的“本句备注”统一改为“添加备注”，帮助文字同步更新。
• 关于窗口版本更新到 V2.5.4。

========================================
V2.5.3 (2026-12-03)
========================================
主要更新：

• 新增备注：字幕表或波形右键 → 学习工具 → 添加备注；修改后自动保存并显示在 MPV 画面。
• 备注窗口改为无内边框白色文本区 + 细滚动条，移除保存按钮，停止输入或关闭时自动保存。
• 设置 → 备注新增自动插入原文、字体、字号、颜色、粗体、描边、阴影、位置和水平/垂直微调。
• 备注在字幕块上显示蓝色菱形；鼠标悬浮变手型，右键可编辑或删除。
• 学习笔记时间戳标记：自动解析笔记中的 [HH:MM:SS.mmm]，在波形底部显示绿色小旗；悬浮变手型，右键“编辑”会打开学习工具并定位到对应笔记。
• 字幕右键菜单整合：编辑当前句文字、添加备注、书签和笔记统一放入“学习工具”二级菜单；移除“检查字幕时间重叠”菜单项。
• .ruby_manual 标记文件不再写入字幕/视频目录，改存应用数据目录；人工音标校对功能保留。
• 新增单词本：日语/英语分别保存为 UTF-8 BOM TXT，一行一个词，支持手动保存、自动保存和重复词去重。
• 查词助手完善新 NHK 兼容：新 NHK 卡片、发音图、AAC 音频、折叠词形、首条有音频词条显示和显示其余条目入口。
• 新增查词设置：新 NHK 默认显示首条有音频词条（默认关闭），以及备注字体样式相关设置。
• 兼容小学馆日中第三版 MDX：从 h3/pinyin_h 提取词头读音并在汉字上方显示假名，去掉重复词头；补例句、译句、惯用句和口语标签样式；正文缩进、行距和例句排版与 Yomitan 卡片对齐；隐藏 ┏┓┗┛ 排版角标，避免显示成方框问号。
• 词典解释区 Ctrl+悬停小窗查词时，自动播放当前词发音；关闭小窗或切换单词会取消未播放的延迟任务。
• 新 NHK 跳转条目（如 49970 → 50521）自动跟随目标词条，不再把编号「49970」和未解析 XML 显示成词头。
• 新 NHK 例句默认折叠；嵌套小窗里的「词」「音」复制按钮可用。
• 嵌套小窗增加词典分组标题和 NHK「只预览首条 / 显示其余 N 条」折叠，与主查词窗口一致。
• 嵌套小窗右下角可拖动调整大小，记住上次宽高，并限制在窗口范围内。
• 嵌套小窗的音频按钮支持右键循环，行为与主查词窗口一致。
• 词典标题右键新增「全部折叠 / 全部展开」，作用于当前查词窗口的所有词典分组。
• 设置 → 查词 → 词典列表支持鼠标滚轮上下滚动，不必只拖右侧滚动条。
• 查找栏和替换窗口的输入框支持 Ctrl+Z 撤销、Ctrl+Y / Ctrl+Shift+Z 恢复，连续输入合并为一步。
• 修复句中片假名词的读音提示带前文导致新 NHK 漏查：JP token 的 surface 先去掉首尾空白再按 span 截取。
• 小学馆 MDX / Yomitan 的 [注意] 用法说明改为浅黄注记块，和普通释义区分；内容本身不增删。
• 设置 → 查词新增「日文词典例句译文换行」，默认关闭；支持小学馆、明镜等，NHK 和 Jitendex 保持原样。
• 开启译文换行时，明镜译文开头的「/ 」分隔符自动隐藏。
• 嵌套小窗词头字号从 22px 统一为主窗口 20px，词典标签字号同步为 12px。
• 学习统计新增“按语言”标签页：按日语、英语、中文、韩语、其他、未标注汇总今日与累计时长。
• 学习统计数据结构升到 v3；旧版本地统计会清空一次，之后按影片语言重新累计。
• 分发包根目录附带“词典”和“Anki模板”，与 SubtitleLearn.exe 同级，方便直接导入。
• 关于窗口版本更新到 V2.5.3。

========================================
V2.5.2 (2026-12-01)
========================================
主要更新：

• W 键：存在未提交时间轴草稿时，播放草稿 A-B 音频；无草稿时保持原帧级区间音频。
• F5/A：不再使用草稿 A-B，始终播放已提交的整句视频。
• F6/Q：不再使用草稿 A-B，始终播放已提交的整句音频。
• 修复 AI 注音确认框重复弹出的问题：确认期间不再被字幕刷新定时器重复触发。
• 新增字幕时间重叠检查：重叠行显示“⚠重叠”并高亮，状态栏显示重叠数量，波形用红色区域提示。
• 新增字幕时间重叠列表：首次按编辑器居中，记忆位置和大小，可置顶；定位冲突后窗口保持打开，可继续在波形手动修复。
• 重叠列表窗口的置顶选项移到 设置 → 编辑；按钮靠右下角，避免小屏/14 寸遮挡。
• 重叠列表和导出确认窗口使用程序自定义图标；移除列表底部“关闭”按钮，刷新按钮改为“刷新列表”。
• 新增查找/替换窗口（Ctrl+H 或查找栏“替换”）：普通文本替换，支持原文/译文、所有行/所选行、区分大小写；替换当前和全部替换都只产生一个撤销点。
• 查找/替换入口合并：工具栏“编辑”打开查找栏，栏内“替换”打开替换窗口；同一行多处匹配会显示“处数/行数”和上下文，查找下一个逐处移动。
• 查找栏的精确/模糊查找忽略单词两侧标点（引号、逗号、连字符等），只要词相同即可命中；正则模式保持原样。
• 兼容 Jitendex 等 MDX 词典：修复标题换行导致词典 CSS 作用域失效、页面 .glossary 与义项列表冲突的问题；标签、音标、例句和 forms 按 Yomitan 样式渲染。
• 日语 MDX（含 Jitendex）按 Yomitan 日语活用规则查询，待って可命中待つ；英语 MDX 保持原有精确查询逻辑。
• Jitendex MDX 统一使用 Yomitan 词头：汉字显示假名，词/音按钮紧邻词头，去掉重复词头和优先级星标；“音”只复制汉字上的假名（確かめる→たし）；修复复制按钮无内容；日语查词路径补上自动发音调用。
• MDX 日语发音按钮改为蓝色圆形图标，鼠标悬浮显示手型，播放状态更清楚；兼容 NHK日本語発音アクセント辞書 的 Ogg Speex(.spx) 音频，查词时自动转 WAV 播放；NHK 的「ほんと{本当}」词头解析为「本当 / ほんと」，并去掉正文中重复的词头元数据。
• MDX 同一 headword 下的多个 @@@LINK 全部读取；前/まえ 等义项不再因为只取第一个跳转而漏查。
• MDX 同形词条按注音组件（Sudachi）整句读音排序：查词助手把整句交给 JP worker，取光标所在词的读音后只调整 MDX 内部顺序；Yomitan 顺序不变，worker 不可用时回退原始顺序。
• 设置 → 查词词典列表整行都可拖动排序，右侧“≡”是拖动提示；同时保留 ↑/↓ 和右键“置顶/置底”作为兜底。重排只更新现有行，不再整页重建，减少闪烁。
• 保存 SRT、同步项目、导出片段和导到 Anki 前检查重叠；默认返回修改，也可确认后仍然导出。
• 关于窗口版本更新到 V2.5.2。

========================================
V2.5.1 (2026-11-30)
========================================
主要更新：

• 学习统计改为按影片记录；旧版统计不再迁移并已清除。
• 学习统计新增“按影片”时长，并支持右键清空全部或单部影片记录。
• 学习统计纳入项目模式；项目与普通文件模式按视频路径合并为同一部影片。
• 学习计时改为媒体加载成功且用户操作后开始；只统计编辑器前台时间。
• 无操作默认 3 分钟结束本次学习，可在 设置 → 编辑 → 学习统计 中调整。
• 调整时间轴保存后，主列表会同步刷新原文和译文。
• 调整时间轴保存改为临时文件原子替换，不再生成 .backup.srt。
• 修复存储管理的错误提示抢到主窗口、导致存储窗口被隐藏的问题。
• 存储管理对视频/字幕路径失效分别用深红/橙色标记，项目仍然保留。
• 新增当前句文字编辑条：双击波形字幕块或右键选择“编辑当前句文字…”打开；查词助手挡住字幕表时，可直接修改原文和译文。
• 恢复 帮助 → 版本更新 小节。
• 关于窗口版本更新到 V2.5.1。

========================================
V2.5.0 (2026-11-29)
========================================
主要更新：

• 新增学习笔记：字幕编辑器支持书签列表与视频级笔记，支持加粗/下划线、可点击时间戳、自动保存、Word 导出和 JSON 导入导出。
• 新增学习统计：状态栏显示今日/本次；统计窗口提供今日/本周/连续/本月/本年/累计、最近学习记录、最近 7 天和日历视图。
• 学习统计只记录编辑窗口前台使用时间，主程序窗口不计时；支持连续学习天数与日期悬停查看当天时长。
• 快捷键调整：A/F5 播放整句视频，F6/Q 播放整句音频，W 播放区间音频。
• 书签旗标支持手型光标、右键重命名/删除；完善笔记窗口尺寸记忆、滚动条和导出后打开目录。
• 关于窗口和帮助内容更新到 V2.5.0。

========================================
V2.4.0 (2026-11-28)
========================================
主要更新：

• 新增本地 Whisper 离线语音识别：内置 whisper.cpp CPU 运行库，模型不随包分发，用户自行放入 tools\LocalASR\models 后在 设置 → AI → 语音识别 → 本地模型 中选择 ggml-*.bin。
• 本地 ASR 首次识别自动启动，退出程序自动停止；只监听 127.0.0.1:8086，音频不出本机；外部已启动的服务会复用，不强行关闭。设置里的“本地后端”可选自动/CPU/GPU（Vulkan）；当前主包只带 Vulkan/CPU，自动模式会先检测 GPU，失败时回退 CPU。
• 本地 ASR 支持 whisper.cpp 的 GGML 模型；FFmpeg 仍由用户自行配置，不随包分发；CUDA、Aegisub 和模型权重均不打包。
• 语音识别默认仍可使用 DeepSeek / OpenAI 兼容接口；本地 Whisper 作为新增可选通道，不覆盖原有配置。
• 关于窗口和帮助内容更新到 V2.4.0。

========================================
V2.3.0 (2026-11-28)
========================================
主要更新：

• 网页 AI 统一窗口扩展到 8 个站点：DeepSeek / Kimi / 千问 / 豆包 / 智谱清言 / 讯飞星火 / 腾讯元宝 / 文心一言；各站独立登录 profile，互不串号。
• 自动填入适配 TEXTAREA、Kimi Lexical、千问 Slate、豆包 ProseMirror、腾讯元宝 Quill；字幕快速换行时只保留最新原文，不叠加旧文本。
• 新增 Ctrl+Enter 发送：网页 AI 页面、字幕编辑器、查词助手都能触发；Ctrl+Shift+Enter 强制发送网页 AI；单独 Enter / Shift+Enter 保持网页原行为。
• 网页 AI 记住上次选择的站点，首次默认 DeepSeek；切换站点会关闭旧页面并用目标站点独立 profile 重新加载。
• 查词助手“自动问AI”改为只后台填入 API AI 输入框，不自动切换 AI 标签、不抢焦点、不自动发送；API 标签激活且有内容时 Ctrl+Enter 优先发 API AI。
• 网页 AI 顶部栏改为网站下拉框 + “置顶窗口”复选框，置顶默认开启。
• 关于窗口统一显示新版本号；帮助内容补充网页 AI、发送快捷键和多站点说明。
• 本轮不改变自动发送策略：仍然只由用户按键发送，不自动抓取回答。

========================================
V2.2.0 (2026-11-27)
========================================
主要更新：

• 主程序新增独立标记系统：支持自定义标记、标记管理和按标记筛选；主程序标记与编辑器标记相互隔离，不同步。
• 主程序字幕表新增标记列，位于时长和原文之间；支持“已掌握/未掌握”和自定义标记，筛选范围可选当前项目或全部视频。
• 编辑器新增自定义标记、标记筛选和标记管理；支持“任一/全部”标记匹配，可与已掌握筛选组合。
• 编辑器导出片段支持复用人工注音规则：连续/片段模式导出后自动生成 remapped .ruby.json，按源字幕行精确映射时间；找不到对应行时跳过，不生成错误规则；跟读模式暂不生成。
• 修复最后一句波形底色丢失；字幕行循环句尾暂停改为停在句内稳定位置，减少字幕闪烁和偶发不显示；开始时间相同的两行循环不再互相抢回。
• 空格续行改为按字幕行顺序进入下一句，修复重叠/边界情况下跳回上一句。
• ; / ' 支持普通 SRT 草稿 A 点逐帧微调，与 [ / ] 的 B 点调整对应。
• 帮助窗口改为分段异步加载，首次打开不再长时间空白；补充 Anki“注音制卡”说明。
• 字幕提取窗口适配小屏幕，底部进度条和状态栏不再被遮挡。
• 存储管理删除项目确认框改为归属存储管理窗口，不再跳到主界面。
• 设置中“句尾暂停显示字幕”改为固定显示：该开关在 mpv 句尾边界隐藏不稳定，移除后避免闪烁和暂停后无字幕。
• 修复编辑器过限提示、设置页字幕限制实时刷新、标记筛选应用后窗口保持打开等交互问题。

========================================
V2.1.0 (2026-11-24)
========================================
主要更新：
• 编辑器新增 AI 注音：设置 → 音标 勾选后，首次生成 / 重新生成全部音标调用 设置 → AI 的模型，强制 T4 + 自由读音；普通编辑、导出、中文/英语离线；AI 失败回退完整离线结果，不写 .ruby.json。
• 新增 AI 改动清单与 AI 调试日志：在清单勾选认可 / 否决 / 指定读音，设置 → 音标 → 应用 AI 改动清单 只写 context_rules.txt / ai_veto.txt，自动备份并保留最近 10 份。
• context_rules.txt 参与离线注音；ai_veto.txt 只约束 AI；规则新增、修改、删除会使旧音标缓存失效；修复 worker 残留规则和增量改行不读规则。
• 绿色版 AI 数据迁到程序目录 data\ai_review 与 data\ruby_ai_state.json；统一日志放到用户目录 .video_subtitle_app\logs，避免软件目录被删或覆盖时丢失。
• 新增统一调试日志、关于窗口、应用图标和版本横幅；主帮助窗口可全屏，关于为独立固定窗口，版本只在关于页显示。
• 设置 → 播放 新增“隐藏播放器进度条”和“显示选项”分组；O / o 保持原切换行为并记忆，日志记录 OSC 状态冲突。
• 编辑器新增 `Ctrl+F` 查找栏：只查当前字幕表，支持模糊/精确/正则和原文/译文范围，匹配行整行高亮；跳转暂停到匹配句首，不自动播放。
• 查找栏可勾选“仅显示匹配”，临时隐藏不匹配行；关闭查找栏恢复全部行，不改字幕数据。
• 查找结果可用 ↑/↓ 在结果列表里跳转；跳转前暂停则保持暂停，播放中则继续播放。
• 查找统一忽略大小写/全半角/空白差异；精确模式英文整词、中文日文包含；正则模式忽略大小写。
• 查找支持上下文行扩展（上/下 0–99），匹配行蓝色、上下文行灰色；范围重叠/相邻自动合并，关闭查找恢复全表。
• MPV 窗口位置/大小改为主程序与编辑器分开记忆：mpv_window_main.json / mpv_window_editor.json，关闭一个窗口不会覆盖另一个；旧 mpv_window.json 只迁移给主程序。
• 编辑器 `文件 → 工具`：可打开“提取音频”“字幕功能”“片段合并”，复用主程序独立工具窗口。
• 关于窗口 → GitHub 仓库：统一从关于窗口访问项目仓库；帮助窗口保留“支持项目”入口。
• 一键打包恢复干净构建，并检查主程序、注音工具、关于图片是否齐全。

========================================
V2.0.12 (2026-11-20)
========================================
主要更新：
• AI 助手完善：提示词从 localStorage 迁移到用户目录 `.video_subtitle_app/prompts.json`，支持多选、Ctrl+A、空格批量勾选、Delete、右键使用/编辑/删除
• 两种发送都不再自动附加当前字幕/查词/词典摘录；`发送` 带勾选提示词，`纯发送` 只跳过勾选提示词，历史轮数和联网搜索按设置生效
• 历史会话改为“时间 / 标题 / 轮数”表格，支持勾选批量删除；AI 回答支持 Markdown 表格、右键复制全部对话或单条回答；会话超过 300 个或 50 MB 时自动清理最旧文件
• 设置新增「缓存管理」页：MDX 索引缓存超过 256 MB 自动清理最旧文件，可勾选清理 MDX / 波形 / WebView2 / 旧缓存 / 日志；查词窗口的 WebView2 改用独立用户目录，不再和 pywebview 共用缓存
• 新增 AI 回答字号 10–24px，正文、标题、代码、表格、来源同比例缩放，修改后立即生效并记忆
• 查词窗口草稿栏右侧新增 `复制`、`问 AI`：一键复制原文，或直接切到 AI 页并填入输入框
• 新增语音识别：AI 工具栏 `语音` 可选择音频文件，或直接输入 WAV/MP3 等文件路径；调用 DeepSeek ASR 转文字后填入输入框
• 发送前确认：敏感文件路径（.env、密钥等）、文本超 10 万字符先确认；图片总大小超过 30 MB 直接阻止
• 查词窗口标题改为「查词助手」；修复 AI 设置页数字框单位错位、输入框宽度不一致；移除与查词设置重复的 AI 置顶项
• Yomitan 词典目录改为 `.video_subtitle_app/yomitan_dictionaries`，升级自动从旧 `dictionaries` 迁移
• 波形区未打开媒体时显示「打开视频后显示波形」，不再误报「波形加载中」
• 修复导出片段时 ffmpeg 控制台窗口闪烁；修复启动时 subprocess 包装递归导致的崩溃

========================================
V2.0.11 (2026-11-19)
========================================
主要更新：
• 新增 MDX / MDD 词典：导入 `.mdx` 后按需读取同目录 `.mdd` 资源，不复制原始文件；查词窗口与 Yomitan 词典统一按顺序查询
• 查词完整性：日语扫描范围扩大，英语支持向前组合 1–2 个词，`jump in`、`little bit` 这类短语不再漏查
• 高亮修正：结果显示 `jump in` 时高亮整段短语，不再只亮单词或扩到整句；切换查询时先清掉旧高亮
• MDX 词条点击英文例句/义项可切换该段中文翻译；点击正文不再触发嵌套查词，取词统一用鼠标悬浮/Ctrl+悬浮
• 新增 `AI` 页签：查词窗口内直接问 AI，自动带入当前句子、当前词和词典摘录；支持提示词、纯发送、流式回答、停止、清空和上下文轮数
• 新增 AI 配置页（API Key / Base URL / 模型 / 上下文轮数 / 系统提示词），与 WINAPI 的 OpenAI 兼容接口一致
• 新增「字幕表字号」：编辑器 → 设置 → 编辑里调整，主程序和编辑器字幕表共用，原文/译文同字号，范围 8–24 pt，记忆偏好
• 设置页调整：查词页顺序改为自动复制、关闭保留、置顶、词典标题悬浮，默认全部关闭；提示文字统一移入帮助
• 查词窗口继续使用 WebView2；缓存版本更新，修复旧页面/旧结果缓存导致的高亮不一致
• 自动复制保持独立：只影响剪贴板，不影响查词窗口内容同步

========================================
V2.0.10 (2026-11-17)
========================================
主要更新：
• 字幕编辑器新增“导出片段”：可选择片段切割/连续切割，复用主程序切割后端，产物与主程序导出一致
• 导出片段设置：片段/连续切割、按序号/序号+字幕命名、输出目录、CRF/编码预设；状态栏右侧显示进度并可取消
• 导到Anki 支持取消：验证/提取阶段直接中止；建卡阶段取消会先提示，已创建的卡片可能保留
• 导出/Anki 临时文件改用程序目录的 `_temp`（不可写时回退系统临时目录）；启动或下次导出时清理上次中断的临时目录
• 移除 设置 → Anki 的“清理缓存”按钮；未被卡片引用的媒体改用 Anki 自带“工具 → 检查媒体 → 删除未使用”清理
• 导出片段完成后只弹一个窗口：显示摘要（段数/跳过、用时与平均、素材时长、CRF/预设、输出目录名）并询问是否打开输出目录，状态栏同时显示用时
• 导出进度改为“阶段名 + 已用时间”，生成完整字幕阶段显示真实 i/N，不再出现 1784/1784 长时间不动的误导进度
• 导出片段的音频提取改为 8 路并行（与主程序一致），长片导出时间明显缩短
• Anki 导出的验证/提取/建卡阶段状态栏增加已用时间，建卡慢时不再像卡死
• 字幕编辑器打开项目时先显示窗口和表头再加载数据，1784 行不再先空白几秒；表头统一 9pt 粗体
• 启动默认先进入字幕编辑器；编辑器新增“项目库”按钮，关闭编辑器回到主窗口；设置 → 启动可取消“启动时先进入字幕编辑器”恢复旧方式
• 首次没有 mpv_window_main.json / mpv_window_editor.json 时使用 570x321 默认小窗，MPV 第一次打开不再铺满屏幕
• 主窗口和字幕编辑器记住关闭时的最大化状态：最大化后关闭，下次仍最大化；普通大小/位置也保留
• 查词窗口支持导入多本 Yomitan format 3 词典，列表里可启用/停用、重建索引；鼠标悬停单词自动查词，有词组优先显示词组，没有则显示单词释义，结果会标出词典名和词频；支持按标签过滤、粗体/斜体/颜色等结构化排版；查词窗口会记住大小、位置、最大化和上下分栏高度
• 查词窗口新增 WebView2 渲染：优先使用词典自己的 styles.css，按词典 scope 注入；WebView2 不可用时自动回退原来的 Tk 窗口
• 导出片段合并改为直接引用 chunks，不再复制整批媒体到临时目录；修正含单引号路径的 concat 转义

========================================
V2.0.9 (2026-11-16)
========================================
主要更新：
• MPV 频繁弹窗问题改为常驻悬浮窗口
• 新增“跟读模式”导出，句子与句子之间可自定义停顿跟读时长
• 新增时间轴波形图，可视化动态调整
• 新增字幕编辑窗口，可以单独导入视频或已导入的项目文件中直接跳转编辑窗口对字幕可视化调
• 新增字幕编辑窗口视频片段导入到Anki复习

字幕编辑器项目模式：
• 主程序项目下拉框、字幕表行、存储管理项目列表右键新增“打开编辑器”
• 从字幕表行进入会定位到该片段；编辑器从数据库载入整个项目
• 支持时间/文字/增删/合并/拆分的双向同步，保留未改动片段 id
• `Ctrl+S` 只写 SRT；点“同步回主程序项目”才写数据库，同步前做内容指纹冲突检测（默认取消），写前备份 app.db（默认保留最近 10 份）、写后重写项目 SRT
• 改时间清空失效切片文件，只改文字只清片段字幕文件
• 同一时间只允许一个 mpv：打开编辑器会结束主播放器，关闭编辑器后主播放器恢复可用

播放与波形：
• 激活字幕块整块保持在波形可视区，不再只露起点
• 修复停在 A/B 点、循环结束、合并/拆分后黄色底色丢失（含拆分后编辑、设置 A 点、撤销/重做）；编辑 A 点把草稿拉到播放头之后时临时钉住本行；点草稿或正式 A/B 范围也不会清掉底色
• 字幕编辑器右键菜单精简为“播放设置项 / 字幕设置项 / 播放选中行 / 合并选中行 / 删除”；播放选中行支持连续或跨行，只播选中的段
• 播放类快捷键录键支持 Ctrl / Shift / Alt 组合；不再提示“暂不支持 Alt 组合键”
• 自定义播放键：组合键全局生效；改成无修饰单键（字母 / 数字 / F 键）时只在波形画布有焦点时生效，设置里标「仅波形」，避免在字幕表或输入框打字误触；默认单键仍保持原全局行为
• 设置 → 播放新增“隐藏波形图区域”（默认不隐藏）：隐藏后整个底部时间轴收起、字幕表占满，鼠标定 A/B、拖线、点区间条不可用，键盘播放/切句/切区间仍可用；取消勾选恢复原高度
• 设置 → 播放新增“清除波形缓存”：只删可再生的波形缓存（最多保留 20 个）和时间轴内存缓存，不影响字幕/视频/项目/设置
• 波形静态层改为一张透明图片缓存，A/B 切换只移动激活块底色和边界颜色；播放头复用同一条 Canvas 线，低性能机器经过 A/B 点时不再因整幅重画停顿
• 字幕编辑器新增固定键：F 等同 ↓（下一句），P 显示 / 隐藏播放器画面（隐藏后只听声音）
• 字幕编辑器支持拖拽导入 SRT / ASS：视频优先找同名 SRT，再找同名 ASS；视频+字幕同时拖入时用拖入的字幕；一次一个视频和一个字幕，项目模式禁止拖拽换文件
• 新增播放固定键：Z 切换 1.0×/上次加速速度，X/C 减/加 0.1×，1~4 速度预设（0.5/1.0/1.5/2.0×，范围 0.1~3.0×，可在设置里改），Alt+←/→ 后退/前进 5 秒，←/→ 切换激活区间，[/] 微调 B 点 1 帧（区间模式调激活区间）
• 播放选中行开始时先隐藏旧位置的字幕，seek 到选中行 A 点后再显示，修复视频字幕“旧句→选中句”依次闪一次
• 单行复读改用 mpv 原生 A-B 循环，和字幕行循环同一套回跳，修复单行循环不稳定、每遍闪一下；多行播放仍逐段过渡
• mpv 窗口位置/大小改为程序统一记录一份（主程序和编辑器共用），并禁用第三方 window-positioning.lua；关闭时自动保存，下次主程序/编辑器都恢复同一位置大小
• 帮助提醒：以后整体替换 portable_config 后，要检查并删除/改名 scripts/window-positioning.lua，否则新包会重新带回旧窗口记忆脚本
• 新增帧级间循环：右键播放设置项开启，一个字幕块可建多个临时 A-B 区间；点击区间激活，S/D 播激活区间，F5 播整句视频，F6 播整句音频（整句快捷键可自定义）；区间只存编辑器偏好，最多保留 20 个视频/项目和 2000 段
• 表格自动居中改为“只在本行不可见时滚动”，两段来回预览不再上下串动
• “提取音频”窗口不再固定 700 高：单文件 520、批量 620，小屏按屏幕高度自动压缩，切换模式自动调整高度
• “字幕压制 / 字幕提取”窗口改为透明首帧 + 绘制完成后显示；FFmpeg 检测延后且不再启动控制台，老电脑打开时不再闪几次
• 存储管理新增“数据库备份”：同步前自动备份 app.db，默认保留最近 10 份；可一键恢复最近备份，恢复前自动另存当前库

========================================
V2.0.8 (2026-06-18)
========================================

新增功能：
• [优化功能] 
  - 增加开源网址

========================================
V2.0.7 (2025-12-15)
========================================

新增功能：
• [优化功能] 
  - 将原有的“标准模式”复选框隐藏起来，统一使用复选框“重新编码”导出

========================================
V2.0.6 (2025-12-14)
========================================

新增功能：
• [优化功能] 
  - 将原有串行切割导出改为并行切割导出

========================================
V2.0.5 (2025-12-01)
========================================

新增功能：
• [字幕压制] 
  - 新增ass格式压制
• [字幕提取] 
  - 新增视频与字幕分离
• [字幕列表] 
  - 支持单选、多选删除字幕行列表
  - 优化了MPV界面简洁性，隐藏了播放器底部任务栏
  - 快捷按键 q 退出关闭MPV播放器
  -更多自定义MPV界面~\\mpv\\portable_config\\mpv.conf
修复BUG：
• [双语分离] 
  - 修复双语分离报错弹窗提示不详细问题

========================================
V2.0.4 (2025-11-05)
========================================

新增功能：
• [字幕工具] 新增"提取音频"功能
  - 支持单文件和批量转换模式
  - 支持 MP3、AAC、WAV、FLAC、M4A 格式
  - 使用 VBR（可变比特率）质量设置
  - 批量转换自动创建带时间戳的输出文件夹（extracted_audio_YYYYMMDD_HHMMSS）
  - 支持拖拽视频文件或文件夹
  - 非模态窗口设计，允许最小化
  - 按钮位置：字幕列表组件工具栏

界面优化：
• 提取音频对话框采用简洁布局
  - 转换模式放在最前面
  - 音频格式和质量在同一行显示
  - 移除冗余提示文字
  - 输入框使用占位符提示（拖拽视频文件到此处或点击浏览..）
• 批量模式优化
  - 支持拖拽多个文件或文件夹
  - 自动去重文件列表
  - 显示文件大小信息
  - 添加清空列表确认对话框
  - 移除扫描目录按钮，简化操作

功能改进：
• 修复进度条显示 99% 问题，强制显示 100%
• 转换过程中禁用模式切换按钮
• 输入路径变化时自动更新输出路径
• 兼容用户手动选择输出目录（不覆盖用户设置）
• 使用自定义消息框避免窗口失焦最小化

技术优化：
• 导入 custom_messagebox 模块，解决 Windows MessageBox 导致的窗口最小化问题
• 添加 _restore_dialog_focus() 方法恢复窗口焦点
• 优化占位符处理逻辑，提升用户体验
• 完善错误处理和焦点管理
• 批量和单文件模式分别处理输出目录


========================================
V2.0.3 (2025-10-XX)
========================================

新增功能：
• [字幕工具] 新增"字幕压制"功能
  - 使用 FFmpeg 将 SRT 字幕内封到视频中
  - 输出 MKV 格式视频（含内封字幕轨道）
  - 使用复制模式，无需重新编码，速度快
  - 支持拖拽视频和字幕文件
  - 非模态窗口设计
  - 需要系统已安装 FFmpeg 并加入 PATH

界面优化：
• 字幕压制对话框
  - 清晰的文件选择区域
  - 实时进度显示
  - 处理完成后询问是否打开输出文件夹


========================================
V1.0.0 (2025-10-09)
========================================

首个正式版本发布

核心功能：
• 视频字幕导入与管理
  - 支持单文件和批量导入
  - 自动识别同名字幕文件
  - 智能切割字幕片段

• 智能搜索系统
  - 文本搜索：模糊、精确、正则三种模式
  - 时长过滤：支持 <、<=、>、>= 运算符
  - 时间区间过滤：指定视频时间段
  - 上下文扩展：查看前后行字幕
  - 跨项目全局搜索

• 视频播放功能
  - 片段循环播放
  - 连续播放模式
  - 可调节重复次数
  - MPV 播放器集成

• 片段导出系统
  - 标准模式和重新编码两种模式
  - 连续切割和片段切割选项
  - 自动生成校准字幕
  - 支持单项目和跨项目导出
  - 队列管理批量任务

• 字幕工具集
  - 双语分离：拆分双语字幕
  - 单语合并：合并为双语字幕
  - 提取纯文本：生成文本学习材料
  - 提取时间轴：导出时间轴信息
  - 双语互换：交换上下行顺序
  - SRT<->ASS 格式转换
  - 字幕压制：内封字幕到视频

• 存储管理
  - 查看项目统计信息
  - 删除项目释放空间
  - 数据库优化功能

• 片段合并
  - 重新合并已导出的切割片段
  - 自定义片段间隔时间

界面特性：
• 现代化 Tkinter 界面设计
• 支持拖拽文件操作
• 实时进度显示
• Toast 通知提示
• 快捷键支持（Ctrl+F、F5、ESC）
• 非模态窗口设计
• 分页浏览大量数据

技术实现：
• Python + Tkinter 开发
• FFmpeg 视频处理
• MPV 播放器集成
• SQLite 数据库
• 多线程异步处理
• 内存优化设计

已知限制：
• 仅支持 SRT 格式字幕
• 跨项目合并可能有音画不同步问题
• 需要系统安装 FFmpeg


========================================
未来计划
========================================

即将推出的功能：
• 支持更多字幕格式（VTT、ASS 等）
• 添加云同步功能
• 学习进度统计
• 生词本管理
• 移动端适配
• AI 辅助学习功能
• 多语言界面支持

性能优化计划：
• 优化大文件处理速度
• 改进搜索算法效率
• 降低内存占用
• 支持硬件加速编码

用户体验改进：
• 更多主题皮肤选择
• 自定义快捷键
• 批量操作增强
• 更详细的帮助文档


========================================
版本命名规则
========================================

版本号格式：主版本号.次版本号.修订号

• 主版本号：重大功能更新或架构变更
• 次版本号：新增功能或重要改进
• 修订号：bug 修复或小优化

示例：
• V1.0.0 → V2.0.0：重大架构升级
• V2.0.3 → V2.0.4：新增提取音频功能
• V2.0.4 → V2.0.5：修复某个 bug


========================================
获取更新
========================================

• GitHub 仓库：https://github.com/fengye398-cpu/video_subtitle_cut

感谢您使用 SubtitleLearn！
        """

        text_widget.set_text(changelog_text)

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
