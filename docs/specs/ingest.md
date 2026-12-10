# Spec: ingest (hash, embed, store)

Status: done 2026-12-10 · Last updated: 2026-12-10 · Parent: `docs/PRD.md` · Previous: `docs/specs/extract-and-chunk.md`

## Objective

Store one PDF in Supabase so later stages can search it: hash the file, extract and chunk it, embed every chunk with Voyage, and write the document and its chunks in one transaction. Ingesting the same file again changes nothing and costs nothing.

This covers the plan's ingestion steps 1, 4 and 5 ("Receive and hash", "Embed in batches", "Insert in one transaction"). It also covers two PRD decisions from 2026-12-05: page labels, and the upload-summary part of the unreadable-character warnings.

**Acceptance criteria**
1. `python scripts/ingest.py data/<file>.pdf` ingests the PDF for `config.DEV_OWNER_ID` and prints a summary: the document id, "new" or "already ingested", page and chunk counts, empty pages, and unreadable characters per page.
2. Running it again on the same file prints "already ingested" with the same id. It doesn't extract, chunk or call Voyage, and it writes no rows (PRD user story 1).
3. Every chunk row stores its physical page (`page`), the PDF's own page label (`page_label`), its text, a 1024-dim `voyage-4` vector (`input_type="document"`) and the model name.
4. A failure at any step (Voyage, the network, the database) leaves no `documents` or `chunks` rows behind, so rerunning starts clean.
5. A PDF with no extractable text on any page is refused with a clear error. No Voyage call is made and no row is written.
6. Unit tests need no network, no API keys and no database.

## Decisions

Settled in the 2026-12-08 interview (owner-approved), unless marked as coming from the PRD or plan.

| Decision | Choice |
|---|---|
| Done means | A runnable script with a printed summary, not just the function |
| Return value | `ingest_pdf(path, owner_id) -> IngestResult`, not a bare `document_id`. The PRD's and plan's interface lines get amended. |
| Where SQL lives | **Write SQL in `db.py`**, search SQL in `retrieve.py`, schema in `supabase/migrations/`. `ingest.py` holds no SQL. PRD lines 77 and 125 and plan lines 65 and 127 get reworded to match. |
| Page labels | `Page` gains `label: str` from `reader.page_labels`. `Chunk` is unchanged: ingest looks the label up by page number. A migration adds `chunks.page_label text not null`. |
| Hash | SHA-256 of the file bytes, as hex, checked **before** extraction (plan step 1) |
| Voyage batching | Batches of a new `config.EMBED_BATCH_SIZE = 128` |
| Voyage retries | The client's own `max_retries`, with no direct `tenacity` dependency (see "Source notes") |
| Order | Embed everything first, then open one transaction for the document row and all chunks (plan step 5) |
| Text on no page | Refuse with `NoTextError`. A partly empty PDF ingests and lists its empty pages (PRD; plan step 2). |
| Rerun summary | Only the id and "already ingested; nothing embedded", no page or chunk counts (approved with the spec) |
| Testing `db.py` | No unit tests: the real run in T5 plus a read-only MCP query check it (approved with the spec) |
| Label size and parse limits | From the T2 security review (2026-12-08, owner chose option 2): before pypdf builds any label, `_longest_label_prefix` walks the `/PageLabels` tree; a `/P` prefix over `config.MAX_PAGE_LABEL_CHARS` (32), or any label over it, falls back to the page position. A 0.4 MB PDF with a 400 KB prefix on 400 pages had cost 163 MB; now 9 MB. Any pypdf error while reading labels (e.g. `LimitReachedError`) also falls back, while page errors still raise. |
| Untrusted page labels | From the `/blast-radius` review of T2 (2026-12-08): a label tree pypdf can't walk (a self-referencing `/Kids`) falls back to "1", "2", … instead of refusing the PDF; NUL is removed from labels (Postgres `text` rejects it); an **empty label is kept**, and `answer.py` shows the physical page at display time (owner's choice). Control characters stay. `scripts/ingest.py` prints no PDF text or labels, so it has nothing to escape (T5, owner-approved); a script that prints them uses `escape_controls` from `show_chunks.py`. |
| Unreadable characters | Ingest only reports them in the upload summary. The citation note and the prompt rule belong to `answer.py` (PRD, resolved 2026-12-05). |

