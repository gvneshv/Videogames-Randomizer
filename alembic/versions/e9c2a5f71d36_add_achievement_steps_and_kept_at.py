"""add achievement steps (user_achievement_steps) and user_games.kept_at

Revision ID: e9c2a5f71d36
Revises: d8b3f6a24e71
Create Date: 2026-12-29 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e9c2a5f71d36'
down_revision: Union[str, Sequence[str], None] = 'd8b3f6a24e71'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    The earlier steps of badges that are already held are filled in: one row per step up to the held one, all dated with the date the table kept for the current step.
    That date is the best we know, and for steps reached in one go (the usual case on the first visit) it is also the true one.
    `kept_at` starts empty: a game completed before this ran is not remembered as a kept promise, so it cannot become a betrayal.
    """
    op.add_column('user_games', sa.Column('kept_at', sa.DateTime(), nullable=True))
    steps = op.create_table(
        'user_achievement_steps',
        sa.Column('steamid', sa.String(), nullable=False),
        sa.Column('key', sa.String(length=32), nullable=False),
        sa.Column('tier', sa.Integer(), nullable=False),
        sa.Column('earned_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['steamid'], ['users.steamid']),
        sa.PrimaryKeyConstraint('steamid', 'key', 'tier'),
    )
    held = sa.table(
        'user_achievements',
        sa.column('steamid', sa.String()),
        sa.column('key', sa.String()),
        sa.column('tier', sa.Integer()),
        sa.column('earned_at', sa.DateTime()),
    )
    rows = op.get_bind().execute(sa.select(held.c.steamid, held.c.key, held.c.tier, held.c.earned_at)).all()
    backfill = [
        {'steamid': row.steamid, 'key': row.key, 'tier': tier, 'earned_at': row.earned_at}
        for row in rows
        for tier in range(1, row.tier + 1)
    ]
    if backfill:
        op.bulk_insert(steps, backfill)


def downgrade() -> None:
    """Downgrade schema.

    The dates of earlier steps and the memory of which completions were kept promises are lost; the badges themselves stay.
    """
    op.drop_table('user_achievement_steps')
    op.drop_column('user_games', 'kept_at')
