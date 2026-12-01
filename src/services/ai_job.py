"""Process-global AI export job.

The analysis dialog is page-bound, but the request and its result must survive
an Android activity recreation. This module owns the task and stores the
result in the process-global observable state; a new page can reopen it.
"""

from __future__ import annotations

import asyncio
import logging

from core.state import state
from services.ai_analysis import analyse_with_fallback
from services.job_registry import registry
from services.notification_service import center
from services.ui_binding import binding

logger = logging.getLogger("ai_job")

_task: asyncio.Task | None = None


def running() -> bool:
    return bool(state.ai_job_running)


def start(
    *,
    markdown: str,
    candidates: list[str],
    base_url: str,
    username: str,
    refresh=None,
    on_attempt=None,
) -> bool:
    """Start the one AI export; False when a job is already running."""
    global _task
    if state.ai_job_running:
        return False
    if registry.begin("ai", username, None) is None:
        return False
    state.ai_job_running = True
    state.ai_job_result = None
    state.ai_job_served = ""
    state.ai_job_error = None
    state.ai_job_username = username
    state.pending_ai_result = False
    state.ai_job_version += 1
    _task = asyncio.create_task(
        _run(
            markdown=markdown,
            candidates=candidates,
            base_url=base_url,
            username=username,
            refresh=refresh,
            on_attempt=on_attempt,
        )
    )
    registry.attach_task("ai", _task)
    _task.add_done_callback(lambda finished: registry.finish("ai", task=finished))
    center.job_started("ai", username)
    return True


async def wait() -> tuple[str | None, str]:
    """Wait for the active job, then return (result, served model)."""
    while state.ai_job_running:
        await asyncio.sleep(0.2)
    return state.ai_job_result, state.ai_job_served


async def _run(
    *,
    markdown: str,
    candidates: list[str],
    base_url: str,
    username: str,
    refresh=None,
    on_attempt=None,
) -> None:
    ok = False
    detail = ""
    try:
        text, served = await analyse_with_fallback(
            markdown,
            candidates,
            base_url,
            on_attempt=on_attempt,
            refresh=refresh,
        )
        state.ai_job_result = text
        state.ai_job_served = served
        state.pending_ai_result = True
        ok = True
        detail = f"Analysed by {served}"
    except asyncio.CancelledError:
        state.ai_job_error = "AI analysis cancelled"
        detail = "AI analysis cancelled"
        raise
    except Exception as exc:
        state.ai_job_error = str(exc)
        state.pending_ai_result = True
        detail = str(exc)[:300]
        logger.warning("AI analysis failed: %s", exc)
    finally:
        # This task may belong to a page Android has already destroyed. The
        # observable writes above carried that dead page's context, so finish
        # the job through the CURRENT binding: the version bump then schedules
        # AppShell's pending-result effect on the live page, not the old one.
        def _finish() -> None:
            state.ai_job_running = False
            state.ai_job_version += 1

        binding.apply(_finish)
        registry.finish("ai", task=asyncio.current_task())
        await center.finish(
            "ai",
            username,
            ok=ok,
            title="AI analysis ready" if ok else "AI analysis failed",
            body=detail,
        )
