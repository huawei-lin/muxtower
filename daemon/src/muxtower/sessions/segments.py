"""Multi-segment runtime history for sessions that switch agents in place.

Each time a session switches from one runtime to another (e.g. Codex -> Antigravity -> Codex),
the outgoing runtime's conversation slice `(start_seq, end_seq]` is frozen as a closed segment
and a new active segment (`end_seq is None`) opens for the target runtime.

When switching back to a runtime used earlier in the same session, its most recent closed segment
supplies the `agent_id` to resume natively, its saved `launch_args` / `account`, and the `start_seq`
offset (`prev.end_seq`) so the resumed transcript continues cleanly without duplicating earlier items.
"""

from __future__ import annotations

import builtins
import json
import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from muxtower.agents.account_models import AccountBinding
from muxtower.infra.db import Database

logger = logging.getLogger("muxtower.segments")

# Disjoint seq namespace per segment: segment `i` owns `[i * SEGMENT_STRIDE, (i + 1) * SEGMENT_STRIDE)`.
# `i * SEGMENT_STRIDE` (for i > 0) is reserved for the switch divider item at the start of segment `i`.
SEGMENT_STRIDE = 1_000_000_000

HandoffMode = Literal["full", "delta", "none"]
HandoffStatus = Literal["pending_wake", "syncing", "synced", "failed"]


def segment_seq(segment_index: int, local_seq: int) -> int:
    """Maps a segment's local item seq into the session's monotonic stitched seq space."""
    return segment_index * SEGMENT_STRIDE + local_seq


def divider_seq(segment_index: int) -> int:
    """The seq of the switch divider item introducing segment `segment_index` (> 0)."""
    return segment_index * SEGMENT_STRIDE


def split_seq(global_seq: int) -> tuple[int, int]:
    """Splits a stitched seq back into `(segment_index, local_seq)`."""
    if global_seq < 0:
        return 0, 0
    return divmod(global_seq, SEGMENT_STRIDE)


@dataclass(frozen=True)
class SessionSegment:
    session_id: str
    segment_index: int
    runtime: str
    runtime_label: str
    agent_id: str | None
    transcript_path: str | None
    transcript_key: str | None
    launch_args: list[str] | None
    account: AccountBinding | None
    start_seq: int
    end_seq: int | None
    switched_at: datetime
    from_runtime: str | None = None
    from_runtime_label: str | None = None
    handoff_file: str | None = None
    handoff_mode: HandoffMode | None = None
    handoff_summary: str | None = None
    handoff_status: HandoffStatus | None = None
    handoff_error: str | None = None
    handoff_prompt_id: str | None = None


def _row_to_segment(row: sqlite3.Row) -> SessionSegment:
    return SessionSegment(
        session_id=row["session_id"],
        segment_index=int(row["segment_index"]),
        runtime=row["runtime"],
        runtime_label=row["runtime_label"],
        agent_id=row["agent_id"],
        transcript_path=row["transcript_path"],
        transcript_key=row["transcript_key"],
        launch_args=json.loads(row["launch_args"]) if row["launch_args"] else None,
        account=AccountBinding.model_validate_json(row["account_binding"]) if row["account_binding"] else None,
        start_seq=int(row["start_seq"] or 0),
        end_seq=int(row["end_seq"]) if row["end_seq"] is not None else None,
        switched_at=datetime.fromisoformat(row["switched_at"]),
        from_runtime=row["from_runtime"],
        from_runtime_label=row["from_runtime_label"],
        handoff_file=row["handoff_file"],
        handoff_mode=row["handoff_mode"],
        handoff_summary=row["handoff_summary"],
        handoff_status=row["handoff_status"],
        handoff_error=row["handoff_error"],
        handoff_prompt_id=row["handoff_prompt_id"],
    )


