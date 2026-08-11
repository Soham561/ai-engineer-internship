import re
from urllib.parse import urlsplit


def deduplicate_records(records, key_function):
	unique = {}
	for record in records:
		unique.setdefault(key_function(record), record)
	return list(unique.values())


def normalize_startup_name(name):
	normalized = re.sub(r"[^a-z0-9]+", " ", name.lower())
	normalized = re.sub(
		r"\b(incorporated|corporation|company|inc|ltd|llc)\b",
		" ",
		normalized,
	)
	return " ".join(normalized.split())


def canonical_domain(url):
	if not url:
		return ""
	hostname = (urlsplit(str(url).lower()).hostname or "")
	return hostname.removeprefix("www.")


def deduplicate_startups(startups):
	unique = {}
	for startup in startups:
		domain = canonical_domain(startup.content.website)
		name = normalize_startup_name(startup.content.entityName)
		source = str(startup.source.url).rstrip("/")
		key = ("domain", domain) if domain else ("name_source", name, source)
		if key not in unique:
			unique[key] = startup
	return list(unique.values())


def canonical_job_url(url):
	parsed = urlsplit(str(url).lower().split("#", 1)[0])
	host = (parsed.hostname or "").removeprefix("www.")
	path = parsed.path.rstrip("/") or "/"
	return f"{parsed.scheme}://{host}{path}?{parsed.query}".rstrip("?")


def normalize_job_value(value):
	return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def deduplicate_jobs(jobs):
	unique = {}
	seen_urls = set()
	seen_fallbacks = set()
	for job in jobs:
		content = job.content
		url_key = canonical_job_url(content.jobUrl)
		fallback = (
			normalize_job_value(content.company),
			normalize_job_value(content.jobTitle),
			normalize_job_value(content.location),
		)
		if url_key in seen_urls or fallback in seen_fallbacks:
			continue
		seen_urls.add(url_key)
		seen_fallbacks.add(fallback)
		unique[url_key] = job
	return list(unique.values())
