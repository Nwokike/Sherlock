"""Tests for the UserScanner-backed email service."""

from __future__ import annotations

import asyncio
import inspect
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _module(slug="github", label=None, category="Dev", *, loud=False):
    from services.user_scanner_email import EmailModule

    return EmailModule(
        slug=slug,
        label=label or slug.capitalize(),
        category=category,
        module=None,
        func=None,
        loud=loud,
        uses_curl=False,
    )


class TestValidateEmail:
    """Email validation (local regex — UserScanner has its own but the app
    contract keeps this helper for early UI rejection)."""

    def test_valid_emails(self):
        from services.email_service import validate_email

        assert validate_email("user@example.com") is True
        assert validate_email("john.doe+tag@domain.co.uk") is True
        assert validate_email("test@sub.domain.org") is True

    def test_invalid_emails(self):
        from services.email_service import validate_email

        assert validate_email("notanemail") is False
        assert validate_email("missing@dot") is False
        assert validate_email("@nodomain.com") is False
        assert validate_email("") is False

    def test_username_is_not_email(self):
        from services.email_service import validate_email

        assert validate_email("johndoe") is False
        assert validate_email("john_doe_123") is False


class TestEmailResult:
    """EmailResult construction."""

    def test_default_values(self):
        from services.email_service import EmailResult

        result = EmailResult(name="github", domain="github.com")
        assert result.name == "github"
        assert result.domain == "github.com"
        assert result.exists is None
        assert result.rate_limit is False
        assert result.email_recovery is None
        assert result.phone_number is None
        assert result.others == {}

    def test_full_construction(self):
        from services.email_service import EmailResult

        result = EmailResult(
            name="google",
            domain="google.com",
            method="register",
            exists=True,
            rate_limit=False,
            email_recovery="u***@gmail.com",
            phone_number="+1***1234",
            others={"FullName": "John Doe"},
        )
        assert result.exists is True
        assert result.email_recovery == "u***@gmail.com"
        assert result.phone_number == "+1***1234"
        assert result.others["FullName"] == "John Doe"


class TestEmailSearchProgress:
    """EmailSearchProgress construction."""

    def test_initial_state(self):
        from services.email_service import EmailSearchProgress

        progress = EmailSearchProgress(email="user@example.com", total_modules=200)
        assert progress.email == "user@example.com"
        assert progress.total_modules == 200
        assert progress.checked_modules == 0
        assert progress.is_running is False
        assert progress.is_cancelled is False
        assert progress.found == []
        assert progress.not_found == []
        assert progress.rate_limited == []
        assert progress.unavailable == []

    def test_progress_has_unavailable_bucket(self):
        from services.email_service import EmailSearchProgress

        progress = EmailSearchProgress(email="a@b.com")
        assert progress.unavailable == []
        assert progress.rate_limited == []


class TestUserScannerIntegration:
    """UserScanner registry guarantees (the port's foundation)."""

    def test_registry_loads_every_installed_validator(self):
        from services import user_scanner_email as us

        total = us.module_count(include_nsfw=True, allow_loud=True)
        assert total >= 200
        names = us.module_names(include_nsfw=True, allow_loud=True)
        assert "github" in names
        assert "womanlog" in names

    def test_service_counts_match_catalog(self):
        from services import user_scanner_email as us
        from services.email_service import EmailService

        service = EmailService()
        assert service.is_available is True
        assert service.total_modules == us.module_count(True, False)
        assert service.loud_count() > 0

    def test_loud_modules_load_only_when_enabled(self):
        from services import user_scanner_email as us

        silent = us.load_modules(include_nsfw=True, allow_loud=False)
        all_checks = us.load_modules(include_nsfw=True, allow_loud=True)
        assert len(silent) == us.module_count(True, False)
        assert len(all_checks) == us.module_count(True, True)
        assert len(all_checks) - len(silent) == us.loud_count()
        assert all(not item.loud for item in silent)

    def test_nsfw_scope_excludes_adult_category(self):
        from services import user_scanner_email as us

        assert "Adult" in us.category_names(True, False)
        assert "Adult" not in us.category_names(False, False)

    def test_invalid_email_rejected_before_scan(self):
        from services.email_service import EmailService

        service = EmailService()
        with pytest.raises(ValueError):
            asyncio.run(
                service.search("not-an-email", on_progress=lambda p: None)
            )


