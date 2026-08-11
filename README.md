# GraphOne Intelligence Graph

## Objective

The GraphOne Intelligence Graph is an automated data collection and processing system designed to aggregate and structure data from diverse industry sources into a unified intelligence dataset. The system collects structured data from:

- Startups
- Products
- Research Papers
- Jobs
- News

It performs comprehensive data enrichment and processing, including:
- **Validation**: Schema enforcement using Pydantic.
- **Deduplication**: Resolving duplicate entries across canonical URLs and normalized names.
- **GitHub Enrichment**: Fetching repository metadata and star counts via the GitHub API.
- **LLM Extraction**: Structuring unstructured text (such as News articles) into structured formats with high source fidelity.
- **Entity Resolution**: Generating stable identifiers to map entities (like Companies and Persons) across different records.
- **Provenance Tracking**: Preserving source URLs and metadata for auditability.
- **Anti-bot Handling**: Implementing bounded retries, exponential backoff, jitter, and 429/503 management.
- **Structured JSON Output**: Persisting data locally into structured artifacts for downstream processing.

## Architecture

The system architecture is bifurcated into what is currently **IMPLEMENTED** locally and what is **PROPOSED FOR SCALE** (e.g. for a 500K+ record dataset).

### IMPLEMENTED
- **Collectors & Async HTTP**: Single local Python process using `asyncio` and `aiohttp` to fetch data concurrently with bounded semaphores.
- **Local Artifact Storage**: Writes completed records as structured JSON artifacts.
- **Data Deduplication**: Local deduplication utilizing canonical keys before writes.
- **Resilience**: Source-local health tracking, exponential backoff, and rate-limit pause logic (especially for GitHub).
- **LLM Provider Abstraction**: Configured ordered fallback (Gemini -> Groq -> DeepSeek) with 413 chunking support.
- **Entity Resolution**: In-memory deterministic normalization and fuzzy matching to resolve canonical aliases.

### PROPOSED FOR SCALE
*(Note: These are design targets and are **not** deployed in this repository.)*
- **Storage**: S3-compatible object storage for raw evidence. PostgreSQL for canonical records, provenance, and idempotency constraints.
- **Message Queues**: Durable queueing and horizontally scaled crawler workers.
- **Search & Graph**: pgvector for embeddings/semantic retrieval and Neo4j for relationship graph traversals.

## Data Sources

The following sources are configured for collection:
- **Research Papers**: Fetched from arXiv APIs. Used to build a repository of relevant academic papers. Outputs to `data/research_papers.json`.
- **Startups**: Target collection of technology startups. Outputs to `data/startups.json`.
- **Products**: Target collection of product listings. Outputs to `data/products.json`.
- **Jobs**: Aggregated from Arbeitnow, Himalayas, Jobicy, 4dayweek, and Ashby APIs. Outputs to `data/jobs.json`. Subject to strict <24h freshness requirement.
- **News**: Scraped from major RSS feeds. Outputs to `data/news.json`. Subject to strict <24h freshness requirement.

## Dataset Results

Based on the actual generated JSON artifacts:

- **Startups**: 0 (MISSING)
- **Products**: 0 (MISSING)
- **Research Papers**: 1000
- **Jobs**: 30
- **News**: 12
- **GitHub repositories/stars**: 41 repositories / 41 stars retrieved
- **Entity mappings**: 5657 unique mappings resolved

## Research Paper Pipeline

The research paper collection pipeline implements:
- **Source Collection**: Concurrent fetching from arXiv.
- **Pagination**: Iterative page parsing up to the `TOTAL_PAPERS` target.
- **Deduplication**: URL-based uniqueness checks.
- **Validation**: Strict schema requirements (titles, authors, published dates).
- **GitHub Repository Matching**: Links arXiv papers to official repositories if specified.
- **GitHub Stars**: Fetches exact star counts from GitHub using authenticated endpoints.
- **Rate-limit Handling**: Honors `Retry-After` reset headers via GitHub-specific pausing mechanisms.
- **Previous Enrichment Reuse**: Re-loads prior github metadata from artifacts to avoid unnecessary network queries during re-runs.

## Jobs + News Freshness

To maintain a real-time pulse on the industry, Jobs and News enforce strict chronological freshness.
Only records posted within the **last 24 hours** (measured against current UTC time) are accepted. Stale records, future dates, or malformed strings are silently rejected.
- **Jobs** uses the `postedAt` field for freshness comparisons.
- **News** uses the `publishedAt` field for freshness comparisons.

