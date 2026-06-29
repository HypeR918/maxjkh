import logging
import colorlog
import sys
import asyncio
import re
from pathlib import Path

from maxapi import Dispatcher, F
from maxapi.types.input_media import InputMedia
from maxapi.context import StatesGroup, State, MemoryContext
from maxapi.enums.update import UpdateType
from maxapi.types import (
    CallbackButton,
    MessageCreated,
    MessageCallback,
    Command, BotStarted, BotAdded, BotRemoved, BotStopped
)
from maxapi.utils.inline_keyboard import InlineKeyboardBuilder
from config import Config
from services.bad_words import BadWordsDetector, load_bad_words, save_bad_words, HAS_MORPH
from services.bot_access import audit_bot_access
from services.get_members import is_admin, save_chat_members_in_channels
from services.export_and_send import export_and_send
from services.broadcast import BroadcastReport, broadcast_to_chat_ids
from services.flows import (
    add_users_to_targets,
    finalize_broadcast_flow,
    save_broadcast_attachments,
    save_broadcast_text,
    start_broadcast_draft,
)
from services.scheduler import parse_schedule_command
from handlers.promote_bot import setup_promote_bot_handlers

from datetime import datetime, timedelta
import time
from db.database import Database, serialize_attachments

db = Database()
logger = logging.getLogger(__name__)
URL_PATTERN = re.compile(r"https?://[^\s<>()\"']+", re.IGNORECASE)


async def _send_broadcast_report(event: MessageCreated, report: BroadcastReport) -> None:
    max_details_count = 5

    for skipped in report.skipped[:max_details_count]:
        logger.warning(f"Нет админ‑прав в канале {skipped.chat_id}. Пропускаем.")
        await event.message.answer(
            f"⚠️ Нет прав администратора в канале {skipped.chat_id}. Пересылка отменена."
        )

    hidden_skipped_count = report.skipped_count - max_details_count
    if hidden_skipped_count > 0:
        await event.message.answer(
            f"⚠️ Ещё пропущено без подробного вывода: {hidden_skipped_count}"
        )

    for error in report.errors[:max_details_count]:
        await event.message.answer(f"❌ Ошибка отправки: {error.error}")

    hidden_errors_count = report.error_count - max_details_count
    if hidden_errors_count > 0:
        await event.message.answer(
            f"❌ Ещё ошибок без подробного вывода: {hidden_errors_count}"
        )

    await event.message.answer(
        "Итог рассылки:\n"
        f"✅ Отправлено: {report.success_count}\n"
        f"⚠️ Пропущено: {report.skipped_count}\n"
        f"❌ Ошибок: {report.error_count}\n"
        f"Всего обработано: {report.total_count}"
    )

logging.basicConfig(
    filename='app.log',
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S',
    encoding='utf-8'
)

# Добавляем вывод в терминал для контроля работы в стадии тестирования
console_handler = logging.StreamHandler(sys.stdout)
console_handler.setFormatter(logging.Formatter(
    '%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
))
logging.getLogger().addHandler(console_handler)


#Группа состояний
class ComplaintForm(StatesGroup):
    channels_text = State()
    channels_attachments = State()
    chats_text = State()
    chats_attachments = State()
    all_text = State()
    all_attachments = State()

class GetMembersState(StatesGroup):
    waiting_for_chat_id = State()

class BroadcastAreaState(StatesGroup):
    waiting_for_area = State()
    waiting_for_text = State()

class BroadcastDistrictState(StatesGroup):
    waiting_for_district = State()
    waiting_for_text = State()

class BroadcastAddressState(StatesGroup):
    waiting_for_address = State()
    waiting_for_text = State()

class BroadcastListState(StatesGroup):
    waiting_for_text = State()

class BroadcastExcelState(StatesGroup):
    waiting_for_filename = State()
    waiting_for_text = State()

class BroadcastTestState(StatesGroup):
    waiting_for_chat_id = State()
    waiting_for_text = State()

class ScheduleAreaState(StatesGroup):
    waiting_for_area = State()
    waiting_for_datetime = State()
    waiting_for_text = State()
    waiting_for_attachments = State()

class ScheduleState(StatesGroup):
    waiting_for_datetime = State()
    waiting_for_text = State()
    waiting_for_attachments = State()

class CancelScheduleState(StatesGroup):
    waiting_for_id = State()

class CriticalAddState(StatesGroup):
    waiting_for_word = State()

class CriticalRemoveState(StatesGroup):
    waiting_for_word = State()

class BadWordsAddState(StatesGroup):
    waiting_for_word = State()

class BadWordsRemoveState(StatesGroup):
    waiting_for_word = State()

class BadWordsTestState(StatesGroup):
    waiting_for_text = State()

class PublicationAddState(StatesGroup):
    waiting_for_url = State()
    waiting_for_title = State()


handler = colorlog.StreamHandler()
formatter = colorlog.ColoredFormatter(
    '%(log_color)s%(levelname)s:%(reset)s %(white)s%(message)s%(reset)s',
    log_colors={
        'DEBUG': 'cyan',
        'INFO': 'green',
        'WARNING': 'yellow',
        'ERROR': 'red',
        'CRITICAL': 'red,bg_white',
    }
)
handler.setFormatter(formatter)

logger.setLevel(logging.INFO)
logger.addHandler(handler)

BAD_WORDS_PATH = Path(__file__).resolve().parents[1] / "bad_words.txt"
CRITICAL_KEYWORDS_PATH = Path(__file__).resolve().parents[1] / "critical_keywords.txt"

BAD_WORDS = load_bad_words(BAD_WORDS_PATH)
BAD_WORDS_DETECTOR = BadWordsDetector(BAD_WORDS)
DEFAULT_CRITICAL_KEYWORDS = {
    "авария",
    "затопило",
    "затопление",
    "крыша",
    "обвал",
    "обрушение",
    "обрушилось",
    "пожар",
    "прорвало",
    "течет",
    "течь",
    "топит",
}
CRITICAL_KEYWORDS = load_bad_words(CRITICAL_KEYWORDS_PATH) or DEFAULT_CRITICAL_KEYWORDS
if not CRITICAL_KEYWORDS_PATH.exists() or not CRITICAL_KEYWORDS_PATH.read_text(encoding="utf-8").strip():
    save_bad_words(CRITICAL_KEYWORDS, CRITICAL_KEYWORDS_PATH)
CRITICAL_DETECTOR = BadWordsDetector(CRITICAL_KEYWORDS)


def reload_bad_words() -> int:
    global BAD_WORDS, BAD_WORDS_DETECTOR
    BAD_WORDS = load_bad_words(BAD_WORDS_PATH)
    BAD_WORDS_DETECTOR.reload(BAD_WORDS)
    logger.info(f"Загружено {len(BAD_WORDS)} запрещённых слов")
    return len(BAD_WORDS)


def add_bad_word(word: str) -> bool:
    normalized = word.strip().lower()
    if not normalized:
        return False

    was_added = normalized not in BAD_WORDS
    BAD_WORDS.add(normalized)
    save_bad_words(BAD_WORDS, BAD_WORDS_PATH)
    reload_bad_words()
    return was_added


def remove_bad_word(word: str) -> bool:
    normalized = word.strip().lower()
    if normalized not in BAD_WORDS:
        return False

    BAD_WORDS.remove(normalized)
    save_bad_words(BAD_WORDS, BAD_WORDS_PATH)
    reload_bad_words()
    return True


def reload_critical_keywords() -> int:
    global CRITICAL_KEYWORDS, CRITICAL_DETECTOR
    CRITICAL_KEYWORDS = load_bad_words(CRITICAL_KEYWORDS_PATH)
    CRITICAL_DETECTOR.reload(CRITICAL_KEYWORDS)
    logger.info(f"Загружено {len(CRITICAL_KEYWORDS)} критических ключевых слов")
    return len(CRITICAL_KEYWORDS)


def add_critical_keyword(keyword: str) -> bool:
    normalized = keyword.strip().lower()
    if not normalized:
        return False

    was_added = normalized not in CRITICAL_KEYWORDS
    CRITICAL_KEYWORDS.add(normalized)
    save_bad_words(CRITICAL_KEYWORDS, CRITICAL_KEYWORDS_PATH)
    reload_critical_keywords()
    return was_added


def remove_critical_keyword(keyword: str) -> bool:
    normalized = keyword.strip().lower()
    if normalized not in CRITICAL_KEYWORDS:
        return False

    CRITICAL_KEYWORDS.remove(normalized)
    save_bad_words(CRITICAL_KEYWORDS, CRITICAL_KEYWORDS_PATH)
    reload_critical_keywords()
    return True


