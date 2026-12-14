try:
    import _hermetic  # noqa: F401
except ModuleNotFoundError:
    from . import _hermetic  # noqa: F401

import os
import sqlite3
import unittest
from contextlib import nullcontext
from datetime import datetime
from unittest.mock import patch

from fastapi.testclient import TestClient
from lynx_memory import web
from lynx_memory.storage._crud import _CrudMixin


class GalleryStore(_CrudMixin):
    def _attach_tags(self, items):
        return items

    def hit_counts_for_turns(self, ids):
        return {}


class WebGalleryTest(unittest.TestCase):
    def setUp(self):
        store = GalleryStore()
        store.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.addCleanup(store.db.close)
        store.db.row_factory = sqlite3.Row
        store.db.executescript("""
            CREATE TABLE turns(id, session_id, ts, user_uuid, user_msg, assistant_msg,
                               deleted_at, cwd, summary, summary_ts, summary_source, summary_model);
            INSERT INTO turns(id, session_id, ts, user_uuid, user_msg, assistant_msg, deleted_at) VALUES
              ('a', 'one', 100, 'abc:user', 'hook', 'hook hook', NULL),
              ('b', 'two', 200, 'agy-step-2:user', 'setup', 'hook', NULL),
              ('c', 'two', 300, 'abc', 'hook', 'ok', NULL),
              ('d', 'three', 400, 'def:user', 'hook', 'ok', 450);
            CREATE TABLE retrieval_hits(turn_id);
            INSERT INTO retrieval_hits VALUES ('a'), ('b'), ('a'), ('d'), ('d'), ('d');
            CREATE TABLE turn_tags(turn_id, tag_name);
            INSERT INTO turn_tags VALUES ('b', 'demo');
        """)
        for patcher in (patch.object(web, "_memory_for", return_value=nullcontext(store)),
                        patch.dict(os.environ, EMBEDDING_BACKEND="local")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(web.create_app())

    def test_overview_excludes_deleted_and_groups_by_local_day(self):
        result = self.client.get("/api/overview").json()
        self.assertEqual(result["hosts"], {"Codex": 1, "Antigravity": 1, "Claude Code": 1})
        self.assertEqual(result["sessions"], 2)
        self.assertEqual(result["activity"][datetime.fromtimestamp(100).date().isoformat()], 3)

    def test_filters_apply_before_pagination_and_local_ranking(self):
        for mode in ("keyword", "semantic"):
            params = dict(host="Antigravity", mode=mode, page_size=1, q="hook", tag="demo")
            result = self.client.get("/api/turns", params=params).json()
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["items"][0]["host"], "Antigravity")
            self.assertNotIn("user_uuid", result["items"][0])
            for change in (dict(until=200), dict(since=201), dict(host="Codex")):
                self.assertEqual(self.client.get("/api/turns", params=params | change).json()["total"], 0)

    def test_most_retrieved_is_paginated_and_respects_host(self):
        params = dict(referenced=True, page_size=1)
        first = self.client.get("/api/turns", params=params).json()
        self.assertEqual(first["total"], 2)
        self.assertEqual(first["items"][0]["id"], "a")
        second = self.client.get("/api/turns", params=params | {"page": 2}).json()
        self.assertEqual(second["items"][0]["id"], "b")
        filtered = self.client.get("/api/turns", params=params | {"host": "Codex"}).json()
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(filtered["items"][0]["id"], "a")
