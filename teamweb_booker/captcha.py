"""Captcha solving with the ddddocr model and ONNX's NumPy reference evaluator."""
from __future__ import annotations

import json
import re
from io import BytesIO
from pathlib import Path
from typing import Any, Protocol

_NON_ALNUM = re.compile(r"[^0-9A-Za-z]")
CHARSET_PATH = Path(__file__).with_name("ocr_charset.json")


class OcrEngine(Protocol):
    def classification(self, image: bytes) -> str: ...


class OcrCaptchaSolver:
    def __init__(self, engine: OcrEngine | None = None) -> None:
        self._engine = engine if engine is not None else OnnxOcrEngine()

    def solve(self, image: bytes) -> str:
        return _NON_ALNUM.sub("", self._engine.classification(image))


class OnnxOcrEngine:
    """Run the unquantized model without the unavailable cp315 onnxruntime wheel."""

    def __init__(self, evaluator: Any | None = None) -> None:
        # Heavy dependencies stay lazy so setup works in a fresh interpreter.
        if evaluator is None:
            from onnx.reference import ReferenceEvaluator

            from .ocr_model import ensure_model

            evaluator = ReferenceEvaluator(str(ensure_model()))
        self._evaluator = evaluator
        self._charset = json.loads(CHARSET_PATH.read_text(encoding="utf-8"))

    def classification(self, image: bytes) -> str:
        import numpy as np
        from PIL import Image

        with Image.open(BytesIO(image)) as source:
            width = max(1, int(source.width * 64 / source.height))
            resized = source.resize((width, 64), Image.Resampling.LANCZOS).convert("L")
            pixels = np.asarray(resized, dtype=np.float32) / np.float32(255)
        outputs = self._evaluator.run(None, {self._evaluator.input_names[0]: pixels[None, None, :, :]})
        tokens = np.argmax(outputs[0][:, 0, :], axis=-1)
        # CTC: collapse adjacent repeats before discarding blank/non-ASCII tokens.
        previous = None
        text = []
        for token in tokens:
            index = int(token)
            if index != previous and index != 0:
                text.append(self._charset.get(str(index), ""))
            previous = index
        return "".join(text)
