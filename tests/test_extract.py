"""Unit tests for citewise/extract.py. No network. Most use a fake reader; the AES and
broken-font tests write tiny PDFs (and fonts) to pytest's temporary folder."""

from dataclasses import FrozenInstanceError
from io import BytesIO
from pathlib import Path

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTCollection, TTFont
import tracemalloc

from pypdf import PdfReader, PdfWriter
from pypdf.errors import LimitReachedError
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject, TextStringObject

import citewise.extract
from citewise import config
from citewise.extract import Page, empty_pages, extract_pages


class FakePage:
    def __init__(self, text):
        self._text = text
        self.calls = []

    def extract_text(self, **kwargs):
        self.calls.append(kwargs)
        return self._text


class FakeReader:
    def __init__(self, texts, labels=None):
        self.pages = [FakePage(t) for t in texts]
        # pypdf gives "1", "2", … when a PDF defines no page labels.
        self.page_labels = labels or [str(n) for n in range(1, len(texts) + 1)]
        self.root_object = {}  # no /PageLabels tree for the prefix check to walk


THREE_PAGES = [
    "  First page.\n\nSecond paragraph.  \n",
    "   \n\t ",
    "Line one\r\nLine two\r\n\r\nNew paragraph\r\n",
]


def make_factory(texts, opened=None, labels=None):
    reader = FakeReader(texts, labels)

    def factory(path):
        if opened is not None:
            opened.append(path)
        return reader

    return factory, reader


def test_returns_one_page_per_pdf_page_numbered_from_1():
    factory, _ = make_factory(THREE_PAGES)

    pages = extract_pages("doc.pdf", reader_factory=factory)

    assert [p.number for p in pages] == [1, 2, 3]
    assert all(isinstance(p, Page) for p in pages)


def test_each_page_carries_the_pdfs_own_page_label():
    factory, _ = make_factory(THREE_PAGES, labels=["i", "ii", "1"])

    pages = extract_pages("doc.pdf", reader_factory=factory)

    assert [(p.number, p.label) for p in pages] == [(1, "i"), (2, "ii"), (3, "1")]


def test_label_count_not_matching_page_count_raises_instead_of_dropping_pages():
    factory, _ = make_factory(THREE_PAGES, labels=["1", "2"])

    with pytest.raises(ValueError):
        extract_pages("doc.pdf", reader_factory=factory)


class SelfLoopLabelsReader:
    def __init__(self, texts):
        self.pages = [FakePage(t) for t in texts]
        self.root_object = {}

    @property
    def page_labels(self):
        # What pypdf 7.1.0 raises for a /PageLabels /Kids tree whose kid is its own kid.
        raise NotImplementedError("Too deep nesting is not supported.")


def test_unreadable_label_tree_falls_back_to_page_positions_instead_of_refusing_the_pdf():
    reader = SelfLoopLabelsReader(THREE_PAGES)

    pages = extract_pages("doc.pdf", reader_factory=lambda path: reader)

    assert [p.label for p in pages] == ["1", "2", "3"]
    assert pages[0].text == "First page.\n\nSecond paragraph."


class OversizedLabelTreeReader:
    """pypdf reads the pages, but its array limit refuses the separate /PageLabels object."""

    def __init__(self, texts, fail_in):
        self.pages = [FakePage(t) for t in texts]
        self._fail_in = fail_in

    @property
    def root_object(self):
        if self._fail_in == "prefix check":
            raise LimitReachedError("Reached maximum array element count.")
        return {}

    @property
    def page_labels(self):
        raise LimitReachedError("Reached maximum array element count.")


@pytest.mark.parametrize("fail_in", ["prefix check", "page_labels"])
def test_pypdf_error_in_the_label_tree_falls_back_to_page_positions(fail_in):
    reader = OversizedLabelTreeReader(THREE_PAGES, fail_in)

    pages = extract_pages("doc.pdf", reader_factory=lambda path: reader)

    assert [p.label for p in pages] == ["1", "2", "3"]


def test_nul_is_removed_from_labels_because_postgres_text_rejects_it():
    factory, _ = make_factory(THREE_PAGES, labels=["A\x00-1", "ii", "\x00"])

    pages = extract_pages("doc.pdf", reader_factory=factory)

    assert [p.label for p in pages] == ["A-1", "ii", ""]


