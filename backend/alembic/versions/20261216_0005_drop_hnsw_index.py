"""drop the HNSW index on document_chunks.embedding

HNSW searches nearest neighbours across all users first and applies the
user_id filter afterwards, so it can return none of the user's own chunks.
Per-user exact search (user_id index + sort by distance) is correct and fast
at household scale.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-16

"""
from typing import Sequence, Union

from alembic import op

revision: str = '0005'
down_revision: Union[str, None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Drop the approximate index; vector search becomes exact per user."""
    op.drop_index("ix_document_chunks_embedding_hnsw", table_name="document_chunks")


def downgrade() -> None:
    """Recreate the HNSW index."""
    op.execute("CREATE INDEX ix_document_chunks_embedding_hnsw ON document_chunks "
               "USING hnsw (embedding vector_cosine_ops)")
