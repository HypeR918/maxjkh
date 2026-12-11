import asyncio
import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Iterable
from uuid import uuid4

from aiohttp import ClientConnectionError
from maxapi.methods.get_me_from_chat import GetMeFromChat

from maxapi import Bot


logger = logging.getLogger(__name__)

RightsChecker = Callable[[Bot, int], Awaitable[bool]]


async def check_broadcast_rights(bot: Bot, chat_id: int) -> bool:
    # Read-only checks can be retried safely. Exhausted retries stay errors.
    for attempt in range(3):
        try:
            response = await GetMeFromChat(bot=bot, chat_id=chat_id).fetch()
            return bool(response.is_admin)
        except (ClientConnectionError, asyncio.TimeoutError):
            if attempt == 2:
                raise
            await asyncio.sleep(2 ** attempt)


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
    def status(self) -> str:
        if not self.total_count:
            return "empty"
        if self.success_count == self.total_count:
            return "sent"
        return "partial" if self.success_count else "failed"

    @property
    def summary(self) -> str:
        heading = {
            "empty": "Рассылка не запущена — список получателей пуст.",
            "sent": "Рассылка выполнена всем выбранным получателям.",
            "partial": "Рассылка выполнена частично.",
            "failed": "Рассылка не выполнена — успешных отправок нет.",
        }[self.status]
        return (
            f"{heading}\n"
            f"Получателей: {self.total_count}\n"
            f"✅ Отправлено: {self.success_count}\n"
            f"⚠️ Пропущено без админ-прав: {self.skipped_count}\n"
            f"❌ Ошибок проверки или отправки: {self.error_count}"
        )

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
    actor_id: int | None = None,
) -> BroadcastReport:
    report = BroadcastReport()
    attachments = attachments or []

    recipients = list(dict.fromkeys(int(value) for value in chat_ids))
    broadcast_id = uuid4().hex
    logger.info("Broadcast started id=%s user_id=%s recipients=%s", broadcast_id, actor_id, len(recipients))

    for chat_id in recipients:
        if rights_checker is not None:
            try:
                has_rights = await rights_checker(bot, chat_id)
            except Exception as exc:
                logger.exception("Broadcast check failed id=%s chat_id=%s", broadcast_id, chat_id)
                report.errors.append(BroadcastError(chat_id=chat_id, error=str(exc)))
                continue

            if not has_rights:
                logger.warning("Broadcast skipped id=%s chat_id=%s reason=missing_admin_rights", broadcast_id, chat_id)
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
            logger.info("Broadcast delivered id=%s user_id=%s chat_id=%s", broadcast_id, actor_id, chat_id)
        except Exception as exc:
            logger.exception("Broadcast send failed id=%s chat_id=%s", broadcast_id, chat_id)
            report.errors.append(BroadcastError(chat_id=chat_id, error=str(exc)))

        await asyncio.sleep(delay_seconds)

    logger.info(
        "Broadcast finished id=%s user_id=%s status=%s recipients=%s sent=%s skipped=%s errors=%s",
        broadcast_id, actor_id, report.status, len(recipients),
        report.success_count, report.skipped_count, report.error_count,
    )
    return report
