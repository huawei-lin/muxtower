import json
from datetime import UTC, datetime

from muxtower.infra.db import Database
from muxtower.notify.models import Subscribe
from muxtower.notify.ports import NotificationHistory, StoredSubscription


class SqliteSubscriptionRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def upsert(self, sub_id: str, body: Subscribe, device: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """INSERT INTO push_subscriptions
                       (id, endpoint, p256dh, auth, client_ref, states, done, muted, device, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET p256dh = excluded.p256dh, auth = excluded.auth,
                       client_ref = excluded.client_ref, states = excluded.states, done = excluded.done,
                       muted = excluded.muted, device = excluded.device""",
                (
                    sub_id, body.endpoint, body.keys.p256dh, body.keys.auth, body.client_ref,
                    json.dumps([s.value for s in body.states]), int(body.done), json.dumps(body.muted),
                    device, datetime.now(UTC).isoformat(),
                ),
            )  # fmt: skip

    def list(self) -> list[StoredSubscription]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM push_subscriptions").fetchall()
        return [
            StoredSubscription(
                id=r["id"],
                client_ref=r["client_ref"],
                states=json.loads(r["states"]),
                done=bool(r["done"]),
                muted=json.loads(r["muted"]),
                endpoint=r["endpoint"],
                p256dh=r["p256dh"],
                auth=r["auth"],
                device=r["device"],
            )  # fmt: skip
            for r in rows
        ]

    def delete(self, sub_id: str) -> bool:
        with self.db.connect() as conn:
            return conn.execute("DELETE FROM push_subscriptions WHERE id = ?", (sub_id,)).rowcount > 0


class SqliteShownStore:
    """What `PushService` remembers of the notifications out there (epoch seconds), kept over a restart."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def load(self) -> tuple[NotificationHistory, NotificationHistory]:
        shown: NotificationHistory = {}
        retry: NotificationHistory = {}
        with self.db.connect() as conn:
            for r in conn.execute("SELECT * FROM push_shown"):
                shown.setdefault(r["sub_id"], {})[r["session_id"]] = r["at"]
            for r in conn.execute("SELECT * FROM push_clear_retry"):
                retry.setdefault(r["sub_id"], {})[r["session_id"]] = r["at"]
        return shown, retry

    def save(self, shown: NotificationHistory, retry: NotificationHistory) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM push_shown")
            conn.execute("DELETE FROM push_clear_retry")
            conn.executemany(
                "INSERT INTO push_shown (sub_id, session_id, at) VALUES (?, ?, ?)",
                [(sub, sid, at) for sub, sessions in shown.items() for sid, at in sessions.items()],
            )
            conn.executemany(
                "INSERT INTO push_clear_retry (sub_id, session_id, at) VALUES (?, ?, ?)",
                [(sub, sid, at) for sub, sessions in retry.items() for sid, at in sessions.items()],
            )
