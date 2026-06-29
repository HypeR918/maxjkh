import logging
from maxapi.context import StatesGroup, State, MemoryContext
from maxapi.types import MessageCreated, MessageCallback
from config import Config

logger = logging.getLogger(__name__)


class PromoteBotState(StatesGroup):
    waiting_for_contact = State()


class GetUserIdState(StatesGroup):
    waiting_for_contact = State()


def setup_promote_bot_handlers(dp, db, require_admin):
    @dp.message_created(PromoteBotState.waiting_for_contact)
    async def handle_promote_bot(event: MessageCreated, context: MemoryContext):
        if not await require_admin(event):
            return
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return

        user_id = None

        contact = getattr(event.message.body, "contact", None)
        if contact:
            user_id = getattr(contact, "user_id", None)

        if not user_id:
            text = (event.message.body.text or "").strip()
            if text.isdigit():
                user_id = int(text)

        if not user_id:
            await event.message.answer(
                "Не удалось определить ID.\n"
                "Отправьте контакт или числовой ID.\n"
                "Для отмены /cancel"
            )
            return

        try:
            user_id = int(user_id)
        except (TypeError, ValueError):
            await event.message.answer(
                "ID должен быть числом.\n"
                "Для отмены /cancel"
            )
            return

        await context.clear()

        if Config.is_admin(user_id):
            await event.message.answer(
                f"Пользователь {user_id} уже является администратором."
            )
            return

        Config.ADMIN_ID_LIST.add(user_id)
        await event.message.answer(
            f"Пользователь {user_id} добавлен в список администраторов.\n"
            f"Всего администраторов: {len(Config.ADMIN_ID_LIST)}"
        )

    @dp.message_created(GetUserIdState.waiting_for_contact)
    async def handle_get_user_id(event: MessageCreated, context: MemoryContext):
        if not await require_admin(event):
            return
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return

        user_id = None
        user_name = None

        contact = getattr(event.message.body, "contact", None)
        if contact:
            user_id = getattr(contact, "user_id", None)
            user_name = getattr(contact, "first_name", None) or getattr(contact, "name", None)

        if not user_id:
            await event.message.answer(
                "Не удалось определить ID из контакта.\n"
                "Отправьте контакт пользователя.\n"
                "Для отмены /cancel"
            )
            return

        await context.clear()
        name_part = f" ({user_name})" if user_name else ""
        await event.message.answer(
            f"ID пользователя{name_part}: {user_id}"
        )
