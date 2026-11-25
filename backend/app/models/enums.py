"""Postgres enum types (section 9). Values are the wire/DB strings."""

from sqlalchemy import Enum

RATE_RULE_KINDS = ("weekend", "season")
POLICY_TOPICS = (
    "check_in_out",
    "cancellation",
    "children",
    "extra_bed",
    "pets",
    "id_required",
    "deposit",
    "payment",
    "smoking",
    "parties",
    "min_stay",
)
ADDON_UNITS = ("per_stay", "per_night", "per_person_per_night", "per_vehicle")
AD_KINDS = ("experience", "addon_deal", "property")
FAQ_SCOPES = ("site", "property")
SESSION_MODES = ("ai", "human")
SESSION_STATUSES = ("active", "closed")
MESSAGE_ROLES = ("guest", "assistant", "staff", "system")
HOLD_STATUSES = ("active", "expired", "paid", "cancelled")
PAYMENT_OUTCOMES = ("success", "failed")
HANDOFF_STATUSES = ("waiting", "active", "closed", "timed_out")
EVENT_ACTORS = ("guest", "bot", "staff", "system")


def pg_enum(name: str, values: tuple[str, ...]) -> Enum:
    return Enum(*values, name=name)


RateRuleKind = pg_enum("rate_rule_kind", RATE_RULE_KINDS)
PolicyTopic = pg_enum("policy_topic", POLICY_TOPICS)
AddonUnit = pg_enum("addon_unit", ADDON_UNITS)
AdKind = pg_enum("ad_kind", AD_KINDS)
FaqScope = pg_enum("faq_scope", FAQ_SCOPES)
SessionMode = pg_enum("session_mode", SESSION_MODES)
SessionStatus = pg_enum("session_status", SESSION_STATUSES)
MessageRole = pg_enum("message_role", MESSAGE_ROLES)
HoldStatus = pg_enum("hold_status", HOLD_STATUSES)
PaymentOutcome = pg_enum("payment_outcome", PAYMENT_OUTCOMES)
HandoffStatus = pg_enum("handoff_status", HANDOFF_STATUSES)
EventActor = pg_enum("event_actor", EVENT_ACTORS)
