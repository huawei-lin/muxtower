from fastapi import APIRouter, Request

from muxtower.auth.deps import CurrentDevice
from muxtower.updates.models import UpdateState

router = APIRouter(prefix="/v1", tags=["updates"])


def _state(request: Request) -> UpdateState:
    check = request.app.state.update_check
    return UpdateState(enabled=check.enabled(), notice=check.notice())


@router.get("/update")
def update(request: Request, _: CurrentDevice) -> UpdateState:
    """Whether a newer muxtower is worth mentioning: the hub looks on PyPI at most once a day (`updates.check`).
    Null unless this one is at least 7 days old or a newer release is important, and not dismissed."""
    return _state(request)


@router.post("/update/dismiss")
def dismiss(request: Request, device: CurrentDevice) -> UpdateState:
    """Hides the notice on every device for 7 days, or until a newer release is marked important."""
    dismissed = request.app.state.update_check.dismiss()
    if dismissed is not None:
        request.app.state.audit.record(device.name, "update.dismiss", None, dismissed)
    return _state(request)
