#!/usr/bin/env python3
"""The Homebrew formula, composed from data only (docs/release.md › Homebrew). Standard library only.

The formula is Ruby that `brew` runs, and resolving its resources can run third-party code (PEP 517 hooks): so
what crosses from the release candidate to the tag is data, `resources.json` (`[{name, url, sha256}]`), and the
Ruby is always this repository's template at the checked-out commit, filled with values that are checked first.
Every value goes into a double-quoted Ruby string, so each is held to a character set with no quote, backslash,
`#` or brace: nothing in it can end the string or interpolate.

  render.py compose --resources FILE --url URL --sha256 HEX [--local-sdist DIR] -o FORMULA
  render.py extract FORMULA -o FILE      the resource blocks `brew update-python-resources` wrote, as data
  render.py deps PYPROJECT               the [project] dependencies, comma-separated (`--extra-packages`)
  render.py sdist VERSION [--wait SECONDS]   PyPI's sdist of that release: its url and sha256, one per line
  render.py --self-test"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "packaging" / "homebrew" / "muxtower.rb"
PACKAGE = "muxtower"
PYPI_URL = re.compile(r"https://files\.pythonhosted\.org/packages/[A-Za-z0-9/._-]+")
SHA256 = re.compile(r"[0-9a-f]{64}")
NAME = re.compile(r"[A-Za-z0-9._-]+")
FIELDS = {"name", "url", "sha256"}
BLOCK = re.compile(
    r'^  resource "(?P<name>[^"\n]*)" do\n    url "(?P<url>[^"\n]*)"\n    sha256 "(?P<sha256>[^"\n]*)"\n  end\n',
    re.MULTILINE,
)


class Refused(ValueError):
    pass


def check_resources(data: object) -> list[dict[str, str]]:
    """The resources, each exactly {name, url, sha256}, held to their forms; sorted by name, names unique."""
    if not isinstance(data, list):
        raise Refused("resources: not a list")
    seen: set[str] = set()
    out = []
    for i, entry in enumerate(data):
        if not isinstance(entry, dict) or set(entry) != FIELDS:
            raise Refused(f"resource {i}: exactly name, url and sha256 are allowed")
        if not all(isinstance(v, str) for v in entry.values()):
            raise Refused(f"resource {i}: every value must be a string")
        name, url, sha = entry["name"], entry["url"], entry["sha256"]
        if not NAME.fullmatch(name):
            raise Refused(f"resource {i}: bad name")
        if not PYPI_URL.fullmatch(url):
            raise Refused(f"resource {name}: the url must be https://files.pythonhosted.org/…")
        if not SHA256.fullmatch(sha):
            raise Refused(f"resource {name}: the sha256 must be 64 lowercase hex")
        if name.lower() in seen:
            raise Refused(f"resource {name}: named twice")
        seen.add(name.lower())
        out.append({"name": name, "url": url, "sha256": sha})
    return sorted(out, key=lambda r: r["name"].lower())


def check_main(url: str, sha: str, local_sdist: Path | None = None) -> None:
    """muxtower's own sdist: on PyPI, or (the release candidate only) a file in `local_sdist`."""
    if not SHA256.fullmatch(sha):
        raise Refused("the sdist's sha256 must be 64 lowercase hex")
    if local_sdist is not None and url.startswith("file://"):
        path = url.removeprefix("file://")
        folder = str(local_sdist.resolve())
        if not re.fullmatch(r"/[A-Za-z0-9/._-]+", path) or Path(path).parent != Path(folder):
            raise Refused(f"the sdist must be a file in {folder}")
    elif not PYPI_URL.fullmatch(url):
        raise Refused("the sdist's url must be https://files.pythonhosted.org/…")
    if not re.fullmatch(rf"{PACKAGE}-[0-9][0-9A-Za-z.]*\.tar\.gz", url.rsplit("/", 1)[-1]):
        raise Refused(f"the sdist must be a {PACKAGE}-<version>.tar.gz")


