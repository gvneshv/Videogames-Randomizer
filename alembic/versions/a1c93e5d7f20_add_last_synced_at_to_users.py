"""add last_synced_at to users

Revision ID: a1c93e5d7f20
Revises: e4b7c2a91d35
Create Date: 2026-10-06 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a1c93e5d7f20'
down_revision: Union[str, Sequence[str], None] = 'e4b7c2a91d35'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Nullable on purpose: NULL means "never fetched", which is exactly what existing users are, so their first fetch after the upgrade is allowed immediately.
    op.add_column('users', sa.Column('last_synced_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'last_synced_at')