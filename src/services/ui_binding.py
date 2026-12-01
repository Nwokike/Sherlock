"""Page-scoped UI binding for process-global scan progress.

Flet destroys the old Page when Android recreates the activity. A scan task
survives on the process loop, but state writes made from that task carry the
old page's context; Flet then schedules component updates on the dead session,
so the new page only repaints when the user navigates.

Every process-global job therefore publishes through the *current* binding.
The binding runs the bump on the current page's task (which sets the current
page context), so the new page's components schedule correctly. On reattach it
bumps immediately so the live snapshot appears without waiting.
"""

from __future__ import annotations

import logging

logger = logging.getLogger("ui_binding")


class UiBinding:
    def __init__(self) -> None:
        self._page = None
        self._generation = 0

    def attach(self, page) -> None:
        self._generation += 1
        self._page = page
        generation = self._generation
        try:
            page.run_task(self._bump, generation)
        except Exception as exc:
            logger.debug("UI binding attach failed: %s", exc)

    def detach(self, page=None) -> None:
        """Drop this page, unless a newer page already owns the binding.

        Android can deliver the old page's on_close after a recreated page
        has attached. An unconditional detach would then null the *new*
        binding and freeze its repaints until the next activity cycle.
        """
        if page is not None and page is not self._page:
            return
        self._generation += 1
        self._page = None

    def apply(self, fn) -> None:
        """Run a state mutation under the *current* page's context.

        Observable writes schedule component updates on the page context that
        was active when they ran. A process-global job finishing after the
        activity was recreated still carries the old page's context, so its
        writes would schedule on the dead session. Running the mutation through
        the current page's task fixes the scheduling source itself, not just
        the progress bump.
        """
        page = self._page
        if page is None:
            fn()
            self.notify()
            return

        async def _run():
            fn()
            # A reattach may have landed before this task ran; resolve the
            # page again so the new session repaints from the new state.
            self.notify()

        try:
            page.run_task(_run)
        except Exception as exc:
            logger.debug("UI binding apply failed: %s", exc)
            fn()
            self.notify()

    def notify(self) -> None:
        """Schedule a render under the current page's context."""
        page = self._page
        generation = self._generation
        if page is None:
            from core.state import state

            state.progress_version += 1
            return
        try:
            page.run_task(self._bump, generation)
        except Exception as exc:
            logger.debug("UI binding notify failed: %s", exc)

    async def _bump(self, generation: int) -> None:
        if generation != self._generation:
            return
        from core.state import state

        state.progress_version += 1


binding = UiBinding()

__all__ = ["UiBinding", "binding"]
