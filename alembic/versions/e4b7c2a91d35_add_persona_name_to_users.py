"""add persona_name to users

Revision ID: e4b7c2a91d35
Revises: 3d50fcf7c576
Create Date: 2026-10-01 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e4b7c2a91d35'
down_revision: Union[str, Sequence[str], None] = '3d50fcf7c576'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Nullable on purpose: existing users have no name until their next login or library refresh.
    op.add_column('users', sa.Column('persona_name', sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'persona_name')