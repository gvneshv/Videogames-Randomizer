"""add game_content_flags (DoesTheDogDie vote counts per game and topic)

Revision ID: d9f4b2a7c156
Revises: c7e3a9d15f82
Create Date: 2026-12-02 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd9f4b2a7c156'
down_revision: Union[str, Sequence[str], None] = 'c7e3a9d15f82'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    A new shared table, empty until somebody presses the card's check button.
    Nothing to backfill.
    """
    op.create_table(
        'game_content_flags',
        sa.Column('appid', sa.Integer(), nullable=False),
        sa.Column('topic_id', sa.Integer(), nullable=False),
        sa.Column('yes', sa.Integer(), nullable=False),
        sa.Column('no', sa.Integer(), nullable=False),
        sa.Column('ddd_item_id', sa.Integer(), nullable=True),
        sa.Column('fetched_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['appid'], ['games.appid']),
        sa.PrimaryKeyConstraint('appid', 'topic_id'),
    )


def downgrade() -> None:
    """Downgrade schema.

    The table is a time-limited copy of what DoesTheDogDie says, so dropping it loses nothing that the button does not fetch again.
    """
    op.drop_table('game_content_flags')
