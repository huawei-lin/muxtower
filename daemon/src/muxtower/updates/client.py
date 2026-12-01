"""The two public JSON files asked, over HTTPS, with a generic User-Agent and nothing else: no version, no id,
no cookie. A failure is an Unavailable naming the host, logged by no one (the hub may have no internet)."""

from typing import Any

import httpx

from muxtower.errors import Unavailable

PYPI_URL = "https://pypi.org/pypi/muxtower/json"
IMPORTANT_URL = "https://muxtower.dev/important-releases.json"
USER_AGENT = "muxtower"
TIMEOUT_SECONDS = 15.0


class ReleaseClient:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.transport = transport  # tests: a fake; never a real host there

    def pypi(self) -> Any:
        return self._get(PYPI_URL)

    def important(self) -> Any:
        return self._get(IMPORTANT_URL)

    def _get(self, url: str) -> Any:
        host = httpx.URL(url).host
        try:
            with httpx.Client(transport=self.transport, timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
                response = client.get(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise Unavailable(f"{host}: {type(exc).__name__}") from None
        if response.status_code != 200:
            raise Unavailable(f"{host} answered {response.status_code}")
        try:
            return response.json()
        except ValueError:
            raise Unavailable(f"{host} answered no JSON") from None
