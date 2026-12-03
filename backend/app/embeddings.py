"""Text embeddings: BAAI/bge-small-en-v1.5 (384 dimensions), run locally on the CPU with fastembed.

The worker embeds a video's chunks (transcript, frames, summary); the api embeds search queries.
Both must use the same model, so it is defined once here. The model (~130 MB) is downloaded
on first use into the work volume, which both containers mount.
"""

import threading
from collections.abc import Iterable
from pathlib import Path

from app.config import settings

MODEL = "BAAI/bge-small-en-v1.5"
# bge models match short queries to passages better with this instruction in front of the
# query (passages are embedded as they are).
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

_model = None
_lock = threading.Lock()


def model(threads: int = 2):
    global _model
    with _lock:
        if _model is None:
            from fastembed import TextEmbedding

            _model = TextEmbedding(MODEL, cache_dir=str(Path(settings.work_dir) / ".models"), threads=threads)
        return _model


def to_vector(values: Iterable[float]) -> str:
    """A pgvector literal, for CAST(:vec AS vector)."""
    return "[" + ",".join(f"{x:.6f}" for x in values) + "]"


def embed_query(q: str, threads: int = 1) -> str:
    return to_vector(next(iter(model(threads).embed([QUERY_PREFIX + q]))))
