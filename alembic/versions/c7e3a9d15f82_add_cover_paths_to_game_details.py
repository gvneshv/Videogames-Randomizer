"""add cover_paths to game_details (where Steam says a game's cover images are)

Revision ID: c7e3a9d15f82
Revises: b8d4f1a6c273
Create Date: 2026-12-02 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c7e3a9d15f82'
down_revision: Union[str, Sequence[str], None] = 'b8d4f1a6c273'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    A new JSON list on the card cache, empty for every existing row.
    An empty list cannot be told from "Steam named no covers", so every existing row is marked as fetched at the epoch:
    the next card opening finds it older than the cache allows and asks Steam again, which fills the list.
    """
    op.add_column('game_details', sa.Column('cover_paths', sa.JSON(), nullable=False, server_default='[]'))
    op.execute("UPDATE game_details SET fetched_at = '1970-01-01 00:00:00'")


def downgrade() -> None:
    """Downgrade schema.

    The column is a cache of what Steam says, so dropping it loses nothing that a card opening does not fetch again.
    """
    op.drop_column('game_details', 'cover_paths')