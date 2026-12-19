from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]


def _load_local_env(path: Path) -> None:
    """Load repo-local .env values without overriding existing env vars."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


_load_local_env(ROOT / ".env")

# Corpus mode: synthetic | real_india | both
# - synthetic: uses corpus/manifest.csv and DATABASE_URL
# - real_india: uses corpus/real_india/manifest.csv and DATABASE_URL (same DB, different doc_id prefix)
# - both: uses both manifests and DATABASE_URL
LEXGRAPH_CORPUS_MODE = os.getenv("LEXGRAPH_CORPUS_MODE", "synthetic").strip().lower()

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://lexgraph:lexgraph@localhost:5432/lexgraph",
)

def _direct_database_url(url: str) -> str:
    """Use Neon's direct endpoint instead of its PgBouncer pooler.

    Neon's pooler can return more than one protocol result for internal
    transaction commands (observed on COMMIT), which psycopg rejects. Schema
    migrations and the app's short-lived connections do not need pooling, so
    strip Neon's ``-pooler`` hostname suffix while preserving credentials and
    query parameters.
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    host = (parts.hostname or "").lower()
    if not host.endswith(".neon.tech") or "-pooler." not in host:
        return url
    direct_host = host.replace("-pooler.", ".", 1)
    prefix, sep, hostport = parts.netloc.rpartition("@")
    if hostport.startswith("["):
        return url  # IPv6 literals are not Neon pooler hostnames
    port = ""
    if ":" in hostport:
        _, _, port = hostport.rpartition(":")
        port = f":{port}"
    netloc = f"{prefix}{sep}{direct_host}{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def get_database_url() -> str:
    """Get the appropriate database URL based on corpus mode."""
    return _direct_database_url(DATABASE_URL)

def get_manifest_path() -> Path:
    """Get the appropriate manifest path based on corpus mode."""
    if LEXGRAPH_CORPUS_MODE == "real_india":
        return ROOT / "corpus" / "real_india" / "manifest.csv"
    return ROOT / "corpus" / "manifest.csv"

EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "384"))

# Optional in-app HTTP basic auth for platforms without a proxy auth layer
# (e.g. Render). Leave both empty to disable. /health stays public so platform
# health checks pass.
APP_BASIC_AUTH_USER = os.getenv("APP_BASIC_AUTH_USER", "").strip()
APP_BASIC_AUTH_PASSWORD = os.getenv("APP_BASIC_AUTH_PASSWORD", "")
MODEL_CACHE_DIR = Path(
    os.getenv("MODEL_CACHE_DIR", str(ROOT / "data" / "models"))
)
SYNTHETIC_NOTICE = "SYNTHETIC — NOT A REAL JUDGMENT"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


# Answer generation: local extractive mode only. No external LLM provider is
# configured, so corpus text is never sent outside the application.
ANSWER_MIN_SUPPORT_SCORE = float(os.getenv("ANSWER_MIN_SUPPORT_SCORE", "0.25"))
ANSWER_MIN_PASSAGES = int(os.getenv("ANSWER_MIN_PASSAGES", "1"))
ANSWER_MAX_CITATIONS = int(os.getenv("ANSWER_MAX_CITATIONS", "5"))

# Neo4j evidence graph (projection of PostgreSQL records). No Neo4j service is
# required to run the application; graph operations degrade gracefully when
# Neo4j is unreachable.
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USERNAME = os.getenv("NEO4J_USERNAME", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "lexgraph")
NEO4J_DATABASE = os.getenv("NEO4J_DATABASE", "neo4j")
NEO4J_CONNECT_TIMEOUT = float(os.getenv("NEO4J_CONNECT_TIMEOUT", "2.0"))

# Agentic tool-use system. The planner is a real Groq tool-calling model when
# GROQ_API_KEY is set; otherwise a deterministic heuristic planner keeps the
# application runnable offline. The response always reports which planner ran.
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()
GROQ_BASE_URL = os.getenv(
    "GROQ_BASE_URL", "https://api.groq.com/openai/v1"
).rstrip("/")
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "30"))
AGENT_PLANNER = os.getenv("AGENT_PLANNER", "auto").strip().lower()
AGENT_MAX_STEPS = int(os.getenv("AGENT_MAX_STEPS", "4"))
AGENT_MAX_RESULTS_PER_TOOL = int(os.getenv("AGENT_MAX_RESULTS_PER_TOOL", "5"))
AGENT_OBSERVATION_CHARS = int(os.getenv("AGENT_OBSERVATION_CHARS", "240"))
AGENT_TRACE_TEXT_CHARS = int(os.getenv("AGENT_TRACE_TEXT_CHARS", "500"))
# Evidence sufficiency guardrail. A high-scoring passage is accepted directly.
# A moderate score must also share enough content terms with the question, so a
# generic semantic neighbour cannot support an unrelated question.
AGENT_HIGH_CONFIDENCE_SCORE = float(
    os.getenv("AGENT_HIGH_CONFIDENCE_SCORE", "0.70")
)
AGENT_MIN_TERM_COVERAGE = float(os.getenv("AGENT_MIN_TERM_COVERAGE", "0.50"))
# The planner needs short result snippets to judge sufficiency. Set this to
# false to send metadata only (citations, doc ids, ranks) to the LLM provider.
AGENT_SEND_PASSAGE_TEXT = _env_bool("AGENT_SEND_PASSAGE_TEXT", True)

# GraphRAG pipeline. Extraction uses a cheaper Groq model by default; the
# stronger GROQ_MODEL remains for planning, alias confirmation, and community
# summaries. Without a key, extraction falls back to a deterministic heuristic
# and resolution stays deterministic unless an explicit LLM confirmer is used.
GRAPHRAG_EXTRACTOR = os.getenv("GRAPHRAG_EXTRACTOR", "auto").strip().lower()
GRAPHRAG_EXTRACTION_MODEL = os.getenv(
    "GRAPHRAG_EXTRACTION_MODEL", "openai/gpt-oss-20b"
).strip()
GRAPHRAG_RESOLUTION_USE_LLM = _env_bool("GRAPHRAG_RESOLUTION_USE_LLM", True)
GRAPHRAG_MIN_COMMUNITY_SIZE = int(
    os.getenv("GRAPHRAG_MIN_COMMUNITY_SIZE", "2")
)
# A cap of 0 or less means "summarize every community". The default is high
# enough for the expanded 50+ document corpus so runs do not silently truncate.
GRAPHRAG_MAX_SUMMARIES = int(os.getenv("GRAPHRAG_MAX_SUMMARIES", "200"))
GRAPHRAG_SUMMARY_SOURCE_CHUNKS = int(
    os.getenv("GRAPHRAG_SUMMARY_SOURCE_CHUNKS", "5")
)
GRAPHRAG_COMMUNITY_RANDOM_SEED = int(
    os.getenv("GRAPHRAG_COMMUNITY_RANDOM_SEED", "42")
)
GRAPHRAG_SUMMARY_MAX_TOKENS = int(
    os.getenv("GRAPHRAG_SUMMARY_MAX_TOKENS", "500")
)

# Fixed cutoff date for the curated GST/PF corpus (corpus/gst_pf/). Documents
# dated after this date are excluded by scripts/validate_manifest.py.
CORPUS_CUTOFF_DATE = "2025-12-31"