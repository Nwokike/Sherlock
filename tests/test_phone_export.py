"""Phone export bytes: complete metadata, URLs, and CSV cell safety."""

from __future__ import annotations

import json
from types import SimpleNamespace

from app_shell import _phone_export_bytes
from services.phone_service import (
    PhoneResult,
    PhoneSearchProgress,
    build_metadata,
)


def _app_state():
    metadata = build_metadata("+2348031234567")
    progress = PhoneSearchProgress(metadata.e164, "NG")
    progress.metadata = metadata
    progress.total = 2
    progress.checked = 2
    progress.results = [
        PhoneResult(
            "Facebook",
            "Social",
            "Claimed",
            metadata.e164,
            url="https://www.facebook.com",
            extra={"name": "Ada", "email": "a***@example.com"},
            media={"avatar": "https://cdn.example.com/ada.jpg"},
        ),
        PhoneResult(
            "Amazon",
            "Shopping",
            "Available",
            metadata.e164,
            url="https://www.amazon.com",
            reason="No account",
        ),
    ]
    return SimpleNamespace(phone_progress=progress, phone_current=metadata.e164)


def test_phone_csv_neutralizes_formula_cells():
    raw = _phone_export_bytes("csv", _app_state()).decode("utf-8")
    # The E.164 number starts with "+", which Excel treats as a formula.
    assert "'+2348031234567" in raw
    assert "Facebook" in raw
    assert "https://www.facebook.com" in raw
    assert "a***@example.com" in raw
    assert "https://cdn.example.com/ada.jpg" in raw


def test_phone_text_exports_keep_urls_recovery_data_and_media():
    raw = _phone_export_bytes("txt", _app_state()).decode("utf-8")
    assert "Carrier: MTN" in raw
    assert "URL: https://www.facebook.com" in raw
    assert "Name: Ada" in raw
    assert "Email: a***@example.com" in raw
    assert "Avatar: https://cdn.example.com/ada.jpg" in raw
    assert "Reason: No account" in raw


def test_phone_markdown_and_html_keep_recovery_data_and_media():
    markdown = _phone_export_bytes("md", _app_state()).decode("utf-8")
    assert markdown.startswith("# Sherlock phone OSINT — +2348031234567")
    assert "Name: Ada" in markdown
    assert "a***@example.com" in markdown
    assert "https://cdn.example.com/ada.jpg" in markdown

    html = _phone_export_bytes("html", _app_state()).decode("utf-8")
    assert "Name: Ada" in html
    assert "a***@example.com" in html
    assert "https://cdn.example.com/ada.jpg" in html


def test_phone_json_keeps_all_metadata():
    data = json.loads(_phone_export_bytes("json", _app_state()).decode("utf-8"))
    assert data["metadata"]["carrier"] == "MTN"
    assert len(data["results"]) == 2
    assert data["results"][0]["extra"] == {
        "name": "Ada",
        "email": "a***@example.com",
    }
    assert data["results"][0]["media"] == {
        "avatar": "https://cdn.example.com/ada.jpg"
    }


def test_phone_mode_has_no_pdf_or_xmind_export():
    assert _phone_export_bytes("pdf", _app_state()) is None
    assert _phone_export_bytes("xmind", _app_state()) is None