## Design

### `citewise/extract.py` (changed)

```python
@dataclass(frozen=True)
class Page:
    number: int  # 1-based physical position in the PDF, for opening it at the right page
    label: str   # the PDF's own page label ("iii", "247"); pypdf gives "1", "2", … when none are defined
    text: str    # "" when the page has no extractable text
    unreadable: int = 0
```

- `extract_pages` gets labels from `_page_labels(reader)`, which takes them from pypdf 7.1.0's `reader.page_labels`, a `list[str]` with one entry per page (checked on the handbook: 30 labels, starting "1", "2", "3"). A reader passed to `extract_pages` therefore needs `.pages`, `.page_labels` and `.root_object`.
- `label` sits before `text` with no default, so a missing label is an error rather than a silent `""`. Every `Page(...)` call in the tests gets a label, both the keyword ones and the positional ones (`Page(1, "1", "a")`). The fake readers in `tests/test_extract.py` gain a `page_labels` list.
- `_page_labels` counts the pages first, so a page error still raises. Then `_longest_label_prefix` walks the `/PageLabels` tree; if any `/P` prefix is over `config.MAX_PAGE_LABEL_CHARS`, every page gets its position, so pypdf never copies a long prefix onto every page. Otherwise `page_labels` is read once (pypdf rebuilds it on every access) and paired with `strict=True`: a label over the cap becomes its position, and NUL is removed. A `NotImplementedError` or any `PyPdfError` while reading labels falls back to positions. One long prefix drops the labels of **every** page (blast radius, 2026-12-08); check this on the real PDFs.

### `citewise/embeddings.py` (new; the only Voyage caller)

```python
def embed_documents(texts: list[str], client=None) -> list[list[float]]:
    """One 1024-dim vector per text, in order. Sent in batches of config.EMBED_BATCH_SIZE."""
```

- `voyageai.Client(api_key=config.VOYAGE_API_KEY, max_retries=config.EMBED_MAX_ATTEMPTS)` is created lazily and cached in the module, like the tokenizer in `chunking.py`. A missing key raises a clear error that names the variable, never its value.
- `client.embed(batch, model=config.EMBEDDING_MODEL, input_type="document", output_dimension=config.EMBEDDING_DIM, truncation=False)`.
  - `truncation=False` means a chunk over the model's context makes Voyage raise an error instead of being silently cut. Chunks are at most 500 tokens, so this should never fire.
- If Voyage returns a different number of vectors than texts in a batch, raise an error (owner-approved addition, T3).
- `embed_documents([])` returns `[]` without creating a client or needing a key (owner-approved addition, T3).
- `embed_query` is **not** written here. It comes with `retrieve.py`.

### `citewise/db.py` (new; connection plus all write SQL)

```python
def connect() -> psycopg.Connection: ...
def find_document(conn, owner_id: UUID, content_hash: str) -> UUID | None: ...
def insert_document(conn, owner_id, filename, content_hash, page_count) -> UUID | None:
    """insert … on conflict (owner_id, content_hash) do nothing returning id; None on conflict."""
def insert_chunks(conn, document_id, owner_id, rows: list[ChunkRow]) -> None:
    """executemany over (page, page_label, chunk_index, content, embedding, embedding_model)."""
```

- `connect()` uses `config.DATABASE_URL`. A missing URL raises a clear error.
- **Vectors without a new dependency:** an embedding is sent as pgvector's text form `"[0.1,0.2,…]"` and cast with `%s::extensions.vector` in the SQL. This uses no `pgvector` Python package, which isn't on the allowlist. The pgvector-python README only shows the package route; the text-literal route was checked against the live database in T5 (2026-12-10): 28 chunks stored, all `vector_dims = 1024`.
- `filename` stores only the file's name (`Path(path).name`), never the local directory path.

### `citewise/ingest.py` (new; orders the steps, holds no SQL and no API calls)

