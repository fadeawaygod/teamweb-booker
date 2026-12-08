import tomllib

from teamweb_booker.config import AccountConfig
from teamweb_booker.credential_store import save_account

EXAMPLE = """# example header
[account]
username = ""   # Email or member number
password = ""

[target]
location_id = "TMHK"
courts = ["HKBadmintonC"]
start_times = ["20:00"]
"""


def write(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def test_given_no_config_when_saving_then_example_is_copied_with_credentials(tmp_path):
    config = tmp_path / "config.toml"
    example = write(tmp_path / "config.example.toml", EXAMPLE)

    save_account(config, example, AccountConfig("me@example.com", "pw"))

    raw = tomllib.loads(config.read_text(encoding="utf-8"))
    assert raw["account"] == {"username": "me@example.com", "password": "pw"}
    assert raw["target"]["location_id"] == "TMHK"
    assert config.read_text(encoding="utf-8").startswith("# example header")


def test_given_existing_config_when_saving_then_only_account_lines_change(tmp_path):
    original = EXAMPLE.replace('location_id = "TMHK"', 'location_id = "TMCY"  # my choice')
    config = write(tmp_path / "config.toml", original)

    save_account(config, tmp_path / "missing.example.toml", AccountConfig("u", "p"))

    text = config.read_text(encoding="utf-8")
    assert 'location_id = "TMCY"  # my choice' in text
    assert tomllib.loads(text)["account"] == {"username": "u", "password": "p"}


def test_given_config_without_account_section_when_saving_then_section_is_added(tmp_path):
    config = write(tmp_path / "config.toml", '[target]\nlocation_id = "TMHK"\n')

    save_account(config, tmp_path / "missing.example.toml", AccountConfig("u", "p"))

    raw = tomllib.loads(config.read_text(encoding="utf-8"))
    assert raw["account"] == {"username": "u", "password": "p"}
    assert raw["target"] == {"location_id": "TMHK"}


def test_given_account_section_missing_keys_when_saving_then_keys_are_inserted(tmp_path):
    config = write(tmp_path / "config.toml", '[account]\n\n[target]\nlocation_id = "TMHK"\n')

    save_account(config, tmp_path / "missing.example.toml", AccountConfig("u", "p"))

    raw = tomllib.loads(config.read_text(encoding="utf-8"))
    assert raw["account"] == {"username": "u", "password": "p"}
    assert raw["target"] == {"location_id": "TMHK"}


def test_given_special_characters_when_saving_then_values_round_trip(tmp_path):
    config = write(tmp_path / "config.toml", EXAMPLE)
    password = 'p"a\\s#s = [x]\'密碼'

    save_account(config, tmp_path / "missing.example.toml", AccountConfig("u", password))

    assert tomllib.loads(config.read_text(encoding="utf-8"))["account"]["password"] == password


def test_given_no_config_and_no_example_when_saving_then_minimal_file_created(tmp_path):
    config = tmp_path / "config.toml"

    save_account(config, tmp_path / "missing.example.toml", AccountConfig("u", "p"))

    assert tomllib.loads(config.read_text(encoding="utf-8")) == {"account": {"username": "u", "password": "p"}}
