"""Release metadata must agree across changelog, constants, pyproject and feed."""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path

from core.changelog import CHANGELOG, notes_for
from core.constants import AD_NATIVE_UNIT_ID, APP_BUILD_NUMBER, APP_VERSION

ROOT = Path(__file__).resolve().parent.parent


def test_changelog_has_the_current_release():
    assert APP_VERSION in CHANGELOG
    assert notes_for(APP_VERSION) == CHANGELOG[APP_VERSION]
    assert notes_for(APP_VERSION).strip()


def test_changelog_fallback_is_the_newest_entry():
    assert notes_for("0.0.0-does-not-exist") == next(iter(CHANGELOG.values()))


def test_pyproject_and_constants_agree():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert data["project"]["version"] == APP_VERSION
    assert str(data["tool"]["flet"]["build_number"]) == str(APP_BUILD_NUMBER)


def test_release_metadata_constraints_are_preserved():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    tool = data["tool"]["flet"]
    assert tool["copyright"] == "Copyright (C) 2026 Kiri"
    # Adding company would move existing Windows %APPDATA% storage.
    assert "company" not in tool
    assert tool["linux"]["categories"] == ["Utility", "Development", "Network"]
    assert AD_NATIVE_UNIT_ID
    assert "3940256099942544" not in AD_NATIVE_UNIT_ID

    workflow = (ROOT / ".github" / "workflows" / "build-all.yml").read_text()
    assert workflow.count("java-version: 21") == 2
    assert "AD_NATIVE_UNIT_ID" in workflow
    assert "installer.iss" in workflow

    # The Windows installer metadata lives in the checked-in Inno Setup script
    # (Flet layout) rather than being generated inline in the workflow.
    installer = (ROOT / "installer.iss").read_text()
    assert "GetStringFileInfo" in installer
    assert "VersionInfoCompany=Kiri" in installer


def test_version_json_matches_or_trails_the_app():
    """version.json is the owner-published update feed.

    It may trail the app while a release is being tested (owner policy: it is
    committed only after Play approval), but it must never be ahead of the app
    or disagree on the build number once synced.
    """
    feed = json.loads((ROOT / "version.json").read_text())
    feed_version = str(feed["version"])
    app_version = str(APP_VERSION)

    def semver(value: str) -> tuple[int, ...]:
        return tuple(int(part) for part in value.split("."))

    assert semver(feed_version) <= semver(app_version), (
        f"version.json {feed_version} is ahead of the app {app_version}"
    )
    if feed_version == app_version:
        assert str(feed["build_number"]) == str(APP_BUILD_NUMBER)
    assert feed["release_notes"].strip()


def test_release_notes_script_uses_the_changelog(tmp_path):
    output = tmp_path / "notes.md"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "generate_release_notes.py"),
            "--version",
            APP_VERSION,
            "--build",
            str(APP_BUILD_NUMBER),
            "--output",
            str(output),
        ],
        check=True,
        cwd=ROOT,
    )
    body = output.read_text()
    assert f"# Sherlock {APP_VERSION} (build {APP_BUILD_NUMBER})" in body
    assert CHANGELOG[APP_VERSION].splitlines()[0] in body
