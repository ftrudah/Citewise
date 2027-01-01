# PRD: Citewise v1

Status: draft for review · Owner: Josh · Last updated: 2026-12-31
Source plan: `Citewise RAG Pipeline Plan.md`.

## Objective

Citewise answers questions about uploaded PDFs, cites the exact passage behind each claim, and scores its own answer quality with evals that run on every change.

- **Who it's for:** the owner, as a portfolio project for a summer 2027 CS internship. Reviewers should be able to read the README, see the architecture and the retrieval comparison table, and run it themselves.
- **Why:** to show a RAG pipeline that measures itself, where retrieval choices are compared with numbers and every citation is checked by code.
- **Constraint:** the owner is a student with limited hours each week. Work happens in small steps, and each one ends with something runnable.

### User stories

1. As a user, I ingest a PDF once, and ingesting the same file again creates no duplicates.
2. As a user, I ask a question and get an answer where every claim cites a page and a quote that really appears in the source.
3. As a user, I'm told plainly when the document doesn't contain the answer.
4. As the developer, I run one command and get vector-only, keyword-only and hybrid retrieval scored on the same golden set.
5. As the developer, a pull request that lowers answer quality past a set threshold fails CI.
6. As a user, I can never see another user's documents.

### In scope for v1

PDF ingestion, page-aware chunking, Voyage embeddings, hybrid search in Postgres (vector + keyword, merged with RRF), cited answers from Claude, a golden question set scored with Ragas, a CI gate, per-user isolation, one deployed URL.

### Out of scope for now

Background workers, AWS and Terraform, file types other than PDF, chat history, UI polish.

**Planned after January 10:** reranking (added by the owner 2026-12-31). It gets its own spec after the app stage, and becomes the default only if it beats vector search on the golden set. The set needs harder questions first, because vector search already has hit rate 1.00 and context recall 1.00.

## Tech stack

| Concern | Choice (settled) |
|---|---|
| Language | Python 3.12 only, no TypeScript |
| Generation | Anthropic SDK, `claude-haiku-5-5` |
| Embeddings | Voyage `voyage-4`, 1024 dims; `input_type="document"` for chunks, `"query"` for questions |
| Database | Supabase free plan: Postgres + pgvector |
| Retrieval | Hybrid in SQL: vector leg + keyword leg (`websearch_to_tsquery` with its terms ORed + `ts_rank_cd`, not true BM25; ADR-003), merged with RRF (k = 60). Vector-only is built first. Vector is the default mode for now (ADR-005). |
| Citations | Per-request labels S1–S5; the model returns quotes, and code verifies each quote appears in the cited chunk |
| Evals | Ragas 0.4.4 (ADR-004), `claude-sonnet-5-5` judge with no sampling parameters, thinking off and effort low; golden set in `evals/golden.json`; spec `docs/specs/evals.md` |
| PDF extraction | `pypdf`, with its `crypto` extra (`cryptography`) so AES-encrypted PDFs open (approved 2026-12-03, `docs/decisions/001-cryptography-for-aes-pdfs.md`) and its `fonts` extra (`fontTools`) to repair character maps that split characters in half (approved 2026-12-05, `docs/decisions/002-fonttools-for-broken-character-maps.md`); swap only if the extracted text is poor |
| Chunking | `langchain-text-splitters` (`RecursiveCharacterTextSplitter`), run once per page so a chunk never crosses a page break (approved 2026-11-22) |
| Hosting | Vercel website (decided 2026-11-21). The deployed app only queries the database; it never runs schema SQL. |
| Schema migrations | Supabase CLI: files in `supabase/migrations/`, applied with `supabase db push --remote` by the owner (to the live project) or by anyone who clones the repo (to their own project). Never applied by the app or by a Vercel build. |
| Dev tooling | Supabase MCP server for Claude Code, for inspection and docs (see `docs/specs/supabase-mcp.md`) |

Pinned versions live in `requirements.txt`.

## Commands

