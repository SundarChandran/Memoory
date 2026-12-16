"""Rebuild search chunks for saved documents.

Usage (inside Docker):
    docker compose exec backend python -m app.reindex          # only documents without chunks
    docker compose exec backend python -m app.reindex --all    # everything (e.g. after a model change)

Needed once for products saved before RAG existed, or if the model wasn't
available when a product was saved.
"""
import argparse

from sqlalchemy import exists, select

from app.db import SessionLocal
from app.models import Document, DocumentChunk
from app.rag import index_document


def reindex(all_documents: bool = False) -> tuple[int, int]:
    """Index saved documents (linked to a product and with OCR text).

    Args:
        all_documents: Rebuild every document, not only those without chunks.

    Returns:
        (documents indexed, chunks stored).
    """
    query = select(Document).where(Document.product_id.is_not(None),
                                   Document.ocr_text.is_not(None))
    if not all_documents:
        query = query.where(~exists().where(DocumentChunk.document_id == Document.id))
    docs = chunks = 0
    with SessionLocal() as db:
        for document in db.scalars(query).all():
            chunks += index_document(db, document, document.product)
            docs += 1
            db.commit()  # one commit per document: progress is kept if it stops halfway
    return docs, chunks


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--all", action="store_true", help="rebuild every document")
    documents, stored = reindex(parser.parse_args().all)
    print(f"Indexed {documents} document(s), {stored} chunk(s).")
