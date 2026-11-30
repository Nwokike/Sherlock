"""Router-only AI client: prompt from zip resources, SSE parsing, fallback."""

from __future__ import annotations

import asyncio

import pytest

import services.ai_analysis as ai_analysis


def test_prompt_is_read_from_the_installed_package():
    text = ai_analysis._load_prompt()
    assert "OSINT analyst" in text


def test_prompt_falls_back_to_the_sitepackages_zip(monkeypatch, tmp_path):
    import importlib.resources
    import sys
    import zipfile

    archive = tmp_path / "sitepackages.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("maigret/resources/ai_prompt.txt", "ZIP PROMPT")

    def broken_files(_package):
        raise FileNotFoundError("not a directory")

    monkeypatch.setattr(importlib.resources, "files", broken_files)
    monkeypatch.syspath_prepend(str(archive))
    ai_analysis._load_prompt.cache_clear()
    try:
        assert ai_analysis._load_prompt() == "ZIP PROMPT"
    finally:
        ai_analysis._load_prompt.cache_clear()
        if str(archive) in sys.path:
            sys.path.remove(str(archive))


def test_content_extraction_handles_stream_and_message_shapes():
    assert (
        ai_analysis._content_of(
            {"choices": [{"delta": {"content": "hello"}}]}
        )
        == "hello"
    )
    assert (
        ai_analysis._content_of(
            {"choices": [{"message": {"content": "done"}}]}
        )
        == "done"
    )
    assert ai_analysis._content_of({}) == ""


class _FakeResponse:
    def __init__(self, status=200, content_type="text/event-stream", lines=(), body=b""):
        self.status_code = status
        self.headers = {"content-type": content_type}
        self._lines = list(lines)
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def aread(self):
        return self._body

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _FakeClient:
    def __init__(self, response=None):
        self.response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def stream(self, method, url, **kwargs):
        return self.response


def _install_http(monkeypatch, response):
    monkeypatch.setattr(ai_analysis, "_load_prompt", lambda: "prompt")
    monkeypatch.setattr(
        ai_analysis.httpx,
        "AsyncClient",
        lambda **kwargs: _FakeClient(response),
    )


def test_request_parses_sse_and_ignores_reasoning(monkeypatch):
    _install_http(
        monkeypatch,
        _FakeResponse(
            lines=[
                'data: {"choices":[{"delta":{"role":"assistant"}}]}',
                'data: {"choices":[{"delta":{"reasoning":"thinking"}}]}',
                'data: {"choices":[{"delta":{"content":"Hello "}}]}',
                "event: ignored",
                'data: {"choices":[{"delta":{"content":"world"}}]}',
                "data: [DONE]",
                'data: {"choices":[{"delta":{"content":"after-done"}}]}',
            ]
        ),
    )
    assert asyncio.run(ai_analysis._request("md", "m", "http://x/v1")) == "Hello world"


def test_request_parses_non_stream_json(monkeypatch):
    _install_http(
        monkeypatch,
        _FakeResponse(
            content_type="application/json",
            body=b'{"choices":[{"message":{"content":"done"}}]}',
        ),
    )
    assert asyncio.run(ai_analysis._request("md", "m", "http://x/v1")) == "done"


def test_request_maps_http_errors(monkeypatch):
    for status, needle in ((401, "rejected"), (429, "rate limited"), (500, "HTTP 500")):
        _install_http(monkeypatch, _FakeResponse(status=status, body=b"boom"))
        with pytest.raises(RuntimeError, match=needle):
            asyncio.run(ai_analysis._request("md", "m", "http://x/v1"))


def test_analyse_uses_the_router_and_selected_model(monkeypatch):
    seen: dict = {}

    async def fake(markdown, model, base_url):
        seen.update(markdown=markdown, model=model, base_url=base_url)
        return "Investigation Summary"

    monkeypatch.setattr(ai_analysis, "_request", fake)
    result = asyncio.run(
        ai_analysis.analyse(
            "markdown", "model-x", "http://127.0.0.1:8082/v1"
        )
    )
    assert result == "Investigation Summary"
    assert seen == {
        "markdown": "markdown",
        "model": "model-x",
        "base_url": "http://127.0.0.1:8082/v1",
    }


def test_analyse_requires_a_router_and_a_model():
    with pytest.raises(RuntimeError, match="Kiri Router"):
        asyncio.run(ai_analysis.analyse("md", "m", ""))
    with pytest.raises(RuntimeError, match="No AI model"):
        asyncio.run(ai_analysis.analyse("md", "", "http://x/v1"))


def test_fallback_walks_to_the_next_model(monkeypatch):
    calls: list[str] = []
    attempts: list[str] = []

    async def fake(markdown, model, base_url):
        calls.append(model)
        if model == "busy":
            raise RuntimeError("The selected model is rate limited (HTTP 429).")
        return "answer"

    monkeypatch.setattr(ai_analysis, "_request", fake)
    text, served = asyncio.run(
        ai_analysis.analyse_with_fallback(
            "md",
            ["busy", "good", "busy"],
            "http://x/v1",
            on_attempt=attempts.append,
        )
    )
    assert text == "answer"
    assert served == "good"
    assert calls == ["busy", "good"]
    assert attempts == ["busy", "good"]


def test_fallback_reports_when_every_model_fails(monkeypatch):
    async def fake(markdown, model, base_url):
        raise RuntimeError("HTTP 503")

    monkeypatch.setattr(ai_analysis, "_request", fake)
    with pytest.raises(RuntimeError, match="No model answered"):
        asyncio.run(ai_analysis.analyse_with_fallback("md", ["a", "b"], "http://x"))


def test_fallback_refreshes_the_catalog_once(monkeypatch):
    calls: list[str] = []
    refreshes: list[int] = []

    async def fake(markdown, model, base_url):
        calls.append(model)
        if model == "stale":
            raise RuntimeError("model not found (HTTP 404)")
        return "answer"

    async def refresh():
        refreshes.append(1)
        return ["stale", "fresh"]

    monkeypatch.setattr(ai_analysis, "_request", fake)
    text, served = asyncio.run(
        ai_analysis.analyse_with_fallback(
            "md", ["stale"], "http://x/v1", refresh=refresh
        )
    )
    assert (text, served) == ("answer", "fresh")
    assert calls == ["stale", "fresh"]
    assert refreshes == [1]


def test_fallback_stops_at_the_attempt_limit(monkeypatch):
    calls: list[str] = []

    async def fake(markdown, model, base_url):
        calls.append(model)
        raise RuntimeError("HTTP 503")

    monkeypatch.setattr(ai_analysis, "_request", fake)
    monkeypatch.setattr(ai_analysis, "AI_MAX_ATTEMPTS", 2)
    with pytest.raises(RuntimeError, match="attempt limit"):
        asyncio.run(
            ai_analysis.analyse_with_fallback(
                "md", ["a", "b", "c", "d"], "http://x"
            )
        )
    assert calls == ["a", "b"]


def test_fallback_skips_an_empty_answer(monkeypatch):
    async def fake(markdown, model, base_url):
        return "" if model == "silent" else "answer"

    monkeypatch.setattr(ai_analysis, "_request", fake)
    text, served = asyncio.run(
        ai_analysis.analyse_with_fallback("md", ["silent", "good"], "http://x")
    )
    assert (text, served) == ("answer", "good")
