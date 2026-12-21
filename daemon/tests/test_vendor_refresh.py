"""New installs, old caches, partial retries and owner marks, all offline."""

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes import vendor_sources
from muxtower.runtimes.icons import Icon, RuntimeIcons, checked_icon
from muxtower.runtimes.spec import load_runtimes
from muxtower.runtimes.vendor_marks import Marks

LEGACY = b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M1 1"/></svg>'
OWNER = b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="2"/></svg>'
ENDPOINT = "/v1/runtimes/marks"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def icon(data: bytes) -> Icon:
    result = checked_icon(data, "fixture")
    assert result
    return result


@pytest.fixture
def samples(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    monkeypatch.setattr("muxtower.app.download", lambda _: pytest.fail("unexpected network access"))
    data = {
        name: f'<svg xmlns="http://www.w3.org/2000/svg" width="1em"><title>Sample {i}</title></svg>'.encode()
        for i, name in enumerate(vendor_sources.SOURCES)
    }
    pins = {
        name: source.model_copy(update={"sha256": digest(data[name])})
        for name, source in vendor_sources.SOURCES.items()
    }
    monkeypatch.setattr(vendor_sources, "SOURCES", pins)
    return data


def test_upgrade_refresh_and_retry(
    app: FastAPI, client: TestClient, auth: dict[str, str], samples: dict[str, bytes]
) -> None:
    marks: Marks = app.state.vendor_marks
    old, missing, owner, ready = samples
    calls = []

    def fetch(url: str) -> Icon:
        calls.append(url)
        assert url == marks.urls[missing]
        return icon(LEGACY if len(calls) == 1 else samples[missing])

    marks.fetch = fetch
    marks.directory.mkdir(exist_ok=True, parents=True)
    for name, data in [(old, LEGACY), (owner, OWNER), (ready, samples[ready])]:
        (marks.directory / f"{name}.svg").write_bytes(data)
    marks.record.write_text(
        json.dumps({"enabled": True, "hashes": {old: digest(LEGACY), ready: digest(samples[ready])}})
    )
    status = client.get(ENDPOINT, headers=auth).json()
    assert status["enabled"] and not status["error"] and not calls
    assert status["logos"][old]["presentation"] == "legacy"
    assert status["logos"][ready]["presentation"] == vendor_sources.SOURCES[ready].presentation
    assert client.put(ENDPOINT, json={"enabled": True}).status_code == 401 and not calls

    def refresh() -> dict[str, Any]:
        body = client.put(ENDPOINT, json={"enabled": True}, headers=auth).json()
        assert isinstance(body, dict)
        return body

    failed = refresh()
    assert failed["error"] and "https" not in failed["error"] and failed["logos"] == status["logos"]
    assert not (marks.directory / f"{missing}.svg").exists()
    assert client.get(ENDPOINT, headers=auth).json() == failed and len(calls) == 1
    updated = refresh()
    assert not updated["error"] and set(updated["logos"]) == {old, missing, ready}
    assert refresh() == updated and len(calls) == 2
    assert (marks.directory / f"{old}.svg").read_bytes() == LEGACY
    assert (marks.directory / f"{owner}.svg").read_bytes() == OWNER


def test_cold_node_keeps_its_shapes_and_local_overrides(
    samples: dict[str, bytes], tmp_path: Path, make_app: Callable[..., FastAPI]
) -> None:
    config = tmp_path / "config"
    by_url = {source.url: samples[name] for name, source in vendor_sources.SOURCES.items()}
    marks = Marks(config / "marks", lambda url: icon(by_url[url]))
    result = marks.change(True, RuntimeIcons())
    assert not result.error and set(result.logos) == set(samples)
    assert {k: v.presentation for k, v in result.logos.items()} == {
        k: v.presentation for k, v in vendor_sources.SOURCES.items()
    }
    shipped = load_runtimes(None)
    local = load_runtimes(None, marks.directory, managed=marks.read().hashes)
    for name in samples:
        assert local[name].icon == shipped[name].icon
    edited, overlay, *_ = samples
    (marks.directory / f"{edited}.svg").write_bytes(OWNER)
    folder = config / "runtimes"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{overlay}.toml").write_text(f'name="{overlay}"\nicon="custom.svg"\n')
    (folder / "custom.svg").write_bytes(OWNER)
    cold = make_app(config_dir=config)
    hello = cold.state.hub.hello()
    sent = {r.name: r.icon for r in hello.runtimes}
    for name in samples:
        assert sent[name] == (icon(OWNER).id if name in (edited, overlay) else result.logos[name].shape)
    assert not set(samples.values()).intersection(f.svg.encode() for f in hello.icons)
    restarted: Marks = cold.state.vendor_marks
    restarted.fetch = lambda url: pytest.fail("unexpected download")
    cached = restarted.status(RuntimeIcons())
    assert edited not in cached.logos and cached.logos[overlay].shape != sent[overlay]
    assert not restarted.change(False, RuntimeIcons()).error
    assert (marks.directory / f"{edited}.svg").read_bytes() == OWNER
    assert (folder / "custom.svg").read_bytes() == OWNER


def test_foreign_pin_and_bad_cache_do_not_hide_other_marks(samples: dict[str, bytes], tmp_path: Path) -> None:
    marks = Marks(tmp_path, lambda _: pytest.fail("unexpected download"))
    wrong, bad, good, other = samples
    files = {wrong: samples[other], bad: OWNER.replace(b"<circle", b'<circle style="fill:red"'), good: samples[good]}
    for name, data in files.items():
        (tmp_path / f"{name}.svg").write_bytes(data)
    marks.record.write_text(
        json.dumps({"enabled": True, "hashes": {name: digest(data) for name, data in files.items()}})
    )
    icons = RuntimeIcons()
    state = marks.status(icons)
    assert state.error and set(state.logos) == {good}
    assert icons.get(icon(samples[other]).id) is None
    assert icons.get(state.logos[good].icon) == samples[good]


def test_wrong_resource_never_published_and_refresh_only_fetches_missing(
    tmp_path: Path, samples: dict[str, bytes]
) -> None:
    first, second, *_ = samples
    by_url = {source.url: samples[name] for name, source in vendor_sources.SOURCES.items()}
    calls = []

    def fetch(url: str) -> Icon:
        calls.append(url)
        if url == vendor_sources.SOURCES[first].url and calls.count(url) == 1:
            return icon(samples[second])
        return icon(by_url[url])

    marks = Marks(tmp_path, fetch)
    icons = RuntimeIcons()
    result = marks.change(True, icons)
    assert result.error and set(result.logos) == set(samples) - {first}
    assert first not in marks.read().hashes and not (tmp_path / f"{first}.svg").exists()
    assert len(calls) == len(samples)
    retry = marks.change(True, icons)
    assert not retry.error and set(retry.logos) == set(samples)
    assert len(calls) == len(samples) + 1 and calls[-1] == marks.urls[first]
    assert marks.change(True, icons) == retry and len(calls) == len(samples) + 1


def test_refresh_replaces_unusable_managed_cache_but_keeps_owner_and_legacy_files(
    tmp_path: Path, samples: dict[str, bytes]
) -> None:
    stale, wrong, legacy, owner = samples
    stale_svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="1em" style="flex:none"><path d="M1 1"/></svg>'
    owner_bad = OWNER.replace(b"<circle", b'<circle style="fill:red"')
    for name, data in [(stale, stale_svg), (wrong, samples[legacy]), (legacy, LEGACY), (owner, owner_bad)]:
        (tmp_path / f"{name}.svg").write_bytes(data)
    record = tmp_path / ".vendor-marks.json"
    record.write_text(
        json.dumps(
            {
                "enabled": True,
                "hashes": {stale: digest(stale_svg), wrong: digest(samples[legacy]), legacy: digest(LEGACY)},
            }
        )
    )
    by_url = {source.url: samples[name] for name, source in vendor_sources.SOURCES.items()}
    calls: list[str] = []

    def fetch(url: str) -> Icon:
        calls.append(url)
        if url == vendor_sources.SOURCES[stale].url and calls.count(url) == 1:
            raise ValueError("temporary failure")
        return icon(by_url[url])

    marks = Marks(tmp_path, fetch)
    icons = RuntimeIcons()
    # Before refresh: stale and wrong fail status validation; legacy remains usable.
    before = marks.status(icons)
    assert before.error and set(before.logos) == {legacy}

    # First refresh heals `wrong`, keeps ownership of `stale` on transient error, and leaves `legacy` + `owner` intact.
    partial = marks.change(True, icons)
    assert partial.error and set(partial.logos) == {wrong, legacy}
    assert marks.read().hashes[stale] == digest(stale_svg)
    assert (tmp_path / f"{stale}.svg").read_bytes() == stale_svg
    assert (tmp_path / f"{legacy}.svg").read_bytes() == LEGACY
    assert (tmp_path / f"{owner}.svg").read_bytes() == owner_bad

    # Second refresh succeeds for `stale`, clears error, and never re-fetches `wrong` or `legacy`.
    healed = marks.change(True, icons)
    assert not healed.error and set(healed.logos) == {stale, wrong, legacy}
    assert (tmp_path / f"{stale}.svg").read_bytes() == samples[stale]
    assert (tmp_path / f"{owner}.svg").read_bytes() == owner_bad
    assert calls == [marks.urls[stale], marks.urls[wrong], marks.urls[stale]]
