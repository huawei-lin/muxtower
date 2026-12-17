"""Download only the small, static subset of SVG used for vendor marks."""

import asyncio
import re
from urllib.parse import urlsplit
from xml.parsers import expat

import httpx

from muxtower.runtimes.icons import MAX_BYTES, Icon, checked_icon

TOTAL_SECONDS = 10
_ELEMENTS = frozenset(
    {
        "svg",
        "title",
        "defs",
        "g",
        "circle",
        "path",
        "rect",
        "linearGradient",
        "radialGradient",
        "stop",
        "mask",
        "clipPath",
        "filter",
        "feFlood",
        "feBlend",
        "feGaussianBlur",
    }
)
_GEOMETRY = frozenset(
    {
        "viewBox",
        "cx",
        "cy",
        "r",
        "x",
        "y",
        "rx",
        "ry",
        "x1",
        "y1",
        "x2",
        "y2",
        "offset",
        "flood-opacity",
        "stdDeviation",
    }
)
_DIMENSIONS = frozenset({"width", "height"})
_FRAGMENT_REFS = frozenset({"mask", "filter", "clip-path"})
_IDENTIFIERS = frozenset({"id", "in", "in2", "result"})
_UNITS = frozenset({"gradientUnits", "maskUnits", "filterUnits"})
_NS = "http://www.w3.org/2000/svg "
_LOCAL_URL = re.compile(r"url\(#[A-Za-z0-9_-]+\)")
_ALLOWED_HOST = "cdn.jsdelivr.net"
_ALLOWED_PATH_PREFIX = "/npm/@lobehub/icons-static-svg/"


def _allowed(key: str, value: str) -> bool:
    if key in _GEOMETRY:
        return bool(re.fullmatch(r"[0-9., +Ee-]+", value))
    if key in _DIMENSIONS:
        return bool(re.fullmatch(r"[0-9., +Ee-]+(?:em)?", value))
    if key in {"fill", "stop-color"}:
        return bool(re.fullmatch(r"#[0-9A-Fa-f]{3,8}|none|currentColor", value) or _LOCAL_URL.fullmatch(value))
    if key in _FRAGMENT_REFS:
        return bool(_LOCAL_URL.fullmatch(value))
    if key in _IDENTIFIERS:
        return bool(re.fullmatch(r"[A-Za-z0-9_-]+", value))
    if key in {"fill-rule", "clip-rule"}:
        return value in {"evenodd", "nonzero"}
    if key in _UNITS:
        return value in {"userSpaceOnUse", "objectBoundingBox"}
    if key == "color-interpolation-filters":
        return value in {"sRGB", "linearRGB"}
    if key == "style":
        # Allow only the inert flex/line-height layout reset shipped on Lobe Icons SVGs.
        parts = [part.strip() for part in value.split(";") if part.strip()]
        return bool(parts) and all(part in {"flex:none", "line-height:1"} for part in parts)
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
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != _ALLOWED_HOST or not parsed.path.startswith(_ALLOWED_PATH_PREFIX):
        raise ValueError("unknown source")
    # CLI and synchronous routes both run outside the event loop. Bound the entire
    # exchange, including headers and a body that keeps trickling past read timeouts.
    try:
        return asyncio.run(_download(url))
    except (TimeoutError, httpx.HTTPError) as exc:
        raise ValueError("download failed") from exc


async def _download(url: str) -> Icon:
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
        return static_icon(bytes(data))
