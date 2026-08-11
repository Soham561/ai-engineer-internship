import asyncio
import json
import logging
import random
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
import aiohttp
from pydantic import ValidationError

from src.config import (
    DEEPSEEK_API_KEY,
    DEEPSEEK_MODEL,
    GEMINI_API_KEY,
    GEMINI_MODEL,
    LLM_BASE_BACKOFF,
    LLM_CONCURRENCY,
    LLM_MAX_BACKOFF,
    LLM_MAX_INPUT_CHARS,
    LLM_MAX_RETRIES,
    GROQ_API_KEY,
    GROQ_MODEL,
)
from src.models import (
    JobContent,
    LLMExtractionResult,
    NewsContent,
    ProductContent,
    ResearchPaperContent,
    StartupContent,
)


logger = logging.getLogger(__name__)

CONTENT_MODELS = {
    "NEWS": NewsContent,
    "JOB": JobContent,
    "RESEARCH_PAPER": ResearchPaperContent,
    "STARTUP": StartupContent,
    "PRODUCT": ProductContent,
}


class LLMProviderError(Exception):
    def __init__(self, message, status=None, retry_after=None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class ProviderUnavailable(LLMProviderError):
    pass


@dataclass
class Chunk:
    text: str
    index: int
    total: int


def _json_object(text):
    if not isinstance(text, str):
        raise ValueError("provider returned no text")
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.I)
    value = json.loads(cleaned)
    if not isinstance(value, dict):
        raise ValueError("provider returned a non-object JSON value")
    return value


def _split_text(text, limit):
    if len(text) <= limit:
        return [text]
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    pieces = []
    current = ""
    for paragraph in paragraphs:
        candidate = f"{current}\n\n{paragraph}" if current else paragraph
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            pieces.append(current)
        current = paragraph
    if current:
        pieces.append(current)
    if len(pieces) <= 1 and len(text) > limit:
        sentences = re.split(r"(?<=[.!?])\s+", text)
        pieces = []
        current = ""
        for sentence in sentences:
            candidate = f"{current} {sentence}".strip()
            if current and len(candidate) > limit:
                pieces.append(current)
                current = sentence
            else:
                current = candidate
        if current:
            pieces.append(current)
    if any(len(piece) > limit for piece in pieces):
        pieces = [text[start:start + limit] for start in range(0, len(text), limit)]
    return pieces


def _chunks(text, limit):
    parts = _split_text(text, limit)
    total = len(parts)
    return [Chunk(part, index + 1, total) for index, part in enumerate(parts)]


def _model_dump(model):
    if hasattr(model, "model_dump"):
        return model.model_dump(mode="json", exclude_none=True)
    return model.dict(exclude_none=True)


def _source_fidelity(content, model, source_text, source_url):
    source_lower = source_text.casefold()
    non_literal_fields = {
        "articleUrl", "jobUrl", "paper_url", "website",
        "publishedAt", "published_date", "postedAt", "collectedAt",
    }
    filtered = dict(content)
    for field, value in list(content.items()):
        values = value if isinstance(value, list) else [value]
        unsupported = False
        for item in values:
            if not isinstance(item, str) or not item.strip():
                continue
            if field in {"articleUrl", "jobUrl", "paper_url", "website"}:
                if item.casefold() != source_url.casefold() and item.casefold() not in source_lower:
                    unsupported = True
                continue
            if field in non_literal_fields:
                continue
            if item.casefold() not in source_lower:
                unsupported = True
        if unsupported:
            field_info = model.model_fields.get(field)
            if field_info is not None and field_info.is_required():
                raise ValueError(f"required field is not source-supported: {field}")
            filtered.pop(field, None)
    return filtered


class LLMProvider(ABC):
    name = "provider"

    def __init__(self, api_key, session=None):
        self.api_key = api_key
        self.session = session

    @property
    def available(self):
        return bool(self.api_key)

    @abstractmethod
    async def complete(self, prompt):
        raise NotImplementedError