def test_nul_is_removed_from_text_because_postgres_text_rejects_it():
    # A literal \000 in a content stream, or a ToUnicode map to U+0000, both reach pypdf's text.
    factory, _ = make_factory(["a\x00b", " \x00 "])

    pages = extract_pages("doc.pdf", reader_factory=factory)

    assert [p.text for p in pages] == ["ab", ""]


def test_empty_label_is_kept_for_answer_time_fallback():
    # The PDF spec allows a label with no style and no prefix. answer.py shows the physical page then.
    factory, _ = make_factory(THREE_PAGES, labels=["", "Cover", "Cover"])

    pages = extract_pages("doc.pdf", reader_factory=factory)

    assert [p.label for p in pages] == ["", "Cover", "Cover"]


def write_labelled_pdf(path, prefix, pages=3, layout="nums"):
    """Blank pages whose /PageLabels give every page `prefix` plus a decimal number."""
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=72, height=72)
    prefix_object = TextStringObject(prefix)
    if layout == "indirect_prefix":  # the /P string itself is an indirect object
        prefix_object = writer._add_object(prefix_object)
    style = DictionaryObject({NameObject("/S"): NameObject("/D"), NameObject("/P"): prefix_object})
    if layout == "indirect":  # the label dictionary is an indirect object
        style = writer._add_object(style)
    nums = ArrayObject([NumberObject(0), style])
    if layout == "kids":
        leaf = DictionaryObject({
            NameObject("/Limits"): ArrayObject([NumberObject(0), NumberObject(pages - 1)]),
            NameObject("/Nums"): nums,
        })
        tree = DictionaryObject({NameObject("/Kids"): ArrayObject([writer._add_object(leaf)])})
    else:
        tree = DictionaryObject({NameObject("/Nums"): nums})
    writer._root_object[NameObject("/PageLabels")] = tree
    writer.write(path)
    return path


class LabelsMustNotBeBuilt(PdfReader):
    @property
    def page_labels(self):
        raise AssertionError("pypdf built every label although a prefix was too long")


@pytest.mark.parametrize("layout", ["nums", "indirect", "indirect_prefix", "kids"])
def test_long_label_prefix_skips_pypdfs_labels_and_uses_page_positions(tmp_path, layout):
    prefix = "x" * (config.MAX_PAGE_LABEL_CHARS + 1)
    pdf = write_labelled_pdf(tmp_path / "long.pdf", prefix, layout=layout)

    pages = extract_pages(pdf, reader_factory=LabelsMustNotBeBuilt)

    assert [p.label for p in pages] == ["1", "2", "3"]


def test_short_label_prefix_is_kept(tmp_path):
    pdf = write_labelled_pdf(tmp_path / "short.pdf", "A-")

    assert [p.label for p in extract_pages(pdf)] == ["A-1", "A-2", "A-3"]


def test_label_longer_than_the_cap_becomes_its_page_position():
    long_label = "y" * (config.MAX_PAGE_LABEL_CHARS + 1)
    factory, _ = make_factory(THREE_PAGES, labels=["i", long_label, "iii"])

    pages = extract_pages("doc.pdf", reader_factory=factory)

    assert [p.label for p in pages] == ["i", "2", "iii"]


def test_one_long_prefix_does_not_multiply_into_every_pages_label(tmp_path):
    # Before the prefix check, these 400 pages with a 400 KB prefix allocated 163 MB.
    pdf = write_labelled_pdf(tmp_path / "amplify.pdf", "x" * 400_000, pages=400)

    tracemalloc.start()
    try:
        extract_pages(pdf)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak < 30_000_000


def test_strips_each_page_and_keeps_paragraph_breaks():
    factory, _ = make_factory(THREE_PAGES)

    pages = extract_pages("doc.pdf", reader_factory=factory)

    assert pages[0].text == "First page.\n\nSecond paragraph."


def test_empty_page_is_kept_as_empty_string():
    factory, _ = make_factory(THREE_PAGES)

    pages = extract_pages("doc.pdf", reader_factory=factory)

    assert pages[1] == Page(number=2, label="2", text="")


def test_crlf_becomes_lf():
    factory, _ = make_factory(THREE_PAGES)

    pages = extract_pages("doc.pdf", reader_factory=factory)

    assert pages[2].text == "Line one\nLine two\n\nNew paragraph"
    assert "\r" not in pages[2].text


def test_empty_pages_lists_page_numbers_without_text():
    factory, _ = make_factory(THREE_PAGES)

    pages = extract_pages("doc.pdf", reader_factory=factory)

    assert empty_pages(pages) == [2]


