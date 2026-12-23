from pathlib import Path

from teamweb_booker import paths


def test_portable_config_uses_executable_directory_instead_of_current_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(paths.sys, "frozen", True, raising=False)
    monkeypatch.setattr(paths.sys, "executable", str(tmp_path / "portable" / "teamweb-booker.exe"))
    monkeypatch.chdir(tmp_path)
    assert paths.application_root() == tmp_path / "portable"


def test_source_config_uses_project_directory():
    assert paths.application_root() == Path(paths.__file__).resolve().parent.parent
