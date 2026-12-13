"""Hudson Rock breach intelligence: query contract and consent gate."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx

from core.constants import MODE_USERNAME


class _Client:
    def __init__(self, response):
        self.response = response
        self.calls = []

    async def get(self, url, *, params=None, timeout=None):
        self.calls.append((url, params, timeout))
        return self.response


def _response(status, payload):
    request = httpx.Request("GET", "https://cavalier.hudsonrock.com")
    return httpx.Response(status, json=payload, request=request)


def test_search_by_email_returns_stealers(monkeypatch):
    from services import http_client, hudson_service

    client = _Client(
        _response(
            200,
            {
                "stealers": [
                    {
                        "stealer_family": "RedLine",
                        "date_compromised": "2025-01-01",
                        "operating_system": "Windows 11",
                        "computer_name": "DESKTOP-1",
                        "antiviruses": ["Defender"],
                        "top_logins": ["a@b.com"],
                    }
                ]
            },
        )
    )
    monkeypatch.setattr(http_client, "get_client", lambda: client)
    result = asyncio.run(hudson_service.search("a@b.com", is_email=True))
    assert result.found is True
    assert result.stealers[0]["stealer_family"] == "RedLine"
    url, params, _timeout = client.calls[0]
    assert url.endswith("/search-by-email")
    assert params == {"email": "a@b.com"}


def test_search_by_username_404_is_clean(monkeypatch):
    from services import http_client, hudson_service

    client = _Client(_response(404, {}))
    monkeypatch.setattr(http_client, "get_client", lambda: client)
    result = asyncio.run(hudson_service.search("alice", is_email=False))
    assert result.found is False
    assert result.error == ""
    assert client.calls[0][1] == {"username": "alice"}


def test_search_reports_http_errors(monkeypatch):
    from services import http_client, hudson_service

    client = _Client(_response(500, {}))
    monkeypatch.setattr(http_client, "get_client", lambda: client)
    result = asyncio.run(hudson_service.search("alice", is_email=False))
    assert result.found is False
    assert result.error


def test_consent_is_required_before_any_query(monkeypatch):
    """Opening the Hudson flow must show a notice, not send the target."""
    from app_shell import _hudson_flow
    from services import hudson_service

    calls = []

    async def fake_search(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("no query may run before the user presses Query")

    monkeypatch.setattr(hudson_service, "search", fake_search)

    class _Controller:
        def __init__(self):
            self.sheet = None

        def open_sheet(self, sheet):
            self.sheet = sheet

        def close_dialog(self):
            self.sheet = None

    controller = _Controller()
    app_state = SimpleNamespace(
        search_mode=MODE_USERNAME,
        last_results_username="alice",
        email_results_address="",
    )
    _hudson_flow(app_state, controller)
    assert controller.sheet is not None
    from tests.flet_tree import walk_texts

    texts = [node.value or "" for node in walk_texts(controller.sheet)]
    assert any("Hudson Rock Breach Intelligence" in text for text in texts)
    assert calls == []


def test_result_dialog_renders_stealer_details():
    from app_shell import _hudson_result_dialog
    from core import tokens
    from services.hudson_service import HudsonResult

    class _Controller:
        def close_dialog(self):
            pass

    result = HudsonResult(
        target="alice",
        kind="username",
        found=True,
        stealers=(
            {
                "stealer_family": "RedLine",
                "date_compromised": "2025-01-01",
                "operating_system": "Windows 11",
                "computer_name": "DESKTOP-1",
                "antiviruses": ["Defender"],
                "top_logins": ["a@b.com", "c@d.com"],
            },
        ),
    )
    dlg = _hudson_result_dialog(result, _Controller(), tokens)
    from tests.flet_tree import walk_texts

    texts = [node.value or "" for node in walk_texts(dlg)]
    assert any("1 infostealer infection(s) found" in text for text in texts)
    assert any("RedLine" in text for text in texts)
    assert any("DESKTOP-1" in text for text in texts)
    assert any("Hudson Rock" in text for text in texts)
