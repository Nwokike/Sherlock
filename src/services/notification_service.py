"""Android foreground service, notifications and screen wake lock for scans.

The service object is page-bound (flet-notifications methods use the live
Flet session), while the notifications *center* is process-global: a scan
started by an old page keeps publishing through whichever page is current,
and a recreated page re-syncs the same foreground notification.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from urllib.parse import parse_qs, quote, urlparse

import flet as ft

from core.constants import APP_NAME
from services.job_registry import registry

logger = logging.getLogger("notifications")

FGS_ID = 1
DONE_ID = 2
FAILED_ID = 15
# One result slot per job kind, so two completions do not overwrite each other.
DONE_IDS = {"username": DONE_ID, "email": 3, "ai": 4, "phone": 5}
FAILED_IDS = {"username": 12, "email": 13, "ai": 14, "phone": 16}
# Separate progress notifications so two concurrent scans stack instead of
# overwriting one FGS notification.
PROGRESS_IDS = {"username": 101, "email": 102, "ai": 103, "phone": 104}
CHANNEL_ID = "sherlock_jobs"
CHANNEL_NAME = "Background scans"
ICON = "ic_stat_sherlock"
PREFIX = "sherlock://results"

try:
    import flet_notifications as ftn
except ImportError:  # desktop/test installs without the plugin
    ftn = None

# Partial CPU wake lock, process-global: it must outlive the page that started
# the scan and be released by the job that ends it (process death releases it).
_cpu_lock = None
_cpu_warned = False
_cpu_renew_task: asyncio.Task | None = None
_CPU_LOCK_TIMEOUT_MS = 30 * 60 * 1000
_CPU_LOCK_RENEW_S = 20 * 60


def _android_activity():
    """The running Android activity, using the Flet/Kivy class fallbacks."""
    try:
        from jnius import autoclass
    except Exception:
        return None
    for cls_name in (
        os.getenv("MAIN_ACTIVITY_HOST_CLASS_NAME"),
        "com.flet.serious_python_android.PythonActivity",
        "com.flet.serious_python_android.MainActivity",
        "ng.kiri.sherlock.MainActivity",
        "net.flet.MainActivity",
        "com.flet.flet_android.MainActivity",
        "org.kivy.android.PythonActivity",
    ):
        if not cls_name:
            continue
        try:
            host = autoclass(cls_name)
            activity = getattr(host, "mActivity", None) or getattr(
                host, "mCurrentActivity", None
            )
            if activity is not None:
                return activity
        except Exception:
            continue
    return None


def _android_app():
    """Application context, usable after the activity is detached."""
    activity = _android_activity()
    if activity is not None:
        try:
            return activity.getApplicationContext()
        except Exception:
            pass
    try:
        from jnius import autoclass

        return autoclass("android.app.ActivityThread").currentApplication()
    except Exception:
        return None


def _on_android() -> bool:
    try:
        from flet import context

        return context.page.platform in (
            ft.PagePlatform.ANDROID,
            ft.PagePlatform.ANDROID_TV,
        )
    except Exception:
        return False


def _acquire_cpu_lock() -> None:
    global _cpu_lock, _cpu_warned, _cpu_renew_task
    if _cpu_lock is not None:
        return
    app = _android_app()
    if app is None:
        if _on_android() and not _cpu_warned:
            _cpu_warned = True
            logger.warning(
                "Partial CPU wake lock unavailable: no Android application context"
            )
        return
    renewable = False
    try:
        from jnius import autoclass

        power = app.getSystemService("power")
        manager = autoclass("android.os.PowerManager")
        lock = power.newWakeLock(
            manager.PARTIAL_WAKE_LOCK, "sherlock:scan"
        )
        # Non-reference-counted so the renewal coroutine can re-arm the same
        # 30-minute timeout without leaking an extra held reference.
        try:
            lock.setReferenceCounted(False)
            renewable = True
        except Exception:
            pass
        lock.acquire(_CPU_LOCK_TIMEOUT_MS)
        _cpu_lock = lock
        logger.info("Partial CPU wake lock acquired")
        if renewable:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            _cpu_renew_task = loop.create_task(_renew_cpu_lock())
    except Exception as exc:
        if not _cpu_warned:
            _cpu_warned = True
            logger.warning("Partial CPU wake lock unavailable: %s", exc)


async def _renew_cpu_lock() -> None:
    """Re-arm the timeout so scans longer than 30 minutes keep the CPU lock."""
    while True:
        await asyncio.sleep(_CPU_LOCK_RENEW_S)
        lock = _cpu_lock
        if lock is None:
            return
        try:
            lock.acquire(_CPU_LOCK_TIMEOUT_MS)
            logger.debug("Partial CPU wake lock renewed")
        except Exception as exc:
            logger.debug("Partial CPU wake lock renewal failed: %s", exc)


def _release_cpu_lock() -> None:
    global _cpu_lock, _cpu_renew_task
    renew, _cpu_renew_task = _cpu_renew_task, None
    if renew is not None and not renew.done():
        renew.cancel()
    lock, _cpu_lock = _cpu_lock, None
    if lock is None:
        return
    try:
        lock.release()
        logger.info("Partial CPU wake lock released")
    except Exception as exc:
        logger.debug("Partial CPU wake lock release failed: %s", exc)


def _native_cancel_notification(*notification_ids: int) -> bool:
    """Cancel notification IDs directly, even with no live Flet session.

    On activity destruction the Dart bridge can already be gone, so the
    plugin's `cancel()` never reaches Android. The per-mode progress rows
    would otherwise survive as dead, unresponsive notifications next to the
    static background summary.
    """
    context = _android_app()
    if context is None:
        return False
    try:
        manager = context.getSystemService("notification")
        for notification_id in notification_ids:
            manager.cancel(int(notification_id))
        logger.info(
            "Cancelled notifications natively: %s",
            ", ".join(str(i) for i in notification_ids),
        )
        return True
    except Exception as exc:
        logger.debug("Native notification cancel failed: %s", exc)
        return False


def _native_stop_foreground() -> bool:
    """Best-effort native stop when no Flet page can issue the plugin call."""
    context = _android_app()
    if context is None:
        return False
    try:
        from jnius import autoclass

        service_cls = autoclass(
            "com.dexterous.flutterlocalnotifications.ForegroundService"
        )
        intent = autoclass("android.content.Intent")(context, service_cls)
        context.stopService(intent)
        manager = context.getSystemService("notification")
        manager.cancel(FGS_ID)
        logger.info("FGS stopped natively (no live page)")
        return True
    except Exception as exc:
        logger.debug("Native FGS stop unavailable: %s", exc)
        return False


def intent_for(mode: str, target: str) -> str:
    if mode == "ai":
        return f"sherlock://ai?target={quote(target, safe='')}"
    return (
        f"{PREFIX}?mode={quote(mode, safe='')}"
        f"&target={quote(target, safe='')}"
    )


def parse_intent(payload: str | None) -> tuple[str, str] | None:
    if not payload:
        return None
    try:
        parsed = urlparse(payload)
        if parsed.scheme != "sherlock":
            return None
        query = parse_qs(parsed.query)
        target = (query.get("target") or [""])[0]
        if parsed.netloc == "ai" and target:
            return "ai", target
        if parsed.netloc != "results":
            return None
        mode = (query.get("mode") or [""])[0]
        if mode in ("username", "email", "phone") and target:
            return mode, target
    except Exception:
        pass
    return None


class NotificationService:
    """One page's Notifications + Wakelock instances."""

    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self.notifications = None
        self.wakelock: ft.Wakelock | None = None
        self._fgs_running: bool | None = None
        self._signature: tuple | None = None
        self._permission_checked = False
        self._wakelock_on = False
        self._generation = 0
        try:
            self.wakelock = ft.Wakelock()
            if self.wakelock not in page.services:
                page.services.append(self.wakelock)
        except Exception as exc:
            logger.debug("wakelock unavailable: %s", exc)
        if ftn is None:
            return
        try:
            self.notifications = ftn.Notifications(
                android_default_icon=ICON,
                on_tap=self._on_tap,
                on_action=self._on_action,
            )
            if self.notifications not in page.services:
                page.services.append(self.notifications)
        except Exception as exc:
            logger.warning("notification service unavailable: %s", exc)
            self.notifications = None

    # --- permission ---------------------------------------------------
    def _is_android(self) -> bool:
        try:
            return self.page.platform in (
                ft.PagePlatform.ANDROID,
                ft.PagePlatform.ANDROID_TV,
            )
        except Exception:
            return False

    async def request_permission(self) -> bool:
        if self.notifications is None:
            return False
        from core.state import state

        if await self.notifications_enabled():
            state.notifications_enabled = True
            self._permission_checked = True
            return True
        try:
            granted = bool(await self.notifications.request_permissions())
        except Exception as exc:
            logger.debug("notification permission request failed: %s", exc)
            return False
        self._permission_checked = True
        state.notifications_enabled = granted
        return granted

    async def notifications_enabled(self) -> bool:
        if self.notifications is None:
            return False
        try:
            return bool(await self.notifications.are_notifications_enabled())
        except Exception:
            return False

    async def open_settings(self) -> None:
        if self.notifications is None:
            return
        try:
            await self.notifications.open_settings()
        except Exception as exc:
            logger.debug("notification settings unavailable: %s", exc)

    # --- wake lock ----------------------------------------------------
    async def set_wakelock(self, on: bool) -> None:
        if self.wakelock is None or on == self._wakelock_on:
            return
        try:
            await asyncio.wait_for(
                self.wakelock.enable() if on else self.wakelock.disable(), 5.0
            )
            self._wakelock_on = on
        except Exception as exc:
            logger.debug("wakelock set(%s) failed: %s", on, exc)

    # --- foreground service ------------------------------------------
    @staticmethod
    def _no_clear_flag():
        """Android flag that keeps this notification through 'Clear all'."""
        flag = getattr(ftn, "AndroidFlag", None)
        return getattr(flag, "NO_CLEAR", None)

    def _options(self, progress=None):
        assert ftn is not None
        return ftn.NotificationOptions(
            android=ftn.AndroidOptions(
                channel=ftn.NotificationChannel(
                    id=CHANNEL_ID,
                    name=CHANNEL_NAME,
                    importance=ftn.AndroidImportance.LOW,
                    play_sound=False,
                    enable_vibration=False,
                ),
                ongoing=True,
                auto_cancel=False,
                additional_flags=self._no_clear_flag(),
                silent=True,
                only_alert_once=True,
                progress=progress,
            )
        )

    def _progress(self, checked: int, total: int):
        assert ftn is not None
        if total <= 0:
            return ftn.AndroidProgress(indeterminate=True)
        value = max(0, min(int(checked), int(total)))
        return ftn.AndroidProgress(value=value, max=int(total))

    async def update(
        self, body: str, checked: int, total: int, mode: str, target: str
    ) -> None:
        """Update the foreground-service notification itself."""
        if self.notifications is None or not self._is_android():
            return
        signature = (mode, target, body, checked, total)
        if self._fgs_running is True and signature == self._signature:
            return
        generation = self._generation
        assert ftn is not None
        if not self._permission_checked:
            await self.request_permission()
        actions = (
            []
            if mode == "ai"
            else [ftn.NotificationAction(id="cancel", title="Cancel")]
        )
        args = {
            "id": FGS_ID,
            "title": APP_NAME,
            "body": body,
            "payload": intent_for(mode, target),
            "start_type": ftn.AndroidServiceStartType.STICKY,
            "service_types": [ftn.AndroidForegroundServiceType.DATA_SYNC],
            "actions": actions or None,
            "options": self._options(self._progress(checked, total)),
        }
        try:
            await asyncio.wait_for(
                self.notifications.start_foreground_service(**args), 5.0
            )
            self._fgs_running = True
            self._signature = signature
            if generation != self._generation:
                # A stop landed while the bridge call was in flight.
                await asyncio.wait_for(
                    self.notifications.stop_foreground_service(), 5.0
                )
                self._fgs_running = False
                self._signature = None
        except Exception as exc:
            self._signature = None
            logger.warning("FGS update failed: %s", exc)

    async def show_progress(
        self, mode: str, target: str, body: str, checked: int, total: int
    ) -> None:
        """Separate progress notification per mode, so two scans stack."""
        if self.notifications is None or not self._is_android():
            return
        assert ftn is not None
        actions = (
            []
            if mode == "ai"
            else [ftn.NotificationAction(id="cancel", title="Cancel")]
        )
        try:
            await asyncio.wait_for(
                self.notifications.show(
                    PROGRESS_IDS[mode],
                    title=APP_NAME,
                    body=body,
                    payload=intent_for(mode, target),
                    actions=actions or None,
                    options=ftn.NotificationOptions(
                        android=ftn.AndroidOptions(
                            channel=ftn.NotificationChannel(
                                id=CHANNEL_ID,
                                name=CHANNEL_NAME,
                                importance=ftn.AndroidImportance.LOW,
                                play_sound=False,
                                enable_vibration=False,
                            ),
                            progress=self._progress(checked, total),
                            ongoing=True,
                            only_alert_once=True,
                            auto_cancel=False,
                            additional_flags=self._no_clear_flag(),
                        )
                    ),
                ),
                5.0,
            )
        except Exception as exc:
            logger.debug("progress notification failed: %s", exc)

    async def cancel_progress(self, mode: str) -> None:
        if self.notifications is None or not self._is_android():
            return
        try:
            await asyncio.wait_for(
                self.notifications.cancel(PROGRESS_IDS[mode]), 5.0
            )
        except Exception as exc:
            logger.debug("progress notification cancel failed: %s", exc)
            if self._is_android():
                _native_cancel_notification(PROGRESS_IDS[mode])

    async def show_summary(
        self, count: int, mode: str | None = None, target: str = ""
    ) -> None:
        """One FGS notification summarising concurrent work."""
        if self.notifications is None or not self._is_android():
            return
        assert ftn is not None
        body = (
            f"{count} scans running · open to view progress"
            if count > 1
            else "Scanning · open to view progress"
        )
        payload = intent_for(mode, target) if mode and target else "sherlock://status"
        actions = None
        if count > 1:
            actions = [
                ftn.NotificationAction(id="cancel_all", title="Cancel all")
            ]
        elif mode in ("username", "email", "phone"):
            actions = [ftn.NotificationAction(id="cancel", title="Cancel")]
        try:
            await asyncio.wait_for(
                self.notifications.start_foreground_service(
                    id=FGS_ID,
                    title=APP_NAME,
                    body=body,
                    payload=payload,
                    actions=actions,
                    start_type=ftn.AndroidServiceStartType.STICKY,
                    service_types=[ftn.AndroidForegroundServiceType.DATA_SYNC],
                    options=self._options(),
                ),
                5.0,
            )
            self._fgs_running = True
            self._signature = None
        except Exception as exc:
            logger.debug("summary notification failed: %s", exc)

    async def stop(self) -> None:
        self._generation += 1
        await self.set_wakelock(False)
        for mode in PROGRESS_IDS:
            await self.cancel_progress(mode)
        if self.notifications is None or not self._is_android():
            return
        if self._fgs_running is False:
            return
        try:
            await asyncio.wait_for(self.notifications.stop_foreground_service(), 5.0)
            self._fgs_running = False
            self._signature = None
            logger.info("FGS stopped")
        except Exception as exc:
            logger.debug("FGS stop failed: %s", exc)
            # A destroyed activity leaves the plugin without a live session.
            # Stop the same service natively so a finished job cannot leave a
            # foreground notification behind.
            if self._is_android() and _native_stop_foreground():
                self._fgs_running = False
                self._signature = None

    async def notify_done(
        self, *, ok: bool, title: str, body: str, mode: str, target: str
    ) -> None:
        if self.notifications is None or not self._is_android():
            return
        assert ftn is not None
        notification_id = (
            DONE_IDS if ok else FAILED_IDS
        ).get(mode, DONE_ID if ok else FAILED_ID)
        try:
            await asyncio.wait_for(
                self.notifications.show(
                    notification_id,
                    title=title,
                    body=body,
                    payload=intent_for(mode, target),
                    options=ftn.NotificationOptions(
                        android=ftn.AndroidOptions(
                            channel=ftn.NotificationChannel(
                                id=CHANNEL_ID,
                                name=CHANNEL_NAME,
                                importance=ftn.AndroidImportance.LOW,
                                play_sound=False,
                                enable_vibration=False,
                            ),
                            auto_cancel=True,
                        )
                    ),
                ),
                5.0,
            )
        except Exception as exc:
            logger.debug("completion notification failed: %s", exc)

    async def cancel_notification(self, notification_id: int) -> None:
        if self.notifications is None:
            return
        try:
            await asyncio.wait_for(
                self.notifications.cancel(notification_id), 5.0
            )
        except Exception:
            pass

    # --- events -------------------------------------------------------
    def _on_tap(self, e) -> None:
        center.on_tap(getattr(e, "payload", None))

    def _on_action(self, e) -> None:
        center.on_action(
            getattr(e, "action_id", ""),
            getattr(e, "payload", None),
        )


