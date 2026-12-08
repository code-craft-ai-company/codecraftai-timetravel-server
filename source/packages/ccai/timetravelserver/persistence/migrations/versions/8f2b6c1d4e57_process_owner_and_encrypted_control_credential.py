"""Process owner credential and encrypted control credential

Revision ID: 8f2b6c1d4e57
Revises: 3c1d2e9a7b40
Create Date: 2026-12-07 00:00:00.000000

MYT-288 / decision D78:

* ``owner_credential_id``: the pod credential that registered the process.  Existing rows get
  ``NULL`` (no owner): the first credential that re-registers, heartbeats or unregisters such a
  row claims it (see ``registration.service.claim_or_refuse_process``).
* ``control_credential`` is widened to 1024 characters for its encrypted form
  (``enc:v1:<fernet token>`` of an instance credential of up to 512 characters).

This migration changes the schema only and needs no key: the existing plaintext control
credentials are encrypted by the server at its next startup with
``TIMETRAVEL_CONTROL_CREDENTIAL_KEY`` (``persistence.control_credential_protection``), so
``alembic upgrade`` works without any server configuration.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8f2b6c1d4e57'
down_revision: Union[str, Sequence[str], None] = '3c1d2e9a7b40'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('registered_processes', schema=None) as batch_op:
        batch_op.add_column(sa.Column('owner_credential_id', sa.Uuid(), nullable=True))
        batch_op.create_index(batch_op.f('ix_registered_processes_owner_credential_id'), ['owner_credential_id'],
                              unique=False)
        batch_op.alter_column('control_credential', existing_type=sa.String(length=256),
                              type_=sa.String(length=1024), existing_nullable=True)


def downgrade() -> None:
    """
        Downgrade schema.

        A server older than 1.5.0 can not decrypt the encrypted control credentials (and they
        may not fit the old column), so they are cleared; pods register again to restore them.
    """
    op.execute("UPDATE registered_processes SET control_credential = NULL WHERE control_credential LIKE 'enc:v1:%'")
    with op.batch_alter_table('registered_processes', schema=None) as batch_op:
        batch_op.alter_column('control_credential', existing_type=sa.String(length=1024),
                              type_=sa.String(length=256), existing_nullable=True)
        batch_op.drop_index(batch_op.f('ix_registered_processes_owner_credential_id'))
        batch_op.drop_column('owner_credential_id')
