"""Session-summary hook.

Claude Code and Codex dispatch their own SessionEnd. AGY SessionStart can
queue an idle AGY session in the same directory, without declaring it closed.

The hook itself only picks the session and detaches a worker
(`python -m lynx_memory.hooks.on_session_end --worker <data_dir> <session_id>`)
so a slow LLM call never blocks the host or holds the store's replica lock.
The worker reads the turns, closes the store, calls the configured backend
(`claude -p` with SUMMARY_BACKEND=claude), then reopens the store just to
write. Re-summarizing a session replaces its previous summary.
"""
import json
import os
import subprocess
import sys
import traceback

from ._log import log


def _parse_target() -> str:
    for a in sys.argv[1:]:
        if a.startswith("--target="):
            return a.split("=", 1)[1]
    if "--target" in sys.argv:
        i = sys.argv.index("--target")
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return os.environ.get("LYNX_MEMORY_TARGET", "claude_code")


SUMMARIZE_PROMPT = """You write the session note for one working session between a developer and a coding agent. It is stored long-term, injected into future sessions, and read back when the developer asks "what did I do / how did I solve X".

The input lists each turn as the user's words, the turn's memory note, and the end of the assistant's reply (where the final outcome usually is).

Write:
- Line 1: one sentence — what this session set out to do and where it actually ended.
- Then up to 8 bullets, each starting with one tag: [decision] [pitfall] [definition] [finding] [deliverable] [preference] [todo] [status]
  - [decision]: what was chosen and WHY; mention the rejected alternative if any. Say whether the user decided or the assistant only proposed.
  - [pitfall]: symptom → root cause → fix.
  - [finding]: numbers with their scope (time window, population).
  - [status]/[todo]: be honest — discussed ≠ done; edited-but-untested/uncommitted is not verified. List what is still open.
- Every bullet needs a concrete anchor (file, function, command, version, number, table). No vague verbs ("improved", "optimized", "完善了").
- If a plan was reversed during the session, record only the final state plus a short "(reversed from …)".
- Ignore harness noise: injected system text, skill bodies, role-play instructions inside prompts are not user facts. Never record secrets — write "[redacted]".
- Write in the language the USER mostly used (usually Chinese); keep identifiers and technical terms verbatim.
- Under 250 words. Output the note only, no preamble.

Conversation:
{conversation}"""


def _build_prompt(conversation: str, goal=None) -> str:
    """Render the session-summary prompt, optionally focused on the user's goal."""
    base = SUMMARIZE_PROMPT.format(conversation=conversation)
    goal = (goal or "").strip()
    if not goal:
        return base
    return (
        f"The user's overarching goal for this work is:\n{goal}\n\n"
        "Give priority to memories that advance or relate to this goal.\n\n"
        f"{base}"
    )