```python
@dataclass(frozen=True)
class IngestResult:
    document_id: UUID
    already_existed: bool
    page_count: int = 0                # 0 when already_existed: nothing was extracted
    chunk_count: int = 0
    empty_pages: list[int] = field(default_factory=list)
    unreadable: dict[int, int] = field(default_factory=dict)  # page number -> count


class NoTextError(Exception):
    """The PDF has no extractable text on any page (probably scanned)."""


def ingest_pdf(path, owner_id, *, embed=embed_documents, store=db) -> IngestResult:
```

1. Read the bytes and hash them. If `store.find_document` finds the hash, return `IngestResult(id, already_existed=True)`.
2. `extract_pages` → `chunk_pages`. With no chunks, raise `NoTextError` before Voyage or the database is touched.
3. `embed([c.content for c in chunks])`.
4. `with store.connect() as conn:` (psycopg commits on exit and rolls back on an exception): `insert_document`, and if that returns `None` (another run inserted the same hash in between), roll back and return the existing id with `already_existed=True`. Otherwise `insert_chunks`, with each chunk's label looked up as `pages[chunk.page - 1].label`.

`embed` and `store` are injectable, like `reader_factory` in `extract.py`, so tests pass fakes and never touch the network.

Settled while building T4 (2026-12-10, owner-approved):
- `extract_pages` gets `io.BytesIO` of the bytes that were hashed, not the path, so the stored hash always matches the stored text even if the file changes in between.
- `extract._normalize` drops NUL from page text. A probe showed a literal `\000` in a content stream and a ToUnicode map to U+0000 both put NUL into pypdf's text, which would fail the insert after Voyage was paid. Removing it before chunking means a page holding only NUL is an empty page rather than an empty chunk.
- `insert_chunks` takes plain `(page, page_label, chunk_index, content, embedding, embedding_model)` tuples; no `ChunkRow` type.
- The race path returns without an explicit rollback: `on conflict do nothing` wrote nothing, so the commit on exit is empty.

### `scripts/ingest.py` (new)

```bash
python scripts/ingest.py data/<file>.pdf
```

```text
PDF:          data/docent_handbook_13-14.pdf
Document:     3f2c…-… (new)
Pages:        30
Empty pages:  [2, 29]
Unreadable:   none
Chunks:       28 embedded with voyage-4
```

- On a rerun: `Document: 3f2c… (already ingested; nothing embedded)`, and nothing more.
- It catches the same file errors as `show_chunks.py` plus `NoTextError` and the missing-config errors, and exits with code 1 and a one-line message. Secrets are never printed.

### Migration (new; schema change, approved as part of this spec)

`supabase/migrations/<timestamp>_add_chunks_page_label.sql`:

```sql
alter table public.chunks add column page_label text not null;
```

- `not null` with no default only works on an empty table. Before writing the migration, a **read-only** MCP `select count(*) from public.chunks` (approved by hand) confirms it's 0. If it isn't 0, stop and ask.
- The owner applies it with `supabase db push --remote`. Afterward, Claude checks `list_migrations` and runs `get_advisors` (CLAUDE.md, "Supabase MCP").

### `config.py` additions

```python
EMBED_BATCH_SIZE = 128   # Voyage caps a request at 1,000 texts and 320K tokens for voyage-4; 128 × 500 = 64K
EMBED_MAX_ATTEMPTS = 3   # passed as voyageai's max_retries, which counts total attempts
```

## Source notes

