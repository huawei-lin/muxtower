"""Only synthetic executables, in temporary profiles. No installed agent is used."""

import json
import logging
import sys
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
    assert fake(tmp_path, "if os.fork()==0: time.sleep(3)\nprint(" + repr(json.dumps(reply())) + ")")(NOW) is None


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


def test_a_slow_reply_keeps_the_last_reading_for_a_while_and_a_failed_one_does_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(antigravity_client, "TIMEOUT_SECONDS", 0.5)
    ok = "print(" + repr(json.dumps(reply())) + ")"
    source = fake(tmp_path, ok)
    assert source(NOW)
    fake(tmp_path, "time.sleep(5)")
    with pytest.raises(Keep):
        source(NOW + timedelta(seconds=antigravity_client.KEEP_SECONDS - 1))
    assert source(NOW + timedelta(seconds=antigravity_client.KEEP_SECONDS)) is None  # too old to stand
    fake(tmp_path, ok)
    assert source(NOW)
    fake(tmp_path, "sys.exit(1)")  # it may have signed out
    assert source(NOW) is None
    fake(tmp_path, "time.sleep(5)")
    assert source(NOW) is None


def test_its_own_time_out_keeps_the_last_reading_and_signed_out_does_not(tmp_path: Path) -> None:
    source = fake(tmp_path, "print(" + repr(json.dumps(reply())) + ")")
    assert source(NOW)
    fake(tmp_path, "sys.exit('Error: timed out waiting for authentication')")
    with pytest.raises(Keep):
        source(NOW)
    fake(tmp_path, "sys.exit('Error: Please sign in to view account usage.')")
    assert source(NOW) is None


def test_with_nothing_read_yet_a_slow_reply_is_asked_for_once_more(tmp_path: Path) -> None:
    body = "print(" + repr(json.dumps(reply())) + ")"
    source = fake(
        tmp_path,
        f"""
from pathlib import Path
tried = Path({str(tmp_path / "tried")!r})
if not tried.exists():
    tried.touch()
    sys.exit('Error: timed out waiting for authentication')
{body}
""",
    )
    assert source(NOW)


def test_a_first_reply_that_is_slow_reports_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(antigravity_client, "TIMEOUT_SECONDS", 0.3)
    assert fake(tmp_path, "time.sleep(5)")(NOW) is None
