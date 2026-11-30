"""AI model catalog — the Kiri Router's own `/models` list, ranked by tier.

Nothing about a model is invented here: ids, tier (`rate_hint.tier`), latency
and endpoint type come from the gateway's rows. Sherlock is router-only, so
every real model the router offers is selectable — high and medium first, but
low and minimal stay available to the user. The router's own `auto` alias is
not a model and is excluded.
"""

from __future__ import annotations

import logging

import httpx

logger = logging.getLogger(__name__)

__all__ = [
    "fetch_catalog",
    "fetch_model_rows",
    "fetch_models",
    "rank_models",
    "rank_rows",
]

_TIER_RANK = {"high": 0, "medium": 1, "low": 2, "minimal": 3}
_UNKNOWN_LATENCY = 10**9
# The catalog lives on loopback. `trust_env=False` keeps a user-configured
# app proxy from hijacking 127.0.0.1 (httpx proxies every URL otherwise).
_CLIENT_TIMEOUT = 60.0


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(trust_env=False, timeout=_CLIENT_TIMEOUT)


async def fetch_catalog(api_key: str | None, base_url: str) -> list[dict]:
    """Fetch `/models` and normalise every row to a dict with an `id`."""
    if not api_key:
        raise ValueError("An API key is required to list models")
    url = f"{(base_url or '').rstrip('/')}/models"
    if not url.startswith("http"):
        raise ValueError("AI base URL is not configured")
    headers = {"Authorization": f"Bearer {api_key}"}
    # The gateway's first /models call probes every upstream model (about
    # 20-30 s cold, instant afterwards), so this is a cold-start budget, not
    # an interactive request timeout.
    async with _client() as client:
        response = await client.get(url, headers=headers)
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("data") if isinstance(payload, dict) else payload
    catalog: list[dict] = []
    for row in rows or []:
        if isinstance(row, dict):
            entry = dict(row)
            model_id = entry.get("id") or entry.get("name")
        else:
            entry = {}
            model_id = str(row)
        if model_id:
            entry["id"] = str(model_id)
            catalog.append(entry)
    return catalog


def _tier(entry: dict) -> str:
    rate = entry.get("rate_hint")
    if isinstance(rate, dict):
        tier = str(rate.get("tier") or "").strip().lower()
        if tier:
            return tier
    return ""


def _latency(entry: dict) -> int:
    value = entry.get("latency_ms")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return _UNKNOWN_LATENCY
    return int(value)


def _chat_capable(entry: dict) -> bool:
    endpoint = str(entry.get("endpoint_type") or "")
    return not endpoint or "chat.completion" in endpoint or "chat.completions" in endpoint


def _usable(entry: dict) -> bool:
    model_id = str(entry.get("id") or "").lower()
    if not model_id or model_id == "auto":
        return False
    if not _chat_capable(entry):
        return False
    # `slow`/`untested` are still usable models; only a failed row is dropped.
    return str(entry.get("status") or "active").lower() != "failed"


def _latency_caption(latency: int) -> str:
    if latency >= _UNKNOWN_LATENCY:
        return ""
    if latency < 1000:
        return f"{latency}ms"
    return f"{latency / 1000:.1f}s"


def rank_rows(catalog: list[dict]) -> list[dict]:
    """Every offered model, fastest high/medium first, all tiers kept.

    Each row carries the gateway metadata plus a display `label` used by the
    Settings pill (e.g. `model-id · high · 120ms`). Plain OpenAI-style rows
    without metadata remain selectable and degrade to the bare id.
    """
    usable = [entry for entry in catalog if _usable(entry)]
    if not usable:
        # Never leave the user with an empty list when the gateway did report
        # ids: keep real rows even if their metadata looks unusual.
        usable = [
            entry
            for entry in catalog
            if entry.get("id") and str(entry["id"]).lower() != "auto"
        ]

    def key(entry: dict) -> tuple[int, int, str]:
        tier = _tier(entry)
        return (_TIER_RANK.get(tier, 4), _latency(entry), str(entry["id"]).lower())

    rows: list[dict] = []
    seen: set[str] = set()
    for entry in sorted(usable, key=key):
        model_id = str(entry["id"])
        if model_id in seen:
            continue
        seen.add(model_id)
        tier = _tier(entry)
        latency = _latency(entry)
        parts = [model_id]
        if tier:
            parts.append(tier)
        caption = _latency_caption(latency)
        if caption:
            parts.append(caption)
        rows.append(
            {
                "id": model_id,
                "tier": tier or "unknown",
                "latency_ms": None if latency >= _UNKNOWN_LATENCY else latency,
                "status": str(entry.get("status") or "active"),
                "label": " · ".join(parts),
            }
        )
    return rows


def rank_models(catalog: list[dict]) -> list[str]:
    """Ranked model ids (all tiers, fastest high/medium first)."""
    return [row["id"] for row in rank_rows(catalog)]


async def fetch_model_rows(api_key: str | None, base_url: str) -> list[dict]:
    """Ranked catalog rows with tier/latency metadata for the UI."""
    return rank_rows(await fetch_catalog(api_key, base_url))


async def fetch_models(api_key: str | None, base_url: str) -> list[str]:
    """Ranked model ids from the router."""
    return [row["id"] for row in await fetch_model_rows(api_key, base_url)]
