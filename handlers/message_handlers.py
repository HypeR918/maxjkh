import logging
import colorlog
import sys
import asyncio
import re
from pathlib import Path

from maxapi import Bot, Dispatcher, F
from maxapi.types.input_media import InputMedia
from maxapi.enums.parse_mode import ParseMode
from maxapi.methods.get_members_chat import GetMembersChat
from maxapi.methods.add_members_chat import AddMembersChat
from maxapi.context import StatesGroup, State, MemoryContext
from maxapi.enums.update import UpdateType
from maxapi.types import (
    CallbackButton,
    MessageCreated,
    MessageCallback,
    Command, BotStarted, BotAdded, BotRemoved, BotStopped
)
from maxapi.utils.inline_keyboard import InlineKeyboardBuilder
from pydantic import BaseModel
from config import Config
from services.get_members import is_admin, get_chat_members, save_chat_members_in_channels
from services.export_and_send import export_and_send
from services.broadcast import BroadcastReport, broadcast_to_chat_ids

from datetime import timedelta
import time
from sqlalchemy import create_engine
from db.database import Database

db = Database()
dp = Dispatcher()
logger = logging.getLogger(__name__)
bot = Bot(Config.TOKEN)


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


class Attachment(BaseModel):
    type: str
    payload: dict

#Группа состояний
class ComplaintForm(StatesGroup):
    channels_text = State()
    channels_attachments = State()
    chats_text = State()
    chats_attachments = State()
    all_text = State()
    all_attachments = State()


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

# Функция загрузки файла с нехорошими словами

BAD_WORDS_PATH = Path(__file__).resolve().parents[1] / "bad_words.txt"


def load_bad_words(file_path: Path = BAD_WORDS_PATH) -> set[str]:
    """
    Загружает список запрещённых слов из файла.

    Args:
        file_path (str): Путь к файлу с запрещёнными словами.

    Returns:
        set[str]: Множество запрещённых слов в нижнем регистре.
    """
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            words = {word.strip().lower() for word in f if word.strip()}
        logger.info(f"Загружено {len(words)} запрещённых слов")
        return words
    except FileNotFoundError:
        logger.warning(f"Файл {file_path} не найден, создаю пустой файл")
        with open(file_path, 'w', encoding='utf-8') as f:
            pass
        return set()
    except Exception as e:
        logger.error(f"Ошибка загрузки файла: {e}")
        return set()

