"""SQLite persistence for threads, messages, files, targets, settings, and audits."""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from core.config import DB_PATH, DEFAULT_SETTINGS, UPLOAD_DIR, ensure_data_dirs, safe_path_within

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    tool_trace_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    ext TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    category TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    path TEXT NOT NULL,
    preview_text TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS custom_schemas (
    target_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    target_type TEXT NOT NULL DEFAULT 'form',
    fields_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS target_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    data_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'submitted',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings_kv (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id TEXT NOT NULL,
    action_type TEXT NOT NULL,
    summary TEXT NOT NULL,
    before_json TEXT NOT NULL DEFAULT '{}',
    after_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS staged_drafts (
    thread_id TEXT PRIMARY KEY REFERENCES threads(id) ON DELETE CASCADE,
    draft_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(thread_id, id);
CREATE INDEX IF NOT EXISTS idx_files_thread ON files(thread_id, created_at);
CREATE INDEX IF NOT EXISTS idx_records_target ON target_records(target_id, id);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _loads(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return fallback


class Storage:
    """Thread-safe SQLite repository for workspace state and audit history."""

    def __init__(self, db_path: Path | None = None) -> None:
        env_db = os.getenv("AI_POC_DB_PATH", "").strip()
        self.db_path = db_path or (Path(env_db) if env_db else DB_PATH)
        if self.db_path == DB_PATH:
            ensure_data_dirs()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA_SQL)
            count = conn.execute("SELECT COUNT(*) FROM settings_kv").fetchone()[0]
            if count == 0:
                now = _now()
                conn.executemany(
                    "INSERT INTO settings_kv (key, value_json, updated_at) VALUES (?, ?, ?)",
                    [(k, _dumps(v), now) for k, v in DEFAULT_SETTINGS.items()],
                )

    @staticmethod
    def _to_message(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "thread_id": row["thread_id"],
            "role": row["role"],
            "content": row["content"],
            "attachments": _loads(row["attachments_json"], []),
            "tool_trace": _loads(row["tool_trace_json"], []),
            "created_at": row["created_at"],
        }

    @staticmethod
    def _to_file(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "thread_id": row["thread_id"],
            "filename": row["filename"],
            "ext": row["ext"],
            "mime_type": row["mime_type"],
            "category": row["category"],
            "size_bytes": row["size_bytes"],
            "path": row["path"],
            "preview_text": row["preview_text"],
            "metadata": _loads(row["metadata_json"], {}),
            "created_at": row["created_at"],
        }

    @staticmethod
    def _to_custom_schema(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "target_id": row["target_id"],
            "name": row["name"],
            "description": row["description"],
            "target_type": row["target_type"],
            "fields": _loads(row["fields_json"], []),
            "created_at": row["created_at"],
        }

    @staticmethod
    def _to_record(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "target_id": row["target_id"],
            "title": row["title"],
            "data": _loads(row["data_json"], {}),
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _to_audit(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "target_id": row["target_id"],
            "action_type": row["action_type"],
            "summary": row["summary"],
            "before": _loads(row["before_json"], {}),
            "after": _loads(row["after_json"], {}),
            "created_at": row["created_at"],
        }

    def ensure_default_thread(self) -> str:
        """Return the latest thread ID or create a default workspace thread."""
        threads = self.list_threads()
        return threads[0]["id"] if threads else self.create_thread("New Workspace Thread")

    def list_threads(self) -> list[dict[str, Any]]:
        """List conversation threads ordered by most recently updated."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, title, created_at, updated_at FROM threads ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def create_thread(self, title: str = "New Chat") -> str:
        """Create a new conversation thread and return its ID."""
        thread_id = uuid.uuid4().hex[:12]
        now = _now()
        clean_title = (title.strip() or "New Chat")[:80]
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO threads (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (thread_id, clean_title, now, now),
            )
        return thread_id

    def rename_thread(self, thread_id: str, title: str) -> None:
        """Update the title and timestamp of an existing thread."""
        clean_title = (title.strip() or "New Chat")[:80]
        with self._connect() as conn:
            conn.execute(
                "UPDATE threads SET title = ?, updated_at = ? WHERE id = ?",
                (clean_title, _now(), thread_id),
            )

    def delete_thread(self, thread_id: str) -> None:
        """Delete a thread and cascade-remove its messages, files, and staged draft."""
        with self._connect() as conn:
            conn.execute("DELETE FROM threads WHERE id = ?", (thread_id,))

    def add_message(
        self,
        thread_id: str,
        role: str,
        content: str,
        attachments: list[dict[str, Any]] | None = None,
        tool_trace: list[dict[str, Any]] | None = None,
    ) -> int:
        """Append a chat message to a thread and refresh the thread timestamp."""
        now = _now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO messages (thread_id, role, content, attachments_json, tool_trace_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (thread_id, role, content, _dumps(attachments or []), _dumps(tool_trace or []), now),
            )
            conn.execute("UPDATE threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            return int(cur.lastrowid)

    def list_messages(self, thread_id: str) -> list[dict[str, Any]]:
        """Return chronological messages for a given thread."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE thread_id = ? ORDER BY id ASC", (thread_id,)
            ).fetchall()
        return [self._to_message(r) for r in rows]

    def save_file_record(self, record: dict[str, Any]) -> None:
        """Insert or update metadata for an uploaded file."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO files
                (id, thread_id, filename, ext, mime_type, category, size_bytes, path, preview_text, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["id"],
                    record["thread_id"],
                    record["filename"],
                    record["ext"],
                    record["mime_type"],
                    record["category"],
                    int(record["size_bytes"]),
                    record["path"],
                    record.get("preview_text", ""),
                    _dumps(record.get("metadata", {})),
                    _now(),
                ),
            )

    def list_files(self, thread_id: str) -> list[dict[str, Any]]:
        """List uploaded file records belonging to a thread."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM files WHERE thread_id = ? ORDER BY created_at DESC", (thread_id,)
            ).fetchall()
        return [self._to_file(r) for r in rows]

    def get_file(self, file_id: str) -> dict[str, Any] | None:
        """Fetch a single file record by ID."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
        return self._to_file(row) if row else None

    def delete_file(self, file_id: str, remove_blob: bool = False) -> None:
        """Delete a file metadata row and optionally unlink its local upload safely."""
        record = self.get_file(file_id)
        with self._connect() as conn:
            conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
        if remove_blob and record and record.get("path"):
            try:
                blob_path = safe_path_within(UPLOAD_DIR, Path(record["path"]))
                blob_path.unlink(missing_ok=True)
            except ValueError:
                pass

    def list_custom_schemas(self) -> list[dict[str, Any]]:
        """Return all user-defined target schemas."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM custom_schemas ORDER BY created_at ASC").fetchall()
        return [self._to_custom_schema(r) for r in rows]

    def get_custom_schema(self, target_id: str) -> dict[str, Any] | None:
        """Fetch one user-defined target schema by ID."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM custom_schemas WHERE target_id = ?", (target_id,)
            ).fetchone()
        return self._to_custom_schema(row) if row else None

    def save_custom_schema(
        self, target_id: str, name: str, description: str, fields: list[dict[str, Any]]
    ) -> None:
        """Create or update a user-defined target schema."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO custom_schemas
                (target_id, name, description, target_type, fields_json, created_at)
                VALUES (?, ?, ?, 'form', ?, ?)
                """,
                (target_id, name, description, _dumps(fields), _now()),
            )

    def delete_custom_schema(self, target_id: str) -> None:
        """Delete a custom target schema and its associated submitted records."""
        with self._connect() as conn:
            conn.execute("DELETE FROM custom_schemas WHERE target_id = ?", (target_id,))
            conn.execute("DELETE FROM target_records WHERE target_id = ?", (target_id,))

    def insert_target_record(
        self, target_id: str, title: str, data: dict[str, Any], status: str = "submitted"
    ) -> int:
        """Insert a submitted record for a built-in or custom target."""
        now = _now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO target_records (target_id, title, data_json, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (target_id, title, _dumps(data), status, now, now),
            )
            return int(cur.lastrowid)

    def update_target_record(
        self, record_id: int, title: str, data: dict[str, Any], status: str
    ) -> None:
        """Update an existing target record."""
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE target_records
                SET title = ?, data_json = ?, status = ?, updated_at = ?
                WHERE id = ?
                """,
                (title, _dumps(data), status, _now(), record_id),
            )

    def get_target_record(self, record_id: int) -> dict[str, Any] | None:
        """Fetch one target record by numeric ID."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM target_records WHERE id = ?", (record_id,)).fetchone()
        return self._to_record(row) if row else None

    def delete_target_record(self, record_id: int) -> None:
        """Delete one target record by numeric ID."""
        with self._connect() as conn:
            conn.execute("DELETE FROM target_records WHERE id = ?", (record_id,))

    def list_target_records(self, target_id: str) -> list[dict[str, Any]]:
        """List all submitted records for a given target ordered newest first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM target_records WHERE target_id = ? ORDER BY id DESC", (target_id,)
            ).fetchall()
        return [self._to_record(r) for r in rows]

    def get_all_settings(self) -> dict[str, Any]:
        """Return all settings key-value pairs."""
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value_json FROM settings_kv ORDER BY key ASC").fetchall()
        return {r["key"]: _loads(r["value_json"], None) for r in rows}

    def replace_all_settings(self, settings: dict[str, Any]) -> None:
        """Replace all settings rows atomically for rollback restoration."""
        now = _now()
        with self._connect() as conn:
            conn.execute("DELETE FROM settings_kv")
            conn.executemany(
                "INSERT INTO settings_kv (key, value_json, updated_at) VALUES (?, ?, ?)",
                [(k, _dumps(v), now) for k, v in settings.items()],
            )

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        """Merge updated setting values and return the resulting settings map."""
        now = _now()
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO settings_kv (key, value_json, updated_at) VALUES (?, ?, ?)",
                [(k, _dumps(v), now) for k, v in updates.items()],
            )
        return self.get_all_settings()

    def record_audit(
        self,
        target_id: str,
        action_type: str,
        summary: str,
        before_state: Any,
        after_state: Any,
    ) -> int:
        """Persist an audit entry with before and after snapshots."""
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO audit_log (target_id, action_type, summary, before_json, after_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (target_id, action_type, summary, _dumps(before_state), _dumps(after_state), _now()),
            )
            return int(cur.lastrowid)

    def list_audit_log(self, limit: int = 40) -> list[dict[str, Any]]:
        """List recent audit entries ordered newest first."""
        safe_limit = min(max(1, int(limit)), 200)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (safe_limit,)
            ).fetchall()
        return [self._to_audit(r) for r in rows]

    def get_audit_entry(self, audit_id: int) -> dict[str, Any] | None:
        """Fetch one audit log entry by ID."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM audit_log WHERE id = ?", (audit_id,)).fetchone()
        return self._to_audit(row) if row else None

    def save_staged_draft(self, thread_id: str, draft: dict[str, Any]) -> None:
        """Persist the active staged draft for a thread."""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO staged_drafts (thread_id, draft_json, updated_at) VALUES (?, ?, ?)",
                (thread_id, _dumps(draft), _now()),
            )

    def get_staged_draft(self, thread_id: str) -> dict[str, Any] | None:
        """Return the active staged draft for a thread, if any."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT draft_json FROM staged_drafts WHERE thread_id = ?", (thread_id,)
            ).fetchone()
        return _loads(row["draft_json"], None) if row else None

    def clear_staged_draft(self, thread_id: str) -> None:
        """Remove any staged draft belonging to a thread."""
        with self._connect() as conn:
            conn.execute("DELETE FROM staged_drafts WHERE thread_id = ?", (thread_id,))

    def wipe_all_data(self) -> str:
        """Delete all threads, files, drafts, records, and audits, returning a fresh thread ID."""
        with self._connect() as conn:
            for table in (
                "staged_drafts",
                "messages",
                "files",
                "threads",
                "custom_schemas",
                "target_records",
                "audit_log",
                "settings_kv",
            ):
                conn.execute(f"DELETE FROM {table}")
            now = _now()
            conn.executemany(
                "INSERT INTO settings_kv (key, value_json, updated_at) VALUES (?, ?, ?)",
                [(k, _dumps(v), now) for k, v in DEFAULT_SETTINGS.items()],
            )
        return self.create_thread("New Workspace Thread")
