"""AdMob service — banner and interstitial ads with UMP consent.

Registration model (verified against the installed Flet source):
- ``InterstitialAd`` and ``ConsentManager`` are ``ft.Service`` objects.
  They self-register with the page's ServiceRegistry at construction time,
  but ONLY when a page context is active (``Service.init()`` suppresses the
  ``RuntimeError`` when ``ft.context.page`` is unset). All construction in
  this module happens inside ``page.run_task`` coroutines or event handlers,
  both of which carry the page context (``run_task`` sets the context var
  before ``run_coroutine_threadsafe``, and the Handle created by
  ``call_soon_threadsafe`` captures the caller's context — verified
  empirically against Python 3.14).
- Flet's session runs ``unregister_services()`` after EVERY event and drops
  any service whose refcount fell to <=3. ``page.services.append(...)`` is
  the documented keep-alive (official flet-ads consent example and
  spaninsight both use it), so the app-lifetime ConsentManager and the
  in-flight interstitials are appended there and removed once spent.

No silent failures: every gate, error, and skip reason is logged (project
policy — we log every error, we never swallow).
"""

from __future__ import annotations

import asyncio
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
    """Manages AdMob interstitial ads and UMP consent."""

    # Flip to True ONLY for a local diagnostic build: Google's test units are
    # served to every device, so a filled test banner proves the whole
    # pipeline (build → control → native request) and isolates "no fill" to
    # the production unit / AdMob console side. Never ship with True.
    USE_TEST_IDS = False

    INTERSTITIAL_ID_ANDROID_TEST = "ca-app-pub-3940256099942544/1033173712"
    INTERSTITIAL_ID_ANDROID_PROD = "ca-app-pub-5679949845754640/2758003779"
    # Proot parity: one global cooldown for every major action. Class-level so
    # an activity recreation (new AdService) cannot reset the 60 s window.
    INTERSTITIAL_MIN_INTERVAL_SEC = 60.0
    _last_interstitial_at: float | None = None

    def __init__(self, page: ft.Page):
        self.page = page
        self.interstitial = None
        self._shown_interstitial = None
        self._on_close: Callable | None = None
        self._can_request_ads: bool = True
        self._consent_manager = None
        self._privacy_options_required: bool | None = None
        self._is_shutting_down: bool = False
        self._fresh_pending = False
        self._fresh_queued_at = 0.0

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

    # ── Interstitial Ads ──────────────────────────────────────────────────

    async def preload_interstitial(self, on_close: Callable | None = None):
        """Pre-load an interstitial ad for later display."""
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
        try:
            ad = fta.InterstitialAd(
                unit_id=self.interstitial_id,
                on_load=lambda e: logger.info("InterstitialAd loaded"),
                on_error=lambda e: logger.warning(
                    "InterstitialAd load error: %s", getattr(e, "data", e)
                ),
                on_close=self._handle_close,
            )
        except Exception as exc:
            logger.warning("AdService: failed to construct InterstitialAd: %s", exc)
            return
        self.interstitial = ad
        if ad not in self.page.services:
            self.page.services.append(ad)
        logger.info("AdService: interstitial preloaded (unit=%s)", self.interstitial_id)

    async def _handle_close(self, e):
        if self._shown_interstitial is not None:
            _release_service(self.page.services, self._shown_interstitial)
            self._shown_interstitial = None
        if self._on_close:
            if asyncio.iscoroutinefunction(self._on_close):
                await self._on_close()
            else:
                self._on_close()

    async def show_interstitial(self) -> bool:
        """Show an interstitial — preloaded when ready, else a fresh
        self-loading instance (the same proven pattern as spaninsight's
        fallback path). Returns True when a show was triggered."""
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
            logger.debug(
                "AdService: interstitial skipped — consent gate closed"
            )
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
        if self._fresh_pending:
            # A fresh ad shows itself asynchronously. Do not queue another
            # while it is pending; expire the guard if the native load never
            # reports back.
            if time.monotonic() - self._fresh_queued_at < 30.0:
                logger.debug("AdService: fresh interstitial still pending")
                return False
            self._fresh_pending = False
            if self._shown_interstitial is not None:
                _release_service(self.page.services, self._shown_interstitial)
                self._shown_interstitial = None

        if self.interstitial is not None:
            ad_to_show = self.interstitial
            self.interstitial = None
            # Strong ref until on_close: without it Flet's service GC can
            # unregister the ad mid-display (it runs after every UI event).
            self._shown_interstitial = ad_to_show
            try:
                await ad_to_show.show()
                type(self)._last_interstitial_at = time.monotonic()
                logger.debug("InterstitialAd shown (preloaded instance)")
                return True
            except Exception as e:
                logger.warning("AdService: preloaded interstitial show failed: %s", e)
                self._shown_interstitial = None
                _release_service(self.page.services, ad_to_show)
                # The finally block restocks the next preloaded ad; don't also
                # queue a fresh one — one failure must not produce two live
                # ads (back-to-back interstitials for one search).
                return False
            finally:
                if not self._is_shutting_down:
                    await self.preload_interstitial(on_close=self._on_close)

        # Fresh self-loading instance — constructed here so the service
        # registers under the event-handler page context, then shows itself
        # the moment the native side finishes loading (spaninsight pattern).
        try:
            holder: dict = {}

            async def _show(e):
                try:
                    await e.control.show()
                    # Stamp only once the ad actually showed; a failed load
                    # must not consume the 60 s window.
                    type(self)._last_interstitial_at = time.monotonic()
                    logger.debug("InterstitialAd shown (fresh instance)")
                except Exception as exc:
                    type(self)._last_interstitial_at = None
                    logger.warning("Fresh interstitial show failed: %s", exc)
                finally:
                    self._fresh_pending = False

            def _load_failed(e):
                type(self)._last_interstitial_at = None
                self._fresh_pending = False
                failed = holder.get("ad")
                if failed is not None and self._shown_interstitial is failed:
                    self._shown_interstitial = None
                    _release_service(self.page.services, failed)
                logger.warning(
                    "InterstitialAd load error: %s", getattr(e, "data", e)
                )

            ad = fta.InterstitialAd(
                unit_id=self.interstitial_id,
                on_load=lambda e: self.page.run_task(_show, e),
                on_error=_load_failed,
                on_close=self._handle_close,
            )
            holder["ad"] = ad
        except Exception as e:
            logger.warning("AdService: fresh interstitial construction failed: %s", e)
            return False
        self._shown_interstitial = ad
        if ad not in self.page.services:
            self.page.services.append(ad)
        self._fresh_pending = True
        self._fresh_queued_at = time.monotonic()
        logger.info("AdService: fresh interstitial queued — it will show on load")
        return True

    async def close(self):
        self._is_shutting_down = True
        for ad in (self.interstitial, self._shown_interstitial):
            if ad is not None:
                _release_service(self.page.services, ad)
        self.interstitial = None
        self._shown_interstitial = None


def _release_service(services: list, item) -> None:
    """Drop a spent service from the keep-alive list so Flet's service GC can
    unregister it; harmless if it is already gone."""
    try:
        services.remove(item)
    except ValueError:
        pass
