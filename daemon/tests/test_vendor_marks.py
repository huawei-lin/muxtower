"""Only made-up marks and local responses."""

import asyncio
import hashlib
from contextlib import nullcontext
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes import vendor_sources
from muxtower.runtimes.icons import RuntimeIcons
from muxtower.runtimes.marks_client import download, static_icon
from muxtower.runtimes.vendor_marks import Marks

SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="5" fill="#123456"/><path d="M0 0L1 1" fill="#abc"/></svg>'


@pytest.mark.parametrize(
    "content",
    [
        b"<script/>",
        b"<foreignObject/>",
        b'<circle onclick="x"/>',
        b"<style/>",
        b'<path style="fill:url(x)"/>',
        b'<path href="#x"/>',
        b'<path fill="url(https://example.com)"/>',
        b'<path xmlns:x="urn:x" x:href="x"/>',
        b'<?xml-stylesheet href="x"?>',
        b"<image/>",
        b"<title>&amp;</title>",
        b"<animate/>",
    ],
)
def test_only_static_shapes(content: bytes) -> None:
    with pytest.raises(ValueError):
        static_icon(SVG.replace(b"</svg>", content + b"</svg>"))


def test_source_and_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    for url in ["http://example.com", "https://example.com"]:
        with pytest.raises(ValueError):
            download(url)
    from muxtower.runtimes import marks_client

    source = next(iter(Marks(Path("."), download).urls.values()))
    for code, kind, data in [
        (302, "image/svg+xml", SVG),
        (200, "text/html", SVG),
        (200, "image/svg+xml", SVG + b" " * 65536),
        (200, "image/svg+xml", b"<!DOCTYPE svg>" + SVG),
    ]:
        response = httpx.Response(
            code, headers={"content-type": kind, "location": "https://example.com"}, stream=httpx.ByteStream(data)
        )
        monkeypatch.setattr(
            marks_client.httpx.AsyncClient, "stream", lambda *a, response=response, **kw: nullcontext(response)
        )
        with pytest.raises(ValueError):
            download(source)


@pytest.fixture
def synthetic_pins(monkeypatch: pytest.MonkeyPatch) -> None:
    """The injected downloader returns this test's local shape for each resource."""
    pins = {
        name: source.model_copy(update={"sha256": hashlib.sha256(SVG).hexdigest()})
        for name, source in vendor_sources.SOURCES.items()
    }
    monkeypatch.setattr(vendor_sources, "SOURCES", pins)


@pytest.mark.usefixtures("synthetic_pins")
def test_ownership_and_live_api(app: FastAPI, client: TestClient, auth: dict[str, str]) -> None:
    marks: Marks = app.state.vendor_marks
    names = list(marks.urls)
    calls = []

    def fetch(url: str):
        calls.append(url)
        return static_icon(SVG)

    marks.fetch = fetch
    endpoint = "/v1/runtimes/marks"
    assert client.get(endpoint, headers=auth).json()["enabled"] is False
    assert not calls
    marks.directory.mkdir(exist_ok=True, parents=True)
    owner = marks.directory / f"{names[0]}.svg"
    owner.write_bytes(SVG)
    result = client.put(endpoint, json={"enabled": True}, headers=auth).json()
    assert names[0] not in result["logos"]
    assert len(calls) == len(names) - 1
    icon = result["logos"][names[1]]["icon"]
    assert client.get(f"/v1/runtimes/icons/{icon}", headers=auth).content == SVG
    downloaded = marks.directory / f"{names[1]}.svg"
    downloaded.write_bytes(SVG + b" ")
    assert not client.put(endpoint, json={"enabled": False}, headers=auth).json()["logos"]
    assert owner.read_bytes() == SVG and downloaded.read_bytes() == SVG + b" "


