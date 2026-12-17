"""A runtime's mark: named in its TOML (`icon`), checked at load, served by its content's id, carried to the
hub by a node's hello (`runtimes/icons.py`)."""

import asyncio
import logging
import os
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import PROTOCOL, Hello, IconFrame
from muxtower.runtimes.icons import MAX_BYTES, NODE_ICONS, checked_icon
from muxtower.runtimes.spec import load_runtimes
from tests.fakes import FakeTmux

MARK = Path(__file__).parent / "fixtures" / "mark.svg"
SVG = MARK.read_bytes()


def _owner_dir(tmp_path: Path, toml: str, files: dict[str, bytes] | None = None) -> Path:
    folder = tmp_path / "config" / "runtimes"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "claude-code.toml").write_text(toml)
    for name, data in (files or {}).items():
        (folder / name).write_bytes(data)
    return folder


def test_an_owner_file_names_a_mark_beside_it_and_keeps_the_rest_of_the_shipped_runtime(tmp_path: Path) -> None:
    folder = _owner_dir(tmp_path, 'name = "claude-code"\nbinary = "claude"\nicon = "mark.svg"\n', {"mark.svg": SVG})
    runtime = load_runtimes(folder)["claude-code"]
    assert runtime.icon is not None and runtime.icon.svg == SVG
    assert runtime.config.icon == "mark.svg"
    assert runtime.config.label == load_runtimes(None)["claude-code"].config.label  # still the shipped one's


def test_each_shipped_runtime_has_a_shape_of_its_own_and_no_vendors_mark() -> None:
    """The shipped marks are generic shapes (Lucide's, ISC, LICENSE-lucide.txt beside them), one per runtime so
    the list tells them apart; no vendor's logo is in the repository (its brand terms)."""
    shipped = load_runtimes(None)
    icons = {name: rt.icon for name, rt in shipped.items()}
    assert all(icons.values())
    assert len({icon.id for icon in icons.values() if icon}) == len(icons)
    assert {rt.config.icon for rt in shipped.values()} == {"asterisk.svg", "hexagon.svg", "braces.svg", "triangle.svg"}


def test_an_owner_copy_without_icon_keeps_the_shipped_mark(tmp_path: Path) -> None:
    folder = _owner_dir(tmp_path, 'name = "claude-code"\nbinary = "claude"\n')
    assert load_runtimes(folder)["claude-code"].icon == load_runtimes(None)["claude-code"].icon


@pytest.mark.parametrize(
    ("name", "files", "said"),
    [
        ("missing.svg", {}, "no such file"),
        ("../mark.svg", {}, "a file name ending in .svg"),
        ("mark.png", {"mark.png": SVG}, "a file name ending in .svg"),
        ("big.svg", {"big.svg": SVG[:-7] + b" " * MAX_BYTES + b"</svg>"}, "larger than"),
        ("html.svg", {"html.svg": b"<html><body/></html>"}, "not an <svg>"),
        ("plain.svg", {"plain.svg": b"<svg><path/></svg>"}, "not an <svg>"),  # no SVG namespace
        ("broken.svg", {"broken.svg": b"<svg xmlns='http://www.w3.org/2000/svg'>"}, "not XML"),
        ("lol.svg", {"lol.svg": b'<!DOCTYPE svg [<!ENTITY a "a">]><svg/>'}, "DOCTYPE"),
        ("script.svg", {"script.svg": SVG.replace(b"<path", b"<script>alert(1)</script><path")}, "a <script> element"),
        ("fo.svg", {"fo.svg": SVG.replace(b"<path", b"<foreignObject/><path")}, "a <foreignObject> element"),
        ("on.svg", {"on.svg": SVG.replace(b"<path", b'<path onLoad="alert(1)"')}, "an event handler (onLoad)"),
        ("href.svg", {"href.svg": SVG.replace(b"<path", b'<a href="https://example.com/"/><path')}, "a link outside"),
        (
            "xlink.svg",
            {
                "xlink.svg": SVG.replace(b"<svg ", b'<svg xmlns:xlink="http://www.w3.org/1999/xlink" ').replace(
                    b"<path", b'<use xlink:href="data:image/svg+xml,x"/><path'
                )
            },
            "a link outside",
        ),
    ],
)
def test_a_bad_mark_is_no_mark_logged_and_the_runtime_stays(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, name: str, files: dict[str, bytes], said: str
) -> None:
    folder = _owner_dir(tmp_path, f'name = "claude-code"\nbinary = "claude"\nicon = "{name}"\n', files)
    with caplog.at_level(logging.ERROR, "muxtower.runtimes"):
        runtime = load_runtimes(folder)["claude-code"]
    shipped = load_runtimes(None)["claude-code"]
    assert runtime.icon == shipped.icon and runtime.config.icon == shipped.config.icon  # the shipped mark (D7)
    assert (
        said in caplog.text
        and "ignoring icon in runtime file claude-code.toml: the shipped mark is kept" in caplog.text
    )
    (folder / "claude-code.toml").write_text(
        f'replace = true\nname = "claude-code"\nbinary = "claude"\nicon = "{name}"\n'
    )
    runtime = load_runtimes(folder)["claude-code"]
    assert runtime.icon is None and runtime.config.icon is None  # replacing: no mark, as before


