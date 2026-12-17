"""What an installer printed, made safe to keep: every URL cut to `scheme://host[:port]`. An index URL (pip.conf,
`PIP_INDEX_URL`, `UV_INDEX_URL`) may carry a password in its userinfo or a token in its path or query, and an
installer echoes it in its errors; so no path, query or userinfo of any URL reaches the log, the API or the
stored run."""

import re

TAIL_CHARS = 800

# scheme://[userinfo@]host[:port] then anything up to whitespace or a quote/bracket: the whole URL.
_URL = re.compile(r"\b([A-Za-z][A-Za-z0-9+.-]*)://([^\s/?#'\"<>()\[\]]*)[^\s'\"<>()\[\]]*")


def _host(match: re.Match[str]) -> str:
    return f"{match[1]}://{match[2].rpartition('@')[2]}"


def redact(text: str) -> str:
    return _URL.sub(_host, text)


def tail(text: str, chars: int = TAIL_CHARS) -> str:
    """The end of an installer's output (where its error is), redacted whole before it is cut, so a URL split by
    the cut is never half kept."""
    return redact(text).strip()[-chars:]