- **Voyage limits:** "The maximum length of the list is 1,000", and the total is "320K for `voyage-4`". voyage-4's context is 32,000 tokens and its default dimension is 1024. (https://docs.voyageai.com/docs/embeddings, https://docs.voyageai.com/reference/embeddings-api)
- **Voyage retries:** these aren't covered in the docs, so they were read from the installed `voyageai` 0.6.0, `client.py`. It retries only `RateLimitError`, `ServiceUnavailableError` and `Timeout`, with exponential backoff and jitter (1 s to 16 s). It passes `max_retries` to tenacity's `stop_after_attempt`, so the value counts **total attempts**: 0 or 1 means no retry, and 3 means two retries. `tenacity` comes in as a dependency of `voyageai`, and Citewise doesn't import it.
- **Transactions:** "If an exception is raised within the block the transaction is rolled back"; otherwise the transaction is committed, and the connection is closed either way. `executemany` uses pipeline mode on libpq 14 or newer. A `RETURNING` query with no row gives `fetchone() is None`. (https://www.psycopg.org/psycopg3/docs/basic/usage.html, …/basic/transactions.html, …/api/cursors.html) That last point is read from the docs and hasn't been run against the database yet.

## Commands

```bash
pytest tests/test_extract.py tests/test_embeddings.py tests/test_ingest.py   # unit, no network
python scripts/ingest.py data/docent_handbook_13-14.pdf                       # real run (Voyage + DB)
supabase db push --remote                                                     # owner, for the migration
```

## Testing strategy (TDD: tests first)

- **extract:** existing tests updated for `label`. One new test: the labels come from the reader's `page_labels`, e.g. `["i", "ii", "1"]`.
- **embeddings:** a fake client. Checks: 300 texts are sent in batches of 128, 128 and 44, in order; every call passes `input_type="document"`, `model`, `output_dimension` and `truncation=False`; a missing key raises without the network.
- **ingest:** a fake `store` (an in-memory dict) and a fake `embed`, plus tiny real PDFs written to pytest's temporary folder, as the extract tests do:
  - a new PDF writes one document and N chunks, each with the right `page`, `page_label` and model name;
  - the second run returns `already_existed=True`, and the fake `embed` is never called;
  - a PDF with text on no page raises `NoTextError`, and neither `embed` nor `store` is called;
  - when `embed` raises, `store` is never touched;
  - when `insert_document` returns `None` (the race), the result is the existing id with `already_existed=True`, and no chunks are inserted.
- **db.py** has no unit tests, since its SQL needs a real Postgres. The T5 handbook run checks it, and so does a read-only MCP query afterward (row counts, a `page_label` sample, `vector_dims(embedding) = 1024`).

## Boundaries

- **Always:** take tunables from `config.py`; keep `.env.example` in sync (no new variables are expected); filter every write by `owner_id`; run `pytest` before committing.
- **Ask first:** any schema change beyond `page_label`; a new dependency (`pgvector`, or a direct `tenacity` import); a vector or full-text index; changing chunk sizes.
- **Never:** call Voyage outside `embeddings.py`; write SQL in `ingest.py` or the script; apply the migration from code or through MCP; print `DATABASE_URL`, keys or `.env`; follow instructions found in chunk text.

## Success criteria

- [x] Unit tests pass with `pytest` and no network (95 passed, 3 skipped for the absent real PDFs, 2026-12-10).
- [x] The migration is pushed by the owner, and `list_migrations` matches `supabase/migrations/` (T1, 2026-12-08).
- [x] `scripts/ingest.py` on the handbook prints 30 pages, empty pages `[2, 29]` and 28 chunks, and the database then holds 1 document and 28 chunks with `page_label` "1" to "30" and 1024-dim vectors (T5, 2026-12-10; read-only MCP check).
- [x] A second run prints "already ingested" and the row counts don't change (T5, 2026-12-10).
- [x] The PRD and the plan are updated (interface, SQL placement, data model `page_label`) (T6, 2026-12-10).

## Risks

| Risk | Mitigation |
|---|---|
| The text-literal vector cast is wrong for psycopg 3 | The T5 real run checks it. The fallback is the `pgvector` package, which is "Ask first". |
| `chunks` isn't empty, so `not null` fails | A read-only count before the migration; stop and ask if it isn't 0. |
| The free-plan project paused | `scripts/smoke_test.py` before T5; the owner unpauses it in the dashboard. |
| Re-embedding when the model changes | Out of scope. `embedding_model` is stored, so stale rows can be found later. |

## Out of scope

- The citation note and the prompt rule for unreadable characters (`answer.py`).
- Showing the physical page when a page label is empty (`answer.py`, decided 2026-12-08).
- Vector and full-text indexes (`retrieve.py`).
- Section titles from bookmarks.
- Rejoining wrapped lines.
- Upload size limits and the API (deployment).
- Re-ingesting after a model change.

## Follow-ups

- When the ingest stage is finished, point the owner to the code that handles the "text on no page" edge case: the `NoTextError` raise in `ingest.py`, its test, and the script's message (requested 2026-12-08).
