"""HTTP client for teamweb.sporetrofit.com."""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

import requests

from .models import Slot, parse_time_range

DEFAULT_BASE_URL = "https://teamweb.sporetrofit.com"
DEFAULT_TIMEOUT_SECONDS = 10.0
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

API_PATH = "/api/getRequestData.php"
RESERVE_PAGE_PATH = "/Location/LocationSubList/LocationSub/Reserve/"
CONFIRM_PATH = RESERVE_PAGE_PATH + "confirm.php"
COURT_LIST_PATH = "/Location/LocationSubList/ajax/createTable/"
UNAUTHORIZED_MESSAGE = "Unauthorized"

_CSRF_PATTERN = re.compile(r"csrfToken\s*:\s*[\"']([0-9a-fA-F]+)[\"']")
_FORM_START_PATTERN = re.compile(r"name=[\"']formStartTime[\"']\s+value=[\"'](\d+)[\"']")
_LSID_PATTERN = re.compile(r"name='LSID' value='([^']+)'")
_LSID_NAME_PATTERN = re.compile(r"name='LSIDName' value='([^']*)'")
_LOCATION_FORM_PATTERN = re.compile(r"<form[^>]*action='Location/'[^>]*>(.*?)</form>", re.DOTALL)
_COURT_CATEGORY_FORM_PATTERN = re.compile(r"<form[^>]*action='LocationSubList/'[^>]*>(.*?)</form>", re.DOTALL)
_LID_PATTERN = re.compile(r"name='LID' value='([^']+)'")
_LID_NAME_PATTERN = re.compile(r"name='LIDName' value='([^']*)'")
_CATEGORY_ARRAY_PATTERN = re.compile(r"name='CategoryArrayStr' value='([^']*)'")


class ApiError(RuntimeError):
    """Raised when the server returns an unexpected or error response."""


class SessionExpiredError(ApiError):
    """Raised when the server reports the session is not logged in."""


@dataclass(frozen=True)
class LoginResult:
    success: bool
    message: str


@dataclass(frozen=True)
class Availability:
    reserving_end: date | None
    slots: list[Slot]
    reserving_start: date | None = None


@dataclass(frozen=True)
class ReserveForm:
    csrf_token: str
    form_start_time: str


@dataclass(frozen=True)
class CheckResult:
    allowed: bool
    message: str


@dataclass(frozen=True)
class ReserveResult:
    success: bool
    luid: str
    message: str


