"""When the regular US stock session is open, worked out from the exchange's own holiday rules.

It can't know about one-off closures, such as a national day of mourning.
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .model import iso

NEW_YORK = ZoneInfo("America/New_York")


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


def holidays(year: int) -> set[date]:
    """The exchange doesn't move a Saturday New Year's Day into the old year, so each year only looks at its own list."""
    return {
        _observed(date(year, 1, 1)), _nth(year, 1, 0, 3), _nth(year, 2, 0, 3), _easter(year) - timedelta(days=2),
        _nth(year, 6, 0, 1) - timedelta(days=7), _observed(date(year, 6, 19)), _observed(date(year, 7, 4)),
        _nth(year, 9, 0, 1), _nth(year, 11, 3, 4), _observed(date(year, 12, 25)),
    }


def _close(day: date) -> time:
    early = day in (_nth(day.year, 11, 3, 4) + timedelta(days=1), date(day.year, 7, 3), date(day.year, 12, 24))
    return time(13) if early else time(16)


def _trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in holidays(day.year)


def closing_time(moment: float) -> float:
    """When the regular session ends on that day in New York."""
    day = datetime.fromtimestamp(moment, NEW_YORK).date()
    return datetime.combine(day, _close(day), NEW_YORK).timestamp()


def us_session(now: float) -> dict:
    """Is the regular session open, and when did it last close or next open?"""
    here = datetime.fromtimestamp(now, NEW_YORK)

    def at(day: date, clock: time) -> datetime:
        return datetime.combine(day, clock, NEW_YORK)

    today = here.date()
    if _trading_day(today) and at(today, time(9, 30)) <= here < at(today, _close(today)):
        return {"open": True, "closes": iso(at(today, _close(today)).timestamp())}
    day = today
    while not (_trading_day(day) and at(day, _close(day)) <= here):
        day -= timedelta(days=1)
    following = today
    while not (_trading_day(following) and at(following, time(9, 30)) > here):
        following += timedelta(days=1)
    return {"open": False, "closed": iso(at(day, _close(day)).timestamp()),
            "opens": iso(at(following, time(9, 30)).timestamp())}
