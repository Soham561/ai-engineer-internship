from pathlib import Path

import fitz


OUTPUT = Path(__file__).resolve().parent.parent / "architecture.pdf"
PAGE_WIDTH = 792
PAGE_HEIGHT = 612
NAVY = (0.08, 0.15, 0.25)
BLUE = (0.87, 0.93, 0.99)
AMBER = (1.0, 0.95, 0.82)
GREEN = (0.87, 0.96, 0.91)
GRAY = (0.95, 0.96, 0.98)
MUTED = (0.35, 0.4, 0.48)
WHITE = (1, 1, 1)


def rect(x, y, width, height):
    return fitz.Rect(x, y, x + width, y + height)


def text(page, value, box, size=9, color=NAVY, align=0, font="hebo"):
    page.insert_textbox(box, value, fontsize=size, fontname=font, color=color, align=align)


def heading(page, value, x, y, size=22):
    text(page, value, rect(x, y, 720, size + 8), size=size, color=NAVY, font="hebo")


def box(page, x, y, width, height, title, body, fill=BLUE, title_size=9, body_size=7.5):
    area = rect(x, y, width, height)
    page.draw_rect(area, color=(0.72, 0.78, 0.87), fill=fill, width=0.8)
    text(page, title, rect(x + 7, y + 5, width - 14, 16), size=title_size, color=NAVY, font="hebo")
    text(page, body, rect(x + 7, y + 23, width - 14, height - 27), size=body_size, color=NAVY)


def arrow(page, x1, y1, x2, y2, color=MUTED):
    page.draw_line((x1, y1), (x2, y2), color=color, width=1.2)
    page.draw_polyline([(x2 - 5, y2 - 3), (x2, y2), (x2 - 5, y2 + 3)], color=color, width=1.2)


def label(page, value, x, y, color):
    page.draw_rect(rect(x, y, 10, 10), color=color, fill=color)
    text(page, value, rect(x + 15, y - 2, 180, 14), size=7.5, color=MUTED)


def footer(page, number):
    page.draw_line((32, 578), (760, 578), color=(0.82, 0.85, 0.9), width=0.6)
    text(page, "GraphOne / AI Engineer Internship - Architecture", rect(32, 584, 500, 12), size=7, color=MUTED)
    text(page, f"Page {number} of 3", rect(690, 584, 70, 12), size=7, color=MUTED, align=2)


def page_one(document):
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    heading(page, "System Architecture", 32, 28)
    text(page, "Current implementation mapped to a defensible 500K-record scale-up", rect(34, 58, 600, 18), size=10, color=MUTED)
    label(page, "IMPLEMENTED", 550, 35, (0.25, 0.55, 0.85))
    label(page, "PROPOSED FOR SCALE", 650, 35, (0.9, 0.6, 0.12))

    boxes = [
        (32, 105, 125, "Sources", "arXiv, YC, RSS feeds, public job APIs, GitHub"),
        (178, 105, 125, "Async HTTP", "AsyncHTTPClient\nbounded semaphores\nUSER_AGENT"),
        (324, 105, 125, "Resilience", "Retries, jitter, Retry-After\nanti-bot classification\nsource health/pause"),
        (470, 105, 125, "Collectors", "Papers, startups, products\nnews, jobs\nsource-specific parsing"),
        (616, 105, 144, "Raw artifacts", "JSON output\nsource.name + source.url\noriginal record preserved"),
    ]
    for x, y, w, title, body in boxes:
        box(page, x, y, w, 64, title, body, BLUE)
    for x in (157, 303, 449, 595):
        arrow(page, x, 137, x + 19, 137)

    boxes2 = [
        (105, 220, 145, "Validation", "Pydantic schemas\nURL/timestamp checks\nreject invalid data"),
        (275, 220, 145, "Deduplication", "canonical URLs\nnormalized names\nsource-aware keys"),
        (445, 220, 145, "LLM extraction", "Gemini -> Groq -> DeepSeek\nstructured JSON\n413 chunking"),
        (615, 220, 145, "Entity layer", "deterministic IDs\naliases + mapping log\nconservative matching"),
    ]
    for x, y, w, title, body in boxes2:
        box(page, x, y, w, 64, title, body, BLUE)
    arrow(page, 396, 169, 396, 216)
    for x in (250, 420, 590):
        arrow(page, x, 252, x + 19, 252)

    box(page, 32, 325, 350, 105, "Current implementation", """Implemented in the repository:
• one local Python process; asyncio/aiohttp; bounded concurrency
• source-specific collectors write complete JSON artifacts
• GitHub enrichment has dedicated rate-limit pause/resume logic
• LLM provider abstraction, structured validation and source fidelity
• entity mapping and anti-bot source health are local/in-memory""", GREEN, body_size=8)
    box(page, 410, 325, 350, 105, "Scale-up boundary", """Proposed for 500K+ records:
• scheduler -> durable queue -> horizontally scaled workers
• shared object storage, relational uniqueness and checkpoint state
• independent processing workers for extraction/entity/embeddings
• API/Sheet consumers read canonical, provenance-linked records
These are design targets, not current dependencies.""", AMBER, body_size=8)

    box(page, 32, 455, 728, 85, "Data contract", """Every record retains source provenance and original fields. Current outputs: data/startups.json, products.json, research_papers.json, news.json, jobs.json, plus entity_mapping_log.json. The proposed canonical layer adds stable IDs and idempotent writes without deleting raw/source records.""", GRAY, body_size=8.3)
    footer(page, 1)