class TeamwebClient:
    def __init__(
        self,
        session: requests.Session | None = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._session = session or requests.Session()
        self._session.headers["User-Agent"] = USER_AGENT
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    # ---- authentication -------------------------------------------------

    def fetch_captcha(self) -> bytes:
        """Open the login page (to obtain a session) and download a captcha image."""
        self._get("/login/")
        response = self._get("/login/ajax/captcha.php")
        return response.content

    def login(self, username: str, password: str, captcha_code: str) -> LoginResult:
        response = self._post(
            "/login/ajax/login.php",
            data={
                "email_account": username,
                "password": password,
                "verification_code": captcha_code,
                "type": "password",
            },
            referer=f"{self._base_url}/login/",
        )
        payload = _json(response)
        return LoginResult(success=bool(payload.get("success")), message=str(payload.get("msg", "")))

    # ---- queries --------------------------------------------------------

    def list_locations(self) -> list[tuple[str, str]]:
        """Return (LID, name) of every location listed on the home page."""
        page = self._get("/").text
        locations: dict[str, str] = {}
        for form in _LOCATION_FORM_PATTERN.findall(page):
            lid, name = _LID_PATTERN.search(form), _LID_NAME_PATTERN.search(form)
            if lid and lid.group(1) not in locations:
                locations[lid.group(1)] = html.unescape(name.group(1)) if name else lid.group(1)
        return list(locations.items())

    def list_categories(self, location_id: str) -> list[tuple[str, str]]:
        """Return (category ID, name) of court-booking categories of a location, in display order."""
        page = self._post("/Location/", data={"LID": location_id}).text
        items: dict[str, tuple[int, str]] = {}
        for form in _COURT_CATEGORY_FORM_PATTERN.findall(page):
            array = _CATEGORY_ARRAY_PATTERN.search(form)
            if not array:
                continue
            try:
                entries = json.loads(html.unescape(array.group(1)))
            except ValueError:
                continue
            for entry in entries:
                item_id = entry.get("ItemID")
                if item_id and item_id not in items:
                    items[item_id] = (_int_or_default(entry.get("ListOrder")), entry.get("Name") or item_id)
        ordered = sorted(items.items(), key=lambda pair: pair[1][0])
        return [(item_id, name) for item_id, (_, name) in ordered]

    def list_courts(self, location_id: str, category_id: str) -> list[tuple[str, str]]:
        response = self._post(
            COURT_LIST_PATH,
            data={
                "LID": location_id,
                "CategoryID": category_id,
                "redirectFromIndex": "false",
                "redirectFromSearch": "false",
                "redirectFromFilter": "false",
            },
        )
        ids = _LSID_PATTERN.findall(response.text)
        names = [html.unescape(n) for n in _LSID_NAME_PATTERN.findall(response.text)]
        return list(zip(ids, names))

    def get_availability(self, location_id: str, court_id: str, day: date) -> Availability:
        result = self._call_api(
            {
                "serviceName": "getResLocationAvailableData",
                "LID": location_id,
                "LSID": court_id,
                "QueryDate": day.isoformat(),
            },
            referer=self._url(RESERVE_PAGE_PATH),
        )
        slots = [
            Slot(court_id, *parse_time_range(row["Time"]), str(row.get("Price", "")))
            for row in _data_rows(result.get("AvailableData"))
            if row.get("allowBooking") == "Y" and row.get("Time")
        ]
        return Availability(
            reserving_end=_optional_date(result.get("ReservingEnd")),
            slots=slots,
            reserving_start=_optional_date(result.get("ReservingStart")),
        )

    # ---- booking --------------------------------------------------------

    def fetch_reserve_form(self, location_id: str, slot: Slot, day: date) -> ReserveForm:
        """Load the confirm page to obtain the anti-bot tokens required by reserveLocation."""
        response = self._post(
            CONFIRM_PATH,
            data={
                "LID": location_id,
                "LSID": slot.court_id,
                "date": day.isoformat(),
                "timeSlot": slot.label,
                "price": slot.price,
                "payImmediatelyAfterBooking": "N",
                "redirectFromIndex": "false",
                "redirectFromSearch": "false",
                "redirectFromFilter": "false",
            },
            referer=self._url(RESERVE_PAGE_PATH),
        )
        csrf = _CSRF_PATTERN.search(response.text)
        form_start = _FORM_START_PATTERN.search(response.text)
        if not csrf or not form_start:
            raise ApiError("csrfToken/formStartTime not found on confirm page (not logged in?)")
        return ReserveForm(csrf_token=csrf.group(1), form_start_time=form_start.group(1))

    def check_allow_booking(self, location_id: str, slot: Slot, day: date) -> CheckResult:
        result = self._call_api(
            {
                "serviceName": "checkAllowBooking",
                **_slot_fields(location_id, slot, day),
            },
            referer=self._url(CONFIRM_PATH),
        )
        allowed = result.get("Result") == "Y"
        return CheckResult(allowed=allowed, message=str(result.get("Message", "")))

    def reserve(self, location_id: str, slot: Slot, day: date, form: ReserveForm) -> ReserveResult:
        payload = self._post_api(
            {
                "serviceName": "reserveLocation",
                **_slot_fields(location_id, slot, day),
                "members": "",
                "LUID": "",
                "formStartTime": form.form_start_time,
                "website": "",  # honeypot field: must stay empty
                "csrfToken": form.csrf_token,
            },
            referer=self._url(CONFIRM_PATH),
        )
        dialog = payload.get("Dialog") or {}
        if dialog.get("Title") or dialog.get("Message"):
            message = " ".join(filter(None, [dialog.get("Title"), dialog.get("Message")]))
            return ReserveResult(success=False, luid="", message=message)
        result = payload.get("ResultData") or {}
        if payload.get("Status") != "1":
            message = _result_message(result)
            if message == UNAUTHORIZED_MESSAGE:
                raise SessionExpiredError(message)
            return ReserveResult(success=False, luid="", message=message)
        return ReserveResult(success=True, luid=str(result.get("LUID", "")), message="")

    # ---- transport helpers ---------------------------------------------

    def _call_api(self, data: dict[str, str], referer: str) -> dict[str, Any]:
        payload = self._post_api(data, referer)
        result = payload.get("ResultData") or {}
        if payload.get("Status") != "1":
            message = _result_message(result)
            if message == UNAUTHORIZED_MESSAGE:
                raise SessionExpiredError(message)
            raise ApiError(f"{data.get('serviceName')}: {message or 'unknown error'}")
        return result

    def _post_api(self, data: dict[str, str], referer: str) -> dict[str, Any]:
        return _json(self._post(API_PATH, data=data, referer=referer))

    def _get(self, path: str) -> requests.Response:
        response = self._session.get(self._url(path), timeout=self._timeout)
        response.raise_for_status()
        return response

    def _post(self, path: str, data: dict[str, str], referer: str | None = None) -> requests.Response:
        headers = {"Origin": self._base_url, "Referer": referer or self._url("/")}
        response = self._session.post(self._url(path), data=data, headers=headers, timeout=self._timeout)
        response.raise_for_status()
        return response

    def _url(self, path: str) -> str:
        return f"{self._base_url}{path}"


def _slot_fields(location_id: str, slot: Slot, day: date) -> dict[str, str]:
    return {
        "LID": location_id,
        "LSID": slot.court_id,
        "useDate": day.isoformat(),
        "startTime": slot.start_text,
        "endTime": slot.end_text,
    }


def _json(response: requests.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise ApiError(f"Non-JSON response from {response.url}: {response.text[:200]!r}") from exc
    if not isinstance(payload, dict):
        raise ApiError(f"Unexpected JSON from {response.url}: {payload!r}")
    return payload


def _result_message(result: dict[str, Any]) -> str:
    return str(result.get("ResultMsg") or result.get("ErrorMsg") or result.get("Message") or "")


def _data_rows(data: Any) -> list[dict[str, Any]]:
    """Mirror the site's generateDataArray(): normalise DataTable/DataRow shapes into a list."""
    if not data:
        return []
    if isinstance(data, list):
        return data
    rows = (data.get("DataTable") or {}).get("DataRow")
    if rows is None:
        return []
    return rows if isinstance(rows, list) else [rows]


def _int_or_default(value: Any, default: int = 9999) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _optional_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None
