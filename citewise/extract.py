"""Turn a PDF into one Page per PDF page, keeping page numbers for citations."""

import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from fontTools.ttLib import TTCollection, TTFont
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, IndirectObject, NameObject

from citewise import config


@dataclass(frozen=True)
class Page:
    number: int  # 1-based physical position in the PDF, for opening it at the right page
    label: str  # the PDF's own page label ("iii", "247"), as a reader would cite it
    text: str  # "" when the page has no extractable text
    unreadable: int = 0  # characters the PDF gives only half of; `text` shows a label for each


def extract_pages(path: str | Path, reader_factory=PdfReader) -> list[Page]:
    """One Page per PDF page, in order. Never skips a page.

    `reader_factory(path)` must return an object with `.pages`, each page having
    `.extract_text(**kwargs) -> str`; `.page_labels`, one string per page; and `.root_object`,
    whose `.get("/PageLabels")` gives the label tree or None (pypdf 7.2.0's PdfReader by default).

    Some PDFs map a glyph to half of a two-part (UTF-16 surrogate) character, which the
    tokenizer rejects. Those pages are repaired from the embedded font's own character table
    where possible, and any half left over becomes a label such as "[math letter or digit]"
    (docs/decisions/002-fonttools-for-broken-character-maps.md).
    """
    reader = reader_factory(path)
    parsed: set[int] = set()  # fonts already given to fontTools, by id()
    labels = _page_labels(reader)
    pages = []
    for number, (page, label) in enumerate(zip(reader.pages, labels, strict=True), start=1):
        text = page.extract_text(extraction_mode="plain")
        if _HALF.search(text) and _repair_fonts(page, parsed):
            text = page.extract_text(extraction_mode="plain")
        text, unreadable = _HALF.subn(lambda match: _label(match.group()), text)
        pages.append(Page(number=number, label=label, text=_normalize(text), unreadable=unreadable))
    return pages


def empty_pages(pages: list[Page]) -> list[int]:
    """Page numbers with no extractable text, for the user-facing warning."""
    return [p.number for p in pages if not p.text]


def _page_labels(reader) -> list[str]:
    """The PDF's own page labels, one per page. pypdf gives "1", "2", … when none are defined.

    Labels come from the untrusted PDF. A label tree pypdf can't read, a prefix too long to copy
    onto every page, or a label over config.MAX_PAGE_LABEL_CHARS falls back to the page position,
    rather than refusing a PDF whose text is fine. NUL is removed (Postgres text rejects it). An
    empty label is kept; answer.py shows the physical page instead. Read once: pypdf rebuilds the
    whole list on every access.
    """
    positions = [str(n) for n in range(1, len(reader.pages) + 1)]  # page errors still raise here
    try:
        if _longest_label_prefix(reader) > config.MAX_PAGE_LABEL_CHARS:
            return positions
        labels = reader.page_labels
    # pypdf 7.2.0: NotImplementedError for a /Kids tree nested 100 deep (e.g. a self-loop);
    # PyPdfError such as LimitReachedError for a label object too big to parse.
    except (NotImplementedError, PyPdfError):
        return positions
    return [
        label.replace("\x00", "") if len(label) <= config.MAX_PAGE_LABEL_CHARS else position
        for label, position in zip(labels, positions, strict=True)
    ]


def _longest_label_prefix(reader) -> int:
    """Length of the longest /P prefix in the /PageLabels tree, found without building a label.

    pypdf's page_labels builds prefix + number for every page before checking its length, and puts
    the prefix in a warning when it rejects the label, so one long prefix in a small PDF costs that
    work on every page. (7.2.0 drops labels over 512 characters, so they no longer pile up in
    memory.) Each object is visited once (by its object number), so a tree that refers back to
    itself still ends.
    """
    longest, seen = 0, set()
    stack = [reader.root_object.get("/PageLabels")]
    while stack:
        node = stack.pop()
        if isinstance(node, IndirectObject):
            if node.idnum in seen:
                continue
            seen.add(node.idnum)
            node = node.get_object()
        if isinstance(node, DictionaryObject):
            prefix = node["/P"] if "/P" in node else None  # [] resolves an indirect /P
            if isinstance(prefix, (str, bytes)):
                longest = max(longest, len(prefix))
            stack.extend(node.raw_get(key) for key in ("/Kids", "/Nums") if key in node)
        elif isinstance(node, ArrayObject):
            stack.extend(node)
    return longest


