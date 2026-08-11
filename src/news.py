import asyncio
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from urllib.parse import urldefrag, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from pydantic import ValidationError

from src.config import NEWS_ARTICLE_CONCURRENCY, NEWS_MAX_ARTICLES_PER_SOURCE
from src.models import NewsContent, NewsRecord, Source


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NewsSource:
    name: str
    feed_url: str


@dataclass
class SourceStats:
    fetched: int = 0
    fresh: int = 0
    stale_rejected: int = 0
    invalid: int = 0
    duplicates: int = 0
    errors: int = 0
    records: list = field(default_factory=list)


NEWS_SOURCES = (
    NewsSource("Google AI Blog", "https://blog.google/technology/ai/rss/"),
    NewsSource(
        "The Verge AI",
        "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
    ),
    NewsSource(
        "TechCrunch AI",
        "https://techcrunch.com/category/artificial-intelligence/feed/",
    ),
    NewsSource(
        "MIT Technology Review AI",
        "https://www.technologyreview.com/topic/artificial-intelligence/feed/",
    ),
    NewsSource("Hugging Face Blog", "https://huggingface.co/blog/feed.xml"),
)


def _text(element):
    if element is None or element.text is None:
        return None
    value = " ".join(unescape(element.text).split())
    return value or None


def _child_text(element, names):
    for name in names:
        child = element.find(name)
        value = _text(child)
        if value:
            return value
    return None


def _article_url(element):
    link = element.find("link")
    if link is None:
        link = element.find("{http://www.w3.org/2005/Atom}link")
    if link is not None and link.attrib.get("href"):
        return link.attrib["href"].strip()
    return _text(link)


def _published_at(element):
    value = _child_text(
        element,
        (
            "pubDate",
            "published",
            "updated",
            "{http://purl.org/dc/elements/1.1/}date",
            "{http://www.w3.org/2005/Atom}published",
            "{http://www.w3.org/2005/Atom}updated",
        ),
    )
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                return None
            return parsed.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            return None


def _feed_entries(xml_text):
    root = ET.fromstring(xml_text)
    entries = root.findall(".//item")
    if entries:
        return entries
    return root.findall(".//{http://www.w3.org/2005/Atom}entry")


def _summary(element):
    return _child_text(
        element,
        (
            "{http://purl.org/rss/1.0/modules/content/}encoded",
            "description",
            "summary",
            "{http://www.w3.org/2005/Atom}summary",
        ),
    )


def _canonical_url(value):
    parsed = urlsplit(urldefrag(value)[0])
    hostname = (parsed.hostname or "").lower()
    netloc = hostname
    if parsed.port:
        netloc = f"{hostname}:{parsed.port}"
    path = parsed.path.rstrip("/") or "/"
    return urlunsplit((parsed.scheme.lower(), netloc, path, parsed.query, ""))


def _headline_key(value):
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _extract_full_text(html):
    soup = BeautifulSoup(html, "html.parser")
    article = soup.find("article")
    if article is None:
        return None
    for node in article.find_all(("script", "style", "noscript")):
        node.decompose()
    text = " ".join(article.get_text(" ", strip=True).split())
    return text if len(text) >= 200 else None


async def _fetch_full_text(client, record, semaphore):
    try:
        async with semaphore:
            html = await client.get_text(str(record.content.articleUrl))
        full_text = _extract_full_text(html or "")
        if full_text:
            record.content.fullText = full_text
    except Exception as error:
        logger.info(
            "Full text unavailable for %s: %s",
            record.content.articleUrl,
            type(error).__name__,
        )


async def _collect_source(client, source, now):
    stats = SourceStats()
    try:
        xml_text = await client.get_text(source.feed_url)
        entries = _feed_entries(xml_text or "")
    except Exception as error:
        stats.errors += 1
        logger.warning("News feed failed for %s: %s", source.name, error)
        return source, stats

    candidates = []
    for entry in entries[:NEWS_MAX_ARTICLES_PER_SOURCE * 2]:
        stats.fetched += 1
        headline = _child_text(
            entry,
            ("title", "{http://www.w3.org/2005/Atom}title"),
        )
        article_url = _article_url(entry)
        published_at = _published_at(entry)
        if not headline or not article_url or published_at is None:
            stats.invalid += 1
            continue
        age = now - published_at
        if age < timedelta(0) or age > timedelta(hours=24):
            stats.stale_rejected += 1
            continue
        try:
            candidates.append(
                NewsRecord(
                    source=Source(name=source.name, url=source.feed_url),
                    content=NewsContent(
                        headline=headline,
                        summary=_summary(entry),
                        articleUrl=article_url,
                        publishedAt=published_at,
                    ),
                    collectedAt=now,
                )
            )
            stats.fresh += 1
        except ValidationError:
            stats.invalid += 1

    seen_urls = set()
    seen_headlines = set()
    for record in candidates:
        url_key = _canonical_url(str(record.content.articleUrl))
        headline_key = _headline_key(record.content.headline)
        if url_key in seen_urls or headline_key in seen_headlines:
            stats.duplicates += 1
            continue
        seen_urls.add(url_key)
        seen_headlines.add(headline_key)
        stats.records.append(record)

    semaphore = asyncio.Semaphore(max(1, NEWS_ARTICLE_CONCURRENCY))
    await asyncio.gather(
        *(_fetch_full_text(client, record, semaphore) for record in stats.records)
    )
    return source, stats


async def collect_news(client, now=None):
    collection_time = now or datetime.now(timezone.utc)
    results = await asyncio.gather(
        *(_collect_source(client, source, collection_time) for source in NEWS_SOURCES)
    )
    records = []
    seen_urls = set()
    for source, stats in results:
        for record in stats.records:
            key = _canonical_url(str(record.content.articleUrl))
            if key in seen_urls:
                stats.duplicates += 1
                continue
            seen_urls.add(key)
            records.append(record)
    return records, {source.name: stats for source, stats in results}