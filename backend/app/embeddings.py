"""Text embeddings: turn text into a 384-number vector for similarity search.

Model: BAAI/bge-small-en-v1.5, run locally with fastembed (ONNX Runtime on
CPU, no PyTorch). Free, no API calls, and bill text never leaves the server.
The quantized model is about 67 MB and is baked into the Docker image.

Texts with similar meaning get vectors pointing in similar directions, so
"washing machine motor" can find "motor covered for 10 years" even though
the words differ. pgvector compares them with cosine distance.
"""
import logging
import threading
from typing import Protocol

from app.config import settings

log = logging.getLogger("memoory.embeddings")

# BGE models want this instruction in front of short search queries (not documents).
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class EmbeddingError(Exception):
    """The embedding model couldn't be loaded or run."""


class Embedder(Protocol):
    """Anything that can embed text. Tests use a small fake one."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed stored text (document chunks)."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """Embed a user's question."""
        ...


class FastEmbedder:
    """bge-small via fastembed. Loading takes a second or two, so we keep one."""

    def __init__(self, model_name: str, cache_dir: str | None):
        """Load the model from `cache_dir`, downloading it if it isn't there.

        Raises:
            EmbeddingError: The model can't be downloaded or loaded.
        """
        try:
            from fastembed import TextEmbedding  # imported here: loads ONNX Runtime
            self._model = TextEmbedding(model_name=model_name, cache_dir=cache_dir)
        except Exception as exc:  # noqa: BLE001 - any failure means "search model unavailable"
            raise EmbeddingError(f"Could not load the embedding model {model_name}") from exc

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed several texts at once (batched, faster than one by one)."""
        return [vector.tolist() for vector in self._model.embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        """Embed a question, with BGE's query instruction in front."""
        return self.embed_documents([QUERY_PREFIX + text])[0]


_embedder: Embedder | None = None
_lock = threading.Lock()


def get_embedder() -> Embedder:
    """Return the shared embedder, loading the model on first use.

    The lock stops two requests from loading the model at the same time.

    Raises:
        EmbeddingError: The model can't be loaded.
    """
    global _embedder
    if _embedder is None:
        with _lock:
            if _embedder is None:
                _embedder = FastEmbedder(settings.embedding_model, settings.model_cache_dir)
    return _embedder


def warm_up() -> None:
    """Load the model in the background at startup, so the first search isn't slow."""
    try:
        get_embedder()
        log.info("Embedding model ready")
    except EmbeddingError as exc:
        log.warning("%s; search will use keywords only until it loads", exc)
