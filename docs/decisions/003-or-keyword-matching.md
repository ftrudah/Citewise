# ADR-003: Keyword search matches any query term, not every term

## Status

Accepted (owner-approved 2026-12-11)

## Date

2026-12-11

## Context

- The keyword leg of `retrieve.py` parses the question with `websearch_to_tsquery('english', …)`, which joins every word with AND, so a chunk had to contain all of the question's non-stopword words.
- People ask questions in their own words. On the starter golden set (11 answerable questions about CDC's 2021 falls care plan), every question carried at least one word its answer page lacks, such as "signal", "count" or "method". Keyword mode with AND found **0 of 11**, and hybrid's keyword leg was empty for every question, so hybrid was vector search under another name.
- The spec lists changes to text-search behavior as "Ask first". T8 measured both behaviors with a temporary option before the owner chose.

| mode | AND | OR |
|---|---|---|
| keyword | 0/11 | 6/11 |
| hybrid | 11/11 | 10/11 |

Vector search scored 11/11 on its own.

## Decision

Keep `websearch_to_tsquery` as the parser, then rebuild its output so that a chunk matches if it contains **any** of the query's words or quoted phrases. Every `-exclusion` stays ANDed, so excluded words still exclude. The rebuild works on Postgres's parsed query text, never on the raw question, which stays a bound parameter. `ts_rank_cd` ranks chunks that contain more of the terms, closer together, higher. The SQL is in `docs/specs/retrieve.md` ("Keyword leg").

## Alternatives considered

- **Keep AND.** It matches only questions phrased like search queries. Rejected: hybrid gains nothing from a leg that is almost always empty.
- **Replace every ` & ` with ` | `.** This was T8's temporary version. Rejected: `falls -dementia` became `fall | !dementia`, and 2 chunks mentioning dementia came back.
- **True BM25** (`rank_bm25`, or a Postgres extension). Out of scope for this stage, and it would need a new dependency or extension ("Ask first").

## Consequences

- Keyword mode now returns results for most natural questions, so its ranking matters more. `ts_rank_cd` has no inverse document frequency, so common words such as "fall" in a falls document count as much as rare ones.
- On the starter set, hybrid scores 10/11 against vector's 11/11 (q08 drops out of the top 5). With 11 questions that's one question; the Evals stage's larger set should decide whether hybrid earns its place.
- A query that writes `or` before an exclusion (`a or -b`) keeps that exclusion inside the OR group, which is what the user's own `or` asks for.
- Checked live with a fuzz of 381 random queries: no parse errors, every row the AND query returned still returned, and no row containing an excluded word.
