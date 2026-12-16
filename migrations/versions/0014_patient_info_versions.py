"""Remember when each part of patientInfo last changed

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-03

Backend audit 2026-11-30, x-30nov26-copia-antigua-revierte-signos-vitales: an
offline copy based on an older recordVersion took patientInfo back whole, so a
newer weight or arm circumference (muac) recorded by another device returned to
its old value. patients.patient_info_versions holds, for each group of
patientInfo, the record_version at which it last changed: a copy based on an
older version keeps the server's value of a group changed since.

Adds a nullable column. Existing rows start without it: their groups count as
unchanged since version 0, so they behave as before until they change.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0014'
down_revision: Union[str, Sequence[str], None] = '0013'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('patients') as batch:
        batch.add_column(sa.Column(
            'patient_info_versions', sa.JSON(), nullable=True,
            comment=(
                "record_version at which each group of patientInfo (weight, muac, "
                "address…) last changed; a copy based on an older version does not "
                "take it back"
            ),
        ))


def downgrade() -> None:
    with op.batch_alter_table('patients') as batch:
        batch.drop_column('patient_info_versions')
