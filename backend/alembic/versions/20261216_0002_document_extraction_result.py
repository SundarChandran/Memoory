"""document extraction result

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-16 10:26:15.101211

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '0002'
down_revision: Union[str, None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add documents.extracted (LLM result awaiting review) and documents.error."""
    op.add_column('documents', sa.Column('extracted', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column('documents', sa.Column('error', sa.Text(), nullable=True))


def downgrade() -> None:
    """Remove the two columns again."""
    op.drop_column('documents', 'error')
    op.drop_column('documents', 'extracted')
