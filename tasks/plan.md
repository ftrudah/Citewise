# Plan: retrieve (vector, keyword, hybrid with RRF)

Status: approved 2026-12-11. Spec: `docs/specs/retrieve.md` (approved 2026-12-11). Task list: `tasks/todo.md`. Previous plans are in `tasks/archive/`.

## Starting point (verified 2026-12-11)

- `citewise/retrieve.py` is an empty file, and `evals/` doesn't exist yet.
- `pytest` gives 95 passed, 3 skipped (the three real PDFs aren't in this worktree).
- `config.py` already has `TOP_K = 5`, `CANDIDATES_PER_LEG = 20` and `RRF_K = 60`. Only `MAX_QUERY_CHARS` is new.
- `embeddings.py` has `embed_documents` and a cached `_client()`; `embed_query` shares it. `db.py` has `connect()` and `_vector_literal()`, which the vector leg reuses.
- Live project (read-only MCP, 2026-12-11): Postgres 17.12, pgvector 0.8.2, `search_path` `"$user", public, extensions`. The handbook is stored (1 document, 28 chunks). `websearch_to_tsquery('english', 'what is it')` is empty.
- No migration and no new dependency in this stage, so no task is "Ask first" for schema. The one "Ask first" item is the choice of golden PDF (T6).
- This branch sits on local `main`, which is one commit ahead of `origin/main` (`2689f60`, which archived the ingest plan).

## Components and order

```
T1 embed_query ──> T2 retrieve: validation + vector leg (+ live check) ──> T3 keyword leg (+ live check) ──> T4 rrf + hybrid (+ live check)
                                                                                                                │
T5 hit_rate.py pure functions (needs only the RetrievedChunk shape from T2) ────────────────────────────────────┤
T6 pick + ingest golden PDF (Ask first) ──> T7 golden.json (owner reviews) ─────────────────────────────────────┴──> T8 live hit-rate run ──> T9 docs ──> T10 ship
```

- **Vector first**, as the PRD settles: T2 makes vector mode work end to end before keyword or hybrid exist.
- **Fail fast:** the riskiest unknowns are SQL-only: does `<=>` resolve on the app's connection, does the vector text literal work in a `select`, does `@@` against an empty query match nothing. Each leg's task ends with a short live check, so a failure shows up in the task that caused it, not at T8.
- **Live checks print no chunk text:** only chunk ids, page labels and scores. Chunk text is untrusted.
- T5 and T6 don't depend on T3 or T4, so they can run while those are built. T6 waits on you (picking and approving the PDF), so it can start early.

Each code task (T1 to T5) goes red → green → refactor: tests from the spec first, see them fail, then the smallest code that passes. One task per "go".

## Review per task (CLAUDE.md "How we work")

After each code task, before committing: `/code-simplification`, then `/code-review-and-quality`, fixing what they find in the same task. `/security-and-hardening` runs on T2 and T3 (the query is untrusted input and goes into SQL) and on T7 (quotes come from PDF text). `/blast-radius` runs before each commit. `/documentation-and-adrs`: n/a unless a decision changes (no new dependency). The report names each skill that ran, with "n/a" and a reason for any that didn't.

## Verification checkpoints

| After | Check | Pass |
|---|---|---|
| T1 | `pytest tests/test_embeddings.py`, then the full `pytest` | All pass with no network |
| T2 | `pytest`; then a live vector query on the handbook | 5 rows, best first, scores between -1 and 1, all `owner_id` = DEV_OWNER_ID; a random owner id returns `[]` |
| T3 | `pytest`; then live keyword queries | A handbook term returns rows; `"what is it"` returns `[]` with no error |
| T4 | `pytest`; then live hybrid queries | Hybrid returns ≤ 5 rows; `"what is it"` in hybrid equals the vector order |
| T5 | `pytest tests/test_hit_rate.py` | All pass with no network |
| T6 | Owner approves the PDF; `scripts/ingest.py` on it | "new" with its chunk count; rerun says "already ingested" |
| T7 | Every quote found by `is_hit` against the chunks on its page; owner review | All answerable entries hit at least one chunk on their own page |
| T8 | `python evals/hit_rate.py` | One table, three modes, counts shown |
| T9 | Re-read the docs | The PRD, CLAUDE.md and the spec match the code; success criteria ticked |

## Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| `<=>` doesn't resolve on the app's connection | Med | T2's live check shows it at once; the fallback is `OPERATOR(extensions.<=>)` |
| `@@` against an empty `tsquery` errors instead of matching nothing | Med | T3's live check; the fallback is checking `numnode(q) = 0` in Python before the keyword leg runs |
| A test calls Voyage or the database by accident | Med | `embed` and `connect` are injectable; the legs are monkeypatched in unit tests |
| No openly licensed PDF with long pages is found quickly | Med | Public-domain US government reports are the fallback; T6 lists candidates with licenses for you to pick |
| A golden quote crosses a chunk boundary | Low | T7 checks every quote with `is_hit` against the real chunks before you review |
| Golden questions favor one leg | Med | Mix paraphrases and exact-term questions; you review the wording |
| The free-plan project is paused | Low | `scripts/smoke_test.py` before T2's live check and T6 |
| The schedule slips further | Low | Tasks stay small; the PRD milestone gets a new date when this plan is approved |

## Out of scope

Indexes and any migration, Ragas, the judge model, the full 20+ golden set, `evals/baseline.json`, the CI gate, rerankers, true BM25, `answer.py`, `pipeline.py`, document filters, a CLI that prints chunk text, and rejoining wrapped lines.
