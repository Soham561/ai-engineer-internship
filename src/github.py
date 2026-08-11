import asyncio
import base64
import logging
import random
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from urllib.parse import quote_plus

import aiohttp

from src.config import GITHUB_CONCURRENCY, GITHUB_RATE_LIMIT_WAIT, MAX_RETRIES


logger = logging.getLogger(__name__)


class GitHubRateLimitError(Exception):
    def __init__(self, message, wait_seconds):
        super().__init__(message)
        self.wait_seconds = wait_seconds


@dataclass
class GitHubResult:
    status: str
    github_url: str | None = None
    github_stars: int | None = None
    error: str | None = None


def normalize_text(text):
    if not text:
        return ""

    text = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return " ".join(text.split())


def similarity(text1, text2):
    left = normalize_text(text1)
    right = normalize_text(text2)

    if not left or not right:
        return 0

    return SequenceMatcher(None, left, right).ratio()


def get_project_name(title):
    if ":" in title:
        return title.split(":", 1)[0].strip()

    return title.strip()


def author_matches(authors, owner):
    owner = normalize_text(owner).replace(" ", "")

    for author in authors:
        author_name = normalize_text(author).replace(" ", "")
        if author_name and (author_name in owner or owner in author_name):
            return True

    return False


def readme_matches(readme, title):
    words = normalize_text(title).split()
    text = normalize_text(readme)
    return sum(len(word) >= 5 and word in text for word in words) >= 2


def score_repository(title, authors, repository):
    repo_name = repository.get("name", "")
    owner = repository.get("owner", {}).get("login", "")
    description = repository.get("description") or ""
    project_name = get_project_name(title)
    project = normalize_text(project_name)
    repo = normalize_text(repo_name)
    name_score = similarity(project_name, repo_name)
    title_score = similarity(title, repo_name)
    description_score = similarity(title, description)

    score = 0
    if project and project == repo:
        score += 6
    elif name_score >= 0.9:
        score += 4
    elif name_score >= 0.7:
        score += 2
    elif title_score >= 0.5:
        score += 1

    if description_score >= 0.45:
        score += 2
    if author_matches(authors, owner):
        score += 2
    return score


def repository_is_match(title, score, repository, readme_verified=False):
    project = normalize_text(get_project_name(title))
    repo = normalize_text(repository.get("name", ""))
    if project and project == repo:
        return True
    if readme_verified:
        return score >= 3
    return score >= 4 and (
        similarity(title, repository.get("name", "")) >= 0.8
        or similarity(title, repository.get("description") or "") >= 0.45
    )


