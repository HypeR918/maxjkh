import json
import os
from typing import List, Dict
from dotenv import load_dotenv
from urllib.parse import quote_plus

from maxapi.context import StatesGroup, State
from psycopg2.extensions import JSONB
from sqlalchemy import create_engine, Column, Integer, BigInteger, String, Boolean, DateTime, ForeignKey, JSON, func
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from sqlalchemy import inspect  # Добавляем импорт inspect
import logging
from datetime import datetime, timedelta
from sqlalchemy.orm import relationship
from sqlalchemy.exc import IntegrityError
import pandas as pd

load_dotenv()

Base = declarative_base()

# Получаем параметры из переменных окружения
def _get_required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing required database environment variable: {name}")
    return value


def _build_database_url() -> str:
    db_user = _get_required_env("DB_USER")
    db_password = _get_required_env("DB_PASSWORD")
    db_host = _get_required_env("DB_HOST")
    db_port = _get_required_env("DB_PORT")
    db_name = _get_required_env("DB_NAME")
    db_password_quoted = quote_plus(db_password)
    return f"postgresql://{db_user}:{db_password_quoted}@{db_host}:{db_port}/{db_name}"

def serialize_attachments(attachments):
    serialized = []
    for attachment in attachments:
        if isinstance(attachment, dict):
            serialized.append(attachment)
        else:
            # Преобразуем объект во вложенный словарь
            serialized.append({
                "type": attachment.type,
                "id": getattr(attachment, "id", None),
                "url": getattr(attachment, "url", None),
                "payload": {
                    "photo_id": getattr(attachment.payload, "photo_id", None),
                    "token": getattr(attachment.payload, "token", None),
                    "url": getattr(attachment.payload, "url", None)
                }
            })
    return serialized

class Chat(Base):
    __tablename__ = 'chats'

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, unique=True, nullable=False)
    title = Column(String(500))
    chat_link = Column(String(500), nullable=True)
    is_active = Column(Boolean, default=True)
    status = Column(String(50), default='active')
    chat_type = Column(String(50), nullable=True)
    have_bot = Column(Boolean, default=False)
    count_of_users = Column(BigInteger, nullable=True)

    messages = relationship(
        "Message",
        back_populates="chat",
        lazy='dynamic'
    )

class Channels(Base):
    __tablename__ = 'channels'

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, unique=True, nullable=False)
    title = Column(String(255))
    count_of_users = Column(BigInteger, nullable=True)
    is_active = Column(Boolean, default=True)
    chat_type = Column(String(50), nullable=True)

    messages = relationship(
        "Message",
        back_populates="channels",
        lazy='dynamic'
    )

class Message(Base):
    __tablename__ = 'messages'

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, ForeignKey('chats.chat_id'), nullable=False)
    channel_id = Column(BigInteger, ForeignKey('channels.id'), nullable=True)
    user_id = Column(BigInteger, nullable=False)
    user_name = Column(String(255), nullable=True)
    user_surname = Column(String(255), nullable=True)
    text = Column(String(4096), nullable=True)
    attachments = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    chat = relationship("Chat", back_populates="messages")
    channels = relationship("Channels", back_populates="messages")


class Users(Base):
    __tablename__ = 'users'

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, ForeignKey('chats.chat_id'), nullable=False)
    chat_title = Column(String(255))
    user_id = Column(BigInteger, nullable=False)
    user_name = Column(String(255), nullable=True)
    user_first_name = Column(String(255), nullable=True)
    user_surname = Column(String(255), nullable=True)

class Channels_Users(Base):
    __tablename__ = 'channel_users'

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, ForeignKey('channels.chat_id'), nullable=False)
    chat_title = Column(String(255))
    user_id = Column(BigInteger, nullable=False)
    user_name = Column(String(255), nullable=True)
    user_first_name = Column(String(255), nullable=True)
    user_surname = Column(String(255), nullable=True)

class UserToAdd(Base):
    __tablename__ = 'users_to_add'
    
    id = Column(Integer, primary_key=True)
    user_id = Column(BigInteger, nullable=False)
    chat_id = Column(BigInteger, nullable=False)
    user_name = Column(String(255), nullable=True)
    user_first_name = Column(String(255), nullable=True)
    user_surname = Column(String(255), nullable=True)
    can_add = Column(Boolean, default=True)


class ModerationLog(Base):
    __tablename__ = 'moderation_logs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, nullable=False)
    user_id = Column(BigInteger, nullable=True)
    user_name = Column(String(255), nullable=True)
    user_surname = Column(String(255), nullable=True)
    text = Column(String(4096), nullable=True)
    matched_word = Column(String(255), nullable=True)
    deleted = Column(Boolean, default=False)
    error = Column(String(1000), nullable=True)
    created_at = Column(DateTime, default=datetime.now)


class ChatAddress(Base):
    __tablename__ = 'chat_addresses'

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, ForeignKey('chats.chat_id'), unique=True, nullable=False)
    address = Column(String(500), nullable=False)
    area = Column(String(255), nullable=True)
    district = Column(String(255), nullable=True)
    management_company = Column(String(255), nullable=True)
    resource_org = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now)


class ScheduledPost(Base):
    __tablename__ = 'scheduled_posts'

    id = Column(Integer, primary_key=True, autoincrement=True)
    target_type = Column(String(50), nullable=False)
    target_filter = Column(JSON, nullable=True)
    text = Column(String(4096), nullable=True)
    attachments = Column(JSON, nullable=True)
    publish_at = Column(DateTime, nullable=False)
    status = Column(String(50), default='pending')
    created_by = Column(BigInteger, nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    published_at = Column(DateTime, nullable=True)
    error = Column(String(1000), nullable=True)


class ChatActivity(Base):
    __tablename__ = 'chat_activity'

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, nullable=False)
    user_id = Column(BigInteger, nullable=True)
    message_id = Column(String(255), nullable=True)
    text_preview = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.now)


class CriticalEvent(Base):
    __tablename__ = 'critical_events'

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, nullable=False)
    user_id = Column(BigInteger, nullable=True)
    text = Column(String(4096), nullable=True)
    matched_keyword = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now)


