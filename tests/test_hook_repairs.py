try:
    import _hermetic  # noqa: F401
except ModuleNotFoundError:
    from . import _hermetic  # noqa: F401

import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from lynx_memory import cli, transcript
from lynx_memory.hooks import on_prompt, on_session_end, on_stop
from lynx_memory.storage import Memory


def message(role, content, phase=None):
    return {
        "type": "response_item",
        "payload": {"type": "message", "role": role, "content": content, "phase": phase},
    }


def event(kind, tid, **extra):
    return {"type": "event_msg", "payload": {"type": kind, "turn_id": tid, **extra}}


def hook(module, target, **payload):
    with (
        patch.object(sys, "argv", ["hook", "--target", target]),
        patch("sys.stdin", StringIO(json.dumps(payload))),
        patch("sys.stdout", StringIO()) as out,
    ):
        assert module._main() == 0
        return json.loads(out.getvalue() or "{}")


class HookRepairs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.data = self.root / ".lynx-memory"
        self.data.mkdir()
        self.path = self.root / "sessions/rollout-1.jsonl"
        self.path.parent.mkdir()
        self.cwd = str(self.root)
        for ctx in (
            patch.dict(os.environ, SUMMARY_ENABLED="0", GOAL_GATING_ENABLED="0"),
            patch("lynx_memory.projects.register_project"),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def rows(self, sql="select user_msg,assistant_msg from turns"):
        db = self.data / "db/memory.db"
        if not db.exists():
            return []
        conn = sqlite3.connect(db)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def write(self, *items):
        self.path.write_text("".join(json.dumps(m) + "\n" for m in items))

    def test_codex_stop_uses_final_when_transcript_lags(self):
        self.write(
            event("task_started", "t"),
            message("user", "question"),
            message("user", "<codex_internal_context>noise</codex_internal_context>"),
            message("assistant", "progress", "commentary"),
        )
        hook(
            on_stop,
            "codex",
            cwd=self.cwd,
            transcript_path=str(self.path),
            session_id="s",
            turn_id="t",
            last_assistant_message="final answer",
        )
        self.assertEqual(self.rows(), [("question", "final answer")])

    def test_codex_repair_same_id_and_trailing_user(self):
        first = [
            event("task_started", "t"),
            message("user", "question"),
            message("assistant", "partial", "commentary"),
        ]
        self.write(*first)
        state = self.data / "db/last_turn.json"
        state.parent.mkdir()
        state.write_text(json.dumps({"s": "t:assistant"}))
        self.write(
            *first,
            message("assistant", "final", "final_answer"),
            event("task_complete", "t"),
            event("task_started", "other"),
            message("user", "still waiting"),
        )
        transcript.persist_last_turn(str(self.path), "s", self.cwd)
        self.assertEqual(self.rows(), [("question", "final")])
        self.write(*first, event("task_complete", "t", last_agent_message="corrected"))
        transcript.persist_last_turn(str(self.path), "s", self.cwd)
        self.assertEqual(self.rows(), [("question", "corrected")])

    def test_codex_avoids_partial_and_wrong_turn(self):
        self.write(
            event("task_started", "old"),
            message("user", "question"),
            message("assistant", "partial", "commentary"),
        )
        hook(
            on_stop,
            "codex",
            cwd=self.cwd,
            transcript_path=str(self.path),
            session_id="s",
            turn_id="new",
            last_assistant_message="another",
        )
        transcript.persist_last_turn(str(self.path), "s", self.cwd)
        self.assertEqual(self.rows(), [])

    def test_agy_interrupted_or_busy_not_replayed(self):
        self.path = self.root / "transcript_full.jsonl"
        for i, reason in enumerate(["ERROR", "USER_CANCELED", "NO_TOOL_CALL", "MAX_INVOCATIONS"]):
            payload = dict(conversationId=str(i), cwd=self.cwd, transcriptPath=str(self.path))
            first = [
                {"type": "USER_INPUT", "step_index": 0, "content": "question"},
                {"type": "PLANNER_RESPONSE", "step_index": 1, "content": "started"},
            ]
            self.write(*first)
            hook(on_stop, "agy", **payload, terminationReason=reason, fullyIdle=i != 2)
            self.write(*first, {"type": "USER_INPUT", "step_index": 2, "content": "next"})
            hook(on_prompt, "agy", **payload, invocationNum=0)
            self.assertEqual(self.rows(), [])
        self.write(*first, {"type": "PLANNER_RESPONSE", "step_index": 2, "content": "done"})
        hook(on_stop, "agy", **payload, fullyIdle=True, terminationReason="NO_TOOL_CALL")
        self.assertIn("done", self.rows()[0][1])

    def seed(self):
        m = Memory(self.data)
        try:
            for sid in ("codex", "agy"):
                m.ensure_session(sid, self.cwd)
                for i in range(2):
                    uid = f"agy-step-{i}:user" if sid == "agy" else f"t{i}:user"
                    m.upsert_turn(sid, uid, "question", "answer", self.cwd)
        finally:
            m.close()

    def test_start_never_marks_unrelated_sessions_ended(self):
        self.seed()
        hook(on_session_end, "codex", session_id="new", cwd=self.cwd, hook_event_name="SessionStart")
        hook(on_session_end, "agy", conversationId="another", cwd=self.cwd)
        self.assertFalse(self.rows("select id from sessions where ended_at is not null"))

    def test_codex_native_end_only_queues_current_session(self):
        with (
            patch("lynx_memory.hooks.on_session_end._spawn_worker") as spawn,
            patch("lynx_memory.summarizer.is_enabled", return_value=True),
        ):
            hook(on_session_end, "codex", session_id="mine", cwd=self.cwd, hook_event_name="SessionEnd")
            spawn.assert_called_once_with(self.data, "mine", close_session=True)

    def test_agy_only_queues_idle_agy_in_same_cwd(self):
        self.seed()
        with (
            patch("lynx_memory.hooks.on_session_end._spawn_worker") as spawn,
            patch("lynx_memory.summarizer.is_enabled", return_value=True),
        ):
            hook(on_session_end, "agy", conversationId="other", cwd=self.cwd)
            spawn.assert_not_called()
            with patch("time.time", return_value=time.time() + 7200):
                hook(on_session_end, "agy", conversationId="other", cwd=self.cwd)
            spawn.assert_called_once_with(self.data, "agy")

    def test_short_chinese_question_and_redaction(self):
        with (
            patch("lynx_memory.storage.search_scoped", return_value=[]) as search,
            patch("lynx_memory.hooks.on_prompt.log") as log,
        ):
            hook(on_prompt, "codex", cwd=self.cwd, prompt="上次呢", session_id="s")
            search.assert_called_once()
            hook(on_prompt, "codex", cwd=self.cwd, prompt="private text 9801", session_id="s")
            self.assertNotIn("private text", str(log.call_args_list))

    def test_feature_config_edges(self):
        path = self.root / "config.toml"
        with patch.object(cli, "CODEX_CONFIG_PATH", path), patch.object(cli, "CODEX_HOME", self.root):
            for text in ["[features] # keep\nfoo = true\n", "[features]\nfoo = true"]:
                with self.subTest(text=text):
                    path.write_text(text)
                    cli._ensure_codex_feature_flag()
                    self.assertIn("foo = true\nhooks = true\n", path.read_text())
                    self.assertEqual(path.read_text().count("[features]"), 1)
            path.write_text("[features]\nhooks = false\n")
            with (
                patch.object(cli, "_read_codex_hooks", return_value={}),
                patch.object(cli, "_write_codex_hooks"),
                patch.object(cli, "_install_codex_commands"),
                patch.object(cli, "_install_openlynx_skill"),
                patch("sys.stdout", StringIO()) as out,
            ):
                cli._install_codex()
            self.assertIn("disabled", out.getvalue())
            self.assertIn("/hooks", out.getvalue())
            self.assertIn("SessionEnd", cli.CODEX_HOOK_COMMANDS)
            self.assertNotIn("SessionStart", cli.CODEX_HOOK_COMMANDS)

    def test_default_local_store_and_both_hook_outputs(self):
        with (
            patch("socket.socket.connect") as network,
            patch("lynx_memory.summarizer.subprocess.Popen") as model,
        ):
            self.write(
                event("task_started", "t"),
                message("user", "数据库端口"),
                message("assistant", "APP_PORT=9527", "final_answer"),
            )
            hook(
                on_stop,
                "codex",
                session_id="s",
                cwd=self.cwd,
                turn_id="t",
                transcript_path=str(self.path),
            )
            network.assert_not_called()
            for host in ("codex", "agy"):
                output = hook(on_prompt, host, cwd=self.cwd, session_id="new", prompt="端口")
                self.assertIn("APP_PORT=9527", json.dumps(output))
                self.assertIn("local", json.dumps(output))
            network.assert_not_called()
            model.assert_not_called()

    def test_local_search_respects_source_deletion_and_threshold(self):
        with patch("socket.socket.connect") as network:
            m = Memory(self.data)
            try:
                m.ensure_session("s", self.cwd)
                m.add_turn("s", "old", "unrelated", self.cwd)
                m.add_summary("s", "OpenLynx 设置端口", 2)
                m.add_turn("s", "OpenLynx 设置端口", "set APP_PORT=9527", self.cwd)
                tid = m.add_turn("s", "OpenLynx 设置端口", "deleted", self.cwd)
                m.forget_turn(tid)
                hits = m.search("openlynx 端口", source="turns", min_score=0.7)
                self.assertEqual(len(hits), 1)
                self.assertIn("9527", hits[0]["text"])
                self.assertEqual(len(m.search("端口", source="summaries")), 1)
                self.assertEqual(m.search("completely_unrelated_zzz", min_score=0), [])
                network.assert_not_called()
            finally:
                m.close()

    def test_cli_recall_read_only_no_model_or_network(self):
        self.seed()
        with (
            patch.object(sys, "argv", ["lynx-memory", "recall", "question", "--limit", "1"]),
            patch("os.getcwd", return_value=self.cwd),
            patch("sys.stdout", StringIO()) as out,
            patch("lynx_memory.storage.Memory", side_effect=AssertionError("opened writable store")),
            self.assertRaises(SystemExit) as rc,
        ):
            cli.main()
        self.assertEqual(rc.exception.code, 0)
        self.assertEqual(out.getvalue().count("answer"), 1)

    def test_init_needs_no_credentials_and_preserves_existing_settings(self):
        env = self.data / ".env"
        with (
            patch.object(cli, "ENV_FILE", env),
            patch("builtins.input", side_effect=AssertionError("unexpected credential prompt")),
        ):
            cli._ensure_env_file()
            self.assertIn("TOP_K=5", env.read_text())
            env.write_text("# keep\nSUMMARY_ENABLED=0\n")
            cli._ensure_env_file()
            self.assertEqual(env.read_text(), "# keep\nSUMMARY_ENABLED=0\n")

    def test_local_doctor_never_calls_remote(self):
        with (
            patch("socket.socket.connect") as api,
            patch("sys.stdout", StringIO()) as out,
        ):
            self.assertEqual(cli.cmd_doctor(None), 0)
            api.assert_not_called()
            self.assertIn("local", out.getvalue())

    def test_web_settings_preserve_summary_backend(self):
        from fastapi.testclient import TestClient
        from lynx_memory import web

        (self.data / ".env").write_text("SUMMARY_BACKEND=claude\n")
        with patch.object(web, "GLOBAL_DATA_DIR", self.data):
            response = TestClient(web.create_app()).get("/api/settings").json()
        self.assertEqual(response["summary_backend"], "claude")

    def test_cli_global_recall_reads_configured_replica_without_remote_access(self):
        from lynx_memory import config

        self.seed()
        db = self.data / "db"
        (db / "memory.db").rename(db / "sync-memory.db")
        (self.data / ".env").write_text(
            "OPENLYNX_SYNC_ENABLED=1\nOPENLYNX_SYNC_URL=libsql://example.invalid\nOPENLYNX_SYNC_TOKEN=test\n"
        )
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(config, "GLOBAL_DATA_DIR", self.data),
            patch("lynx_memory.storage._base.GLOBAL_DATA_DIR", self.data),
            patch.object(sys, "argv", ["lynx-memory", "recall", "question", "--scope", "global"]),
            patch("sys.stdout", StringIO()) as out,
            patch("socket.socket.connect") as network,
            self.assertRaises(SystemExit) as rc,
        ):
            cli.main()
        self.assertEqual(rc.exception.code, 0)
        self.assertIn("answer", out.getvalue())
        self.assertFalse((db / "memory.db").exists())
        network.assert_not_called()

    def test_local_reads_active_store_after_sync_disabled(self):
        from lynx_memory.storage import search_scoped

        self.seed()
        db = self.data / "db"
        sqlite3.connect(db / "sync-memory.db").close()
        (self.data / "sync.json").write_text('{"enabled":false}')
        hits = search_scoped("question", cwd=self.cwd)
        self.assertTrue(hits)

    def test_local_followup_scoped_to_exact_working_directory(self):
        from lynx_memory.storage import search_scoped

        self.seed()
        hits = search_scoped("继续", cwd=self.cwd)
        self.assertEqual(len(hits), 2)
        (self.root / "other").mkdir()
        self.assertFalse(search_scoped("继续", cwd=str(self.root / "other")))

    def test_codex_no_implicit_turn_id_when_next_turn_starts(self):
        self.write(
            event("task_started", "t"),
            message("user", "question"),
            message("assistant", "final", "final_answer"),
            event("task_complete", "t"),
            event("task_started", "new"),
        )
        result = transcript.find_last_turn_codex(transcript.read_transcript(str(self.path)))
        self.assertEqual(result[:3], ("question", "t:user", "final"))

    def test_codex_worker_closes_only_selected_session(self):
        self.seed()
        with patch("lynx_memory.hooks.on_session_end._summarize", return_value="summary"):
            on_session_end.summarize_session(self.data, "codex", close_session=True)
        self.assertEqual(self.rows("select id from sessions where ended_at is not null"), [("codex",)])

    def test_no_accidental_revival_on_hook_replay(self):
        self.seed()
        m = Memory(self.data)
        try:
            tid = m.db.execute(
                "select id from turns where session_id='codex' and user_uuid='t0:user'"
            ).fetchone()[0]
            m.forget_turn(tid)
        finally:
            m.close()
        self.write(
            event("task_started", "t0"),
            message("user", "question"),
            message("assistant", "revised", "final_answer"),
        )
        transcript.persist_last_turn(str(self.path), "codex", self.cwd)
        self.assertEqual(len(self.rows("select id from turns where deleted_at is not null")), 1)

    def test_local_prompt_avoids_remote_store_on_search(self):
        self.seed()
        with (
            patch("lynx_memory.storage.Memory") as client,
        ):
            out = hook(on_prompt, "codex", session_id="new", cwd=self.cwd, prompt="question")
            self.assertIn("answer", json.dumps(out))
            client.assert_not_called()

    def test_local_save_and_replay_are_idempotent_offline(self):
        self.write(
            event("task_started", "t"),
            message("user", "question"),
            message("assistant", "answer", "final_answer"),
        )
        with patch("socket.socket.connect", side_effect=AssertionError("unexpected network")) as network:
            for _ in range(3):
                transcript.persist_last_turn(str(self.path), "codex", self.cwd)
            network.assert_not_called()
        self.assertEqual(self.rows(), [("question", "answer")])

    def test_agy_incomplete_new_stop_does_not_revive_cancelled_turn(self):
        self.path = self.root / "transcript_full.jsonl"
        payload = dict(conversationId="cancel", cwd=self.cwd, transcriptPath=str(self.path))
        first = [
            {"type": "USER_INPUT", "step_index": 0, "content": "question"},
            {"type": "PLANNER_RESPONSE", "step_index": 1, "content": "partial"},
        ]
        self.write(*first)
        hook(on_stop, "agy", **payload, terminationReason="USER_CANCELED")
        self.write(*first, {"type": "USER_INPUT", "step_index": 2, "content": "next"})
        hook(on_stop, "agy", **payload, terminationReason="NO_TOOL_CALL")
        self.assertEqual(self.rows(), [])

    def test_local_mode_query_terms_dont_match_inside_other_words(self):
        self.seed()
        from lynx_memory.storage import search_scoped

        self.assertEqual(search_scoped("quest", cwd=self.cwd), [])

    def test_codex_install_keeps_other_hook_positions_and_three_second_budget(self):
        path = self.root / "config.toml"
        hooks = self.root / "hooks.json"
        original = [
            {"hooks": [{"type": "command", "command": cmd}]}
            for cmd in ["lynx-memory-on-session-end --target codex", "another-hook"]
        ]
        hooks.write_text(json.dumps({"hooks": {"SessionStart": original}}))
        with (
            patch.object(cli, "CODEX_CONFIG_PATH", path),
            patch.object(cli, "CODEX_HOME", self.root),
            patch.object(cli, "CODEX_HOOKS_PATH", hooks),
            patch.object(cli, "_install_codex_commands"),
            patch.object(cli, "_install_openlynx_skill"),
            patch("sys.stdout", StringIO()),
        ):
            cli._install_codex()
            cli._install_codex()
        events = json.loads(hooks.read_text())["hooks"]
        self.assertEqual(events["SessionStart"], original)
        self.assertEqual(len(events["SessionEnd"]), 1)
        self.assertEqual(events["SessionEnd"][0]["hooks"][0]["timeout"], 3)

    def test_doctor_shows_missing_codex_trust_and_disabled_agy(self):
        path = self.root / "config.toml"
        hooks = self.root / "hooks.json"
        agy = self.root / "agy.json"
        entries = {}
        for event_name, (cmd, timeout) in cli.CODEX_HOOK_COMMANDS.items():
            cli._ensure_codex_hook(entries, event_name, cmd, timeout)
        hooks.write_text(json.dumps(entries))
        path.write_text(f'[hooks.state."{hooks}:stop:0:0"]\nenabled = false\n')
        agy.write_text('{"openlynx":{"enabled":false}}')
        with (
            patch.object(cli, "CODEX_CONFIG_PATH", path),
            patch.object(cli, "CODEX_HOOKS_PATH", hooks),
            patch.object(cli, "AGY_HOOKS_PATH", agy),
            patch("sys.stdout", StringIO()) as out,
        ):
            cli.cmd_doctor(None)
        self.assertIn("SessionEnd: review", out.getvalue())
        self.assertIn("Stop: disabled", out.getvalue())
        self.assertIn("AGY hooks disabled", out.getvalue())

    def test_codex_existing_final_keeps_legacy_summary(self):
        self.seed()
        db = sqlite3.connect(self.data / "db/memory.db")
        try:
            db.execute(
                "UPDATE turns SET assistant_msg=?, summary='saved note' WHERE user_uuid='t1:user'",
                ("progress\n\nanswer",),
            )
            db.commit()
        finally:
            db.close()
        self.write(
            event("task_started", "t1"),
            message("user", "question"),
            message("assistant", "progress", "commentary"),
            message("assistant", "answer", "final_answer"),
        )
        transcript.persist_last_turn(str(self.path), "codex", self.cwd)
        self.assertEqual(self.rows("select summary from turns where user_uuid='t1:user'"), [("saved note",)])
