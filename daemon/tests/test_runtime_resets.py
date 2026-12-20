"""A limit's reset time as an agent's screen says it, read by a rule's `resets_formats` (`runtimes/resets.py`)."""

import tomllib
import warnings
from datetime import datetime
from importlib import resources
from zoneinfo import ZoneInfo

import pytest

from muxtower.runtimes.resets import checked_format, reset_time

ZONE = ZoneInfo("America/Los_Angeles")
FORMATS = ["%b %d at %I:%M %p", "%b %d at %I %p", "%I:%M %p", "%I %p"]
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=ZONE)


def at(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=ZONE)  # type: ignore[misc]


@pytest.mark.parametrize(
    ("text", "now", "expected"),
    [
        ("Dec 21 at 10:11 PM", NOW, at(2026, 12, 21, 22, 11)),
        ("Dec 21 at 10 PM", NOW, at(2026, 12, 21, 22, 0)),
        ("Dec 21 at 9:05 AM", NOW, at(2026, 12, 21, 9, 5)),
        ("Dec  21  at 10:11 pm", NOW, at(2026, 12, 21, 22, 11)),  # spacing and case as a narrow pane may show
        ("Jan 2 at 1 AM", datetime(2026, 12, 31, 23, 0, tzinfo=ZONE), at(2027, 1, 2, 1, 0)),  # into next year
        ("Dec 20 at 11:30 AM", NOW, at(2026, 12, 20, 11, 30)),  # just gone: stays past, never next year
        ("Mar 9 at 3 PM", NOW, at(2027, 3, 9, 15, 0)),  # after a clock change: that day's offset
        ("10:11 PM", NOW, at(2026, 12, 20, 22, 11)),  # a time alone: today
        ("9 AM", NOW, at(2026, 12, 21, 9, 0)),  # gone today: tomorrow
        ("Feb 29 at 1 PM", datetime(2028, 1, 5, tzinfo=ZONE), at(2028, 2, 29, 13, 0)),  # a leap year's
    ],
)
def test_read_in_local_time(text: str, now: datetime, expected: datetime) -> None:
    found = reset_time(text, FORMATS, now, ZONE)
    assert found == expected and found is not None and found.utcoffset() == expected.utcoffset()


@pytest.mark.parametrize("text", ["", "soon", "Dec 41 at 10 PM", "Dec 21 at 13 PM", "Feb 29 at 1 PM"])
def test_unreadable_is_none(text: str) -> None:
    assert reset_time(text, FORMATS, NOW, ZONE) is None  # 2026 has no 29 February, nor 2027


def test_without_a_zone_this_machines_local_time() -> None:
    found = reset_time("Dec 21 at 10:11 PM", FORMATS, NOW)
    assert found is not None and found.tzinfo is not None
    assert found.replace(tzinfo=None) == datetime(2026, 12, 21, 22, 11)


@pytest.mark.parametrize("fmt", ["%b %d", "%Y-%m-%d", "%Q %H"])
def test_a_format_must_read_an_hour_and_be_strptimes(fmt: str) -> None:
    with pytest.raises(ValueError, match="reset format"):
        checked_format(fmt)


def test_another_locale_never_raises() -> None:
    import locale

    before = locale.setlocale(locale.LC_TIME)
    for name in ("de_DE.UTF-8", "fr_FR.UTF-8", "ja_JP.UTF-8", "es_ES.UTF-8", "de_DE", "fr_FR"):
        try:
            locale.setlocale(locale.LC_TIME, name)
            break
        except locale.Error:
            continue
    else:
        pytest.skip("no non-English LC_TIME locale on this machine")
    try:
        found = reset_time("Dec 21 at 10:11 PM", FORMATS, NOW, ZONE)
        assert found is None or found == at(2026, 12, 21, 22, 11)
    finally:
        locale.setlocale(locale.LC_TIME, before)


def shipped_formats() -> list[tuple[str, str]]:
    """Every `resets_formats` entry of every shipped runtime file, read from the files themselves."""
    found = []
    for file in sorted((resources.files("muxtower.runtimes") / "defaults").iterdir(), key=lambda f: f.name):
        if file.name.endswith(".toml"):
            for rule in tomllib.loads(file.read_text()).get("rules", []):
                found += [(f"{file.name} {rule['name']}", fmt) for fmt in rule.get("resets_formats", [])]
    return found


@pytest.mark.parametrize(("where", "fmt"), shipped_formats())
def test_every_shipped_format_is_read_without_a_warning(where: str, fmt: str) -> None:
    # Python 3.13 and 3.14 warn on a day without a year, which 3.15 refuses: a warning here fails as 3.15 would.
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert checked_format(fmt) == fmt, where


def test_shipped_formats_are_found() -> None:
    assert any(where.startswith("antigravity.toml quota-") for where, _ in shipped_formats())


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Dec 21 at 10:11 PM", at(2026, 12, 21, 22, 11)),  # as captured, banner and dialog alike
        ("Dec 21 at 10 PM", at(2026, 12, 21, 22, 0)),
        ("10:11 PM", at(2026, 12, 20, 22, 11)),
    ],
)
def test_captured_strings_are_read_without_a_warning(text: str, expected: datetime) -> None:
    formats = [fmt for where, fmt in shipped_formats() if where == "antigravity.toml quota-limit"]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert reset_time(text, formats, NOW, ZONE) == expected
