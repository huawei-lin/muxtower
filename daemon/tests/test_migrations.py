"""Migrations: every one runs on an empty database, and a migration is cut into statements where SQLite says one
ends, never at a ";" inside a comment, a string literal or a trigger's body."""

import sqlite3
from importlib import resources
from pathlib import Path

from muxtower.infra.db import Database, statements

# A made-up migration with a ";" everywhere a plain split went wrong.
FIXTURE = """-- Notes; kept for the owner (`notes/`); one row each.
CREATE TABLE notes (
    id INTEGER PRIMARY KEY,
    text TEXT NOT NULL DEFAULT 'a; b',  -- a default with a ";" in it; still one statement
    edits INTEGER NOT NULL DEFAULT 0
);
/* A block comment; with a ";" too. */
CREATE TABLE note_log (note_id INTEGER, what TEXT);
CREATE TRIGGER note_edited AFTER UPDATE OF text ON notes
BEGIN
    UPDATE notes SET edits = edits + 1 WHERE id = NEW.id;
    INSERT INTO note_log (note_id, what) VALUES (NEW.id, 'edited; once more');
END;
INSERT INTO notes (id) VALUES (1); INSERT INTO notes (id, text) VALUES (2, 'two;');
-- A last comment; nothing after it.
"""


def test_a_statement_is_cut_only_where_it_ends() -> None:
    cut = statements(FIXTURE)
    assert [s.split()[0:2] for s in cut] == [
        ["--", "Notes;"], ["/*", "A"], ["CREATE", "TRIGGER"], ["INSERT", "INTO"], ["INSERT", "INTO"],
    ]  # fmt: skip
    assert all(sqlite3.complete_statement(s) for s in cut)
    conn = sqlite3.connect(":memory:")
    with conn:  # one transaction, a statement at a time, as `migrate` runs them
        for statement in cut:
            conn.execute(statement)
    conn.execute("UPDATE notes SET text = 'changed' WHERE id = 1")
    assert conn.execute("SELECT id, text, edits FROM notes ORDER BY id").fetchall() == [
        (1, "changed", 1), (2, "two;", 0),
    ]  # fmt: skip
    assert conn.execute("SELECT * FROM note_log").fetchall() == [(1, "edited; once more")]


def test_empty_and_comment_only_pieces_are_dropped_and_a_last_statement_without_its_semicolon_kept() -> None:
    assert statements("") == []
    assert statements("-- only a comment; and another\n\n  \n") == []
    assert statements("CREATE TABLE a (x);\n-- done;\n") == ["CREATE TABLE a (x);"]
    assert statements("CREATE TABLE a (x);\nCREATE TABLE b (y)") == ["CREATE TABLE a (x);", "CREATE TABLE b (y)"]


def test_every_migration_runs_on_an_empty_database(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    db.migrate()
    shipped = sorted(
        f.name.removesuffix(".sql")
        for f in resources.files("muxtower.infra.migrations").iterdir()
        if f.name.endswith(".sql")
    )
    with db.connect() as conn:
        applied = sorted(r["version"] for r in conn.execute("SELECT version FROM schema_migrations"))
    assert applied == shipped and len(shipped) > 50
    db.migrate()  # again: nothing left to do, nothing fails
    db.close()


def test_the_shipped_migrations_cut_as_the_plain_split_did() -> None:
    """None had a ";" in the wrong place (one that did failed): each cuts into the same statements."""
    for f in resources.files("muxtower.infra.migrations").iterdir():
        if f.name.endswith(".sql"):
            text = f.read_text()
            old = [p.strip() + ";" for p in text.split(";") if p.strip() and not _comments_only(p)]
            assert [s.rstrip(";") + ";" for s in statements(text)] == old, f.name


def _comments_only(piece: str) -> bool:
    return all(not line.strip() or line.strip().startswith("--") for line in piece.splitlines())


def test_upgrade_from_session_scoped_side_chats(tmp_path: Path) -> None:
    db = Database(tmp_path / "legacy.db")
    with db.connect() as conn:
        conn.execute("CREATE TABLE schema_migrations (version TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO schema_migrations VALUES ('049_side_chat')")
        conn.execute(
            "CREATE TABLE side_chat_messages (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, role TEXT NOT NULL, "
            "content TEXT NOT NULL, quote TEXT, created_at TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO side_chat_messages VALUES ('m', 's', 'user', 'old question', NULL, '2026-01-01')")
    db.migrate()
    db.migrate()
    with db.connect() as conn:
        assert conn.execute("SELECT thread FROM side_chat_messages WHERE id = 'm'").fetchone()[0] == ""
        assert conn.execute("SELECT count(*) FROM side_chat_messages WHERE thread = 'new'").fetchone()[0] == 0
        assert conn.execute("SELECT content FROM side_chat_messages WHERE id = 'm'").fetchone()[0] == "old question"
    db.close()
