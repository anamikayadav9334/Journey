"""idle_in_transaction_session_timeout = 15s as a database default

Postgres aborts any transaction left idle > 15 s, so an abandoned transaction
(e.g. a client that vanished mid-write) can never keep row locks. A database-level
default survives the pool's RESET ALL and works through PgBouncer too.

Revision ID: 0002_idle_tx_timeout
Revises: f7cba68eb447
Create Date: 2026-11-25
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_idle_tx_timeout"
down_revision: str | None = "f7cba68eb447"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IDLE_IN_TX_TIMEOUT = "15s"


def upgrade() -> None:
    op.execute(
        "DO $$ BEGIN EXECUTE format("
        "'ALTER DATABASE %I SET idle_in_transaction_session_timeout = %L', "
        f"current_database(), '{IDLE_IN_TX_TIMEOUT}'); END $$;"
    )


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN EXECUTE format("
        "'ALTER DATABASE %I RESET idle_in_transaction_session_timeout', current_database()); "
        "END $$;"
    )
