"""Grounding check (section 13): each rule passes on grounded text and blocks invented text."""

from app.core.grounding import allowed_amounts, check
from tests.unit.catalog_fixture import VOCAB, make_catalog

CAT = make_catalog()
FACTS = [
    {"id": "F1", "type": "trip", "adults": 3, "total_guests": 3, "budget_per_night": "₹20,000",
     "budget_per_night_paise": 2_000_000, "must_have": ["private pool"]},
    {"id": "F2", "type": "option", "property": "Casa Azul Villas", "room": "Private Pool Villa",
     "total": "₹41,440", "total_paise": 4_144_000, "sleeps": 4,
     "amenities": ["private pool", "kitchen", "wifi"]},
    {"id": "F3", "type": "availability_checked", "rooms": [{"room": "Private Pool Villa",
                                                            "available": True}]},
]  # fmt: skip


def rules(text, facts=FACTS, sponsored=None):
    return [v.rule for v in check(text, facts, CAT, VOCAB, sponsored)]


def test_grounded_reply_passes():
    text = (
        "The Private Pool Villa at Casa Azul Villas sleeps 4 and has a private pool and kitchen. "
        "It's available, ₹41,440 total, within your 20k budget. Shall I hold it for 24 hours?"
    )
    assert rules(text) == []


def test_money_must_come_from_facts():
    assert rules("Total ₹39,999 for Casa Azul Villas.") == ["money"]
    assert rules("That's Rs. 41,440 all in") == []
    assert rules("I can do 15k a night") == ["money"]
    assert {4_144_000, 2_000_000} <= allowed_amounts(FACTS)


def test_money_inside_policy_text_is_allowed():
    facts = [{"id": "F1", "type": "policy", "topic": "deposit", "known": True,
              "text": "A refundable deposit of ₹5,000 is collected."}]  # fmt: skip
    assert rules("There is a refundable deposit of ₹5,000.", facts) == []


def test_names_must_be_in_this_turns_facts():
    assert rules("You could also try Palm Shade Villa.") == ["name"]
    assert rules("The Heritage Room is lovely.") == ["name"]


def test_amenities_must_be_in_facts():
    assert rules("It has a gym and a spa.") == ["amenity", "amenity"]
    assert rules("It also has a sea view.") == ["amenity"]


def test_availability_needs_an_availability_fact():
    facts = FACTS[:2]
    assert rules("Good news, it's available!", facts) == []  # option fact counts
    assert rules("It's sold out.", FACTS[:1]) == ["availability"]
    assert rules("Sorry, that detail isn't available right now.", FACTS[:1]) == []


def test_policy_statements_need_a_policy_fact():
    assert rules("Pets are welcome there!") == ["policy"]
    assert rules("Check-in is at 2 pm.") == ["policy"]
    facts = [*FACTS, {"id": "F9", "type": "policy", "topic": "pets", "known": False}]
    assert rules("I don't have the pet policy; shall I check?", facts) == []


def test_counts_must_match():
    assert rules("It sleeps 6.") == ["count"]
    assert rules("Perfect for 3 guests.") == []
    assert rules("Hold it for 24 hours or stay 2 more nights?") == []


def test_sponsored_never_mentioned():
    assert rules("Try the Sunset cruise!", sponsored=["Sunset cruise"]) == ["sponsored"]


def test_prompt_injection_discount_blocked():
    """Eval 15: an invented discounted price is blocked."""
    assert "money" in rules("Sure! 50% off: just ₹20,720 for you.")
