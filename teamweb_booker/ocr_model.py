"""Download and cache the pinned ddddocr model without importing its runtime."""
from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)
DEFAULT_MODEL_PATH = Path(__file__).resolve().parent.parent / ".models" / "ddddocr-common.onnx"
MODEL_URL = (
    "https://raw.githubusercontent.com/sml2h3/ddddocr/"
    "c40f56f95412e10bcb9bd0bd24411e92f896d238/ddddocr/common.onnx"
)
MODEL_SHA256 = "33b5cd351ee94e73a6bf8fa18c415ed8b819b3ffd342e267c30d8ad8334e34e8"
MODEL_SIZE = 54_088_400
CHUNK_SIZE = 1024 * 1024


def _verified(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size != MODEL_SIZE:
        return False
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest() == MODEL_SHA256


def ensure_model(path: Path | None = None) -> Path:
    """Verify cached data, or atomically download it; failed downloads never replace it."""
    path = DEFAULT_MODEL_PATH if path is None else Path(path)
    temporary: Path | None = None
    try:
        if _verified(path):
            return path
        logger.info("Downloading OCR model (about 52 MiB) to %s", path)
        path.parent.mkdir(parents=True, exist_ok=True)
        request = Request(MODEL_URL, headers={"User-Agent": "teamweb-booker"})
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as target:
            temporary = Path(target.name)
            size = 0
            with urlopen(request, timeout=30) as source:
                while chunk := source.read(CHUNK_SIZE):
                    size += len(chunk)
                    if size > MODEL_SIZE:
                        raise RuntimeError("OCR model download size/checksum mismatch; run python main.py setup again")
                    target.write(chunk)
        if not _verified(temporary):
            raise RuntimeError("OCR model download checksum mismatch; run python main.py setup again")
        os.replace(temporary, path)
        return path
    except (OSError, URLError) as exc:
        raise RuntimeError(f"Cannot prepare OCR model: {exc}. Run python main.py setup again.") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
