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
    prompted_account: bool = False  # True when credentials were typed in and should be saved after login


def parse_time_window(text: str) -> tuple[int, int]:
    """Parse 'HH-HH' or 'HH:00-HH:00' (whole hours) into minutes since midnight."""
    match = _WINDOW_PATTERN.match(text)
    if not match:
        raise ValueError("格式應為 HH-HH，例如 20-22")
    start, end = int(match.group(1)), int(match.group(2))
    if not (0 <= start < end <= 24):
        raise ValueError("結束時間必須晚於開始時間（0~24）")
    return start * 60, end * 60


@dataclass(frozen=True)
class _Selection:
    """A fully specified booking target plus the display data needed for the summary."""

    location_name: str
    category_name: str
    courts: Sequence[tuple[str, str]]
    target: TargetConfig
    window: tuple[int, int]
    run_immediately: bool
    already_open: bool


class _CachedCatalog:
    """Memoise catalog lists so the default and manual flows share one fetch each."""

    def __init__(self, catalog: Catalog) -> None:
        self._catalog = catalog
        self._cache: dict[tuple, list[tuple[str, str]]] = {}

    def list_locations(self) -> list[tuple[str, str]]:
        return self._cached(("locations",), self._catalog.list_locations)

    def list_categories(self, location_id: str) -> list[tuple[str, str]]:
        return self._cached(("categories", location_id), lambda: self._catalog.list_categories(location_id))

    def list_courts(self, location_id: str, category_id: str) -> list[tuple[str, str]]:
        key = ("courts", location_id, category_id)
        return self._cached(key, lambda: self._catalog.list_courts(location_id, category_id))

    def get_availability(self, location_id: str, court_id: str, day: date) -> Availability:
        return self._catalog.get_availability(location_id, court_id, day)

    def _cached(self, key: tuple, load: Callable[[], list[tuple[str, str]]]) -> list[tuple[str, str]]:
        if key not in self._cache:
            self._cache[key] = load()
        return self._cache[key]


def collect_booking_request(
    catalog: Catalog, settings: RuntimeSettings, now: datetime, console: Console
) -> InteractiveResult | None:
    """Offer the default booking first; on refusal ask every field. None if the user cancels."""
    prompts = _Prompts(console)
    catalog = _CachedCatalog(catalog)

    selection = _default_selection(catalog, settings, now)
    if selection is not None:
        _print_summary(console, selection, title="預設預約內容", account_label=_account_label(settings))
        if prompts.ask("依此資訊進行預約？(Y/n)", "Y", _yes_no):
            return _finish(selection, settings, prompts)
        console.output("\n請重新輸入預約資訊（直接按 Enter 沿用預設值）。")
    else:
        console.output("無法載入預設的場館 / 種類，請手動選擇。")

    selection = _ask_selection(catalog, settings, now, prompts)
    _print_summary(console, selection, title="預約內容", account_label=_account_label(settings))
    if not prompts.ask("確認開始？(Y/n)", "Y", _yes_no):
        console.output("已取消。")
        return None
    return _finish(selection, settings, prompts)