def _job_body(mode: str, target: str, checked: int, total: int, found: int) -> str:
    if mode == "ai":
        return "Analysing the dossier with AI…"
    if mode == "phone":
        if total > 0:
            pct = int(checked / max(total, 1) * 100)
            return (
                f"Scanning {target} · {checked}/{total} checks ({pct}%) · "
                f"{found} registered"
            )
        return f"Scanning {target} · starting…"
    label = f"@{target}" if mode == "username" else target
    if total > 0:
        pct = int(checked / max(total, 1) * 100)
        return f"Scanning {label} · {checked}/{total} ({pct}%) · {found} found"
    return f"Scanning {label} · starting…"


class NotificationCenter:
    """Process-global bridge between scan jobs and the current page."""

    def __init__(self) -> None:
        self._service: NotificationService | None = None
        self._visible = True
        # One timestamp per mode: a shared throttle lets a busy username scan
        # starve the concurrent email scan's notification indefinitely.
        self._last_emit: dict[str, float] = {}
        # Invalidates in-flight update tasks when a job finishes/cancels.
        self._epoch = 0
        # No page can issue bridge calls after the activity is destroyed;
        # ignore stale sync requests until a new page binds.
        self._destroyed = False
        self._activity_task: asyncio.Task | None = None
        # Serializes a progress sync against the static-summary handoff, so a
        # sync already in flight cannot repost numeric progress after it.
        self._sync_lock = asyncio.Lock()

    @property
    def service(self) -> NotificationService | None:
        return self._service

    def bind(self, service: NotificationService) -> None:
        self._epoch += 1
        self._service = service
        self._destroyed = False
        self._last_emit.clear()
        try:
            service.page.run_task(self._after_bind)
        except Exception as exc:
            logger.debug("notification bind sync failed: %s", exc)

    async def _after_bind(self) -> None:
        if self._service is None:
            return
        active = registry.active()
        if not active:
            await self._service.stop()
            _release_cpu_lock()
            return
        _acquire_cpu_lock()
        await self._sync_notifications()

    def detach(self, service: NotificationService) -> None:
        if self._service is service:
            self._service = None

    def activity_destroyed(
        self, service: NotificationService | None = None
    ) -> None:
        """Replace live per-scan notifications with a static summary.

        Called while the page may still be able to issue one last bridge call.
        Once the activity is gone the plugin cannot update anything, so a
        frozen numeric progress would be a lie.

        `service` identifies the caller's page. Android can deliver the old
        page's close/detach after a new page has already bound; without this
        guard the old page would cancel the *new* page's progress and post a
        summary through its own service.
        """
        if service is not None and service is not self._service:
            return
        service = self._service
        if service is None:
            return

        # Drop the dead per-mode progress rows immediately. The Dart bridge is
        # already failing by the time Android destroys the activity, so the
        # plugin call below cannot be relied on for this cleanup.
        if hasattr(service, "_is_android") and service._is_android():
            _native_cancel_notification(*PROGRESS_IDS.values())

        # Invalidate every queued/in-flight progress sync before the summary
        # lands, or a late numeric update can overwrite the static text.
        self._epoch += 1
        epoch = self._epoch
        self._destroyed = True

        async def _run():
            async with self._sync_lock:
                active = registry.active()
                for mode in PROGRESS_IDS:
                    await service.cancel_progress(mode)
                if epoch != self._epoch:
                    return
                if active:
                    await service.show_summary(
                        len(active), active[0].mode, active[0].target
                    )
                else:
                    await service.stop()
                await service.set_wakelock(False)

        try:
            if self._activity_task is not None and not self._activity_task.done():
                self._activity_task.cancel()
            self._activity_task = asyncio.create_task(_run())
        except Exception as exc:
            logger.debug("activity-destroyed notification sync failed: %s", exc)

    async def set_visible(self, visible: bool) -> None:
        self._visible = visible
        if self._service is None:
            return
        await self._service.set_wakelock(visible and registry.active_count() > 0)

    async def ensure_permission(self) -> bool:
        """Ask before every action that starts background work."""
        service = self._service
        if service is None:
            return False
        return await service.request_permission()

    def job_started(self, mode: str, target: str) -> None:
        # Invalidate any still-pending publishes from the previous job.
        self._epoch += 1
        self._destroyed = False
        self._last_emit.pop(mode, None)
        _acquire_cpu_lock()
        self._schedule_sync()

    def job_progress(
        self, mode: str, target: str, checked: int, total: int, found: int
    ) -> None:
        if registry.get(mode) is None:
            return
        if total <= 0:
            return
        now = time.monotonic()
        if now - self._last_emit.get(mode, 0.0) < 1.0:
            return
        self._last_emit[mode] = now
        self._schedule_sync()

    def _schedule_sync(self) -> None:
        if self._service is None or self._destroyed:
            return
        epoch = self._epoch

        async def _run():
            if epoch != self._epoch:
                return
            await self._sync_notifications()

        try:
            asyncio.create_task(_run())
        except Exception as exc:
            logger.debug("notification sync dispatch failed: %s", exc)

    async def _sync_notifications(self) -> None:
        async with self._sync_lock:
            await self._sync_notifications_locked()

    async def _sync_notifications_locked(self) -> None:
        service = self._service
        if service is None or self._destroyed:
            return
        active = registry.active()
        if not active:
            await service.stop()
            return
        await service.set_wakelock(self._visible and registry.active_count() > 0)
        if len(active) == 1:
            for other in PROGRESS_IDS:
                if other != active[0].mode:
                    await service.cancel_progress(other)
            job = active[0]
            progress = _state_progress(job.mode)
            checked, total, found = _counts(progress)
            await service.update(
                _job_body(job.mode, job.target, checked, total, found),
                checked,
                total,
                job.mode,
                job.target,
            )
            return

        await service.show_summary(
            len(active), active[0].mode, active[0].target
        )
        active_modes = {job.mode for job in active}
        for mode in PROGRESS_IDS:
            if mode not in active_modes:
                await service.cancel_progress(mode)
        for job in active:
            progress = _state_progress(job.mode)
            checked, total, found = _counts(progress)
            await service.show_progress(
                job.mode,
                job.target,
                _job_body(job.mode, job.target, checked, total, found),
                checked,
                total,
            )

    async def finish(
        self,
        mode: str,
        target: str,
        *,
        ok: bool,
        title: str,
        body: str,
        notify: bool = True,
    ) -> None:
        # A newer job of the same mode owns the FGS now; never stop it for
        # the old completion (which may have waited up to 5 s).
        if registry.get(mode) is not None:
            return
        self._epoch += 1
        stop_epoch = self._epoch
        service = self._service
        if service is None:
            if not [job for job in registry.active() if job.mode != mode]:
                _release_cpu_lock()
                _native_stop_foreground()
            return
        remaining = [job for job in registry.active() if job.mode != mode]
        if remaining:
            await self._sync_notifications()
            if notify:
                await service.notify_done(
                    ok=ok, title=title, body=body, mode=mode, target=target
                )
            return
        async with self._sync_lock:
            await service.stop()
        if self._epoch != stop_epoch:
            # A new job started while the stop was in flight; its FGS must
            # be re-issued instead of being left stopped.
            if registry.active():
                await self._sync_notifications()
            return
        _release_cpu_lock()
        if notify:
            await service.notify_done(
                ok=ok, title=title, body=body, mode=mode, target=target
            )

    async def cancelled(self, mode: str) -> None:
        if registry.get(mode) is not None:
            return
        self._epoch += 1
        stop_epoch = self._epoch
        service = self._service
        if service is None:
            if not [job for job in registry.active() if job.mode != mode]:
                _release_cpu_lock()
                _native_stop_foreground()
            return
        remaining = [job for job in registry.active() if job.mode != mode]
        if remaining:
            await self._sync_notifications()
            return
        async with self._sync_lock:
            await service.stop()
        if self._epoch != stop_epoch:
            if registry.active():
                await self._sync_notifications()
            return
        _release_cpu_lock()

    def on_tap(self, payload: str | None) -> None:
        parsed = parse_intent(payload)
        if parsed is None:
            return
        # The tap may be delivered by a service bound to a page Android has
        # already replaced. Apply the intent under the CURRENT page so its
        # effect/update is scheduled on the live session.
        from services.ui_binding import binding

        binding.apply(lambda: self._apply_tap(parsed))

    def _apply_tap(self, parsed: tuple[str, str]) -> None:
        mode, target = parsed
        from core.state import state

        if mode == "ai":
            state.pending_ai_result = True
            state.pending_target = target
            state.ui_intent_version += 1
            return
        same_mode = state.search_mode == mode
        state.search_mode = mode
        state.pending_view = "results"
        state.pending_target = target
        # Preserve the tab/filter when returning to the same mode; a different
        # mode starts on Found with no stale filter.
        if not same_mode:
            state.results_tab = 0
            state.results_filter = ""
            state.filter_reset_version += 1
        state.pending_results_tab = min(
            state.results_tab, 2 if mode == "username" else 3
        )
        state.ui_intent_version += 1
        if mode == "username":
            state.current_username = target
            state.search_progress = state.username_progress
        elif mode == "phone":
            state.phone_current = target
            state.search_progress = state.phone_progress
        else:
            state.email_current = target
            state.search_progress = state.email_progress

    def on_action(self, action_id: str, payload: str | None) -> None:
        if action_id == "cancel_all":
            job_ids = {
                mode: registry.current_id(mode)
                for mode in ("username", "email", "phone")
            }
            for mode in ("username", "email", "phone", "ai"):
                registry.cancel(mode)
            try:
                asyncio.create_task(self.cancelled("username"))
                asyncio.create_task(self.cancelled("email"))
                asyncio.create_task(self.cancelled("phone"))
                asyncio.create_task(self.cancelled("ai"))
                for mode, job_id in job_ids.items():
                    if job_id:
                        asyncio.create_task(
                            _clear_job_descriptor(mode, job_id=job_id)
                        )
            except Exception:
                pass
            return
        if action_id != "cancel":
            return
        parsed = parse_intent(payload)
        if parsed is None:
            return
        mode, _target = parsed
        cutoff = time.time()
        job = registry.get(mode)
        job_id = job.job_id if job is not None else None
        if registry.cancel(mode):
            try:
                asyncio.create_task(self.cancelled(mode))
                asyncio.create_task(
                    _clear_job_descriptor(
                        mode, job_id=job_id, before=cutoff
                    )
                )
            except Exception:
                pass


