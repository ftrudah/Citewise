"""Print a PDF's chunks with their page numbers, for the owner to review before embedding.

Run from the repo root:
    python scripts/show_chunks.py data/<file>.pdf            # summary + every chunk
    python scripts/show_chunks.py data/<file>.pdf --head 5   # summary + first 5 chunks

Needs no API keys and no database. The first run downloads the Voyage tokenizer from
Hugging Face into ~/.cache/huggingface. Later runs still check the Hub for updates (the
"unauthenticated requests" warning); once it's cached, HF_HUB_OFFLINE=1 skips that.
"""

import argparse
import os
import sys
import unicodedata
from pathlib import Path

from pypdf.errors import DependencyError, PyPdfError

# Running `python scripts/show_chunks.py` puts scripts/ on sys.path, not the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from citewise import config  # noqa: E402
from citewise.chunking import chunk_pages  # noqa: E402
from citewise.extract import empty_pages, extract_pages  # noqa: E402


def escape_controls(text: str) -> str:
    """Show control and invisible format characters (ESC, BEL, a lone \\r, bidi overrides) as <U+XXXX>.

    Chunk text comes from untrusted PDFs. Printed raw, these characters could move the
    cursor, hide or reorder text, or retitle the terminal, so the review wouldn't show
    what actually gets embedded. Newlines and tabs pass through.
    """
    return "".join(
        c if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf") else f"<U+{ord(c):04X}>"
        for c in text
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Print a PDF's chunks with their page numbers.")
    parser.add_argument("pdf", type=Path, help="path to the PDF, e.g. data/<file>.pdf")
    parser.add_argument("--head", type=int, metavar="N", help="print only the first N chunks")
    args = parser.parse_args()
    if args.head is not None and args.head < 0:
        parser.error("--head must be 0 or more")

    try:
        pages = extract_pages(args.pdf)
    # What reading a PDF can raise when the file, not the code, is the problem:
    #   OSError: missing file or a directory.
    #   PyPdfError: empty or corrupt PDF, or one that needs a password to open.
    #   DependencyError: AES-encrypted, but `cryptography` isn't installed (not a PyPdfError).
    #   ValueError: malformed AES encryption data, raised by `cryptography`.
    #   NotImplementedError: encryption pypdf doesn't support, e.g. certificate-based.
    except (OSError, PyPdfError, DependencyError, ValueError, NotImplementedError) as error:
        parser.exit(1, f"cannot read {args.pdf}: {error}\n")
    chunks = chunk_pages(pages)
    blank = empty_pages(pages)
    unreadable = ", ".join(f"page {p.number} ({p.unreadable})" for p in pages if p.unreadable)
    tokens = [c.token_count for c in chunks]

    print(f"PDF:          {args.pdf}")
    print(f"Pages:        {len(pages)}")
    print(f"Empty pages:  {blank if blank else 'none'}")
    # Characters the PDF gives only half of, shown in the text as labels like [math letter or digit].
    print(f"Unreadable:   {unreadable or 'none'}")
    print(f"Chunks:       {len(chunks)}")
    if tokens:
        print(
            f"Tokens/chunk: min {min(tokens)} · avg {sum(tokens) / len(tokens):.1f} · "
            f"max {max(tokens)} (limit {config.CHUNK_TOKENS})"
        )
    else:
        print("Tokens/chunk: n/a (no chunks)")

    shown = chunks if args.head is None else chunks[: args.head]
    if len(shown) < len(chunks):
        print(f"Showing:      first {len(shown)} of {len(chunks)} chunks")
    for chunk in shown:
        print(f"\n[chunk {chunk.chunk_index} · page {chunk.page} · {chunk.token_count} tokens]")
        print(escape_controls(chunk.content))


if __name__ == "__main__":
    try:
        main()
        sys.stdout.flush()  # flush inside the try, so a broken pipe is caught here
    except BrokenPipeError:
        # The reader quit early (`| head`, or q in `less`). Point stdout at devnull so the
        # flush at exit doesn't fail again; see "Note on SIGPIPE" in Python's signal docs.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(1)