def page_two(document):
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    heading(page, "Scale, Limits, Freshness", 32, 28)
    text(page, "Backpressure and idempotency are infrastructure requirements beyond the current local process", rect(34, 58, 700, 18), size=10, color=MUTED)

    scale = [
        (32, "Scheduler", "source cursors\ncron / event trigger", AMBER),
        (180, "Durable queue", "partition by source\nretry/dead letter", AMBER),
        (328, "Crawler workers", "bounded asyncio\nper-source budgets", AMBER),
        (476, "Shared raw store", "object storage\ncheckpoint + provenance", AMBER),
        (624, "Processors", "validate/dedup\nLLM/entity/vector", AMBER),
    ]
    for x, title, body, fill in scale:
        box(page, x, 100, 125, 65, title, body, fill)
    for x in (157, 305, 453, 601):
        arrow(page, x, 132, x + 23, 132)
    text(page, "500K path: workers scale horizontally, while source budgets, queue backpressure, checkpointing and idempotent writes prevent a thundering herd.", rect(32, 180, 728, 25), size=9, color=NAVY)

    box(page, 32, 220, 350, 140, "HTTP 413: implemented LLM path", """Large source document
        ↓ input-size check
paragraph -> section -> sentence -> char chunks
        ↓ each chunk keeps type, URL, index/total
provider request
        ↓ 413
halve chunk size; bounded retry; deterministic merge

Naive truncation can remove titles, dates, entities or provenance.""", BLUE, body_size=8)
    box(page, 410, 220, 350, 140, "HTTP 429: two implemented paths", """LLM providers: Retry-After when present; otherwise exponential backoff + jitter; bounded retries; fallback Gemini -> Groq -> DeepSeek.

HTTP/source layer: source-local pause and health state; 429/503/520-class failures retry safely. GitHub retains its existing reset-header pause/resume logic. Unrelated sources are not globally paused.""", BLUE, body_size=8)

    box(page, 32, 385, 350, 145, "Freshness", """News and Jobs parse source publication/posting timestamps, normalize to UTC, and accept only records from the prior 24 hours. Unknown/future/stale timestamps are rejected. Papers retain source publication dates; collectedAt is separate.

At scale: use deterministic source+external-ID/URL keys, source cursors and an ingestion timestamp; workers compare the same source timestamp against one collection window.""", GREEN, body_size=8)
    box(page, 410, 385, 350, 145, "Distributed deduplication", """Current local JSON dedup is not distributed locking. Proposed shared layer:
• canonical URL or source+external ID uniqueness
• normalized title/name fallback only within a source/type block
• content hash where appropriate
• idempotent upsert and checkpoint transaction

Worker A/B/C can safely repeat work; uniqueness constraints decide the winner without deleting raw evidence.""", AMBER, body_size=8)
    footer(page, 2)


def page_three(document):
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    heading(page, "Storage, Graph and Operations", 32, 28)
    text(page, "Separation of raw evidence, structured records, canonical entities and retrieval indexes", rect(34, 58, 700, 18), size=10, color=MUTED)

    storage = [
        (32, "RAW DATA", "S3-compatible object storage\nimmutable source payloads\npartition by source/date", AMBER),
        (214, "STRUCTURED", "PostgreSQL proposed\nrecords, provenance, freshness\nunique/idempotent constraints", AMBER),
        (396, "VECTOR", "pgvector proposed\nembeddings + metadata filters\nsemantic retrieval", AMBER),
        (578, "GRAPH", "Neo4j proposed\ncanonical IDs + edges\nrelationship traversal", AMBER),
    ]
    for x, title, body, fill in storage:
        box(page, x, 100, 165, 75, title, body, fill)
    for x in (197, 379, 561):
        arrow(page, x, 137, x + 17, 137)
    text(page, "Current: JSON files under data/ and local processed artifacts. Proposed stores are not present in the current repository.", rect(32, 190, 728, 20), size=8.5, color=MUTED)

    box(page, 32, 225, 350, 125, "Canonical graph model", """Company --produces--> Product
Company --employs/posts--> Person / Job
Person --authors--> Research Paper
Company --repository--> GitHub Repository
Company --appears in--> News
Company --posts--> Job

Entity Resolution supplies stable entity_id, aliases, confidence and an auditable mapping log.""", GREEN, body_size=8)
    box(page, 410, 225, 350, 125, "Vector search (proposed)", """Embed source-backed descriptions, paper abstracts/text, news summaries and job descriptions after validation. Store embedding + record ID + source URL + model/version.

Supports semantic search, similar products/companies, related papers/news and job/research similarity. Vectors are not currently stored.""", AMBER, body_size=8)

    box(page, 32, 375, 230, 150, "Failure isolation", """GitHub: existing dedicated pause/resume.
LLM provider: ordered fallback.
News/jobs source: continue other sources.
Anti-bot: terminal challenge/access state.
Worker crash: queue retry/checkpoint.
DB outage (proposed): durable retry/dead letter.""", BLUE, body_size=8)
    box(page, 281, 375, 230, 150, "Observability", """Current: structured logs, progress output, source health counters, provider reasons.

Proposed: metrics for queue depth, retries, latency, freshness lag, source/provider health, dedup rates, worker throughput, dead letters and audit events.""", BLUE, body_size=8)
    box(page, 530, 375, 230, 150, "Provenance + security", """source.name/source.url plus paper, article, job and GitHub URLs stay attached. This supports audit, freshness, debugging, entity resolution and hallucination prevention.

Current .env is Git-ignored; production should use secret management, least privilege, HTTPS, validation and redacted logs.""", GREEN, body_size=8)
    footer(page, 3)


def main():
    document = fitz.open()
    page_one(document)
    page_two(document)
    page_three(document)
    document.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    main()