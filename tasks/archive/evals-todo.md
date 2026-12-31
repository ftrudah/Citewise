# Todo: evals (Ragas scores, golden set, CI gate)

Plan: `tasks/archive/evals-plan.md` · Spec: `docs/specs/evals.md` · Previous: `tasks/archive/`

One task per "go". Live tasks state their cost and wait for the owner before any paid call.

## Phase 1: foundations (no API cost)

- [x] **T1: resolve Ragas, `requirements-evals.txt`, ADR-004 (Claude; "Ask first" — the go on this task is the ask)**
  - In a scratch venv built from `requirements.txt`, `pip install ragas==0.4.4` and record every package it adds or moves. If it moves an existing pin (`langchain-core`, `numpy`, `anthropic`, `pydantic`…), **stop and ask** before going on.
  - Write `requirements-evals.txt`: `-r requirements.txt`, then `ragas==0.4.4` and every added package pinned. (Done with option A, owner 2026-12-18: four pins in `requirements.txt` moved; see ADR-004.)
  - Write `docs/decisions/004-ragas-for-evals.md`: why Ragas, why 0.4.4, the dependency footprint, the analytics opt-out, the judge's sampling settings, and that `aiohttp` / `aiolimiter` / `tenacity` are `voyageai`'s dependencies (PRD open question 2).
  - Verify: a fresh venv installs `requirements-evals.txt` cleanly; `pip check` passes; the full `pytest` passes in it. `/security-and-hardening` (supply chain) and `/documentation-and-adrs` run.
  - Files: `requirements-evals.txt`, `docs/decisions/004-ragas-for-evals.md`

- [x] **T2: golden shape check, then grow `golden.json` to 24 (Claude drafts, owner reviews every entry)**
  - Tests first (`tests/test_run_evals.py`): `load_golden` accepts the committed file and rejects a duplicate id, an unknown `type`, `answerable` disagreeing with `type`, and an answerable entry missing `reference` or `quote`.
  - Then `load_golden` in a new `evals/run_evals.py` (no Ragas import at module level).
  - Add `type` to all 14 entries and a `reference` to the 11 answerable ones; add 9 answerable and 1 unanswerable questions from `data/cdc_coordinated_care_plan_falls_2021.pdf` (mix of `paraphrased` and `keyword-heavy`). Every quote is checked against `scripts/show_chunks.py` output so no quote crosses a chunk.
  - Verify: `pytest tests/test_run_evals.py tests/test_hit_rate.py`; then live, `python evals/hit_rate.py --misses` (24 small Voyage calls, a fraction of a cent) to see the new questions' hit rate. The owner approves the questions and references.
  - Files: `evals/golden.json`, `evals/run_evals.py`, `tests/test_run_evals.py`, `tests/test_hit_rate.py` (its `golden_problems` check moved into `load_golden`)
  - **Approved 2026-12-20 (owner):** 20 answerable (14 paraphrased, 6 keyword-heavy) and 4 unanswerable. Every quote appears on exactly one page and inside one chunk. Live hit rate at 5: vector 20/20, keyword 10/20, hybrid 17/20 (misses q08, q15, q18).

- [x] **T3: config + `evals/judge.py`, test-first (Claude)**
  - Tests first (`tests/test_judge.py`): `VoyageEmbeddings` calls an injected fake `embed` once per text in `embed_text` and `aembed_text` and returns its vector; `build_metrics(client=fake)` returns the four metrics sharing one judge, without a network call; `RAGAS_DO_NOT_TRACK == "true"` after importing `evals.judge`.
  - Then add `RAGAS_VERSION`, `JUDGE_EFFORT`, `JUDGE_MAX_TOKENS`, `RELEVANCY_STRICTNESS` and `EVAL_GATED_METRICS` to `config.py` (spec values; `EVAL_ALLOWED_DROP` waits for T9), and write `evals/judge.py`: `llm_factory(..., provider="anthropic")` with `thinking={"type": "between_tools"}`, `output_config={"effort": JUDGE_EFFORT}` and `max_tokens=JUDGE_MAX_TOKENS`, no sampling parameters.
  - Verify: the full `pytest` with no network. `/security-and-hardening` runs.
  - Files: `citewise/config.py`, `evals/judge.py`, `tests/test_judge.py`

- [x] **T4: live smoke test — one hand-written sample, all four metrics (owner watches; under $0.10)**
  - A throwaway script in the job's tmp folder (not committed) scores one sample written from page 42 of the CDC report: a question, a two-claim answer with one unsupported claim, two contexts, a reference.
  - Check: each metric returns a number in [0, 1]; faithfulness is 0.5; the request sent carries `thinking` and `output_config` and no `temperature` (SDK debug log, keys never printed); `usage` per call is recorded.
  - Record the measured tokens and cost per question in the spec's Cost section, and recompute the full-run estimate. Over $2.50 a run, or instructor dropping `thinking`: **stop and ask**.
  - Files: `docs/specs/evals.md` (Cost section)

