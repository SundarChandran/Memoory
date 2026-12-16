"""RAG for "Ask": index document text, find relevant pieces, answer with citations.

Indexing (when a product is saved or a document is added):
  OCR text -> chunks (~800 chars) -> a header naming the product is added to
  each chunk -> embedded -> stored in document_chunks (pgvector).

Answering a question:
  1. Hybrid search over the user's chunks only:
     - vector search (meaning): pgvector cosine distance
     - keyword search (exact words like "INV-1042"): Postgres full-text search
     The two ranked lists are merged with Reciprocal Rank Fusion (RRF).
  2. Product facts (dates already calculated) are added as extra sources.
  3. Claude answers only from those sources and cites them as [S1], [S2].
  4. We keep only citations that point to sources we actually sent.
"""
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.embeddings import EmbeddingError, get_embedder
from app.llm import answer_question
from app.models import Document, DocumentChunk, DocType, Product

log = logging.getLogger("memoory.rag")

CHUNK_CHARS = 800          # ~200 tokens: small enough to be specific, big enough for context
RRF_K = 60                 # standard RRF constant; dampens the weight of top ranks
SNIPPET_CHARS = 200        # text shown under each source in the UI
ALL_FACTS_LIMIT = 20       # with up to this many products, all their facts go to the LLM
MATCHED_FACTS_LIMIT = 5    # otherwise, only products found by search or name

DOC_LABELS = {
    DocType.bill: "bill",
    DocType.warranty_card: "warranty card",
    DocType.guarantee_card: "guarantee slip",
    DocType.extended_warranty: "extended warranty",
    DocType.service_report: "service report",
    DocType.other: "document",
}


# ---------- indexing ----------

def chunk_text(text: str, max_chars: int = CHUNK_CHARS) -> list[str]:
    """Split document text into chunks of whole lines, each at most `max_chars`.

    Bills are line-based (one item or fact per line), so we never cut a line
    unless it is longer than a whole chunk. The last line of a chunk is
    repeated at the start of the next one (overlap), so a fact split across
    the boundary is still found.

    Args:
        text: OCR text.
        max_chars: Chunk size limit.

    Returns:
        The chunks, in order. Empty if the text is blank.
    """
    lines: list[str] = []
    for line in (raw.strip() for raw in text.splitlines()):
        lines.extend(line[i:i + max_chars] for i in range(0, len(line), max_chars))

    chunks: list[str] = []
    current: list[str] = []
    for line in lines:
        if current and len("\n".join([*current, line])) > max_chars:
            chunks.append("\n".join(current))
            last = current[-1]
            current = [last] if len(last) + 1 + len(line) <= max_chars else []
        current.append(line)
    if current:
        chunks.append("\n".join(current))
    return chunks


def chunk_header(product: Product, document: Document) -> str:
    """A short line naming the product and document type, put before each chunk.

    A guarantee slip often doesn't say "washing machine"; the header does, so
    a question about the washing machine still finds the slip.
    """
    brand = f" ({product.brand})" if product.brand else ""
    label = DOC_LABELS.get(document.doc_type, "document")
    return f"Product: {product.name}{brand}\nDocument: {label} ({document.filename})\n"


def index_document(db: Session, document: Document, product: Product) -> int:
    """(Re)build the search chunks of one document. Doesn't commit.

    Old chunks are deleted first, so calling it again (e.g. after the product
    is renamed) is safe.

    Returns:
        How many chunks were stored.

    Raises:
        EmbeddingError: The embedding model isn't available.
    """
    db.flush()  # write any pending chunks first, so the delete below sees them (no autoflush)
    db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document.id))
    pieces = chunk_text(document.ocr_text or "")
    if not pieces:
        return 0
    header = chunk_header(product, document)
    contents = [header + piece for piece in pieces]
    vectors = get_embedder().embed_documents(contents)
    for index, (content, vector) in enumerate(zip(contents, vectors, strict=True)):
        db.add(DocumentChunk(document_id=document.id, user_id=document.user_id,
                             chunk_index=index, content=content, embedding=vector))
    return len(contents)


def index_documents_safely(db: Session, documents: list[Document], product: Product) -> None:
    """Index documents after a save, without ever failing that save.

    If the model isn't available the product is still saved; the documents
    just aren't searchable by meaning yet (`python -m app.reindex` fixes it).
    """
    try:
        count = sum(index_document(db, doc, product) for doc in documents)
        db.commit()
        log.info("Indexed %d chunk(s) for product %s", count, product.id)
    except EmbeddingError as exc:
        db.rollback()
        log.warning("Not indexed (%s); run `python -m app.reindex` later", exc)


