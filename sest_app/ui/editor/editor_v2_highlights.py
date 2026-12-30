# -*- coding: utf-8 -*-
"""UI-independent word-highlighting hook for the experimental editor.

No highlighter is implemented yet. A future Tk or Qt view can register a
provider on the document and render the returned character spans over the
subtitle text. Keeping this outside Tk makes it portable to a future Qt UI.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class WordSpan:
    start: int
    end: int
    word: str
    kind: str = "word"
    # Optional payload for a future known-word / lookup / accent layer.
    payload: object = None


class WordHighlightProvider(Protocol):
    def spans(self, text: str, language: str = "") -> list[WordSpan]:
        ...