class GitHubAPI:
    def __init__(self, client):
        self.client = client
        self.semaphore = asyncio.Semaphore(GITHUB_CONCURRENCY)
        self.state_lock = asyncio.Lock()
        self.cache_lock = asyncio.Lock()
        self.search_cache = {}
        self.repository_cache = {}
        self.readme_cache = {}
        self.rate_limited_until = 0.0
        self.rate_limit_lock = asyncio.Lock()
        self.rate_limit_log_until = 0.0

    @staticmethod
    def _wait_from_headers(headers):
        retry_after = headers.get("Retry-After")
        if retry_after:
            try:
                return max(1, int(float(retry_after)))
            except ValueError:
                pass

        reset = headers.get("X-RateLimit-Reset")
        if reset:
            try:
                return max(1, int(reset) - int(datetime.now(timezone.utc).timestamp()))
            except ValueError:
                pass

        return GITHUB_RATE_LIMIT_WAIT

    async def _wait_until_available(self):
        jitter_applied = False

        while True:
            remaining = self.rate_limited_until - asyncio.get_running_loop().time()
            if remaining <= 0:
                return

            async with self.rate_limit_lock:
                remaining = self.rate_limited_until - asyncio.get_running_loop().time()
                if remaining <= 0:
                    return
                if asyncio.get_running_loop().time() >= self.rate_limit_log_until:
                    logger.warning(
                        "GitHub rate-limit pause active; waiting %.1f seconds",
                        remaining,
                    )
                    self.rate_limit_log_until = self.rate_limited_until

            if not jitter_applied:
                remaining += random.uniform(0.1, 1.0)
                jitter_applied = True

            await asyncio.sleep(min(remaining, 5))

    async def _pause_for_rate_limit(self, response):
        wait_seconds = self._wait_from_headers(response.headers)
        pause_until = (
            asyncio.get_running_loop().time()
            + wait_seconds
            + random.uniform(0, 1)
        )

        async with self.state_lock:
            self.rate_limited_until = max(
                self.rate_limited_until,
                pause_until,
            )
            remaining = response.headers.get("X-RateLimit-Remaining")
            reset = response.headers.get("X-RateLimit-Reset")
            retry_after = response.headers.get("Retry-After")
            logger.error(
                "GitHub rate limit detected: status=%s remaining=%s "
                "reset=%s retry_after=%s wait=%.1fs",
                response.status,
                remaining,
                reset,
                retry_after,
                wait_seconds,
            )

        return wait_seconds

    async def _record_successful_rate_limit(self, response):
        if response.headers.get("X-RateLimit-Remaining") != "0":
            return

        reset = response.headers.get("X-RateLimit-Reset")
        if not reset:
            return

        try:
            wait_seconds = max(
                1,
                int(reset) - int(datetime.now(timezone.utc).timestamp()),
            )
        except ValueError:
            return

        async with self.state_lock:
            self.rate_limited_until = max(
                self.rate_limited_until,
                asyncio.get_running_loop().time() + wait_seconds,
            )
            logger.warning(
                "GitHub quota exhausted after successful response; "
                "waiting until reset in %s seconds",
                wait_seconds,
            )

    @staticmethod
    def _is_rate_limit_response(response):
        if response.status == 429:
            return True
        if response.status != 403:
            return False

        remaining = response.headers.get("X-RateLimit-Remaining")
        retry_after = response.headers.get("Retry-After")
        return remaining == "0" or retry_after is not None

    async def _request_json(self, url):
        transient_attempt = 0

        while True:
            await self._wait_until_available()

            try:
                async with self.semaphore:
                    await self._wait_until_available()

                    async with self.client.session.get(url) as response:
                        remaining = response.headers.get("X-RateLimit-Remaining")
                        if remaining is not None:
                            logger.info(
                                "GitHub rate-limit remaining: %s",
                                remaining,
                            )

                        if self._is_rate_limit_response(response):
                            await self._pause_for_rate_limit(response)
                            continue

                        if response.status == 401:
                            raise PermissionError(
                                "GitHub authentication failed (401)"
                            )

                        if response.status == 403:
                            raise PermissionError(
                                "GitHub request forbidden (403)"
                            )

                        response.raise_for_status()

                        try:
                            data = await response.json()
                        except (aiohttp.ContentTypeError, ValueError) as error:
                            raise ValueError(
                                "GitHub returned malformed JSON"
                            ) from error

                        if not isinstance(data, dict):
                            raise ValueError(
                                "GitHub returned a non-object JSON response"
                            )

                        await self._record_successful_rate_limit(response)
                        return data

            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                if transient_attempt >= MAX_RETRIES - 1:
                    raise

                transient_attempt += 1
                wait_seconds = (
                    2 ** (transient_attempt - 1)
                    + random.uniform(0, 1)
                )
                logger.warning(
                    "Retrying transient GitHub failure (%s/%s) in %.1fs: %s",
                    transient_attempt,
                    MAX_RETRIES - 1,
                    wait_seconds,
                    type(error).__name__,
                )
                await asyncio.sleep(wait_seconds)

    async def search(self, title):
        query = quote_plus(f'"{title}"')
        async with self.cache_lock:
            if query in self.search_cache:
                return self.search_cache[query]

        url = (
            "https://api.github.com/search/repositories"
            f"?q={query}&sort=stars&order=desc&per_page=10"
        )
        for attempt in range(MAX_RETRIES):
            try:
                data = await self._request_json(url)
                items = data.get("items")
                if not isinstance(items, list):
                    raise ValueError("GitHub search response has no valid items list")
                async with self.cache_lock:
                    self.search_cache[query] = items
                return items
            except GitHubRateLimitError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                if attempt == MAX_RETRIES - 1:
                    raise
                await asyncio.sleep(2**attempt + random.uniform(0, 1))
                logger.warning("Retrying GitHub search after %s", type(error).__name__)
        return []

    async def repository_info(self, repo_url):
        parts = repo_url.rstrip("/").split("github.com/")[-1].split("/")
        if len(parts) < 2:
            raise ValueError("Malformed GitHub repository URL")
        key = "/".join(parts[:2]).replace(".git", "")
        async with self.cache_lock:
            if key in self.repository_cache:
                return self.repository_cache[key]
        data = await self._request_json(f"https://api.github.com/repos/{key}")
        info = {"github_url": data.get("html_url"), "github_stars": data.get("stargazers_count")}
        if not isinstance(info["github_url"], str) or not isinstance(info["github_stars"], int):
            raise ValueError("GitHub repository response is malformed")
        async with self.cache_lock:
            self.repository_cache[key] = info
        return info

    async def readme(self, repo_url):
        parts = repo_url.rstrip("/").split("github.com/")[-1].split("/")
        if len(parts) < 2:
            return None
        key = "/".join(parts[:2]).replace(".git", "")
        async with self.cache_lock:
            if key in self.readme_cache:
                return self.readme_cache[key]
        data = await self._request_json(f"https://api.github.com/repos/{key}/readme")
        encoded = data.get("content")
        if not encoded:
            return None
        try:
            text = base64.b64decode(encoded).decode("utf-8", errors="replace")
        except (ValueError, UnicodeError) as error:
            raise ValueError("GitHub README content is malformed") from error
        async with self.cache_lock:
            self.readme_cache[key] = text
        return text


