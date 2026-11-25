from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.dates import next_weekend, nights, this_weekend, today_ist

WED = date(2026, 11, 25)


@pytest.mark.parametrize(
    "today, this_wk, next_wk",
    [
        (WED, (date(2026, 11, 27), date(2026, 11, 29)), (date(2026, 12, 4), date(2026, 12, 6))),
        # Monday
        (
            date(2026, 11, 23),
            (date(2026, 11, 27), date(2026, 11, 29)),
            (date(2026, 12, 4), date(2026, 12, 6)),
        ),
        # Friday: this weekend starts today
        (
            date(2026, 11, 27),
            (date(2026, 11, 27), date(2026, 11, 29)),
            (date(2026, 12, 4), date(2026, 12, 6)),
        ),
        # Saturday: this weekend = Sat -> Sun; next weekend = following Fri -> Sun
        (
            date(2026, 11, 28),
            (date(2026, 11, 28), date(2026, 11, 29)),
            (date(2026, 12, 4), date(2026, 12, 6)),
        ),
        # Sunday: upcoming Friday
        (
            date(2026, 11, 29),
            (date(2026, 12, 4), date(2026, 12, 6)),
            (date(2026, 12, 11), date(2026, 12, 13)),
        ),
    ],
)
def test_weekends(today, this_wk, next_wk):
    assert this_weekend(today) == this_wk
    assert next_weekend(today) == next_wk


def test_nights():
    assert nights(date(2026, 12, 4), date(2026, 12, 6)) == [date(2026, 12, 4), date(2026, 12, 5)]


def test_today_ist_crosses_midnight_before_utc():
    # 20:00 UTC on 25 Nov is 01:30 IST on 26 Nov
    utc = datetime(2026, 11, 25, 20, 0, tzinfo=UTC)
    assert today_ist(utc) == WED + timedelta(days=1)
