"""Load and validate the TOML configuration file."""
from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass
from datetime import date, time
from pathlib import Path
from typing import Any, Mapping

from .models import parse_hhmm

ENV_USERNAME = "TEAMWEB_USERNAME"
ENV_PASSWORD = "TEAMWEB_PASSWORD"


class ConfigError(ValueError):
    """Raised when the configuration is missing or invalid."""


@dataclass(frozen=True)
class AccountConfig:
    username: str
    password: str


@dataclass(frozen=True)
class TargetConfig:
    location_id: str
    courts: tuple[str, ...]
    start_times: tuple[int, ...]
    duration_minutes: int
    days_ahead: int
    date: date | None
    allow_split_courts: bool
    fallback_to_any_time: bool
    court_count: int = 1


@dataclass(frozen=True)
class ScheduleConfig:
    run_at: time
    login_lead_seconds: float
    prefetch_lead_seconds: float
    login_jitter_max_seconds: float = 20.0


@dataclass(frozen=True)
class RetryConfig:
    max_retries: int
    interval_seconds: float
    jitter_min_seconds: float
    jitter_max_seconds: float


@dataclass(frozen=True)
class LoginConfig:
    max_attempts: int
    retry_delay_seconds: float


@dataclass(frozen=True)
class RequestConfig:
    """Shared HTTP pacing and explicit rate-limit retry policy."""

    delay_min_seconds: float = 0.1
    delay_max_seconds: float = 0.5
    min_interval_seconds: float = 1.1
    rate_limit_max_retries: int = 3
    backoff_initial_seconds: float = 4.0
    backoff_max_seconds: float = 30.0


@dataclass(frozen=True)
class Config:
    account: AccountConfig
    target: TargetConfig
    schedule: ScheduleConfig
    retry: RetryConfig
    login: LoginConfig
    request: RequestConfig


@dataclass(frozen=True)
class RuntimeSettings:
    """Everything except the booking target; account is None when not configured."""

    account: AccountConfig | None
    schedule: ScheduleConfig
    retry: RetryConfig
    login: LoginConfig
    request: RequestConfig
    account_source: str | None = None  # "env", "config" or None when no account is configured


def load_config(path: Path | str, env: Mapping[str, str]) -> Config:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    raw = _read_toml(path)
    return Config(
        account=_parse_account(raw.get("account", {}), env),
        target=_parse_target(raw.get("target", {})),
        schedule=_parse_schedule(raw.get("schedule", {})),
        retry=_parse_retry(raw.get("retry", {})),
        login=_parse_login(raw.get("login", {})),
        request=_parse_request(raw.get("request", {})),
    )


def load_runtime_settings(path: Path | str, env: Mapping[str, str]) -> RuntimeSettings:
    """Tolerant loader for interactive mode: a missing file or account is not an error."""
    path = Path(path)
    raw = _read_toml(path) if path.is_file() else {}
    try:
        account: AccountConfig | None = _parse_account(raw.get("account", {}), env)
    except ConfigError:
        account = None
    return RuntimeSettings(
        account=account,
        account_source=_account_source(account, env),
        schedule=_parse_schedule(raw.get("schedule", {})),
        retry=_parse_retry(raw.get("retry", {})),
        login=_parse_login(raw.get("login", {})),
        request=_parse_request(raw.get("request", {})),
    )


def _account_source(account: AccountConfig | None, env: Mapping[str, str]) -> str | None:
    if account is None:
        return None
    return "env" if env.get(ENV_USERNAME) else "config"


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in {path}: {exc}") from exc


def _parse_account(section: Mapping[str, Any], env: Mapping[str, str]) -> AccountConfig:
    username = env.get(ENV_USERNAME) or section.get("username", "")
    password = env.get(ENV_PASSWORD) or section.get("password", "")
    if not isinstance(username, str) or not username.strip():
        raise ConfigError(f"account.username is required (or set {ENV_USERNAME})")
    if not isinstance(password, str) or not password:
        raise ConfigError(f"account.password is required (or set {ENV_PASSWORD})")
    return AccountConfig(username=username.strip(), password=password)


def _parse_target(section: Mapping[str, Any]) -> TargetConfig:
    location_id = _require_str(section, "location_id", "target")
    courts = section.get("courts")
    if not isinstance(courts, list) or not courts or not all(isinstance(c, str) and c for c in courts):
        raise ConfigError("target.courts must be a non-empty list of court IDs")

    raw_times = section.get("start_times")
    if not isinstance(raw_times, list) or not raw_times:
        raise ConfigError("target.start_times must be a non-empty list of 'HH:MM'")
    try:
        start_times = tuple(parse_hhmm(str(t)) for t in raw_times)
    except ValueError as exc:
        raise ConfigError(f"target.start_times: {exc}") from exc

    duration_hours = _positive_int(section, "duration_hours", 2, "target")
    days_ahead = _non_negative_int(section, "days_ahead", 3, "target")

    raw_date = section.get("date")
    target_date: date | None = None
    if raw_date not in (None, ""):
        try:
            target_date = raw_date if isinstance(raw_date, date) else date.fromisoformat(str(raw_date))
        except ValueError as exc:
            raise ConfigError(f"target.date must be YYYY-MM-DD: {raw_date!r}") from exc

    return TargetConfig(
        location_id=location_id,
        courts=tuple(courts),
        start_times=start_times,
        duration_minutes=duration_hours * 60,
        days_ahead=days_ahead,
        date=target_date,
        allow_split_courts=_bool(section, "allow_split_courts", True, "target"),
        fallback_to_any_time=_bool(section, "fallback_to_any_time", False, "target"),
        court_count=_positive_int(section, "court_count", 1, "target"),
    )


