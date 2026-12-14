"""Stop hook — persist the last user/assistant turn from the transcript."""
import json
import os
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

    session_id = data.get("session_id") or data.get("conversationId") or ""
    if not session_id:
        _emit_empty(target)
        return 0
    if target == "agy":
        root_id = data.get("rootConversationId") or ""
        if root_id and session_id != "unknown" and root_id != session_id:
            _emit_empty(target)
            return 0

    cwd = _extract_cwd(data)
    transcript_path = data.get("transcript_path") or data.get("transcriptPath") or ""

    try:
        from ..transcript import mark_agy_interrupted, persist_last_turn
        if target == "agy" and (
            data.get("fullyIdle") is False
            or data.get("terminationReason") not in (None, "", "NO_TOOL_CALL", "TERMINAL_STEP_TYPE", "INJECTED_RESPONSE")
        ):
            mark_agy_interrupted(session_id, cwd)
            log("[on_stop] target=agy result=unfinished")
        else:
            action = persist_last_turn(
                transcript_path, session_id, cwd, require_prose=True, target=target,
                turn_id=data.get("turn_id") or "",
                last_assistant_message=data.get("last_assistant_message") or "",
            )
            log(f"[on_stop] target={target} result={action or 'no_turn'}")
    except Exception as e:
        log(f"[on_stop] ERROR: {e}\n{traceback.format_exc()}")
    _emit_empty(target)
    return 0


def main() -> None:
    sys.exit(_main())


if __name__ == "__main__":
    main()
