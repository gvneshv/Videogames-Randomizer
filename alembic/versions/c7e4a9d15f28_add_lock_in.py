"""add lock-in (user_games.locked_at, users.promises_kept, users.promises_broken)

Revision ID: c7e4a9d15f28
Revises: b5f1d8e23a94
Create Date: 2026-12-17 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c7e4a9d15f28'
down_revision: Union[str, Sequence[str], None] = 'b5f1d8e23a94'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Nobody has locked themselves in yet: `locked_at` is NULL everywhere and both tallies start at zero.
    """
    op.add_column('user_games', sa.Column('locked_at', sa.DateTime(), nullable=True))
    op.add_column('users', sa.Column('promises_kept', sa.Integer(), server_default='0', nullable=False))
    op.add_column('users', sa.Column('promises_broken', sa.Integer(), server_default='0', nullable=False))


def downgrade() -> None:
    """Downgrade schema.

    The lock-ins and both tallies are lost; nothing else depends on them.
    """
    op.drop_column('users', 'promises_broken')
    op.drop_column('users', 'promises_kept')
    op.drop_column('user_games', 'locked_at')
