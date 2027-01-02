"""AdMob service — native and interstitial ads with UMP consent.

Registration model (verified against the installed Flet 1.2.3 source):
- ``AdPreloader`` and ``ConsentManager`` are ``ft.Service`` objects. They
  self-register with the page's ServiceRegistry at construction time, but ONLY
  when a page context is active (``Service.init()`` suppresses the
  ``RuntimeError`` when ``ft.context.page`` is unset). All construction in this
  module happens inside ``page.run_task`` coroutines or event handlers, both of
  which carry the page context (``run_task`` sets the context var before
  ``run_coroutine_threadsafe``, and the Handle created by
  ``call_soon_threadsafe`` captures the caller's context — verified
  empirically against Python 3.14).
- Flet's session runs ``unregister_services()`` after EVERY event and drops
  any service whose refcount fell to <=3. ``page.services.append(...)`` is
  the documented keep-alive (official flet-ads consent example and
  spaninsight both use it), so the app-lifetime ConsentManager and the
  AdPreloader are appended there.
- Interstitials use flet-ads 1.2's ``AdPreloader`` (``PreloadAdFormat.
  INTERSTITIAL``): the Google Mobile Ads SDK keeps a small buffer of loaded
  ads, replaces shown/expired ones and retries failed requests by itself. This
  replaces the old hand-rolled preload/fresh-instance rotation.

No silent failures: every gate, error, and skip reason is logged (project
policy — we log every error, we never swallow).
"""

from __future__ import annotations

import inspect
import logging
import time
from collections.abc import Callable

import flet as ft

logger = logging.getLogger(__name__)

try:
    import flet_ads as fta

    _HAS_ADS = True
except ImportError:
    _HAS_ADS = False


