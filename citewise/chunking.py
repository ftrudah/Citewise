"""Split pages into token-sized chunks that never cross a page break."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache

from langchain_text_splitters import RecursiveCharacterTextSplitter
from tokenizers import Tokenizer

from citewise import config
from citewise.extract import Page

TOKENIZER_REPO = f"MongoDB/{config.EMBEDDING_MODEL}"


@dataclass(frozen=True)
class Chunk:
    page: int  # the single page this text came from
    chunk_index: int  # 0-based, unique across the document
    content: str
    token_count: int  # Voyage tokens, for review and later tuning


@cache
def _tokenizer() -> Tokenizer:
    tokenizer = Tokenizer.from_pretrained(TOKENIZER_REPO)
    tokenizer.no_truncation()
    return tokenizer


def _count_voyage_tokens(text: str) -> int:
    return len(_tokenizer().encode(text).ids)


def chunk_pages(
    pages: list[Page],
    chunk_tokens: int = config.CHUNK_TOKENS,
    overlap: int = config.CHUNK_OVERLAP,
    count_tokens: Callable[[str], int] | None = None,
) -> list[Chunk]:
    """Split each page on its own; empty pages produce no chunks."""
    if count_tokens is None:
        count_tokens = _count_voyage_tokens
    chunks: list[Chunk] = []
    for page in pages:
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_tokens,
            chunk_overlap=overlap,
            length_function=count_tokens,
        )
        for text in splitter.split_text(page.text):
            chunks.append(
                Chunk(
                    page=page.number,
                    chunk_index=len(chunks),
                    content=text,
                    token_count=count_tokens(text),
                )
            )
    return chunks
