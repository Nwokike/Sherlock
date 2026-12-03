"""Persisted active-job descriptors with serialized writes and clears."""

from __future__ import annotations

import asyncio
import json
import time

from core.constants import STORAGE_ACTIVE_JOB

_lock = asyncio.Lock()


def key_for(mode: str) -> str:
    return f"{STORAGE_ACTIVE_JOB}_{mode}"


async def persist(storage, mode: str, target: str, job_id: str) -> None:
    async with _lock:
        await storage.set(
            key_for(mode),
            json.dumps(
                {
                    "mode": mode,
                    "target": target,
                    "job_id": job_id,
                    "started": time.time(),
                }
            ),
        )


async def clear(
    storage,
    mode: str | None = None,
    *,
    job_id: str | None = None,
    before: float | None = None,
) -> None:
    modes = (mode,) if mode else ("username", "email", "phone")
    async with _lock:
        for item in modes:
            key = key_for(item)
            if job_id is not None:
                raw = await storage.get(key)
                if not raw:
                    continue
                try:
                    stored_id = str(json.loads(raw).get("job_id") or "")
                except Exception:
                    stored_id = ""
                if stored_id != job_id:
                    continue
            elif before is not None:
                raw = await storage.get(key)
                if not raw:
                    continue
                try:
                    started = float(json.loads(raw).get("started", 0))
                except Exception:
                    started = 0.0
                if started > before:
                    continue
            await storage.delete(key)


__all__ = ["clear", "key_for", "persist"]
