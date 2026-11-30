from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field

from app.core.config import settings
from app.repositories.document_chunk_repository import DocumentChunkRepository
from app.services.embeddings import EmbeddingProvider
from app.services.hybrid import reciprocal_rank_fusion

logger = logging.getLogger(__name__)


@dataclass
class Retrieval:
    results: list = field(default_factory=list)  # [(chunk, vector distance), ...]
    best_similarity: float = 0.0
    whole_doc: bool = False
    refused: bool = False  # True = nothing relevant; the caller should not call the LLM


def rerank_results(
    embeddings: EmbeddingProvider, query: str, results: list, top_k: int
) -> list:
    """Reorder hits with the reranker; fall back to the existing order on any failure."""
    try:
        order = embeddings.rerank(query, [chunk.content for chunk, _ in results], top_k)
    except Exception:
        logger.warning("rerank failed, using vector order", exc_info=True)
        return results[:top_k]
    return [results[i] for i in order]


def retrieve(
    *,
    workspace_id: uuid.UUID,
    search_query: str,
    query_vector: list[float],
    chunk_repo: DocumentChunkRepository,
    embeddings: EmbeddingProvider,
    collection_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
) -> Retrieval:
    """Everything between 'question embedded' and 'chunks handed to the LLM'."""
    final_k = 10 if document_id else 8
    if document_id:
        candidates_k = settings.whole_doc_max_chunks + 1
    elif settings.rerank_enabled or settings.hybrid_enabled:
        candidates_k = settings.rerank_candidates
    else:
        candidates_k = final_k

    vector_results = chunk_repo.search_similar(
        workspace_id, query_vector, limit=candidates_k,
        collection_id=collection_id, document_id=document_id,
    )
    if not vector_results:
        return Retrieval()

    # vector results come back ordered by distance, so the first one is the best match
    best_similarity = 1 - vector_results[0][1]
    whole_doc = bool(document_id) and len(vector_results) <= settings.whole_doc_max_chunks
    logger.info(
        "ask best_similarity=%.3f chunks=%d whole_doc=%s",
        best_similarity, len(vector_results), whole_doc,
    )

    if whole_doc:
        results = vector_results  # small document: send every chunk, ranking can only lose information
    else:
        if best_similarity < settings.min_similarity:
            # weak vector match: only continue if some chunk contains ALL the query words
            exact_hit = settings.hybrid_enabled and bool(
                chunk_repo.search_keyword(
                    workspace_id, search_query, query_vector, limit=1,
                    collection_id=collection_id, document_id=document_id,
                    match_all=True,
                )
            )
            if not exact_hit:
                return Retrieval(best_similarity=best_similarity, refused=True)
            logger.info("gate bypassed by exact keyword match")

        results = vector_results
        if settings.hybrid_enabled:
            keyword_results = chunk_repo.search_keyword(
                workspace_id, search_query, query_vector,
                limit=settings.rerank_candidates,
                collection_id=collection_id, document_id=document_id,
            )
            results = reciprocal_rank_fusion([vector_results, keyword_results])[
                : settings.rerank_candidates
            ]
            logger.info(
                "hybrid vector=%d keyword=%d fused=%d",
                len(vector_results), len(keyword_results), len(results),
            )
        if settings.rerank_enabled and len(results) > 1:
            results = rerank_results(embeddings, search_query, results, final_k)
        else:
            results = results[:final_k]

    if document_id:
        # single document: present chunks in reading order
        results = sorted(results, key=lambda r: r[0].chunk_index)

    return Retrieval(results=results, best_similarity=best_similarity, whole_doc=whole_doc)