def build_bad_words_pattern(bad_words: set[str]):
    if not bad_words:
        return None

    escaped_words = (re.escape(word) for word in sorted(bad_words, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{'|'.join(escaped_words)})(?!\w)", re.IGNORECASE)


BAD_WORDS = load_bad_words()
BAD_WORDS_PATTERN = build_bad_words_pattern(BAD_WORDS)


def save_bad_words(bad_words: set[str], file_path: Path = BAD_WORDS_PATH) -> None:
    file_path.write_text(
        "\n".join(sorted(bad_words)) + ("\n" if bad_words else ""),
        encoding="utf-8",
    )


def reload_bad_words() -> int:
    global BAD_WORDS, BAD_WORDS_PATTERN
    BAD_WORDS = load_bad_words()
    BAD_WORDS_PATTERN = build_bad_words_pattern(BAD_WORDS)
    return len(BAD_WORDS)


def add_bad_word(word: str) -> bool:
    normalized = word.strip().lower()
    if not normalized:
        return False

    was_added = normalized not in BAD_WORDS
    BAD_WORDS.add(normalized)
    save_bad_words(BAD_WORDS)
    reload_bad_words()
    return was_added


def remove_bad_word(word: str) -> bool:
    normalized = word.strip().lower()
    if normalized not in BAD_WORDS:
        return False

    BAD_WORDS.remove(normalized)
    save_bad_words(BAD_WORDS)
    reload_bad_words()
    return True


def command_args(event: MessageCreated) -> str:
    text = event.message.body.text or ""
    parts = text.split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


def sender_is_admin(event: MessageCreated) -> bool:
    sender = getattr(event.message, "sender", None)
    return bool(sender and sender.user_id in Config.ADMIN_ID_LIST)

#Функция для безопасного удаления сообщений с плохими словами
async def delete_message_safely(chat_id, message_id) -> bool:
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

#Функция для поимки сообщений с плохими словами
def contains_bad_words(text: str, bad_words_pattern) -> bool:
    """
    Проверяет, содержит ли текст запрещённые слова.

    Args:
        text (str): Текст для проверки.
        bad_words (set[str]): Множество запрещённых слов.

    Returns:
        bool: True, если найдены запрещённые слова.
    """
    if not text:
        return False
    if bad_words_pattern is None:
        return False
    return bad_words_pattern.search(text) is not None


def find_bad_word(text: str, bad_words_pattern) -> str | None:
    if not text or bad_words_pattern is None:
        return None

    match = bad_words_pattern.search(text)
    return match.group(0) if match else None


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
        """
        Отображает главное меню с кнопками при /start
        При этом, если ID будет админа, появится меню, если иного пользователя, то ничего не произойдет
        """
        builder = InlineKeyboardBuilder()

        user_id = event.message.sender.user_id
        if user_id in Config.ADMIN_ID_LIST:
            builder.row(
                CallbackButton(
                    text="Информация по чатам и каналам",
                    payload="chats_and_channels_load"
                )
            ),
            builder.row(
                CallbackButton(
                    text="Загрузка списка пользователей",
                    payload="get_users_list"
                )
            ),
            builder.row(
                CallbackButton(
                    text="Размещение информации",
                    payload="send_info_to_chats_and_channels"
                )
            ),
            builder.row(
                CallbackButton(
                    text="Добавление пользователей",
                    payload="add_users_to_chats_and_channels"
                )
            ),
            builder.row(
                CallbackButton(
                    text="Выгрузка данных",
                    payload="send_bd"
                )
            )
            builder.row(
                CallbackButton(
                    text="Диагностика",
                    payload="diagnostics"
                )
            )
            builder.row(
                CallbackButton(
                    text="Модерация",
                    payload="moderation_help"
                )
            )
            await event.message.answer(
            "Панель администратора.\n"
            "Выберите действие:",
            attachments=[builder.as_markup()]
        )
        else:
            await event.message.answer(
            f"{event.message.sender.first_name}\n"
            "Доступ к чат-боту запрещен.\n"
            "У вас недостаточно прав!"
            )
        

    @dp.message_callback()
    async def handle_callback(callback: MessageCallback, context: MemoryContext):
        # Получаем вложенный объект Callback
        raw_callback = callback.callback

        # Извлекаем payload
        callback_data = raw_callback.payload  # <-- именно здесь лежат наши данные!

        if callback_data == "send_info_to_chats_and_channels":
            builder = InlineKeyboardBuilder()
            await callback.message.delete()  # убираем старое меню
            builder.row(CallbackButton(text="Только в каналы", payload="send_info_to_channels"))
            builder.row(CallbackButton(text="Только в чаты МКД", payload="send_info_to_chats"))
            builder.row(CallbackButton(text="Везде", payload="send_info_to_all_places"))
            await callback.message.delete()  # убираем старое меню
            await callback.message.answer(
                "Выберите куда направить информацию:",
                attachments=[builder.as_markup()]
            )
        elif callback_data == "chats_and_channels_load":
            # Создаём event только здесь и сразу используем
            event = MessageCreated(
                update_type=UpdateType.MESSAGE_CREATED,
                timestamp=callback.timestamp,
                message=callback.message,
                bot=callback.bot
            )
            await get_all_chats_and_channels(event)
        elif callback_data == "send_info_to_channels":
            await start_send_message_to_channels_flow(callback, context)
        elif callback_data == "send_info_to_chats":
            await start_send_message_to_chats_flow(callback, context)
        elif callback_data == "send_info_to_all_places":
            await start_send_message_all_flow(callback, context)
        elif callback_data == "add_users_to_chats_and_channels":
            builder = InlineKeyboardBuilder()
            await callback.message.delete()  # убираем старое меню
            builder.row(CallbackButton(text="Только в каналы", payload="add_users_to_channels"))
            builder.row(CallbackButton(text="Только в чаты МКД", payload="add_users_to_chats"))
            builder.row(CallbackButton(text="Везде", payload="add_users_to_all_places"))
            await callback.message.delete()  # убираем старое меню
            await callback.message.answer(
                "Выберите куда добавить пользователей:",
                attachments=[builder.as_markup()]
            )
        elif callback_data == "get_users_list":
            # Создаём event только здесь и сразу используем
            event = MessageCreated(
                update_type=UpdateType.MESSAGE_CREATED,
                timestamp=callback.timestamp,
                message=callback.message,
                bot=callback.bot
            )
            await get_users_list_to_bd(event)
        elif callback_data == "add_users_to_channels":
            # Создаём event только здесь и сразу используем
            event = MessageCreated(
                update_type=UpdateType.MESSAGE_CREATED,
                timestamp=callback.timestamp,
                message=callback.message,
                bot=callback.bot
            )
            await add_users_to_channels(event)
        elif callback_data == "add_users_to_chats":
            # Создаём event только здесь и сразу используем
            event = MessageCreated(
                update_type=UpdateType.MESSAGE_CREATED,
                timestamp=callback.timestamp,
                message=callback.message,
                bot=callback.bot
            )
            await add_users_to_chats(event)
        elif callback_data == "add_users_to_all_places":
            # Создаём event только здесь и сразу используем
            event = MessageCreated(
                update_type=UpdateType.MESSAGE_CREATED,
                timestamp=callback.timestamp,
                message=callback.message,
                bot=callback.bot
            )
            await add_users_to_all_places(event)
        elif callback_data == "send_bd":
            # Создаём event только здесь и сразу используем
            event = MessageCreated(
                update_type=UpdateType.MESSAGE_CREATED,
                timestamp=callback.timestamp,
                message=callback.message,
                bot=callback.bot
            )
            await send_bd_to_email(event) 
        elif callback_data == "diagnostics":
            event = MessageCreated(
                update_type=UpdateType.MESSAGE_CREATED,
                timestamp=callback.timestamp,
                message=callback.message,
                bot=callback.bot
            )
            await show_diagnostics(event, skip_admin_check=True)
        elif callback_data == "moderation_help":
            await callback.message.answer(
                "Модерация:\n"
                "/badwords_count - сколько слов загружено\n"
                "/badwords_add слово - добавить слово\n"
                "/badwords_remove слово - удалить слово\n"
                "/badwords_reload - перечитать файл\n"
                "/badwords_test текст - проверить текст\n"
                "/moderation_logs - последние удаления\n"
                "/check_chat chat_id - проверить чат\n"
                "/send_test chat_id текст - тест в один чат\n"
                "/diagnostics - диагностика системы"
            )
        else:
            await callback.message.answer(f"Неизвестная команда: {callback_data}")

    async def show_diagnostics(event: MessageCreated, skip_admin_check: bool = False):
        if not skip_admin_check and not sender_is_admin(event):
            await event.message.answer("Доступ запрещён.")
            return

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
        if not sender_is_admin(event):
            await event.message.answer("Доступ запрещён.")
            return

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
        await show_diagnostics(event)

    @dp.message_created(Command('check_chat'))
    async def check_chat_command(event: MessageCreated):
        args = command_args(event)
        try:
            chat_id = int(args)
        except ValueError:
            await event.message.answer("Укажите chat_id: /check_chat -74214245620313")
            return

        await show_chat_check(event, chat_id)

    @dp.message_created(Command('send_test'))
    async def send_test_command(event: MessageCreated):
        if not sender_is_admin(event):
            await event.message.answer("Доступ запрещён.")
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
        if not sender_is_admin(event):
            await event.message.answer("Доступ запрещён.")
            return

        await event.message.answer(
            f"Загружено запрещённых слов: {len(BAD_WORDS)}\n"
            f"Файл: {BAD_WORDS_PATH}"
        )

    @dp.message_created(Command('badwords_reload'))
    async def badwords_reload_command(event: MessageCreated):
        if not sender_is_admin(event):
            await event.message.answer("Доступ запрещён.")
            return

        count = reload_bad_words()
        await event.message.answer(f"Список перечитан. Слов загружено: {count}")

    @dp.message_created(Command('badwords_add'))
    async def badwords_add_command(event: MessageCreated):
        if not sender_is_admin(event):
            await event.message.answer("Доступ запрещён.")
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
        if not sender_is_admin(event):
            await event.message.answer("Доступ запрещён.")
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
        if not sender_is_admin(event):
            await event.message.answer("Доступ запрещён.")
            return

        text = command_args(event)
        if not text:
            await event.message.answer("Укажите текст: /badwords_test текст")
            return

        result = contains_bad_words(text, BAD_WORDS_PATTERN)
        await event.message.answer("Сработает фильтр." if result else "Фильтр не сработает.")

    @dp.message_created(Command('moderation_logs'))
    async def moderation_logs_command(event: MessageCreated):
        if not sender_is_admin(event):
            await event.message.answer("Доступ запрещён.")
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
                has_rights = await is_admin(bot, chat_id)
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

    @dp.message_callback(F.callback.payload == "send_info_to_channels")
    async def start_send_message_to_channels_flow(event: MessageCallback, context: MemoryContext):
        await context.set_state(ComplaintForm.channels_text)
        await event.message.delete()  # убираем старое меню
        await event.message.answer("Пожалуйста, введите текст, который нужно запостить(в случае отсутствия текста введите None или none):")

    # Шаг 1: Получаем Текст
    @dp.message_created(F.message.body.text, ComplaintForm.channels_text)
    async def get_text(event: MessageCreated, context: MemoryContext):
        await context.update_data(channels_text=event.message.body.text)
        await context.set_state(ComplaintForm.channels_attachments)
        await event.message.answer(
            "Приложите фото (если есть).\n"
            "Или отправьте /skip, чтобы пропустить этот шаг."
        )
    
    # Шаг 2: Получаем вложения (фото)
    @dp.message_created(F.message.body.attachments, ComplaintForm.channels_attachments)
    async def get_attachments(event: MessageCreated, context: MemoryContext):
        attachments = event.message.body.attachments
        await context.update_data(channels_attachments=attachments)
        await finalize_send_message_to_channels(event, context)

    # Шаг 6: Пропуск фото
    @dp.message_created(Command('skip'), ComplaintForm.channels_attachments)
    async def skip_attachments(event: MessageCreated, context: MemoryContext):
        await finalize_send_message_to_channels(event, context)

    # Финальная обработка обращения
    async def finalize_send_message_to_channels(event: MessageCreated, context: MemoryContext):
        data = await context.get_data()

        # Получаем вложения из контекста
        attachments = data.get("channels_attachments", [])

        # Формируем текст для отправки
        text_for_send = data.get("channels_text")
        if text_for_send == "none" or text_for_send == "None":
            text_for_send = ""

        try:
            user_id = event.message.sender.user_id
            chat_id = event.chat.chat_id
            user_name = event.message.sender.first_name or "None"
            user_surname = event.message.sender.last_name or "None"

            if not event.message.sender:
                logger.warning(f"Нет отправителя (chat_id={event.chat_id})")
                await event.message.answer("❌ Не удалось определить отправителя. Доступ запрещён.")
                return

            # 2. Проверка авторизации
            user_id = event.message.sender.user_id
            if user_id not in Config.ADMIN_ID_LIST:
                logger.info(f"Запрещённый доступ: user_id={user_id}")
                await event.message.answer(
                    "❌ Доступ запрещён.\n"
                    "Вы не в списке разрешённых пользователей.\n"
                    "Обратитесь к администратору для получения доступа."
                )
                return

            db.save_message(chat_id, user_id, user_name, user_surname, text_for_send, attachments)

            await event.message.answer("Старт отправки сообщений...\n")

            chat_ids = db.get_chat_ids_by_title_no_keyword("Министерство")
            #chat_ids = {-70582484948296, -70582484817224, -70298978637128, -70299107546440, -70331368625480}
            if not chat_ids:
                print("Не удалось загрузить ID чатов. Проверьте файл и его содержимое.")
                return
            
            # 2. Отправляем сообщения
            report = await broadcast_to_chat_ids(
                bot=event.bot,
                chat_ids=chat_ids,
                text=text_for_send,
                attachments=attachments,
                rights_checker=is_admin,
                delay_seconds=0.2,
            )

            await _send_broadcast_report(event, report)
                  
            await event.message.answer(f"Ваше сообщение успешно размещено в каналах.")
        except Exception as e:
            logger.error(f"Ошибка отправки обращения: {e}")
            await event.message.answer("Произошла ошибка при отправке обращения. Попробуйте позже.")

        # Очищаем контекст после отправки
        await context.clear()
        await event.message.answer("Для возврата в меню введите /start")


    #<-----------Обработчик нажатия кнопки "Отправить пост в чаты"------------->

    @dp.message_callback(F.callback.payload == "send_info_to_chats")
    async def start_send_message_to_chats_flow(event: MessageCallback, context: MemoryContext):
        await context.set_state(ComplaintForm.chats_text)
        await event.message.delete()  # убираем старое меню
        await event.message.answer("Пожалуйста, введите текст, который нужно запостить(в случае отсутствия текста введите None или none):")

    # Шаг 1: Получаем Текст
    @dp.message_created(F.message.body.text, ComplaintForm.chats_text)
    async def get_text_for_chats(event: MessageCreated, context: MemoryContext):
        await context.update_data(chats_text=event.message.body.text)
        await context.set_state(ComplaintForm.chats_attachments)
        await event.message.answer(
            "Приложите фото (если есть).\n"
            "Или отправьте /skip, чтобы пропустить этот шаг."
        )
    
    # Шаг 2: Получаем вложения (фото)
    @dp.message_created(F.message.body.attachments, ComplaintForm.chats_attachments)
    async def get_attachments_for_chats(event: MessageCreated, context: MemoryContext):
        attachments = event.message.body.attachments
        await context.update_data(chats_attachments=attachments)
        await finalize_send_message_to_chats(event, context)

    # Шаг 6: Пропуск фото
    @dp.message_created(Command('skip'), ComplaintForm.chats_attachments)
    async def skip_attachments_for_chats(event: MessageCreated, context: MemoryContext):
        await finalize_send_message_to_chats(event, context)

    # Финальная обработка обращения
    async def finalize_send_message_to_chats(event: MessageCreated, context: MemoryContext):
        data = await context.get_data()

        # Получаем вложения из контекста
        attachments = data.get("chats_attachments", [])

        # Формируем текст для отправки
        text_for_send = data.get("chats_text")
        if text_for_send == "none" or text_for_send == "None":
            text_for_send = ""

        try:
            user_id = event.message.sender.user_id
            chat_id = event.chat.chat_id
            user_name = event.message.sender.first_name or "None"
            user_surname = event.message.sender.last_name or "None"

            if not event.message.sender:
                logger.warning(f"Нет отправителя (chat_id={event.chat_id})")
                await event.message.answer("❌ Не удалось определить отправителя. Доступ запрещён.")
                return

            # 2. Проверка авторизации
            user_id = event.message.sender.user_id
            if user_id not in Config.ADMIN_ID_LIST:
                logger.info(f"Запрещённый доступ: user_id={user_id}")
                await event.message.answer(
                    "❌ Доступ запрещён.\n"
                    "Вы не в списке разрешённых пользователей.\n"
                    "Обратитесь к администратору для получения доступа."
                )
                return

            db.save_message(chat_id, user_id, user_name, user_surname, text_for_send, attachments)

            await event.message.answer("Старт отправки сообщений...\n")

            chat_ids = db.get_chat_ids()
            if not chat_ids:
                print("Не удалось загрузить ID чатов. Проверьте файл и его содержимое.")
                await event.message.answer("Не найдено чатов для рассылки. Добавьте бота в чат заново или загрузите список чатов через /load_chats.")
                return
            
            report = await broadcast_to_chat_ids(
                bot=event.bot,
                chat_ids=chat_ids,
                text=text_for_send,
                attachments=attachments,
                rights_checker=is_admin,
                delay_seconds=0.2,
            )

            await _send_broadcast_report(event, report)
                  
            await event.message.answer(f"Ваше сообщение успешно размещено в чатах.")
        except Exception as e:
            logger.error(f"Ошибка отправки обращения: {e}")
            await event.message.answer("Произошла ошибка при отправке обращения. Попробуйте позже.")

        # Очищаем контекст после отправки
        await context.clear()
        await event.message.answer("Для возврата в меню введите /start")

    

    #<-----------Обработчик нажатия кнопки "Отправить пост везде"------------->

    @dp.message_callback(F.callback.payload == "send_info_to_all_places")
    async def start_send_message_all_flow(event: MessageCallback, context: MemoryContext):
        await context.set_state(ComplaintForm.all_text)
        await event.message.delete()  # убираем старое меню
        await event.message.answer("Пожалуйста, введите текст, который нужно запостить(в случае отсутствия текста введите None или none):")

    # Шаг 1: Получаем Текст
    @dp.message_created(F.message.body.text, ComplaintForm.all_text)
    async def get_text_to_all(event: MessageCreated, context: MemoryContext):
        await context.update_data(all_text=event.message.body.text)
        await context.set_state(ComplaintForm.all_attachments)
        await event.message.answer(
            "Приложите фото (если есть).\n"
            "Или отправьте /skip, чтобы пропустить этот шаг."
        )
    
    # Шаг 2: Получаем вложения (фото)
    @dp.message_created(F.message.body.attachments, ComplaintForm.all_attachments)
    async def get_attachments_for_all(event: MessageCreated, context: MemoryContext):
        attachments = event.message.body.attachments
        await context.update_data(all_attachments=attachments)
        await finalize_send_message_to_all(event, context)

    # Шаг 6: Пропуск фото
    @dp.message_created(Command('skip'), ComplaintForm.all_attachments)
    async def skip_attachments_for_all(event: MessageCreated, context: MemoryContext):
        await finalize_send_message_to_all(event, context)

    # Финальная обработка обращения
    async def finalize_send_message_to_all(event: MessageCreated, context: MemoryContext):
        data = await context.get_data()

        # Получаем вложения из контекста
        attachments = data.get("all_attachments", [])

        # Формируем текст для отправки
        text_for_send = data.get("all_text")
        if text_for_send == "none" or text_for_send == "None":
            text_for_send = ""

        try:
            user_id = event.message.sender.user_id
            chat_id = event.chat.chat_id
            user_name = event.message.sender.first_name or "None"
            user_surname = event.message.sender.last_name or "None"

            if not event.message.sender:
                logger.warning(f"Нет отправителя (chat_id={event.chat_id})")
                await event.message.answer("❌ Не удалось определить отправителя. Доступ запрещён.")
                return

            # 2. Проверка авторизации
            user_id = event.message.sender.user_id
            if user_id not in Config.ADMIN_ID_LIST:
                logger.info(f"Запрещённый доступ: user_id={user_id}")
                await event.message.answer(
                    "❌ Доступ запрещён.\n"
                    "Вы не в списке разрешённых пользователей.\n"
                    "Обратитесь к администратору для получения доступа."
                )
                return

            db.save_message(chat_id, user_id, user_name, user_surname, text_for_send, attachments)

            await event.message.answer("Старт отправки сообщений...\n")

            chat_ids = db.get_chat_ids()
            if not chat_ids:
                print("Не удалось загрузить ID чатов.")
                await event.message.answer("Не найдено чатов для рассылки. Добавьте бота в чат заново или загрузите список чатов через /load_chats.")
                return
            
            # 2. Отправляем сообщения
            report = await broadcast_to_chat_ids(
                bot=event.bot,
                chat_ids=chat_ids,
                text=text_for_send,
                attachments=attachments,
                rights_checker=is_admin,
                delay_seconds=0.2,
            )

            await _send_broadcast_report(event, report)
                  
            await event.message.answer(f"Ваше сообщение успешно размещено в чатах.")

            chat_ids_channels = db.get_chat_ids_by_title_no_keyword("Министерство")
            if not chat_ids_channels:
                print("Не удалось загрузить ID чатов. Проверьте файл и его содержимое.")
                return
            
            # 2. Отправляем сообщения
            report = await broadcast_to_chat_ids(
                bot=event.bot,
                chat_ids=chat_ids_channels,
                text=text_for_send,
                attachments=attachments,
                rights_checker=is_admin,
                delay_seconds=0.2,
            )

            await _send_broadcast_report(event, report)
                  
            await event.message.answer(f"Ваше сообщение успешно размещено в каналах.")
        
        except Exception as e:
            logger.error(f"Ошибка отправки обращения: {e}")
            await event.message.answer("Произошла ошибка при отправке обращения. Попробуйте позже.")

        # Очищаем контекст после отправки
        await context.clear()
        await event.message.answer("Для возврата в меню введите /start")

    #<-----------Обработчик нажатия кнопки "Выгрузка данных"-------------->

    async def send_bd_to_email(event: MessageCreated):
        export_and_send()
        await event.message.answer('Выгрузка данных направлена на почту')
        file_path = "database_report.xlsx"
        media = InputMedia(path=file_path)
        user_id = event.message.recipient.user_id
        if user_id not in Config.ADMIN_ID_LIST:
            logger.info(f"Запрещённый доступ: user_id={user_id}")
            await event.message.answer(
                "❌ Доступ запрещён.\n"
                "Вы не в списке разрешённых пользователей.\n"
                "Обратитесь к администратору для получения доступа."
            )
            return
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
            bot=bot,
            chat_ids=chat_ids
        )
        await event.message.answer('Загрузка списка пользователей в БД завершена.')
        await event.message.answer("Для возврата в меню введите /start")

    #<-----------Обработчик нажатия кнопки "Добавление пользователей в каналы"-------------->

    async def add_users_to_channels(event: MessageCreated):
        # 1. Проверка отправителя
        if not event.message.sender:
            logger.warning(f"Нет отправителя (chat_id={event.chat_id})")
            await event.message.answer("❌ Не удалось определить отправителя. Доступ запрещён.")
            return

        # 2. Проверка авторизации
        user_id = event.message.recipient.user_id
        if user_id not in Config.ADMIN_ID_LIST:
            logger.info(f"Запрещённый доступ: user_id={user_id}")
            await event.message.answer(
                "❌ Доступ запрещён.\n"
                "Вы не в списке разрешённых пользователей.\n"
                "Обратитесь к администратору для получения доступа."
            )
            return

        logger.info("Запуск процесса добавления пользователей в каналы...")

        chat_ids = db.get_chat_ids_by_title_no_keyword("Министерство")
        try:
            #user_ids = db.get_users_ids_to_add()
            user_ids = Config.LIST_TO_ADD_TO_CHANNELS
            if not user_ids:
                await event.message.answer("📭 Нет пользователей для добавления.")
                return
        except Exception as e:
            logger.error(f"Ошибка при получении user_ids: {e}")
            await event.message.answer("⚠️ Ошибка при получении списка пользователей.")
            return

        report = {
            "success": [],
            "errors": [],
            "skipped": []
        }
        for chat_id in chat_ids:
            try:
                # Получаем участников чата один раз
                members = await get_chat_members(event.bot, chat_id)
                owner_id = None
                chat_user_ids = set()

                for member in members:
                    chat_user_ids.add(member.user_id)
                    if member.is_owner:
                        owner_id = member.user_id  # Сохраняем ID владельца

                for user_id in user_ids:
                    try:
                        # 1. Пропускаем владельца чата
                        if user_id == owner_id:
                            report["skipped"].append(user_id)
                            logger.info(f"Пропущен владелец чата: user_id={user_id}")
                            continue    

                        # Проверяем, есть ли пользователь уже в чате
                        if user_id in chat_user_ids:
                            report["skipped"].append(user_id)
                            logger.info(f"Пропущен пользователь user_id={user_id}. Он уже в чате.")
                            continue

                        # Добавляем пользователя
                        adder = AddMembersChat(
                            bot=event.bot,
                            chat_id=chat_id,
                            user_ids=[user_id]
                        )
                        response = await adder.fetch()
                        if response.success is True:
                            report["success"].append(user_id)
                        elif response.success is False:
                            if response.message:
                                report["errors"].append({
                                    "user_id": user_id,
                                    "error": response.message
                                })
                            else:
                                report["errors"].append({
                                    "user_id": user_id,
                                    "error": "Unknown error"
                                })
                        else:
                            # На случай, если success может быть None или другим значением
                            report["errors"].append({
                                "user_id": user_id,
                                "error": f"Unexpected response: {response}"
                            })
                    except Exception as e:
                        report["errors"].append({
                            "user_id": user_id,
                            "error": str(e)
                        })

            except Exception as e:
                logger.error(f"Ошибка при получении участников чата {chat_id}: {e}")
                report["errors"].extend([
                    {"user_id": uid, "error": f"Не удалось проверить чат: {e}"}
                    for uid in user_ids
                ])

            await asyncio.sleep(0.2)

        # Формируем итоговый отчёт
        success_count = len(report["success"])
        error_count = len(report["errors"])
        skipped_count = len(report["skipped"])

        message = (
            f"📊 Отчёт о добавлении пользователей:\n\n"
            f"✅ Успешно добавлено: {success_count}\n"
            f"❌ Ошибки: {error_count}\n"
            f"🚫 Уже в чате: {skipped_count}\n\n"
        )

        if report["errors"]:
            message += "🛑 Подробности ошибок:\n"
            for err in report["errors"]:
                message += f"  • {err['user_id']}: {err['error']}\n"
        await event.message.answer(message)
        await event.message.answer("Для возврата в меню введите /start")

    
    #<-----------Обработчик нажатия кнопки "Добавление пользователей в чаты"-------------->

    async def add_users_to_chats(event: MessageCreated):
        # 1. Проверка отправителя
        if not event.message.sender:
            logger.warning(f"Нет отправителя (chat_id={event.chat_id})")
            await event.message.answer("❌ Не удалось определить отправителя. Доступ запрещён.")
            return

        # 2. Проверка авторизации
        user_id = event.message.recipient.user_id
        if user_id not in Config.ADMIN_ID_LIST:
            logger.info(f"Запрещённый доступ: user_id={user_id}")
            await event.message.answer(
                "❌ Доступ запрещён.\n"
                "Вы не в списке разрешённых пользователей.\n"
                "Обратитесь к администратору для получения доступа."
            )
            return

        logger.info("Запуск процесса добавления пользователей в каналы...")

        chat_ids = db.get_chat_ids_by_title_no_keyword("Министерство")
        try:
            #user_ids = db.get_users_ids_to_add()
            user_ids = Config.LIST_TO_ADD_TO_CHATS
            if not user_ids:
                await event.message.answer("📭 Нет пользователей для добавления.")
                return
        except Exception as e:
            logger.error(f"Ошибка при получении user_ids: {e}")
            await event.message.answer("⚠️ Ошибка при получении списка пользователей.")
            return

        report = {
            "success": [],
            "errors": [],
            "skipped": []
        }
        for chat_id in chat_ids:
            try:
                # Получаем участников чата один раз
                members = await get_chat_members(event.bot, chat_id)
                owner_id = None
                chat_user_ids = set()

                for member in members:
                    chat_user_ids.add(member.user_id)
                    if member.is_owner:
                        owner_id = member.user_id  # Сохраняем ID владельца

                for user_id in user_ids:
                    try:
                        # 1. Пропускаем владельца чата
                        if user_id == owner_id:
                            report["skipped"].append(user_id)
                            logger.info(f"Пропущен владелец чата: user_id={user_id}")
                            continue    

                        # Проверяем, есть ли пользователь уже в чате
                        if user_id in chat_user_ids:
                            report["skipped"].append(user_id)
                            logger.info(f"Пропущен пользователь user_id={user_id}. Он уже в чате.")
                            continue

                        # Добавляем пользователя
                        adder = AddMembersChat(
                            bot=event.bot,
                            chat_id=chat_id,
                            user_ids=[user_id]
                        )
                        response = await adder.fetch()
                        if response.success is True:
                            report["success"].append(user_id)
                        elif response.success is False:
                            if response.message:
                                report["errors"].append({
                                    "user_id": user_id,
                                    "error": response.message
                                })
                            else:
                                report["errors"].append({
                                    "user_id": user_id,
                                    "error": "Unknown error"
                                })
                        else:
                            # На случай, если success может быть None или другим значением
                            report["errors"].append({
                                "user_id": user_id,
                                "error": f"Unexpected response: {response}"
                            })
                    except Exception as e:
                        report["errors"].append({
                            "user_id": user_id,
                            "error": str(e)
                        })
            except Exception as e:
                logger.error(f"Ошибка при получении участников чата {chat_id}: {e}")
                report["errors"].extend([
                    {"user_id": uid, "error": f"Не удалось проверить чат: {e}"}
                    for uid in user_ids
                ])

        await asyncio.sleep(0.2)

        # Формируем итоговый отчёт
        success_count = len(report["success"])
        error_count = len(report["errors"])
        skipped_count = len(report["skipped"])

        message = (
            f"📊 Отчёт о добавлении пользователей:\n\n"
            f"✅ Успешно добавлено: {success_count}\n"
            f"❌ Ошибки: {error_count}\n"
            f"🚫 Уже в чате: {skipped_count}\n\n"
        )

        if report["errors"]:
            message += "🛑 Подробности ошибок:\n"
            for err in report["errors"]:
                message += f"  • {err['user_id']}: {err['error']}\n"
        await event.message.answer(message)
        await event.message.answer("Для возврата в меню введите /start")


    #<-----------Обработчик нажатия кнопки "Добавление пользователей везде"-------------->

    async def add_users_to_all_places(event: MessageCreated):
        # 1. Проверка отправителя
        if not event.message.sender:
            logger.warning(f"Нет отправителя (chat_id={event.chat_id})")
            await event.message.answer("❌ Не удалось определить отправителя. Доступ запрещён.")
            return

        # 2. Проверка авторизации
        user_id = event.message.recipient.user_id
        if user_id not in Config.ADMIN_ID_LIST:
            logger.info(f"Запрещённый доступ: user_id={user_id}")
            await event.message.answer(
                "❌ Доступ запрещён.\n"
                "Вы не в списке разрешённых пользователей.\n"
                "Обратитесь к администратору для получения доступа."
            )
            return

        logger.info("Запуск процесса добавления пользователей в каналы...")

        chat_ids = db.get_chat_ids_by_title_no_keyword("Министерство")
        try:
            #user_ids = db.get_users_ids_to_add()
            user_ids = Config.LIST_TO_ADD_TO_ALL
            if not user_ids:
                await event.message.answer("📭 Нет пользователей для добавления.")
                return
        except Exception as e:
            logger.error(f"Ошибка при получении user_ids: {e}")
            await event.message.answer("⚠️ Ошибка при получении списка пользователей.")
            return

        report = {
            "success": [],
            "errors": [],
            "skipped": []
        }
        for chat_id in chat_ids:
            try:
                # Получаем участников чата один раз
                members = await get_chat_members(event.bot, chat_id)
                owner_id = None
                chat_user_ids = set()

                for member in members:
                    chat_user_ids.add(member.user_id)
                    if member.is_owner:
                        owner_id = member.user_id  # Сохраняем ID владельца

                for user_id in user_ids:
                    try:
                        # 1. Пропускаем владельца чата
                        if user_id == owner_id:
                            report["skipped"].append(user_id)
                            logger.info(f"Пропущен владелец чата: user_id={user_id}")
                            continue    

                        # Проверяем, есть ли пользователь уже в чате
                        if user_id in chat_user_ids:
                            report["skipped"].append(user_id)
                            logger.info(f"Пропущен пользователь user_id={user_id}. Он уже в чате.")
                            continue

                        # Добавляем пользователя
                        adder = AddMembersChat(
                            bot=event.bot,
                            chat_id=chat_id,
                            user_ids=[user_id]
                        )
                        response = await adder.fetch()
                        if response.success is True:
                            report["success"].append(user_id)
                        elif response.success is False:
                            if response.message:
                                report["errors"].append({
                                    "user_id": user_id,
                                    "error": response.message
                                })
                            else:
                                report["errors"].append({
                                    "user_id": user_id,
                                    "error": "Unknown error"
                                })
                        else:
                            # На случай, если success может быть None или другим значением
                            report["errors"].append({
                                "user_id": user_id,
                                "error": f"Unexpected response: {response}"
                            })
                    except Exception as e:
                        report["errors"].append({
                            "user_id": user_id,
                            "error": str(e)
                        })
            except Exception as e:
                logger.error(f"Ошибка при получении участников чата {chat_id}: {e}")
                report["errors"].extend([
                    {"user_id": uid, "error": f"Не удалось проверить чат: {e}"}
                    for uid in user_ids
                ])

            await asyncio.sleep(0.2)

        # Формируем итоговый отчёт
        success_count = len(report["success"])
        error_count = len(report["errors"])
        skipped_count = len(report["skipped"])

        message = (
            f"📊 Отчёт о добавлении пользователей:\n\n"
            f"✅ Успешно добавлено: {success_count}\n"
            f"❌ Ошибки: {error_count}\n"
            f"🚫 Уже в чате: {skipped_count}\n\n"
        )

        if report["errors"]:
            message += "🛑 Подробности ошибок:\n"
            for err in report["errors"]:
                message += f"  • {err['user_id']}: {err['error']}\n"
        await event.message.answer(message)
        await event.message.answer("Для возврата в меню введите /start")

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
        # Пропускаем сообщения без текста (фото, видео и т. д.)
        if not event.message.body or not event.message.body.text:
            return

        if sender_is_admin(event):
            return

        text = event.message.body.text

        matched_word = find_bad_word(text, BAD_WORDS_PATTERN)
        has_bad = matched_word is not None
        # Проверяем на наличие запрещённых слов
        if has_bad:
            message_id = event.message.body.mid
            chat_id = event.chat.chat_id
            user_id = event.message.sender.user_id
            user_name = event.message.sender.first_name
            user_surname = event.message.sender.last_name

            # Удаляем сообщение
            deleted = await delete_message_safely(chat_id, message_id)
            db.save_moderation_log(
                chat_id=chat_id,
                user_id=user_id,
                user_name=user_name,
                user_surname=user_surname,
                text=text,
                matched_word=matched_word,
                deleted=deleted,
            )

            if deleted:
                # Отправляем уведомление о удалении (опционально)
                try:
                    await event.message.answer(
                        f"❌ Сообщение пользователя {user_name} {user_surname} удалено: содержит запрещённые контент."
            )
                except Exception as e:
                    logger.error(f"Ошибка отправки уведомления: {e}")


    #Загружаем чаты в базу данных из excel файла
    @dp.message_created(Command('load_chats'))
    async def load_chats(event: MessageCreated):
        if not sender_is_admin(event):
            sender = getattr(event.message, "sender", None)
            user_id = getattr(sender, "user_id", None)
            logger.info(f"Запрещённый доступ: user_id={user_id}")
            await event.message.answer(
                "❌ Доступ запрещён.\n"
                "Вы не в списке разрешённых пользователей.\n"
                "Обратитесь к администратору для получения доступа."
            )
            return

        db.load_chats_from_excel("chat_list.xlsx")

        await event.message.answer("Чаты успешно загружены в Базу данных")


    
