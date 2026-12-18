from uuid import UUID

from citewise import pipeline
from citewise.answer import Answer
from citewise.retrieve import RetrievedChunk

OWNER = UUID("00000000-0000-0000-0000-000000000001")
CHUNK = RetrievedChunk(11, UUID(int=1), "a.pdf", 42, "42", "text", 0.9)


def test_ask_sends_the_retrieved_chunks_to_generate_and_returns_them_as_contexts():
    calls = []
    answer = Answer(answerable=False, statements=[], warning=None)

    def fake_retrieve(question, owner_id, mode):
        calls.append(("retrieve", question, owner_id, mode))
        return [CHUNK]

    def fake_generate(question, chunks):
        calls.append(("generate", question, chunks))
        return answer

    result = pipeline.ask("q?", OWNER, "hybrid", retrieve=fake_retrieve, generate=fake_generate)

    assert calls == [("retrieve", "q?", OWNER, "hybrid"), ("generate", "q?", [CHUNK])]
    assert result == pipeline.Result(answer=answer, contexts=[CHUNK])
