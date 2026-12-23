"""When the regular US stock session is open, and when the New York Fed is, worked out from their own holiday rules.

It can't know about one-off closures, such as a national day of mourning.
"""

import sys
from collections.abc import Callable
from datetime import date, datetime, time, timedelta, tzinfo
from typing import NoReturn
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import TerminalError
from .model import iso


class NoTimeZones(tzinfo):
    """Some computers, such as most Windows ones, have no list of time zones. Only what needs one should fail."""

    def utcoffset(self, _: datetime | None) -> NoReturn:
        python = f'"{sys.executable}"' if " " in sys.executable else sys.executable
        raise TerminalError("no_time_zones", "This needs the time in New York, and this computer has no list of time "
                            f"zones. To add one, run: {python} -m pip install tzdata")

    dst = tzname = utcoffset


try:
    NEW_YORK: tzinfo = ZoneInfo("America/New_York")
except ZoneInfoNotFoundError:
    NEW_YORK = NoTimeZones()


def _nth(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    j = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * j) // 451
    month, day = divmod(h + j - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _observed(day: date) -> date:
    """The weekday a weekend holiday is taken on."""
    return day + timedelta(days={5: -1, 6: 1}.get(day.weekday(), 0))


def _after_sunday(day: date) -> date:
    return day + timedelta(days=day.weekday() == 6)


def holidays(year: int) -> set[date]:
    """The exchange doesn't move a Saturday New Year's Day into the old year, so each year only looks at its own list."""
    return {
        _observed(date(year, 1, 1)), _nth(year, 1, 0, 3), _nth(year, 2, 0, 3), _easter(year) - timedelta(days=2),
        _nth(year, 6, 0, 1) - timedelta(days=7), _observed(date(year, 6, 19)), _observed(date(year, 7, 4)),
        _nth(year, 9, 0, 1), _nth(year, 11, 3, 4), _observed(date(year, 12, 25)),
    }


def sofr_holidays(year: int) -> set[date]:
    """The stock exchange's and two more. Good Friday counts even when the bond market is open for half of it."""
    return holidays(year) | {_nth(year, 10, 0, 2), _after_sunday(date(year, 11, 11))}


def fed_holidays(year: int) -> set[date]:
    """The Fed works on Good Friday, and on the Friday before a holiday that falls on a Saturday."""
    fixed = ((1, 1), (6, 19), (7, 4), (11, 11), (12, 25))
    return {_nth(year, 1, 0, 3), _nth(year, 2, 0, 3), _nth(year, 6, 0, 1) - timedelta(days=7), _nth(year, 9, 0, 1),
            _nth(year, 10, 0, 2), _nth(year, 11, 3, 4), *(_after_sunday(date(year, month, day)) for month, day in fixed)}


def next_working_day(day: date, holidays: Callable[[int], set[date]]) -> date:
    day += timedelta(days=1)
    while day.weekday() > 4 or day in holidays(day.year):
        day += timedelta(days=1)
    return day


def _close(day: date) -> time:
    early = day in (_nth(day.year, 11, 3, 4) + timedelta(days=1), date(day.year, 7, 3), date(day.year, 12, 24))
    return time(13) if early else time(16)


def _trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in holidays(day.year)


def closing_time(moment: float) -> float:
    """When the regular session ends on that day in New York."""
    day = datetime.fromtimestamp(moment, NEW_YORK).date()
    return datetime.combine(day, _close(day), NEW_YORK).timestamp()


def in_words(session: dict) -> str:
    """What's going on in New York when the regular session isn't open."""
    return {"pre_market": "Regular US trading hasn't started, but early trading is on, so real shares are moving.",
            "after_hours": "Regular US trading is over, but after-hours trading is on, so real shares are still moving.",
            "overnight": "Regular US trading is closed, but overnight trading is on, so some real shares are moving.",
            }.get(session["trading"], "The US market is closed.")


def us_session(now: float) -> dict:
    """Is the regular session open, and when did it last close or next open? Early trading starts at 4 am.

    After-hours trading runs until 8 pm, or 5 pm when the market shuts early. Since 6 December 2026, overnight trading
    runs from 9 pm to 4 am before each trading day.
    """
    here = datetime.fromtimestamp(now, NEW_YORK)

    def at(day: date, clock: time) -> datetime:
        return datetime.combine(day, clock, NEW_YORK)

    today = here.date()
    if _trading_day(today) and at(today, time(9, 30)) <= here < at(today, _close(today)):
        return {"open": True, "trading": "regular", "closes": iso(at(today, _close(today)).timestamp())}
    day = today
    while not (_trading_day(day) and at(day, _close(day)) <= here):
        day -= timedelta(days=1)
    following = today
    while not (_trading_day(following) and at(following, time(9, 30)) > here):
        following += timedelta(days=1)
    trading, night = "closed", here + timedelta(hours=3)
    if _trading_day(night.date()) and night.hour < 7:
        trading = "overnight"
    elif _trading_day(today) and here < at(today, time(9, 30)):
        trading = "pre_market"
    elif _trading_day(today) and at(today, _close(today)) <= here < at(today, time(20 if _close(today).hour == 16 else 17)):
        trading = "after_hours"
    return {"open": False, "trading": trading, "closed": iso(at(day, _close(day)).timestamp()),
            "opens": iso(at(following, time(9, 30)).timestamp())}
