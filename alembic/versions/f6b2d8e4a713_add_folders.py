"""add folders and folder_games

Revision ID: f6b2d8e4a713
Revises: e5a1c7d93b46
Create Date: 2026-11-18 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f6b2d8e4a713'
down_revision: Union[str, Sequence[str], None] = 'e5a1c7d93b46'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Two new tables and nothing else is touched: nobody has a folder yet, so there is no data to move.
    `folder_games` points at `user_games` (steamid + appid) so that a folder can only hold a game its owner has.
    """
    op.create_table(
        'folders',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('steamid', sa.String(), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['steamid'], ['users.steamid']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('steamid', 'name', name='uq_folders_steamid_name'),
    )
    op.create_index(op.f('ix_folders_steamid'), 'folders', ['steamid'], unique=False)
    op.create_table(
        'folder_games',
        sa.Column('folder_id', sa.Integer(), nullable=False),
        sa.Column('appid', sa.Integer(), nullable=False),
        sa.Column('steamid', sa.String(), nullable=False),
        sa.Column('added_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['folder_id'], ['folders.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['steamid', 'appid'], ['user_games.steamid', 'user_games.appid']),
        sa.PrimaryKeyConstraint('folder_id', 'appid'),
    )
    op.create_index(op.f('ix_folder_games_steamid'), 'folder_games', ['steamid'], unique=False)


def downgrade() -> None:
    """Downgrade schema.

    The folders and what is in them are lost: that is the only record of them.
    The games themselves are untouched.
    """
    op.drop_index(op.f('ix_folder_games_steamid'), table_name='folder_games')
    op.drop_table('folder_games')
    op.drop_index(op.f('ix_folders_steamid'), table_name='folders')
    op.drop_table('folders')