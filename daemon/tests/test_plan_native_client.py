"""Only synthetic executables, in temporary profiles. No installed agent is used."""

import json
import logging
import os
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from muxtower.subscriptions import antigravity_client
from muxtower.subscriptions.antigravity import antigravity_windows
from muxtower.subscriptions.antigravity_client import NativeUsage
from muxtower.subscriptions.models import WindowKind
from muxtower.subscriptions.parse import limited_by
from muxtower.subscriptions.sources import Keep

NOW = datetime(2026, 1, 5, 9, tzinfo=UTC)


@pytest.fixture(autouse=True)
def asked_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(antigravity_client, "RETRY_SECONDS", 0.0)


def reply(*buckets: object) -> dict[str, object]:
    groups = [
        {
            "name": "Claude and GPT models",
            "buckets": [
                {"id": "private", "window": "weekly", "remaining_fraction": 0.75},
                {"window": "5h", "remaining_fraction": 1.0},
            ],
        },
        {"name": "Gemini Models", "buckets": list(buckets)},
        {"name": "private", "buckets": list(buckets)},
    ]
    return {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": groups}}}


def test_order_independent_groups_and_only_public_labels() -> None:
    windows = antigravity_windows(
        reply(
            {"window": "5h", "remaining_fraction": 0.95, "reset_time": "2026-01-05T14:00:00Z"},
            {"window": "weekly", "remaining_fraction": 0, "reset_time": "2026-01-12T09:00:00Z"},
        )
    )
    assert [(w.id, w.kind, w.label, w.percent) for w in windows] == [
        ("3p-weekly", WindowKind.WEEKLY_SCOPED, "Week, Claude & GPT", 25),
        ("3p-5h", WindowKind.SESSION, "5-hour, Claude & GPT", 0),
        ("gemini-5h", WindowKind.SESSION, "5-hour, Gemini", 5),
        ("gemini-weekly", WindowKind.WEEKLY, "Week, Gemini", 100),
    ]
    assert windows[1].model == "Claude & GPT" and windows[1].seconds == 18000
    assert limited_by(windows) == datetime(2026, 1, 12, 9, tzinfo=UTC)
    assert "private" not in str(windows)


def test_malformed_ambiguous_and_nearly_used_up() -> None:
    for malformed in (None, [], "bad", reply() | {"status": "FAILED"}, {"command": {}}, {"status": "SUCCESS"}):
        assert not antigravity_windows(malformed)
    bucket = {"window": "5h", "remaining_fraction": 0.00001, "reset_time": "2026-01-05T14:00:00Z"}
    assert not antigravity_windows(reply(bucket, bucket))
    for value in (True, -1, 1.01, "0", None, float("nan"), float("inf")):
        assert len(antigravity_windows(reply(bucket | {"remaining_fraction": value}))) == 2
    assert limited_by(antigravity_windows(reply(bucket))) is None
    assert [w.kind for w in antigravity_windows(reply())] == [WindowKind.WEEKLY, WindowKind.SESSION]


def fake(home: Path, body: str) -> NativeUsage:
    binary = home / "agy"
    binary.write_text(f"#!{sys.executable} -I\nimport sys,os,time\n{body}\n")
    binary.chmod(0o700)
    return NativeUsage(binary, home)


def test_default_home_fixed_command_no_project_or_inherited_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MUXTOWER_TOKEN", "private")
    monkeypatch.setenv("PYTHONPATH", "private")
    monkeypatch.setenv("GOOGLE_API_KEY", "private")
    body = f"""
assert sys.argv[1:] == ['usage','--json']
assert os.getcwd() == '/'
assert os.environ['HOME'] == {str(tmp_path)!r}
assert 'private' not in os.environ.values()
assert sys.stdin.read() == '' and not sys.stdin.isatty()
assert os.getsid(0) == os.getpid()
print({json.dumps(reply())!r})
"""
    report = fake(tmp_path, body)(NOW)
    assert report and len(report.windows) == 2
    assert str(tmp_path) not in report.model_dump_json()


@pytest.mark.parametrize(
    "body",
    [
        'print("private");print("private",file=sys.stderr);sys.exit(1)',
        'print("private")',
        "sys.stdout.buffer.write(bytes([255]))",
        'print("["*10000)',
        'print(" "*300000 + ' + repr(json.dumps(reply())) + ")",
        'print("x"*300000,file=sys.stderr);print(' + repr(json.dumps(reply())) + ")",
    ],
)
def test_no_unbounded_or_raw_output(tmp_path: Path, body: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    assert fake(tmp_path, body)(NOW) is None
    assert "private" not in caplog.text and str(tmp_path) not in caplog.text


def test_timeout_even_with_a_descendant_holding_the_pipe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(antigravity_client, "TIMEOUT_SECONDS", 0.3)
    assert fake(tmp_path, "if os.fork()==0: time.sleep(3)\nprint('{', flush=True)")(NOW) is None


def test_missing_executable_does_not_search_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake(tmp_path, "print(" + repr(json.dumps(reply())) + ")")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert NativeUsage(Path("agy"), tmp_path)(NOW) is None
    assert NativeUsage(tmp_path / "missing" / "agy", tmp_path)(NOW) is None


def test_same_binary_under_distinct_homes_has_distinct_profile_keys(tmp_path: Path) -> None:
    source = fake(tmp_path, "print(" + repr(json.dumps(reply())) + ")")
    other = tmp_path / "other"
    other.mkdir()
    a = source(NOW)
    b = NativeUsage(source.binary, other)(NOW)
    assert a and b and a.account != b.account


OK = "print(" + repr(json.dumps(reply())) + ", flush=True)"
SIGNED_OUT = "sys.exit('Error: Please sign in to view account usage. Launch the CLI without arguments to sign in.')"
# What 1.6.3 was seen to say, 20 s on, while signed in; the last one: it hangs and says nothing.
UNANSWERED = {
    "auth": "sys.exit('Error: timed out waiting for authentication')",
    "quota": "sys.exit('Error: retrieving quota summary: context deadline exceeded')",
    "crash": "sys.exit(1)",
    "hangs": "time.sleep(5)",
}


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(antigravity_client, "TIMEOUT_SECONDS", 0.5)


@pytest.mark.usefixtures("quick")
@pytest.mark.parametrize("body", UNANSWERED.values(), ids=UNANSWERED)
def test_no_answer_keeps_the_last_reading_for_a_while(tmp_path: Path, body: str) -> None:
    source = fake(tmp_path, OK)
    assert source(NOW)
    fake(tmp_path, body)
    with pytest.raises(Keep):
        source(NOW + timedelta(seconds=antigravity_client.KEEP_SECONDS - 1))
    assert source(NOW + timedelta(seconds=antigravity_client.KEEP_SECONDS)) is None  # too old to stand
    assert source(NOW) is None  # and it does not come back


@pytest.mark.usefixtures("quick")
@pytest.mark.parametrize("body", [SIGNED_OUT, 'print(\'{"status": "FAILED"}\')', "print('not json')"])
def test_signed_out_or_an_answer_not_understood_drops_the_reading(tmp_path: Path, body: str) -> None:
    source = fake(tmp_path, OK)
    assert source(NOW)
    fake(tmp_path, body)
    assert source(NOW) is None


def test_a_whole_answer_is_taken_from_a_process_that_then_hangs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(antigravity_client, "EXIT_SECONDS", 0.2)
    source = fake(tmp_path, f"open({str(tmp_path / 'pid')!r}, 'w').write(str(os.getpid()))\n{OK}\ntime.sleep(60)")
    started = time.monotonic()
    assert source(NOW)
    assert time.monotonic() - started < 10
    with pytest.raises(ProcessLookupError):  # and it is not left behind
        os.kill(int((tmp_path / "pid").read_text()), 0)


def test_with_nothing_read_yet_it_is_asked_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(antigravity_client, "RETRY_SECONDS", 30.0)
    monkeypatch.setattr(antigravity_client, "RETRY_PAUSE", 0.0)
    count = tmp_path / "count"
    source = fake(
        tmp_path,
        f"""
from pathlib import Path
seen = Path({str(count)!r})
seen.write_text((seen.read_text() if seen.exists() else "") + "x")
if len(seen.read_text()) < 3:
    {UNANSWERED["quota"]}
{OK}
""",
    )
    assert source(NOW)
    assert count.read_text() == "xxx"


@pytest.mark.usefixtures("quick")
def test_a_first_read_never_answered_reports_nothing(tmp_path: Path) -> None:
    assert fake(tmp_path, UNANSWERED["hangs"])(NOW) is None


def test_only_the_first_failure_is_asked_about_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """One that stays broken is asked once a poll: it holds up the plans read after it."""
    monkeypatch.setattr(antigravity_client, "RETRY_SECONDS", 0.5)
    monkeypatch.setattr(antigravity_client, "RETRY_PAUSE", 0.0)
    count = tmp_path / "count"
    source = fake(tmp_path, f"open({str(count)!r}, 'a').write('x')\nsys.exit(1)")
    assert source(NOW) is None
    first = len(count.read_text())
    assert first > 1
    assert source(NOW) is None
    assert len(count.read_text()) == first + 1
