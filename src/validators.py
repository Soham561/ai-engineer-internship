from datetime import datetime, timezone

from pydantic import ValidationError

from src.models import JobRecord, NewsRecord, ProductRecord, StartupRecord


PLACEHOLDER_VALUES = {"", "n/a", "na", "none", "null", "unknown", "tbd"}


def _valid_timestamp(value):
    return (
        isinstance(value, datetime)
        and value.tzinfo is not None
        and value <= datetime.now(timezone.utc)
    )


def _valid_source(record, record_type):
    return (
        record.recordType == record_type
        and record.schemaVersion == "1.0"
        and bool(record.source.name.strip())
        and str(record.source.url).startswith(("http://", "https://"))
        and _valid_timestamp(record.collectedAt)
    )


def validate_startups(startups):
    valid = []
    rejected = 0
    for startup in startups:
        try:
            record = StartupRecord.model_validate(startup)
            name = record.content.entityName.strip()
            is_valid = (
                _valid_source(record, "STARTUP")
                and name.lower() not in PLACEHOLDER_VALUES
            )
        except (ValidationError, AttributeError):
            is_valid = False
        if is_valid:
            valid.append(record)
        else:
            rejected += 1
    return valid, rejected


def validate_products(products):
    valid = []
    rejected = 0
    for product in products:
        try:
            record = ProductRecord.model_validate(product)
            name = record.content.startupName.strip()
            description = record.content.productDescription
            is_valid = (
                _valid_source(record, "PRODUCT")
                and name.lower() not in PLACEHOLDER_VALUES
                and bool(description and description.strip())
            )
        except (ValidationError, AttributeError):
            is_valid = False
        if is_valid:
            valid.append(record)
        else:
            rejected += 1
    return valid, rejected


def validate_news(news, now=None):
    now = now or datetime.now(timezone.utc)
    valid = []
    rejected = 0

    for item in news:
        try:
            record = NewsRecord.model_validate(item)
            published_at = record.content.publishedAt
            age_seconds = (now - published_at).total_seconds()
            is_valid = (
                _valid_source(record, "NEWS")
                and record.content.headline.strip().lower() not in PLACEHOLDER_VALUES
                and published_at.tzinfo is not None
                and 0 <= age_seconds <= 86400
            )
        except (ValidationError, AttributeError, TypeError):
            is_valid = False

        if is_valid:
            valid.append(record)
        else:
            rejected += 1

    return valid, rejected


def validate_jobs(jobs, now=None):
    now = now or datetime.now(timezone.utc)
    valid = []
    rejected = 0
    for item in jobs:
        try:
            record = JobRecord.model_validate(item)
            posted_at = record.content.postedAt
            age_seconds = (now - posted_at).total_seconds()
            is_valid = (
                _valid_source(record, "JOB")
                and record.content.jobTitle.strip().lower() not in PLACEHOLDER_VALUES
                and record.content.company.strip().lower() not in PLACEHOLDER_VALUES
                and record.content.location.strip().lower() not in PLACEHOLDER_VALUES
                and posted_at.tzinfo is not None
                and 0 <= age_seconds <= 86400
            )
        except (ValidationError, AttributeError, TypeError):
            is_valid = False
        if is_valid:
            valid.append(record)
        else:
            rejected += 1
    return valid, rejected