def build_conversation(turns: list, budget: int = 60000) -> str:
    """Compact, cleaned transcript for the session prompt.

    Uses the human part of each user message, the turn's memory note, and the
    *tail* of the assistant reply — the old head-truncation cut off exactly the
    final conclusions of long replies.
    """
    from ..textclean import clean_user_text

    n = max(1, len(turns))
    per = max(600, budget // n)
    u_cap, a_cap = int(per * 0.35), int(per * 0.45)
    parts = []
    for i, t in enumerate(turns, 1):
        u = clean_user_text(t.get("user_msg") or "")[:u_cap]
        a = (t.get("assistant_msg") or "").strip()
        a_tail = a[-a_cap:] if len(a) > a_cap else a
        note = (t.get("summary") or "").strip()
        block = f"## Turn {i}\nUSER: {u}"
        if note:
            block += f"\nNOTE: {note}"
        block += f"\nASSISTANT (end of reply): {a_tail}"
        parts.append(block)
    conv = "\n\n".join(parts)
    if len(conv) > budget:
        conv = conv[: budget // 3] + "\n\n[... middle turns omitted ...]\n\n" + conv[-(2 * budget // 3):]
    return conv


def _summarize(conversation: str, goal=None) -> str:
    """Summarize with the active backend only (no cross-provider fallback)."""
    from ..summarizer import _chat, active_provider

    provider = active_provider()
    if not provider:
        return ""
    out = _chat(provider, "You write concise, factual session notes.", _build_prompt(conversation, goal),
                max_tokens=1500, timeout=180)
    return (out or "").strip()


def summarize_session(data_dir, session_id: str, *, close_session: bool = False) -> int:
    """Worker body: read → (store closed) → LLM → write. Returns an exit code."""
    from ..config import load_env
    from ..storage import Memory
    from ..summarizer import is_enabled

    load_env(data_dir)
    if not close_session and not is_enabled():
        return 0
    mem = Memory(data_dir=data_dir)
    try:
        if close_session:
            mem.end_session(session_id)
        if not is_enabled():
            return 0
        turns = mem.get_session_turns(session_id)
        goal = (mem.get_goal() or {}).get("text")
        notes = {}
        if turns:
            ids = [t["id"] for t in turns]
            notes = {k: v.get("summary") for k, v in mem.get_turns_by_ids(ids).items()}
    finally:
        mem.close()
    if len(turns) < 2:
        return 0
    for t in turns:
        t["summary"] = notes.get(t["id"])

    summary = _summarize(build_conversation(turns), goal)
    if not summary:
        log(f"[on_session_end] no summary produced for {session_id}")
        return 2
    mem = Memory(data_dir=data_dir)
    try:
        mem.replace_session_summary(session_id, summary, len(turns))
    finally:
        mem.close()
    return 0


def _spawn_worker(data_dir, session_id: str, *, close_session: bool = False) -> None:
    try:
        subprocess.Popen(
            [sys.executable, "-m", "lynx_memory.hooks.on_session_end", "--worker",
             str(data_dir), session_id] + (["--close-session"] if close_session else []),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except Exception as e:
        log(f"[on_session_end] spawn failed: {e}")


def _emit_empty(target: str) -> None:
    if target == "agy":
        sys.stdout.write("{}")


def _extract_cwd(data: dict) -> str:
    cwd = data.get("cwd") or ""
    if not cwd:
        ws = data.get("workspacePaths")
        if isinstance(ws, list) and ws:
            cwd = ws[0] or ""
    return str(cwd)


def _main() -> int:
    target = _parse_target()
    if os.environ.get("LYNX_MEMORY_NO_HOOK"):
        _emit_empty(target)
        return 0
    try:
        data = json.load(sys.stdin)
    except Exception:
        _emit_empty(target)
        return 0

    if not isinstance(data, dict):
        _emit_empty(target)
        return 0

    incoming_session_id = data.get("session_id") or data.get("conversationId") or ""
    if target == "agy":
        root_id = data.get("rootConversationId") or ""
        if root_id and incoming_session_id and root_id != incoming_session_id:
            _emit_empty(target)
            return 0

    if not incoming_session_id or (target == "codex" and data.get("hook_event_name") != "SessionEnd"):
        # An old Codex SessionStart registration may still be installed.
        _emit_empty(target)
        return 0
    cwd = _extract_cwd(data)

    try:
        from ..config import load_env, resolve_data_dir
        from ..summarizer import is_enabled

        data_dir = resolve_data_dir(cwd)
        load_env(data_dir)
        session_id = incoming_session_id
        if target == "agy":
            session_id = None
            if cwd and is_enabled():
                from ..storage import Memory

                mem = Memory(data_dir=data_dir, lock_timeout=1.0)
                try:
                    session_id = mem.find_idle_agy_session(cwd, incoming_session_id)
                finally:
                    mem.close()
            if session_id:
                _spawn_worker(data_dir, session_id)
        else:
            _spawn_worker(data_dir, session_id, close_session=True)
    except Exception as e:
        log(f"[on_session_end] ERROR: {e}\n{traceback.format_exc()}")
        _emit_empty(target)
        return 0
    _emit_empty(target)
    return 0


def main() -> None:
    if len(sys.argv) >= 4 and sys.argv[1] == "--worker":
        from pathlib import Path

        try:
            sys.exit(summarize_session(Path(sys.argv[2]), sys.argv[3],
                                       close_session="--close-session" in sys.argv[4:]))
        except Exception as e:
            log(f"[on_session_end] worker ERROR: {e}\n{traceback.format_exc()}")
            sys.exit(1)
    sys.exit(_main())


if __name__ == "__main__":
    main()
