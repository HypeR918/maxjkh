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
    LIST_TO_ADD_TO_ALL = {144488025,83488013} #список ID пользователей для добавления в чаты и каналы через запятую
    LIST_TO_ADD_TO_CHATS = {144488025,83488013} #список ID пользователей для добавления в чаты через запятую
    LIST_TO_ADD_TO_CHANNELS = {144488025,83488013} #список ID пользователей для добавления в каналы через запятую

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
