"""Turns item text into normalized embedding vectors."""
from __future__ import annotations

import base64
import hashlib
import re
from functools import lru_cache

import numpy as np

DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"  # 384 numbers per item, good quality, runs fine on a laptop CPU


def embed_texts(texts: list[str], model_name: str = DEFAULT_MODEL, batch_size: int = 64) -> np.ndarray:
    """Returns an (n, d) float32 array with every row normalized to length 1."""
    if model_name == "fake":
        return fake_embeddings(texts)
    vectors = _load_model(model_name).encode(texts, batch_size=batch_size, normalize_embeddings=True,
                                            show_progress_bar=True, convert_to_numpy=True)
    return vectors.astype(np.float32)


@lru_cache(maxsize=2)
def _load_model(model_name: str):
    from sentence_transformers import SentenceTransformer  # imported here so tests don't need it

    return SentenceTransformer(model_name)


def fake_embeddings(texts: list[str], dims: int = 64) -> np.ndarray:
    """A tiny word-hashing "model" for tests and dry runs: texts that share
    words end up similar. Not useful for real recommendations."""
    vectors = np.zeros((len(texts), dims), dtype=np.float32)
    for row, text in enumerate(texts):
        for word in re.findall(r"[a-z]{3,}", text.lower()):
            digest = hashlib.md5(word.encode()).digest()
            vectors[row, digest[0] % dims] += 1.0 if digest[1] % 2 else -1.0
    return normalize(vectors)


def normalize(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (vectors / norms).astype(np.float32)


def reduce_dimensions(vectors: np.ndarray, dims: int) -> np.ndarray:
    """PCA down to `dims` numbers per item (smaller catalog file, slight quality cost)."""
    if dims >= vectors.shape[1]:
        return vectors
    centered = vectors - vectors.mean(axis=0, keepdims=True)
    _, _, components = np.linalg.svd(centered, full_matrices=False)
    return normalize(centered @ components[:dims].T)


def center(vectors: np.ndarray) -> np.ndarray:
    """Removes the average direction, which makes cosine similarity more discerning
    (raw sentence embeddings all point roughly the same way)."""
    return normalize(vectors - vectors.mean(axis=0, keepdims=True))


def pack(vector: np.ndarray) -> str:
    """Normalized vector -> base64 of signed bytes (value x 127). About 5x smaller than
    a JSON number list; the Swift Embedding decodes it."""
    quantized = np.clip(np.round(vector * 127), -127, 127).astype(np.int8)
    return base64.b64encode(quantized.tobytes()).decode("ascii")


def unpack(packed: str) -> np.ndarray:
    values = np.frombuffer(base64.b64decode(packed), dtype=np.int8).astype(np.float32) / 127
    return normalize(values[None, :])[0]
