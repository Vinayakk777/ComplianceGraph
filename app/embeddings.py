from __future__ import annotations

from functools import lru_cache

from app.config import (
    EMBEDDING_DIM,
    EMBEDDING_MODEL,
    MODEL_CACHE_DIR,
    QUERY_PREFIX,
)


class EmbeddingModel:
    """Local text embedding model.

    The model is downloaded once into MODEL_CACHE_DIR and then reused. No
    document text is sent to a third-party inference API.
    """

    def __init__(self, model_name: str = EMBEDDING_MODEL) -> None:
        from fastembed import TextEmbedding

        self.model_name = model_name
        self.dimension = EMBEDDING_DIM
        MODEL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self._model = TextEmbedding(
            model_name=model_name,
            cache_dir=str(MODEL_CACHE_DIR),
        )

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = [list(map(float, vector)) for vector in self._model.embed(texts)]
        if vectors and len(vectors[0]) != self.dimension:
            raise RuntimeError(
                f"embedding dimension mismatch: expected {self.dimension}, "
                f"got {len(vectors[0])}"
            )
        return vectors

    def embed_query(self, text: str) -> list[float]:
        # BGE retrieval models recommend this instruction for short queries,
        # not for passages.
        return self.embed_passages([QUERY_PREFIX + text])[0]


@lru_cache(maxsize=1)
def get_embedding_model() -> EmbeddingModel:
    return EmbeddingModel()
