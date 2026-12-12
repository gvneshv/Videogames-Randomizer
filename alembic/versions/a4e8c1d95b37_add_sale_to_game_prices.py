"""add sale to game prices

Revision ID: a4e8c1d95b37
Revises: d9f4b2a7c156
Create Date: 2026-12-12 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a4e8c1d95b37'
down_revision: Union[str, Sequence[str], None] = 'd9f4b2a7c156'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Three nullable columns on the shared `games` table: the price before the sale, the sale's percent and when the sale ends.
    NULL means "not on sale as far as we know", which is exactly what every stored price is until the next wishlist fetch,
    so nothing needs a backfill and the old rows keep showing their price as before.
    """
    op.add_column('games', sa.Column('price_original_usd_cents', sa.Integer(), nullable=True))
    op.add_column('games', sa.Column('price_discount_pct', sa.Integer(), nullable=True))
    op.add_column('games', sa.Column('price_discount_ends_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema.

    Drops the sale columns; the price itself (`price_usd_cents`) stays, still holding the sale price it was fetched with.
    """
    op.drop_column('games', 'price_discount_ends_at')
    op.drop_column('games', 'price_discount_pct')
    op.drop_column('games', 'price_original_usd_cents')
