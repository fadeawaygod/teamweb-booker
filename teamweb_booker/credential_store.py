"""Persist verified credentials into config.toml (plain text, see README)."""
from __future__ import annotations

import json
import re
import shutil
import tomllib
from pathlib import Path

from .config import AccountConfig

_SECTION_HEADER = re.compile(r"^\s*\[\[?[^\]]+\]\]?\s*(#.*)?$")
_ACCOUNT_HEADER = re.compile(r"^\s*\[account\]\s*(#.*)?$")


def save_account(config_path: Path, example_path: Path, account: AccountConfig) -> None:
    """Write account.username/password into config_path, keeping every other line untouched.

    A missing config file is created from example_path (or from scratch if that is missing too).
    """
    config_path = Path(config_path)
    if not config_path.exists():
        if Path(example_path).is_file():
            shutil.copyfile(example_path, config_path)
        else:
            config_path.write_text("", encoding="utf-8")

    original = config_path.read_text(encoding="utf-8")
    updated = _with_account(original, account)
    parsed = tomllib.loads(updated)  # never write a file we cannot read back
    if parsed.get("account", {}).get("username") != account.username:
        raise ValueError("Failed to update account section")
    config_path.write_text(updated, encoding="utf-8")


def _with_account(text: str, account: AccountConfig) -> str:
    lines = text.splitlines()
    values = {"username": _toml_string(account.username), "password": _toml_string(account.password)}

    header = next((i for i, line in enumerate(lines) if _ACCOUNT_HEADER.match(line)), None)
    if header is None:
        block = ["[account]", *(f"{key} = {value}" for key, value in values.items()), ""]
        return "\n".join(block + lines) + "\n"

    end = next((i for i in range(header + 1, len(lines)) if _SECTION_HEADER.match(lines[i])), len(lines))
    missing = dict(values)
    for i in range(header + 1, end):
        key = _key_of(lines[i])
        if key in missing:
            lines[i] = f"{key} = {missing.pop(key)}"
    lines[header + 1 : header + 1] = [f"{key} = {value}" for key, value in missing.items()]
    return "\n".join(lines) + "\n"


def _key_of(line: str) -> str | None:
    match = re.match(r"^\s*([A-Za-z0-9_-]+)\s*=", line)
    return match.group(1) if match else None


def _toml_string(value: str) -> str:
    # A JSON string literal is a valid TOML basic string (same escape rules for these cases).
    return json.dumps(value, ensure_ascii=False)
