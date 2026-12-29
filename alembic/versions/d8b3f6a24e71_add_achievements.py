"""add achievements (user_achievements, users.cooldown_hits)

Revision ID: d8b3f6a24e71
Revises: c7e4a9d15f28
Create Date: 2026-12-29 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd8b3f6a24e71'
down_revision: Union[str, Sequence[str], None] = 'c7e4a9d15f28'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Nobody has earned anything yet: the table starts empty and every counter at zero.
    The first visit after this runs awards whatever the person's library, wishlist, tallies and age already add up to
    (and shows the notices for them), which is intended.
    """
    op.add_column('users', sa.Column('cooldown_hits', sa.Integer(), server_default='0', nullable=False))
    op.create_table(
        'user_achievements',
        sa.Column('steamid', sa.String(), nullable=False),
        sa.Column('key', sa.String(length=32), nullable=False),
        sa.Column('tier', sa.Integer(), nullable=False),
        sa.Column('earned_at', sa.DateTime(), nullable=False),
        sa.Column('seen_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['steamid'], ['users.steamid']),
        sa.PrimaryKeyConstraint('steamid', 'key'),
    )


def downgrade() -> None:
    """Downgrade schema.

    Every earned achievement and the count of cooldown presses are lost; nothing else depends on them.
    """
    op.drop_table('user_achievements')
    op.drop_column('users', 'cooldown_hits')
