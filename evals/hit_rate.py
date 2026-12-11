"""Score retrieval with hit rate at k over the answerable questions in evals/golden.json."""


def _collapse(text: str) -> str:
    # pypdf ends every printed line with a newline, so quotes are compared with whitespace collapsed.
    return " ".join(text.split())


def is_hit(chunks, entry: dict, filename: str) -> bool:
    """True when a chunk from `filename` on entry["page_label"] contains entry["quote"]."""
    quote = _collapse(entry["quote"])
    if not quote:  # "" is in every string, so an empty quote would hit on any chunk
        raise ValueError(f"golden entry {entry['id']} has an empty quote")
    return any(
        c.filename == filename and c.page_label == entry["page_label"] and quote in _collapse(c.content)
        for c in chunks
    )


def hit_rate(results: dict, golden: dict) -> float:
    """results maps question id -> retrieved chunks. Hits ÷ answerable questions; unanswerable are skipped."""
    filename = golden["source"]["filename"]
    answerable = [q for q in golden["questions"] if q.get("answerable", True)]
    if not answerable:
        raise ValueError("the golden set has no answerable questions")
    return sum(is_hit(results[q["id"]], q, filename) for q in answerable) / len(answerable)
