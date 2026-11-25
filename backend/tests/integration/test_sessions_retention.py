"""Session guard (idle close, reopen, message limits) + retention purge."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.api.errors import ApiError
from app.models import Event, Message, Session
from app.services.retention import purge_old
from app.services.sessions import MSG_PER_10_MIN, SessionGuard


async def test_idle_sessions_close_and_reopen(clean_db):
    g = SessionGuard(clean_db, cap=1, idle_min=15)
    now = datetime.now(UTC)
    row = await g.create(ip="1.1.1.1", user_agent="t", now=now)
    with pytest.raises(ApiError) as e:  # cap of 1 reached
        await g.create(ip="1.1.1.2", user_agent="t", now=now)
    assert e.value.code == "DEMO_FULL"

    later = now + timedelta(minutes=16)
    assert await g.close_idle(later) == 1
    other = await g.create(ip="1.1.1.3", user_agent="t", now=later)  # room again
    with pytest.raises(ApiError):  # the old chat can't reopen while the demo is full
        await g.ensure_active(row.id, later)
    await g.close_idle(later + timedelta(minutes=16))
    reopened = await g.ensure_active(row.id, later + timedelta(minutes=17))
    assert reopened.status == "active" and other.id != row.id
    with pytest.raises(ApiError) as e:
        await g.ensure_active(uuid.uuid4(), later)
    assert e.value.code == "NOT_FOUND"


async def test_ip_is_hashed_never_stored_raw(clean_db):
    g = SessionGuard(clean_db, cap=5, idle_min=15, secret="s3cret")
    row = await g.create(ip="203.0.113.7", user_agent="t", now=datetime.now(UTC))
    async with clean_db() as s:
        stored = await s.get(Session, row.id)
    assert stored.ip_hash and "203.0.113.7" not in stored.ip_hash
    assert stored.guest_phone_masked == "+91 900XXXXX01"


def test_message_limits():
    g = SessionGuard(None, cap=5, idle_min=15)
    sid, now = uuid.uuid4(), datetime.now(UTC)
    for _ in range(MSG_PER_10_MIN):
        g.check_message(sid, "hi", now)
    with pytest.raises(ApiError) as e:
        g.check_message(sid, "hi", now)
    assert e.value.code == "RATE_LIMITED"
    g.check_message(sid, "hi", now + timedelta(minutes=11))  # window slides
    with pytest.raises(ApiError) as e:
        g.check_message(uuid.uuid4(), "x" * 1001, now)
    assert e.value.code == "VALIDATION"


async def test_retention_purges_only_old_rows(clean_db):
    now = datetime.now(UTC)
    g = SessionGuard(clean_db, cap=5, idle_min=15)
    sess = await g.create(ip="1.2.3.4", user_agent="t", now=now)
    async with clean_db() as s, s.begin():
        s.add_all(
            [
                Event(actor="system", type="error", ts=now - timedelta(days=31)),
                Event(actor="system", type="error", ts=now - timedelta(days=1)),
                Message(
                    session_id=sess.id,
                    role="guest",
                    text="old",
                    created_at=now - timedelta(days=40),
                ),
                Message(session_id=sess.id, role="guest", text="new", created_at=now),
            ]
        )
    out = await purge_old(clean_db, now, days=30)
    assert out == {"events": 1, "messages": 1}
    async with clean_db() as s:
        assert await s.scalar(select(func.count()).select_from(Message)) == 1
