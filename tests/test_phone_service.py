"""Phone engine: metadata, dynamic phonsint modules, statuses, cancellation."""

from __future__ import annotations

import asyncio
import pkgutil
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import pytest

from services.phone_service import PhoneService, build_metadata, normalize_phone

ROOT = Path(__file__).resolve().parent.parent


def test_phone_metadata_for_nigeria_and_invalid_input():
    metadata = build_metadata("+2348031234567")
    assert metadata.e164 == "+2348031234567"
    assert metadata.region_code == "NG"
    assert metadata.carrier == "MTN"
    assert metadata.timezones == ("Africa/Lagos",)
    assert metadata.number_type == "mobile"
    assert metadata.is_mobile is True
    assert metadata.national == "0803 123 4567"

    assert normalize_phone("0803 123 4567", "NG") == "+2348031234567"
    with pytest.raises(ValueError, match="not valid"):
        build_metadata("not-a-number")


def test_module_count_uses_every_installed_validator():
    import phonsint.modules as package
    from phonsint.core.helpers import get_site_name

    expected = [
        info
        for info in pkgutil.walk_packages(
            package.__path__, prefix=f"{package.__name__}."
        )
        if not info.ispkg and not info.name.rsplit(".", 1)[-1].startswith("_")
    ]
    service = PhoneService()
    assert service.module_count() == len(expected)
    modules = service._load_phone_modules()
    assert len(modules) == len(expected)
    names = {get_site_name(module) for _category, module in modules}
    expected_names = {
        info.name.rsplit(".", 1)[-1].replace("_", " ").title()
        for info in expected
    }
    assert names == expected_names


def test_phone_discovery_reads_a_zip_package(tmp_path):
    """Android ships site-packages inside sitepackages.zip, not a directory."""
    import phonsint

    package_root = Path(phonsint.__file__).resolve().parent
    archive = tmp_path / "sitepackages.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        for path in package_root.rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                bundle.write(path, path.relative_to(package_root.parent))

    script = f"""
import sys
sys.path.insert(0, {str(archive)!r})
sys.path.insert(0, {str(ROOT / 'src')!r})
import phonsint
from services.phone_service import PhoneService
assert '.zip/' in phonsint.__file__, phonsint.__file__
service = PhoneService()
print(service.module_count())
print(len(service._load_phone_modules()))
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    expected = str(PhoneService().module_count())
    assert result.stdout.splitlines() == [expected, expected]


def _fake_module(name: str, value):
    async def validate(_phone_info):
        return value

    validate.__name__ = f"validate_{name}"
    return types.SimpleNamespace(__name__=name, **{validate.__name__: validate})


def test_phone_results_preserve_all_statuses(monkeypatch):
    from phonsint.core.result import Result

    modules = [
        ("Social", _fake_module("alpha", Result.taken(url="https://a"))),
        ("Social", _fake_module("beta", Result.available(url="https://b"))),
        ("Auth", _fake_module("gamma", Result.error("blocked"))),
        ("CRM", _fake_module("delta", Result.skipped("loud"))),
    ]
    service = PhoneService()
    monkeypatch.setattr(service, "_load_phone_modules", lambda: modules)

    async def scenario():
        progress = await service.search(
            "+2348031234567", on_progress=lambda _p: None, timeout=2, concurrency=4
        )
        assert progress.checked == 4
        assert progress.total == 4
        by_name = {row.platform: row for row in progress.results}
        assert by_name["Alpha"].status == "Claimed"
        assert by_name["Beta"].status == "Available"
        assert by_name["Gamma"].status == "Error"
        assert by_name["Delta"].status == "Skipped"
        assert by_name["Gamma"].reason == "blocked"

    asyncio.run(scenario())


def test_loud_module_setting_is_wired(monkeypatch):
    from phonsint.core import helpers
    from phonsint.core.result import Result

    monkeypatch.setattr(helpers, "LOUD_MODULES", ["alpha"])
    modules = [("Social", _fake_module("alpha", Result.taken()))]
    service = PhoneService()
    monkeypatch.setattr(service, "_load_phone_modules", lambda: modules)

    async def scenario():
        blocked = await service.search(
            "+2348031234567", on_progress=lambda _p: None, timeout=2, allow_loud=False
        )
        assert blocked.results[0].status == "Skipped"
        allowed = await service.search(
            "+2348031234567", on_progress=lambda _p: None, timeout=2, allow_loud=True
        )
        assert allowed.results[0].status == "Claimed"

    asyncio.run(scenario())


def test_phone_scope_filters_categories_and_modules(monkeypatch):
    from phonsint.core.result import Result

    modules = [
        ("Social", _fake_module("alpha", Result.taken())),
        ("Auth", _fake_module("beta", Result.taken())),
    ]
    service = PhoneService()
    monkeypatch.setattr(service, "_load_phone_modules", lambda: modules)

    async def scenario():
        social = await service.search(
            "+2348031234567",
            on_progress=lambda _p: None,
            timeout=2,
            categories=["Social"],
        )
        assert social.total == 1
        assert [row.platform for row in social.results] == ["Alpha"]

        only_beta = await service.search(
            "+2348031234567",
            on_progress=lambda _p: None,
            timeout=2,
            modules=["beta"],
        )
        assert only_beta.total == 1
        assert [row.platform for row in only_beta.results] == ["Beta"]

    asyncio.run(scenario())


def test_cancel_stops_pending_phone_checks(monkeypatch):
    async def slow(_phone_info):
        await asyncio.sleep(30)
        from phonsint.core.result import Result

        return Result.taken()

    module = types.SimpleNamespace(
        __name__="slow", validate_slow=slow
    )
    service = PhoneService()
    monkeypatch.setattr(service, "_load_phone_modules", lambda: [("Test", module)])

    async def scenario():
        task = asyncio.create_task(
            service.search("+2348031234567", on_progress=lambda _p: None, timeout=2)
        )
        for _ in range(100):
            await asyncio.sleep(0.02)
            if service._progress is not None and service._progress.total:
                break
        service.cancel()
        progress = await asyncio.wait_for(task, timeout=10)
        assert progress.is_cancelled is True
        assert progress.is_running is False
        assert progress.results == []

    asyncio.run(scenario())
