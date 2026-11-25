"""IST date logic (D16, section 8.4). Pure and unit-tested.

The LLM only *extracts* date expressions verbatim; this module turns them into dates.
Anything it can't read becomes an issue ("date_unclear") — never a guess.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from dateutil import parser as du_parser

IST = ZoneInfo("Asia/Kolkata")
FRI, SAT = 4, 5  # date.weekday()
MAX_NIGHTS = 14

WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}  # fmt: skip
NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "ek": 1, "two": 2, "do": 2, "three": 3, "teen": 3,
    "four": 4, "char": 4, "chaar": 4, "five": 5, "paanch": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14,
}  # fmt: skip
# Hinglish / filler normalisation (applied word by word)
WORD_ALIASES = {
    "aaj": "today", "tonite": "tonight", "kal": "tomorrow", "parso": "day after tomorrow",
    "parson": "day after tomorrow", "agle": "next", "agla": "next", "is": "this",
    "iss": "this", "wknd": "weekend", "nite": "night", "nites": "nights", "raat": "night",
    "din": "days",
}  # fmt: skip
FILLER = {
    "on", "the", "from", "of", "starting", "for", "se", "tak", "ko", "mein", "this",
    "till", "until", "upto", "by", "checkout", "check-out", "check", "out", "in", "at",
}  # fmt: skip
_NUM = r"(\d+|" + "|".join(NUMBER_WORDS) + r")"
RE_NIGHTS = re.compile(rf"\b(?:for\s+)?{_NUM}\s*(?:more\s+|extra\s+)?(?:nights?|days?)\b")
RE_RANGE_SPLIT = re.compile(r"\s+(?:to|till|until|upto|up to|through|se)\s+|\s*[-–]\s*")
RE_ORDINAL = re.compile(r"^(\d{1,2})(?:st|nd|rd|th)?$")


# ---------------------------------------------------------------- basics


def today_ist(now: datetime | None = None) -> date:
    now = now or datetime.now(IST)
    return now.astimezone(IST).date()


def nights(check_in: date, check_out: date) -> list[date]:
    return [check_in + timedelta(days=i) for i in range((check_out - check_in).days)]


def this_weekend(today: date) -> tuple[date, date]:
    """Upcoming Fri check-in -> Sun check-out. On Fri/Sat: check in today -> Sun."""
    wd = today.weekday()
    check_in = today if wd in (FRI, SAT) else today + timedelta(days=(FRI - wd) % 7)
    sunday = check_in + timedelta(days=6 - check_in.weekday())
    return check_in, sunday


def next_weekend(today: date) -> tuple[date, date]:
    """The weekend after "this weekend": always a Fri -> Sun stay."""
    _, this_out = this_weekend(today)
    return this_out + timedelta(days=5), this_out + timedelta(days=7)


# ---------------------------------------------------------------- text parsing


def _normalise(text: str) -> str:
    t = text.lower().strip()
    t = re.sub(r"[,.!?]", " ", t)
    words = [WORD_ALIASES.get(w, w) for w in t.split()]
    return " ".join(words)


def _num(token: str) -> int:
    return int(token) if token.isdigit() else NUMBER_WORDS[token]


def parse_nights(text: str) -> int | None:
    """'for 3 nights' -> 3, 'one more night' -> 1, 'ek raat' -> 1."""
    m = RE_NIGHTS.search(_normalise(text))
    return _num(m.group(1)) if m else None


def _strip_filler(t: str) -> str:
    return " ".join(w for w in t.split() if w not in FILLER - {"this"})


def _next_day_of_month(day: int, after: date, inclusive: bool) -> date | None:
    """Next date with this day-of-month on/after `after` (skips months that lack it)."""
    y, m = after.year, after.month
    for _ in range(14):
        try:
            cand = date(y, m, day)
        except ValueError:
            cand = None
        if cand and (cand > after or (inclusive and cand == after)):
            return cand
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return None


def parse_day(text: str, today: date, after: date | None = None) -> tuple[date, bool] | None:
    """One day from text. Returns (date, is_relative) or None.

    `after`: for check-out phrases, the result must be strictly after this date.
    """
    t = _strip_filler(_normalise(text))
    if not t:
        return None
    floor = after or today
    inclusive = after is None  # a check-in may be today; a check-out must be after check-in

    if t in ("today", "tonight"):
        return today, True
    if t == "tomorrow":
        return today + timedelta(days=1), True
    if t == "day after tomorrow":
        return today + timedelta(days=2), True

    words = t.split()
    if words and words[-1] in WEEKDAYS and len(words) <= 2:
        target = WEEKDAYS[words[-1]]
        prefix = words[0] if len(words) == 2 else ""
        if prefix not in ("", "next", "this", "coming"):
            return None
        delta = (target - floor.weekday()) % 7
        if delta == 0 and (prefix == "next" or not inclusive):
            delta = 7
        return floor + timedelta(days=delta), True

    m = RE_ORDINAL.match(t)
    if m:
        d = _next_day_of_month(int(m.group(1)), floor, inclusive)
        return (d, True) if d else None

    # Explicit dates: "4 dec", "dec 4", "4 december 2026", "04/12" (day first, India)
    if not re.search(r"\d", t):
        return None
    try:
        default = datetime(floor.year, floor.month, 1)
        dt = du_parser.parse(t, dayfirst=True, default=default).date()
    except (ValueError, OverflowError):
        return None
    has_year = bool(re.search(r"\b\d{4}\b", t))
    if not has_year:
        while dt < floor or (dt == floor and not inclusive):
            dt = dt.replace(year=dt.year + 1)
    return dt, False


def _parse_range(text: str, today: date) -> tuple[date, date, bool] | None:
    t = _normalise(text)
    if "weekend" in t:
        if "next" in t:
            ci, co = next_weekend(today)
        else:
            ci, co = this_weekend(today)
        return ci, co, True
    parts = RE_RANGE_SPLIT.split(t, maxsplit=1)
    if len(parts) != 2:
        return None
    left, right = (p.strip() for p in parts)
    left_bare = _strip_filler(left)
    # "4-6 dec": left has no month -> borrow it from the right side
    if RE_ORDINAL.match(left_bare) and not RE_ORDINAL.match(_strip_filler(right)):
        right_res = parse_day(right, today)
        if not right_res:
            return None
        co, _ = right_res
        day = int(RE_ORDINAL.match(left_bare).group(1))
        try:
            ci = co.replace(day=day)
        except ValueError:
            return None
        if ci >= co:  # "28 - 2 jan" -> previous month
            prev = (co.replace(day=1) - timedelta(days=1)).replace(day=1)
            try:
                ci = prev.replace(day=day)
            except ValueError:
                return None
        return ci, co, False
    left_res = parse_day(left, today)
    if not left_res:
        return None
    ci, rel_l = left_res
    right_res = parse_day(right, today, after=ci)
    if not right_res:
        return None
    co, rel_r = right_res
    return ci, co, rel_l or rel_r


# ---------------------------------------------------------------- resolver


@dataclass
class DateResolution:
    check_in: date | None
    check_out: date | None
    changed: bool = False
    relative: bool = False
    texts: list[str] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)  # {"code", "text"}


def resolve_dates(
    expressions: list,
    *,
    today: date,
    check_in: date | None = None,
    check_out: date | None = None,
) -> DateResolution:
    """Apply date expressions (DateExpression-like: .kind, .text, .nights_delta) in order."""
    res = DateResolution(check_in=check_in, check_out=check_out)

    def keep_length(new_in: date) -> date | None:
        if res.check_in and res.check_out and res.check_out > res.check_in:
            return new_in + (res.check_out - res.check_in)
        return None

    for e in expressions:
        text = (e.text or "").strip()
        res.texts.append(text)
        n = parse_nights(text)
        before = (res.check_in, res.check_out)

        if e.kind in ("extend", "shorten"):
            delta = e.nights_delta if e.nights_delta is not None else (n or 1)
            delta = abs(delta) * (1 if e.kind == "extend" else -1)
            if not res.check_out:
                res.issues.append({"code": "date_needs_check_in", "text": text})
                continue
            res.check_out = res.check_out + timedelta(days=delta)
            res.relative = True

        elif e.kind == "check_out" or (n is not None and e.kind == "range" and _only_nights(text)):
            if n is not None and _only_nights(text):  # "for 3 nights"
                if not res.check_in:
                    res.issues.append({"code": "date_needs_check_in", "text": text})
                    continue
                res.check_out = res.check_in + timedelta(days=n)
                res.relative = True
            else:  # "till the 13th"
                parsed = parse_day(text, today, after=res.check_in or today)
                if not parsed:
                    res.issues.append({"code": "date_unclear", "text": text})
                    continue
                res.check_out, rel = parsed
                res.relative |= rel

        elif e.kind == "check_in":
            parsed = parse_day(_without_nights(text), today)
            if not parsed:
                res.issues.append({"code": "date_unclear", "text": text})
                continue
            new_in, rel = parsed
            res.check_out = new_in + timedelta(days=n) if n else keep_length(new_in)
            res.check_in = new_in
            res.relative |= rel

        else:  # range
            rng = _parse_range(_without_nights(text), today)
            if rng:
                res.check_in, res.check_out, rel = rng
                res.relative |= rel
            else:
                parsed = parse_day(_without_nights(text), today)  # "kal for 2 nights"
                if not parsed:
                    res.issues.append({"code": "date_unclear", "text": text})
                    continue
                new_in, rel = parsed
                res.check_out = new_in + timedelta(days=n) if n else keep_length(new_in)
                res.check_in = new_in
                res.relative |= rel

        if (res.check_in, res.check_out) != before:
            res.changed = True
    return res


def _without_nights(text: str) -> str:
    return RE_NIGHTS.sub(" ", _normalise(text)).strip()


def _only_nights(text: str) -> bool:
    rest = _strip_filler(_without_nights(text))
    return rest in ("", "more", "extra", "another", "stay")


def date_issues(check_in: date | None, check_out: date | None, today: date) -> list[dict]:
    """Section 8.3 date validation."""
    issues = []
    if check_in and check_in < today:
        issues.append({"code": "past_dates", "check_in": check_in.isoformat()})
    if check_in and check_out:
        n = (check_out - check_in).days
        if n <= 0:
            issues.append({"code": "check_out_not_after_check_in"})
        elif n > MAX_NIGHTS:
            issues.append({"code": "too_many_nights", "nights": n, "max": MAX_NIGHTS})
    return issues


def format_range(check_in: date, check_out: date) -> str:
    """'Fri 4 – Sun 6 Dec' (used to echo resolved dates)."""
    a = f"{check_in:%a} {check_in.day}"
    if (check_in.month, check_in.year) != (check_out.month, check_out.year):
        a += f" {check_in:%b}"
    return f"{a} – {check_out:%a} {check_out.day} {check_out:%b}"
