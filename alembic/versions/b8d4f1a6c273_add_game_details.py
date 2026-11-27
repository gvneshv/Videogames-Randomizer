"""add game_details and steam_tags (the data of the game card)

Revision ID: b8d4f1a6c273
Revises: a3d7f1c85e92
Create Date: 2026-11-27 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b8d4f1a6c273'
down_revision: Union[str, Sequence[str], None] = 'a3d7f1c85e92'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Two new shared tables, empty until someone opens a card; nothing existing changes.
    """
    op.create_table(
        'game_details',
        sa.Column('appid', sa.Integer(), nullable=False),
        sa.Column('short_description', sa.Text(), nullable=True),
        sa.Column('release_date', sa.DateTime(), nullable=True),
        sa.Column('windows', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column('mac', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column('linux', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column('deck_category', sa.Integer(), nullable=True),
        sa.Column('protondb_tier', sa.String(), nullable=True),
        sa.Column('screenshots', sa.JSON(), nullable=False),
        sa.Column('tag_ids', sa.JSON(), nullable=False),
        sa.Column('fetched_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['appid'], ['games.appid']),
        sa.PrimaryKeyConstraint('appid'),
    )
    op.create_table(
        'steam_tags',
        sa.Column('tagid', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.PrimaryKeyConstraint('tagid'),
    )


def downgrade() -> None:
    """Downgrade schema.

    Both tables are caches of what Steam and ProtonDB say, so dropping them loses nothing that a card opening does not fetch again.
    """
    op.drop_table('steam_tags')
    op.drop_table('game_details')