```bash
source .venv/bin/activate          # every session
pip install -r requirements.txt    # after pulling dependency changes
python -c "import citewise.config" # config loads, prints nothing secret
supabase link --project-ref <ref>  # once per clone
supabase migration new <name>      # new empty migration file
supabase db push --remote          # apply pending migrations to the linked project (CLI v3 defaults to local)
python scripts/smoke_test.py       # DB, Voyage and Claude all answer
python scripts/ingest.py data/<file>.pdf   # store one PDF for DEV_OWNER_ID (Voyage + DB); a rerun is a no-op
python evals/hit_rate.py [--misses]        # hit rate at 5 per retrieval mode on evals/golden.json (Voyage + DB)
python scripts/ask.py "<question>" [--mode vector]   # a cited answer for DEV_OWNER_ID (Voyage + DB + Claude)
pytest                             # all tests
pytest tests/test_chunking.py::test_never_crosses_page   # one test
claude mcp list                    # Supabase MCP shows "✔ Connected"
pip install -r requirements-evals.txt      # Ragas, only for eval runs
python evals/run_evals.py [--mode vector] [--gate]   # all metrics on the golden set (paid, over $1 a run)
python evals/run_evals.py --write-baseline A B C     # baseline.json from three results files (no calls)
```

## Project structure

```
citewise/
  config.py       # every tunable: chunk size, overlap, k, RRF constant, model names, DEV_OWNER_ID
  db.py           # connection and every write query (documents, chunks)
  extract.py      # extract_pages(path) -> list[Page]
  chunking.py     # chunk_pages(pages) -> list[Chunk]
  embeddings.py   # embed_documents(texts), embed_query(text)        (only Voyage caller)
  ingest.py       # ingest_pdf(path, owner_id) -> IngestResult (id, new or existing, counts, warnings)
  retrieve.py     # retrieve(query, owner_id, mode, k) -> list[RetrievedChunk]   (all search SQL)
  answer.py       # generate(question, chunks) -> Answer; verify_citations(raw, chunks)  (only Anthropic caller)
  pipeline.py     # ask(question, owner_id, mode) -> Result   — the single entry point
evals/            # golden.json, hit_rate.py, run_evals.py, judge.py (builds Ragas and the judge), baseline.json
tests/            # unit tests
scripts/          # smoke_test.py and other runnable scripts
supabase/
  config.toml     # created by `supabase init`
  migrations/     # <timestamp>_<name>.sql, e.g. ..._initial_schema.sql
docs/             # PRD.md, specs/, decisions/ (ADRs)
data/             # PDFs, git-ignored
```

## Code style

Plain functions, type hints, small dataclasses passed between modules, and no framework magic. Every tunable comes from `config.py`, never a literal.

```python
from dataclasses import dataclass

from citewise import config


@dataclass(frozen=True)
class Chunk:
    page: int
    chunk_index: int
    content: str


def chunk_pages(pages: list[Page]) -> list[Chunk]:
    """Split each page into ~CHUNK_TOKENS chunks; a chunk never crosses a page break."""
    ...
```

- `snake_case` for functions and modules, `PascalCase` for dataclasses, `UPPER_CASE` for config constants.
- No linter or formatter yet. Match the surrounding code.

## Testing strategy

- **Framework:** pytest, with tests in `tests/` named `test_<module>.py`.
- **Unit tests (no network):** chunking (size, overlap, never across pages), RRF merge, citation verification, content hashing.
- **Smoke test:** `scripts/smoke_test.py` checks that the DB, Voyage and Anthropic all answer.
- **Evals:** the eval harness calls `pipeline.ask()` over the golden set and reports Ragas scores plus two deterministic metrics (hit rate at 5, citation validity). CI compares results against `evals/baseline.json`.
- No coverage target. Every pure-logic function gets a test before it's relied on.

## Boundaries

- **Always:** keep `.env.example` in sync with every variable read; keep `owner_id` on every table, filtered by `config.DEV_OWNER_ID` until auth exists; run `pytest` before committing; put schema changes in a `supabase/migrations/` file, write SQL in `db.py` and search SQL in `retrieve.py`.
- **Ask first:** adding any dependency beyond anthropic, voyageai, psycopg, pypdf, cryptography, fonttools, python-dotenv, pytest, langchain-text-splitters and tokenizers; schema changes; applying SQL to the database (through MCP or otherwise); starting the next setup or build step.
- **Never:** read, print, echo or commit `.env` or any key; write code before the owner says go; call Voyage or Anthropic outside `embeddings.py` and `answer.py` (one exception: the eval judge in `evals/judge.py`); run DDL that isn't in a migration file; apply migrations from app code or a Vercel build step; reintroduce Tiger Data or Timescale.

## Success criteria (v1 definition of done)

