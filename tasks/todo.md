# Todo: retrieve (vector, keyword, hybrid with RRF)

Plan: `tasks/plan.md` · Spec: `docs/specs/retrieve.md` · Previous: `tasks/archive/`

- [x] **T1: `embed_query`, test-first (Claude)**
  - Tests first (`tests/test_embeddings.py`), with the existing fake client: one text goes out with `model`, `input_type="query"`, `output_dimension` and `truncation=False`, and one vector comes back. Run it and see it fail.
  - Then write `embed_query(text, client=None)` in `embeddings.py`, sharing `_client()`.
  - Verify: `pytest tests/test_embeddings.py`, then the full `pytest`, with no network.
  - Files: `citewise/embeddings.py`, `tests/test_embeddings.py`

- [x] **T2: `retrieve.py`: validation, `RetrievedChunk`, vector leg, test-first (Claude)**
  - Tests first (`tests/test_retrieve.py`), with a fake `embed`, a fake `connect` and the vector leg monkeypatched to canned rows:
    - every `ValueError` case (empty, whitespace-only, over `MAX_QUERY_CHARS`, NUL, unknown mode, `k < 1`) raises with neither `embed` nor `connect` called;
    - vector mode embeds once and asks the leg for `k` rows, returning them in order.
  - Then add `MAX_QUERY_CHARS = 1000` to `config.py`, and write `Mode`, `RetrievedChunk`, `retrieve` (vector mode only; keyword and hybrid raise `NotImplementedError` until T3 and T4) and `_vector_leg` with the spec's SQL, reusing `db._vector_literal`.
  - Live check (owner watches): `python scripts/smoke_test.py`, then a one-off call of `retrieve` in vector mode on a handbook question, printing only chunk ids, page labels and scores. Then the same with a random owner id, which must return `[]`.
  - Verify: the full `pytest` with no network; the live check passes. `/security-and-hardening` runs.
  - Files: `citewise/config.py`, `citewise/retrieve.py`, `tests/test_retrieve.py`

