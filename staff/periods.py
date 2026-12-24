"""Which days a sales report covers, and how its bars divide them. Plain dates only."""

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

ONE_DAY = timedelta(days=1)
# The most days shown as one bar each, then as one bar a week.
DAYS_BY_DAY = 31
DAYS_BY_WEEK = 184


@dataclass(frozen=True)
class Period:
    """Days in a row, the first and the last included."""

    first_day: date
    last_day: date

    @property
    def days(self) -> int:
        return (self.last_day - self.first_day).days + 1

    def each_day(self) -> list[date]:
        return [self.first_day + timedelta(days=n) for n in range(self.days)]

    def __contains__(self, day: date) -> bool:
        return self.first_day <= day <= self.last_day


def period_of(kind: str, today: date) -> Period:
    """Today, this week from Monday, or this month, up to today."""
    if kind == 'week':
        return Period(today - timedelta(days=today.weekday()), today)
    if kind == 'month':
        return Period(today.replace(day=1), today)
    return Period(today, today)


def previous_period(kind: str, period: Period) -> Period:
    """The same part of the week or month before, or as many days just before."""
    if kind == 'week':
        week = timedelta(days=7)
        return Period(period.first_day - week, period.last_day - week)
    if kind == 'month':
        end_of_month_before = period.first_day - ONE_DAY
        year, month = end_of_month_before.year, end_of_month_before.month
        last = min(period.last_day.day, calendar.monthrange(year, month)[1])
        return Period(date(year, month, 1), date(year, month, last))
    length = timedelta(days=period.days)
    return Period(period.first_day - length, period.last_day - length)


def default_group(period: Period) -> str:
    if period.days <= DAYS_BY_DAY:
        return 'day'
    return 'week' if period.days <= DAYS_BY_WEEK else 'month'


def buckets(period: Period, group: str) -> list[Period]:
    """One period per bar. The first and the last can be a part of a week or month."""
    found = []
    first = period.first_day
    while first <= period.last_day:
        last = min(_end_of(group, first), period.last_day)
        found.append(Period(first, last))
        first = last + ONE_DAY
    return found


def _end_of(group: str, day: date) -> date:
    if group == 'week':
        return day + timedelta(days=6 - day.weekday())
    if group == 'month':
        return day.replace(day=calendar.monthrange(day.year, day.month)[1])
    return day
