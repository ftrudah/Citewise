# Todo: answer (cited answers with verified quotes)

Plan: `tasks/plan.md` · Spec: `docs/specs/answer.md` · Previous: `tasks/archive/`

- [x] **T0: merge the citation-checker agent (owner)**
  - Branch `citation-checker-agent` (commit `e460293`, plus its review fix) is unmerged. The owner merges its PR, so `.claude/agents/` has the agent on `main` before T6.
  - Verify: `git show origin/main:.claude/agents/` lists it.
  - Files: none in this stage

- [x] **T1: config settings + `extract.UNREADABLE_LABELS`, test-first (Claude)**
  - Tests first (`tests/test_extract.py`): `UNREADABLE_LABELS` holds exactly the six strings `_label` can return.
  - Then add `GENERATION_EFFORT`, `GENERATION_MAX_TOKENS` and `MIN_QUOTE_WORDS` to `config.py` (spec values), and export the tuple from `extract.py`, with `_label` using it. No behaviour change.
  - Verify: the full `pytest`, with no network; the existing extract tests pass unchanged.
  - Files: `citewise/config.py`, `citewise/extract.py`, `tests/test_extract.py`

- [x] **T2: dataclasses + `verify_citations`, test-first (Claude)**
  - Tests first (`tests/test_answer.py`), pure, with canned `RetrievedChunk`s from the CDC falls text:
    - an exact match, spaces for line breaks, and the NFKC ligature verify;
    - a curly quote, a case change and an ellipsis fail with `"quote not found"`;
    - an unknown label fails with `"unknown source"` and the chunk fields are `None`;
    - a 3-word quote fails with `"quote too short"`;
    - `[rare character]` in a quote sets `unreadable`;
    - an empty `page_label` becomes `str(page)`;
    - two citations in one statement are each checked against their own chunk;
    - each shape error raises `AnswerError` (including `answerable` false with statements, and true with none);
    - `Answer.text` joins statements, or gives `NOT_IN_DOCUMENT`.
  - Then write `AnswerError`, `Citation`, `Statement`, `Answer`, `NOT_IN_DOCUMENT`, `UNVERIFIED_WARNING` and `verify_citations` in `citewise/answer.py`. No client yet.
  - Verify: `pytest tests/test_answer.py`, then the full `pytest`, with no network. `/security-and-hardening` and `/interrogate` run.
  - Files: `citewise/answer.py`, `tests/test_answer.py`

- [x] **T3: `generate`: one call and its failure modes, test-first (Claude)**
  - Tests first, with a fake client that records each request and returns canned responses:
    - the request: config model, effort and max tokens, `SCHEMA` in `output_config.format`, `SYSTEM_PROMPT` as `system`, no `temperature`, chunks wrapped as `<source id="S1">`, and no filename, page label or chunk id anywhere in `messages`;
    - all citations verified: one call, no warning;
    - zero chunks: no call, `answerable=False`;
    - refusal, `max_tokens`, bad JSON and an SDK `APIError` each raise `AnswerError` with the spec's fixed message.
  - From T2's security review: `json.loads` can raise `RecursionError` on deeply nested output, not only `ValueError`; both become `"model returned invalid JSON"` (add a test).
  - Then write `SCHEMA`, `SYSTEM_PROMPT` (the spec's five rules), the cached default client and `generate` without the retry (a failed citation is returned as `verified=False` with the warning for now).
  - Verify: the full `pytest`, with no network. `/security-and-hardening` and `/interrogate` run.
  - Files: `citewise/answer.py`, `tests/test_answer.py`

- [x] **T4: the retry turn, test-first (Claude)**
  - Tests first:
    - a failure then a success gives two calls and a verified answer with no warning;
    - the second request repeats the first messages, appends the first response's content blocks unchanged as the assistant turn, then a user turn listing `statement <i>, citation <j> (<label>): <reason>`, which never contains the model's quote;
    - a failure on both attempts gives two calls, `verified=False` and `UNVERIFIED_WARNING`;
    - never more than two calls.
  - Then add the retry to `generate`.
  - Verify: the full `pytest`, with no network. `/security-and-hardening` and `/interrogate` run.
  - Files: `citewise/answer.py`, `tests/test_answer.py`

**Checkpoint after T4:** `answer.py` is complete against fakes; full `pytest` passes; owner review before wiring.

- [x] **T5: `pipeline.ask` + `scripts/ask.py`, test-first (Claude)**
  - Tests first:
    - `tests/test_pipeline.py`: with fake `retrieve` and `generate`, the retrieved chunks are what `generate` gets and what `Result.contexts` holds;
    - `tests/test_ask_script.py`, following `test_ingest_script.py`: the printed citation line (`filename p.<page_label>: "<quote>"`), the verified and unverified marks, the unreadable note, the warning, `NOT_IN_DOCUMENT`, control characters in a statement or quote escaped, and an `AnswerError` printed as one line.
  - Then write `citewise/pipeline.py` and `scripts/ask.py` (`--mode`, default from the plan's open question).
  - Verify: the full `pytest`, with no network. `/security-and-hardening` runs.
  - Files: `citewise/pipeline.py`, `scripts/ask.py`, `tests/test_pipeline.py`, `tests/test_ask_script.py`

- [x] **T6: live check (owner watches; needs T0)**
  - **Done 2026-12-17:** q01 gave one verified citation to p.42 (1 call, 4,146 in / 103 out, $0.00047); u01 gave `NOT_IN_DOCUMENT` (1 call, 4,249 in / 17 out, $0.00043). All 10 sources sent were CDC chunks. Citation-checker (run from `.claude/agents/citation-checker.md` through a general agent, because the session's agent list predates the merge): PASS, 1 SUPPORTED, no injection text. No retry happened, so the thinking-block replay is still untested live.
  - `python scripts/smoke_test.py`, then `python scripts/ask.py` on golden q01 and u01. Under a cent.
  - Expected: q01 gives at least one verified citation to page 42; u01 prints `NOT_IN_DOCUMENT`; each answer's `usage` puts it under $0.005.
  - Then run the citation-checker agent on both outputs. Fix or get the owner's call on anything it finds.
  - If a true quote fails (hyphenation, punctuation), record it and stop: a looser match is "Ask first".
  - Verify: the spec's live success criteria are met.
  - Files: none, unless a fix is needed

- [ ] **T7: docs (Claude)**
  - Spec source note: the installed SDK (`anthropic` 2.8.0) has no `temperature` parameter on `messages.create` (checked with `inspect.signature` at T3), which supports the skill's claim; still unconfirmed on a docs page.
  - Update CLAUDE.md "Project state" (answer and pipeline done, `scripts/ask.py`, the new tests, the next stage), the PRD's two open `answer.py` items and project structure, and tick the spec's success criteria with the live numbers.
  - Verify: the docs match the code; full `pytest` passes.
  - Files: `CLAUDE.md`, `docs/PRD.md`, `docs/specs/answer.md`
