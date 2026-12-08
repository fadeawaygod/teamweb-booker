import json
from io import BytesIO

import numpy as np
import pytest
from PIL import Image

from teamweb_booker.captcha import OnnxOcrEngine, OcrCaptchaSolver
from teamweb_booker.ocr_model import DEFAULT_MODEL_PATH


class StubOcr:
    def __init__(self, result: str) -> None:
        self.result = result

    def classification(self, image: bytes) -> str:
        return self.result


def test_given_ocr_output_with_noise_when_solving_then_only_ascii_alphanumerics_kept():
    solver = OcrCaptchaSolver(engine=StubOcr(" 了6]5t "))

    assert solver.solve(b"png") == "65t"


def test_given_clean_ocr_output_when_solving_then_returned_as_is():
    assert OcrCaptchaSolver(engine=StubOcr("Jc3r")).solve(b"png") == "Jc3r"


def test_onnx_engine_preserves_case_and_ctc_repeated_characters_and_normalizes_pixels():
    class Evaluator:
        input_names = ["input1"]

        def run(self, outputs, inputs):
            pixels = inputs["input1"]
            assert pixels.shape == (1, 1, 64, 208)
            assert pixels.dtype == np.float32
            assert np.all(pixels == 1.0)
            # Read sparse character indices from the pinned model's alphabet.
            from teamweb_booker.captcha import CHARSET_PATH

            indices = {v: int(k) for k, v in json.loads(CHARSET_PATH.read_text()).items()}
            sequence = [indices["A"], indices["A"], 0, indices["A"], indices["b"], indices["2"], 0]
            scores = np.zeros((len(sequence), 1, 8210), dtype=np.float32)
            for row, index in enumerate(sequence):
                scores[row, 0, index] = 1
            return [scores]

    image = BytesIO()
    Image.new("RGB", (130, 40), "white").save(image, format="PNG")

    assert OcrCaptchaSolver(engine=OnnxOcrEngine(evaluator=Evaluator())).solve(image.getvalue()) == "AAb2"


@pytest.mark.skipif(not DEFAULT_MODEL_PATH.is_file(), reason="run python main.py setup to download the OCR model")
def test_real_model_recognizes_fixture_without_onnxruntime():
    from pathlib import Path

    fixture = Path(__file__).parent / "fixtures" / "captcha.png"
    assert OcrCaptchaSolver().solve(fixture.read_bytes()) == "Ab12"
