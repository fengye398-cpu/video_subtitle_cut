# -*- coding: utf-8 -*-
"""TXT 单词本：按语言分流、逐行去重、UTF-8 BOM。"""
from __future__ import annotations

import os
import re
import threading
import unicodedata
from pathlib import Path

LANGUAGES = {
    "ja": ("日语", "单词本-ja.txt"),
    "en": ("英语", "单词本-en.txt"),
}
_DEFAULT_ROOT = Path.home() / "Documents" / "SubtitleLearn"
_LOCKS = {}
_LOCKS_GUARD = threading.Lock()


def normalize_language(value: str) -> str:
    text = str(value or "").strip().lower().replace("_", "-")
    if not text:
        return ""
    if text.startswith("ja"):
        return "ja"
    if text.startswith("en"):
        return "en"
    if text.startswith("ko"):
        return "ko"
    if text.startswith("fr"):
        return "fr"
    if text.startswith("zh"):
        return "zh"
    return text.split("-", 1)[0]


def detect_language(word: str) -> str:
    text = str(word or "")
    if re.search(r"[\u3040-\u30ff\u3400-\u9fff]", text):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", text):
        return "ko"
    if re.search(r"[A-Za-z]", text):
        return "en"
    return ""


def default_paths() -> dict:
    return {
        code: str(_DEFAULT_ROOT / filename)
        for code, (_label, filename) in LANGUAGES.items()
    }


def merge_paths(paths) -> dict:
    out = default_paths()
    if isinstance(paths, dict):
        for code, value in paths.items():
            code = normalize_language(code)
            value = str(value or "").strip()
            if code and value:
                out[code] = value
    return out


def label_for(code: str) -> str:
    return LANGUAGES.get(normalize_language(code), (str(code or "").upper(), ""))[0]


def _lock_for(path: Path):
    key = str(path).lower()
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _clean_word(word: str) -> str:
    text = str(word or "").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:200]


def _dedupe_key(word: str, language: str) -> str:
    text = unicodedata.normalize("NFC", word)
    return text if language == "ja" else text.casefold()


class WordbookStore:
    def __init__(self, paths=None):
        self.paths = merge_paths(paths)

    def set_paths(self, paths):
        self.paths = merge_paths(paths)

    def path_for(self, language: str) -> Path:
        return Path(self.paths.get(normalize_language(language), ""))

    def save(self, language: str, word: str) -> dict:
        code = normalize_language(language) or detect_language(word)
        word = _clean_word(word)
        if not word:
            return {"ok": False, "error": "empty", "message": "单词为空"}
        path_text = str(self.paths.get(code, "") or "").strip()
        if not code or not path_text:
            return {"ok": False, "error": "no_path",
                    "message": "该语言还没有设置单词本路径"}
        path = Path(path_text)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {"ok": False, "error": "mkdir", "message": str(exc)}
        lock = _lock_for(path)
        with lock:
            existing = []
            try:
                if path.is_file():
                    existing = path.read_text(encoding="utf-8-sig").splitlines()
            except OSError as exc:
                return {"ok": False, "error": "read", "message": str(exc)}
            keys = {_dedupe_key(x.strip(), code) for x in existing if x.strip()}
            if _dedupe_key(word, code) in keys:
                return {"ok": True, "status": "duplicate", "word": word,
                        "language": code, "path": str(path),
                        "count": len([x for x in existing if x.strip()])}
            new_file = not path.is_file() or path.stat().st_size == 0
            try:
                with path.open("a", encoding="utf-8-sig" if new_file else "utf-8",
                               newline="") as handle:
                    handle.write(word + "\r\n")
                    handle.flush()
                    try:
                        os.fsync(handle.fileno())
                    except OSError:
                        pass
            except OSError as exc:
                return {"ok": False, "error": "write", "message": str(exc)}
            return {"ok": True, "status": "saved", "word": word,
                    "language": code, "path": str(path),
                    "count": len([x for x in existing if x.strip()]) + 1}

    def words(self, language: str) -> list:
        code = normalize_language(language)
        path_text = str(self.paths.get(code, "") or "").strip()
        if not code or not path_text:
            return []
        path = Path(path_text)
        try:
            if not path.is_file():
                return []
            return [x.strip() for x in path.read_text(
                encoding="utf-8-sig").splitlines() if x.strip()]
        except OSError:
            return []

    def open(self, language: str) -> dict:
        code = normalize_language(language)
        path_text = str(self.paths.get(code, "") or "").strip()
        if not code or not path_text:
            return {"ok": False, "error": "no_path",
                    "message": "该语言还没有设置单词本路径"}
        path = Path(path_text)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(str(path))  # type: ignore[attr-defined]
                return {"ok": True, "path": str(path)}
        except OSError as exc:
            return {"ok": False, "error": "open", "message": str(exc)}
        return {"ok": False, "error": "open", "message": "当前系统不支持打开文件"}
