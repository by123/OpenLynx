try:
    import _hermetic  # noqa: F401  (must precede lynx_memory imports)
except ModuleNotFoundError:  # run as `python -m unittest tests.test_x`
    from . import _hermetic  # noqa: F401
import json
import sys
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest import mock

from lynx_memory import cli
from lynx_memory.textclean import clean_user_text
from lynx_memory.transcript import _is_agy_transcript, find_last_turn_agy

FAKE_VEC = [1.0] + [0.0] * 767


class AgyTranscriptTest(unittest.TestCase):
    def test_full_transcript_parses_user_prose_and_tools(self):
        msgs = [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "content": (
                    "<USER_REQUEST>\nFix the greeting component\n</USER_REQUEST>\n"
                    "<ADDITIONAL_METADATA>\nThe current local time is: 2026-12-10T15:00:00+08:00.\n"
                    "</ADDITIONAL_METADATA>\n"
                    "<USER_SETTINGS_CHANGE>\nModel changed\n</USER_SETTINGS_CHANGE>"
                ),
            },
            {
                "step_index": 1,
                "source": "SYSTEM",
                "type": "SYSTEM_MESSAGE",
                "content": "<memory>\nprior note\n</memory>",
            },
            {
                "step_index": 2,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "thinking": "internal thought should not leak",
                "tool_calls": [
                    {
                        "name": "edit_file",
                        "args": {
                            "Path": "/tmp/App.tsx",
                            "Target": "<h1>Hi</h1>",
                            "Replacement": "<h1>Hello</h1>",
                        },
                    },
                    {
                        "name": "run_command",
                        "args": {
                            "CommandLine": "npm test",
                            "WaitMsBeforeAsync": 5000,
                        },
                    },
                ],
            },
            {
                "step_index": 3,
                "source": "MODEL",
                "type": "GENERIC",
                "content": "Command exited with code 0.",
            },
            {
                "step_index": 4,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "content": "Updated App.tsx and tests pass.",
            },
        ]

        self.assertTrue(_is_agy_transcript("/tmp/any.jsonl", msgs))
        user_text, user_uuid, asst_text, asst_uuid, had_prose = find_last_turn_agy(msgs)

        self.assertEqual(user_text, "Fix the greeting component")
        self.assertEqual(user_uuid, "agy-step-0:user")
        self.assertEqual(asst_uuid, "agy-step-4:assistant")
        self.assertTrue(had_prose)
        self.assertIn("Updated App.tsx and tests pass.", asst_text)
        self.assertIn("**Tool: edit_file**", asst_text)
        self.assertIn("File: `/tmp/App.tsx`", asst_text)
        self.assertIn("-<h1>Hi</h1>", asst_text)
        self.assertIn("+<h1>Hello</h1>", asst_text)
        self.assertIn("**Tool: run_command**", asst_text)
        self.assertIn("npm test", asst_text)
        self.assertNotIn("internal thought", asst_text)

    def test_compact_transcript_decodes_stringified_args_and_multi_edits(self):
        msgs = [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "content": "<USER_REQUEST>\nWrite config and edit main\n</USER_REQUEST>",
            },
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {
                        "name": "write_file",
                        "args": {
                            "Path": '"/tmp/config.json"',
                            "Content": '"{\\"a\\": 1}"',
                        },
                    },
                    {
                        "name": "edit_file",
                        "args": {
                            "Path": '"/tmp/main.py"',
                            "Edits": json.dumps([
                                {"Target": "x = 1", "Replacement": "x = 2"},
                            ]),
                        },
                    },
                ],
            },
        ]

        user_text, user_uuid, asst_text, asst_uuid, had_prose = find_last_turn_agy(msgs)

        self.assertEqual(user_text, "Write config and edit main")
        self.assertEqual(user_uuid, "agy-step-0:user")
        self.assertEqual(asst_uuid, "agy-step-1:assistant")
        self.assertFalse(had_prose)
        self.assertIn("File: `/tmp/config.json`", asst_text)
        self.assertIn('+{"a": 1}', asst_text)
        self.assertIn("File: `/tmp/main.py`", asst_text)
        self.assertIn("-x = 1", asst_text)
        self.assertIn("+x = 2", asst_text)

    def test_skips_unreplied_trailing_user_input_on_pre_invocation(self):
        msgs = [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "content": "<USER_REQUEST>\nFirst question\n</USER_REQUEST>",
            },
            {
                "step_index": 2,
                "type": "PLANNER_RESPONSE",
                "content": "First answer.",
            },
            {
                "step_index": 3,
                "type": "USER_INPUT",
                "content": "<USER_REQUEST>\nSecond question in progress\n</USER_REQUEST>",
            },
        ]

        user_text, user_uuid, asst_text, asst_uuid, had_prose = find_last_turn_agy(msgs)

        self.assertEqual(user_text, "First question")
        self.assertEqual(user_uuid, "agy-step-0:user")
        self.assertEqual(asst_text, "First answer.")
        self.assertEqual(asst_uuid, "agy-step-2:assistant")
        self.assertTrue(had_prose)

    def test_first_turn_without_reply_returns_none(self):
        msgs = [
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "content": "<USER_REQUEST>\nHello\n</USER_REQUEST>",
            },
        ]
        self.assertEqual(find_last_turn_agy(msgs), (None, None, None, None, False))

    def test_textclean_strips_agy_metadata_envelopes(self):
        raw = (
            "<USER_REQUEST>\nCheck memory\n</USER_REQUEST>\n"
            "<ADDITIONAL_METADATA>\ntime=now\n</ADDITIONAL_METADATA>\n"
            "<USER_SETTINGS_CHANGE>\nmodel=high\n</USER_SETTINGS_CHANGE>"
        )
        self.assertEqual(clean_user_text(raw), "Check memory")


class AgyHooksTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _store_turn(self, user_msg: str, assistant_msg: str, session_id: str = "sess-past") -> str:
        with mock.patch("lynx_memory.storage._base.embed_one", return_value=FAKE_VEC):
            from lynx_memory.storage import Memory
            m = Memory(data_dir=self.data_dir)
            try:
                m.ensure_session(session_id, cwd="/project")
                return m.add_turn(
                    session_id=session_id,
                    user_msg=user_msg,
                    assistant_msg=assistant_msg,
                    cwd="/project",
                )
            finally:
                m.close()

    def _run_on_prompt_agy(self, payload: dict) -> tuple[int, str]:
        fake_stdout = StringIO()
        with (
            mock.patch.object(sys, "argv", ["lynx-memory-on-prompt", "--target", "agy"]),
            mock.patch("lynx_memory.storage._search.embed_one", return_value=FAKE_VEC),
            mock.patch("lynx_memory.config.GLOBAL_DATA_DIR", self.data_dir),
            mock.patch("lynx_memory.config.find_project_root", return_value=None),
            mock.patch("lynx_memory.transcript.persist_last_turn"),
            mock.patch("sys.stdin", StringIO(json.dumps(payload))),
            mock.patch("sys.stdout", fake_stdout),
        ):
            from lynx_memory.hooks.on_prompt import _main
            code = _main()
        return code, fake_stdout.getvalue()

    def test_pre_invocation_zero_injects_system_message_step(self):
        self._store_turn(
            user_msg="Where is the database URL?",
            assistant_msg="Set DATABASE_URL=postgresql://localhost/mydb",
        )
        code, out = self._run_on_prompt_agy({
            "conversationId": "conv-1",
            "rootConversationId": "conv-1",
            "cwd": "/project",
            "transcriptPath": "",
            "lastUserInput": "What is DATABASE_URL?",
            "invocationNum": 0,
            "hookEventName": "PreInvocation",
        })
        self.assertEqual(code, 0)
        parsed = json.loads(out)
        self.assertIn("injectSteps", parsed)
        self.assertEqual(len(parsed["injectSteps"]), 1)
        msg = parsed["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("<memory>", msg)
        self.assertIn("DATABASE_URL", msg)

    def test_pre_invocation_nonzero_emits_empty_json_without_search(self):
        self._store_turn(
            user_msg="Where is the database URL?",
            assistant_msg="Set DATABASE_URL=postgresql://localhost/mydb",
        )
        code, out = self._run_on_prompt_agy({
            "conversationId": "conv-1",
            "rootConversationId": "conv-1",
            "cwd": "/project",
            "transcriptPath": "",
            "lastUserInput": "What is DATABASE_URL?",
            "invocationNum": 1,
            "hookEventName": "PreInvocation",
        })
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {})

    def test_pre_invocation_subagent_emits_empty_json(self):
        self._store_turn(
            user_msg="Where is the database URL?",
            assistant_msg="Set DATABASE_URL=postgresql://localhost/mydb",
        )
        code, out = self._run_on_prompt_agy({
            "conversationId": "sub-2",
            "rootConversationId": "conv-1",
            "cwd": "/project",
            "transcriptPath": "",
            "lastUserInput": "What is DATABASE_URL?",
            "invocationNum": 0,
            "hookEventName": "PreInvocation",
        })
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {})

    def test_pre_invocation_no_hits_emits_empty_json(self):
        code, out = self._run_on_prompt_agy({
            "conversationId": "conv-1",
            "rootConversationId": "conv-1",
            "cwd": "/project",
            "transcriptPath": "",
            "lastUserInput": "Nothing in store yet",
            "invocationNum": 0,
            "hookEventName": "PreInvocation",
        })
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {})

    def test_on_stop_persists_agy_turn_and_emits_empty_json(self):
        transcript = self.data_dir / "transcript_full.jsonl"
        transcript.write_text(
            "\n".join([
                json.dumps({
                    "step_index": 0,
                    "type": "USER_INPUT",
                    "content": "<USER_REQUEST>\nRemember port 9527\n</USER_REQUEST>",
                }),
                json.dumps({
                    "step_index": 1,
                    "type": "PLANNER_RESPONSE",
                    "content": "Got it, port 9527 is saved.",
                }),
            ]) + "\n",
            encoding="utf-8",
        )

        payload = {
            "conversationId": "conv-stop-1",
            "rootConversationId": "conv-stop-1",
            "workspacePaths": ["/project"],
            "transcriptPath": str(transcript),
            "terminationReason": "NO_TOOL_CALL",
            "hookEventName": "Stop",
        }
        fake_stdout = StringIO()
        with (
            mock.patch.object(sys, "argv", ["lynx-memory-on-stop", "--target", "agy"]),
            mock.patch("lynx_memory.transcript.resolve_data_dir", return_value=self.data_dir),
            mock.patch("lynx_memory.transcript.GLOBAL_DATA_DIR", self.data_dir),
            mock.patch("lynx_memory.storage._base.embed_one", return_value=FAKE_VEC),
            mock.patch("lynx_memory.summarizer.spawn_background"),
            mock.patch("sys.stdin", StringIO(json.dumps(payload))),
            mock.patch("sys.stdout", fake_stdout),
        ):
            from lynx_memory.hooks.on_stop import _main
            code = _main()

        self.assertEqual(code, 0)
        self.assertEqual(json.loads(fake_stdout.getvalue()), {})

        from lynx_memory.storage import Memory
        with mock.patch("lynx_memory.storage._base.embed_one", return_value=FAKE_VEC):
            m = Memory(data_dir=self.data_dir)
            try:
                turns = m.get_session_turns("conv-stop-1")
            finally:
                m.close()
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["user_msg"], "Remember port 9527")
        self.assertEqual(turns[0]["assistant_msg"], "Got it, port 9527 is saved.")

    def test_on_session_start_agy_ignores_unidentified_sessions_and_emits_empty_json(self):
        self._store_turn("Turn 1 question", "Turn 1 answer", session_id="prev-agy-sess")
        self._store_turn("Turn 2 question", "Turn 2 answer", session_id="prev-agy-sess")

        payload = {
            "conversationId": "new-agy-sess",
            "rootConversationId": "new-agy-sess",
            "cwd": "/project",
            "hookEventName": "SessionStart",
        }
        fake_stdout = StringIO()
        with (
            mock.patch.object(sys, "argv", ["lynx-memory-on-session-end", "--target", "agy"]),
            mock.patch("lynx_memory.config.resolve_data_dir", return_value=self.data_dir),
            mock.patch("lynx_memory.storage._base.embed_one", return_value=FAKE_VEC),
            mock.patch("lynx_memory.summarizer.is_enabled", return_value=True),
            mock.patch("lynx_memory.hooks.on_session_end._spawn_worker") as spawn,
            mock.patch("sys.stdin", StringIO(json.dumps(payload))),
            mock.patch("sys.stdout", fake_stdout),
        ):
            from lynx_memory.hooks.on_session_end import _main
            code = _main()

        self.assertEqual(code, 0)
        self.assertEqual(json.loads(fake_stdout.getvalue()), {})
        spawn.assert_not_called()


