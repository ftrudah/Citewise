"""The one entry point: retrieve the owner's chunks, then answer from them."""

from dataclasses import dataclass
from uuid import UUID

from citewise import answer, retrieve as retrieval
from citewise.answer import Answer
from citewise.retrieve import Mode, RetrievedChunk


@dataclass(frozen=True)
class Result:
    answer: Answer
    contexts: list[RetrievedChunk]  # exactly what was sent to the model; Ragas reads .content


def ask(question: str, owner_id: UUID, mode: Mode, *,
        retrieve=retrieval.retrieve, generate=answer.generate) -> Result:
    """Retrieve validates the question; generate answers only from what retrieve found."""
    chunks = retrieve(question, owner_id, mode)
    return Result(generate(question, chunks), chunks)
