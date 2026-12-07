from teamweb_booker.captcha import OcrCaptchaSolver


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
