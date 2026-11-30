"""AI model catalog — the Kiri Router's own `/models` list, ranked by tier.

Nothing about a model is invented here: ids, tier (`rate_hint.tier`), latency
and endpoint type come from the gateway's rows. Sherlock is router-only, so
every real model the router reports **active right now** is selectable — high
and medium first, but low and minimal stay available to the user. Rows the
router marks rate-limited, slow, failed, or untested are not offered, matching
DDGS, Colab, and LM Router. The router's own `auto` alias is not a model and is
excluded.
"""

from __future__ import annotations

import logging

import httpx

logger = logging.getLogger(__name__)

__all__ = [
    "fetch_catalog",
    "fetch_fallback_models",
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
    # DDGS/Colab/LM Router only offer rows the gateway reports active at
    # startup. `untested` is the gateway's word for rate-limited; `slow` and
    # `failed` are also unusable right now. A missing status is an ordinary
    # OpenAI-style row and stays selectable.
    status = str(entry.get("status") or "").strip().lower()
    return not status or status == "active"


def _fallback_usable(entry: dict) -> bool:
    """A model the fallback walk may try after every active model failed.

    The picker never lists these rows, but a rate-limited tier can recover
    between the catalog fetch and the request. `failed` is the one status that
    is not worth a request. This is what lets the walk cover the router's
    whole chat catalog (well past 15 models) before reporting failure.
    """
    model_id = str(entry.get("id") or "").lower()
    if not model_id or model_id == "auto":
        return False
    if not _chat_capable(entry):
        return False
    return str(entry.get("status") or "").strip().lower() != "failed"


def _latency_caption(latency: int) -> str:
    if latency >= _UNKNOWN_LATENCY:
        return ""
    if latency < 1000:
        return f"{latency}ms"
    return f"{latency / 1000:.1f}s"


def rank_rows(catalog: list[dict], *, include_inactive: bool = False) -> list[dict]:
    """Rank the router's chat models.

    The picker uses the default active-only view, fastest high/medium first,
    all tiers kept. The fallback walk uses `include_inactive=True`: active
    rows first, then every non-failed chat model the router reported, so a
    temporary rate limit cannot end the walk before the catalog is covered.
    Each row carries the gateway metadata plus a display `label` used by the
    Settings pill (e.g. `model-id · high · 120ms`). Plain OpenAI-style rows
    without metadata remain selectable and degrade to the bare id.
    """
    keep = _fallback_usable if include_inactive else _usable
    usable = [entry for entry in catalog if keep(entry)]

    def key(entry: dict) -> tuple:
        status = str(entry.get("status") or "").strip().lower()
        availability = 0 if (not status or status == "active") else 1
        tier = _tier(entry)
        ranked = (_TIER_RANK.get(tier, 4), _latency(entry), str(entry["id"]).lower())
        return (availability, *ranked) if include_inactive else ranked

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
                "status": str(entry.get("status") or "active").strip().lower()
                or "active",
                "label": " · ".join(parts),
            }
        )
    return rows


def rank_models(catalog: list[dict], *, include_inactive: bool = False) -> list[str]:
    """Ranked model ids (active only by default; full non-failed pool on demand)."""
    return [row["id"] for row in rank_rows(catalog, include_inactive=include_inactive)]


async def fetch_model_rows(
    api_key: str | None, base_url: str, *, include_inactive: bool = False
) -> list[dict]:
    """Ranked catalog rows with tier/latency metadata for the UI or fallback."""
    return rank_rows(
        await fetch_catalog(api_key, base_url), include_inactive=include_inactive
    )


async def fetch_models(
    api_key: str | None, base_url: str, *, include_inactive: bool = False
) -> list[str]:
    """Ranked model ids from the router."""
    return [
        row["id"]
        for row in await fetch_model_rows(
            api_key, base_url, include_inactive=include_inactive
        )
    ]


async def fetch_fallback_models(api_key: str | None, base_url: str) -> list[str]:
    """Every non-failed chat model, active first — the complete retry pool."""
    return await fetch_models(api_key, base_url, include_inactive=True)