## LLM Pipeline

The unstructured extraction pipeline leverages ordered multi-provider fallback.
Configured providers and models:
1. **Gemini** (`gemini-2.5-flash`)
2. **Groq** (`llama-3.3-70b-versatile`)
3. **DeepSeek** (`deepseek-chat`)

Key features:
- **Structured extraction**: Outputs strictly enforced JSON structures for content types.
- **Schema validation**: Automatically filters out missing or unsupported schema fields.
- **Source fidelity**: Validates that all textual extractions (urls, names) exist in the source document.
- **413 handling**: Automatically splits large inputs into paragraph-aware chunks.
- **429 handling**: Honors `Retry-After` or backs off exponentially.
- **Retries/backoff**: Bound retries up to 3 times before erroring out.
- **Fallback**: Gracefully falls back to the next configured provider on hard failure.

## Entity Resolution

The entity resolution engine normalizes entities across divergent datasets.
- **Normalization**: Strips common corporate suffixes (Inc, LLC, Ltd) and domains.
- **Deterministic matching**: Prefers exact string matching or spacing-insensitive aliases.
- **Confidence scoring**: Calculates string similarity thresholds.
- **Provenance**: Ensures all mappings retain their source URLs.
- **Duplicate mapping protection**: Exact duplicate mention+canonical combinations are dropped prior to log creation.
- **Entity mapping log**: 5657 valid mappings were generated in this run.

## Anti-Bot / Resilience

The async web client respects upstream availability and implements source-local pausing:
- **429 handling**: Follows `Retry-After` values or applies exponential backoff.
- **403/503 handling**: Transient server errors are automatically retried.
- **Exponential backoff**: Implemented with up to 30 seconds maximum wait time.
- **Jitter**: Introduces random delay offsets to prevent thundering herds.
- **Bounded retries**: A maximum of 3 retries is permitted per request.
- **Timeout handling**: 30-second default request timeout.
- **Connection failures**: Handled gracefully without crashing the global loop.
- **CAPTCHA/challenge detection**: Identifies Cloudflare/DataDome challenge responses.
- **Robots/access restrictions**: Honors explicit HTTP blocking.
- **Source-local health tracking**: Ensures unrelated APIs are not throttled when one provider fails.

*Note: The system explicitly does NOT bypass CAPTCHA or sophisticated anti-bot protections.*

## Security

Security is foundational to the current implementation:
- **.env usage**: API keys (`GITHUB_TOKEN`, `GEMINI_API_KEY`, etc.) are securely loaded from a `.env` file.
- **API key protection**: No secrets are committed to the codebase or displayed in diagnostics.
- **.gitignore**: The `.env` file is excluded from version control.
- **Safe diagnostics**: Provider diagnostics run simple ping queries without leaking keys.

## Testing

The system supports built-in unit tests and diagnostic verifications which passed successfully:
- LLM Provider diagnostics (`test_llm.py`)
- Anti-bot / Web client heuristics (`test_antibot.py`)
- Entity resolution logic (`run_entity_test()`)

## Configuration

The environment is configured via standard variables:
```env
APP_NAME=GraphOne-Intelligence-Graph
GITHUB_TOKEN=your_token_here
GEMINI_API_KEY=your_key_here
GROQ_API_KEY=your_key_here
DEEPSEEK_API_KEY=your_key_here
TOTAL_PAPERS=1000
JOBS_TOTAL=30
```

## Commands

### Safe / Diagnostic Commands (No network ingestion):
- `python main.py --help`
- `python main.py --papers-config-test`
- `python main.py --validate-papers`
- `python main.py --entity-test`
- `python main.py --entity-validate`
- `python main.py --antibot-test`
- `python main.py --llm-test`
- `python main.py --llm-provider-test`
- `python main.py --llm-real-test`
- `python scripts/validate_final_artifacts.py`

### Collector Commands (WARNING: Executes network ingestion):
- `python main.py --startups`
- `python main.py --products`
- `python main.py --papers`
- `python main.py --news`
- `python main.py --jobs`
- `python main.py --all`

## Output Files

The execution generated the following valid artifacts:
- `data/research_papers.json`
- `data/jobs.json`
- `data/news.json`
- `data/entity_mapping_log.json`
- `architecture.pdf`
