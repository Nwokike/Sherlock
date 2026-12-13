"""Hudson Rock breach intelligence — explicit, consent-gated queries.

Only runs when the user presses the action and confirms the privacy notice.
The target identifier is sent to Hudson Rock's public OSINT endpoint; nothing
is queried automatically and no result is cached.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

logger = logging.getLogger("hudson_service")

_API = "https://cavalier.hudsonrock.com/api/json/v2/osint-tools"
_ATTRIBUTION = "Data provided by Hudson Rock (https://www.hudsonrock.com)"


@dataclass(frozen=True)
class HudsonResult:
    target: str
    kind: str
    found: bool = False
    stealers: tuple[dict, ...] = ()
    error: str = ""
    attribution: str = field(default=_ATTRIBUTION, init=False)


async def search(
    target: str, *, is_email: bool, timeout: float = 15.0
) -> HudsonResult:
    """Query Hudson Rock for one username or email address."""
    target = (target or "").strip()
    kind = "email" if is_email else "username"
    if not target:
        return HudsonResult(target=target, kind=kind, error="No target to query")

    from services.http_client import get_client

    try:
        response = await get_client().get(
            f"{_API}/search-by-{kind}",
            params={kind: target},
            timeout=timeout,
        )
        if response.status_code == 404:
            return HudsonResult(target=target, kind=kind, found=False)
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        logger.warning("Hudson Rock query failed for %s: %s", target, exc)
        return HudsonResult(target=target, kind=kind, error=str(exc))

    stealers = payload.get("stealers") or []
    if not isinstance(stealers, list):
        stealers = []
    clean = tuple(item for item in stealers if isinstance(item, dict))
    if not clean and payload.get("message"):
        logger.info("Hudson Rock response for %s: %s", target, payload.get("message"))
    return HudsonResult(target=target, kind=kind, found=bool(clean), stealers=clean)


__all__ = ["HudsonResult", "search"]
