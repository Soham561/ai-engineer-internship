import asyncio
import unittest
from src.llm import HTTPProvider, LLMOrchestrator, LLMProviderError, LLMProvider


class FakeProvider(LLMProvider):
    def __init__(self, name, responses, available=True):
        super().__init__("test-key" if available else None)
        self.name = name
        self.responses = list(responses)
        self.calls = 0
        self.active = 0
        self.max_active = 0

    async def complete(self, prompt):
        self.calls += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0)
            response = self.responses[min(self.calls - 1, len(self.responses) - 1)]
            if isinstance(response, Exception):
                raise response
            return response
        finally:
            self.active -= 1


class FakeResponse:
    def __init__(self, status, headers=None, payload=None):
        self.status = status
        self.headers = headers or {}
        self.payload = payload or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = responses
        self.calls = 0

    def post(self, *args, **kwargs):
        response = self.responses[min(self.calls, len(self.responses) - 1)]
        self.calls += 1
        return response


def valid_news():
    return {
        "content": {
            "headline": "AI launches model",
            "summary": "AI launches model",
            "articleUrl": "https://example.com/article",
            "publishedAt": "2026-08-11T10:00:00+00:00",
        }
    }


class LLMTests(unittest.IsolatedAsyncioTestCase):
    async def test_fallback_order(self):
        first = FakeProvider("gemini", [LLMProviderError("failed")])
        second = FakeProvider("groq", [valid_news()])
        third = FakeProvider("deepseek", [valid_news()])
        result = await LLMOrchestrator(providers=[first, second, third]).extract("AI launches model", "NEWS", "https://example.com/article")
        self.assertEqual(result.provider, "groq")
        self.assertEqual([first.calls, second.calls, third.calls], [1, 1, 0])

    async def test_deepseek_fallback(self):
        first = FakeProvider("gemini", [LLMProviderError("failed")])
        second = FakeProvider("groq", [LLMProviderError("failed")])
        third = FakeProvider("deepseek", [valid_news()])
        result = await LLMOrchestrator(providers=[first, second, third]).extract("AI launches model", "NEWS", "https://example.com/article")
        self.assertEqual(result.provider, "deepseek")

    async def test_all_fail_cleanly(self):
        providers = [FakeProvider(name, [LLMProviderError("failed")]) for name in ("gemini", "groq", "deepseek")]
        result = await LLMOrchestrator(providers=providers).extract("source", "NEWS", "https://example.com/article")
        self.assertFalse(result.success)

    async def test_malformed_json_falls_back(self):
        first = FakeProvider("gemini", [ValueError("bad json")])
        second = FakeProvider("groq", [valid_news()])
        result = await LLMOrchestrator(providers=[first, second]).extract("AI launches model", "NEWS", "https://example.com/article")
        self.assertEqual(result.provider, "groq")

    async def test_missing_key_skips_provider(self):
        first = FakeProvider("gemini", [valid_news()], available=False)
        second = FakeProvider("groq", [valid_news()])
        result = await LLMOrchestrator(providers=[first, second]).extract("AI launches model", "NEWS", "https://example.com/article")
        self.assertEqual(result.provider, "groq")
        self.assertEqual(first.calls, 0)

    async def test_413_chunks(self):
        class TooLargeThenValid(FakeProvider):
            async def complete(self, prompt):
                if self.calls == 0:
                    self.calls += 1
                    raise LLMProviderError("large", status=413)
                return await super().complete(prompt)
        provider = TooLargeThenValid("gemini", [valid_news()])
        result = await LLMOrchestrator(providers=[provider]).extract("AI launches model. " + "Paragraph one. " * 100, "NEWS", "https://example.com/article")
        self.assertTrue(result.success)
        self.assertGreater(provider.calls, 1)

    async def test_429_provider_failure_falls_back(self):
        first = FakeProvider("gemini", [LLMProviderError("limited", status=429)])
        second = FakeProvider("groq", [valid_news()])
        result = await LLMOrchestrator(providers=[first, second]).extract("AI launches model", "NEWS", "https://example.com/article")
        self.assertEqual(result.provider, "groq")

    async def test_http_429_retries_with_retry_after(self):
        class TestProvider(HTTPProvider):
            name = "test"
            url = "https://example.com"

            async def complete(self, prompt):
                return await self._post({}, {})

        session = FakeSession([
            FakeResponse(429, {"Retry-After": "0"}),
            FakeResponse(200, payload={"ok": True}),
        ])
        provider = TestProvider("test-key", session)
        result = await provider.complete("prompt")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(session.calls, 2)

    async def test_source_fidelity_rejects_unsupported_fact(self):
        provider = FakeProvider(
            "gemini",
            [{"content": {"headline": "Unsupported claim", "summary": "Unsupported claim", "articleUrl": "https://example.com/article", "publishedAt": "2026-08-11T10:00:00+00:00"}}],
        )
        result = await LLMOrchestrator(providers=[provider]).extract("AI launches model", "NEWS", "https://example.com/article")
        self.assertFalse(result.success)

    async def test_concurrency_bound(self):
        providers = [FakeProvider("gemini", [valid_news()])]
        orchestrator = LLMOrchestrator(providers=providers, concurrency=2)
        results = await asyncio.gather(*(orchestrator.extract("AI launches model", "NEWS", "https://example.com/article") for _ in range(8)))
        self.assertTrue(all(result.success for result in results))
        self.assertLessEqual(providers[0].max_active, 2)


if __name__ == "__main__":
    unittest.main()