class SessionSegmentStore:
    def __init__(self, db: Database, handoff_dir: Path | None = None) -> None:
        self.db = db
        self.handoff_dir = handoff_dir

    def list(self, session_id: str) -> list[SessionSegment]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM session_segments WHERE session_id = ? ORDER BY segment_index ASC",
                (session_id,),
            ).fetchall()
        return [_row_to_segment(r) for r in rows]

    def has_segments(self, session_id: str) -> bool:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM session_segments WHERE session_id = ? LIMIT 1",
                (session_id,),
            ).fetchone()
        return row is not None

    def active(self, session_id: str) -> SessionSegment | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM session_segments WHERE session_id = ? ORDER BY segment_index DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        return _row_to_segment(row) if row else None

    def latest_for_runtime(self, session_id: str, runtime: str) -> SessionSegment | None:
        """The most recent closed segment where `session_id` ran on `runtime`."""
        with self.db.connect() as conn:
            row = conn.execute(
                """SELECT * FROM session_segments
                   WHERE session_id = ? AND runtime = ? AND end_seq IS NOT NULL
                   ORDER BY segment_index DESC LIMIT 1""",
                (session_id, runtime),
            ).fetchone()
        return _row_to_segment(row) if row else None

    def runtime_history(self, session_id: str, exclude_runtime: str | None = None) -> builtins.list[str]:
        """Other runtimes this session previously ran on (most recent first) with a recorded agent id."""
        with self.db.connect() as conn:
            rows = conn.execute(
                """SELECT runtime, MAX(segment_index) AS last_idx
                   FROM session_segments
                   WHERE session_id = ? AND end_seq IS NOT NULL AND agent_id IS NOT NULL
                   GROUP BY runtime
                   ORDER BY last_idx DESC""",
                (session_id,),
            ).fetchall()
        return [str(r["runtime"]) for r in rows if r["runtime"] != exclude_runtime]

    def close_and_open(
        self,
        *,
        session_id: str,
        closing_runtime: str,
        closing_runtime_label: str,
        closing_agent_id: str | None,
        closing_transcript_path: str | None,
        closing_transcript_key: str | None,
        closing_launch_args: builtins.list[str] | None,
        closing_account: AccountBinding | None,
        closing_end_seq: int,
        closing_started_at: datetime,
        opening_runtime: str,
        opening_runtime_label: str,
        opening_agent_id: str | None,
        opening_transcript_path: str | None,
        opening_transcript_key: str | None,
        opening_launch_args: builtins.list[str] | None,
        opening_account: AccountBinding | None,
        opening_start_seq: int,
        handoff_mode: HandoffMode,
        handoff_status: HandoffStatus,
        handoff_file: str | None = None,
        handoff_summary: str | None = None,
        handoff_prompt_id: str | None = None,
        switched_at: datetime | None = None,
    ) -> SessionSegment:
        """Atomically freezes the outgoing segment and opens the new active segment."""
        when = (switched_at or datetime.now(UTC)).isoformat()
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM session_segments WHERE session_id = ? ORDER BY segment_index ASC",
                (session_id,),
            ).fetchall()
            if not rows:
                conn.execute(
                    """INSERT INTO session_segments (
                           session_id, segment_index, runtime, runtime_label, agent_id, transcript_path,
                           transcript_key, launch_args, account_binding, start_seq, end_seq, switched_at
                       ) VALUES (?, 0, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                    (
                        session_id,
                        closing_runtime,
                        closing_runtime_label,
                        closing_agent_id,
                        closing_transcript_path,
                        closing_transcript_key,
                        json.dumps(closing_launch_args) if closing_launch_args is not None else None,
                        closing_account.model_dump_json() if closing_account else None,
                        closing_end_seq,
                        closing_started_at.isoformat(),
                    ),
                )
                next_index = 1
            else:
                last = _row_to_segment(rows[-1])
                conn.execute(
                    """UPDATE session_segments
                       SET agent_id = COALESCE(?, agent_id),
                           transcript_path = COALESCE(?, transcript_path),
                           transcript_key = COALESCE(?, transcript_key),
                           launch_args = ?,
                           account_binding = ?,
                           end_seq = ?
                       WHERE session_id = ? AND segment_index = ?""",
                    (
                        closing_agent_id,
                        closing_transcript_path,
                        closing_transcript_key,
                        json.dumps(closing_launch_args) if closing_launch_args is not None else None,
                        closing_account.model_dump_json() if closing_account else None,
                        max(last.start_seq, closing_end_seq),
                        session_id,
                        last.segment_index,
                    ),
                )
                next_index = last.segment_index + 1

            conn.execute(
                """INSERT INTO session_segments (
                       session_id, segment_index, runtime, runtime_label, agent_id, transcript_path,
                       transcript_key, launch_args, account_binding, start_seq, end_seq, switched_at,
                       from_runtime, from_runtime_label, handoff_file, handoff_mode, handoff_summary,
                       handoff_status, handoff_prompt_id
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    session_id,
                    next_index,
                    opening_runtime,
                    opening_runtime_label,
                    opening_agent_id,
                    opening_transcript_path,
                    opening_transcript_key,
                    json.dumps(opening_launch_args) if opening_launch_args is not None else None,
                    opening_account.model_dump_json() if opening_account else None,
                    opening_start_seq,
                    when,
                    closing_runtime,
                    closing_runtime_label,
                    handoff_file,
                    handoff_mode,
                    handoff_summary,
                    handoff_status,
                    handoff_prompt_id,
                ),
            )
            created = conn.execute(
                "SELECT * FROM session_segments WHERE session_id = ? AND segment_index = ?",
                (session_id, next_index),
            ).fetchone()
        assert created is not None
        return _row_to_segment(created)

    def update_active_ref(
        self,
        session_id: str,
        *,
        agent_id: str | None = None,
        transcript_path: str | None = None,
        launch_args: builtins.list[str] | None = None,
        end_seq: int | None = None,
    ) -> None:
        """Updates mutable live references on the current active segment (when discovered or archived)."""
        active = self.active(session_id)
        if active is None:
            return
        with self.db.connect() as conn:
            conn.execute(
                """UPDATE session_segments
                   SET agent_id = COALESCE(?, agent_id),
                       transcript_path = COALESCE(?, transcript_path),
                       launch_args = COALESCE(?, launch_args),
                       end_seq = COALESCE(?, end_seq)
                   WHERE session_id = ? AND segment_index = ?""",
                (
                    agent_id,
                    transcript_path,
                    json.dumps(launch_args) if launch_args is not None else None,
                    end_seq,
                    session_id,
                    active.segment_index,
                ),
            )

    def update_handoff(
        self,
        session_id: str,
        segment_index: int,
        *,
        status: HandoffStatus,
        summary: str | None = None,
        handoff_file: str | None = None,
        error: str | None = None,
        prompt_id: str | None = None,
        mode: HandoffMode | None = None,
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """UPDATE session_segments
                   SET handoff_status = ?,
                       handoff_summary = COALESCE(?, handoff_summary),
                       handoff_file = COALESCE(?, handoff_file),
                       handoff_error = ?,
                       handoff_prompt_id = COALESCE(?, handoff_prompt_id),
                       handoff_mode = COALESCE(?, handoff_mode)
                   WHERE session_id = ? AND segment_index = ?""",
                (status, summary, handoff_file, error, prompt_id, mode, session_id, segment_index),
            )

    def settle_interrupted_syncs(self) -> int:
        """At daemon startup, any segment left in `syncing` from a prior run is marked failed so it never stalls."""
        with self.db.connect() as conn:
            cur = conn.execute(
                """UPDATE session_segments
                   SET handoff_status = 'failed',
                       handoff_error = 'muxtower restarted while syncing context'
                   WHERE handoff_status = 'syncing'"""
            )
            return cur.rowcount

    def delete_session(self, session_id: str) -> None:
        """Removes all segments for a permanently deleted session and unlinks its handoff archive files."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT handoff_file FROM session_segments WHERE session_id = ? AND handoff_file IS NOT NULL",
                (session_id,),
            ).fetchall()
            conn.execute("DELETE FROM session_segments WHERE session_id = ?", (session_id,))
        for row in rows:
            raw = row["handoff_file"]
            if not raw:
                continue
            path = Path(raw)
            if self.handoff_dir is not None:
                try:
                    path.resolve().relative_to(self.handoff_dir.resolve())
                except ValueError:
                    continue
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
            except OSError as exc:
                logger.warning("session %s: could not remove handoff file %s: %s", session_id, path, exc)
