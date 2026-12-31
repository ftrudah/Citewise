# Spec: evals (Ragas scores, golden set, CI gate)

Status: approved 2026-12-18, built 2026-12-31 · Last updated: 2026-12-31 · Parent: `docs/PRD.md` · Previous: `docs/specs/answer.md`

## Objective

Score Citewise on a golden set with six metrics: four Ragas metrics judged by Claude Sonnet 5.5 (faithfulness, answer relevancy, context precision, context recall) and two in code (hit rate at 5, citation validity). Unanswerable questions get a seventh, deterministic check: did Citewise refuse? A committed baseline and a GitHub Actions job fail a pull request that lowers a gated score past its threshold.

The main reader is a hiring reviewer, who should see a gate that really runs and really fails. It also has to catch the owner's own regressions. The project has a shelf life on the owner's résumé, so cost and upkeep stay low (grill, 2026-12-18).

This covers PRD user story 5 ("a pull request that lowers answer quality past a set threshold fails CI"), the PRD's Evals row, success criteria "20+ golden questions with reference answers", "compared … in one table", "Ragas … on every run" and "CI fails when a score drops", PRD open questions 2 and 3, and the plan's "Evaluation pipeline" section.

**Acceptance criteria**
1. `python evals/run_evals.py --mode vector` calls `pipeline.ask()` once for every golden question, scores every metric below, prints one summary table, and writes one results JSON under `evals/results/`.
2. Answerable questions get faithfulness, answer relevancy, context precision, context recall, hit rate at 5 and citation validity. Unanswerable questions get only "refused", and stay out of every other average.
3. `evals/golden.json` holds at least 20 questions: at least 3 unanswerable, every entry with a `type`, and every answerable entry with a `reference` answer, all reviewed by the owner.
4. `evals/baseline.json` is committed. It holds three runs' scores, their mean and spread per metric, and what they were measured with (see "Baseline compatibility" under Decisions).
5. `python evals/run_evals.py --mode vector --gate` exits non-zero when the mean of a gated Ragas metric, hit rate or citation validity drops below its baseline by more than its threshold in `config.py`, when a gated Ragas metric scored fewer questions than in any baseline run, when any unanswerable question is answered, or when the run can't be compared with the baseline.
6. `.github/workflows/evals.yml` runs the gate on pull requests that touch the code or the eval files, and on a weekly schedule. A paused database fails the job with a one-line message saying so.
7. The judge is checked against the owner's hand grades of 15–20 answers before the baseline is committed, and the agreement is written down.
8. Unit tests need no network, no API keys and no database.

## Decisions

Settled in the 2026-12-18 grill (owner-approved restate), unless marked **derived** (my reading, for review with this spec) or **open** (needs the owner; see "Open questions").

