# Plan: ingest (hash, embed, store)

Spec: `docs/specs/ingest.md` (approved 2026-12-08). Task list: `tasks/todo.md`. Previous plans are in `tasks/archive/`.

## Starting point (verified 2026-12-08)

- `citewise/db.py`, `embeddings.py` and `ingest.py` are empty files. `scripts/` has `smoke_test.py` and `show_chunks.py`.
- `Page(...)` is built in `citewise/extract.py`, `tests/test_extract.py` (`FakeReader` has `.pages` but no `page_labels`) and `tests/test_chunking.py`. All three need the new `label`.
- `voyageai` 0.6.0 and `psycopg` 3.3.9 (with `psycopg-binary`) are pinned and installed. Neither is a new dependency.
- pypdf 7.1.0's `reader.page_labels` is a `list[str]`, one entry per page: "1" to "30" for the handbook.
- `.env.example` already lists `DATABASE_URL` and `VOYAGE_API_KEY`, so no new variables are needed.
- The live schema has three migrations. `chunks` has no `page_label` yet, and we believe it's empty; T1 confirms that.
- Local `main` is one commit ahead of `origin/main` (`e854310`, which closed out extract-and-chunk). This branch is based on it.

## Components and order

```
T1 migration (page_label) ─────────────────────────┐
T2 extract.py: Page.label ──┐                      │
T3 embeddings.py ───────────┼──> T4 db.py + ingest.py ──> T5 scripts/ingest.py + real run ──> T6 docs ──> T7 ship
```

- T1, T2 and T3 don't depend on each other. T1 goes first because it waits on you (an MCP approval and `supabase db push --remote`), so it can run while T2 and T3 are built.
- T4 needs T2 (`Page.label`) and T3 (the `embed` signature). Its tests use fakes, so it doesn't need T1.
- T5 is the first task that touches Voyage and the database for real, so it needs T1 pushed.
- The riskiest unknown, the text-literal vector cast `%s::extensions.vector`, can only be checked in T5. T5 is kept small so a failure there is cheap to fix.

Each code task (T2 to T5) goes red → green → refactor: tests from the spec first, see them fail, then the smallest code that passes. One task per "go".

## Review per task (CLAUDE.md "How we work")

After each code task, before committing: `/code-simplification`, then `/code-review-and-quality`, fixing what they find in the same task. `/security-and-hardening` runs on T4 and T5 (PDF bytes and chunk text are untrusted, and the database is written to). `/blast-radius` runs before each commit. The report names each skill that ran, with "n/a" and a reason for any that didn't.

## Verification checkpoints

| After | Check | Pass |
|---|---|---|
| T1 | `list_migrations` and `get_advisors` (MCP, read-only) | The migration list matches `supabase/migrations/`; no new advisor findings |
| T2 + T3 | `pytest` | All pass with no network |
| T4 | `pytest tests/test_ingest.py`, then the full `pytest` | All pass with no network |
| T5 | `scripts/smoke_test.py`, then two runs of `scripts/ingest.py` on the handbook, then a read-only MCP query | 1 document and 28 chunks, labels "1" to "30", `vector_dims = 1024`; the second run says "already ingested" and the counts don't change |
| T6 | Re-read the docs | The PRD, the plan and CLAUDE.md match the code; the spec's success criteria are ticked |

## Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| The text-literal vector cast fails with psycopg 3 | Med | T5 shows it at once, and nothing is written (one transaction). The fallback is the `pgvector` package, which is "Ask first". |
| `chunks` isn't empty, so `not null` fails | Low | T1 counts rows first and stops to ask if it isn't 0 |
| The free-plan project is paused | Low | Run the smoke test before T1's MCP call and before T5; you unpause it in the dashboard |
| A test calls Voyage or the database by accident | Med | `embed` and `store` are injectable, and the Voyage client is created lazily, never on import |
| Adding `label` before `text` breaks positional `Page(...)` calls | Low | About 20 test calls, positional and keyword, were updated in T2; the full `pytest` passes |
| A page label is untrusted PDF text (control characters, length) | Med | T5 escapes it when printing, as `show_chunks.py` does; T4's security pass checks how it's stored |
| A NUL in **chunk text** fails the insert (`psycopg.DataError`), as it does for labels | Med | Unproven for text: no probe built a font mapping to U+0000. T4's security pass checks it and strips NUL from content if it can occur |
| `voyageai`'s `max_retries` really counts attempts | Low | It's named `EMBED_MAX_ATTEMPTS` in config, and a comment cites `client.py` |

## Out of scope

`embed_query`, retrieval and its indexes, the citation note and the prompt rule for unreadable characters, section titles, rejoining wrapped lines, upload limits and the API, and re-embedding after a model change.
