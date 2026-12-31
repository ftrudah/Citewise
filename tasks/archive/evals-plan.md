# Plan: evals (Ragas scores, golden set, CI gate)

Status: approved 2026-12-18 · Spec: `docs/specs/evals.md` (approved 2026-12-18) · Tasks: `tasks/archive/evals-todo.md` · Previous: `tasks/archive/answer-plan.md`

## Overview

Build the eval harness from the risky end first. T1 proves Ragas 0.4.4 installs next to the current pins, and T4 proves the Sonnet judge and the Voyage adapter work on one hand-written sample, before anything else depends on them. Then the scoring logic is built with fakes, the golden set grows to 24, one live run feeds the owner's hand-grading, three runs set the baseline and the thresholds, and last the GitHub Actions job is wired and shown to fail on a deliberately worse branch.

Every task before T4 runs with no API cost. The live tasks (T4, T7b, T8, T9, T11, T12) are watched by the owner and state their cost first.

`/architect` is skipped: the workflow reserves it for structural stages (retrieval, API). This stage adds one module boundary (`evals/judge.py`), which the spec already fixed.

## Dependency graph

```
T1 requirements-evals.txt + ADR-004 (resolve Ragas against the current pins)
 └── T3 config + evals/judge.py (VoyageEmbeddings, build_metrics), fakes
      └── T4 live smoke test: one sample, four metrics, measured cost   ← go / no-go
           └── T5 score_question, citation_validity, summarize, fakes
                └── T6 run_evals CLI, results JSON, errors, grading sheet, fakes
                     └── T7 gate + write_baseline + compatibility, fakes
T2 golden shape check + golden.json to 24 (owner reviews) ──┐
                     T7 ────────────────────────────────────┴── T7b decide the retrieval mode (owner)
                                                            └── T8 first live run + hand-grading (owner)
                                                                 └── T9 three baseline runs, thresholds (owner)
                                                                      └── T10 .github/workflows/evals.yml + secrets (owner sets them)
                                                                           └── T11 prove the gate: a worse branch fails, main passes
                                                                                └── T12 vector + keyword runs for the README table
                                                                                     └── T13 docs, archive, CI on in no-mistakes
```

T2 doesn't depend on Ragas, so it can run in parallel with T1–T6. Everything else is sequential.

## Architecture decisions (from the spec, restated for the build)

- `evals/judge.py` is the only file that imports Ragas or builds the Anthropic judge client. `run_evals.py` gets the metrics from `judge.build_metrics()` and takes them as an injectable argument, so its unit tests never import a real judge.
- `VoyageEmbeddings` takes `embed=embeddings.embed_query` as an injectable argument, like `retrieve`'s `embed`, and its async method runs the sync call in a thread (`asyncio.to_thread`).
- `run_evals.py` drives one question at a time (`asyncio.run` over a sequential loop). There's no concurrency setting until a run proves too slow for the 30-minute job timeout.
- It reuses `hit_rate.is_hit` (no embedding cache is needed: `ask()` embeds each question once), and `scripts.smoke_test.redact` / `database_secrets` for one-line errors, as `hit_rate.py` does.
- Results files hold ids, scores, flags, counts and page labels only. Answer text for hand-grading goes only to the local grading sheet (proposal below).

## Reviews per task (CLAUDE.md "How we work")

Each build task ends with `/code-simplification` then `/code-review-and-quality` (fixes in the same step), then `/blast-radius` before committing. `/security-and-hardening` runs on T1 (supply chain: a large new dependency tree), T3 (judge client, analytics opt-out), T6 (model output, chunk text, secrets in errors) and T10 (CI secrets, workflow permissions). `/documentation-and-adrs` runs on T1 (ADR-004) and T13. The `citation-checker` agent is n/a for every task unless one touches `answer.py`, which the spec rules out; T8's hand-grading is where answers are read closely. Each step's report names the skills that ran, with "n/a" and a reason for any that didn't.

## Live cost for the stage

| Task | What runs | Estimate |
|---|---|---|
| T4 | 1 sample × 4 metrics | under $0.10 |
| T7b | `hit_rate.py` runs only (Voyage embeds, no judge) | under $0.01 |
| T8 | 1 full run in the chosen mode (24 questions) | ~$1.50 |
| T9 | 3 full runs in the chosen mode | ~$4.50 |
| T11 | 2 CI runs (worse branch, then main) | ~$3 |
| T12 | 1 vector + 1 keyword run | ~$3 |
| **Total** | | **~$12** |

These use T4's measurement (2026-12-20): $1.12–1.44 a run, rounded up. If a full run measures over $2.50, stop and ask.

## Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Ragas's dependencies conflict with `langchain-core==1.8.1`, `numpy==2.5.5` or `anthropic==2.8.0` | High | T1 resolves in a scratch venv first. If a pin must move, stop and ask before changing `requirements.txt`. |
| instructor drops `thinking` / `output_config`, or can't parse Sonnet 5.5's response | High | T4 checks the request actually sent (SDK debug logging, no secrets) and the parsed result. Fallback (thinking on, higher `JUDGE_MAX_TOKENS`) is "Ask first". |
| Real cost per run is well above the estimate | Med | T4 measures `usage`; the stop-and-ask line above. |
| The judge disagrees with the owner's grades on a metric | Med | T8 finds it before the baseline; the metric is changed or left out of `EVAL_GATED_METRICS` with the owner. |
| Hybrid retrieves worse than vector (17/20 against 20/20 on 2026-12-20), so the baseline and CI would lock in the weaker mode | High | T7b, added 2026-12-20 (owner): find the cause and choose the mode before the paid runs. Resolved 2026-12-29: vector by default (ADR-005). |
| A reference answer is wrong, so precision and recall are wrong | Med | The owner checks every reference against the PDF page in T2. |
| The free-plan project is paused at a live task | Low | `scripts/smoke_test.py` first; the owner unpauses. |

## Open questions

None. Resolved 2026-12-18 (owner): hand-grading uses `run_evals.py --grading-sheet PATH`, a local, git-ignored markdown file with each question, its reference, Citewise's answer (escaped) and the cited page labels. It's written only when asked and never in CI. The spec records it as an amendment.
