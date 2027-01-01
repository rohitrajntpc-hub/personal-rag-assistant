import pytest

from app.services.llm_service import LLMError, LLMNotConfiguredError, LLMService


@pytest.mark.asyncio
async def test_no_keys_raises_clear_error(monkeypatch):
    svc = LLMService()
    svc.gemini_key = ""
    svc.groq_key = ""
    assert svc.is_configured() is False
    with pytest.raises(LLMNotConfiguredError):
        await svc.complete("hi")
    with pytest.raises(LLMNotConfiguredError):
        await svc.stream_chat([{"role": "user", "content": "hi"}])


@pytest.mark.asyncio
async def test_stream_fallback_gemini_to_groq():
    svc = LLMService()
    svc.gemini_key = "fake-gemini-key"
    svc.groq_key = "fake-groq-key"
    svc.primary = "gemini"

    async def fail_gemini(*args, **kwargs):
        raise LLMError("Gemini 503 unavailable")
        yield  # pragma: no cover

    async def ok_groq(*args, **kwargs):
        yield "Hello"
        yield " from Groq"

    svc._stream_gemini = fail_gemini  # type: ignore
    svc._stream_groq = ok_groq  # type: ignore

    events_gen, provider, model, _ = await svc.stream_chat([{"role": "user", "content": "test"}])
    assert provider == "gemini"
    text = ""
    metas = []
    async for ev in events_gen:
        if ev["type"] == "token":
            text += ev["text"]
        elif ev["type"] == "meta":
            metas.append(ev)
    assert text == "Hello from Groq"
    assert metas and metas[0]["provider"] == "groq" and metas[0]["used_fallback"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("partial", [False, True])
async def test_stream_handles_empty_and_interrupted_provider(partial):
    service = LLMService()
    service.groq_key = "fake-groq-key"
    service.gemini_key = "fake-gemini-key"
    service.primary = "groq"

    async def primary(*args):
        if partial:
            yield "Partial"
            raise LLMError("upstream disconnected")
        yield " "

    async def secondary(*args):
        yield "Complete"

    service._stream_groq = primary
    service._stream_gemini = secondary
    stream, *_ = await service.stream_chat([{"role": "user", "content": "test"}])
    events = [event async for event in stream]
    assert next(event["text"] for event in events if event["type"] == "token") == ("Partial" if partial else "Complete")
    assert any(event["type"] == "retrying_provider" for event in events) is not partial
    assert events[-1]["used_fallback"] is not partial
    assert bool(events[-1].get("interrupted")) is partial


@pytest.mark.asyncio
async def test_short_groq_rate_limit_retries_same_provider(monkeypatch):
    import httpx

    service = LLMService()
    service.groq_key = "fake-groq-key"
    service.gemini_key = ""
    hits = 0
    original_client = httpx.AsyncClient

    async def handle(request):
        nonlocal hits
        hits += 1
        if hits == 1:
            return httpx.Response(429, headers={"Retry-After": "0.01"})
        return httpx.Response(
            200,
            text='data: {"choices":[{"delta":{"content":"Recovered"}}]}\n\ndata: [DONE]\n\n',
        )

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original_client(transport=httpx.MockTransport(handle), **kwargs))
    stream, *_ = await service.stream_chat([{"role": "user", "content": "test"}])
    events = [event async for event in stream]
    assert hits == 2
    assert events[0]["text"] == "Recovered"
    assert events[-1]["provider"] == "groq" and events[-1]["used_fallback"] is False


@pytest.mark.asyncio
async def test_rate_limited_and_rejected_providers_are_skipped(monkeypatch):
    import httpx

    service = LLMService()
    service.primary = "groq"
    service.groq_key = "fake-groq-key"
    service.gemini_key = "fake-gemini-key"
    hits = []
    original_client = httpx.AsyncClient

    async def handle(request):
        hits.append(request.url.host)
        if len(hits) == 1:
            return httpx.Response(429, headers={"Retry-After": "120"})
        return httpx.Response(400, json={"error": {"details": [{"reason": "API_KEY_INVALID"}]}})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original_client(
        transport=httpx.MockTransport(handle), **kwargs,
    ))
    for _ in range(2):
        stream, *_ = await service.stream_chat([{"role": "user", "content": "test"}])
        events = [event async for event in stream]
        assert events[-1]["rate_limit"]["provider"] == "groq"
        assert 0 < events[-1]["rate_limit"]["retry_after_seconds"] <= 120
    # Groq 429 (with long Retry-After => no inline retry, cooldown set) then Gemini rejected.
    assert hits == ["api.groq.com", "generativelanguage.googleapis.com"]
    assert service.provider_status("gemini") == {"status": "credentials_rejected"}


@pytest.mark.asyncio
async def test_groq_model_backup_works_during_primary_quota_window(monkeypatch):
    import json

    import httpx

    service = LLMService()
    service.primary = "groq"
    service.groq_key = "fake-groq-key"
    service.gemini_key = ""
    service.groq_backup_model = "groq-backup-test"
    primary = service._provider_model("groq")
    attempts = []
    original_client = httpx.AsyncClient

    async def handle(request):
        payload = json.loads(request.content)
        attempts.append(payload["model"])
        if payload["model"] == primary:
            return httpx.Response(429, headers={"Retry-After": "120"})
        if payload.get("stream"):
            return httpx.Response(200, text='data: {"choices": [{"delta": {"content": "Backup reply"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={"choices": [{"message": {"content": "Completed by backup"}}]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original_client(
        transport=httpx.MockTransport(handle), **kwargs,
    ))
    stream, *_ = await service.stream_chat([{"role": "user", "content": "synthetic test"}])
    events = [event async for event in stream]
    assert events[-1]["model"] == "groq-backup-test"
    assert events[-1]["used_fallback"] is True
    # Long Retry-After (> cap) should NOT be retried inline on same model; fallback to backup.
    assert attempts[:2] == [primary, "groq-backup-test"]
    assert events[0]["rate_limit"]["model"] == primary
    assert service.provider_status("groq")["status"] == "rate_limited"
    assert service.provider_status("groq", service.groq_backup_model)["status"] == "configured"
    result = await service.complete("synthetic follow-up")
    assert result.model == "groq-backup-test" and result.used_fallback is True
    assert attempts == [primary, "groq-backup-test", "groq-backup-test"]


