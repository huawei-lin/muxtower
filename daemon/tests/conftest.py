from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.config import load_settings
from tests.fakes import FakeTmux
from tests.plan_fakes import NoLogins, refusing_transport


def pytest_configure(config: pytest.Config) -> None:
    """Test this checkout's code: a muxtower imported from elsewhere (an env shared with another checkout or
    worktree) would pass or fail for code that is not the one under test."""
    import muxtower

    here = Path(__file__).resolve().parents[1] / "src" / "muxtower"
    imported = Path(muxtower.__file__).resolve().parent
    if imported != here:
        raise pytest.UsageError(f"muxtower is imported from {imported}, not this checkout's {here}")


@pytest.fixture(autouse=True)
def isolate_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests from reading or overwriting the host user's real home config files."""
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture(autouse=True)
def no_real_plans(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every app a test builds reads no sign-in of this machine and reaches no provider (`subscriptions/`)."""
    from muxtower.subscriptions import wiring
    from muxtower.subscriptions.provider_client import ProviderClient

    monkeypatch.setattr(wiring, "CliLogins", lambda home: NoLogins())
    monkeypatch.setattr(wiring, "ProviderClient", lambda: ProviderClient(refusing_transport()))


@pytest.fixture
def tmux() -> FakeTmux:
    return FakeTmux()


@pytest.fixture
def make_app(tmp_path: Path, tmux: FakeTmux) -> Callable[..., FastAPI]:
    def factory(**overrides: object) -> FastAPI:
        settings = load_settings(
            config_file=tmp_path / "none.toml",
            env={},
            overrides={
                "state_dir": tmp_path / "state",
                "config_dir": tmp_path / "config",
                "serve_ui": False,
                **overrides,
            },
        )
        return create_app(settings, tmux=tmux, run_loops=False)

    return factory


@pytest.fixture
def app(make_app: Callable[..., FastAPI]) -> FastAPI:
    return make_app()


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
def auth(app: FastAPI) -> dict[str, str]:
    _, token = app.state.tokens.create("phone")
    return {"Authorization": f"Bearer {token}"}