async def _clear_job_descriptor(
    mode: str | None = None,
    *,
    job_id: str | None = None,
    before: float | None = None,
) -> None:
    from services import job_descriptor
    from services.storage_service import get_storage

    try:
        await job_descriptor.clear(
            get_storage(), mode, job_id=job_id, before=before
        )
    except Exception:
        pass


def _state_progress(mode: str):
    from core.state import state

    if mode == "ai":
        return None
    if mode == "phone":
        return state.phone_progress
    return state.email_progress if mode == "email" else state.username_progress


def _counts(progress) -> tuple[int, int, int]:
    if progress is None:
        return 0, 0, 0
    results = getattr(progress, "results", None)
    if results is not None:
        registered = sum(
            1 for item in results if getattr(item, "status", "") == "Claimed"
        )
        return (
            int(getattr(progress, "checked", 0) or 0),
            int(getattr(progress, "total", 0) or 0),
            registered,
        )
    checked = getattr(progress, "checked_modules", 0) or getattr(
        progress, "checked_sites", 0
    )
    total = getattr(progress, "total_modules", 0) or getattr(
        progress, "total_sites", 0
    )
    found = len(getattr(progress, "found", []) or [])
    return checked, total, found


center = NotificationCenter()

__all__ = [
    "CHANNEL_ID",
    "DONE_ID",
    "FAILED_ID",
    "FGS_ID",
    "NotificationCenter",
    "NotificationService",
    "center",
    "intent_for",
    "parse_intent",
]
