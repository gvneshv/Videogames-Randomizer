"""add last_seen to users

Revision ID: b6e3a9d14c58
Revises: f2a8d6c1b349
Create Date: 2026-11-06 12:00:00.000000

"""
import datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b6e3a9d14c58'
down_revision: Union[str, Sequence[str], None] = 'f2a8d6c1b349'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('users', sa.Column('last_seen', sa.DateTime(), nullable=True))
    # Everyone who exists today counts as seen on the day of this migration, not on the (unknown) day they really last visited.
    # That is deliberate: the inactive-account purge measures from this column,
    # and starting every existing account from "now" means nobody can be judged inactive for a period they were never being measured over.
    # The first real value replaces it at their next visit.
    # Naive UTC, like every other timestamp in this schema (see app/db/models.py, `utcnow`).
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    users = sa.table('users', sa.column('last_seen', sa.DateTime()))
    op.execute(users.update().values(last_seen=now))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'last_seen')