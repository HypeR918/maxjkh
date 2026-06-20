import json
from typing import List, Optional
from maxapi.methods.types.getted_members_chat import GettedMembersChat
from maxapi.methods.get_members_chat import GetMembersChat
from maxapi.methods.get_me_from_chat import GetMeFromChat
from maxapi.methods.get_chat_by_id import GetChatById
from db.database import Database
from maxapi import Bot as MaxBot
from config import Config
import logging

Bot = MaxBot(Config.TOKEN)
db = Database()

async def get_chat_title(bot: MaxBot, chat_id: int) -> str:
    try:
        getter = GetChatById(bot=bot, id=chat_id)
        response = await getter.fetch()
        return response.title
    except Exception as e:
        print(f"[Ошибка для chat_id={chat_id}] {e}")
        return []


async def is_admin(bot: MaxBot, chat_id: int) -> str:
    try:
        getter = GetMeFromChat(bot=bot, chat_id=chat_id)
        response = await getter.fetch()
        return response.is_admin
    except Exception as e:
        print(f"[Ошибка для chat_id={chat_id}] {e}")
        return []


async def get_chat_members(bot: MaxBot, chat_id: int) -> list:
    try:
        getter = GetMembersChat(bot=bot, chat_id=chat_id, count=100)
        response = await getter.fetch()
        return response.members
    except Exception as e:
        print(f"[Ошибка для chat_id={chat_id}] {e}")
        return []


async def save_chat_members(
    bot: MaxBot,
    chat_ids: List[int],
    batch_size: int = 100
):
    all_users_to_insert = []

    for chat_id in chat_ids:
        logging.info(f"Собираем участников для chat_id={chat_id}...")
        try:
            members = await get_chat_members(bot, chat_id)
            chat_title = await get_chat_title(bot, chat_id)

            for member in members:
                if member.is_bot==True:
                    continue
                all_users_to_insert.append({
                    "chat_id": chat_id,
                    "chat_title": chat_title,
                    "user_id": member.user_id,
                    "user_name": member.username,
                    "user_first_name": member.first_name,
                    "user_surname": member.last_name,
                })
        except Exception as e:
            logging.error(f"Ошибка при сборе участников чата {chat_id}: {e}")

    if not all_users_to_insert:
        logging.info("Не найдено участников для сохранения")
        return

    existing_ids = db.get_existing_user_ids([
        u["user_id"] for u in all_users_to_insert
    ])

    new_users_data = [
        user_data for user_data in all_users_to_insert
        if user_data["user_id"] not in existing_ids
    ]

    saved_count = db.bulk_create_users(new_users_data)
    logging.info(f"Сохранено {saved_count} новых пользователей")



async def save_chat_members_in_channels(
    bot: MaxBot,
    chat_ids: List[int],
    batch_size: int = 100
):
    all_users_to_insert = []

    for chat_id in chat_ids:
        logging.info(f"Собираем участников для chat_id={chat_id}...")
        try:
            members = await get_chat_members(bot, chat_id)
            chat_title = await get_chat_title(bot, chat_id)

            for member in members:
                if member.is_bot==True:
                    continue
                all_users_to_insert.append({
                    "chat_id": chat_id,
                    "chat_title": chat_title,
                    "user_id": member.user_id,
                    "user_name": member.username,
                    "user_first_name": member.first_name,
                    "user_surname": member.last_name,
                })
        except Exception as e:
            logging.error(f"Ошибка при сборе участников чата {chat_id}: {e}")

    if not all_users_to_insert:
        logging.info("Не найдено участников для сохранения")
        return

    existing_ids = db.get_existing_user_ids([
        u["user_id"] for u in all_users_to_insert
    ])

    new_users_data = [
        user_data for user_data in all_users_to_insert
        if user_data["user_id"] not in existing_ids
    ]

    saved_count = db.bulk_create_channels_users(new_users_data)
    logging.info(f"Сохранено {saved_count} новых пользователей")


async def save_chat_members_to_add(
    bot: MaxBot,
    chat_ids: List[int],
    batch_size: int = 100
):
    all_users_to_insert = []

    for chat_id in chat_ids:
        logging.info(f"Собираем участников для chat_id={chat_id}...")
        try:
            members = await get_chat_members(bot, chat_id)

            for member in members:
                if member.is_bot==True:
                    continue
                all_users_to_insert.append({
                    "chat_id": chat_id,
                    "user_id": member.user_id,
                    "user_name": member.username,
                    "user_first_name": member.first_name,
                    "user_surname": member.last_name,
                })
        except Exception as e:
            logging.error(f"Ошибка при сборе участников чата {chat_id}: {e}")

    if not all_users_to_insert:
        logging.info("Не найдено участников для сохранения")
        return

    existing_ids = db.get_existing_user_ids_to_add([
        u["user_id"] for u in all_users_to_insert
    ])

    new_users_data = [
        user_data for user_data in all_users_to_insert
        if user_data["user_id"] not in existing_ids
    ]

    saved_count = db.bulk_create_users_to_add(new_users_data)
    logging.info(f"Сохранено {saved_count} новых пользователей")