- [x] One PDF in, a cited answer out, from a plain Python script (`scripts/ask.py`, 2026-12-17)
- [x] 20+ golden questions with reference answers, including some the document cannot answer
- [x] Vector-only, keyword-only and hybrid retrieval compared on that set, in one table (README, "Retrieval comparison", 2026-12-31)
- [x] Every citation machine-checked against the retrieved text (`answer.verify_citations`, 2026-12-17)
- [x] Ragas faithfulness, answer relevancy, context precision and context recall on every run
- [x] CI fails when a score drops past the threshold (proven 2026-12-31)
- [ ] Two users cannot see each other's documents
- [ ] Deployed, with a README holding the architecture diagram and the comparison table

## Milestones

| Dates | Milestone |
|---|---|
| Nov 14–21 | Setup, then core script: one PDF in, a cited answer out; first 20 golden questions drafted |
| Nov 22–Dec 20 | Hybrid search compared on the golden set (kept light for the Dec 11 Java final). Moved from Dec 11 to Dec 20 on 2026-12-11, when retrieval started late. |
| Dec 12–Jan 10 | FastAPI endpoints, a minimal Python UI, Ragas, the CI gate, per-user isolation, deployment |
| From Jan 11 | Reranking, compared on the golden set |

## Open questions

1. **Vercel shapes the remaining choices.** To verify against the Vercel and Supabase docs when the deployment spec is written; none of this is checked yet:
   - **UI:** Vercel runs serverless functions, so a long-running Streamlit server probably doesn't fit. A FastAPI app (API plus served HTML) probably does.
   - **Database connections:** serverless functions usually connect through Supabase's transaction pooler, and psycopg may need prepared statements turned off for that.
   - **Limits:** function request-body size and timeouts may cap PDF upload size and ingestion time.
   - **Compiled packages:** `cryptography` and `cffi` are compiled, and the pinned set needs Python 3.11 or later (`docs/decisions/001-cryptography-for-aes-pdfs.md`). Check that Vercel's Python runtime installs them. `fontTools` adds 23 MB installed and has a pure-Python wheel; check which wheel Vercel picks and how it counts against the function size limit (`docs/decisions/002-fonttools-for-broken-character-maps.md`).
2. **Dependency allowlist vs `requirements.txt`.** `langchain-text-splitters` (chunking) and `tokenizers` (token counting) were approved 2026-11-22, and `cryptography`, with its dependencies `cffi` and `pycparser`, for AES-encrypted PDFs (2026-12-03), and `fonttools` to repair broken character maps (2026-12-05). Resolved 2026-12-18: `aiohttp`, `aiolimiter` and `tenacity` are `voyageai`'s own dependencies, so they're approved with it; `ragas` is approved for eval runs only (`docs/decisions/004-ragas-for-evals.md`).
3. Auth approach (Supabase Auth + RLS, or your own login): decided later, per the plan. The other half, Ragas embeddings for Voyage, was resolved 2026-12-18 with a small adapter in `evals/judge.py`.

Resolved 2026-11-21: schema migrations live in `supabase/migrations/` and are applied with the Supabase CLI (Option B in the MCP spec). This replaces the setup plan's `sql/` directory for schema files.

Resolved 2026-12-05. Status after the ingest spec (2026-12-10):

- **Unreadable characters** (labels such as `[math letter or digit]`, counted in `Page.unreadable`; `docs/decisions/002-fonttools-for-broken-character-maps.md`) are reported three ways. None of them needs a schema change.
  1. An upload summary lists them per page, alongside the empty pages. **Done:** `scripts/ingest.py` prints them.
  2. A citation whose passage holds a label carries a note saying so. **Done:** `Citation.unreadable` is set when the quote holds one of `extract.UNREADABLE_LABELS`, and `scripts/ask.py` prints a fixed note (`docs/specs/answer.md`).
  3. The generation prompt tells Claude that a label marks a missing character, so it mustn't guess the character. **Done:** rule 5 of `answer.SYSTEM_PROMPT`.
- **Page numbers in citations:** citations show the PDF's own page label, e.g. "iii" or "247", from pypdf's `reader.page_labels`. pypdf returns "1", "2", … for PDFs that define no labels. The physical position is stored too, for opening the PDF at the right page.
  - **Done:** `chunks.page_label` (migration `20261208071412_add_chunks_page_label.sql`), filled from `Page.label`.
  - **Done:** `Page.number`'s comment now says "1-based physical position in the PDF".
