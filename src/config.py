from pathlib import Path
import os

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


APP_NAME = os.getenv(
    "APP_NAME",
    "GraphOne-Intelligence-Graph"
)

ENVIRONMENT = os.getenv(
    "ENVIRONMENT",
    "development"
)


DATA_DIR = BASE_DIR / "data"
RAW_DATA_DIR = DATA_DIR / "raw"
PROCESSED_DATA_DIR = DATA_DIR / "processed"
LOG_DIR = BASE_DIR / "logs"

RAW_DATA_DIR.mkdir(
    parents=True,
    exist_ok=True
)

PROCESSED_DATA_DIR.mkdir(
    parents=True,
    exist_ok=True
)

LOG_DIR.mkdir(
    parents=True,
    exist_ok=True
)


REQUEST_TIMEOUT = int(
    os.getenv(
        "REQUEST_TIMEOUT",
        "30"
    )
)

MAX_CONCURRENT_REQUESTS = int(
    os.getenv(
        "MAX_CONCURRENT_REQUESTS",
        "20"
    )
)

MAX_RETRIES = int(
    os.getenv(
        "MAX_RETRIES",
        "3"
    )
)


GITHUB_CONCURRENCY = int(
    os.getenv(
        "GITHUB_CONCURRENCY",
        "4"
    )
)

GITHUB_RATE_LIMIT_WAIT = int(
    os.getenv(
        "GITHUB_RATE_LIMIT_WAIT",
        "60"
    )
)

GITHUB_TOKEN = os.getenv(
    "GITHUB_TOKEN"
)


USER_AGENT = os.getenv(
    "USER_AGENT",
    "GraphOne-AI-Engineer-ResearchBot/1.0"
)


GEMINI_API_KEY = os.getenv(
    "GEMINI_API_KEY"
)

GROQ_API_KEY = os.getenv(
    "GROQ_API_KEY"
)

DEEPSEEK_API_KEY = os.getenv(
    "DEEPSEEK_API_KEY"
)


STARTUP_TOTAL = int(os.getenv("STARTUP_TOTAL", "1000"))
STARTUP_CONCURRENCY = int(
    os.getenv("STARTUP_CONCURRENCY", str(MAX_CONCURRENT_REQUESTS))
)

STARTUP_PROFILE_BATCH_SIZE = int(
    os.getenv("STARTUP_PROFILE_BATCH_SIZE", "50")
)

PRODUCT_TOTAL = int(os.getenv("PRODUCT_TOTAL", "1000"))

TOTAL_PAPERS = int(os.getenv("TOTAL_PAPERS", "1000"))
PAPER_BATCH_SIZE = int(os.getenv("PAPER_BATCH_SIZE", "100"))
PAPER_CONCURRENCY = int(
    os.getenv("PAPER_CONCURRENCY", str(MAX_CONCURRENT_REQUESTS))
)
PAPER_MAX_RETRIES = int(
    os.getenv("PAPER_MAX_RETRIES", str(MAX_RETRIES))
)

NEWS_MAX_ARTICLES_PER_SOURCE = int(
    os.getenv("NEWS_MAX_ARTICLES_PER_SOURCE", "10")
)
NEWS_ARTICLE_CONCURRENCY = int(
    os.getenv("NEWS_ARTICLE_CONCURRENCY", str(MAX_CONCURRENT_REQUESTS))
)

JOBS_TOTAL = int(os.getenv("JOBS_TOTAL", "30"))

LLM_CONCURRENCY = int(os.getenv("LLM_CONCURRENCY", "3"))
LLM_MAX_INPUT_CHARS = int(os.getenv("LLM_MAX_INPUT_CHARS", "12000"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "3"))
LLM_BASE_BACKOFF = float(os.getenv("LLM_BASE_BACKOFF", "0.5"))
LLM_MAX_BACKOFF = float(os.getenv("LLM_MAX_BACKOFF", "8"))
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

ENTITY_FUZZY_THRESHOLD = float(os.getenv("ENTITY_FUZZY_THRESHOLD", "0.93"))
ENTITY_HIGH_CONFIDENCE_THRESHOLD = float(
    os.getenv("ENTITY_HIGH_CONFIDENCE_THRESHOLD", "0.97")
)

ANTIBOT_MAX_RETRIES = int(os.getenv("ANTIBOT_MAX_RETRIES", "3"))
ANTIBOT_BASE_BACKOFF = float(os.getenv("ANTIBOT_BASE_BACKOFF", "1"))
ANTIBOT_MAX_BACKOFF = float(os.getenv("ANTIBOT_MAX_BACKOFF", "30"))
ANTIBOT_JITTER = float(os.getenv("ANTIBOT_JITTER", "1"))