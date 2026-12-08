from datetime import date, datetime

import pytest

from teamweb_booker.client import ApiError, Availability
from teamweb_booker.config import (
    AccountConfig,
    LoginConfig,
    RequestConfig,
    RetryConfig,
    RuntimeSettings,
    ScheduleConfig,
)
from teamweb_booker.interactive import Console, collect_booking_request, parse_time_window
from teamweb_booker.models import parse_hhmm
from teamweb_booker.scheduler import TAIPEI

LOCATIONS = [("YHSC", "永華國民運動中心"), ("TMHK", "新科國民運動中心"), ("TMCY", "嘉義國民運動中心")]
CATEGORIES = {"TMHK": [("Badminton", "羽球"), ("Basketball", "籃球")], "YHSC": [("Badminton", "羽球")]}
COURTS = {
    ("TMHK", "Badminton"): [("HKBadmintonA", "A"), ("HKBadmintonB", "B"), ("HKBadmintonC", "C"), ("HKBadmintonD", "D")],
    ("TMHK", "Basketball"): [("HKBasketballA", "籃A"), ("HKBasketballB", "籃B")],
    ("YHSC", "Badminton"): [("YHBadmintonA", "A")],
}
NOW = datetime(2026, 12, 7, 10, 0, tzinfo=TAIPEI)


class FakeCatalog:
    def __init__(self, locations=LOCATIONS, reserving=(date(2026, 12, 7), date(2026, 12, 10)), fail=False):
        self.locations = locations
        self.reserving = reserving
        self.fail = fail
        self.availability_queries = []

    def get_availability(self, location_id, court_id, day):
        self.availability_queries.append((location_id, court_id, day))
        if self.fail:
            raise ApiError("boom")
        return Availability(reserving_end=self.reserving[1], slots=[], reserving_start=self.reserving[0])

    def list_locations(self):
        return self.locations

    def list_categories(self, location_id):
        return CATEGORIES.get(location_id, [])

    def list_courts(self, location_id, category_id):
        return COURTS.get((location_id, category_id), [])


class ScriptedConsole(Console):
    def __init__(self, answers, secrets=()):
        self.answers = list(answers)
        self.secrets = list(secrets)
        self.prompts: list[str] = []
        self.extra_prompts = 0
        self.lines: list[str] = []
        super().__init__(input=self._input, secret=self._secret, output=self.lines.append)

    MAX_EXTRA_PROMPTS = 50  # guard against endless re-prompting once scripted answers run out

    def _input(self, prompt):
        self.prompts.append(prompt)
        if self.answers:
            return self.answers.pop(0)
        self.extra_prompts += 1
        if self.extra_prompts > self.MAX_EXTRA_PROMPTS:
            raise AssertionError(f"Too many prompts after scripted answers ran out; last: {prompt!r}")
        return ""

    def _secret(self, prompt):
        self.prompts.append(prompt)
        return self.secrets.pop(0)


def settings(account=AccountConfig("user", "pw"), source="config") -> RuntimeSettings:
    return RuntimeSettings(
        account=account,
        account_source=source if account else None,
        schedule=ScheduleConfig(run_at=datetime(2026, 1, 1, 6, 0).time(), login_lead_seconds=60, prefetch_lead_seconds=20),
        retry=RetryConfig(max_retries=3, interval_seconds=1.0, jitter_min_seconds=0.2, jitter_max_seconds=0.8),
        login=LoginConfig(max_attempts=6, retry_delay_seconds=8),
        request=RequestConfig(delay_min_seconds=0.1, delay_max_seconds=0.5),
    )


def test_given_all_defaults_accepted_when_collecting_then_default_booking_request_is_built():
    console = ScriptedConsole([])

    result = collect_booking_request(FakeCatalog(), settings(), NOW, console)

    assert len(console.prompts) == 1
    assert "依此資訊進行預約" in console.prompts[0]
    assert any("新科國民運動中心" in line for line in console.lines)

    target = result.config.target
    assert target.location_id == "TMHK"
    assert target.courts == ("HKBadmintonC", "HKBadmintonD", "HKBadmintonB", "HKBadmintonA")
    assert target.start_times == (parse_hhmm("20:00"),)
    assert target.duration_minutes == 120
    assert target.court_count == 1
    assert target.date == date(2026, 12, 11)  # next 06:00 run is 12-08, +3 days
    assert result.run_immediately is False
    assert result.config.account == AccountConfig("user", "pw")


def test_given_started_after_midnight_before_opening_when_collecting_then_default_date_is_today_plus_three():
    now = datetime(2026, 12, 8, 1, 0, tzinfo=TAIPEI)

    result = collect_booking_request(FakeCatalog(), settings(), now, ScriptedConsole([]))

    assert result.config.target.date == date(2026, 12, 11)