class HTTPProvider(LLMProvider):
    url = ""
    model = ""

    def __init__(self, api_key, session=None):
        super().__init__(api_key, session)

    async def _post(self, headers, payload):
        if not self.available:
            raise ProviderUnavailable(f"{self.name} API key unavailable")
        if self.session is None:
            raise ProviderUnavailable(f"{self.name} HTTP session unavailable")
        for attempt in range(LLM_MAX_RETRIES):
            try:
                async with self.session.post(self.url, headers=headers, json=payload) as response:
                    if response.status == 413:
                        raise LLMProviderError("payload too large", status=413)
                    if response.status == 429:
                        retry_after = response.headers.get("Retry-After")
                        wait = float(retry_after) if retry_after else None
                        if wait is None:
                            wait = min(LLM_BASE_BACKOFF * (2 ** attempt) + random.uniform(0, LLM_BASE_BACKOFF), LLM_MAX_BACKOFF)
                        logger.warning("LLM provider failed: provider=%s status=429 attempt=%s/%s waiting=%.2fs", self.name, attempt + 1, LLM_MAX_RETRIES, wait)
                        if attempt == LLM_MAX_RETRIES - 1:
                            raise LLMProviderError("rate limit retries exhausted", status=429, retry_after=wait)
                        await asyncio.sleep(min(wait, LLM_MAX_BACKOFF))
                        continue
                    if response.status >= 500:
                        if attempt == LLM_MAX_RETRIES - 1:
                            raise LLMProviderError("provider server error", status=response.status)
                        wait = min(LLM_BASE_BACKOFF * (2 ** attempt) + random.uniform(0, LLM_BASE_BACKOFF), LLM_MAX_BACKOFF)
                        logger.warning("LLM provider failed: provider=%s status=%s attempt=%s/%s waiting=%.2fs", self.name, response.status, attempt + 1, LLM_MAX_RETRIES, wait)
                        await asyncio.sleep(wait)
                        continue
                    if response.status >= 400:
                        raise LLMProviderError("provider request failed", status=response.status)
                    try:
                        return await response.json()
                    except (aiohttp.ContentTypeError, ValueError) as error:
                        raise LLMProviderError("provider returned invalid JSON") from error
            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                if attempt == LLM_MAX_RETRIES - 1:
                    raise LLMProviderError("provider timeout") from error
                wait = min(LLM_BASE_BACKOFF * (2 ** attempt) + random.uniform(0, LLM_BASE_BACKOFF), LLM_MAX_BACKOFF)
                await asyncio.sleep(wait)
        raise LLMProviderError("provider retries exhausted")


class GeminiProvider(HTTPProvider):
    name = "gemini"
    model = GEMINI_MODEL

    @property
    def url(self):
        return (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent"
        )

    async def complete(self, prompt):
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
        data = await self._post(
            {"Content-Type": "application/json", "x-goog-api-key": self.api_key},
            payload,
        )
        try:
            return _json_object(data["candidates"][0]["content"]["parts"][0]["text"])
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise LLMProviderError("Gemini response was not structured JSON") from error