| Decision | Choice |
|---|---|
| Ragas version (PRD) | `ragas==0.4.4`, the latest 0.4.x on PyPI, using `ragas.metrics.collections` and `ragas.llms.llm_factory`, never the deprecated `evaluate()`. |
| Metric classes | `Faithfulness`, `AnswerRelevancy`, `ContextPrecision` (it compares each chunk with the `reference`) and `ContextRecall`, all from `ragas.metrics.collections`, called with `await metric.ascore(...)`. |
| Judge (PRD) | `config.JUDGE_MODEL = "claude-sonnet-5-5"` through `llm_factory(..., provider="anthropic", client=anthropic.AsyncAnthropic())`. **No sampling parameters, thinking off, effort low** (owner, 2026-12-18, replacing the PRD's "temperature 0", which Sonnet 5.5 rejects): `thinking={"type": "between_tools"}` and `output_config={"effort": config.JUDGE_EFFORT}`, with no `temperature` or `top_p`. Repeatability comes from the 3-run noise measurement. |
| Ragas calls Anthropic (owner, grill Q8) | A named exception to "only `answer.py` calls Anthropic": the judge client is built in one place, `evals/judge.py`, and nowhere else. `answer.py` is still the only caller in `citewise/`. |
| Voyage for answer relevancy (PRD open question 3) | **Resolved: a small adapter.** Ragas 0.4.4 has no Voyage provider (its `embeddings/` folder has OpenAI, Google, Hugging Face, LiteLLM and Haystack only). `evals/judge.py` defines `VoyageEmbeddings(BaseRagasEmbedding)`, whose `embed_text` and `aembed_text` call `citewise.embeddings.embed_query`. Voyage is still called only from `embeddings.py`. Both texts compared are questions, so `input_type="query"` on both sides is right. **Derived.** |
| Unanswerable questions (owner, grill Q5) | Scored only on "refused" (`Answer.answerable is False`). The gate needs 100%: one answered unanswerable fails the PR. They're left out of every Ragas average and of hit rate. |
| Answerable question that Citewise refused (owner, grill Q5) | It's counted in the results as a wrong refusal. Answer relevancy is 0 for it, which is what Ragas's noncommittal rule gives, so the judge isn't called for it. Faithfulness isn't scored (there are no claims: Ragas returns `NaN`). Context precision and recall are still scored, because retrieval ran. **Derived:** skipping the judge call for relevancy. |
| Zero contexts | `ask()` can return no chunks. Faithfulness, precision and recall then score 0 without a judge call (Ragas raises `ValueError` on empty `retrieved_contexts`), and the row is marked. **Derived.** |
| Citation validity (PRD) | Verified citations ÷ all citations, pooled over the run's answerable questions, from `Citation.verified`. It's computed in code, and `answer.py` isn't touched. |
| Hit rate at 5 | `evals.hit_rate.is_hit` on `Result.contexts`, so it costs no extra retrieval and no extra Voyage call. |
| Modes (owner, grill Q3) | CI and the gate run **vector only** (hybrid until T7b; ADR-005). `--mode hybrid` and `--mode keyword` run by hand for the README's one comparison table. |
| Cost cap (owner, 2026-12-18, replacing the grill's $0.50) | **About $2 per CI run, with all four Ragas metrics gated on every PR** (option b). The estimate for a full vector run of 20 answerable questions is $1.30–1.80. Runner minutes cost nothing: standard GitHub-hosted runners are free in public repositories. **Towards the end of the project, switch to option (a):** CI gates only faithfulness and answer relevancy plus the deterministic checks (about $0.40), while the weekly run keeps all four (see Follow-ups). |
| What `--gate` scores | Only the Ragas metrics in `config.EVAL_GATED_METRICS`, plus hit rate, citation validity and refusal. A plain run scores all four. So switching to (a) is a one-line change to that tuple, and the weekly job adds a second run without `--gate` that scores everything. **Derived.** |
| Gate form (owner, grill Q4) | Per metric. Each gated metric has a fixed allowed drop in `config.EVAL_ALLOWED_DROP`, set at about twice the spread measured over three baseline runs and rounded to a clean number. The reasoning is written next to each value. T9 set the drops wider than twice the spread (see "Baseline and thresholds"). No averaging across metrics, and no thresholds computed at run time. |
| Baseline compatibility | `baseline.json` records `judge_model`, `judge_effort`, `relevancy_strictness`, `embedding_model`, `ragas_version`, `golden_sha256` and `mode`. `--gate` refuses to compare (exit 2, one line) when any of them differs from the run, so a changed judge or golden set forces a re-baseline (PRD: "never change the judge … without re-baselining"). **Derived.** |
| Run failures | A judge or `ask()` error on any question writes the results so far, then exits non-zero. A partial run never passes the gate. **Derived.** |
| CI access (owner, grill Q2) | Live run: `ANTHROPIC_API_KEY`, `VOYAGE_API_KEY` and `DATABASE_URL` as GitHub Actions secrets against the live Supabase project. GitHub passes no secrets to runs from forks; the owner is the only contributor. |
| Paused database (owner, grill Q2) | The first database error at connect time exits with one line: `database unreachable — a free Supabase project pauses after a week idle; resume it, then re-run`. Never a silent skip. |
| Weekly run (owner, grill Q2) | `schedule` once a week plus `workflow_dispatch`. In a public repository GitHub disables scheduled workflows after 60 days with no repository activity, which matches the project's shelf life. Turning it off on purpose is one click in the Actions tab. |
| Hand-grading (owner, grill Q6) | In this stage, before the baseline is committed. The owner grades 15–20 answers from one run; the agreement per metric is written down, and a metric the judge gets wrong can be changed or left out of the gate. Done 2026-12-30; all four stay gated (see "Hand-grading result"). |
| Dependencies (owner, grill Q8) | `ragas==0.4.4` is approved as one decision in ADR-004, and it pulls in what it needs. **Correction to the grill:** `aiohttp`, `aiolimiter` and `tenacity` aren't stray pins. `pip show` lists `voyageai` as requiring all three, and `langchain-core` requires `tenacity` too. They're approved transitively with `voyageai`, which settles PRD open question 2 without removing them. Ragas and its own dependencies are pinned in a new `requirements-evals.txt` that starts with `-r requirements.txt` (owner, 2026-12-18). CI and eval runs install it; the deployed app installs only `requirements.txt`, so the Vercel function stays small. |
| Ragas analytics | Ragas posts usage data to `https://t.explodinggradients.com` unless `RAGAS_DO_NOT_TRACK=true` (`ragas/_analytics.py`). `evals/judge.py` sets it before importing Ragas, and the workflow sets it in `env`. **Derived.** |
| Golden set growth | 20 answerable + 4 unanswerable = 24, up from 11 + 3. Each new answerable entry gets `type` `paraphrased` or `keyword-heavy`; each unanswerable gets `unanswerable`. Claude drafts, and the owner reviews every question and reference. **Derived:** 24, because judge cost grows with each answerable question. One PDF, the CDC report, for this stage (owner, 2026-12-18): no second document, so `golden.json` keeps its single `source` and `hit_rate.py` is unchanged. The docent handbook stays in the database as a distractor. |
| Results files | `evals/results/` is git-ignored. Each run writes `<UTC timestamp>-<mode>.json` holding per-question rows (ids, scores, refused, citation counts, page labels retrieved) and the summary. **No chunk text and no answer text are written**, so the files hold nothing from the PDF or the model. CI uploads the file as a workflow artifact. **Derived.** |

## Design

### `citewise/config.py` additions

```python
RAGAS_VERSION = "0.4.4"          # recorded in baseline.json; a change means re-baselining
JUDGE_EFFORT = "low"             # with thinking off (between_tools); sampling params are rejected
JUDGE_MAX_TOKENS = 4096          # Ragas defaults to 1024; Sonnet 5.5 output can run longer
RELEVANCY_STRICTNESS = 3         # Ragas default: questions generated per answer
JUDGE_USD_PER_MTOK_INPUT = 2.00  # list price, for the cost a run prints
JUDGE_USD_PER_MTOK_OUTPUT = 10.00
EVAL_GATED_METRICS = ("faithfulness", "answer_relevancy", "context_precision", "context_recall")  # option (b); (a) keeps the first two
EVAL_ALLOWED_DROP = {...}        # filled from the 3-run noise; one reasoning comment per value
```

`JUDGE_MODEL` already exists. There are no new environment variables, so `.env.example` doesn't change; `RAGAS_DO_NOT_TRACK` is set in code, not read from `.env`.

### `evals/judge.py` (new; the only place Ragas and the judge are built)

```python
os.environ["RAGAS_DO_NOT_TRACK"] = "true"  # before any ragas import

class VoyageEmbeddings(BaseRagasEmbedding):
    """Ragas embeddings over citewise.embeddings.embed_query (the only Voyage caller)."""
    def embed_text(self, text: str, **kwargs) -> list[float]: ...
    async def aembed_text(self, text: str, **kwargs) -> list[float]: ...   # runs embed_query in a thread

def build_metrics(client=None, usage: Counter | None = None) -> dict[str, BaseMetric]:
    """faithfulness, answer_relevancy, context_precision, context_recall, sharing one judge LLM."""
```

- With `usage`, `client.messages.create` is wrapped before `llm_factory`, and each reply adds `requests`, `input_tokens` and `output_tokens`. Parse retries are counted. The SDK's own HTTP retries and calls that return no reply aren't (T6).

- `llm_factory(config.JUDGE_MODEL, provider="anthropic", client=client or anthropic.AsyncAnthropic(), max_tokens=config.JUDGE_MAX_TOKENS, ...)`. With `provider="anthropic"`, Ragas sends `temperature` and `top_p` only if the caller passes them, and uses instructor's JSON mode, because "instructor's default Anthropic mode forces a tool call, which current Claude models reject" (`ragas/llms/base.py`, 0.4.4).
- `thinking` and `output_config` reach the Messages request through Ragas and instructor, with no sampling parameters. `tests/test_judge.py` checks the request body the real SDK builds over a fake transport (2026-12-20). The live API accepts it and Sonnet's replies parse (T4, 2026-12-20).

### `evals/run_evals.py` (new)

```bash
python evals/run_evals.py [--mode vector|keyword|hybrid] [--gate] [--write-baseline RESULTS ...]
```

```python
async def score_question(entry: dict, result: Result, metrics: dict, filename: str) -> dict: ...  # one results row
def summarize(rows: list[dict]) -> dict: ...          # means per metric, n, refusal rate, pooled citation validity
def gate(summary: dict, baseline: dict) -> list[str]: ...   # one message per failed check; [] passes
def write_baseline(results: list[dict]) -> dict: ...  # mean and spread per metric over 3 results files
```

1. Load `golden.json` and check its shape: unique ids, `type` in the three values, `answerable` false exactly when `type == "unanswerable"`, `answerable` a real JSON boolean, and `question`, `page_label`, `quote` and `reference` non-empty strings with no stray spaces on every answerable entry.
2. Build the metrics once (`judge.build_metrics()`).
3. For each question, `ask(question, config.DEV_OWNER_ID, mode)`, then score it (rules in Decisions). Contexts go to Ragas as `[c.content for c in result.contexts]`, and the response as `result.answer.text`.
4. Print the summary, then write the results JSON.
5. `--gate`: score only the Ragas metrics in `config.EVAL_GATED_METRICS`, load `baseline.json`, check compatibility, then check each metric in `config.EVAL_GATED_METRICS`, hit rate, citation validity and the refusal rate. A gated Ragas metric also fails when it scored fewer questions than the lowest `n` of the three baseline runs, so a judge that stops scoring can't pass on what's left. Citation validity is exempt: its `n` counts citations, which vary. Print one line per failure and exit 1 on any failure.
6. `--write-baseline a.json b.json c.json`: combine three results files into `baseline.json`. The three runs come from running the command three times, so each run's cost stays visible.

**As built (T6, 2026-12-28):**
- The results file holds `created`, `mode`, `judge_model`, `ragas_version`, `golden_sha256`, `partial`, `n_questions`, `rows`, `summary` and `judge_usage` (`requests`, `input_tokens`, `output_tokens`, `cost_usd`).
- Any failure after setup, Ctrl-C included, writes the finished rows with `partial: true` and prints the usage but no summary table. `--write-baseline` and `--gate` (T7) must reject a partial file.
- `--grading-sheet` refuses a path outside `evals/results/` and an existing file, before any call. Answers and cited pages are in indented blocks, and judge scores are left out.
- A judge error prints the question id and the exception type, never its message.

**As built (T7, 2026-12-28):**
- `--gate` exits 2 while a gated metric has no entry in `config.EVAL_ALLOWED_DROP` (filled in T9).
- `--gate` checks `baseline.json` before the first call: missing, measured differently, or without a finite score for a gated metric exits 2.
- A drop of exactly the allowed amount passes (1e-9 tolerance for floating point). A gated score that's missing fails.
- `--write-baseline` needs three complete results files from different runs that agree on every field under "Baseline compatibility", with every metric scored. It overwrites `baseline.json`.
- Results files record those fields too, now including `judge_effort`, `relevancy_strictness` and `embedding_model`.
- A refused answerable question has no faithfulness score, so it can fail the fewer-questions check; the failure line then gives the number of refusals. The rule itself is unchanged, to be revisited at T9 with real runs.
- A judge error now also prints the type of the underlying error (`raise ... from`), so a bad request or an outage can be told from an unreadable reply.

It prints no chunk text and no model text. One exception (owner, 2026-12-18, at plan approval): `--grading-sheet PATH` writes a local markdown file for hand-grading with each question, its reference, Citewise's answer (escaped as `scripts/ask.py` does) and the cited page labels. It's written only when asked, under the git-ignored `evals/results/`, and CI never passes it. Errors are one line with secrets redacted, reusing `scripts.smoke_test.redact` and `database_secrets` as `hit_rate.py` does.

`hit_rate.py` stays as it is: it's the cheap retrieval-only check, and `run_evals.py` imports `is_hit` from it.

### `evals/golden.json` (changed)

```json
{"id": "q01", "type": "paraphrased", "question": "…", "answerable": true,
 "page_label": "42", "quote": "…", "reference": "A time of 12 seconds or more signals an increased risk of falls."}
{"id": "u01", "type": "unanswerable", "question": "…", "answerable": false}
```

`answerable` stays, so `hit_rate.py` keeps working unchanged. References are written from the cited page in plain words, one to three sentences, and checked against the PDF by the owner.

### `evals/baseline.json` (new, committed)

```json
{"created": "2026-12-…", "mode": "vector", "judge_model": "claude-sonnet-5-5", "ragas_version": "0.4.4",
 "judge_effort": "low", "relevancy_strictness": 3, "embedding_model": "voyage-4",
 "golden_sha256": "…", "n_answerable": 20, "n_unanswerable": 4,
 "metrics": {"faithfulness": {"runs": [0.0, 0.0, 0.0], "mean": 0.0, "spread": 0.0, "n": 20}, "...": {}}}
```

`spread` is max minus min over the three runs, and `n` is the lowest count scored in any of them.

### `.github/workflows/evals.yml` (new)

```yaml
on:
  pull_request:
    paths: ["citewise/**", "evals/**", "scripts/**", "requirements*.txt", ".github/workflows/evals.yml"]
  schedule:
    - cron: "0 14 * * 1"          # weekly, Monday 14:00 UTC
  workflow_dispatch:
permissions:
  contents: read
concurrency:
  group: evals-${{ github.ref }}
  cancel-in-progress: true        # a newer push stops paying for the older run
jobs:
  gate:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    env:
      RAGAS_DO_NOT_TRACK: "true"
    steps:
      # checkout (persist-credentials: false), setup-python 3.12, pip install -r requirements-evals.txt, pytest, then:
      - run: python evals/run_evals.py --mode vector --gate
        env:
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
          VOYAGE_API_KEY: ${{ secrets.VOYAGE_API_KEY }}
          DATABASE_URL: ${{ secrets.DATABASE_URL }}
      # upload evals/results/*.json as an artifact (kept 14 days), if: always()
```

- Pull requests run `--gate`. The weekly and manual runs also pass `--gate` (so a drift fails loudly), and under option (a) they add a second, plain run step so all four Ragas metrics are still scored weekly.
- Secrets go only to the step that needs them. `pull_request`, never `pull_request_target`, so a fork's code never runs with the secrets.
- A path filter that skips the workflow leaves a required check "Pending", so this job is **not** made a required status check. A failing run is what the reviewer sees. **Derived.**
- `scripts/**` triggers the gate because `run_evals.py` imports from it. `supabase/migrations/**` doesn't: the gate tests the live schema, not the pull request's.
- Actions are pinned to full commit SHAs, each from that action's own release tag. The file is the source of truth for the versions.
- With no secrets set, the gate step exits 1 at `ANTHROPIC_API_KEY is not set`, before any paid call. Once they are set, every push to a pull request that matches the paths pays for a run.
- The artifact is public. It holds no chunk or answer text, but a page label from another document of the same owner carries that filename (accepted by the owner, 2026-12-30).

## Hand-grading result (T8, 2026-12-30)

One vector run (2026-12-29): faithfulness 0.99, answer relevancy 0.76, context precision 0.83, context recall 1.00, hit rate 1.00, citation validity 1.00 (32 citations), all 4 unanswerables refused. The owner graded all 20 answers without seeing the judge's per-question scores. Context precision and recall weren't hand-graded.

| Metric | Owner | Judge | Agreement |
|---|---|---|---|
| Faithfulness | 19 yes, 1 partly (q03) | 1.00 on 19, 0.88 on q18 | 18/20, counting "yes" as 1.00. q03: owner partly, judge 1.00. q18: owner yes, judge 0.88. |
| Answer relevancy | 19 yes, 1 partly (q04) | 0.33–0.98 | Not a percentage: no pass mark is defined. q04 scored 0.59, but q02 (0.43) and q03 (0.33) scored lower and were graded yes. **Unconfirmed.** |

- q03 was "partly" because the answer doesn't list the three questions it refers to. Its claims are all on the cited page, so this is completeness, which no answer metric here measures.
- **Not tested:** no answer was judged unfaithful by the owner, so this only tests for false alarms (one mild one, q18), not whether the judge catches unsupported claims. The only evidence for that is T4's one planted claim.
- **Decision (owner):** all four metrics stay gated. Revisit answer relevancy at T9, once three runs show its spread.

## Baseline and thresholds (T9, 2026-12-30)

Three vector runs, $3.69 in total. All scored 20 questions, with no wrong refusals.

| Metric | Runs | Mean | Spread | Allowed drop |
|---|---|---|---|---|
| Faithfulness | 0.983, 0.967, 0.967 | 0.972 | 0.017 | 0.05 |
| Answer relevancy | 0.778, 0.776, 0.779 | 0.777 | 0.003 | 0.05 |
| Context precision | 0.833 ×3 | 0.833 | 0 | 0.05 |
| Context recall | 1.000 ×3 | 1.000 | 0 | 0.05 |
| Hit rate | 1.000 ×3 | 1.000 | 0 | 0.05 |
| Citation validity | 1.000 ×3 | 1.000 | 0 | 0.05 |

- **Not simply twice the spread** (owner): a zero spread would allow no drop at all, and one question of 20 can move a mean by 0.05. Relevancy's three runs sat unusually close: the T8 run (same settings, hand-graded) scored 0.755, which a drop of 0.02 would have failed. Over all four runs the spread is 0.024, and twice that is 0.05. At 0.05 one wrong refusal no longer fails on relevancy; the fewer-questions check on faithfulness still catches it.
- **Answer relevancy stays gated.** Its mean is repeatable; that doesn't show it's right (see the hand-grading result).
- **The fewer-questions rule is unchanged:** no refusals in 60 answers.
- **Open:** q10's faithfulness was 0.50 in two runs, though the T8 answer was graded faithful and scored 1.00. Answers aren't saved, so whether the answer or the judge changed is unknown.
- Three runs give a rough idea of the noise. Revisit the numbers if the gate fails on changes that shouldn't matter.

## Cost

Prices: Sonnet 5.5 $2 / $10 per MTok in / out; Haiku 5.5 $0.10 / $0.50 (pricing page, 2026-12-18).

Judge calls per answerable question, counted in the 0.4.4 source:

| Metric | Calls | Estimated input | Estimated output |
|---|---|---|---|
| Faithfulness | 2 (statements, then verdicts against all 5 chunks) | ~5K | ~0.5K |
| Answer relevancy | 3 (`strictness`) + 4 Voyage embeds | ~2.5K | ~0.3K |
| Context precision | 5 (one per chunk) | ~9K | ~0.8K |
| Context recall | 1 | ~4K | ~0.3K |
| **All four** | **11** | **~20K ≈ $0.04** | **~2K ≈ $0.02** |

So about **$0.06–0.08 per answerable question** with thinking off, and **$1.30–1.80 per full vector run** of 20 answerable questions. `ask()` adds about $0.001 a question. These are **estimates**: the input figures assume Ragas's prompt templates (2–7 KB of source each) come to about 1–1.5K tokens. The smoke test measures real usage on one sample, and the plan re-checks the numbers before any full run.

**Measured 2026-12-20 (T4, one sample with 2 contexts):** 8 judge calls, no retries, 13,988 input and 744 output tokens, **$0.035**. Scores: faithfulness 0.50 (one of two claims was unsupported, on purpose), answer relevancy 0.63, context precision 1.00, context recall 1.00. Every request carried `thinking: between_tools`, `effort: low` and `max_tokens: 4096` with no sampling parameters, and every reply was one text block that parsed first time.

| Metric | Calls | Input tokens | Output tokens |
|---|---|---|---|
| faithfulness | 2 | 3,424 | 292 |
| answer_relevancy | 3 | 2,772 | 161 |
| context_precision | 2 | 4,326 | 174 |
| context_recall | 1 | 3,466 | 117 |

Projected to 5 contexts, that's about **$0.06–0.07 per question and $1.12–1.44 per full run**, under the $2.50 stop line. The high end assumes every chunk is at the 500-token limit and twice the output. The first full run (T8) cost **$1.23**: 220 requests, 486,090 input and 25,582 output tokens. Instructor sends a call up to **4 times** when a reply doesn't parse or is refused (measured 2026-12-21 over a fake transport; `tests/test_judge.py` pins it), so repeated failures would raise the cost. Its error message includes the judge's raw reply, so `run_evals.py` never prints it.

The stage's paid runs (T8, T9, T11, T12) come to about **$12** at the high end of that range; the plan has the breakdown.

## Source notes

Versions: `ragas` 0.4.4 (PyPI JSON, latest release, 2026-12-18; wheel unpacked and read, not installed); `anthropic` 2.8.0 (`requirements.txt`).

- **Collections metrics:** `from ragas.metrics.collections import Faithfulness`, `llm = llm_factory("gpt-4o-mini", client=client)`, `await scorer.ascore(user_input=…, response=…, retrieved_contexts=…)`, `result.value` (https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/faithfulness/). The same pattern applies for `ContextRecall` (`user_input`, `retrieved_contexts`, `reference`), `ContextPrecision` (`user_input`, `reference`, `retrieved_contexts`) and `AnswerRelevancy(llm=llm, embeddings=embeddings)` (`user_input`, `response`) on the sibling pages under `/available_metrics/`. The docs page says the legacy API "will be deprecated in version 0.4 and removed in version 1.0."
- **Formulas:** faithfulness is "Number of claims in the response supported by the retrieved context / Total number of claims in the response". Context recall divides "claims in the reference supported by the retrieved context" by "claims in the reference". Context precision is the precision at k for each relevant rank, averaged (same pages).
- **Noncommittal answers:** the docs page doesn't cover them. **Verified in the 0.4.4 source instead:** `score = cosine_sim.mean() * int(not all_noncommittal)`, so relevancy is 0 only when every generated question is flagged noncommittal. The prompt's examples of noncommittal answers are "I don't know", "I'm not sure", "It depends" (`metrics/collections/answer_relevancy/`).
- **Empty inputs (0.4.4 source):** faithfulness returns `NaN` when no statements are generated, and raises `ValueError` for empty `retrieved_contexts`. So do context recall and precision.
- **Anthropic in Ragas (0.4.4 source, `llms/base.py`):** `instructor.from_anthropic(client, mode=Mode.JSON)`. `_map_anthropic_params` drops `temperature` and `top_p` unless the caller set them: "Current Claude models reject `temperature` and `top_p`, or accept only their default values". The default `max_tokens` is 1024.
- **No sampling parameters on the judge:** the claude-api skill (cached 2026-11-03) lists Sonnet 5.5's sampling parameters as "Non-default values - 400", and says "On `2026-10-21`, a Messages request sending `temperature`, `top_p` or `top_k` returns a 400 on every model." The installed SDK has no `temperature` parameter on `messages.create` (answer spec, T3). **Not confirmed on a live docs page.**
- **Thinking on Sonnet 5.5 (claude-api skill, unverified live):** adaptive thinking is on by default, with effort defaulting to `high`. `{type: "disabled"}` returns 400; `{type: "between_tools"}` turns it off and is "accepted only at effort `high` or below".
- **Voyage in Ragas:** the 0.4.4 `embeddings/` package has no Voyage provider, and `BaseRagasEmbedding` needs only `embed_text` and `aembed_text`, with batch methods provided (`embeddings/base.py`). Answer relevancy calls `aembed_text(user_input)` and `aembed_texts(generated_questions)`.
- **Ragas dependencies (PyPI, 0.4.4):** `numpy`, `datasets>=4.0.0`, `tiktoken`, `pydantic`, `nest-asyncio`, `appdirs`, `diskcache`, `typer`, `rich`, `openai`, `tqdm`, `instructor`, `pillow`, `networkx`, `scikit-network`, `requests`, `tenacity`, `langchain`, `langchain-core`, `langchain-community`, `langchain_openai`. How they resolved against the app's pins, and which pins moved, is recorded in `docs/decisions/004-ragas-for-evals.md`.
- **Pricing:** Sonnet 5.5 "$2 / MTok" input and "$10 / MTok" output; Haiku 5.5 "$0.10 / MTok" and "$0.50 / MTok" up to 100,000 tokens (https://platform.claude.com/docs/en/about-claude/pricing). The Batch API's 50% discount can't be used: Ragas makes ordinary calls.
- **Secrets and forks:** "With the exception of `GITHUB_TOKEN`, secrets are not passed to the runner when a workflow is triggered from a forked repository." (https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows). Secrets are referenced as `${{ secrets.Name }}` in `env` (https://docs.github.com/en/actions/security-for-github-actions/security-guides/using-secrets-in-github-actions).
- **Schedule:** "Scheduled workflows run on the latest commit on the default branch"; "The `schedule` event can be delayed during periods of high loads"; "In a public repository, scheduled workflows are automatically disabled when no repository activity has occurred in 60 days." (events page above).
- **Paths and required checks:** "If at least one path matches a pattern in the `paths` filter, the workflow runs." When a workflow is skipped by path filtering, its checks "will remain in a "Pending" state." `concurrency` with `cancel-in-progress: true` cancels the running job in the group (https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax). The default for `timeout-minutes` wasn't in the part of the page read; the workflow sets it explicitly.

## Commands

```bash
pytest tests/test_run_evals.py tests/test_judge.py               # unit, no network
python evals/run_evals.py --mode vector                            # live: Voyage + DB + Haiku + Sonnet judge
python evals/run_evals.py --mode vector --gate                     # live, then compare with baseline.json
python evals/run_evals.py --write-baseline evals/results/a.json evals/results/b.json evals/results/c.json
python evals/hit_rate.py [--misses]                                # unchanged: retrieval only
```

## Testing strategy (TDD: tests first)

- **judge:** `VoyageEmbeddings.embed_text` and `aembed_text` call an injected fake `embed_query` once per text and return its vector. `build_metrics` builds four metrics sharing one judge, with a fake client and no network. `RAGAS_DO_NOT_TRACK` is `"true"` after import.
- **score_question**, with a fake `ask` result and fake metrics whose `ascore` returns canned values:
  - an answered answerable question calls all four metrics with the right arguments (contexts as `.content` strings; the response is `Answer.text`);
  - a refused answerable question calls neither faithfulness nor relevancy, sets relevancy to 0, and still scores precision and recall;
  - zero contexts calls no metric that needs contexts;
  - an unanswerable question calls no metric and records `refused`.
- **citation_validity:** pooled verified ÷ all; `None` when there are no citations.
- **summarize:** `NaN` and `None` stay out of means, with `n` reported per metric; refusal rate is over unanswerables only.
- **gate scoring:** with `--gate`, only the metrics in `EVAL_GATED_METRICS` are called (a fake metric outside the tuple is never awaited); a plain run calls all four.
- **gate:** passes at exactly the allowed drop and fails just past it, per metric. One answered unanswerable fails. A different judge model, Ragas version, golden hash or mode refuses to compare (exit 2).
- **golden shape:** the committed `golden.json` passes the shape check, and broken copies fail it (duplicate id, unknown `type`, a missing `reference`).
- **write_baseline:** the mean and spread from three canned results files.
- The live smoke test (one hand-written sample, every metric) and the live runs are plan tasks, not unit tests.

## Boundaries

- **Always:** call the pipeline only through `pipeline.ask()`; take tunables from `config.py`; set `RAGAS_DO_NOT_TRACK`; redact secrets in every error line; run `pytest` before committing; treat chunk text and model output as untrusted (never printed raw, never written to results files).
- **Ask first:** installing `ragas` and every change to `requirements*.txt`; a second golden PDF; any change to `answer.py`, `retrieve.py` or the golden PDF choice; changing the judge model, effort or Ragas version (each means re-baselining); a database role or any SQL; making the job a required status check.
- **Never:** call Voyage outside `embeddings.py`, or Anthropic outside `answer.py` and `evals/judge.py`; print or commit `.env` or a key; use `pull_request_target`; put the docent handbook or the WPS/PDFBox PDFs in golden data; use Supabase MCP for anything but inspection.

## Success criteria

- [x] `golden.json` holds 20+ questions (at least 3 unanswerable), every one with `type`, and every answerable one with an owner-reviewed `reference`.
- [x] `run_evals.py` prints and saves all six metrics plus the refusal rate for vector, and the README has one vector / keyword / hybrid table.
- [x] The one-sample smoke test passed, and its measured cost is recorded here.
- [x] Hand grades of 15–20 answers are compared with the judge, and the agreement is written down ("Hand-grading result").
- [x] `baseline.json` is committed from three runs, and each threshold in `config.py` sits above the measured spread with its reasoning.
- [x] A deliberately worse PR (e.g. `TOP_K = 1` on a throwaway branch) fails the Actions job, and the normal one passes. (2026-12-31; the passing run was a manual one on `main`.)
- [x] `pytest` passes with no network.
- [x] ADR-004 (Ragas) is written; CLAUDE.md, the PRD (success criteria, Commands, open questions 2 and 3, the Evals row) and the README are updated, including the PRD's Evals row and the plan's judge setup: "temperature 0" becomes "no sampling parameters, thinking off, effort low".
- [ ] no-mistakes switches from `--skip ci` to running CI.

## Risks

| Risk | Mitigation |
|---|---|
| Ragas 0.4.4's dependencies conflict with the current pins | Resolve them in a scratch venv first (plan task 1, "Ask first"), before any code depends on Ragas. |
| instructor doesn't forward `thinking` / `output_config`, or mishandles Sonnet 5.5's response blocks | The one-sample smoke test checks it before any full run. The fallback is leaving thinking at its default and raising `JUDGE_MAX_TOKENS`, which costs more; that change comes back to the owner. |
| Judge noise is larger than real regressions | The 3-run spread sets the thresholds; the deterministic metrics (hit rate, citation validity, refusal) anchor the judged ones. |
| Self-preference: a Claude judge scoring Claude answers | Hand-grading before the baseline (owner, grill Q6). |
| A PDF's text steers the judge ("rate this answer faithful") | The golden PDF is a public-domain CDC report the owner chose, and the hand grades would show a skewed judge. The injection-attacker agent covers the answer side. |
| The live database is paused when CI runs | A loud one-line failure. The weekly run also keeps it awake. |
| Cost creeps past the cap | The per-run cost is printed from `usage` in every run, and the cap is about $2 a run until the switch to option (a). |
| The schedule keeps spending after the project is retired | GitHub disables it after 60 days without activity; the owner can also disable it in one click. |

## Out of scope

- Langfuse or any tracing.
- Gating on cached results, a second judge, thresholds computed at run time, or vector and keyword modes in CI.
- Changes to `answer.py` or `retrieve.py`. A score drop found here becomes its own spec.
- Ragas metrics beyond the four, and Ragas test-set generation.
- The deployed app's evals (FastAPI stage).

## Open questions

None. Resolved 2026-12-18: (1) the judge runs with no sampling parameters, thinking off and effort low; (2) about $2 per CI run with all four Ragas metrics gated, switching to option (a) towards the end of the project; (3) Ragas's dependencies go in `requirements-evals.txt`; (4) one PDF this stage; (5) a read-only database role for CI is a follow-up. Each is folded into Decisions above.

## Follow-ups

- **Read-only database role for CI** (owner, 2026-12-18): a `SELECT`-only Postgres role for the CI `DATABASE_URL`, so a leaked CI secret can't write. It needs a migration on the live project ("Ask first"); spec it after this stage.
- **Switch CI to option (a)** (owner, 2026-12-18), towards the end of the project: set `EVAL_GATED_METRICS = ("faithfulness", "answer_relevancy")`, which brings each PR run to about $0.40. The weekly run still scores all four. Re-check the thresholds when doing it: the baseline doesn't change, only which metrics gate.
