"""One AI export call, made safe for a packaged GUI.

`maigret.ai.get_ai_analysis` streams the model's reply straight to
`sys.stdout` and animates a spinner on `sys.stderr`. In a windowed Android or
desktop build those streams can be `None`, which raises inside the library and
aborts the analysis. Sherlock redirects both streams to a discard sink for the
duration of the call: logging handlers keep their own stream references, so
app logs are unaffected, while the library's token/spinner writes become
harmless.

Router-only: the Kiri Router accepts any bearer token, so no key is involved.
"""

from __future__ import annotations

import contextlib
import logging
import time

logger = logging.getLogger("ai_analysis")

__all__ = ["analyse", "analyse_with_fallback"]

# One AI call at a time: the stdout/stderr redirects are process-global, so
# overlapping exports would otherwise restore each other's sink.
_AI_CALL_LOCK = None
# A wedged free tier must not turn one export into an hour-long wait. The
# budget is checked between attempts; a single call is still bounded by
# aiohttp's own 300 s default.
AI_TOTAL_BUDGET_S = 300.0
AI_MAX_ATTEMPTS = 5


def _call_lock():
    global _AI_CALL_LOCK
    if _AI_CALL_LOCK is None:
        import asyncio

        _AI_CALL_LOCK = asyncio.Lock()
    return _AI_CALL_LOCK


class _DiscardStream:
    """Minimal text stream that accepts writes and drops them."""

    encoding = "utf-8"

    def write(self, text: str) -> int:
        return len(text)

    def flush(self) -> None:
        return None

    def isatty(self) -> bool:
        return False


async def analyse(markdown_report: str, model: str, base_url: str) -> str:
    """Run maigret's analyst prompt against the local router's chat endpoint."""
    from maigret.ai import get_ai_analysis

    if not base_url:
        raise RuntimeError(
            "The Kiri Router is not running yet — open Settings → AI Analysis."
        )
    if not model:
        raise RuntimeError(
            "No AI model is selected — pick one in Settings → AI Analysis."
        )

    try:
        async with _call_lock():
            with (
                contextlib.redirect_stdout(_DiscardStream()),
                contextlib.redirect_stderr(_DiscardStream()),
            ):
                return await get_ai_analysis(
                    api_key="any",
                    markdown_report=markdown_report,
                    model=model,
                    api_base_url=base_url,
                )
    except RuntimeError:
        raise
    except TimeoutError as exc:
        raise RuntimeError(
            "The model took too long to answer. Try again or choose another model."
        ) from exc
    except Exception as exc:  # boundary: give the export a readable reason
        logger.warning("AI analysis call failed: %s", exc)
        raise RuntimeError(f"AI analysis failed: {exc}") from exc


async def analyse_with_fallback(
    markdown_report: str,
    models: list[str],
    base_url: str,
    on_attempt=None,
    refresh=None,
) -> tuple[str, str]:
    """Ask the ranked models in order until one answers.

    The gateway's free tiers rate-limit independently, so a 429 from the
    fastest model is normal — the next candidate gets the same report. The
    first non-empty answer wins. If every cached id fails, `refresh()` is
    called once to re-read `/models` (a router restart can rename ids), and
    the new ids are tried. A total budget keeps one wedged tier from turning
    the export into an unbounded wait.
    """
    ordered: list[str] = []
    for model in models:
        if model and model not in ordered:
            ordered.append(model)
    if not ordered:
        raise RuntimeError(
            "The router reported no models — refresh the model list in "
            "Settings → AI Analysis."
        )

    failures: list[str] = []
    tried: set[str] = set()
    queue = list(ordered)
    refreshed = False
    attempts = 0
    deadline = time.monotonic() + AI_TOTAL_BUDGET_S

    while queue:
        if time.monotonic() >= deadline:
            failures.append("time budget reached")
            break
        if attempts >= AI_MAX_ATTEMPTS:
            failures.append(f"attempt limit ({AI_MAX_ATTEMPTS}) reached")
            break
        model = queue.pop(0)
        if model in tried:
            continue
        tried.add(model)
        attempts += 1
        if on_attempt is not None:
            try:
                on_attempt(model)
            except Exception:
                pass
        try:
            text = await analyse(markdown_report, model, base_url)
        except RuntimeError as exc:
            failures.append(f"{model}: {exc}")
            logger.warning("AI model %s failed: %s", model, exc)
        else:
            if text.strip():
                return text, model
            failures.append(f"{model}: empty response")
            logger.warning("AI model %s returned no text", model)

        # Cached ids exhausted: re-read the router's catalog once and try
        # anything new before giving up.
        if not queue and refresh is not None and not refreshed:
            refreshed = True
            try:
                fresh = await refresh()
            except Exception as exc:
                logger.warning("AI catalog refresh failed: %s", exc)
                fresh = []
            queue = [m for m in fresh if m and m not in tried]

    raise RuntimeError(
        "No model answered the analysis. " + " | ".join(failures[-4:])
    )
