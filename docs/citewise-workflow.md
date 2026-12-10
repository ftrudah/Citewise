# Citewise workflow

How Citewise gets built. Citewise is a learning project for RAG, so every stage starts with
understanding the concept, not writing code. This workflow sits on top of the rules in
`CLAUDE.md` and `docs/PRD.md`: spec → plan → tasks → implement, the owner approves each
phase, "Ask first" boundaries, and source-driven work. It doesn't replace any of them.

## The loop for every RAG stage

| Step | What happens | Tools |
|---|---|---|
| 1. Learn | Understand the concept before any code (e.g. "why do chunks overlap?"). The owner explains it back in their own words. | `deeptutor` (Teacher mode), `/teach`, `/how` on existing code, `/why` on past decisions |
| 2. Grill | Get questioned one question at a time until the feature is sharp | `interview-me` |
| 3. Spec | Write `docs/specs/<feature>.md`. **Owner approves.** | `spec-driven-development`, `source-driven-development` for Voyage, Anthropic, Supabase and Ragas |
| 4. Plan + tasks | Write `tasks/plan.md` and `tasks/todo.md`. **Owner approves.** | `planning-and-task-breakdown`; use `/architect` first for structural stages |
| 5. Build | One task per "go". Write the test first, then the smallest change. | `superpowers:test-driven-development`, ponytail |
| 6. Evaluate | Run the stage's checkpoint; from retrieval on, run the golden set | `pytest`, `scripts/smoke_test.py`, the eval harness |
| 7. Review | Before every commit | `code-review-and-quality` or `ponytail-review`, `/blast-radius`; `/interrogate` for answer and citation work |
| 8. Ship | After the owner's "go" | no-mistakes with `--skip ci` until CI exists → PR → owner merges |
| 9. Lock it in | Update CLAUDE.md "Project state", archive the plan | `/reflect`; `/correct` when a mistake repeats |

## Stages

| Stage (PRD) | What to learn | Extra tools |
|---|---|---|
| Extract + chunk | Why line splits and header noise hurt retrieval | Read the chunk review (T4) with `deeptutor` |
| `ingest.py`: hash, embed, store | Embeddings, content hashing, pgvector | Check the Voyage and psycopg docs first; schema changes are "Ask first" |
| `retrieve.py`: vector, keyword, hybrid (RRF) | Similarity search, full-text search, rank fusion | `/architect`; `/arena` or "use a workflow" to compare variants |
| `answer.py` + citations | Grounding, citation checking, prompt injection | `/interrogate` plus the adversarial agents below |
| Evals: golden set, Ragas, CI gate | Faithfulness, recall, hit rate at 5 | The eval harness is the evaluation agent; "use a workflow" to investigate a score drop. Drop `--skip ci` once CI exists. |
| FastAPI + UI + deploy | Serverless limits, connection pooling | `/architect`, then a coding ↔ browser-evaluator loop with `/create-verification-skill` |

## Adversarial agents (bring up at `answer.py`)

**When work on `answer.py` starts, Claude raises this before the spec is written:** propose
building these three agents in `.claude/agents/`, and ask the owner whether to build them.

1. **Citation checker:** finds claims the cited passage doesn't support (PRD: "every citation
   machine-checked").
2. **Injection attacker:** plants instructions in a test PDF and tries to hijack the answer.
   PDF text is untrusted (see CLAUDE.md).
3. **Isolation tester:** tries to read another user's documents (PRD: "two users cannot see
   each other's documents").

After they're built, run them with `/interrogate` on every change to answering, citations or
data access.

## Guardrails

- The repo is public: no-mistakes runs must keep `test.evidence.attach_media: false` and
  `intent.publish_intent: false` (both in `~/.no-mistakes/config.yaml`), so PRs never carry screenshots or chat summaries.
- The Supabase MCP rules in CLAUDE.md still apply: approve every call by hand, never
  `apply_migration`, and no DDL through `execute_sql`.
- Use "use a workflow", `/swarm` and `/arena` only for comparisons and debugging. They start
  many agents.
