"""add wishlist_games, users.wishlist_fetched_at and the price columns of games

Revision ID: a3d7f1c85e92
Revises: f6b2d8e4a713
Create Date: 2026-11-19 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a3d7f1c85e92'
down_revision: Union[str, Sequence[str], None] = 'f6b2d8e4a713'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Nobody has a wishlist yet, so there is no data to move: one new table and three nullable columns (NULL = "never fetched" / "no price known").
    """
    op.create_table(
        'wishlist_games',
        sa.Column('steamid', sa.String(), nullable=False),
        sa.Column('appid', sa.Integer(), nullable=False),
        sa.Column('priority', sa.Integer(), nullable=False),
        sa.Column('date_added', sa.DateTime(), nullable=True),
        sa.Column('included_in_pick', sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.ForeignKeyConstraint(['steamid'], ['users.steamid']),
        sa.ForeignKeyConstraint(['appid'], ['games.appid']),
        sa.PrimaryKeyConstraint('steamid', 'appid'),
    )
    op.add_column('users', sa.Column('wishlist_fetched_at', sa.DateTime(), nullable=True))
    op.add_column('games', sa.Column('price_usd_cents', sa.Integer(), nullable=True))
    op.add_column('games', sa.Column('price_fetched_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema.

    The wishlist copy and its ticks are lost; both are one fetch away from coming back (the ticks reset to "ticked").
    The games themselves, and the names stored for wishlist-only games, are untouched.
    """
    op.drop_column('games', 'price_fetched_at')
    op.drop_column('games', 'price_usd_cents')
    op.drop_column('users', 'wishlist_fetched_at')
    op.drop_table('wishlist_games')