@pytest.mark.usefixtures("synthetic_pins")
def test_off_and_failure(tmp_path: Path) -> None:
    icons = RuntimeIcons()
    marks = Marks(tmp_path, lambda _: static_icon(SVG))
    assert marks.change(True, icons).logos
    assert not marks.change(False, icons).logos
    assert not list(tmp_path.glob("*.svg"))

    def fail(_: str):
        raise ValueError("private detail")

    marks.fetch = fail
    result = marks.change(True, icons)
    assert result.error and "private" not in result.error and not result.logos


def test_total_deadline_cancels_a_trickling_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    from muxtower.runtimes import marks_client

    class Trickle(httpx.AsyncByteStream):
        async def __aiter__(self):
            for byte in SVG:
                yield bytes([byte])
                await asyncio.sleep(0)

    response = httpx.Response(200, headers={"content-type": "image/svg+xml"}, stream=Trickle())
    monkeypatch.setattr(httpx.AsyncClient, "stream", lambda *a, **kw: nullcontext(response))
    # Expire on the first yield to the event loop, without depending on wall time.
    monkeypatch.setattr(marks_client, "TOTAL_SECONDS", 0)
    source = next(iter(Marks(Path("."), download).urls.values()))
    with pytest.raises(ValueError) as error:
        download(source)
    assert isinstance(error.value.__cause__, TimeoutError)
    assert response.num_bytes_downloaded == 1


@pytest.mark.usefixtures("synthetic_pins")
def test_interrupted_install_is_removable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from muxtower.runtimes import vendor_marks

    marks = Marks(tmp_path, lambda _: static_icon(SVG))
    write = vendor_marks._write

    def interrupt(path: Path, data: bytes, *, replace: bool = False) -> None:
        if path.suffix == ".svg":
            assert marks.read().hashes[path.stem] == vendor_marks._hash(data)
            write(path, data)
            raise InterruptedInstall
        write(path, data, replace=replace)

    class InterruptedInstall(RuntimeError):
        pass

    with monkeypatch.context() as patch:
        patch.setattr(vendor_marks, "_write", interrupt)
        with pytest.raises(InterruptedInstall):
            marks.change(True, RuntimeIcons())
    assert list(tmp_path.glob("*.svg"))
    restarted = Marks(tmp_path, lambda _: pytest.fail("unexpected fetch"))
    assert not restarted.change(False, RuntimeIcons()).error
    assert not list(tmp_path.glob("*.svg"))


@pytest.mark.usefixtures("synthetic_pins")
def test_broken_record_keeps_files_and_allows_new_downloads(tmp_path: Path) -> None:
    marks = Marks(tmp_path, lambda _: static_icon(SVG))
    icons = RuntimeIcons()
    name = next(iter(marks.urls))
    existing = tmp_path / f"{name}.svg"
    existing.write_bytes(SVG)
    marks.record.write_bytes(b"{")
    assert not marks.change(False, icons).error
    assert existing.read_bytes() == SVG
    marks.record.write_bytes(b"{")
    result = marks.change(True, icons)
    assert result.enabled and not result.error and result.logos and name not in result.logos
    assert not marks.change(False, icons).error
    assert existing.read_bytes() == SVG


@pytest.mark.usefixtures("synthetic_pins")
def test_linked_directory_and_linked_files(tmp_path: Path) -> None:
    directory = tmp_path / "dotfiles"
    directory.mkdir()
    link = tmp_path / "marks"
    link.symlink_to(directory, target_is_directory=True)
    marks = Marks(link, lambda _: static_icon(SVG))
    icons = RuntimeIcons()
    first, second, *_ = marks.urls
    target = tmp_path / "owner.svg"
    target.write_bytes(SVG)
    user = directory / f"{first}.svg"
    user.symlink_to(target)
    result = marks.change(True, icons)
    assert first not in result.logos and second in result.logos
    replaced = directory / f"{second}.svg"
    replaced.unlink()
    replaced.symlink_to(target)
    assert not marks.change(False, icons).error
    assert user.is_symlink() and replaced.is_symlink() and target.read_bytes() == SVG
