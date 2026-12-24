"""Which days a sales period covers. Plain dates: no database and no clock."""

from datetime import date

from django.test import SimpleTestCase

from staff.periods import Period, buckets, default_group, period_of, previous_period

THURSDAY = date(2026, 12, 24)


class PeriodTests(SimpleTestCase):
    def test_this_week_starts_on_monday(self):
        self.assertEqual(period_of('week', THURSDAY), Period(date(2026, 12, 21), THURSDAY))

    def test_a_week_on_a_monday_is_one_day_and_on_a_sunday_seven(self):
        monday, sunday = date(2026, 12, 21), date(2026, 12, 27)

        self.assertEqual(period_of('week', monday), Period(monday, monday))
        self.assertEqual(period_of('week', sunday), Period(monday, sunday))

    def test_today_and_this_month(self):
        self.assertEqual(period_of('today', THURSDAY), Period(THURSDAY, THURSDAY))
        self.assertEqual(period_of('month', THURSDAY), Period(date(2026, 12, 1), THURSDAY))

    def test_a_period_is_compared_with_the_same_part_of_the_one_before(self):
        for kind, first, last in (
            ('today', date(2026, 12, 23), date(2026, 12, 23)),
            ('week', date(2026, 12, 14), date(2026, 12, 17)),
            ('month', date(2026, 11, 1), date(2026, 11, 24)),
        ):
            with self.subTest(kind=kind):
                before = previous_period(kind, period_of(kind, THURSDAY))
                self.assertEqual(before, Period(first, last))

    def test_a_long_month_is_compared_with_the_whole_shorter_one_before(self):
        before = previous_period('month', period_of('month', date(2026, 3, 31)))

        self.assertEqual(before, Period(date(2026, 2, 1), date(2026, 2, 28)))

    def test_january_is_compared_with_december(self):
        before = previous_period('month', period_of('month', date(2027, 1, 10)))

        self.assertEqual(before, Period(date(2026, 12, 1), date(2026, 12, 10)))

    def test_chosen_dates_are_compared_with_as_many_days_just_before(self):
        before = previous_period('custom', Period(date(2026, 12, 10), date(2026, 12, 12)))

        self.assertEqual(before, Period(date(2026, 12, 7), date(2026, 12, 9)))


class BucketTests(SimpleTestCase):
    def test_days_weeks_and_months_cover_the_period_and_nothing_else(self):
        period = Period(date(2026, 11, 27), date(2026, 12, 8))

        self.assertEqual(len(buckets(period, 'day')), 12)
        self.assertEqual(buckets(period, 'week'), [
            Period(date(2026, 11, 27), date(2026, 11, 29)),
            Period(date(2026, 11, 30), date(2026, 12, 6)),
            Period(date(2026, 12, 7), date(2026, 12, 8)),
        ])
        self.assertEqual(buckets(period, 'month'), [
            Period(date(2026, 11, 27), date(2026, 11, 30)),
            Period(date(2026, 12, 1), date(2026, 12, 8)),
        ])

    def test_a_longer_period_gets_wider_bars(self):
        first = date(2026, 1, 1)

        self.assertEqual(default_group(Period(first, date(2026, 1, 31))), 'day')
        self.assertEqual(default_group(Period(first, date(2026, 2, 1))), 'week')
        self.assertEqual(default_group(Period(first, date(2026, 6, 30))), 'week')
        self.assertEqual(default_group(Period(first, date(2026, 12, 31))), 'month')
