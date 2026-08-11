import asyncio
import json
import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from html import unescape

from bs4 import BeautifulSoup
from pydantic import ValidationError

from src.config import STARTUP_PROFILE_BATCH_SIZE
from src.dedup import deduplicate_startups
from src.models import ProductContent, ProductRecord, Source, StartupContent, StartupRecord


logger = logging.getLogger(__name__)

YC_SITEMAP_URL = "https://www.ycombinator.com/companies/sitemap.xml"
YC_COMPANY_PREFIX = "https://www.ycombinator.com/companies/"


@dataclass
class CollectionStats:
    fetched: int = 0
    unique: int = 0
    valid: int = 0
    invalid: int = 0
    duplicates: int = 0
    errors: int = 0


def _clean(value):
    if not isinstance(value, str):
        return None
    value = " ".join(unescape(value).split())
    return value or None


def _profile_payload(html):
    soup = BeautifulSoup(html, "html.parser")
    node = soup.find(attrs={"data-page": True})
    if node is None:
        raise ValueError("YC profile has no structured data-page payload")
    payload = json.loads(unescape(node["data-page"]))
    company = payload.get("props", {}).get("company")
    if not isinstance(company, dict):
        raise ValueError("YC profile has no company object")
    return company


def _company_urls(xml_text):
    root = ET.fromstring(xml_text)
    namespace = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    urls = []
    for element in root.findall("sm:url/sm:loc", namespace):
        url = _clean(element.text)
        if url and url.startswith(YC_COMPANY_PREFIX):
            suffix = url[len(YC_COMPANY_PREFIX):].strip("/")
            if suffix and "/" not in suffix:
                urls.append(url)
    return sorted(set(urls))


def _optional_url(value):
    value = _clean(value)
    if value and value.startswith(("http://", "https://")):
        return value
    return None


def _optional_int(value):
    if isinstance(value, int) and value >= 0:
        return value
    return None


def _startup_from_company(company, source_url):
    name = _clean(company.get("name"))
    if not name:
        raise ValueError("YC profile has no company name")
    return StartupRecord(
        source=Source(name="Y Combinator Startup Directory", url=source_url),
        content=StartupContent(
            entityName=name,
            employeeCount=_optional_int(company.get("team_size")),
            description=_clean(company.get("long_description") or company.get("one_liner")),
            website=_optional_url(company.get("website")),
            location=_clean(company.get("location")),
            foundedYear=_optional_int(company.get("year_founded")),
        ),
        collectedAt=datetime.now(timezone.utc),
    )


def _product_from_company(company, source_url):
    name = _clean(company.get("name"))
    description = _clean(company.get("long_description") or company.get("one_liner"))
    if not name or not description:
        raise ValueError("YC profile has no source-backed product description")
    return ProductRecord(
        source=Source(name="Y Combinator Startup Directory", url=source_url),
        content=ProductContent(
            startupName=name,
            productDescription=description,
            pricingModel=None,
        ),
        collectedAt=datetime.now(timezone.utc),
    )


async def _fetch_profiles(client, urls, parser, stats):
    records = []
    for start in range(0, len(urls), STARTUP_PROFILE_BATCH_SIZE):
        batch_urls = urls[start:start + STARTUP_PROFILE_BATCH_SIZE]
        tasks = [asyncio.create_task(client.get_text(url)) for url in batch_urls]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for source_url, result in zip(batch_urls, results):
            stats.fetched += 1
            if isinstance(result, Exception):
                stats.errors += 1
                logger.warning("Source fetch failed for %s: %s", source_url, type(result).__name__)
                continue
            try:
                records.append(parser(_profile_payload(result), source_url))
            except (ValueError, ValidationError, TypeError) as error:
                stats.invalid += 1
                logger.warning("Invalid source record at %s: %s", source_url, error)
        print(f"Fetched source profiles: {stats.fetched}")
    return records


async def collect_startups(client, total=1000):
    stats = CollectionStats()
    urls = _company_urls(await client.get_text(YC_SITEMAP_URL))
    records = await _fetch_profiles(client, urls, _startup_from_company, stats)
    unique = deduplicate_startups(records)
    stats.duplicates = len(records) - len(unique)
    stats.unique = len(unique)
    selected = unique[:total]
    stats.valid = len(selected)
    return selected, stats


async def fetch_many_startups(client, total=1000):
    records, _ = await collect_startups(client, total)
    return records


async def collect_products(client, total=1000):
    stats = CollectionStats()
    urls = _company_urls(await client.get_text(YC_SITEMAP_URL))
    records = await _fetch_profiles(client, urls, _product_from_company, stats)
    unique = {}
    for record in records:
        unique.setdefault(record.content.startupName.casefold(), record)
    unique_records = list(unique.values())
    stats.duplicates = len(records) - len(unique_records)
    stats.unique = len(unique_records)
    selected = unique_records[:total]
    stats.valid = len(selected)
    return selected, stats


async def fetch_many_products(client, total=1000):
    records, _ = await collect_products(client, total)
    return records
