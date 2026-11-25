from datetime import date

import pytest

from app.core.dates import date_issues, format_range, parse_day, resolve_dates
from app.schemas.trip import DateExpression

WED = date(2026, 11, 25)
FRI = date(2026, 11, 27)
SAT = date(2026, 11, 28)
SUN = date(2026, 11, 29)


def E(text, kind="range", nights_delta=None):
    return DateExpression(kind=kind, text=text, nights_delta=nights_delta)


def resolve(*exprs, today=WED, check_in=None, check_out=None):
    return resolve_dates(list(exprs), today=today, check_in=check_in, check_out=check_out)


@pytest.mark.parametrize(
    "text, today, expected",
    [
        ("today", WED, WED),
        ("tonight", WED, WED),
        ("tomorrow", WED, date(2026, 11, 26)),
        ("kal", WED, date(2026, 11, 26)),
        ("day after tomorrow", WED, date(2026, 11, 27)),
        ("parso", WED, date(2026, 11, 27)),
        ("friday", WED, FRI),
        ("Friday", FRI, FRI),  # plain weekday on that day = today
        ("next friday", FRI, date(2026, 12, 4)),
        ("this saturday", WED, SAT),
        ("mon", WED, date(2026, 11, 30)),
        ("13th", WED, date(2026, 12, 13)),
        ("the 25th", WED, WED),
        ("4 dec", WED, date(2026, 12, 4)),
        ("Dec 4", WED, date(2026, 12, 4)),
        ("04/12", WED, date(2026, 12, 4)),  # day first (India)
        ("4 dec", date(2026, 12, 10), date(2027, 12, 4)),  # past -> next year
        ("4 december 2027", WED, date(2027, 12, 4)),
    ],
)
def test_parse_day(text, today, expected):
    assert parse_day(text, today)[0] == expected


def test_parse_day_unknown():
    assert parse_day("sometime soon", WED) is None
    assert parse_day("", WED) is None


@pytest.mark.parametrize(
    "today, ci, co",
    [
        (WED, FRI, SUN),
        (FRI, FRI, SUN),
        (SAT, SAT, SUN),
        (SUN, date(2026, 12, 4), date(2026, 12, 6)),
    ],
)
def test_this_weekend(today, ci, co):
    r = resolve(E("this weekend"), today=today)
    assert (r.check_in, r.check_out, r.relative) == (ci, co, True)


@pytest.mark.parametrize(
    "today, ci, co",
    [
        (WED, date(2026, 12, 4), date(2026, 12, 6)),
        (SAT, date(2026, 12, 4), date(2026, 12, 6)),
        (SUN, date(2026, 12, 11), date(2026, 12, 13)),
    ],
)
def test_next_weekend(today, ci, co):
    r = resolve(E("next weekend"), today=today)
    assert (r.check_in, r.check_out) == (ci, co)


def test_hinglish_weekend():
    r = resolve(E("agle weekend"))
    assert (r.check_in, r.check_out) == (date(2026, 12, 4), date(2026, 12, 6))


def test_kal_alone_sets_check_in_only():
    r = resolve(E("kal"))
    assert (r.check_in, r.check_out, r.issues) == (date(2026, 11, 26), None, [])


def test_till_the_13th_is_next_13th_after_check_in():
    r = resolve(E("friday", "check_in"), E("till the 13th", "check_out"))
    assert (r.check_in, r.check_out) == (FRI, date(2026, 12, 13))
    r = resolve(E("till the 13th", "check_out"), check_in=date(2026, 12, 14))
    assert r.check_out == date(2027, 1, 13)


def test_till_31st_skips_short_months():
    r = resolve(E("until the 31st", "check_out"), check_in=date(2027, 1, 31))
    assert r.check_out == date(2027, 3, 31)


def test_for_n_nights():
    r = resolve(E("for 3 nights", "check_out"), check_in=FRI)
    assert r.check_out == date(2026, 11, 30)
    r = resolve(E("tomorrow for 3 nights"))
    assert (r.check_in, r.check_out) == (date(2026, 11, 26), date(2026, 11, 29))
    r = resolve(E("for two nights"), check_in=FRI)
    assert r.check_out == SUN


def test_one_more_night_and_shorten():
    r = resolve(E("next weekend"), E("one more night", "extend"))
    assert (r.check_in, r.check_out) == (date(2026, 12, 4), date(2026, 12, 7))
    r = resolve(E("2 extra nights", "extend"), check_in=FRI, check_out=SUN)
    assert r.check_out == date(2026, 12, 1)
    r = resolve(E("shorter", "shorten", nights_delta=1), check_in=FRI, check_out=SUN)
    assert r.check_out == SAT


def test_extend_without_dates_is_an_issue():
    r = resolve(E("one more night", "extend"))
    assert r.issues == [{"code": "date_needs_check_in", "text": "one more night"}]
    assert not r.changed


def test_moving_check_in_keeps_length():
    r = resolve(E("dec 4", "check_in"), check_in=FRI, check_out=SUN)
    assert (r.check_in, r.check_out) == (date(2026, 12, 4), date(2026, 12, 6))


@pytest.mark.parametrize(
    "text, ci, co",
    [
        ("4-6 dec", date(2026, 12, 4), date(2026, 12, 6)),
        ("4 to 6 Dec", date(2026, 12, 4), date(2026, 12, 6)),
        ("28 dec to 2 jan", date(2026, 12, 28), date(2027, 1, 2)),
        ("friday to sunday", FRI, SUN),
    ],
)
def test_ranges(text, ci, co):
    r = resolve(E(text))
    assert (r.check_in, r.check_out) == (ci, co)


def test_explicit_dates_are_not_relative():
    assert resolve(E("4-6 dec")).relative is False
    assert resolve(E("friday to sunday")).relative is True


def test_unclear_is_issue_not_guess():
    r = resolve(E("sometime in the holidays"))
    assert r.issues[0]["code"] == "date_unclear"
    assert (r.check_in, r.check_out, r.changed) == (None, None, False)


def test_date_issues():
    assert date_issues(date(2026, 11, 20), date(2026, 11, 22), WED)[0]["code"] == "past_dates"
    assert date_issues(FRI, FRI, WED) == [{"code": "check_out_not_after_check_in"}]
    assert date_issues(FRI, date(2026, 12, 12), WED)[0]["code"] == "too_many_nights"
    assert date_issues(FRI, date(2026, 12, 11), WED) == []  # exactly 14 nights ok


def test_format_range():
    assert format_range(date(2026, 12, 4), date(2026, 12, 6)) == "Fri 4 – Sun 6 Dec"
    assert format_range(date(2026, 12, 28), date(2027, 1, 2)) == "Mon 28 Dec – Sat 2 Jan"
