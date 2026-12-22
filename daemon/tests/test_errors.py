"""What kind of failure ended a turn: by the agent's own code, else by its own words (`runtimes/errors.py`)."""

import logging
import textwrap
from datetime import UTC, datetime
from pathlib import Path

import pytest

from muxtower.runtimes.errors import ErrorKind as K
from muxtower.runtimes.spec import load_runtimes

RUNTIMES = load_runtimes(None)
NOW = datetime(2026, 1, 5, 12, tzinfo=UTC)
CODEX_LIMIT = "You've hit your usage limit. Visit https://example.com/usage or try again at "
SAID = [
    ("codex", "unauthorized", "Whatever it says.", K.LOGIN_REQUIRED, None),
    ("codex", None, "Your access token could not be refreshed. Please sign in again.", K.LOGIN_REQUIRED, None),
    ("codex", None, "Please log out and sign in again.", K.LOGIN_REQUIRED, None),
    ("codex", "usage_limit_exceeded", CODEX_LIMIT + "3:07 PM.", K.USAGE_LIMIT,
     datetime(2026, 1, 5, 15, 7, tzinfo=UTC)),
    ("codex", None, CODEX_LIMIT + "Jan 7th, 2026 3:07 PM.", K.USAGE_LIMIT, datetime(2026, 1, 7, 15, 7, tzinfo=UTC)),
    ("codex", None, CODEX_LIMIT + "Jan 22nd, 2026 3:07 AM.", K.USAGE_LIMIT, datetime(2026, 1, 22, 3, 7, tzinfo=UTC)),
    ("codex", "gateway_spend_limit_exceeded", "", K.USAGE_LIMIT, None),
    ("codex", "http_connection_failed", None, K.CONNECTION, None),
    ("codex", "a_code_of_a_later_version", "It broke.", K.UNKNOWN, None),
    # A code wins over words that say another thing.
    ("codex", "server_overloaded", "Overloaded. You may have to sign in again.", K.CONNECTION, None),
    ("claude-code", "rate_limit", "API Error: Rate limit reached", K.RATE_LIMITED, None),
    ("claude-code", "rate_limit", "You've hit your limit · resets 3pm", K.USAGE_LIMIT,
     datetime(2026, 1, 5, 15, tzinfo=UTC)),
    ("claude-code", "rate_limit", "You've hit your weekly limit · resets Jan 8, 10:30am", K.USAGE_LIMIT,
     datetime(2026, 1, 8, 10, 30, tzinfo=UTC)),
    ("claude-code", "authentication_failed", None, K.LOGIN_REQUIRED, None),
    ("claude-code", None, "Not logged in · Please run /login", K.LOGIN_REQUIRED, None),
    ("claude-code", "billing_error", None, K.SUBSCRIPTION, None),
    ("claude-code", "server_error", "API Error: Overloaded", K.CONNECTION, None),
    ("claude-code", None, "API Error: Connection refused", K.CONNECTION, None),
    ("claude-code", "max_output_tokens", "API Error: too long", K.UNKNOWN, None),
    ("antigravity", None, "Quota limit reached. Resets Jan 6 at 9 AM", K.USAGE_LIMIT,
     datetime(2026, 1, 6, 9, tzinfo=UTC)),
    ("opencode", None, "ProviderError: it broke", K.UNKNOWN, None),
]  # fmt: skip


@pytest.mark.parametrize(("runtime", "code", "text", "kind", "resets"), SAID)
def test_a_failure_is_read_by_its_code_then_its_words(
    runtime: str, code: str | None, text: str | None, kind: K, resets: datetime | None
) -> None:
    said = RUNTIMES[runtime].errors.read(code, text, NOW)
    assert (said.kind, said.resets_at) == (kind, resets)


@pytest.mark.parametrize("width", [16, 24, 40, 80])
def test_its_words_read_the_same_wrapped_at_any_width(width: int) -> None:
    for runtime, code, text, kind, resets in SAID:
        for indent in ("", "  "):
            wrapped = "\n".join(textwrap.wrap(text or "", width, subsequent_indent=indent, break_long_words=False))
            said = RUNTIMES[runtime].errors.read(code, wrapped, NOW)
            assert (said.kind, said.resets_at) == (kind, resets), wrapped


def test_an_owners_file_adds_a_code_and_a_bad_entry_goes_alone(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "codex.toml").write_text("""name = "codex"
[errors.codes]
rate_limited = ["slow_down"]
no_such_kind = ["x"]
[[errors.text]]
name = "broken"
kind = "connection"
pattern = "("
[[errors.text]]
name = "proxy"
kind = "connection"
pattern = "proxy down"
""")
    with caplog.at_level(logging.ERROR, "muxtower.runtimes"):
        errors = load_runtimes(tmp_path)["codex"].errors
    assert errors.read("slow_down", None).kind == K.RATE_LIMITED
    assert errors.read(None, "proxy down").kind == K.CONNECTION
    assert errors.read("unauthorized", None).kind == K.LOGIN_REQUIRED  # the shipped ones stay
    assert "no_such_kind" in caplog.text and "broken" in caplog.text