@pytest.mark.asyncio
async def test_small_retry_after_retries_once_without_duplicate_stream(monkeypatch):
    import httpx

    service = LLMService()
    service.primary = "groq"
    service.groq_key = "fake-groq-key"
    service.gemini_key = ""
    hits = 0
    original_client = httpx.AsyncClient

    async def handle(request):
        nonlocal hits
        hits += 1
        if hits == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"Hello"}}]}\n\ndata: {"choices":[{"delta":{"content":" world"}}]}\n\ndata: [DONE]\n\n')

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original_client(transport=httpx.MockTransport(handle), **kwargs))
    stream, *_ = await service.stream_chat([{"role": "user", "content": "test"}])
    events = [event async for event in stream]
    assert hits == 2
    tokens = [e["text"] for e in events if e["type"] == "token"]
    assert "".join(tokens) == "Hello world"  # no duplicate output
    # stream contract may emit done/meta; ensure no duplicate token payload
    assert sum(1 for e in events if e["type"] == "token") == 2
    assert not any(e["type"] == "error" for e in events)


@pytest.mark.asyncio
async def test_long_retry_after_is_capped_and_falls_back(monkeypatch):
    import json

    import httpx

    service = LLMService()
    service.primary = "groq"
    service.groq_key = "fake-groq-key"
    service.gemini_key = "fake-gemini-key"
    hits = []
    original_client = httpx.AsyncClient

    async def handle(request):
        hits.append(request.url.host)
        if "groq" in request.url.host:
            return httpx.Response(429, headers={"Retry-After": "120"})
        # Gemini streaming response shape
        payload = {"candidates":[{"content":{"parts":[{"text":"Fallback ok"}]}}]}
        return httpx.Response(200, text=f"data: {json.dumps(payload)}\n\n")

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original_client(transport=httpx.MockTransport(handle), **kwargs))
    stream, *_ = await service.stream_chat([{"role": "user", "content": "test"}])
    events = [event async for event in stream]
    # No inline retry on groq because Retry-After 120 > cap; fallback to gemini.
    assert hits == ["api.groq.com", "generativelanguage.googleapis.com"]
    assert any(e.get("used_fallback") for e in events if e["type"] == "meta")
    assert "".join(e["text"] for e in events if e["type"] == "token") == "Fallback ok"


@pytest.mark.asyncio
async def test_consecutive_429_does_not_loop_forever(monkeypatch):
    import httpx

    service = LLMService()
    service.primary = "groq"
    service.groq_key = "fake-groq-key"
    service.gemini_key = ""
    hits = 0
    original_client = httpx.AsyncClient

    async def handle(request):
        nonlocal hits
        hits += 1
        return httpx.Response(429, headers={"Retry-After": "1"})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original_client(transport=httpx.MockTransport(handle), **kwargs))
    stream, *_ = await service.stream_chat([{"role": "user", "content": "test"}])
    events = [event async for event in stream]
    # one initial attempt + one retry = 2; no infinite loop
    assert hits == 2
    assert events[-1]["type"] == "error"
    assert events[-1].get("rate_limit") is not None


@pytest.mark.asyncio
async def test_groq_key_rejection_blocks_all_models(monkeypatch):
    import httpx

    service = LLMService()
    service.primary = "groq"
    service.groq_key = "fake-groq-key"
    service.gemini_key = ""
    service.groq_backup_model = "groq-backup-test"
    original_client = httpx.AsyncClient
    hits = []

    async def handle(request):
        hits.append(request.url.host)
        return httpx.Response(401)

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original_client(
        transport=httpx.MockTransport(handle), **kwargs,
    ))
    stream, *_ = await service.stream_chat([{"role": "user", "content": "synthetic test"}])
    assert [event["type"] async for event in stream] == ["error"]
    assert service.provider_status("groq", service.groq_backup_model)["status"] == "credentials_rejected"
    assert len(hits) == 1


@pytest.mark.asyncio
async def test_complete_fallback_and_error_reporting():
    svc = LLMService()
    svc.gemini_key = "fake-gemini-key"
    svc.groq_key = "fake-groq-key"
    svc.primary = "gemini"

    calls = []

    class FakeResponse:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            calls.append(url)
            if "googleapis.com" in url:
                return FakeResponse(429, {"error": "quota exceeded"})
            return FakeResponse(200, {"choices": [{"message": {"content": "Groq answer"}}]})

    import httpx

    orig_client = httpx.AsyncClient
    httpx.AsyncClient = FakeClient  # type: ignore
    try:
        res = await svc.complete("Say hi")
        assert res.provider == "groq"
        assert res.used_fallback is True
        assert res.text == "Groq answer"
        assert len(calls) == 2  # gemini attempted then groq
    finally:
        httpx.AsyncClient = orig_client
