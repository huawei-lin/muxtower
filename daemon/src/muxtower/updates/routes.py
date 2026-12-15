from fastapi import APIRouter, Request

from muxtower.auth.deps import CurrentDevice
from muxtower.errors import ConflictResponse
from muxtower.updates.models import InstallRequest, UpdateRun, UpdateState

router = APIRouter(prefix="/v1", tags=["updates"])


def _state(request: Request) -> UpdateState:
    check, installer = request.app.state.update_check, request.app.state.hub_installer
    enabled = check.enabled()
    asked, answered = check.checked() if enabled else (None, None)
    return UpdateState(
        enabled=enabled, notice=check.notice(), available=installer.available(), run=installer.run(),
        asked_at=asked, answered_at=answered, stale=check.stale(),
    )  # fmt: skip


@router.get("/update")
def update(request: Request, _: CurrentDevice) -> UpdateState:
    """Whether a newer muxtower is worth mentioning: the hub looks on PyPI at most once a day (`updates.check`).
    `notice`: null unless this one is at least 7 days old or a newer release is important, and not dismissed.
    `available`: whenever a newer release is known, with whether the hub can install it itself. `run`: the update
    running, or the last one (a done one for 10 minutes, a failed one for a day)."""
    return _state(request)


@router.post("/update/dismiss")
def dismiss(request: Request, device: CurrentDevice) -> UpdateState:
    """Hides the notice on every device for 7 days, or until a newer release is marked important."""
    dismissed = request.app.state.update_check.dismiss()
    if dismissed is not None:
        request.app.state.audit.record(device.name, "update.dismiss", None, dismissed)
    return _state(request)


@router.post("/update/check", responses={409: {"model": ConflictResponse}})
def check_now(request: Request, _: CurrentDevice) -> UpdateState:
    """Looks on PyPI now ("Check for updates", or the hub's page opened with `stale`), then says what it found, as
    `GET /v1/update`: a newer release is in `available` at once. At most once a minute: inside it, the last answer.
    Any paired device but the local CLI's token (409, as for anything it may not write). Off (`updates.check`, a
    node, a source checkout): nothing asked, `enabled` false. The day's own look goes on as before."""
    request.app.state.update_check.check_now()
    return _state(request)


@router.post("/update/install", status_code=202, responses={409: {"model": ConflictResponse}})
def install(body: InstallRequest, request: Request, device: CurrentDevice) -> UpdateRun:
    """Installs `available.latest` on the hub and starts it again on it, sessions kept: fetched first (nothing
    changes when the network fails), installed in place with the tool that made the install, checked, put back as
    it was on any failure. Follow it on `GET /v1/update` (`run`), then `GET /v1/health` while the hub restarts.
    Any paired device but the local CLI's token (409, as for anything it may not write); 409 too on a node, a
    source checkout, an install it cannot update itself (the reason), another run, or a `version` that is not the
    newest release (no downgrade)."""
    run: UpdateRun = request.app.state.hub_installer.start(body.version, device.name)
    return run
