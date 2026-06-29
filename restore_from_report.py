import json
import sys
import pandas as pd
from sqlalchemy import text

from db.database import (
    Base,
    Database,
    Chat,
    Channels,
    Message,
    Users,
    Channels_Users,
    ChatAddress,
    UserToAdd,
    ModerationLog,
    ScheduledPost,
    ChatActivity,
    CriticalEvent,
    PublicationLink,
)

# Порядок важен из-за внешних ключей
SHEETS = [
    ("chats", Chat),
    ("channels", Channels),
    ("messages", Message),
    ("users", Users),
    ("channel_users", Channels_Users),
    ("chat_addresses", ChatAddress),
    ("users_to_add", UserToAdd),
    ("moderation_logs", ModerationLog),
    ("scheduled_posts", ScheduledPost),
    ("chat_activity", ChatActivity),
    ("critical_events", CriticalEvent),
    ("publication_links", PublicationLink),
]

JSON_COLUMNS = {"attachments", "target_filter"}

# Создаём один экземпляр Database и берём его engine
db = Database()
engine = db.engine


def _parse_value(key, value):
    """Приводит значение из DataFrame к типу, понятному SQLAlchemy."""
    if pd.isna(value):
        return None

    if key in JSON_COLUMNS and isinstance(value, str):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return value

    return value


def _reset_sequences():
    """Сбрасывает PostgreSQL-последовательности после ручной вставки id."""
    table_names = [
        "chats", "channels", "messages", "users", "channel_users",
        "chat_addresses", "users_to_add", "moderation_logs",
        "scheduled_posts", "chat_activity", "critical_events",
        "publication_links",
    ]
    with engine.connect() as conn:
        for table in table_names:
            try:
                conn.execute(text(
                    f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {table}), 1));"
                ))
            except Exception as exc:
                print(f"  ⚠ не удалось сбросить последовательность для {table}: {exc}")
        conn.commit()


def restore(filename: str = "database_report_old.xlsx", force: bool = False) -> None:
    print(f"Будет выполнено полное восстановление из '{filename}'.")
    print("ТЕКУЩАЯ БАЗА ДАННЫХ БУДЕТ ПОЛНОСТЬЮ ОЧИЩЕНА.")

    if not force:
        confirm = input("Введите 'yes' для продолжения: ")
        if confirm.strip().lower() != "yes":
            print("Отменено.")
            sys.exit(0)

    print("\n1. Удаление и пересоздание таблиц...")
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    xl = pd.ExcelFile(filename)

    for sheet_name, model in SHEETS:
        if sheet_name not in xl.sheet_names:
            print(f"  ⚙ лист '{sheet_name}' не найден, пропускаем")
            continue

        df = xl.parse(sheet_name)
        if df.empty:
            print(f"  ⚙ лист '{sheet_name}' пустой, пропускаем")
            continue

        print(f"\n2. Импорт '{sheet_name}' -> {model.__tablename__} ({len(df)} строк)...")

        records = []
        for _, row in df.iterrows():
            data = {}
            for key in row.index:
                if key == "id":
                    # сохраняем оригинальные id, чтобы не ломались связи
                    data["id"] = int(row[key]) if pd.notna(row[key]) else None
                else:
                    data[key] = _parse_value(key, row[key])
            records.append(data)

        with engine.connect() as conn:
            conn.execute(model.__table__.insert(), records)
            conn.commit()

        print(f"  ✓ импортировано {len(records)} строк")

    print("\n3. Сброс последовательностей...")
    _reset_sequences()

    print("\nГотово. База восстановлена из отчёта.")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Восстановление базы из Excel-отчёта")
    parser.add_argument("filename", nargs="?", default="database_report_old.xlsx",
                        help="Путь к Excel-файлу (по умолчанию: database_report_old.xlsx)")
    parser.add_argument("--yes", action="store_true",
                        help="Подтвердить очистку базы без запроса")
    args = parser.parse_args()

    restore(filename=args.filename, force=args.yes)
