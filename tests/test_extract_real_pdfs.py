"""citewise/extract.py on three real PDFs with broken or healthy math characters. No network.

The PDFs aren't committed: two have no stated license, so they're for local testing only. Each
test skips unless its file is in data/real-pdfs/ (git-ignored). Download them from:
  wps-cambria-math-148980.pdf  https://bugs.documentfoundation.org/attachment.cgi?id=179989
  unimath-symbols.pdf          https://mirrors.ctan.org/macros/unicodetex/latex/unicode-math/unimath-symbols.pdf
  pdfbox-5747-reduced.pdf      https://issues.apache.org/jira/secure/attachment/13074261/PDFBOX-5747-unicode-surrogate-with-diacritic-reduced.pdf
See docs/research/surrogate-characters.md for what each one contains.
"""

from pathlib import Path

import pytest
from pypdf import PdfReader

from citewise.extract import extract_pages

DATA = Path(__file__).resolve().parent.parent / "data" / "real-pdfs"


def local_pdf(name):
    path = DATA / name
    if not path.exists():
        pytest.skip(f"{name} isn't in data/real-pdfs/; see this file's docstring")
    return path


def math_characters(text):
    return sum(1 for c in text if 0x1D400 <= ord(c) <= 0x1D7FF)


def test_wps_pdf_recovers_every_math_letter():
    # WPS Office export with Cambria Math: plain pypdf gives 75 halves and no math letters.
    pages = extract_pages(local_pdf("wps-cambria-math-148980.pdf"))

    assert [p.unreadable for p in pages] == [0]
    assert math_characters(pages[0].text) == 75
    assert "将方程𝑥2 − 6𝑥－1 = 0" in pages[0].text
    assert "平行四边形𝐴𝐵𝐶𝐷中，∠𝐴的" in pages[0].text


def test_healthy_math_pdf_is_unchanged():
    # Control: 9,993 healthy characters above U+FFFF. Every page must match plain pypdf exactly.
    path = local_pdf("unimath-symbols.pdf")

    pages = extract_pages(path)
    plain = [p.extract_text(extraction_mode="plain").replace("\r\n", "\n").strip() for p in PdfReader(path).pages]

    assert [p.text for p in pages] == plain
    assert sum(p.unreadable for p in pages) == 0
    assert sum(1 for p in pages for c in p.text if ord(c) > 0xFFFF) == 9_993


def test_math_letter_with_accent_keeps_its_order():
    pages = extract_pages(local_pdf("pdfbox-5747-reduced.pdf"))

    assert [(p.text, p.unreadable) for p in pages] == [("\U0001d44b̂", 0)]  # 𝑋 then combining ^