def test_given_custom_answers_when_collecting_then_they_are_applied():
    answers = ["n", "2", "2", "2026-12-20", "18-22", "2", "2", "2", "y"]
    # decline defaults, location #2 = TMHK, category #2 = Basketball, date, window, slots, courts, run now, confirm

    result = collect_booking_request(FakeCatalog(), settings(), NOW, ScriptedConsole(answers))

    target = result.config.target
    assert target.location_id == "TMHK"
    assert target.courts == ("HKBasketballB", "HKBasketballA")
    assert target.date == date(2026, 12, 20)
    assert target.start_times == (parse_hhmm("18:00"), parse_hhmm("19:00"), parse_hhmm("20:00"))
    assert target.duration_minutes == 120
    assert target.court_count == 2
    assert result.run_immediately is True


def test_given_invalid_answers_when_collecting_then_user_is_asked_again():
    answers = ["n", "99", "", "x", "", "abc", "", "22-20", "", "9", "", "0", "", "5", "", "maybe", ""]
    console = ScriptedConsole(answers)

    result = collect_booking_request(FakeCatalog(), settings(), NOW, console)

    assert result is not None
    assert result.config.target.location_id == "TMHK"
    assert len(console.prompts) == len(answers)


def test_given_slot_count_too_large_for_window_when_collecting_then_default_shrinks_to_fit():
    answers = ["n", "", "", "", "20-21", "", "", "", ""]

    result = collect_booking_request(FakeCatalog(), settings(), NOW, ScriptedConsole(answers))

    assert result.config.target.duration_minutes == 60
    assert result.config.target.start_times == (parse_hhmm("20:00"),)


def test_given_no_account_configured_when_collecting_then_credentials_are_prompted():
    console = ScriptedConsole(["", "me@example.com"], secrets=["s3cret"])

    result = collect_booking_request(FakeCatalog(), settings(account=None), NOW, console)

    assert result.config.account == AccountConfig("me@example.com", "s3cret")


def test_given_user_declines_defaults_and_final_confirmation_when_collecting_then_none():
    answers = ["n", "", "", "", "", "", "", "", "n"]

    assert collect_booking_request(FakeCatalog(), settings(), NOW, ScriptedConsole(answers)) is None


def test_given_default_location_missing_when_collecting_then_first_location_is_default():
    catalog = FakeCatalog(locations=[("YHSC", "永華國民運動中心")])

    result = collect_booking_request(catalog, settings(), NOW, ScriptedConsole([]))

    assert result.config.target.location_id == "YHSC"


def test_given_no_locations_when_collecting_then_error():
    with pytest.raises(RuntimeError):
        collect_booking_request(FakeCatalog(locations=[]), settings(), NOW, ScriptedConsole([]))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("20-22", (20 * 60, 22 * 60)),
        ("20:00-22:00", (20 * 60, 22 * 60)),
        (" 8 - 10 ", (8 * 60, 10 * 60)),
    ],
)
def test_when_parsing_time_window_then_minutes_returned(text, expected):
    assert parse_time_window(text) == expected


@pytest.mark.parametrize("text", ["22-20", "20", "a-b", "20-20", "20:30-22"])
def test_given_invalid_time_window_when_parsing_then_error(text):
    with pytest.raises(ValueError):
        parse_time_window(text)


def test_given_date_already_open_when_collecting_then_runs_immediately_without_asking_timing():
    answers = ["n", "", "", "2026-12-09", "", "", "", "y"]
    console = ScriptedConsole(answers)
    catalog = FakeCatalog()

    result = collect_booking_request(catalog, settings(), NOW, console)

    assert result.run_immediately is True
    assert result.config.target.date == date(2026, 12, 9)
    assert not any("執行時機" in prompt for prompt in console.prompts)
    assert catalog.availability_queries[-1] == ("TMHK", "HKBadmintonC", date(2026, 12, 9))
    assert any("已開放預約" in line for line in console.lines)


def test_given_last_open_day_when_collecting_then_runs_immediately():
    result = collect_booking_request(FakeCatalog(), settings(), NOW, ScriptedConsole(["n", "", "", "2026-12-10"]))

    assert result.run_immediately is True


def test_given_date_not_open_yet_when_collecting_then_timing_is_asked():
    console = ScriptedConsole(["n"])

    result = collect_booking_request(FakeCatalog(), settings(), NOW, console)

    assert result.run_immediately is False
    assert any("執行時機" in prompt for prompt in console.prompts)


