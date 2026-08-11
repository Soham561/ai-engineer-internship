import asyncio
import argparse
import json
import logging
import unittest
import time
from pathlib import Path

from pydantic import HttpUrl

from src.http_client import AsyncHTTPClient
from src.papers import fetch_many_papers, deduplicate_papers
from src.github import GitHubEnricher
from src.news import collect_news
from src.jobs import collect_jobs
from src.llm import LLMOrchestrator, diagnose_providers
from src.entity_resolution import (
    EntityResolver,
    controlled_mentions,
    mentions_from_record,
    write_mapping_log,
)
from src.config import (
    PAPER_BATCH_SIZE,
    PRODUCT_TOTAL,
    STARTUP_TOTAL,
    TOTAL_PAPERS,
    JOBS_TOTAL,
    PAPER_CONCURRENCY,
    PAPER_MAX_RETRIES,
)
from src.startups import collect_products, collect_startups
from src.validators import validate_jobs, validate_news, validate_products, validate_startups


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)


DATA_PATH = Path("data/research_papers.json")
PROGRESS_INTERVAL = 10
STARTUP_DATA_PATH = Path("data/startups.json")
PRODUCT_DATA_PATH = Path("data/products.json")
NEWS_DATA_PATH = Path("data/news.json")
JOBS_DATA_PATH = Path("data/jobs.json")
ENTITY_MAPPING_PATH = Path("data/entity_mapping_log.json")


def run_mocked_llm_tests():
    suite = unittest.defaultTestLoader.discover("tests", pattern="test_llm.py")
    return unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()


def run_antibot_tests():
    suite = unittest.defaultTestLoader.discover("tests", pattern="test_antibot.py")
    return unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()


def _print_entity_summary(label, mentions, entities, mappings, runtime):
    resolved = sum(item["method"] != "unresolved" for item in mappings)
    unresolved = sum(item["method"] == "unresolved" for item in mappings)
    new_entities = sum(item["method"] == "new_entity" for item in mappings)
    aliases = sum(max(0, len(entity.aliases) - 1) for entity in entities)
    print(f"{label} entity resolution complete")
    print("Entities input:", len(mentions))
    print("Canonical entities:", len(entities))
    print("Aliases:", aliases)
    print("Resolved:", resolved)
    print("Unresolved:", unresolved)
    print("New entities:", new_entities)
    print("Runtime seconds:", round(runtime, 6))


def run_entity_test():
    mentions = controlled_mentions()
    started = time.perf_counter()
    entities, mappings, unresolved = EntityResolver().resolve(mentions)
    runtime = time.perf_counter() - started
    write_mapping_log(
        ENTITY_MAPPING_PATH,
        mappings,
        entities,
        {"mode": "controlled", "unresolved": unresolved},
    )
    _print_entity_summary("Controlled", mentions, entities, mappings, runtime)
    print("Saved:", ENTITY_MAPPING_PATH)
    return entities, mappings


def run_entity_resolve():
    data_paths = [
        Path("data/startups.json"),
        Path("data/products.json"),
        Path("data/research_papers.json"),
        Path("data/news.json"),
        Path("data/jobs.json"),
    ]
    mentions = []
    for path in data_paths:
        if not path.exists():
            continue
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(records, list):
            for index, record in enumerate(records):
                mentions.extend(mentions_from_record(record, f"{path.name}:{index}"))
    started = time.perf_counter()
    entities, mappings, unresolved = EntityResolver().resolve(mentions)
    runtime = time.perf_counter() - started
    write_mapping_log(
        ENTITY_MAPPING_PATH,
        mappings,
        entities,
        {"mode": "existing_data", "input_files": [str(path) for path in data_paths], "unresolved": unresolved},
    )
    _print_entity_summary("Existing-data", mentions, entities, mappings, runtime)
    print("Saved:", ENTITY_MAPPING_PATH)
    return entities, mappings


