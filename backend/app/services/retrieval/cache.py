"""Reuses an answer to the same question while nothing in the workspace changed.

Asking costs an LLM call or two, the slowest and most expensive part. But a cached answer must
never be outdated: this is a memory system whose whole point is knowing what changed. So the key
holds a fingerprint of the workspace:
- the newest row of memory_versions, which a database trigger writes on every change to a fact,
- the newest decision, and
- the sources' trust scores, which change how facts are ranked.
Any new fact, resolved conflict or trust change gives a new fingerprint, so older answers are
simply never looked up again and age out.

A question without its own timestamp means "now". It is keyed to the current 10-minute slot, so
"now" moves on even if nothing in the workspace changes.

The cache lives in each API process. That is enough: the same question soon after usually reaches
the same process, and a miss only costs what not having a cache costs.
"""

import hashlib
import json
import time
from collections import OrderedDict
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.retrieval import QueryAnswer, QueryRequest

MAX_ENTRIES = 2_000
NOW_SLOT_SECONDS = 600

FINGERPRINT = text(
    """
    SELECT
      (SELECT max(id) FROM memory_versions WHERE workspace_id = :w),
      (SELECT max(created_at) FROM decisions WHERE workspace_id = :w),
      (SELECT string_agg(id::text || '=' || trust_score::text, ',' ORDER BY id)
         FROM sources WHERE workspace_id = :w)
    """
)


async def fingerprint(session: AsyncSession, workspace_id: UUID) -> str:
    row = (await session.execute(FINGERPRINT, {"w": workspace_id})).one()
    return hashlib.sha256(repr(tuple(row)).encode()).hexdigest()


def key(workspace_id: UUID, state: str, request: QueryRequest, now: float) -> str:
    asked = request.model_dump(mode="json", exclude={"source"})
    if "timestamp" not in request.model_fields_set:
        asked["timestamp"] = int(now // NOW_SLOT_SECONDS)  # "now", to the 10-minute slot
    body = json.dumps(asked, sort_keys=True)
    return hashlib.sha256(f"{workspace_id}|{state}|{body}".encode()).hexdigest()


class AnswerCache:
    def __init__(self, seconds: int, max_entries: int = MAX_ENTRIES) -> None:
        self._seconds = seconds
        self._max = max_entries
        self._items: OrderedDict[str, tuple[float, QueryAnswer]] = OrderedDict()

    @property
    def enabled(self) -> bool:
        return self._seconds > 0

    def get(self, cache_key: str, now: float | None = None) -> QueryAnswer | None:
        found = self._items.get(cache_key)
        if found is None:
            return None
        expires, answer = found
        if expires < (now if now is not None else time.time()):
            del self._items[cache_key]
            return None
        self._items.move_to_end(cache_key)
        return answer.model_copy(deep=True)  # callers may change what they get

    def put(self, cache_key: str, answer: QueryAnswer, now: float | None = None) -> None:
        if not self.enabled:
            return
        moment = now if now is not None else time.time()
        self._items[cache_key] = (moment + self._seconds, answer.model_copy(deep=True))
        self._items.move_to_end(cache_key)
        while len(self._items) > self._max:
            self._items.popitem(last=False)  # the least recently used
