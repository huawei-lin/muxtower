"""A runtime's mark (`runtimes/icons.py`), by the id RuntimeInfo.icon and Session.runtime_icon give: this
daemon's runtimes' and, on a hub, its nodes'. Named by its content, so cached for good."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response

from muxtower.auth.deps import CurrentDevice
from muxtower.errors import NotFound
from muxtower.runtimes.icons import RuntimeIcons
from muxtower.runtimes.vendor_marks import Choice, Marks, VendorMarks

router = APIRouter(prefix="/v1", tags=["runtimes"])

SVG = "image/svg+xml"
# Never run, never sniffed: an SVG can carry script (refused at load too). As the shared and media files are.
# The app uses inert CSS masks for shapes and img elements for downloaded logos.
HEADERS = {
    "Content-Security-Policy": "sandbox; default-src 'none'",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, max-age=31536000, immutable",
}
_SVG: dict[str, dict[str, Any]] = {SVG: {}}


def _icons(request: Request) -> RuntimeIcons:
    icons: RuntimeIcons = request.app.state.runtime_icons
    return icons


@router.get(
    "/runtimes/icons/{icon_id}",
    response_class=Response,
    responses={200: {"content": _SVG, "description": "the mark"}, 404: {"description": "no such mark here"}},
)
def get_runtime_icon(icon_id: str, _: CurrentDevice, icons: Annotated[RuntimeIcons, Depends(_icons)]) -> Response:
    """A runtime's mark: a single-colour SVG (`RuntimeInfo.icon`, `Session.runtime_icon`), as `image/svg+xml`
    with `Content-Security-Policy: sandbox; default-src 'none'` and `nosniff`; immutable."""
    svg = icons.get(icon_id)
    if svg is None:
        raise NotFound("no such mark")
    return Response(svg, media_type=SVG, headers=HEADERS)


def _marks(request: Request) -> Marks:
    marks: Marks = request.app.state.vendor_marks
    return marks


@router.get("/runtimes/marks")
def vendor_marks(
    _: CurrentDevice, marks: Annotated[Marks, Depends(_marks)], icons: Annotated[RuntimeIcons, Depends(_icons)]
) -> VendorMarks:
    """Display overrides for shipped shapes, including those sent by nodes."""
    return marks.status(icons)


@router.put("/runtimes/marks")
def set_vendor_marks(
    choice: Choice,
    _: CurrentDevice,
    marks: Annotated[Marks, Depends(_marks)],
    icons: Annotated[RuntimeIcons, Depends(_icons)],
) -> VendorMarks:
    """Fetch vendor logos on this hub or remove its unchanged downloads."""
    return marks.change(choice.enabled, icons)