def test_empty_pages_is_empty_when_every_page_has_text():
    assert empty_pages([Page(1, "1", "a"), Page(2, "2", "b")]) == []


def test_calls_extract_text_in_plain_mode():
    factory, reader = make_factory(THREE_PAGES)

    extract_pages("doc.pdf", reader_factory=factory)

    for page in reader.pages:
        assert page.calls == [{"extraction_mode": "plain"}]


@pytest.mark.parametrize("path", ["doc.pdf", Path("doc.pdf")])
def test_passes_path_to_reader_factory(path):
    opened = []
    factory, _ = make_factory(["x"], opened)

    extract_pages(path, reader_factory=factory)

    assert opened == [path]


def test_pdf_with_no_pages_gives_empty_list():
    factory, _ = make_factory([])

    assert extract_pages("doc.pdf", reader_factory=factory) == []


def test_page_is_frozen():
    page = Page(1, "1", "text")

    with pytest.raises(FrozenInstanceError):
        page.text = "changed"


def test_default_reader_factory_is_pypdf_reader():
    import inspect

    from pypdf import PdfReader

    default = inspect.signature(extract_pages).parameters["reader_factory"].default
    assert default is PdfReader


@pytest.mark.parametrize("algorithm", ["AES-128", "AES-256"])
def test_reads_aes_encrypted_pdf_with_empty_password(algorithm, tmp_path):
    # AES needs `cryptography` (pypdf's crypto extra, docs/decisions/001-…). Fails if it's dropped.
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.encrypt(user_password="", owner_password="owner", algorithm=algorithm)
    path = tmp_path / "aes.pdf"
    writer.write(path)

    assert extract_pages(path) == [Page(number=1, label="1", text="")]


# --- Broken ToUnicode maps (code-review finding 4; docs/decisions/002-…) -----------------
#
# A PDF font's ToUnicode map can give a glyph only half of a two-part (UTF-16 surrogate)
# character. These tests build tiny PDFs whose Type0 font embeds a TrueType program made with
# fontTools' FontBuilder, so the repair can read the font's own character table.


def truetype(cmap, ps_name="TestMath"):
    """TrueType font bytes. `cmap` maps code point -> glyph name; glyph IDs follow its order after
    glyph 0, which is always ".notdef"."""
    order = list(dict.fromkeys([".notdef", *cmap.values()]))
    builder = FontBuilder(1000, isTTF=True)  # call order as in fontTools/fontBuilder.py's docstring
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap(cmap)
    empty = TTGlyphPen(None).glyph()
    builder.setupGlyf({name: empty for name in order})
    builder.setupHorizontalMetrics({name: (500, 0) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": ps_name, "styleName": "Regular", "psName": ps_name})
    builder.setupOS2()
    builder.setupPost()
    out = BytesIO()
    builder.save(out)
    return out.getvalue()


def collection(*fonts):
    """A TrueType Collection (a file starting with b"ttcf") holding the given font programs."""
    ttc = TTCollection()
    ttc.fonts = [TTFont(BytesIO(font)) for font in fonts]
    out = BytesIO()
    ttc.save(out)
    return out.getvalue()


def to_unicode(*entries):
    """A ToUnicode CMap with one bfchar block, e.g. to_unicode("<0001> <D835>")."""
    body = "\n".join(entries)
    return (
        "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
        "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        f"{len(entries)} beginbfchar\n{body}\nendbfchar\n"
        "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend"
    ).encode()


def stream(data, extra=b""):
    return b"<< /Length %d %s >>\nstream\n%s\nendstream" % (len(data), extra, data)


def write_pdf(path, codes, cmap, program=None, cid_to_gid=None, pages=1):
    """A PDF whose pages each show `codes` (hex glyph codes) in one Type0/Identity-H font.

    Raw PDF syntax, so pypdf's real parser reads it. Objects: 1 catalog, 2 page tree, 3 contents,
    4 Type0 font, 5 CIDFont, 6 ToUnicode, 7 font descriptor, 8 font program, 9 CIDToGIDMap, then pages.
    """
    name = b"ABCDEF+TestMath"  # a subset font: six capitals and "+" before the font's name
    font_file = b" /FontFile2 8 0 R" if program is not None else b""
    gid_map = b" /CIDToGIDMap 9 0 R" if cid_to_gid is not None else b""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [%s] /Count %d >>"
        % (b" ".join(b"%d 0 R" % (10 + i) for i in range(pages)), pages),
        stream(b"BT /F1 12 Tf 72 700 Td <%s> Tj ET" % codes.encode()),
        b"<< /Type /Font /Subtype /Type0 /BaseFont /%s /Encoding /Identity-H"
        b" /DescendantFonts [5 0 R] /ToUnicode 6 0 R >>" % name,
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /%s /DW 500 /FontDescriptor 7 0 R"
        b" /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >>%s >>"
        % (name, gid_map),
        stream(cmap),
        b"<< /Type /FontDescriptor /FontName /%s /Flags 4 /FontBBox [0 0 1000 1000] /ItalicAngle 0"
        b" /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80%s >>" % (name, font_file),
        stream(program or b"", b"/Length1 %d" % len(program or b"")),
        stream(cid_to_gid or b""),
    ]
    objects += [
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]"
        b" /Resources << /Font << /F1 4 0 R >> >> /Contents 3 0 R >>"
    ] * pages
    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    path.write_bytes(bytes(out))
    return path


