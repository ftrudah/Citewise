# ADR-004: Add Ragas 0.4.4 for the eval harness, in a separate `requirements-evals.txt`

## Status

Accepted (owner-approved 2026-12-18)

## Date

2026-12-18

## Context

- The PRD settles on Ragas, with a Claude Sonnet 5.5 judge, for faithfulness, answer relevancy, context precision and context recall, and names the version "pinned later" (tech stack, Evals row). The spec is `docs/specs/evals.md`.
- The PRD's Boundaries make any dependency beyond the listed ones "Ask first". The owner approved Ragas as one decision in the evals grill (2026-12-18), with Ragas pulling in what it needs.
- PRD open question 2 asked about `aiohttp`, `aiolimiter` and `tenacity`, which are pinned but not on the allowlist. `pip show` lists `voyageai` as requiring all three, and `langchain-core` requires `tenacity` as well.
- Ragas 0.4.4 doesn't install next to the current `requirements.txt`. pip reports `ResolutionImpossible` when it tries to solve both together, because:
  - `instructor` 1.18.0 requires `jiter<0.19`, but `jiter==0.19.0` was pinned;
  - `langchain` 1.7.0 and `langchain_openai` 1.8.11 require `langchain-core>=1.9.4`, but `langchain-core==1.8.1` was pinned.
- The app will later deploy to Vercel, where function size is a concern (PRD open question 1). Ragas and its dependencies take `site-packages` from 243 MB to 714 MB.

## Decision

1. **Pin `ragas==0.4.4`** (Apache-2.0), the latest 0.4.x on PyPI on 2026-12-18. Use only `ragas.metrics.collections` and `ragas.llms.llm_factory`, never the deprecated `evaluate()`.
2. **Put it in a new `requirements-evals.txt`.** The file starts with `-r requirements.txt`, then pins 38 packages: Ragas and 37 others it adds, including `instructor` 1.18.0 (MIT), `openai` 3.74.1 (Apache-2.0), `langchain` 1.7.0, `langchain-community` 0.4.2 (MIT), `datasets` 5.2.0 (Apache 2.0), `pandas`, `pyarrow` and `scipy`. CI and eval runs install it; the deployed app installs only `requirements.txt`.
3. **Move four pins in `requirements.txt`** (owner, 2026-12-18, option A), so the app and the evals run the same versions and the gate tests what ships:

   | Package | Was | Now | Why |
   |---|---|---|---|
   | `langchain-core` | 1.8.1 | 1.9.5 | `langchain` and `langchain_openai` need ≥ 1.9.4 |
   | `langsmith` | 0.14.17 | 0.18.0 | resolved together with `langchain-core` |
   | `langchain-protocol` | 0.0.21 | 0.0.22 | resolved together with `langchain-core` |
   | `jiter` | 0.19.0 | 0.18.0 | `instructor` needs `<0.19`; `anthropic` and `openai` accept it |

   The `langsmith` move also swaps a dependency: 0.14.17 needs `orjson`, but 0.18.0 needs `meteorjson` instead. So `requirements.txt` pins `meteorjson==3.13.0` and no longer pins `orjson`, which nothing pinned needs.

4. **Turn off Ragas's analytics.** Ragas posts usage data to `https://t.explodinggradients.com` unless `RAGAS_DO_NOT_TRACK=true` (`ragas/_analytics.py`). `evals/judge.py` sets it before importing Ragas, and the CI workflow sets it in `env`.
5. **No sampling parameters on the judge.** Sonnet 5.5 rejects non-default `temperature` and `top_p`, and Ragas 0.4.4 leaves them out for Anthropic unless the caller sets them (`_map_anthropic_params`). The judge runs with thinking off (`between_tools`) at effort `low` instead of the PRD's "temperature 0" (owner, 2026-12-18).
6. **PRD open question 2 is settled:** `aiohttp`, `aiolimiter` and `tenacity` stay pinned as `voyageai`'s dependencies, approved with it.

### Checked on 2026-12-18 (fresh virtual environments, Python 3.12.16)

- `pip install -r requirements.txt` and `pip install -r requirements-evals.txt` each install cleanly, and `pip check` reports "No broken requirements found" for both.
- The full `pytest` passes in both: 190 passed, 3 skipped.
- `scripts/show_chunks.py` gives byte-identical output with `langchain-core` 1.8.1 and 1.9.5 on both the docent handbook and the CDC report (same SHA-256), so the stored chunks stay valid without re-ingesting.

### Supply-chain check (2026-12-18)

- Every package then in `requirements-evals.txt` installed from a wheel; nothing was built from source, so no package's setup code ran.
- `pip-audit -r requirements-evals.txt` found **no known advisories in any of those 39 packages**.
- It did find two packages that were already pinned in `requirements.txt` before this decision:
  - `filelock` 4.2.10: 30 advisories (e.g. CVE-2026-144352), fixed in 4.3.0. **Bumped to 4.3.0** in its own commit (owner, 2026-12-18); `huggingface_hub` needs only `filelock>=3.10.0`. After the bump, `pip check` is clean, `pytest` passes in both venvs, `show_chunks.py` output is unchanged, and `pip-audit` lists only `orjson`.
  - `orjson` 3.13.0: 4 advisories (e.g. PYSEC-2026-4404), with no fixed release listed. It is no longer pinned (see the pin moves above).

### `meteorjson` (checked 2026-12-21)

- It is Trail of Bits' temporary fork of `orjson`, maintained until 2027-05-31.
- The cp312 macOS and manylinux x86_64 wheels on PyPI have build provenance from `trailofbits/meteorjson`.
- Three medium GitHub advisories affect 3.13.0, with no fixed release: GHSA-qqhf-38q8-r27p, GHSA-qrww-563p-hxwh and GHSA-42ff-wvjr-wm4m. PyPI does not list them.
- Extracting and chunking the CDC PDF loads neither `meteorjson`, `orjson` nor `langsmith`.
- Follow-up: bump when a fixed release ships, and revisit before the maintenance end date.

## Alternatives considered

### A separate eval-only freeze, leaving `requirements.txt` untouched

- Pros: the app's packages don't change.
- Cons: CI would score the pipeline with different `langchain-core` and `jiter` versions than the deployed app uses, so a passing gate would prove less.
- Rejected by the owner (option B, 2026-12-18).

### Search for an older Ragas or `instructor` that fits the old pins

- Pros: no pin moves.
- Cons: open-ended, with no guarantee one exists, and it leaves the 0.4.4 the spec settled on.
- Rejected (option C, 2026-12-18).

### Ragas in `requirements.txt` itself

- Pros: one file.
- Cons: about 470 MB more for the deployed app, which never runs evals.
- Rejected with the spec (owner, 2026-12-18).

### No Ragas: write the four judged metrics by hand

- Pros: no new dependencies.
- Cons: the PRD settles on Ragas, and reimplementing its prompts and scoring would be untested code that reviewers can't compare to a known tool.
- Rejected: the PRD decision isn't re-opened.

## Consequences

- Ragas brings a large dependency tree into the eval environment, including `openai`, `langchain-community` and `datasets`. None of it is imported by `citewise/`, and it never reaches the deployed app.
- `langchain-core` and `jiter` versions are now tied to what Ragas's dependencies accept. Upgrading either `requirements.txt` package means re-resolving `requirements-evals.txt` too.
- A Ragas upgrade means re-baselining: `baseline.json` records `ragas_version`, and the gate refuses to compare across versions.
- `evals/judge.py` is a second place that calls Anthropic (through Ragas), a named exception to "only `answer.py` calls Anthropic".
