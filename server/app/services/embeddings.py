"""Text embeddings for vector search.

The default backend is sentence-transformers with all-MiniLM-L6-v2 (384 dimensions), which runs
locally so no ticket text leaves the machine. It is an optional install (``pip install
".[embeddings]"``) because it pulls in PyTorch; the Docker image includes it.

``HashingEmbedder`` is a dependency-free stand-in: a normalised bag of hashed word and
character-trigram features. It knows nothing about meaning, but it is deterministic and fast,
so tests and the CI run use it, and it keeps the API usable where the model cannot be
downloaded. Phase 4's evaluation compares real models.
"""

import hashlib
import logging
import math
import re
from collections.abc import Sequence
from functools import lru_cache
from typing import Annotated, Any, Protocol

from fastapi import Depends

from app.core.config import get_settings
from app.db.models import EMBEDDING_DIM

logger = logging.getLogger(__name__)


class Embedder(Protocol):
    dimension: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one unit-length vector per text."""
        ...


class EmbeddingUnavailableError(RuntimeError):
    """The configured embedding backend cannot be loaded."""


_WORD = re.compile(r"[a-z0-9]+")


def _bucket(feature: str, dimension: int) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    return value % dimension, 1.0 if value >> 63 else -1.0


class HashingEmbedder:
    """Feature hashing over words and character trigrams. Deterministic, no model download."""

    def __init__(self, dimension: int = EMBEDDING_DIM) -> None:
        self.dimension = dimension

    def _embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        words = _WORD.findall(text.lower())
        features = list(words)
        for word in words:
            padded = f"#{word}#"
            features.extend(padded[i : i + 3] for i in range(len(padded) - 2))
        for feature in features:
            index, sign = _bucket(feature, self.dimension)
            vector[index] += sign
        norm = math.sqrt(sum(v * v for v in vector))
        if norm == 0:
            # An empty text still needs a valid vector; this one is orthogonal to most others.
            vector[0] = 1.0
            return vector
        return [v / norm for v in vector]

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]


class SentenceTransformerEmbedder:
    """all-MiniLM-L6-v2 by default. The model is loaded on first use, not at import."""

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self.dimension = EMBEDDING_DIM
        self._model: Any = None

    def _load(self) -> Any:
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:  # pragma: no cover - depends on the install
                raise EmbeddingUnavailableError(
                    'sentence-transformers is not installed: pip install ".[embeddings]", '
                    "or set EMBEDDING_BACKEND=hashing"
                ) from exc
            model = SentenceTransformer(self.model_name, device="cpu")
            dimension = model.get_sentence_embedding_dimension()
            if dimension != EMBEDDING_DIM:
                raise EmbeddingUnavailableError(
                    f"{self.model_name} produces {dimension}-dimensional vectors; the "
                    f"tickets.embedding column holds {EMBEDDING_DIM}"
                )
            self._model = model
        return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = self._load().encode(
            list(texts), normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False
        )
        return [[float(v) for v in row] for row in vectors]


@lru_cache
def get_embedder() -> Embedder:
    """The process-wide embedder (also a FastAPI dependency, overridden in tests)."""
    settings = get_settings()
    if settings.embedding_backend == "hashing":
        return HashingEmbedder()
    return SentenceTransformerEmbedder(settings.embedding_model)


def embed_one(embedder: Embedder, text: str) -> list[float]:
    return embedder.embed([text])[0]


EmbedderDep = Annotated[Embedder, Depends(get_embedder)]