MATH_X, MATH_A, MATH_B = "\U0001d465", "\U0001d434", "\U0001d435"  # 𝑥 𝐴 𝐵
FIRST_HALF_ONLY = to_unicode("<0001> <D835>")
LABEL = "[math letter or digit]"


def test_first_half_is_repaired_from_the_embedded_font(tmp_path):
    pdf = write_pdf(tmp_path / "a.pdf", "0001", FIRST_HALF_ONLY, truetype({0x1D465: "x"}))

    assert extract_pages(pdf) == [Page(number=1, label="1", text=MATH_X)]


def test_shifted_second_halves_are_repaired_like_the_wps_pdf(tmp_path):
    # WPS Office's map gives glyph 1 (𝐴) the first half and glyph 2 (𝐵) the second half of 𝐴.
    # Rejoining the halves would read 𝐴 and lose 𝐵; the font's own table says 𝐴 then 𝐵.
    cmap = to_unicode("<0001> <D835>", "<0002> <DC34>")
    pdf = write_pdf(tmp_path / "a.pdf", "00010002", cmap, truetype({0x1D434: "A", 0x1D435: "B"}))

    assert extract_pages(pdf) == [Page(number=1, label="1", text=MATH_A + MATH_B)]


def test_healthy_entries_are_kept_even_when_the_font_disagrees(tmp_path):
    # Glyph 2's map entry is a whole character, so it stays 𝑥 although the font says 𝐀.
    cmap = to_unicode("<0001> <D835>", "<0002> <D835DC65>")
    pdf = write_pdf(tmp_path / "a.pdf", "00010002", cmap, truetype({0x1D434: "A", 0x1D400: "g"}))

    assert extract_pages(pdf) == [Page(number=1, label="1", text=MATH_A + MATH_X)]


def test_cid_to_gid_map_stream_picks_the_glyph(tmp_path):
    # ISO 32000-1 Table 117: 2 bytes per CID, high byte first. CID 1 -> glyph 2 (𝑥), not glyph 1 (𝐴).
    program = truetype({0x1D434: "A", 0x1D465: "x"})
    pdf = write_pdf(tmp_path / "a.pdf", "0001", FIRST_HALF_ONLY, program, b"\x00\x00\x00\x02")

    assert extract_pages(pdf) == [Page(number=1, label="1", text=MATH_X)]


def test_collection_member_is_matched_by_name_without_subset_tag(tmp_path):
    program = collection(truetype({0x1D400: "g"}, "Other"), truetype({0x1D465: "g"}, "TestMath"))
    pdf = write_pdf(tmp_path / "a.pdf", "0001", FIRST_HALF_ONLY, program)

    assert extract_pages(pdf) == [Page(number=1, label="1", text=MATH_X)]


def test_single_font_program_is_used_whatever_its_name(tmp_path):
    # Subset fonts often have no name table, so only collections are matched by name.
    pdf = write_pdf(tmp_path / "a.pdf", "0001", FIRST_HALF_ONLY, truetype({0x1D465: "x"}, "Unrelated"))

    assert extract_pages(pdf) == [Page(number=1, label="1", text=MATH_X)]


