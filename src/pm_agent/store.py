"""Persistence: SQLite by default, Postgres when DATABASE_URL is set. Each
project is stored as one JSON document; weekly snapshots are kept so status
reports can diff week over week. Both backends use the same SQL and TEXT
columns, so documents and timestamps round-trip identically."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import get_settings
from .models import Project

_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    data       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    taken_at   TEXT NOT NULL,
    label      TEXT NOT NULL DEFAULT '',
    data       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_snap ON snapshots(project_id, taken_at);
"""

# Postgres URLs whose schema this process has already created. Schema creation
# runs under an advisory lock so replicas starting together do not race.
_pg_ready: set[str] = set()
_SCHEMA_LOCK_KEY = 0x5761_7970  # "Wayp"


class Store:
    def __init__(self, path: Path | str | None = None, url: str | None = None):
        # An explicit path always means SQLite (evals, tests); otherwise the
        # environment decides.
        self.url = url or ("" if path else get_settings().database_url)
        self.path: Path | None = None
        if self.url:
            self._init_pg()
            return
        self.path = Path(path) if path else get_settings().db_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as c, c:
            c.executescript(_SCHEMA)

    def _init_pg(self) -> None:
        if self.url in _pg_ready:
            return
        with self._conn() as c:  # one transaction; the xact lock is released at commit
            c.execute("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK_KEY,))
            for stmt in filter(str.strip, _SCHEMA.split(";")):
                c.execute(stmt)
        _pg_ready.add(self.url)

    def _conn(self) -> Any:
        if self.url:
            import psycopg  # only needed when Postgres is configured
            return psycopg.connect(self.url, connect_timeout=3)
        c = sqlite3.connect(self.path)
        c.execute("PRAGMA foreign_keys = ON")
        return c

    def _sql(self, query: str) -> str:
        return query.replace("?", "%s") if self.url else query

    def _write(self, query: str, params: tuple = ()) -> int:
        """Run one statement in its own transaction; returns the row count."""
        with closing(self._conn()) as c, c:
            return c.execute(self._sql(query), params).rowcount

    def _read(self, query: str, params: tuple = ()) -> list[tuple]:
        with closing(self._conn()) as c, c:
            return [tuple(r) for r in c.execute(self._sql(query), params).fetchall()]

    def ping(self) -> None:
        """Raises if the database cannot be reached."""
        self._read("SELECT 1")

    def save(self, project: Project) -> Project:
        project.updated_at = datetime.now()
        self._write(
            "INSERT INTO projects(id, name, updated_at, data) VALUES (?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, "
            "updated_at=excluded.updated_at, data=excluded.data",
            (project.id, project.name, project.updated_at.isoformat(),
             project.model_dump_json()))
        return project

    def insert_if_absent(self, project: Project) -> bool:
        """Insert unless a project with this id exists; True if inserted.
        Safe for concurrent callers (used to seed the demo project once)."""
        return self._write(
            "INSERT INTO projects(id, name, updated_at, data) VALUES (?,?,?,?) "
            "ON CONFLICT(id) DO NOTHING",
            (project.id, project.name, project.updated_at.isoformat(),
             project.model_dump_json())) == 1

    def insert_if_empty(self, project: Project) -> bool:
        """Insert only while the projects table is empty; True if inserted. Used
        to seed the demo, so a deleted demo stays deleted. Concurrent seeders
        insert the same id, so ON CONFLICT still keeps it to one row."""
        return self._write(
            "INSERT INTO projects(id, name, updated_at, data) SELECT ?,?,?,? "
            "WHERE NOT EXISTS (SELECT 1 FROM projects) ON CONFLICT(id) DO NOTHING",
            (project.id, project.name, project.updated_at.isoformat(),
             project.model_dump_json())) == 1

    def get(self, project_id: str) -> Project:
        rows = self._read("SELECT data FROM projects WHERE id=?", (project_id,))
        if not rows:
            raise KeyError(f"No project {project_id!r}")
        return Project.model_validate_json(rows[0][0])

    def list(self) -> list[tuple[str, str, str]]:
        """(id, name, updated_at), most recent first."""
        return self._read("SELECT id, name, updated_at FROM projects ORDER BY updated_at DESC")

    def delete(self, project_id: str) -> None:
        self._write("DELETE FROM projects WHERE id=?", (project_id,))

    def snapshot(self, project: Project, label: str = "") -> None:
        self._write("INSERT INTO snapshots(project_id, taken_at, label, data) VALUES (?,?,?,?)",
                    (project.id, datetime.now().isoformat(), label,
                     project.model_dump_json()))

    def snapshots(self, project_id: str) -> list[tuple[datetime, str, Project]]:
        """Oldest first."""
        rows = self._read(
            "SELECT taken_at, label, data FROM snapshots WHERE project_id=? "
            "ORDER BY taken_at", (project_id,))
        return [(datetime.fromisoformat(t), lbl, Project.model_validate_json(d))
                for t, lbl, d in rows]
