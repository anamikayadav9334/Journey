"""PII masking at write time (section 21): Indian phone numbers -> +91 900XXXXX01."""

import re
from typing import Any

# 10-digit Indian mobile (6-9 start), optional +91/91/0 prefix, optional spaces/dashes inside.
PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]*|0)?([6-9](?:[\s-]*\d){9})(?!\d)")


def mask_phone_digits(digits: str) -> str:
    return f"+91 {digits[:3]}XXXXX{digits[-2:]}"


def mask_text(text: str) -> str:
    def repl(m: re.Match) -> str:
        digits = re.sub(r"\D", "", m.group(1))
        return mask_phone_digits(digits)

    return PHONE.sub(repl, text)


def mask(obj: Any) -> Any:
    """Recursively mask phone numbers in strings inside dicts/lists."""
    if isinstance(obj, str):
        return mask_text(obj)
    if isinstance(obj, dict):
        return {k: mask(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [mask(v) for v in obj]
    return obj
