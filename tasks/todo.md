# Todo: ingest (hash, embed, store)

Plan: `tasks/plan.md` · Spec: `docs/specs/ingest.md` · Previous: `tasks/archive/`

- [x] **T1: `page_label` migration (Claude writes it, owner pushes)**
  - Run `python scripts/smoke_test.py`. Then run a read-only MCP `select count(*) from public.chunks` (approved by hand). If it isn't 0, stop and ask.
  - Before naming the file, check `git log --all --name-only -- supabase/migrations/` and `list_migrations`, so the timestamp isn't reused.
  - Write `supabase/migrations/<timestamp>_add_chunks_page_label.sql`: `alter table public.chunks add column page_label text not null;`, with a header comment in the style of the earlier migrations.
  - Owner: `supabase db push --remote`. Then Claude runs MCP `list_migrations` (it must match the folder) and `get_advisors` (security and performance), and reports both.
  - Verify: the column exists, from a read-only query on `information_schema.columns`.
  - Status 2026-12-08: `20261208071412_add_chunks_page_label.sql` is written (6a63253) and pushed; it's recorded remotely, and the column is `text not null`. The pre-checks ran through read-only psycopg because this session had no Supabase MCP. `get_advisors`, run from a `~/Citewise` session: no new findings. It still shows the two known `rls_auto_enable` WARNs (lints 0028 and 0029, deferred since `tasks/archive/supabase-mcp-plan.md`), lint 0008 for no policies yet (intended), and lint 0005 for the unused owner index (expected).
  - Files: `supabase/migrations/20261208071412_add_chunks_page_label.sql`

- [x] **T2: `Page.label`, test-first (Claude)**
  - Tests first: `FakeReader` gains `page_labels`. A new test checks that `["i", "ii", "1"]` comes back as each page's `label`. Update the existing `Page(...)` builders in `test_extract.py` and `test_chunking.py`. Run them and see the new test fail.
  - Then add `label: str` to `Page`, between `number` and `text`, filled from `reader.page_labels[number - 1]`. `number`'s comment becomes "1-based physical position in the PDF".
  - Verify: the full `pytest` passes with no network. `show_chunks.py` on the handbook gives the same output as before.
  - Done: 9339531, then 6c8544e (blast radius: self-loop fallback, NUL), 6898312 (helper move), 946b90b (security: the label prefix pre-check and cap). **Closed 2026-12-10:** `pytest tests/test_extract_real_pdfs.py` gives 3 passed; the four local PDFs and CTAN's `lshort.pdf` (153 pages, roman front matter) all keep pypdf's labels exactly. Originally: run `pytest tests/test_extract_real_pdfs.py` and `$CLAUDE_JOB_DIR/tmp/br/prove_labels_only.py` once the owner puts the three PDFs in `data/real-pdfs/`; check that no real PDF loses its labels to the all-or-nothing prefix check.
  - Files: `citewise/extract.py`, `tests/test_extract.py`, `tests/test_chunking.py`

