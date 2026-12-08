"""Interactive prompts used when main.py is started without arguments."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable, Protocol, Sequence, TypeVar

from .client import Availability
from .config import AccountConfig, Config, RuntimeSettings, TargetConfig
from .models import format_hhmm
from .opening import is_open_for_booking
from .planner import start_times_in_window
from .scheduler import next_run_at

DEFAULT_LOCATION_ID = "TMHK"  # 新科國民運動中心
DEFAULT_CATEGORY_ID = "Badminton"
DEFAULT_TIME_WINDOW = "20-22"
DEFAULT_SLOT_COUNT = 2
DEFAULT_COURT_COUNT = 1
DAYS_AFTER_RUN = 3  # a run at 06:00 opens the day three days later
DEFAULT_ALLOW_SPLIT_COURTS = True
# Preferred query order per (location, category); others fall back to the reversed site list.
DEFAULT_COURT_ORDERS: dict[tuple[str, str], tuple[str, ...]] = {
    ("TMHK", "Badminton"): ("HKBadmintonC", "HKBadmintonD", "HKBadmintonB", "HKBadmintonA"),
}

_WINDOW_PATTERN = re.compile(r"^\s*(\d{1,2})(?::00)?\s*-\s*(\d{1,2})(?::00)?\s*$")

T = TypeVar("T")


class Catalog(Protocol):
    def list_locations(self) -> list[tuple[str, str]]: ...
    def list_categories(self, location_id: str) -> list[tuple[str, str]]: ...
    def list_courts(self, location_id: str, category_id: str) -> list[tuple[str, str]]: ...
    def get_availability(self, location_id: str, court_id: str, day: date) -> Availability: ...


@dataclass
class Console:
    input: Callable[[str], str]
    secret: Callable[[str], str]
    output: Callable[[str], None]


@dataclass(frozen=True)
class InteractiveResult:
    config: Config
    run_immediately: bool


def parse_time_window(text: str) -> tuple[int, int]:
    """Parse 'HH-HH' or 'HH:00-HH:00' (whole hours) into minutes since midnight."""
    match = _WINDOW_PATTERN.match(text)
    if not match:
        raise ValueError("格式應為 HH-HH，例如 20-22")
    start, end = int(match.group(1)), int(match.group(2))
    if not (0 <= start < end <= 24):
        raise ValueError("結束時間必須晚於開始時間（0~24）")
    return start * 60, end * 60


def collect_booking_request(
    catalog: Catalog, settings: RuntimeSettings, now: datetime, console: Console
) -> InteractiveResult | None:
    """Ask the user for the booking target. Returns None if the user cancels at confirmation."""
    prompts = _Prompts(console)

    locations = catalog.list_locations()
    if not locations:
        raise RuntimeError("無法取得場館清單")
    location_id, location_name = prompts.choose("場館", locations, _default_index(locations, DEFAULT_LOCATION_ID))

    category_id, category_name, courts = _choose_category_with_courts(catalog, prompts, location_id)

    default_date = next_run_at(now, settings.schedule.run_at).date() + timedelta(days=DAYS_AFTER_RUN)
    target_date = prompts.ask("日期 (YYYY-MM-DD)", default_date.isoformat(), _date_not_before(now.date()))
    court_order = order_courts(location_id, category_id, courts)
    already_open = is_open_for_booking(catalog, location_id, court_order[0], target_date) is True
    if already_open:
        console.output(f"{target_date.isoformat()} 目前已開放預約，確認後將立即嘗試預約。")

    window = prompts.ask("時間範圍 (HH-HH)", DEFAULT_TIME_WINDOW, parse_time_window)
    window_hours = (window[1] - window[0]) // 60
    slot_count = prompts.ask(
        f"時段數 (1~{window_hours} 小時)", str(min(DEFAULT_SLOT_COUNT, window_hours)), _int_in_range(1, window_hours)
    )
    court_count = prompts.ask(
        f"場地數 (1~{len(courts)} 面)", str(min(DEFAULT_COURT_COUNT, len(courts))), _int_in_range(1, len(courts))
    )
    run_immediately = already_open or prompts.choose(
        "執行時機",
        [(False, f"等到 {settings.schedule.run_at.strftime('%H:%M')} 開放時執行"), (True, "立即執行")],
        0,
    )[0]

    account = settings.account or _ask_account(prompts)

    duration = slot_count * 60
    target = TargetConfig(
        location_id=location_id,
        courts=court_order,
        start_times=tuple(start_times_in_window(window[0], window[1], duration)),
        duration_minutes=duration,
        days_ahead=DAYS_AFTER_RUN,
        date=target_date,
        allow_split_courts=DEFAULT_ALLOW_SPLIT_COURTS,
        fallback_to_any_time=False,
        court_count=court_count,
    )
    _print_summary(console, location_name, category_name, courts, target, window, run_immediately, already_open)
    if not prompts.ask("確認開始？(Y/n)", "Y", _yes_no):
        console.output("已取消。")
        return None

    config = Config(
        account=account,
        target=target,
        schedule=settings.schedule,
        retry=settings.retry,
        login=settings.login,
        request=settings.request,
    )
    return InteractiveResult(config=config, run_immediately=run_immediately)


def order_courts(location_id: str, category_id: str, courts: Sequence[tuple[str, str]]) -> tuple[str, ...]:
    """Query order: the preset order (courts present on the site only), then any other court in reverse site order."""
    site_ids = [court_id for court_id, _ in courts]
    preset = DEFAULT_COURT_ORDERS.get((location_id, category_id), ())
    ordered = [court_id for court_id in preset if court_id in site_ids]
    ordered += [court_id for court_id in reversed(site_ids) if court_id not in ordered]
    return tuple(ordered)


def _choose_category_with_courts(
    catalog: Catalog, prompts: _Prompts, location_id: str
) -> tuple[str, str, list[tuple[str, str]]]:
    categories = catalog.list_categories(location_id)
    if not categories:
        raise RuntimeError(f"{location_id} 沒有可預約的場地種類")
    while True:
        category_id, category_name = prompts.choose(
            "種類", categories, _default_index(categories, DEFAULT_CATEGORY_ID)
        )
        courts = catalog.list_courts(location_id, category_id)
        if courts:
            return category_id, category_name, courts
        prompts.console.output(f"「{category_name}」目前沒有可預約的場地，請重新選擇。")


def _ask_account(prompts: _Prompts) -> AccountConfig:
    prompts.console.output("未在 config.toml 或環境變數找到帳號，請輸入：")
    username = prompts.ask("帳號 (Email 或參賽編號)", None, _non_empty)
    while True:
        password = prompts.console.secret("密碼: ")
        if password:
            return AccountConfig(username=username, password=password)
        prompts.console.output("密碼不可空白。")


def _print_summary(
    console: Console,
    location_name: str,
    category_name: str,
    courts: Sequence[tuple[str, str]],
    target: TargetConfig,
    window: tuple[int, int],
    run_immediately: bool,
    already_open: bool,
) -> None:
    court_names = dict(courts)
    blocks = ", ".join(f"{format_hhmm(s)}-{format_hhmm(s + target.duration_minutes)}" for s in target.start_times)
    console.output("")
    console.output("===== 預約內容 =====")
    console.output(f"場館：{location_name}")
    console.output(f"種類：{category_name}")
    console.output(f"日期：{target.date.isoformat()}")
    console.output(f"時間範圍：{format_hhmm(window[0])}-{format_hhmm(window[1])}，連續 {target.duration_minutes // 60} 小時")
    console.output(f"嘗試順序：{blocks}")
    console.output(f"場地數：{target.court_count} 面")
    console.output(f"場地查詢順序：{' → '.join(court_names[c] for c in target.courts)}")
    timing = "立即執行（日期已開放預約）" if already_open else ("立即執行" if run_immediately else "等到開放時間")
    console.output(f"執行時機：{timing}")
    console.output("====================")


class _Prompts:
    def __init__(self, console: Console) -> None:
        self.console = console

    def choose(self, title: str, options: Sequence[tuple[T, str]], default_index: int) -> tuple[T, str]:
        self.console.output(f"\n{title}：")
        for number, (_, label) in enumerate(options, start=1):
            marker = " (預設)" if number - 1 == default_index else ""
            self.console.output(f"  {number}. {label}{marker}")
        index = self.ask(f"請選擇 {title}", str(default_index + 1), _int_in_range(1, len(options))) - 1
        return options[index]

    def ask(self, label: str, default: str | None, parse: Callable[[str], T]) -> T:
        suffix = f" [{default}]" if default is not None else ""
        while True:
            raw = self.console.input(f"{label}{suffix}: ").strip()
            text = raw if raw else (default or "")
            try:
                return parse(text)
            except ValueError as exc:
                self.console.output(f"輸入無效：{exc}")


def _default_index(options: Sequence[tuple[str, str]], preferred_id: str) -> int:
    for index, (option_id, _) in enumerate(options):
        if option_id.lower() == preferred_id.lower():
            return index
    return 0


def _date_not_before(earliest: date) -> Callable[[str], date]:
    def parse(text: str) -> date:
        try:
            value = date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError("日期格式應為 YYYY-MM-DD") from exc
        if value < earliest:
            raise ValueError("日期不可早於今天")
        return value

    return parse


def _int_in_range(low: int, high: int) -> Callable[[str], int]:
    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError as exc:
            raise ValueError(f"請輸入 {low}~{high} 的整數") from exc
        if not low <= value <= high:
            raise ValueError(f"請輸入 {low}~{high} 的整數")
        return value

    return parse


def _yes_no(text: str) -> bool:
    lowered = text.lower()
    if lowered in {"y", "yes"}:
        return True
    if lowered in {"n", "no"}:
        return False
    raise ValueError("請輸入 Y 或 n")


def _non_empty(text: str) -> str:
    if not text:
        raise ValueError("不可空白")
    return text