def _normalize(text: str) -> str:
    """Light normalization only: CRLF to LF, drop NUL (Postgres text rejects it), strip the page.
    Paragraph breaks stay."""
    return text.replace("\r\n", "\n").replace("\x00", "").strip()


# --- Repairing broken ToUnicode maps --------------------------------------------------------
#
# ISO 32000-1:2008 (https://opensource.adobe.com/dc-acrobat-sdk-docs/pdfstandards/PDF32000_2008.pdf):
#   §9.10.3   ToUnicode destinations are UTF-16BE, so a character above U+FFFF takes two halves.
#   §9.7.5.2  With an Identity-H or Identity-V encoding, each 2-byte code is the glyph's CID.
#   Table 117 CIDToGIDMap is /Identity (the default) or a stream of 2-byte, high-byte-first glyph
#             indices, one per CID.
#   §9.6.4    A subset font's name starts with six capitals and "+", e.g. "DCWGQU+CambriaMath".

_HALF = re.compile("[\ud800-\udfff]")
_BFCHAR_BLOCK = re.compile(rb"beginbfchar(.*?)endbfchar", re.DOTALL)
_BFCHAR_ENTRY = re.compile(rb"<([0-9A-Fa-f]{4})>\s*<([0-9A-Fa-f\s]*)>")
_SUBSET_TAG = re.compile(r"^[A-Z]{6}\+")


def _repair_fonts(page, parsed: set[int]) -> bool:
    """Fix the page's fonts whose ToUnicode entries decode to halves. True if any entry changed.

    `parsed` holds the fonts already given to fontTools in this PDF. Each is parsed at most once,
    and at most config.MAX_FONTS_PARSED_PER_PDF in all.
    """
    try:
        fonts = list(page["/Resources"]["/Font"].values())
    except (AttributeError, KeyError, TypeError):  # no font dictionary, or a test's fake page
        return False
    changed = False
    for reference in fonts:
        try:  # the PDF and its fonts are untrusted input; what can't be read keeps its halves
            font = reference.get_object()
            if id(font) in parsed or len(parsed) >= config.MAX_FONTS_PARSED_PER_PDF:
                continue
            broken = _broken_codes(font)
            if not broken:
                continue
            parsed.add(id(font))
            fixes = _font_fixes(font, broken)
        except Exception:
            continue
        if fixes:
            _add_entries(font, fixes)
            changed = True
    return changed


def _cid_font(font):
    return font["/DescendantFonts"][0].get_object()


def _broken_codes(font) -> set[int]:
    """Codes whose ToUnicode bfchar entry holds a half, in a font the repair can handle.

    Only Type0 fonts with an Identity encoding and an embedded TrueType program (FontFile2) qualify;
    for any other font this is empty. bfrange entries aren't checked: the one real broken map we
    have (docs/research/surrogate-characters.md) uses bfchar only.
    """
    if font.get("/Subtype") != "/Type0" or font.get("/Encoding") not in ("/Identity-H", "/Identity-V"):
        return set()
    if "/ToUnicode" not in font or "/FontFile2" not in _cid_font(font)["/FontDescriptor"]:
        return set()
    broken = set()
    for block in _BFCHAR_BLOCK.findall(font["/ToUnicode"].get_data()):
        for code, destination in _BFCHAR_ENTRY.findall(block):
            try:
                text = bytes.fromhex(destination.decode()).decode("utf-16-be", "surrogatepass")
            except ValueError:  # odd-length or invalid hex; pypdf skips these entries too
                continue
            if _HALF.search(text):
                broken.add(int(code, 16))
    return broken


