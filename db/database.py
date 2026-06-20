import json
import os
from typing import List, Dict
from dotenv import load_dotenv
from urllib.parse import quote_plus

from maxapi.context import StatesGroup, State
from psycopg2.extensions import JSONB
from sqlalchemy import create_engine, Column, Integer, BigInteger, String, Boolean, DateTime, ForeignKey, JSON
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from sqlalchemy import inspect  # Добавляем импорт inspect
import logging
from datetime import datetime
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


class Database:
    def __init__(self):
        self.engine = create_engine(
            _build_database_url(),
            client_encoding='utf8'
        )
        db_url = str(self.engine.url)
        Base.metadata.create_all(self.engine)

        self.Session = sessionmaker(bind=self.engine)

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

    async def process_additions_from_db(
        bot,
        chat_ids: List[int],
        batch_size: int = 1
        ) -> Dict[str, List[Dict]]:
        session = self.Session()
        report = {
            "success": [],
            "errors": [],
            "skipped": []
        }

        for chat_id in chat_ids:
            logger.info(f"Обработка чата {chat_id}")


            users = session.query(UserToAdd).filter(
                UserToAdd.chat_id == chat_id,
                UserToAdd.can_add == True
            ).all()


            if not users:
                logger.info(f"Для чата {chat_id} нет пользователей для добавления")
                continue

            user_ids = [u.user_id for u in users]

            for i in range(0, len(user_ids), batch_size):
                batch = user_ids[i:i + batch_size]
                result = await add_users_to_chat_safe(bot, chat_id, batch)

                for user_id in result["success"]:
                    report["success"].append({
                        "chat_id": chat_id,
                        "user_id": user_id
                    })

                for err_info in result["errors"]:
                    report["errors"].append({
                        "chat_id": chat_id,
                        "user_id": err_info["user_id"],
                        "error": err_info["error"]
                    })

                for skip_info in result["skipped"]:
                    report["skipped"].append({
                        "chat_id": chat_id,
                        "user_id": skip_info["user_id"],
                        "reason": skip_info["reason"]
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
            try:
                chat = session.query(Chat).filter_by(chat_id=chat_id).first()
                if not chat:
                    logging.error(f"Чат {chat_id} не найден")
                chat.count_of_users = users_count
                chat.chat_type = chat_type
                session.commit()
            except Exception as e:
                session.rollback()
            finally:
                session.close()
        except Exception as e:
            logging.error(f"Критическая ошибка: {e}")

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
