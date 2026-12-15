"""The update check (`updates/`): a quiet line about a newer muxtower, never spam. No test reaches the network:
PyPI and the important list are fakes, and any socket a test opens fails it."""

import json
import socket
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Unavailable
from muxtower.infra.db import Database
from muxtower.updates.client import IMPORTANT_URL, PYPI_URL, ReleaseClient
from muxtower.updates.install import Install, detect
from muxtower.updates.models import InstallKind
from muxtower.updates.ports import Known
from muxtower.updates.releases import important_releases, pypi_releases
from muxtower.updates.repository import SqliteKnownStore
from muxtower.updates.service import UpdateCheck

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: Any, **__: Any) -> None:
        raise AssertionError("a test reached for the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def _file(when: datetime, yanked: bool = False) -> dict[str, Any]:
    return {"upload_time_iso_8601": when.isoformat().replace("+00:00", "Z"), "yanked": yanked}


def pypi(**released: datetime) -> dict[str, Any]:
    """PyPI's JSON, shaped as it is: `{"0_1_200": when}` → release 0.1.200 uploaded then."""
    return {"info": {"version": "x"}, "releases": {k.replace("_", "."): [_file(w)] for k, w in released.items()}}


class FakeReleases:
    def __init__(self, answer: Any = None, important: Any = None) -> None:
        self.answer = answer if answer is not None else pypi()
        self.important_answer = important if important is not None else {"important": {}}
        self.asked: list[str] = []

    def pypi(self) -> Any:
        self.asked.append("pypi")
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def important(self) -> Any:
        self.asked.append("important")
        if isinstance(self.important_answer, Exception):
            raise self.important_answer
        return self.important_answer


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


PIPX = Install(InstallKind.PIPX, ["pipx upgrade muxtower"])


@pytest.fixture
def store(tmp_path: Path) -> SqliteKnownStore:
    db = Database(tmp_path / "db.sqlite")
    db.migrate()
    return SqliteKnownStore(db)


def check(
    store: SqliteKnownStore, releases: FakeReleases, installed: str = "0.1.200", clock: Clock | None = None,
    enabled: Callable[[], bool] = lambda: True,
) -> UpdateCheck:  # fmt: skip
    return UpdateCheck(releases, store, enabled, PIPX, installed=installed, clock=clock or Clock())


# --- the throttle -------------------------------------------------------------------------------


def test_the_owners_current_hub_never_shows_anything(store: SqliteKnownStore) -> None:
    fake = FakeReleases(pypi(**{"0_1_200": NOW - timedelta(days=60), "0_1_229": NOW - timedelta(days=30)}))
    current = check(store, fake, installed="0.1.229")
    current.tick()
    assert current.notice() is None  # installed == latest, however old
    assert fake.asked == ["pypi"]  # and nothing newer: the important list is not even asked


def test_six_days_old_is_left_alone_seven_days_old_is_told(store: SqliteKnownStore) -> None:
    clock = Clock()
    fake = FakeReleases(pypi(**{"0_1_200": NOW - timedelta(days=6), "0_1_201": NOW - timedelta(hours=2)}))
    updates = check(store, fake, clock=clock)
    updates.tick()
    assert updates.notice() is None
    clock.now = NOW + timedelta(days=1)
    notice = updates.notice()
    assert notice is not None
    assert (notice.latest, notice.installed, notice.important) == ("0.1.201", "0.1.200", None)
    assert notice.installed_released_at == NOW - timedelta(days=6)
    assert notice.commands == ["pipx upgrade muxtower"]
    assert notice.changes_url == "https://pypi.org/project/muxtower/#history"


def test_the_latest_is_by_version_and_pre_releases_and_yanked_ones_are_left_out(store: SqliteKnownStore) -> None:
    answer = pypi(**{"0_1_200": NOW - timedelta(days=30), "0_1_210": NOW - timedelta(days=9),
                     "0_1_99": NOW - timedelta(days=1)})  # fmt: skip
    answer["releases"]["0.1.300rc1"] = [_file(NOW)]
    answer["releases"]["0.1.250"] = [_file(NOW, yanked=True)]
    updates = check(store, FakeReleases(answer))
    updates.tick()
    notice = updates.notice()
    assert notice is not None and notice.latest == "0.1.210"


def test_an_important_release_is_told_at_once(store: SqliteKnownStore) -> None:
    fake = FakeReleases(
        pypi(**{"0_1_200": NOW - timedelta(days=1), "0_1_201": NOW - timedelta(hours=5), "0_1_202": NOW}),
        {"important": {"0.1.201": "security", "0.1.150": "data loss"}},
    )
    updates = check(store, fake)
    updates.tick()
    notice = updates.notice()
    assert notice is not None
    assert notice.latest == "0.1.202"
    assert notice.important is not None
    assert (notice.important.version, notice.important.reason) == ("0.1.201", "security")


def test_an_important_release_already_installed_says_nothing(store: SqliteKnownStore) -> None:
    fake = FakeReleases(pypi(**{"0_1_200": NOW - timedelta(days=1), "0_1_201": NOW}), {"important": {"0.1.200": "x"}})
    updates = check(store, fake)
    updates.tick()
    assert updates.notice() is None


# --- asking at most once a day, silently ------------------------------------------------------------


def test_it_asks_at_most_once_a_day_and_remembers_across_restarts(store: SqliteKnownStore) -> None:
    clock = Clock()
    fake = FakeReleases(pypi(**{"0_1_200": NOW - timedelta(days=9), "0_1_201": NOW}))
    check(store, fake, clock=clock).tick()
    clock.now = NOW + timedelta(hours=23)
    again = check(store, fake, clock=clock)  # a restart: a new service on the same store
    again.tick()
    assert fake.asked == ["pypi", "important"]
    assert again.notice() is not None
    clock.now = NOW + timedelta(hours=24)
    again.tick()
    assert fake.asked == ["pypi", "important", "pypi", "important"]


def test_offline_is_silent_counts_for_the_day_and_keeps_what_was_known(
    store: SqliteKnownStore, caplog: pytest.LogCaptureFixture
) -> None:
    clock = Clock()
    fake = FakeReleases(pypi(**{"0_1_200": NOW - timedelta(days=9), "0_1_201": NOW}))
    updates = check(store, fake, clock=clock)
    updates.tick()
    fake.answer = Unavailable("pypi.org: ConnectError")
    clock.now = NOW + timedelta(days=1)
    with caplog.at_level("INFO", logger="muxtower.updates"):
        updates.tick()
        clock.now = NOW + timedelta(days=1, hours=1)
        updates.tick()  # not again within the day
    assert caplog.records == []
    assert fake.asked == ["pypi", "important", "pypi"]
    notice = updates.notice()
    assert notice is not None and notice.latest == "0.1.201"


def test_offline_from_the_start_shows_nothing(store: SqliteKnownStore) -> None:
    updates = check(store, FakeReleases(Unavailable("pypi.org: ConnectError")))
    updates.tick()
    assert updates.notice() is None


def test_the_important_list_failing_keeps_the_7_day_rule(store: SqliteKnownStore) -> None:
    fake = FakeReleases(pypi(**{"0_1_200": NOW - timedelta(days=8), "0_1_201": NOW}), Unavailable("down"))
    updates = check(store, fake)
    updates.tick()
    notice = updates.notice()
    assert notice is not None and notice.important is None


def test_off_never_asks_and_says_nothing(store: SqliteKnownStore) -> None:
    on = [False]
    fake = FakeReleases(pypi(**{"0_1_200": NOW - timedelta(days=30), "0_1_201": NOW}))
    updates = check(store, fake, enabled=lambda: on[0])
    updates.tick()
    assert fake.asked == []
    assert updates.notice() is None
    on[0] = True
    updates.tick()
    assert updates.notice() is not None
    on[0] = False
    assert updates.notice() is None


# --- dismissing --------------------------------------------------------------------------------


def test_dismissed_for_7_days(store: SqliteKnownStore) -> None:
    clock = Clock()
    fake = FakeReleases(pypi(**{"0_1_200": NOW - timedelta(days=9), "0_1_201": NOW - timedelta(days=1)}))
    updates = check(store, fake, clock=clock)
    updates.tick()
    assert updates.dismiss() == "0.1.201"
    clock.now = NOW + timedelta(days=6, hours=23)
    assert updates.notice() is None
    fake.answer = pypi(**{"0_1_200": NOW - timedelta(days=9), "0_1_205": NOW + timedelta(days=3)})
    updates.tick()  # newer releases, none important: still hidden
    assert updates.notice() is None
    clock.now = NOW + timedelta(days=7)
    notice = updates.notice()
    assert notice is not None and notice.latest == "0.1.205"


def test_a_newer_important_release_ends_a_dismissal(store: SqliteKnownStore) -> None:
    clock = Clock()
    fake = FakeReleases(
        pypi(**{"0_1_200": NOW - timedelta(days=9), "0_1_201": NOW - timedelta(days=1)}),
        {"important": {"0.1.201": "security"}},
    )
    updates = check(store, fake, clock=clock)
    updates.tick()
    assert updates.dismiss() == "0.1.201"
    clock.now = NOW + timedelta(days=2)
    updates.tick()
    assert updates.notice() is None  # the important one known when it was dismissed does not bring it back
    fake.answer = pypi(**{"0_1_200": NOW - timedelta(days=9), "0_1_201": NOW, "0_1_202": NOW + timedelta(days=2)})
    fake.important_answer = {"important": {"0.1.201": "security", "0.1.202": "data loss"}}
    clock.now = NOW + timedelta(days=3)
    updates.tick()
    notice = updates.notice()
    assert notice is not None and notice.important is not None
    assert (notice.latest, notice.important.version, notice.important.reason) == ("0.1.202", "0.1.202", "data loss")


def test_dismissing_with_nothing_shown_changes_nothing(store: SqliteKnownStore) -> None:
    updates = check(store, FakeReleases())
    updates.tick()
    assert updates.dismiss() is None
    assert store.load().dismissed_at is None


# --- reading what was fetched -------------------------------------------------------------------


def test_odd_shapes_are_left_out_not_failed() -> None:
    assert pypi_releases(None) == {} and pypi_releases({"releases": []}) == {}
    found = pypi_releases({"releases": {"0.1.1": [{"upload_time": "2026-11-01T10:00:00"}], "0.1.2": [], "x": [1]}})
    assert found == {"0.1.1": datetime(2026, 11, 1, 10, tzinfo=UTC)}
    assert important_releases({"important": {"0.1.2": " security ", "nope": "x", "0.1.3": "", "0.1.4": 5}}) == {
        "0.1.2": "security"
    }


def test_the_published_important_list_is_one_the_hub_reads() -> None:
    """`site/public/important-releases.json`, deployed with the site: every entry must survive the parser."""
    data = json.loads((REPO / "site/public/important-releases.json").read_text())
    assert isinstance(data.get("important"), dict)
    assert important_releases(data) == data["important"]


def test_the_client_sends_a_plain_get_with_nothing_about_the_user() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "pypi.org":
            return httpx.Response(200, json={"releases": {}})
        return httpx.Response(302, headers={"Location": "https://example.com/"})

    client = ReleaseClient(httpx.MockTransport(answer))
    assert client.pypi() == {"releases": {}}
    with pytest.raises(Unavailable):
        client.important()  # a redirect is not followed
    assert [str(r.url) for r in seen] == [PYPI_URL, IMPORTANT_URL]
    assert all(r.method == "GET" and not r.content for r in seen)
    assert seen[0].headers["user-agent"] == "muxtower"
    assert "cookie" not in seen[0].headers and "authorization" not in seen[0].headers

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host", request=request)

    with pytest.raises(Unavailable, match="pypi.org"):
        ReleaseClient(httpx.MockTransport(down)).pypi()


# --- how it was installed -------------------------------------------------------------------------


def test_install_detection(tmp_path: Path) -> None:
    uv = tmp_path / "uv/tools/muxtower"
    uv.mkdir(parents=True)
    (uv / "uv-receipt.toml").write_text("")
    assert detect(str(uv), "/x/python", "uv") == Install(InstallKind.UV_TOOL, ["uv tool upgrade muxtower"])
    pipx = tmp_path / "pipx/venvs/muxtower"
    pipx.mkdir(parents=True)
    assert detect(str(pipx), "/x/python", "pip").kind == InstallKind.PIPX
    marked = tmp_path / "elsewhere"
    marked.mkdir()
    (marked / "pipx_metadata.json").write_text("{}")
    assert detect(str(marked), "/x/python", "pip").commands == ["pipx upgrade muxtower"]
    venv = tmp_path / "venv"
    venv.mkdir()
    assert detect(str(venv), "/srv/my env/bin/python", "pip") == Install(
        InstallKind.PIP, ["'/srv/my env/bin/python' -m pip install --upgrade muxtower"]
    )
    assert detect(str(venv), "/srv/env/bin/python", "uv").commands == [
        "uv pip install --python /srv/env/bin/python --upgrade muxtower"
    ]
    unknown = detect(str(venv), "/usr/bin/python3", "")
    assert unknown.kind == InstallKind.UNKNOWN and len(unknown.commands) == 3


# --- the API ------------------------------------------------------------------------------------


@pytest.fixture
def wired(make_app: Callable[..., FastAPI]) -> Iterator[tuple[FastAPI, TestClient, FakeReleases]]:
    app = make_app()
    fake = FakeReleases(pypi(**{"0_1_200": NOW - timedelta(days=9), "0_1_201": NOW}), {"important": {}})
    settings = app.state.settings
    app.state.update_check = UpdateCheck(
        fake, SqliteKnownStore(app.state.feature_settings.db), lambda: settings.updates.check, PIPX,
        installed="0.1.200", clock=Clock(),
    )  # fmt: skip
    _, token = app.state.tokens.create("phone")
    yield app, TestClient(app, headers={"Authorization": f"Bearer {token}"}), fake


def test_the_app_reads_the_notice_and_dismisses_it_for_every_device(
    wired: tuple[FastAPI, TestClient, FakeReleases],
) -> None:
    app, phone, _ = wired
    assert TestClient(app).get("/v1/update").status_code == 401
    assert phone.get("/v1/update").json() == {
        "enabled": True,
        "notice": None,
        "available": None,
        "run": None,
        "asked_at": None,
        "answered_at": None,
        "stale": True,
    }  # not asked yet
    app.state.update_check.tick()
    shown = phone.get("/v1/update").json()
    assert shown["notice"]["latest"] == "0.1.201" and shown["notice"]["install"] == "pipx"
    asked = NOW.isoformat().replace("+00:00", "Z")
    assert phone.post("/v1/update/dismiss").json() == {
        "enabled": True, "notice": None, "available": None, "run": None, "asked_at": asked, "answered_at": asked,
        "stale": False,
    }  # fmt: skip
    _, other = app.state.tokens.create("laptop")
    assert TestClient(app, headers={"Authorization": f"Bearer {other}"}).get("/v1/update").json()["notice"] is None


def test_the_setting_turns_it_off_from_the_app(wired: tuple[FastAPI, TestClient, FakeReleases]) -> None:
    app, phone, fake = wired
    listed = phone.patch("/v1/settings", json={"values": {"updates.check": False}})
    assert listed.status_code == 200
    view = next(s for s in listed.json()["settings"] if s["key"] == "updates.check")
    assert (view["hub_only"], view["value"], view["default"]) == (True, False, True)
    app.state.update_check.tick()
    assert fake.asked == []
    assert phone.get("/v1/update").json() == {
        "enabled": False, "notice": None, "available": None, "run": None, "asked_at": None, "answered_at": None,
        "stale": False,
    }  # fmt: skip


def test_a_source_checkout_or_a_node_never_looks(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()  # tests run from a checkout
    assert app.state.update_check.enabled() is False
    assert app.state.update_check.notice() is None


def test_the_store_keeps_everything(store: SqliteKnownStore) -> None:
    known = Known(
        asked_at=NOW, answered_at=NOW - timedelta(days=1), releases={"0.1.1": NOW}, important={"0.1.1": "security"},
        dismissed_at=NOW, dismissed_latest="0.1.1",
    )  # fmt: skip
    store.save(known)
    assert store.load() == known