class OpenAICompatibleProvider(HTTPProvider):
    async def complete(self, prompt):
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
        }
        data = await self._post({"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}, payload)
        try:
            return _json_object(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise LLMProviderError(f"{self.name} response was not structured JSON") from error


class GroqProvider(OpenAICompatibleProvider):
    name = "groq"
    url = "https://api.groq.com/openai/v1/chat/completions"
    model = GROQ_MODEL


class DeepSeekProvider(OpenAICompatibleProvider):
    name = "deepseek"
    url = "https://api.deepseek.com/chat/completions"
    model = DEEPSEEK_MODEL


def _safe_provider_reason(error):
    status = getattr(error, "status", None)
    if status == 401:
        return "authentication failed"
    if status == 402:
        return "account/credit limitation"
    if status == 429:
        return "rate limited after bounded retries"
    if status == 413:
        return "payload too large"
    if status is not None:
        return f"HTTP {status}"
    return type(error).__name__


async def diagnose_providers(client):
    """Make one bounded, minimal request per configured provider."""
    providers = [
        GeminiProvider(GEMINI_API_KEY, client.session),
        GroqProvider(GROQ_API_KEY, client.session),
        DeepSeekProvider(DEEPSEEK_API_KEY, client.session),
    ]
    prompt = 'Return JSON exactly: {"ok": true}'
    results = []
    for provider in providers:
        result = {
            "name": provider.name,
            "configured": provider.available,
            "model": provider.model,
            "authentication": "NOT TESTED",
            "api_request": "NOT RUN",
            "status": "SKIPPED",
            "reason": None,
        }
        if not provider.available:
            result["reason"] = "API key not configured"
            results.append(result)
            continue
        try:
            await provider.complete(prompt)
            result["authentication"] = "PASS"
            result["api_request"] = "PASS"
            result["status"] = "SUCCESS"
        except Exception as error:
            reason = _safe_provider_reason(error)
            result["authentication"] = "FAIL" if getattr(error, "status", None) == 401 else "PASS"
            result["api_request"] = "FAIL"
            result["status"] = f"HTTP {error.status}" if getattr(error, "status", None) else "FAIL"
            result["reason"] = reason
        results.append(result)
    return results


def _prompt(record_type, source_url, chunk, source_text):
    model = CONTENT_MODELS[record_type]
    fields = ", ".join(model.model_fields.keys())
    return (
        "Extract only facts explicitly present in the supplied source text. "
        "Never guess, infer, browse, or invent. Return JSON exactly as "
        '{"content": {"field": value}}. Use null for unavailable optional fields. '
        f"Record type: {record_type}. Allowed content fields: {fields}. "
        f"Source URL: {source_url}. Chunk {chunk.index}/{chunk.total}.\n"
        f"SOURCE TEXT:\n{chunk.text}\n"
        "The source URL and chunk metadata are context, not facts to extract."
    )


class LLMOrchestrator:
    def __init__(self, client=None, providers=None, concurrency=LLM_CONCURRENCY):
        self.client = client
        self._owned_session = None
        session = getattr(client, "session", None)
        if providers is None:
            providers = [
                GeminiProvider(GEMINI_API_KEY, session),
                GroqProvider(GROQ_API_KEY, session),
                DeepSeekProvider(DEEPSEEK_API_KEY, session),
            ]
        self.providers = providers
        self.semaphore = asyncio.Semaphore(max(1, concurrency))

    async def _extract_chunk(self, provider, record_type, source_url, chunk, source_text, depth=0):
        prompt = _prompt(record_type, source_url, chunk, source_text)
        try:
            async with self.semaphore:
                return await provider.complete(prompt)
        except LLMProviderError as error:
            if error.status == 413 and depth < LLM_MAX_RETRIES:
                parts = _split_text(chunk.text, max(1, len(chunk.text) // 2))
                child_total = len(parts)
                merged = []
                for index, part in enumerate(parts, 1):
                    child = Chunk(part, index, child_total)
                    merged.append(await self._extract_chunk(provider, record_type, source_url, child, source_text, depth + 1))
                return _merge_dicts(merged)
            raise

    async def extract(self, text, record_type, source_url):
        if record_type not in CONTENT_MODELS:
            return LLMExtractionResult(success=False, recordType=record_type, sourceUrl=source_url, error="unsupported record type")
        if not isinstance(text, str) or not text.strip():
            return LLMExtractionResult(success=False, recordType=record_type, sourceUrl=source_url, error="empty source text")
        chunks = _chunks(text, max(1, LLM_MAX_INPUT_CHARS))
        failures = []
        for provider in self.providers:
            if not provider.available:
                logger.info("LLM provider unavailable: provider=%s", provider.name)
                continue
            try:
                responses = []
                for chunk in chunks:
                    responses.append(await self._extract_chunk(provider, record_type, source_url, chunk, text))
                merged = _merge_dicts(responses)
                content_data = merged.get("content", merged)
                if not isinstance(content_data, dict):
                    raise ValueError("missing content object")
                source_bound_url_fields = {
                    "NEWS": "articleUrl",
                    "JOB": "jobUrl",
                    "RESEARCH_PAPER": "paper_url",
                }
                url_field = source_bound_url_fields.get(record_type)
                if url_field and not content_data.get(url_field):
                    content_data[url_field] = str(source_url)
                model_class = CONTENT_MODELS[record_type]
                content_data = _source_fidelity(
                    content_data,
                    model_class,
                    text,
                    str(source_url),
                )
                model = model_class.model_validate(content_data)
                normalized = _model_dump(model)
                return LLMExtractionResult(success=True, provider=provider.name, recordType=record_type, sourceUrl=source_url, content=normalized)
            except Exception as error:
                reason = getattr(error, "status", None) or type(error).__name__
                failures.append(f"{provider.name}:{reason}")
                logger.warning("LLM provider failed: provider=%s reason=%s; falling back", provider.name, reason)
        return LLMExtractionResult(success=False, recordType=record_type, sourceUrl=source_url, error="; ".join(failures) or "no providers available")


def _merge_dicts(values):
    result = {}
    for value in values:
        if not isinstance(value, dict):
            continue
        for key, candidate in value.items():
            if key == "content" and isinstance(candidate, dict):
                result[key] = _merge_dicts([result.get(key, {}), candidate])
                continue
            if key not in result:
                result[key] = candidate
            elif result[key] != candidate:
                result[key] = None
    return result