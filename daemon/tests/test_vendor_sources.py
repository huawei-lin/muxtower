"""Synthetic resources only, with no real network transport."""

import hashlib
from contextlib import nullcontext
from unittest.mock import Mock

import httpx
import pytest

from muxtower.runtimes import vendor_sources
from muxtower.runtimes.icons import MAX_BYTES
from muxtower.runtimes.marks_client import download, static_icon
from muxtower.runtimes.vendor_sources import Source

SAMPLE = b'<svg xmlns="http://www.w3.org/2000/svg" width="1em"><defs><linearGradient id="g"/></defs></svg>'


def test_manifest_is_pinned_per_resource() -> None:
    expected = {
        "claude-code": ("claudecode-color", "color"),
        "codex": ("codex-color", "color"),
        "opencode": ("opencode", "mask"),
        "antigravity": ("antigravity-color", "color"),
    }
    assert vendor_sources.SOURCES.keys() == expected.keys()
    assert len({s.sha256 for s in vendor_sources.SOURCES.values()}) == 4
    for name, source in vendor_sources.SOURCES.items():
        filename, presentation = expected[name]
        assert source.url == f"https://cdn.jsdelivr.net/npm/@lobehub/icons-static-svg@1.107.0/icons/{filename}.svg"
        assert len(bytes.fromhex(source.sha256)) == 32
        assert source.presentation == presentation


def test_exact_url_only(monkeypatch: pytest.MonkeyPatch) -> None:
    client = Mock(side_effect=AssertionError("network"))
    monkeypatch.setattr(httpx, "AsyncClient", client)
    for source in vendor_sources.SOURCES.values():
        url = source.url
        for wrong in (
            url + "?cache=0",
            url + "#other",
            url + "\n",
            url.replace("@1.107.0", ""),
            url.replace("@1.107.0", "@latest"),
            url.replace("/icons/", "/icons/../icons/"),
            url.replace("net/", "net@example.com/"),
            url.replace("https:", "http:"),
            url.replace("net/", "net:443/"),
            url.replace("/icons/", "/other/"),
            url.replace(".svg", "%2esvg"),
            url.replace(".svg", "-other.svg"),
            "https://www.niftybuttons.com/assets/icons/claude-code.svg",
        ):
            with pytest.raises(ValueError, match="unknown source"):
                download(wrong)
    client.assert_not_called()


def pinned(data: bytes) -> Source:
    source = next(iter(vendor_sources.SOURCES.values()))
    return source.model_copy(update={"sha256": hashlib.sha256(data).hexdigest()})


@pytest.mark.parametrize(
    "data",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="x"/>',
        b"<!DOCTYPE svg>" + SAMPLE,
        b"<html/>",
        b"\xff",
        SAMPLE + b" " * MAX_BYTES,
    ],
)
def test_even_matching_bytes_must_pass_generic_checks(data: bytes) -> None:
    with pytest.raises(ValueError):
        pinned(data).verified(data)


def test_stream_checks_before_accepting_a_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    source = pinned(SAMPLE)
    monkeypatch.setattr(vendor_sources, "SOURCES", {"sample": source})

    def reply(data: bytes, encoding: str = "identity") -> None:
        response = httpx.Response(
            200,
            headers={"content-type": "image/svg+xml; charset=utf-8", "content-encoding": encoding},
            stream=httpx.ByteStream(data),
        )

        def stream(
            client: httpx.AsyncClient, method: str, url: str, headers: dict[str, str]
        ) -> nullcontext[httpx.Response]:
            assert not client.trust_env and not client.follow_redirects
            assert method == "GET" and url == source.url and headers["Accept-Encoding"] == "identity"
            return nullcontext(response)

        monkeypatch.setattr(httpx.AsyncClient, "stream", stream)

    with pytest.raises(ValueError):
        static_icon(SAMPLE)
    reply(SAMPLE)
    assert download(source.url).svg == SAMPLE
    for wrong in (SAMPLE + b" ", b'<svg xmlns="http://www.w3.org/2000/svg"/>'):
        reply(wrong)
        with pytest.raises(ValueError, match="unexpected vendor mark"):
            download(source.url)
    reply(SAMPLE, "gzip")
    with pytest.raises(ValueError, match="expected SVG"):
        download(source.url)


@pytest.mark.parametrize("suffix", ["?untrusted", "#fragment", "/../another.svg", "\n"])
def test_manifest_cannot_opt_in_to_a_different_source(suffix: str) -> None:
    entry = next(iter(vendor_sources.SOURCES.values())).model_dump()
    with pytest.raises(ValueError):
        Source.model_validate({**entry, "url": entry["url"] + suffix})
    with pytest.raises(ValueError):
        Source.model_validate({**entry, "url": entry["url"].replace("cdn.jsdelivr.net", "example.com")})
