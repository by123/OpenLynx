"""Local keyword recall over live rows, including turns with no vector."""

from __future__ import annotations

import math
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from ..textclean import clean_user_text

_WORD = re.compile(r"[a-z0-9_]+|[\u3400-\u9fff]+")
_STOP = set(
    "the an is this what how and for with from to of in on are please "
    "怎么 如何 哪些 什么 一下 这个 那个 可以 帮我 我们 是否 的是 问题 之前 现在".split()
)


def _terms(query: str) -> list[str]:
    terms = {}
    for word in _WORD.findall(clean_user_text(query).lower()[:1000]):
        if word.isascii():
            pieces = [word]
        else:
            pieces = [word[i : i + 2] for i in range(len(word) - 1)]
        for term in pieces:
            if term not in _STOP and len(term) >= 2:
                terms[term] = None
    return list(terms)[:32]


def _excerpt(text: str, terms: set[str], size: int) -> str:
    if len(text) <= size:
        return text
    lower = text.lower()
    first = min((lower.index(t) for t in terms if t in lower), default=0)
    start = max(0, min(first - size // 4, len(text) - size))
    return (
        ("…" if start else "") + text[start : start + size] + ("…" if start + size < len(text) else "")
    )


def search_local(
    db, query: str, top_k: int, min_score: float, source: str = "both", cwd: str | None = None,
    *, filters: dict | None = None,
) -> list[dict]:
    """Reward rare terms and matches in the question. No schema or index changes."""
    terms = _terms(query)
    resume = cwd and query.strip().rstrip("。？?") in ("继续", "上次呢", "接着", "continue")
    if (not terms and not resume) or top_k <= 0:
        return []
    # Match ASCII words at identifier boundaries (e.g. "port" should not
    # match "import"). Check substrings first to avoid regex scans on misses.
    patterns = {
        t: re.compile(r"(?<![a-z0-9])" + re.escape(t) + r"s?(?![a-z0-9])") for t in terms if t.isascii()
    }

    def matching(text):
        return {t for t in terms if t in text and (t not in patterns or patterns[t].search(text))}

    matches = []
    freq = Counter()
    total = 0
    for kind, table, fields in (
        ("turn", "turns", "cwd, user_msg, assistant_msg"),
        ("summary", "summaries", "NULL AS cwd, '' AS user_msg, '' AS assistant_msg"),
    ):
        if source not in ("both", table) or (resume and kind != "turn"):
            continue
        sql = f"SELECT id, ts, session_id, summary, {fields} FROM {table} WHERE deleted_at IS NULL"
        params = ()
        if filters and kind == "turn":
            from ._crud import turn_filter

            where, params = turn_filter(**filters)
            sql = f"SELECT id, ts, session_id, summary, {fields} FROM turns t WHERE {where}"
        if resume:
            sql += " AND cwd=? ORDER BY ts DESC LIMIT 2"
            params = (*params, cwd)
        for row in db.execute(sql, params):
            total += 1
            question = row["user_msg"]
            if question.lstrip().startswith(
                ("<codex_internal_context", "<send_user_message_question_reply")
            ):
                continue
            note = row["summary"] or ""
            head = (question + "\n" + note).lower()
            answer = row["assistant_msg"]
            body = answer.lower()
            primary = matching(head)
            found = primary | matching(body)
            if not found and not resume:
                continue
            freq.update(found)
            text = (
                note
                if kind == "summary"
                else (
                    f"User: {_excerpt(question, found, 320)}\n\nAssistant: {_excerpt(answer, found, 800)}"
                )
            )
            hit = dict(
                id=row["id"],
                kind=kind,
                ts=row["ts"],
                cwd=row["cwd"],
                session_id=row["session_id"],
                text=text,
                summary=note or None,
            )
            matches.append((hit, found, primary))

    # Normalize to [0, 1] for MIN_SCORE. A match on every word scores at least
    # 0.85. Unseen words do not drown out the terms that exist in the store.
    weights = {t: 1 + math.log((total + 1) / (df + 1)) for t, df in freq.items()}
    denom = sum(weights.values()) or 1
    results = []
    for hit, found, primary in matches:
        coverage = sum(weights[t] for t in found) / denom
        score = 0.85 * math.sqrt(coverage) + 0.15 * sum(weights[t] for t in primary) / denom
        hit["score"] = 1.0 if resume else min(score, 1.0)
        if hit["score"] >= min_score:
            results.append(hit)
    results.sort(key=lambda r: (r["score"], r["cwd"] == cwd, r["ts"]), reverse=True)
    return results[:top_k]


def search_snapshot(data_dir: Path, query: str, top_k: int, min_score: float, cwd: str) -> list[dict]:
    """Read a local snapshot without opening a Turso client or a Chroma collection."""
    from ._base import resolve_sync

    url, token, enabled = resolve_sync(data_dir)
    db = data_dir / "db" / "memory.db"
    replica = db.with_name("sync-memory.db")
    if enabled and url and token and replica.exists():
        db = replica
    if not db.exists():
        return []
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)) as conn:
        conn.row_factory = sqlite3.Row
        return search_local(conn, query, top_k, min_score, cwd=cwd)
