# ADR-005: Vector search is the default retrieval mode, for now

## Status

Accepted (owner-approved 2026-12-29). To be revisited when reranking is added.

## Date

2026-12-29

## Context

- ADR-003 left "whether hybrid earns its place" to the larger golden set, and the eval baseline and CI gate lock in whichever mode they run.
- Measured 2026-12-29 on the 20 answerable questions of `evals/golden.json` (one PDF; 113 chunks stored for the owner; `TOP_K = 5`, `CANDIDATES_PER_LEG = 20`, `RRF_K = 60`). The weighted rows were computed in a throwaway script whose weight-1 merge matched `retrieve.rrf` on every question:

| retrieval | answer in top 5 | answer ranked 1st | mean 1/rank |
|---|---|---|---|
| hybrid, equal weights | 17/20 | 10 | 0.62 |
| hybrid, keyword ×0.5 or ×0.25 | 17/20 | 10 | 0.65 |
| hybrid, keyword ×0.1 | 20/20 | 11 | 0.74 |
| vector | 20/20 | 13 | 0.81 |
| keyword | 10/20 | 6 | 0.38 |

- In the three hybrid misses (q08, q15, q18) the answer chunk was ranked 1, 2 and 1 by vector search but 24, 25 and 34 by keyword search, outside the 20 keyword candidates. It scored from one leg only, so chunks found by both legs outranked it (merged ranks 8, 12 and 11).

## Decision

`config.DEFAULT_MODE = "vector"`, used by `scripts/ask.py` and `evals/run_evals.py`. The baseline, the gate and CI run vector. `retrieve.py` is unchanged: `hybrid` and `keyword` stay available and stay in the comparison.

## Alternatives considered

- **Weight the keyword leg at 0.1.** Also 20/20, but it ranks the answer lower than vector does, and the weight was picked to fit these questions.
- **Keep equal-weight hybrid.** Rejected: the baseline would be measured in a mode that misses 3 of 20.

## Consequences

- The PRD's retrieval design is hybrid. Hybrid is still built and compared, but it isn't the default.
- The evidence is narrow: 20 questions on one PDF, with vector already at the maximum, so this set can't show hybrid doing better. Documents full of codes or exact names may favor keyword search.
- A baseline records its mode, so changing the default later means re-baselining.

## Where this is meant to go (owner, 2026-12-29)

After reranking and other tools are added, the intended pipeline is a hybrid that leans on vector: keyword search is the searching mechanism, and vector similarity is the determining factor. Revisit this record then, and measure it against vector alone on a golden set that includes exact-term questions. Note that with a reranker, the reranker usually sets the final order, so what "vector decides" means has to be settled at that point. Rerankers are out of scope in the PRD today, so adding one needs that changed first.
