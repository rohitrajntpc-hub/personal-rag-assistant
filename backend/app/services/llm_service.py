"""LLM provider abstraction: Gemini primary, Groq fallback, streaming + non-streaming."""

import asyncio
import json
import logging
import math
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


class LLMError(Exception):
    pass


class LLMNotConfiguredError(LLMError):
    pass


def _retry_after(response: httpx.Response) -> float | None:
    try:
        seconds = float(response.headers.get("Retry-After", ""))
    except ValueError:
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _groq_retry_delay(response: httpx.Response) -> float | None:
    seconds = _retry_after(response) if response.status_code == 429 else None
    return max(0.1, seconds) if seconds is not None and seconds <= 8 else None


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    used_fallback: bool = False


class LLMService:
    def __init__(self) -> None:
        self.gemini_key = settings.gemini_api_key.strip() if settings.gemini_chat_enabled else ""
        self.groq_key = settings.groq_api_key.strip()
        self.primary = settings.llm_provider
        self.timeout = httpx.Timeout(settings.llm_timeout_seconds, connect=10.0)
        self.groq_backup_model = settings.groq_backup_model.strip()
        self._rejected_providers: set[str] = set()
        self._model_cooldowns: dict[tuple[str, str], float] = {}

    def provider_status(self, provider: str, model: str | None = None) -> dict:
        status = "configured" if provider in self.available_providers() else "not_configured"
        if provider == "gemini" and status == "not_configured" and not settings.gemini_chat_enabled:
            status = "disabled"
        if status != "configured":
            return {"status": status}
        if provider in self._rejected_providers:
            return {"status": "credentials_rejected"}
        key = (provider, model or self._provider_model(provider))
        seconds = math.ceil(self._model_cooldowns.get(key, 0.0) - time.monotonic())
        if seconds > 0:
            return {"status": "rate_limited", "retry_after_seconds": seconds}
        return {"status": status}

    def _targets(self, providers: list[str]) -> list[tuple[str, str]]:
        targets = []
        for provider in providers:
            model = self._provider_model(provider)
            targets.append((provider, model))
            if provider == "groq" and self.groq_backup_model and self.groq_backup_model != model:
                targets.append((provider, self.groq_backup_model))
        return targets

    def _raise_http_error(self, provider: str, response: httpx.Response, model: str | None = None) -> None:
        status = response.status_code
        if status == 429:
            retry_after = _retry_after(response)
            key = (provider, model or self._provider_model(provider))
            self._model_cooldowns[key] = time.monotonic() + max(1, retry_after if retry_after is not None else 15)
        elif status in (401, 403):
            self._rejected_providers.add(provider)
        elif status == 400 and provider == "gemini":
            try:
                details = response.json().get("error", {}).get("details", [])
                if any(item.get("reason") in {"API_KEY_INVALID", "API_KEY_SERVICE_BLOCKED"} for item in details):
                    self._rejected_providers.add(provider)
            except (ValueError, AttributeError, TypeError):
                pass
        raise LLMError(f"{provider.capitalize()} HTTP {status}")

    def _rate_limit(self, targets: list[tuple[str, str]]) -> dict | None:
        limited = []
        for provider, model in targets:
            condition = self.provider_status(provider, model)
            if condition["status"] == "rate_limited":
                limited.append({"provider": provider, "model": model, **condition})
        return min(limited, key=lambda item: item["retry_after_seconds"], default=None)

    def available_providers(self) -> list[str]:
        providers: list[str] = []
        ordered = [self.primary] + [p for p in ("gemini", "groq") if p != self.primary]
        for p in ordered:
            if p == "gemini" and self.gemini_key:
                providers.append("gemini")
            elif p == "groq" and self.groq_key:
                providers.append("groq")
        return providers

    def is_configured(self) -> bool:
        return len(self.available_providers()) > 0

    def _provider_model(self, provider: str) -> str:
        return settings.gemini_model if provider == "gemini" else settings.groq_model

    def _build_gemini_payload(
        self, messages: list[dict[str, str]], system: str, temperature: float, max_tokens: int
    ) -> dict:
        contents = []
        for m in messages:
            role = "model" if m["role"] == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": m["content"]}]})
        payload: dict = {
            "contents": contents,
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        return payload

    async def _stream_gemini(
        self, messages: list[dict[str, str]], system: str, temperature: float, max_tokens: int
    ) -> AsyncGenerator[str, None]:
        model = settings.gemini_model
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse"
        )
        headers = {"x-goog-api-key": self.gemini_key}
        payload = self._build_gemini_payload(messages, system, temperature, max_tokens)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream("POST", url, json=payload, headers=headers) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    self._raise_http_error("gemini", resp)
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str:
                        continue
                    try:
                        data = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    candidates = data.get("candidates") or []
                    for cand in candidates:
                        content = cand.get("content") or {}
                        for part in content.get("parts") or []:
                            text = part.get("text")
                            if text:
                                yield text

    def _rate_limit_delay(self, provider: str, response: httpx.Response, model: str | None = None) -> float | None:
        if response.status_code != 429:
            return None
        retry_after = _retry_after(response)
        delay = 2.0 if retry_after is None else max(0.0, float(retry_after))
        key = (provider, model or self._provider_model(provider))
        self._model_cooldowns[key] = time.monotonic() + max(1.0, delay)
        # Respect Retry-After for small waits; cap inline wait to keep request responsive.
        # If server asks to wait longer than cap, record cooldown and let caller fall back.
        cap = 10.0
        if retry_after is not None and retry_after > cap:
            return None
        return min(delay, cap)

    async def _stream_groq(
        self, messages: list[dict[str, str]], system: str, temperature: float, max_tokens: int, model: str
    ) -> AsyncGenerator[str, None]:
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {"Authorization": f"Bearer {self.groq_key}"}
        full_messages = []
        if system:
            full_messages.append({"role": "system", "content": system})
        full_messages.extend(messages)
        payload = {
            "model": model,
            "messages": full_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for attempt in range(2):
                async with client.stream("POST", url, json=payload, headers=headers) as resp:
                    retry_delay = self._rate_limit_delay("groq", resp, model) if attempt == 0 else None
                    if retry_delay is None:
                        if resp.status_code >= 400:
                            self._raise_http_error("groq", resp, model)
                        async for line in resp.aiter_lines():
                            if not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if not data_str:
                                continue
                            if data_str == "[DONE]":
                                break
                            try:
                                data = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            for choice in data.get("choices") or []:
                                content = (choice.get("delta") or {}).get("content")
                                if content:
                                    yield content
                        return
                    logger.warning("Groq rate limited (model=%s). Retrying after %.1fs (Retry-After respected).", model, retry_delay)
                await asyncio.sleep(retry_delay)

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        system: str = "",
        temperature: float = 0.2,
        max_tokens: int = 2048,
        preferred_provider: str | None = None,
    ) -> tuple[AsyncGenerator[dict, None], str, str, bool]:
        """Return (event generator, provider, model, used_fallback) after validating providers.

        Fallback on connection/setup errors is handled by the returned event generator to also
        cover mid-stream failures. `preferred_provider` is per-request so concurrent chats with
        different provider selections never mutate shared service state.
        """
        providers = self.available_providers()
        if not providers:
            raise LLMNotConfiguredError(
                "No LLM API key configured. Set GEMINI_API_KEY or GROQ_API_KEY in backend .env."
            )
        if preferred_provider in providers:
            providers = [preferred_provider] + [p for p in providers if p != preferred_provider]
        targets = self._targets(providers)
        provider, model = targets[0]

        async def events() -> AsyncGenerator[dict, None]:
            last_err: Exception | None = None
            for idx, (p, selected_model) in enumerate(targets):
                if self.provider_status(p, selected_model)["status"] != "configured":
                    continue
                used_fallback = idx > 0
                if used_fallback:
                    yield {"type": "retrying_provider", "provider": p, "rate_limit": self._rate_limit(targets[:idx])}
                yielded_any = False
                try:
                    gen = (
                        self._stream_gemini(messages, system, temperature, max_tokens)
                        if p == "gemini"
                        else self._stream_groq(messages, system, temperature, max_tokens, selected_model)
                    )
                    async for token in gen:
                        if token:
                            yielded_any = yielded_any or bool(token.strip())
                            if yielded_any:
                                yield {"type": "token", "text": token}
                    if not yielded_any:
                        raise LLMError(f"{p} returned an empty stream")
                    yield {
                        "type": "meta",
                        "provider": p,
                        "model": selected_model,
                        "used_fallback": used_fallback,
                    }
                    return
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    logger.warning("LLM provider %s failed: %s", p, exc)
                    if yielded_any:
                        # Partial answer already streamed; do not restart silently mid-answer.
                        yield {
                            "type": "meta",
                            "provider": p,
                            "model": selected_model,
                            "used_fallback": used_fallback,
                            "interrupted": True,
                        }
                        return
                    continue
            logger.warning("No usable LLM provider: %s", last_err or "providers on cooldown or rejected")
            rate_limit = self._rate_limit(targets)
            unavailable, unavailable_model = targets[-1]
            if rate_limit:
                unavailable, unavailable_model = rate_limit["provider"], rate_limit["model"]
            yield {
                "type": "error",
                "provider": unavailable,
                "model": unavailable_model,
                "message": "The AI provider is temporarily unavailable. Please try again.",
                "rate_limit": rate_limit,
            }

        return events(), provider, model, False

    async def complete(
        self,
        prompt: str,
        system: str = "",
        temperature: float = 0.2,
        max_tokens: int = 1024,
        timeout_override: float | None = None,
    ) -> LLMResult:
        providers = self.available_providers()
        if not providers:
            raise LLMNotConfiguredError(
                "No LLM API key configured. Set GEMINI_API_KEY or GROQ_API_KEY in backend .env."
            )
        messages = [{"role": "user", "content": prompt}]
        timeout = httpx.Timeout(timeout_override or self.timeout.read, connect=10.0)
        last_err: Exception | None = None
        for idx, (provider, model) in enumerate(self._targets(providers)):
            if self.provider_status(provider, model)["status"] != "configured":
                continue
            try:
                if provider == "gemini":
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                    headers = {"x-goog-api-key": self.gemini_key}
                    payload = self._build_gemini_payload(messages, system, temperature, max_tokens)
                    async with httpx.AsyncClient(timeout=timeout) as client:
                        resp = await client.post(url, json=payload, headers=headers)
                        retry_delay = self._rate_limit_delay(provider, resp, model)
                        if retry_delay is not None:
                            logger.warning("%s rate limited (model=%s). Retrying after %.1fs (Retry-After respected).", provider, model, retry_delay)
                            await asyncio.sleep(retry_delay)
                            resp = await client.post(url, json=payload, headers=headers)
                    if resp.status_code >= 400:
                        self._raise_http_error("gemini", resp, model)
                    data = resp.json()
                    parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                    text = "".join(p.get("text", "") for p in parts).strip()
                else:
                    url = "https://api.groq.com/openai/v1/chat/completions"
                    headers = {"Authorization": f"Bearer {self.groq_key}"}
                    full_messages = ([{"role": "system", "content": system}] if system else []) + messages
                    payload = {
                        "model": model,
                        "messages": full_messages,
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                    }
                    async with httpx.AsyncClient(timeout=timeout) as client:
                        resp = await client.post(url, json=payload, headers=headers)
                        retry_delay = self._rate_limit_delay(provider, resp, model)
                        if retry_delay is not None:
                            logger.warning("%s rate limited (model=%s). Retrying after %.1fs (Retry-After respected).", provider, model, retry_delay)
                            await asyncio.sleep(retry_delay)
                            resp = await client.post(url, json=payload, headers=headers)
                    if resp.status_code >= 400:
                        self._raise_http_error("groq", resp, model)
                    data = resp.json()
                    content = (data.get("choices") or [{}])[0].get("message", {}).get("content")
                    text = (content or "").strip()
                if text:
                    return LLMResult(text=text, provider=provider, model=model, used_fallback=idx > 0)
                raise LLMError(f"{provider} returned empty completion")
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                logger.warning("LLM complete failed on %s: %s", provider, exc)
        logger.error("All LLM providers failed: %s", last_err)
        raise LLMError("The AI provider is temporarily unavailable. Please try again.")


llm_service = LLMService()
