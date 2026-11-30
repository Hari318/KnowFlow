# KnowFlow RAG evaluation

A small, repeatable check of the Ask pipeline: 20 questions against one indexed book
(CA Intermediate Audit concept notes, 312 pages), defined in `questions.json`.

## How to run

From the `backend/` folder, with the virtual environment active:

```bash
# cheap: retrieval only (no answers generated)
python -m scripts.run_eval --workspace <workspace-uuid> --retrieval-only

# full: also generates answers, estimates tokens and cost
python -m scripts.run_eval --workspace <workspace-uuid>

# ablations
python -m scripts.run_eval --workspace <workspace-uuid> --retrieval-only --no-hybrid --label no-hybrid
python -m scripts.run_eval --workspace <workspace-uuid> --retrieval-only --no-rerank --label no-rerank
python -m scripts.run_eval --workspace <workspace-uuid> --retrieval-only --no-hybrid --no-rerank --label vector-only
```

Results are saved as JSON in `eval/results/` (not committed).

## Question set

| Type | Count |
|---|---|
| Exact term (e.g. "SA 320") | 3 |
| Specific | 7 |
| List | 2 |
| Vague | 2 |
| Follow-up | 2 |
| Unanswerable (should be refused) | 4 |

## Ablation results (retrieval-only)

| Setup | Retrieval hit | False refusals | Avg retrieval time |
|---|---|---|---|
| Vector search only | 12/16 | 2 | 0.43 s |
| + Hybrid (keyword + vector) | 13/16 | 0 | 0.59 s |
| + Rerank only | 13/16 | 2 | 0.97 s |
| **Hybrid + rerank (current)** | **15/16** | **0** | 1.43 s |

- **Retrieval hit**: for answerable questions, the retrieved chunks contain all the phrases
  listed in `must_contain`.
- **False refusal**: an answerable question blocked by the similarity gate (threshold 0.28).

What each part fixed:

- **Hybrid search** fixed the exact-term questions ("SA 320", "SA 560"). Their vector
  similarity (0.276 and 0.242) is under the gate, so a strict keyword match lets them through.
- **Reranking** fixed the vague question "tell me about audit evidence".
- **Together** they also fixed the going-concern list question. Hybrid widens the candidate
  pool and the reranker picks the best chunks from it.

## Full run (hybrid + rerank, with answers)

| Metric | Value |
|---|---|
| Retrieval hit rate | 15/16 |
| False refusals | 0 |
| Unanswerable questions handled correctly | 4/4 |
| Average latency | 4.5 s |
| Average tokens per question (estimated) | about 2,670 |
| Cost per question (estimated, Claude Haiku 4.5) | about $0.004 |

Off-topic questions are blocked by the similarity gate. Near-domain unanswerable questions
(e.g. "GST rate on audit services") reach the LLM, which correctly says the sources do not
contain the answer.

## Known limitations

- **Question 6 (Schedule III disclosure rule) is a known ingestion limitation.** The rule
  sits in an image-like box on page 170 that text extraction cannot read, so it is not in
  the database. Retrieval cannot find what was never indexed. Fixing it needs OCR at
  indexing time. Excluding it, retrieval hit rate is 15/15.
- The question set is small (16 answerable questions), so differences of one or two
  questions are indicative, not statistically significant.
- Tokens and cost are estimated (about 4 characters per token), and timings come from single
  runs. Use them to compare settings, not as billing figures.
- The script measures retrieval and refusal behaviour, not answer faithfulness. An
  LLM-as-judge check for faithfulness is a possible next step.