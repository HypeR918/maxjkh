import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from maxapi import Bot, Dispatcher
from maxapi.types import MessageCreated
from services.broadcast import broadcast_to_chat_ids
from services.scheduler import process_due_scheduled_posts
from services.update_guard import UpdateGuardMiddleware
from services.webhook import BackgroundWebhook


def message(mid):
    return MessageCreated.model_validate({
        "timestamp": 1,
        "message": {
            "sender": {"user_id": 1, "first_name": "Test", "is_bot": False, "last_activity_time": 0},
            "recipient": {"chat_id": 2, "chat_type": "dialog"},
            "timestamp": 1,
            "body": {"mid": mid, "seq": 1, "text": "/skip"},
        },
    })


class Claims:
    def __init__(self):
        self.keys = set()

    def claim_update(self, key):
        if key in self.keys:
            return False
        self.keys.add(key)
        return True


class DuplicateUpdateTests(unittest.IsolatedAsyncioTestCase):
    async def test_duplicate_delivery_and_fsm_state(self):
        guard = UpdateGuardMiddleware(Claims(), "test")
        context = SimpleNamespace(get_state=AsyncMock(return_value="attachments"))
        calls = []

        async def handler(event, data):
            calls.append(data["raw_state"])
            await asyncio.sleep(.01)
            context.get_state.return_value = None

        def data():
            return {"context": context, "raw_state": "stale"}

        await asyncio.gather(
            guard(handler, message("one"), data()),
            guard(handler, message("one"), data()),
            guard(handler, message("two"), data()),
        )
        self.assertEqual(calls, ["attachments", None])

    async def test_real_dispatcher_handles_replayed_command_once(self):
        dp = Dispatcher()
        dp.register_outer_middleware(UpdateGuardMiddleware(Claims(), "test"))
        handled = []

        @dp.message_created()
        async def handler(event):
            handled.append(event.message.body.mid)
            await asyncio.sleep(.01)

        bot = Bot("test")
        with patch.object(dp, "check_me", new_callable=AsyncMock):
            await dp.startup(bot)
        await asyncio.gather(dp.handle(message("one")), dp.handle(message("one")))
        self.assertEqual(handled, ["one"])

    async def test_recipients_are_unique(self):
        bot = SimpleNamespace(send_message=AsyncMock())
        report = await broadcast_to_chat_ids(bot, [2, "2", 3, 3], "test", delay_seconds=0)
        self.assertEqual(report.success, [2, 3])
        self.assertEqual(bot.send_message.await_count, 2)

    async def test_unclaimed_scheduled_post_is_not_sent(self):
        db = SimpleNamespace(
            get_due_scheduled_posts=lambda limit: [{"id": 1}],
            claim_scheduled_post=lambda post_id: False,
        )
        with patch("services.scheduler.broadcast_to_chat_ids", new_callable=AsyncMock) as send:
            self.assertEqual(await process_due_scheduled_posts(None, db), 0)
            send.assert_not_awaited()

    async def test_webhook_ack_does_not_wait_for_handler(self):
        webhook = BackgroundWebhook(dp=Dispatcher(), bot=Bot("test"), secret="secret")
        entered = asyncio.Event()
        release = asyncio.Event()

        async def slow_dispatch(self, payload):
            entered.set()
            await release.wait()

        with patch("maxapi.webhook.aiohttp.AiohttpMaxWebhook._dispatch", slow_dispatch):
            await asyncio.wait_for(webhook._dispatch({}), timeout=.1)
            await entered.wait()
            self.assertEqual(len(webhook.tasks), 1)
            release.set()
            await asyncio.gather(*webhook.tasks)


if __name__ == "__main__":
    unittest.main()