def compose(template: str, resources: object, url: str, sha: str, local_sdist: Path | None = None) -> str:
    check_main(url, sha, local_sdist)
    blocks = "".join(
        f'  resource "{r["name"]}" do\n    url "{r["url"]}"\n    sha256 "{r["sha256"]}"\n  end\n\n'
        for r in check_resources(resources)
    )
    for mark in ("@@URL@@", "@@SHA256@@", "@@RESOURCES@@\n"):
        if template.count(mark) != 1:
            raise Refused(f"the template must hold {mark.strip()} exactly once")
    return template.replace("@@URL@@", url).replace("@@SHA256@@", sha).replace("@@RESOURCES@@\n", blocks)


def extract(formula: str) -> list[dict[str, str]]:
    """The resource blocks brew wrote, as data; any `resource` line outside the expected shape refuses them all."""
    found = [m.groupdict() for m in BLOCK.finditer(formula)]
    if len(found) != len(re.findall(r"^\s*resource\b", formula, re.MULTILINE)):
        raise Refused("a resource block is not in the expected shape")
    return check_resources(found)


def deps(pyproject: Path) -> str:
    import tomllib  # 3.11; the other commands run on any Python 3 a runner has

    listed = tomllib.loads(pyproject.read_text())["project"]["dependencies"]
    names = []
    for spec in listed:
        found = re.match(r"\s*([A-Za-z0-9._-]+(?:\[[A-Za-z0-9._,-]+\])?)", spec)
        if found is None:
            raise Refused(f"dependency not understood: {spec!r}")
        names.append(found[1])
    return ",".join(names)


def sdist(version: str, wait: float, fetch=None, sleep=time.sleep) -> tuple[str, str]:
    """PyPI's sdist of `version`: asked every 20 s until it is listed, for at most `wait` seconds."""
    if not re.fullmatch(r"[0-9][0-9A-Za-z.]*", version):
        raise Refused("bad version")

    def ask() -> object:
        url = f"https://pypi.org/pypi/{PACKAGE}/{version}/json"
        request = urllib.request.Request(url, headers={"User-Agent": "muxtower-release"})
        with urllib.request.urlopen(request, timeout=30) as answer:  # noqa: S310 - a fixed https URL
            return json.load(answer)

    fetch = fetch or ask
    deadline = time.monotonic() + wait
    while True:
        try:
            files = [u for u in fetch()["urls"] if u.get("packagetype") == "sdist"]
        except Exception as exc:  # noqa: BLE001 - not listed yet (404), or PyPI slow: asked again
            files, why = [], str(exc)
        else:
            why = "no sdist listed yet"
        if files:
            url, sha = files[0]["url"], files[0]["digests"]["sha256"]
            check_main(url, sha)
            if url.rsplit("/", 1)[-1] != f"{PACKAGE}-{version}.tar.gz":
                raise Refused("PyPI's sdist is not this version's")
            return url, sha
        if time.monotonic() >= deadline:
            raise Refused(f"PyPI has no sdist of {version} after {wait:.0f} s: {why}")
        sleep(20)


