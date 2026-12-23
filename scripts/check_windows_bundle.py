"""Test the extracted Windows archive without a Python command on PATH."""
from __future__ import annotations

import os
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    """Verify portable configuration and OCR without accessing the booking service."""
    archive = ROOT / "dist" / "teamweb-booker-windows-x64.zip"
    with tempfile.TemporaryDirectory() as temporary:
        base = Path(temporary)
        destination = base / "免安裝 version"
        with zipfile.ZipFile(archive) as source:
            source.extractall(destination)
        bundle = destination / "teamweb-booker"
        executable = bundle / "teamweb-booker.exe"
        env = dict(os.environ)
        # Exclude Python installations from the executable search path.
        env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        for variable in ("PYTHONHOME", "PYTHONPATH"):
            env.pop(variable, None)
        for arguments in (["--help"], ["setup"], ["doctor"]):
            subprocess.run([str(executable), *arguments], cwd=base, env=env, check=True, timeout=120)
        config = bundle / "config.toml"
        assert config.is_file(), "Configuration must remain beside the executable"
        config.write_text("# preserved user settings\n", encoding="utf-8")
        subprocess.run([str(executable), "setup"], cwd=base, env=env, check=True, timeout=120)
        assert config.read_text(encoding="utf-8") == "# preserved user settings\n"
        assert not (base / "config.toml").exists()


if __name__ == "__main__":
    main()