def test_a_mark_that_is_not_text_is_no_mark(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    folder = _owner_dir(tmp_path, 'replace = true\nname = "claude-code"\nbinary = "claude"\nicon = 3\n')
    assert load_runtimes(folder)["claude-code"].icon is None
    assert "a file name ending in .svg" in caplog.text


def test_a_link_to_a_part_of_the_mark_itself_is_kept() -> None:
    inner = SVG.replace(b"<path", b'<defs><path id="d" d="M0 0h1"/></defs><use href="#d"/><path')
    assert checked_icon(inner, "inner") is not None


def test_a_mark_is_named_by_its_content() -> None:
    one, other = checked_icon(SVG, "a"), checked_icon(SVG.replace(b"22", b"21"), "b")
    assert one is not None and other is not None
    assert one.id != other.id and one.id == checked_icon(SVG, "c").id  # type: ignore[union-attr]


def _app_with_mark(make_app: Callable[..., FastAPI], tmp_path: Path, folder: str) -> FastAPI:
    config = tmp_path / folder
    (config / "runtimes").mkdir(parents=True)
    (config / "runtimes" / "claude-code.toml").write_text('name = "claude-code"\nbinary = "claude"\nicon = "m.svg"\n')
    shutil.copy(MARK, config / "runtimes" / "m.svg")
    return make_app(state_dir=tmp_path / folder / "state", config_dir=config)


def test_the_runtimes_and_their_sessions_name_the_mark_served_safely_and_for_good(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = _app_with_mark(make_app, tmp_path, "here")
    _, token = app.state.tokens.create("phone")
    client, auth = TestClient(app), {"Authorization": f"Bearer {token}"}
    tmux.add_pane("default", "work", "claude")
    app.state.monitor.tick()
    [claude] = [r for r in client.get("/v1/runtimes", headers=auth).json() if r["name"] == "claude-code"]
    assert claude["icon"] == checked_icon(SVG, "").id  # type: ignore[union-attr]
    [session] = client.get("/v1/sessions", headers=auth).json()
    assert session["runtime_icon"] == claude["icon"]

    served = client.get(f"/v1/runtimes/icons/{claude['icon']}", headers=auth)
    assert served.status_code == 200 and served.content == SVG
    assert served.headers["content-type"] == "image/svg+xml"
    assert served.headers["content-security-policy"] == "sandbox; default-src 'none'"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert "immutable" in served.headers["cache-control"]
    assert client.get(f"/v1/runtimes/icons/{claude['icon']}").status_code == 401
    assert client.get("/v1/runtimes/icons/0123", headers=auth).status_code == 404


def test_a_nodes_marks_reach_its_hub_with_its_hello_each_checked_there(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    node = _app_with_mark(make_app, tmp_path, "node")
    hub = make_app(state_dir=tmp_path / "hub")
    name, _ = hub.state.nodes.claim("build-box")
    hello = node.state.hub.hello()
    assert SVG in [f.svg.encode() for f in hello.icons]
    [icon] = [r.icon for r in hello.runtimes if r.name == "claude-code"]

    async def take() -> None:
        async def send(_: str) -> None:
            pass

        async def hangup(_: int) -> None:
            pass

        bad = IconFrame(svg="<html/>")
        frames = Hello(protocol=PROTOCOL, name=name, version="1", runtimes=hello.runtimes, icons=[bad, *hello.icons])
        hub.state.nodes.take(name, NodeLink(name, send, hangup), frames)

    asyncio.run(take())
    _, token = hub.state.tokens.create("phone")
    client = TestClient(hub)
    served = client.get(f"/v1/runtimes/icons/{icon}", headers={"Authorization": f"Bearer {token}"})
    assert served.status_code == 200 and served.content == SVG


def test_a_hub_keeps_each_nodes_marks_from_its_last_hello_at_most_a_few_and_forgets_a_removed_node(
    make_app: Callable[..., FastAPI], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    hub = make_app(state_dir=tmp_path / "hub")
    nodes, icons = hub.state.nodes, hub.state.runtime_icons
    name, _ = nodes.claim("build-box")
    marks = [SVG.replace(b"M12 2", f"M{i} 2".encode()) for i in range(NODE_ICONS + 3)]
    ids = [checked_icon(m, "").id for m in marks]  # type: ignore[union-attr]

    async def send(_: str) -> None:
        pass

    async def hangup(_: int) -> None:
        pass

    def hello(svgs: list[bytes]) -> None:
        frames = [IconFrame(svg=s.decode()) for s in svgs]
        nodes.take(name, NodeLink(name, send, hangup), Hello(protocol=PROTOCOL, name=name, version="1", icons=frames))

    async def run() -> None:  # on a running loop, as links are
        hello(marks)
        assert all(icons.get(i) for i in ids[:NODE_ICONS]) and not any(icons.get(i) for i in ids[NODE_ICONS:])
        assert "keeping the first" in caplog.text
        hello(marks[:1])  # its next hello replaces them
        assert icons.get(ids[0]) and not icons.get(ids[1])
        nodes.revoke(name)
        assert icons.get(ids[0]) is None

    asyncio.run(run())


# The owner's marks folder (`~/.config/muxtower/marks/<runtime>.svg`): a mark without a runtime file.
OTHER = SVG.replace(b"M12 2", b"M11 2")


def _marks(tmp_path: Path, files: dict[str, bytes]) -> Path:
    folder = tmp_path / "config" / "marks"
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)
    return folder


def test_a_mark_in_the_marks_folder_wins_over_the_shipped_one_and_keeps_the_whole_shipped_runtime(
    tmp_path: Path,
) -> None:
    shipped = load_runtimes(None)["claude-code"]
    runtime = load_runtimes(tmp_path / "config" / "runtimes", _marks(tmp_path, {"claude-code.svg": SVG}))["claude-code"]
    assert runtime.icon == checked_icon(SVG, "")
    assert runtime.config == shipped.config  # its rules and all: no runtime file was needed
    assert load_runtimes(None, tmp_path / "nowhere")["claude-code"].icon == shipped.icon


def test_a_mark_in_the_marks_folder_wins_over_an_owner_runtime_files(tmp_path: Path) -> None:
    folder = _owner_dir(tmp_path, 'name = "claude-code"\nbinary = "claude"\nicon = "mark.svg"\n', {"mark.svg": SVG})
    runtime = load_runtimes(folder, _marks(tmp_path, {"claude-code.svg": OTHER}))["claude-code"]
    assert runtime.icon == checked_icon(OTHER, "")


def test_a_bad_mark_in_the_marks_folder_keeps_the_mark_the_runtime_had_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    folder = _owner_dir(tmp_path, 'name = "claude-code"\nbinary = "claude"\nicon = "mark.svg"\n', {"mark.svg": SVG})
    script = OTHER.replace(b"<path", b"<script>alert(1)</script><path")
    marks = _marks(tmp_path, {"claude-code.svg": script, "codex.svg": b"<html/>"})
    with caplog.at_level(logging.ERROR, "muxtower.runtimes"):
        runtimes = load_runtimes(folder, marks)
    assert runtimes["claude-code"].icon == checked_icon(SVG, "")  # the owner file's, not none
    assert runtimes["codex"].icon == load_runtimes(None)["codex"].icon  # the shipped one
    assert "'claude-code.svg' in the marks folder: a <script> element" in caplog.text
    assert "'codex.svg' in the marks folder: its root is not an <svg>" in caplog.text


def test_a_file_named_for_no_runtime_is_ignored_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    marks = _marks(tmp_path, {"claude.svg": SVG, "claude-code.png": SVG, "notes.txt": b"x"})
    with caplog.at_level(logging.ERROR, "muxtower.runtimes"):
        runtimes = load_runtimes(None, marks)
    assert runtimes["claude-code"].icon == load_runtimes(None)["claude-code"].icon
    assert all(rt.icon != checked_icon(SVG, "") for rt in runtimes.values())
    for name in ("claude.svg", "claude-code.png", "notes.txt"):
        assert f"ignoring '{name}' in the marks folder: not named <runtime>.svg" in caplog.text


def test_a_symbolic_link_in_the_marks_folder_is_not_followed(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    outside = tmp_path / "elsewhere.svg"
    outside.write_bytes(SVG)
    marks = _marks(tmp_path, {})
    (marks / "claude-code.svg").symlink_to(outside)
    (marks / "codex.svg").mkdir()  # not a regular file either
    with caplog.at_level(logging.ERROR, "muxtower.runtimes"):
        runtimes = load_runtimes(None, marks)
    assert runtimes["claude-code"].icon == load_runtimes(None)["claude-code"].icon
    assert runtimes["codex"].icon == load_runtimes(None)["codex"].icon
    assert "'claude-code.svg' in the marks folder: not a regular file (a symbolic link is not followed)" in caplog.text
    assert "'codex.svg' in the marks folder: not a regular file" in caplog.text


def test_a_nodes_marks_folder_reaches_its_hub_with_its_hello(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    config = tmp_path / "node"
    (config / "marks").mkdir(parents=True)
    (config / "marks" / "claude-code.svg").write_bytes(SVG)
    node = make_app(state_dir=config / "state", config_dir=config)
    hello = node.state.hub.hello()
    assert SVG in [f.svg.encode() for f in hello.icons]
    [icon] = [r.icon for r in hello.runtimes if r.name == "claude-code"]
    assert icon == checked_icon(SVG, "").id  # type: ignore[union-attr]


def test_hidden_files_in_the_marks_folder_are_passed_over_in_silence(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    marks = _marks(tmp_path, {".DS_Store": b"x", ".claude-code.svg.swp": b"x", "claude-code.svg": SVG})
    with caplog.at_level(logging.ERROR, "muxtower.runtimes"):
        runtimes = load_runtimes(None, marks)
    assert runtimes["claude-code"].icon == checked_icon(SVG, "")
    assert caplog.text == ""


def test_a_mark_files_descriptor_is_closed_even_when_reading_it_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marks = _marks(tmp_path, {"claude-code.svg": SVG})
    shipped = load_runtimes(None)["claude-code"].icon
    opened: list[int] = []
    closed: list[int] = []
    real_open, real_close = os.open, os.close

    def track_open(*args: object) -> int:
        opened.append(fd := real_open(*args))  # type: ignore[arg-type]
        return fd

    def failing_fstat(fd: int) -> object:
        raise OSError(5, "I/O error")

    def track_close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    monkeypatch.setattr(os, "open", track_open)
    monkeypatch.setattr(os, "fstat", failing_fstat)
    monkeypatch.setattr(os, "close", track_close)
    runtimes = load_runtimes(None, marks)
    monkeypatch.undo()
    assert runtimes["claude-code"].icon != checked_icon(SVG, "") and shipped is not None
    assert opened and opened == closed  # the folder's mark and the shipped ones: each closed


def test_a_runtime_files_mark_is_never_read_through_a_symbolic_link(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    outside = tmp_path / "elsewhere.svg"
    outside.write_bytes(SVG)
    folder = _owner_dir(tmp_path, 'name = "claude-code"\nbinary = "claude"\nicon = "mark.svg"\n')
    (folder / "mark.svg").symlink_to(outside)
    with caplog.at_level(logging.ERROR, "muxtower.runtimes"):
        runtime = load_runtimes(folder)["claude-code"]
    assert runtime.icon == load_runtimes(None)["claude-code"].icon  # never the linked file: the shipped mark
    assert "not a regular file (a symbolic link is not followed)" in caplog.text


def test_coloured_marks_with_gradients_masks_and_filters_load_for_every_runtime(tmp_path: Path) -> None:
    gradient_svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        b'<defs><linearGradient id="g"><stop stop-color="#B1A7FF"/>'
        b'<stop offset="1" stop-color="#3941FF"/></linearGradient>'
        b'<filter id="f"><feGaussianBlur stdDeviation="1"/></filter></defs>'
        b'<mask id="m"><rect width="24" height="24" fill="#fff"/></mask>'
        b'<g mask="url(#m)" filter="url(#f)"><path fill="url(#g)" d="M12 2 22 12 12 22 2 12Z"/></g>'
        b"</svg>"
    )
    shipped = load_runtimes(None)
    marks = _marks(tmp_path, {f"{name}.svg": gradient_svg for name in shipped})
    loaded = load_runtimes(None, marks)
    expected = checked_icon(gradient_svg, "")
    assert expected is not None
    for name in shipped:
        assert loaded[name].icon == expected
