# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

root = Path(SPECPATH)
# ONNX loads reference operators dynamically during model initialization.
hidden = collect_submodules("onnx.reference")
data = collect_data_files("onnx") + [
    (str(root / "teamweb_booker/ocr_charset.json"), "teamweb_booker"),
    (str(root / "teamweb_booker/data/ocr-test.png"), "teamweb_booker/data"),
    (str(root / ".models/ddddocr-common.onnx"), ".models"),
]
a = Analysis([str(root / "main.py")], pathex=[str(root)], datas=data,
             hiddenimports=hidden, excludes=["torch", "tensorflow", "pytest"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="teamweb-booker",
          debug=False, strip=False, upx=False, console=True)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="teamweb-booker")