# ---------- search ----------

def keyword_terms(question: str) -> list[str]:
    """Lowercase words of 3+ letters/digits. Safe to put in a tsquery (no operators)."""
    return re.findall(r"[a-z0-9]{3,}", question.lower())


def vector_search(db: Session, user_id: uuid.UUID, vector: list[float], k: int) -> list[uuid.UUID]:
    """Ids of the user's k chunks closest in meaning to the question.

    Exact search: Postgres reads only this user's chunks (user_id index) and
    sorts them by cosine distance. No approximate (HNSW) index, see models.py.
    """
    return list(db.scalars(
        select(DocumentChunk.id).where(DocumentChunk.user_id == user_id)
        .order_by(DocumentChunk.embedding.cosine_distance(vector)).limit(k)))


def keyword_search(db: Session, user_id: uuid.UUID, question: str, k: int) -> list[uuid.UUID]:
    """Ids of the user's k chunks that best match the question's words.

    Uses Postgres full-text search: words are stemmed ("covered" ~ "cover")
    and any word may match (OR), ranked by ts_rank.
    """
    terms = keyword_terms(question)
    if not terms:
        return []
    tsvector = func.to_tsvector("english", DocumentChunk.content)
    tsquery = func.to_tsquery("english", " | ".join(terms))
    return list(db.scalars(
        select(DocumentChunk.id)
        .where(DocumentChunk.user_id == user_id, tsvector.op("@@")(tsquery))
        .order_by(func.ts_rank(tsvector, tsquery).desc()).limit(k)))


def reciprocal_rank_fusion(*rankings: list[uuid.UUID], k: int = RRF_K) -> list[uuid.UUID]:
    """Merge ranked lists: each item scores sum(1 / (k + rank)) over the lists.

    An item ranked well by both searches beats one ranked first by only one.
    No score tuning needed, because only ranks are used, not raw scores.
    """
    scores: dict[uuid.UUID, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=scores.__getitem__, reverse=True)


def search_chunks(db: Session, user_id: uuid.UUID, question: str,
                  k: int | None = None) -> list[DocumentChunk]:
    """Hybrid search: best k chunks of this user's documents for the question.

    If the embedding model isn't available, falls back to keywords only.
    """
    k = k or settings.rag_top_k
    rankings = [keyword_search(db, user_id, question, k * 2)]
    try:
        rankings.append(vector_search(db, user_id, get_embedder().embed_query(question), k * 2))
    except EmbeddingError as exc:
        log.warning("Vector search skipped: %s", exc)
    ids = reciprocal_rank_fusion(*rankings)[:k]
    if not ids:
        return []
    chunks = db.scalars(
        select(DocumentChunk).where(DocumentChunk.id.in_(ids))
        .options(selectinload(DocumentChunk.document).selectinload(Document.product))).all()
    by_id = {chunk.id: chunk for chunk in chunks}
    return [by_id[i] for i in ids if i in by_id]


def related_products(db: Session, user_id: uuid.UUID, question: str,
                     chunks: list[DocumentChunk]) -> list[Product]:
    """Products whose facts should go to the LLM.

    A household has few products, so if there are at most ALL_FACTS_LIMIT we
    send all of them (this answers "what expires this month?"). Otherwise:
    the products of the found chunks plus products whose name or brand
    contains a word of the question.
    """
    owned = select(Product).where(Product.user_id == user_id)
    if db.scalar(select(func.count()).select_from(owned.subquery())) <= ALL_FACTS_LIMIT:
        return list(db.scalars(owned.order_by(Product.created_at)))

    products: dict[uuid.UUID, Product] = {}
    for chunk in chunks:
        if chunk.document.product is not None:
            products.setdefault(chunk.document.product.id, chunk.document.product)
    words = [w for w in keyword_terms(question) if len(w) >= 4]
    if words:
        conditions = [col.ilike(f"%{w}%") for w in words for col in (Product.name, Product.brand)]
        for product in db.scalars(owned.where(or_(*conditions)).limit(MATCHED_FACTS_LIMIT)):
            products.setdefault(product.id, product)
    return list(products.values())[:MATCHED_FACTS_LIMIT + len(chunks)]


