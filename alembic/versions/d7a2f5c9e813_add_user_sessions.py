"""add user_sessions

Revision ID: d7a2f5c9e813
Revises: b6e3a9d14c58
Create Date: 2026-11-10 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd7a2f5c9e813'
down_revision: Union[str, Sequence[str], None] = 'b6e3a9d14c58'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    The table starts empty, and a login cookie is accepted only while a row with its session id exists,
    so every cookie issued before this migration stops working: everyone signs in once more.
    That is intended (and costs nothing before the first public release).
    """
    op.create_table(
        'user_sessions',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('steamid', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('last_used', sa.DateTime(), nullable=False),
        sa.Column('device', sa.String(), nullable=False),
        sa.ForeignKeyConstraint(['steamid'], ['users.steamid']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_user_sessions_steamid'), 'user_sessions', ['steamid'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_user_sessions_steamid'), table_name='user_sessions')
    op.drop_table('user_sessions')
