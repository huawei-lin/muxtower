"""The hub's own update with the real tools (pipx, uv, pip) in scratch homes: stand-in `muxtower` wheels served by
a local index on a free port, nothing from the internet, never the machine's own installs. It proves what the
design rests on (`updates/steps.py`): installed in place, pinned to the version asked for while a newer one is
out, offline once fetched, the tool's record unpinned and saying the new version, a later upgrade still working,
and a broken release put back as it was. Skipped where a tool is missing; on CI that fails instead."""

import base64
import contextlib
import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

import pytest

from muxtower.updates.eligible import eligibility
from muxtower.updates.install import detect
from muxtower.updates.models import RunState
from muxtower.updates.runner import Outcome, Runner, run_command
from muxtower.updates.steps import pipx_backend, plan

V0, V1, V2 = "7.0.0", "7.0.1", "7.0.2"


def _wheel(folder: Path, version: str, broken: bool = False) -> Path:
    """A stand-in muxtower: `muxtower.__version__`, `muxtower.app` (what the verify imports), a `muxtower` script."""
    name = folder / f"muxtower-{version}-py3-none-any.whl"
    info = f"muxtower-{version}.dist-info"
    files = {
        "muxtower/__init__.py": f'__version__ = "{version}"\n\ndef main():\n    print(__version__)\n',
        "muxtower/app.py": "raise ImportError('broken release')\n" if broken else "",
        "muxtower/__main__.py": "from muxtower import __version__\n\nprint(f'muxtower {__version__}')\n",
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: muxtower\nVersion: {version}\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{info}/entry_points.txt": "[console_scripts]\nmuxtower = muxtower:main\n",
    }
    record = []
    with zipfile.ZipFile(name, "w") as z:
        for path, text in files.items():
            data = text.encode()
            z.writestr(path, data)
            digest = hashlib.sha256(data).digest()
            record.append(f"{path},sha256={base64.urlsafe_b64encode(digest).rstrip(b'=').decode()},{len(data)}")
        record.append(f"{info}/RECORD,,")
        z.writestr(f"{info}/RECORD", "\n".join(record) + "\n")
    return name


class Index:
    """A PEP 503 index of what `publish` was given, on a free port of 127.0.0.1; `down` stops answering."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.files = root / "simple" / "muxtower"
        self.files.mkdir(parents=True)
        handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=str(root), **k)  # noqa: E731
        http.server.SimpleHTTPRequestHandler.log_message = lambda *_a, **_k: None  # type: ignore[method-assign]
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/simple"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def publish(self, *wheels: Path) -> None:
        for old in self.files.glob("*.whl"):
            old.unlink()
        links = []
        for wheel in wheels:
            shutil.copy(wheel, self.files / wheel.name)
            sha = hashlib.sha256(wheel.read_bytes()).hexdigest()
            links.append(f'<a href="{wheel.name}#sha256={sha}">{wheel.name}</a>')
        (self.files / "index.html").write_text("\n".join(links))
        (self.root / "simple" / "index.html").write_text('<a href="muxtower/">muxtower</a>')

    def serve_pip(self, wheel: Path) -> None:
        """A pip for pipx's shared libraries (a pipx from 1.21 wants one newer than Python's own)."""
        folder = self.root / "simple" / "pip"
        folder.mkdir(exist_ok=True)
        shutil.copy(wheel, folder / wheel.name)
        sha = hashlib.sha256(wheel.read_bytes()).hexdigest()
        (folder / "index.html").write_text(f'<a href="{wheel.name}#sha256={sha}">{wheel.name}</a>')

    def digests(self, version: str) -> dict[str, str]:
        return {
            w.name: hashlib.sha256(w.read_bytes()).hexdigest() for w in self.files.glob(f"muxtower-{version}-*.whl")
        }

    def down(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def scratch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Path, Index, dict[str, Path]]]:
    """Every tool's home, cache and config in tmp_path; its index the local one."""
    homes = {name: tmp_path / name for name in ("pipx", "pipxbin", "uvtools", "uvbin", "uvcache", "wheels")}
    for path in homes.values():
        path.mkdir()
    index = Index(tmp_path / "index")
    env = {
        "PIPX_HOME": homes["pipx"], "PIPX_BIN_DIR": homes["pipxbin"], "PIPX_MAN_DIR": tmp_path / "man",
        "UV_TOOL_DIR": homes["uvtools"], "UV_TOOL_BIN_DIR": homes["uvbin"], "UV_CACHE_DIR": homes["uvcache"],
        "UV_NO_CONFIG": "1", "UV_PYTHON_DOWNLOADS": "never", "UV_DEFAULT_INDEX": index.url, "UV_INDEX_URL": index.url,
        "PIP_CONFIG_FILE": os.devnull, "PIP_INDEX_URL": index.url, "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "XDG_DATA_HOME": tmp_path / "xdg",
    }  # fmt: skip
    for key, value in env.items():
        monkeypatch.setenv(key, str(value))
    for key in (
        "PIP_CONSTRAINT",
        "PIP_FIND_LINKS",
        "PIP_NO_INDEX",
        "UV_OFFLINE",
        "UV_CONSTRAINT",
        "PYTHONPATH",
        "VIRTUAL_ENV",
        "PIPX_DEFAULT_BACKEND",
        "PIPX_SHARED_LIBS",
        "PIPX_COOLDOWN",
    ):
        monkeypatch.delenv(key, raising=False)
    yield tmp_path, index, homes
    index.down()


