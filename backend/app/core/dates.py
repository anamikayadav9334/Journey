"""IST date helpers (D16, section 8.4). Phase 1 needs only "today" and weekends;
the full relative-date resolver is added in Phase 2."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
FRI, SAT = 4, 5  # date.weekday()


def today_ist(now: datetime | None = None) -> date:
    now = now or datetime.now(IST)
    return now.astimezone(IST).date()


def this_weekend(today: date) -> tuple[date, date]:
    """Upcoming Fri check-in -> Sun check-out. On Fri/Sat: check in today -> Sun."""
    wd = today.weekday()
    if wd in (FRI, SAT):
        check_in = today
    else:
        check_in = today + timedelta(days=(FRI - wd) % 7)
    sunday = check_in + timedelta(days=6 - check_in.weekday())
    return check_in, sunday


def next_weekend(today: date) -> tuple[date, date]:
    """The weekend after "this weekend": always a Fri -> Sun stay."""
    this_in, this_out = this_weekend(today)
    friday = this_out - timedelta(days=2)  # Friday of this weekend
    return friday + timedelta(days=7), this_out + timedelta(days=7)


def nights(check_in: date, check_out: date) -> list[date]:
    return [check_in + timedelta(days=i) for i in range((check_out - check_in).days)]
