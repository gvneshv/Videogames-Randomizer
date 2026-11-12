"""add use_wallpaper to users

Revision ID: c4f8a2d96b17
Revises: a9c3e7b25d41
Create Date: 2026-11-12 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c4f8a2d96b17'
down_revision: Union[str, Sequence[str], None] = 'a9c3e7b25d41'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Everybody starts on the default background: nobody has a wallpaper yet, and the flag only matters once one exists.
    """
    op.add_column('users', sa.Column('use_wallpaper', sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade() -> None:
    """Downgrade schema.

    The wallpaper FILES stay on disk (they are not in the database); only the choice between them and the default is lost.
    """
    op.drop_column('users', 'use_wallpaper')
