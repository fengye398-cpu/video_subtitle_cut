# -*- coding: utf-8 -*-
"""Selected-row speech recognition for the standalone editor.

Keeps the current editor's model-free responsibilities separate:
- extract a short audio clip with ffmpeg;
- call the existing shared ASR provider;
- show a simple read-only result preview;
- apply preview results to selected rows with F8 (overwrite) / F9 (append).
"""
from __future__ import annotations

import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox

from core import asr
from ui.editor import clip_export
from ui.editor import editor_v2_theme

FONT = "Microsoft YaHei UI"


class RowAsrController:
    POLL_MS = 80

    def __init__(self, editor):
        self.editor = editor
        self.root = editor.root
        self.busy = False
        self.batch_mode = False
        self.batch_total = 0
        self.batch_done = 0
        self.batch_success = 0
        self.batch_fail = 0
        self.cancel_event = threading.Event()
        self.queue = None
        self._poll_job = None
        self.results = {}
        self.preview_win = None
        self.preview_text = None
        self._preview_suppressed = False
        self._closed = False

    # ---------- helpers ----------
    def _say(self, text, error=False):
        try:
            self.editor._set_list_hint(text, error=error)
        except Exception:
            pass

    def _one_line(self, text):
        return " ".join(str(text or "").split())

    def selected_rows(self):
        entries = self.editor.entries
        rows = []
        try:
            rows = sorted({
                int(i) for i in self.editor.tree.selection()
                if str(i).isdigit()
            })
        except Exception:
            rows = []
        if not rows:
            row = getattr(self.editor, "selected_row", -1)
            if 0 <= row < len(entries):
                rows = [row]
        return [r for r in rows if 0 <= r < len(entries)]

    @staticmethod
    def _key(row_entry):
        return float(row_entry["start"]), float(row_entry["end"])

    def _start_poll(self):
        if self._poll_job is not None or self._closed:
            return
        try:
            self._poll_job = self.root.after(self.POLL_MS, self._poll)
        except tk.TclError:
            self._poll_job = None

    def _stop_poll(self):
        if self._poll_job is not None:
            try:
                self.root.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None

    def _reset_preview(self):
        self.results = {}
        self._preview_suppressed = False
        if self.preview_text is not None:
            try:
                self.preview_text.configure(state="normal")
                self.preview_text.delete("1.0", "end")
                self.preview_text.configure(state="disabled")
            except tk.TclError:
                pass

    # ---------- recognition ----------
    def transcribe_selected(self):
        if self.busy:
            self._say("语音识别正在进行，请稍候")
            return
        if (getattr(self.editor, "_asr_job", None) is not None
                or getattr(self.editor, "_ocr_job", None) is not None
                or getattr(self.editor, "_ocr_selecting", False)):
            self._say("整片识别或 OCR 正在进行，请稍候", error=True)
            return
        if not self.editor.video_path or not os.path.isfile(self.editor.video_path):
            messagebox.showwarning("语音识别", "请先打开视频或音频文件。", parent=self.root)
            return
        rows = self.selected_rows()
        if not rows:
            messagebox.showwarning("语音识别", "请先在字幕表里选择一行。", parent=self.root)
            return
        try:
            if not asr.has_api_key():
                messagebox.showerror(
                    "语音识别",
                    "尚未配置 API Key / 本地识别。\n"
                    "旧版设置中的 ASR 配置仍然生效；新设置页的 AI 配置迁移尚未完成。",
                    parent=self.root,
                )
                return
        except Exception as exc:
            messagebox.showerror("语音识别", f"读取 ASR 配置失败：\n{exc}", parent=self.root)
            return
        if not clip_export.has_audio_stream(self.editor.video_path):
            messagebox.showwarning("语音识别", "当前媒体没有音轨，无法识别。", parent=self.root)
            return
        if clip_export.find_tool("ffmpeg") is None:
            messagebox.showerror("语音识别", "找不到 ffmpeg，无法提取字幕片段音频。", parent=self.root)
            return
        entries = self.editor.entries
        tasks = []
        for row in rows:
            entry = entries[row]
            try:
                start, end = float(entry["start"]), float(entry["end"])
            except (KeyError, TypeError, ValueError):
                continue
            if end > start:
                tasks.append((row, start, end))
        if not tasks:
            messagebox.showwarning("语音识别", "选中的行没有有效音频时间段。", parent=self.root)
            return
        if getattr(self.editor, "_cell_edit", None) is not None:
            self.editor._end_cell_edit(True)
        self.busy = True
        self.batch_mode = len(tasks) > 1
        self.batch_total = len(tasks)
        self.batch_done = 0
        self.batch_success = 0
        self.batch_fail = 0
        self.cancel_event.clear()
        self.queue = queue.Queue()
        self._reset_preview()
        label = f"语音识别中… 0/{len(tasks)}" if self.batch_mode else "语音识别中…"
        self._say(label)
        threading.Thread(
            target=self._worker, args=(tasks,),
            name="vsa-editor-v2-row-asr", daemon=True,
        ).start()
        self._start_poll()

    def _worker(self, tasks):
        for index, (row, start, end) in enumerate(tasks, 1):
            if self.cancel_event.is_set():
                break
            started = time.monotonic()
            try:
                result = self._transcribe_one(row, start, end)
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}
            elapsed = time.monotonic() - started
            try:
                self.queue.put(("item", index, row, result, elapsed))
            except Exception:
                pass
        try:
            self.queue.put(("done",))
        except Exception:
            pass

    def _transcribe_one(self, row, start, end):
        entry = self.editor.entries[row]
        tmp = None
        try:
            ffmpeg = clip_export.find_tool("ffmpeg")
            if not ffmpeg:
                raise RuntimeError("找不到 ffmpeg")
            tmp = tempfile.mkdtemp(prefix="vsa_editor_v2_asr_")
            wav_path = os.path.join(tmp, "clip.wav")
            cmd = [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-ss", f"{float(start):.3f}",
                "-i", self.editor.video_path,
                "-t", f"{float(end) - float(start):.3f}",
                "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
                wav_path,
            ]
            proc = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=120,
                creationflags=getattr(clip_export, "CREATE_NO_WINDOW", 0)
                if os.name == "nt" else 0,
            )
            if proc.returncode != 0 or not os.path.isfile(wav_path):
                detail = (proc.stderr or "").strip()[:300]
                raise RuntimeError("音频切片失败" + (f"：{detail}" if detail else ""))
            return asr.transcribe_file(wav_path)
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)

    # ---------- polling ----------
    def _poll(self):
        self._poll_job = None
        if self._closed:
            return
        processed = False
        try:
            while True:
                item = self.queue.get_nowait()
                processed = True
                kind = item[0] if isinstance(item, tuple) else ""
                if kind == "item":
                    _, index, row, result, elapsed = item
                    self._handle_item(index, row, result, elapsed)
                elif kind == "done":
                    self._finish()
        except queue.Empty:
            pass
        except Exception:
            self.busy = False
            self._say("语音识别异常", error=True)
        finally:
            if self.busy and not self._closed:
                self._start_poll()
            elif not processed and self.busy:
                self._start_poll()

    def _handle_item(self, index, row, result, elapsed):
        ok = bool(isinstance(result, dict) and result.get("ok"))
        text = self._one_line((result or {}).get("text") if isinstance(result, dict) else "")
        if not ok or not text:
            if self.batch_mode:
                self.batch_fail += 1
                self.batch_done = max(self.batch_done, int(index))
                self._say(f"语音识别中… {self.batch_done}/{self.batch_total} · 第 {row + 1} 行失败")
            else:
                error = str((result or {}).get("error") or "未识别到语音")
                self._say(f"语音识别失败：{error}", error=True)
                messagebox.showwarning("语音识别", error, parent=self.root)
            if not self.batch_mode:
                self.busy = False
            return
        try:
            key = self._key(self.editor.entries[row])
        except (IndexError, KeyError, TypeError, ValueError):
            key = None
        if key is not None:
            self.results[key] = text
        if self.batch_mode:
            self.batch_success += 1
            self.batch_done = max(self.batch_done, int(index))
            self._say(f"语音识别中… {self.batch_done}/{self.batch_total} · 第 {row + 1} 行")
        else:
            self._say(f"语音识别完成 · 用时 {elapsed:.1f} 秒")
        if not self._preview_suppressed:
            self._show_preview(text, append=bool(self.batch_mode))

    def _finish(self):
        self.busy = False
        if self.batch_mode:
            if self.cancel_event.is_set():
                self._say(
                    f"语音识别已停止：成功 {self.batch_success}，失败 {self.batch_fail}")
            else:
                self._say(
                    f"语音识别完成：成功 {self.batch_success}，失败 {self.batch_fail}",
                    error=bool(self.batch_fail),
                )
            if self.batch_fail and not self.cancel_event.is_set():
                messagebox.showwarning(
                    "语音识别",
                    f"批量识别完成：成功 {self.batch_success} 行，失败 {self.batch_fail} 行。",
                    parent=self.root,
                )
        elif not self.batch_mode:
            return

    # ---------- preview ----------
    def _show_preview(self, text, append=False):
        self._ensure_preview()
        if self.preview_text is None:
            return
        try:
            self.preview_text.configure(state="normal")
            if not append:
                self.preview_text.delete("1.0", "end")
            elif self.preview_text.get("1.0", "end-1c").strip():
                self.preview_text.insert("end", "\n")
            self.preview_text.insert("end", text)
            self.preview_text.see("end")
            self.preview_text.configure(state="disabled")
        except tk.TclError:
            pass

    def _ensure_preview(self):
        try:
            if self.preview_win is not None and self.preview_win.winfo_exists():
                self.preview_win.deiconify()
                self.preview_win.lift()
                return
        except tk.TclError:
            pass
        pal = editor_v2_theme.ui_palette(getattr(self.editor, "theme_name", "light"))
        bg, panel, text = pal["BG"], pal["PANEL"], pal["TEXT"]
        win = tk.Toplevel(self.root)
        win.title("语音识别结果")
        win.configure(bg=bg)
        win.resizable(True, True)
        try:
            win.geometry("540x260")
            win.minsize(360, 160)
        except tk.TclError:
            pass
        body = tk.Frame(win, bg=bg, padx=12, pady=10)
        body.pack(fill=tk.BOTH, expand=True)
        hint = tk.Label(
            body, text="识别结果预览（只读）。F8 覆盖所选行原文，F9 追加到所选行原文；关闭窗口会停止批量识别。",
            bg=bg, fg=pal["MUTED"], font=(FONT, 9), anchor="w", justify="left",
            wraplength=500,
        )
        hint.pack(fill=tk.X, pady=(0, 6))
        text_box = tk.Frame(body, bg=panel)
        text_box.pack(fill=tk.BOTH, expand=True)
        editor_text = tk.Text(
            text_box, wrap="word", bg=panel, fg=text, insertbackground=text,
            relief="flat", bd=0, highlightthickness=0, padx=10, pady=8,
            font=(FONT, 10), state="disabled",
        )
        scroll = tk.Scrollbar(text_box, command=editor_text.yview)
        editor_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        editor_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        bar = tk.Frame(body, bg=bg)
        bar.pack(fill=tk.X, pady=(8, 0))
        tk.Label(
            bar, text="F8 覆盖 / F9 追加", bg=bg, fg=pal["MUTED"], font=(FONT, 8),
        ).pack(side=tk.LEFT)
        tk.Button(
            bar, text="关闭", command=self._close_preview, bg=pal["BUTTON_BG"],
            fg=pal["BUTTON_FG"], activebackground=pal["BUTTON_ACTIVE"],
            activeforeground=text, relief="flat", bd=0, highlightthickness=0,
            padx=10, pady=3, cursor="hand2", font=(FONT, 9),
        ).pack(side=tk.RIGHT)
        win.bind("<Escape>", lambda _event: self._close_preview())
        win.protocol("WM_DELETE_WINDOW", self._close_preview)
        self.preview_win = win
        self.preview_text = editor_text
        try:
            win.lift()
        except tk.TclError:
            pass

    def _close_preview(self):
        if self.busy:
            self.cancel_event.set()
            self._preview_suppressed = True
            self._say("正在停止语音识别…")
        win = self.preview_win
        self.preview_win = None
        self.preview_text = None
        self.results = {}
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass

    # ---------- apply F8 / F9 ----------
    def apply_results(self, append=False):
        if getattr(self.editor, "_cell_edit", None) is not None:
            self._say("请先结束单元格编辑再应用识别结果", error=True)
            return "break"
        if self.busy and self.batch_mode:
            self._say("请等当前批量识别结束后再应用", error=True)
            return "break"
        if not self.results:
            self._say("还没有可用的识别结果：先用选中行语音识别")
            return "break"
        rows = self.selected_rows()
        if not rows:
            self._say("请先在字幕表里选中一行", error=True)
            return "break"
        changes = []
        skipped = 0
        for row in rows:
            entry = self.editor.entries[row]
            try:
                key = self._key(entry)
            except (KeyError, TypeError, ValueError):
                skipped += 1
                continue
            text = self.results.get(key)
            if not text:
                skipped += 1
                continue
            old = str(entry.get("text") or "")
            new = ((old.rstrip() + " " + text).strip()
                   if append and old.strip() else text)
            if new != old:
                changes.append((row, new))
        if not changes:
            self._say("选中的行没有可应用的识别结果", error=True)
            return "break"
        label = "识别结果追加原文" if append else "识别结果覆盖原文"
        applied = self.editor.document.apply_primary_changes(changes, label=label)
        if not applied:
            self._say("原文没有变化", error=True)
            return "break"
        tail = f"，{skipped} 行没有识别结果已跳过" if skipped else ""
        self.editor._after_structure_change(
            applied[0],
            f"已用识别结果{'追加' if append else '覆盖'}原文 {len(applied)} 行{tail}（Ctrl+Z 撤销）",
        )
        return "break"

    # ---------- lifecycle ----------
    def shutdown(self):
        self._closed = True
        self.cancel_event.set()
        self._stop_poll()
        try:
            self._close_preview()
        except Exception:
            pass
        self.preview_win = None
        self.preview_text = None
