"""Ledger of the corrections to a patient's identity

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-22

Backend audit 2026-12-22, be-22dic26-identidad-no-se-puede-corregir: /sync never
changes a stored identity, and there was no other way to correct a wrong name,
birth date, sex or document. An org_admin now can, and each correction leaves a
row here: who, when, why, and the identity before and after.

A new table; no existing row changes. Downgrading drops the ledger.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0016'
down_revision: Union[str, Sequence[str], None] = '0015'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'patient_identity_corrections',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('patient_id', sa.String(), nullable=False,
                  comment='Server id of the patient whose identity was corrected'),
        sa.Column('actor_id', sa.String(), nullable=False,
                  comment='Authenticated org_admin who made the correction'),
        sa.Column('organization_id', sa.String(), nullable=False,
                  comment='Organization of the actor at the time of the correction'),
        sa.Column('reason', sa.String(), nullable=False,
                  comment='Why the identity was corrected'),
        sa.Column('previous', sa.JSON(), nullable=False,
                  comment='Identity fields of patientInfo before the correction'),
        sa.Column('corrected', sa.JSON(), nullable=False,
                  comment='Identity fields of patientInfo after the correction'),
        sa.Column('record_version', sa.Integer(), nullable=False,
                  comment='record_version the correction produced'),
        sa.Column('corrected_at', sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False,
                  comment='Server time of the correction'),
        sa.ForeignKeyConstraint(['actor_id'], ['users.id']),
        sa.ForeignKeyConstraint(['organization_id'], ['organizations.id']),
        sa.ForeignKeyConstraint(['patient_id'], ['patients.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    for column in ('actor_id', 'corrected_at', 'id', 'organization_id', 'patient_id'):
        op.create_index(
            op.f(f'ix_patient_identity_corrections_{column}'),
            'patient_identity_corrections', [column], unique=False,
        )


def downgrade() -> None:
    op.drop_table('patient_identity_corrections')
