"""Versioned prompt files: first line `<!-- version: X -->` is logged with every call."""

import re
from functools import cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
RULES_FILE = Path(__file__).resolve().parent.parent / "policies" / "agent_rules.md"
_VERSION = re.compile(r"<!--\s*version:\s*([\w.\-]+)\s*-->")


@cache
def _read(path: Path) -> tuple[str, str]:
    raw = path.read_text(encoding="utf-8")
    m = _VERSION.search(raw)
    if not m:
        raise ValueError(f"{path.name}: missing version header")
    return _VERSION.sub("", raw, count=1).strip(), m.group(1)


def agent_rules() -> tuple[str, str]:
    return _read(RULES_FILE)


def load(name: str, **values: str) -> tuple[str, str]:
    """Render prompts/<name>.md with values. Returns (text, "promptver+rulesver")."""
    text, version = _read(PROMPTS_DIR / f"{name}.md")
    rules, rules_version = agent_rules()
    return text.format(agent_rules=rules, **values), f"{version}+{rules_version}"
