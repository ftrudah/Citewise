# ADR-002: Add `fontTools` to repair PDFs whose character maps split characters in half

## Status

Accepted (owner-approved 2026-12-05)

## Date

2026-12-05

## Context

- A PDF font's ToUnicode map says which text each glyph stands for. Its destinations are UTF-16BE (ISO 32000-1 §9.10.3), so a character above U+FFFF, such as the math italic 𝑥 (U+1D465), takes two halves (a surrogate pair). Some PDFs give a glyph only one half.
- pypdf 7.1.0 decodes these maps with `errors="surrogatepass"` (`parse_bfchar` in `pypdf/_cmap.py`), so the lone halves reach Citewise's text. The Voyage tokenizer then raises `TypeError: TextInputSequence must be str` and the whole PDF fails. This was code-review finding 4 on `scripts/show_chunks.py`.
- Real example: LibreOffice bug 148980's `1.pdf`, a math worksheet exported by WPS Office with Cambria Math. Plain pypdf gives 75 halves and no math letters. Its map also shifts second halves onto the next glyph: 𝐵's entry holds the second half of 𝐴. Rejoining neighboring halves therefore produces wrong text (`𝐴𝐵` where the PDF shows `𝐴𝐵𝐶𝐷`). Research: `docs/research/surrogate-characters.md`.
- The embedded font program usually keeps its own character table (its `cmap`), separate from the PDF's map. In the WPS PDF it gives every broken glyph exactly one character.
- The owner rejected answers that drop or blank the lost character, and on 2026-12-05 chose fontTools and three test PDFs.
- The PRD's Boundaries make any dependency beyond the listed ones "Ask first".

## Decision

Install pypdf's `fonts` extra, which is `fonttools`:

```bash
pip install "pypdf[crypto,fonts]==7.1.0"
```

In `requirements.txt`, pin `pypdf[crypto,fonts]==7.1.0` and `fonttools==4.69.1`. fontTools has no required dependencies.

`citewise/extract.py` then does this for each page:

1. **Extract** the page as before. A page without halves costs one regex scan and nothing else.
2. **Repair** a page with halves from each of its fonts that qualify: a Type0 font with an Identity-H or Identity-V encoding, a ToUnicode map, and an embedded TrueType program (`FontFile2`).
   - With an Identity encoding, the 2-byte code is the CID (§9.7.5.2, NOTE 2).
   - `CIDToGIDMap` turns the CID into a glyph index: `/Identity` (the default), or a stream of 2-byte, high-byte-first entries (Table 117).
   - fontTools' `getGlyphOrder()` turns the glyph index into a glyph name, and `getBestCmap()`, read in reverse, turns the name into a character.
   - Only bfchar entries whose destination holds a half are replaced, by adding a bfchar block to the map in memory. Healthy entries are kept even where the font disagrees.
   - A collection (`ttcf`) is matched by PostScript name after removing the subset tag, the six capitals and "+" of §9.6.4.
   - Each font is parsed at most once per PDF.
3. **Extract again**, then **label** any half that's left with the kind of character it came from, using the groups in `docs/research/high-surrogate-key.csv`:
   - `[math letter or digit]`
   - `[emoji or symbol]`
   - `[CJK character]`
   - `[private-use glyph]`
   - `[rare character]`
   - `[unreadable character]` for a second half alone
4. **Count** the labels in `Page.unreadable`, a new field that defaults to 0. `scripts/show_chunks.py` prints them per page.

- **Version chosen:** 4.69.1, released 2026-11-25, the current release on PyPI on 2026-12-05. MIT license. It needs Python 3.11 or later, which matches ADR-001's floor.
- **Size:** 23 MB installed. PyPI has compiled wheels and a pure-Python `py3-none-any` wheel. The compiled modules are optional accelerators for curves, feature files and variable fonts; the repair only reads tables (`fontTools.ttLib`).

## Alternatives considered

### Rejoin neighboring halves (Python's own `surrogatepass` round trip, or `ftfy`)

- Pros: no new dependency, a few lines of code.
- Cons: it's only right when both halves belong to one character. On the WPS PDF it turned `𝐴𝐵𝐶𝐷` into `𝐴𝐵` without any warning.
- Rejected: silently wrong text is worse than a visible label.

### pypdfium2 instead of pypdf

- Pros: a different extractor, Apache-2.0/BSD-3.
- Cons: on the WPS PDF it returned 4 of the 75 math letters and dropped the rest silently, e.g. `( − 3)` for `(𝑥 − 3)`. It would also replace the approved extractor.
- Rejected.

### Labels only, with no repair

- Pros: no new dependency.
- Cons: the reader still loses the character. The owner asked for the character back.
- Kept as the fallback for halves the repair can't fix.

### Find broken entries with pypdf's own map parser

