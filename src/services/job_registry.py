"""Process-global ownership for the independent scan engines.

Flet creates a new ``Page`` when Android recreates the activity. The scan
tasks, their engines and their progress live on the process loop, not on the
page, so the registry keeps the one authoritative handle per mode. A new
controller reuses these engines and can cancel work started by the previous
controller; nothing page-bound is stored here.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

MODES = ("username", "email", "phone", "ai")


@dataclass
class Job:
    mode: str
    target: str
    engine: Any = None
    task: asyncio.Task | None = None
    started: float = 0.0
    status: str = "running"
    extra: dict = field(default_factory=dict)
    job_id: str = field(default_factory=lambda: uuid.uuid4().hex)


class JobRegistry:
    """One live job per mode, plus the process-wide engine instances."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, Job] = {}
        self._sherlock: Any | None = None
        self._email: Any | None = None
        self._phone: Any | None = None
        self._enrich: Any | None = None

    # --- engines ------------------------------------------------------
    def sherlock_service(self):
        with self._lock:
            if self._sherlock is None:
                from services.sherlock_service import SherlockService

                self._sherlock = SherlockService()
            return self._sherlock

    def email_service(self):
        with self._lock:
            if self._email is None:
                from services.email_service import EmailService

                self._email = EmailService()
            return self._email

    def phone_service(self):
        with self._lock:
            if self._phone is None:
                from services.phone_service import PhoneService

                self._phone = PhoneService()
            return self._phone

    def enrich_service(self):
        with self._lock:
            if self._enrich is None:
                from services.enrich_service import EnrichService

                self._enrich = EnrichService()
            return self._enrich

    # --- jobs ---------------------------------------------------------
    def get(self, mode: str) -> Job | None:
        with self._lock:
            job = self._jobs.get(mode)
            if job is None:
                return None
            if job.status != "running":
                return None
            return job

    def active(self) -> list[Job]:
        with self._lock:
            return [job for job in self._jobs.values() if job.status == "running"]

    def active_count(self) -> int:
        return len(self.active())

    def begin(self, mode: str, target: str, engine: Any) -> Job | None:
        """Start a job, or return None when that mode is already running."""
        with self._lock:
            current = self._jobs.get(mode)
            if current is not None and current.status == "running":
                return None
            import time

            job = Job(
                mode=mode,
                target=target,
                engine=engine,
                started=time.monotonic(),
            )
            self._jobs[mode] = job
            return job

    def attach_task(self, mode: str, task: asyncio.Task | None) -> None:
        with self._lock:
            job = self._jobs.get(mode)
            if job is not None and job.status == "running":
                job.task = task

    def finish(
        self,
        mode: str,
        status: str = "done",
        *,
        task: asyncio.Task | None = None,
    ) -> None:
        """Clear a job only if it still belongs to the finishing task."""
        with self._lock:
            job = self._jobs.get(mode)
            if job is None:
                return
            if task is not None and job.task is not task:
                return
            job.status = status
            job.task = None

    def cancel(self, mode: str) -> bool:
        """Cancel one mode's task and engine without touching the other mode."""
        with self._lock:
            job = self._jobs.get(mode)
            if job is None or job.status != "running":
                return False
            job.status = "cancelled"
            task = job.task
            engine = job.engine
        if engine is not None and hasattr(engine, "cancel"):
            try:
                engine.cancel()
            except Exception as exc:
                logger.debug("engine cancel(%s) failed: %s", mode, exc)
        if task is not None and not task.done():
            try:
                current = asyncio.current_task()
            except RuntimeError:
                current = None
            if task is not current:
                task.cancel()

        # The notification Cancel action can arrive with no controller in
        # the tap handler; keep the process-global UI flags truthful.
        from core.state import state

        if mode == "username":
            state.username_searching = False
            progress = state.username_progress
        elif mode == "email":
            state.email_searching = False
            progress = state.email_progress
        elif mode == "phone":
            state.phone_searching = False
            progress = state.phone_progress
        else:
            state.ai_job_running = False
            progress = None
        state.is_searching = bool(
            state.username_searching
            or state.email_searching
            or state.phone_searching
        )
        if progress is not None:
            if hasattr(progress, "is_running"):
                progress.is_running = False
            if hasattr(progress, "is_cancelled"):
                progress.is_cancelled = True
        try:
            from services.ui_binding import binding

            binding.notify()
        except Exception:
            pass
        return True

    def task_for(self, mode: str) -> asyncio.Task | None:
        with self._lock:
            job = self._jobs.get(mode)
            if job is None or job.status != "running":
                return None
            return job.task

    def current_id(self, mode: str) -> str | None:
        with self._lock:
            job = self._jobs.get(mode)
            if job is None or job.status != "running":
                return None
            return job.job_id

    def reset_for_tests(self) -> None:
        with self._lock:
            for job in self._jobs.values():
                if job.task is not None and not job.task.done():
                    job.task.cancel()
            self._jobs.clear()
            self._sherlock = None
            self._email = None
            self._phone = None
            self._enrich = None


registry = JobRegistry()

__all__ = ["Job", "JobRegistry", "registry"]