class AgyCliConfigTest(unittest.TestCase):
    def test_install_and_uninstall_preserves_existing_hooks_and_links_skill(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            agy_dir = root / ".gemini" / "config"
            agy_dir.mkdir(parents=True)
            hooks_path = agy_dir / "hooks.json"
            skills_dir = agy_dir / "skills"
            shared_skills = root / ".openlynx" / "skills"

            existing = {
                "byline-status": {
                    "Stop": [{"type": "command", "command": "/usr/local/bin/byline agy", "timeout": 5}]
                }
            }
            hooks_path.write_text(json.dumps(existing, indent=2) + "\n")

            with (
                mock.patch.object(cli, "AGY_HOOKS_PATH", hooks_path),
                mock.patch.object(cli, "AGY_SKILLS_DIR", skills_dir),
                mock.patch.object(cli, "OPENLYNX_SKILLS_DIR", shared_skills),
                mock.patch.object(
                    cli,
                    "_read_bundled_skill_files",
                    return_value={"SKILL.md": "# OpenLynx\n"},
                ),
            ):
                cli._install_agy()
                # Re-running should be idempotent (no duplicate handlers)
                cli._install_agy()

                installed = json.loads(hooks_path.read_text())
                self.assertIn("byline-status", installed)
                self.assertIn("openlynx", installed)
                self.assertEqual(len(installed["openlynx"]["PreInvocation"]), 1)
                self.assertEqual(
                    installed["openlynx"]["PreInvocation"][0]["command"],
                    "lynx-memory-on-prompt --target agy",
                )
                self.assertEqual(
                    installed["openlynx"]["Stop"][0]["command"],
                    "lynx-memory-on-stop --target agy",
                )
                self.assertEqual(
                    installed["openlynx"]["SessionStart"][0]["command"],
                    "lynx-memory-on-session-end --target agy",
                )
                self.assertTrue((skills_dir / "openlynx").is_symlink())
                self.assertEqual(
                    (skills_dir / "openlynx").resolve(),
                    (shared_skills / "openlynx").resolve(),
                )

                cli._uninstall_agy()
                after = json.loads(hooks_path.read_text())
                self.assertIn("byline-status", after)
                self.assertNotIn("openlynx", after)
                self.assertFalse((skills_dir / "openlynx").exists())


if __name__ == "__main__":
    unittest.main()