def test_user_scanner_discovery_reads_a_zip_package(tmp_path):
    """Android ships site-packages inside sitepackages.zip, not a directory."""
    import user_scanner

    package_root = Path(user_scanner.__file__).resolve().parent
    archive = tmp_path / "sitepackages.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        for path in package_root.rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                bundle.write(path, path.relative_to(package_root.parent))

    script = f"""
import sys
sys.path.insert(0, {str(archive)!r})
sys.path.insert(0, {str(ROOT / 'src')!r})
import user_scanner
from services import user_scanner_email as us
assert '.zip/' in user_scanner.__file__, user_scanner.__file__
print(us.module_count(True, False))
print(len(us.load_modules(True, False)))
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    expected = str(
        __import__(
            "services.user_scanner_email", fromlist=["module_count"]
        ).module_count(True, False)
    )
    assert result.stdout.splitlines() == [expected, expected]


class TestErrorClassification:
    """Result.reason → rate_limited vs unavailable (taxonomy)."""

    def test_rate_limited_patterns(self):
        from services.email_service import _is_rate_limited

        for msg in (
            "Rate limited (429)",
            "Rate limited, wait for a few minutes",
            "Rate limit exceeded",
            "Caught by WAF or IP Block (403",
            "Cloudflare challenge, cannot be solved without a browser",
            "CAPTCHA detected (IP may be flagged)",
            "CSRF token not found (IP may be flagged)",
            "Your IP has been flagged by mastodon",
            "registration attempt has been blocked",
            "HTTP Error: 429",
            "Blocked by Allen WAF (403",
            "GitHub's signup form is behind a bot challenge",
        ):
            assert _is_rate_limited(msg), msg

    def test_unavailable_patterns_are_not_rate_limits(self):
        from services.email_service import _is_rate_limited

        for msg in (
            "Connection timed out",
            "Connection timed out! maybe region blocks",
            "Server took too long to respond (Read Timeout)",
            "Unexpected response body, report it via GitHub issues",
            "Unexpected response status: 404, report it via GitHub issues",
            "HTTP Error: 404",
            "HTTP Error: 500",
            "Failed to extract CSRF/token",
            "The email is experiencing email delivery issues",
            "",
            None,
        ):
            assert not _is_rate_limited(msg), msg


class TestResultMapping:
    """UserScanner Result → EmailResult bucket mapping."""

    @staticmethod
    def _map(name, r):
        from services.email_service import _map_result

        return _map_result(_module(name), r)

    def test_taken_maps_to_found_with_extra(self):
        from user_scanner.core.result import Result

        r = Result.taken(
            url="https://github.com",
            extra={"login": "octocat", "profile": "https://github.com/octocat"},
            media={"avatar": "https://avatars.example/x.png"},
        )
        out = self._map("github", r)
        assert out.exists is True
        assert out.domain == "github.com"
        assert out.rate_limit is False and out.unavailable is False
        assert out.others["extra"]["login"] == "octocat"
        assert out.others["media"]["avatar"].startswith("https://")
        assert out.others["status"] == "TAKEN"

    def test_available_maps_to_not_found(self):
        from user_scanner.core.result import Result

        out = self._map("spotify", Result.available(url="https://spotify.com"))
        assert out.exists is False
        assert out.rate_limit is False and out.unavailable is False
        assert out.others["status"] == "AVAILABLE"

    def test_error_429_maps_to_rate_limited(self):
        from user_scanner.core.result import Result

        out = self._map("canva", Result.error("Rate limited (429)"))
        assert out.rate_limit is True
        assert out.unavailable is False
        assert out.exists is None

    def test_error_parse_rot_maps_to_unavailable(self):
        from user_scanner.core.result import Result

        out = self._map(
            "x", Result.error("Unexpected response body, report it via GitHub issues")
        )
        assert out.unavailable is True
        assert out.rate_limit is False

    def test_womanlog_not_found_is_available(self):
        """The reported false positive: a 401 EMAIL_NOT_FOUND is not TAKEN."""
        from user_scanner.core.result import Result

        out = self._map(
            "womanlog",
            Result.available("EMAIL_NOT_FOUND", url="https://womanlog.com"),
        )
        assert out.exists is False
        assert out.rate_limit is False
        assert out.unavailable is False

    def test_gravatar_extra_feeds_recovery_hints(self):
        from user_scanner.core.result import Result

        r = Result.taken(
            url="https://gravatar.com/u/1",
            extra={"public_emails": ["a@b.com"], "phone_numbers": ["+15551234"]},
        )
        out = self._map("gravatar", r)
        assert out.email_recovery == "a@b.com"
        assert out.phone_number == "+15551234"

    def test_skipped_is_unavailable(self):
        from user_scanner.core.result import Result

        out = self._map("adult_site", Result.skipped())
        assert out.unavailable is True
        assert out.exists is None
        assert out.others["status"] == "SKIPPED"

    def test_domain_fallbacks(self):
        from services.email_service import _domain_from

        assert _domain_from("Chess.Com", None) == "chess.com"
        assert _domain_from("Gravatar", "https://gravatar.com") == "gravatar.com"
        assert _domain_from("X", "https://x.com") == "x.com"


class TestScanDriver:
    """Worker-thread driver: buckets, timeout, cancel, proxy scoping."""

    @staticmethod
    def _run(monkeypatch, handlers, *, timeout=10, proxy="", retry_failed=False):
        from services import email_service as es
        from services import user_scanner_email as us

        async def fake_call(item, email, *, proxy, timeout, fingerprint):
            handler = handlers[item.slug]
            if inspect.iscoroutinefunction(handler):
                return await handler(email)
            return handler(email)

        monkeypatch.setattr(us, "call_module", fake_call)
        ticks = []
        progress = es.EmailService()._scan_in_worker(
            "user@example.com",
            [_module(slug) for slug in handlers],
            timeout=timeout,
            concurrency=5,
            proxy=proxy,
            fingerprint="chrome150",
            on_progress=ticks.append,
            retry_failed=retry_failed,
        )
        return progress, ticks

    def test_buckets_sum_to_total(self, monkeypatch):
        from user_scanner.core.result import Result

        async def taken(email):
            return Result.taken(url="https://a.com")

        async def avail(email):
            return Result.available()

        async def rl(email):
            return Result.error("Rate limited (429)")

        async def unav(email):
            return Result.error("Unexpected response body")

        progress, ticks = self._run(
            monkeypatch,
            {"a": taken, "b": taken, "c": avail, "d": rl, "e": unav},
        )
        assert progress.total_modules == 5
        assert progress.checked_modules == 5
        assert len(progress.found) == 2
        assert len(progress.not_found) == 1
        assert len(progress.rate_limited) == 1
        assert len(progress.unavailable) == 1
        assert progress.is_running is False
        assert progress.is_cancelled is False
        assert ticks  # initial + final notify

    def test_validator_exception_becomes_unavailable(self, monkeypatch):
        async def boom(email):
            raise RuntimeError("exploded")

        progress, _ = self._run(monkeypatch, {"bad": boom})
        assert len(progress.unavailable) == 1
        assert progress.unavailable[0].others["error"] == "exploded"
        assert progress.checked_modules == 1

    def test_timeout_becomes_unavailable(self, monkeypatch):
        async def slow(email):
            await asyncio.sleep(30)

        progress, _ = self._run(monkeypatch, {"slow": slow}, timeout=1)
        assert len(progress.unavailable) == 1
        assert progress.unavailable[0].others["error"] == "Connection timed out"

    def test_cancel_stops_scan(self, monkeypatch):
        from services import email_service as es
        from services import user_scanner_email as us

        async def slow(email):
            await asyncio.sleep(30)

        async def fake_call(item, email, *, proxy, timeout, fingerprint):
            return await slow(email)

        modules = [_module(f"s{i}") for i in range(6)]

        async def scenario():
            svc = es.EmailService()
            monkeypatch.setattr(us, "call_module", fake_call)
            task = asyncio.create_task(
                asyncio.to_thread(
                    svc._scan_in_worker,
                    "user@example.com",
                    modules,
                    3,
                    5,
                    "",
                    "chrome150",
                    lambda p: None,
                    False,
                    None,
                    0,
                )
            )
            await asyncio.sleep(0.5)
            svc.cancel()
            return await asyncio.wait_for(task, timeout=15)

        progress = asyncio.run(scenario())
        assert progress.is_cancelled is True
        assert progress.is_running is False

    def test_proxy_env_scoped_to_scan(self, monkeypatch):
        from user_scanner.core.result import Result

        async def avail(email):
            return Result.available()

        before = {k: os.environ.get(k) for k in ("HTTP_PROXY", "HTTPS_PROXY")}
        progress, _ = self._run(monkeypatch, {"a": avail}, proxy="http://proxy.test:8080")
        after = {k: os.environ.get(k) for k in ("HTTP_PROXY", "HTTPS_PROXY")}
        assert progress.checked_modules == 1
        assert after == before  # env restored after the scan


class TestEmailService:
    """EmailService unit tests."""

    def test_focused_recheck_bypasses_saved_scopes(self, monkeypatch):
        """An explicit re-check must not be vetoed by saved category scope."""
        from core.state import state
        from main import _email_scope

        monkeypatch.setattr(state, "email_modules", ["github"])
        monkeypatch.setattr(state, "email_categories", ["Social"])

        only, categories = _email_scope({"womanlog"})
        assert only == {"womanlog"}
        assert categories is None

        # An exact module picker is authoritative over the broad category
        # picker on a full scan too — the two can never intersect to zero.
        only, categories = _email_scope(None)
        assert only == {"github"}
        assert categories is None

        monkeypatch.setattr(state, "email_modules", [])
        only, categories = _email_scope(None)
        assert only is None
        assert categories == {"Social"}

    def test_instantiates(self):
        from services.email_service import EmailService

        assert EmailService() is not None

    def test_total_modules_is_int(self):
        from services.email_service import EmailService

        service = EmailService()
        assert isinstance(service.total_modules, int)
        assert service.total_modules >= 0

    def test_cancel_when_not_running(self):
        from services.email_service import EmailService

        EmailService().cancel()  # should not raise

    def test_targeted_module_selection_and_fingerprint(self, monkeypatch):
        import services.email_service as email_service

        service = email_service.EmailService()
        seen: dict = {}

        def fake_worker(
            email,
            modules,
            timeout,
            concurrency,
            proxy,
            fingerprint,
            on_progress,
            retry_failed=False,
            cancel_event=None,
            run_id=0,
        ):
            seen["modules"] = {item.slug for item in modules}
            seen["retry"] = retry_failed
            seen["fingerprint"] = fingerprint
            return email_service.EmailSearchProgress(
                email=email, total_modules=len(modules)
            )

        monkeypatch.setattr(service, "_scan_in_worker", fake_worker)
        progress = asyncio.run(
            service.search(
                "a@b.co",
                lambda _p: None,
                only_modules={"github"},
                fingerprint="chrome120",
                retry_failed=True,
            )
        )
        assert seen["modules"] == {"github"}
        assert seen["retry"] is True
        assert seen["fingerprint"] == "chrome120"
        assert progress.total_modules == 1

    def test_unknown_module_is_rejected(self):
        from services.email_service import EmailService

        with pytest.raises(ValueError, match="No usable email platforms"):
            asyncio.run(
                EmailService().search(
                    "a@b.co",
                    lambda _p: None,
                    only_modules={"not-a-real-validator"},
                )
            )

    def test_category_scope_filters_full_scan_modules(self, monkeypatch):
        from user_scanner.core.result import Result

        from services import email_service as email_service
        from services import user_scanner_email as us

        service = email_service.EmailService()
        modules = [
            _module("github", "Github", "Dev"),
            _module("facebook", "Facebook", "Social"),
        ]
        monkeypatch.setattr(
            service, "_load_modules", lambda *_a, **_k: list(modules)
        )
        seen: list[str] = []

        async def fake_call(item, email, *, proxy, timeout, fingerprint):
            seen.append(item.slug)
            return Result.available()

        monkeypatch.setattr(us, "call_module", fake_call)
        progress = asyncio.run(
            service.search(
                "a@b.co",
                lambda _p: None,
                categories={"social"},
                timeout=5,
                concurrency=2,
            )
        )
        assert seen == ["facebook"]
        assert progress.total_modules == 1

    def test_retry_reruns_blocked_validators_once(self, monkeypatch):
        from user_scanner.core.result import Result

        from services import email_service as email_service
        from services import user_scanner_email as us

        service = email_service.EmailService()
        attempts = {"bad": 0}

        async def fake_call(item, email, *, proxy, timeout, fingerprint):
            if item.slug == "bad":
                attempts["bad"] += 1
                if attempts["bad"] == 1:
                    raise RuntimeError("429 rate limit")
                return Result.taken("https://bad.example")
            return Result.taken("https://good.example")

        monkeypatch.setattr(us, "call_module", fake_call)
        progress = service._scan_in_worker(
            "a@b.co",
            [_module("bad"), _module("good")],
            timeout=5,
            concurrency=2,
            proxy="",
            fingerprint="chrome150",
            on_progress=lambda _p: None,
            retry_failed=True,
        )
        assert attempts["bad"] == 2
        assert {row.name for row in progress.found} == {"Bad", "Good"}
        assert progress.rate_limited == []
        assert progress.checked_modules == 2


@pytest.mark.parametrize(
    "extra",
    [
        {"params": {"q": "SignupEmailForm_validateEmail_Query"}},
        {"json": {"queryName": "SignupEmailForm_validateEmail_Query"}},
        {"params": {"q": "query"}, "data": {"email": "a@b.co"}},
    ],
)
def test_impersonate_adapter_forwards_request_kwargs(extra):
    """The app-owned curl_cffi adapter forwards params/json/data unchanged."""
    calls = []

    class _FakeSession:
        async def get(self, url, timeout=None):
            return object()

        async def request(self, method, url, **kwargs):
            calls.append((method, url, kwargs))
            return object()

    from services import user_scanner_email as us

    token = us._session_var.set(_FakeSession())
    try:
        result = asyncio.run(
            us._app_impersonate_request_async(
                "https://example.test/graphql", "POST", **extra
            )
        )
    finally:
        us._session_var.reset(token)

    assert result is not None
    method, url, request_kwargs = calls[0]
    assert (method, url) == ("POST", "https://example.test/graphql")
    assert request_kwargs["timeout"] == 15.0
    for key, value in extra.items():
        assert request_kwargs[key] == value
