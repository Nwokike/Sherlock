"""The dynamic field model must expose every upstream key, never drop one."""

from __future__ import annotations

from core.fields import (
    build_sections,
    humanize,
    identity_preview,
    iter_strings,
    sections_as_rows,
)


def _labels(sections):
    out = []
    for section in sections:
        for field in section.fields:
            out.append(field.label)
            out.extend(child.label for child in field.children)
    return out


def test_humanize_handles_snake_camel_and_acronyms():
    assert humanize("follower_count") == "Followers"
    assert humanize("createdAt") == "Created At"
    assert humanize("uid") == "UID"
    assert humanize("profile_url") == "Profile URL"
    assert humanize("is_verified") == "Is Verified"


def test_unknown_keys_are_kept_and_classified():
    data = {
        "subscriber_total": 12_345,
        "last_seen_at": "2024-03-18T10:30:00Z",
        "mystery_flag": "opaque",
        "profile_url": "https://example.com/jane",
        "email": "jane@example.com",
    }
    sections = build_sections(data)
    labels = _labels(sections)
    assert "Subscribers" in labels
    assert "Last Seen At" in labels
    assert "Mystery Flag" in labels
    assert "Profile URL" in labels
    assert "Email" in labels
    by_title = {section.title: section for section in sections}
    assert by_title["Metrics"].fields[0].display == "12,345"
    assert "18 Mar 2024" in by_title["Timeline"].fields[0].display
    assert by_title["More Intelligence"].fields[0].display == "opaque"


def test_nested_mappings_and_lists_are_recursed_not_dropped():
    data = {
        "extra": {"recovery_email": "r***@x.com", "phone": "+234 801 234 5678"},
        "links": [{"url": "https://a.example"}, {"url": "https://b.example"}],
    }
    sections = build_sections(data)
    labels = _labels(sections)
    assert any("Recovery Email" in label for label in labels)
    assert any("Phone" in label for label in labels)
    assert sum("URL" in label for label in labels) == 2
    rows = sections_as_rows(sections)
    assert any("r***@x.com" == row[2] for row in rows)
    # Nested leaves land in their own category, not "Other".
    contact = {s.title for s in sections if any("Recovery" in f.label for f in s.fields)}
    assert "Contact" in contact


def test_secrets_are_excluded_but_their_absence_is_the_only_drop():
    data = {
        "cookies": {"session": "abc"},
        "headers": {"Authorization": "Bearer x"},
        "password": "hunter2",
        "is_private": True,
        "username": "jane",
    }
    sections = build_sections(data)
    labels = _labels(sections)
    assert "Cookies" not in labels
    assert "Headers" not in labels
    assert "Password" not in labels
    assert "Is Private" in labels
    assert "Username" in labels


def test_datetime_formats_and_categories():
    data = {
        "created_at": "2020-01-05",
        "joined": 1_600_000_000,
        "birthday": "1994-07-09",
    }
    timeline = {s.title: s for s in build_sections(data)}["Timeline"]
    displays = [field.display for field in timeline.fields]
    assert "05 Jan 2020" in displays
    assert any("2020" in value for value in displays)


def test_identity_preview_uses_tokens_not_exact_keys():
    preview = identity_preview(
        {
            "displayName": "Jane Doe",
            "avatarUrl": "https://cdn.example/a.png",
            "is_verified": True,
        }
    )
    assert preview["name"] == "Jane Doe"
    assert preview["avatar"] == "https://cdn.example/a.png"
    assert preview["verified"] is True


def test_thirty_arbitrary_fields_all_render():
    data = {f"field_{i}_count": i for i in range(30)}
    sections = build_sections(data)
    assert len(_labels(sections)) == 30
    assert all(field.display for field in sections[0].fields)


def test_mixed_list_of_maps_and_scalars_does_not_crash():
    sections = build_sections(
        {"links": [{"url": "https://a.example"}, "plain-value"]}
    )
    labels = _labels(sections)
    assert any("URL" in label for label in labels)
    rows = sections_as_rows(sections)
    assert any(row[2] == "plain-value" for row in rows)


def test_iter_strings_walks_everything():
    data = {"a": ["https://x.example", {"b": "hello@example.com"}], "n": 3}
    found = list(iter_strings(data))
    assert "https://x.example" in found
    assert "hello@example.com" in found
    assert 3 not in found
