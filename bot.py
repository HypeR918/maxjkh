import asyncio
import logging
import sys
from config import Config
from maxapi import Bot, Dispatcher
from maxapi.enums.update import UpdateType
from handlers import setup_handlers
from datetime import datetime
from db.database import Database
from services.scheduler import scheduled_posts_worker
from services.webhook import BackgroundWebhook


db = Database()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

bot = Bot(Config.TOKEN)
dp = Dispatcher()

setup_handlers(dp)

async def keepalive_task(bot):
    while True:
        try:
            await bot.get_me()
            logger.info("API доступно. Время: %s", datetime.now())
        except Exception as e:
            logger.error("API недоступно: %s. Время: %s", e, datetime.now())
        await asyncio.sleep(600)

async def main():
    background_tasks = []
    try:
        Config.validate_runtime()
        logger.info("Запуск бота. transport=%s", Config.BOT_TRANSPORT)
        background_tasks.append(asyncio.create_task(keepalive_task(bot)))
        background_tasks.append(asyncio.create_task(scheduled_posts_worker(bot, db)))

        if Config.BOT_TRANSPORT == "webhook":
            logger.info("Регистрация MAX webhook: %s", Config.WEBHOOK_URL)
            await bot.subscribe_webhook(
                url=Config.WEBHOOK_URL,
                update_types=[
                    UpdateType.MESSAGE_CREATED,
                    UpdateType.MESSAGE_CALLBACK,
                    UpdateType.BOT_STARTED,
                    UpdateType.BOT_ADDED,
                    UpdateType.BOT_REMOVED,
                    UpdateType.USER_ADDED,
                    UpdateType.USER_REMOVED,
                ],
                secret=Config.WEBHOOK_SECRET,
            )
            await dp.handle_webhook(
                bot=bot,
                host=Config.WEBHOOK_HOST,
                port=Config.WEBHOOK_PORT,
                secret=Config.WEBHOOK_SECRET,
                webhook_type=BackgroundWebhook,
            )
        else:
            await dp.start_polling(bot)

    except KeyboardInterrupt:
        logger.info("Бот остановлен пользователем")
    except Exception as e:
        logger.error(f"Неожиданная ошибка: {e}")
    finally:
        for task in background_tasks:
            task.cancel()
        if background_tasks:
            await asyncio.gather(*background_tasks, return_exceptions=True)
        if hasattr(bot, "session") and bot.session and not bot.session.closed:
            await bot.session.close()
            logger.info("Клиентская сессия закрыта")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("\nОстановка бота...")
        sys.exit(0)
    except Exception as exc:
        logger.error(f"Ошибка: {exc}")
        sys.exit(1)
