"""Short chat memory per session, kept in process memory.

Only the last few exchanges are kept, so the prompt stays small and cheap.
For several server processes, swap this for Redis or your database: the
ChatService only needs get(), add_exchange(), clear() and allow().
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field


@dataclass
class _Session:
    turns: deque = field(default_factory=deque)  # (user_text, assistant_text)
    last_seen: float = 0.0
    sent_at: deque = field(default_factory=deque)  # message timestamps, for rate limiting


class HistoryStore:
    def __init__(
        self,
        max_turns: int,
        ttl_seconds: float,
        rate_limit_per_minute: int,
        clock=time.monotonic,
    ) -> None:
        self.max_turns = max_turns
        self.ttl = ttl_seconds
        self.rate_limit = rate_limit_per_minute
        self._clock = clock
        self._sessions: dict[str, _Session] = {}
        self._lock = threading.Lock()

    def _session(self, session_id: str) -> _Session:
        now = self._clock()
        self._expire(now)
        s = self._sessions.get(session_id)
        if s is None:
            s = self._sessions[session_id] = _Session()
        s.last_seen = now
        return s

    def _expire(self, now: float) -> None:
        stale = [k for k, s in self._sessions.items() if now - s.last_seen > self.ttl]
        for k in stale:
            del self._sessions[k]

    def get(self, session_id: str) -> list[tuple[str, str]]:
        with self._lock:
            return list(self._session(session_id).turns)

    def add_exchange(self, session_id: str, user_text: str, assistant_text: str) -> None:
        if self.max_turns == 0:
            return
        with self._lock:
            turns = self._session(session_id).turns
            turns.append((user_text, assistant_text))
            while len(turns) > self.max_turns:
                turns.popleft()

    def peek(self, session_id: str) -> list[tuple[str, str]]:
        """Saved turns for a session, without creating it or extending its life."""
        with self._lock:
            self._expire(self._clock())
            s = self._sessions.get(session_id)
            return list(s.turns) if s else []

    def clear(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)

    def allow(self, session_id: str) -> bool:
        """Count one message against the session's per-minute limit."""
        with self._lock:
            s = self._session(session_id)
            now = self._clock()
            while s.sent_at and now - s.sent_at[0] >= 60:
                s.sent_at.popleft()
            if len(s.sent_at) >= self.rate_limit:
                return False
            s.sent_at.append(now)
            return True

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)
