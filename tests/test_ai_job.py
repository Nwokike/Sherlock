"""Process-global AI export: result survives and the job is single-flight."""

from __future__ import annotations

import asyncio

import services.ai_job as ai_job
from core.state import state


def test_ai_job_stores_the_result_and_allows_a_second_run(monkeypatch):
    async def fake(markdown, candidates, base_url, on_attempt=None, refresh=None):
        if on_attempt:
            on_attempt(candidates[0])
        await asyncio.sleep(0)
        return "# Summary", candidates[0]

    monkeypatch.setattr(ai_job, "analyse_with_fallback", fake)

    async def scenario():
        assert (
            ai_job.start(
                markdown="report",
                candidates=["m1"],
                base_url="http://x/v1",
                username="alice",
            )
            is True
        )
        # A second start while running attaches instead of duplicating.
        assert (
            ai_job.start(
                markdown="report",
                candidates=["m1"],
                base_url="http://x/v1",
                username="alice",
            )
            is False
        )
        text, served = await ai_job.wait()
        assert (text, served) == ("# Summary", "m1")
        assert state.pending_ai_result is True
        assert state.ai_job_result == "# Summary"
        assert state.ai_job_running is False

        assert (
            ai_job.start(
                markdown="report",
                candidates=["m2"],
                base_url="http://x/v1",
                username="alice",
            )
            is True
        )
        await ai_job.wait()

    asyncio.run(scenario())


def test_ai_job_surfaces_an_error(monkeypatch):
    async def failing(markdown, candidates, base_url, on_attempt=None, refresh=None):
        raise RuntimeError("No model answered")

    monkeypatch.setattr(ai_job, "analyse_with_fallback", failing)

    async def scenario():
        ai_job.start(
            markdown="report",
            candidates=["m1"],
            base_url="http://x/v1",
            username="alice",
        )
        text, _served = await ai_job.wait()
        assert text is None
        assert state.ai_job_error == "No model answered"
        assert state.pending_ai_result is True

    asyncio.run(scenario())
