import asyncio
import unittest
from unittest.mock import patch

import aiohttp

from src.antibot import (
    AntiBotError,
    AntiBotPolicy,
    AntiBotStatus,
    classify_response,
)
from src.http_client import AsyncHTTPClient


class FakeResponse:
    def __init__(self, status, body, headers=None):
        self.status = status
        self.body = body
        self.headers = headers or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def text(self):
        return self.body

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.active = 0
        self.max_active = 0

    def get(self, url):
        response = self.responses[min(self.calls, len(self.responses) - 1)]
        self.calls += 1
        return response


class TimeoutContext:
    async def __aenter__(self):
        raise asyncio.TimeoutError()

    async def __aexit__(self, *args):
        return False


class SlowResponse(FakeResponse):
    def __init__(self, session):
        super().__init__(200, "ok")
        self.session = session

    async def __aenter__(self):
        self.session.active += 1
        self.session.max_active = max(self.session.max_active, self.session.active)
        await asyncio.sleep(0)
        return self

    async def __aexit__(self, *args):
        self.session.active -= 1
        return False


class AntiBotTests(unittest.IsolatedAsyncioTestCase):
    def test_status_and_body_classification(self):
        self.assertEqual(classify_response(200), AntiBotStatus.SUCCESS)
        self.assertEqual(classify_response(429), AntiBotStatus.RATE_LIMITED)
        self.assertEqual(classify_response(403, {}, "Access denied"), AntiBotStatus.ACCESS_DENIED)
        self.assertEqual(classify_response(503), AntiBotStatus.SERVER_ERROR)
        self.assertEqual(classify_response(200, {}, "Please complete CAPTCHA"), AntiBotStatus.CAPTCHA)
        self.assertEqual(classify_response(200, {}, "Checking your browser"), AntiBotStatus.CHALLENGE)

    def test_robots_restriction(self):
        self.assertEqual(classify_response(200, {}, "User-agent: * Disallow: /"), AntiBotStatus.ACCESS_DENIED)

    async def test_retry_after_and_backoff(self):
        policy = AntiBotPolicy()
        self.assertEqual(policy.backoff(2, {"Retry-After": "7"}), 7.0)
        with patch("src.antibot.random.uniform", return_value=0.25):
            self.assertEqual(policy.backoff(1, {}), 2.25)

    async def test_health_and_shared_pause(self):
        policy = AntiBotPolicy()
        await policy.record("https://example.com", AntiBotStatus.RATE_LIMITED)
        await policy.schedule_pause("https://example.com", 0.01)
        await policy.wait_for_source("https://example.com")
        health = await policy.health()
        self.assertEqual(health["example.com"]["rate_limits"], 1)

    async def test_challenge_is_terminal(self):
        client = AsyncHTTPClient()
        client.session = FakeSession([FakeResponse(200, "Checking your browser")])
        with self.assertRaises(AntiBotError) as context:
            await client.get_text("https://example.com")
        self.assertEqual(context.exception.status, AntiBotStatus.CHALLENGE)
        self.assertEqual(client.session.calls, 1)

    async def test_429_retries_bounded(self):
        client = AsyncHTTPClient()
        client.session = FakeSession([
            FakeResponse(429, "", {"Retry-After": "0"}),
            FakeResponse(200, "ok"),
        ])
        with patch("src.http_client.asyncio.sleep", return_value=None):
            self.assertEqual(await client.get_text("https://example.com"), "ok")
        self.assertEqual(client.session.calls, 2)

    async def test_503_retries_bounded(self):
        client = AsyncHTTPClient()
        client.session = FakeSession([
            FakeResponse(503, ""),
            FakeResponse(200, "ok"),
        ])
        with patch("src.http_client.asyncio.sleep", return_value=None):
            self.assertEqual(await client.get_text("https://example.com"), "ok")
        self.assertEqual(client.session.calls, 2)

    async def test_json_success(self):
        client = AsyncHTTPClient()
        client.session = FakeSession([FakeResponse(200, '{"ok": true}')])
        self.assertEqual(await client.get_json("https://example.com"), {"ok": True})

    async def test_access_denied_does_not_retry(self):
        client = AsyncHTTPClient()
        client.session = FakeSession([FakeResponse(403, "Access denied")])
        with self.assertRaises(AntiBotError):
            await client.get_text("https://example.com")
        self.assertEqual(client.session.calls, 1)

    async def test_timeout_is_bounded(self):
        client = AsyncHTTPClient()
        client.session = FakeSession([])

        client.session.get = lambda url: TimeoutContext()
        with patch("src.http_client.asyncio.sleep", return_value=None):
            with self.assertRaises(asyncio.TimeoutError):
                await client.get_text("https://example.com")
        self.assertEqual((await client.antibot.health())["example.com"]["timeouts"], 3)

    async def test_connection_failure_is_bounded(self):
        client = AsyncHTTPClient()

        class ConnectionContext:
            async def __aenter__(self):
                raise aiohttp.ClientConnectionError("closed")

            async def __aexit__(self, *args):
                return False

        client.session = FakeSession([])
        client.session.get = lambda url: ConnectionContext()
        with patch("src.http_client.asyncio.sleep", return_value=None):
            with self.assertRaises(aiohttp.ClientConnectionError):
                await client.get_text("https://example.com")
        self.assertEqual((await client.antibot.health())["example.com"]["connection_errors"], 3)

    async def test_existing_semaphore_bounds_concurrency(self):
        client = AsyncHTTPClient()
        session = FakeSession([])
        session.max_active = 0
        session.active = 0
        session.get = lambda url: SlowResponse(session)
        client.session = session
        with patch("src.http_client.asyncio.sleep", return_value=None):
            results = await asyncio.gather(
                *(client.get_text(f"https://example.com/{index}") for index in range(25))
            )
        self.assertEqual(len(results), 25)
        self.assertLessEqual(session.max_active, 20)


if __name__ == "__main__":
    unittest.main()