def self_test() -> None:
    url = "https://files.pythonhosted.org/packages/cb/fc/949a/muxtower-0.1.336.tar.gz"
    sha = "e" * 64
    good = [{"name": "uvloop", "url": "https://files.pythonhosted.org/packages/aa/bb/uvloop-0.24.0.tar.gz", "sha256": "a" * 64}]
    template = TEMPLATE.read_text()
    out = compose(template, good, url, sha)
    assert f'url "{url}"' in out and 'resource "uvloop" do' in out and "@@" not in out
    assert extract(out) == good, "what compose writes, extract reads back"

    def refused(fn, *args) -> bool:
        try:
            fn(*args)
        except Refused:
            return True
        return False

    bad = [
        {**good[0], "name": 'x" do\n  system "id'},  # Ruby through the name
        {**good[0], "url": 'https://files.pythonhosted.org/packages/#{`id`}.tar.gz'},  # interpolation
        {**good[0], "url": "http://files.pythonhosted.org/packages/a/x.tar.gz"},  # not https
        {**good[0], "url": "https://files.pythonhosted.org.evil.example/packages/x.tar.gz"},
        {**good[0], "url": "https://example.com/packages/x.tar.gz"},
        {**good[0], "sha256": "A" * 64},
        {**good[0], "sha256": "a" * 63},
        {**good[0], "extra": "x"},
        {"name": "uvloop", "url": good[0]["url"]},
        {**good[0], "sha256": 1},
    ]
    for entry in bad:
        assert refused(compose, template, [entry], url, sha), entry
    assert refused(compose, template, good + good, url, sha), "a name twice"
    assert refused(compose, template, {"name": "x"}, url, sha), "not a list"
    assert refused(compose, template, good, "https://files.pythonhosted.org/packages/a/other-1.0.tar.gz", sha)
    assert refused(compose, template, good, url, "f" * 63)
    assert refused(compose, template, good, "file:///tmp/dist/muxtower-0.1.336.tar.gz", sha), "file: only at the rc"
    local = compose(template, good, "file:///tmp/dist/muxtower-0.1.336.tar.gz", sha, Path("/tmp/dist"))
    assert 'url "file:///tmp/dist/muxtower-0.1.336.tar.gz"' in local
    assert refused(compose, template, good, "file:///etc/muxtower-0.1.336.tar.gz", sha, Path("/tmp/dist"))
    assert refused(compose, template.replace("@@URL@@", ""), good, url, sha), "the template's marks"
    assert refused(extract, out.replace('    sha256 "' + "a" * 64, '    sha256 "' + "a" * 64 + '"\n    patch "x')), "shape"
    assert refused(extract, out + '  resource "y" do\n    url "u"\n  end\n'), "a block in another shape"
    assert deps(ROOT / "daemon" / "pyproject.toml").split(",")[:2] == ["fastapi", "uvicorn[standard]"]
    pypi = {"urls": [{"packagetype": "bdist_wheel", "url": "x", "digests": {"sha256": sha}},
                     {"packagetype": "sdist", "url": url, "digests": {"sha256": sha}}]}  # fmt: skip
    answers = iter([{"urls": []}, pypi])
    assert sdist("0.1.336", 60, fetch=lambda: next(answers), sleep=lambda _: None) == (url, sha), "waits for it"
    assert refused(sdist, "0.1.337", 60, lambda: pypi, lambda _: None), "another version's file"
    assert refused(sdist, "0.1.336", 0, lambda: {"urls": []}, lambda _: None), "gives up"
    print("render.py: self-test passed")


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv == ["--self-test"]:
        self_test()
        return 0
    p = argparse.ArgumentParser(prog="render.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compose")
    c.add_argument("--resources", type=Path, required=True)
    c.add_argument("--url", required=True)
    c.add_argument("--sha256", required=True)
    c.add_argument("--local-sdist", type=Path)
    c.add_argument("-o", type=Path, required=True)
    e = sub.add_parser("extract")
    e.add_argument("formula", type=Path)
    e.add_argument("-o", type=Path, required=True)
    d = sub.add_parser("deps")
    d.add_argument("pyproject", type=Path)
    s = sub.add_parser("sdist")
    s.add_argument("version")
    s.add_argument("--wait", type=float, default=600)
    args = p.parse_args(argv)
    try:
        if args.cmd == "compose":
            resources = json.loads(args.resources.read_text())
            args.o.write_text(compose(TEMPLATE.read_text(), resources, args.url, args.sha256, args.local_sdist))
        elif args.cmd == "extract":
            args.o.write_text(json.dumps(extract(args.formula.read_text()), indent=1) + "\n")
        elif args.cmd == "deps":
            print(deps(args.pyproject))
        else:
            print("\n".join(sdist(args.version, args.wait)))
    except Refused as exc:
        print(f"render.py: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
