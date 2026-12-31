# Spec: PDF extraction and page-aware chunking

Status: done 2026-12-07 (approved 2026-11-27) · Last updated: 2026-12-07 · Parent: `docs/PRD.md` (first "After setup" task)

## Objective

Turn one PDF into a list of text chunks, each tagged with exactly one page number, ready to embed later. The owner reviews the printed chunks before anything is embedded or stored.

This covers the plan's ingestion steps 2 and 3: "Extract text per page" and "Chunk within pages". Hashing, embedding and storage (steps 1, 4 and 5) belong to `ingest.py`, the next spec.

**Acceptance criteria**
1. Every page of the PDF comes back as a `Page` with its 1-based page number, including pages with no text.
2. Pages with no extractable text (such as scanned images) are reported by number, not silently skipped.
3. No chunk crosses a page break: each chunk's text comes from one page only.
4. Chunks split on paragraph boundaries first, then lines, then words. Each is at most `CHUNK_TOKENS` (500) Voyage tokens, with `CHUNK_OVERLAP` (50) tokens of overlap between neighboring chunks on the same page.
5. `chunk_index` runs 0, 1, 2… across the whole document, matching the `unique (document_id, owner_id, chunk_index)` constraint.
6. One command prints the chunks of a PDF with their page numbers, for the owner to review.
7. No API keys and no database are needed. The only network use is the one-time tokenizer download, which is cached afterward.

## Decisions (owner-approved)

| Decision | Choice |
|---|---|
| Chunking library | `langchain-text-splitters` 1.1.3, `RecursiveCharacterTextSplitter` (approved 2026-11-22) |
| Token counting | Voyage's own `voyage-4` tokenizer, loaded locally with `tokenizers` (approved 2026-11-22) |
| PDF extractor | `pypdf` (pinned in `requirements.txt`), `extraction_mode="plain"`; swap only if the text is poor (PRD) |
| Encrypted PDFs | pypdf's `crypto` extra (`cryptography`) for AES; PDFs that need a password to open stay unsupported (approved 2026-12-03, `docs/decisions/001-cryptography-for-aes-pdfs.md`) |
| Broken character maps | pypdf's `fonts` extra (`fontTools`) repairs map entries that give a glyph half a character, from the embedded font's own table; halves left over become labels such as `[math letter or digit]` and are counted per page (approved 2026-12-05, `docs/decisions/002-fonttools-for-broken-character-maps.md`) |

## Design

### `citewise/extract.py`

```python
@dataclass(frozen=True)
class Page:
    number: int   # 1-based, as a reader would cite it
    text: str     # "" when the page has no extractable text
    unreadable: int = 0  # characters the PDF gives only half of; `text` shows a label for each


def extract_pages(path: str | Path, reader_factory=PdfReader) -> list[Page]:
    """One Page per PDF page, in order. Never skips a page."""
```

- Uses `reader_factory(path)`, which defaults to `pypdf.PdfReader`, and calls `page.extract_text(extraction_mode="plain")` on each page (checked against the installed 7.1.0 signatures). Tests pass a fake factory: any object with `.pages` whose pages have `.extract_text(**kwargs) -> str` works.
- Light normalization only: `\r\n` becomes `\n`, and leading and trailing whitespace is stripped from each page. Paragraph breaks are kept.
- A page whose text is empty after stripping keeps `text=""`. Reporting it is the caller's job (see `empty_pages`).
- A page whose text holds UTF-16 surrogate halves, which the tokenizer rejects, is repaired from the embedded TrueType font's own character table and extracted again. Halves left over become labels naming their kind, such as `[math letter or digit]`, counted in `unreadable`. Reporting them is the caller's job, as for empty pages. What qualifies for repair, and what doesn't: `docs/decisions/002-fonttools-for-broken-character-maps.md`.

```python
def empty_pages(pages: list[Page]) -> list[int]:
    """Page numbers with no extractable text, for the user-facing warning."""
```

### `citewise/chunking.py`

```python
@dataclass(frozen=True)
class Chunk:
    page: int          # the single page this text came from
    chunk_index: int   # 0-based, unique across the document
    content: str
    token_count: int   # Voyage tokens, for review and later tuning


def chunk_pages(
    pages: list[Page],
    chunk_tokens: int = config.CHUNK_TOKENS,
    overlap: int = config.CHUNK_OVERLAP,
    count_tokens: Callable[[str], int] | None = None,
) -> list[Chunk]:
    """Split each page on its own; empty pages produce no chunks."""
```

- A `RecursiveCharacterTextSplitter` with `chunk_size=chunk_tokens`, `chunk_overlap=overlap` and `length_function=count_tokens`. The default separators are `["\n\n", "\n", " ", ""]`.
- The splitter runs once **per page**, so overlap and splitting never reach across a page break.
- `count_tokens` defaults to the Voyage tokenizer: `tokenizers.Tokenizer.from_pretrained("MongoDB/voyage-4")`. That's the same call `voyageai.Client.tokenizer` makes internally, so no API key is needed. It's loaded once and cached in the module. Tests pass in their own counter, so they never touch the network.
- The tokenizer repo is derived from `config.EMBEDDING_MODEL`, so changing the model keeps the token counts consistent.
- **Verified 2026-11-22:** the tokenizer downloads from Hugging Face and loads in under a second, and its count matches `voyageai.Client.count_tokens` (17 = 17 on a sample sentence).

### `scripts/show_chunks.py`

```bash
python scripts/show_chunks.py data/<file>.pdf          # summary + every chunk
python scripts/show_chunks.py data/<file>.pdf --head 5 # summary + first 5 chunks
```

