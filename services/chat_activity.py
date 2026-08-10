from __future__ import annotations

import logging
from typing import Any

from maxapi.filters.middleware import BaseMiddleware
from maxapi.types import MessageCreated


logger = logging.getLogger(__name__)


def normalize_chat_type(value: Any) -> str | None:
    if value is None:
        return None

    value = getattr(value, "value", value)
    text = str(value).strip().lower()

    # На случай Enum-представления вида ChatType.CHAT
    if "." in text:
        tail = text.rsplit(".", 1)[-1]
        if tail in {"dialog", "chat", "channel"}:
            return tail

    return text


class ChatActivityMiddleware(BaseMiddleware):
    """
    Сквозное автообнаружение чатов/каналов и учёт активности.

    Выполняется до выбора конкретного handler, поэтому сообщения
    учитываются независимо от /start, FSM, test и других обработчиков.
    """

    def __init__(self, db):
        self.db = db

    async def __call__(self, handler, event_object, data):
        if isinstance(event_object, MessageCreated):
            try:
                self._process_message(event_object)
            except Exception:
                # Ошибка аналитики не должна ломать обработку сообщения.
                logger.exception("Ошибка автоматического учёта чата")

        return await handler(event_object, data)

    def _process_message(self, event: MessageCreated) -> None:
        message = getattr(event, "message", None)
        if message is None:
            return

        chat = getattr(event, "chat", None)
        recipient = getattr(message, "recipient", None)

        event_chat_type = normalize_chat_type(
            getattr(chat, "type", None)
        )
        recipient_chat_type = normalize_chat_type(
            getattr(recipient, "chat_type", None)
        )

        detected_types = {
            value
            for value in (event_chat_type, recipient_chat_type)
            if value
        }

        chat_id = (
            getattr(chat, "chat_id", None)
            or getattr(recipient, "chat_id", None)
        )

        if chat_id is None:
            logger.warning(
                "message_created без chat_id: event_type=%r recipient_type=%r",
                event_chat_type,
                recipient_chat_type,
            )
            return

        title = getattr(chat, "title", None)
        participants_count = getattr(chat, "participants_count", None)
        chat_link = getattr(chat, "link", None)

        # Личный диалог в таблицу домов/групп не заносим.
        if "chat" not in detected_types and "channel" not in detected_types:
            return

        # Каналы храним отдельно, как и раньше.
        if "channel" in detected_types and "chat" not in detected_types:
            self.db.add_channels(
                chat_id=chat_id,
                title=title,
                chat_type="channel",
            )

            if (
                participants_count is not None
                and hasattr(self.db, "users_count_in_chat")
            ):
                self.db.users_count_in_chat(
                    chat_id,
                    participants_count,
                    "channel",
                )
            return

        # Групповой чат.
        body = getattr(message, "body", None)
        sender = getattr(message, "sender", None)

        user_id = getattr(sender, "user_id", None)
        message_id = getattr(body, "mid", None)
        text = getattr(body, "text", None)

        # Если вдруг MAX вернёт собственное сообщение бота,
        # чат синхронизируем, но активность пользователя не накручиваем.
        if getattr(sender, "is_bot", False):
            self.db.add_chat(
                chat_id=chat_id,
                title=title,
                chat_type="chat",
            )
            self.db.bot_in_chat(chat_id)
            return

        saved = self.db.record_chat_activity(
            chat_id=chat_id,
            user_id=user_id,
            message_id=message_id,
            text=text,
            title=title,
            chat_type="chat",
            participants_count=participants_count,
            chat_link=chat_link,
        )

        if not saved:
            logger.warning(
                "Не удалось записать активность chat_id=%s",
                chat_id,
            )