def _sh(*argv: str | Path) -> str:
    done = subprocess.run([str(a) for a in argv], capture_output=True, text=True, timeout=180, check=False)  # noqa: S603
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout + done.stderr


def _update(
    prefix: Path, python: Path, installer: str, index: Index, work: Path, after_fetch: Callable[[], None]
) -> tuple[Outcome, list[RunState]]:
    install = detect(str(prefix), str(python), installer)
    allowed = eligibility(install, base_prefix=sys.base_prefix, environ={}, exists=lambda _p: False)
    if allowed.cannot:
        pytest.skip(allowed.cannot)
    work.mkdir()

    def run(argv: list[str], extra: Mapping[str, str], timeout: float, cwd: Path) -> tuple[int, str]:
        result = run_command(argv, extra, timeout, cwd)
        if "download" in argv or "--target" in argv:
            after_fetch()  # the network is gone from here on: the install must not need it
        return result

    phases: list[RunState] = []
    steps = plan(install, allowed.tool, V1, work, uv=allowed.uv)
    return Runner(run=run, digests=index.digests).perform(install, steps, V1, work, phases.append), phases


@contextlib.contextmanager
def _back(tmp: Path, wheels: dict[str, Path]) -> Iterator[None]:
    """The index back (on another port), with every release, for a later upgrade by hand."""
    later = Index(tmp / "index-later")
    later.publish(*wheels.values())
    keys = ("UV_DEFAULT_INDEX", "UV_INDEX_URL", "PIP_INDEX_URL")
    for key in keys:
        os.environ[key] = later.url  # monkeypatch set each: it puts them back after the test
    try:
        yield
    finally:
        later.down()


def _runs(python: Path) -> str:
    return _sh(python, "-I", "-c", "import muxtower; print(muxtower.__version__)").strip()


def _missing(why: str) -> None:
    """Skipped here, failed on CI: a change on the runner (a tool gone, a pipx bumped) must not quietly drop a case.
    CI gets pipx from the runner, and uv and a pip wheel from the setup action (`test-uv`, `test-pip`)."""
    if os.environ.get("CI"):
        pytest.fail(why)
    pytest.skip(why)


def _pipx_install(backend: str, index: Index, monkeypatch: pytest.MonkeyPatch) -> None:
    """`pipx install muxtower` with the backend asked for. Its shared libraries are made from Python's own pip, not
    upgraded (a pipx from 1.17 asks for `pip >= 26.1` there, which the local index lacks), unless
    `MUXTOWER_TEST_PIP_WHEEL` names such a wheel: the index then serves it. A pipx from 1.21 refuses an older pip
    outright: skipped without one, failed on CI (this test never reaches the internet). The update itself runs
    without that setting, as on the owner's machine."""
    wheel = os.environ.get("MUXTOWER_TEST_PIP_WHEEL")
    if wheel:
        index.serve_pip(Path(wheel))  # pipx's shared libraries then get it, as from PyPI
    with monkeypatch.context() as setup:
        setup.setenv("PIPX_DEFAULT_BACKEND", backend)
        if not wheel:
            setup.setenv("PIPX_DISABLE_SHARED_LIBS_AUTO_UPGRADE", "1")
        done = subprocess.run(["pipx", "install", "muxtower"], capture_output=True, text=True, timeout=180, check=False)  # noqa: S603, S607
    said = done.stdout + done.stderr
    if done.returncode and "Shared pip" in said and "must be at least" in said:
        _missing("this pipx wants a newer pip in its shared libraries: set MUXTOWER_TEST_PIP_WHEEL to one")
    assert done.returncode == 0, said