- [x] **T3: `embeddings.py`, test-first (Claude)**
  - Tests first (`tests/test_embeddings.py`), with a fake client:
    - 300 texts go out as 128, 128 and 44, and the vectors come back in order;
    - every call passes `model`, `input_type="document"`, `output_dimension` and `truncation=False`;
    - a missing `VOYAGE_API_KEY` raises an error that names the variable without the network;
    - importing the module creates no client.
  - Then add `EMBED_BATCH_SIZE = 128` and `EMBED_MAX_ATTEMPTS = 3` to `config.py`, and write `embed_documents(texts, client=None)` with a lazily created, module-cached `voyageai.Client(max_retries=…)`.
  - Verify: `pytest tests/test_embeddings.py` and then the full `pytest`, with no network.
  - Done 2026-12-10 (uncommitted until the owner's go). Also: a wrong vector count raises, `[]` needs no client (owner-approved), and a test that the client gets the key and attempts from config and is built once.
  - Files: `citewise/config.py`, `citewise/embeddings.py`, `tests/test_embeddings.py`

- [x] **T4: `db.py` + `ingest.py`, test-first (Claude)**
  - Tests first (`tests/test_ingest.py`), with a fake `store` (in-memory) and a fake `embed`, using tiny PDFs written to pytest's temporary folder:
    - a new PDF writes one document and N chunks with the right `page`, `page_label` and model;
    - a rerun gives `already_existed=True` and never calls `embed`;
    - a PDF with text on no page raises `NoTextError` and touches neither `embed` nor `store`;
    - when `embed` raises, `store` isn't touched;
    - when `insert_document` returns `None` (the race), the result is the existing id with no chunks inserted.
  - Then write `db.py` (`connect`, `find_document`, `insert_document`, `insert_chunks`, with the vector sent as `"[…]"` and cast with `%s::extensions.vector`), and `ingest.py` (`IngestResult`, `NoTextError`, `ingest_pdf`), as the spec describes.
  - Verify: `pytest tests/test_ingest.py`, then the full `pytest`, with no network. `/security-and-hardening` runs.
  - Done 2026-12-10 (uncommitted until the owner's go). Also: ingest parses the hashed bytes (test included), and `extract._normalize` drops NUL from page text after a probe showed PDFs can produce it (`citewise/extract.py`, `tests/test_extract.py`). The vector cast is still unverified until T5.
  - Files: `citewise/db.py`, `citewise/ingest.py`, `tests/test_ingest.py`

- [x] **T5: `scripts/ingest.py` + the real run (Claude, owner watches)**
  - Needs T1 pushed. Write the script: the summary format from the spec, the same file-error handling as `show_chunks.py`, plus `NoTextError` and missing-config errors, each exiting 1 with one line and never printing a secret.
  - Run `python scripts/smoke_test.py`, then `python scripts/ingest.py data/docent_handbook_13-14.pdf` twice.
  - Check with a read-only MCP query: 1 document, 28 chunks, `page_label` "1" to "30" except 2 and 29, `vector_dims(embedding) = 1024`, and `embedding_model = 'voyage-4'`.
  - Verify: the first run prints "new" with 28 chunks; the second prints "already ingested", and the counts don't change.
  - Done 2026-12-10 (uncommitted until the owner's go). Smoke test passed; run 1 printed new, 30 pages, empty `[2, 29]`, 28 chunks; run 2 printed already ingested with the same id `8ad0f151-…`. MCP read-only check: 1 document, 28 chunks, page = label for every chunk, `vector_dims` 1024, `voyage-4`, filename only. Also `tests/test_ingest_script.py` (4 tests, owner-approved).
  - Files: `scripts/ingest.py`, `tests/test_ingest_script.py`

- [x] **T6: docs (Claude)**
  - PRD: the `ingest_pdf` return value, where SQL lives (lines 77 and 125, and drop the stale "outside sql/"), the ingest command under "Commands", and the 2026-12-05 items marked done.
  - Plan (`Citewise RAG Pipeline Plan.md`): reword lines 65 and 127; add `page_label` to the data model; replace the step-3 sizing with the real numbers. Ask whether to also update the claude.ai artifact copy.
  - CLAUDE.md: "Project state" and "Commands". Tick the spec's success criteria.
  - Point the owner to the "text on no page" code: the `NoTextError` raise in `ingest.py`, its test, and the script's message (owner request, 2026-12-08).
  - Done 2026-12-10. No ADR for the vector text-literal route (owner: the spec records it). The claude.ai copy of the plan gets the same edits after the owner sees the repo diff.
  - Files: `docs/PRD.md`, `Citewise RAG Pipeline Plan.md`, `CLAUDE.md`, `docs/specs/ingest.md`

- [ ] **T7: ship (Claude, after you say go)**
  - `/blast-radius`. Show the staged list first: no PDFs, `.env` or `__pycache__`. Then no-mistakes with `--skip ci` → PR → owner merges.
  - Local `main`'s `e854310` isn't on `origin` yet, and this branch carries it. Mention that in the PR.
  - Files: none
