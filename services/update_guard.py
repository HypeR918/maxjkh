import asyncio
import hashlib
import logging

from maxapi.filters.middleware import BaseMiddleware
from maxapi.types import MessageCallback, MessageCreated

logger = logging.getLogger(__name__)


class UpdateGuardMiddleware(BaseMiddleware):
    """Claim each incoming action once and serialize each user's FSM updates."""

    def __init__(self, db, token: str):
        self.db = db
        self.bot_scope = hashlib.sha256(token.encode()).hexdigest()
        self.locks = [asyncio.Lock() for _ in range(256)]

    async def __call__(self, handler, event_object, data):
        if isinstance(event_object, MessageCallback):
            identity = ("callback", event_object.callback.callback_id)
        elif isinstance(event_object, MessageCreated):
            identity = ("message", event_object.message.body.mid)
        else:
            return await handler(event_object, data)

        chat_id, user_id = event_object.get_ids()
        event_key = hashlib.sha256(
            repr((self.bot_scope, chat_id, *identity)).encode()
        ).hexdigest()
        if not self.db.claim_update(event_key):
            logger.info("Ignored duplicate update key=%s", event_key)
            return None

        # SDK processes webhook requests concurrently. Read FSM state only after
        # the previous action for this user has finished.
        async with self.locks[hash((chat_id, user_id)) % len(self.locks)]:
            state = await data["context"].get_state()
            data["raw_state"] = state
            data["_current_state"] = state
            return await handler(event_object, data)