- Pros: exactly what pypdf decodes.
- Cons: `_parse_to_unicode` and `Font` live in private modules (`pypdf/_cmap.py`, `pypdf/generic/_font.py`).
- Rejected: Citewise parses bfchar entries itself, following §9.10.3, and uses only pypdf's public object API.

### PyMuPDF, or OCR

- Rejected: PyMuPDF is AGPL-3.0 and about 110 MB. OCR needs system binaries or a GPU, a poor fit for Vercel.

## Consequences

- Verified 2026-12-05 on the three owner-chosen PDFs (`tests/test_extract_real_pdfs.py`, which skips when they're missing):
  - The WPS PDF gives all 75 math letters and no labels.
  - The control PDF, CTAN `unimath-symbols.pdf`, matches plain pypdf on all 69 pages, 9,993 characters above U+FFFF.
  - The PDFBox 5747 file still gives `𝑋̂`.
- Installing fontTools also switches on pypdf's own fontTools code paths. For extraction, the only one is CFF Type1 fonts (`FontFile3` with `/Type1C`) that have no ToUnicode map: pypdf now reads their encoding from the font instead of warning. Verified: `show_chunks.py` output on the docent handbook is byte-for-byte unchanged in all six earlier test runs.
- What isn't repaired, so it gets labels instead:
  - fonts without an embedded TrueType program, including CFF (`FontFile3`) fonts;
  - fonts whose program has no `cmap` table, which is common in subset fonts (the WPS PDF's other five fonts have none, though none of them are broken);
  - fonts with a non-Identity encoding;
  - broken bfrange entries (the one real broken map uses bfchar only);
  - fonts used only inside form XObjects, since only the page's own fonts are checked;
  - glyphs the font gives more than one character.
- The font program is untrusted input. It's parsed only when a page has halves, lazily, and any failure falls back to labels.
  - **Measured 2026-12-05:** a crafted 616-byte font, inside a 2 KB PDF, whose table maps every code point above U+FFFF to one glyph took 1.3 s and 164 MB to parse. fontTools caps a table at U+10FFFF, which bounds one font.
  - Nothing bounded the number of such fonts in one PDF, so `config.MAX_FONTS_PARSED_PER_PDF` (8) caps the fontTools parses per PDF, and fonts past the cap keep their labels. The worst case is about 10 s of CPU, with memory freed between fonts.
  - The owner confirmed 8 on 2026-12-05. The one real broken PDF has one broken font. Raise the cap if real PDFs need more.
- `Page` gains `unreadable`. The ingest spec must decide how to warn the user about it, as for empty pages.
- The labels go into chunk text, so they're embedded and can be quoted in answers. That's the intent: the reader sees a character is missing and what kind it was.
- With the real PDFs present, `pytest` takes about 8 s instead of under 1 s, mostly the 69-page control.
- **Unverified:** whether Vercel's Python build picks the compiled or the pure-Python wheel, and how 23 MB counts against its function size limit. Tracked in PRD open question 1.

## Update 2026-12-30: pypdf 7.2.0

The pin moved from 7.1.0 to 7.2.0 for GHSA-vxwm-8m4v-3m2w (https://github.com/advisories/GHSA-vxwm-8m4v-3m2w). The repair still applies: on 7.2.0, `parse_bfchar` still decodes with `errors="surrogatepass"` and a later entry still replaces an earlier one, and the real-PDF tests pass. No other pin moved. The versions above are what was decided at the time.

Text extracted from the five local PDFs is identical to 7.1.0's except for spacing on three pages of the CDC golden PDF. The owner accepted that without re-ingesting or re-baselining.

## Sources

- ISO 32000-1:2008 (Adobe's free copy): https://opensource.adobe.com/dc-acrobat-sdk-docs/pdfstandards/PDF32000_2008.pdf. Sections used:
  - §9.10.3, ToUnicode CMaps, including its `<3A51> <D840DC3E>` example;
  - §9.7.5.2, NOTE 2 (Identity-H codes are CIDs, and with an Identity `CIDToGIDMap` they're glyph indices);
  - Table 117 (`CIDToGIDMap`);
  - §9.6.4 (subset tags).
- fontTools `TTFont` and `TTCollection` docs: https://fonttools.readthedocs.io/en/latest/ttLib/ttFont.html, https://fonttools.readthedocs.io/en/latest/ttLib/ttCollection.html. The `getBestCmap` and `getGlyphOrder` docstrings and the `FontBuilder` example (used by the tests) were read from the installed 4.69.1 package.
- fontTools on PyPI: https://pypi.org/project/fonttools/
- pypdf 7.1.0 package metadata (installed `METADATA`): `Requires-Dist: fonttools ; extra == "fonts"`
- The test PDFs and the package comparison: `docs/research/surrogate-characters.md`
