import hashlib
import json
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from urllib.parse import urlsplit

from src.config import ENTITY_FUZZY_THRESHOLD, ENTITY_HIGH_CONFIDENCE_THRESHOLD


SUFFIXES = {
    "inc", "incorporated", "ltd", "llc", "corp", "corporation", "co"
}
DOMAIN_SUFFIXES = {"com", "net", "org", "io", "ai"}


def _tokens(name):
    return re.findall(r"[a-z0-9]+", name.casefold())


def normalize_entity_name(name):
    if not isinstance(name, str):
        return ""
    dotted_name = "." in name
    tokens = _tokens(name.strip())
    while tokens and tokens[-1] in SUFFIXES:
        tokens.pop()
    if dotted_name and len(tokens) > 1 and tokens[-1] in DOMAIN_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def compact_entity_name(name):
    return normalize_entity_name(name).replace(" ", "")


def canonical_domain(value):
    if not value:
        return ""
    parsed = urlsplit(str(value).casefold())
    return (parsed.hostname or "").removeprefix("www.")


def _similarity(left, right):
    return SequenceMatcher(None, left, right).ratio()


def _stable_id(entity_type, canonical_name, domain=""):
    key = f"{entity_type.casefold()}:{compact_entity_name(canonical_name)}:{domain.casefold()}"
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
    return f"{entity_type.casefold()}:{digest}"


@dataclass
class EntityMention:
    name: str
    entity_type: str
    source_url: str = ""
    website: str = ""
    description: str = ""
    source_record: str = ""


@dataclass
class CanonicalEntity:
    entity_id: str
    canonical_name: str
    entity_type: str
    aliases: list[str] = field(default_factory=list)
    source_records: list[str] = field(default_factory=list)
    confidence: float = 1.0
    resolution_method: str = "exact_normalized"


class EntityResolver:
    def __init__(
        self,
        fuzzy_threshold=ENTITY_FUZZY_THRESHOLD,
        high_confidence_threshold=ENTITY_HIGH_CONFIDENCE_THRESHOLD,
    ):
        self.fuzzy_threshold = fuzzy_threshold
        self.high_confidence_threshold = high_confidence_threshold

    def resolve(self, mentions):
        entities = []
        mappings = []
        seen_mappings = set()
        unresolved = 0
        exact_index = {}
        compact_index = {}
        blocks = {}

        for mention in mentions:
            if not isinstance(mention, EntityMention) or not mention.name.strip():
                continue
            normalized = normalize_entity_name(mention.name)
            compact = compact_entity_name(mention.name)
            if not normalized or not mention.entity_type:
                continue
            type_key = mention.entity_type.upper()
            domain = canonical_domain(mention.website)
            exact_key = (type_key, normalized, domain)
            compact_key = (type_key, compact, domain)
            target = exact_index.get(exact_key)
            method = "exact_normalized"
            confidence = 1.0
            reason = "same entity type and deterministic normalized name"
            candidates = []

            if target is None:
                target = compact_index.get(compact_key)
                if target is not None:
                    method = "deterministic_alias"
                    reason = "same entity type and spacing/punctuation-insensitive alias"

            if target is None:
                block_key = (type_key, normalized[:1] or compact[:1])
                candidates = blocks.get(block_key, [])
                scored = []
                for candidate in candidates:
                    if domain and candidate.get("domain") and domain != candidate["domain"]:
                        continue
                    score = _similarity(compact, candidate["compact"])
                    if score >= self.fuzzy_threshold:
                        scored.append((score, candidate))
                scored.sort(key=lambda item: (-item[0], item[1]["index"]))
                if scored and (
                    len(scored) == 1
                    or scored[0][0] - scored[1][0] >= 0.03
                ):
                    score, candidate = scored[0]
                    target = candidate["entity"]
                    method = "fuzzy_contextual" if domain else "fuzzy_high_confidence"
                    confidence = round(score, 4)
                    reason = "high similarity with compatible type and no conflicting domain"

            if target is None:
                target = CanonicalEntity(
                    entity_id=_stable_id(type_key, mention.name, domain),
                    canonical_name=mention.name.strip(),
                    entity_type=type_key,
                    confidence=confidence,
                    resolution_method="unresolved" if candidates else "new_or_unresolved",
                )
                entities.append(target)
                blocks.setdefault((type_key, normalized[:1] or compact[:1]), []).append(
                    {"entity": target, "compact": compact, "domain": domain, "index": len(entities)}
                )
                exact_index.setdefault(exact_key, target)
                compact_index.setdefault(compact_key, target)
            else:
                target.confidence = min(target.confidence, confidence)
                if method.startswith("fuzzy"):
                    target.resolution_method = method

            if mention.name not in target.aliases:
                target.aliases.append(mention.name)
            if mention.source_record and mention.source_record not in target.source_records:
                target.source_records.append(mention.source_record)
            if target.canonical_name == mention.name.strip() and target.resolution_method == "new_or_unresolved":
                method = "new_entity"
                reason = "no deterministic or high-confidence candidate"
            elif target.canonical_name == mention.name.strip() and target.resolution_method == "unresolved":
                method = "unresolved"
                reason = "blocked candidate was not sufficiently similar or contextually verified"
            mapping_key = (mention.name, target.canonical_name, type_key, mention.source_url)
            if mapping_key not in seen_mappings:
                seen_mappings.add(mapping_key)
                mappings.append({
                    "original_name": mention.name,
                    "canonical_name": target.canonical_name,
                    "entity_type": type_key,
                    "confidence": round(confidence, 4),
                    "method": method,
                    "reason": reason,
                    "source_url": mention.source_url,
                })

        for entity in entities:
            entity.aliases.sort(key=lambda value: (normalize_entity_name(value), value.casefold()))
            entity.source_records.sort()
        mappings.sort(key=lambda item: (item["entity_type"], normalize_entity_name(item["original_name"]), item["source_url"]))
        entities.sort(key=lambda item: item.entity_id)
        return entities, mappings, unresolved


