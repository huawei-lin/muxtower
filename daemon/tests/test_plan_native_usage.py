"""Local consent, a synthetic CLI through the REST view and a mixed-version node link."""

import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from muxtower.agents.account_models import AccountConfig
from muxtower.config import PlanUsageSettings, load_settings
from muxtower.runtimes.spec import builtin_spec
from muxtower.subscriptions.models import PlanReport, Provider
from muxtower.subscriptions.reader import POLL_SECONDS, PlanReader
from muxtower.subscriptions.service import PlanBook
from muxtower.subscriptions.sources import PlanSource
from muxtower.subscriptions.wiring import native_usage, plan_sources
from tests.plan_fakes import FakeApi, FakeLogins

NOW = datetime(2026, 1, 5, 9, tzinfo=UTC)
FAMILY = Provider.ANTIGRAVITY


def test_local_opt_in_requires_registered_binary_and_default_profile(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    path = tmp_path / "agy"
    config.write_text(f'[plan_usage.cli]\nantigravity = "{path}"\ninvalid = false\n')
    paths = load_settings(config, env={}).plan_usage.cli
    assert paths == {FAMILY: path}
    assert not PlanUsageSettings().cli
    for bad in ("agy", {"antigravity": "./agy"}, {"antigravity": "~/bin/agy"}):
        assert not PlanUsageSettings.model_validate({"cli": bad}).cli
    spec = builtin_spec("antigravity")
    runtimes = {"custom": spec}
    assert not native_usage({}, runtimes, tmp_path)
    assert not native_usage(paths, {}, tmp_path)
    assert not native_usage({FAMILY: tmp_path / "other"}, runtimes, tmp_path)
    assert native_usage(paths, runtimes, tmp_path) is not None
    assert not native_usage(paths, {"custom": spec.model_copy(update={"account_home_env": "ALT"})}, tmp_path)
    assert not plan_sources([AccountConfig(id="work", runtime="custom", config_dir=tmp_path)], runtimes)


def test_native_usage_from_config_to_phone_then_signed_out(
    tmp_path: Path, make_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    binary = tmp_path / "agy"
    ran = tmp_path / "called"
    groups = [{"name": "Gemini Models", "buckets": [{"window": "5h", "remaining_fraction": 0.58}]}]
    response = {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": groups, "email": "private"}}}
    binary.write_text(
        f"#!{sys.executable} -I\nfrom pathlib import Path\nPath({str(ran)!r}).touch()\n"
        f"print({json.dumps(response)!r})\n"
    )
    binary.chmod(0o700)
    app = make_app(**{"plan_usage.cli": {FAMILY.value: str(binary)}})
    reader: PlanReader = app.state.plan_reader
    reader.clock = lambda: NOW
    assert not ran.exists()
    _, token = app.state.tokens.create("phone")
    phone = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    settings = phone.get("/v1/settings")
    assert str(binary) not in settings.text and "plan_usage.cli" not in settings.text
    switch = next(row for row in settings.json()["settings"] if row["key"] == "plan_usage.enabled")
    assert switch["label"] == "Read plan usage"
    assert phone.patch("/v1/settings", json={"values": {"plan_usage.cli.antigravity": "/other/agy"}}).status_code == 400
    assert phone.patch("/v1/settings", json={"values": {"plan_usage.enabled": False}}).is_success
    reader.tick()
    assert not ran.exists()
    assert phone.patch("/v1/settings", json={"values": {"plan_usage.enabled": True}}).is_success
    reader.tick()
    assert ran.exists()
    result = phone.get("/v1/plan-usage")
    assert "private" not in result.text and str(tmp_path) not in result.text
    (plan,) = result.json()["accounts"]
    assert plan["provider_label"] == "Antigravity" and plan["windows"][0]["percent"] == 42
    binary.write_text(f"#!{sys.executable} -I\nraise SystemExit('Error: Please sign in to view account usage.')\n")
    reader.clock = lambda: NOW + timedelta(seconds=POLL_SECONDS)
    reader.tick()
    assert phone.get("/v1/plan-usage").json()["accounts"] == []


class OldReport(BaseModel):
    provider: Literal["claude", "codex"]


class OldHub(BaseModel):
    reports: list[OldReport]


def test_native_profiles_are_machine_local_and_legacy_hubs_still_get_their_reports() -> None:
    calls = []

    def native(now: datetime) -> PlanReport:
        calls.append(now)
        return PlanReport(provider=FAMILY, account="same-home", observed_at=now)

    alternate = PlanSource(FAMILY, "work", root=Path("/other"))
    reader = PlanReader(FakeLogins(NOW), FakeApi(), lambda: True, lambda: NOW, accounts=[alternate], native=native)
    reader.tick()
    assert calls == [NOW]
    data = reader.told().model_dump(mode="json")
    assert [r.provider for r in OldHub.model_validate(data).reports] == ["claude", "codex"]
    book = PlanBook(clock=lambda: NOW)
    book.heard("build-box", data)
    book.heard("laptop", data)
    profiles = [a for a in book.accounts() if a.provider == FAMILY]
    assert len({a.account for a in profiles}) == 2
    assert all(len(a.machines) == 1 and a.default for a in profiles)
    book.heard("laptop", {"reports": data["reports"]})
    assert len(book.accounts()) == 3


def test_app_cannot_enable_native_polling(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    app = make_app()
    _, token = app.state.tokens.create("phone")
    phone = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    executable = str(tmp_path / "agy")
    for key, value in (
        ("plan_usage.cli.antigravity", executable),
        ("plan_usage.cli", {"antigravity": executable}),
        ("plan_usage", {"cli": {"antigravity": executable}}),
    ):
        response = phone.patch("/v1/settings", json={"values": {key: value}})
        assert response.status_code == 400
    assert not app.state.settings.plan_usage.cli
    assert app.state.plan_reader.native is None


def test_headless_failure_is_not_retried_on_other_wakeups(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    from muxtower.subscriptions import antigravity_client
    from muxtower.subscriptions.antigravity_client import NativeUsage
    from tests.plan_fakes import NoLogins

    monkeypatch.setattr(antigravity_client, "RETRY_SECONDS", 0.0)
    binary = tmp_path / "agy"
    ran = tmp_path / "calls"
    binary.write_text(f"#!{sys.executable} -I\nwith open({str(ran)!r},'a') as f: f.write('x')\nraise SystemExit(1)\n")
    binary.chmod(0o700)
    caplog.set_level("INFO")
    now = NOW
    reader = PlanReader(NoLogins(), FakeApi(), lambda: True, lambda: now, native=NativeUsage(binary, tmp_path))
    for _ in range(100):
        reader.tick()
    assert ran.read_text() == "x" and not reader.reports() and reader.version == 0
    now += timedelta(seconds=POLL_SECONDS)
    reader.tick()
    assert ran.read_text() == "xx" and reader.version == 0
    assert caplog.text.count("native usage unavailable") == 1
