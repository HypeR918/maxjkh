import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from services.broadcast import (
    BroadcastError,
    BroadcastReport,
    BroadcastSkip,
    broadcast_to_chat_ids,
    check_broadcast_rights,
)
from services.scheduler import process_due_scheduled_posts


class BroadcastResultTests(unittest.IsolatedAsyncioTestCase):
    async def test_check_errors_are_errors_and_other_recipients_continue(self):
        checker = AsyncMock(side_effect=[OSError("DNS failed"), False, True])
        bot = SimpleNamespace(send_message=AsyncMock())
        report = await broadcast_to_chat_ids(
            bot, [1, 2, 3], "test", rights_checker=checker, delay_seconds=0,
        )
        self.assertEqual(report.success, [3])
        self.assertEqual([item.chat_id for item in report.errors], [1])
        self.assertEqual([item.chat_id for item in report.skipped], [2])
        self.assertEqual(report.status, "partial")
        bot.send_message.assert_awaited_once_with(chat_id=3, text="test", attachments=[])

    async def test_rights_check_recovers_from_transient_error(self):
        fetch = AsyncMock(side_effect=[asyncio.TimeoutError(), SimpleNamespace(is_admin=True)])
        with patch("services.broadcast.GetMeFromChat", return_value=SimpleNamespace(fetch=fetch)):
            with patch("services.broadcast.asyncio.sleep", new_callable=AsyncMock):
                self.assertTrue(await check_broadcast_rights(None, 1))
        self.assertEqual(fetch.await_count, 2)

    async def test_exhausted_check_does_not_become_missing_rights(self):
        fetch = AsyncMock(side_effect=asyncio.TimeoutError())
        with patch("services.broadcast.GetMeFromChat", return_value=SimpleNamespace(fetch=fetch)):
            with patch("services.broadcast.asyncio.sleep", new_callable=AsyncMock):
                with self.assertRaises(asyncio.TimeoutError):
                    await check_broadcast_rights(None, 1)
        self.assertEqual(fetch.await_count, 3)

    async def test_uncertain_send_is_not_repeated_by_broadcast(self):
        bot = SimpleNamespace(send_message=AsyncMock(side_effect=asyncio.TimeoutError()))
        report = await broadcast_to_chat_ids(bot, [1], "test", delay_seconds=0)
        self.assertEqual(report.status, "failed")
        self.assertEqual(report.error_count, 1)
        self.assertEqual(bot.send_message.await_count, 1)

    async def test_scheduler_does_not_mark_skips_as_sent(self):
        db = SimpleNamespace(
            get_due_scheduled_posts=lambda limit: [
                {"id": 1, "target_type": "chats", "target_filter": None, "text": "test", "attachments": []}
            ],
            claim_scheduled_post=lambda post_id: True,
            get_chat_ids=lambda: [1],
            update_scheduled_post_status=lambda *args, **kwargs: updates.append((args, kwargs)),
        )
        updates = []
        report = BroadcastReport(skipped=[BroadcastSkip(1, "missing_admin_rights")])
        with patch("services.scheduler.broadcast_to_chat_ids", new_callable=AsyncMock, return_value=report):
            await process_due_scheduled_posts(None, db)
        self.assertEqual(updates[0][0], (1, "failed"))
        self.assertIn("успешных отправок нет", updates[0][1]["error"])

    def test_summary_statuses(self):
        cases = [
            (BroadcastReport(), "empty"),
            (BroadcastReport(success=[1]), "sent"),
            (BroadcastReport(skipped=[BroadcastSkip(1, "missing_admin_rights")]), "failed"),
            (BroadcastReport(errors=[BroadcastError(1, "error")]), "failed"),
            (BroadcastReport(success=[1], skipped=[BroadcastSkip(2, "missing_admin_rights")]), "partial"),
        ]
        for report, status in cases:
            with self.subTest(status=status):
                self.assertEqual(report.status, status)
                self.assertIn(str(report.success_count), report.summary)
