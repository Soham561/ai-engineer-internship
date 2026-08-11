import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import unescape

from pydantic import ValidationError

from src.config import JOBS_TOTAL
from src.dedup import deduplicate_jobs
from src.models import JobContent, JobRecord, Source


logger = logging.getLogger(__name__)
AI_TERMS = (
    "ai", "machine learning", "ml ", "artificial intelligence",
    "deep learning", "nlp", "llm", "data scientist", "computer vision",
    "robotics", "generative", "research engineer",
)


@dataclass(frozen=True)
class JobSource:
    name: str
    url: str
    kind: str


@dataclass
class JobStats:
    fetched: int = 0
    fresh: int = 0
    stale_rejected: int = 0
    invalid: int = 0
    duplicates: int = 0
    errors: int = 0
    records: list = field(default_factory=list)


JOB_SOURCES = (
    JobSource("Arbeitnow", "https://www.arbeitnow.com/api/job-board-api", "arbeitnow"),
    JobSource("Jobicy", "https://jobicy.com/api/v2/remote-jobs?count=50", "jobicy"),
    JobSource("Himalayas", "https://himalayas.app/jobs/api", "himalayas"),
    JobSource("4DayWeek", "https://4dayweek.io/api/jobs", "four_day_week"),
    JobSource(
        "OpenAI Ashby Board",
        "https://api.ashbyhq.com/posting-api/job-board/openai",
        "ashby",
    ),
)


def _text(value):
    if value is None:
        return ""
    return unescape(str(value)).strip()


def _parse_datetime(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _is_ai_job(item, fields):
    text = " ".join(_text(item.get(field)) for field in fields).lower()
    return any(term in text for term in AI_TERMS)


def _location_value(value):
    if isinstance(value, list):
        values = []
        for item in value:
            if isinstance(item, dict):
                value_text = ", ".join(
                    _text(item.get(key)) for key in ("city", "country") if item.get(key)
                )
                if value_text:
                    values.append(value_text)
            elif _text(item):
                values.append(_text(item))
        return "; ".join(dict.fromkeys(values))
    if isinstance(value, dict):
        return _text(value.get("name"))
    return _text(value)


def _make_record(source, item, title, company, location, job_url, posted_at, now):
    if not all((_text(title), _text(company), _text(location), _text(job_url), posted_at)):
        raise ValueError("job is missing a required source field")
    return JobRecord(
        source=Source(name=source.name, url=source.url),
        content=JobContent(
            jobTitle=_text(title),
            company=_text(company),
            location=_text(location),
            jobUrl=_text(job_url),
            postedAt=posted_at,
        ),
        collectedAt=now,
    )


def _parse_item(source, item, now):
    kind = source.kind
    if kind == "arbeitnow":
        if not _is_ai_job(item, ("title", "description", "tags")):
            return None
        return _make_record(source, item, item.get("title"), item.get("company_name"), item.get("location"), item.get("url"), _parse_datetime(item.get("created_at")), now)
    if kind == "jobicy":
        if not _is_ai_job(item, ("jobTitle", "jobExcerpt", "jobDescription", "jobIndustry")):
            return None
        return _make_record(source, item, item.get("jobTitle"), item.get("companyName"), item.get("jobGeo"), item.get("url"), _parse_datetime(item.get("pubDate")), now)
    if kind == "himalayas":
        if not _is_ai_job(item, ("title", "excerpt", "description", "categories")):
            return None
        return _make_record(source, item, item.get("title"), item.get("companySlug"), _location_value(item.get("locationRestrictions")), item.get("applicationLink"), _parse_datetime(item.get("pubDate")), now)
    if kind == "four_day_week":
        if not _is_ai_job(item, ("title", "category", "stack")):
            return None
        stack = " ".join(_text(entry.get("name")) for entry in item.get("stack", []) if isinstance(entry, dict))
        if not _is_ai_job({"stack": stack}, ("stack",)):
            return None
        company = item.get("company", {}).get("name") if isinstance(item.get("company"), dict) else item.get("company_name")
        return _make_record(source, item, item.get("title"), company, _location_value(item.get("locations")) or _location_value(item.get("work_arrangement")), f"https://4dayweek.io/job/{item.get('slug')}", _parse_datetime(item.get("posted")), now)
    if kind == "ashby":
        if not _is_ai_job(item, ("title", "department", "team", "descriptionPlain")):
            return None
        location = _location_value(item.get("location")) or ("Remote" if item.get("isRemote") else "")
        return _make_record(source, item, item.get("title"), "OpenAI", location, item.get("jobUrl"), _parse_datetime(item.get("publishedAt")), now)
    raise ValueError(f"unsupported job source: {kind}")


async def _fetch_source(client, source, now):
    stats = JobStats()
    try:
        payload = await client.get_json(source.url)
        if source.kind == "arbeitnow":
            items = payload.get("data", [])
        elif source.kind == "jobicy":
            items = payload.get("jobs", [])
        elif source.kind == "himalayas":
            items = payload.get("jobs", [])
        elif source.kind == "four_day_week":
            items = payload.get("jobs", [])
        else:
            items = payload.get("jobs", [])
    except Exception as error:
        stats.errors += 1
        logger.warning("Job source failed for %s: %s", source.name, error)
        return source, stats

    stats.fetched = len(items) if isinstance(items, list) else 0
    if not isinstance(items, list):
        stats.invalid += 1
        return source, stats

    for item in items:
        try:
            record = _parse_item(source, item, now)
            if record is None:
                continue
            age = (now - record.content.postedAt).total_seconds()
            if age < 0 or age > 86400:
                stats.stale_rejected += 1
                continue
            stats.fresh += 1
            stats.records.append(record)
        except (ValueError, ValidationError, TypeError, AttributeError):
            stats.invalid += 1

    unique = deduplicate_jobs(stats.records)
    stats.duplicates = len(stats.records) - len(unique)
    stats.records = unique
    return source, stats


def _balanced_select(records_by_source, total):
    selected = []
    index = 0
    while len(selected) < total:
        added = False
        for records in records_by_source:
            if index < len(records):
                selected.append(records[index])
                added = True
                if len(selected) >= total:
                    break
        if not added:
            break
        index += 1
    return selected


async def collect_jobs(client, total=JOBS_TOTAL, now=None):
    collection_time = now or datetime.now(timezone.utc)
    results = await asyncio.gather(
        *(_fetch_source(client, source, collection_time) for source in JOB_SOURCES)
    )
    source_stats = {source.name: stats for source, stats in results}
    selected = _balanced_select([stats.records for _, stats in results], total)
    unique = deduplicate_jobs(selected)
    return unique, source_stats