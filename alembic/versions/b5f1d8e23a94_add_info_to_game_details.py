"""add info to game_details (developer, publisher, reviews and the store page's facts for the card)

Revision ID: b5f1d8e23a94
Revises: a4e8c1d95b37
Create Date: 2026-12-15 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b5f1d8e23a94'
down_revision: Union[str, Sequence[str], None] = 'a4e8c1d95b37'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    A nullable JSON column on the card cache.
    Every existing row is marked as fetched at the epoch, so the next card opening reads the game again and fills it instead of waiting out the week.
    """
    op.add_column('game_details', sa.Column('info', sa.JSON(), nullable=True))
    op.execute("UPDATE game_details SET fetched_at = '1970-01-01 00:00:00'")


def downgrade() -> None:
    """Downgrade schema.

    The column is a cache of what Steam says, so dropping it loses nothing that a card opening does not fetch again.
    """
    op.drop_column('game_details', 'info')