def test_given_open_window_query_fails_when_collecting_then_timing_is_asked():
    console = ScriptedConsole(["n", "", "", "2026-12-09"])

    result = collect_booking_request(FakeCatalog(fail=True), settings(), NOW, console)

    assert result.run_immediately is False
    assert any("執行時機" in prompt for prompt in console.prompts)


def test_given_past_date_when_collecting_then_asked_again():
    console = ScriptedConsole(["n", "", "", "2026-12-06", "2026-12-09"])

    result = collect_booking_request(FakeCatalog(), settings(), NOW, console)

    assert result.config.target.date == date(2026, 12, 9)
    assert any("早於今天" in line for line in console.lines)


def test_given_preset_court_order_when_site_lists_extra_court_then_extra_court_is_queried_last():
    from teamweb_booker.interactive import order_courts

    courts = [("HKBadmintonA", "A"), ("HKBadmintonB", "B"), ("HKBadmintonC", "C"), ("HKBadmintonD", "D"), ("HKBadmintonE", "E")]

    assert order_courts("TMHK", "Badminton", courts) == (
        "HKBadmintonC",
        "HKBadmintonD",
        "HKBadmintonB",
        "HKBadmintonA",
        "HKBadmintonE",
    )


def test_given_no_preset_court_order_when_ordering_then_site_list_is_reversed():
    from teamweb_booker.interactive import order_courts

    assert order_courts("YHSC", "Badminton", [("YHBadmintonA", "A"), ("YHBadmintonB", "B")]) == (
        "YHBadmintonB",
        "YHBadmintonA",
    )


def test_given_defaults_declined_when_collecting_then_manual_prompts_follow_and_answers_apply():
    console = ScriptedConsole(["n", "", "2", "", "", "", "", "", ""])

    result = collect_booking_request(FakeCatalog(), settings(), NOW, console)

    assert any("場館" in prompt for prompt in console.prompts)
    assert result.config.target.courts == ("HKBasketballB", "HKBasketballA")


def test_given_default_date_already_open_when_showing_defaults_then_runs_immediately():
    catalog = FakeCatalog(reserving=(date(2026, 12, 7), date(2026, 12, 11)))
    console = ScriptedConsole([])

    result = collect_booking_request(catalog, settings(), NOW, console)

    assert result.run_immediately is True
    assert any("立即執行（日期已開放預約）" in line for line in console.lines)


def test_given_default_category_missing_when_collecting_then_manual_prompts_start_directly():
    catalog = FakeCatalog(locations=[("TMCY", "嘉義國民運動中心")])

    with pytest.raises(RuntimeError):
        collect_booking_request(catalog, settings(), NOW, ScriptedConsole([]))


def test_given_defaults_unavailable_when_collecting_then_no_default_confirmation_is_asked():
    catalog = FakeCatalog(locations=[("YHSC", "永華國民運動中心")])
    console = ScriptedConsole([])

    collect_booking_request(catalog, settings(), NOW, console)

    assert not any("依此資訊進行預約" in prompt for prompt in console.prompts)


def test_when_collecting_then_catalog_lists_are_fetched_once():
    catalog = CountingCatalog()

    collect_booking_request(catalog, settings(), NOW, ScriptedConsole(["n", "", "", "", "", "", "", "", ""]))

    assert catalog.calls == {"locations": 1, "categories": 1, "courts": 1}


class CountingCatalog(FakeCatalog):
    def __init__(self):
        super().__init__()
        self.calls = {"locations": 0, "categories": 0, "courts": 0}

    def list_locations(self):
        self.calls["locations"] += 1
        return super().list_locations()

    def list_categories(self, location_id):
        self.calls["categories"] += 1
        return super().list_categories(location_id)

    def list_courts(self, location_id, category_id):
        self.calls["courts"] += 1
        return super().list_courts(location_id, category_id)


def test_given_remembered_account_when_showing_summary_then_account_marked_remembered():
    console = ScriptedConsole([])

    result = collect_booking_request(FakeCatalog(), settings(), NOW, console)

    assert any("帳號：user（已記憶）" in line for line in console.lines)
    assert result.prompted_account is False


def test_given_env_account_when_showing_summary_then_account_marked_env():
    console = ScriptedConsole([])

    collect_booking_request(FakeCatalog(), settings(source="env"), NOW, console)

    assert any("帳號：user（環境變數）" in line for line in console.lines)


def test_given_prompted_account_when_collecting_then_result_marks_it_for_saving():
    console = ScriptedConsole(["", "me@example.com"], secrets=["s3cret"])

    result = collect_booking_request(FakeCatalog(), settings(account=None), NOW, console)

    assert result.prompted_account is True
    assert any("登入成功後" in line for line in console.lines)
