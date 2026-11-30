"""Upstream data must reach the UI, reports, and snapshots without loss."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import flet as ft

from services.sherlock_service import (
    SearchProgress,
    SiteResult,
    _json_safe,
    _MaigretQueryNotify,
)
from tests.flet_tree import walk_texts


def _notify(total=1):
    progress = SearchProgress(username="jane", total_sites=total)
    return _MaigretQueryNotify(
        total=total,
        cancel_event=asyncio.Event(),
        progress=progress,
        sites_lookup={"X": _site()},
    ), progress


def _site():
    return SimpleNamespace(
        url_main="https://x.example",
        protection=["cloudflare"],
        alexa_rank=5,
        cookies={"session": "secret"},
        headers={"Authorization": "Bearer secret"},
        engine_obj=object(),
    )


def _result():
    return SimpleNamespace(
        username="jane",
        site_name="X",
        site_url_user="https://x.example/jane",
        status=SimpleNamespace(name="CLAIMED"),
        query_time=0.12,
        context=None,
        ids_data={"email": "jane@example.com"},
        tags=["social"],
        error=None,
        keywords=["target"],
        keyword_match_status=SimpleNamespace(name="KEYWORD_FOUND"),
    )


def test_notify_exposes_site_metadata_and_drops_secrets():
    notify, progress = _notify()
    notify.update(_result(), is_similar=True)

    result = progress.found[0]
    assert result.url_main == "https://x.example"
    assert result.extra["alexa_rank"] == 5
    assert result.extra["is_similar"] is True
    assert result.extra["checked_username"] == "jane"
    assert result.extra["keyword_match_status"] == "KEYWORD_FOUND"
    assert "cookies" not in result.extra
    assert "headers" not in result.extra
    assert "engine_obj" not in result.extra  # opaque objects are not stringified


def test_json_safe_handles_nested_and_unknown_values():
    safe = _json_safe(
        {
            "name": "Jane",
            "nested": {"count": 3, "token": "hidden", "obj": object()},
            "items": [1, "two", None],
        }
    )
    assert safe["name"] == "Jane"
    assert safe["nested"]["count"] == 3
    assert "token" not in safe["nested"]
    assert "obj" not in safe["nested"]
    assert safe["items"] == [1, "two", None]


def test_site_result_extra_survives_json_snapshot():
    result = SiteResult(
        site_name="X",
        url_main="https://x.example",
        url_user="https://x.example/jane",
        status="Claimed",
        http_status="200",
        extra={"alexa_rank": 5, "keywords": ["target"]},
    )
    payload = json.loads(json.dumps({"found": [result.__dict__]}))
    restored = SiteResult(**payload["found"][0])
    assert restored.extra["alexa_rank"] == 5
    assert restored.extra["keywords"] == ["target"]


def test_not_found_rows_do_not_copy_the_site_catalog():
    """Site metadata belongs to claimed profiles, not every empty check."""
    notify, progress = _notify()
    result = _result()
    result.status = SimpleNamespace(name="AVAILABLE")
    notify.update(result)

    row = progress.not_found[0]
    assert "alexa_rank" not in row.extra
    assert row.extra["checked_username"] == "jane"


def test_scalar_list_fields_render_every_item():
    from components.field_section import render_sections
    from core.fields import build_sections

    page = _MockPage()
    with_data = {
        "site_tags": ["social", "news"],
    }
    controls = render_sections(build_sections(with_data), page)
    text = "\n".join(
        item.value or ""
        for control in controls
        for item in walk_texts(control)
    )
    assert "social" in text
    assert "news" in text


def test_email_dossier_offers_a_targeted_recheck():
    from components.profile_detail_dialog import show_profile_detail_dialog

    page = _MockPage()
    called: list[int] = []
    show_profile_detail_dialog(
        page=page,
        site_name="GitHub",
        status="Claimed",
        mode="email",
        target_query="target@example.com",
        url_main="https://github.com",
        others={},
        on_recheck=lambda: called.append(1),
    )
    recheck = [
        action
        for action in page.dialog.actions
        if isinstance(action, ft.TextButton)
        and action.content == "Re-check This Platform"
    ]
    assert recheck
    recheck[0].on_click(None)
    assert called == [1]


class _MockPage:
    def __init__(self):
        self.platform = ft.PagePlatform.ANDROID
        self.dialog = None
        self.width = 400
        self.height = 700

    def show_dialog(self, dialog):
        self.dialog = dialog

    def pop_dialog(self):
        self.dialog = None


def test_dossier_renders_every_arbitrary_field():
    from components.profile_detail_dialog import show_profile_detail_dialog

    page = _MockPage()
    enrichment = {
        "displayName": "Jane Doe",
        "mystery_flag": "opaque-value",
        "subscriber_total": 4321,
        "last_seen_at": "2024-03-18T10:30:00Z",
        "custom_field_alpha": "alpha-value",
        "custom_field_beta": "beta-value",
    }
    show_profile_detail_dialog(
        page=page,
        site_name="X",
        status="Claimed",
        mode="username",
        target_query="jane",
        url_user="https://x.example/jane",
        enrichment=enrichment,
    )
    assert page.dialog is not None
    texts = [text.value or "" for text in walk_texts(page.dialog)]
    joined = "\n".join(texts)
    for value in enrichment.values():
        assert str(value) in joined
    assert "Mystery Flag" in joined
    assert "4,321" in joined
    assert "18 Mar 2024" in joined
    # The raw block still carries the complete payload.
    assert '"mystery_flag"' in joined


def test_email_dossier_renders_full_extra_payload():
    from components.profile_detail_dialog import show_profile_detail_dialog

    page = _MockPage()
    show_profile_detail_dialog(
        page=page,
        site_name="Instagram",
        status="Claimed",
        mode="email",
        target_query="target@example.com",
        url_main="https://instagram.com",
        others={
            "extra": {
                "full_name": "Target Person",
                "account_created": "2019-05-01",
                "follower_count": 1200,
                "custom_flag": "yes-please",
            },
            "media": {"avatar": "https://cdn.example/a.png"},
        },
        method="password recovery",
    )
    text = "\n".join(item.value or "" for item in walk_texts(page.dialog))
    assert "Target Person" in text
    assert "1,200" in text
    assert "yes-please" in text
    assert "01 May 2019" in text
