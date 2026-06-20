import asyncio
import logging
from dataclasses import dataclass, field

from maxapi import Bot

from services.get_members import is_admin


logger = logging.getLogger(__name__)


@dataclass
class BotAccessReport:
    admin: list[dict] = field(default_factory=list)
    member_without_admin: list[dict] = field(default_factory=list)
    not_added: list[dict] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)


async def audit_bot_access(bot: Bot, chats: list[dict]) -> BotAccessReport:
    report = BotAccessReport()

    for chat in chats:
        chat_id = chat["chat_id"]
        try:
            if not chat.get("have_bot"):
                report.not_added.append(chat)
                continue

            if await is_admin(bot, chat_id):
                report.admin.append(chat)
            else:
                report.member_without_admin.append(chat)
        except Exception as exc:
            logger.exception("Failed to audit bot access for chat_id=%s", chat_id)
            report.errors.append({**chat, "error": str(exc)})

        await asyncio.sleep(0.2)

    return report
