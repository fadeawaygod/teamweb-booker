from datetime import time

import pytest

from teamweb_booker.config import ConfigError, load_config, load_runtime_settings

VALID = """
[account]
username = "user@example.com"
password = "secret"

[target]
location_id = "TMHK"
courts = ["HKBadmintonA", "HKBadmintonB"]
start_times = ["19:00", "20:00"]
"""


def write(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_given_minimal_config_when_loading_then_defaults_are_applied(tmp_path):
    config = load_config(write(tmp_path, VALID), env={})

    assert config.account.username == "user@example.com"
    assert config.target.location_id == "TMHK"
    assert config.target.start_times == (19 * 60, 20 * 60)
    assert config.target.duration_minutes == 120
    assert config.target.days_ahead == 3
    assert config.target.date is None
    assert config.target.allow_split_courts is True
    assert config.target.fallback_to_any_time is False
    assert config.schedule.run_at == time(6, 0)
    assert config.schedule.login_lead_seconds == 60
    assert config.schedule.login_jitter_max_seconds == 20
    assert config.retry.max_retries == 3
    assert config.retry.interval_seconds == 1.0
    assert (config.retry.jitter_min_seconds, config.retry.jitter_max_seconds) == (0.2, 0.8)
    assert (config.request.delay_min_seconds, config.request.delay_max_seconds) == (0.1, 0.5)
    assert config.request.min_interval_seconds == 1.1
    assert config.request.rate_limit_max_retries == 3
    assert config.request.backoff_initial_seconds == 4
    assert config.request.backoff_max_seconds == 30


def test_given_env_credentials_when_loading_then_env_overrides_file(tmp_path):
    env = {"TEAMWEB_USERNAME": "env-user", "TEAMWEB_PASSWORD": "env-pass"}

    config = load_config(write(tmp_path, VALID), env=env)

    assert (config.account.username, config.account.password) == ("env-user", "env-pass")


def test_given_missing_password_when_loading_then_error(tmp_path):
    text = VALID.replace('password = "secret"', "")

    with pytest.raises(ConfigError, match="password"):
        load_config(write(tmp_path, text), env={})


def test_given_invalid_start_time_when_loading_then_error(tmp_path):
    text = VALID.replace('"19:00", "20:00"', '"25:00"')

    with pytest.raises(ConfigError, match="start_times"):
        load_config(write(tmp_path, text), env={})


def test_given_empty_courts_when_loading_then_error(tmp_path):
    text = VALID.replace('["HKBadmintonA", "HKBadmintonB"]', "[]")

    with pytest.raises(ConfigError, match="courts"):
        load_config(write(tmp_path, text), env={})


def test_given_jitter_min_greater_than_max_when_loading_then_error(tmp_path):
    text = VALID + "\n[retry]\njitter_min_seconds = 0.9\njitter_max_seconds = 0.1\n"

    with pytest.raises(ConfigError, match="jitter"):
        load_config(write(tmp_path, text), env={})


def test_given_explicit_date_when_loading_then_date_is_parsed(tmp_path):
    text = VALID.replace('location_id = "TMHK"', 'location_id = "TMHK"\ndate = "2026-12-10"')

    config = load_config(write(tmp_path, text), env={})

    assert config.target.date.isoformat() == "2026-12-10"


def test_given_missing_file_when_loading_then_error(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml", env={})


def test_given_malformed_toml_when_loading_then_error(tmp_path):
    with pytest.raises(ConfigError, match="TOML"):
        load_config(write(tmp_path, "[account\n"), env={})


def test_given_request_delay_min_greater_than_max_when_loading_then_error(tmp_path):
    text = VALID + "\n[request]\ndelay_min_seconds = 0.6\ndelay_max_seconds = 0.5\n"

    with pytest.raises(ConfigError, match="delay"):
        load_config(write(tmp_path, text), env={})


def test_given_court_count_when_loading_then_it_is_parsed(tmp_path):
    text = VALID.replace('location_id = "TMHK"', 'location_id = "TMHK"\ncourt_count = 2')

    assert load_config(write(tmp_path, text), env={}).target.court_count == 2


def test_given_zero_court_count_when_loading_then_error(tmp_path):
    text = VALID.replace('location_id = "TMHK"', 'location_id = "TMHK"\ncourt_count = 0')

    with pytest.raises(ConfigError, match="court_count"):
        load_config(write(tmp_path, text), env={})


def test_given_missing_file_when_loading_runtime_settings_then_defaults_without_account(tmp_path):
    settings = load_runtime_settings(tmp_path / "nope.toml", env={})

    assert settings.account is None
    assert settings.schedule.run_at == time(6, 0)
    assert settings.retry.max_retries == 3


def test_given_file_without_target_when_loading_runtime_settings_then_account_is_read(tmp_path):
    text = '[account]\nusername = "u"\npassword = "p"\n'

    settings = load_runtime_settings(write(tmp_path, text), env={})

    assert (settings.account.username, settings.account.password) == ("u", "p")


def test_given_env_credentials_when_loading_runtime_settings_then_account_from_env(tmp_path):
    settings = load_runtime_settings(tmp_path / "nope.toml", env={"TEAMWEB_USERNAME": "e", "TEAMWEB_PASSWORD": "x"})

    assert settings.account.username == "e"


@pytest.mark.parametrize("setting", [
    "min_interval_seconds = -1",
    "min_interval_seconds = nan",
    "min_interval_seconds = inf",
    "delay_min_seconds = nan",
    "delay_max_seconds = inf",
    "rate_limit_max_retries = -1",
    "rate_limit_max_retries = 1.5",
    "rate_limit_max_retries = true",
    "backoff_initial_seconds = 0",
    "backoff_initial_seconds = inf",
    "backoff_max_seconds = 0",
    "backoff_initial_seconds = 10\nbackoff_max_seconds = 5",
])
def test_invalid_request_policy_is_rejected(tmp_path, setting):
    with pytest.raises(ConfigError, match="request"):
        load_config(write(tmp_path, VALID + "\n[request]\n" + setting), env={})


def test_request_policy_is_loaded_by_both_config_loaders(tmp_path):
    path = write(tmp_path, VALID + """
[request]
min_interval_seconds = 2.0
rate_limit_max_retries = 0
backoff_initial_seconds = 5
backoff_max_seconds = 12
""")
    for config in (load_config(path, env={}), load_runtime_settings(path, env={})):
        assert config.request.min_interval_seconds == 2
        assert config.request.rate_limit_max_retries == 0
        assert config.request.backoff_initial_seconds == 5
        assert config.request.backoff_max_seconds == 12


def test_login_timing_settings_are_loaded_by_both_config_loaders(tmp_path):
    path = write(tmp_path, VALID + "\n[schedule]\nlogin_lead_seconds = 90\nlogin_jitter_max_seconds = 5\n")
    for config in (load_config(path, env={}), load_runtime_settings(path, env={})):
        assert config.schedule.login_lead_seconds == 90
        assert config.schedule.login_jitter_max_seconds == 5


@pytest.mark.parametrize("value", ["-1", "nan", "inf", "true"])
def test_invalid_login_jitter_is_rejected(tmp_path, value):
    path = write(tmp_path, VALID + f"\n[schedule]\nlogin_jitter_max_seconds = {value}\n")
    with pytest.raises(ConfigError, match="schedule.login_jitter_max_seconds"):
        load_config(path, env={})


def test_given_account_in_file_when_loading_runtime_settings_then_source_is_config(tmp_path):
    settings = load_runtime_settings(write(tmp_path, '[account]\nusername = "u"\npassword = "p"\n'), env={})

    assert settings.account_source == "config"


def test_given_account_in_env_when_loading_runtime_settings_then_source_is_env(tmp_path):
    env = {"TEAMWEB_USERNAME": "e", "TEAMWEB_PASSWORD": "x"}

    assert load_runtime_settings(tmp_path / "nope.toml", env=env).account_source == "env"


def test_given_no_account_when_loading_runtime_settings_then_source_is_none(tmp_path):
    assert load_runtime_settings(tmp_path / "nope.toml", env={}).account_source is None
