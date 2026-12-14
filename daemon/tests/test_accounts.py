import base64
import json
import os
from pathlib import Path

from muxtower.agents.accounts import API_KEY, Accounts
from muxtower.agents.home import agent_home, runtime_home
from muxtower.runtimes.spec import RuntimeConfig, builtin_spec, load_runtimes
from muxtower.sessions.ports import SessionSource
from muxtower.sources.codex.service import CodexSource
from muxtower.sources.remote_control.service import RemoteControlSource
from muxtower.subscriptions.credentials import CliLogins
from muxtower.subscriptions.models import Provider
from tests.test_notify_text import session


def _id_token(claims: dict[str, object]) -> str:
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"header.{part}.signature"


def test_each_agent_s_account_comes_from_its_own_login(tmp_path: Path) -> None:
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "me@claude.test"}}))
    (tmp_path / ".codex").mkdir()
    auth = tmp_path / ".codex" / "auth.json"
    signed_in = {"auth_mode": "chatgpt", "tokens": {"id_token": _id_token({"email": "me@openai.test"})}}
    auth.write_text(json.dumps(signed_in))
    accounts = Accounts(tmp_path, env={})
    assert accounts(session(runtime="claude-code")) == "me@claude.test"
    assert accounts(session(runtime="claude-code", source=SessionSource.REMOTE_CONTROL)) == "me@claude.test"
    assert accounts(session(runtime="codex")) == "me@openai.test"
    assert accounts(session(runtime="shell")) is None

    auth.write_text(json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-x"}))
    os.utime(auth, (1, 1))  # a different mtime: read again
    assert accounts.own("codex") == API_KEY


def test_claude_code_with_an_api_key_and_no_login(tmp_path: Path) -> None:
    assert Accounts(tmp_path, env={"ANTHROPIC_API_KEY": "sk-ant"}).own("claude-code") == API_KEY
    assert Accounts(tmp_path, env={}).own("claude-code") is None


def test_a_login_kept_in_another_config_folder_is_read_from_there(tmp_path: Path) -> None:
    (tmp_path / "claude2").mkdir()
    (tmp_path / "claude2" / ".claude.json").write_text(
        json.dumps({"oauthAccount": {"emailAddress": "two@claude.test"}})
    )
    (tmp_path / "codex2").mkdir()
    signed_in = {"auth_mode": "chatgpt", "tokens": {"id_token": _id_token({"email": "two@openai.test"})}}
    (tmp_path / "codex2" / "auth.json").write_text(json.dumps(signed_in))
    env = {"CLAUDE_CONFIG_DIR": str(tmp_path / "claude2"), "CODEX_HOME": str(tmp_path / "codex2")}
    accounts = Accounts(tmp_path, env=env)
    assert (accounts.own("claude-code"), accounts.own("codex")) == ("two@claude.test", "two@openai.test")


def _acme(**more: object) -> RuntimeConfig:
    """A runtime only its TOML knows: Codex's login check, its own home variable and folder."""
    return builtin_spec("codex").model_copy(
        update={"name": "acme", "binary": "acme", "account_home_env": "ACME_HOME", "account_default_folder": ".acme",
                "auth_overrides": ["ACME_API_KEY"], **more}
    )  # fmt: skip


def test_a_runtime_s_home_comes_from_its_spec_alone(tmp_path: Path) -> None:
    acme = _acme()
    assert runtime_home(acme, tmp_path, {}) == tmp_path / ".acme"
    assert runtime_home(acme, tmp_path, {"ACME_HOME": str(tmp_path / "elsewhere")}) == tmp_path / "elsewhere"
    assert runtime_home(builtin_spec("opencode"), tmp_path, {}) is None  # declares no home


def test_any_runtime_s_account_comes_from_the_login_adapter_its_toml_names(tmp_path: Path) -> None:
    (tmp_path / ".acme").mkdir()
    signed_in = {"auth_mode": "chatgpt", "tokens": {"id_token": _id_token({"email": "me@acme.test"})}}
    (tmp_path / ".acme" / "auth.json").write_text(json.dumps(signed_in))
    accounts = Accounts(tmp_path, env={}, runtimes={"acme": _acme()})
    assert accounts(session(runtime="acme")) == "me@acme.test"
    assert accounts.email("acme") == "me@acme.test"
    assert Accounts(tmp_path, env={"ACME_API_KEY": "k"}, runtimes={"acme": _acme()}).email("acme") is None
    assert accounts.launch_env("acme") == {"HOME": None, "ACME_HOME": None, "ACME_API_KEY": None}


def test_a_session_s_account_follows_its_runtime_which_its_source_declares(tmp_path: Path) -> None:
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "me@claude.test"}}))
    assert RemoteControlSource.runtime == "claude-code" and CodexSource.runtime == "codex"
    accounts = Accounts(tmp_path, env={})
    rc = session(runtime=RemoteControlSource.runtime, source=SessionSource.REMOTE_CONTROL)
    assert accounts(rc) == "me@claude.test"
    # The runtime decides, not the source: a session saying another runtime gets that one's account.
    assert accounts(session(runtime="codex", source=SessionSource.REMOTE_CONTROL)) is None


def test_a_plan_s_default_login_is_read_from_the_home_of_the_runtime_naming_that_plan(tmp_path: Path) -> None:
    logins = CliLogins(tmp_path, env={}, runtimes={"acme": _acme(plan="codex")})
    assert logins.default_root(Provider.CODEX) == tmp_path / ".acme"
    assert logins.default_root(Provider.CLAUDE) is None and logins.claude() is None


def test_a_copy_that_turns_accounts_off_still_reads_the_login_where_the_files_are(tmp_path: Path) -> None:
    """Accounts off in an owner's copy means no account choices or launches for it; its files stay in the
    shipped home, so its label, its plan's Default login and the launch's login variables still come from there."""
    config = tmp_path / "runtimes"
    config.mkdir()
    (config / "claude-code.toml").write_text(
        'replace = ["auth_overrides"]\nname = "claude-code"\naccount_home_env = ""\naccount_default_folder = ""\n'
        'auth_overrides = []\nlogin_command = ""\nlogin_check = ""\n'
    )  # a set merges: emptying one takes `replace`
    blanked = load_runtimes(config)["claude-code"].config
    assert blanked.account_home_env is None and runtime_home(blanked, tmp_path, {}) is None  # accounts off
    assert agent_home(blanked, tmp_path, {}) == tmp_path / ".claude"
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "me@claude.test"}}))
    accounts = Accounts(tmp_path, env={}, runtimes={"claude-code": blanked})
    assert accounts.own("claude-code") == "me@claude.test"
    assert accounts(session(runtime="claude-code", source=SessionSource.REMOTE_CONTROL)) == "me@claude.test"
    assert {"CLAUDE_CONFIG_DIR", "ANTHROPIC_API_KEY"} <= set(accounts.launch_env("claude-code"))
    logins = CliLogins(tmp_path, {"claude-code": blanked}, env={})
    assert logins.default_root(Provider.CLAUDE) == tmp_path / ".claude"
