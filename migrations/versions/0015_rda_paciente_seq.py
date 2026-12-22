"""Count the RDA-Paciente bundles the FHIR Store accepted

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-22

Backend audit 2026-12-22, be-22dic26-rda-no-refleja-una-alergia-revertida: the
id of an RDA-Paciente came from the patient and a hash of the background, so a
background that returned to an earlier state (an allergy added by mistake and
removed) got the id of an older document. The FHIR Store kept that one, and its
latest RDA-Paciente still had the allergy. patients.rda_paciente_seq is part of
the id and grows with every bundle accepted.

Adds a column with 0 in the existing rows: a first document keeps the id it had.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0015'
down_revision: Union[str, Sequence[str], None] = '0014'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('patients') as batch:
        batch.add_column(sa.Column(
            'rda_paciente_seq', sa.Integer(), nullable=False, server_default=sa.text('0'),
            comment=(
                "RDA-Paciente bundles the FHIR Store has accepted; part of the next "
                "one's id, so a background that returns to an earlier state is a new document"
            ),
        ))


def downgrade() -> None:
    with op.batch_alter_table('patients') as batch:
        batch.drop_column('rda_paciente_seq')
