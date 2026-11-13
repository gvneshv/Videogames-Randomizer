"""add terms_accepted_at to users

Revision ID: d3b9e1a47c28
Revises: c4f8a2d96b17
Create Date: 2026-11-13 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd3b9e1a47c28'
down_revision: Union[str, Sequence[str], None] = 'c4f8a2d96b17'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Nullable and NOT back-filled: nobody who signed up before the checkbox existed accepted anything through it,
    so their value stays empty until they sign in again and tick the box.
    Inventing a date for them would be recording an agreement that was never made.
    """
    op.add_column('users', sa.Column('terms_accepted_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'terms_accepted_at')
