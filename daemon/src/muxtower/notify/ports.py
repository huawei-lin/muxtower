from typing import Literal, Protocol

from muxtower.notify.models import Subscribe, Subscription


class StoredSubscription(Subscription):
    endpoint: str
    p256dh: str
    auth: str
    device: str | None = None  # the paired device that registered it


class SubscriptionRepository(Protocol):
    def upsert(self, sub_id: str, body: Subscribe, device: str) -> None: ...
    def list(self) -> list[StoredSubscription]: ...
    def delete(self, sub_id: str) -> bool: ...


SendResult = Literal["sent", "gone", "refused"]


class PushSender(Protocol):
    def send(self, sub: StoredSubscription, payload: str) -> SendResult:
        """Report push-service acceptance, an expired subscription, or a failed attempt."""
        ...


NotificationHistory = dict[str, dict[str, float]]


class ShownStore(Protocol):
    """Where the notifications out there are kept over a restart (`PushService`)."""

    def load(self) -> tuple[NotificationHistory, NotificationHistory]: ...
    def save(self, shown: NotificationHistory, retry: NotificationHistory) -> None: ...