def _font_fixes(font, broken: set[int]) -> dict[int, str]:
    """Code -> character for each broken code, from the embedded TrueType program's own table.

    A glyph that the table gives more than one character, or none, is left alone. That includes
    glyph 0, where a CIDToGIDMap too short for the code lands: OpenType reserves it for the
    "missing glyph" (https://learn.microsoft.com/en-us/typography/opentype/spec/recom), and
    fontTools drops any table entry that points at it.
    """
    cid_font = _cid_font(font)
    program = cid_font["/FontDescriptor"]["/FontFile2"].get_data()
    truetype = _truetype(program, str(font.get("/BaseFont", "")))
    if truetype is None:
        return {}

    gid_table = None  # None means /Identity, the default: the glyph index is the CID
    if "/CIDToGIDMap" in cid_font and cid_font["/CIDToGIDMap"] != "/Identity":
        gid_table = cid_font["/CIDToGIDMap"].get_data()
    glyph_names = truetype.getGlyphOrder()
    characters: dict[str, list[int]] = {}
    for code_point, glyph_name in (truetype.getBestCmap() or {}).items():
        characters.setdefault(glyph_name, []).append(code_point)

    fixes = {}
    for code in broken:
        gid = code if gid_table is None else int.from_bytes(gid_table[2 * code : 2 * code + 2], "big")
        candidates = characters.get(glyph_names[gid], []) if gid < len(glyph_names) else []
        if len(candidates) == 1:
            fixes[code] = chr(candidates[0])
    return fixes


def _truetype(program: bytes, base_font: str) -> TTFont | None:
    """The TrueType font in a FontFile2 program. A collection (b"ttcf") is matched by PostScript name."""
    if program[:4] != b"ttcf":
        return TTFont(BytesIO(program), lazy=True)
    name = _SUBSET_TAG.sub("", base_font.removeprefix("/"))
    for member in TTCollection(BytesIO(program), lazy=True).fonts:
        if "name" in member and member["name"].getDebugName(6) == name:
            return member
    return None


def _add_entries(font, fixes: dict[int, str]) -> None:
    """Append a bfchar block with the fixes to the font's ToUnicode map, in memory only.

    pypdf reads bfchar blocks wherever they appear and a later entry replaces an earlier one
    (`parse_bfchar` in pypdf/_cmap.py, 7.2.0). A new stream object sidesteps the old one's filters.
    """
    entries = b"".join(
        b"<%04X> <%s>\n" % (code, character.encode("utf-16-be").hex().upper().encode())
        for code, character in sorted(fixes.items())
    )
    block = b"\n%d beginbfchar\n%sendbfchar\n" % (len(fixes), entries)
    cmap = DecodedStreamObject()
    cmap.set_data(font["/ToUnicode"].get_data() + block)
    font[NameObject("/ToUnicode")] = cmap


# Every label _label can write; answer.py flags citations whose quote holds one.
# A test keeps this in step with _label.
UNREADABLE_LABELS = (
    "[math letter or digit]",
    "[emoji or symbol]",
    "[CJK character]",
    "[private-use glyph]",
    "[rare character]",
    "[unreadable character]",
)


def _label(half: str) -> str:
    """What a lone half says about the lost character (groups from docs/research/high-surrogate-key.csv)."""
    unit = ord(half)
    if unit == 0xD835:  # U+1D400–U+1D7FF, Mathematical Alphanumeric Symbols
        return "[math letter or digit]"
    if 0xD83C <= unit <= 0xD83E:  # U+1F000–U+1FBFF, emoji and pictographs
        return "[emoji or symbol]"
    if 0xD840 <= unit <= 0xD8BF:  # U+20000–U+3FFFF, CJK ideograph extensions
        return "[CJK character]"
    if 0xDB80 <= unit <= 0xDBFF:  # U+F0000–U+10FFFF, private use
        return "[private-use glyph]"
    if unit <= 0xDBFF:  # any other first half
        return "[rare character]"
    return "[unreadable character]"  # a second half alone says nothing about the character
