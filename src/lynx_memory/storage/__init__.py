"""SQLite storage and local recall.

Public surface: `Memory` (per-store facade) and `search_scoped`
(cross-store search).
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Dict, Optional

from ._base import _MemoryBase, SCHEMA, SyncUnavailable
from ._crud import _CrudMixin
from ._retrievals import _RetrievalsMixin
from ._scoped_search import search_scoped
from ._local import search_local
from ._tags import _TagsMixin


class Memory(
    _CrudMixin,
    _TagsMixin,
    _RetrievalsMixin,
    _MemoryBase,
):
    """Per-store memory facade. Compose all mixins with the base last."""

    def search(
        self, query: str, top_k: int = 5, min_score: float = 0.3, source: str = "both"
    ) -> list[dict]:
        """Rank matching turns and notes in the current database."""
        return search_local(self.db, query, top_k, min_score, source)


# Local stores share one SQLite connection per path in long-running processes.
_shared_memory_cache: Dict[Path, Memory] = {}
_shared_memory_locks: Dict[Path, threading.RLock] = {}
_cache_guard = threading.Lock()


def get_shared_memory(data_dir: Optional[Path] = None) -> Memory:
    """Return a process-wide cached Memory for `data_dir`.

    Callers MUST NOT call `.close()` on the returned instance — it lives
    until process exit. Use `memory_lock(data_dir)` to serialize access if
    you need to do multi-statement work without other threads interleaving.
    """
    from ..config import GLOBAL_DATA_DIR
    key = Path(data_dir or GLOBAL_DATA_DIR).resolve()
    with _cache_guard:
        if key not in _shared_memory_cache:
            _shared_memory_cache[key] = Memory(data_dir=key, hold_replica_lock=False)
            _shared_memory_locks[key] = threading.RLock()
        return _shared_memory_cache[key]


def memory_lock(data_dir: Optional[Path] = None) -> threading.RLock:
    """Return the per-store lock created alongside the cached Memory."""
    from ..config import GLOBAL_DATA_DIR
    key = Path(data_dir or GLOBAL_DATA_DIR).resolve()
    # Must not call get_shared_memory while holding _cache_guard — it also takes
    # _cache_guard (non-reentrant Lock) and would deadlock the web UI on first use.
    get_shared_memory(key)
    with _cache_guard:
        return _shared_memory_locks[key]


__all__ = [
    "Memory",
    "search_scoped",
    "get_shared_memory",
    "memory_lock",
    "SCHEMA",
    "SyncUnavailable",
]
