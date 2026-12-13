"""Email-mode export bytes (CSV/JSON/TXT) + v2 extras rendering — Wave C."""

from __future__ import annotations

from types import SimpleNamespace

import flet as ft

from app_shell import _build_appbar
from core.constants import MODE_EMAIL, MODE_USERNAME
from core.state import state
from services.email_service import EmailSearchProgress
from services.sherlock_service import SearchProgress

ROWS = [
    {
        "name": "gravatar",
        "domain": "gravatar.com",
        "exists": True,
        "rateLimit": False,
        "unavailable": False,
        "others": {
            "message": None,
            "extra": {"bio": "hi"},
            "media": {"avatar": "https://example.com/a.png"},
        },
    },
    {
        "name": "canva",
        "domain": "canva.com",
        "exists": None,
        "rateLimit": True,
        "unavailable": False,
        "others": {"message": "Rate limited (429)"},
    },
    {
        "name": "oldsite",
        "domain": "oldsite.com",
        "exists": None,
        "rateLimit": False,
        "unavailable": True,
        "others": {"error": "Connection timed out"},
    },
]


def _state(rows=None, addr="user@example.com"):
    return SimpleNamespace(
        email_results=rows if rows is not None else ROWS,
        email_results_address=addr,
    )


class TestEmailExport:
    """_email_export_bytes: the email-mode formats (P4-8 first slice)."""

    def test_csv(self):
        import csv
        import io

        from app_shell import _email_export_bytes

        raw = _email_export_bytes("csv", _state())
        assert raw is not None
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8"))))
        assert rows[0][:4] == ["email", "platform", "domain", "status"]
        assert rows[1][1] == "gravatar" and rows[1][3] == "FOUND"
        assert rows[2][3] == "RATE_LIMITED"
        assert rows[3][3] == "UNAVAILABLE"
        assert rows[2][4] == "Rate limited (429)"
        assert rows[3][4] == "Connection timed out"
        assert '"bio"' in rows[1][5]
        assert rows[1][0] == "user@example.com"

    def test_json(self):
        import json

        from app_shell import _email_export_bytes

        data = json.loads(_email_export_bytes("json", _state()).decode("utf-8"))
        assert data["email"] == "user@example.com"
        assert data["found"] == 1
        assert len(data["results"]) == 3

    def test_txt(self):
        from app_shell import _email_export_bytes

        text = _email_export_bytes("txt", _state()).decode("utf-8")
        assert "Sherlock email OSINT — user@example.com" in text
        assert "gravatar (gravatar.com): FOUND" in text
        assert "canva (canva.com): RATE_LIMITED" in text
        assert "oldsite (oldsite.com): UNAVAILABLE" in text

    def test_pdf_and_xmind_are_supported(self):
        from app_shell import _email_export_bytes

        pdf = _email_export_bytes("pdf", _state())
        assert pdf is not None and pdf.startswith(b"%PDF-")
        xmind = _email_export_bytes("xmind", _state())
        assert xmind is not None and xmind[:2] == b"PK"

    def test_empty_rows_export_nothing(self):
        from app_shell import _email_export_bytes

        empty = _state(rows=[])
        assert _email_export_bytes("csv", empty) is None
        assert _email_export_bytes("json", empty) is None


class TestV2ExtrasRendering:
    """result_card renders UserScanner media/extra from the others dict."""

    @staticmethod
    def _texts(card):
        from tests.flet_tree import walk

        return [
            c.value
            for c in walk(card)
            if hasattr(c, "value") and isinstance(c.value, str)
        ]

    def test_extra_lines_and_avatar(self):
        from components.result_card import ResultCard

        card = ResultCard(
            site_name="Gravatar",
            status="Available",
            others={
                "extra": {
                    "display_name": "Gravatar User",
                    "bio": "hello world",
                    "verified_accounts": ["a", "b"],
                    "contact_info": {"emails": ["x@y.z"]},  # skipped (dict)
                    "timezone": "UTC",  # skipped (noise)
                },
                "media": {"avatar": "https://example.com/a.png"},
            },
        )
        texts = self._texts(card)
        # Name and bio come through the dynamic model; every extra field is
        # available in the dossier rather than a fixed six-line list.
        assert any("Gravatar User" in t for t in texts)
        assert any("hello world" in t for t in texts)
        assert any("full dossier" in t for t in texts)
        from tests.flet_tree import walk

        assert any(c.__class__.__name__ == "Image" for c in walk(card))

    def test_no_fixed_extra_cap(self):
        from components.result_card import ResultCard

        extras = {f"field_{i}": f"value{i}" for i in range(10)}
        card = ResultCard(
            site_name="X", status="Available", others={"extra": extras}
        )
        texts = self._texts(card)
        # Ten extra fields are counted, not silently cut to six.
        assert any("10 fields" in t for t in texts)