class GitHubEnricher:
    def __init__(self, client):
        self.api = GitHubAPI(client)
        self.cache = {}
        self.cache_lock = asyncio.Lock()

    async def find(self, title, authors):
        cache_key = (normalize_text(title), tuple(authors))
        async with self.cache_lock:
            if cache_key in self.cache:
                return self.cache[cache_key]

        try:
            candidates = await self.api.search(title)
            if not candidates:
                result = GitHubResult(status="no_repository")
            else:
                ranked = sorted(
                    ((score_repository(title, authors, item), item) for item in candidates),
                    key=lambda item: item[0],
                    reverse=True,
                )
                score, repository = ranked[0]
                repo_url = repository.get("html_url")
                readme_verified = False
                if isinstance(repo_url, str) and score >= 3:
                    readme_verified = readme_matches(
                        await self.api.readme(repo_url), title
                    )
                if not repository_is_match(title, score, repository, readme_verified):
                    result = GitHubResult(status="no_repository")
                else:
                    info = await self.api.repository_info(repo_url)
                    result = GitHubResult(status="found", **info)
        except GitHubRateLimitError as error:
            logger.error("GitHub rate limited paper %r: %s", title, error)
            result = GitHubResult(status="rate_limited", error=str(error))
        except asyncio.TimeoutError:
            logger.error("GitHub request timed out for paper: %s", title)
            result = GitHubResult(status="error", error="timeout")
        except Exception as error:
            logger.error("GitHub enrichment failed for %r: %s: %s", title, type(error).__name__, error)
            result = GitHubResult(status="error", error=str(error))

        async with self.cache_lock:
            self.cache[cache_key] = result
        return result


async def find_repository(client, title, authors):
    return await GitHubEnricher(client).find(title, authors)
