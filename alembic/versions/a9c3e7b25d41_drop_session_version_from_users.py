"""drop session_version from users

Revision ID: a9c3e7b25d41
Revises: d7a2f5c9e813
Create Date: 2026-11-11 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a9c3e7b25d41'
down_revision: Union[str, Sequence[str], None] = 'd7a2f5c9e813'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.

    Since d7a2f5c9e813 a login cookie is accepted only while its `user_sessions` row exists, and "Log out on all devices" deletes all of a user's rows,
    so the per-user counter that used to do that job decides nothing any more.
    Nobody is signed out by this migration: cookies carry the id of their row, and the rows stay.
    """
    op.drop_column('users', 'session_version')


def downgrade() -> None:
    """Downgrade schema.

    The counter comes back at 0 for everyone (its old values are gone), which is what a fresh account has.
    The code of that older version also needs the cookie to carry the counter ("sv"), which this version's cookies do not,
    so after going back to it everyone signs in once more.
    """
    op.add_column('users', sa.Column('session_version', sa.Integer(), server_default='0', nullable=False))