### Checkpoint A (after T1–T4)
- [x] `pytest` passes with no network.
- [x] The judge works live on one sample, at a measured cost.
- [x] The owner says go for the harness (2026-12-21).

## Phase 2: the harness (no API cost)

- [x] **T5: `score_question`, `citation_validity`, `summarize`, test-first (Claude)**
  - Tests first, with a fake `Result` and fake metrics whose `ascore` returns canned values and records its arguments: an answered answerable question calls all four with contexts as `.content` strings and the response as `Answer.text`; a refused answerable one calls neither faithfulness nor relevancy, sets relevancy 0 and scores precision and recall; zero contexts calls nothing that needs contexts; an unanswerable one calls nothing and records `refused`; `citation_validity` is pooled verified ÷ all and `None` with no citations; `summarize` leaves `NaN`/`None` out of means and reports `n` per metric and the refusal rate over unanswerables only.
  - Then write them in `evals/run_evals.py`.
  - Verify: the full `pytest` with no network.
  - Files: `evals/run_evals.py`, `tests/test_run_evals.py`

- [x] **T6: the `run_evals.py` CLI, results JSON, errors, grading sheet, test-first (Claude)**
  - Tests first, with fake `ask` and fake metrics injected into `main`: one summary table printed; one results file written under a tmp `evals/results/` with ids, scores, flags, counts and page labels and **no chunk or answer text**; a `psycopg.OperationalError` at the first `ask` exits non-zero with the spec's one-line "database unreachable" message; any other error writes partial results and exits non-zero, with keys redacted; `--grading-sheet` (if the owner accepts the plan's open question) writes the escaped answers only when asked.
  - Also test (audit, 2026-12-21): a judge error prints fixed text and the question id, never the exception's message, which holds the judge's raw reply; the run's judge requests, tokens and cost, retries included, come from `usage` and are printed and saved.
  - Use one `asyncio.run` for the whole run: with one per question, a reused client fails on the second.
  - Then write `main()` and add `evals/results/` to `.gitignore`.
  - Verify: the full `pytest` with no network. `/security-and-hardening` runs.
  - Files: `evals/run_evals.py`, `tests/test_run_evals.py`, `.gitignore`

- [x] **T7: `--gate`, `--write-baseline`, compatibility check, test-first (Claude)**
  - Tests first: `--gate` calls only the Ragas metrics in `EVAL_GATED_METRICS` (a fake outside the tuple is never awaited); `gate` passes at exactly the allowed drop and fails just past it, per metric; one answered unanswerable fails; hit rate and citation validity are gated too; a gated Ragas metric that scored fewer questions than the baseline's lowest `n` fails, but fewer citations doesn't; a different `judge_model`, `ragas_version`, `golden_sha256` or `mode` exits 2 with one line; `write_baseline` gives the mean and spread from three canned results files.
  - Then write them.
  - Verify: the full `pytest` with no network.
  - Files: `evals/run_evals.py`, `tests/test_run_evals.py`

### Checkpoint B (after T5–T7)
- [x] `pytest` passes with no network; the harness runs end to end on fakes.
- [x] The owner says go for the paid runs.

- [x] **T7b: decide the retrieval mode before the baseline (Claude measures, owner decides; under $0.01)** (added 2026-12-20)
  - Why: hybrid scored 17/20 and vector 20/20 at 5 on the 24-question set. ADR-003 left "whether hybrid earns its place" to this set, and T8 onward pays for runs in one mode.
  - Find the cause: for q08, q15 and q18, the rank of the chunk holding the quote in the vector leg, the keyword leg and the merged list.
  - Compare with `hit_rate.py`: hybrid as it is, hybrid with the keyword leg weighted lower in RRF, and vector alone.
  - The owner picks one: weight the keyword leg lower, make vector the default, or keep hybrid. Any change to `retrieve.py` or the default mode is "Ask first", built test-first.
  - Limits to state with the result: 20 questions on one PDF, and vector is already at 20/20, so hybrid can tie on this set but not win. A weight tuned on these questions may not carry over.
  - Record it in a new ADR. If the choice isn't hybrid, update the mode in the spec, the PRD and T8–T12, which are written for hybrid.
  - **Decided 2026-12-29 (owner):** vector by default (ADR-005). Hybrid 17/20, vector 20/20.
  - Files: `docs/decisions/`, maybe `citewise/retrieve.py`, `citewise/config.py`, `docs/specs/evals.md`, `docs/PRD.md`

## Phase 3: live runs (owner watches each; costs from T4's measurement)

