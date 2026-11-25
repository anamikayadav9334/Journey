"""FAQ matcher (BM25 over question + keywords) for the zero-LLM faq route (section 7.1)."""

import re
from dataclasses import dataclass

from rank_bm25 import BM25Okapi

TOKEN = re.compile(r"[a-z0-9]+")
STOP = set(
    "the a an is are do does i you how what can to of my me it this in on for and or".split()
    + ["be", "with", "your"]
)
MIN_SCORE = 2.2
MIN_MARGIN = 0.3  # top must beat the runner-up

# Cheap "is this really a trip request?" check: if any of these appear, use the normal route.
TRIP_WORDS = re.compile(
    r"\b(goa|udaipur|manali|alleppey|kerala|villa|room|suite|cottage|houseboat|cabin|hotel|stay"
    r"|night|nights|weekend|tomorrow|kal|today|tonight|adults?|kids?|children|people|log|guests?"
    r"|budget|cheaper|book|hold it|price|cost|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
    r"|monday|tuesday|wednesday|thursday|friday|saturday|sunday|casa|palm|sea breeze|haveli|pine"
    r"|backwater)\b|\d"
)


def tokens(text: str) -> list[str]:
    return [t for t in TOKEN.findall(text.lower()) if t not in STOP]


@dataclass(frozen=True)
class FaqEntry:
    slug: str
    question: str
    answer: str
    keywords: tuple[str, ...]


class FaqIndex:
    def __init__(self, faqs: list[FaqEntry]):
        self.faqs = faqs
        docs = [tokens(f.question + " " + " ".join(f.keywords)) for f in faqs]
        self._bm25 = BM25Okapi(docs) if docs else None

    def match(self, text: str) -> tuple[FaqEntry, float] | None:
        if not self._bm25:
            return None
        q = tokens(text)
        if not q:
            return None
        scores = list(self._bm25.get_scores(q))
        lower = text.lower()
        for i, f in enumerate(self.faqs):  # exact keyword phrases are a strong signal
            scores[i] += sum(1.0 for k in f.keywords if k.lower() in lower)
        order = sorted(range(len(scores)), key=lambda i: -scores[i])
        top = order[0]
        runner = scores[order[1]] if len(order) > 1 else 0.0
        if scores[top] >= MIN_SCORE and scores[top] - runner >= MIN_MARGIN:
            return self.faqs[top], round(scores[top], 3)
        return None


def looks_like_trip_change(text: str) -> bool:
    return bool(TRIP_WORDS.search(text.lower()))
