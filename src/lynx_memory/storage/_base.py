"""Memory base: schema, connection, chroma collections, indexing helpers."""
from __future__ import annotations

import logging
import os
import sqlite3
from pathlib import Path
from typing import List, Optional

from ..config import GLOBAL_DATA_DIR, ensure_dirs, paths_for
from ..embeddings import embed_one, embedding_backend

logger = logging.getLogger(__name__)

TAG_KIND_WEIGHTS = {
    "user.role": 0.22,
    "user.preference": 0.18,
    "project.repo": 0.12,
    "project.stack": 0.08,
    "module.feature": 0.04,
    "custom": 0.0,
}

# Work journal (v5): derived, claude-written summaries — see worklog.py.
# `worklog_units` = one (project × day) unit; `work_items` = its work items and
# reusable facts (queryable); `project_cards` = rolling per-project state.
WORKLOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS worklog_units (
    id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    project_key TEXT NOT NULL,
    project_name TEXT,
    headline TEXT,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'partial',
    turn_count INTEGER DEFAULT 0,
    session_count INTEGER DEFAULT 0,
    automation_runs INTEGER DEFAULT 0,
    first_ts REAL,
    last_ts REAL,
    source_stores TEXT,
    input_hash TEXT NOT NULL,
    prompt_version INTEGER NOT NULL,
    model TEXT,
    host TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    deleted_at REAL
);
CREATE INDEX IF NOT EXISTS idx_worklog_units_day ON worklog_units(day);
CREATE INDEX IF NOT EXISTS idx_worklog_units_project ON worklog_units(project_key, day);
CREATE TABLE IF NOT EXISTS work_items (
    id TEXT PRIMARY KEY,
    unit_id TEXT NOT NULL,
    day TEXT NOT NULL,
    project_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    type TEXT,
    title TEXT,
    text TEXT NOT NULL,
    status TEXT,
    data TEXT,
    created_at REAL NOT NULL,
    deleted_at REAL
);
CREATE INDEX IF NOT EXISTS idx_work_items_unit ON work_items(unit_id);
CREATE INDEX IF NOT EXISTS idx_work_items_project ON work_items(project_key, day);
CREATE TABLE IF NOT EXISTS project_cards (
    project_key TEXT PRIMARY KEY,
    project_name TEXT,
    body TEXT NOT NULL,
    folded TEXT,
    through_day TEXT,
    model TEXT,
    host TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    started_at REAL NOT NULL,
    ended_at REAL,
    cwd TEXT
);
CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    ts REAL NOT NULL,
    cwd TEXT,
    user_msg TEXT NOT NULL,
    assistant_msg TEXT NOT NULL,
    user_uuid TEXT,
    summary TEXT,
    summary_source TEXT,
    summary_model TEXT,
    summary_ts REAL,
    deleted_at REAL
);
CREATE TABLE IF NOT EXISTS summaries (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    ts REAL NOT NULL,
    summary TEXT NOT NULL,
    turn_count INTEGER DEFAULT 0,
    deleted_at REAL
);
CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id);
CREATE INDEX IF NOT EXISTS idx_turns_ts ON turns(ts);
CREATE INDEX IF NOT EXISTS idx_summaries_session ON summaries(session_id);
CREATE TABLE IF NOT EXISTS tags (
    name TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'custom',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS turn_tags (
    turn_id TEXT NOT NULL,
    tag_name TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    confidence REAL,
    PRIMARY KEY (turn_id, tag_name)
);
CREATE INDEX IF NOT EXISTS idx_turn_tags_turn ON turn_tags(turn_id);
CREATE INDEX IF NOT EXISTS idx_turn_tags_tag ON turn_tags(tag_name);
CREATE TABLE IF NOT EXISTS retrievals (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    session_id TEXT,
    cwd TEXT,
    prompt TEXT NOT NULL,
    scope_used TEXT,
    hit_count INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS retrieval_hits (
    retrieval_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    scope TEXT,
    kind TEXT,
    score REAL,
    rank INTEGER,
    PRIMARY KEY (retrieval_id, turn_id)
);
CREATE INDEX IF NOT EXISTS idx_retrievals_ts ON retrievals(ts);
CREATE INDEX IF NOT EXISTS idx_retrieval_hits_turn ON retrieval_hits(turn_id);
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    text TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS turn_vectors (
    id TEXT PRIMARY KEY,
    dim INTEGER,
    vec BLOB
);
CREATE TABLE IF NOT EXISTS summary_vectors (
    id TEXT PRIMARY KEY,
    dim INTEGER,
    vec BLOB
);
""" + WORKLOG_SCHEMA


# Schema version stored in `PRAGMA user_version`. Bump when adding a
# migration. Fresh DBs jump straight to TARGET after SCHEMA runs (SCHEMA
# already includes every column); pre-existing DBs get patched by the
# corresponding migration step.
TARGET_SCHEMA_VERSION = 5


def _migrate_to_v1(db: sqlite3.Connection) -> None:
    """Idempotent bridge for DBs created before user_version tracking.

    Adds the columns/indexes that SCHEMA now declares but older stores may
    be missing. Safe to run on a fresh DB (every check is "if missing").
    """
    cols = {r[1] for r in db.execute("PRAGMA table_info(turns)")}
    for col, ddl in (
        ("user_uuid", "ALTER TABLE turns ADD COLUMN user_uuid TEXT"),
        ("summary", "ALTER TABLE turns ADD COLUMN summary TEXT"),
        ("summary_source", "ALTER TABLE turns ADD COLUMN summary_source TEXT"),
        ("summary_model", "ALTER TABLE turns ADD COLUMN summary_model TEXT"),
        ("summary_ts", "ALTER TABLE turns ADD COLUMN summary_ts REAL"),
    ):
        if col not in cols:
            db.execute(ddl)
    tag_cols = {r[1] for r in db.execute("PRAGMA table_info(tags)")}
    if "kind" not in tag_cols:
        db.execute("ALTER TABLE tags ADD COLUMN kind TEXT NOT NULL DEFAULT 'custom'")
    turn_tag_cols = {r[1] for r in db.execute("PRAGMA table_info(turn_tags)")}
    if "source" not in turn_tag_cols:
        db.execute(
            "ALTER TABLE turn_tags ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'"
        )
    if "confidence" not in turn_tag_cols:
        db.execute("ALTER TABLE turn_tags ADD COLUMN confidence REAL")
    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_turns_user_uuid "
        "ON turns(session_id, user_uuid) WHERE user_uuid IS NOT NULL"
    )


def _migrate_to_v2(db: sqlite3.Connection) -> None:
    """Add the per-store singleton `goals` table (goal-aware gating/summaries)."""
    db.execute(
        "CREATE TABLE IF NOT EXISTS goals ("
        "id INTEGER PRIMARY KEY CHECK (id = 1), "
        "text TEXT NOT NULL, "
        "created_at REAL NOT NULL, "
        "updated_at REAL NOT NULL)"
    )


def _migrate_to_v3(db) -> None:
    """Add vector tables for libSQL-synced semantic search (one source of
    truth that travels with the DB). Harmless/unused for local Chroma stores."""
    db.execute(
        "CREATE TABLE IF NOT EXISTS turn_vectors ("
        "id TEXT PRIMARY KEY, dim INTEGER, vec BLOB)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS summary_vectors ("
        "id TEXT PRIMARY KEY, dim INTEGER, vec BLOB)"
    )


def _migrate_to_v4(db) -> None:
    """Add `deleted_at` for soft-delete (NULL = live, a timestamp = hidden).

    Soft-deletes are plain UPDATEs, so on a synced store they ride the libSQL
    embedded-replica write path and propagate to the remote Turso primary just
    like any other write — no separate push step. The row (and its tags /
    retrieval-hit links) is kept; only the vector is dropped so it stops
    surfacing in semantic search. Every read path filters `deleted_at IS NULL`.
    """
    for table in ("turns", "summaries"):
        cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        if "deleted_at" not in cols:
            db.execute(f"ALTER TABLE {table} ADD COLUMN deleted_at REAL")
    db.execute("CREATE INDEX IF NOT EXISTS idx_turns_deleted ON turns(deleted_at)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_summaries_deleted ON summaries(deleted_at)")


def _migrate_to_v5(db) -> None:
    """Add the work-journal tables (worklog_units / work_items / project_cards)."""
    for stmt in WORKLOG_SCHEMA.split(";"):
        if stmt.strip():
            db.execute(stmt)


# Map version -> migration function. To add a v6: write _migrate_to_v6,
# add entry here, bump TARGET_SCHEMA_VERSION.
_MIGRATIONS = {
    1: _migrate_to_v1,
    2: _migrate_to_v2,
    3: _migrate_to_v3,
    4: _migrate_to_v4,
    5: _migrate_to_v5,
}


def _apply_migrations(db: sqlite3.Connection) -> bool:
    """Bring the DB to TARGET_SCHEMA_VERSION. Returns True if anything ran."""
    current = db.execute("PRAGMA user_version").fetchone()[0]
    if current >= TARGET_SCHEMA_VERSION:
        return False
    for version in range(current + 1, TARGET_SCHEMA_VERSION + 1):
        migration = _MIGRATIONS.get(version)
        if migration is not None:
            migration(db)
        db.execute(f"PRAGMA user_version = {version}")
    return True


class SyncUnavailable(RuntimeError):
    """A synced store could not open its replica (lock busy / remote down) and
    the caller asked for `strict_sync` instead of the local-sqlite fallback."""


def _replica_lock_path(replica: Path) -> Path:
    return replica.with_name(replica.name + ".lock")


def _acquire_replica_lock(replica: Path, timeout: float):
    """Acquire an exclusive *inter-process* lock for a libSQL embedded replica.

    Hooks run as separate short-lived OS processes; the in-process
    `threading.Lock`s in `storage/__init__` don't coordinate across them, so
    two hooks writing the same `sync-<db>` replica concurrently corrupt it
    ("database disk image is malformed" / "wal_insert_begin failed"). A POSIX
    `flock` serializes them. It auto-releases when the fd closes or the process
    dies, so a killed/timed-out hook never leaves a stale lock.

    Returns the held fd, or None if `timeout` seconds elapse without acquiring
    (caller then degrades to plain local sqlite rather than blocking forever).
    """
    import fcntl
    import time

    fd = os.open(str(_replica_lock_path(replica)), os.O_CREAT | os.O_RDWR, 0o600)
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            if time.monotonic() >= deadline:
                os.close(fd)
                return None
            time.sleep(0.05)


def _release_replica_lock(fd) -> None:
    if fd is None:
        return
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        os.close(fd)
    except OSError:
        pass


def resolve_sync(data_dir: Path) -> "tuple[str, str, bool]":
    """Resolve this store's sync config as (url, token, enabled).

    A project store reads `<data_dir>/sync.json` (its own Turso DB, written
    by `lynx-memory sync init`); the GLOBAL store falls back to the
    OPENLYNX_SYNC_* env vars. Per-store config avoids the env-var collision
    that would happen if project and global shared OPENLYNX_SYNC_URL in one
    process (e.g. the web server). Unconfigured stores get ("", "", False).
    """
    import json

    cfg = data_dir / "sync.json"
    if cfg.exists():
        try:
            d = json.loads(cfg.read_text())
            return (
                str(d.get("url", "")).strip(),
                str(d.get("token", "")).strip(),
                bool(d.get("enabled", True)),
            )
        except Exception:
            logger.exception("invalid sync.json at %s", cfg)
            return "", "", False

    try:
        is_global = data_dir.resolve() == GLOBAL_DATA_DIR.resolve()
    except Exception:
        is_global = data_dir == GLOBAL_DATA_DIR
    if is_global:
        return (
            os.environ.get("OPENLYNX_SYNC_URL", "").strip(),
            os.environ.get("OPENLYNX_SYNC_TOKEN", "").strip(),
            os.environ.get("OPENLYNX_SYNC_ENABLED", "").strip().lower()
            in ("1", "true", "yes", "on"),
        )
    return "", "", False


def _read_replica(replica: Path):
    """Use a fresh read-only connection while holding the replica lock.

    Only current schemas qualify. Bootstrap and migrations need a real
    libSQL client because all writes must go through the remote primary.
    """
    from ._libsql import LibsqlConnection

    db = sqlite3.connect(replica.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        # libSQL stores schema version in _meta rather than SQLite's header.
        conn = LibsqlConnection(db)
        if conn.execute("PRAGMA user_version").fetchone()[0] >= TARGET_SCHEMA_VERSION:
            return conn
    except sqlite3.OperationalError:
        # A replica created before _meta needs normal initialization.
        pass
    except Exception:
        db.close()
        raise
    db.close()
    return None


class _MemoryBase:
    def __init__(
        self,
        data_dir: Optional[Path] = None,
        *,
        hold_replica_lock: bool = True,
        strict_sync: bool = False,
        read_only_replica: bool = False,
        lock_timeout: Optional[float] = None,
    ) -> None:
        self.data_dir = data_dir or GLOBAL_DATA_DIR
        paths = paths_for(self.data_dir)
        ensure_dirs(self.data_dir)
        paths["chroma_dir"].mkdir(parents=True, exist_ok=True)

        self.db_path = paths["db_path"]
        self.chroma_dir = paths["chroma_dir"]

        # Cross-process lock for the libSQL replica. Short-lived hook/CLI
        # processes hold it for their whole lifetime (`hold_replica_lock=True`)
        # so their interleaved writes can't corrupt the replica; the long-lived
        # shared Memory (web UI) sets this False to avoid starving hooks, and
        # only locks briefly around `sync()`.
        self._hold_replica_lock = hold_replica_lock
        # strict_sync: raise SyncUnavailable instead of silently opening the
        # stale local memory.db when the replica can't be opened. Batch jobs
        # (worklog, reconcile) use it — reading or writing the fallback DB would
        # build summaries from partial data or hide their own writes.
        self._strict_sync = strict_sync
        self._lock_timeout = lock_timeout
        self._replica_lock_fd = None

        self.synced, init_schema = self._open_db(read_only_replica=read_only_replica)
        if init_schema:
            self.db.executescript(SCHEMA)
            if self.synced:
                # make the new schema visible in the local replica before
                # migrations read it (writes go to the primary, reads are local)
                self.db.commit()
                self.db.sync()
        # migrations are cheap (a local user_version read) and only write on a
        # real upgrade, so run them every open — this lets a new migration (e.g.
        # v3 vector tables) reach an already-initialized synced replica.
        migrated = _apply_migrations(self.db)
        self.db.commit()
        if self.synced and (init_schema or migrated):
            # replica writes go to the primary; pull so new tables are
            # readable locally in this same process
            self.db.sync()

        # The schema/migration/first-sync above is the most replica-mutating
        # phase, so it always runs under the lock. A long-lived shared Memory
        # (web UI) drops it now so it doesn't block hooks; it re-locks briefly
        # inside `sync()`. Hooks keep holding it until `close()`.
        if self.synced and not self._hold_replica_lock:
            _release_replica_lock(self._replica_lock_fd)
            self._replica_lock_fd = None

        if self.synced:
            # vectors live in Turso (sync) — brute-force cosine, no Chroma.
            from ._libsql import LibsqlVectorCollection

            self.chroma = None
            self.turns = LibsqlVectorCollection(self.db, "turn")
            self.summaries = LibsqlVectorCollection(self.db, "summary")
        else:
            import chromadb
            from chromadb.config import Settings

            self.chroma = chromadb.PersistentClient(
                path=str(self.chroma_dir),
                settings=Settings(anonymized_telemetry=False),
            )
            self.turns = self.chroma.get_or_create_collection(
                "turns", embedding_function=None, metadata={"hnsw:space": "cosine"}
            )
            self.summaries = self.chroma.get_or_create_collection(
                "summaries", embedding_function=None, metadata={"hnsw:space": "cosine"}
            )

    def _open_db(self, *, read_only_replica: bool = False) -> "tuple[bool, bool]":
        """Open self.db. Returns (synced, init_schema).

        `synced` is True when self.db is a libSQL embedded replica. `init_schema`
        is True when the caller should run SCHEMA + migrations (always for local
        sqlite; for a replica only on first creation, so periodic opens skip the
        network write-through of `CREATE TABLE IF NOT EXISTS`).

        Each store resolves its own sync config (see _resolve_sync): the GLOBAL
        store from OPENLYNX_SYNC_* env vars, a project store from its own
        `<data_dir>/sync.json` (so it syncs to its own Turso DB without colliding
        with the global env vars). Unconfigured stores stay on local sqlite3, so
        the feature is fully opt-in per store.

        To keep the latency-sensitive read path (on_prompt) fast, a remote pull
        happens at most once per OPENLYNX_SYNC_INTERVAL seconds (default 60),
        tracked by a sentinel file's mtime; other opens read the local replica.
        """
        import time

        sync_url, sync_token, enabled = resolve_sync(self.data_dir)

        if enabled and sync_url and sync_token:
            try:
                from ._libsql import connect_replica

                replica = self.db_path.with_name("sync-" + self.db_path.name)
                sentinel = replica.with_name(replica.name + ".synced")
                # Serialize replica access across processes (see
                # _acquire_replica_lock). Bounded wait, then degrade to local
                # sqlite rather than block a latency-sensitive hook forever.
                try:
                    lock_timeout = (
                        float(self._lock_timeout)
                        if self._lock_timeout is not None
                        else float(os.environ.get("OPENLYNX_SYNC_LOCK_TIMEOUT", "30") or 30)
                    )
                except ValueError:
                    lock_timeout = 30.0
                self._replica_lock_fd = _acquire_replica_lock(replica, lock_timeout)
                if self._replica_lock_fd is None:
                    logger.warning(
                        "libSQL replica lock busy after %.0fs; using local sqlite", lock_timeout
                    )
                    raise TimeoutError("replica lock contended")

                # A concurrent request may have initialized or pulled the
                # replica while we waited. Recheck only after taking the lock.
                first_time = not replica.exists()
                try:
                    interval = float(os.environ.get("OPENLYNX_SYNC_INTERVAL", "60") or 60)
                except ValueError:
                    interval = 60.0
                stale = (not sentinel.exists()) or (time.time() - sentinel.stat().st_mtime >= interval)
                do_sync = first_time or stale

                if read_only_replica and not do_sync:
                    snapshot = _read_replica(replica)
                    if snapshot is not None:
                        self.db = snapshot
                        return True, False

                try:
                    self.db = connect_replica(str(replica), sync_url, sync_token, do_sync=do_sync)
                except Exception:
                    if not (read_only_replica and stale and not first_time):
                        raise
                    # Offline browsing may use the last successfully synced
                    # snapshot. Never redirect writes or advance the sentinel.
                    snapshot = _read_replica(replica)
                    if snapshot is None:
                        raise
                    logger.warning("Replica refresh failed; reading the last local snapshot")
                    self.db = snapshot
                    return True, False
                if do_sync:
                    sentinel.touch()
                return True, first_time
            except Exception:
                if self._strict_sync:
                    _release_replica_lock(self._replica_lock_fd)
                    self._replica_lock_fd = None
                    raise SyncUnavailable(f"synced store {self.data_dir} unavailable (lock busy or remote down)")
                logger.exception("libSQL sync connect failed; falling back to local sqlite")
                _release_replica_lock(self._replica_lock_fd)
                self._replica_lock_fd = None

        self.db = sqlite3.connect(self.db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        return False, True

    def sync(self) -> None:
        """Pull/push the synced replica (no-op for a local sqlite store)."""
        if not self.synced:
            return
        if self._replica_lock_fd is not None:
            # Lifetime lock already held (hook/CLI) — just sync.
            try:
                self.db.sync()
            except Exception:
                logger.exception("libSQL sync failed")
            return
        # Long-lived shared Memory (web UI): lock only around the network sync,
        # the one replica-mutating call it makes after init.
        replica = self.db_path.with_name("sync-" + self.db_path.name)
        try:
            timeout = float(os.environ.get("OPENLYNX_SYNC_LOCK_TIMEOUT", "30") or 30)
        except ValueError:
            timeout = 30.0
        fd = _acquire_replica_lock(replica, timeout)
        try:
            self.db.sync()
        except Exception:
            logger.exception("libSQL sync failed")
        finally:
            _release_replica_lock(fd)

    def close(self) -> None:
        self.db.close()
        _release_replica_lock(getattr(self, "_replica_lock_fd", None))
        self._replica_lock_fd = None

    # ---- chroma indexing helpers (used by turns/summaries CRUD) ----
    def _index_turn_document(
        self,
        turn_id: str,
        *,
        session_id: str,
        ts: float,
        cwd: Optional[str],
        user_msg: str,
        assistant_msg: str,
        action: str = "upsert",
    ) -> bool:
        if embedding_backend() == "local":
            return True
        doc = f"User: {user_msg}\n\nAssistant: {assistant_msg}"
        meta = {"session_id": session_id, "ts": ts, "cwd": cwd or ""}
        try:
            vec = embed_one(doc, input_type="document")
            if action == "insert":
                self.turns.add(ids=[turn_id], embeddings=[vec], documents=[doc], metadatas=[meta])
            else:
                self.turns.upsert(
                    ids=[turn_id],
                    embeddings=[vec],
                    documents=[doc],
                    metadatas=[meta],
                )
            return True
        except Exception:
            logger.exception("turn indexing failed for %s", turn_id)
            return False

    def _index_summary_document(
        self, summary_id: str, *, session_id: str, ts: float, summary: str
    ) -> None:
        if embedding_backend() == "local":
            return
        try:
            vec = embed_one(summary, input_type="document")
            self.summaries.add(
                ids=[summary_id],
                embeddings=[vec],
                documents=[summary],
                metadatas=[{"session_id": session_id, "ts": ts}],
            )
        except Exception:
            logger.exception("summary indexing failed for %s", summary_id)

    @staticmethod
    def _tag_weight_for_kinds(kinds: List[str]) -> float:
        if not kinds:
            return 0.0
        return max(TAG_KIND_WEIGHTS.get(kind, 0.0) for kind in kinds)
