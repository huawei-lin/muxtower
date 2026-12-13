"""Plan usage for every configured account (`[[accounts]]`): each read from its own folder, one that cannot be read
says why (logged once per change), accounts on one subscription listed once, and a notice per account. Two made-up
accounts, "work" and "personal", in temporary folders; never a real sign-in."""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from muxtower.agents.account_models import AccountConfig
from muxtower.notify import notices
from muxtower.runtimes.spec import builtin_spec
from muxtower.subscriptions.credentials import Unreadable
from muxtower.subscriptions.models import LoginState, PlanLogin, PlanReport, PlanReports, Provider
from muxtower.subscriptions.parse import account_key
from muxtower.subscriptions.ports import ClaudeLogin, CodexLogin, Secret
from muxtower.subscriptions.provider_client import CLAUDE_PROFILE, CLAUDE_USAGE, CODEX_USAGE, ProviderClient
from muxtower.subscriptions.reader import PlanReader
from muxtower.subscriptions.service import PlanBook
from muxtower.subscriptions.sources import PlanSource
from muxtower.subscriptions.wiring import plan_sources
from tests.plan_fakes import CLAUDE_TOKEN, CODEX_ACCOUNT, ORG, FakeApi, FakeLogins, cli_logins, clock, codex_jwt

NOW = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
WORK, PERSONAL = Path("/made/up/claude-work"), Path("/made/up/codex-personal")
WORK_TOKEN, WORK_ORG = "sk-ant-oat01-MADEUPworkTOKEN", "00000000-0000-4000-8000-00000000000a"
PERSONAL_ACCOUNT = "acct-made-up-0002"
SOURCES = (
    PlanSource(Provider.CLAUDE, "work", "Work", "claude-code", WORK),
    PlanSource(Provider.CODEX, "personal", "personal", "codex", PERSONAL),
)


def _reader(sources: tuple[PlanSource, ...] = SOURCES) -> tuple[PlanReader, FakeLogins, FakeApi]:
    logins, api = FakeLogins(NOW), FakeApi()
    logins.at[WORK] = ClaudeLogin(Secret(WORK_TOKEN), NOW + timedelta(hours=1), "pro", refreshable=True)
    personal = codex_jwt(NOW + timedelta(hours=1))
    logins.at[PERSONAL] = CodexLogin(Secret(personal), NOW + timedelta(hours=1), PERSONAL_ACCOUNT, "pro")
    api.profile_of[WORK_TOKEN] = {"organization": {"uuid": WORK_ORG}}
    api.usage_of[WORK_TOKEN] = {"limits": [{"kind": "session", "percent": 100, "resets_at": "2026-01-05T11:00:00Z"}]}
    return PlanReader(logins, api, lambda: True, clock(NOW), accounts=sources), logins, api


def test_each_account_is_read_on_its_own_with_its_id_and_label() -> None:
    reader, _, _ = _reader()
    reader.tick()
    by_id = {(r.provider, r.account_id): r for r in reader.reports()}
    assert set(by_id) == {(Provider.CLAUDE, None), (Provider.CLAUDE, "work"), (Provider.CODEX, None),
                          (Provider.CODEX, "personal")}  # fmt: skip
    default, work = by_id[Provider.CLAUDE, None], by_id[Provider.CLAUDE, "work"]
    assert (default.account, default.account_label, default.runtime) == (account_key(Provider.CLAUDE, ORG), None, None)
    assert (work.account, work.account_label) == (account_key(Provider.CLAUDE, WORK_ORG), "Work")
    assert work.runtime == "claude-code"
    assert work.plan == "pro" and work.windows[0].percent == 100.0 and work.limited_until is not None
    assert default.limited_until is None  # the other account's limit is its own
    personal = by_id[Provider.CODEX, "personal"]
    assert personal.account == account_key(Provider.CODEX, PERSONAL_ACCOUNT) and personal.account_label == "personal"
    assert reader.login_states() == []
    sent = json.dumps(reader.told().model_dump(mode="json"))
    for private in (WORK_TOKEN, WORK_ORG, PERSONAL_ACCOUNT, ORG, CODEX_ACCOUNT, CLAUDE_TOKEN, "/made/up"):
        assert private not in sent


def test_one_account_expired_while_the_other_works_logged_once_per_change(caplog: pytest.LogCaptureFixture) -> None:
    reader, logins, api = _reader()
    reader.tick()
    caplog.set_level(logging.INFO, "muxtower.plan_usage")
    logins.at[WORK] = ClaudeLogin(Secret(WORK_TOKEN), NOW - timedelta(minutes=5), "pro", refreshable=False)
    for _ in range(3):
        api.calls.clear()
        reader.tick()
    assert api.calls == ["claude_usage", "claude_profile", "codex_usage", "codex_usage"]  # never the expired one
    (expired,) = reader.login_states()
    assert (expired.account_id, expired.account_label, expired.state) == ("work", "Work", LoginState.EXPIRED)
    assert {(r.provider, r.account_id) for r in reader.reports()} == {
        (Provider.CLAUDE, None), (Provider.CODEX, None), (Provider.CODEX, "personal"),
    }  # its reading went; the others stay  # fmt: skip
    assert caplog.text.count("work") == 1 and "expired" in caplog.text
    logins.at[WORK] = None  # signed out
    reader.tick()
    assert reader.login_states()[0].state == LoginState.MISSING and caplog.text.count("work") == 2
    logins.at[WORK] = ClaudeLogin(Secret(WORK_TOKEN), NOW + timedelta(hours=1), "pro")
    reader.tick()
    reader.tick()
    assert reader.login_states() == [] and caplog.text.count("work") == 3 and "read again" in caplog.text
    assert WORK_TOKEN not in caplog.text


