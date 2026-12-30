# -*- coding: utf-8 -*-
"""UI-independent document model for the experimental subtitle editor.

The Tk window is only a view over this model. A future Qt implementation can
reuse the same document, undo history, SRT round-trip rules and save logic.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re
from typing import Callable

from core import ass_io, srt_io
from ui.editor.autosave import AutoSaveManager

# Keep the same minimum duration rule as the production editor.
MIN_ENTRY_DURATION = 0.2
UNDO_LIMIT = 200


class ReadOnlyDocumentError(RuntimeError):
    """Raised when an ASS/read-only document is edited or saved."""


def split_entry_text(text: str) -> tuple[str, str]:
    """Match the existing editor: first line is original, the rest is translation."""
    primary, _, secondary = str(text or "").partition("\n")
    return primary, secondary


def join_entry_text(primary: str, translation: str) -> str:
    if translation:
        return f"{primary}\n{translation}"
    return primary


def normalize_entries(raw_entries) -> list[dict]:
    entries = []
    for item in raw_entries or []:
        text = str(item.get("text") or "")
        primary, secondary = split_entry_text(text)
        try:
            start = float(item.get("start", 0.0))
            end = float(item.get("end", 0.0))
        except (TypeError, ValueError):
            continue
        entries.append({
            "start": start,
            "end": end,
            "text": primary,
            "translation": secondary,
        })
    entries.sort(key=lambda item: item["start"])
    return entries


def normalize_saved_entries(raw_entries) -> list[dict]:
    """Normalize entries from new or legacy autosave JSON."""
    entries = []
    for item in raw_entries or []:
        if not isinstance(item, dict):
            continue
        if "translation" in item:
            primary = str(item.get("text") or "")
            secondary = str(item.get("translation") or "")
        else:
            primary, secondary = split_entry_text(str(item.get("text") or ""))
        try:
            start = float(item.get("start", 0.0))
            end = float(item.get("end", 0.0))
        except (TypeError, ValueError):
            continue
        entries.append({
            "start": start,
            "end": end,
            "text": primary,
            "translation": secondary,
        })
    entries.sort(key=lambda item: item["start"])
    return entries


def read_subtitle(path) -> tuple[list[dict], dict]:
    """Read SRT/ASS using the production readers and return entries + metadata."""
    path = Path(path)
    if path.suffix.lower() in (".ass", ".ssa"):
        raw = ass_io.read_ass(str(path))
        info = {
            "path": str(path),
            "format": "ass",
            "encoding": "utf-8-sig",
            "newline": "\n",
            "editable": False,
        }
    else:
        raw, encoding, newline = srt_io.read_srt(str(path))
        info = {
            "path": str(path),
            "format": "srt",
            "encoding": encoding,
            "newline": newline,
            "editable": True,
        }
    return normalize_entries(raw), info


class SubtitleDocument:
    """Editable subtitle document with snapshot undo/redo.

    ``entries`` is deliberately a public list. The existing TimelineView keeps
    a reference to it, so all edits update the same list object in place.
    """

    def __init__(self, entries=None, autosave: AutoSaveManager | None = None):
        self.entries = entries if entries is not None else []
        self.path = ""
        self.format = "srt"
        self.encoding = "utf-8-sig"
        self.newline = "\n"
        self.editable = True
        self.dirty = False
        self._undo_stack: list[tuple[str, list[dict]]] = []
        self._redo_stack: list[tuple[str, list[dict]]] = []
        self._saved_snapshot = deepcopy(self.entries)
        self._listeners: list[Callable] = []
        self._autosave = autosave or AutoSaveManager()
        self._word_highlight_provider = None

    # ---------- listeners / hooks ----------
    def add_listener(self, callback: Callable):
        self._listeners.append(callback)

    def _notify(self, event: str, **payload):
        for callback in list(self._listeners):
            try:
                callback(event, **payload)
            except Exception:
                pass

    def set_word_highlight_provider(self, provider):
        """Future word-highlighting hook.

        The provider is UI-agnostic; a future Tk/Qt view can consume spans for
        the selected subtitle line without changing the document model.
        """
        self._word_highlight_provider = provider

    def get_word_spans(self, index: int, language: str = ""):
        if self._word_highlight_provider is None:
            return []
        if index < 0 or index >= len(self.entries):
            return []
        try:
            return self._word_highlight_provider.spans(
                self.entries[index].get("text", ""), language,
            ) or []
        except Exception:
            return []

    # ---------- load / save ----------
    def _reset_history(self):
        self._undo_stack = []
        self._redo_stack = []
        self._saved_snapshot = deepcopy(self.entries)
        self.dirty = False

    def load(self, path):
        entries, info = read_subtitle(path)
        self.entries[:] = entries
        self.path = info["path"]
        self.format = info["format"]
        self.encoding = info["encoding"]
        self.newline = info["newline"]
        self.editable = bool(info["editable"])
        self._reset_history()
        self._notify("loaded", rows=len(self.entries))

    def clear(self):
        self.entries[:] = []
        self.path = ""
        self.format = "srt"
        self.encoding = "utf-8-sig"
        self.newline = "\n"
        self.editable = True
        self._reset_history()
        self._notify("loaded", rows=0)

    def replace_generated_entries(self, raw_entries, label: str = "语音识别") -> int:
        """Replace the document with generated cues as a new baseline.

        Generation entries are only allowed into an empty document. History is
        cleared deliberately, matching the old editor's ASR import behavior, so
        Ctrl+Z cannot accidentally return to an uninitialized empty document.
        """
        self._require_editable()
        if self.entries:
            raise ValueError("当前字幕表已有内容，无法导入生成字幕。")
        entries = normalize_entries(raw_entries)
        if not entries:
            return 0
        self.entries[:] = entries
        self._undo_stack = []
        self._redo_stack = []
        self._refresh_dirty()
        self._notify("structure", row=0, action="generated", label=label)
        return len(entries)

    def latest_autosave(self):
        if not self.editable or self.format != "srt" or not self.path:
            return None
        data = self._autosave.latest(self.path)
        if not data or not isinstance(data.get("entries"), list):
            return None
        return data

    def restore_autosave(self, data) -> int:
        if not self.editable or self.format != "srt":
            raise ReadOnlyDocumentError("当前字幕不能恢复自动保存。")
        entries = normalize_saved_entries((data or {}).get("entries"))
        if not entries:
            raise ValueError("自动保存中没有可恢复的字幕数据。")
        self.entries[:] = entries
        self._undo_stack = []
        self._redo_stack = []
        self._refresh_dirty()
        self._notify("restored", rows=len(entries))
        return len(entries)

    def entries_for_write(self) -> list[dict]:
        return [
            {
                "start": float(entry["start"]),
                "end": float(entry["end"]),
                "text": join_entry_text(entry.get("text", ""),
                                        entry.get("translation", "")),
            }
            for entry in self.entries
        ]

    def save(self, path=None) -> str:
        """Save SRT; return the timestamp backup path (or empty string)."""
        if not self.editable:
            raise ReadOnlyDocumentError("ASS 字幕当前只读，暂不支持写回。")
        if not path and not self.path:
            raise ValueError("没有保存目标文件。")
        target = Path(path) if path else Path(self.path)
        if target.is_dir():
            raise ValueError("保存目标是一个文件夹，不是 SRT 文件。")
        if target.suffix.lower() not in ("", ".srt"):
            raise ValueError("当前只支持保存为 SRT。")
        existed = target.is_file()
        backup = None
        if existed:
            backup = self._autosave.backup(str(target))
            if backup is None:
                raise RuntimeError("保存前备份失败，已取消写入。")
        srt_io.write_srt(str(target), self.entries_for_write(),
                         self.encoding, self.newline, backup=False)
        self.path = str(target)
        self.format = "srt"
        self.editable = True
        self._saved_snapshot = deepcopy(self.entries)
        self.dirty = False
        self._autosave.clear(str(target))
        self._notify("saved", path=str(target), backup=str(backup or ""))
        return str(backup or "")

    def autosave(self):
        if not self.dirty or not self.entries or not self.editable:
            return None
        source = self.path or ""
        return self._autosave.save(
            source, self.entries, mode=self.format,
            extra={"encoding": self.encoding, "newline": self.newline},
        )

    # ---------- edit commands ----------
    def _require_editable(self):
        if not self.editable:
            raise ReadOnlyDocumentError("ASS 字幕当前只读，暂不支持编辑。")

    def _check_index(self, index: int):
        if index < 0 or index >= len(self.entries):
            raise IndexError("字幕行不存在。")

    def _push_undo(self, label: str):
        self._undo_stack.append((label, deepcopy(self.entries)))
        if len(self._undo_stack) > UNDO_LIMIT:
            del self._undo_stack[0]
        self._redo_stack.clear()

    def _refresh_dirty(self):
        self.dirty = deepcopy(self.entries) != self._saved_snapshot

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def set_text(self, index: int, field: str, value: str) -> bool:
        self._require_editable()
        self._check_index(index)
        if field not in ("text", "translation"):
            raise ValueError("未知文本字段。")
        value = str(value).strip()
        entry = self.entries[index]
        if field == "translation":
            # If the visible (space-joined) translation did not change, keep
            # existing embedded newlines instead of flattening them on save.
            if value == str(entry.get("translation", "")).replace("\n", " "):
                return False
        elif value == str(entry.get("text", "")):
            return False
        self._push_undo(f"修改#{index + 1}{'原文' if field == 'text' else '译文'}")
        entry[field] = value
        self._refresh_dirty()
        self._notify("changed", row=index, field=field)
        return True

    def apply_pair_changes(self, changes, label: str = "批量修改") -> list[int]:
        """Apply batch primary/translation replacements as one undo step."""
        self._require_editable()
        plan: list[tuple[int, str, str]] = []
        for item in changes or []:
            try:
                index, primary, secondary = item
                index = int(index)
            except (TypeError, ValueError):
                continue
            if not (0 <= index < len(self.entries)):
                continue
            primary = str(primary or "")
            secondary = str(secondary or "")
            entry = self.entries[index]
            if (primary == str(entry.get("text", ""))
                    and secondary == str(entry.get("translation", ""))):
                continue
            plan.append((index, primary, secondary))
        if not plan:
            return []
        self._push_undo(label)
        for index, primary, secondary in plan:
            entry = self.entries[index]
            entry["text"] = primary
            entry["translation"] = secondary
        self._refresh_dirty()
        self._notify("changed", row=plan[0][0], field="batch")
        return [index for index, _primary, _secondary in plan]

    def delete_entries(self, indices, label: str = "删除") -> int:
        """Delete several rows as one undo step; return the next row index."""
        self._require_editable()
        rows = []
        for value in indices or []:
            try:
                index = int(value)
            except (TypeError, ValueError):
                continue
            if 0 <= index < len(self.entries):
                rows.append(index)
        rows = sorted(set(rows))
        if not rows:
            return 0
        self._push_undo(label)
        gone = set(rows)
        self.entries[:] = [entry for index, entry in enumerate(self.entries)
                           if index not in gone]
        self._refresh_dirty()
        next_row = min(rows[0], len(self.entries) - 1)
        self._notify("structure", row=next_row, action="delete")
        return next_row

    def apply_primary_changes(self, changes, label: str = "识别结果") -> list[int]:
        """Apply batch changes to primary text only; translation is untouched."""
        self._require_editable()
        plan: list[tuple[int, str]] = []
        for item in changes or []:
            try:
                index, value = item
                index = int(index)
            except (TypeError, ValueError):
                continue
            if not (0 <= index < len(self.entries)):
                continue
            value = str(value or "").strip()
            if value == str(self.entries[index].get("text", "")):
                continue
            plan.append((index, value))
        if not plan:
            return []
        self._push_undo(label)
        for index, value in plan:
            self.entries[index]["text"] = value
        self._refresh_dirty()
        self._notify("changed", row=plan[0][0], field="text")
        return [index for index, _value in plan]

    def apply_text_changes(self, changes, label: str = "AI 文本") -> list[int]:
        """Apply a batch of (index, start, end, primary, secondary) edits.

        Rows whose timing changed since the suggestion was generated are
        skipped, matching the old editor's safety behavior. The whole batch is
        one undo step.
        """
        self._require_editable()
        accepted: list[tuple[int, str, str]] = []
        for change in changes or []:
            try:
                index, start, end, primary, secondary = change
                index = int(index)
                start = float(start)
                end = float(end)
            except (TypeError, ValueError):
                continue
            if not (0 <= index < len(self.entries)):
                continue
            entry = self.entries[index]
            try:
                if (abs(float(entry.get("start", 0.0)) - start) > 0.001
                        or abs(float(entry.get("end", 0.0)) - end) > 0.001):
                    continue
            except (TypeError, ValueError):
                continue
            accepted.append((
                index, str(primary or ""), str(secondary or ""),
            ))
        if not accepted:
            return []
        self._push_undo(label)
        for index, primary, secondary in accepted:
            entry = self.entries[index]
            entry["text"] = primary
            entry["translation"] = secondary
        self._refresh_dirty()
        first = accepted[0][0]
        self._notify("changed", row=first, field="ai")
        return [index for index, _primary, _secondary in accepted]

    def set_time(self, index: int, field: str, value: str) -> bool:
        self._require_editable()
        self._check_index(index)
        if field not in ("start", "end"):
            raise ValueError("未知时间字段。")
        try:
            parsed = srt_io.parse_time(str(value).strip())
        except ValueError:
            raise ValueError("时间格式如 00:01:02.345 或秒数 62.345")
        entry = self.entries[index]
        start, end = float(entry["start"]), float(entry["end"])
        if field == "start":
            start = parsed
        else:
            end = parsed
        if end - start < MIN_ENTRY_DURATION:
            raise ValueError(f"结束需比开始晚至少 {MIN_ENTRY_DURATION} 秒")
        if abs(start - entry["start"]) < 1e-9 and abs(end - entry["end"]) < 1e-9:
            return False
        self._push_undo(f"修改#{index + 1}时间")
        entry["start"], entry["end"] = start, end
        self._refresh_dirty()
        self._notify("changed", row=index, field=field)
        return True

    @property
    def autosave_manager(self):
        return self._autosave

    # ---------- find / replace ----------
    def find_next(self, query: str, start_row: int = 0, start_field: str = "text",
                  start_offset: int = 0, case_sensitive: bool = False):
        """Return (row, field, start, end) of the next literal match, or None."""
        query = str(query)
        if not query or not self.entries:
            return None
        fields = ("text", "translation")
        if start_field not in fields:
            start_field = "text"
        start_row = max(0, min(len(self.entries) - 1, int(start_row)))
        start_field_index = fields.index(start_field)
        start_offset = max(0, int(start_offset))
        needle = query if case_sensitive else query.lower()
        for row_index in range(start_row, len(self.entries)):
            entry = self.entries[row_index]
            for field_index, field in enumerate(fields):
                if row_index == start_row and field_index < start_field_index:
                    continue
                text = str(entry.get(field, ""))
                offset = (start_offset
                          if row_index == start_row and field_index == start_field_index
                          else 0)
                if offset > len(text):
                    continue
                haystack = text if case_sensitive else text.lower()
                position = haystack.find(needle, offset)
                if position >= 0:
                    return row_index, field, position, position + len(query)
        return None

    def replace_span(self, index: int, field: str, start: int, end: int,
                     replacement: str, expected: str | None = None) -> bool:
        self._require_editable()
        self._check_index(index)
        if field not in ("text", "translation"):
            raise ValueError("未知文本字段。")
        entry = self.entries[index]
        text = str(entry.get(field, ""))
        start, end = int(start), int(end)
        if not (0 <= start <= end <= len(text)):
            raise ValueError("匹配位置已超出字幕文本。")
        if expected is not None and text[start:end] != expected:
            raise ValueError("匹配位置已变化，请重新查找。")
        replacement = str(replacement)
        if text[start:end] == replacement:
            return False
        self._push_undo(f"替换#{index + 1}{'原文' if field == 'text' else '译文'}")
        entry[field] = text[:start] + replacement + text[end:]
        self._refresh_dirty()
        self._notify("changed", row=index, field=field)
        return True

    def replace_all_text(self, query: str, replacement: str,
                         case_sensitive: bool = False,
                         fields=("text", "translation")) -> int:
        self._require_editable()
        query = str(query)
        if not query:
            return 0
        flags = 0 if case_sensitive else re.IGNORECASE
        pattern = re.compile(re.escape(query), flags)
        replacement = str(replacement)
        updated = deepcopy(self.entries)
        count = 0
        for entry in updated:
            for field in fields:
                if field not in ("text", "translation"):
                    continue
                old = str(entry.get(field, ""))
                new, n = pattern.subn(lambda _match: replacement, old)
                if n:
                    entry[field] = new
                    count += n
        if not count:
            return 0
        self._push_undo("批量替换")
        self.entries[:] = updated
        self._refresh_dirty()
        self._notify("changed", row=None, field="all", replaced=count)
        return count

    # ---------- structure commands ----------
    def add_entry(self, start: float, end: float, text: str = "",
                  translation: str = "") -> int:
        self._require_editable()
        start, end = float(start), float(end)
        if end - start < MIN_ENTRY_DURATION:
            raise ValueError(f"字幕时长至少需要 {MIN_ENTRY_DURATION} 秒")
        index = len(self.entries)
        for i, item in enumerate(self.entries):
            if float(item["start"]) > start:
                index = i
                break
        self._push_undo("新建字幕")
        self.entries.insert(index, {
            "start": start,
            "end": end,
            "text": str(text).strip(),
            "translation": str(translation).strip(),
        })
        self._refresh_dirty()
        self._notify("structure", row=index, action="add")
        return index

    def delete_entry(self, index: int) -> int:
        self._require_editable()
        self._check_index(index)
        self._push_undo(f"删除#{index + 1}")
        del self.entries[index]
        self._refresh_dirty()
        next_index = min(index, len(self.entries) - 1)
        self._notify("structure", row=next_index, action="delete")
        return next_index

    def split_entry(self, index: int, cut: float) -> int:
        self._require_editable()
        self._check_index(index)
        entry = self.entries[index]
        cut = round(float(cut), 3)
        if cut - float(entry["start"]) < MIN_ENTRY_DURATION:
            raise ValueError(f"拆分点距开始至少需要 {MIN_ENTRY_DURATION} 秒")
        if float(entry["end"]) - cut < MIN_ENTRY_DURATION:
            raise ValueError(f"拆分点距结束至少需要 {MIN_ENTRY_DURATION} 秒")
        self._push_undo(f"拆分#{index + 1}")
        first = dict(entry)
        second = dict(entry)
        first["end"] = cut
        second["start"] = cut
        self.entries[index:index + 1] = [first, second]
        self._refresh_dirty()
        self._notify("structure", row=index, action="split")
        return index

    def merge_adjacent(self, index: int, step: int) -> int:
        self._require_editable()
        self._check_index(index)
        if step not in (-1, 1):
            raise ValueError("合并方向只能是上一行或下一行")
        j = index + step
        if j < 0 or j >= len(self.entries):
            raise ValueError("没有可合并的相邻字幕")
        lo, hi = min(index, j), max(index, j)
        a, b = self.entries[lo], self.entries[hi]
        primary = " ".join(
            part.strip() for part in (str(a.get("text", "")), str(b.get("text", "")))
            if part.strip()
        )
        secondary = " ".join(
            part.strip()
            for part in (str(a.get("translation", "")).replace("\n", " "),
                         str(b.get("translation", "")).replace("\n", " "))
            if part.strip()
        )
        self._push_undo(f"合并#{lo + 1}与#{hi + 1}")
        merged = dict(a)
        merged["start"] = min(float(a["start"]), float(b["start"]))
        merged["end"] = max(float(a["end"]), float(b["end"]))
        merged["text"] = primary
        merged["translation"] = secondary
        self.entries[lo:hi + 1] = [merged]
        self._refresh_dirty()
        self._notify("structure", row=lo, action="merge")
        return lo

    def undo(self):
        if not self._undo_stack:
            return None
        label, snapshot = self._undo_stack.pop()
        self._redo_stack.append((label, deepcopy(self.entries)))
        self.entries[:] = snapshot
        self._refresh_dirty()
        self._notify("undo", label=label)
        return label

    def redo(self):
        if not self._redo_stack:
            return None
        label, snapshot = self._redo_stack.pop()
        self._undo_stack.append((label, deepcopy(self.entries)))
        self.entries[:] = snapshot
        self._refresh_dirty()
        self._notify("redo", label=label)
        return label
