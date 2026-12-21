"""When a limit an agent's screen shows lifts: the time as the screen says it ("Dec 21 at 10:11 PM", "3 PM"),
read with a rule's `resets_formats` (strptime) into a moment.

The agent prints it in its machine's local time, the time this daemon reads its screen in. What the screen leaves
out comes from now: a date without a year is its next occurrence, a time without a date today's or, once it has
passed, tomorrow's. A moment just gone stays in the past (a screen not yet redrawn), so nothing shows a limit that
lifts a year from now; what reads it hides a past one.

strptime reads month names (%b, %B) and AM/PM (%p) in the process's LC_TIME locale. muxtower never calls
setlocale, so Python keeps the C locale whatever the environment says, and these are English: what agents print.
Under another locale a text that does not fit is None, never an error."""

import logging
from datetime import datetime, timedelta, tzinfo

logger = logging.getLogger("muxtower.runtimes")

_DATE = ("%d", "%b", "%B", "%m", "%j", "%x", "%c")
_YEAR = ("%Y", "%y", "%G", "%c", "%x")
_HOUR = ("%H", "%I", "%X", "%c", "%R", "%T")
_LATE_DATE = timedelta(days=1)  # a date without a year this far gone is next year's
_LATE_TIME = timedelta(hours=1)  # a time without a date this far gone is tomorrow's


def checked_format(fmt: str) -> str:
    """ValueError unless `fmt` reads a time of day (a reset is a moment, not a day) and strptime takes it, read
    as `reset_time` reads it: with a year in front where it has none (Python 3.15 refuses a day without a year)."""
    if not any(d in fmt for d in _HOUR):
        raise ValueError(f"reset format {fmt!r} reads no hour")
    lead = "" if any(d in fmt for d in _YEAR) else "%Y "
    try:
        datetime.strptime(datetime(2000, 1, 2, 13, 4).strftime(lead + fmt), lead + fmt)
    except ValueError as exc:
        raise ValueError(f"reset format {fmt!r}: {exc}") from exc
    return fmt


def usable_formats(formats: list[str], where: str) -> list[str]:
    """The `formats` strptime can read a reset time with; each other one dropped, logged under `where`."""
    kept = []
    for fmt in formats:
        try:
            kept.append(checked_format(fmt))
        except ValueError as exc:
            logger.error("ignoring a reset format of %s: %s", where, exc)
    return kept


def reset_time(text: str, formats: list[str], now: datetime, zone: tzinfo | None = None) -> datetime | None:
    """`text` read with the first of `formats` that fits, in `zone` (None: this machine's local time, its
    daylight saving time included); None when none fits. `now` is aware."""
    text = " ".join(text.split())
    local = now.astimezone(zone) if zone is not None else now.astimezone()
    for fmt in formats:
        dated, yeared = any(d in fmt for d in _DATE), any(d in fmt for d in _YEAR)
        # A year is put in front where the format has none: strptime's own default (1900) has no 29 February.
        if yeared:
            lead, lead_fmt = "", ""
        else:
            lead, lead_fmt = (f"{local:%Y} ", "%Y ") if dated else (f"{local:%Y-%m-%d} ", "%Y-%m-%d ")
        try:
            naive = datetime.strptime(lead + text, lead_fmt + fmt)
        except ValueError:
            continue
        at = _placed(naive, zone)
        if not yeared and dated and at < local - _LATE_DATE:
            try:
                at = _placed(naive.replace(year=naive.year + 1), zone)
            except ValueError:  # 29 February, next year none
                return None
        elif not dated and at < local - _LATE_TIME:
            at = _placed(naive + timedelta(days=1), zone)
        return at
    return None


def _placed(naive: datetime, zone: tzinfo | None) -> datetime:
    return naive.replace(tzinfo=zone) if zone is not None else naive.astimezone()