class AdService:
    """Manages AdMob interstitial ads (via AdPreloader) and UMP consent."""

    # Flip to True ONLY for a local diagnostic build: Google's test units are
    # served to every device, so a filled test ad proves the whole
    # pipeline (build → control → native request) and isolates "no fill" to
    # the production unit / AdMob console side. Never ship with True.
    USE_TEST_IDS = False

    INTERSTITIAL_ID_ANDROID_TEST = "ca-app-pub-3940256099942544/1033173712"
    INTERSTITIAL_ID_ANDROID_PROD = "ca-app-pub-5679949845754640/2758003779"
    # Number of interstitial ads the SDK keeps loaded and ready to show.
    PRELOAD_BUFFER_SIZE = 2
    # Proot parity: one global cooldown for every major action. Class-level so
    # an activity recreation (new AdService) cannot reset the 60 s window.
    INTERSTITIAL_MIN_INTERVAL_SEC = 60.0
    _last_interstitial_at: float | None = None

    def __init__(self, page: ft.Page):
        self.page = page
        self.preloader = None
        self._on_close: Callable | None = None
        self._can_request_ads: bool = True
        self._consent_manager = None
        self._privacy_options_required: bool | None = None
        self._is_shutting_down: bool = False

    @property
    def interstitial_id(self) -> str:
        if self.USE_TEST_IDS:
            return self.INTERSTITIAL_ID_ANDROID_TEST
        return self.INTERSTITIAL_ID_ANDROID_PROD

    def _is_mobile(self) -> bool:
        try:
            return self.page.platform.is_mobile()
        except Exception:
            return False

    # ── Consent Management (UMP) ──────────────────────────────────────────

    async def gather_consent(self):
        """Run UMP consent flow. Only shows UI in regulated regions (EEA/UK)."""
        if not _HAS_ADS:
            logger.debug("AdService: flet_ads not available — ads disabled this build")
            self._can_request_ads = False
            return
        if not self._is_mobile():
            logger.debug("AdService: non-mobile platform — consent flow skipped")
            self._can_request_ads = True
            return
        try:
            self._consent_manager = fta.ConsentManager()
            # Keep-alive: Flet's refcount GC unregisters unreferenced services
            # after every event (page.py ServiceRegistry.unregister_services).
            if self._consent_manager not in self.page.services:
                self.page.services.append(self._consent_manager)
            await self._consent_manager.request_consent_info_update()
            await self._consent_manager.load_and_show_consent_form_if_required()
            self._can_request_ads = await self._consent_manager.can_request_ads()
            try:
                status = (
                    await self._consent_manager.get_privacy_options_requirement_status()
                )
                self._privacy_options_required = (
                    status == fta.PrivacyOptionsRequirementStatus.REQUIRED
                )
                logger.debug(
                    "AdService: consent status=%s can_request_ads=%s",
                    status,
                    self._can_request_ads,
                )
            except Exception as exc:
                logger.warning("AdService: privacy-requirement probe failed: %s", exc)
            if not self._can_request_ads:
                logger.warning(
                    "AdService: UMP says ads cannot be requested — interstitials disabled this session"
                )
        except Exception as e:
            logger.warning(
                "AdService: UMP consent flow failed, defaulting to allow ads: %s", e
            )
            self._can_request_ads = True

    async def show_privacy_options(self) -> str:
        """Open the UMP privacy options form if regulation requires it.

        Returns an honest outcome for the UI to surface — never a silent
        no-op:
        * ``"form_shown"`` — the form opened.
        * ``"not_required"`` — region is unregulated; there is nothing to
          manage, but the user is told exactly that.
        * ``"no_manager"`` — consent service never started (ads unavailable).
        * ``"error:<message>"`` — something failed; details also logged.
        """
        if not self._consent_manager:
            logger.warning(
                "AdService: privacy options requested but consent manager is missing"
            )
            return "no_manager"
        try:
            status = (
                await self._consent_manager.get_privacy_options_requirement_status()
            )
        except Exception as e:
            logger.warning("AdService: privacy options status check failed: %s", e)
            return f"error:{e}"
        if status != fta.PrivacyOptionsRequirementStatus.REQUIRED:
            logger.debug(
                "AdService: privacy options form not required (status=%s)", status
            )
            return "not_required"
        try:
            await self._consent_manager.show_privacy_options_form()
            self._can_request_ads = await self._consent_manager.can_request_ads()
            logger.debug(
                "AdService: privacy options form shown, can_request_ads=%s",
                self._can_request_ads,
            )
            return "form_shown"
        except Exception as e:
            logger.warning("AdService: privacy options form failed to open: %s", e)
            return f"error:{e}"

    # ── Interstitial Ads (flet-ads AdPreloader) ───────────────────────────

    def _on_load_event(self, e) -> None:
        logger.info(
            "AdPreloader: interstitial loaded (response=%s adapter=%s)",
            getattr(e, "response_id", None),
            getattr(e, "adapter", None),
        )

    def _on_error_event(self, e) -> None:
        logger.warning(
            "AdPreloader: interstitial load error — message=%s code=%s domain=%s",
            getattr(e, "message", None) or getattr(e, "data", e),
            getattr(e, "code", None),
            getattr(e, "domain", None),
        )

    async def _on_close_event(self, e) -> None:
        logger.info("AdPreloader: interstitial closed")
        callback = self._on_close
        if not callback:
            return
        try:
            if inspect.iscoroutinefunction(callback):
                await callback()
            else:
                callback()
        except Exception as exc:
            logger.warning("AdService: on_close callback failed: %s", exc)

    def _on_exhausted_event(self, e) -> None:
        logger.info(
            "AdPreloader: interstitial buffer exhausted — waiting for the SDK to refill"
        )

    async def preload_interstitial(self, on_close: Callable | None = None):
        """Start the SDK interstitial preloader (idempotent).

        The first ad loads right away; the SDK keeps ``PRELOAD_BUFFER_SIZE``
        ads buffered and refills/retries on its own.
        """
        self._on_close = on_close
        if self._is_shutting_down:
            logger.debug("AdService: preload skipped — shutting down")
            return
        if not _HAS_ADS or not self._is_mobile():
            logger.debug("AdService: preload skipped — flet_ads missing or non-mobile")
            return
        if not self._can_request_ads:
            logger.debug("AdService: preload skipped — consent gate closed")
            return
        if self.preloader is not None:
            logger.debug("AdService: interstitial preloader already running")
            return
        try:
            preloader = fta.AdPreloader(
                unit_id=self.interstitial_id,
                ad_format=fta.PreloadAdFormat.INTERSTITIAL,
                buffer_size=self.PRELOAD_BUFFER_SIZE,
                on_load=self._on_load_event,
                on_error=self._on_error_event,
                on_close=self._on_close_event,
                on_exhausted=self._on_exhausted_event,
            )
        except Exception as exc:
            logger.warning("AdService: failed to construct AdPreloader: %s", exc)
            return
        self.preloader = preloader
        if preloader not in self.page.services:
            self.page.services.append(preloader)
        logger.info(
            "AdService: interstitial preloader started (unit=%s, buffer=%d)",
            self.interstitial_id,
            self.PRELOAD_BUFFER_SIZE,
        )

    async def show_interstitial(self) -> bool:
        """Show a preloaded interstitial when one is ready. Returns True when a
        show was triggered.

        The SDK preloader keeps ads buffered; if none is ready yet (for
        example right after launch) this returns False without consuming the
        cooldown, and the next major action can show the refilled ad.
        """
        if not _HAS_ADS or not self._is_mobile():
            logger.debug(
                "AdService: interstitial skipped — ads unavailable or non-mobile"
            )
            return False
        if self._is_shutting_down:
            logger.debug("AdService: interstitial skipped — shutting down")
            return False
        if not self._can_request_ads:
            # Same gate as preload: UMP explicitly said ads may not be
            # requested in this session. A fresh fallback instance must not
            # bypass that consent decision.
            logger.debug("AdService: interstitial skipped — consent gate closed")
            return False
        last = type(self)._last_interstitial_at
        if last is not None:
            elapsed = time.monotonic() - last
            if elapsed < self.INTERSTITIAL_MIN_INTERVAL_SEC:
                logger.debug(
                    "AdService: interstitial skipped, %.0fs since the last one "
                    "(min interval %.0fs)",
                    elapsed,
                    self.INTERSTITIAL_MIN_INTERVAL_SEC,
                )
                return False

        if self.preloader is None:
            await self.preload_interstitial(self._on_close)
        preloader = self.preloader
        if preloader is None:
            logger.debug("AdService: interstitial skipped — no preloader available")
            return False

        try:
            available = await preloader.get_available_count()
        except Exception as exc:
            logger.warning("AdService: interstitial availability check failed: %s", exc)
            return False
        if available <= 0:
            logger.debug(
                "AdService: interstitial skipped — no ad ready yet (SDK buffer empty)"
            )
            return False

        try:
            await preloader.show()
        except Exception as exc:
            logger.warning("AdService: interstitial show failed: %s", exc)
            return False
        type(self)._last_interstitial_at = time.monotonic()
        logger.debug(
            "InterstitialAd shown (AdPreloader, %d ready before show)", available
        )
        return True

    async def close(self):
        self._is_shutting_down = True
        preloader = self.preloader
        if preloader is not None:
            self.preloader = None
            _release_service(self.page.services, preloader)
        from components.native_ad import clear_ad_pool

        clear_ad_pool()


def _release_service(services: list, item) -> None:
    """Drop a spent service from the keep-alive list so Flet's service GC can
    unregister it; harmless if it is already gone."""
    try:
        services.remove(item)
    except ValueError:
        pass
