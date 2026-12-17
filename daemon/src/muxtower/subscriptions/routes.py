from fastapi import APIRouter, Request

from muxtower.auth.deps import CurrentDevice
from muxtower.subscriptions.models import PlanUsage

router = APIRouter(prefix="/v1", tags=["plan-usage"])


@router.get("/plan-usage")
def plan_usage(request: Request, _: CurrentDevice) -> PlanUsage:
    """Plan usage by account and machine, checked every five minutes while enabled.
    Native CLI checks also require a local opt-in. This request reads only the latest reports."""
    state = request.app.state
    enabled = state.settings.plan_usage.enabled
    book = state.plan_book
    if not enabled:
        return PlanUsage(enabled=False)
    return PlanUsage(enabled=True, accounts=book.accounts(), logins=book.logins())
