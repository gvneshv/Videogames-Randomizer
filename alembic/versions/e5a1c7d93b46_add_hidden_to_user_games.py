"""add hidden to user_games

Revision ID: e5a1c7d93b46
Revises: d3b9e1a47c28
Create Date: 2026-11-16 22:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e5a1c7d93b46'
down_revision: Union[str, Sequence[str], None] = 'd3b9e1a47c28'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Every existing game starts visible: nobody has hidden anything yet.
    """
    op.add_column('user_games', sa.Column('hidden', sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade() -> None:
    """Downgrade schema.

    Games that were hidden become visible again (the column is the only record of it), which is the safe direction: nothing is lost, only shown.
    """
    op.drop_column('user_games', 'hidden')
