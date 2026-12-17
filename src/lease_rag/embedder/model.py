"""The real encoder: a sentence-transformers model from local files, CPU only, offline.

Only the embedder image installs torch and sentence-transformers; nothing else imports this
module (tests/unit/test_embedder_isolation.py).
"""

from collections.abc import Sequence
from pathlib import Path

from lease_rag.embedder.app import Kind


class SentenceTransformerEncoder:
    def __init__(self, model_dir: Path, name: str, query_prefix: str, passage_prefix: str) -> None:
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(str(model_dir), device="cpu", local_files_only=True)
        self._prefix = {"query": query_prefix, "passage": passage_prefix}
        self.name = name
        dimension = self._model.get_sentence_embedding_dimension()
        if not isinstance(dimension, int):
            msg = "the model does not report a fixed dimension"
            raise TypeError(msg)
        self.dimension: int = dimension

    def encode(self, kind: Kind, texts: Sequence[str]) -> list[list[float]]:
        prefix = self._prefix[kind]
        vectors = self._model.encode(
            [prefix + text for text in texts],
            batch_size=32,
            normalize_embeddings=True,
            convert_to_numpy=True,
        )
        return [[float(value) for value in vector] for vector in vectors]