COVER_LABELS = {"warranty": "warranty", "guarantee": "guarantee",
                "extended_warranty": "extended warranty", "part": "part cover",
                "insurance": "insurance", "amc": "AMC (maintenance contract)"}


def cover_text(cover) -> str:
    """One cover in words, e.g. "Compressor part cover, 10 years, ends 2035-11-02"."""
    label = COVER_LABELS[cover.kind.value]
    parts = [f"{cover.name} {label}" if cover.name else label]
    if cover.years is not None:
        parts.append(f"{cover.years} years")
    parts.append(f"ends {cover.end_date or 'unknown'}")
    if cover.provider:
        parts.append(f"by {cover.provider}")
    if cover.policy_number:
        parts.append(f"policy {cover.policy_number}")
    if cover.premium is not None:
        parts.append(f"premium ₹{cover.premium}")
    return ", ".join(parts)


def product_facts(product: Product) -> str:
    """One line of facts about a product, with end dates already calculated."""
    def show(value, unit=""):
        return f"{value}{unit}" if value is not None else "unknown"

    cover = [f"cover: {cover_text(c)}" for c in product.covers] or ["cover: none recorded"]
    page = {"active": "Active", "warranty_expired": "Archive (cover ended)",
            "replaced": "Replaced"}[product.status.value]
    parts = [
        f"Product facts: {product.name}",
        f"brand: {show(product.brand)}", f"model: {show(product.model)}",
        f"bought: {show(product.purchase_date)} at {show(product.store)}",
        f"cost: {'₹' + str(product.cost) if product.cost is not None else 'unknown'}",
        f"invoice: {show(product.invoice_number)}", *cover,
        f"status: {page}",
    ]
    if product.lifespan_exceeded:
        parts.append("past its expected safe lifespan")
    return " | ".join(parts)


# ---------- answering ----------

@dataclass
class Source:
    """One numbered source given to the LLM (and shown to the user if cited)."""
    id: str                          # "S1"
    kind: str                        # "document" or "product"
    text: str                        # what the LLM reads
    product_id: uuid.UUID | None
    product_name: str | None
    document_id: uuid.UUID | None = None
    filename: str | None = None

    @property
    def snippet(self) -> str:
        """Short text for the UI: the chunk without its header, or the facts line."""
        body = self.text.split("\n", 2)[-1] if self.kind == "document" else self.text
        return body[:SNIPPET_CHARS]


@dataclass
class AskResult:
    """The answer to a question, with only the sources it actually cites."""
    answer: str
    found: bool
    sources: list[Source] = field(default_factory=list)


NOT_FOUND = "I couldn't find anything about that in your documents yet."
CITATION = re.compile(r"\[(S\d+)\]")


def build_sources(chunks: list[DocumentChunk], products: list[Product]) -> list[Source]:
    """Number the chunks and product facts as S1, S2, ... for the LLM."""
    sources = []
    for chunk in chunks:
        product = chunk.document.product
        sources.append(Source(
            id=f"S{len(sources) + 1}", kind="document", text=chunk.content,
            product_id=product.id if product else None,
            product_name=product.name if product else None,
            document_id=chunk.document_id, filename=chunk.document.filename))
    for product in products:
        sources.append(Source(id=f"S{len(sources) + 1}", kind="product",
                              text=product_facts(product), product_id=product.id,
                              product_name=product.name))
    return sources


def ask(db: Session, user_id: uuid.UUID, question: str) -> AskResult:
    """Answer a question about the user's purchases, citing their documents.

    Raises:
        LLMError: The LLM couldn't be used (the API turns it into a 503).
    """
    chunks = search_chunks(db, user_id, question)
    sources = build_sources(chunks, related_products(db, user_id, question, chunks))
    if not sources:
        return AskResult(NOT_FOUND, found=False)  # nothing to read: skip the LLM call

    today = datetime.now(UTC).date().isoformat()
    llm = answer_question(question, [(s.id, s.text) for s in sources], today)

    # Trust only citations of sources we sent; drop invented ones like [S99].
    valid = {s.id for s in sources}
    answer = CITATION.sub(lambda m: m.group(0) if m.group(1) in valid else "", llm.answer).strip()
    if not llm.found:
        return AskResult(answer or NOT_FOUND, found=False)
    cited = set(CITATION.findall(answer)) | (set(llm.source_ids) & valid)
    return AskResult(answer, found=True, sources=[s for s in sources if s.id in cited])
