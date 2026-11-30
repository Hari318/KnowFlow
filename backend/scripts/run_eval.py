"""Run the evaluation questions through the real retrieval pipeline.

From the backend folder:
    python -m scripts.run_eval --workspace <workspace-uuid> --retrieval-only
    python -m scripts.run_eval --workspace <workspace-uuid>
"""
from __future__ import annotations

import argparse
import json
import time
import uuid
from datetime import datetime
from pathlib import Path

from app.core.config import settings
from app.db.database import get_db
from app.repositories.document_chunk_repository import get_document_chunk_repository
from app.services.embeddings import get_embedding_provider
from app.services.llm import get_llm_provider
from app.services.rag_pipeline import retrieve

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS_FILE = ROOT / "eval" / "questions.json"
RESULTS_DIR = ROOT / "eval" / "results"

# USD per million tokens for the answer model (Claude Haiku 4.5) -- check current pricing.
PRICE_IN, PRICE_OUT = 1.00, 5.00
REFUSAL_HINTS = (
    "cannot answer", "can't answer", "don't contain", "do not contain", "not contain",
    "couldn't find", "could not find", "no information", "not enough information",
    "don't have enough", "do not have enough", "not included", "not covered",
)


def est_tokens(text: str) -> int:
    return max(1, len(text) // 4)  # rough: about 4 characters per token


def norm(text: str) -> str:
    return " ".join(text.lower().split())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--retrieval-only", action="store_true", help="skip answer generation (cheap)")
    ap.add_argument("--no-rerank", action="store_true")
    ap.add_argument("--no-hybrid", action="store_true")
    ap.add_argument("--min-sim", type=float, default=None)
    ap.add_argument("--label", default="", help="name for this run, saved with the results")
    args = ap.parse_args()

    if args.no_rerank:
        settings.rerank_enabled = False
    if args.no_hybrid:
        settings.hybrid_enabled = False
    if args.min_sim is not None:
        settings.min_similarity = args.min_sim

    config = {
        "rerank": settings.rerank_enabled,
        "hybrid": settings.hybrid_enabled,
        "min_similarity": settings.min_similarity,
        "retrieval_only": args.retrieval_only,
        "label": args.label,
    }
    print("config:", config)

    workspace_id = uuid.UUID(args.workspace)
    questions = json.loads(QUESTIONS_FILE.read_text())
    by_id = {q["id"]: q for q in questions}

    embeddings = get_embedding_provider()
    llm = get_llm_provider()
    db = next(get_db())
    chunk_repo = get_document_chunk_repository(db)

    rows = []
    try:
        for q in questions:
            # follow-ups use the earlier question and its expected answer as history,
            # so every question is judged independently of earlier model mistakes
            history: list[dict] = []
            if q.get("follow_up_of"):
                prev = by_id[q["follow_up_of"]]
                history = [
                    {"role": "user", "content": prev["question"]},
                    {"role": "assistant", "content": prev["expected"]},
                ]

            started = time.perf_counter()
            search_query = (
                llm.condense_question(history, q["question"]) if history else q["question"]
            )
            vector = embeddings.embed_query(search_query)
            r = retrieve(
                workspace_id=workspace_id, search_query=search_query, query_vector=vector,
                chunk_repo=chunk_repo, embeddings=embeddings,
            )
            texts = [chunk.content for chunk, _ in r.results]
            blob = norm("\n".join(texts))

            answer = None
            tokens_in = tokens_out = 0
            if r.refused:
                answer = "[refused by similarity gate]"
            elif not texts:
                answer = "[no chunks found]"
            elif not args.retrieval_only:
                try:
                    answer = llm.answer_with_context(q["question"], texts, history)
                    tokens_in = est_tokens(blob) + est_tokens(q["question"]) + sum(
                        est_tokens(m["content"]) for m in history
                    )
                    tokens_out = est_tokens(answer)
                except RuntimeError as e:
                    answer = f"[error: {e}]"
            latency = time.perf_counter() - started

            if q["answerable"]:
                hit = bool(q["must_contain"]) and all(norm(p) in blob for p in q["must_contain"])
                correct = hit
            else:
                hit = None
                if r.refused or not texts:
                    correct = True
                elif answer and not args.retrieval_only:
                    correct = any(h in answer.lower() for h in REFUSAL_HINTS)
                else:
                    correct = False

            row = {
                "id": q["id"], "type": q["type"], "question": q["question"],
                "answerable": q["answerable"], "retrieval_hit": hit, "correct": correct,
                "refused_by_gate": r.refused, "best_similarity": round(r.best_similarity, 3),
                "chunks": len(texts), "latency_s": round(latency, 2),
                "est_tokens_in": tokens_in, "est_tokens_out": tokens_out,
                "answer": answer, "search_query": search_query,
            }
            rows.append(row)
            mark = "OK  " if correct else "MISS"
            print(
                f"{mark} #{q['id']:<2} {q['type']:<12} sim={row['best_similarity']:<5} "
                f"chunks={row['chunks']:<3} {row['latency_s']:>5}s  {q['question'][:55]}"
            )
    finally:
        db.close()

    answerable = [x for x in rows if x["answerable"]]
    unanswerable = [x for x in rows if not x["answerable"]]
    hits = sum(1 for x in answerable if x["retrieval_hit"])
    false_refusals = sum(1 for x in answerable if x["refused_by_gate"])
    good_refusals = sum(1 for x in unanswerable if x["correct"])
    cost = sum(
        x["est_tokens_in"] * PRICE_IN / 1e6 + x["est_tokens_out"] * PRICE_OUT / 1e6 for x in rows
    )
    n = len(rows)
    summary = {
        "retrieval_hit_rate": f"{hits}/{len(answerable)}",
        "false_refusals": false_refusals,
        "correct_refusals": f"{good_refusals}/{len(unanswerable)}",
        "avg_latency_s": round(sum(x["latency_s"] for x in rows) / n, 2),
        "avg_est_tokens": round(sum(x["est_tokens_in"] + x["est_tokens_out"] for x in rows) / n),
        "est_cost_per_question_usd": round(cost / n, 5),
    }
    print("\nSUMMARY", json.dumps(summary, indent=2))

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = RESULTS_DIR / f"{stamp}{'-' + args.label if args.label else ''}.json"
    out.write_text(json.dumps({"config": config, "summary": summary, "rows": rows}, indent=2))
    print("saved:", out)


if __name__ == "__main__":
    main()