class _SheetController:
    def __init__(self):
        self.sheet = None
        self.closed = False

    def open_sheet(self, sheet):
        self.sheet = sheet

    def close_dialog(self):
        self.closed = True

    async def show_interstitial(self):
        return True


def _export_sheet(mode, progress, rows):
    controller = _SheetController()
    state.search_mode = mode
    state.search_progress = progress
    state.email_results[:] = rows
    state.email_results_address = "user@example.com"
    state.last_results_username = "alice"
    appbar = _build_appbar("results", 0, controller)
    export = next(
        action for action in appbar.actions if action.tooltip == "Export"
    )
    export.on_click(None)
    return controller.sheet


def _tile_titles(sheet):
    return [
        tile.title.value
        for tile in sheet.content.content.controls
        if isinstance(tile, ft.ListTile)
    ]


def test_email_export_sheet_offers_pdf_and_xmind():
    sheet = _export_sheet(
        MODE_EMAIL,
        EmailSearchProgress(email="user@example.com", total_modules=220),
        ROWS,
    )
    titles = _tile_titles(sheet)
    assert any("PDF Intelligence Dossier" in title for title in titles)
    assert any("XMind Mind Map" in title for title in titles)
    assert any("CSV Spreadsheet" in title for title in titles)
    assert any("Markdown Report" in title for title in titles)
    assert any("Hudson Rock" in title for title in titles)


def test_username_export_sheet_keeps_pdf_and_xmind():
    sheet = _export_sheet(
        MODE_USERNAME,
        SearchProgress(username="alice", total_sites=10, is_running=False),
        [],
    )
    titles = _tile_titles(sheet)
    assert any("PDF Intelligence Dossier" in title for title in titles)
    assert any("XMind Mind Map" in title for title in titles)


def test_email_export_sheet_works_after_focused_recheck():
    sheet = _export_sheet(MODE_EMAIL, None, ROWS)
    assert sheet is not None
    titles = _tile_titles(sheet)
    assert any("CSV Spreadsheet" in title for title in titles)
    assert any("PDF Intelligence Dossier" in title for title in titles)


def test_export_sheet_clears_portal_state_when_dismissed():
    """Swiping/backdrop dismissal must reset the dialog, not leave it stale."""
    controller = _SheetController()
    state.search_mode = MODE_EMAIL
    state.search_progress = None
    state.email_results[:] = ROWS
    state.email_results_address = "user@example.com"
    appbar = _build_appbar("results", 0, controller)
    export = next(action for action in appbar.actions if action.tooltip == "Export")
    export.on_click(None)
    sheet = controller.sheet
    assert sheet is not None
    assert sheet.on_dismiss is not None
    controller.closed = False
    sheet.on_dismiss(None)
    assert controller.closed is True


def test_email_export_guard_names_a_live_scan():
    from app_shell import _email_export_guard

    live = SimpleNamespace(
        search_mode=MODE_EMAIL, email_results=[], email_searching=True
    )
    assert "still running" in _email_export_guard(live)

    finished_empty = SimpleNamespace(
        search_mode=MODE_EMAIL, email_results=[], email_searching=False
    )
    assert "No email results" in _email_export_guard(finished_empty)

    ready = SimpleNamespace(
        search_mode=MODE_EMAIL, email_results=ROWS, email_searching=True
    )
    assert "still running" in _email_export_guard(ready)

    ready_done = SimpleNamespace(
        search_mode=MODE_EMAIL, email_results=ROWS, email_searching=False
    )
    assert _email_export_guard(ready_done) == ""

    username = SimpleNamespace(
        search_mode=MODE_USERNAME, email_results=[], email_searching=False
    )
    assert _email_export_guard(username) == ""


def test_results_actions_replace_ai_shortcut_with_hudson():
    controller = _SheetController()
    state.search_mode = MODE_EMAIL
    state.search_progress = None
    state.email_results[:] = ROWS
    state.email_results_address = "user@example.com"
    appbar = _build_appbar("results", 0, controller)
    tooltips = [
        action.tooltip
        for action in appbar.actions
        if isinstance(action, ft.IconButton)
    ]
    assert "Breach intelligence (Hudson Rock)" in tooltips
    assert "AI Analysis" not in tooltips
