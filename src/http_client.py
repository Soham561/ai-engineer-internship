import asyncio
import json
import logging
import random
import time

import aiohttp

from src.config import (
    GITHUB_TOKEN,
    MAX_CONCURRENT_REQUESTS,
    REQUEST_TIMEOUT,
    USER_AGENT,
    MAX_RETRIES,
    GITHUB_CONCURRENCY,
    GITHUB_RATE_LIMIT_WAIT,
)
from src.antibot import (
    AntiBotError,
    AntiBotStatus,
    AntiBotPolicy,
    classify_response,
    is_terminal_block,
    should_retry,
)


logger = logging.getLogger(__name__)


class AsyncHTTPClient:

    def __init__(self):

        self.semaphore = asyncio.Semaphore(
            MAX_CONCURRENT_REQUESTS
        )

        self.github_semaphore = asyncio.Semaphore(
            GITHUB_CONCURRENCY
        )

        self.timeout = aiohttp.ClientTimeout(
            total=REQUEST_TIMEOUT
        )

        self.headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10",
        }

        if GITHUB_TOKEN:

            self.headers["Authorization"] = (
                f"Bearer {GITHUB_TOKEN}"
            )

            logger.info(
                "GitHub authentication enabled."
            )

        else:

            logger.warning(
                "GITHUB_TOKEN not found."
            )

        self.session = None

        self.github_pause_until = 0.0

        self.github_pause_lock = asyncio.Lock()

        self.antibot = AntiBotPolicy()

    async def start(self):

        if self.session is not None:
            return

        self.session = aiohttp.ClientSession(
            timeout=self.timeout,
            headers=self.headers
        )

    async def close(self):

        if self.session:

            await self.session.close()

            self.session = None

    def _is_github_url(self, url):

        return "api.github.com" in url.lower()

    async def _wait_for_github_pause(self):

        while True:

            async with self.github_pause_lock:

                remaining = (
                    self.github_pause_until
                    - time.time()
                )

            if remaining <= 0:
                return

            logger.warning(
                "GitHub rate-limit pause active. "
                "Waiting %.1f seconds...",
                remaining
            )

            await asyncio.sleep(
                min(remaining, 5)
            )

    async def _set_github_pause(self, response):

        remaining = response.headers.get(
            "X-RateLimit-Remaining"
        )

        reset = response.headers.get(
            "X-RateLimit-Reset"
        )

        retry_after = response.headers.get(
            "Retry-After"
        )

        wait_time = None

        if retry_after:

            try:

                wait_time = float(
                    retry_after
                )

            except ValueError:

                wait_time = None

        if (
            wait_time is None
            and remaining == "0"
            and reset
        ):

            try:

                reset_time = float(
                    reset
                )

                wait_time = max(
                    1,
                    reset_time - time.time()
                )

            except ValueError:

                wait_time = None

        if wait_time is None:

            wait_time = GITHUB_RATE_LIMIT_WAIT

        wait_time += random.uniform(
            1,
            3
        )

        async with self.github_pause_lock:

            self.github_pause_until = max(
                self.github_pause_until,
                time.time() + wait_time
            )

        logger.error(
            "GitHub rate limit detected. "
            "Remaining=%s Reset=%s Retry-After=%s. "
            "Pausing for %.1f seconds.",
            remaining,
            reset,
            retry_after,
            wait_time
        )

    async def _prepare_request(
        self,
        method,
        url
    ):

        if self.session is None:

            raise RuntimeError(
                "HTTP client has not been started."
            )

        is_github = self._is_github_url(url)

        semaphore = (
            self.github_semaphore
            if is_github
            else self.semaphore
        )

        await semaphore.acquire()

        await self.antibot.wait_for_source(url)

        if is_github:

            await self._wait_for_github_pause()

        return semaphore, is_github

    async def get_text(self, url):

        semaphore, is_github = (
            await self._prepare_request(
                "GET",
                url
            )
        )

        try:

            for attempt in range(
                MAX_RETRIES
            ):

                if is_github:

                    await self._wait_for_github_pause()

                try:

                    async with self.session.get(
                        url
                    ) as response:

                        body = await response.text()

                        if (
                            is_github
                            and response.status == 401
                        ):

                            logger.error(
                                "GitHub authentication failed."
                            )

                            response.raise_for_status()

                        if (
                            is_github
                            and response.status in (
                                403,
                                429
                            )
                        ):

                            remaining = (
                                response.headers.get(
                                    "X-RateLimit-Remaining"
                                )
                            )

                            retry_after = (
                                response.headers.get(
                                    "Retry-After"
                                )
                            )

                            if (
                                response.status == 429
                                or remaining == "0"
                                or retry_after is not None
                            ):

                                await self._set_github_pause(
                                    response
                                )

                                if (
                                    attempt
                                    < MAX_RETRIES - 1
                                ):

                                    continue

                        if not (is_github and response.status in (403, 429)):
                            classification = classify_response(
                                response.status,
                                response.headers,
                                body,
                            )
                            await self.antibot.record(
                                url,
                                classification,
                                success=classification == AntiBotStatus.SUCCESS,
                            )
                            if is_terminal_block(classification):
                                raise AntiBotError(classification, url)
                            if classification != AntiBotStatus.SUCCESS:
                                if attempt >= MAX_RETRIES - 1 or not should_retry(classification):
                                    raise AntiBotError(classification, url)
                                delay = self.antibot.backoff(attempt, response.headers)
                                await self.antibot.schedule_pause(url, delay)
                                logger.info(
                                    "source=%s status=%s attempt=%s wait=%.2fs retry=true",
                                    url,
                                    classification.value,
                                    attempt + 1,
                                    delay,
                                )
                                await asyncio.sleep(delay)
                                continue

                        response.raise_for_status()
                        return body

                except AntiBotError:
                    raise

                except (
                    aiohttp.ClientError,
                    asyncio.TimeoutError
                ) as error:

                    classification = (
                        AntiBotStatus.TIMEOUT
                        if isinstance(error, asyncio.TimeoutError)
                        else AntiBotStatus.CONNECTION_ERROR
                    )
                    await self.antibot.record(url, classification)

                    logger.warning(
                        "HTTP request failed "
                        "(attempt %s/%s): %s %s",
                        attempt + 1,
                        MAX_RETRIES,
                        type(error).__name__,
                        url
                    )

                    if (
                        attempt
                        == MAX_RETRIES - 1
                    ):

                        raise

                    delay = self.antibot.backoff(attempt)
                    await self.antibot.schedule_pause(url, delay)
                    await asyncio.sleep(delay)

        finally:

            semaphore.release()

        return None

    async def get_json(self, url):

        semaphore, is_github = (
            await self._prepare_request(
                "GET",
                url
            )
        )

        try:

            for attempt in range(
                MAX_RETRIES
            ):

                if is_github:

                    await self._wait_for_github_pause()

                try:

                    async with self.session.get(
                        url
                    ) as response:

                        body = await response.text()

                        if (
                            is_github
                            and response.status == 401
                        ):

                            logger.error(
                                "GitHub authentication failed."
                            )

                            response.raise_for_status()

                        if (
                            is_github
                            and response.status in (
                                403,
                                429
                            )
                        ):

                            remaining = (
                                response.headers.get(
                                    "X-RateLimit-Remaining"
                                )
                            )

                            retry_after = (
                                response.headers.get(
                                    "Retry-After"
                                )
                            )

                            if (
                                response.status == 429
                                or remaining == "0"
                                or retry_after is not None
                            ):

                                await self._set_github_pause(
                                    response
                                )

                                if (
                                    attempt
                                    < MAX_RETRIES - 1
                                ):

                                    continue

                        if not (is_github and response.status in (403, 429)):
                            classification = classify_response(
                                response.status,
                                response.headers,
                                body,
                            )
                            await self.antibot.record(
                                url,
                                classification,
                                success=classification == AntiBotStatus.SUCCESS,
                            )
                            if is_terminal_block(classification):
                                raise AntiBotError(classification, url)
                            if classification != AntiBotStatus.SUCCESS:
                                if attempt >= MAX_RETRIES - 1 or not should_retry(classification):
                                    raise AntiBotError(classification, url)
                                delay = self.antibot.backoff(attempt, response.headers)
                                await self.antibot.schedule_pause(url, delay)
                                logger.info(
                                    "source=%s status=%s attempt=%s wait=%.2fs retry=true",
                                    url,
                                    classification.value,
                                    attempt + 1,
                                    delay,
                                )
                                await asyncio.sleep(delay)
                                continue

                        response.raise_for_status()
                        return json.loads(body)

                except AntiBotError:
                    raise

                except (
                    aiohttp.ClientError,
                    asyncio.TimeoutError
                ) as error:

                    classification = (
                        AntiBotStatus.TIMEOUT
                        if isinstance(error, asyncio.TimeoutError)
                        else AntiBotStatus.CONNECTION_ERROR
                    )
                    await self.antibot.record(url, classification)

                    logger.warning(
                        "HTTP request failed "
                        "(attempt %s/%s): %s %s",
                        attempt + 1,
                        MAX_RETRIES,
                        type(error).__name__,
                        url
                    )

                    if (
                        attempt
                        == MAX_RETRIES - 1
                    ):

                        raise

                    delay = self.antibot.backoff(attempt)
                    await self.antibot.schedule_pause(url, delay)
                    await asyncio.sleep(delay)

        finally:

            semaphore.release()

        return None