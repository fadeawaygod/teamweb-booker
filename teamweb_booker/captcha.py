"""Captcha solving via ddddocr."""
from __future__ import annotations

import re
from typing import Any, Protocol

_NON_ALNUM = re.compile(r"[^0-9A-Za-z]")


class OcrEngine(Protocol):
    def classification(self, image: bytes) -> str: ...


class OcrCaptchaSolver:
    def __init__(self, engine: OcrEngine | None = None) -> None:
        self._engine = engine or _create_ddddocr()

    def solve(self, image: bytes) -> str:
        return _NON_ALNUM.sub("", self._engine.classification(image))


def _create_ddddocr() -> Any:
    import ddddocr  # imported lazily: heavy dependency (onnxruntime)

    try:
        return ddddocr.DdddOcr(show_ad=False)
    except TypeError:  # older versions without the show_ad flag
        return ddddocr.DdddOcr()