def _default_selection(catalog: Catalog, settings: RuntimeSettings, now: datetime) -> _Selection | None:
    location = _find_option(catalog.list_locations(), DEFAULT_LOCATION_ID)
    if location is None:
        return None
    category = _find_option(catalog.list_categories(location[0]), DEFAULT_CATEGORY_ID)
    if category is None:
        return None
    courts = catalog.list_courts(location[0], category[0])
    if not courts:
        return None
    target_date = _default_date(settings, now)
    window = parse_time_window(DEFAULT_TIME_WINDOW)
    already_open = _is_open(catalog, location[0], category[0], courts, target_date)
    return _build_selection(
        location,
        category,
        courts,
        target_date,
        window,
        slot_count=min(DEFAULT_SLOT_COUNT, (window[1] - window[0]) // 60),
        court_count=min(DEFAULT_COURT_COUNT, len(courts)),
        run_immediately=already_open,
        already_open=already_open,
    )


def _ask_selection(catalog: Catalog, settings: RuntimeSettings, now: datetime, prompts: _Prompts) -> _Selection:
    console = prompts.console
    locations = catalog.list_locations()
    if not locations:
        raise RuntimeError("無法取得場館清單")
    location = prompts.choose("場館", locations, _default_index(locations, DEFAULT_LOCATION_ID))
    category_id, category_name, courts = _choose_category_with_courts(catalog, prompts, location[0])

    target_date = prompts.ask(
        "日期 (YYYY-MM-DD)", _default_date(settings, now).isoformat(), _date_not_before(now.date())
    )
    already_open = _is_open(catalog, location[0], category_id, courts, target_date)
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
    return _build_selection(
        location,
        (category_id, category_name),
        courts,
        target_date,
        window,
        slot_count,
        court_count,
        run_immediately,
        already_open,
    )


def _build_selection(
    location: tuple[str, str],
    category: tuple[str, str],
    courts: Sequence[tuple[str, str]],
    target_date: date,
    window: tuple[int, int],
    slot_count: int,
    court_count: int,
    run_immediately: bool,
    already_open: bool,
) -> _Selection:
    duration = slot_count * 60
    target = TargetConfig(
        location_id=location[0],
        courts=order_courts(location[0], category[0], courts),
        start_times=tuple(start_times_in_window(window[0], window[1], duration)),
        duration_minutes=duration,
        days_ahead=DAYS_AFTER_RUN,
        date=target_date,
        allow_split_courts=DEFAULT_ALLOW_SPLIT_COURTS,
        fallback_to_any_time=False,
        court_count=court_count,
    )
    return _Selection(location[1], category[1], courts, target, window, run_immediately, already_open)


def _finish(selection: _Selection, settings: RuntimeSettings, prompts: _Prompts) -> InteractiveResult:
    prompted = settings.account is None
    account = settings.account or _ask_account(prompts)
    config = Config(
        account=account,
        target=selection.target,
        schedule=settings.schedule,
        retry=settings.retry,
        login=settings.login,
        request=settings.request,
    )
    return InteractiveResult(config=config, run_immediately=selection.run_immediately, prompted_account=prompted)


def _account_label(settings: RuntimeSettings) -> str | None:
    if settings.account is None:
        return None
    source = "環境變數" if settings.account_source == "env" else "已記憶"
    return f"{settings.account.username}（{source}）"


def _default_date(settings: RuntimeSettings, now: datetime) -> date:
    return next_run_at(now, settings.schedule.run_at).date() + timedelta(days=DAYS_AFTER_RUN)


def _is_open(
    catalog: Catalog, location_id: str, category_id: str, courts: Sequence[tuple[str, str]], day: date
) -> bool:
    first_court = order_courts(location_id, category_id, courts)[0]
    return is_open_for_booking(catalog, location_id, first_court, day) is True


def _find_option(options: Sequence[tuple[str, str]], preferred_id: str) -> tuple[str, str] | None:
    return next((option for option in options if option[0].lower() == preferred_id.lower()), None)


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
    prompts.console.output("未在 config.toml 或環境變數找到帳號，請輸入（登入成功後會記憶至 config.toml）：")
    username = prompts.ask("帳號 (Email 或參賽編號)", None, _non_empty)
    while True:
        password = prompts.console.secret("密碼: ")
        if password:
            return AccountConfig(username=username, password=password)
        prompts.console.output("密碼不可空白。")


def _print_summary(console: Console, selection: _Selection, title: str, account_label: str | None) -> None:
    target, window = selection.target, selection.window
    court_names = dict(selection.courts)
    blocks = ", ".join(f"{format_hhmm(s)}-{format_hhmm(s + target.duration_minutes)}" for s in target.start_times)
    console.output("")
    console.output(f"===== {title} =====")
    console.output(f"場館：{selection.location_name}")
    console.output(f"種類：{selection.category_name}")
    console.output(f"日期：{target.date.isoformat()}")
    console.output(f"時間範圍：{format_hhmm(window[0])}-{format_hhmm(window[1])}，連續 {target.duration_minutes // 60} 小時")
    console.output(f"嘗試順序：{blocks}")
    console.output(f"場地數：{target.court_count} 面")
    console.output(f"場地查詢順序：{' → '.join(court_names[c] for c in target.courts)}")
    if selection.already_open:
        timing = "立即執行（日期已開放預約）"
    else:
        timing = "立即執行" if selection.run_immediately else "等到開放時間"
    console.output(f"執行時機：{timing}")
    if account_label:
        console.output(f"帳號：{account_label}")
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