def parse_report_period(raw_period: str) -> tuple[datetime, str]:
    period = (raw_period or "day").strip().lower()
    now = datetime.now()

    if period.isdigit():
        days = int(period)
        return now - timedelta(days=days), f"{days} дн."

    if period in ("day", "daily", "день", "сутки"):
        return now - timedelta(days=1), "день"

    if period in ("week", "weekly", "неделя"):
        return now - timedelta(days=7), "неделю"

    if period in ("month", "monthly", "месяц"):
        since = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return since, "месяц"

    if period in ("quarter", "quarterly", "квартал"):
        quarter_start_month = 3 * ((now.month - 1) // 3) + 1
        since = now.replace(month=quarter_start_month, day=1, hour=0, minute=0, second=0, microsecond=0)
        return since, "квартал"

    if period in ("year", "yearly", "год"):
        since = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        return since, "год"

    raise ValueError(period)


def extract_urls(text: str | None) -> list[str]:
    if not text:
        return []

    urls = []
    for match in URL_PATTERN.findall(text):
        url = match.rstrip(".,;:!?)]}")
        if url not in urls:
            urls.append(url)
    return urls


def command_args(event: MessageCreated) -> str:
    text = event.message.body.text or ""
    parts = text.split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


def sender_is_admin(event: MessageCreated) -> bool:
    from_user = getattr(event, "from_user", None)
    return bool(from_user and Config.is_admin(getattr(from_user, "user_id", None)))


def callback_as_message_created(callback: MessageCallback) -> MessageCreated:
    return MessageCreated(
        update_type=UpdateType.MESSAGE_CREATED,
        timestamp=callback.timestamp,
        message=callback.message,
        bot=callback.bot,
        from_user=getattr(callback, "from_user", None),
    )


async def show_choice_menu(
    callback: MessageCallback,
    text: str,
    buttons: list[tuple[str, str]],
) -> None:
    builder = InlineKeyboardBuilder()
    for button_text, payload in buttons:
        builder.row(CallbackButton(text=button_text, payload=payload))

    await callback.message.delete()
    await callback.message.answer(text, attachments=[builder.as_markup()])


async def activity_rating_command_with_period(event: MessageCreated, period: str):
    try:
        since, period_label = parse_report_period(period)
    except ValueError:
        await event.message.answer("Ошибка периода.")
        return
    rows = db.get_activity_rating(since=since, limit=10)
    if not rows:
        await event.message.answer("За выбранный период активности не найдено.")
        return
    total_messages = db.count_activity_messages(since=since)
    lines = [
        f"Рейтинг активности за {period_label}:",
        f"Всего сообщений: {total_messages}",
    ]
    for index, row in enumerate(rows, start=1):
        title = row["title"] or "Без названия"
        lines.append(f"{index}. {title} ({row['chat_id']}): {row['messages_count']} сообщений")
    await event.message.answer("\n".join(lines))


async def critical_summary_command_with_period(event: MessageCreated, period: str):
    try:
        since, period_label = parse_report_period(period)
    except ValueError:
        await event.message.answer("Ошибка периода.")
        return
    rows = db.get_critical_summary(since=since, limit=10)
    if not rows:
        await event.message.answer("За выбранный период критических ситуаций не найдено.")
        return
    lines = [f"Критические ситуации за {period_label}:"]
    for index, row in enumerate(rows, start=1):
        title = row["title"] or "Без названия"
        lines.append(f"{index}. {title} ({row['chat_id']}), {row['matched_keyword']}: {row['events_count']}")
    recent = db.get_recent_critical_events(since=since, limit=5)
    if recent:
        lines.append("\nПоследние события:")
        for item in recent:
            title = item["title"] or "Без названия"
            text_preview = (item["text"] or "").replace("\n", " ")[:120]
            lines.append(f"- {item['created_at']} | {title} | {item['matched_keyword']} | {text_preview}")
    await event.message.answer("\n".join(lines))


async def require_admin(event: MessageCreated) -> bool:
    from_user = getattr(event, "from_user", None)
    user_id = getattr(from_user, "user_id", None)
    if sender_is_admin(event):
        return True

    logger.info(f"Forbidden access: user_id={user_id}")
    await event.message.answer(
        "Access denied.\n"
        "Your user_id is not in the admin list."
    )
    return False

#Функция для безопасного удаления сообщений с плохими словами
async def delete_message_safely(bot, chat_id, message_id) -> bool:
    """
    Безопасное удаление сообщения с обработкой ошибок.

    Args:
        bot (Bot): Экземпляр бота.
        message_id: ID сообщения.

    Returns:
        bool: True, если удаление прошло успешно.
    """
    try:
        await bot.delete_message(message_id=message_id)
        logger.info(f"Сообщение {message_id} удалено из чата {chat_id}")
        return True
    except Exception as e:
        logger.error(f"Ошибка удаления сообщения {message_id}: {e}")
        return False

# Обработчики событий
def setup_handlers(dp: Dispatcher):

    @dp.bot_started()
    async def bot_started(event: BotStarted):
        logger.info("Бот запущен")
        return

    @dp.bot_stopped()
    async def bot_stopped(event: BotStopped):
        logger.info("Бот остановлен")
        return

    @dp.bot_removed()
    async def bot_removed(event: BotRemoved):
        chat_id = event.chat_id
        if event.is_channel:
            updated = db.channel_bot_removed(chat_id)
            logger.info(f"Бот удалён из канала {chat_id}. БД обновлена: {updated}")
        else:
            updated = db.bot_out_chat(chat_id)
            logger.info(f"Бот удалён из чата {chat_id}. БД обновлена: {updated}")
        return

    #Обрабатываем события по добавлению бота в чаты и каналы
    @dp.bot_added()
    async def bot_added(event: BotAdded):
        chat_id = event.chat.chat_id
        title = event.chat.title
        chat_type = event.chat.type
        
        if chat_type == 'chat':
            # Если это Чат, то помечаем в БД, что бот добавлен в чат
            print(f"{chat_id} наименование: {title}")
            db.add_chat(chat_id, title, chat_type)
            db.bot_in_chat(chat_id)
        elif chat_type == 'channel':
            #Если это Канал, то добавляем его в БД
            db.add_channels(chat_id, title, chat_type)
        
    #При вводе команды /start запускаем меню
    @dp.message_created(Command('start'))
    async def show_main_menu(event: MessageCreated):
        from_user = getattr(event, "from_user", None) or getattr(event.message, "sender", None)
        user_id = getattr(from_user, "user_id", None)
        if not Config.is_admin(user_id):
            await event.message.answer(
                f"{getattr(from_user, 'first_name', '')}\n"
                "Доступ к чат-боту запрещен.\n"
                "У вас недостаточно прав!"
            )
            return

        builder = InlineKeyboardBuilder()
        builder.row(CallbackButton(text="📢 Рассылка", payload="menu_broadcast"))
        builder.row(CallbackButton(text="⏰ Планировщик", payload="menu_scheduler"))
        builder.row(CallbackButton(text="📊 Аналитика", payload="menu_analytics"))
        builder.row(CallbackButton(text="🛡 Модерация", payload="menu_moderation"))
        builder.row(CallbackButton(text="🔗 Публикации", payload="menu_publications"))
        builder.row(CallbackButton(text="⚙️ Управление", payload="menu_management"))
        builder.row(CallbackButton(text="🔧 Система", payload="menu_system"))
        await event.message.answer(
            "Панель администратора.\nВыберите раздел:",
            attachments=[builder.as_markup()]
        )
        

    @dp.message_callback()
    async def handle_callback(callback: MessageCallback, context: MemoryContext):
        callback_data = callback.callback.payload
        message_event = callback_as_message_created(callback)

        from_user = getattr(callback, "from_user", None)
        if not from_user or not Config.is_admin(getattr(from_user, "user_id", None)):
            await callback.message.answer("Access denied.")
            return

        # === ГЛАВНОЕ МЕНЮ ===
        if callback_data == "menu_broadcast":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="📢 В каналы", payload="send_info_to_channels"))
            builder.row(CallbackButton(text="💬 В чаты МКД", payload="send_info_to_chats"))
            builder.row(CallbackButton(text="🌍 Везде", payload="send_info_to_all_places"))
            builder.row(CallbackButton(text="📍 По району", payload="menu_broadcast_area"))
            builder.row(CallbackButton(text="🏠 По адресу", payload="menu_broadcast_address"))
            builder.row(CallbackButton(text="📋 По списку (chat_id)", payload="menu_broadcast_list"))
            builder.row(CallbackButton(text="📁 Из Excel файла", payload="menu_broadcast_from_excel"))
            builder.row(CallbackButton(text="📨 Тест в чат", payload="menu_broadcast_test"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_back"))
            await callback.message.delete()
            await callback.message.answer("Рассылка сообщений:\nВыберите тип:", attachments=[builder.as_markup()])

        elif callback_data == "menu_broadcast_area":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="📍 По области", payload="bc_area"))
            builder.row(CallbackButton(text="📍 По району", payload="bc_district"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_broadcast"))
            await callback.message.delete()
            await callback.message.answer("Рассылка по району области:", attachments=[builder.as_markup()])

        elif callback_data == "menu_broadcast_address":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="🏠 По адресу", payload="bc_address"))
            builder.row(CallbackButton(text="📁 Загрузить адреса", payload="load_addresses_cmd"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_broadcast"))
            await callback.message.delete()
            await callback.message.answer("Рассылка по адресу:", attachments=[builder.as_markup()])

        elif callback_data == "menu_broadcast_list":
            await context.set_state(BroadcastListState.waiting_for_text)
            await callback.message.delete()
            await callback.message.answer("Введите текст рассылки (из broadcast_targets.xlsx):")

        elif callback_data == "menu_broadcast_test":
            await context.set_state(BroadcastTestState.waiting_for_chat_id)
            await callback.message.delete()
            await callback.message.answer("Введите chat_id чата:")

        elif callback_data == "menu_broadcast_from_excel":
            await context.set_state(BroadcastExcelState.waiting_for_filename)
            await callback.message.delete()
            await callback.message.answer("Введите имя Excel файла (в корне проекта):")

        elif callback_data == "send_info_to_channels":
            await start_send_message_to_channels_flow(callback, context)
        elif callback_data == "send_info_to_chats":
            await start_send_message_to_chats_flow(callback, context)
        elif callback_data == "send_info_to_all_places":
            await start_send_message_all_flow(callback, context)

        # === ПЛАНИРОВЩИК ===
        elif callback_data == "menu_scheduler":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="📅 Создать отложенный пост", payload="menu_schedule_create"))
            builder.row(CallbackButton(text="📋 Список отложенных", payload="menu_schedule_list"))
            builder.row(CallbackButton(text="❌ Отменить пост", payload="menu_schedule_cancel"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_back"))
            await callback.message.delete()
            await callback.message.answer("Планировщик публикаций:\nВыберите действие:", attachments=[builder.as_markup()])

        elif callback_data == "menu_schedule_create":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="💬 В чаты МКД", payload="sched_chats"))
            builder.row(CallbackButton(text="📢 В каналы", payload="sched_channels"))
            builder.row(CallbackButton(text="🌍 Везде", payload="sched_all"))
            builder.row(CallbackButton(text="📍 По району", payload="sched_area"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_scheduler"))
            await callback.message.delete()
            await callback.message.answer("Куда отправить отложенный пост:", attachments=[builder.as_markup()])

        elif callback_data == "menu_schedule_list":
            await scheduled_posts_command(message_event)

        elif callback_data == "menu_schedule_cancel":
            await context.set_state(CancelScheduleState.waiting_for_id)
            await callback.message.delete()
            await callback.message.answer("Введите ID отложенной публикации для отмены:")

        # === АНАЛИТИКА ===
        elif callback_data == "menu_analytics":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="📈 Рейтинг активности", payload="menu_analytics_activity"))
            builder.row(CallbackButton(text="🚨 Критические ситуации", payload="menu_analytics_critical"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_back"))
            await callback.message.delete()
            await callback.message.answer("Аналитика:\nВыберите раздел:", attachments=[builder.as_markup()])

        elif callback_data == "menu_analytics_activity":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="📅 За сутки", payload="act_day"))
            builder.row(CallbackButton(text="📅 За неделю", payload="act_week"))
            builder.row(CallbackButton(text="📅 За месяц", payload="act_month"))
            builder.row(CallbackButton(text="📅 За квартал", payload="act_quarter"))
            builder.row(CallbackButton(text="📅 За год", payload="act_year"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_analytics"))
            await callback.message.delete()
            await callback.message.answer("Рейтинг активности чатов:", attachments=[builder.as_markup()])

        elif callback_data == "menu_analytics_critical":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="📊 Отчёт", payload="menu_critical_report"))
            builder.row(CallbackButton(text="🔑 Управление ключевыми словами", payload="menu_critical_keywords"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_analytics"))
            await callback.message.delete()
            await callback.message.answer("Анализ критических ситуаций:", attachments=[builder.as_markup()])

        elif callback_data == "menu_critical_report":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="📅 За сутки", payload="crit_day"))
            builder.row(CallbackButton(text="📅 За неделю", payload="crit_week"))
            builder.row(CallbackButton(text="📅 За месяц", payload="crit_month"))
            builder.row(CallbackButton(text="📅 За квартал", payload="crit_quarter"))
            builder.row(CallbackButton(text="📅 За год", payload="crit_year"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_analytics_critical"))
            await callback.message.delete()
            await callback.message.answer("Отчёт по критическим ситуациям:", attachments=[builder.as_markup()])

        elif callback_data == "menu_critical_keywords":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="📋 Список слов", payload="menu_critical_list"))
            builder.row(CallbackButton(text="➕ Добавить слово", payload="menu_critical_add"))
            builder.row(CallbackButton(text="➖ Удалить слово", payload="menu_critical_remove"))
            builder.row(CallbackButton(text="🔄 Перечитать файл", payload="menu_critical_reload"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_analytics_critical"))
            await callback.message.delete()
            await callback.message.answer("Управление ключевыми словами:", attachments=[builder.as_markup()])

        elif callback_data == "menu_critical_list":
            await critical_keywords_command(message_event)
        elif callback_data == "menu_critical_add":
            await context.set_state(CriticalAddState.waiting_for_word)
            await callback.message.delete()
            await callback.message.answer("Введите ключевое слово для добавления:")
        elif callback_data == "menu_critical_remove":
            await context.set_state(CriticalRemoveState.waiting_for_word)
            await callback.message.delete()
            await callback.message.answer("Введите ключевое слово для удаления:")
        elif callback_data == "menu_critical_reload":
            await critical_reload_command(message_event)

        # === МОДЕРАЦИЯ ===
        elif callback_data == "menu_moderation":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="📝 Журнал удалений", payload="menu_mod_logs"))
            builder.row(CallbackButton(text="🔤 Управление запрещёнными словами", payload="menu_mod_badwords"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_back"))
            await callback.message.delete()
            await callback.message.answer("Модерация:", attachments=[builder.as_markup()])

        elif callback_data == "menu_mod_logs":
            await moderation_logs_command(message_event)

        elif callback_data == "menu_mod_badwords":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="📊 Сколько слов загружено", payload="menu_badwords_count"))
            builder.row(CallbackButton(text="➕ Добавить слово", payload="menu_badwords_add"))
            builder.row(CallbackButton(text="➖ Удалить слово", payload="menu_badwords_remove"))
            builder.row(CallbackButton(text="🔄 Перечитать файл", payload="menu_badwords_reload"))
            builder.row(CallbackButton(text="🔍 Проверить текст", payload="menu_badwords_test"))
            builder.row(CallbackButton(text="🔤 Морфоанализ", payload="menu_badwords_morph"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_moderation"))
            await callback.message.delete()
            await callback.message.answer("Управление запрещёнными словами:", attachments=[builder.as_markup()])

        elif callback_data == "menu_badwords_count":
            await badwords_count_command(message_event)
        elif callback_data == "menu_badwords_add":
            await context.set_state(BadWordsAddState.waiting_for_word)
            await callback.message.delete()
            await callback.message.answer("Введите слово для добавления:")
        elif callback_data == "menu_badwords_remove":
            await context.set_state(BadWordsRemoveState.waiting_for_word)
            await callback.message.delete()
            await callback.message.answer("Введите слово для удаления:")
        elif callback_data == "menu_badwords_reload":
            await badwords_reload_command(message_event)
        elif callback_data == "menu_badwords_test":
            await context.set_state(BadWordsTestState.waiting_for_text)
            await callback.message.delete()
            await callback.message.answer("Введите текст для проверки:")
        elif callback_data == "menu_badwords_morph":
            await badwords_morph_command(message_event)

        # === ПУБЛИКАЦИИ ===
        elif callback_data == "menu_publications":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="➕ Добавить ссылку", payload="menu_pub_add"))
            builder.row(CallbackButton(text="📋 Список ссылок", payload="menu_pub_list"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_back"))
            await callback.message.delete()
            await callback.message.answer("Ссылки на публикации UK/RSO:", attachments=[builder.as_markup()])

        elif callback_data == "menu_pub_add":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="🔗 Ссылка УК", payload="pub_add_uk"))
            builder.row(CallbackButton(text="🔗 Ссылка РСО", payload="pub_add_rso"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_publications"))
            await callback.message.delete()
            await callback.message.answer("Добавление ссылки на публикацию:", attachments=[builder.as_markup()])
        elif callback_data == "menu_pub_list":
            await publication_links_command(message_event)

        # === НОВЫЕ CALLBACK-ОБРАБОТЧИКИ (рассылка) ===
        elif callback_data == "bc_area":
            await context.set_state(BroadcastAreaState.waiting_for_area)
            await callback.message.delete()
            await callback.message.answer("Введите область (например: Томская область):")

        elif callback_data == "bc_district":
            await context.set_state(BroadcastDistrictState.waiting_for_district)
            await callback.message.delete()
            await callback.message.answer("Введите район (например: Центральный район):")

        elif callback_data == "bc_address":
            await context.set_state(BroadcastAddressState.waiting_for_address)
            await callback.message.delete()
            await callback.message.answer("Введите адрес (например: ул. Ленина, 1):")

        elif callback_data == "pub_add_uk":
            await context.set_state(PublicationAddState.waiting_for_url)
            await context.update_data(pub_source_type="uk")
            await callback.message.delete()
            await callback.message.answer("Введите URL ссылки УК:")

        elif callback_data == "pub_add_rso":
            await context.set_state(PublicationAddState.waiting_for_url)
            await context.update_data(pub_source_type="rso")
            await callback.message.delete()
            await callback.message.answer("Введите URL ссылки РСО:")

        # === CALLBACK: планировщик (выбор цели) ===
        elif callback_data == "sched_chats":
            await context.set_state(ScheduleState.waiting_for_datetime)
            await context.update_data(sched_target_type="chats")
            await callback.message.delete()
            await callback.message.answer("Введите дату и время (yyyy-mm-dd hh:mm):")

        elif callback_data == "sched_channels":
            await context.set_state(ScheduleState.waiting_for_datetime)
            await context.update_data(sched_target_type="channels")
            await callback.message.delete()
            await callback.message.answer("Введите дату и время (yyyy-mm-dd hh:mm):")

        elif callback_data == "sched_all":
            await context.set_state(ScheduleState.waiting_for_datetime)
            await context.update_data(sched_target_type="all")
            await callback.message.delete()
            await callback.message.answer("Введите дату и время (yyyy-mm-dd hh:mm):")

        elif callback_data == "sched_area":
            await context.set_state(ScheduleAreaState.waiting_for_area)
            await callback.message.delete()
            await callback.message.answer("Введите район (например: Центральный):")

        # === CALLBACK: аналитика (рейтинг активности) ===
        elif callback_data in ("act_day", "act_week", "act_month", "act_quarter", "act_year"):
            period_map = {
                "act_day": "day", "act_week": "week", "act_month": "month",
                "act_quarter": "quarter", "act_year": "year",
            }
            await activity_rating_command_with_period(message_event, period_map[callback_data])

        # === CALLBACK: аналитика (критические ситуации) ===
        elif callback_data in ("crit_day", "crit_week", "crit_month", "crit_quarter", "crit_year"):
            period_map = {
                "crit_day": "day", "crit_week": "week", "crit_month": "month",
                "crit_quarter": "quarter", "crit_year": "year",
            }
            await critical_summary_command_with_period(message_event, period_map[callback_data])

        # === УПРАВЛЕНИЕ ===
        elif callback_data == "menu_management":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="📊 Информация по чатам", payload="chats_and_channels_load"))
            builder.row(CallbackButton(text="👥 Загрузка пользователей", payload="get_users_list"))
            builder.row(CallbackButton(text="➕ Добавление пользователей", payload="add_users_to_chats_and_channels"))
            builder.row(CallbackButton(text="👑 Назначить админом", payload="promote_bot"))
            builder.row(CallbackButton(text="🆔 ID по контакту", payload="get_user_id"))
            builder.row(CallbackButton(text="📋 Участники чата", payload="get_chat_members"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_back"))
            await callback.message.delete()
            await callback.message.answer("Управление чатами и пользователями:", attachments=[builder.as_markup()])

        elif callback_data == "add_users_to_chats_and_channels":
            await show_choice_menu(
                callback,
                "Выберите куда добавить пользователей:",
                [
                    ("Только в каналы", "add_users_to_channels"),
                    ("Только в чаты МКД", "add_users_to_chats"),
                    ("Везде", "add_users_to_all_places"),
                ],
            )
        elif callback_data == "add_users_to_channels":
            await add_users_to_channels(message_event)
        elif callback_data == "add_users_to_chats":
            await add_users_to_chats(message_event)
        elif callback_data == "add_users_to_all_places":
            await add_users_to_all_places(message_event)
        elif callback_data == "promote_bot":
            await callback.message.delete()
            await callback.message.answer(
                "Назначение прав администратора:\n\n"
                "1. Отправьте контакт бота, которому нужно дать права\n"
                "2. Или напишите его числовой ID\n\n"
                "Для отмены введите /cancel"
            )
            from handlers.promote_bot import PromoteBotState
            await context.set_state(PromoteBotState.waiting_for_contact)
        elif callback_data == "get_user_id":
            await callback.message.delete()
            await callback.message.answer(
                "Получение ID по контакту:\n\n"
                "Отправьте контакт пользователя, чтобы узнать его ID."
            )
            from handlers.promote_bot import GetUserIdState
            await context.set_state(GetUserIdState.waiting_for_contact)
        elif callback_data == "get_chat_members":
            await callback.message.delete()
            await callback.message.answer(
                "Получение участников чата:\n\n"
                "Введите ID чата (число).\n"
                "Пример: -69072100234567"
            )
            await context.set_state(GetMembersState.waiting_for_chat_id)

        # === СИСТЕМА ===
        elif callback_data == "menu_system":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="🔍 Диагностика", payload="diagnostics"))
            builder.row(CallbackButton(text="🔧 Проверка доступа бота", payload="bot_access_report_cmd"))
            builder.row(CallbackButton(text="📁 Загрузка чатов из Excel", payload="load_chats_in_excel"))
            builder.row(CallbackButton(text="📁 Загрузка адресов из Excel", payload="load_addresses_cmd"))
            builder.row(CallbackButton(text="📤 Выгрузка данных в Excel", payload="send_bd"))
            builder.row(CallbackButton(text="◀️ Назад", payload="menu_back"))
            await callback.message.delete()
            await callback.message.answer("Система:", attachments=[builder.as_markup()])

        elif callback_data == "bot_access_report_cmd":
            await bot_access_report_command(message_event)
        elif callback_data == "load_addresses_cmd":
            await load_addresses(message_event)
        elif callback_data == "load_chats_in_excel":
            await load_chats(message_event)

        # === ОБЩИЕ КНОПКИ ===
        elif callback_data == "menu_back":
            builder = InlineKeyboardBuilder()
            builder.row(CallbackButton(text="📢 Рассылка", payload="menu_broadcast"))
            builder.row(CallbackButton(text="⏰ Планировщик", payload="menu_scheduler"))
            builder.row(CallbackButton(text="📊 Аналитика", payload="menu_analytics"))
            builder.row(CallbackButton(text="🛡 Модерация", payload="menu_moderation"))
            builder.row(CallbackButton(text="🔗 Публикации", payload="menu_publications"))
            builder.row(CallbackButton(text="⚙️ Управление", payload="menu_management"))
            builder.row(CallbackButton(text="🔧 Система", payload="menu_system"))
            await callback.message.delete()
            await callback.message.answer("Панель администратора.\nВыберите раздел:", attachments=[builder.as_markup()])

        elif callback_data == "chats_and_channels_load":
            await get_all_chats_and_channels(message_event)
        elif callback_data == "get_users_list":
            await get_users_list_to_bd(message_event)
        elif callback_data == "send_bd":
            await send_bd_to_email(message_event)
        elif callback_data == "diagnostics":
            await show_diagnostics(message_event)
        else:
            await callback.message.answer(f"Неизвестная команда: {callback_data}")

    @dp.message_created(GetMembersState.waiting_for_chat_id)
    async def process_get_members(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        try:
            chat_id = int(event.message.body.text.strip())
        except ValueError:
            await event.message.answer("ID чата должен быть числом. Попробуйте ещё раз или /cancel")
            return
        await context.clear()
        await event.message.answer(f"Загружаю участников чата {chat_id}...")
        try:
            from services.get_members import get_chat_members
            members = await get_chat_members(event.bot, chat_id)
            if not members:
                await event.message.answer(f"Не удалось получить участников чата {chat_id}.")
                return
            lines = [f"Участники чата {chat_id} ({len(members)} шт.):\n"]
            for m in members[:50]:
                name = f"{getattr(m, 'first_name', '')} {getattr(m, 'last_name', '')}".strip() or "Без имени"
                bot_mark = " 🤖" if getattr(m, 'is_bot', False) else ""
                lines.append(f"• `{m.user_id}` — {name}{bot_mark}")
            if len(members) > 50:
                lines.append(f"\n... и ещё {len(members) - 50}")
            text = "\n".join(lines)
            if len(text) > 4000:
                for i in range(0, len(text), 4000):
                    await event.message.answer(text[i:i+4000])
            else:
                await event.message.answer(text)
        except Exception as e:
            await event.message.answer(f"Ошибка: {e}")

    async def show_diagnostics(event: MessageCreated):
        chat_ids = db.get_chat_ids()
        chats_count = db.count_chats()
        channels_count = db.count_channels()
        chats_with_bot = db.count_chats_with_bot()
        moderation_logs = db.count_moderation_logs()

        checked = 0
        missing_rights = []
        errors = []
        for chat_id in chat_ids[:30]:
            checked += 1
            try:
                if not await is_admin(event.bot, chat_id):
                    missing_rights.append(chat_id)
            except Exception as exc:
                errors.append(f"{chat_id}: {exc}")

        message = (
            "Диагностика системы:\n"
            f"- Чатов в БД: {chats_count}\n"
            f"- Чатов с ботом: {chats_with_bot}\n"
            f"- Каналов в БД: {channels_count}\n"
            f"- Чатов в рассылочном списке: {len(chat_ids)}\n"
            f"- Запрещённых слов: {len(BAD_WORDS)}\n"
            f"- Записей модерации: {moderation_logs}\n"
            f"- Файл слов: {BAD_WORDS_PATH}\n"
            f"- Проверено прав сейчас: {checked}\n"
            f"- Без админ-прав: {len(missing_rights)}\n"
            f"- Ошибок проверки: {len(errors)}"
        )

        if missing_rights:
            message += "\n\nПервые чаты без прав:\n" + "\n".join(
                str(chat_id) for chat_id in missing_rights[:10]
            )
        if errors:
            message += "\n\nПервые ошибки:\n" + "\n".join(errors[:5])

        await event.message.answer(message)

    async def show_chat_check(event: MessageCreated, chat_id: int):
        info = db.get_chat_info(chat_id)
        try:
            bot_is_admin = await is_admin(event.bot, chat_id)
            rights_status = "да" if bot_is_admin else "нет"
        except Exception as exc:
            rights_status = f"ошибка: {exc}"

        if not info:
            await event.message.answer(
                "Чат не найден в таблице chats.\n"
                f"chat_id: {chat_id}\n"
                f"Бот админ по API: {rights_status}"
            )
            return

        await event.message.answer(
            "Проверка чата:\n"
            f"- chat_id: {info['chat_id']}\n"
            f"- title: {info['title']}\n"
            f"- type: {info['chat_type']}\n"
            f"- have_bot: {info['have_bot']}\n"
            f"- active: {info['is_active']}\n"
            f"- status: {info['status']}\n"
            f"- users: {info['count_of_users']}\n"
            f"- bot admin: {rights_status}"
        )

    @dp.message_created(Command('diagnostics'))
    async def diagnostics_command(event: MessageCreated):
        if not await require_admin(event):
            return
        await show_diagnostics(event)

    @dp.message_created(Command('check_chat'))
    async def check_chat_command(event: MessageCreated):
        if not await require_admin(event):
            return
        args = command_args(event)
        try:
            chat_id = int(args)
        except ValueError:
            await event.message.answer("Укажите chat_id: /check_chat -74214245620313")
            return

        await show_chat_check(event, chat_id)

    @dp.message_created(Command('send_test'))
    async def send_test_command(event: MessageCreated):
        if not await require_admin(event):
            return
        args = command_args(event)
        parts = args.split(maxsplit=1)
        if len(parts) < 2:
            await event.message.answer("Укажите chat_id и текст: /send_test -74214245620313 тест")
            return

        try:
            chat_id = int(parts[0])
        except ValueError:
            await event.message.answer("chat_id должен быть числом.")
            return

        text = parts[1]
        try:
            await event.bot.send_message(chat_id=chat_id, text=text)
            await event.message.answer(f"Тестовое сообщение отправлено в {chat_id}.")
        except Exception as exc:
            await event.message.answer(f"Ошибка тестовой отправки в {chat_id}: {exc}")

    @dp.message_created(Command('badwords_count'))
    async def badwords_count_command(event: MessageCreated):
        if not await require_admin(event):
            return
        from services.bad_words import HAS_MORPH
        morph_info = ""
        if HAS_MORPH:
            morph_count = len(BAD_WORDS_DETECTOR.lemma_forms)
            morph_info = f"\nСлов со словоформами: {morph_count}"
        else:
            morph_info = "\n⚠️ pymorphy2 не установлен"

        await event.message.answer(
            f"Загружено запрещённых слов: {len(BAD_WORDS)}\n"
            f"Файл: {BAD_WORDS_PATH}{morph_info}"
        )

    @dp.message_created(Command('badwords_reload'))
    async def badwords_reload_command(event: MessageCreated):
        if not await require_admin(event):
            return
        count = reload_bad_words()
        await event.message.answer(f"Список перечитан. Слов загружено: {count}")

    @dp.message_created(Command('badwords_add'))
    async def badwords_add_command(event: MessageCreated):
        if not await require_admin(event):
            return
        word = command_args(event)
        if not word:
            await event.message.answer("Укажите слово: /badwords_add слово")
            return

        was_added = add_bad_word(word)
        await event.message.answer(
            "Слово добавлено." if was_added else "Такое слово уже есть в списке."
        )

    @dp.message_created(Command('badwords_remove'))
    async def badwords_remove_command(event: MessageCreated):
        if not await require_admin(event):
            return
        word = command_args(event)
        if not word:
            await event.message.answer("Укажите слово: /badwords_remove слово")
            return

        was_removed = remove_bad_word(word)
        await event.message.answer(
            "Слово удалено." if was_removed else "Такого слова нет в списке."
        )

    @dp.message_created(Command('badwords_test'))
    async def badwords_test_command(event: MessageCreated):
        if not await require_admin(event):
            return
        text = command_args(event)
        if not text:
            await event.message.answer("Укажите текст: /badwords_test текст")
            return

        result = BAD_WORDS_DETECTOR.find(text)
        if result:
            await event.message.answer(
                f"Сработает фильтр.\n"
                f"Слово: {result.word}\n"
                f"Способ обнаружения: {result.source}"
            )
        else:
            await event.message.answer("Фильтр не сработает.")

    @dp.message_created(Command('badwords_morph'))
    async def badwords_morph_command(event: MessageCreated):
        if not await require_admin(event):
            return
        from services.bad_words import HAS_MORPH
        if not HAS_MORPH:
            await event.message.answer(
                "Морфологический анализ НЕ активирован.\n\n"
                "Для активации:\n"
                "1. pip install pymorphy2\n"
                "2. Перезапустите бота\n\n"
                "Без pymorphy2 бот работает в режиме:\n"
                "- Юникод-нормализация\n"
                "- Подмена букв (leet-speak)\n"
                "- Регистронезависимость\n\n"
                "С pymorphy2 добавляется:\n"
                "- Отлов словоформ (склонения, спряжения)\n"
                "- Анализ лемм (корневых форм)"
            )
            return

        morph_count = len(BAD_WORDS_DETECTOR.lemma_forms)
        total_words = len(BAD_WORDS_DETECTOR.words)
        await event.message.answer(
            f"Морфологический анализ: активирован ✅\n\n"
            f"Слов в списке: {total_words}\n"
            f"Слов со сгенерированными формами: {morph_count}\n"
            f"Файл: {BAD_WORDS_PATH}\n\n"
            f"Детектор обнаруживает:\n"
            f"- Точные совпадения (regex)\n"
            f"- Compact-совпадения (без спецсимволов)\n"
            f"- Морфологические словоформы (pymorphy2)"
        )

    @dp.message_created(Command('moderation_logs'))
    async def moderation_logs_command(event: MessageCreated):
        if not await require_admin(event):
            return
        rows = db.get_recent_moderation_logs(10)
        if not rows:
            await event.message.answer("Журнал модерации пуст.")
            return

        lines = ["Последние записи модерации:"]
        for row in rows:
            status = "удалено" if row["deleted"] else "ошибка удаления"
            lines.append(
                f"- {row['created_at']} | chat {row['chat_id']} | "
                f"user {row['user_id']} | {status} | слово: {row['matched_word']}"
            )

        await event.message.answer("\n".join(lines))

    @dp.message_created(Command('activity_rating'))
    async def activity_rating_command(event: MessageCreated):
        if not await require_admin(event):
            return
        try:
            since, period_label = parse_report_period(command_args(event))
        except ValueError:
            await event.message.answer(
                "Период: /activity_rating day|week|month|quarter|year"
            )
            return

        rows = db.get_activity_rating(since=since, limit=10)
        if not rows:
            await event.message.answer("За выбранный период активности не найдено.")
            return

        total_messages = db.count_activity_messages(since=since)
        lines = [
            f"Рейтинг активности за {period_label}:",
            f"Всего сообщений: {total_messages}",
        ]
        for index, row in enumerate(rows, start=1):
            title = row["title"] or "Без названия"
            lines.append(
                f"{index}. {title} ({row['chat_id']}): {row['messages_count']} сообщений"
            )
        await event.message.answer("\n".join(lines))

    @dp.message_created(Command('critical_summary'))
    async def critical_summary_command(event: MessageCreated):
        if not await require_admin(event):
            return
        try:
            since, period_label = parse_report_period(command_args(event))
        except ValueError:
            await event.message.answer(
                "Период: /critical_summary day|week|month|quarter|year"
            )
            return

        rows = db.get_critical_summary(since=since, limit=10)
        if not rows:
            await event.message.answer("За выбранный период критических ситуаций не найдено.")
            return

        lines = [f"Критические ситуации за {period_label}:"]
        for index, row in enumerate(rows, start=1):
            title = row["title"] or "Без названия"
            lines.append(
                f"{index}. {title} ({row['chat_id']}), "
                f"{row['matched_keyword']}: {row['events_count']}"
            )

        recent = db.get_recent_critical_events(since=since, limit=5)
        if recent:
            lines.append("\nПоследние события:")
            for item in recent:
                title = item["title"] or "Без названия"
                text_preview = (item["text"] or "").replace("\n", " ")[:120]
                lines.append(
                    f"- {item['created_at']} | {title} | "
                    f"{item['matched_keyword']} | {text_preview}"
                )
        await event.message.answer("\n".join(lines))

    @dp.message_created(Command('critical_keywords'))
    async def critical_keywords_command(event: MessageCreated):
        if not await require_admin(event):
            return
        if not CRITICAL_KEYWORDS:
            await event.message.answer("Список критических ключевых слов пуст.")
            return

        await event.message.answer(
            "Критические ключевые слова:\n" + "\n".join(sorted(CRITICAL_KEYWORDS))
        )

    @dp.message_created(Command('critical_add'))
    async def critical_add_command(event: MessageCreated):
        if not await require_admin(event):
            return
        keyword = command_args(event)
        if not keyword:
            await event.message.answer("Формат: /critical_add течет")
            return

        was_added = add_critical_keyword(keyword)
        await event.message.answer(
            "Ключевое слово добавлено."
            if was_added
            else "Такое ключевое слово уже есть."
        )

    @dp.message_created(Command('critical_remove'))
    async def critical_remove_command(event: MessageCreated):
        if not await require_admin(event):
            return
        keyword = command_args(event)
        if not keyword:
            await event.message.answer("Формат: /critical_remove течет")
            return

        was_removed = remove_critical_keyword(keyword)
        await event.message.answer(
            "Ключевое слово удалено."
            if was_removed
            else "Такого ключевого слова нет."
        )

    @dp.message_created(Command('critical_reload'))
    async def critical_reload_command(event: MessageCreated):
        if not await require_admin(event):
            return
        count = reload_critical_keywords()
        await event.message.answer(f"Критические ключевые слова перечитаны. Загружено: {count}")

    @dp.message_created(Command('publication_add'))
    async def publication_add_command(event: MessageCreated):
        if not await require_admin(event):
            return
        parts = command_args(event).split(maxsplit=2)
        if len(parts) < 2 or parts[0] not in {"uk", "rso", "auto"}:
            await event.message.answer("Формат: /publication_add uk|rso https://... название")
            return

        source_type = parts[0]
        url = parts[1]
        title = parts[2] if len(parts) > 2 else None
        if not extract_urls(url):
            await event.message.answer("Не вижу корректную ссылку http/https.")
            return

        if db.save_publication_link(
            publication_url=url,
            source_type=source_type,
            title=title,
        ):
            await event.message.answer("Ссылка на публикацию сохранена.")
        else:
            await event.message.answer("Не удалось сохранить ссылку.")

    @dp.message_created(Command('publication_links'))
    async def publication_links_command(event: MessageCreated):
        if not await require_admin(event):
            return
        try:
            since, period_label = parse_report_period(command_args(event))
        except ValueError:
            await event.message.answer(
                "Период: /publication_links day|week|month|quarter|year"
            )
            return

        rows = db.get_publication_links(since=since, limit=20)
        if not rows:
            await event.message.answer("За выбранный период ссылок на публикации не найдено.")
            return

        lines = [f"Ссылки на публикации за {period_label}:"]
        for row in rows:
            title = f" | {row['title']}" if row["title"] else ""
            lines.append(
                f"- {row['created_at']} | {row['source_type']} | "
                f"{row['publication_url']}{title}"
            )
        await event.message.answer("\n".join(lines))

    async def send_to_selected_chats(
        event: MessageCreated,
        chat_ids: list[int],
        text_for_send: str,
        target_description: str,
    ) -> None:
        if not chat_ids:
            await event.message.answer(f"Не найдено активных чатов: {target_description}")
            return

        await event.message.answer(
            f"Старт рассылки: {target_description}. Получателей: {len(chat_ids)}"
        )
        report = await broadcast_to_chat_ids(
            bot=event.bot,
            chat_ids=chat_ids,
            text=text_for_send,
            attachments=[],
            rights_checker=is_admin,
            delay_seconds=0.2,
        )
        await _send_broadcast_report(event, report)

    @dp.message_created(Command('send_area'))
    async def send_area_command(event: MessageCreated):
        if not await require_admin(event):
            return
        args = command_args(event)
        if "|" in args:
            area, text_for_send = [part.strip() for part in args.split("|", 1)]
        else:
            parts = args.split(maxsplit=1)
            if len(parts) < 2:
                await event.message.answer("Формат: /send_area Томская область | текст рассылки")
                return
            area, text_for_send = parts

        if not area or not text_for_send:
            await event.message.answer("Формат: /send_area Томская область | текст рассылки")
            return

        chat_ids = db.get_chat_ids_by_area(area)
        await send_to_selected_chats(
            event,
            chat_ids,
            text_for_send,
            target_description=f"область {area}",
        )

    @dp.message_created(Command('send_district'))
    async def send_district_command(event: MessageCreated):
        if not await require_admin(event):
            return
        parts = [part.strip() for part in command_args(event).split("|", 2)]
        if len(parts) < 3 or not all(parts):
            await event.message.answer(
                "Формат: /send_district Томская область | Центральный район | текст"
            )
            return

        area, district, text_for_send = parts
        chat_ids = db.get_chat_ids_by_area(area=area, district=district)
        await send_to_selected_chats(
            event,
            chat_ids,
            text_for_send,
            target_description=f"область {area}, район {district}",
        )

    @dp.message_created(Command('send_address'))
    async def send_address_command(event: MessageCreated):
        if not await require_admin(event):
            return
        parts = [part.strip() for part in command_args(event).split("|", 1)]
        if len(parts) < 2 or not all(parts):
            await event.message.answer("Формат: /send_address ул. Ленина, 1 | текст")
            return

        address, text_for_send = parts
        chat_ids = db.get_chat_ids_by_address(address)
        await send_to_selected_chats(
            event,
            chat_ids=chat_ids,
            text_for_send=text_for_send,
            target_description=f"адрес {address}",
        )

    @dp.message_created(Command('send_list'))
    async def send_list_command(event: MessageCreated):
        if not await require_admin(event):
            return
        text_for_send = command_args(event)
        if not text_for_send:
            await event.message.answer("Формат: /send_list текст рассылки")
            return

        excel_path = Path(__file__).resolve().parents[1] / "broadcast_targets.xlsx"
        try:
            chat_ids = db.load_broadcast_targets_from_excel(str(excel_path))
        except Exception as exc:
            await event.message.answer(
                "Не удалось загрузить broadcast_targets.xlsx.\n"
                "Файл должен содержать колонку chat_id.\n"
                f"Ошибка: {exc}"
            )
            return

        await send_to_selected_chats(
            event,
            chat_ids=chat_ids,
            text_for_send=text_for_send,
            target_description="список broadcast_targets.xlsx",
        )

    @dp.message_created(Command('send_from_excel'))
    async def send_from_excel_command(event: MessageCreated):
        if not await require_admin(event):
            return
        args = command_args(event)
        parts = args.split(maxsplit=1)
        if len(parts) < 2:
            await event.message.answer(
                "Формат: /send_from_excel файл.xlsx текст рассылки\n\n"
                "Excel может содержать колонки:\n"
                "- chat_id — прямая рассылка по ID\n"
                "- адрес / address — поиск по адресам\n"
                "- область / area — поиск по области\n"
                "- район / district — поиск по району\n"
                "- ук / management_company — поиск по УК\n"
                "- рсо / resource_org — поиск по РСО\n\n"
                "Примеры:\n"
                "/send_from_excel targets.xlsx Важное сообщение\n"
                "/send_from_excel addresses.xlsx Текст рассылки"
            )
            return

        file_name = parts[0].strip()
        text_for_send = parts[1]

        excel_path = Path(__file__).resolve().parents[1] / file_name
        if not excel_path.exists():
            await event.message.answer(f"Файл {file_name} не найден в корне проекта.")
            return

        try:
            import pandas as pd
            df = pd.read_excel(str(excel_path))
            chat_ids = db.resolve_chat_ids_from_dataframe(df)
        except Exception as exc:
            await event.message.answer(
                f"Ошибка чтения файла {file_name}:\n{exc}"
            )
            return

        col_info = ", ".join(df.columns.tolist())
        await send_to_selected_chats(
            event,
            chat_ids=chat_ids,
            text_for_send=text_for_send,
            target_description=f"файл {file_name} (колонки: {col_info})",
        )

    @dp.message_created(Command('schedule_post'))
    async def schedule_post_command(event: MessageCreated):
        if not await require_admin(event):
            return
        args = command_args(event)
        try:
            target_type, publish_at, text, target_filter = parse_schedule_command(args)
        except ValueError:
            await event.message.answer(
                "Формат:\n"
                "/schedule_post chats 2026-06-08 09:30 текст\n"
                "/schedule_post channels 2026-06-08 09:30 текст\n"
                "/schedule_post all 2026-06-08 09:30 текст\n"
                "/schedule_post area:Центральный 2026-06-08 09:30 текст"
            )
            return

        sender = getattr(event.message, "sender", None)
        post_id = db.create_scheduled_post(
            target_type=target_type,
            target_filter=target_filter,
            publish_at=publish_at,
            text=text,
            attachments=[],
            created_by=getattr(sender, "user_id", None),
        )
        if not post_id:
            await event.message.answer("Не удалось создать отложенную публикацию.")
            return

        await event.message.answer(
            "Отложенная публикация создана:\n"
            f"id: {post_id}\n"
            f"цель: {target_type}\n"
            f"дата: {publish_at:%Y-%m-%d %H:%M}"
        )

    @dp.message_created(Command('scheduled_posts'))
    async def scheduled_posts_command(event: MessageCreated):
        if not await require_admin(event):
            return
        rows = db.get_recent_scheduled_posts(limit=10)
        if not rows:
            await event.message.answer("Отложенных публикаций пока нет.")
            return

        lines = ["Последние отложенные публикации:"]
        for row in rows:
            target = row["target_type"]
            if row["target_filter"]:
                target += f" {row['target_filter']}"
            error = f", ошибка: {row['error']}" if row["error"] else ""
            lines.append(
                f"#{row['id']} {target}, "
                f"{row['publish_at']:%Y-%m-%d %H:%M}, "
                f"{row['status']}{error}"
            )
        await event.message.answer("\n".join(lines))

    @dp.message_created(Command('cancel_scheduled_post'))
    async def cancel_scheduled_post_command(event: MessageCreated):
        if not await require_admin(event):
            return
        try:
            post_id = int(command_args(event))
        except ValueError:
            await event.message.answer("Формат: /cancel_scheduled_post 123")
            return

        if db.cancel_scheduled_post(post_id):
            await event.message.answer(f"Отложенная публикация #{post_id} отменена.")
        else:
            await event.message.answer(
                f"Не удалось отменить публикацию #{post_id}. "
                "Она не найдена или уже обработана."
            )

    @dp.message_created(Command('bot_access_report'))
    async def bot_access_report_command(event: MessageCreated):
        if not await require_admin(event):
            return
        chats = db.get_loaded_chats()
        if not chats:
            await event.message.answer("Список чатов пуст. Сначала загрузите /load_chats.")
            return

        await event.message.answer(f"Проверяю доступ бота в {len(chats)} чатах...")
        report = await audit_bot_access(event.bot, chats)

        lines = [
            "Отчет по доступу бота:",
            f"- бот админ: {len(report.admin)}",
            f"- бот есть, но не админ: {len(report.member_without_admin)}",
            f"- бот не добавлен: {len(report.not_added)}",
            f"- ошибок проверки: {len(report.errors)}",
        ]

        if report.member_without_admin:
            lines.append("\nНужно выдать админку:")
            for chat in report.member_without_admin[:10]:
                lines.append(f"- {chat['title'] or chat['chat_id']} | {chat.get('chat_link') or ''}")

        if report.not_added:
            lines.append("\nНужно добавить бота:")
            for chat in report.not_added[:10]:
                lines.append(f"- {chat['title'] or chat['chat_id']} | {chat.get('chat_link') or ''}")

        if report.errors:
            lines.append("\nОшибки проверки:")
            for chat in report.errors[:5]:
                lines.append(f"- {chat['chat_id']}: {chat['error']}")

        await event.message.answer("\n".join(lines))

    #<-----------Обработчик нажатия кнопки "Загрузка чатов и каналов"------------->

    async def get_all_chats_and_channels(event: MessageCreated):
        # Шаг 1: Проверяем, состоит ли бот в этих чатах
        chat_ids = db.get_chat_ids()
        num_chats = len(chat_ids)

        # Оценка времени выполнения (0.2 с на чат + накладные расходы)
        estimated_time = num_chats * 0.2 + 2  # +2 с на инициализацию и завершение
        estimated_minutes = int(estimated_time // 60)
        estimated_seconds = int(estimated_time % 60)

        msg = await event.message.answer(
        f"Запущен процесс подсчёта чатов с ботом.\n"
        f"Обрабатывается {num_chats} чатов.\n"
        f"Ориентировочное время выполнения: {estimated_minutes} мин {estimated_seconds} сек.\n"
        f"Дождитесь результата. Новые действия пока не выбирайте.\n"
        )
        
        start_time = time.time()  # Замер начала выполнения

        # Шаг 2: Проверка прав и сбор данных
        progress_message = None  # Храним ID сообщения о прогрессе
        processed_count = 0

        for chat_id in chat_ids:
            processed_count += 1
            # Обновляем прогресс каждые 100 чатов
            if processed_count % 100 == 0:
                progress = (processed_count / num_chats) * 100
                progress_text = (
                    f"Прогресс: обработано {processed_count} из {num_chats} чатов ({progress:.1f}%)"
                )

                if progress_message is None:
                    # Первое сообщение
                    progress_message = await event.message.answer(progress_text)
                else:
                    # Редактируем существующее сообщение
                    message_id = progress_message.message.body.mid
                    await event.bot.edit_message(
                        message_id=message_id,
                        text=progress_text
                        )
            try:
                has_rights = await is_admin(event.bot, chat_id)
                if not has_rights:
                    logger.warning(f"Нет админ‑прав в канале {chat_id}. Пропускаем.")
                    await event.message.answer(
                        f"⚠️ Нет прав администратора в канале {chat_id}. Пересылка отменена."
                    )
                    continue
                chat = await event.bot.get_chat_by_id(chat_id)
                users_count = chat.participants_count
                chat_type = chat.type
                db.users_count_in_chat(chat_id, users_count, chat_type)                 
            except Exception as e:
                logger.error(f"Ошибка при проверке чата {chat_id}: {e}")
                continue
            
            await asyncio.sleep(0.2)

        end_time = time.time()  # Замер окончания выполнения
        actual_time = end_time - start_time
        actual_timedelta = timedelta(seconds=actual_time)

        less_20 = db.get_chats_with_users_less_than_20()
        between_20_40 = db.get_chats_with_users_20_to_40()
        more_40 = db.get_chats_with_users_more_than_40()
        chats_count = db.count_chats()
        channels_count = db.count_channels()
        count_chats_with_bot = db.count_chats_with_bot()
        await event.message.answer(
        f"✅ Обработка завершена!\n"
        f"Всего загружено в базу данных:\n"
        f"- {chats_count} чата\n"
        f"- Чатов с ботом: {count_chats_with_bot} ед.\n Из них: \n"
        f" - <20 пользователей: {less_20}\n"
        f" - 20–39 пользователей: {between_20_40}\n"
        f" - ≥40 пользователей: {more_40}\n"
        f"- Каналов с ботом: {channels_count} ед.\n\n"
        f"🕒 Время выполнения: {actual_timedelta}\n"
        f"📊 Обработано: {processed_count} чатов"
        )
        await event.message.answer("Для возврата в меню введите /start")

    #<-----------Обработчик нажатия кнопки "Отправить пост в каналы"------------->


    async def start_send_message_to_channels_flow(event: MessageCallback, context: MemoryContext):
        await start_broadcast_draft(event, context, ComplaintForm.channels_text)

    # Шаг 1: Получаем Текст
    @dp.message_created(F.message.body.text, ComplaintForm.channels_text)
    async def get_text(event: MessageCreated, context: MemoryContext):
        await save_broadcast_text(
            event,
            context,
            text_key="channels_text",
            attachments_state=ComplaintForm.channels_attachments,
        )
    
    # Шаг 2: Получаем вложения (фото)
    @dp.message_created(F.message.body.attachments, ComplaintForm.channels_attachments)
    async def get_attachments(event: MessageCreated, context: MemoryContext):
        await save_broadcast_attachments(event, context, "channels_attachments")
        await finalize_send_message_to_channels(event, context)

    # Шаг 6: Пропуск фото
    @dp.message_created(Command('skip'), ComplaintForm.channels_attachments)
    async def skip_attachments(event: MessageCreated, context: MemoryContext):
        await finalize_send_message_to_channels(event, context)

    # Финальная обработка обращения
    async def finalize_send_message_to_channels(event: MessageCreated, context: MemoryContext):
        await finalize_broadcast_flow(
            event=event,
            context=context,
            db=db,
            require_admin=require_admin,
            send_broadcast_report=_send_broadcast_report,
            text_key="channels_text",
            attachments_key="channels_attachments",
            targets=[
                ("channels", lambda: db.get_chat_ids_by_title_no_keyword("Министерство")),
            ],
        )
        return



    #<-----------Обработчик нажатия кнопки "Отправить пост в чаты"------------->

    async def start_send_message_to_chats_flow(event: MessageCallback, context: MemoryContext):
        await start_broadcast_draft(event, context, ComplaintForm.chats_text)

    # Шаг 1: Получаем Текст
    @dp.message_created(F.message.body.text, ComplaintForm.chats_text)
    async def get_text_for_chats(event: MessageCreated, context: MemoryContext):
        await save_broadcast_text(
            event,
            context,
            text_key="chats_text",
            attachments_state=ComplaintForm.chats_attachments,
        )
    
    # Шаг 2: Получаем вложения (фото)
    @dp.message_created(F.message.body.attachments, ComplaintForm.chats_attachments)
    async def get_attachments_for_chats(event: MessageCreated, context: MemoryContext):
        await save_broadcast_attachments(event, context, "chats_attachments")
        await finalize_send_message_to_chats(event, context)

    # Шаг 6: Пропуск фото
    @dp.message_created(Command('skip'), ComplaintForm.chats_attachments)
    async def skip_attachments_for_chats(event: MessageCreated, context: MemoryContext):
        await finalize_send_message_to_chats(event, context)

    # Финальная обработка обращения
    async def finalize_send_message_to_chats(event: MessageCreated, context: MemoryContext):
        await finalize_broadcast_flow(
            event=event,
            context=context,
            db=db,
            require_admin=require_admin,
            send_broadcast_report=_send_broadcast_report,
            text_key="chats_text",
            attachments_key="chats_attachments",
            targets=[
                ("chats", db.get_chat_ids),
            ],
        )
        return


    

    #<-----------Обработчик нажатия кнопки "Отправить пост везде"------------->

    async def start_send_message_all_flow(event: MessageCallback, context: MemoryContext):
        await start_broadcast_draft(event, context, ComplaintForm.all_text)

    # Шаг 1: Получаем Текст
    @dp.message_created(F.message.body.text, ComplaintForm.all_text)
    async def get_text_to_all(event: MessageCreated, context: MemoryContext):
        await save_broadcast_text(
            event,
            context,
            text_key="all_text",
            attachments_state=ComplaintForm.all_attachments,
        )
    
    # Шаг 2: Получаем вложения (фото)
    @dp.message_created(F.message.body.attachments, ComplaintForm.all_attachments)
    async def get_attachments_for_all(event: MessageCreated, context: MemoryContext):
        await save_broadcast_attachments(event, context, "all_attachments")
        await finalize_send_message_to_all(event, context)

    # Шаг 6: Пропуск фото
    @dp.message_created(Command('skip'), ComplaintForm.all_attachments)
    async def skip_attachments_for_all(event: MessageCreated, context: MemoryContext):
        await finalize_send_message_to_all(event, context)

    # Финальная обработка обращения
    async def finalize_send_message_to_all(event: MessageCreated, context: MemoryContext):
        await finalize_broadcast_flow(
            event=event,
            context=context,
            db=db,
            require_admin=require_admin,
            send_broadcast_report=_send_broadcast_report,
            text_key="all_text",
            attachments_key="all_attachments",
            targets=[
                ("chats", db.get_chat_ids),
                ("channels", lambda: db.get_chat_ids_by_title_no_keyword("Министерство")),
            ],
        )
        return

    #<-----------Обработчик нажатия кнопки "Выгрузка данных"-------------->

    async def send_bd_to_email(event: MessageCreated):
        export_and_send()
        await event.message.answer('Выгрузка данных направлена на почту')
        file_path = "database_report.xlsx"
        media = InputMedia(path=file_path)
        from_user = getattr(event, "from_user", None) or getattr(event.message, "sender", None)
        user_id = getattr(from_user, "user_id", None)
        await event.bot.send_message(
                        user_id=user_id,
                        attachments=[media]
                    )
        await event.message.answer("Для возврата в меню введите /start")


    #<-----------Обработчик нажатия кнопки "Загрузка списка пользователей"-------------->

    async def get_users_list_to_bd(event: MessageCreated):
        """ Получаем список пользователей только из каналов """
        chat_ids = db.get_chat_ids_by_title_no_keyword("Министерство")
        await save_chat_members_in_channels(
            bot=event.bot,
            chat_ids=chat_ids
        )
        await event.message.answer('Загрузка списка пользователей в БД завершена.')
        await event.message.answer("Для возврата в меню введите /start")


    #<-----------Обработчик нажатия кнопки "Добавление пользователей в каналы"-------------->

    async def add_users_to_channels(event: MessageCreated):
        await add_users_to_targets(
            event=event,
            require_admin=require_admin,
            user_ids=Config.LIST_TO_ADD_TO_CHANNELS,
            targets=[
                ("channels", lambda: db.get_chat_ids_by_title_no_keyword("Министерство")),
            ],
        )
        return


    
    #<-----------Обработчик нажатия кнопки "Добавление пользователей в чаты"-------------->

    async def add_users_to_chats(event: MessageCreated):
        await add_users_to_targets(
            event=event,
            require_admin=require_admin,
            user_ids=Config.LIST_TO_ADD_TO_CHATS,
            targets=[
                ("chats", db.get_chat_ids),
            ],
        )
        return



    #<-----------Обработчик нажатия кнопки "Добавление пользователей везде"-------------->

    async def add_users_to_all_places(event: MessageCreated):
        await add_users_to_targets(
            event=event,
            require_admin=require_admin,
            user_ids=Config.LIST_TO_ADD_TO_ALL,
            targets=[
                ("chats", db.get_chat_ids),
                ("channels", lambda: db.get_chat_ids_by_title_no_keyword("Министерство")),
            ],
        )
        return


    # Проверяем работу бота написание слова test в чате с ботом
    @dp.message_created(F.message.body.text == 'test')
    async def test(event: MessageCreated):
        bot_chat = event.message.recipient.chat_type
        if bot_chat != 'dialog':
            logger.info(f"Обращение не в личке: bot_chat={bot_chat}")
            return

        print(event.chat.chat_id)

        await event.message.answer('Бот готов к работе!')

    
    @dp.message_created()
    async def moderate_message(event: MessageCreated):
        """
        Обработчик сообщений для модерации.

        Удаляет сообщения, содержащие запрещённые слова.
        """
        # Пропускаем сообщения без текста (фото, видео и т. д.)
        if not event.message.body or not event.message.body.text:
            return

        text = event.message.body.text
        sender = getattr(event.message, "sender", None)
        chat_id = event.chat.chat_id
        user_id = getattr(sender, "user_id", None)
        message_id = getattr(event.message.body, "mid", None)

        # === МОДЕРАЦИЯ: работает в ЛЮБОМ чате, где есть бот ===
        matched = BAD_WORDS_DETECTOR.find(text)
        if matched:
            user_name = getattr(sender, "first_name", None)
            user_surname = getattr(sender, "last_name", None)
            deleted = await delete_message_safely(event.bot, chat_id, message_id)
            db.save_moderation_log(
                chat_id=chat_id,
                user_id=user_id,
                user_name=user_name,
                user_surname=user_surname,
                text=text,
                matched_word=matched.word,
                deleted=deleted,
            )
            if deleted:
                try:
                    await event.message.answer(
                        f"❌ Сообщение пользователя {user_name} {user_surname} удалено: содержит запрещённый контент."
                    )
                except Exception as e:
                    logger.error(f"Ошибка отправки уведомления: {e}")

        # === Автосбор ссылок только из каналов/чатов УК и РСО ===
        source_info = db.get_known_source_info(chat_id)
        if source_info and source_info["source_type"] in ("uk", "rso"):
            for url in extract_urls(text):
                db.save_publication_link(
                    publication_url=url,
                    chat_id=chat_id,
                    source_type=source_info["source_type"],
                    title=source_info["title"],
                )

        if not db.is_monitored_chat(chat_id):
            return

        db.save_chat_activity(
            chat_id=chat_id,
            user_id=user_id,
            message_id=message_id,
            text=text,
        )

        critical_match = CRITICAL_DETECTOR.find(text)
        if critical_match:
            db.save_critical_event(
                chat_id=chat_id,
                user_id=user_id,
                text=text,
                matched_keyword=critical_match.word,
            )


    #Загружаем чаты в базу данных из excel файла
    @dp.message_created(Command('load_chats'))
    async def load_chats(event: MessageCreated):
        if not await require_admin(event):
            return
        excel_path = Path(__file__).resolve().parents[1] / "chats_list.xlsx"
        db.load_chats_from_excel(str(excel_path))

        await event.message.answer("Чаты успешно загружены в Базу данных")

    @dp.message_created(Command('load_addresses'))
    async def load_addresses(event: MessageCreated):
        if not await require_admin(event):
            return
        excel_path = Path(__file__).resolve().parents[1] / "addresses_list.xlsx"
        result = db.load_chat_addresses_from_excel(str(excel_path))
        await event.message.answer(
            "Адреса успешно загружены в Базу данных:\n"
            f"добавлено: {result['added']}\n"
            f"обновлено: {result['updated']}"
        )

    setup_promote_bot_handlers(dp, db, require_admin)

    # === STATE-ОБРАБОТЧИКИ: Рассылка по области ===
    @dp.message_created(BroadcastAreaState.waiting_for_area)
    async def bc_area_get_area(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        area = event.message.body.text.strip()
        await context.update_data(bc_area=area)
        await context.set_state(BroadcastAreaState.waiting_for_text)
        await event.message.answer(f"Область: {area}\nВведите текст рассылки:")

    @dp.message_created(BroadcastAreaState.waiting_for_text)
    async def bc_area_get_text(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        data = await context.get_data()
        area = data.get("bc_area", "")
        text_for_send = event.message.body.text
        await context.clear()
        chat_ids = db.get_chat_ids_by_area(area)
        await send_to_selected_chats(event, chat_ids, text_for_send, f"область {area}")

    # === STATE-ОБРАБОТЧИКИ: Рассылка по району ===
    @dp.message_created(BroadcastDistrictState.waiting_for_district)
    async def bc_district_get_district(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        district = event.message.body.text.strip()
        await context.update_data(bc_district=district)
        await context.set_state(BroadcastDistrictState.waiting_for_text)
        await event.message.answer(f"Район: {district}\nВведите текст рассылки:")

    @dp.message_created(BroadcastDistrictState.waiting_for_text)
    async def bc_district_get_text(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        data = await context.get_data()
        district = data.get("bc_district", "")
        text_for_send = event.message.body.text
        await context.clear()
        chat_ids = db.get_chat_ids_by_area(district=district)
        await send_to_selected_chats(event, chat_ids, text_for_send, f"район {district}")

    # === STATE-ОБРАБОТЧИКИ: Рассылка по адресу ===
    @dp.message_created(BroadcastAddressState.waiting_for_address)
    async def bc_address_get_address(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        address = event.message.body.text.strip()
        await context.update_data(bc_address=address)
        await context.set_state(BroadcastAddressState.waiting_for_text)
        await event.message.answer(f"Адрес: {address}\nВведите текст рассылки:")

    @dp.message_created(BroadcastAddressState.waiting_for_text)
    async def bc_address_get_text(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        data = await context.get_data()
        address = data.get("bc_address", "")
        text_for_send = event.message.body.text
        await context.clear()
        chat_ids = db.get_chat_ids_by_address(address)
        await send_to_selected_chats(event, chat_ids, text_for_send, f"адрес {address}")

    # === STATE-ОБРАБОТЧИКИ: Рассылка по списку (chat_id) ===
    @dp.message_created(BroadcastListState.waiting_for_text)
    async def bc_list_get_text(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        text_for_send = event.message.body.text
        await context.clear()
        excel_path = Path(__file__).resolve().parents[1] / "broadcast_targets.xlsx"
        try:
            chat_ids = db.load_broadcast_targets_from_excel(str(excel_path))
        except Exception as exc:
            await event.message.answer(f"Ошибка загрузки broadcast_targets.xlsx:\n{exc}")
            return
        await send_to_selected_chats(event, chat_ids, text_for_send, "список broadcast_targets.xlsx")

    # === STATE-ОБРАБОТЧИКИ: Рассылка из Excel файла ===
    @dp.message_created(BroadcastExcelState.waiting_for_filename)
    async def bc_excel_get_filename(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        file_name = event.message.body.text.strip()
        excel_path = Path(__file__).resolve().parents[1] / file_name
        if not excel_path.exists():
            await event.message.answer(f"Файл {file_name} не найден. Введите другое имя или /cancel:")
            return
        await context.update_data(bc_excel_file=file_name)
        await context.set_state(BroadcastExcelState.waiting_for_text)
        await event.message.answer(f"Файл: {file_name}\nВведите текст рассылки:")

    @dp.message_created(BroadcastExcelState.waiting_for_text)
    async def bc_excel_get_text(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        data = await context.get_data()
        file_name = data.get("bc_excel_file", "")
        text_for_send = event.message.body.text
        await context.clear()
        excel_path = Path(__file__).resolve().parents[1] / file_name
        try:
            import pandas as pd
            df = pd.read_excel(str(excel_path))
            chat_ids = db.resolve_chat_ids_from_dataframe(df)
        except Exception as exc:
            await event.message.answer(f"Ошибка чтения {file_name}:\n{exc}")
            return
        col_info = ", ".join(df.columns.tolist())
        await send_to_selected_chats(event, chat_ids, text_for_send, f"файл {file_name} (колонки: {col_info})")

    # === STATE-ОБРАБОТЧИКИ: Тест в чат ===
    @dp.message_created(BroadcastTestState.waiting_for_chat_id)
    async def bc_test_get_chat_id(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        try:
            chat_id = int(event.message.body.text.strip())
        except ValueError:
            await event.message.answer("chat_id должен быть числом. Попробуйте ещё раз или /cancel:")
            return
        await context.update_data(bc_test_chat_id=chat_id)
        await context.set_state(BroadcastTestState.waiting_for_text)
        await event.message.answer(f"Чат: {chat_id}\nВведите текст сообщения:")

    @dp.message_created(BroadcastTestState.waiting_for_text)
    async def bc_test_get_text(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        data = await context.get_data()
        chat_id = data.get("bc_test_chat_id")
        text = event.message.body.text
        await context.clear()
        try:
            await event.bot.send_message(chat_id=chat_id, text=text)
            await event.message.answer(f"Тестовое сообщение отправлено в {chat_id}.")
        except Exception as exc:
            await event.message.answer(f"Ошибка отправки в {chat_id}: {exc}")

    # === STATE-ОБРАБОТЧИКИ: Планировщик (без района) ===
    @dp.message_created(ScheduleState.waiting_for_datetime)
    async def sched_get_datetime(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        try:
            publish_at = datetime.strptime(event.message.body.text.strip(), "%Y-%m-%d %H:%M")
        except ValueError:
            await event.message.answer("Неверный формат. Используйте yyyy-mm-dd hh:mm или /cancel:")
            return
        await context.update_data(sched_publish_at=event.message.body.text.strip())
        await context.set_state(ScheduleState.waiting_for_text)
        await event.message.answer("Введите текст поста:")

    @dp.message_created(ScheduleState.waiting_for_text)
    async def sched_get_text(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        await context.update_data(sched_text=event.message.body.text)
        await context.set_state(ScheduleState.waiting_for_attachments)
        await event.message.answer(
            "Приложите фото/видео (если есть).\n"
            "Или отправьте /skip, чтобы пропустить этот шаг."
        )

    @dp.message_created(F.message.body.attachments, ScheduleState.waiting_for_attachments)
    async def sched_get_attachments(event: MessageCreated, context: MemoryContext):
        await save_broadcast_attachments(event, context, "sched_attachments")
        await _finalize_create_scheduled_post(event, context)

    @dp.message_created(Command('skip'), ScheduleState.waiting_for_attachments)
    async def sched_skip_attachments(event: MessageCreated, context: MemoryContext):
        await _finalize_create_scheduled_post(event, context)

    async def _finalize_create_scheduled_post(event: MessageCreated, context: MemoryContext):
        data = await context.get_data()
        target_type = data.get("sched_target_type", "chats")
        target_filter = data.get("sched_target_filter")
        publish_at_str = data.get("sched_publish_at") or data.get("sched_area_dt")
        publish_at = datetime.strptime(publish_at_str, "%Y-%m-%d %H:%M")
        text = data.get("sched_text", "")
        raw_attachments = data.get("sched_attachments", [])
        attachments = serialize_attachments(raw_attachments)
        sender = getattr(event.message, "sender", None)
        await context.clear()
        post_id = db.create_scheduled_post(
            target_type=target_type,
            target_filter=target_filter,
            publish_at=publish_at,
            text=text,
            attachments=attachments,
            created_by=getattr(sender, "user_id", None),
        )
        if post_id:
            await event.message.answer(
                f"Отложенный пост создан:\n"
                f"ID: {post_id}\n"
                f"Цель: {target_type}\n"
                f"Дата: {publish_at:%Y-%m-%d %H:%M}\n"
                f"Вложений: {len(attachments)}"
            )
        else:
            await event.message.answer("Не удалось создать отложенный пост.")

    # === STATE-ОБРАБОТЧИКИ: Планировщик (по району) ===
    @dp.message_created(ScheduleAreaState.waiting_for_area)
    async def sched_area_get_area(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        area = event.message.body.text.strip()
        await context.update_data(sched_area=area)
        await context.set_state(ScheduleAreaState.waiting_for_datetime)
        await event.message.answer(f"Район: {area}\nВведите дату и время (yyyy-mm-dd hh:mm):")

    @dp.message_created(ScheduleAreaState.waiting_for_datetime)
    async def sched_area_get_datetime(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        try:
            publish_at = datetime.strptime(event.message.body.text.strip(), "%Y-%m-%d %H:%M")
        except ValueError:
            await event.message.answer("Неверный формат. Используйте yyyy-mm-dd hh:mm или /cancel:")
            return
        await context.update_data(sched_area_dt=event.message.body.text.strip())
        await context.set_state(ScheduleAreaState.waiting_for_text)
        await event.message.answer("Введите текст поста:")

    @dp.message_created(ScheduleAreaState.waiting_for_text)
    async def sched_area_get_text(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        await context.update_data(sched_text=event.message.body.text)
        await context.set_state(ScheduleAreaState.waiting_for_attachments)
        await event.message.answer(
            "Приложите фото/видео (если есть).\n"
            "Или отправьте /skip, чтобы пропустить этот шаг."
        )

    @dp.message_created(F.message.body.attachments, ScheduleAreaState.waiting_for_attachments)
    async def sched_area_get_attachments(event: MessageCreated, context: MemoryContext):
        await save_broadcast_attachments(event, context, "sched_attachments")
        await _finalize_create_scheduled_post(event, context)

    @dp.message_created(Command('skip'), ScheduleAreaState.waiting_for_attachments)
    async def sched_area_skip_attachments(event: MessageCreated, context: MemoryContext):
        await _finalize_create_scheduled_post(event, context)

    # === STATE-ОБРАБОТЧИКИ: Отмена поста ===
    @dp.message_created(CancelScheduleState.waiting_for_id)
    async def cancel_sched_get_id(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        try:
            post_id = int(event.message.body.text.strip())
        except ValueError:
            await event.message.answer("ID должен быть числом. Попробуйте ещё раз или /cancel:")
            return
        await context.clear()
        if db.cancel_scheduled_post(post_id):
            await event.message.answer(f"Пост #{post_id} отменён.")
        else:
            await event.message.answer(f"Не удалось отменить пост #{post_id}. Он не найден или уже обработан.")

    # === STATE-ОБРАБОТЧИКИ: Критические ключевые слова ===
    @dp.message_created(CriticalAddState.waiting_for_word)
    async def critical_add_get_word(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        keyword = event.message.body.text.strip()
        await context.clear()
        was_added = add_critical_keyword(keyword)
        await event.message.answer("Ключевое слово добавлено." if was_added else "Такое ключевое слово уже есть.")

    @dp.message_created(CriticalRemoveState.waiting_for_word)
    async def critical_remove_get_word(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        keyword = event.message.body.text.strip()
        await context.clear()
        was_removed = remove_critical_keyword(keyword)
        await event.message.answer("Ключевое слово удалено." if was_removed else "Такого ключевого слова нет.")

    # === STATE-ОБРАБОТЧИКИ: Запрещённые слова ===
    @dp.message_created(BadWordsAddState.waiting_for_word)
    async def badwords_add_get_word(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        word = event.message.body.text.strip()
        await context.clear()
        was_added = add_bad_word(word)
        await event.message.answer("Слово добавлено." if was_added else "Такое слово уже есть в списке.")

    @dp.message_created(BadWordsRemoveState.waiting_for_word)
    async def badwords_remove_get_word(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        word = event.message.body.text.strip()
        await context.clear()
        was_removed = remove_bad_word(word)
        await event.message.answer("Слово удалено." if was_removed else "Такого слова нет в списке.")

    @dp.message_created(BadWordsTestState.waiting_for_text)
    async def badwords_test_get_text(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        text = event.message.body.text
        await context.clear()
        result = BAD_WORDS_DETECTOR.find(text)
        if result:
            await event.message.answer(f"Сработает фильтр.\nСлово: {result.word}\nСпособ: {result.source}")
        else:
            await event.message.answer("Фильтр не сработает.")

    # === STATE-ОБРАБОТЧИКИ: Публикации ===
    @dp.message_created(PublicationAddState.waiting_for_url)
    async def pub_add_get_url(event: MessageCreated, context: MemoryContext):
        if event.message.body.text == "/cancel":
            await context.clear()
            await event.message.answer("Отменено. /start — главное меню")
            return
        url = event.message.body.text.strip()
        if not extract_urls(url):
            await event.message.answer("Не вижу корректную ссылку http/https. Попробуйте ещё раз или /cancel:")
            return
        await context.update_data(pub_url=url)
        await context.set_state(PublicationAddState.waiting_for_title)
        await event.message.answer("Введите название публикации (или /skip чтобы пропустить):")

    @dp.message_created(PublicationAddState.waiting_for_title)
    async def pub_add_get_title(event: MessageCreated, context: MemoryContext):
        data = await context.get_data()
        url = data.get("pub_url", "")
        source_type = data.get("pub_source_type", "uk")
        title = event.message.body.text if event.message.body.text != "/skip" else None
        await context.clear()
        if db.save_publication_link(publication_url=url, source_type=source_type, title=title):
            await event.message.answer("Ссылка на публикацию сохранена.")
        else:
            await event.message.answer("Не удалось сохранить ссылку.")