class PublicationLink(Base):
    __tablename__ = 'publication_links'

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, nullable=True)
    source_type = Column(String(50), nullable=True)
    publication_url = Column(String(1000), nullable=False)
    title = Column(String(500), nullable=True)
    published_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.now)


class ProcessedUpdate(Base):
    __tablename__ = 'processed_updates'

    event_key = Column(String(64), primary_key=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class Database:
    def __init__(self):
        self.engine = create_engine(
            _build_database_url(),
            client_encoding='utf8'
        )
        db_url = str(self.engine.url)
        Base.metadata.create_all(self.engine)

        self.Session = sessionmaker(bind=self.engine)

    def claim_update(self, event_key: str) -> bool:
        # Commit before side effects so retries and other instances cannot repeat them.
        with self.Session() as session:
            session.add(ProcessedUpdate(event_key=event_key))
            try:
                session.commit()
                return True
            except IntegrityError:
                session.rollback()
                return False

    def claim_scheduled_post(self, post_id: int) -> bool:
        with self.Session() as session:
            updated = (
                session.query(ScheduledPost)
                .filter_by(id=post_id, status='pending')
                .filter(ScheduledPost.publish_at <= datetime.now())
                .update({ScheduledPost.status: 'processing'}, synchronize_session=False)
            )
            session.commit()
            return updated == 1

    def add_chat(self, chat_id, title=None, chat_type=None):
        try:
            session = self.Session()
            try:
                inspector = inspect(self.engine)
                if not inspector.has_table('chats'):
                    Base.metadata.create_all(self.engine)
                    logging.info("Таблица chats создана")

                existing_chat = session.query(Chat).filter_by(chat_id=chat_id).first()
                if not existing_chat:
                    new_chat = Chat(chat_id=chat_id, title=title, chat_type=chat_type)
                    session.add(new_chat)
                    session.commit()
                else:
                    if title and existing_chat.title != title:
                        existing_chat.title = title
                        session.commit()
                        logging.info(f"Заголовок чата {chat_id} обновлен")
                    elif chat_type and existing_chat.chat_type != chat_type:
                        existing_chat.chat_type = chat_type
                        session.commit()
                        logging.info(f"Тип чата {chat_id} обновлен")
            except Exception as e:
                logging.error(f"Ошибка добавления чата: {e}")
                session.rollback()
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка: {e}")


    def add_channels(self, chat_id, title=None, chat_type=None):
        try:
            session = self.Session()
            try:
                inspector = inspect(self.engine)
                if not inspector.has_table('channels'):
                    Base.metadata.create_all(self.engine)
                    logging.info("Таблица channels создана")

                existing_chat = session.query(Channels).filter_by(chat_id=chat_id).first()
                if not existing_chat:
                    new_chat = Channels(chat_id=chat_id, title=title, chat_type=chat_type)
                    session.add(new_chat)
                    session.commit()
                else:
                    if title and existing_chat.title != title:
                        existing_chat.title = title
                        session.commit()
                        logging.info(f"Заголовок канала {chat_id} обновлен")
                    elif chat_type and existing_chat.chat_type != chat_type:
                        existing_chat.chat_type = chat_type
                        session.commit()
                        logging.info(f"Тип канала {chat_id} обновлен")
            except Exception as e:
                logging.error(f"Ошибка добавления канала: {e}")
                session.rollback()
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка: {e}")

    def save_message(self, chat_id, user_id, user_name, user_surname, text, attachments):
        try:
            if attachments:
                attachments = serialize_attachments(attachments)

            session = self.Session()
            formatted_date = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            try:
                chat = session.query(Chat).filter_by(chat_id=chat_id).first()
                if not chat:
                    logging.warning(f"Чат {chat_id} не найден, создание записи...")
                    chat = Chat(chat_id=chat_id)
                    session.add(chat)
                    session.flush()

                new_message = Message(
                    chat_id=chat_id,
                    user_id=user_id,
                    user_name=user_name,
                    user_surname=user_surname,
                    text=text,
                    attachments=json.dumps(attachments),
                    created_at=formatted_date
                )
                session.add(new_message)
                session.commit()
                logging.info(f"Сообщение сохранено в чате {chat_id}")
            except Exception as e:
                logging.error(f"Ошибка сохранения сообщения: {e}")
                session.rollback()
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка при сохранении сообщения: {e}")

    def save_moderation_log(
        self,
        chat_id: int,
        user_id: int | None,
        user_name: str | None,
        user_surname: str | None,
        text: str | None,
        matched_word: str | None,
        deleted: bool,
        error: str | None = None,
    ) -> bool:
        session = self.Session()
        try:
            session.add(
                ModerationLog(
                    chat_id=chat_id,
                    user_id=user_id,
                    user_name=user_name,
                    user_surname=user_surname,
                    text=text,
                    matched_word=matched_word,
                    deleted=deleted,
                    error=error,
                )
            )
            session.commit()
            return True
        except Exception as e:
            logging.error(f"Ошибка сохранения журнала модерации: {e}")
            session.rollback()
            return False
        finally:
            session.close()


    def get_existing_user_ids(self, user_ids: list) -> set:
        try:
            session = self.Session()
            result = session.query(Users.user_id).filter(
                Users.user_id.in_(user_ids)
            ).all()
            return {row.user_id for row in result}
        except Exception as e:
            logging.error(f"Ошибка при получении существующих user_id: {e}")
            return set()

    def get_existing_user_ids_to_add(self, user_ids: list) -> set:
        try:
            session = self.Session()
            result = session.query(UserToAdd.user_id).filter(
                UserToAdd.user_id.in_(user_ids)
            ).all()
            return {row.user_id for row in result}
        except Exception as e:
            logging.error(f"Ошибка при получении существующих user_id: {e}")
            return set()


    def bulk_create_users(self, users_data: list) -> int:
        if not users_data:
            return 0

        session = self.Session()

        try:
            new_users = [Users(**data) for data in users_data]
            session.bulk_save_objects(new_users)
            session.commit()
            return len(new_users)
        except Exception as e:
            logging.error(f"Ошибка при массовой вставке пользователей: {e}")
            session.rollback()
            return 0

    def bulk_create_channels_users(self, users_data: list) -> int:
        if not users_data:
            return 0

        session = self.Session()

        try:
            new_users = [Channels_Users(**data) for data in users_data]
            session.bulk_save_objects(new_users)
            session.commit()
            return len(new_users)
        except Exception as e:
            logging.error(f"Ошибка при массовой вставке пользователей: {e}")
            session.rollback()
            return 0

    def bulk_create_users_to_add(self, users_data: list) -> int:
        if not users_data:
            return 0
        inspector = inspect(self.engine)
        if not inspector.has_table('channels'):
            Base.metadata.create_all(self.engine)
            logging.info("Таблица channels создана")

        session = self.Session()

        try:
            new_users = [UserToAdd(**data) for data in users_data]
            session.bulk_save_objects(new_users)
            session.commit()
            return len(new_users)
        except Exception as e:
            logging.error(f"Ошибка при массовой вставке пользователей: {e}")
            session.rollback()
            return 0


    def get_chat_ids_by_title_keyword(self, keyword):
        try:
            session = self.Session()
            try:
                chats = session.query(Channels.chat_id).filter(
                    Channels.title.ilike(f"%{keyword}%")
                ).all()
                
                return [chat.chat_id for chat in chats]
            except Exception as e:
                logging.error(f"Ошибка при получении chat_id по ключевому слову: {e}")
                return []
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка: {e}")
            return []

    def get_chat_ids_by_title_no_keyword(self, keyword):
        try:
            session = self.Session()
            try:
                chats = session.query(Channels.chat_id).filter(
                    ~Channels.title.ilike(f"%{keyword}%")
                ).all()
                
                return [chat.chat_id for chat in chats]
            except Exception as e:
                logging.error(f"Ошибка при получении chat_id по ключевому слову: {e}")
                return []
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка: {e}")
            return []

    def get_chat_ids(self):
        try:
            session = self.Session()
            try:
                chats = session.query(Chat.chat_id).filter(Chat.have_bot == True).all()
                return [chat.chat_id for chat in chats]
            except Exception as e:
                logging.error(f"Ошибка при получении chat_id: {e}")
                return []
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка: {e}")
            return []

    def get_loaded_chats(self) -> list[dict]:
        session = self.Session()
        try:
            rows = session.query(Chat).order_by(Chat.title.asc()).all()
            return [
                {
                    "chat_id": row.chat_id,
                    "title": row.title,
                    "chat_link": row.chat_link,
                    "have_bot": row.have_bot,
                    "is_active": row.is_active,
                    "status": row.status,
                }
                for row in rows
            ]
        except Exception as e:
            logging.error(f"Ошибка получения списка загруженных чатов: {e}")
            return []
        finally:
            session.close()

    def get_chat_info(self, chat_id: int) -> dict | None:
        session = self.Session()
        try:
            chat = session.query(Chat).filter_by(chat_id=chat_id).first()
            if not chat:
                return None

            return {
                "chat_id": chat.chat_id,
                "title": chat.title,
                "chat_type": chat.chat_type,
                "have_bot": chat.have_bot,
                "is_active": chat.is_active,
                "status": chat.status,
                "count_of_users": chat.count_of_users,
                "chat_link": chat.chat_link,
            }
        except Exception as e:
            logging.error(f"Ошибка получения информации о чате {chat_id}: {e}")
            return None
        finally:
            session.close()

    def get_users_ids(self):
        try:
            session = self.Session()
            try:
                users = session.query(Users.user_id).all()
                return [user.user_id for user in users]
            except Exception as e:
                logging.error(f"Ошибка при получении user_id: {e}")
                return []
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка: {e}")
            return []

    def get_users_ids_to_add(self):
        try:
            session = self.Session()
            try:
                users = session.query(UserToAdd.user_id).all()                
                return [user.user_id for user in users]
            except Exception as e:
                logging.error(f"Ошибка при получении user_id: {e}")
                return []
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка: {e}")
            return []

    def count_chats(self):
        try:
            session = self.Session()
            try:
                count = session.query(Chat).count()
                return count
            except Exception as e:
                logging.error(f"Ошибка при подсчёте чатов: {e}")
                return 0
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка при подсчёте: {e}")
            return 0

    def count_chats_with_bot(self):
        try:
            session = self.Session()
            try:
                count = session.query(Chat).filter(Chat.have_bot == True).count()
                return count
            except Exception as e:
                logging.error(f"Ошибка при подсчёте чатов: {e}")
                return 0
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка при подсчёте: {e}")
            return 0

    def count_channels(self):
        try:
            session = self.Session()
            try:
                count = session.query(Channels).count()
                return count
            except Exception as e:
                logging.error(f"Ошибка при подсчёте чатов: {e}")
                return 0
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка при подсчёте: {e}")
            return 0

    def count_moderation_logs(self):
        try:
            session = self.Session()
            try:
                return session.query(ModerationLog).count()
            except Exception as e:
                logging.error(f"Ошибка при подсчёте журнала модерации: {e}")
                return 0
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка при подсчёте журнала модерации: {e}")
            return 0

    def get_recent_moderation_logs(self, limit: int = 10) -> list[dict]:
        session = self.Session()
        try:
            rows = (
                session.query(ModerationLog)
                .order_by(ModerationLog.created_at.desc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "chat_id": row.chat_id,
                    "user_id": row.user_id,
                    "user_name": row.user_name,
                    "user_surname": row.user_surname,
                    "matched_word": row.matched_word,
                    "deleted": row.deleted,
                    "created_at": row.created_at,
                }
                for row in rows
            ]
        except Exception as e:
            logging.error(f"Ошибка получения журнала модерации: {e}")
            return []
        finally:
            session.close()

    def is_monitored_chat(self, chat_id: int) -> bool:
        session = self.Session()
        try:
            return (
                session.query(Chat)
                .filter(Chat.chat_id == chat_id)
                .filter(Chat.have_bot == True)
                .filter(Chat.is_active == True)
                .first()
                is not None
            )
        except Exception as e:
            logging.error(f"Ошибка проверки мониторинга чата {chat_id}: {e}")
            return False
        finally:
            session.close()

    def _detect_source_type(self, title: str | None) -> str | None:
        """Определяет тип источника (uk/rso) по названию. Возвращает None, если не определено."""
        if not title:
            return None
        lowered = title.lower()
        uk_keywords = ("уk", "ук", "управляющ", "жкх", "тсж", "жск", "housing")
        rso_keywords = ("рсо", "ресурсоснабжа", "теплосеть", "водоканал", "энергосбыт")
        if any(kw in lowered for kw in uk_keywords):
            return "uk"
        if any(kw in lowered for kw in rso_keywords):
            return "rso"
        return None

    def get_known_source_info(self, chat_id: int) -> dict | None:
        session = self.Session()
        try:
            chat = session.query(Chat).filter_by(chat_id=chat_id).first()
            if chat:
                source_type = self._detect_source_type(chat.title)
                return {
                    "chat_id": chat.chat_id,
                    "title": chat.title,
                    "source_type": source_type or "chat",
                    "is_active": chat.is_active,
                }

            channel = session.query(Channels).filter_by(chat_id=chat_id).first()
            if channel:
                source_type = self._detect_source_type(channel.title)
                return {
                    "chat_id": channel.chat_id,
                    "title": channel.title,
                    "source_type": source_type or "channel",
                    "is_active": channel.is_active,
                }

            return None
        except Exception as e:
            logging.error(f"Ошибка получения источника {chat_id}: {e}")
            return None
        finally:
            session.close()

    def record_chat_activity(
        self,
        chat_id: int,
        user_id: int | None,
        message_id: str | None,
        text: str | None,
        title: str | None = None,
        chat_type: str | None = "chat",
        participants_count: int | None = None,
        chat_link: str | None = None,
    ) -> bool:
        """
        Создаёт/обновляет групповой чат и записывает его активность.

        Реальное message_created считается источником истины:
        если сообщение пришло, бот присутствует в чате.
        """
        session = self.Session()

        try:
            chat = (
                session.query(Chat)
                .filter_by(chat_id=chat_id)
                .first()
            )

            created = chat is None

            if chat is None:
                chat = Chat(
                    chat_id=chat_id,
                    title=title,
                    chat_type=chat_type or "chat",
                    chat_link=chat_link,
                    count_of_users=participants_count,
                    have_bot=True,
                    is_active=True,
                    status="active",
                )
                session.add(chat)
            else:
                if title:
                    chat.title = title

                if chat_type:
                    chat.chat_type = chat_type

                if chat_link:
                    chat.chat_link = chat_link

                if participants_count is not None:
                    chat.count_of_users = participants_count

                chat.have_bot = True
                chat.is_active = True
                chat.status = "active"

            normalized_message_id = (
                str(message_id)
                if message_id
                else None
            )

            # MAX может повторно доставить webhook.
            # Не считаем одно и то же сообщение дважды.
            duplicate = None

            if normalized_message_id:
                duplicate = (
                    session.query(ChatActivity.id)
                    .filter(
                        ChatActivity.chat_id == chat_id,
                        ChatActivity.message_id == normalized_message_id,
                    )
                    .first()
                )

            if duplicate is None:
                session.add(
                    ChatActivity(
                        chat_id=chat_id,
                        user_id=user_id,
                        message_id=normalized_message_id,
                        text_preview=(text or "")[:500],
                    )
                )

            session.commit()

            if created:
                logging.info(
                    "Новый чат автоматически добавлен: "
                    "chat_id=%s title=%r users=%r",
                    chat_id,
                    title,
                    participants_count,
                )

            return True

        except Exception as e:
            logging.error(
                "Ошибка сохранения активности чата %s: %s",
                chat_id,
                e,
            )
            session.rollback()
            return False

        finally:
            session.close()

    def get_activity_monitoring(self, quiet_hours: int = 24, stale_hours: int = 72) -> list[dict]:
        session = self.Session()
        try:
            now = datetime.now()
            quiet_since = now - timedelta(hours=quiet_hours)
            stale_since = now - timedelta(hours=stale_hours)
            rows = (
                session.query(
                    Chat,
                    func.max(ChatActivity.created_at).label("last_message_at"),
                    func.count(ChatActivity.id).label("messages_total"),
                )
                .outerjoin(ChatActivity, ChatActivity.chat_id == Chat.chat_id)
                .filter((Chat.chat_type == "chat") | (Chat.chat_type.is_(None)))
                .group_by(Chat.id)
                .all()
            )
            result = []
            for chat, last_message_at, messages_total in rows:
                if not chat.have_bot:
                    status = "bot_missing"
                elif last_message_at is None:
                    status = "never_seen"
                elif last_message_at >= quiet_since:
                    status = "online"
                elif last_message_at >= stale_since:
                    status = "quiet"
                else:
                    status = "stale"
                result.append({
                    "chat_id": chat.chat_id,
                    "title": chat.title,
                    "have_bot": chat.have_bot,
                    "is_active": chat.is_active,
                    "last_message_at": last_message_at,
                    "messages_total": int(messages_total or 0),
                    "status": status,
                })
            priority = {"bot_missing": 0, "never_seen": 1, "stale": 2, "quiet": 3, "online": 4}
            result.sort(key=lambda row: (priority.get(row["status"], 99), row["last_message_at"] or datetime.min))
            return result
        except Exception as e:
            logging.error(f"Ошибка мониторинга активности чатов: {e}")
            return []
        finally:
            session.close()

    def save_chat_activity(
        self,
        chat_id: int,
        user_id: int | None,
        message_id: str | None,
        text: str | None,
    ) -> bool:
        session = self.Session()
        try:
            session.add(
                ChatActivity(
                    chat_id=chat_id,
                    user_id=user_id,
                    message_id=str(message_id) if message_id else None,
                    text_preview=(text or "")[:500],
                )
            )
            session.commit()
            return True
        except Exception as e:
            logging.error(f"Ошибка сохранения активности чата: {e}")
            session.rollback()
            return False
        finally:
            session.close()

    def save_critical_event(
        self,
        chat_id: int,
        user_id: int | None,
        text: str | None,
        matched_keyword: str,
    ) -> bool:
        session = self.Session()
        try:
            session.add(
                CriticalEvent(
                    chat_id=chat_id,
                    user_id=user_id,
                    text=(text or "")[:4096],
                    matched_keyword=matched_keyword,
                )
            )
            session.commit()
            return True
        except Exception as e:
            logging.error(f"Ошибка сохранения критического события: {e}")
            session.rollback()
            return False
        finally:
            session.close()

    def get_activity_rating(
        self,
        days: int = 1,
        limit: int = 10,
        since: datetime | None = None,
    ) -> list[dict]:
        session = self.Session()
        try:
            since = since or datetime.now() - timedelta(days=days)
            rows = (
                session.query(
                    ChatActivity.chat_id,
                    Chat.title,
                    ChatActivity.id,
                )
                .outerjoin(Chat, Chat.chat_id == ChatActivity.chat_id)
                .filter(ChatActivity.created_at >= since)
                .all()
            )

            counters: dict[int, dict] = {}
            for chat_id, title, _ in rows:
                if chat_id not in counters:
                    counters[chat_id] = {
                        "chat_id": chat_id,
                        "title": title,
                        "messages_count": 0,
                    }
                counters[chat_id]["messages_count"] += 1

            return sorted(
                counters.values(),
                key=lambda item: item["messages_count"],
                reverse=True,
            )[:limit]
        except Exception as e:
            logging.error(f"Ошибка получения рейтинга активности: {e}")
            return []
        finally:
            session.close()

    def count_activity_messages(self, since: datetime | None = None) -> int:
        session = self.Session()
        try:
            query = session.query(ChatActivity)
            if since:
                query = query.filter(ChatActivity.created_at >= since)
            return query.count()
        except Exception as e:
            logging.error(f"Ошибка подсчета активности: {e}")
            return 0
        finally:
            session.close()

    def get_critical_summary(
        self,
        days: int = 1,
        limit: int = 10,
        since: datetime | None = None,
    ) -> list[dict]:
        session = self.Session()
        try:
            since = since or datetime.now() - timedelta(days=days)
            rows = (
                session.query(
                    CriticalEvent.chat_id,
                    Chat.title,
                    CriticalEvent.matched_keyword,
                    CriticalEvent.id,
                )
                .outerjoin(Chat, Chat.chat_id == CriticalEvent.chat_id)
                .filter(CriticalEvent.created_at >= since)
                .all()
            )

            counters: dict[tuple[int, str], dict] = {}
            for chat_id, title, keyword, _ in rows:
                key = (chat_id, keyword)
                if key not in counters:
                    counters[key] = {
                        "chat_id": chat_id,
                        "title": title,
                        "matched_keyword": keyword,
                        "events_count": 0,
                    }
                counters[key]["events_count"] += 1

            return sorted(
                counters.values(),
                key=lambda item: item["events_count"],
                reverse=True,
            )[:limit]
        except Exception as e:
            logging.error(f"Ошибка получения критических событий: {e}")
            return []
        finally:
            session.close()

    def get_recent_critical_events(
        self,
        limit: int = 10,
        since: datetime | None = None,
    ) -> list[dict]:
        session = self.Session()
        try:
            query = (
                session.query(CriticalEvent, Chat.title)
                .outerjoin(Chat, Chat.chat_id == CriticalEvent.chat_id)
                .order_by(CriticalEvent.created_at.desc())
            )
            if since:
                query = query.filter(CriticalEvent.created_at >= since)

            rows = query.limit(limit).all()
            return [
                {
                    "chat_id": event.chat_id,
                    "title": title,
                    "user_id": event.user_id,
                    "matched_keyword": event.matched_keyword,
                    "text": event.text,
                    "created_at": event.created_at,
                }
                for event, title in rows
            ]
        except Exception as e:
            logging.error(f"Ошибка получения последних критических событий: {e}")
            return []
        finally:
            session.close()

    def get_chat_ids_by_area(self, area: str, district: str | None = None) -> list[int]:
        session = self.Session()
        try:
            query = (
                session.query(Chat.chat_id)
                .join(ChatAddress, ChatAddress.chat_id == Chat.chat_id)
                .filter(Chat.have_bot == True)
                .filter(ChatAddress.area.ilike(f"%{area}%"))
            )
            if district:
                query = query.filter(ChatAddress.district.ilike(f"%{district}%"))
            return [row.chat_id for row in query.all()]
        except Exception as e:
            logging.error(f"Ошибка получения чатов по району: {e}")
            return []
        finally:
            session.close()

    def get_chat_ids_by_address(self, address: str) -> list[int]:
        session = self.Session()
        try:
            rows = (
                session.query(Chat.chat_id)
                .join(ChatAddress, ChatAddress.chat_id == Chat.chat_id)
                .filter(Chat.have_bot == True)
                .filter(ChatAddress.address.ilike(f"%{address}%"))
                .all()
            )
            return [row.chat_id for row in rows]
        except Exception as e:
            logging.error(f"Ошибка получения чатов по адресу: {e}")
            return []
        finally:
            session.close()

    def get_chat_ids_by_filters(
        self,
        addresses: list[str] | None = None,
        areas: list[str] | None = None,
        districts: list[str] | None = None,
        management_companies: list[str] | None = None,
        resource_orgs: list[str] | None = None,
    ) -> list[int]:
        session = self.Session()
        try:
            query = (
                session.query(Chat.chat_id)
                .join(ChatAddress, ChatAddress.chat_id == Chat.chat_id)
                .filter(Chat.have_bot == True)
            )

            conditions = []
            if addresses:
                addr_conditions = [
                    ChatAddress.address.ilike(f"%{addr}%")
                    for addr in addresses if addr
                ]
                if addr_conditions:
                    from sqlalchemy import or_
                    conditions.append(or_(*addr_conditions))

            if areas:
                area_conditions = [
                    ChatAddress.area.ilike(f"%{area}%")
                    for area in areas if area
                ]
                if area_conditions:
                    from sqlalchemy import or_
                    conditions.append(or_(*area_conditions))

            if districts:
                district_conditions = [
                    ChatAddress.district.ilike(f"%{district}%")
                    for district in districts if district
                ]
                if district_conditions:
                    from sqlalchemy import or_
                    conditions.append(or_(*district_conditions))

            if management_companies:
                mc_conditions = [
                    ChatAddress.management_company.ilike(f"%{mc}%")
                    for mc in management_companies if mc
                ]
                if mc_conditions:
                    from sqlalchemy import or_
                    conditions.append(or_(*mc_conditions))

            if resource_orgs:
                ro_conditions = [
                    ChatAddress.resource_org.ilike(f"%{ro}%")
                    for ro in resource_orgs if ro
                ]
                if ro_conditions:
                    from sqlalchemy import or_
                    conditions.append(or_(*ro_conditions))

            if not conditions:
                return []

            from sqlalchemy import and_
            query = query.filter(and_(*conditions))
            return list({row.chat_id for row in query.all()})
        except Exception as e:
            logging.error(f"Ошибка получения чатов по фильтрам: {e}")
            return []
        finally:
            session.close()

    def load_broadcast_targets_from_excel(self, excel_file_path: str) -> list[int]:
        try:
            df = pd.read_excel(excel_file_path)
            required_columns = ['chat_id']
            if not all(col in df.columns for col in required_columns):
                raise ValueError(f"Excel должен содержать колонки: {required_columns}")

            return [
                int(chat_id)
                for chat_id in df['chat_id'].dropna().astype('int64').tolist()
            ]
        except Exception as e:
            logging.error(f"Ошибка загрузки списка получателей из Excel: {e}")
            raise

    def resolve_chat_ids_from_dataframe(self, df) -> list[int]:
        col_map = {}
        for col in df.columns:
            col_lower = col.lower().strip()
            if col_lower in ("chat_id", "chatid", "id"):
                col_map["chat_id"] = col
            elif col_lower in ("адрес", "address"):
                col_map["address"] = col
            elif col_lower in ("область", "area", "район_области"):
                col_map["area"] = col
            elif col_lower in ("район", "district"):
                col_map["district"] = col
            elif col_lower in ("управляющая_компания", "ук", "management_company", "управляющая компания"):
                col_map["management_company"] = col
            elif col_lower in ("ресурсная_организация", "рсо", "resource_org", "ресурсная организация"):
                col_map["resource_org"] = col

        if "chat_id" in col_map:
            return [
                int(cid)
                for cid in df[col_map["chat_id"]].dropna().astype("int64").tolist()
            ]

        addresses = df[col_map["address"]].dropna().tolist() if "address" in col_map else None
        areas = df[col_map["area"]].dropna().tolist() if "area" in col_map else None
        districts = df[col_map["district"]].dropna().tolist() if "district" in col_map else None
        mcs = df[col_map["management_company"]].dropna().tolist() if "management_company" in col_map else None
        ros = df[col_map["resource_org"]].dropna().tolist() if "resource_org" in col_map else None

        if not any([addresses, areas, districts, mcs, ros]):
            return []

        return self.get_chat_ids_by_filters(
            addresses=addresses,
            areas=areas,
            districts=districts,
            management_companies=mcs,
            resource_orgs=ros,
        )

    def load_chat_addresses_from_excel(self, excel_file_path: str) -> Dict[str, int]:
        session = self.Session()
        try:
            df = pd.read_excel(excel_file_path)
            required_columns = ['chat_id', 'address']
            if not all(col in df.columns for col in required_columns):
                raise ValueError(f"Excel должен содержать колонки: {required_columns}")

            df['chat_id'] = df['chat_id'].astype('int64')
            added_count = 0
            updated_count = 0

            for _, row in df.iterrows():
                chat_id = row['chat_id']
                existing = session.query(ChatAddress).filter_by(chat_id=chat_id).first()
                values = {
                    "address": row.get('address', None),
                    "area": row.get('area', None),
                    "district": row.get('district', None),
                    "management_company": row.get('management_company', None),
                    "resource_org": row.get('resource_org', None),
                }

                if existing:
                    for field, value in values.items():
                        if value and getattr(existing, field) != value:
                            setattr(existing, field, value)
                    updated_count += 1
                else:
                    session.add(ChatAddress(chat_id=chat_id, **values))
                    added_count += 1

            session.commit()
            return {"added": added_count, "updated": updated_count}
        except Exception as e:
            logging.error(f"Ошибка загрузки адресов из Excel: {e}")
            session.rollback()
            raise
        finally:
            session.close()

    def create_scheduled_post(
        self,
        target_type: str,
        publish_at: datetime,
        text: str | None,
        attachments=None,
        target_filter: dict | None = None,
        created_by: int | None = None,
    ) -> int | None:
        session = self.Session()
        try:
            prepared_attachments = serialize_attachments(attachments) if attachments else None
            post = ScheduledPost(
                target_type=target_type,
                target_filter=target_filter,
                text=text,
                attachments=prepared_attachments,
                publish_at=publish_at,
                created_by=created_by,
            )
            session.add(post)
            session.commit()
            return post.id
        except Exception as e:
            logging.error(f"Ошибка создания отложенной публикации: {e}")
            session.rollback()
            return None
        finally:
            session.close()

    def get_due_scheduled_posts(self, limit: int = 20) -> list[dict]:
        session = self.Session()
        try:
            rows = (
                session.query(ScheduledPost)
                .filter(ScheduledPost.status == 'pending')
                .filter(ScheduledPost.publish_at <= datetime.now())
                .order_by(ScheduledPost.publish_at.asc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "id": row.id,
                    "target_type": row.target_type,
                    "target_filter": row.target_filter,
                    "text": row.text,
                    "attachments": row.attachments,
                    "publish_at": row.publish_at,
                    "created_by": row.created_by,
                }
                for row in rows
            ]
        except Exception as e:
            logging.error(f"Ошибка получения отложенных публикаций: {e}")
            return []
        finally:
            session.close()

    def get_recent_scheduled_posts(self, limit: int = 10) -> list[dict]:
        session = self.Session()
        try:
            rows = (
                session.query(ScheduledPost)
                .order_by(ScheduledPost.publish_at.desc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "id": row.id,
                    "target_type": row.target_type,
                    "target_filter": row.target_filter,
                    "publish_at": row.publish_at,
                    "status": row.status,
                    "error": row.error,
                }
                for row in rows
            ]
        except Exception as e:
            logging.error(f"Ошибка получения списка отложенных публикаций: {e}")
            return []
        finally:
            session.close()

    def update_scheduled_post_status(
        self,
        post_id: int,
        status: str,
        error: str | None = None,
    ) -> bool:
        session = self.Session()
        try:
            post = session.query(ScheduledPost).filter_by(id=post_id).first()
            if not post:
                return False

            post.status = status
            post.error = error
            if status == 'sent':
                post.published_at = datetime.now()
            session.commit()
            return True
        except Exception as e:
            logging.error(f"Ошибка обновления статуса отложенной публикации: {e}")
            session.rollback()
            return False
        finally:
            session.close()

    def cancel_scheduled_post(self, post_id: int) -> bool:
        session = self.Session()
        try:
            post = session.query(ScheduledPost).filter_by(id=post_id).first()
            if not post or post.status not in {'pending', 'failed', 'partial'}:
                return False

            post.status = 'cancelled'
            session.commit()
            return True
        except Exception as e:
            logging.error(f"Ошибка отмены отложенной публикации: {e}")
            session.rollback()
            return False
        finally:
            session.close()

    def save_publication_link(
        self,
        publication_url: str,
        chat_id: int | None = None,
        source_type: str | None = None,
        title: str | None = None,
        published_at: datetime | None = None,
    ) -> bool:
        session = self.Session()
        try:
            session.add(
                PublicationLink(
                    chat_id=chat_id,
                    source_type=source_type,
                    publication_url=publication_url,
                    title=title,
                    published_at=published_at,
                )
            )
            session.commit()
            return True
        except Exception as e:
            logging.error(f"Ошибка сохранения ссылки на публикацию: {e}")
            session.rollback()
            return False
        finally:
            session.close()

    def get_publication_links(
        self,
        since: datetime | None = None,
        limit: int = 20,
    ) -> list[dict]:
        session = self.Session()
        try:
            query = (
                session.query(PublicationLink)
                .order_by(PublicationLink.created_at.desc())
            )
            if since:
                query = query.filter(PublicationLink.created_at >= since)

            rows = query.limit(limit).all()
            return [
                {
                    "id": row.id,
                    "chat_id": row.chat_id,
                    "source_type": row.source_type,
                    "publication_url": row.publication_url,
                    "title": row.title,
                    "published_at": row.published_at,
                    "created_at": row.created_at,
                }
                for row in rows
            ]
        except Exception as e:
            logging.error(f"Ошибка получения ссылок на публикации: {e}")
            return []
        finally:
            session.close()

    async def process_additions_from_db(
        self,
        bot,
        chat_ids: List[int],
        batch_size: int = 1
        ) -> Dict[str, List[Dict]]:
        from services.get_members import get_chat_members
        from maxapi.methods.add_members_chat import AddMembersChat

        session = self.Session()
        report: Dict[str, list] = {
            "success": [],
            "errors": [],
            "skipped": []
        }

        for chat_id in chat_ids:
            logging.info(f"Обработка чата {chat_id}")

            users = session.query(UserToAdd).filter(
                UserToAdd.chat_id == chat_id,
                UserToAdd.can_add == True
            ).all()

            if not users:
                logging.info(f"Для чата {chat_id} нет пользователей для добавления")
                continue

            user_ids = [u.user_id for u in users]

            members = await get_chat_members(bot, chat_id)
            existing_user_ids = {m.user_id for m in members}

            for user_id in user_ids:
                if user_id in existing_user_ids:
                    report["skipped"].append({
                        "chat_id": chat_id,
                        "user_id": user_id,
                        "reason": "already_member"
                    })
                    continue
                try:
                    adder = AddMembersChat(bot=bot, chat_id=chat_id, user_ids=[user_id])
                    response = await adder.fetch()
                    if response.success is True:
                        report["success"].append({"chat_id": chat_id, "user_id": user_id})
                    else:
                        report["errors"].append({
                            "chat_id": chat_id,
                            "user_id": user_id,
                            "error": response.message or "Unknown error"
                        })
                except Exception as exc:
                    report["errors"].append({
                        "chat_id": chat_id,
                        "user_id": user_id,
                        "error": str(exc)
                    })

        return report

    
    def check_and_update_chat_statuses(self, chat_list, PROTECTED_CHAT_ID):
        session = self.Session()
        try:
            chat_ids_from_api = {chat['chat_id'] for chat in chat_list}
            chats_to_check = session.query(Chat).filter(
                Chat.chat_id.in_(chat_ids_from_api)
            ).all()

            removed_count = 0
            updated_count = 0

            for api_chat in chat_list:
                chat_id = api_chat['chat_id']
                status = api_chat.get('status', 'active')
                title = api_chat.get('title')
                chat_type = api_chat.get('chat_type')
                db_chat = session.query(Chat).filter_by(chat_id=chat_id).first()

                if not db_chat:
                    if title:
                        new_chat = Chat(
                            chat_id=chat_id,
                            title=title,
                            status=status,
                            is_active=(status == 'active')
                        )
                        session.add(new_chat)
                        updated_count += 1
                else:
                    should_remove = False
                    if not title:
                        should_remove = True
                        logging.info(f"Чат {chat_id} будет удалён: отсутствует заголовок")
                    elif status in ['removed', 'left', 'closed']:
                        should_remove = True
                        logging.info(f"Чат {chat_id} будет удалён: статус '{status}'")
                    elif chat_type in ['None', 'none', 'null']:
                        should_remove = True
                        logging.info(f"Чат {chat_id} будет удалён: тип чата не определен '{chat_type}'")
                    if chat_id == PROTECTED_CHAT_ID:
                        should_remove = False
                        logging.info(f"Чат {chat_id} защищён от удаления — пропускаем")

                    if should_remove:
                        session.delete(db_chat)
                        removed_count += 1
                    else:
                        if db_chat.status != status:
                            db_chat.status = status
                            db_chat.is_active = (status == 'active')
                            updated_count += 1

            session.commit()
            logging.info(
                f"Проверка завершена: обновлено {updated_count} чатов, "
                f"удалено {removed_count} неактивных чатов"
            )
            return {'updated': updated_count, 'removed': removed_count}

        except Exception as e:
            logging.error(f"Ошибка при проверке статусов чатов: {e}")
            session.rollback()
            raise
        finally:
            session.close()


    def cleanup_dead_chats(self, current_chat_ids, PROTECTED_CHAT_ID):
        """
        Удаляет из БД чаты, которых нет в актуальном списке.

        Args:
            current_chat_ids: множество chat_id, которые сейчас доступны боту
        """

        session = self.Session()
        try:
            result = session.query(Chat).filter(
                ~Chat.chat_id.in_(current_chat_ids),
                Chat.chat_id != PROTECTED_CHAT_ID 
            ).delete(synchronize_session=False)
            session.commit()
            if result > 0:
                logging.info(f"Удалено {result} «мёртвых» чатов из БД")
            return result
        except Exception as e:
            logging.error(f"Ошибка при очистке мёртвых чатов: {e}")
            session.rollback()
            raise
        finally:
            session.close()

    def load_chats_from_excel(self, excel_file_path: str) -> Dict[str, int]:
        session = self.Session()
        try:
            df = pd.read_excel(excel_file_path)
            required_columns = ['chat_id', 'title', 'chat_link']
            if not all(col in df.columns for col in required_columns):
                raise ValueError(f"Excel должен содержать колонки: {required_columns}")

            df['chat_id'] = df['chat_id'].astype('int64')

            added_count = 0
            updated_count = 0

            for _, row in df.iterrows():
                chat_id = row['chat_id']
                title = row.get('title', None)
                chat_link = row.get('chat_link', None)
                existing_chat = session.query(Chat).filter_by(chat_id=chat_id).first()

                if existing_chat:
                    needs_update = False
                    if title and existing_chat.title != title:
                        existing_chat.title = title
                        needs_update = True
                    if chat_link and existing_chat.chat_link != chat_link:
                        existing_chat.chat_link = chat_link
                        needs_update = True
                    if needs_update:
                        session.add(existing_chat)
                        updated_count += 1
                else:
                    new_chat = Chat(
                        chat_id=chat_id,
                        title=title,
                        chat_link=chat_link
                        )
                    session.add(new_chat)
                    added_count += 1

            session.commit()
            logging.info(f"Загружено из Excel: {added_count} новых, {updated_count} обновлённых чатов")
            return {"added": added_count, "updated": updated_count}

        except Exception as e:
            logging.error(f"Ошибка загрузки из Excel: {e}")
            session.rollback()
            raise
        finally:
            session.close()


    def bot_in_chat(self, chat_id: int) -> bool:
        session = self.Session()
        try:
            try:
                chat = session.query(Chat).filter_by(chat_id=chat_id).first()
                if not chat:
                    return False

                chat.have_bot = True
                session.commit()
                return True
            except Exception as e:
                session.rollback()
                return False
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка: {e}")
            return False

    def bot_out_chat(self, chat_id: int) -> bool:
        session = self.Session()
        try:
            chat = session.query(Chat).filter_by(chat_id=chat_id).first()
            if not chat:
                return False

            chat.have_bot = False
            chat.is_active = False
            chat.status = "removed"
            session.commit()
            return True
        except Exception as e:
            logging.error(f"Ошибка обновления статуса удаления бота из чата {chat_id}: {e}")
            session.rollback()
            return False
        finally:
            session.close()

    def channel_bot_removed(self, chat_id: int) -> bool:
        session = self.Session()
        try:
            channel = session.query(Channels).filter_by(chat_id=chat_id).first()
            if not channel:
                return False

            channel.is_active = False
            session.commit()
            return True
        except Exception as e:
            logging.error(f"Ошибка обновления статуса удаления бота из канала {chat_id}: {e}")
            session.rollback()
            return False
        finally:
            session.close()

    def users_count_in_chat(self, chat_id: int, users_count: int, chat_type):
        session = self.Session()
        try:
            chat = session.query(Chat).filter_by(chat_id=chat_id).first()
            if not chat:
                channel = session.query(Channels).filter_by(chat_id=chat_id).first()
                if not channel:
                    logging.error(f"Чат или канал {chat_id} не найден")
                    return
                channel.count_of_users = users_count
                channel.chat_type = chat_type
            else:
                chat.count_of_users = users_count
                chat.chat_type = chat_type
            session.commit()
        except Exception as e:
            session.rollback()
            logging.error(f"Ошибка при обновлении количества пользователей для {chat_id}: {e}")
        finally:
            session.close()

    def get_chats_with_users_less_than_20(self):
        try:
            session = self.Session()
            try:
                count = session.query(Chat).filter(
                    Chat.count_of_users.isnot(None),
                    Chat.count_of_users < 20
                ).count()
                return count
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Ошибка при получении чатов с <20 пользователями: {e}")
            return 0

    def get_chats_with_users_20_to_40(self):
        try:
            session = self.Session()
            try:
                count = session.query(Chat).filter(
                    Chat.count_of_users.isnot(None),
                    Chat.count_of_users >= 20,
                    Chat.count_of_users < 40
                ).count()
                return count
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Ошибка при получении чатов с 20–40 пользователями: {e}")
            return 0

    def get_chats_with_users_more_than_40(self):
        try:
            session = self.Session()
            try:
                count = session.query(Chat).filter(
                    Chat.count_of_users.isnot(None),
                    Chat.count_of_users >= 40
                ).count()
                return count
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Ошибка при получении чатов с ≥40 пользователями: {e}")
            return 0
