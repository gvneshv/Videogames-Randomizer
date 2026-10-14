"""add session_version to users

Revision ID: c5d1e8a47b02
Revises: a1c93e5d7f20
Create Date: 2026-10-10 11:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c5d1e8a47b02'
down_revision: Union[str, Sequence[str], None] = 'a1c93e5d7f20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # NOT NULL with a server default so the column can be added to a table that already has rows:
    # every existing user starts at version 0, which is also what cookies issued before this migration are read as.
    op.add_column('users', sa.Column('session_version', sa.Integer(), server_default='0', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'session_version')