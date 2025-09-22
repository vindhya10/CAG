from __future__ import annotations
import json, datetime as dt
from typing import Any
import redis.asyncio as redis

SESSION_PREFIX = "session:"
EVENT_STREAM = "feedback_events"
TICKET_PREFIX = "ticket:"

class RedisStore:
    def __init__(self, url: str):
        self.client = redis.from_url(url, decode_responses=True)

    async def ping(self) -> bool:
        try:
            return bool(await self.client.ping())
        except Exception:
            return False

    async def get_session(self, session_id: str) -> dict[str, Any] | None:
        data = await self.client.get(SESSION_PREFIX + session_id)
        return json.loads(data) if data else None

    async def set_session(self, session_id: str, data: dict[str, Any], ttl: int = 86400):
        await self.client.set(SESSION_PREFIX + session_id, json.dumps(data), ex=ttl)

    async def append_event(self, event: dict[str, Any]) -> str:
        event["ts"] = dt.datetime.utcnow().isoformat()
        return await self.client.xadd(EVENT_STREAM, event)

    # async def create_ticket(self, session_id: str, payload: dict[str, Any]) -> str:
    #     ticket_id = await self.client.incr("ticket_seq")
    #     key = f"{TICKET_PREFIX}{ticket_id}"
    #     payload = payload.copy()
    #     payload["session_id"] = session_id
    #     payload["ticket_id"] = str(ticket_id)
    #     await self.client.hset(key, mapping=payload)
    #     await self.append_event({"type": "ticket_created", **payload})
    #     return str(ticket_id)

    async def create_ticket(self, session_id: str, payload: dict[str, Any]) -> str:
        key = f"ticket:{session_id}"
        # Filter out None values
        clean_payload = {k: v for k, v in payload.items() if v is not None}
        await self.client.hset(key, mapping=clean_payload)
        return key

    async def get_ticket(self, ticket_id: str) -> dict[str, Any] | None:
        data = await self.client.hgetall(f"{TICKET_PREFIX}{ticket_id}")
        return data or None
