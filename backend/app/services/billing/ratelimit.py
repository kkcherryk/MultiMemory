"""How many requests a key or person may send per minute, and logins per email.

A fixed window: the count for "this key, this minute" goes up by one per request and is thrown away
when the minute is over. Simple and cheap, one Redis command. Its weakness: someone can send a full
minute's worth at 10:00:59 and again at 10:01:00. For protecting a server that is fine.

Redis, because several copies of the API must share the counts; one copy's memory would let each
copy allow the full limit. Without REDIS_URL (one copy, tests) the counts stay in memory.
"""

import logging
import time
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int  # seconds until the window resets


class RateLimitedError(Exception):
    """429. The message is safe to show."""

    def __init__(self, message: str, retry_after: int) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class RateLimiter(Protocol):
    async def hit(self, key: str, limit: int, window: int) -> Verdict: ...


def _verdict(count: int, limit: int, window: int, now: float) -> Verdict:
    retry = int(window - now % window) or window
    return Verdict(count <= limit, limit, max(limit - count, 0), retry)


class MemoryLimiter:
    """For one process: tests and a single local server."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    async def hit(self, key: str, limit: int, window: int) -> Verdict:
        now = time.time()
        bucket = f"{key}:{int(now // window)}"
        if len(self._counts) > 100_000:  # old windows are never needed again
            self._counts.clear()
        self._counts[bucket] = self._counts.get(bucket, 0) + 1
        return _verdict(self._counts[bucket], limit, window, now)


class RedisLimiter:
    def __init__(self, url: str) -> None:
        from redis.asyncio import Redis  # only needed when REDIS_URL is set

        self._redis = Redis.from_url(url, socket_timeout=1, socket_connect_timeout=1)

    async def hit(self, key: str, limit: int, window: int) -> Verdict:
        now = time.time()
        bucket = f"mm:rl:{key}:{int(now // window)}"
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incr(bucket)
                pipe.expire(bucket, window + 5)
                count, _ = await pipe.execute()
        except Exception as error:  # Redis is down
            # Open, not closed: a broken limiter should not take the whole API down with it.
            logger.warning("Rate limiter unavailable: %s", type(error).__name__)
            return Verdict(True, limit, limit, window)
        return _verdict(int(count), limit, window, now)

    async def close(self) -> None:
        await self._redis.aclose()


def make_limiter(redis_url: str | None) -> RateLimiter:
    return RedisLimiter(redis_url) if redis_url else MemoryLimiter()