def test_a_lapsed_token_its_cli_renews_keeps_the_reading_and_says_idle_only_without_one() -> None:
    reader, logins, api = _reader()
    lapsed = ClaudeLogin(Secret(WORK_TOKEN), NOW - timedelta(minutes=5), "pro", refreshable=True)
    logins.at[WORK] = lapsed
    reader.tick()
    (idle,) = reader.login_states()
    assert idle.state == LoginState.IDLE and all(r.account_id != "work" for r in reader.reports())
    logins.at[WORK] = ClaudeLogin(Secret(WORK_TOKEN), NOW + timedelta(hours=1), "pro")
    reader.tick()
    logins.at[WORK] = lapsed
    api.calls.clear()
    reader.tick()
    assert "claude_profile" in api.calls and api.calls.count("claude_usage") == 1  # the Default only
    assert reader.login_states() == [] and any(r.account_id == "work" for r in reader.reports())  # kept, with its time
    logins.at[WORK] = Unreadable("half written")
    reader.tick()
    assert reader.login_states()[0].state == LoginState.UNREADABLE
    assert any(r.account_id == "work" for r in reader.reports())


def test_off_forgets_every_accounts_state_too() -> None:
    reader, logins, _ = _reader()
    logins.at[WORK] = None
    reader.tick()
    assert reader.login_states()
    reader.enabled = lambda: False
    reader.tick()
    assert reader.login_states() == [] and reader.reports() == []


def _sign_in(claude: Path, codex: Path, now: datetime) -> None:
    claude.mkdir(parents=True)
    (claude / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
        "accessToken": WORK_TOKEN, "refreshToken": "sk-ant-ort01-MADEUPworkrefresh", "subscriptionType": "pro",
        "expiresAt": int((now + timedelta(hours=3)).timestamp() * 1000),
    }}))  # fmt: skip
    codex.mkdir(parents=True)
    (codex / "auth.json").write_text(json.dumps({"tokens": {
        "access_token": codex_jwt(now - timedelta(hours=1)), "account_id": PERSONAL_ACCOUNT,
    }}))  # fmt: skip


def test_each_account_is_read_from_its_own_folder_with_the_usual_reader(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    _sign_in(tmp_path / "claude-work", tmp_path / "codex-personal", now)
    configured = [
        AccountConfig(id="work", runtime="claude-code", config_dir=tmp_path / "claude-work", label="Work"),
        AccountConfig(id="personal", runtime="codex", config_dir=tmp_path / "codex-personal"),
        AccountConfig(id="other", runtime="generic", config_dir=tmp_path / "other"),
    ]
    runtimes = {name: builtin_spec(name) for name in ("claude-code", "codex")}
    sources = plan_sources(configured, runtimes)
    assert [(s.account_id, s.label, s.provider) for s in sources] == [
        ("work", "Work", Provider.CLAUDE), ("personal", "personal", Provider.CODEX),
    ]  # a runtime with no plan is left out; no label: its id  # fmt: skip
    assert (runtimes["claude-code"].plan, runtimes["codex"].plan) == ("claude", "codex")  # the runtime TOML's
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.headers["authorization"])
        replies = {CLAUDE_USAGE: {"limits": []}, CLAUDE_PROFILE: {"organization": {"uuid": WORK_ORG}}, CODEX_USAGE: {}}
        return httpx.Response(200, json=replies[str(request.url)])

    home = tmp_path / "home"  # the Default logins: none here
    reader = PlanReader(cli_logins(home), ProviderClient(httpx.MockTransport(answer)), lambda: True,
                        accounts=sources)  # fmt: skip
    reader.tick()
    (work,) = reader.reports()
    assert (work.account_id, work.account, work.plan) == ("work", account_key(Provider.CLAUDE, WORK_ORG), "pro")
    assert asked == [f"Bearer {WORK_TOKEN}"] * 2  # the expired Codex token was not used, nor any refresh token
    (personal,) = reader.login_states()
    assert (personal.account_id, personal.state) == ("personal", LoginState.EXPIRED)


# --- the hub: one account per subscription ----------------------------------------------------------------------


def _report(account: str, account_id: str | None, at: datetime, until: datetime | None = None) -> PlanReport:
    label = account_id.capitalize() if account_id else None
    return PlanReport(
        provider=Provider.CLAUDE, account=account, plan="max", observed_at=at, limited_until=until,
        account_id=account_id, account_label=label, runtime="claude-code" if account_id else None,
    )  # fmt: skip


