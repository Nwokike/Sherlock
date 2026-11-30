"""Catalog ranking: every tier stays selectable; fastest high/medium wins."""

from __future__ import annotations

import asyncio

import services.ai_catalog as catalog


def _row(model_id, tier=None, latency=None, status="active", endpoint="chat.completion"):
    row = {"id": model_id, "status": status, "endpoint_type": endpoint}
    if tier:
        row["rate_hint"] = {"tier": tier}
    if latency is not None:
        row["latency_ms"] = latency
    return row


def test_every_tier_is_kept_with_fastest_high_first():
    ranked = catalog.rank_models(
        [
            _row("slow-high", "high", 900),
            _row("fast-high", "high", 120),
            _row("medium", "medium", 200),
            _row("low", "low", 150),
            _row("minimal", "minimal", 100),
        ]
    )
    assert ranked == ["fast-high", "slow-high", "medium", "low", "minimal"]


def test_auto_alias_is_not_a_model():
    ranked = catalog.rank_models(
        [_row("auto", "high", 1), _row("real", "low", 400)]
    )
    assert ranked == ["real"]


def test_plain_openai_rows_remain_selectable():
    ranked = catalog.rank_models(
        [{"id": "b-model"}, {"id": "a-model"}]
    )
    assert ranked == ["a-model", "b-model"]


def test_rows_carry_human_labels_and_tier_metadata():
    rows = catalog.rank_rows(
        [
            _row("big", "high", 1200),
            _row("small", "low", 210),
        ]
    )
    by_id = {row["id"]: row for row in rows}
    assert by_id["big"]["label"] == "big · high · 1.2s"
    assert by_id["small"]["label"] == "small · low · 210ms"
    assert by_id["big"]["latency_ms"] == 1200
    assert by_id["small"]["tier"] == "low"


def test_non_chat_and_non_active_rows_are_not_offered():
    ranked = catalog.rank_models(
        [
            _row("chat", "high"),
            _row("slow", "high", status="slow"),
            _row("rate-limited", "low", status="untested"),
            _row("failed", "high", status="failed"),
            _row("image", "high", endpoint="image.generation"),
        ]
    )
    assert ranked == ["chat"]


def test_a_missing_status_is_treated_as_active():
    ranked = catalog.rank_models([{"id": "openai-style"}, _row("active", "low")])
    assert ranked == ["active", "openai-style"]


def test_an_all_rate_limited_catalog_stays_empty():
    ranked = catalog.rank_models(
        [
            _row("one", "high", status="untested"),
            _row("two", "medium", status="slow"),
            _row("three", "low", status="failed"),
        ]
    )
    # Never re-add unusable rows just to avoid an empty list.
    assert ranked == []


def test_fallback_pool_puts_active_first_then_rate_limited_without_failed():
    ranked = catalog.rank_models(
        [
            _row("failed", "high", status="failed"),
            _row("rate-limited", "high", status="untested"),
            _row("active-low", "low"),
            _row("active-high", "high"),
            _row("slow", "medium", status="slow"),
        ],
        include_inactive=True,
    )
    # Active rows first; the rest are still tried as a last resort; failed
    # rows the gateway already rejected are never sent a request.
    assert ranked == ["active-high", "active-low", "rate-limited", "slow"]


def test_fetch_fallback_models_uses_the_full_pool(monkeypatch):
    async def fake_catalog(api_key, base_url):
        return [
            _row("rate-limited", "high", status="untested"),
            _row("active", "low"),
        ]

    monkeypatch.setattr(catalog, "fetch_catalog", fake_catalog)
    ids = asyncio.run(catalog.fetch_fallback_models("any", "http://x/v1"))
    assert ids == ["active", "rate-limited"]


def test_fetch_model_rows_reads_the_endpoint(monkeypatch):
    async def fake_catalog(api_key, base_url):
        assert api_key == "any"
        assert base_url.endswith("/v1")
        return [_row("one", "medium")]

    monkeypatch.setattr(catalog, "fetch_catalog", fake_catalog)
    rows = asyncio.run(catalog.fetch_model_rows("any", "http://x/v1"))
    assert [row["id"] for row in rows] == ["one"]


def test_catalog_bypasses_the_app_proxy(monkeypatch):
    seen: dict = {}

    class Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"data": [{"id": "one"}]}

    class Client:
        def __init__(self, **kwargs):
            seen.update(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, headers=None):
            return Resp()

    monkeypatch.setattr(catalog.httpx, "AsyncClient", Client)
    asyncio.run(catalog.fetch_catalog("any", "http://127.0.0.1:8082/v1"))
    assert seen["trust_env"] is False