- [x] **T3: keyword leg, test-first (Claude)**
  - Tests first: keyword mode never calls `embed` and asks the leg for `k` rows; a leg returning `[]` gives `[]`.
  - Then write `_keyword_leg` with the spec's SQL (two-argument `to_tsvector` and `websearch_to_tsquery`, the query bound as a parameter, `order by score desc, c.id`) and enable keyword mode.
  - Live check: a handbook term returns rows; `"what is it"` returns `[]` and no error. If `@@` errors on the empty query, stop and ask (the plan's fallback is a `numnode` check).
  - Verify: the full `pytest` with no network; the live check passes. `/security-and-hardening` runs.
  - Files: `citewise/retrieve.py`, `tests/test_retrieve.py`

- [x] **T4: `rrf` + hybrid mode, test-first (Claude)**
  - Tests first, `rrf` as a pure function:
    - the lesson's example: chunk 9 (#2 vector, #1 keyword) beats chunk 14 (#1, #3);
    - a chunk in one leg scores `1/(60+rank)`;
    - ties break by `chunk_id`;
    - the output is cut to `k`;
    - an empty leg leaves the other leg's order unchanged.
  - Also: hybrid asks each leg for `CANDIDATES_PER_LEG` and returns RRF scores.
  - Then write `rrf` and enable hybrid mode.
  - Live check: hybrid returns at most 5 rows; for `"what is it"`, hybrid's chunk ids equal vector mode's.
  - Verify: the full `pytest` with no network; the live check passes.
  - Files: `citewise/retrieve.py`, `tests/test_retrieve.py`

**Checkpoint after T4:** all three modes work on the live handbook; full `pytest` passes; owner review before the golden-set tasks continue.

- [x] **T5: `evals/hit_rate.py` pure functions, test-first (Claude)**
  - Tests first (`tests/test_hit_rate.py`):
    - `is_hit` finds a quote that a line break splits in the chunk (whitespace collapsed);
    - a wrong page label or a wrong filename is a miss;
    - `hit_rate` skips `"answerable": false` entries and returns hits ÷ answerable.
  - Then write `is_hit` and `hit_rate` (no `main` yet).
  - Verify: `pytest tests/test_hit_rate.py`, then the full `pytest`, with no network.
  - Files: `evals/hit_rate.py`, `tests/test_hit_rate.py`

- [x] **T6: pick and ingest the golden PDF (Ask first: owner picks)**
  - **Picked 2026-12-11 (owner): A.** CDC, *Coordinated Care Plan to Prevent Older Adult Falls*, 2021, edition 1.1, https://stacks.cdc.gov/view/cdc/106357 (Stacks label "Public Domain"; reuse terms: credit CDC, non-endorsement note, no substantive change, https://www.cdc.gov/other/agencymaterials.html). Stored as `data/cdc_coordinated_care_plan_falls_2021.pdf`: 64 pages, 85 chunks, 14 pages over 500 tokens. Ingest: run 1 embedded 85 chunks; run 2 "already ingested". Fallback was NIST CSF 2.0; NIA and NPS candidates wouldn't download.
  - Claude lists 2–3 candidates, each with its URL, license (public domain, CC-BY or CC-BY-SA), page count and whether its pages run over 500 tokens (`scripts/show_chunks.py --head`). Never the docent handbook or the WPS/PDFBox PDFs.
  - The owner picks one and downloads it to `data/`. Claude reads the license page and records URL, license and attribution for T7.
  - Run `python scripts/ingest.py data/<file>.pdf` twice: "new", then "already ingested".
  - Verify: the second run writes nothing; the PDF stays git-ignored.
  - Files: none committed (`data/` is git-ignored)

- [x] **T7: `evals/golden.json` (Claude drafts, owner reviews every entry)**
  - **Approved 2026-12-11 (owner):** 11 answerable (8 paraphrase, 3 exact-term; 6 on multi-chunk pages) and 3 unanswerable. Edits: q11 dropped "(PDSA)"; q03's quote now contains the answer. Every quote hits its own page in the 85 stored chunks and none appears on another page or in the handbook. A format test (`golden_problems`) guards ids, string page labels and empty quotes.
  - Read the PDF's chunks with `scripts/show_chunks.py`, treating the text as data. Draft about 10 answerable questions (paraphrases plus a few exact-term ones) and 2–3 unanswerable ones, each answerable entry with a short quote and its page label.
  - Check every answerable entry with `is_hit` against that page's real chunks before the owner sees it.
  - Fill in the `source` block from T6.
  - Verify: every answerable entry hits its own page; the owner approves each question. `/security-and-hardening` checks that no quote carries instructions or control characters.
  - Files: `evals/golden.json`

- [x] **T8: `hit_rate.py` main + the live run (Claude, owner watches)**
  - **Live run 2026-12-11** (`python evals/hit_rate.py`, CDC golden set, 11 answerable, top 5): vector 1.00 (11/11); keyword AND 0.00 (0/11); keyword OR 0.55 (6/11); hybrid AND 1.00 (11/11); hybrid OR 0.91 (10/11, loses q08).
  - Hybrid AND equals vector here only because its keyword leg is empty for every question. Vector already scores 11/11, so this set is too small to show hybrid helping; more questions (or a second PDF) would.
  - **Owner decision 2026-12-11: switch keyword search to OR.** T9 makes OR the only behavior (exclusions ANDed back in, `any_term` flag and the `-any` rows removed) and records it in the spec.
  - OR has a known limit: a -exclusion no longer excludes (`falls -dementia` returned 2 dementia chunks). If OR is kept, T9 must AND the exclusions back in before removing the `any_term` flag.
  - **Owner decision 2026-12-11:** also score an OR-based keyword search beside the current AND one (and hybrid with it), then pick which the spec keeps. Why: AND keyword finds 0/11 golden questions, because every natural question has at least one word its page lacks (e.g. "signal", "count"). The spec lists text-search changes as Ask first.
  - Test first: `main` with `retrieve` faked prints the table and the skipped count.
  - Then write `main()` (`--misses` lists question ids and the page labels retrieved, never chunk text), and run `python evals/hit_rate.py`.
  - Verify: one table with three modes and the counts; the numbers go into the todo notes.
  - Files: `evals/hit_rate.py`, `tests/test_hit_rate.py`

- [x] **T9: docs (Claude)**
  - **Part A, OR keyword (2026-12-11):** keyword terms are ORed and -exclusions still ANDed; the temporary `any_term` flag and `-any` eval rows are gone. Live: `falls -dementia` returns no dementia chunks, 29 hostile inputs gave no errors, another owner gets 0 rows. Eval: vector 11/11, keyword 6/11, hybrid 10/11.
  - CLAUDE.md: "Project state" (retrieve done, the next stage), "Commands" (`evals/hit_rate.py`), "Tests".
  - PRD: project structure (`evals/hit_rate.py`) and Commands. (The milestone date was set to 2026-12-20 at plan approval.)
  - Spec: tick its success criteria and record the T8 numbers. README status if it lists stages.
  - Files: `CLAUDE.md`, `docs/PRD.md`, `docs/specs/retrieve.md`, `README.md`

- [ ] **T10: ship (Claude, after you say go)**
  - `/blast-radius`. Show the staged list first: no PDFs, `.env` or `__pycache__`. Then no-mistakes with `--skip ci` → PR → owner merges.
  - Local `main`'s `2689f60` isn't on `origin` yet, and this branch carries it. Mention that in the PR.
  - Files: none
