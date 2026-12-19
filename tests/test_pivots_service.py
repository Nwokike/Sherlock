"""Tests for email-result pivot extraction (UserScanner pure helpers)."""

from __future__ import annotations

from services.pivots_service import build_review


def _row(name, extra, *, exists=True, url="", category="Dev"):
    return {
        "name": name,
        "domain": f"{name.lower()}.com",
        "exists": exists,
        "rateLimit": False,
        "unavailable": False,
        "emailrecovery": None,
        "phoneNumber": None,
        "others": {
            "status": "TAKEN" if exists else "AVAILABLE",
            "message": "",
            "url": url,
            "category": category,
            "extra": extra,
            "media": {},
        },
    }


def test_handles_links_and_emails_are_extracted():
    rows = [
        _row(
            "Github",
            {
                "username": "octocat",
                "twitter": "https://twitter.com/octo",
                "email": "octo@realdomain.com",
            },
            url="https://github.com/octocat",
        ),
        _row(
            "Gitlab",
            {"username": "octocat", "email": "octo@realdomain.com"},
        ),
    ]
    review = build_review(rows, target="probe@example.com")
    handles = {item.username: item for item in review.handles}
    assert set(handles) == {"octocat", "octo"}
    assert handles["octocat"].sites == ("Github", "Gitlab")
    assert handles["octocat"].kind == "handle"
    assert handles["octo"].kind == "link"
    assert handles["octo"].module == "x"

    emails = {item.email: item for item in review.emails}
    assert "octo@realdomain.com" in emails
    # Two independent sites published the address in their own email field.
    assert emails["octo@realdomain.com"].confidence == "confirmed"
    assert len(emails["octo@realdomain.com"].sources) == 2


def test_unfound_rows_do_not_produce_pivots():
    rows = [
        _row("Github", {"username": "ghost"}, exists=False),
        _row("Gitlab", {"username": "ghost"}, exists=False),
    ]
    assert build_review(rows).empty is True


def test_target_address_is_not_offered_as_a_pivot():
    rows = [
        _row(
            "Github",
            {"email": "probe@example.com"},
            url="https://github.com/x",
        )
    ]
    review = build_review(rows, target="probe@example.com")
    assert all(item.email != "probe@example.com" for item in review.emails)


def test_link_filter_and_email_filter_apply():
    rows = [
        _row(
            "Github",
            {
                "username": "octocat",
                "twitter": "https://twitter.com/octo",
                "email": "octo@realdomain.com",
            },
        )
    ]
    verified_only = build_review(rows, links="verified", emails="none")
    assert {item.username for item in verified_only.handles} == {"octocat"}
    assert verified_only.emails == ()

    no_links = build_review(rows, links="none", emails="all")
    assert {item.username for item in no_links.handles} == {"octocat"}
    assert {item.email for item in no_links.emails} == {"octo@realdomain.com"}


def test_malformed_rows_do_not_crash():
    rows = [
        {"name": "broken", "exists": True, "others": None},
        {"name": "gone", "exists": True},
        "not-a-row",
    ]
    review = build_review(rows)
    assert review.empty is True


def test_pivot_sheet_exposes_one_tap_scans():
    from types import SimpleNamespace

    import flet as ft

    from app_shell import _pivot_sheet

    app_state = SimpleNamespace(
        email_results=[
            _row(
                "Github",
                {
                    "username": "octocat",
                    "twitter": "https://twitter.com/octo",
                    "email": "octo@realdomain.com",
                },
            )
        ],
        email_results_address="probe@example.com",
        email_cross_links="all",
        email_cross_emails="all",
    )

    class _Controller:
        def __init__(self):
            self.closed = 0

        def close_dialog(self):
            self.closed += 1

        def show_results(self):
            pass

        async def start_search(self, _target):
            pass

        async def start_email_search(self, _target):
            pass

    controller = _Controller()
    sheet = _pivot_sheet(app_state, controller)
    assert sheet is not None
    assert sheet.on_dismiss is not None
    tiles = [
        control
        for control in sheet.content.content.controls
        if isinstance(control, ft.ListTile)
    ]
    titles = {tile.title.value for tile in tiles}
    assert "octocat" in titles
    assert "octo@realdomain.com" in titles
    buttons = {tile.trailing.content for tile in tiles}
    assert buttons == {"Scan username", "Scan email"}


def test_recursive_pivot_sheet_exposes_scan_targets_without_auto_scan():
    from types import SimpleNamespace

    import flet as ft

    from app_shell import _recursive_pivot_sheet

    app_state = SimpleNamespace(
        recursive_candidates=[
            {"value": "nwokike.onyeka", "id_type": "username"},
            {"value": "user@example.com", "id_type": "email"},
        ],
        recursive_new_ids=("nwokike.onyeka", "user@example.com"),
        last_results_username="nwokikeonyeka",
        current_username="nwokikeonyeka",
        search_mode="username",
        search_progress=None,
        username_progress=None,
    )

    class _Controller:
        def __init__(self):
            self.closed = 0
            self.scans: list[tuple[str, str]] = []

        def close_dialog(self):
            self.closed += 1

        def show_results(self):
            pass

        async def start_search(self, target, id_type="username"):
            self.scans.append((target, id_type))

    controller = _Controller()
    sheet = _recursive_pivot_sheet(app_state, controller)
    assert sheet is not None
    tiles = [
        control
        for control in sheet.content.content.controls
        if isinstance(control, ft.ListTile)
    ]
    titles = {tile.title.value for tile in tiles}
    assert titles == {"nwokike.onyeka", "user@example.com"}
    subtitles = {tile.subtitle.value for tile in tiles}
    assert "Identifier type: Username" in subtitles
    assert "Identifier type: Email" in subtitles
    assert {tile.trailing.content for tile in tiles} == {"Scan"}
    # Nothing is scanned until the user taps a row.
    assert controller.scans == []
