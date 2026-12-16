"""full-text index on document_chunks.content for keyword search

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-16

"""
from typing import Sequence, Union

from alembic import op

revision: str = '0003'
down_revision: Union[str, None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """GIN index on the same expression keyword search uses, so Postgres can use it."""
    op.execute(
        "CREATE INDEX ix_document_chunks_content_fts ON document_chunks "
        "USING gin (to_tsvector('english', content))")


def downgrade() -> None:
    """Drop the full-text index."""
    op.execute("DROP INDEX ix_document_chunks_content_fts")