def mentions_from_record(record, source_record=""):
    if not isinstance(record, dict):
        return []
    record_type = str(record.get("recordType", "")).upper()
    source = record.get("source") or {}
    content = record.get("content") or {}
    source_url = str(source.get("url", ""))
    mentions = []
    if record_type == "STARTUP":
        values = [(content.get("entityName"), "COMPANY", content.get("website"), content.get("description"))]
    elif record_type == "PRODUCT":
        values = [(content.get("startupName"), "COMPANY", None, content.get("productDescription"))]
    elif record_type == "JOB":
        values = [(content.get("company"), "COMPANY", None, content.get("jobTitle"))]
    elif record_type == "RESEARCH_PAPER":
        values = [(author, "PERSON", None, content.get("title")) for author in content.get("authors", [])]
        github_url = content.get("github_url")
        if github_url:
            parsed = urlsplit(str(github_url).casefold())
            if parsed.hostname and "github.com" in parsed.hostname:
                parts = [p for p in parsed.path.split("/") if p]
                if parts:
                    values.append((parts[0], "COMPANY", str(github_url), content.get("title")))
    elif record_type == "NEWS":
        values = []
    else:
        values = []
    for name, entity_type, website, description in values:
        if isinstance(name, str) and name.strip():
            mentions.append(EntityMention(name, entity_type, source_url, str(website or ""), str(description or ""), source_record))
    return mentions


def controlled_mentions():
    values = [
        ("OpenAI", "COMPANY"), ("OpenAI, Inc.", "COMPANY"), ("Open AI", "COMPANY"), ("openai", "COMPANY"),
        ("Apple", "COMPANY"), ("Apple Inc.", "COMPANY"), ("Apple Records", "COMPANY"),
        ("Amazon", "COMPANY"), ("Amazon.com, Inc.", "COMPANY"), ("Amazon Web Services", "COMPANY"),
        ("Microsoft", "COMPANY"), ("Microsoft Corporation", "COMPANY"), ("Microsoft Corp.", "COMPANY"),
    ]
    return [EntityMention(name, entity_type, f"https://example.com/{index}") for index, (name, entity_type) in enumerate(values)]


def entities_to_dict(entities):
    return [
        {
            "entity_id": entity.entity_id,
            "canonical_name": entity.canonical_name,
            "entity_type": entity.entity_type,
            "aliases": entity.aliases,
            "source_records": entity.source_records,
            "confidence": entity.confidence,
            "resolution_method": entity.resolution_method,
        }
        for entity in entities
    ]


def write_mapping_log(path, mappings, entities, metadata=None):
    payload = {
        "metadata": metadata or {},
        "canonical_entities": entities_to_dict(entities),
        "mappings": mappings,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(".tmp")
    temporary_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    temporary_path.replace(path)