def test_accounts_on_one_subscription_are_listed_once_with_each_machine_and_account() -> None:
    now = clock(NOW)
    book = PlanBook(clock=now)
    early = NOW - timedelta(minutes=3)
    book.take("laptop", [_report("k1", None, early)])  # Default there
    book.take("mac", [_report("k1", "work", NOW), _report("k2", "personal", NOW)])  # the same plan as "work" here
    book.take("box", [_report("k2", "personal", early)])
    shared, personal = book.accounts()
    assert shared.default and shared.label is None  # Default somewhere: shown as today
    assert [(m.machine, m.account_id, m.account_label) for m in shared.machines] == [
        ("mac", "work", "Work"), ("laptop", None, None),
    ]  # fmt: skip
    assert not personal.default and personal.label == "Personal"
    assert [m.machine for m in personal.machines] == ["mac", "box"]


def test_an_older_nodes_report_is_a_default_and_a_newer_one_reads_on_an_older_hub() -> None:
    old = {"reports": [{"provider": "claude", "account": "k1", "observed_at": NOW.isoformat()}]}
    book = PlanBook(clock=clock(NOW))
    book.take("old-node", PlanReports.model_validate(old).reports)
    (account,) = book.accounts()
    assert account.default and account.machines[0].account_id is None

    class OlderReport(BaseModel):  # what an older hub reads of a report: the fields it knew
        provider: Provider
        account: str
        observed_at: datetime

    class OlderReports(BaseModel):
        reports: list[OlderReport]

    login = PlanLogin(provider=Provider.CLAUDE, account_id="work", account_label="Work", runtime="claude-code",
                      state=LoginState.MISSING)  # fmt: skip
    newer = PlanReports(reports=[_report("k1", "work", NOW)], logins=[login]).model_dump(mode="json")
    assert [r.account for r in OlderReports.model_validate(newer).reports] == ["k1"]


def test_the_app_lists_the_accounts_not_read_by_machine(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    _, token = app.state.tokens.create("phone")
    login = PlanLogin(provider=Provider.CODEX, account_id="personal", account_label="personal", runtime="codex",
                      state=LoginState.EXPIRED)  # fmt: skip
    app.state.plan_book.take("mac", [_report("k1", "work", NOW)], [login])
    listed = TestClient(app, headers={"Authorization": f"Bearer {token}"}).get("/v1/plan-usage").json()
    (account,) = listed["accounts"]
    assert (account["default"], account["label"]) == (False, "Work")
    assert listed["logins"] == [{"provider": "codex", "account_id": "personal", "account_label": "personal",
                                 "runtime": "codex", "state": "expired", "machine": "mac",
                                 "provider_label": "Codex"}]  # fmt: skip


# --- a notice per account ------------------------------------------------------------------------------------


def test_each_accounts_limit_is_pushed_under_its_own_notice_naming_it_and_settles_on_its_own() -> None:
    now = clock(NOW)
    pushed: list[tuple[str, str]] = []
    book = PlanBook(lambda title, _body, notice: pushed.append((title, notice)), lambda: UTC, now)
    until = NOW + timedelta(hours=5)
    book.announce(book.take("mac", [_report("k1", None, NOW, until), _report("k2", "work", NOW, until)]))
    assert pushed == [("Claude limited until 14:00", "claude:k1"), ("Claude (Work) limited until 14:00", "claude:k2")]
    settled = notices.plan_usage(book.limited)
    assert not settled("claude:k1", 0) and not settled("claude:k2", 0) and not settled("", 0)
    book.take("mac", [_report("k1", None, NOW), _report("k2", "work", NOW, until)])  # k1's limit lifted
    assert settled("claude:k1", 0) and not settled("claude:k2", 0) and not settled("", 0)
    book.take("mac", [_report("k1", None, NOW), _report("k2", "work", NOW)])
    assert settled("claude:k2", 0) and settled("", 0)


def test_the_plan_is_the_runtimes_own_and_an_unknown_one_turns_only_that_off(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    claude, codex = builtin_spec("claude-code"), builtin_spec("codex")
    runtimes = {"claude-code": claude.model_copy(update={"plan": "gemini"}), "codex": codex,
                "plain": codex.model_copy(update={"name": "plain", "plan": None})}  # fmt: skip
    configured = [
        AccountConfig(id="work", runtime="claude-code", config_dir=tmp_path / "a"),
        AccountConfig(id="personal", runtime="codex", config_dir=tmp_path / "b"),
        AccountConfig(id="other", runtime="plain", config_dir=tmp_path / "c"),
    ]
    caplog.set_level(logging.INFO, "muxtower.plan_usage")
    assert [s.account_id for s in plan_sources(configured, runtimes)] == ["personal"]
    assert "work's runtime names an unknown plan" in caplog.text and "other's runtime has no plan" in caplog.text


def test_every_provider_has_a_reader() -> None:
    reader, _, _ = _reader()
    assert set(reader._readers) == set(Provider)
