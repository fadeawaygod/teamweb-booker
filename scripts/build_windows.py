"""Build a portable Windows archive with its OCR model and configuration example."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> None:
    """Build the Windows bundle without copying local credentials or logs."""
    if sys.platform != "win32":
        raise SystemExit("Build the Windows EXE on Windows.")
    from teamweb_booker.ocr_model import ensure_model

    ensure_model()
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm", "teamweb-booker.spec"],
        cwd=ROOT, check=True,
    )
    bundle = ROOT / "dist" / "teamweb-booker"
    for filename in ("config.example.toml", "README.md"):
        shutil.copyfile(ROOT / filename, bundle / filename)
    shutil.copytree(ROOT / "third_party", bundle / "third_party", dirs_exist_ok=True)
    shutil.make_archive(str(ROOT / "dist" / "teamweb-booker-windows-x64"), "zip", bundle.parent, bundle.name)


if __name__ == "__main__":
    main()