Output: the page count, the empty pages (if any), unreadable characters per page (if any), the chunk count and tokens per chunk (min, average, max), then each chunk as `[chunk 3 · page 2 · 487 tokens]` followed by its text.

## Commands

```bash
pytest tests/test_extract.py tests/test_chunking.py   # unit tests, no network
python scripts/show_chunks.py data/<file>.pdf         # owner review
```

## Testing strategy (TDD: tests first)

Small tests only, with no network and no PDFs on disk:

- **extract:** a fake reader with three pages: text, an empty page, and text with `\r\n`. Checks: three `Page`s numbered 1–3, the empty page kept as `""`, line endings normalized, and `empty_pages` returning `[2]`. The reader is injectable, so no fixture PDF is needed.
- **extract, broken character maps:** each test writes a tiny PDF and TrueType font (built with fontTools' `FontBuilder`) to pytest's temporary folder, so no binary fixture is committed. Covered: a first half alone, WPS-style shifted second halves, healthy entries kept, a `CIDToGIDMap` stream, collections matched by name, five unrepairable cases that become labels, glyph 0 never used as a character, the six label kinds, one parse per font, a repair that lasts across pages, and the per-PDF parse limit (`config.MAX_FONTS_PARSED_PER_PDF`).
- **extract, real PDFs:** `tests/test_extract_real_pdfs.py` checks the three owner-chosen PDFs in `data/real-pdfs/` and skips any that are missing. Its docstring gives the download links.
- **chunking:** a deterministic counter (1 word = 1 token) so sizes are predictable:
  - a short page gives one chunk;
  - a long page gives several chunks, none over `chunk_tokens`;
  - neighboring chunks on one page share overlap text;
  - **two pages never share a chunk**, and no chunk's text spans the page break;
  - `chunk_index` is continuous across pages;
  - paragraph breaks are preferred over mid-paragraph breaks;
  - empty pages produce no chunks.
- **Manual review:** run `show_chunks.py` on `data/docent_handbook_13-14.pdf` and read the output together. That PDF has 30 pages, pages 2 and 29 have no text, and some pages repeat headers (page 3 begins "Page 3 Page 3"). So the review checks the empty-page report and shows how much header noise ends up in chunks.

## Boundaries

- **Always:** take every tunable from `config.py`; keep `extract.py` and `chunking.py` free of I/O beyond reading the PDF and loading the tokenizer.
- **Ask first:** changing the extractor, adding header and footer removal, or changing chunk sizes away from config.
- **Never:** call the Voyage or Anthropic APIs or touch the database here; commit PDFs (`data/` is git-ignored); use `data/docent_handbook_13-14.pdf` for golden questions, eval baselines, committed fixtures or README examples (its license is unknown, so it's for local testing only). The same goes for the WPS worksheet (LibreOffice bug 148980) and the PDFBox 5747 file in `data/real-pdfs/`.

## Success criteria

- [x] Unit tests for extract and chunking pass with `pytest`, with no network. The full suite has 66 tests. Three of them need the PDFs in `data/real-pdfs/` and skip without them.
- [x] `show_chunks.py` runs on a real PDF and every chunk shows one page number. On the handbook it found 30 pages, empty pages `[2, 29]`, and 28 chunks of 11–422 tokens, in under a second.
- [x] The owner has reviewed the printed chunks and either accepted the quality or asked for a change. Accepted 2026-12-07 with no change; findings below and in CLAUDE.md, "Chunk review findings".

## Review (2026-12-07)

- At 500 tokens every page of the handbook fit in one chunk, so splitting and overlap never ran on real text there.
- A one-off run at 150 tokens and 15 overlap forced splits. They fell at line ends, because no page has a blank line. 2 of the 9 splits checked cut mid-sentence; the overlap repeated the line in the next chunk.
- Headers, page numbers and section titles stay in the chunk text on purpose. The owner may use them in citations (see Follow-ups).

## Risks

| Risk | Mitigation |
|---|---|
| `pypdf` plain mode often ends every visual line with `\n` and rarely emits `\n\n`, so "paragraph" splitting can degrade to line splitting | Confirmed in review: the handbook's text has no `\n\n` at all. It didn't matter there, because no page went over 500 tokens. Rejoining wrapped lines is a follow-up, and it's "Ask first". |
| Repeated headers, footers and page numbers end up inside chunks | Confirmed, and kept on purpose (owner, 2026-12-07) as a possible addition to citations. Removing them is "Ask first". |
| The tokenizer download fails offline | It's needed only on first run, then cached in `~/.cache/huggingface`. Tests never download it. |

## Resolved questions

1. **Which PDF for the review?** Resolved 2026-11-27: `data/docent_handbook_13-14.pdf` (UMKC School of Medicine "Fundamentals of Medicine Handbook"). The PDF states no license, so it's for **local testing only**.

## Follow-ups (outside this spec)

- Find 3–4 openly licensed PDFs (CC BY or public domain) before the golden set work starts, and record each one's source and license.
- Ingest spec: carry each page's label through `Page` and `Chunk`, and add the three unreadable-character warnings. Both were decided 2026-12-05 and are recorded under the PRD's open questions.
- Rejoin wrapped lines before chunking, so long pages split at paragraphs and sentences. Judge it on the openly licensed PDFs, whose pages go over 500 tokens, using evals.
- Section titles as an addition to citations, e.g. a section name next to the page label. Use the PDF's bookmarks (`reader.outline`) where they exist; the handbook has none. pypdf sometimes puts a title at the end of the page's text, so "the first line is the section" isn't safe.
