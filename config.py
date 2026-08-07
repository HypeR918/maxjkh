import os
from dotenv import load_dotenv

load_dotenv()


def _get_required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def _get_int_env(name: str, default: int) -> int:
    value = os.getenv(name, str(default))
    try:
        return int(value)
    except ValueError as exc:
        raise RuntimeError(f"Environment variable {name} must be an integer") from exc


class Config:
    TOKEN = _get_required_env("TOKEN")
    API_URL = os.getenv("API_URL")
    CHAT_LIST = os.getenv("CHAT_LIST")
    REQUEST_TIMEOUT = _get_int_env("REQUEST_TIMEOUT", 30)
    MAX_RETRIES = _get_int_env("MAX_RETRIES", 3)
    SLEEP_BETWEEN_REQUESTS = _get_int_env("SLEEP_BETWEEN_REQUESTS", 1)
    HEADERS={"Authorization": TOKEN, "Content-Type": "application/json"}

    ADMIN_ID_LIST = {144488025,83488013} #список ID пользователей-админов (сотрудников) через запятую
    @staticmethod
    def is_admin(user_id) -> bool:
        try:
            return int(user_id) in Config.ADMIN_ID_LIST
        except (TypeError, ValueError):
            return False


    DB_USER = os.getenv("DB_USER")
    DB_PASSWORD = os.getenv("DB_PASSWORD")
    DB_HOST = os.getenv("DB_HOST")
    DB_PORT = os.getenv("DB_PORT")
    DB_NAME = os.getenv("DB_NAME")

    BOT_TRANSPORT = os.getenv("BOT_TRANSPORT", "polling").strip().lower()
    WEBHOOK_URL = os.getenv("WEBHOOK_URL", "").strip()
    WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
    WEBHOOK_HOST = os.getenv("WEBHOOK_HOST", "127.0.0.1").strip()
    WEBHOOK_PORT = _get_int_env("WEBHOOK_PORT", 8080)

    @staticmethod
    def validate_runtime() -> None:
        if Config.BOT_TRANSPORT not in {"polling", "webhook"}:
            raise RuntimeError("BOT_TRANSPORT must be 'polling' or 'webhook'")
        if Config.BOT_TRANSPORT == "webhook":
            if not Config.WEBHOOK_URL.startswith("https://"):
                raise RuntimeError("WEBHOOK_URL must be an https:// URL")
            if len(Config.WEBHOOK_SECRET) < 5:
                raise RuntimeError("WEBHOOK_SECRET must contain at least 5 characters")
