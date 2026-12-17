"""Pinned display copies use artificial layers. Downloads and owner files stay intact."""

import hashlib
from pathlib import Path

import pytest

from muxtower.runtimes import vendor_sources
from muxtower.runtimes.icons import RuntimeIcons
from muxtower.runtimes.vendor_marks import Marks, Record

FRAME = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><title>Sample</title>'
BASE = b'<path d="M0 0" fill="#fff"></path>'
ART = b'<path d="M4 4" fill="url(#g)"></path><defs><linearGradient id="g"/></defs></svg>'
ORIGINAL = FRAME + BASE + ART
CLEAR = FRAME.replace(b"0 0 24 24", b"2 2 20 20") + ART
CIRCLE = b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="3" fill="#555"/></svg>'


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_display_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sources = vendor_sources.SOURCES
    name = next(key for key, source in sources.items() if source.foreground_sha256)
    legacy = next(key for key, source in sources.items() if source.legacy_color_sha256)
    pins = {
        name: sources[name].model_copy(update={"sha256": digest(ORIGINAL), "foreground_sha256": digest(CLEAR)}),
        legacy: sources[legacy].model_copy(update={"legacy_color_sha256": digest(CIRCLE)}),
    }
    monkeypatch.setattr(vendor_sources, "SOURCES", pins)
    marks = Marks(tmp_path, lambda _: pytest.fail("unexpected fetch"))
    path = tmp_path / f"{name}.svg"
    path.write_bytes(ORIGINAL)
    other = tmp_path / f"{legacy}.svg"
    other.write_bytes(CIRCLE)
    record = vendor_record(name, legacy)
    marks.record.write_bytes(record)
    icons = RuntimeIcons()
    state = marks.status(icons)
    assert state.enabled and not state.error
    shipped = marks.builtins[name].icon
    assert shipped and state.logos[name].shape == shipped.id
    assert state.logos[name].icon != pins[name].verified(ORIGINAL).id
    assert icons.get(state.logos[name].icon) == CLEAR
    assert state.logos[legacy].presentation == "color"
    assert icons.get(state.logos[legacy].icon) == CIRCLE
    assert path.read_bytes() == ORIGINAL and other.read_bytes() == CIRCLE and marks.record.read_bytes() == record
    path.write_bytes(ORIGINAL + b" ")
    assert name not in marks.status(icons).logos
    path.write_bytes(CIRCLE)
    marks.record.write_bytes(vendor_record(name, legacy, CIRCLE))
    assert marks.status(icons).logos[name].presentation == "legacy"
    other.write_bytes(ORIGINAL)
    marks.record.write_bytes(Record(enabled=True, hashes={legacy: digest(ORIGINAL)}).model_dump_json().encode())
    assert not marks.status(icons).logos  # foreign pin and unowned file
    with pytest.raises(ValueError):
        pins[name].display(ORIGINAL + b" ")


def vendor_record(name: str, legacy: str, data: bytes = ORIGINAL) -> bytes:
    return Record(enabled=True, hashes={name: digest(data), legacy: digest(CIRCLE)}).model_dump_json().encode()


@pytest.mark.parametrize(
    "data",
    [
        ORIGINAL,
        FRAME + ART,
        FRAME + BASE + BASE + ART,
        FRAME.replace(b"<title>Sample</title>", b"") + BASE + ART,
        FRAME.replace(b"</title>", b"</title><title>Sample</title>") + BASE + ART,
        FRAME.replace(b"0 0 24 24", b"0 0 20 20") + BASE + ART,
        FRAME + BASE + b'<g viewBox="0 0 24 24"></g>' + ART,
    ],
)
def test_unexpected_recipe_retains_verified_original(data: bytes, caplog: pytest.LogCaptureFixture) -> None:
    src = next(s for s in vendor_sources.SOURCES.values() if s.foreground_sha256)
    pin = src.model_copy(update={"sha256": digest(data), "foreground_sha256": digest(b"other")})
    assert pin.display(data).svg == data
    assert "display" in caplog.text and "Sample" not in caplog.text