def _parse_schedule(section: Mapping[str, Any]) -> ScheduleConfig:
    raw_run_at = str(section.get("run_at", "06:00"))
    try:
        minutes = parse_hhmm(raw_run_at)
    except ValueError as exc:
        raise ConfigError(f"schedule.run_at: {exc}") from exc
    return ScheduleConfig(
        run_at=time(minutes // 60, minutes % 60),
        login_lead_seconds=_non_negative_float(section, "login_lead_seconds", 60.0, "schedule"),
        prefetch_lead_seconds=_non_negative_float(section, "prefetch_lead_seconds", 20.0, "schedule"),
        login_jitter_max_seconds=_non_negative_float(section, "login_jitter_max_seconds", 20.0, "schedule"),
    )


def _parse_retry(section: Mapping[str, Any]) -> RetryConfig:
    jitter_min = _non_negative_float(section, "jitter_min_seconds", 0.2, "retry")
    jitter_max = _non_negative_float(section, "jitter_max_seconds", 0.8, "retry")
    if jitter_min > jitter_max:
        raise ConfigError("retry.jitter_min_seconds must be <= retry.jitter_max_seconds")
    return RetryConfig(
        max_retries=_non_negative_int(section, "max_retries", 3, "retry"),
        interval_seconds=_non_negative_float(section, "interval_seconds", 1.0, "retry"),
        jitter_min_seconds=jitter_min,
        jitter_max_seconds=jitter_max,
    )


def _parse_login(section: Mapping[str, Any]) -> LoginConfig:
    return LoginConfig(
        max_attempts=_positive_int(section, "max_attempts", 6, "login"),
        retry_delay_seconds=_non_negative_float(section, "retry_delay_seconds", 8.0, "login"),
    )


def _parse_request(section: Mapping[str, Any]) -> RequestConfig:
    delay_min = _non_negative_float(section, "delay_min_seconds", 0.1, "request")
    delay_max = _non_negative_float(section, "delay_max_seconds", 0.5, "request")
    if delay_min > delay_max:
        raise ConfigError("request.delay_min_seconds must be <= request.delay_max_seconds")
    initial = _non_negative_float(section, "backoff_initial_seconds", 4.0, "request")
    maximum = _non_negative_float(section, "backoff_max_seconds", 30.0, "request")
    if not 0 < initial <= maximum:
        raise ConfigError("request.backoff_initial_seconds must be > 0 and <= request.backoff_max_seconds")
    return RequestConfig(
        delay_min_seconds=delay_min,
        delay_max_seconds=delay_max,
        min_interval_seconds=_non_negative_float(section, "min_interval_seconds", 1.1, "request"),
        rate_limit_max_retries=_non_negative_int(section, "rate_limit_max_retries", 3, "request"),
        backoff_initial_seconds=initial,
        backoff_max_seconds=maximum,
    )


def _require_str(section: Mapping[str, Any], key: str, prefix: str) -> str:
    value = section.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{prefix}.{key} is required")
    return value.strip()


def _bool(section: Mapping[str, Any], key: str, default: bool, prefix: str) -> bool:
    value = section.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{prefix}.{key} must be true or false")
    return value


def _number(section: Mapping[str, Any], key: str, default: float, prefix: str) -> float:
    value = section.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{prefix}.{key} must be a number")
    return value


def _non_negative_float(section: Mapping[str, Any], key: str, default: float, prefix: str) -> float:
    value = float(_number(section, key, default, prefix))
    if not math.isfinite(value) or value < 0:
        raise ConfigError(f"{prefix}.{key} must be finite and >= 0")
    return value


def _non_negative_int(section: Mapping[str, Any], key: str, default: int, prefix: str) -> int:
    value = _number(section, key, default, prefix)
    if not isinstance(value, int) or value < 0:
        raise ConfigError(f"{prefix}.{key} must be an integer >= 0")
    return value


def _positive_int(section: Mapping[str, Any], key: str, default: int, prefix: str) -> int:
    value = _non_negative_int(section, key, default, prefix)
    if value == 0:
        raise ConfigError(f"{prefix}.{key} must be >= 1")
    return value
