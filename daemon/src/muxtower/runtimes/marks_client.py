"""Download pinned marks. Keep the static subset for validating legacy files."""

import asyncio
import re
from xml.parsers import expat

import httpx

from muxtower.runtimes import vendor_sources
from muxtower.runtimes.icons import MAX_BYTES, Icon, checked_icon

TOTAL_SECONDS = 10
_ELEMENTS = frozenset({"svg", "title", "g", "circle", "path", "rect"})
_GEOMETRY = frozenset({"width", "height", "viewBox", "cx", "cy", "r", "x", "y", "rx", "ry"})
_NS = "http://www.w3.org/2000/svg "


def _allowed(key: str, value: str) -> bool:
    if key in _GEOMETRY:
        return bool(re.fullmatch(r"[0-9., +Ee-]+", value))
    if key == "fill":
        return bool(re.fullmatch(r"#[0-9A-Fa-f]{3,8}|none", value))
    if key == "fill-rule":
        return value in {"evenodd", "nonzero"}
    if key == "d":
        return bool(re.fullmatch(r"[MmZzLlHhVvCcSsQqTtAaEe0-9., +\r\n\t-]+", value))
    if key == "transform":
        return all(
            re.fullmatch(r"(translate|scale|rotate|matrix)\([0-9.Ee, +-]+", part.strip())
            for part in value.removesuffix(")").split(")")
        ) and value.endswith(")")
    return False


def static_icon(data: bytes) -> Icon:
    icon = checked_icon(data, "vendor mark")
    if not icon or b"&" in data:
        raise ValueError("invalid SVG")

    def start(name: str, attrs: dict[str, str]) -> None:
        if (
            not name.startswith(_NS)
            or name[len(_NS) :] not in _ELEMENTS
            or not all(_allowed(key, value) for key, value in attrs.items())
        ):
            raise ValueError("unsupported SVG")

    def refuse(*_: object) -> None:
        raise ValueError("unsupported XML instruction")

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.StartElementHandler = start
    parser.ProcessingInstructionHandler = refuse
    parser.XmlDeclHandler = refuse
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        raise ValueError("invalid SVG") from exc
    return icon


def download(url: str) -> Icon:
    source = next((item for item in vendor_sources.SOURCES.values() if item.url == url), None)
    if source is None:
        raise ValueError("unknown source")
    # CLI and synchronous routes both run outside the event loop. Bound the entire
    # exchange, including headers and a body that keeps trickling past read timeouts.
    try:
        return source.verified(asyncio.run(_download(source.url)))
    except (TimeoutError, httpx.HTTPError) as exc:
        raise ValueError("download failed") from exc


async def _download(url: str) -> bytes:
    async with (
        asyncio.timeout(TOTAL_SECONDS),
        httpx.AsyncClient(timeout=4, follow_redirects=False, trust_env=False) as client,
        client.stream("GET", url, headers={"User-Agent": "muxtower", "Accept-Encoding": "identity"}) as response,
    ):
        if (
            response.status_code != 200
            or response.headers.get("content-type", "").partition(";")[0].strip().lower() != "image/svg+xml"
            or response.headers.get("content-encoding", "identity") != "identity"
        ):
            raise ValueError("expected SVG")
        data = bytearray()
        async for chunk in response.aiter_raw(chunk_size=4096):
            if len(data) + len(chunk) > MAX_BYTES:
                raise ValueError("too large")
            data.extend(chunk)
        return bytes(data)
