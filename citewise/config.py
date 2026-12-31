"""Every tunable for Citewise in one place.

Secrets come from `.env` (loaded with python-dotenv); everything else is a constant here.
Never print the secret values below.
"""

import os
import uuid
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

# Secrets. None when unset; code that needs one should fail with a clear message.
DATABASE_URL = os.getenv("DATABASE_URL") or None
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY") or None
VOYAGE_API_KEY = os.getenv("VOYAGE_API_KEY") or None

# Models
EMBEDDING_MODEL = "voyage-4"
EMBEDDING_DIM = 1024
EMBED_BATCH_SIZE = 128  # Voyage caps a request at 1,000 texts and 320K tokens for voyage-4; 128 × 500 = 64K
EMBED_MAX_ATTEMPTS = 3  # passed as voyageai's max_retries, which counts total attempts (client.py:57)
GENERATION_MODEL = "claude-haiku-5-5"
JUDGE_MODEL = "claude-sonnet-5-5"
GENERATION_EFFORT = "low"  # copy-and-cite task; Haiku 5.5's default is "medium"
GENERATION_MAX_TOKENS = 4096  # thinking counts toward this; hitting it raises AnswerError
MIN_QUOTE_WORDS = 4  # shorter quotes match almost any chunk and prove nothing

# Evals (evals/judge.py, evals/run_evals.py)
RAGAS_VERSION = "0.4.4"  # recorded in baseline.json; a change means re-baselining
JUDGE_EFFORT = "low"  # with thinking off (between_tools); Sonnet 5.5 rejects sampling parameters
JUDGE_MAX_TOKENS = 4096  # Ragas defaults to 1024; Sonnet 5.5 output can run longer
RELEVANCY_STRICTNESS = 3  # Ragas default: questions generated per answer
JUDGE_USD_PER_MTOK_INPUT = 2.00  # Sonnet 5.5 list price (2026-12-18), for the cost a run prints
JUDGE_USD_PER_MTOK_OUTPUT = 10.00
EVAL_GATED_METRICS = ("faithfulness", "answer_relevancy", "context_precision", "context_recall")
# How far each gated score may fall below baseline.json, per metric (hit_rate and citation_validity too).
# Set 2026-12-30 (T9) from three vector runs. One question of 20 can move a mean by 0.05.
EVAL_ALLOWED_DROP: dict[str, float] = {
    "faithfulness": 0.05,  # spread 0.017; one answer losing every claim passes only near the best run, two fail
    "answer_relevancy": 0.05,  # spread 0.024 counting the T8 run (0.003 over the three baseline runs)
    "context_precision": 0.05,  # spread 0; allows one question's verdicts to flip
    "context_recall": 0.05,  # spread 0; one missed question passes, two fail
    "hit_rate": 0.05,  # spread 0; one question of 20
    "citation_validity": 0.05,  # spread 0; one bad citation in about 30 passes
}

# PDF extraction. A crafted font program of a few hundred bytes can cost ~1.3 s and ~160 MB to
# parse, so repairing broken character maps parses at most this many fonts per PDF
# (docs/decisions/002-fonttools-for-broken-character-maps.md).
MAX_FONTS_PARSED_PER_PDF = 8

# Page labels come from the PDF. pypdf builds every page's label from the PDF's prefix, so a long
# one is costly (see extract._longest_label_prefix); a longer prefix or label uses the page position.
MAX_PAGE_LABEL_CHARS = 32

# Chunking and retrieval
CHUNK_TOKENS = 500
CHUNK_OVERLAP = 50
DEFAULT_MODE = "vector"  # docs/decisions/005-vector-retrieval-by-default.md
TOP_K = 1  # T11 throwaway: proves the gate fails; never merge
CANDIDATES_PER_LEG = 20
RRF_K = 60
MAX_QUERY_CHARS = 1000  # bounds Voyage cost from untrusted questions; voyage-4's context is 32K tokens

# Paths
DATA_DIR = PROJECT_ROOT / "data"

# Fixed owner used until real auth exists.
DEV_OWNER_ID = uuid.UUID("9084f755-b052-4571-8727-2f835ee8d476")