async def enrich_paper(
    enricher,
    paper,
    previous_enrichment=None
):
    result = await enricher.find(
        paper.content.title,
        paper.content.authors
    )

    if result.status == "found":
        if result.github_url:
            paper.content.github_url = HttpUrl(
                result.github_url
            )

        if result.github_stars is not None:
            paper.content.github_stars = result.github_stars

    elif previous_enrichment:
        github_url = previous_enrichment.get("github_url")
        github_stars = previous_enrichment.get("github_stars")

        if github_url:
            paper.content.github_url = HttpUrl(
                github_url
            )

        if github_stars is not None:
            paper.content.github_stars = github_stars

    return paper, result.status


def load_previous_enrichment():
    if not DATA_PATH.exists():
        return {}

    try:
        records = json.loads(
            DATA_PATH.read_text(
                encoding="utf-8"
            )
        )

        enrichment = {}

        for record in records:
            content = record.get("content", {})
            paper_url = content.get("paper_url")
            github_url = content.get("github_url")
            github_stars = content.get("github_stars")

            if (
                paper_url
                and github_url
                and github_stars is not None
                and isinstance(github_url, str)
                and isinstance(github_stars, int)
            ):
                enrichment[paper_url] = {
                    "github_url": github_url,
                    "github_stars": github_stars
                }

        return enrichment

    except (
        OSError,
        ValueError,
        KeyError,
        TypeError
    ) as error:

        logging.getLogger(__name__).warning(
            "Could not load previous enrichment: %s",
            error
        )

        return {}


def save_papers(papers):
    records = []

    for paper in papers:
        records.append(
            json.loads(
                paper.model_dump_json()
            )
        )

    DATA_PATH.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temporary_path = DATA_PATH.with_suffix(
        ".tmp"
    )

    temporary_path.write_text(
        json.dumps(
            records,
            indent=2,
            ensure_ascii=False
        ),
        encoding="utf-8"
    )

    temporary_path.replace(
        DATA_PATH
    )

    print()
    print("Saved:", DATA_PATH)
    print("Records saved:", len(records))

    return len(records)


