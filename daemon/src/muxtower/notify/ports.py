from typing import Protocol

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


class PushSender(Protocol):
    def send(self, sub: StoredSubscription, payload: str) -> bool | None:
        """True if accepted, False if the subscription is gone, None for other refusals."""
        ...


NotificationHistory = dict[str, dict[str, float]]


class ShownStore(Protocol):
    """Where the notifications out there are kept over a restart (`PushService`)."""

    def load(self) -> tuple[NotificationHistory, NotificationHistory]: ...
    def save(self, shown: NotificationHistory, retry: NotificationHistory) -> None: ...
