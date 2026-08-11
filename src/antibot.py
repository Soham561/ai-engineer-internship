import asyncio
import logging
import random
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from enum import Enum
from urllib.parse import urlsplit

from src.config import (
    ANTIBOT_BASE_BACKOFF,
    ANTIBOT_JITTER,
    ANTIBOT_MAX_BACKOFF,
    ANTIBOT_MAX_RETRIES,
)


logger = logging.getLogger(__name__)


class AntiBotStatus(str, Enum):
    SUCCESS = "SUCCESS"
    RATE_LIMITED = "RATE_LIMITED"
    TEMPORARY_BLOCK = "TEMPORARY_BLOCK"
    ACCESS_DENIED = "ACCESS_DENIED"
    CHALLENGE = "CHALLENGE"
    CAPTCHA = "CAPTCHA"
    SERVER_ERROR = "SERVER_ERROR"
    TIMEOUT = "TIMEOUT"
    CONNECTION_ERROR = "CONNECTION_ERROR"


CHALLENGE_MARKERS = (
    "checking your browser",
    "just a moment...",
    "cf-chl-",
    "challenge-platform",
    "enable javascript and cookies",
    "security verification",
)
CAPTCHA_MARKERS = (
    "captcha",
    "hcaptcha",
    "recaptcha",
    "i'm not a robot",
)
ACCESS_MARKERS = (
    "access denied",
    "request blocked",
    "automated access",
    "bot detection",
    "forbidden",
    "robots.txt",
    "disallow: /",
)


@dataclass
class SourceHealth:
    source: str
    requests: int = 0
    successes: int = 0
    rate_limits: int = 0
    temporary_blocks: int = 0
    access_denied: int = 0
    challenges: int = 0
    captchas: int = 0
    server_errors: int = 0
    timeouts: int = 0
    connection_errors: int = 0
    last_success: str | None = None
    last_failure: str | None = None

    def as_dict(self):
        return asdict(self)


class AntiBotError(Exception):
    def __init__(self, status, source, message=None):
        self.status = status
        self.source = source
        super().__init__(message or f"{status.value} for {source}")


def source_key(url):
    parsed = urlsplit(str(url))
    return parsed.netloc.lower() or str(url)


def retry_after_seconds(headers, now=None):
    value = headers.get("Retry-After")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            current = now or datetime.now(timezone.utc)
            return max(0.0, (retry_at - current).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


def classify_response(status, headers=None, body=""):
    headers = headers or {}
    text = (body or "").casefold()[:20000]
    if any(marker in text for marker in CAPTCHA_MARKERS):
        return AntiBotStatus.CAPTCHA
    if any(marker in text for marker in CHALLENGE_MARKERS):
        return AntiBotStatus.CHALLENGE
    if any(marker in text for marker in ("robots.txt", "disallow: /", "automated access")):
        return AntiBotStatus.ACCESS_DENIED
    if status == 429:
        return AntiBotStatus.RATE_LIMITED
    if status == 403:
        if retry_after_seconds(headers) is not None:
            return AntiBotStatus.TEMPORARY_BLOCK
        if any(marker in text for marker in ACCESS_MARKERS) or not text:
            return AntiBotStatus.ACCESS_DENIED
        return AntiBotStatus.ACCESS_DENIED
    if status in (520, 521, 522):
        return AntiBotStatus.TEMPORARY_BLOCK
    if status in (500, 502, 503, 504):
        return AntiBotStatus.SERVER_ERROR
    if 200 <= status < 300:
        return AntiBotStatus.SUCCESS
    if status >= 400:
        return AntiBotStatus.ACCESS_DENIED
    return AntiBotStatus.SUCCESS


class AntiBotPolicy:
    def __init__(self):
        self._health = {}
        self._pause_until = {}
        self._lock = asyncio.Lock()

    async def wait_for_source(self, url):
        key = source_key(url)
        while True:
            async with self._lock:
                remaining = self._pause_until.get(key, 0.0) - asyncio.get_running_loop().time()
            if remaining <= 0:
                return
            await asyncio.sleep(min(remaining, ANTIBOT_MAX_BACKOFF))

    async def record(self, url, status, success=False):
        key = source_key(url)
        now = datetime.now(timezone.utc).isoformat()
        async with self._lock:
            health = self._health.setdefault(key, SourceHealth(key))
            health.requests += 1
            if success or status == AntiBotStatus.SUCCESS:
                health.successes += 1
                health.last_success = now
                return
            health.last_failure = now
            counter = {
                AntiBotStatus.RATE_LIMITED: "rate_limits",
                AntiBotStatus.TEMPORARY_BLOCK: "temporary_blocks",
                AntiBotStatus.ACCESS_DENIED: "access_denied",
                AntiBotStatus.CHALLENGE: "challenges",
                AntiBotStatus.CAPTCHA: "captchas",
                AntiBotStatus.SERVER_ERROR: "server_errors",
                AntiBotStatus.TIMEOUT: "timeouts",
                AntiBotStatus.CONNECTION_ERROR: "connection_errors",
            }.get(status)
            if counter:
                setattr(health, counter, getattr(health, counter) + 1)

    async def schedule_pause(self, url, delay):
        key = source_key(url)
        async with self._lock:
            loop = asyncio.get_running_loop()
            self._pause_until[key] = max(
                self._pause_until.get(key, 0.0),
                loop.time() + max(0.0, delay),
            )

    def backoff(self, attempt, headers=None):
        retry_after = retry_after_seconds(headers or {})
        if retry_after is not None:
            return retry_after
        return min(
            ANTIBOT_BASE_BACKOFF * (2 ** attempt) + random.uniform(0, ANTIBOT_JITTER),
            ANTIBOT_MAX_BACKOFF,
        )

    async def health(self):
        async with self._lock:
            return {key: value.as_dict() for key, value in sorted(self._health.items())}


def should_retry(status):
    return status in {
        AntiBotStatus.RATE_LIMITED,
        AntiBotStatus.TEMPORARY_BLOCK,
        AntiBotStatus.SERVER_ERROR,
        AntiBotStatus.TIMEOUT,
        AntiBotStatus.CONNECTION_ERROR,
    }


def is_terminal_block(status):
    return status in {
        AntiBotStatus.ACCESS_DENIED,
        AntiBotStatus.CHALLENGE,
        AntiBotStatus.CAPTCHA,
    }