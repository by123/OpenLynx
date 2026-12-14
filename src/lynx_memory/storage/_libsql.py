"""libSQL (Turso) embedded-replica connection adapter.

The libSQL Python client returns plain tuples and has no `sqlite3.Row`
equivalent, while the rest of the storage layer relies on `dict(row)`,
`row["name"]`, `row[i]` and iterating the result of `.execute(...)`. This
module wraps a libSQL connection so it quacks like the stdlib `sqlite3`
connection the code already expects.

Only the surface actually used by the storage layer is implemented:
`execute`, `executescript`, `commit`, `close`, plus `sync()` for the
embedded replica.
"""
from __future__ import annotations

from typing import Any, Iterator, List, Optional, Sequence


class _Row:
    """sqlite3.Row-like view over a tuple + column names.

    Supports positional (`row[0]`), named (`row["id"]`) access, `keys()`,
    iteration over values, and `dict(row)` (via the mapping protocol).
    """

    __slots__ = ("_names", "_values", "_index")

    def __init__(self, names: Sequence[str], values: Sequence[Any]) -> None:
        self._names = names
        self._values = values
        self._index = {n: i for i, n in enumerate(names)}

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            return self._values[self._index[key]]
        return self._values[key]

    def keys(self) -> List[str]:
        return list(self._names)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        return f"_Row({dict(zip(self._names, self._values))!r})"


class _Result:
    """Cursor-like proxy: rows come back as `_Row`, and it is iterable."""

    def __init__(self, cursor: Any) -> None:
        self._cur = cursor
        desc = getattr(cursor, "description", None)
        self._names = [d[0] for d in desc] if desc else []

    def fetchone(self) -> Optional[_Row]:
        row = self._cur.fetchone()
        return _Row(self._names, row) if row is not None else None

    def fetchall(self) -> List[_Row]:
        return [_Row(self._names, r) for r in self._cur.fetchall()]

    def __iter__(self) -> Iterator[_Row]:
        for r in self._cur.fetchall():
            yield _Row(self._names, r)

    @property
    def rowcount(self) -> int:
        rc = getattr(self._cur, "rowcount", -1)
        return rc if isinstance(rc, int) else -1

    @property
    def lastrowid(self) -> Any:
        return getattr(self._cur, "lastrowid", None)


class LibsqlConnection:
    """Minimal `sqlite3.Connection`-compatible wrapper over a libSQL conn."""

    def __init__(self, raw: Any) -> None:
        self._raw = raw

    def execute(self, sql: str, params: Optional[Sequence[Any]] = None) -> _Result:
        # Turso/libSQL forbids `PRAGMA user_version = N` over its protocol
        # (reads are fine, writes are not). Redirect user_version through a
        # `_meta` table so the migration logic in _base.py works unchanged.
        stripped = sql.strip().rstrip(";").strip()
        low = stripped.lower()
        if low.startswith("pragma user_version"):
            if "=" in stripped:
                value = int(stripped.split("=", 1)[1].strip())
                self._raw.execute(
                    "INSERT INTO _meta(key, value) VALUES('user_version', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (value,),
                )
                return _Result(self._raw.execute("SELECT 1 WHERE 0"))
            cur = self._raw.execute(
                "SELECT COALESCE((SELECT value FROM _meta WHERE key='user_version'), 0)"
            )
            return _Result(cur)
        if params:
            cur = self._raw.execute(stripped, tuple(params))
        else:
            cur = self._raw.execute(stripped)
        return _Result(cur)

    def executescript(self, script: str) -> "LibsqlConnection":
        self._raw.executescript(script)
        return self

    def commit(self) -> None:
        self._raw.commit()

    def sync(self) -> None:
        self._raw.sync()

    def close(self) -> None:
        try:
            self._raw.close()
        except Exception:
            pass


def connect_replica(
    local_path: str, sync_url: str, auth_token: str, do_sync: bool = True
) -> LibsqlConnection:
    """Open a libSQL embedded replica at `local_path` synced with `sync_url`.

    When `do_sync` is True, pull the latest remote state into the local
    replica (a network round-trip) and ensure the `_meta` version table
    exists. When False, just open the local replica for fast offline-ish
    reads — callers throttle how often a pull happens.
    """
    import libsql_experimental as libsql

    raw = libsql.connect(local_path, sync_url=sync_url, auth_token=auth_token)
    if do_sync:
        raw.sync()  # pull remote state into the local replica
        # version-tracking table (Turso disallows `PRAGMA user_version = N`)
        raw.execute("CREATE TABLE IF NOT EXISTS _meta (key TEXT PRIMARY KEY, value INTEGER)")
        raw.commit()
    return LibsqlConnection(raw)