@pytest.mark.parametrize(
    "program",
    [
        None,
        b"not a font",
        truetype({}),
        truetype({0x1D465: "x", 0x1D4CD: "x"}),
        collection(truetype({0x1D465: "g"}, "Other")),
    ],
    ids=["no-program", "corrupt-program", "glyph-not-in-font", "two-characters-one-glyph", "no-matching-member"],
)
def test_unrepairable_halves_become_labels(program, tmp_path):
    pdf = write_pdf(tmp_path / "a.pdf", "0001", FIRST_HALF_ONLY, program)

    assert extract_pages(pdf) == [Page(number=1, label="1", text=LABEL, unreadable=1)]


@pytest.mark.parametrize(
    "half, label",
    [
        ("\ud835", "[math letter or digit]"),
        ("\ud83d", "[emoji or symbol]"),
        ("\ud840", "[CJK character]"),
        ("\udb80", "[private-use glyph]"),
        ("\ud800", "[rare character]"),
        ("\udc65", "[unreadable character]"),  # a second half alone says nothing
    ],
)
def test_leftover_half_gets_a_label_naming_its_kind(half, label):
    factory, _ = make_factory([f"a{half}b{half}"])

    assert extract_pages("doc.pdf", reader_factory=factory) == [
        Page(number=1, label="1", text=f"a{label}b{label}", unreadable=2)
    ]


def test_unrepairable_font_is_parsed_once_for_all_pages(tmp_path, monkeypatch):
    calls = []

    def counting_ttfont(*args, **kwargs):
        calls.append(args)
        return TTFont(*args, **kwargs)

    monkeypatch.setattr(citewise.extract, "TTFont", counting_ttfont)
    pdf = write_pdf(tmp_path / "a.pdf", "0001", FIRST_HALF_ONLY, b"not a font", pages=3)

    pages = extract_pages(pdf)

    assert [p.unreadable for p in pages] == [1, 1, 1]
    assert len(calls) == 1


@pytest.mark.parametrize(
    "codes, cmap, cid_to_gid",
    [
        ("0000", to_unicode("<0000> <D835>"), None),  # code 0 is glyph 0
        ("0001", FIRST_HALF_ONLY, b"\x00\x00"),  # map too short for CID 1, so glyph 0
    ],
    ids=["code-is-glyph-0", "short-cid-to-gid-map"],
)
def test_glyph_0_is_never_taken_as_a_character(codes, cmap, cid_to_gid, tmp_path):
    # OpenType reserves glyph 0 for the "missing glyph". This font asks to map 𝑥 to it, which
    # fontTools leaves unencoded, so neither path may turn glyph 0 into a character.
    pdf = write_pdf(tmp_path / "a.pdf", codes, cmap, truetype({0x1D465: ".notdef"}), cid_to_gid)

    assert extract_pages(pdf) == [Page(number=1, label="1", text=LABEL, unreadable=1)]


def test_repaired_font_stays_repaired_on_later_pages(tmp_path, monkeypatch):
    calls = []

    def counting_ttfont(*args, **kwargs):
        calls.append(args)
        return TTFont(*args, **kwargs)

    monkeypatch.setattr(citewise.extract, "TTFont", counting_ttfont)
    pdf = write_pdf(tmp_path / "a.pdf", "0001", FIRST_HALF_ONLY, truetype({0x1D465: "x"}), pages=2)

    assert extract_pages(pdf) == [Page(number=1, label="1", text=MATH_X), Page(number=2, label="2", text=MATH_X)]
    assert len(calls) == 1


def test_font_parse_limit_leaves_labels(tmp_path, monkeypatch):
    # The limit guards against crafted fonts that cost seconds each to parse.
    monkeypatch.setattr(config, "MAX_FONTS_PARSED_PER_PDF", 0)
    pdf = write_pdf(tmp_path / "a.pdf", "0001", FIRST_HALF_ONLY, truetype({0x1D465: "x"}))

    assert extract_pages(pdf) == [Page(number=1, label="1", text=LABEL, unreadable=1)]


def test_unreadable_defaults_to_zero():
    assert Page(1, "1", "a").unreadable == 0


def test_unreadable_labels_lists_exactly_what_label_can_return():
    # answer.py flags citations by these strings, so the tuple must stay in step with _label.
    returned = {citewise.extract._label(chr(unit)) for unit in range(0xD800, 0xE000)}
    assert set(citewise.extract.UNREADABLE_LABELS) == returned
    assert len(citewise.extract.UNREADABLE_LABELS) == 6
