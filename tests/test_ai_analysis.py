"""The one AI call: router-only key, and safe with no console streams."""

from __future__ import annotations

import asyncio
import sys

import maigret.ai as maigret_ai
import pytest

import services.ai_analysis as ai_analysis


def test_analyse_uses_the_router_and_any_bearer(monkeypatch):
    seen: dict = {}

    async def fake(**kwargs):
        seen.update(kwargs)
        return "Investigation Summary"

    monkeypatch.setattr(maigret_ai, "get_ai_analysis", fake)
    result = asyncio.run(
        ai_analysis.analyse(
            "markdown", "model-x", "http://127.0.0.1:8082/v1"
        )
    )
    assert result == "Investigation Summary"
    assert seen["api_key"] == "any"
    assert seen["model"] == "model-x"
    assert seen["api_base_url"] == "http://127.0.0.1:8082/v1"


def test_analyse_survives_a_build_without_stdout(monkeypatch):
    async def fake(**kwargs):
        # Mirrors maigret.ai: token stream to stdout, spinner to stderr.
        sys.stdout.write("token")
        sys.stderr.write("spinner")
        return "ok"

    monkeypatch.setattr(maigret_ai, "get_ai_analysis", fake)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    assert asyncio.run(ai_analysis.analyse("md", "m", "http://x/v1")) == "ok"


def test_analyse_requires_a_router_and_a_model():
    with pytest.raises(RuntimeError, match="Kiri Router"):
        asyncio.run(ai_analysis.analyse("md", "m", ""))
    with pytest.raises(RuntimeError, match="No AI model"):
        asyncio.run(ai_analysis.analyse("md", "", "http://x/v1"))


def test_upstream_runtime_errors_reach_the_caller(monkeypatch):
    async def fake(**kwargs):
        raise RuntimeError("Invalid OpenAI API key (HTTP 401)")

    monkeypatch.setattr(maigret_ai, "get_ai_analysis", fake)
    with pytest.raises(RuntimeError, match="HTTP 401"):
        asyncio.run(ai_analysis.analyse("md", "m", "http://x/v1"))


def test_fallback_walks_to_the_next_model(monkeypatch):
    calls: list[str] = []
    attempts: list[str] = []

    async def fake(**kwargs):
        calls.append(kwargs["model"])
        if kwargs["model"] == "busy":
            raise RuntimeError("OpenAI API rate limit exceeded (HTTP 429)")
        return "answer"

    monkeypatch.setattr(maigret_ai, "get_ai_analysis", fake)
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
    async def fake(**kwargs):
        raise RuntimeError("HTTP 503")

    monkeypatch.setattr(maigret_ai, "get_ai_analysis", fake)
    with pytest.raises(RuntimeError, match="No model answered"):
        asyncio.run(ai_analysis.analyse_with_fallback("md", ["a", "b"], "http://x"))


def test_fallback_refreshes_the_catalog_once(monkeypatch):
    calls: list[str] = []
    refreshes: list[int] = []

    async def fake(**kwargs):
        calls.append(kwargs["model"])
        if kwargs["model"] == "stale":
            raise RuntimeError("model not found (HTTP 404)")
        return "answer"

    async def refresh():
        refreshes.append(1)
        return ["stale", "fresh"]

    monkeypatch.setattr(maigret_ai, "get_ai_analysis", fake)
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

    async def fake(**kwargs):
        calls.append(kwargs["model"])
        raise RuntimeError("HTTP 503")

    monkeypatch.setattr(maigret_ai, "get_ai_analysis", fake)
    monkeypatch.setattr(ai_analysis, "AI_MAX_ATTEMPTS", 2)
    with pytest.raises(RuntimeError, match="attempt limit"):
        asyncio.run(
            ai_analysis.analyse_with_fallback(
                "md", ["a", "b", "c", "d"], "http://x"
            )
        )
    assert calls == ["a", "b"]


def test_fallback_skips_an_empty_answer(monkeypatch):
    async def fake(**kwargs):
        return "" if kwargs["model"] == "silent" else "answer"

    monkeypatch.setattr(maigret_ai, "get_ai_analysis", fake)
    text, served = asyncio.run(
        ai_analysis.analyse_with_fallback("md", ["silent", "good"], "http://x")
    )
    assert (text, served) == ("answer", "good")
