"""Email-result pivots using UserScanner's pure extraction helpers.

The CLI cross-scan orchestrator is deliberately not imported: it monkeypatches
httpx and runs filesystem-oriented scans that cannot be cancelled cleanly on
Android. This module only mines finished results and hands the user a review
list; the app's existing engines run any chosen pivot.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger("pivots_service")

try:
    from user_scanner.core.confidence import build_anchors, rank_emails
    from user_scanner.core.pivots import (
        PivotKind,
        extract_email_pivots,
        extract_pivots,
        select_email_pivots,
        select_pivots,
    )
    from user_scanner.core.result import Result, Status

    _AVAILABLE = True
except ImportError:  # pragma: no cover - reported through is_available
    _AVAILABLE = False
    Result = None
    Status = None
    PivotKind = None


@dataclass(frozen=True)
class HandlePivot:
    """One username a set of email results exposed."""

    username: str
    kind: str
    sites: tuple[str, ...]
    module: str
    url: str


@dataclass(frozen=True)
class EmailPivot:
    """One address a set of email results exposed."""

    email: str
    confidence: str
    sources: tuple[str, ...]


@dataclass(frozen=True)
class PivotReview:
    handles: tuple[HandlePivot, ...]
    emails: tuple[EmailPivot, ...]

    @property
    def count(self) -> int:
        return len(self.handles) + len(self.emails)

    @property
    def empty(self) -> bool:
        return not (self.handles or self.emails)


def is_available() -> bool:
    return _AVAILABLE


def _row_result(row: dict) -> object:
    """Rebuild a UserScanner Result from one app email-result row."""
    others = row.get("others") or {}
    status_name = str(others.get("status") or "").upper()
    if row.get("exists"):
        status = Status.TAKEN
    elif status_name == "SKIPPED":
        status = Status.SKIPPED
    elif row.get("rateLimit") or row.get("unavailable"):
        status = Status.ERROR
    else:
        status = Status.AVAILABLE
    result = Result(status, others.get("message") or "")
    result.update(
        site_name=row.get("name") or "Unknown",
        category=others.get("category") or "",
        is_email=True,
        url=others.get("url") or "",
        extra=others.get("extra") or {},
        media=others.get("media") or {},
    )
    return result


def _results(rows: list) -> list:
    if not _AVAILABLE:
        return []
    results = []
    for row in rows:
        try:
            results.append(_row_result(row))
        except Exception as exc:
            logger.debug("Skipping malformed email row for pivots: %s", exc)
    return results


def build_review(
    rows: list,
    *,
    target: str = "",
    links: str = "all",
    emails: str = "verified",
) -> PivotReview:
    """Extract handle/address pivots from finished email-result rows."""
    if not _AVAILABLE:
        return PivotReview((), ())
    results = _results(rows)
    if not results:
        return PivotReview((), ())

    try:
        handle_pivots = select_pivots(extract_pivots(results), links)
    except Exception as exc:
        logger.warning("Handle pivot extraction failed: %s", exc)
        handle_pivots = []
    try:
        email_pivots = select_email_pivots(extract_email_pivots(results), emails)
        ranked = rank_emails(email_pivots, build_anchors(results))
    except Exception as exc:
        logger.warning("Email pivot extraction failed: %s", exc)
        ranked = []

    target_lower = (target or "").strip().lower()
    grouped: dict[str, dict] = {}
    for pivot in handle_pivots:
        key = pivot.username.lower()
        entry = grouped.get(key)
        if entry is None:
            grouped[key] = {
                "username": pivot.username,
                "rank": pivot.kind.rank,
                "kind": pivot.kind.value,
                "sites": {pivot.source_site},
                "module": pivot.site or "",
                "url": pivot.url,
            }
            continue
        entry["sites"].add(pivot.source_site)
        if pivot.kind.rank < entry["rank"]:
            entry["rank"] = pivot.kind.rank
            entry["kind"] = pivot.kind.value
            entry["username"] = pivot.username
            entry["module"] = pivot.site or entry["module"]
            entry["url"] = pivot.url or entry["url"]

    handles = tuple(
        HandlePivot(
            username=entry["username"],
            kind=entry["kind"],
            sites=tuple(sorted(entry["sites"])),
            module=entry["module"],
            url=entry["url"],
        )
        for entry in sorted(
            grouped.values(),
            key=lambda item: (item["rank"], -len(item["sites"]), item["username"].lower()),
        )
    )

    email_rows = tuple(
        EmailPivot(
            email=entry.email,
            confidence=entry.confidence.value,
            sources=entry.sources,
        )
        for entry in ranked
        if entry.email.lower() != target_lower
    )
    return PivotReview(handles, email_rows)


__all__ = [
    "EmailPivot",
    "HandlePivot",
    "PivotReview",
    "build_review",
    "is_available",
]
