"""Create E5 vectors and retrieve similar passages within one paper.

Use the "passage: " prefix for paragraph embeddings and "query: " for
question embeddings. Apply the same rules in the product and benchmark.

Check vector dimensions and model snapshots. Rank candidates by cosine
similarity or dot product on normalized vectors and return candidates
from the loaded paper.
"""

from typing import Dict, List, Tuple
import numpy as np


def cosine_similarity(vec1: List[float], vec2: List[float]) -> float:
    """Compute cosine similarity between two vector lists."""
    v1 = np.asarray(vec1, dtype=np.float32)
    v2 = np.asarray(vec2, dtype=np.float32)
    norm1 = np.linalg.norm(v1)
    norm2 = np.linalg.norm(v2)
    if norm1 == 0 or norm2 == 0:
        return 0.0
    return float(np.dot(v1, v2) / (norm1 * norm2))


def rank_passages_dense(
    query_vector: List[float],
    passage_vectors: Dict[str, List[float]],
    top_k: int = 40,
) -> List[Tuple[str, float]]:
    """Rank passage IDs by cosine similarity against query vector."""
    if not passage_vectors:
        return []
    ids = list(passage_vectors)
    matrix = np.asarray([passage_vectors[pid] for pid in ids],dtype=np.float32)
    query = np.asarray(query_vector,dtype=np.float32)
    if matrix.ndim != 2 or query.ndim != 1 or matrix.shape[1] != query.size:
        raise ValueError("Embedding dimensions do not match")
    if not np.isfinite(matrix).all() or not np.isfinite(query).all():
        raise ValueError("Embeddings must be finite")
    denominator = np.linalg.norm(matrix,axis=1) * np.linalg.norm(query)
    similarities = np.divide(matrix @ query,denominator,out=np.zeros(len(ids),dtype=np.float32),where=denominator!=0)
    scores = [(pid,float(score)) for pid,score in zip(ids,similarities)]
    scores.sort(key=lambda x: (-x[1],x[0]))
    return scores[:top_k]