@pytest.mark.parametrize("backend", ["pip", "uv"])
def test_pipx_in_place_pinned_offline_and_its_record_left_right(
    scratch: tuple[Path, Index, dict[str, Path]], backend: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if shutil.which("pipx") is None:
        _missing("pipx is not on PATH")
    if backend == "uv" and shutil.which("uv") is None:
        _missing("uv is not on PATH: pipx cannot make a uv-backed venv")
    tmp, index, homes = scratch
    w = {v: _wheel(homes["wheels"], v) for v in (V0, V1, V2)}
    index.publish(w[V0])
    _pipx_install(backend, index, monkeypatch)
    venv = homes["pipx"] / "venvs" / "muxtower"
    if pipx_backend(venv) != backend:
        _missing(f"this pipx makes no {backend}-backed venv (pipx 1.17 and later, with uv, do)")
    for shared in (homes["pipx"] / "shared").glob("bin/pip*"):  # older than 30 days: pipx refreshes them (online)
        old = time.time() - 40 * 86400
        os.utime(shared, (old, old), follow_symlinks=False)
    index.publish(w[V0], w[V1], w[V2])  # a newer release than the one asked for is out
    outcome, phases = _update(venv, venv / "bin" / "python", "pip", index, tmp / "run", index.down)
    assert outcome == Outcome(), outcome
    assert phases == [RunState.FETCHING, RunState.INSTALLING, RunState.VERIFYING]
    assert _runs(venv / "bin" / "python") == V1
    record = json.loads((venv / "pipx_metadata.json").read_text())["main_package"]
    assert (record["package_or_url"], record["package_version"], record["pip_args"]) == ("muxtower", V1, [])
    assert f"muxtower {V1}" in _sh("pipx", "list", "--short")
    with _back(tmp, w):
        _sh("pipx", "upgrade", "muxtower")  # later, by hand: still unpinned
        assert _runs(venv / "bin" / "python") == V2
        with monkeypatch.context() as again:
            again.setenv("PIPX_DISABLE_SHARED_LIBS_AUTO_UPGRADE", "1")  # its shared libraries: as in the setup
            _sh("pipx", "reinstall", "muxtower")
        assert _runs(venv / "bin" / "python") == V2


def test_uv_tool_in_place_pinned_offline_and_its_receipt_left_unpinned(
    scratch: tuple[Path, Index, dict[str, Path]],
) -> None:
    if shutil.which("uv") is None:
        _missing("uv is not on PATH")
    tmp, index, homes = scratch
    w = {v: _wheel(homes["wheels"], v) for v in (V0, V1, V2)}
    index.publish(w[V0])
    _sh("uv", "tool", "install", "muxtower")
    tool = homes["uvtools"] / "muxtower"
    index.publish(w[V0], w[V1], w[V2])
    outcome, _ = _update(tool, tool / "bin" / "python", "uv", index, tmp / "run", index.down)  # offline after the fetch
    assert outcome == Outcome(), outcome
    assert _runs(tool / "bin" / "python") == V1
    assert f"muxtower v{V1}" in _sh("uv", "tool", "list")
    receipt = (tool / "uv-receipt.toml").read_text()
    assert "==" not in receipt and "constraints" not in receipt
    with _back(tmp, w):
        _sh("uv", "tool", "upgrade", "muxtower")  # later, by hand: still unpinned
        assert _runs(tool / "bin" / "python") == V2


def _files(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file() and not p.is_symlink() and "__pycache__" not in p.parts
    }


def test_pip_a_broken_release_is_put_back_exactly(scratch: tuple[Path, Index, dict[str, Path]]) -> None:
    tmp, index, homes = scratch
    env = tmp / "env"
    _sh(
        sys.base_prefix + "/bin/python3" if os.path.exists(sys.base_prefix + "/bin/python3") else "python3",
        "-m",
        "venv",
        env,
    )
    index.publish(_wheel(homes["wheels"], V0))
    _sh(env / "bin" / "python", "-m", "pip", "install", "-q", "muxtower")
    before = _files(env)
    index.publish(_wheel(homes["wheels"], V0), _wheel(homes["wheels"], V1, broken=True))
    outcome, _ = _update(env, env / "bin" / "python", "pip", index, tmp / "run", index.down)
    assert outcome.rolled_back and outcome.error and "checking the new version failed" in outcome.error
    assert _runs(env / "bin" / "python") == V0 and _files(env) == before
