"""The providers' usage endpoints, over HTTPS. Only these three URLs are ever asked: no sign-in, no refresh.

A failure is an Unavailable that says which host and how, never the reply's body or the request's headers."""

import json
import os
import subprocess
from typing import Any

import httpx

from muxtower.errors import Unavailable
from muxtower.subscriptions.ports import Secret

CLAUDE_USAGE = "https://api.anthropic.com/api/oauth/usage"
CLAUDE_PROFILE = "https://api.anthropic.com/api/oauth/profile"
CODEX_USAGE = "https://chatgpt.com/backend-api/wham/usage"
TIMEOUT_SECONDS = 15.0
NOT_SIGNED_IN = ("not signed in", "not logged in", "not authenticated")


def redact(text: str, token: Secret) -> str:
    return text.replace(token.value, "***") if token.value else text


class ProviderClient:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.transport = transport  # tests: a fake; never a real host there

    def claude_usage(self, token: Secret) -> Any:
        return self._get(CLAUDE_USAGE, token, {"anthropic-beta": "oauth-2025-04-20"})

    def claude_profile(self, token: Secret) -> Any:
        return self._get(CLAUDE_PROFILE, token, {"anthropic-beta": "oauth-2025-04-20"})

    def codex_usage(self, token: Secret, account_id: str) -> Any:
        return self._get(CODEX_USAGE, token, {"ChatGPT-Account-Id": account_id})

    def antigravity_usage(self, binary: str) -> Any:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("TMUX", "MUXTOWER_"))}
        try:
            done = subprocess.run(  # noqa: S603 - fixed CLI subcommand, no shell
                [binary, "usage", "--json"],
                capture_output=True,
                text=True,
                env=env,
                timeout=TIMEOUT_SECONDS,
                check=False,
            )
        except FileNotFoundError:
            return None
        except subprocess.TimeoutExpired:
            raise Unavailable("agy usage timed out") from None
        except OSError as exc:
            raise Unavailable(f"agy usage failed: {type(exc).__name__}") from None
        combined = f"{done.stdout}\n{done.stderr}".lower()
        if any(phrase in combined for phrase in NOT_SIGNED_IN):
            return None
        if done.returncode != 0:
            raise Unavailable(f"agy usage exited {done.returncode}")
        try:
            return json.loads(done.stdout)
        except ValueError:
            raise Unavailable("agy usage answered no JSON") from None

    def _get(self, url: str, token: Secret, headers: dict[str, str]) -> Any:
        host = httpx.URL(url).host
        try:
            with httpx.Client(transport=self.transport, timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
                response = client.get(url, headers={"Authorization": f"Bearer {token.value}", **headers})
        except httpx.HTTPError as exc:
            raise Unavailable(redact(f"{host}: {type(exc).__name__}: {exc}", token)) from None
        if response.status_code in (401, 403):
            raise Unavailable(f"{host} refused the sign-in ({response.status_code}); the CLI signs in again itself")
        if response.status_code != 200:
            raise Unavailable(f"{host} answered {response.status_code}")
        try:
            return response.json()
        except ValueError:
            raise Unavailable(f"{host} answered no JSON") from None
