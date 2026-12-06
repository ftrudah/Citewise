# Research: characters that break as UTF-16 surrogate halves (finding 4)

Status: implemented 2026-12-05 in `citewise/extract.py` (repair from the font's own table, then labels; decision in `docs/decisions/002-fonttools-for-broken-character-maps.md`) · Date: 2026-12-05 · Related: code-review finding 4 on `scripts/show_chunks.py`

## The problem

pypdf decodes each font's character map (its `ToUnicode` CMap) as UTF-16 with `errors="surrogatepass"` (`pypdf/_cmap.py`). When the map is broken, the extracted text can contain surrogate halves (U+D800–U+DFFF). The Voyage tokenizer then raises `TypeError: TextInputSequence must be str`, and the whole PDF fails.

Only characters above U+FFFF are stored as two halves. Basic characters such as `+`, Latin letters or digits can't break this way.

## What a real PDF showed

Test file: LibreOffice bug 148980's `1.pdf`, a Chinese math worksheet. It was created by WPS Office ("WPS 文字") and its equations use the Cambria Math font.

- **The broken map.** The PDF's map gives most math letters only their first half (`D835`). It also puts the second halves on the *next* glyph code: glyph `0724` is really 𝐵, but it maps to the second half of 𝐴.
- **The font's own table is correct.** The embedded font file still has its own Unicode table, separate from the PDF's map. Reading it recovers every glyph exactly: `0723` 𝐴, `0724` 𝐵, `0754` 𝑥, `07D9` 𝛼, and so on.

| Method | Math letters recovered | Halves left | Same text |
|---|---|---|---|
| pypdf as Citewise uses it | 0 | 75 | `将方程\ud8352 − 6\ud835－1 = 0` (tokenizer crashes) |
| Rejoining adjacent halves | wrong | 0 | `平行四边形𝐴𝐵中`: 𝐶 and 𝐷 silently lost |
| pypdfium2 | 4 | 0 | `( − 3)`: the 𝑥 silently dropped |
| **pypdf + repair from the font's own table** | **75** | **0** | `将方程𝑥2 − 6𝑥－1 = 0`, `平行四边形𝐴𝐵𝐶𝐷中，∠𝐴的` |

**Conclusion.** The exact answer key is inside each PDF: the embedded font's Unicode table (its `cmap`). A global key can't replace it, because a lone first half like `D835` could be any of 996 characters.

Rejoining adjacent halves is only right when both halves really belong to one character. In this real PDF it produced wrong text without any warning.

## The answer key files

Both files are generated from Python 3.12's Unicode database (Unicode 15.0.0) and Unicode's `Blocks-15.0.0.txt`, not typed by hand.

- **`math-alphanumerics-key.csv`** lists all 996 characters in Mathematical Alphanumeric Symbols (U+1D400–U+1D7FF). Columns:
  - the character and its two UTF-16 halves;
  - its Unicode name;
  - its plain equivalent (NFKC: 𝑥 → `x`);
  - a priority.

  The priorities are:
  - **1** for the 111 math italic letters and symbols. All 15 broken glyphs in the real PDF are in this group.
  - **2** for the 835 other styles (bold, script, fraktur, double-struck, sans-serif, monospace).
  - **3** for the 50 styled digits.

  The block has 28 gaps, because some letters already existed elsewhere in Unicode; for example, italic h is U+210E PLANCK CONSTANT. Those can't break this way.
- **`high-surrogate-key.csv`** has one row for each first half (237 with assigned characters). Each row gives the range of characters that half covers, the Unicode blocks in that range, and a placeholder label.

### What the key can and can't do

- **It can't** identify the character behind a lone half. `D835` alone means "one of 996 math letters or digits".
- **It can** replace a bare "�" with a meaningful label, for example `[math letter or digit]` for `D835`, `[emoji or symbol]` for `D83C`–`D83E`, or `[CJK character]` for `D840`–`D87E`.
- **It can** supply test data, since every at-risk character is listed with its halves.
- **It can** support plain-letter search later. Keyword search for `x` won't match `𝑥`, so mapping to the plain equivalent may matter for the keyword half of retrieval. This is undecided.

### Most likely sources in Citewise's PDFs

This ranking is reasoned from how the characters are used and from the PDFs below. Frequency hasn't been measured.

| Rank | First half | Block | Typical source |
|---|---|---|---|
| 1 | `D835` | Mathematical Alphanumeric Symbols | Equation fonts: Cambria Math (Word, WPS), unicode-math in LaTeX |
| 2 | `D83C`–`D83E` | Emoji and pictographs | Modern documents and slides (pypdf issue #1872 hit `D83D`) |
| 3 | `D840`–`D87E` | CJK Unified Ideographs Extensions B–F | Chinese, Japanese or Korean text with rare characters |
| 4 | `DB80`–`DBFF` | Supplementary Private Use Areas | Icon or custom fonts |
| 5 | `D834`, `D83B` and others | Musical symbols, Arabic math letters, historic scripts | Specialist texts |

## Test PDFs to choose from

| PDF | License | What pypdf 7.1.0 extracts | Good for |
|---|---|---|---|
| [LibreOffice 148980 `1.pdf`](https://bugs.documentfoundation.org/attachment.cgi?id=179989) ([bug](https://bugs.documentfoundation.org/show_bug.cgi?id=148980)), 1 page, 1.1 MB | None stated: **local testing only** | 75 broken halves (case C plus false pairs) | The real-world failure; proving a repair recovers 𝑥, 𝐴𝐵𝐶𝐷, 𝛼 |
| [CTAN `unimath-symbols.pdf`](https://mirrors.ctan.org/macros/unicodetex/latex/unicode-math/unimath-symbols.pdf) ([package](https://ctan.org/pkg/unicode-math)), 69 pages, 2.7 MB | LPPL 1.3c | 9,993 math characters, all healthy | A positive control: a fix must leave these unchanged |
| [PDFBOX-5747 `invchar.pdf`](https://issues.apache.org/jira/secure/attachment/13065606/invchar.pdf) and [reduced version](https://issues.apache.org/jira/secure/attachment/13074261/PDFBOX-5747-unicode-surrogate-with-diacritic-reduced.pdf) ([issue](https://issues.apache.org/jira/browse/PDFBOX-5747)), 2–7 KB | None stated: **local testing only** | One healthy 𝑋 with a combining accent | A tiny check that a fix doesn't reorder accents |
| [pypdf issue #1872](https://github.com/py-pdf/pypdf/issues/1872) | None stated | Not tested: the linked PDF is no longer online | Shows emoji halves (`D83D`) happen in the wild |

The three test cases (A split pair, B unmapped code, C cut-short entry) can also be generated inside a unit test, so no binary fixture needs to be committed.

## Packages (separate research session, Sonnet, medium effort)

Tested hands-on in a throwaway virtualenv against the A, B and C test PDFs. Claims beyond PyPI metadata weren't checked against docs.

| Package | Result | License | Verdict |
|---|---|---|---|
| fontTools 4.69.1 | Reads the embedded font's Unicode table. It recovered all 75 characters in the real PDF, combined with pypdf (tested with pypdf 7.2.0; the project pins 7.1.0, which extracts the same 75 halves) | MIT, pure Python, 23 MB installed | The only exact fix found for real broken maps |
| ftfy 6.3.1 | Rejoins pairs; lone halves become "�" | Apache-2.0, pure Python | Same as the stdlib; rejoining can be wrong (see above) |
| pypdfium2 5.15.2 | Got the synthetic case A right; on the real PDF it recovered only 4 of 75 math letters, and the rest were missing (e.g. the 𝑥 in "(𝑥 − 3)") | BSD-3/Apache-2.0, 5.4 MB wheel | Not a fix: silent loss |
| pdfminer.six, pdfplumber | Dropped the character or emitted `(cid:N)` | MIT | No better than pypdf |
| PyMuPDF 2.2 | "�" for every case | **AGPL-3.0** or commercial; ~110 MB | Reject |
| OCR (pytesseract, rapidocr, pix2tex, nougat, marker) | Not tested | Various | Need system binaries, PyTorch or a GPU; poor fit for Vercel |

## Sources

- Unicode blocks, version 15.0.0: https://www.unicode.org/Public/15.0.0/ucd/Blocks.txt
- Mathematical Alphanumeric Symbols chart: https://www.unicode.org/charts/PDF/U1D400.pdf
- Python `unicodedata` (Unicode 15.0.0 in Python 3.12): https://docs.python.org/3.12/library/unicodedata.html
- Related bug reports: [LibreOffice 148980](https://bugs.documentfoundation.org/show_bug.cgi?id=148980), [PDFBOX-5747](https://issues.apache.org/jira/browse/PDFBOX-5747), [Poppler 46521](https://bugs.freedesktop.org/show_bug.cgi?id=46521), [pypdf #1872](https://github.com/py-pdf/pypdf/issues/1872)
