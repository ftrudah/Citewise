"""Answer a question from retrieved chunks and check every quote in code. The only Anthropic caller."""

import unicodedata
from dataclasses import dataclass
from uuid import UUID

from citewise import config
from citewise.extract import UNREADABLE_LABELS
from citewise.retrieve import RetrievedChunk

NOT_IN_DOCUMENT = "The document doesn't contain an answer to this question."
UNVERIFIED_WARNING = "Some citations could not be verified."


class AnswerError(Exception):
    """A call that produced no usable answer. The message is fixed text, never model output."""


@dataclass(frozen=True)
class Citation:
    label: str  # "S2", as the model returned it
    chunk_id: int | None  # None when the label wasn't one we sent
    document_id: UUID | None
    filename: str | None
    page: int | None  # 1-based physical position, for opening the PDF
    page_label: str | None  # the PDF's label, or str(page) when the label is empty
    quote: str  # untrusted model output
    verified: bool
    reason: str | None  # "unknown source" | "quote too short" | "quote not found" | None
    unreadable: bool  # the quote holds a label from extract.UNREADABLE_LABELS


@dataclass(frozen=True)
class Statement:
    text: str  # untrusted model output
    citations: list[Citation]


@dataclass(frozen=True)
class Answer:
    answerable: bool
    statements: list[Statement]
    warning: str | None

    @property
    def text(self) -> str:
        """The answer as one string (what Ragas scores)."""
        return " ".join(s.text for s in self.statements) if self.answerable else NOT_IN_DOCUMENT


def _normalize(text: str) -> str:
    """NFKC (ligatures become letters), then every whitespace run becomes one space."""
    return " ".join(unicodedata.normalize("NFKC", text).split())


def _labelled(chunks: list[RetrievedChunk]) -> dict[str, RetrievedChunk]:
    """Per-request source labels, S1 for the best chunk."""
    return {f"S{n}": chunk for n, chunk in enumerate(chunks, start=1)}


def _check_shape(raw) -> None:
    """Model output is untrusted: structured outputs make a bad shape rare, not impossible."""

    def nonempty_str(value) -> bool:
        return isinstance(value, str) and value.strip() != ""

    ok = (
        isinstance(raw, dict)
        and isinstance(raw.get("answerable"), bool)
        and isinstance(raw.get("statements"), list)
        # An unanswerable answer has nothing to show; an answerable one must have something.
        and bool(raw["statements"]) == raw["answerable"]
        and all(
            isinstance(s, dict)
            and nonempty_str(s.get("statement"))
            and isinstance(s.get("citations"), list)
            and s["citations"]
            and all(isinstance(c, dict) and isinstance(c.get("source"), str) and nonempty_str(c.get("quote"))
                    for c in s["citations"])
            for s in raw["statements"]
        )
    )
    if not ok:
        raise AnswerError("model returned an unexpected shape")


def _citation(label: str, quote: str, chunk: RetrievedChunk | None) -> Citation:
    unreadable = any(mark in quote for mark in UNREADABLE_LABELS)
    if chunk is None:
        return Citation(label, None, None, None, None, None, quote, False, "unknown source", unreadable)
    wanted = _normalize(quote)
    if len(wanted.split()) < config.MIN_QUOTE_WORDS:
        reason = "quote too short"
    elif wanted not in _normalize(chunk.content):
        reason = "quote not found"
    else:
        reason = None
    page_label = chunk.page_label or str(chunk.page)
    return Citation(label, chunk.chunk_id, chunk.document_id, chunk.filename, chunk.page, page_label,
                    quote, reason is None, reason, unreadable)


def verify_citations(raw: dict, chunks: list[RetrievedChunk]) -> Answer:
    """Pure: check the model's parsed JSON against the chunks sent. Raises AnswerError on a bad shape."""
    _check_shape(raw)
    sources = _labelled(chunks)
    statements = [
        Statement(s["statement"], [_citation(c["source"], c["quote"], sources.get(c["source"])) for c in s["citations"]])
        for s in raw["statements"]
    ]
    all_verified = all(c.verified for s in statements for c in s.citations)
    return Answer(raw["answerable"], statements, None if all_verified else UNVERIFIED_WARNING)
