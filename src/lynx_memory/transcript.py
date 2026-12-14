"""Shared transcript parsing + turn persistence for Stop / UserPromptSubmit / PreInvocation hooks."""
import hashlib
import json
import tempfile
import os
import re

from .config import GLOBAL_DATA_DIR, load_env, paths_for, resolve_data_dir
from .storage import Memory

_AGY_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)
_AGY_META_RE = re.compile(
    r"<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>.*?(?:</(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>|\Z)",
    re.S,
)


def read_transcript(path: str) -> list:
    msgs = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    msgs.append(json.loads(line))
                except Exception:
                    continue
    except Exception:
        pass
    return msgs


def extract_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if not isinstance(block, dict):
                continue
            t = block.get("type")
            if t == "text":
                parts.append(block.get("text", ""))
            elif t == "tool_use":
                parts.append(f"[tool_use: {block.get('name', '')}]")
            elif t == "tool_result":
                r = block.get("content", "")
                if isinstance(r, list):
                    r = " ".join(
                        b.get("text", "") if isinstance(b, dict) else str(b)
                        for b in r
                    )
                parts.append(f"[tool_result: {str(r)[:200]}]")
        return "\n".join(p for p in parts if p)
    return str(content)


def _first_present(d: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        value = d.get(key)
        if value:
            return str(value)
    return ""


def _markdown_code_block(text: str, lang: str = "") -> str:
    fence = "```"
    while fence in text:
        fence += "`"
    suffix = lang if lang else ""
    return f"{fence}{suffix}\n{text}\n{fence}"


def _prefixed_lines(text: str, prefix: str) -> list[str]:
    lines = str(text).splitlines()
    if not lines:
        return [prefix]
    return [f"{prefix}{line}" for line in lines]


def _edit_diff(old_text: str, new_text: str) -> str:
    lines = _prefixed_lines(old_text, "-") + _prefixed_lines(new_text, "+")
    return _markdown_code_block("\n".join(lines), "diff")


def _write_diff(content: str) -> str:
    return _markdown_code_block("\n".join(_prefixed_lines(content, "+")), "diff")


def _format_claude_tool_use(block: dict) -> str:
    """Return Claude Code tool calls with code-bearing inputs preserved."""
    name = str(block.get("name") or "")
    raw_input = block.get("input")
    if not isinstance(raw_input, dict):
        return f"[tool_use: {name}]"

    title = f"**Tool: {name or 'tool_use'}**"
    file_path = _first_present(raw_input, ("file_path", "path", "notebook_path"))
    file_line = f"\nFile: `{file_path}`" if file_path else ""

    if name in ("Write", "NotebookWrite"):
        content = raw_input.get("content")
        if content is not None:
            return f"{title}{file_line}\n\n{_write_diff(str(content))}"

    if name in ("Edit", "NotebookEdit"):
        old = raw_input.get("old_string")
        new = raw_input.get("new_string")
        if old is not None or new is not None:
            old_text = str(old or "")
            new_text = str(new or "")
            return f"{title}{file_line}\n\n{_edit_diff(old_text, new_text)}"

    if name == "MultiEdit":
        edits = raw_input.get("edits")
        if isinstance(edits, list):
            parts = [f"{title}{file_line}"]
            for idx, edit in enumerate(edits, start=1):
                if not isinstance(edit, dict):
                    continue
                old_text = str(edit.get("old_string") or "")
                new_text = str(edit.get("new_string") or "")
                parts.append(f"Edit {idx}\n\n{_edit_diff(old_text, new_text)}")
            if len(parts) > 1:
                return "\n\n".join(parts)

    if name == "Bash":
        command = raw_input.get("command")
        if command:
            return f"{title}\n\n{_markdown_code_block(str(command), 'bash')}"

    return f"[tool_use: {name}]"


def _extract_assistant(content) -> tuple:
    if isinstance(content, str):
        return content, ""
    text_parts = []
    tool_parts = []
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            t = block.get("type")
            if t == "text":
                txt = block.get("text", "")
                if txt:
                    text_parts.append(txt)
            elif t == "tool_use":
                tool_parts.append(_format_claude_tool_use(block))
    return "\n".join(text_parts), "\n".join(tool_parts)


def _is_codex_transcript(path: str) -> bool:
    """Codex rollout files live under ~/.codex/sessions/.../rollout-*.jsonl."""
    return "/.codex/sessions/" in path or "/sessions/" in path and "/rollout-" in path


def _codex_text(content) -> tuple:
    """Extract (text, tool_marker) from a Codex `payload.content` list.

    Codex content blocks: {"type": "input_text"|"output_text", "text": "..."}.
    """
    if isinstance(content, str):
        return content, ""
    text_parts = []
    tool_parts = []
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            t = block.get("type")
            if t in ("input_text", "output_text"):
                txt = block.get("text", "")
                if txt:
                    text_parts.append(txt)
            elif t == "tool_use" or (isinstance(t, str) and t.startswith("tool")):
                tool_parts.append(f"[tool: {block.get('name', t)}]")
    return "\n".join(text_parts), "\n".join(tool_parts)


def _codex_apply_patch_text(payload: dict) -> str:
    """Return apply_patch tool calls as readable Markdown diff blocks."""
    if payload.get("name") != "apply_patch":
        return ""

    raw = payload.get("input")
    if raw is None:
        raw = payload.get("arguments")
    if isinstance(raw, dict):
        raw = raw.get("patch") or raw.get("input") or json.dumps(raw, ensure_ascii=False)
    text = str(raw or "").strip()
    if not text:
        return ""
    return f"**Tool: apply_patch**\n\n```diff\n{text}\n```"


def find_last_turn_codex(msgs: list, turn_id: str = "", last_assistant_message: str = "") -> tuple:
    """Read one completed Codex turn. Stop can precede the rollout's final flush."""
    empty = (None, None, None, None, False)
    current_id = ""
    user = ""
    user_idx = 0
    legacy = []
    tools = []
    final = ""
    commentary = False
    previous = empty

    def result():
        if not user or (turn_id and current_id and current_id != turn_id):
            return empty
        tid = current_id or turn_id or f"codex-idx{user_idx}"
        prose = [final] if final else legacy
        if not prose and (commentary or not tools):
            return empty
        return user, f"{tid}:user", "\n\n".join(prose + tools), f"{tid}:assistant", bool(prose)

    for i, msg in enumerate(msgs):
        payload = msg.get("payload") or {}
        kind = payload.get("type")
        tid = payload.get("turn_id") or ""
        if msg.get("type") == "event_msg" and kind == "turn_aborted":
            user = ""
            continue
        boundary = (msg.get("type") == "event_msg" and kind == "task_started") or (
            msg.get("type") == "turn_context" and tid and tid != current_id
        )
        if boundary:
            candidate = result()
            if candidate[0]:
                previous = candidate
            user, final, legacy, tools, commentary = "", "", [], [], False
            current_id = tid
            continue
        if tid and not current_id:
            current_id = tid
        if msg.get("type") == "event_msg" and kind == "task_complete":
            if not tid or tid == current_id:
                final = final or payload.get("last_agent_message") or ""
            continue
        if msg.get("type") != "response_item":
            continue
        if kind == "message":
            text, blocks = _codex_text(payload.get("content"))
            if payload.get("role") == "user":
                if not text or text.lstrip().startswith((
                    "<environment_context", "<codex_internal_context",
                    "<send_user_message_question_reply", "# AGENTS.md instructions", "<skill>",
                )):
                    continue
                if final or legacy or tools:
                    candidate = result()
                    if candidate[0]:
                        previous = candidate
                    current_id = tid
                    final, legacy, tools, commentary = "", [], [], False
                user, user_idx = text, i
            elif payload.get("role") == "assistant" and user:
                if payload.get("phase") == "commentary":
                    commentary = True
                elif payload.get("phase") == "final_answer":
                    final = text
                elif text:
                    legacy.append(text)
                if blocks:
                    tools.append(blocks)
        elif user:
            patch = _codex_apply_patch_text(payload)
            if patch:
                tools.append(patch)

    if last_assistant_message and not final and (not turn_id or turn_id == current_id):
        final = last_assistant_message
    candidate = result()
    if candidate[0] or turn_id:
        return candidate
    return previous


def _is_agy_transcript(path: str, msgs: list | None = None) -> bool:
    """Antigravity (AGY) transcripts live under ~/.gemini/antigravity*/brain/.../transcript*.jsonl."""
    norm = (path or "").replace("\\", "/")
    if "/.gemini/antigravity" in norm or "/.system_generated/logs/transcript" in norm:
        return True
    if msgs:
        for m in msgs:
            if (
                isinstance(m, dict)
                and m.get("type") in ("USER_INPUT", "PLANNER_RESPONSE")
                and "step_index" in m
            ):
                return True
    return False


def _agy_extract_user_text(raw: str) -> str:
    """Extract human text from an AGY USER_INPUT step's content."""
    if not isinstance(raw, str) or not raw.strip():
        return ""
    m = _AGY_USER_REQ_RE.search(raw)
    if m:
        return m.group(1).strip()
    return _AGY_META_RE.sub("", raw).strip()


def _agy_arg_str(args: dict, key: str, compact_encoded: bool) -> str:
    val = args.get(key)
    if val is None:
        return ""
    if compact_encoded and isinstance(val, str) and len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        try:
            decoded = json.loads(val)
            if isinstance(decoded, str):
                return decoded
        except Exception:
            pass
    return str(val)


def _agy_args_are_compact(args: dict) -> bool:
    """Compact transcript.jsonl JSON-encodes every tool arg value as a string."""
    for key in ("Path", "CommandLine"):
        v = args.get(key)
        if isinstance(v, str) and len(v) >= 2 and v[0] == '"' and v[-1] == '"':
            return True
    return False


def _format_agy_tool_call(tc: dict) -> str:
    """Return AGY tool calls with code-bearing inputs preserved."""
    name = str(tc.get("name") or "")
    raw_args = tc.get("args")
    if not isinstance(raw_args, dict):
        return f"[tool_use: {name}]"

    compact = _agy_args_are_compact(raw_args)
    title = f"**Tool: {name or 'tool_use'}**"
    file_path = _agy_arg_str(raw_args, "Path", compact)
    file_line = f"\nFile: `{file_path}`" if file_path else ""

    if name == "write_file":
        if "Content" in raw_args and raw_args.get("Content") is not None:
            content = _agy_arg_str(raw_args, "Content", compact)
            return f"{title}{file_line}\n\n{_write_diff(content)}"

    if name == "edit_file":
        raw_edits = raw_args.get("Edits")
        if isinstance(raw_edits, str) and raw_edits.lstrip().startswith("["):
            try:
                raw_edits = json.loads(raw_edits)
            except Exception:
                raw_edits = None
        if isinstance(raw_edits, list):
            parts = [f"{title}{file_line}"]
            for idx, edit in enumerate(raw_edits, start=1):
                if not isinstance(edit, dict):
                    continue
                old_text = str(edit.get("Target") or "")
                new_text = str(edit.get("Replacement") or "")
                parts.append(f"Edit {idx}\n\n{_edit_diff(old_text, new_text)}")
            if len(parts) > 1:
                return "\n\n".join(parts)

        if "Target" in raw_args or "Replacement" in raw_args:
            old_text = _agy_arg_str(raw_args, "Target", compact)
            new_text = _agy_arg_str(raw_args, "Replacement", compact)
            return f"{title}{file_line}\n\n{_edit_diff(old_text, new_text)}"

    if name == "run_command":
        cmd = _agy_arg_str(raw_args, "CommandLine", compact)
        if cmd:
            return f"{title}\n\n{_markdown_code_block(cmd, 'bash')}"

    return f"[tool_use: {name}]"


def find_last_turn_agy(msgs: list, *, allow_previous: bool = True) -> tuple:
    """Antigravity (AGY) transcript JSONL → (user_text, user_uuid, asst_text, asst_uuid, had_prose).

    AGY line shape:
      - User prompt: {"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "<USER_REQUEST>..."}
      - Model reply: {"step_index": 2, "type": "PLANNER_RESPONSE", "content": "...", "tool_calls": [...]}
      - System steps (e.g. injected <memory>): {"type": "SYSTEM_MESSAGE", ...} (ignored)

    On `PreInvocation` of turn N+1, AGY has already appended the new `USER_INPUT`
    with no `PLANNER_RESPONSE` after it yet. Skipping trailing `USER_INPUT` steps
    that have no assistant response lets `on_prompt`'s safety-net persist check
    the previous completed turn cleanly (and dedup via state_path in <1ms).
    """
    end_idx = len(msgs)
    for i in range(len(msgs) - 1, -1, -1):
        m = msgs[i]
        if m.get("type") != "USER_INPUT":
            continue
        user_text = _agy_extract_user_text(m.get("content", ""))
        if not user_text:
            continue

        text_parts: list[str] = []
        tool_parts: list[str] = []
        last_a_uuid = None
        for j in range(i + 1, end_idx):
            am = msgs[j]
            if am.get("type") != "PLANNER_RESPONSE":
                continue
            prose = (am.get("content") or "").strip()
            tcs = am.get("tool_calls") or []
            formatted_tools = [
                _format_agy_tool_call(tc)
                for tc in tcs
                if isinstance(tc, dict)
            ]
            if prose:
                text_parts.append(prose)
            if formatted_tools:
                tool_parts.extend(formatted_tools)
            if prose or formatted_tools:
                a_step = am.get("step_index")
                last_a_uuid = f"agy-step-{a_step if a_step is not None else j}:assistant"

        if last_a_uuid is None:
            if not allow_previous:
                break
            # This USER_INPUT has no assistant reply yet (e.g. PreInvocation of a
            # brand-new turn); continue walking backward for the previous turn.
            end_idx = i
            continue

        u_step = m.get("step_index")
        user_uuid = f"agy-step-{u_step if u_step is not None else i}:user"
        had_prose = bool(text_parts)
        asst_parts = text_parts + tool_parts if had_prose else tool_parts
        asst_text = "\n\n".join(asst_parts)
        return user_text, user_uuid, asst_text, last_a_uuid, had_prose

    return None, None, None, None, False


def find_last_turn(msgs: list) -> tuple:
    last_user_idx = None
    user_text = None
    user_uuid = None
    for i in range(len(msgs) - 1, -1, -1):
        m = msgs[i]
        msg = m.get("message") or {}
        if m.get("type") == "user" or msg.get("role") == "user":
            txt = extract_text(msg.get("content", ""))
            if txt and not txt.lstrip().startswith("[tool_result"):
                user_text = txt
                user_uuid = m.get("uuid") or f"idx{i}"
                last_user_idx = i
                break
    if last_user_idx is None:
        return None, None, None, None, False

    text_parts = []
    tool_parts = []
    last_a_uuid = None
    for j in range(last_user_idx + 1, len(msgs)):
        m = msgs[j]
        msg = m.get("message") or {}
        if m.get("type") == "assistant" or msg.get("role") == "assistant":
            t_only, tools = _extract_assistant(msg.get("content", ""))
            if t_only:
                text_parts.append(t_only)
            if tools:
                tool_parts.append(tools)
            last_a_uuid = m.get("uuid") or f"idx{j}"

    if last_a_uuid is None:
        return None, None, None, None, False

    had_prose = bool(text_parts)
    asst_parts = text_parts + tool_parts if had_prose else tool_parts
    asst_text = "\n\n".join(asst_parts)
    return user_text, user_uuid, asst_text, last_a_uuid, had_prose


def _load_state(state_path) -> dict:
    if not state_path.exists():
        return {}
    try:
        return json.loads(state_path.read_text())
    except Exception:
        return {}


def _save_state(state_path, session_id: str, value: str) -> None:
    """Merge under a short lock so parallel sessions cannot lose each other's state."""
    import fcntl

    state_path.parent.mkdir(parents=True, exist_ok=True)
    with state_path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = _load_state(state_path)
        state[session_id] = value
        with tempfile.NamedTemporaryFile("w", dir=state_path.parent, delete=False) as tmp:
            json.dump(state, tmp)
        os.replace(tmp.name, state_path)


def mark_agy_interrupted(session_id: str, cwd: str) -> None:
    # PreInvocation may replay the interrupted planner response, even if the
    # Stop transcript had not flushed yet. Only an idle Stop can clear this.
    _save_state(paths_for(resolve_data_dir(cwd))["state_path"], session_id, "agy:unfinished")


def persist_last_turn(
    transcript_path: str,
    session_id: str,
    cwd: str,
    require_prose: bool = False,
    *,
    target: str = "",
    turn_id: str = "",
    last_assistant_message: str = "",
) -> str:
    if not transcript_path or not os.path.exists(transcript_path):
        return ""

    msgs = read_transcript(transcript_path)
    if target == "codex" or _is_codex_transcript(transcript_path):
        user_text, user_uuid, asst_text, a_uuid, had_prose = find_last_turn_codex(msgs, turn_id, last_assistant_message)
    elif target == "agy" or _is_agy_transcript(transcript_path, msgs):
        user_text, user_uuid, asst_text, a_uuid, had_prose = find_last_turn_agy(msgs, allow_previous=not require_prose)
    else:
        user_text, user_uuid, asst_text, a_uuid, had_prose = find_last_turn(msgs)
    if not user_text or not asst_text or not user_uuid:
        return ""
    if require_prose and not had_prose:
        return ""

    data_dir = resolve_data_dir(cwd)
    load_env(data_dir)  # ensure sync config + API keys are present in this hook process
    # Register this project store so the Web UI lists it as a tab without a
    # full re-scan. Cheap (writes only when new) and never fatal to a store.
    if data_dir != GLOBAL_DATA_DIR:
        try:
            from .projects import register_project

            register_project(data_dir, source="hook")
        except Exception:
            pass
    state_path = paths_for(data_dir)["state_path"]

    # Fast path: if state file already records this assistant uuid as
    # persisted, skip opening the DB entirely. Both hooks (Stop and
    # on_prompt) end up here; the second call should be a no-op when the
    # first already wrote the turn.
    state = _load_state(state_path)
    if user_uuid.endswith(":user"):
        if not require_prose and state.get(session_id) == "agy:unfinished":
            return "skip"
        digest = hashlib.sha256((user_text + "\0" + asst_text).encode()).hexdigest()
        a_uuid = f"{a_uuid}:{digest}"
    if state.get(session_id) == a_uuid:
        return "skip"

    if len(user_text) > 8000:
        # Harness envelopes (CLAUDE.md reminders, skill bodies) can fill the
        # whole budget ahead of what the user actually typed — strip first.
        from .textclean import clean_user_text

        user_text = (clean_user_text(user_text) or user_text)[:8000]

    # Goal relevance gate: when this store has a goal, an LLM decides whether
    # the turn is worth keeping. Irrelevant turns never touch the DB. We record
    # the assistant uuid in the state file even on a drop so the sibling hook
    # (Stop vs UserPromptSubmit) doesn't re-judge the same turn. Fails open.
    from .goals import evaluate_turn_relevance

    retry_index = state.get(session_id) == "pending:" + a_uuid
    verdict = "store" if retry_index else evaluate_turn_relevance(data_dir, user_text, asst_text)
    if verdict == "drop":
        _save_state(state_path, session_id, a_uuid)
        return "gated"

    mem = Memory(data_dir=data_dir, lock_timeout=1.0)
    try:
        mem.ensure_session(session_id, cwd)
        turn_id, action = mem.upsert_turn(
            session_id, user_uuid, user_text, asst_text, cwd, revive=False, retry_index=retry_index
        )
    finally:
        mem.close()

    if action.removesuffix("_pending") in ("insert", "update"):
        try:
            from .summarizer import spawn_background

            spawn_background(str(data_dir), turn_id, judge=(verdict == "defer"))
        except Exception:
            pass
    marker = "pending:" + a_uuid if action.endswith("_pending") else a_uuid
    _save_state(state_path, session_id, marker)
    return action
