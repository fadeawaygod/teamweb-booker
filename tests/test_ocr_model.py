import hashlib
from io import BytesIO
from urllib.error import URLError

import pytest

from teamweb_booker import ocr_model


@pytest.fixture
def model_download(monkeypatch):
    data = b"test model bytes"
    monkeypatch.setattr(ocr_model, "MODEL_SHA256", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(ocr_model, "MODEL_SIZE", len(data))
    calls = []

    def download(request, timeout):
        calls.append(request.full_url)
        return BytesIO(data)

    monkeypatch.setattr(ocr_model, "urlopen", download)
    return data, calls


def test_model_download_is_verified_and_reused_offline(tmp_path, model_download):
    data, calls = model_download
    path = tmp_path / "models" / "common.onnx"

    assert ocr_model.ensure_model(path) == path
    assert path.read_bytes() == data
    assert ocr_model.ensure_model(path) == path
    assert len(calls) == 1


def test_corrupted_cache_is_replaced_only_after_verified_download(tmp_path, model_download):
    data, _ = model_download
    path = tmp_path / "common.onnx"
    path.write_bytes(b"damaged")

    ocr_model.ensure_model(path)

    assert path.read_bytes() == data
    assert list(tmp_path.iterdir()) == [path]


def test_checksum_mismatch_does_not_publish_partial_model(tmp_path, model_download, monkeypatch):
    monkeypatch.setattr(ocr_model, "MODEL_SHA256", "0" * 64)
    path = tmp_path / "common.onnx"

    with pytest.raises(RuntimeError, match="checksum"):
        ocr_model.ensure_model(path)

    assert list(tmp_path.iterdir()) == []


def test_interrupted_download_keeps_existing_cache_and_cleans_temp_file(tmp_path, model_download, monkeypatch):
    path = tmp_path / "common.onnx"
    path.write_bytes(b"damaged")

    def fail(*args, **kwargs):
        raise URLError("offline")

    monkeypatch.setattr(ocr_model, "urlopen", fail)
    with pytest.raises(RuntimeError, match="setup"):
        ocr_model.ensure_model(path)
    assert path.read_bytes() == b"damaged"
    assert list(tmp_path.iterdir()) == [path]
