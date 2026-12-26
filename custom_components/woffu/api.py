"""API class for connecting to Woffu API."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
import logging
import math
from time import time
from typing import Any

import aiohttp

from .const import DEFAULT_SCAN_INTERVAL_SECONDS

_LOGGER = logging.getLogger(__name__)

BASE_URL = "https://gtd.woffu.com"
REQUEST_TIMEOUT = 30
TOKEN_MAX_AGE = 3000
AUTH_STATUS_CODES = (400, 401, 403)
# Woffu may not return a sign immediately after creating it.
SIGN_SETTLE_GRACE = 90
BASE_HEADERS = {
    "User-Agent": "HomeAssistant-Woffu",
    "Accept": "application/json, text/plain, */*",
}


@dataclass(frozen=True)
class WorkdaySnapshot:
    """Derived workday values from one Woffu signs response."""

    worked_minutes: int | float
    clocked_in: bool
    work_intervals: list[dict[str, str | None]]
    break_minutes: int | float
    sign_count: int


@dataclass(frozen=True)
class ExpectedWorkday:
    """Expected hours and day classification from a Woffu diary."""

    scheduled_minutes: int | float
    expected_minutes: int | float
    is_holiday: bool
    is_weekend: bool
    is_event: bool
    name: str | None


class API:
    """Class API for connecting to Woffu API."""

    async def async_clock_in_out(self, clock_in: bool | None = None) -> bool:
        """Clock in or out, or toggle the current state when no value is given."""
        async with self._clock_lock:
            token = await self.async_get_access_token()
            user_id = await self.async_get_user_id(token)
            # Woffu derives the direction from the existing signs, so never sign on stale data.
            _, current_state = await self._load_signs(
                token, user_id, refresh_cache=True
            )
            if clock_in is not None and clock_in == current_state:
                self._clear_pending_state()
                self._last_clocked_in_state = current_state
                _LOGGER.debug("Skipping sign: Woffu already reports state %s", current_state)
                return True

            now = datetime.now(timezone.utc).astimezone()
            offset_minutes = int(now.utcoffset().total_seconds() / 60)
            timestamp = now.replace(microsecond=0).isoformat()
            payload = {
                "StartDate": timestamp,
                "EndDate": timestamp,
                "TimezoneOffset": -offset_minutes,
                "UserId": user_id,
            }
            await self._request(
                "post",
                f"{BASE_URL}/api/svc/signs/signs",
                headers=self.get_auth_headers(token),
                json=payload,
                parse_json=False,
            )

            new_state = clock_in if clock_in is not None else not current_state
            self._pending_state = new_state
            self._pending_state_time = time()
            self._last_clocked_in_state = new_state
            self._last_signs_time = None
            return True

    def __init__(
        self, user: str, pwd: str, session: aiohttp.ClientSession
    ) -> None:
        """Initialise."""
        self.user = user
        self.pwd = pwd
        self._session = session
        self.connected: bool = False
        self._last_clocked_in_state = None
        self._last_minutes = None
        self._last_signs = None
        self._last_signs_time = None  # timestamp of last cache
        self._last_token = None
        self._last_token_time = None
        self._last_user_id = None
        self._pending_state = None
        self._pending_state_time = None
        self._clock_lock = asyncio.Lock()

    async def _request(
        self, method: str, url: str, *, parse_json: bool = True, **kwargs
    ) -> Any:
        """Perform an HTTP request and translate failures into API errors."""
        try:
            async with self._session.request(
                method, url, timeout=REQUEST_TIMEOUT, **kwargs
            ) as response:
                response_text = await response.text()
                status = response.status
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise APIConnectionError(f"Error connecting to Woffu: {err}") from err

        if status in AUTH_STATUS_CODES:
            raise APIAuthError(f"HTTP {status}: {response_text}")
        if not 200 <= status < 300:
            raise APIConnectionError(f"HTTP {status}: {response_text}")
        if not parse_json or not response_text:
            return None
        try:
            return json.loads(response_text)
        except ValueError as err:
            raise APIConnectionError(f"Invalid JSON from Woffu: {err}") from err

    async def async_connect(self) -> bool:
        """Connect to API and verify real credentials."""
        await self.async_get_access_token()
        self.connected = True
        return True

    def disconnect(self) -> bool:
        """Disconnect from API."""
        self.connected = False
        return True

    async def async_get_access_token(self) -> str:
        """Cache token for session."""
        if (
            self._last_token
            and self._last_token_time
            and time() - self._last_token_time < TOKEN_MAX_AGE
        ):
            return self._last_token

        payload = await self._request(
            "post",
            f"{BASE_URL}/token",
            headers=BASE_HEADERS,
            data={
                "grant_type": "password",
                "username": self.user,
                "password": self.pwd,
            },
        )
        if not isinstance(payload, dict):
            raise APIConnectionError("Woffu login response was not an object")
        access_token = payload.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise APIAuthError(
                payload.get("error_description", "Login response contained no token")
            )
        self._last_token = access_token
        self._last_token_time = time()
        return access_token

    def get_auth_headers(self, token):
        """Return the headers used for authenticated requests."""
        return {**BASE_HEADERS, "Authorization": f"Bearer {token}"}

    async def async_get_user_id(self, token: str) -> int:
        """Return the Woffu user id, caching it for the session."""
        if self._last_user_id is not None:
            return self._last_user_id
        user_info = await self._request(
            "get", f"{BASE_URL}/api/users/", headers=self.get_auth_headers(token)
        )
        if not isinstance(user_info, dict):
            raise APIConnectionError("Woffu user response was not an object")
        try:
            user_id = user_info["UserId"]
        except (KeyError, TypeError) as err:
            raise APIConnectionError("Woffu did not return a user id") from err
        if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
            raise APIConnectionError("Woffu returned an invalid user id")
        self._last_user_id = user_id
        return user_id

    async def async_get_signs(
        self, token: str, user_id: int, date: datetime, refresh_cache: bool
    ) -> list[dict[str, Any]] | dict[str, Any]:
        """Return today's signs, using the cache when it is still fresh."""
        if self._should_use_cache(refresh_cache):
            return self._last_signs
        signs = await self._fetch_signs_for_date(token, user_id, date)
        self._update_signs_cache(signs)
        return signs

    async def async_get_worked_minutes_for_date(self, work_date: date) -> int | float:
        """Return completed worked minutes for a historical date."""
        minutes = await self.async_get_worked_minutes_for_range(work_date, work_date)
        return minutes[work_date]

    async def async_get_worked_minutes_for_range(
        self, start_date: date, end_date: date
    ) -> dict[date, int | float]:
        """Return Woffu's calculated worked minutes for every date in a range."""
        diaries = await self._fetch_diaries_for_range(start_date, end_date)

        minutes_by_date = {
            start_date + timedelta(days=offset): 0
            for offset in range((end_date - start_date).days + 1)
        }
        for diary in diaries:
            diary_date = self._parse_diary_date(diary)
            if diary_date not in minutes_by_date:
                raise APIConnectionError(
                    f"Woffu returned a diary outside the requested range: "
                    f"{diary_date.isoformat()}"
                )

            worked_hours = diary.get("HoursWorked")
            if (
                isinstance(worked_hours, bool)
                or not isinstance(worked_hours, (int, float))
                or not math.isfinite(worked_hours)
            ):
                raise APIConnectionError(
                    f"Woffu returned invalid worked hours for {diary_date.isoformat()}"
                )
            minutes_by_date[diary_date] += worked_hours * 60

        return minutes_by_date

    async def async_get_expected_workdays_for_range(
        self, start_date: date, end_date: date
    ) -> dict[date, ExpectedWorkday]:
        """Return expected hours and day types for every date in a range."""
        diaries = await self._fetch_diaries_for_range(start_date, end_date)
        expected_by_date: dict[date, ExpectedWorkday] = {}
        requested_dates = {
            start_date + timedelta(days=offset)
            for offset in range((end_date - start_date).days + 1)
        }

        for diary in diaries:
            diary_date = self._parse_diary_date(diary)
            if diary_date not in requested_dates:
                raise APIConnectionError(
                    f"Woffu returned a diary outside the requested range: "
                    f"{diary_date.isoformat()}"
                )
            if diary_date in expected_by_date:
                raise APIConnectionError(
                    f"Woffu returned duplicate diaries for {diary_date.isoformat()}"
                )

            hours_to_work = diary.get("HoursToWork")
            schedule_hours = diary.get("ScheduleHours")
            for field, value in (
                ("HoursToWork", hours_to_work),
                ("ScheduleHours", schedule_hours),
            ):
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                ):
                    raise APIConnectionError(
                        f"Woffu returned invalid {field} for {diary_date.isoformat()}"
                    )

            flags = {}
            for field in ("IsHoliday", "IsWeekend", "IsEvent"):
                value = diary.get(field)
                if not isinstance(value, bool):
                    raise APIConnectionError(
                        f"Woffu returned invalid {field} for {diary_date.isoformat()}"
                    )
                flags[field] = value

            name = diary.get("Name")
            if name is not None and not isinstance(name, str):
                raise APIConnectionError(
                    f"Woffu returned invalid Name for {diary_date.isoformat()}"
                )

            expected_by_date[diary_date] = ExpectedWorkday(
                scheduled_minutes=schedule_hours * 60,
                expected_minutes=hours_to_work * 60,
                is_holiday=flags["IsHoliday"],
                is_weekend=flags["IsWeekend"],
                is_event=flags["IsEvent"],
                name=name,
            )

        if set(expected_by_date) != requested_dates:
            raise APIConnectionError("Woffu returned an incomplete expected-hours range")

        return expected_by_date

    async def _fetch_diaries_for_range(
        self, start_date: date, end_date: date
    ) -> list[dict[str, Any]]:
        """Fetch diaries for a date range using the authenticated web API."""
        if end_date < start_date:
            raise ValueError("end_date must not be before start_date")

        token = await self.async_get_access_token()
        user_id = await self.async_get_user_id(token)
        page_size = (end_date - start_date).days + 3
        result = await self._request(
            "get",
            f"{BASE_URL}/api/users/{user_id}/diaries/presence"
            f"?fromDate={start_date:%Y-%m-%d}&toDate={end_date:%Y-%m-%d}"
            f"&pageIndex=0&pageSize={page_size}",
            headers=self.get_auth_headers(token),
        )
        if not isinstance(result, dict) or not isinstance(result.get("Diaries"), list):
            raise APIConnectionError("Woffu diary response contained invalid data")

        for diary in result["Diaries"]:
            self._parse_diary_date(diary)
        return result["Diaries"]

    @staticmethod
    def _parse_diary_date(diary: dict[str, Any]) -> date:
        """Return a validated diary date."""
        if not isinstance(diary, dict) or not isinstance(diary.get("Date"), str):
            raise APIConnectionError("Woffu returned an invalid diary")
        try:
            return date.fromisoformat(diary["Date"][:10])
        except ValueError as err:
            raise APIConnectionError("Woffu returned an invalid diary date") from err

    async def _fetch_signs_for_date(
        self, token: str, user_id: int, work_date: date | datetime
    ) -> list[dict[str, Any]]:
        """Fetch and validate signs for one date without changing the daily cache."""
        result = await self._request(
            "get",
            self._build_signs_url(user_id, work_date),
            headers=self.get_auth_headers(token),
        )
        if not isinstance(result, (list, dict)):
            raise APIConnectionError("Woffu signs response was not a list or object")
        if isinstance(result, dict) and not isinstance(result.get("data"), list):
            raise APIConnectionError("Woffu signs response contained invalid data")
        signs = result.get("data", []) if isinstance(result, dict) else result
        self._validate_signs(signs)
        return signs

    @staticmethod
    def _build_signs_url(user_id, date):
        date_str = date.strftime("%Y-%m-%d")
        return f"https://gtd.woffu.com/api/signs?userId={user_id}&date={date_str}"

    def _should_use_cache(self, refresh_cache):
        now_ts = time()
        if not refresh_cache and self._last_signs is not None and self._last_signs_time is not None:
            if now_ts - self._last_signs_time < DEFAULT_SCAN_INTERVAL_SECONDS:
                return True
        return False

    def _update_signs_cache(self, result):
        self._last_signs = result
        self._last_signs_time = time()

    @classmethod
    def _validate_signs(cls, signs):
        """Validate the sign records needed to calculate worked time."""
        for sign in signs:
            if not isinstance(sign, dict):
                raise APIConnectionError("Woffu returned an invalid sign")
            sign_time = sign.get("ShortTrueTime") or sign.get("ShortTime")
            if not isinstance(sign_time, str):
                raise APIConnectionError("Woffu sign contained no valid time")
            try:
                cls._time_to_minutes(sign_time)
            except (ValueError, TypeError) as err:
                raise APIConnectionError("Woffu sign contained an invalid time") from err

    @staticmethod
    def _time_to_minutes(value: str) -> float:
        """Convert a Woffu HH:MM[:SS] time value to minutes."""
        hours, minutes, *seconds = value.split(":")
        if len(seconds) > 1 or not 0 <= int(minutes) < 60:
            raise ValueError("Invalid time")
        if seconds and not 0 <= int(seconds[0]) < 60:
            raise ValueError("Invalid time")
        if not 0 <= int(hours) < 24:
            raise ValueError("Invalid time")
        return int(hours) * 60 + int(minutes) + (int(seconds[0]) / 60 if seconds else 0)

    def calculate_minutes_from_signs(
        self, signs: list[dict[str, Any]], now: datetime | None = None
    ) -> int | float:
        total_minutes = 0
        if not signs:
            return 0
        sorted_signs = sorted(signs, key=lambda x: x.get("TrueDate", x.get("Date", "")))
        for i in range(0, len(sorted_signs), 2):
            if i+1 < len(sorted_signs):
                sign_in = sorted_signs[i]
                sign_out = sorted_signs[i+1]
                time_in = sign_in.get("ShortTrueTime") or sign_in.get("ShortTime")
                time_out = sign_out.get("ShortTrueTime") or sign_out.get("ShortTime")
                if time_in and time_out:
                    minutes_in = self._time_to_minutes(time_in)
                    minutes_out = self._time_to_minutes(time_out)
                    # Si time_in > time_out, se ha pasado de día
                    if minutes_out < minutes_in:
                        # Añadimos 24h (1440 minutos) al out
                        minutes_out += 24 * 60
                    total_minutes += minutes_out - minutes_in
            else:
                sign_in = sorted_signs[i]
                time_in = sign_in.get("ShortTrueTime") or sign_in.get("ShortTime")
                if time_in:
                    minutes_in = self._time_to_minutes(time_in)
                    current_time = now or datetime.now()
                    minutes_now = (
                        current_time.hour * 60
                        + current_time.minute
                        + current_time.second / 60
                    )
                    # Si time_in > time_out, se ha pasado de día
                    if minutes_now < minutes_in:
                        # Añadimos 24h (1440 minutos) al now
                        minutes_now += 24 * 60
                    total_minutes += minutes_now - minutes_in
        return total_minutes

    async def async_get_time_worked_today(self, refresh_cache: bool = False):
        """Return today's worked minutes and store the current clock-in state."""
        snapshot = await self.async_get_workday_snapshot(refresh_cache)
        return snapshot.worked_minutes

    async def async_get_workday_snapshot(
        self, refresh_cache: bool = False, now: datetime | None = None
    ) -> WorkdaySnapshot:
        """Return derived workday values from the same signs response."""
        token = await self.async_get_access_token()
        user_id = await self.async_get_user_id(token)
        minutes, state = await self._load_signs(token, user_id, refresh_cache, now)
        signs = self._last_signs
        sign_data = signs.get("data", []) if isinstance(signs, dict) else signs
        self._last_clocked_in_state = self._settle_state(state)
        intervals, break_minutes = self._get_work_intervals(sign_data)
        return WorkdaySnapshot(
            worked_minutes=minutes,
            clocked_in=self._last_clocked_in_state,
            work_intervals=intervals,
            break_minutes=break_minutes,
            sign_count=len(sign_data),
        )

    @classmethod
    def _get_work_intervals(
        cls, signs: list[dict[str, Any]]
    ) -> tuple[list[dict[str, str | None]], int | float]:
        """Pair alternating signs and total breaks between completed intervals."""
        sorted_signs = sorted(
            signs, key=lambda sign: sign.get("TrueDate", sign.get("Date", ""))
        )
        intervals = []
        for index in range(0, len(sorted_signs), 2):
            entry = (
                sorted_signs[index].get("ShortTrueTime")
                or sorted_signs[index].get("ShortTime")
            )
            exit_sign = sorted_signs[index + 1] if index + 1 < len(sorted_signs) else None
            exit_time = (
                exit_sign.get("ShortTrueTime")
                or exit_sign.get("ShortTime")
                if exit_sign
                else None
            )
            intervals.append({"entry": entry, "exit": exit_time})

        break_minutes = 0
        for index in range(1, len(sorted_signs) - 1, 2):
            break_start = (
                sorted_signs[index].get("ShortTrueTime")
                or sorted_signs[index].get("ShortTime")
            )
            break_end = (
                sorted_signs[index + 1].get("ShortTrueTime")
                or sorted_signs[index + 1].get("ShortTime")
            )
            minutes_start = cls._time_to_minutes(break_start)
            minutes_end = cls._time_to_minutes(break_end)
            if minutes_end < minutes_start:
                minutes_end += 24 * 60
            break_minutes += minutes_end - minutes_start

        return intervals, break_minutes

    async def _load_signs(self, token, user_id, refresh_cache, now=None):
        """Return today's minutes and the state reported by Woffu."""
        signs = await self.async_get_signs(
            token, user_id, now or datetime.now(), refresh_cache
        )
        sign_data = signs.get("data", []) if isinstance(signs, dict) else signs
        minutes = self.calculate_minutes_from_signs(sign_data, now)
        self._last_minutes = minutes
        return minutes, bool(sign_data and len(sign_data) % 2 == 1)

    def _clear_pending_state(self) -> None:
        self._pending_state = None
        self._pending_state_time = None

    def _settle_state(self, state: bool) -> bool:
        """Keep the just-signed state until Woffu reports it back."""
        if self._pending_state is None:
            return state
        if state == self._pending_state:
            self._clear_pending_state()
            return state
        if time() - self._pending_state_time < SIGN_SETTLE_GRACE:
            return self._pending_state
        self._clear_pending_state()
        return state

    async def async_is_clocked_in(self, refresh_cache: bool = False):
        """Return the clock-in state, refreshing it when the cache is stale."""
        if (
            refresh_cache
            or self._last_clocked_in_state is None
            or (
                self._last_signs_time is not None
                and time() - self._last_signs_time > DEFAULT_SCAN_INTERVAL_SECONDS
            )
        ):
            await self.async_get_time_worked_today(refresh_cache)
        return self._last_clocked_in_state


class APIAuthError(Exception):
    """Exception class for auth error."""

class APIConnectionError(Exception):
    """Exception class for connection error."""
