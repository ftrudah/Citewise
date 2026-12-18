# Plan: answer (cited answers with verified quotes)

Status: approved 2026-12-17 · Spec: `docs/specs/answer.md` (approved 2026-12-17) · Tasks: `tasks/todo.md` · Previous: `tasks/archive/retrieve-plan.md`

## Overview

Build `answer.py` from the inside out: first the pure quote check, which carries the PRD's "every citation machine-checked", then the Claude call and its failure modes, then the retry, and last the wiring (`pipeline.ask`, `scripts/ask.py`) and one live check the owner watches. Every task before the live check runs with fakes, with no network and no API cost.

`/architect` is skipped: the workflow reserves it for structural stages (retrieval, API), and this stage's module boundaries are already fixed by the PRD (`answer.py` → `pipeline.py`) and the spec.

## Dependency graph

```
T1 config + extract.UNREADABLE_LABELS
 └── T2 dataclasses + verify_citations (pure)
      └── T3 generate: one call, failure modes (fake client)
           └── T4 retry turn (fake client)
                └── T5 pipeline.ask + scripts/ask.py
                     └── T6 live check (owner) ← T0 citation-checker merged
                          └── T7 docs
```

Strictly sequential: each task builds on the previous one's types. T0 is the owner's merge and can happen any time before T6.

## Architecture decisions (from the spec, restated for the build)

- `verify_citations(raw, chunks)` takes the **parsed JSON dict**, not an `Answer`. It's the one place untrusted model output becomes our dataclasses, so the shape checks and the quote check live together and are tested without a client.
- `generate` owns the conversation: build the request, call, check `stop_reason`, `json.loads`, `verify_citations`, retry once. `client` is injectable; the default is a cached `anthropic.Anthropic`, like `embeddings._client()`.
- The schema and the system prompt are module constants in `answer.py`, so the grammar cache stays warm and tests can assert on them.
- `scripts/ask.py` reuses `escape_controls` from `scripts/show_chunks.py`, as the other scripts do, and holds only formatting and argument parsing.

## Reviews per task (CLAUDE.md "How we work")

Each build task ends with `/code-simplification` then `/code-review-and-quality` (fixes in the same step), then `/blast-radius` before committing. T2–T5 handle untrusted model output, so `/security-and-hardening` runs on each, and `/interrogate` runs on T2–T4 (answer and citation work). `/documentation-and-adrs` runs only if a task makes a decision the spec doesn't already record. Each step's report names the skills that ran, with "n/a" and a reason for any that didn't.

## Risks

| Risk | Impact | Mitigation |
|---|---|---|
| A fake client drifts from the real SDK's response shape (`content` blocks, `stop_reason`, `usage`) | Med | Fakes mirror only the attributes the code reads; T6 runs the real API. |
| True quotes fail on hyphenation or punctuation | Med | T6 shows the rate. A looser match is "Ask first", from evidence. |
| The retry's thinking-block replay is rejected by the API | Low | A retry may not happen in T6. If it errors, `AnswerError` surfaces it; stop and ask. |
| The free-plan project is paused at T6 | Low | `scripts/smoke_test.py` first; the owner unpauses. |

## Open questions

- None. Resolved 2026-12-17 (owner): `ask.py`'s default `--mode` is `hybrid`.
