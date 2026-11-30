"""AI analysis dialog: spinner first, Markdown result, save/copy actions."""

from __future__ import annotations

import asyncio

import flet as ft

import services.ai_job as ai_job_module
from components.ai_analysis_dialog import (
    show_ai_analysis_dialog,
    show_ai_result_dialog,
)
from core.state import state
from tests.flet_tree import walk


class _Platform:
    def is_mobile(self):
        return False


class _Page:
    def __init__(self):
        self.platform = _Platform()
        self.dialogs = []
        self.task = None
        self.updates = 0

    def show_dialog(self, dialog):
        self.dialogs.append(dialog)

    def pop_dialog(self):
        if self.dialogs:
            self.dialogs.pop()

    def update(self):
        self.updates += 1

    def run_task(self, fn):
        self.task = asyncio.create_task(fn())
        return self.task


def test_dialog_shows_markdown_after_analysis(monkeypatch):
    async def fake(markdown, candidates, base_url, on_attempt=None, refresh=None):
        if on_attempt:
            on_attempt(candidates[0])
        return "# Investigation Summary\n\nName: Jane", candidates[0]

    monkeypatch.setattr(ai_job_module, "analyse_with_fallback", fake)

    async def scenario():
        page = _Page()
        show_ai_analysis_dialog(
            page,
            markdown="report",
            candidates=["fast-high"],
            base_url="http://127.0.0.1:8082/v1",
            username="jane",
        )
        assert page.dialogs, "dialog opens immediately"
        assert page.task is not None
        await page.task
        return page

    page = asyncio.run(scenario())
    dlg = page.dialogs[-1]
    markdown = [node for node in walk(dlg) if isinstance(node, ft.Markdown)]
    assert markdown and "Investigation Summary" in markdown[0].value
    labels = []
    for action in dlg.actions:
        content = getattr(action, "content", None)
        if isinstance(content, ft.Text):
            labels.append(content.value)
        elif isinstance(content, str):
            labels.append(content)
    assert "Save .md" in labels


def test_dialog_background_reopens_with_the_result(monkeypatch):
    async def fake(markdown, candidates, base_url, on_attempt=None, refresh=None):
        await asyncio.sleep(0.02)
        return "# Investigation Summary\n\nName: Jane", candidates[0]

    monkeypatch.setattr(ai_job_module, "analyse_with_fallback", fake)

    async def scenario():
        page = _Page()
        show_ai_analysis_dialog(
            page,
            markdown="report",
            candidates=["fast-high"],
            base_url="http://127.0.0.1:8082/v1",
            username="jane",
        )
        background = next(
            action
            for action in page.dialogs[-1].actions
            if isinstance(action, ft.TextButton)
            and (
                action.content == "Run in background"
                if isinstance(action.content, str)
                else getattr(action.content, "value", None) == "Run in background"
            )
        )
        background.on_click(None)
        assert page.dialogs == []
        await page.task
        assert state.pending_ai_result is True
        assert state.ai_job_result
        # AppShell calls this on the current/new page.
        assert show_ai_result_dialog(page) is True
        assert page.dialogs, "result dialog reopens after the background run"
        return page

    page = asyncio.run(scenario())
    markdown = [
        node
        for dlg in page.dialogs
        for node in walk(dlg)
        if isinstance(node, ft.Markdown)
    ]
    assert markdown and "Investigation Summary" in markdown[0].value


def test_dialog_surfaces_failure_with_retry(monkeypatch):
    async def failing(markdown, candidates, base_url, on_attempt=None, refresh=None):
        raise RuntimeError("No model answered")

    monkeypatch.setattr(ai_job_module, "analyse_with_fallback", failing)

    async def scenario():
        page = _Page()
        show_ai_analysis_dialog(
            page,
            markdown="report",
            candidates=["fast-high"],
            base_url="http://127.0.0.1:8082/v1",
            username="jane",
        )
        await page.task
        return page

    page = asyncio.run(scenario())
    dlg = page.dialogs[-1]
    texts = [
        c.value
        for c in dlg.content.content.controls
        if isinstance(c, ft.Text) and c.value
    ]
    assert any("No model answered" in value for value in texts)
    assert any(
        isinstance(action, ft.TextButton)
        and (
            action.content == "Retry"
            if isinstance(action.content, str)
            else getattr(action.content, "value", None) == "Retry"
        )
        for action in dlg.actions
    )
