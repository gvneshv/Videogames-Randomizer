"""add account_id_encrypted to users

Revision ID: f2a8d6c1b349
Revises: c5d1e8a47b02
Create Date: 2026-10-27 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f2a8d6c1b349'
down_revision: Union[str, Sequence[str], None] = 'c5d1e8a47b02'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Nullable on purpose, and no backfill here: the IDs are encrypted with a key from the app's settings,
    # and a migration should not depend on it. Every user gets theirs at their next sign-in (crud.ensure_account_id).
    op.add_column('users', sa.Column('account_id_encrypted', sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'account_id_encrypted')
