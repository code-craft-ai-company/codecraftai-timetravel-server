"""Per-process remote control credential

Revision ID: 3c1d2e9a7b40
Revises: 71afa3096c71
Create Date: 2026-12-04 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3c1d2e9a7b40'
down_revision: Union[str, Sequence[str], None] = '71afa3096c71'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('registered_processes', schema=None) as batch_op:
        batch_op.add_column(sa.Column('control_credential', sa.String(length=256), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('registered_processes', schema=None) as batch_op:
        batch_op.drop_column('control_credential')
