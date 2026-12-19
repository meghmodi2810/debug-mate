"""Distributed Redis store for job state, SSE Pub/Sub, caching, and rate limiting.

Automatically degrades to an in-process memory backend when ``REDIS_URL`` is unset
or unreachable so local dev and offline CI remain dependency-free.
"""

import asyncio
import json
import threading
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


def normalize_redis_url(raw: str) -> str:
    """Clean whitespace/quotes and normalize Upstash CLI copy-pastes into rediss:// URIs."""
    cleaned = (raw or "").strip().strip('"').strip("'")
    if not cleaned:
        return ""
    if "redis-cli" in cleaned:
        tls_flag = "--tls" in cleaned
        if "rediss://" in cleaned:
            return "rediss://" + cleaned.split("rediss://", 1)[1].strip()
        if "redis://" in cleaned:
            scheme = "rediss://" if tls_flag else "redis://"
            return scheme + cleaned.split("redis://", 1)[1].strip()
    return cleaned


class RedisStore:
    """Async Redis client with safe JSON helpers, Pub/Sub, rate limiting, and fallback."""

    def __init__(self) -> None:
        self._client: Redis | None = None
        self._loop_id: int | None = None
        self._backend_label: str = "in-memory fallback"
        self._lock = threading.Lock()
        self._mem_kv: dict[str, tuple[str, float]] = {}
        self._mem_rate: dict[str, list[float]] = {}

    @property
    def backend_label(self) -> str:
        return self._backend_label

    @property
    def is_redis_connected(self) -> bool:
        return self._client is not None

    async def init(self, settings: Settings | None = None) -> str:
        """Initialize Redis client if REDIS_URL is configured and passes PING."""
        cfg = settings or get_settings()
        url = normalize_redis_url(cfg.redis_url)
        if not url:
            await self.close()
            self._backend_label = "in-memory fallback"
            return self._backend_label

        try:
            loop = asyncio.get_running_loop()
            client = Redis.from_url(
                url,
                decode_responses=True,
                socket_connect_timeout=5,
                socket_timeout=5,
            )
            await client.ping()
            self._client = client
            self._loop_id = id(loop)
            self._backend_label = "redis (tls)" if url.startswith("rediss://") else "redis"
            logger.info("redis_initialized", backend=self._backend_label)
        except Exception as exc:
            logger.warning("redis_unavailable_using_memory_fallback", reason=str(exc))
            self._client = None
            self._loop_id = None
            self._backend_label = "in-memory fallback"

        return self._backend_label

    async def close(self) -> None:
        """Dispose active Redis connections cleanly."""
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
        self._client = None
        self._loop_id = None

    def reset_sync(self) -> None:
        """Reset state synchronously between unit tests."""
        self._client = None
        self._loop_id = None
        self._backend_label = "in-memory fallback"
        with self._lock:
            self._mem_kv.clear()
            self._mem_rate.clear()

    def _active_client(self) -> Redis | None:
        if self._client is None:
            return None
        try:
            if id(asyncio.get_running_loop()) != self._loop_id:
                return None
        except RuntimeError:
            return None
        return self._client

    async def ping(self) -> bool:
        """Check live connectivity to Redis (returns False in memory-fallback mode)."""
        client = self._active_client()
        if client is None:
            return False
        try:
            return bool(await client.ping())
        except RedisError:
            return False

    async def get_json(self, key: str) -> Any | None:
        """Fetch and decode a JSON payload by key, checking expiry."""
        client = self._active_client()
        if client is not None:
            try:
                raw = await client.get(key)
                return json.loads(raw) if raw is not None else None
            except (RedisError, json.JSONDecodeError):
                return None

        with self._lock:
            entry = self._mem_kv.get(key)
            if entry is None:
                return None
            raw, exp = entry
            if exp and time.monotonic() > exp:
                self._mem_kv.pop(key, None)
                return None
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                return None

    async def set_json(self, key: str, value: Any, *, ttl_seconds: int) -> None:
        """Serialize JSON payload with TTL into Redis or in-memory cache."""
        encoded = json.dumps(value)
        client = self._active_client()
        if client is not None:
            try:
                await client.set(key, encoded, ex=max(1, ttl_seconds))
                return
            except RedisError as exc:
                logger.warning("redis_set_failed", key=key, reason=str(exc))

        with self._lock:
            self._mem_kv[key] = (encoded, time.monotonic() + max(1, ttl_seconds))

    async def delete_keys(self, *keys: str) -> None:
        """Remove one or more exact keys cleanly."""
        clean = [k for k in keys if k]
        if not clean:
            return
        client = self._active_client()
        if client is not None:
            try:
                await client.delete(*clean)
            except RedisError:
                pass
        with self._lock:
            for k in clean:
                self._mem_kv.pop(k, None)

    async def delete_prefix(self, prefix: str) -> None:
        """Invalidate keys matching prefix via non-blocking SCAN."""
        client = self._active_client()
        if client is not None:
            try:
                cursor = 0
                while True:
                    cursor, batch = await client.scan(cursor=cursor, match=f"{prefix}*", count=100)
                    if batch:
                        await client.delete(*batch)
                    if cursor == 0:
                        break
            except RedisError:
                pass
        with self._lock:
            for k in [key for key in self._mem_kv if key.startswith(prefix)]:
                self._mem_kv.pop(k, None)

    async def publish(self, channel: str, payload: dict[str, Any]) -> None:
        """Publish JSON event onto a Redis Pub/Sub channel when Redis is connected."""
        client = self._active_client()
        if client is None:
            return
        try:
            await client.publish(channel, json.dumps(payload))
        except RedisError as exc:
            logger.warning("redis_publish_failed", channel=channel, reason=str(exc))

    async def subscribe(self, channel: str) -> AsyncIterator[dict[str, Any]]:
        """Yield decoded JSON payloads published to a Redis Pub/Sub channel."""
        client = self._active_client()
        if client is None:
            return
        pubsub = client.pubsub()
        await pubsub.subscribe(channel)
        try:
            while True:
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.5)
                if msg and msg.get("type") == "message" and msg.get("data"):
                    try:
                        yield json.loads(str(msg["data"]))
                    except json.JSONDecodeError:
                        continue
                else:
                    yield {}  # heartbeat tick so callers can detect disconnects cleanly
        finally:
            try:
                await pubsub.unsubscribe(channel)
                await pubsub.aclose()
            except Exception:
                pass

    async def check_rate_limit(
        self,
        identifier: str,
        *,
        limit: int,
        window_seconds: int = 60,
    ) -> tuple[bool, int, int]:
        """Distributed sliding-window rate limiter using Redis Sorted Sets.

        Returns ``(allowed, remaining, retry_after_seconds)``.
        """
        now = time.time()
        window_start = now - window_seconds
        key = f"dm:ratelimit:{identifier}"
        member = f"{now:.6f}:{uuid.uuid4().hex[:8]}"

        client = self._active_client()
        if client is not None:
            try:
                async with client.pipeline(transaction=True) as pipe:
                    pipe.zremrangebyscore(key, 0, window_start)
                    pipe.zadd(key, {member: now})
                    pipe.zcard(key)
                    pipe.expire(key, window_seconds + 5)
                    results = await pipe.execute()
                count = int(results[2])
                if count > limit:
                    # Remove this rejected entry so repeated bursts don't extend unfairly
                    await client.zrem(key, member)
                    oldest = await client.zrange(key, 0, 0, withscores=True)
                    retry = (
                        max(1, int(window_seconds - (now - float(oldest[0][1]))))
                        if oldest
                        else window_seconds
                    )
                    return False, 0, retry
                return True, max(0, limit - count), 0
            except RedisError as exc:
                logger.warning("redis_ratelimit_fallback", reason=str(exc))

        # Local sliding-window fallback
        with self._lock:
            hits = [ts for ts in self._mem_rate.get(key, []) if ts > window_start]
            if len(hits) >= limit:
                retry = max(1, int(window_seconds - (now - hits[0])))
                self._mem_rate[key] = hits
                return False, 0, retry
            hits.append(now)
            self._mem_rate[key] = hits
            return True, max(0, limit - len(hits)), 0


_redis_store = RedisStore()


def get_redis_store() -> RedisStore:
    """Return process-wide RedisStore singleton."""
    return _redis_store