def save_startups(startups):
    records = [json.loads(startup.model_dump_json()) for startup in startups]
    STARTUP_DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = STARTUP_DATA_PATH.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(records, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    temporary_path.replace(STARTUP_DATA_PATH)
    print("Saved:", STARTUP_DATA_PATH)
    print("Startups saved:", len(records))
    return len(records)


def save_records(records, path, label):
    payload = [json.loads(record.model_dump_json()) for record in records]
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    temporary_path.replace(path)
    print("Saved:", path)
    print(f"{label} saved:", len(payload))
    return len(payload)


async def run_startups(client):
    startups, stats = await collect_startups(client, total=STARTUP_TOTAL)
    validated, rejected = validate_startups(startups)
    print(
        "Startup statistics:",
        f"fetched={stats.fetched} unique={stats.unique} "
        f"valid={len(validated)} invalid={stats.invalid + rejected} "
        f"duplicates={stats.duplicates} errors={stats.errors}",
    )
    save_records(validated, STARTUP_DATA_PATH, "Startups")
    return validated


async def run_products(client):
    products, stats = await collect_products(client, total=PRODUCT_TOTAL)
    validated, rejected = validate_products(products)
    print(
        "Product statistics:",
        f"fetched={stats.fetched} unique={stats.unique} "
        f"valid={len(validated)} invalid={stats.invalid + rejected} "
        f"duplicates={stats.duplicates} errors={stats.errors}",
    )
    save_records(validated, PRODUCT_DATA_PATH, "Products")
    return validated


async def run_news(client):
    news, source_stats = await collect_news(client)
    validated, rejected = validate_news(news)
    for source_name, stats in source_stats.items():
        print(f"Source: {source_name}")
        print(f"Fetched: {stats.fetched}")
        print(f"Fresh: {stats.fresh}")
        print(f"Stale rejected: {stats.stale_rejected}")
        print(f"Invalid: {stats.invalid}")
        print(f"Duplicates: {stats.duplicates}")
    save_records(validated, NEWS_DATA_PATH, "News")
    print("News collection complete")
    print("Total news records:", len(validated))
    print("Sources represented:", len({item.source.name for item in validated}))
    return validated


async def run_jobs(client):
    jobs, source_stats = await collect_jobs(client, total=JOBS_TOTAL)
    validated, rejected = validate_jobs(jobs)
    total_fresh = 0
    total_stale = 0
    total_invalid = rejected
    total_duplicates = 0
    total_errors = 0
    for source_name, stats in source_stats.items():
        total_fresh += stats.fresh
        total_stale += stats.stale_rejected
        total_invalid += stats.invalid
        total_duplicates += stats.duplicates
        total_errors += stats.errors
        print(f"Source: {source_name}")
        print(f"Fetched: {stats.fetched}")
        print(f"Fresh: {stats.fresh}")
        print(f"Stale rejected: {stats.stale_rejected}")
        print(f"Invalid: {stats.invalid}")
        print(f"Duplicates: {stats.duplicates}")
        print(f"Errors: {stats.errors}")
    save_records(validated, JOBS_DATA_PATH, "Jobs")
    print("Jobs collection complete")
    print("Total jobs saved:", len(validated))
    print("Sources represented:", len({item.source.name for item in validated}))
    print("Fresh jobs:", total_fresh)
    print("Stale rejected:", total_stale)
    print("Invalid:", total_invalid)
    print("Duplicates:", total_duplicates)
    print("Errors:", total_errors)
    return validated


async def run_papers(client):
    previous_enrichment = load_previous_enrichment()
    papers = await fetch_many_papers(
        client,
        total=TOTAL_PAPERS,
        batch_size=PAPER_BATCH_SIZE,
    )

    print("Fetched:", len(papers))
    papers = deduplicate_papers(papers)
    print("Unique:", len(papers))
    if not papers:
        print("No papers were fetched.")
        return 0

    enricher = GitHubEnricher(client)
    tasks = [
        enrich_paper(
            enricher,
            paper,
            previous_enrichment.get(str(paper.content.paper_url)),
        )
        for paper in papers
    ]
    enriched_papers = []
    counts = {
        "found": 0,
        "no_repository": 0,
        "rate_limited": 0,
        "error": 0,
        "stars": 0,
    }

    for index, task in enumerate(asyncio.as_completed(tasks), start=1):
        paper, status = await task
        enriched_papers.append(paper)
        if status in counts:
            counts[status] += 1
        if paper.content.github_stars is not None:
            counts["stars"] += 1
        if index % PROGRESS_INTERVAL == 0 or index == len(papers):
            print(f"GitHub enrichment: {index} / {len(papers)}")

    paper_order = {
        str(paper.content.paper_url): index
        for index, paper in enumerate(papers)
    }
    enriched_papers.sort(
        key=lambda paper: paper_order[str(paper.content.paper_url)]
    )
    saved_count = save_papers(enriched_papers)
    print("GitHub enrichment complete")
    print("Papers processed:", len(enriched_papers))
    print("Repositories found:", counts["found"])
    print("Stars retrieved:", counts["stars"])
    print("No repository found:", counts["no_repository"])
    print("Rate limited:", counts["rate_limited"])
    print("Other errors:", counts["error"])
    print("Records saved:", saved_count)
    return saved_count


async def run_llm_provider_test(client):
    print("LLM PROVIDER DIAGNOSTIC")
    print("=======================")
    for result in await diagnose_providers(client):
        print(f"\n{result['name'].title()}:")
        print("Configured:", "YES" if result["configured"] else "NO")
        print("Authentication:", result["authentication"])
        print("API request:", result["api_request"])
        print("Model:", result["model"])
        print("Status:", result["status"])
        if result["reason"]:
            print("Reason:", result["reason"])


async def run_llm_real_test(client):
    path = Path("data/news.json")
    if not path.exists():
        print("REAL EXTRACTION: BLOCKED BY MISSING data/news.json")
        return False
    records = json.loads(path.read_text(encoding="utf-8"))
    if not records:
        print("REAL EXTRACTION: BLOCKED BY EMPTY data/news.json")
        return False
    record = records[0]
    source_url = record["content"]["articleUrl"]
    result = await LLMOrchestrator(client=client).extract(
        json.dumps(record, ensure_ascii=False),
        "NEWS",
        source_url,
    )
    print("Provider used:", result.provider or "NONE")
    print("Extraction:", "PASS" if result.success else "FAIL")
    print("Structured validation:", "PASS" if result.success and result.content else "FAIL")
    print("Source URL preserved:", "PASS" if str(result.sourceUrl) == source_url else "FAIL")
    if not result.success:
        print("REAL EXTRACTION: BLOCKED BY PROVIDER CONFIGURATION")
    return result.success


def run_papers_config_test():
    print("TOTAL_PAPERS:", TOTAL_PAPERS)
    print("PAPER_BATCH_SIZE:", PAPER_BATCH_SIZE)
    print("PAPER_CONCURRENCY:", PAPER_CONCURRENCY)
    print("PAPER_MAX_RETRIES:", PAPER_MAX_RETRIES)


def run_validate_papers():
    if not DATA_PATH.exists():
        print(f"File {DATA_PATH} exists: False")
        print(f"Satisfies MINIMUM_REQUIRED_PAPERS = 1000: False")
        return

    try:
        data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        print("File is malformed JSON:", e)
        return

    total = len(data)
    urls = set()
    missing_titles = 0
    missing_authors = 0
    missing_dates = 0
    invalid_record_types = 0
    github_repos = 0
    github_stars_count = 0
    malformed = 0

    for item in data:
        if not isinstance(item, dict):
            malformed += 1
            continue
        
        record_type = item.get("recordType")
        if record_type != "RESEARCH_PAPER":
            invalid_record_types += 1
            
        content = item.get("content", {})
        url = content.get("paper_url")
        if url:
            urls.add(str(url))
        
        if not content.get("title"):
            missing_titles += 1
        if not content.get("authors"):
            missing_authors += 1
        if not content.get("published_date"):
            missing_dates += 1
            
        github_url = content.get("github_url")
        if github_url:
            github_repos += 1
        if content.get("github_stars") is not None:
            github_stars_count += 1

    print(f"File {DATA_PATH} exists: True")
    print(f"Total records: {total}")
    print(f"Unique paper URLs: {len(urls)}")
    print(f"Duplicate paper URLs: {total - len(urls)}")
    print(f"Missing titles: {missing_titles}")
    print(f"Missing authors: {missing_authors}")
    print(f"Missing published dates: {missing_dates}")
    print(f"Invalid record types: {invalid_record_types}")
    print(f"GitHub repository count: {github_repos}")
    print(f"GitHub stars count: {github_stars_count}")
    print(f"Malformed records: {malformed}")
    
    satisfied = total >= 1000 and total == len(urls)
    print(f"Satisfies MINIMUM_REQUIRED_PAPERS = 1000: {satisfied}")


def run_entity_validate():
    if not ENTITY_MAPPING_PATH.exists():
        print("ENTITY MAPPING LOG: FAIL (missing)")
        return
    try:
        data = json.loads(ENTITY_MAPPING_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"ENTITY MAPPING LOG: FAIL (malformed JSON: {e})")
        return
        
    mappings = data.get("mappings", [])
    if not isinstance(mappings, list):
        print("ENTITY MAPPING LOG: FAIL (mappings is not a list)")
        return

    total = len(mappings)
    unique_keys = set()
    invalid_urls = 0
    invalid_conf = 0
    missing_canon = 0
    malformed = 0
    by_type = {}
    by_source = {}
    
    from urllib.parse import urlparse
    for m in mappings:
        if not isinstance(m, dict):
            malformed += 1
            continue
        
        orig = m.get("original_name")
        canon = m.get("canonical_name")
        etype = m.get("entity_type")
        conf = m.get("confidence")
        url = m.get("source_url")
        
        if orig and canon and etype and url:
            unique_keys.add((orig, canon, etype, url))
            
        if not canon:
            missing_canon += 1
            
        if not isinstance(conf, (int, float)) or not (0.0 <= conf <= 1.0):
            invalid_conf += 1
            
        try:
            p = urlparse(url)
            if p.scheme not in ["http", "https"] or not p.netloc:
                invalid_urls += 1
            else:
                by_source[p.hostname] = by_source.get(p.hostname, 0) + 1
        except Exception:
            invalid_urls += 1
            
        by_type[etype] = by_type.get(etype, 0) + 1

    print(f"Total mappings: {total}")
    print(f"Unique mappings: {len(unique_keys)}")
    print(f"Duplicate mappings: {total - len(unique_keys)}")
    print(f"Invalid source URLs: {invalid_urls}")
    print(f"Invalid confidence values: {invalid_conf}")
    print(f"Missing canonical names: {missing_canon}")
    print(f"Malformed mappings: {malformed}")
    
    print("Mapping counts by entity type:")
    for k, v in by_type.items():
        print(f"  {k}: {v}")
        
    print("Mapping counts by source dataset:")
    for k, v in by_source.items():
        print(f"  {k}: {v}")
        
    if malformed == 0 and invalid_urls == 0 and invalid_conf == 0 and missing_canon == 0 and (total == len(unique_keys)):
        print("ENTITY MAPPING LOG: PASS")
    else:
        print("ENTITY MAPPING LOG: FAIL")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--startups", action="store_true")
    parser.add_argument("--products", action="store_true")
    parser.add_argument("--papers", action="store_true")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--news", action="store_true")
    parser.add_argument("--jobs", action="store_true")
    parser.add_argument("--llm-test", action="store_true")
    parser.add_argument("--llm-provider-test", action="store_true")
    parser.add_argument("--llm-real-test", action="store_true")
    parser.add_argument("--entity-test", action="store_true")
    parser.add_argument("--entity-resolve", action="store_true")
    parser.add_argument("--antibot-test", action="store_true")
    parser.add_argument("--validate-papers", action="store_true")
    parser.add_argument("--papers-config-test", action="store_true")
    parser.add_argument("--entity-validate", action="store_true")
    args = parser.parse_args()

    if args.llm_test:
        successful = await asyncio.to_thread(run_mocked_llm_tests)
        raise SystemExit(0 if successful else 1)

    if args.antibot_test:
        successful = await asyncio.to_thread(run_antibot_tests)
        raise SystemExit(0 if successful else 1)

    if args.entity_test:
        run_entity_test()
        return

    if args.entity_resolve:
        run_entity_resolve()
        return

    if args.entity_validate:
        run_entity_validate()
        return

    if args.validate_papers:
        run_validate_papers()
        return

    if args.papers_config_test:
        run_papers_config_test()
        return

    if args.llm_provider_test or args.llm_real_test:
        client = AsyncHTTPClient()
        await client.start()
        try:
            if args.llm_provider_test:
                await run_llm_provider_test(client)
            if args.llm_real_test:
                await run_llm_real_test(client)
        finally:
            await client.close()
        return

    run_all = args.all or not (
        args.papers or args.startups or args.products or args.news or args.jobs
    )
    client = AsyncHTTPClient()
    await client.start()

    try:
        if run_all or args.startups:
            print("\n==============================")
            print("Running Startups")
            print("==============================")
            await run_startups(client)

        if run_all or args.products:
            print("\n==============================")
            print("Running Products")
            print("==============================")
            await run_products(client)

        if run_all or args.papers:
            print("\n==============================")
            print("Running Research Papers")
            print("==============================")
            await run_papers(client)

        if args.news:
            print("\n==============================")
            print("Running News")
            print("==============================")
            await run_news(client)

        if args.jobs:
            print("\n==============================")
            print("Running Jobs")
            print("==============================")
            await run_jobs(client)

        print("Done")
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())