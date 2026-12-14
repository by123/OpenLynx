"""Sessions / turns / summaries CRUD."""
from __future__ import annotations

import time
import uuid
from typing import Any, Dict, Iterator, List, Optional

# Keep `IN (...)` lists under SQLite's bound-variable limit (999 on older
# builds) so a set-based delete stays a single statement per chunk.
_SQL_MAX_VARS = 900


def _chunked(items: List[str], size: int) -> Iterator[List[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


# The transcript importers use distinct user message IDs. Older records
# without an ID cannot reliably be attributed to a host.
TURN_HOST = """CASE WHEN t.user_uuid LIKE 'agy-step-%:user' THEN 'Antigravity'
                    WHEN t.user_uuid LIKE '%:user' THEN 'Codex'
                    WHEN t.user_uuid IS NOT NULL THEN 'Claude Code'
                    ELSE 'Unknown' END"""


def turn_filter(query=None, tag=None, since=None, until=None, host=None, referenced=False):
    """Shared by the gallery count, result page and local ranking."""
    clauses = ["t.deleted_at IS NULL"]
    params = []
    if tag:
        clauses.append("t.id IN (SELECT turn_id FROM turn_tags WHERE tag_name = ?)")
        params.append(tag)
    if query:
        clauses.append("(t.user_msg LIKE ? OR t.assistant_msg LIKE ?)")
        params.extend([f"%{query}%"] * 2)
    if since is not None:
        clauses.append("t.ts >= ?")
        params.append(since)
    if until is not None:
        clauses.append("t.ts < ?")
        params.append(until)
    if host:
        clauses.append(f"{TURN_HOST} = ?")
        params.append(host)
    if referenced:
        clauses.append("t.id IN (SELECT turn_id FROM retrieval_hits)")
    return " AND ".join(clauses), params


class _CrudMixin:
    # ---------- sessions ----------
    def ensure_session(self, session_id: str, cwd: Optional[str] = None) -> None:
        cur = self.db.execute("SELECT id FROM sessions WHERE id = ?", (session_id,))
        if cur.fetchone():
            return
        self.db.execute(
            "INSERT INTO sessions(id, started_at, cwd) VALUES(?,?,?)",
            (session_id, time.time(), cwd),
        )
        self.db.commit()

    def end_session(self, session_id: str) -> None:
        self.db.execute(
            "UPDATE sessions SET ended_at = ? WHERE id = ?",
            (time.time(), session_id),
        )
        self.db.commit()

    # ---------- turns ----------
    def add_turn(
        self,
        session_id: str,
        user_msg: str,
        assistant_msg: str,
        cwd: Optional[str] = None,
    ) -> str:
        turn_id = str(uuid.uuid4())
        ts = time.time()
        self.db.execute(
            "INSERT INTO turns(id, session_id, ts, cwd, user_msg, assistant_msg) VALUES(?,?,?,?,?,?)",
            (turn_id, session_id, ts, cwd, user_msg, assistant_msg),
        )
        self.db.commit()
        self._index_turn_document(
            turn_id,
            session_id=session_id,
            ts=ts,
            cwd=cwd,
            user_msg=user_msg,
            assistant_msg=assistant_msg,
            action="insert",
        )
        self.refresh_auto_tags(turn_id, user_msg=user_msg, assistant_msg=assistant_msg, cwd=cwd)
        return turn_id

    def upsert_turn(
        self,
        session_id: str,
        user_uuid: str,
        user_msg: str,
        assistant_msg: str,
        cwd: Optional[str] = None,
        *,
        revive: bool = True,
        retry_index: bool = False,
    ) -> tuple:
        row = self.db.execute(
            "SELECT id, ts, user_msg, assistant_msg, deleted_at FROM turns "
            "WHERE session_id = ? AND user_uuid = ?",
            (session_id, user_uuid),
        ).fetchone()
        ts = time.time()

        if row is None:
            turn_id = str(uuid.uuid4())
            self.db.execute(
                "INSERT INTO turns(id, session_id, ts, cwd, user_msg, assistant_msg, user_uuid) "
                "VALUES(?,?,?,?,?,?,?)",
                (turn_id, session_id, ts, cwd, user_msg, assistant_msg, user_uuid),
            )
            self.db.commit()
            action = "insert"
        else:
            turn_id = row["id"]
            if row["deleted_at"] is not None and not revive:
                return turn_id, "skip"
            # Older Codex rows included progress paragraphs before the same
            # final answer. A safety-net replay must preserve their notes.
            same_reply = row["assistant_msg"] == assistant_msg or (
                not revive and user_uuid.endswith(":user") and not user_uuid.startswith("agy-step-")
                and row["assistant_msg"].endswith("\n\n" + assistant_msg)
            )
            if row["user_msg"] == user_msg and same_reply and row["deleted_at"] is None:
                if retry_index and not self._index_turn_document(
                    turn_id, session_id=session_id, ts=row["ts"], cwd=cwd,
                    user_msg=user_msg, assistant_msg=assistant_msg,
                ):
                    return turn_id, "skip_pending"
                return turn_id, "skip"
            # Re-ingesting revives a previously soft-deleted turn (deleted_at=NULL)
            # and re-indexes it below, so it reappears in search/listings.
            self.db.execute(
                "UPDATE turns SET assistant_msg = ?, ts = ?, user_msg = ?, cwd = ?, "
                "summary = NULL, summary_model = NULL, summary_source = NULL, summary_ts = NULL, "
                "deleted_at = NULL WHERE id = ?",
                (assistant_msg, ts, user_msg, cwd, turn_id),
            )
            self.db.commit()
            action = "update"

        indexed = self._index_turn_document(
            turn_id,
            session_id=session_id,
            ts=ts,
            cwd=cwd,
            user_msg=user_msg,
            assistant_msg=assistant_msg,
            action=action,
        )
        self.refresh_auto_tags(turn_id, user_msg=user_msg, assistant_msg=assistant_msg, cwd=cwd)
        return turn_id, action if indexed else action + "_pending"

    def get_turn(self, turn_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.execute(
            "SELECT id, session_id, ts, cwd, user_msg, assistant_msg, summary, summary_source, "
            "summary_model, summary_ts FROM turns WHERE id = ? AND deleted_at IS NULL",
            (turn_id,),
        ).fetchone()
        return dict(row) if row else None

    def get_turns_by_ids(self, turn_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        if not turn_ids:
            return {}
        placeholders = ",".join("?" for _ in turn_ids)
        rows = self.db.execute(
            f"SELECT id, session_id, ts, cwd, user_msg, assistant_msg, "
            f"summary, summary_source, summary_model, summary_ts "
            f"FROM turns WHERE id IN ({placeholders}) AND deleted_at IS NULL",
            turn_ids,
        ).fetchall()
        return {r["id"]: dict(r) for r in rows}

    def list_recent(self, limit: int = 10) -> List[Dict[str, Any]]:
        rows = self.db.execute(
            "SELECT id, session_id, ts, user_msg, assistant_msg, summary, summary_source, "
            "summary_model, summary_ts "
            "FROM turns WHERE deleted_at IS NULL ORDER BY ts DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def list_turns(
        self,
        limit: int = 20,
        offset: int = 0,
        query: Optional[str] = None,
        tag: Optional[str] = None,
        since: Optional[float] = None,
        until: Optional[float] = None,
        host: Optional[str] = None,
        referenced: bool = False,
    ) -> List[Dict[str, Any]]:
        where, params = turn_filter(query, tag, since, until, host, referenced)
        order = "t.ts DESC, t.id"
        if referenced:
            order = "(SELECT COUNT(*) FROM retrieval_hits h WHERE h.turn_id=t.id) DESC, " + order
        sql = (
            "SELECT t.id, t.session_id, t.ts, t.cwd, t.user_msg, t.assistant_msg, "
            f"t.summary, t.summary_source, t.summary_model, t.summary_ts, {TURN_HOST} AS host "
            f"FROM turns t WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?"
        )
        rows = [dict(r) for r in self.db.execute(sql, [*params, limit, offset]).fetchall()]
        return self._attach_tags(rows)

    def count_turns(
        self,
        query: Optional[str] = None,
        tag: Optional[str] = None,
        since: Optional[float] = None,
        until: Optional[float] = None,
        host: Optional[str] = None,
        referenced: bool = False,
    ) -> int:
        where, params = turn_filter(query, tag, since, until, host, referenced)
        sql = f"SELECT COUNT(*) FROM turns t WHERE {where}"
        return int(self.db.execute(sql, params).fetchone()[0])

    def get_session_turns(self, session_id: str) -> List[Dict[str, Any]]:
        rows = self.db.execute(
            "SELECT id, ts, user_msg, assistant_msg FROM turns "
            "WHERE session_id = ? AND deleted_at IS NULL ORDER BY ts",
            (session_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def iter_turns_for_retag(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        sql = "SELECT id, cwd, user_msg, assistant_msg FROM turns WHERE deleted_at IS NULL ORDER BY ts DESC"
        params: list = []
        if limit is not None:
            sql += " LIMIT ?"
            params.append(max(1, int(limit)))
        rows = self.db.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def set_summary(
        self,
        turn_id: str,
        summary: str,
        *,
        source: Optional[str] = None,
        model: Optional[str] = None,
    ) -> bool:
        cur = self.db.execute(
            "UPDATE turns SET summary = ?, summary_source = ?, summary_model = ?, summary_ts = ? "
            "WHERE id = ?",
            (summary, source, model, time.time(), turn_id),
        )
        self.db.commit()
        return cur.rowcount > 0

    def forget_turn(self, turn_id: str) -> bool:
        """Soft-delete a single turn (see `forget_turns` for the set-based form)."""
        return self.forget_turns([turn_id]) > 0

    def forget_turn_if_unchanged(self, turn_id: str, ts: float) -> bool:
        """Soft-delete a turn only if it still has timestamp `ts` (i.e. nobody
        re-ingested newer content into the row since the caller read it).
        Used by the deferred goal judge so a verdict on an early, partial reply
        can't delete the final one."""
        cur = self.db.execute(
            "UPDATE turns SET deleted_at = ? WHERE id = ? AND ts = ? AND deleted_at IS NULL",
            (time.time(), turn_id, ts),
        )
        changed = cur.rowcount
        if changed is None or changed < 0:  # driver can't tell — check
            row = self.db.execute("SELECT deleted_at FROM turns WHERE id = ?", (turn_id,)).fetchone()
            changed = 1 if row is not None and row[0] is not None else 0
        if changed:
            try:
                self.turns.delete(ids=[turn_id])
            except Exception:
                pass
        self.db.commit()
        return bool(changed)

    def forget_turns(self, turn_ids: List[str]) -> int:
        """Soft-delete many turns in one set-based pass.

        Stamps `deleted_at` on every still-live id with one `UPDATE ... IN (...)`
        per chunk, drops all their vectors in one batched delete, and commits
        once — instead of an UPDATE/commit/round-trip per id. On a synced store
        every commit propagates to the remote Turso primary, and the relational
        UPDATE and the vector DELETE share the one libSQL connection, so the
        whole batch lands as a single remote write. The rows, tags and
        retrieval links are kept; reads filter `deleted_at IS NULL`. Returns how
        many turns transitioned from live to deleted.
        """
        ids = [i for i in dict.fromkeys(turn_ids) if i]
        if not ids:
            return 0
        now = time.time()
        affected = 0
        for chunk in _chunked(ids, _SQL_MAX_VARS - 1):  # -1 for the `now` bind
            placeholders = ",".join("?" for _ in chunk)
            cur = self.db.execute(
                f"UPDATE turns SET deleted_at = ? "
                f"WHERE id IN ({placeholders}) AND deleted_at IS NULL",
                [now, *chunk],
            )
            affected += max(cur.rowcount, 0)
        # Drop the vectors on the SAME connection, then commit once: when synced
        # the UPDATE + vector DELETE ride a single transaction → one remote push.
        try:
            self.turns.delete(ids=ids)
        except Exception:
            pass
        self.db.commit()
        return affected

    # ---------- summaries ----------
    def add_summary(self, session_id: str, summary: str, turn_count: int) -> str:
        sid = str(uuid.uuid4())
        ts = time.time()
        self.db.execute(
            "INSERT INTO summaries(id, session_id, ts, summary, turn_count) VALUES(?,?,?,?,?)",
            (sid, session_id, ts, summary, turn_count),
        )
        self.db.commit()
        self._index_summary_document(sid, session_id=session_id, ts=ts, summary=summary)
        return sid

    def replace_session_summary(self, session_id: str, summary: str, turn_count: int) -> str:
        """Upsert the single live summary of a session.

        Soft-deletes any earlier live summaries for the session and inserts the
        new one in ONE transaction (one commit → one remote push when synced),
        then indexes the new row. Sessions used to accumulate several
        summaries when SessionEnd fired more than once.
        """
        old_ids = [
            r["id"]
            for r in self.db.execute(
                "SELECT id FROM summaries WHERE session_id = ? AND deleted_at IS NULL",
                (session_id,),
            ).fetchall()
        ]
        sid = str(uuid.uuid4())
        ts = time.time()
        if old_ids:
            placeholders = ",".join("?" for _ in old_ids)
            self.db.execute(
                f"UPDATE summaries SET deleted_at = ? WHERE id IN ({placeholders})",
                [ts, *old_ids],
            )
            try:
                self.summaries.delete(ids=old_ids)
            except Exception:
                pass
        self.db.execute(
            "INSERT INTO summaries(id, session_id, ts, summary, turn_count) VALUES(?,?,?,?,?)",
            (sid, session_id, ts, summary, turn_count),
        )
        self.db.commit()
        self._index_summary_document(sid, session_id=session_id, ts=ts, summary=summary)
        return sid

    def find_idle_agy_session(self, cwd: str, exclude_session_id: str) -> Optional[str]:
        """A new AGY session is not evidence that a different session ended."""
        row = self.db.execute(
            """
            SELECT t.session_id
              FROM turns t
             WHERE t.deleted_at IS NULL AND t.session_id != ?
               AND NOT EXISTS (SELECT 1 FROM summaries m WHERE m.session_id=t.session_id
                               AND m.deleted_at IS NULL)
             GROUP BY t.session_id
            HAVING COUNT(*) >= 2 AND MAX(t.ts) < ?
               AND COUNT(*) = SUM(CASE WHEN t.user_uuid LIKE 'agy-step-%:user' AND t.cwd = ?
                                        THEN 1 ELSE 0 END)
             ORDER BY MAX(t.ts) DESC LIMIT 1
            """,
            (exclude_session_id, time.time() - 1800, cwd),
        ).fetchone()
        return row["session_id"] if row else None

    def forget_summary(self, summary_id: str) -> bool:
        """Soft-delete a single summary (see `forget_summaries`)."""
        return self.forget_summaries([summary_id]) > 0

    def forget_summaries(self, summary_ids: List[str]) -> int:
        """Set-based soft-delete for summaries (see `forget_turns`)."""
        ids = [i for i in dict.fromkeys(summary_ids) if i]
        if not ids:
            return 0
        now = time.time()
        affected = 0
        for chunk in _chunked(ids, _SQL_MAX_VARS - 1):
            placeholders = ",".join("?" for _ in chunk)
            cur = self.db.execute(
                f"UPDATE summaries SET deleted_at = ? "
                f"WHERE id IN ({placeholders}) AND deleted_at IS NULL",
                [now, *chunk],
            )
            affected += max(cur.rowcount, 0)
        try:
            self.summaries.delete(ids=ids)
        except Exception:
            pass
        self.db.commit()
        return affected

    def forget(self, item_id: str) -> bool:
        """Back-compat dispatcher: delete a turn or, failing that, a summary.

        Prefer `forget_turn` / `forget_summary` for new call sites.
        """
        if self.forget_turn(item_id):
            return True
        return self.forget_summary(item_id)

    def forget_many(self, item_ids: List[str]) -> int:
        """Set-based counterpart to `forget`: soft-delete a mix of turn and
        summary ids in a constant number of statements.

        Turn and summary ids occupy distinct uuid spaces, so running both batch
        deletes over the full id list is safe — each id only matches rows in its
        own table. Returns the total number of items actually deleted.
        """
        ids = [i for i in dict.fromkeys(item_ids) if i]
        if not ids:
            return 0
        return self.forget_turns(ids) + self.forget_summaries(ids)

    # ---------- goals ----------
    def get_goal(self) -> Optional[Dict[str, Any]]:
        """Return the per-store goal {text, created_at, updated_at} or None."""
        try:
            row = self.db.execute(
                "SELECT text, created_at, updated_at FROM goals WHERE id = 1"
            ).fetchone()
        except Exception:
            return None
        if not row or not (row["text"] or "").strip():
            return None
        return dict(row)

    def set_goal(self, text: str) -> bool:
        """Upsert the singleton goal for this store. Empty text is ignored."""
        text = (text or "").strip()
        if not text:
            return False
        now = time.time()
        self.db.execute(
            "INSERT INTO goals(id, text, created_at, updated_at) VALUES(1, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET text = excluded.text, updated_at = excluded.updated_at",
            (text, now, now),
        )
        self.db.commit()
        return True

    def clear_goal(self) -> bool:
        cur = self.db.execute("DELETE FROM goals WHERE id = 1")
        self.db.commit()
        return cur.rowcount > 0

    # ---------- stats (admin) ----------
    def stats(self) -> Dict[str, int]:
        n_sessions = self.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        n_turns = self.db.execute(
            "SELECT COUNT(*) FROM turns WHERE deleted_at IS NULL"
        ).fetchone()[0]
        n_sum = self.db.execute(
            "SELECT COUNT(*) FROM summaries WHERE deleted_at IS NULL"
        ).fetchone()[0]
        return {
            "sessions": n_sessions,
            "turns": n_turns,
            "summaries": n_sum,
            "chroma_turns": self.turns.count(),
            "chroma_summaries": self.summaries.count(),
        }
