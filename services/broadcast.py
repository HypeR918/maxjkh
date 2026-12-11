import asyncio
import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Iterable

from maxapi import Bot


logger = logging.getLogger(__name__)

RightsChecker = Callable[[Bot, int], Awaitable[bool]]


@dataclass
class BroadcastError:
    chat_id: int
    error: str


@dataclass
class BroadcastSkip:
    chat_id: int
    reason: str


@dataclass
class BroadcastReport:
    success: list[int] = field(default_factory=list)
    skipped: list[BroadcastSkip] = field(default_factory=list)
    errors: list[BroadcastError] = field(default_factory=list)

    @property
    def success_count(self) -> int:
        return len(self.success)

    @property
    def skipped_count(self) -> int:
        return len(self.skipped)

    @property
    def error_count(self) -> int:
        return len(self.errors)

    @property
    def total_count(self) -> int:
        return self.success_count + self.skipped_count + self.error_count


async def broadcast_to_chat_ids(
    bot: Bot,
    chat_ids: Iterable[int],
    text: str,
    attachments=None,
    rights_checker: RightsChecker | None = None,
    delay_seconds: float = 0.2,
) -> BroadcastReport:
    report = BroadcastReport()
    attachments = attachments or []

    for chat_id in dict.fromkeys(int(value) for value in chat_ids):
        if rights_checker is not None:
            try:
                has_rights = await rights_checker(bot, chat_id)
            except Exception as exc:
                logger.exception("Failed to check rights for chat_id=%s", chat_id)
                report.errors.append(BroadcastError(chat_id=chat_id, error=str(exc)))
                continue

            if not has_rights:
                report.skipped.append(
                    BroadcastSkip(chat_id=chat_id, reason="missing_admin_rights")
                )
                continue

        try:
            await bot.send_message(
                chat_id=chat_id,
                text=text,
                attachments=attachments,
            )
            report.success.append(chat_id)
        except Exception as exc:
            logger.exception("Failed to send broadcast to chat_id=%s", chat_id)
            report.errors.append(BroadcastError(chat_id=chat_id, error=str(exc)))

        await asyncio.sleep(delay_seconds)

    return report