- [x] **T8: first full vector run + hand-grading (owner; ~$1.50)**
  - `python scripts/smoke_test.py`, then `python evals/run_evals.py --mode vector --grading-sheet evals/results/grading.md`.
  - The owner grades 15–20 answered questions for faithfulness (supported / not) and relevancy (answers it / partly / no), against the PDF pages. Claude computes agreement per metric with the judge's scores.
  - Write the agreement into the spec (Decisions and Success criteria). A metric the judge gets wrong is changed or taken out of `EVAL_GATED_METRICS`, with the owner.
  - Files: `docs/specs/evals.md`, maybe `citewise/config.py`

- [x] **T9: three baseline runs, thresholds (owner; ~$4.50)**
  - Run vector three times; `--write-baseline` the three results files into `evals/baseline.json`.
  - Set `EVAL_ALLOWED_DROP` per gated metric at about twice the measured spread, rounded, with a one-line reason each; hit rate at about one question's worth unless its spread says otherwise.
  - Verify: `python evals/run_evals.py --mode vector --gate` against the new baseline passes (a fourth run, ~$1.50; skip it if the owner prefers, since T11 repeats it in CI).
  - **Done 2026-12-30:** baseline from three runs, drops in `config.py`. The optional fourth `--gate` run wasn't made; T11 covers it.
  - Files: `evals/baseline.json`, `citewise/config.py`

- [x] **T10: `.github/workflows/evals.yml` (Claude writes; owner adds the three repository secrets)**
  - The spec's workflow: `pull_request` with the path filter, weekly `schedule`, `workflow_dispatch`, `permissions: contents: read`, `concurrency` with `cancel-in-progress`, `timeout-minutes: 30`, Python 3.12, `pip install -r requirements-evals.txt`, `pytest`, then the gate with secrets on that step only, `RAGAS_DO_NOT_TRACK` in `env`, results uploaded as an artifact. Actions pinned to full commit SHAs.
  - The owner adds `ANTHROPIC_API_KEY`, `VOYAGE_API_KEY` and `DATABASE_URL` under Settings → Secrets and variables → Actions. Claude never sees them.
  - Verify: `/security-and-hardening` (workflow permissions, secret scope, no `pull_request_target`). The first real run is T11.
  - Files: `.github/workflows/evals.yml`
  - **Done 2026-12-30:** workflow written; `scripts/**` added to the path filter. Checked with `actionlint` 1.7.12 and offline; no run with keys yet. Secrets not added: leave them until T11, so earlier runs fail before any paid call.

- [x] **T11: prove the gate (owner; ~$3)**
  - A throwaway branch sets `TOP_K = 1` and opens a PR: the job runs and fails, naming the metrics that dropped. Then the stage's PR (or a no-op PR) passes. Close the throwaway PR without merging.
  - Files: none kept
  - **Done 2026-12-31:**
    - Passing: a manual run on `main`, not a pull request as written (run 52915843259, commit `040883d`): all gated scores within their allowed drops, judge $1.23.
    - Failing: draft PR #19 with `TOP_K = 1` (run 52917268801) failed, naming answer relevancy 0.555, context precision 0.750, context recall 0.750, hit rate 0.650, and faithfulness scored on 15 questions instead of 20 (5 answerable ones refused). Judge $0.52. Closed without merging; branch deleted.
    - The throwaway branch also passed `k=5` in the one test that relied on the default `TOP_K`, so `pytest` didn't stop the job before the gate.

- [x] **T12: hybrid and keyword runs for the README table (owner; ~$3)**
  - `run_evals.py --mode hybrid` and `--mode keyword`; with T9's vector mean, one table of all six metrics plus refusal per mode.
  - Files: `README.md`
  - **Done 2026-12-31:** the table is in README.md, "Retrieval comparison".

## Phase 4: lock it in

- [ ] **T13: docs, archive, CI on (Claude, then owner)**
  - CLAUDE.md "Project state" and Commands; PRD (Evals row: "no sampling parameters, thinking off, effort low"; success criteria checked off; Commands; open questions 2 and 3 resolved); the plan doc's judge setup; README.
  - Move `tasks/evals-plan.md` and `tasks/evals-todo.md` to `tasks/archive/`.
  - The owner switches no-mistakes from `--skip ci` to running CI.
  - Verify: `/documentation-and-adrs` runs; the full `pytest` passes.
  - Files: `CLAUDE.md`, `docs/PRD.md`, `README.md`, `tasks/`
  - **Docs done 2026-12-31.** Still the owner's: running CI in no-mistakes.

### Checkpoint C (done)
- [ ] Every success criterion in `docs/specs/evals.md` is checked.
- [x] Follow-ups recorded: the read-only CI database role, and the switch to option (a) near the project's end.
